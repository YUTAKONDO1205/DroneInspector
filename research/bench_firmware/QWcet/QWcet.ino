// QWcet -- E16: 監督判断経路の実行時間を実機で押さえる.
//
// 原稿が残している未確立項目のうちの1つが WCET である. これまでの成果物は
// 判断経路の**中央値**しか出していない (E5 の us_score 中央値 275 ms). 締切を
// 持つ監督制御にとって必要なのは中央値ではなく上界であり, 上界を言うには
// まず「実行時間が入力に依存するか」を決めないといけない. 依存するなら,
// 観測した最大値は入力集合の性質であって経路の性質ではない.
//
// 既存成果物が示唆していたこと (この実験の出発点):
//   - results/recapture3_raw.txt の us_score は 252 フレームで 253.2-297.3 ms.
//     15.5% 開いており, clip_frac との相関は +0.95. つまり**入力依存**に見える.
//   - results/parity_device_raw.txt では 227x227 の同一形状に対し
//     double 305.5-312.9 ms / float 99.5 ms. float は 3.1 倍速いだけでなく
//     ばらつきが桁で小さい.
// どちらも n=1 か交絡ありなので, ここで統制した入力で測り直す.
//
// アーム:
//   A (E16DEP) 入力依存性. 合成パターン + 焼き込み実画像を double/float 両方で
//              R 回ずつ. 入力を変えて実行時間が動くかを直接見る.
//   B (E16CAP) 撮像段. 判断経路は「撮る -> 採点する」であり, 既存データでは
//              撮像側が 164.9-521.1 ms と 3.2 倍開いている. 締切を決めるのが
//              どちらの段かを分けて測る.
//   C (E16INT) 干渉. 同一入力を, カメラのストリームを回した状態と止めた状態で
//              採点する. 単一コアなので「並行実行」ではなく割り込み由来の干渉.
//   D (E16WDG) 締切監視そのもの. 補足資料が "Proposed only" と書いている
//              WCET ウォッチドッグを実装して, 3方式を比較する:
//                post   計算後に経過時間を見る      -> 検出はするが既に遅れている
//                hw     ハードウェアウォッチドッグ  -> 割り込めるがフェイルストップ
//                ckpt   行ループ内に締切検査を挿す  -> 途中で諦めて CAPTURE_FAIL
//              ckpt の公称経路上のオーバヘッドも測る (安全機構の値段).
//
// 約束事は既存ファームと同じ: 1行1フィールド + flush.

#include <Arduino.h>
#include <Camera.h>
#include <Watchdog.h>
#include <math.h>
#include <stdint.h>
#include <stdio.h>
#include <string.h>

#include "q_metrics.h"
#include "q_fixtures.h"        // Q_L_REF / Q_C_REF / Q_T_CLIP と実画像 fixtures

static const int kSide = 227;               // 校正ジオメトリと同一
static const int kPix  = kSide * kSide;     // 51,529

static uint8_t g_img[kPix];

// ------------------------------------------------------------------ 指標本体
//
// QParity / QRecapture3 と**同一**の実装を使う. ここで書き換えると, 測って
// いるものが「配備される経路」ではなくなる.

static inline int reflect101(int i, int n) {
  if (i < 0) return -i;
  if (i >= n) return 2 * n - i - 2;
  return i;
}

static inline int32_t lapAt(const uint8_t* px, int w, int h, int y, int x) {
  const int32_t c = px[y * w + x];
  const int32_t u = px[reflect101(y - 1, h) * w + x];
  const int32_t d = px[reflect101(y + 1, h) * w + x];
  const int32_t l = px[y * w + reflect101(x - 1, w)];
  const int32_t r = px[y * w + reflect101(x + 1, w)];
  return u + d + l + r - 4 * c;
}

