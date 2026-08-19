// QAiEval -- E20: the deployed classifier scored on the board, on real
// inspection imagery.  DERIVED FILE -- do not edit by hand.
//
// Everything above the E20 driver is copied byte for byte from
// firmware/QOnDevice/QOnDevice.ino (E8), so the arithmetic here is the
// arithmetic E8 validated 12/12 bit-exact.  prefix sha256=2a0c9fbd8dc6bca2ee6dba3c04f78de0a38cf7e79d0c08f3861a55b1f530b609
// Regenerate with tools/make_aieval_firmware.py.

// QOnDevice -- MobileNetV2 の int8 推論を Spresense 実機で走らせる (E8).
//
// なぜこれが成立するか
// --------------------
// E7 は「full-integer int8 でも重み 2,259,279 B が 1.5 MB の SRAM 予算を 1.44 倍
// 超えるので, どの後処理量子化でも収まらない」と測った. その結論は
// **重みを SRAM に置く実行モデルの下でのみ**正しい.
//
// capprobe の実測では, この基板の SPI-Flash (/mnt/spif) は 4,161,536 B 空いており,
// 連続確保できる SRAM は 1,337,344 B だった. E7 自身が「効いているのは活性化では
// なく重みの項」と示している (peak arena は 768,000 B しかない). ならば重みを
// 常駐させなければよい: **出力チャネル単位でフラッシュからストリームし,
// SRAM には活性化アリーナだけを置く**. それがこのスケッチ.
//
//   arena        768,000 B   (ホストの liveness 配置と同一オフセット)
//   plan          12,648 B
//   重みタイル     <= 32 KB
//   合計         約 815 KB  <  1,337,344 B
//
// 数値の契約
// ----------
// 各カーネルは TFLite の *reference* 整数演算をそのまま移したもの
// (SaturatingRoundingDoublingHighMul + RoundingDivideByPOT). ホスト側の
// export_plan.py --simulate が同じ演算を numpy で実行し, TFLite の
// BUILTIN_REF インタプリタと 68 op すべてでビット一致することを確認済み.
// したがって実機とホストが食い違ったら, それは移植のバグであって
// 「組込みだから仕方ない誤差」ではない. 食い違いは隠さず出す.
//
// 注意点 2つ:
//  1. SRDHM の最終段は gemmlowp では `/ (1ll << 31)` = **ゼロ方向切り捨て**であって
//     算術右シフトではない. 負の商で 1 ずれ, それが 68 op を通って判定を変える.
//  2. MEAN は TFLite の参照実装が float を通るため, 実効の加算定数が代数的な
//     厳密値と 1/16 LSB ずれる. ホスト側でインタプリタから同定した整数アフィン
//     写像 (M, B, K) をそのまま使う.

#include <Arduino.h>
#include <Flash.h>
#include <File.h>

#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

// ---------------------------------------------------------------- plan format
#define PLAN_MAGIC   0x314E4C50
#define PLAN_VERSION 3

enum { K_CONV = 0, K_DWCONV, K_ADD, K_MUL, K_SUB, K_MEAN, K_FC, K_LOGISTIC };
enum { DT_INT8 = 0, DT_INT32, DT_FLOAT32 };

struct PlanHdr {                 // 12 x int32
  int32_t magic, version, n_ops, n_tensors;
  int32_t arena_bytes, in_tensor, out_tensor, weight_bytes;
  int32_t max_tile, rsv1, rsv2, rsv3;
};

struct TensorRec {               // 10 x int32
  int32_t dtype, d0, d1, d2, d3;
  int32_t nbytes, is_const, offset, zero_point, rsv;
};

struct OpRec {                   // 20 x int32
  int32_t kind, in0, in1, in2, out;
  int32_t sh, sw, ph, pw, oh, ow;
  int32_t kh, kw, cin, cout;
  int32_t lo, hi, pofs, e0, e1;
};

static PlanHdr   g_hdr;
static TensorRec* g_ten = NULL;
static OpRec*     g_ops = NULL;
static uint8_t*   g_arena = NULL;
static File       g_wf;

// 重みタイル用スクラッチ
static const int kScratch = 32768;
static uint8_t* g_wbuf = NULL;         // フィルタタイル
static int32_t* g_bias = NULL;         // cout まで
static int32_t* g_mult = NULL;
static int32_t* g_shift = NULL;
static const int kMaxCout = 1280;

