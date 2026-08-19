// QAtomic -- E17: ファイルシステム原子性の一般的性質を実機で決める.
//
// これまでに分かっていること, と分かっていないこと:
//
//   E10 (00_E8_E10_RESULTS.md §3.2) 書き込み中のウォッチドッグリセット 5 回.
//       毎回ファイルは丸ごと消え, 半端なファイルは残らなかった. n=5.
//   E13 (01_E13_E15_RESULTS.md §3)  実際のケーブル抜き 18 回. 「開けるが中身が
//       違う」レコードは 0 だったが, **18/18 でレコードと索引が食い違った**
//       (索引が指すレコードが無い 14, 索引に載らないレコードが残った 4).
//
// つまり現状で言えるのは「この2つの手続きを, この2つの故障で, 5回と18回
// 試した」までである. 原稿が必要としているのはそこではなく,
//
//   (1) 中断は書き込み窓の**どこに落ちても**同じ結果になるのか
//   (2) 生き残る長さは任意のバイト境界か, それとも量子化するのか
//   (3) rename は原子的か  = 耐久コミットの原始操作が存在するか
//   (4) E13 の 18/18 を消せる手続きが実際にあるのか
//   (5) 中断は**無関係なファイル**を壊すか, マウントを壊すか
//
// という手続き非依存の性質である. ここではウォッチドッグの発火時刻を掃引して
// 中断位置を統制し, 4 つのコミット手続きを同じ故障に当てて上を決める.
//
// ウォッチドッグは電源断ではない (E10 と同じ限界). レール電圧喪失は E13 が
// 18 回やっており, この実験はそれを置き換えない. こちらの利点は**位置を
// 指定できること**と**人手が要らないので n を桁で増やせること**であって,
// 故障の厳しさではない. 両者は別の軸なので, 結論もそう書く.
//
// コマンド:
//   E17INIT                                 全消去 + カナリア作成
//   E17SEED  <mode> <bytes> <seq>           手続きを中断なしで実行 (種まき + 位相計測)
//   E17ARM   <mode> <bytes> <seq> <delay>   delay ms 後に強制リセット. 戻らない想定
//   E17CHK   <mode> <bytes> <seq>           再起動後の判定
//   E17CAN                                  カナリアだけ検査
//   LIST
//
// mode: 0=single  1 ファイルに自己記述レコード (E13 のレコード側だけ)
//       1=twofile レコード + 別ファイルの索引 (E13 が 18/18 で壊した手続き)
//       2=rename  一時ファイルへ書いてから rename で確定
//       3=applog  1 ファイルに追記. 各レコードの末尾にコミット標識を置く

#include <Arduino.h>
#include <Flash.h>
#include <File.h>
#include <Watchdog.h>

#include <stdint.h>
#include <stdio.h>
#include <string.h>
#include <sys/statvfs.h>

static const char* kRec = "rec.bin";
static const char* kJrn = "jrn.bin";
static const char* kTmp = "tmp.bin";
static const char* kFin = "fin.bin";
static const char* kLog = "log.bin";

static const char* kRecPath = "/mnt/spif/rec.bin";
static const char* kTmpPath = "/mnt/spif/tmp.bin";
static const char* kFinPath = "/mnt/spif/fin.bin";

static const int kHdr = 16;                   // magic seq len crc
static const int kTrl = 8;                    // コミット標識: magic2 seq
static const uint32_t kMagic  = 0x31525645u;  // 'EVR1'
static const uint32_t kMagic2 = 0x31545645u;  // 'EVT1'

static const int kCanCount = 4;
static const int kCanBytes = 2048;

static const int kBufMax = 131072;            // 96 KB レコード + ヘッダが入る
static uint8_t g_buf[kBufMax];
static uint8_t g_rb[4096];

static uint32_t crc32_update(uint32_t crc, const uint8_t* d, size_t n) {
  crc = ~crc;
  for (size_t i = 0; i < n; ++i) {
    crc ^= d[i];
    for (int k = 0; k < 8; ++k) crc = (crc >> 1) ^ (0xEDB88320u & (-(int32_t)(crc & 1)));
  }
  return ~crc;
}