static Metrics computeDouble(const uint8_t* px, int w, int h) {
  const int32_t n = w * h;
  int64_t sumG = 0, sumL = 0, clipped = 0;
  for (int y = 0; y < h; ++y) {
    for (int x = 0; x < w; ++x) {
      const uint8_t v = px[y * w + x];
      sumG += v;
      if (v <= 5 || v >= 250) ++clipped;
      sumL += lapAt(px, w, h, y, x);
    }
  }
  const double meanG = static_cast<double>(sumG) / n;
  const double meanL = static_cast<double>(sumL) / n;

  double accG = 0.0, accL = 0.0;
  for (int y = 0; y < h; ++y) {
    for (int x = 0; x < w; ++x) {
      const double dg = static_cast<double>(px[y * w + x]) - meanG;
      accG += dg * dg;
      const double dl = static_cast<double>(lapAt(px, w, h, y, x)) - meanL;
      accL += dl * dl;
    }
  }

  Metrics m;
  m.lap_var = accL / n;
  m.rms_contrast = sqrt(accG / n) / 255.0;
  m.clip_frac = static_cast<double>(clipped) / n;

  const double eps = 1e-9;
  double sharp = m.lap_var / Q_L_REF;         if (sharp > 1.0) sharp = 1.0;
  double contr = m.rms_contrast / Q_C_REF;    if (contr > 1.0) contr = 1.0;
  double expo = 1.0 - m.clip_frac / Q_T_CLIP; if (expo < 0.0) expo = 0.0;
  if (sharp < eps) sharp = eps;
  if (contr < eps) contr = eps;
  if (expo < eps) expo = eps;
  m.q = pow(sharp * expo * contr, 1.0 / 3.0);
  return m;
}

static MetricsF computeFloat(const uint8_t* px, int w, int h) {
  const int32_t n = w * h;
  float sumG = 0.0f, sumL = 0.0f;
  int32_t clipped = 0;
  for (int y = 0; y < h; ++y) {
    for (int x = 0; x < w; ++x) {
      const uint8_t v = px[y * w + x];
      sumG += static_cast<float>(v);
      if (v <= 5 || v >= 250) ++clipped;
      sumL += static_cast<float>(lapAt(px, w, h, y, x));
    }
  }
  const float meanG = sumG / static_cast<float>(n);
  const float meanL = sumL / static_cast<float>(n);

  float accG = 0.0f, accL = 0.0f;
  for (int y = 0; y < h; ++y) {
    for (int x = 0; x < w; ++x) {
      const float dg = static_cast<float>(px[y * w + x]) - meanG;
      accG += dg * dg;
      const float dl = static_cast<float>(lapAt(px, w, h, y, x)) - meanL;
      accL += dl * dl;
    }
  }

  MetricsF m;
  m.lap_var = accL / static_cast<float>(n);
  m.rms_contrast = sqrtf(accG / static_cast<float>(n)) / 255.0f;
  m.clip_frac = static_cast<float>(clipped) / static_cast<float>(n);

  const float eps = 1e-9f;
  float sharp = m.lap_var / static_cast<float>(Q_L_REF);      if (sharp > 1.0f) sharp = 1.0f;
  float contr = m.rms_contrast / static_cast<float>(Q_C_REF); if (contr > 1.0f) contr = 1.0f;
  float expo = 1.0f - m.clip_frac / static_cast<float>(Q_T_CLIP); if (expo < 0.0f) expo = 0.0f;
  if (sharp < eps) sharp = eps;
  if (contr < eps) contr = eps;
  if (expo < eps) expo = eps;
  m.q = powf(sharp * expo * contr, 1.0f / 3.0f);
  return m;
}