// ------------------------------------------------------------- TFLite 整数演算
static inline int32_t srdhm(int32_t a, int32_t b) {
  // gemmlowp SaturatingRoundingDoublingHighMul.
  //
  // 最終段は `/ (1ll << 31)` = **ゼロ方向切り捨ての除算**であって算術右シフトでは
  // ない (シフトは負で床方向に丸まり, 1 ずれる).
  //
  // ただし Cortex-M4 には 64bit 除算命令が無いので, そのまま書くと出力要素ごとに
  // __aeabi_ldivmod が呼ばれる. 実測でこれが推論時間の支配項だった.
  // 2 のべきによる切り捨て除算は符号で場合分けしたシフトと厳密に等しい:
  //     q >= 0 :  q >> 31
  //     q <  0 : -((-q) >> 31)
  // 値は除算と完全に一致し, 除算ルーチンは消える.
  const int64_t ab = (int64_t)a * (int64_t)b;
  const int64_t nudge = (ab >= 0) ? (int64_t)(1 << 30) : (int64_t)(1 - (1 << 30));
  const int64_t s = ab + nudge;
  const int64_t q = (s >= 0) ? (s >> 31) : -((-s) >> 31);
  if (q > INT32_MAX) return INT32_MAX;
  if (q < INT32_MIN) return INT32_MIN;
  return (int32_t)q;
}

static inline int32_t rdbpot(int32_t x, int exponent) {
  if (exponent <= 0) return x;
  const int32_t mask = (1 << exponent) - 1;
  const int32_t remainder = x & mask;
  const int32_t threshold = (mask >> 1) + (x < 0 ? 1 : 0);
  return (x >> exponent) + ((remainder > threshold) ? 1 : 0);
}

static inline int32_t mbqm(int32_t x, int32_t mult, int32_t shift) {
  const int left = (shift > 0) ? shift : 0;
  const int right = (shift < 0) ? -shift : 0;
  return rdbpot(srdhm(x * (1 << left), mult), right);
}

static inline int8_t clamp8(int32_t v, int32_t lo, int32_t hi) {
  if (v < lo) v = lo;
  if (v > hi) v = hi;
  return (int8_t)v;
}

// ------------------------------------------------------------------ utilities
static void kv(const char* k, long v) {
  Serial.print(k); Serial.print("="); Serial.println(v); Serial.flush();
}

static bool readAt(long off, void* dst, int n) {
  if (!g_wf.seek(off)) return false;
  int got = 0;
  while (got < n) {
    const int r = g_wf.read((uint8_t*)dst + got, n - got);
    if (r <= 0) return false;
    got += r;
  }
  return true;
}

static inline uint8_t* tbuf(int idx) {
  return g_arena + g_ten[idx].offset;      // 活性化テンソルのみ
}

// ------------------------------------------------------------------- kernels
// CONV_2D: 重みは [Cout][KH][KW][Cin] なので出力チャネル単位で連続 -> タイル化できる.
//
// 実装上の注意 (最初の実測 128.7 s/推論 はここが原因だった):
//  * op / テンソル記述子は**ローカルにコピーしてから**使う. 参照のまま使うと,
//    出力 y[] への書き込みが op や g_ten を指し得るとコンパイラが仮定するので,
//    ループのたびに op.cin などを再ロードする. 実測で桁が変わる.
//  * MobileNetV2 の MAC の大半は 1x1 畳み込みにある. 1x1 はパディングが無いので
//    ゼロ点を畳み込みの外に出せる:
//        acc = sum(x*w) - in_zp * sum(w)
//    sum(w) はタイル読み込み時に1回だけ計算する. これで MAC ごとの減算が消える.
static int32_t g_sumw[kMaxCout];

// 1x1 のゼロ点補正を畳み込みの外に出す: acc = sum(x*w) + (bias - in_zp*sum(w))
static inline int32_t bias_zcorr(int32_t bias, int32_t in_zp, int32_t sumw) {
  return bias - in_zp * sumw;
}