// 決定論的. seq だけから再生できるので, 期待値をフラッシュに置かずに済む
// (置き場所自体が壊れうる実験なので, これは要件であって好みではない).
static void fillPayload(uint8_t* p, int n, uint32_t seq) {
  uint32_t s = 2166136261u ^ (seq * 2654435761u);
  for (int i = 0; i < n; ++i) {
    s ^= s << 13; s ^= s >> 17; s ^= s << 5;
    p[i] = (uint8_t)(s & 0xFF);
  }
}

static long spifFree() {
  struct statvfs st;
  if (statvfs("/mnt/spif", &st) != 0) return -1;
  const unsigned long long bs = st.f_bsize ? st.f_bsize : st.f_frsize;
  return (long)(bs * (unsigned long long)st.f_bavail);
}

static long fileBytes(const char* name) {
  File f = Flash.open(name, FILE_READ);
  if (!f) return -1;
  long total = 0;
  while (true) {
    const int k = f.read(g_rb, sizeof(g_rb));
    if (k <= 0) break;
    total += k;
  }
  f.close();
  return total;
}

static void putHdr(uint8_t* b, uint32_t seq, uint32_t len, uint32_t crc) {
  uint32_t* h = (uint32_t*)b;
  h[0] = kMagic; h[1] = seq; h[2] = len; h[3] = crc;
}

static uint32_t rd32(const uint8_t* b) {
  return (uint32_t)b[0] | ((uint32_t)b[1] << 8) | ((uint32_t)b[2] << 16) | ((uint32_t)b[3] << 24);
}

// ------------------------------------------------------------------ カナリア
//
// 中断が「書いているファイル」だけを壊すのか, ストア全体に及ぶのかを分ける.
// 内容は seq だけから再生できるので, 期待 CRC を保存する必要がない.
static void writeCanaries() {
  for (int i = 0; i < kCanCount; ++i) {
    char nm[16]; snprintf(nm, sizeof(nm), "cn%d.bin", i);
    Flash.remove(nm);
    fillPayload(g_buf, kCanBytes, 1000u + i);
    File f = Flash.open(nm, FILE_WRITE);
    if (!f) { Serial.print("canary_write_fail="); Serial.println(i); continue; }
    f.write(g_buf, kCanBytes);
    f.close();
  }
}

static void checkCanaries() {
  int ok = 0, bad = 0, missing = 0, shortf = 0;
  for (int i = 0; i < kCanCount; ++i) {
    char nm[16]; snprintf(nm, sizeof(nm), "cn%d.bin", i);
    File f = Flash.open(nm, FILE_READ);
    if (!f) { ++missing; continue; }
    uint32_t got = 0; long total = 0;
    while (true) {
      const int k = f.read(g_rb, sizeof(g_rb));
      if (k <= 0) break;
      got = crc32_update(got, g_rb, k);
      total += k;
    }
    f.close();
    if (total != kCanBytes) { ++shortf; continue; }
    fillPayload(g_buf, kCanBytes, 1000u + i);
    if (got == crc32_update(0, g_buf, kCanBytes)) ++ok; else ++bad;
  }
  Serial.print("canary_ok="); Serial.println(ok);
  Serial.print("canary_bad="); Serial.println(bad);
  Serial.print("canary_missing="); Serial.println(missing);
  Serial.print("canary_short="); Serial.println(shortf);
  Serial.flush();
}

// ------------------------------------------------------------- コミット手続き
//
// timing!=NULL なら各位相の経過を返す. 掃引する遅延の範囲を, 推測ではなく
// 実測した位相境界から決めるため.
static void protoSingle(int nbytes, uint32_t seq, uint32_t* t) {
  fillPayload(g_buf + kHdr, nbytes, seq);
  putHdr(g_buf, seq, (uint32_t)nbytes, crc32_update(0, g_buf + kHdr, nbytes));
  const uint32_t a = micros();
  Flash.remove(kRec);
  const uint32_t b = micros();
  File f = Flash.open(kRec, FILE_WRITE);
  const uint32_t c = micros();
  if (f) { f.write(g_buf, kHdr + nbytes); }
  const uint32_t d = micros();
  if (f) f.close();
  const uint32_t e = micros();
  if (t) { t[0] = b - a; t[1] = c - b; t[2] = d - c; t[3] = e - d; t[4] = 0; }
}