// ------------------------------------------------- 締切検査つき double パス
//
// 行ループの先頭で経過時間を見る. 超えていたら計算を捨てて戻る. 監督制御から
// 見ると「採点が間に合わなかった」= CAPTURE_FAIL であり, 遅れた q を受理しない.
// 検査そのものの費用も測れるように, budgetUs=0 で「検査は走るが決して超えない」
// 構成にできる.
static bool computeDoubleCkpt(const uint8_t* px, int w, int h,
                              uint32_t t0, uint32_t budgetUs, Metrics& out,
                              int& abortedRow) {
  const int32_t n = w * h;
  int64_t sumG = 0, sumL = 0, clipped = 0;
  abortedRow = -1;
  for (int y = 0; y < h; ++y) {
    if (budgetUs && (uint32_t)(micros() - t0) > budgetUs) { abortedRow = y; return false; }
    for (int x = 0; x < w; ++x) {
      const uint8_t v = px[y * w + x];
      sumG += v;
      if (v <= 5 || v >= 250) ++clipped;
      sumL += lapAt(px, w, h, y, x);
    }
  }
  const double meanG = static_cast<double>(sumG) / n;
  const double meanL = static_cast<double>(sumL) / n;

  double accG = 0.0, accL = 0.0;
  for (int y = 0; y < h; ++y) {
    if (budgetUs && (uint32_t)(micros() - t0) > budgetUs) { abortedRow = h + y; return false; }
    for (int x = 0; x < w; ++x) {
      const double dg = static_cast<double>(px[y * w + x]) - meanG;
      accG += dg * dg;
      const double dl = static_cast<double>(lapAt(px, w, h, y, x)) - meanL;
      accL += dl * dl;
    }
  }

  out.lap_var = accL / n;
  out.rms_contrast = sqrt(accG / n) / 255.0;
  out.clip_frac = static_cast<double>(clipped) / n;
  const double eps = 1e-9;
  double sharp = out.lap_var / Q_L_REF;         if (sharp > 1.0) sharp = 1.0;
  double contr = out.rms_contrast / Q_C_REF;    if (contr > 1.0) contr = 1.0;
  double expo = 1.0 - out.clip_frac / Q_T_CLIP; if (expo < 0.0) expo = 0.0;
  if (sharp < eps) sharp = eps;
  if (contr < eps) contr = eps;
  if (expo < eps) expo = eps;
  out.q = pow(sharp * expo * contr, 1.0 / 3.0);
  return true;
}

// ------------------------------------------------------------ 合成パターン
//
// 実画像だけでは入力空間の端に当たらない. 分岐 (v<=5 || v>=250) の成立率と,
// 累算器の大きさ (= 軟件浮動小数の正規化シフト量) を独立に振れるパターンを
// 並べる. 「最悪の入力」を探すのが目的なので, 自然さは要らない.
static const char* kPatName[] = {
  "zeros", "max255", "mid128", "clip5", "clip250", "halves",
  "checker1", "checker8", "ramp", "rand", "sparse_clip1", "impulse"
};
static const int kPatCount = 12;

static void makePattern(int id, uint8_t* px) {
  uint32_t s = 2166136261u ^ (uint32_t)(id * 2654435761u);
  for (int y = 0; y < kSide; ++y) {
    for (int x = 0; x < kSide; ++x) {
      const int i = y * kSide + x;
      uint8_t v = 0;
      switch (id) {
        case 0:  v = 0; break;                                  // 分岐は全成立, 値は最小
        case 1:  v = 255; break;                                // 分岐は全成立, 値は最大
        case 2:  v = 128; break;                                // 分岐は不成立, 中間値
        case 3:  v = 5; break;                                  // 分岐の境界 (成立側)
        case 4:  v = 250; break;                                // 分岐の境界 (成立側)
        case 5:  v = (x < kSide / 2) ? 0 : 255; break;          // 大きな段差, 分岐は全成立
        case 6:  v = ((x + y) & 1) ? 255 : 0; break;            // Laplacian 応答が最大
        case 7:  v = (((x >> 3) + (y >> 3)) & 1) ? 255 : 0; break;
        case 8:  v = (uint8_t)(x & 0xFF); break;                // 単調傾斜
        case 9:  s ^= s << 13; s ^= s >> 17; s ^= s << 5; v = (uint8_t)(s & 0xFF); break;
        case 10: s ^= s << 13; s ^= s >> 17; s ^= s << 5;
                 v = ((s % 100u) == 0u) ? 255 : 128; break;     // 分岐成立率 ~1%
        case 11: v = (i == kPix / 2) ? 255 : 0; break;          // 1点だけ違う
        default: v = 128; break;
      }
      px[i] = v;
    }
  }
}