static void run_conv(const OpRec& opref) {
  const OpRec op = opref;
  const TensorRec xi = g_ten[op.in0];
  const int in_h = xi.d1, in_w = xi.d2;
  const int cin = op.cin, cout = op.cout;
  const int oh = op.oh, ow = op.ow, kh = op.kh, kw = op.kw;
  const int sh = op.sh, sw = op.sw, ph = op.ph, pw = op.pw;
  const int32_t in_zp = xi.zero_point, out_zp = g_ten[op.out].zero_point;
  const int32_t lo = op.lo, hi = op.hi;
  const int8_t* const x = (const int8_t*)tbuf(op.in0);
  int8_t* const y = (int8_t*)tbuf(op.out);
  const int row = kh * kw * cin;

  const long fbase = g_ten[op.in1].offset;
  readAt(g_ten[op.in2].offset, g_bias, cout * 4);
  readAt((long)op.pofs, g_mult, cout * 4);
  readAt((long)op.pofs + cout * 4, g_shift, cout * 4);

  int tile = kScratch / (row > 0 ? row : 1);
  if (tile < 1) tile = 1;
  if (tile > cout) tile = cout;

  const bool k1 = (kh == 1 && kw == 1 && ph == 0 && pw == 0);

  for (int oc0 = 0; oc0 < cout; oc0 += tile) {
    const int nc = (oc0 + tile <= cout) ? tile : (cout - oc0);
    readAt(fbase + (long)oc0 * row, g_wbuf, nc * row);

    if (k1) {
      // 1x1 は画素を外側, 出力チャネルを内側に回す.
      //
      // チャネルを外側にすると出力書き込みが cout バイト間隔のストライドになり,
      // cout=1280 では書き込みごとにキャッシュラインを外す. 画素を外側にすると
      //   * 出力はタイル内で連続書き込み
      //   * 入力の 1 画素 (cin バイト) をタイル全チャネルで使い回す
      // となり, 同じ演算量でメモリ挙動が変わる. 実測ではここが支配的だった.
      for (int c = 0; c < nc; ++c) {
        const int8_t* wp = (const int8_t*)(g_wbuf + c * row);
        int32_t sw2 = 0;
        for (int i = 0; i < cin; ++i) sw2 += wp[i];
        g_sumw[oc0 + c] = bias_zcorr(g_bias[oc0 + c], in_zp, sw2);
      }
      for (int oy = 0; oy < oh; ++oy) {
        const int8_t* const xrow = x + (long)(oy * sh) * in_w * cin;
        int8_t* const yrow = y + (long)oy * ow * cout;
        for (int ox = 0; ox < ow; ++ox) {
          const int8_t* const xp = xrow + (long)(ox * sw) * cin;
          int8_t* const yp = yrow + (long)ox * cout + oc0;
          for (int c = 0; c < nc; ++c) {
            const int8_t* const w = (const int8_t*)(g_wbuf + c * row);
            int32_t acc = 0;
            int ci = 0;
            for (; ci + 4 <= cin; ci += 4) {
              acc += (int32_t)xp[ci + 0] * (int32_t)w[ci + 0];
              acc += (int32_t)xp[ci + 1] * (int32_t)w[ci + 1];
              acc += (int32_t)xp[ci + 2] * (int32_t)w[ci + 2];
              acc += (int32_t)xp[ci + 3] * (int32_t)w[ci + 3];
            }
            for (; ci < cin; ++ci) acc += (int32_t)xp[ci] * (int32_t)w[ci];
            acc += g_sumw[oc0 + c];
            acc = mbqm(acc, g_mult[oc0 + c], g_shift[oc0 + c]) + out_zp;
            yp[c] = clamp8(acc, lo, hi);
          }
        }
      }
      continue;
    }

    for (int c = 0; c < nc; ++c) {
      const int oc = oc0 + c;
      const int8_t* const w = (const int8_t*)(g_wbuf + c * row);
      const int32_t bias = g_bias[oc], m = g_mult[oc], s = g_shift[oc];

      {
        for (int oy = 0; oy < oh; ++oy) {
          const int iy0 = oy * sh - ph;
          for (int ox = 0; ox < ow; ++ox) {
            const int ix0 = ox * sw - pw;
            int32_t acc = 0;
            for (int ky = 0; ky < kh; ++ky) {
              const int iy = iy0 + ky;
              if (iy < 0 || iy >= in_h) continue;
              for (int kx = 0; kx < kw; ++kx) {
                const int ix = ix0 + kx;
                if (ix < 0 || ix >= in_w) continue;
                const int8_t* xp = x + ((long)iy * in_w + ix) * cin;
                const int8_t* wp = w + ((long)ky * kw + kx) * cin;
                for (int ci = 0; ci < cin; ++ci) {
                  acc += ((int32_t)xp[ci] - in_zp) * (int32_t)wp[ci];
                }
              }
            }
            acc += bias;
            acc = mbqm(acc, m, s) + out_zp;
            y[((long)oy * ow + ox) * cout + oc] = clamp8(acc, lo, hi);
          }
        }
      }
    }
  }
}