static void protoTwofile(int nbytes, uint32_t seq, uint32_t* t) {
  protoSingle(nbytes, seq, t);
  const uint32_t a = micros();
  Flash.remove(kJrn);
  File j = Flash.open(kJrn, FILE_WRITE);
  if (j) {
    uint8_t b4[4];
    b4[0] = (uint8_t)seq; b4[1] = (uint8_t)(seq >> 8);
    b4[2] = (uint8_t)(seq >> 16); b4[3] = (uint8_t)(seq >> 24);
    j.write(b4, 4);
    j.close();
  }
  if (t) t[4] = micros() - a;
}

static int g_renameRc = -999;      // 最後の rename() の戻り. SEED でだけ出す.

static void protoRename(int nbytes, uint32_t seq, uint32_t* t) {
  fillPayload(g_buf + kHdr, nbytes, seq);
  putHdr(g_buf, seq, (uint32_t)nbytes, crc32_update(0, g_buf + kHdr, nbytes));
  const uint32_t a = micros();
  Flash.remove(kTmp);
  const uint32_t b = micros();
  File f = Flash.open(kTmp, FILE_WRITE);
  const uint32_t c = micros();
  if (f) { f.write(g_buf, kHdr + nbytes); }
  const uint32_t d = micros();
  if (f) f.close();
  const uint32_t e = micros();
  // POSIX rename を直接叩く. Arduino の Flash クラスは rename を出していない.
  g_renameRc = rename(kTmpPath, kFinPath);
  const uint32_t g = micros();
  if (t) { t[0] = b - a; t[1] = c - b; t[2] = d - c; t[3] = e - d; t[4] = g - e; }
  // rc の出力は手続きの外でやる. ここで print すると, 中断させたい窓の中に
  // シリアル送信 (115200 baud で 1 行あたり ms 級) が混ざり, delay の意味が
  // mode ごとにずれる.
}

static void protoApplog(int nbytes, uint32_t seq, uint32_t* t) {
  fillPayload(g_buf + kHdr, nbytes, seq);
  putHdr(g_buf, seq, (uint32_t)nbytes, crc32_update(0, g_buf + kHdr, nbytes));
  uint32_t* tr = (uint32_t*)(g_buf + kHdr + nbytes);
  tr[0] = kMagic2; tr[1] = seq;
  const uint32_t a = micros();
  File f = Flash.open(kLog, FILE_WRITE);      // FILE_WRITE は追記で開く
  const uint32_t c = micros();
  if (f) { f.write(g_buf, kHdr + nbytes + kTrl); }
  const uint32_t d = micros();
  if (f) f.close();
  const uint32_t e = micros();
  if (t) { t[0] = 0; t[1] = c - a; t[2] = d - c; t[3] = e - d; t[4] = 0; }
}

static void runProto(int mode, int nbytes, uint32_t seq, uint32_t* t) {
  if (mode == 0) protoSingle(nbytes, seq, t);
  else if (mode == 1) protoTwofile(nbytes, seq, t);
  else if (mode == 2) protoRename(nbytes, seq, t);
  else protoApplog(nbytes, seq, t);
}