// 浮動小数は IEEE754 のビット列で出す. QParity と同じ約束. 組込 printf の
// 実装差で結論が動かないようにするためであり, ここでは加えて「構造体が
// 返ってきているのか, 表示だけが壊れているのか」を切り分ける役にも立つ.
static void putD(const char* key, double v) {
  uint64_t b;
  memcpy(&b, &v, sizeof(b));
  char buf[64];
  snprintf(buf, sizeof(buf), "%s=%08lx%08lx", key,
           (unsigned long)((b >> 32) & 0xffffffffUL),
           (unsigned long)(b & 0xffffffffUL));
  Serial.print(buf);
}

static void putF(const char* key, float v) {
  uint32_t b;
  memcpy(&b, &v, sizeof(b));
  char buf[48];
  snprintf(buf, sizeof(buf), "%s=%08lx", key, (unsigned long)b);
  Serial.print(buf);
}

// クリップ画素数を呼び出し側で数え直す. 指標側の struct 返却に依存せずに
// 「分岐が何回成立したか」を持てるようにする (実行時間の説明変数はこれ).
static long clipCount(const uint8_t* px, int n) {
  long c = 0;
  for (int i = 0; i < n; ++i) if (px[i] <= 5 || px[i] >= 250) ++c;
  return c;
}

// q を呼び出し側で組み立てる.
//
// なぜこうするか: このスケッチのビルドでは computeDouble() が返す Metrics の
// うち **後ろ 2 フィールド (clip_frac, q) への格納が最適化で落ちている**.
// 先頭 2 フィールド (lap_var, rms_contrast) は E1 の committed artifact
// (parity_device_raw.txt) とビット一致するので, O(n) の 2 パスは完全に実行
// されている. 落ちているのは末尾の O(1) スカラ計算だけであり, したがって
// **us_double の計測値は影響を受けない** (pow 1 回と除算 1 回は 200 ms 級の
// 総時間に対して無視できる).
//
// それでも値が要るのは, 実行時間が何に依存しているかを説明するためである.
// ここでは quality_calibration.py と同じ順序・同じ eps で組み直し, 6 枚の
// 実 fixture については E1 の値と突き合わせて検算できるようにしてある.
static double qFromParts(double lapVar, double rmsContrast, double clipFrac) {
  const double eps = 1e-9;
  double sharp = lapVar / Q_L_REF;         if (sharp > 1.0) sharp = 1.0;
  double contr = rmsContrast / Q_C_REF;    if (contr > 1.0) contr = 1.0;
  double expo = 1.0 - clipFrac / Q_T_CLIP; if (expo < 0.0) expo = 0.0;
  if (sharp < eps) sharp = eps;
  if (contr < eps) contr = eps;
  if (expo < eps) expo = eps;
  return pow(sharp * expo * contr, 1.0 / 3.0);
}

// 診断用. Metrics が本当に埋まって返っているのかを, 構造体の生バイトで見る.
// QParity の committed artifact には正しい dK/dQ があるので, 同じ fixture を
// 突き合わせれば「計算が違う」のか「受け取り方が違う」のかが決まる.
static void runDbg() {
  Serial.println("#E16DBG_BEGIN"); Serial.flush();
  for (int i = 0; i < kFixtureCount; ++i) {
    const QFixture& fx = kFixtures[i];
    if (fx.w != kSide || fx.h != kSide) continue;
    Metrics d = computeDouble(fx.px, fx.w, fx.h);
    const uint8_t* raw = (const uint8_t*)&d;
    Serial.print("DBG name="); Serial.print(fx.name);
    Serial.print(" sizeof="); Serial.print((int)sizeof(Metrics));
    Serial.print(" raw=");
    for (size_t k = 0; k < sizeof(Metrics); ++k) {
      char h[4]; snprintf(h, sizeof(h), "%02x", raw[k]); Serial.print(h);
    }
    Serial.println();
    Serial.flush();
    break;                       // 1 件で足りる
  }
  Serial.println("#E16DBG_END"); Serial.flush();
}