// DEPTHWISE_CONV_2D: 重みは [1][KH][KW][Cout] でチャネルが最内 -> 分割せず全部読む
// (最大 3*3*960 = 8,640 B なのでスクラッチに収まる)
static void run_dwconv(const OpRec& opref) {
  const OpRec op = opref;
  const TensorRec xi = g_ten[op.in0];
  const int in_h = xi.d1, in_w = xi.d2;
  const int oh = op.oh, ow = op.ow, kh = op.kh, kw = op.kw;
  const int sh = op.sh, sw = op.sw, ph = op.ph, pw = op.pw;
  const int32_t in_zp = xi.zero_point, out_zp = g_ten[op.out].zero_point;
  const int32_t lo = op.lo, hi = op.hi;
  const int C = op.cout;
  const int8_t* const x = (const int8_t*)tbuf(op.in0);
  int8_t* const y = (int8_t*)tbuf(op.out);

  readAt(g_ten[op.in1].offset, g_wbuf, kh * kw * C);
  readAt(g_ten[op.in2].offset, g_bias, C * 4);
  readAt((long)op.pofs, g_mult, C * 4);
  readAt((long)op.pofs + C * 4, g_shift, C * 4);
  const int8_t* const w = (const int8_t*)g_wbuf;

  for (int oy = 0; oy < oh; ++oy) {
    const int iy0 = oy * sh - ph;
    for (int ox = 0; ox < ow; ++ox) {
      const int ix0 = ox * sw - pw;
      int8_t* const yp = y + ((long)oy * ow + ox) * C;
      // 有効なタップだけ先に決めておく. チャネルごとに境界判定をやり直さない.
      const int8_t* xt[9];
      const int8_t* wt[9];
      int nt = 0;
      for (int ky = 0; ky < kh; ++ky) {
        const int iy = iy0 + ky;
        if (iy < 0 || iy >= in_h) continue;
        for (int kx = 0; kx < kw; ++kx) {
          const int ix = ix0 + kx;
          if (ix < 0 || ix >= in_w) continue;
          xt[nt] = x + ((long)iy * in_w + ix) * C;
          wt[nt] = w + ((long)ky * kw + kx) * C;
          ++nt;
        }
      }
      for (int c = 0; c < C; ++c) {
        int32_t acc = 0;
        for (int t = 0; t < nt; ++t) {
          acc += ((int32_t)xt[t][c] - in_zp) * (int32_t)wt[t][c];
        }
        acc += g_bias[c];
        acc = mbqm(acc, g_mult[c], g_shift[c]) + out_zp;
        yp[c] = clamp8(acc, lo, hi);
      }
    }
  }
}

// ADD / SUB / MUL. パラメータは [om, osh, zp1, zp2, ozp, m1, s1, m2, s2, ls]
static void run_elem(const OpRec& op) {
  int32_t p[10];
  readAt((long)op.pofs, p, sizeof(p));
  const int32_t om = p[0], osh = p[1], zp1 = p[2], zp2 = p[3], ozp = p[4];
  const int32_t m1 = p[5], s1 = p[6], m2 = p[7], s2 = p[8], ls = p[9];

  const int8_t* a = (const int8_t*)tbuf(op.in0);
  int8_t* y = (int8_t*)tbuf(op.out);
  const int n = op.e0, nb = op.e1;

  // 第2オペランドは定数 (フラッシュ) か活性化 (アリーナ) のどちらか
  const bool bconst = g_ten[op.in1].is_const != 0;
  const int8_t* b = NULL;
  int8_t bscalar[16];
  if (bconst) {
    readAt(g_ten[op.in1].offset, bscalar, nb < 16 ? nb : 16);
    b = bscalar;
  } else {
    b = (const int8_t*)tbuf(op.in1);
  }

  for (int i = 0; i < n; ++i) {
    const int32_t av = (int32_t)a[i] - zp1;
    const int32_t bv = (int32_t)b[(nb == 1) ? 0 : i] - zp2;
    int32_t r;
    if (op.kind == K_MUL) {
      r = mbqm(av * bv, om, osh) + ozp;
    } else {
      const int32_t sa = mbqm(av * (1 << ls), m1, s1);
      const int32_t sb = mbqm(bv * (1 << ls), m2, s2);
      r = mbqm((op.kind == K_ADD) ? (sa + sb) : (sa - sb), om, osh) + ozp;
    }
    y[i] = clamp8(r, op.lo, op.hi);
  }
}