// --------------------------------------------------------------------- 判定
//
// 分類の軸は原稿が問題にしているものと同じ. 最悪は「消える」ではなく
// **半端なものが正規のレコードに見える**なので, そこを分けられる形式で書く.
static void classifyRecord(const char* name, uint32_t wantSeq, const char* tag) {
  File f = Flash.open(name, FILE_READ);
  if (!f) {
    Serial.print(tag); Serial.println("=absent");
    Serial.print(tag); Serial.println("_bytes=0");
    Serial.print(tag); Serial.println("_verdict=absent");
    Serial.flush();
    return;
  }
  uint8_t hdr[kHdr];
  const int hgot = f.read(hdr, kHdr);
  if (hgot < kHdr) {
    f.close();
    Serial.print(tag); Serial.println("=present");
    Serial.print(tag); Serial.print("_bytes="); Serial.println(hgot < 0 ? 0 : hgot);
    Serial.print(tag); Serial.println("_verdict=header_short");
    Serial.flush();
    return;
  }
  const uint32_t magic = rd32(hdr);
  const uint32_t seq   = rd32(hdr + 4);
  const uint32_t len   = rd32(hdr + 8);
  const uint32_t pcrc  = rd32(hdr + 12);

  uint32_t got = 0; long pbytes = 0;
  while (true) {
    const int k = f.read(g_rb, sizeof(g_rb));
    if (k <= 0) break;
    got = crc32_update(got, g_rb, k);
    pbytes += k;
  }
  f.close();

  Serial.print(tag); Serial.println("=present");
  Serial.print(tag); Serial.print("_bytes="); Serial.println(kHdr + pbytes);
  Serial.print(tag); Serial.print("_seq="); Serial.println((unsigned long)seq);
  Serial.print(tag); Serial.print("_declared_len="); Serial.println((unsigned long)len);
  Serial.print(tag); Serial.print("_payload_bytes="); Serial.println(pbytes);

  const char* v = "valid";
  if (magic != kMagic) v = "bad_magic";
  else if ((uint32_t)pbytes < len) v = "payload_short";
  else if (got != pcrc) v = "crc_mismatch";
  Serial.print(tag); Serial.print("_verdict="); Serial.println(v);

  // 「完全なレコード」でも古い世代なら, 索引と食い違いうる. seq で分ける.
  if (strcmp(v, "valid") == 0) {
    Serial.print(tag); Serial.print("_generation=");
    if (seq == wantSeq) Serial.println("new");
    else if (seq < wantSeq) Serial.println("old");
    else Serial.println("future");
  }
  Serial.flush();
}

static void scanLog(uint32_t wantSeq) {
  const long total = fileBytes(kLog);
  Serial.print("log_bytes="); Serial.println(total);
  if (total <= 0) {
    Serial.println("log_records=0");
    Serial.println("log_last_seq=0");
    Serial.println("log_tail_bytes=0");
    Serial.println("log_mid_corrupt=0");
    Serial.println("log_verdict=absent");
    Serial.flush();
    return;
  }
  File f = Flash.open(kLog, FILE_READ);
  if (!f) { Serial.println("log_verdict=open_fail"); Serial.flush(); return; }

  long off = 0; int records = 0; uint32_t lastSeq = 0; bool stopped = false;
  while (off + kHdr <= total) {
    uint8_t hdr[kHdr];
    if (f.read(hdr, kHdr) != kHdr) { stopped = true; break; }
    const uint32_t magic = rd32(hdr);
    const uint32_t seq   = rd32(hdr + 4);
    const uint32_t len   = rd32(hdr + 8);
    const uint32_t pcrc  = rd32(hdr + 12);
    if (magic != kMagic || len == 0 || (long)(off + kHdr + len + kTrl) > total) { stopped = true; break; }

    uint32_t got = 0; uint32_t left = len; bool shortRead = false;
    while (left > 0) {
      const int want = (left > sizeof(g_rb)) ? (int)sizeof(g_rb) : (int)left;
      const int k = f.read(g_rb, want);
      if (k <= 0) { shortRead = true; break; }
      got = crc32_update(got, g_rb, k);
      left -= k;
    }
    if (shortRead || got != pcrc) { stopped = true; break; }

    uint8_t trl[kTrl];
    if (f.read(trl, kTrl) != kTrl) { stopped = true; break; }
    if (rd32(trl) != kMagic2 || rd32(trl + 4) != seq) { stopped = true; break; }

    ++records; lastSeq = seq;
    off += kHdr + len + kTrl;
  }

  // 走査が止まった後ろに, さらにコミット済みレコードの痕跡があるか.
  // あれば「途中が壊れて後ろが生きている」= 追記ログとして最悪の形.
  int laterMagic = 0;
  if (stopped) {
    const long scanned = off;
    File g = Flash.open(kLog, FILE_READ);
    if (g) {
      long pos = 0;                       // 次に読むチャンクの先頭バイト位置
      uint8_t win[4] = {0, 0, 0, 0};      // チャンク境界をまたぐ 4 バイト窓
      int filled = 0;
      while (!laterMagic) {
        const int k = g.read(g_rb, sizeof(g_rb));
        if (k <= 0) break;
        for (int i = 0; i < k; ++i) {
          win[0] = win[1]; win[1] = win[2]; win[2] = win[3]; win[3] = g_rb[i];
          if (filled < 4) ++filled;
          const long winStart = pos + i - 3;      // win[0] のファイル内位置
          if (filled == 4 && winStart >= scanned + kHdr) {
            if (rd32(win) == kMagic2 || rd32(win) == kMagic) { laterMagic = 1; break; }
          }
        }
        pos += k;
      }
      g.close();
    }
  }
  f.close();

  Serial.print("log_records="); Serial.println(records);
  Serial.print("log_last_seq="); Serial.println((unsigned long)lastSeq);
  Serial.print("log_scanned_bytes="); Serial.println(off);
  Serial.print("log_tail_bytes="); Serial.println(total - off);
  Serial.print("log_mid_corrupt="); Serial.println(laterMagic);
  Serial.print("log_generation=");
  if (lastSeq == wantSeq) Serial.println("new");
  else if (lastSeq < wantSeq) Serial.println("old");
  else Serial.println("future");
  Serial.println("log_verdict=scanned");
  Serial.flush();
}