// ---------------------------------------------------------------- Arm A
static void runDep(int reps) {
  Serial.println("#E16DEP_BEGIN"); Serial.flush();
  Serial.print("side="); Serial.println(kSide);
  Serial.print("reps="); Serial.println(reps);
  Serial.print("patterns="); Serial.println(kPatCount);
  Serial.print("fixtures="); Serial.println(kFixtureCount);
  Serial.flush();

  for (int p = 0; p < kPatCount; ++p) {
    makePattern(p, g_img);
    // 入力そのもののハッシュを出す. 「別のバッファを測って一致した」を防ぐ.
    uint32_t ih = 2166136261u;
    for (int i = 0; i < kPix; ++i) { ih ^= g_img[i]; ih *= 16777619u; }

    for (int r = 0; r < reps; ++r) {
      const uint32_t a0 = micros();
      const Metrics d = computeDouble(g_img, kSide, kSide);
      const uint32_t a1 = micros();
      // 返ってきた値をその場でスカラへ写す. 構造体のまま後段まで持ち回すと,
      // 後続の computeFloat 呼び出しがその格納域を踏み, 表示だけが呼び出し側の
      // 別のローカル (micros() の値や画素数) に化ける. 実測でそうなった.
      const double dV = d.lap_var, dC = d.rms_contrast;
      const uint32_t a1b = micros();
      const MetricsF f = computeFloat(g_img, kSide, kSide);
      const uint32_t a2 = micros();
      const float fQ = f.q;
      const long cc = clipCount(g_img, kPix);
      const double dK = (double)cc / (double)kPix;
      const double dQ = qFromParts(dV, dC, dK);

      Serial.print("DEP src=pat name="); Serial.print(kPatName[p]);
      Serial.print(" rep="); Serial.print(r);
      Serial.print(" hash="); Serial.print(ih, HEX);
      Serial.print(" clip_cnt="); Serial.print(cc);
      Serial.print(" "); putD("dK", dK);
      Serial.print(" "); putD("dV", dV);
      Serial.print(" "); putD("dC", dC);
      Serial.print(" "); putD("dQ", dQ);
      Serial.print(" "); putF("fQ", fQ);
      Serial.print(" us_double="); Serial.print((unsigned long)(a1 - a0));
      Serial.print(" us_float="); Serial.println((unsigned long)(a2 - a1b));
      Serial.flush();
    }
  }

  // 焼き込み実画像. 227x227 のものだけを使う (形状を揃えないと比較にならない).
  for (int i = 0; i < kFixtureCount; ++i) {
    const QFixture& fx = kFixtures[i];
    if (fx.w != kSide || fx.h != kSide) continue;
    uint32_t ih = 2166136261u;
    for (int k = 0; k < fx.w * fx.h; ++k) { ih ^= fx.px[k]; ih *= 16777619u; }
    for (int r = 0; r < reps; ++r) {
      const uint32_t a0 = micros();
      const Metrics d = computeDouble(fx.px, fx.w, fx.h);
      const uint32_t a1 = micros();
      const double dV = d.lap_var, dC = d.rms_contrast;
      const uint32_t a1b = micros();
      const MetricsF f = computeFloat(fx.px, fx.w, fx.h);
      const uint32_t a2 = micros();
      const float fQ = f.q;
      const long cc = clipCount(fx.px, fx.w * fx.h);
      const double dK = (double)cc / (double)(fx.w * fx.h);
      const double dQ = qFromParts(dV, dC, dK);
      Serial.print("DEP src=fix name="); Serial.print(fx.name);
      Serial.print(" rep="); Serial.print(r);
      Serial.print(" hash="); Serial.print(ih, HEX);
      Serial.print(" clip_cnt="); Serial.print(cc);
      Serial.print(" "); putD("dK", dK);
      Serial.print(" "); putD("dV", dV);
      Serial.print(" "); putD("dC", dC);
      Serial.print(" "); putD("dQ", dQ);
      Serial.print(" "); putF("fQ", fQ);
      Serial.print(" us_double="); Serial.print((unsigned long)(a1 - a0));
      Serial.print(" us_float="); Serial.println((unsigned long)(a2 - a1b));
      Serial.flush();
    }
  }
  Serial.println("#E16DEP_END"); Serial.flush();
}