// MEAN: ホストで同定した整数アフィン写像. p = [M, K, Blo, Bhi, N, ...]
static void run_mean(const OpRec& op) {
  int32_t p[10];
  readAt((long)op.pofs, p, sizeof(p));
  const int64_t M = (int64_t)p[0];
  const int K = p[1];
  const int64_t B = ((int64_t)p[3] << 32) | (uint32_t)p[2];

  const TensorRec& xi = g_ten[op.in0];
  const int hw = xi.d1 * xi.d2, C = op.cin;
  const int8_t* x = (const int8_t*)tbuf(op.in0);
  int8_t* y = (int8_t*)tbuf(op.out);

  for (int c = 0; c < C; ++c) {
    int32_t s = 0;
    for (int i = 0; i < hw; ++i) s += x[(long)i * C + c];
    const int64_t v = ((int64_t)s * M + B) >> K;
    y[c] = clamp8((int32_t)v, -128, 127);
  }
}

static void run_fc(const OpRec& op) {
  const int8_t* x = (const int8_t*)tbuf(op.in0);
  int8_t* y = (int8_t*)tbuf(op.out);
  const int32_t in_zp = g_ten[op.in0].zero_point;
  const int32_t out_zp = g_ten[op.out].zero_point;
  readAt(g_ten[op.in2].offset, g_bias, op.cout * 4);
  readAt((long)op.pofs, g_mult, op.cout * 4);
  readAt((long)op.pofs + op.cout * 4, g_shift, op.cout * 4);

  for (int oc = 0; oc < op.cout; ++oc) {
    readAt(g_ten[op.in1].offset + (long)oc * op.cin, g_wbuf, op.cin);
    const int8_t* w = (const int8_t*)g_wbuf;
    int32_t acc = 0;
    for (int i = 0; i < op.cin; ++i) acc += ((int32_t)x[i] - in_zp) * (int32_t)w[i];
    acc += g_bias[oc];
    acc = mbqm(acc, g_mult[oc], g_shift[oc]) + out_zp;
    y[oc] = clamp8(acc, op.lo, op.hi);
  }
}

// LOGISTIC: 入力は [1,1] なので到達し得る値は 256 通りしかない.
// ホストで作った 256 エントリ表を引くだけ = 定義により厳密.
static void run_logistic(const OpRec& op) {
  int8_t lut[256];
  readAt((long)op.pofs, lut, 256);
  const int8_t* x = (const int8_t*)tbuf(op.in0);
  int8_t* y = (int8_t*)tbuf(op.out);
  for (int i = 0; i < op.e0; ++i) y[i] = lut[(int)x[i] + 128];
}

// ------------------------------------------------------------------ inference
static uint32_t g_opUs[80];

static bool runInference() {
  for (int i = 0; i < g_hdr.n_ops; ++i) {
    const OpRec& op = g_ops[i];
    const uint32_t t0 = micros();
    switch (op.kind) {
      case K_CONV:     run_conv(op); break;
      case K_DWCONV:   run_dwconv(op); break;
      case K_ADD:
      case K_SUB:
      case K_MUL:      run_elem(op); break;
      case K_MEAN:     run_mean(op); break;
      case K_FC:       run_fc(op); break;
      case K_LOGISTIC: run_logistic(op); break;
      default:
        Serial.print("ERR badkind op="); Serial.println(i); Serial.flush();
        return false;
    }
    g_opUs[i] = micros() - t0;
  }
  return true;
}