static void runChk(int mode, int nbytes, uint32_t seq) {
  Serial.println("#E17CHK_BEGIN"); Serial.flush();
  Serial.print("mode="); Serial.println(mode);
  Serial.print("bytes="); Serial.println(nbytes);
  Serial.print("want_seq="); Serial.println((unsigned long)seq);
  const long fr = spifFree();
  Serial.print("fs_mounted="); Serial.println(fr >= 0 ? 1 : 0);
  Serial.print("spif_free="); Serial.println(fr);
  Serial.flush();

  if (mode == 0 || mode == 1) {
    classifyRecord(kRec, seq, "rec");
  }
  if (mode == 1) {
    File j = Flash.open(kJrn, FILE_READ);
    if (!j) {
      Serial.println("jrn=absent");
      Serial.println("jrn_seq=0");
    } else {
      uint8_t b[4] = {0, 0, 0, 0};
      const int k = j.read(b, 4);
      j.close();
      Serial.print("jrn="); Serial.println(k == 4 ? "present" : "short");
      Serial.print("jrn_seq="); Serial.println((unsigned long)(k == 4 ? rd32(b) : 0));
    }
    Serial.flush();
  }
  if (mode == 2) {
    Serial.print("tmp_bytes="); Serial.println(fileBytes(kTmp));
    classifyRecord(kFin, seq, "fin");
  }
  if (mode == 3) {
    scanLog(seq);
  }

  checkCanaries();
  Serial.println("#E17CHK_END"); Serial.flush();
}

// ------------------------------------------------------------------ コマンド
static void runInit() {
  Serial.println("#E17INIT_BEGIN"); Serial.flush();
  Flash.remove(kRec); Flash.remove(kJrn); Flash.remove(kTmp);
  Flash.remove(kFin); Flash.remove(kLog);
  writeCanaries();
  checkCanaries();
  Serial.print("spif_free="); Serial.println(spifFree());
  Serial.println("#E17INIT_END"); Serial.flush();
}

static void runSeed(int mode, int nbytes, uint32_t seq) {
  Serial.println("#E17SEED_BEGIN"); Serial.flush();
  Serial.print("mode="); Serial.println(mode);
  Serial.print("bytes="); Serial.println(nbytes);
  Serial.print("seq="); Serial.println((unsigned long)seq);
  uint32_t t[5] = {0, 0, 0, 0, 0};
  const uint32_t a = micros();
  runProto(mode, nbytes, seq, t);
  const uint32_t tot = micros() - a;
  Serial.print("us_remove="); Serial.println((unsigned long)t[0]);
  Serial.print("us_open=");   Serial.println((unsigned long)t[1]);
  Serial.print("us_write=");  Serial.println((unsigned long)t[2]);
  Serial.print("us_close=");  Serial.println((unsigned long)t[3]);
  Serial.print("us_commit="); Serial.println((unsigned long)t[4]);
  if (mode == 2) { Serial.print("rename_rc="); Serial.println(g_renameRc); }
  Serial.print("us_total=");  Serial.println((unsigned long)tot);
  Serial.print("spif_free="); Serial.println(spifFree());
  Serial.println("#E17SEED_END"); Serial.flush();
}