// ---------------------------------------------------------------- Arm B
//
// 撮像段. 既存の閉ループ実験では撮像と採点が同じ行に混ざっていて,
// 初回撮像 (521 ms) が定常 (165-303 ms) と一緒に集計されていた. ここでは
// 撮像だけを連続で回し, 冷えた1回目と定常を分ける.
static void runCap(int n, int w, int h) {
  Serial.println("#E16CAP_BEGIN"); Serial.flush();
  Serial.print("n="); Serial.println(n);
  Serial.print("w="); Serial.println(w);
  Serial.print("h="); Serial.println(h);
  Serial.flush();

  const uint32_t b0 = micros();
  CamErr e1 = theCamera.begin(1, CAM_VIDEO_FPS_30, w, h, CAM_IMAGE_PIX_FMT_YUV422);
  const uint32_t b1 = micros();
  Serial.print("camera_begin="); Serial.println((int)e1);
  Serial.print("us_begin="); Serial.println((unsigned long)(b1 - b0));
  // takePicture() が使うのは begin() の形式ではなく **静止画の形式**であり,
  // これを設定しないと begin() が成功していても全フレーム isAvailable()==false
  // になる. 実測でそうなった (120/120 unavailable).
  CamErr e2 = theCamera.setStillPictureImageFormat(w, h, CAM_IMAGE_PIX_FMT_YUV422);
  Serial.print("still_format="); Serial.println((int)e2);
  Serial.flush();
  if ((int)e1 != 0) {
    Serial.println("VOID reason=camera_begin_failed");
    Serial.println("#E16CAP_END"); Serial.flush();
    return;
  }

  for (int i = 0; i < n; ++i) {
    const uint32_t t0 = micros();
    CamImage img = theCamera.takePicture();
    const uint32_t t1 = micros();
    const bool okAvail = img.isAvailable();
    const uint8_t* buf = okAvail ? img.getImgBuff() : NULL;
    const int iw = okAvail ? img.getWidth() : 0;
    const int ih2 = okAvail ? img.getHeight() : 0;

    // 中央 227x227 の Y だけ抜く. 抜き出しも判断経路の一部なので別に測る.
    uint32_t fh = 0, t2 = t1;
    if (buf && iw >= kSide && ih2 >= kSide) {
      const int x0 = (iw - kSide) / 2, y0 = (ih2 - kSide) / 2;
      for (int y = 0; y < kSide; ++y) {
        const uint8_t* row = buf + (size_t)(y0 + y) * iw * 2;
        for (int x = 0; x < kSide; ++x) g_img[y * kSide + x] = row[(x0 + x) * 2 + 1];
      }
      t2 = micros();
      fh = 2166136261u;
      for (int k = 0; k < kPix; ++k) { fh ^= g_img[k]; fh *= 16777619u; }
    }

    Serial.print("CAP i="); Serial.print(i);
    Serial.print(" avail="); Serial.print(okAvail ? 1 : 0);
    Serial.print(" hash="); Serial.print(fh, HEX);
    Serial.print(" us_capture="); Serial.print((unsigned long)(t1 - t0));
    Serial.print(" us_crop="); Serial.println((unsigned long)(t2 - t1));
    Serial.flush();
  }
  theCamera.end();
  Serial.println("#E16CAP_END"); Serial.flush();
}