static bool loadPlan() {
  File pf = Flash.open("mnv2p.bin", FILE_READ);
  if (!pf) { Serial.println("ERR no mnv2p.bin"); Serial.flush(); return false; }
  pf.read((uint8_t*)&g_hdr, sizeof(g_hdr));
  if (g_hdr.magic != PLAN_MAGIC || g_hdr.version != PLAN_VERSION) {
    Serial.print("ERR plan magic/version "); Serial.print(g_hdr.magic, HEX);
    Serial.print(" "); Serial.println(g_hdr.version); Serial.flush();
    pf.close(); return false;
  }
  g_ten = (TensorRec*)malloc(sizeof(TensorRec) * g_hdr.n_tensors);
  g_ops = (OpRec*)malloc(sizeof(OpRec) * g_hdr.n_ops);
  if (!g_ten || !g_ops) { Serial.println("ERR plan alloc"); Serial.flush(); pf.close(); return false; }
  pf.read((uint8_t*)g_ten, sizeof(TensorRec) * g_hdr.n_tensors);
  pf.read((uint8_t*)g_ops, sizeof(OpRec) * g_hdr.n_ops);
  pf.close();

  kv("n_ops", g_hdr.n_ops);
  kv("n_tensors", g_hdr.n_tensors);
  kv("arena_bytes", g_hdr.arena_bytes);
  kv("weight_bytes", g_hdr.weight_bytes);
  kv("in_tensor", g_hdr.in_tensor);
  kv("out_tensor", g_hdr.out_tensor);

  g_arena = (uint8_t*)malloc(g_hdr.arena_bytes);
  g_wbuf = (uint8_t*)malloc(kScratch);
  g_bias = (int32_t*)malloc(kMaxCout * 4);
  g_mult = (int32_t*)malloc(kMaxCout * 4);
  g_shift = (int32_t*)malloc(kMaxCout * 4);
  if (!g_arena || !g_wbuf || !g_bias || !g_mult || !g_shift) {
    Serial.println("ERR arena alloc"); Serial.flush(); return false;
  }
  kv("alloc_ok", 1);

  g_wf = Flash.open("mnv2w.bin", FILE_READ);
  if (!g_wf) { Serial.println("ERR no mnv2w.bin"); Serial.flush(); return false; }
  kv("weight_file_bytes", (long)g_wf.size());
  return true;
}

// 入力を作る: ホストと同じ決定論的パターン. 画像を送らずに演算経路を検証する.
// pattern 0: 全 -128, 1: 全 127, 2..: LCG
static void fillInput(int pattern) {
  const TensorRec& t = g_ten[g_hdr.in_tensor];
  int8_t* x = (int8_t*)tbuf(g_hdr.in_tensor);
  const int n = t.nbytes;
  if (pattern == 0) { memset(x, (uint8_t)0x80, n); return; }
  if (pattern == 1) { memset(x, 127, n); return; }
  uint32_t s = 2463534242u + (uint32_t)pattern;
  for (int i = 0; i < n; ++i) {
    s ^= s << 13; s ^= s >> 17; s ^= s << 5;
    x[i] = (int8_t)(s & 0xFF);
  }
}

static void reportRun(int pattern) {
  // 入力ハッシュは**推論の前に**取る. 入力テンソルの寿命は op 0 で終わるので,
  // アリーナ配置はその領域を後段の活性化に再利用する. 推論後に読むと別物を
  // ハッシュしていた (初回の実行で実際にそうなり, ホストと不一致になった).
  const TensorRec ti = g_ten[g_hdr.in_tensor];
  const int8_t* x = (const int8_t*)tbuf(g_hdr.in_tensor);
  uint32_t h = 2166136261u;
  for (int i = 0; i < ti.nbytes; ++i) { h ^= (uint8_t)x[i]; h *= 16777619u; }

  const uint32_t t0 = millis();
  if (!runInference()) return;
  const uint32_t ms = millis() - t0;

  const int8_t* y = (const int8_t*)tbuf(g_hdr.out_tensor);
  Serial.print("RESULT pattern="); Serial.print(pattern);
  Serial.print(" out="); Serial.print((int)y[0]);
  Serial.print(" ms="); Serial.println(ms);
  Serial.flush();
  Serial.print("in_fnv1a="); Serial.println(h, HEX); Serial.flush();

  for (int i = 0; i < g_hdr.n_ops; ++i) {
    Serial.print("op "); Serial.print(i);
    Serial.print(" kind="); Serial.print(g_ops[i].kind);
    Serial.print(" us="); Serial.println((unsigned long)g_opUs[i]);
    Serial.flush();
  }
}