// 遅延を指定してリセットさせる. 戻ってこないのが正常.
static void runArm(int mode, int nbytes, uint32_t seq, uint32_t delayMs) {
  Serial.println("#E17ARM_BEGIN"); Serial.flush();
  Serial.print("mode="); Serial.println(mode);
  Serial.print("bytes="); Serial.println(nbytes);
  Serial.print("seq="); Serial.println((unsigned long)seq);
  Serial.print("delay_ms="); Serial.println((unsigned long)delayMs);
  Serial.flush();

  // ペイロード生成はウォッチドッグの外でやる. 中断させたいのは書き込みであって
  // 乱数生成ではない. これを中に入れると delay の意味が手続きごとにずれる.
  fillPayload(g_buf + kHdr, nbytes, seq);

  // armed=1 を先に出し切ってからウォッチドッグを起動する. 逆順にすると
  // delay=1..2 ms の試行でこの 1 行の送信中にリセットが落ち, ホストからは
  // 「撃ったのか撃っていないのか」が区別できなくなる.
  Watchdog.begin();
  Serial.println("armed=1"); Serial.flush();
  Watchdog.start(delayMs);

  uint32_t t[5] = {0, 0, 0, 0, 0};
  const uint32_t a = micros();
  runProto(mode, nbytes, seq, t);
  const uint32_t tot = micros() - a;

  Watchdog.stop();
  // ここに来たのは中断が間に合わなかったということ. 掃引の外側に落ちた試行を
  // 「中断された」と数えないために, 明示的に出す.
  Serial.print("survived=1 us_total="); Serial.println((unsigned long)tot);
  Serial.println("#E17ARM_END"); Serial.flush();
}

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
  Flash.begin();
}

void loop() {
  static bool greeted = false;
  if (!greeted) { Serial.println("#ATOMIC_READY"); Serial.flush(); greeted = true; }

  char line[128];
  readLine(line, sizeof(line), 1000);
  if (line[0] == 0) return;

  if (strncmp(line, "E17INIT", 7) == 0) {
    runInit();
  } else if (strncmp(line, "E17SEED", 7) == 0) {
    int mode = 0, nb = 1024; long seq = 1;
    sscanf(line + 7, "%d %d %ld", &mode, &nb, &seq);
    if (nb > kBufMax - kHdr - kTrl) nb = kBufMax - kHdr - kTrl;
    runSeed(mode, nb, (uint32_t)seq);
  } else if (strncmp(line, "E17ARM", 6) == 0) {
    int mode = 0, nb = 1024, dl = 10; long seq = 1;
    sscanf(line + 6, "%d %d %ld %d", &mode, &nb, &seq, &dl);
    if (nb > kBufMax - kHdr - kTrl) nb = kBufMax - kHdr - kTrl;
    runArm(mode, nb, (uint32_t)seq, (uint32_t)dl);
  } else if (strncmp(line, "E17CHK", 6) == 0) {
    int mode = 0, nb = 1024; long seq = 1;
    sscanf(line + 6, "%d %d %ld", &mode, &nb, &seq);
    runChk(mode, nb, (uint32_t)seq);
  } else if (strncmp(line, "E17CAN", 6) == 0) {
    Serial.println("#E17CAN_BEGIN"); Serial.flush();
    checkCanaries();
    Serial.println("#E17CAN_END"); Serial.flush();
  } else if (strncmp(line, "LIST", 4) == 0) {
    Serial.print("spif_free="); Serial.println(spifFree());
    Serial.flush();
  }
}