// ---------------------------------------------------------------- Arm C
//
// 干渉. 単一コアなので採点とカメラは同時に走らない. 効くのはカメラドライバの
// 割り込みと DMA. 同じ合成入力を, ストリーム有無で採点して差を見る.
static void runInt(int reps, int w, int h) {
  Serial.println("#E16INT_BEGIN"); Serial.flush();
  Serial.print("reps="); Serial.println(reps);
  Serial.flush();

  makePattern(9, g_img);            // rand: 分岐成立率が中庸で代表性がある
  uint32_t ih = 2166136261u;
  for (int i = 0; i < kPix; ++i) { ih ^= g_img[i]; ih *= 16777619u; }
  Serial.print("input_hash="); Serial.println(ih, HEX);
  Serial.flush();

  for (int r = 0; r < reps; ++r) {
    const uint32_t a0 = micros();
    computeDouble(g_img, kSide, kSide);
    const uint32_t a1 = micros();
    Serial.print("INT env=quiet rep="); Serial.print(r);
    Serial.print(" us_double="); Serial.println((unsigned long)(a1 - a0));
    Serial.flush();
  }

  CamErr e1 = theCamera.begin(1, CAM_VIDEO_FPS_30, w, h, CAM_IMAGE_PIX_FMT_YUV422);
  Serial.print("camera_begin="); Serial.println((int)e1);
  Serial.flush();
  if ((int)e1 == 0) {
    for (int r = 0; r < reps; ++r) {
      const uint32_t a0 = micros();
      computeDouble(g_img, kSide, kSide);
      const uint32_t a1 = micros();
      Serial.print("INT env=stream rep="); Serial.print(r);
      Serial.print(" us_double="); Serial.println((unsigned long)(a1 - a0));
      Serial.flush();
    }
    theCamera.end();
  } else {
    Serial.println("VOID reason=camera_begin_failed_stream_arm");
  }
  Serial.println("#E16INT_END"); Serial.flush();
}

// ---------------------------------------------------------------- Arm D
//
// 締切監視. 3方式を同じ超過に当てる.
//   post  : 計算後に経過を見る. 検出はする. ただし超過ぶんだけ既に遅れている.
//   ckpt  : 行ループ内で見る. 途中で捨てて CAPTURE_FAIL を返せる.
//   hw    : ハードウェアウォッチドッグ. 割り込めるが復帰ではなくリセット.
// 超過は入力ではなく反復回数で作る (overrun 回だけ余計に採点する). 入力で
// 作ると Arm A の主張と循環するため.
static void runWdg(int trials, uint32_t budgetUs, int overrun) {
  Serial.println("#E16WDG_BEGIN"); Serial.flush();
  Serial.print("trials="); Serial.println(trials);
  Serial.print("budget_us="); Serial.println((unsigned long)budgetUs);
  Serial.print("overrun_passes="); Serial.println(overrun);
  Serial.flush();

  makePattern(9, g_img);

  // D-1: 検査そのものの値段. 同一入力を, 検査なし / 検査あり (超過しない予算)
  //      で交互に回す. 交互にするのは温度やキャッシュ状態の片寄りを避けるため.
  for (int r = 0; r < trials; ++r) {
    const uint32_t a0 = micros();
    computeDouble(g_img, kSide, kSide);
    const uint32_t a1 = micros();
    Metrics m; int ar = -1;
    const uint32_t b0 = micros();
    const bool done = computeDoubleCkpt(g_img, kSide, kSide, b0, 0xFFFFFFFFu, m, ar);
    const uint32_t b1 = micros();
    Serial.print("WDGOVH rep="); Serial.print(r);
    Serial.print(" us_plain="); Serial.print((unsigned long)(a1 - a0));
    Serial.print(" us_ckpt="); Serial.print((unsigned long)(b1 - b0));
    Serial.print(" ckpt_completed="); Serial.println(done ? 1 : 0);
    Serial.flush();
  }

  // D-2: post 方式. 予算超過を作って, 事後に検出する.
  for (int r = 0; r < trials; ++r) {
    const uint32_t t0 = micros();
    for (int k = 0; k <= overrun; ++k) computeDouble(g_img, kSide, kSide);
    const uint32_t el = micros() - t0;
    const int miss = (el > budgetUs) ? 1 : 0;
    Serial.print("WDGPOST rep="); Serial.print(r);
    Serial.print(" us_elapsed="); Serial.print((unsigned long)el);
    Serial.print(" deadline_miss="); Serial.print(miss);
    Serial.print(" us_late="); Serial.print(miss ? (unsigned long)(el - budgetUs) : 0UL);
    Serial.print(" verdict="); Serial.println(miss ? "CAPTURE_FAIL" : "ACCEPT");
    Serial.flush();
  }

  // D-3: ckpt 方式. 同じ超過に対し, 予算の時点で計算を捨てる.
  for (int r = 0; r < trials; ++r) {
    Metrics m; int ar = -1;
    const uint32_t t0 = micros();
    bool done = true;
    for (int k = 0; k <= overrun && done; ++k) done = computeDoubleCkpt(g_img, kSide, kSide, t0, budgetUs, m, ar);
    const uint32_t el = micros() - t0;
    Serial.print("WDGCKPT rep="); Serial.print(r);
    Serial.print(" us_elapsed="); Serial.print((unsigned long)el);
    Serial.print(" aborted_at_row="); Serial.print(ar);
    Serial.print(" us_over_budget="); Serial.print(el > budgetUs ? (unsigned long)(el - budgetUs) : 0UL);
    Serial.print(" verdict="); Serial.println(done ? "ACCEPT" : "CAPTURE_FAIL");
    Serial.flush();
  }
  Serial.println("#E16WDG_END"); Serial.flush();
}