// 推論時間を「遅い」で終わらせないための較正.
// 既知回数の int8 MAC を回して MAC/秒 を実測する. これが無いと, 測った秒数が
// 演算量のせいなのか実装のせいなのかクロックのせいなのか切り分けられない.
static void benchMac() {
  static int8_t a[512], b[512];
  for (int i = 0; i < 512; ++i) { a[i] = (int8_t)(i * 7 + 1); b[i] = (int8_t)(i * 13 + 3); }
  volatile int32_t sink = 0;
  const int reps = 4000;
  const uint32_t t0 = micros();
  for (int r = 0; r < reps; ++r) {
    int32_t acc = 0;
    for (int i = 0; i < 512; ++i) acc += (int32_t)a[i] * (int32_t)b[i];
    sink += acc;
  }
  const uint32_t us = micros() - t0;
  (void)sink;
  const long macs = (long)reps * 512;
  kv("bench_macs", macs);
  kv("bench_us", (long)us);
  kv("bench_macs_per_sec", (long)((double)macs * 1e6 / (double)(us ? us : 1)));

  // ループ空回しの時間も出す (millis/micros の分解能とループ自体の下限)
  const uint32_t t1 = micros();
  volatile int32_t s2 = 0;
  for (int r = 0; r < reps; ++r) s2 += r;
  kv("bench_empty_us", (long)(micros() - t1));
}


// ---------------------------------------------------------------- E20 driver
//
// E8 の driver は端末生成の 4 パターンを走らせるだけだった. E20 はホストが
// 送る **実画像テンソル** を走らせる. 上の推論コアは E8 から 1 バイトも
// 変えていない (make_aieval_firmware.py が prefix の SHA-256 を記録する).
//
// プロトコル (行指向コマンド + 生バイナリ):
//   HELLO <nonce>      -> NONCE <nonce>     campaign nonce を記録
//   INIT               -> ... INIT_OK       benchMac + loadPlan
//   PIN <p>            -> REC ...           E8 の合成パターン (build 同一性の検査)
//   IMG <uid> <nbytes> -> RDY / OK <n> ... / HASH <hex>
//   RUN                -> REC ...           直前に受けたテンソルを推論
//
// 記録は 1 行 1 レコード. nonce と seq が入っているので、
//  - 途中でリセットが入れば seq が 1 に戻って露見する
//  - 古いログを混ぜれば nonce が食い違って露見する
// 入力ハッシュは **推論の直前** に取る (E8 で踏んだ罠: 入力テンソルの
// アリーナ領域は op 0 の後に再利用されるので, 推論後に読むと別物になる).

static uint32_t g_nonce = 0;
static uint32_t g_seq = 0;
static char g_uid[64] = {0};
static bool g_ready = false;

static uint32_t hashInput() {
  const TensorRec ti = g_ten[g_hdr.in_tensor];
  const int8_t* x = (const int8_t*)tbuf(g_hdr.in_tensor);
  uint32_t h = 2166136261u;
  for (int i = 0; i < ti.nbytes; ++i) { h ^= (uint8_t)x[i]; h *= 16777619u; }
  return h;
}

static void emitRecord(const char* uid) {
  // 入力ハッシュは推論の *前*.
  const uint32_t h = hashInput();
  const uint32_t t0 = millis();
  const bool ok = runInference();
  const uint32_t ms = millis() - t0;
  if (!ok) { Serial.println("ERR inference"); Serial.flush(); return; }

  const int8_t* y = (const int8_t*)tbuf(g_hdr.out_tensor);
  Serial.print("REC seq="); Serial.print(++g_seq);
  Serial.print(" nonce="); Serial.print(g_nonce);
  Serial.print(" uid="); Serial.print(uid);
  Serial.print(" in_fnv1a="); Serial.print(h, HEX);
  Serial.print(" out="); Serial.print((int)y[0]);
  Serial.print(" ms="); Serial.println(ms);
  Serial.flush();
}