// D-4: ハードウェアウォッチドッグ. 別コマンドにしてあるのは, これだけが
// 「戻ってこない」からである. 到達したかどうかはホスト側のログで判定する.
static void runWdgHw(uint32_t budgetMs, int overrun) {
  Serial.println("#E16WDGHW_BEGIN"); Serial.flush();
  Serial.print("budget_ms="); Serial.println((unsigned long)budgetMs);
  Serial.print("overrun_passes="); Serial.println(overrun);
  Serial.flush();

  makePattern(9, g_img);
  Watchdog.begin();
  Watchdog.start(budgetMs);
  Serial.println("armed=1"); Serial.flush();
  const uint32_t t0 = micros();
  for (int k = 0; k <= overrun; ++k) computeDouble(g_img, kSide, kSide);
  const uint32_t el = micros() - t0;
  Watchdog.stop();
  // ここに到達したらウォッチドッグが間に合っていない.
  Serial.print("survived=1 us_elapsed="); Serial.println((unsigned long)el);
  Serial.println("#E16WDGHW_END"); Serial.flush();
}

// ------------------------------------------------------------------- 骨組み
static bool readLine(char* out, size_t cap, uint32_t timeoutMs) {
  size_t n = 0;
  const uint32_t t0 = millis();
  while (millis() - t0 < timeoutMs) {
    if (Serial.available() <= 0) continue;
    const int c = Serial.read();
    if (c < 0) continue;
    if (c == '\n') { out[n] = 0; return true; }
    if (c == '\r') continue;
    if (n + 1 < cap) out[n++] = (char)c;
  }
  out[n] = 0;
  return false;
}

void setup() {
  Serial.begin(115200);
  Serial.setTimeout(2000);
  while (!Serial && millis() < 3000) { ; }
}

void loop() {
  static bool greeted = false;
  if (!greeted) { Serial.println("#WCET_READY"); Serial.flush(); greeted = true; }

  char line[128];
  readLine(line, sizeof(line), 1000);
  if (line[0] == 0) return;

  if (strncmp(line, "E16DBG", 6) == 0) {
    runDbg();
  } else if (strncmp(line, "E16DEP", 6) == 0) {
    int reps = 20;
    sscanf(line + 6, "%d", &reps);
    runDep(reps);
  } else if (strncmp(line, "E16CAP", 6) == 0) {
    int n = 100, w = 320, h = 240;
    sscanf(line + 6, "%d %d %d", &n, &w, &h);
    runCap(n, w, h);
  } else if (strncmp(line, "E16INT", 6) == 0) {
    int reps = 20, w = 320, h = 240;
    sscanf(line + 6, "%d %d %d", &reps, &w, &h);
    runInt(reps, w, h);
  } else if (strncmp(line, "E16WDGHW", 8) == 0) {
    int ms = 200, ov = 3;
    sscanf(line + 8, "%d %d", &ms, &ov);
    runWdgHw((uint32_t)ms, ov);
  } else if (strncmp(line, "E16WDG", 6) == 0) {
    int trials = 20, ov = 3;
    long budget = 350000;
    sscanf(line + 6, "%d %ld %d", &trials, &budget, &ov);
    runWdg(trials, (uint32_t)budget, ov);
  } else if (strncmp(line, "PING", 4) == 0) {
    Serial.println("#WCET_READY"); Serial.flush();
  }
}