// ホストからテンソルを受ける. チャンクごとに OK を返して流量を絞る:
// 待たずに送ると USB-CDC のほうが速く, 静かに壊れたテンソルができる.
static void recvTensor(long nbytes) {
  const TensorRec ti = g_ten[g_hdr.in_tensor];
  if (nbytes != (long)ti.nbytes) {
    Serial.print("ERR size expected="); Serial.println((long)ti.nbytes);
    Serial.flush(); return;
  }
  uint8_t* x = (uint8_t*)tbuf(g_hdr.in_tensor);
  Serial.println("RDY"); Serial.flush();

  long got = 0;
  while (got < nbytes) {
    const int want = (int)((nbytes - got) < 4096 ? (nbytes - got) : 4096);
    const int n = (int)Serial.readBytes((char*)(x + got), want);
    if (n <= 0) { Serial.println("ERR timeout"); Serial.flush(); return; }
    got += n;
    Serial.print("OK "); Serial.println(got); Serial.flush();
  }
  Serial.print("HASH "); Serial.println(hashInput(), HEX); Serial.flush();
  g_ready = true;
}

static bool readLine(char* buf, int cap) {
  int n = 0;
  const uint32_t deadline = millis() + 60000u;
  while (millis() < deadline) {
    if (Serial.available() <= 0) continue;
    const int c = Serial.read();
    if (c < 0) continue;
    if (c == '\n') { buf[n] = 0; return true; }
    if (c == '\r') continue;
    if (n < cap - 1) buf[n++] = (char)c;
  }
  return false;
}

void setup() {
  Serial.begin(115200);
  Serial.setTimeout(30000);
  while (!Serial && millis() < 3000) { ; }
  Serial.println("#AIEVAL v1");
  Serial.flush();
}

void loop() {
  static char line[128];
  if (Serial.available() <= 0) { delay(5); return; }
  if (!readLine(line, sizeof(line))) return;

  if (strncmp(line, "HELLO ", 6) == 0) {
    g_nonce = (uint32_t)strtoul(line + 6, NULL, 10);
    g_seq = 0;
    Serial.print("NONCE "); Serial.println(g_nonce); Serial.flush();

  } else if (strcmp(line, "INIT") == 0) {
    Serial.println("#INIT_BEGIN"); Serial.flush();
    // INIT は冪等でなければならない. ホストは DTR/RTS を落として開くので
    // 接続しても基板はリセットされず, スケッチは前の接続の割り当てを
    // 保持したまま走り続けている. そこで無条件に loadPlan() を呼ぶと
    // 768 KB のアリーナを二重確保しようとして "ERR arena alloc" で落ちる
    // (実際に落ちた). 確保済みなら再確保せず, 同じ kv を返す.
    if (g_arena) {
      kv("already_init", 1);
      kv("arena_bytes", g_hdr.arena_bytes);
      kv("weight_file_bytes", (long)g_wf.size());
      kv("in_bytes", (long)g_ten[g_hdr.in_tensor].nbytes);
      Serial.println("INIT_OK"); Serial.flush(); return;
    }
    Flash.begin();
    benchMac();
    if (!loadPlan()) { Serial.println("ERR plan"); Serial.flush(); return; }
    kv("in_bytes", (long)g_ten[g_hdr.in_tensor].nbytes);
    Serial.println("INIT_OK"); Serial.flush();

  } else if (strncmp(line, "PIN ", 4) == 0) {
    const int p = atoi(line + 4);
    fillInput(p);
    char nm[16]; snprintf(nm, sizeof(nm), "PIN%d", p);
    emitRecord(nm);

  } else if (strncmp(line, "IMG ", 4) == 0) {
    char* sp = strchr(line + 4, ' ');
    if (!sp) { Serial.println("ERR img args"); Serial.flush(); return; }
    *sp = 0;
    snprintf(g_uid, sizeof(g_uid), "%s", line + 4);
    g_ready = false;
    recvTensor(strtol(sp + 1, NULL, 10));

  } else if (strcmp(line, "RUN") == 0) {
    if (!g_ready) { Serial.println("ERR no tensor"); Serial.flush(); return; }
    emitRecord(g_uid);
    g_ready = false;

  } else if (strlen(line) > 0) {
    Serial.print("ERR unknown "); Serial.println(line); Serial.flush();
  }
}
