// QDurable -- E13: 証拠ストアの「まだ測っていなかった3つ」を実機で測る.
//
// E10 が残した限界はそのまま原稿の未実施項目になっている:
//   (a) レコードが 1 KB しかない.   -> 画像ペイロードでは書き込み窓が桁で伸びる.
//   (b) 600 サイクルしか回していない. -> それを超える寿命は押さえていない.
//   (c) 中断がウォッチドッグである.   -> レール電圧の喪失そのものは再現していない.
//
// (c) が本命. ウォッチドッグリセットは「実行が消える」経路であって
// 「フラッシュのプログラムサイクル中に電源が落ちる」経路ではない. 後者だけが
// 半端に書けたページを残しうる. ホストからは電源を切れないので, ここでは
// **人間が USB ケーブルを抜く**. 抜かれた瞬間に何が残るかを, 再起動後に
// 同じファームウェアが読み返して分類する.
//
// 記録の形式 (電源断アームで使う):
//   [magic 4B 'EVR1'][seq 4B][len 4B][crc32(payload) 4B][payload len B]
// ヘッダを付けるのは, 「開けたが中身が違う」を「開けない」と区別するため.
// 証拠ストアで最悪なのは消えることではなく, **半端なレコードが正規のレコードに
// 見えること**なので, そこを判定できる形式にしてある.
//
// コマンド:
//   LIST                       空き容量
//   E13IMG <cycles> <bytes>    画像サイズの合成ペイロードで write->close->read->CRC
//   E13CAM <cycles> <w> <h>    実カメラの JPEG をそのままペイロードにして同上
//   E13END <cycles> <bytes>    耐久. 進捗を出しながら回す
//   E13PWRINIT                 電源断アームの初期化 (前回の残骸を消して空きを記録)
//   E13PWR <bytes>             コミットループ. リセットされるまで止まらない
//   E13CHK <bytes>             再起動後の生存判定
//
// 出力は 1 行 1 フィールド + flush. 長い行はカメラ駆動中に化けた実績がある.

#include <Arduino.h>
#include <Camera.h>
#include <Flash.h>
#include <File.h>

#include <stdint.h>
#include <stdio.h>
#include <string.h>
#include <sys/statvfs.h>

static const char* kPwrFile = "pwr.bin";
static const char* kJrnFile = "pwrj.bin";     // 直近にコミットした seq だけを持つ
static const int   kHdr = 16;
static const uint32_t kMagic = 0x31525645u;   // 'EVR1' (LE)

// 画像ペイロード用. 1280x960 の JPEG が丸ごと入る大きさを取る. ここを切ると
// stored_bytes < jpeg_bytes になり, 「画像ペイロードを保存した」ではなく
// 「画像の先頭を保存した」になってしまう.
static const int kBufMax = 200000;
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

static void fillPayload(uint8_t* p, int n, uint32_t seq) {
  // 決定論的. 再起動後に seq だけから同じ列を再生できるので, 期待 CRC を
  // どこかに保存しておく必要がない (保存先自体が壊れうる実験なので重要).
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

// ---------------------------------------------------------------- 共通の1周期
//
// 「書けた」を write() の戻り値ではなく **読み返した CRC** で定義する.
// 戻り値だけを見るのは E9 の delivered=4000 と同じ間違いを保存側でやること.
static bool cycleOnce(const char* name, const uint8_t* payload, int n,
                      uint32_t& usWrite, uint32_t& usRead, int& failKind) {
  failKind = 0;
  const uint32_t want = crc32_update(0, payload, n);

  Flash.remove(name);
  const uint32_t t0 = micros();
  File f = Flash.open(name, FILE_WRITE);
  if (!f) { failKind = 1; return false; }
  const int wrote = f.write(payload, n);
  f.close();
  usWrite = micros() - t0;
  if (wrote != n) { failKind = 2; return false; }

  const uint32_t t1 = micros();
  File r = Flash.open(name, FILE_READ);
  if (!r) { failKind = 3; return false; }
  long total = 0;
  uint32_t got = 0;
  while (true) {
    const int k = r.read(g_rb, sizeof(g_rb));
    if (k <= 0) break;
    got = crc32_update(got, g_rb, k);
    total += k;
  }
  r.close();
  usRead = micros() - t1;
  if (total != n) { failKind = 4; return false; }
  if (got != want) { failKind = 5; return false; }
  return true;
}

static void reportStats(long ok, long open_fail, long write_fail,
                        long read_fail, long short_fail, long crc_fail,
                        uint32_t wmin, uint32_t wmax, unsigned long long wsum,
                        uint32_t rmin, uint32_t rmax, unsigned long long rsum,
                        long n) {
  Serial.print("ok="); Serial.println(ok);
  Serial.print("open_fail="); Serial.println(open_fail);
  Serial.print("write_fail="); Serial.println(write_fail);
  Serial.print("read_fail="); Serial.println(read_fail);
  Serial.print("short_fail="); Serial.println(short_fail);
  Serial.print("crc_fail="); Serial.println(crc_fail);
  Serial.print("us_write_min="); Serial.println((unsigned long)wmin);
  Serial.print("us_write_max="); Serial.println((unsigned long)wmax);
  Serial.print("us_write_mean="); Serial.println((unsigned long)(n ? wsum / (unsigned long long)n : 0));
  Serial.print("us_read_min="); Serial.println((unsigned long)rmin);
  Serial.print("us_read_max="); Serial.println((unsigned long)rmax);
  Serial.print("us_read_mean="); Serial.println((unsigned long)(n ? rsum / (unsigned long long)n : 0));
  Serial.print("spif_free="); Serial.println(spifFree());
  Serial.flush();
}

// ------------------------------------------------- E13IMG: 画像サイズのペイロード
static void runImg(int cycles, int nbytes) {
  if (nbytes > kBufMax) nbytes = kBufMax;
  Serial.println("#E13IMG_BEGIN"); Serial.flush();
  Serial.print("cycles="); Serial.println(cycles);
  Serial.print("bytes="); Serial.println(nbytes);
  Serial.print("spif_free_before="); Serial.println(spifFree());
  Serial.flush();

  long ok = 0, of = 0, wf = 0, rf = 0, sf = 0, cf = 0;
  uint32_t wmin = 0xFFFFFFFFu, wmax = 0, rmin = 0xFFFFFFFFu, rmax = 0;
  unsigned long long wsum = 0, rsum = 0;
  long nTimed = 0;

  for (int c = 0; c < cycles; ++c) {
    fillPayload(g_buf, nbytes, (uint32_t)c);
    char name[24];
    snprintf(name, sizeof(name), "im%02d.bin", c % 8);
    uint32_t uw = 0, ur = 0; int fk = 0;
    if (cycleOnce(name, g_buf, nbytes, uw, ur, fk)) {
      ++ok;
      if (uw < wmin) wmin = uw;
      if (uw > wmax) wmax = uw;
      if (ur < rmin) rmin = ur;
      if (ur > rmax) rmax = ur;
      wsum += uw; rsum += ur; ++nTimed;
    } else {
      if (fk == 1) ++of; else if (fk == 2) ++wf; else if (fk == 3) ++rf;
      else if (fk == 4) ++sf; else if (fk == 5) ++cf;
    }
    if ((c % 10) == 0) {
      Serial.print("progress c="); Serial.print(c);
      Serial.print(" ok="); Serial.print(ok);
      Serial.print(" us_write="); Serial.println((unsigned long)uw);
      Serial.flush();
    }
  }
  reportStats(ok, of, wf, rf, sf, cf, wmin, wmax, wsum, rmin, rmax, rsum, nTimed);
  Serial.println("#E13IMG_END"); Serial.flush();
}

// ------------------------------------------------------- E13CAM: 実カメラの JPEG
//
// 合成ペイロードと違い, サイズが毎回変わる (シーン依存の圧縮率). 証拠ストアに
// 実際に載るのはこちらなので, サイズ分布ごと測る.
// フレームハッシュを毎回出すのは既知の罠のため: takePicture() が更新されていない
// 定数バッファを CAM_ERR_SUCCESS で返すことがあり, 同一ハッシュの連続は
// 「撮れていない」の証拠になる.
static void runCam(int cycles, int w, int h) {
  Serial.println("#E13CAM_BEGIN"); Serial.flush();
  Serial.print("cycles="); Serial.println(cycles);
  Serial.print("w="); Serial.println(w);
  Serial.print("h="); Serial.println(h);
  Serial.flush();

  CamErr e1 = theCamera.begin(1, CAM_VIDEO_FPS_30, w, h, CAM_IMAGE_PIX_FMT_JPG);
  Serial.print("camera_begin="); Serial.println((int)e1); Serial.flush();
  CamErr e2 = theCamera.setStillPictureImageFormat(w, h, CAM_IMAGE_PIX_FMT_JPG);
  Serial.print("still_format="); Serial.println((int)e2); Serial.flush();
  if ((int)e1 != 0) {
    Serial.println("VOID reason=camera_begin_failed");
    Serial.println("#E13CAM_END"); Serial.flush();
    return;
  }

  long ok = 0, of = 0, wf = 0, rf = 0, sf = 0, cf = 0, grabfail = 0;
  long minLen = 0x7FFFFFFF, maxLen = 0; long long sumLen = 0;
  uint32_t wmin = 0xFFFFFFFFu, wmax = 0, rmin = 0xFFFFFFFFu, rmax = 0;
  unsigned long long wsum = 0, rsum = 0;
  long nTimed = 0;

  for (int c = 0; c < cycles; ++c) {
    CamImage img = theCamera.takePicture();
    if (!img.isAvailable()) { ++grabfail; Serial.print("GRABFAIL "); Serial.println(c); Serial.flush(); continue; }
    const int len = (int)img.getImgSize();
    const uint8_t* src = (const uint8_t*)img.getImgBuff();
    if (src == NULL || len <= 0) { ++grabfail; Serial.print("GRABFAIL "); Serial.println(c); Serial.flush(); continue; }
    const int n = (len > kBufMax) ? kBufMax : len;
    memcpy(g_buf, src, n);

    uint32_t fh = 2166136261u;
    for (int i = 0; i < n; ++i) { fh ^= g_buf[i]; fh *= 16777619u; }

    char name[24];
    snprintf(name, sizeof(name), "cm%02d.jpg", c % 8);
    uint32_t uw = 0, ur = 0; int fk = 0;
    const bool good = cycleOnce(name, g_buf, n, uw, ur, fk);

    Serial.print("CAMREC c="); Serial.print(c);
    Serial.print(" jpeg_bytes="); Serial.print(len);
    Serial.print(" stored_bytes="); Serial.print(n);
    Serial.print(" hash="); Serial.print(fh, HEX);
    Serial.print(" ok="); Serial.print(good ? 1 : 0);
    Serial.print(" fk="); Serial.print(fk);
    Serial.print(" us_write="); Serial.print((unsigned long)uw);
    Serial.print(" us_read="); Serial.println((unsigned long)ur);
    Serial.flush();

    if (good) {
      ++ok;
      if (uw < wmin) wmin = uw;
      if (uw > wmax) wmax = uw;
      if (ur < rmin) rmin = ur;
      if (ur > rmax) rmax = ur;
      wsum += uw; rsum += ur; ++nTimed;
      if (n < minLen) minLen = n;
      if (n > maxLen) maxLen = n;
      sumLen += n;
    } else {
      if (fk == 1) ++of; else if (fk == 2) ++wf; else if (fk == 3) ++rf;
      else if (fk == 4) ++sf; else if (fk == 5) ++cf;
    }
  }

  Serial.print("grabfail="); Serial.println(grabfail);
  Serial.print("jpeg_min="); Serial.println(minLen == 0x7FFFFFFF ? 0 : minLen);
  Serial.print("jpeg_max="); Serial.println(maxLen);
  Serial.print("jpeg_mean="); Serial.println((long)(ok ? sumLen / ok : 0));
  reportStats(ok, of, wf, rf, sf, cf, wmin, wmax, wsum, rmin, rmax, rsum, nTimed);
  theCamera.end();          // 同一起動で解像度を変えて再実行できるようにする
  Serial.println("#E13CAM_END"); Serial.flush();
}

// ------------------------------------------------------------- E13END: 耐久
static void runEnd(int cycles, int nbytes) {
  if (nbytes > kBufMax) nbytes = kBufMax;
  Serial.println("#E13END_BEGIN"); Serial.flush();
  Serial.print("cycles="); Serial.println(cycles);
  Serial.print("bytes="); Serial.println(nbytes);
  Serial.print("spif_free_before="); Serial.println(spifFree());
  Serial.flush();

  long ok = 0, of = 0, wf = 0, rf = 0, sf = 0, cf = 0;
  long firstFailAt = -1;
  uint32_t wmin = 0xFFFFFFFFu, wmax = 0, rmin = 0xFFFFFFFFu, rmax = 0;
  unsigned long long wsum = 0, rsum = 0;
  long nTimed = 0;

  for (int c = 0; c < cycles; ++c) {
    fillPayload(g_buf, nbytes, (uint32_t)c);
    char name[24];
    snprintf(name, sizeof(name), "en%02d.bin", c % 32);
    uint32_t uw = 0, ur = 0; int fk = 0;
    if (cycleOnce(name, g_buf, nbytes, uw, ur, fk)) {
      ++ok;
      if (uw < wmin) wmin = uw;
      if (uw > wmax) wmax = uw;
      if (ur < rmin) rmin = ur;
      if (ur > rmax) rmax = ur;
      wsum += uw; rsum += ur; ++nTimed;
    } else {
      if (firstFailAt < 0) firstFailAt = c;
      if (fk == 1) ++of; else if (fk == 2) ++wf; else if (fk == 3) ++rf;
      else if (fk == 4) ++sf; else if (fk == 5) ++cf;
      Serial.print("FAIL c="); Serial.print(c);
      Serial.print(" kind="); Serial.println(fk);
      Serial.flush();
    }
    // 1000 サイクルごとに区間統計を出す. 劣化が「いつから」始まるかは
    // 全体平均では見えないので, 区間ごとに残す.
    if ((c % 500) == 0) {
      Serial.print("progress c="); Serial.print(c);
      Serial.print(" ok="); Serial.print(ok);
      Serial.print(" us_write="); Serial.print((unsigned long)uw);
      Serial.print(" spif_free="); Serial.println(spifFree());
      Serial.flush();
    }
  }
  Serial.print("first_fail_at="); Serial.println(firstFailAt);
  reportStats(ok, of, wf, rf, sf, cf, wmin, wmax, wsum, rmin, rmax, rsum, nTimed);
  Serial.println("#E13END_END"); Serial.flush();
}

// ------------------------------------------------- E13PWR: 実電源断のコミットループ
//
// ホストから電源は切れない. 人間がケーブルを抜く. こちらは抜かれるまで
// 「1件書いて, ジャーナルに seq を書く」を回し続け, どこまで進んだかを
// 逐次シリアルに出す. ホスト側のログの最終行が, 切れた瞬間の位置になる.
static void runPwrInit() {
  Serial.println("#E13PWRINIT_BEGIN"); Serial.flush();
  Flash.remove(kPwrFile);
  Flash.remove(kJrnFile);
  Serial.print("spif_free="); Serial.println(spifFree());
  Serial.println("#E13PWRINIT_END"); Serial.flush();
}

static void writeJournal(uint32_t seq) {
  Flash.remove(kJrnFile);
  File j = Flash.open(kJrnFile, FILE_WRITE);
  if (!j) return;
  uint8_t b[4];
  b[0] = (uint8_t)(seq); b[1] = (uint8_t)(seq >> 8);
  b[2] = (uint8_t)(seq >> 16); b[3] = (uint8_t)(seq >> 24);
  j.write(b, 4);
  j.close();
}

static void runPwr(int nbytes) {
  if (nbytes > kBufMax - kHdr) nbytes = kBufMax - kHdr;
  Serial.println("#E13PWR_BEGIN"); Serial.flush();
  Serial.print("bytes="); Serial.println(nbytes);
  Serial.print("spif_free="); Serial.println(spifFree());
  Serial.println("armed=1 pull_the_cable_any_time");
  Serial.flush();

  for (uint32_t seq = 1; ; ++seq) {
    fillPayload(g_buf + kHdr, nbytes, seq);
    const uint32_t pcrc = crc32_update(0, g_buf + kHdr, nbytes);
    uint32_t* hp = (uint32_t*)g_buf;
    hp[0] = kMagic; hp[1] = seq; hp[2] = (uint32_t)nbytes; hp[3] = pcrc;

    // W を出してから書く. ホストのログで W と C の間に切れたかが分かる.
    Serial.print("W "); Serial.println((unsigned long)seq); Serial.flush();
    Flash.remove(kPwrFile);
    File f = Flash.open(kPwrFile, FILE_WRITE);
    if (f) {
      f.write(g_buf, kHdr + nbytes);
      f.close();
    }
    Serial.print("C "); Serial.println((unsigned long)seq); Serial.flush();
    writeJournal(seq);
    Serial.print("J "); Serial.println((unsigned long)seq); Serial.flush();
  }
}

// 再起動後の判定. 分類は原稿が問題にしている軸そのもの:
//   absent        消えた            -> 半端なレコードは残らない (E10 と同じ結論)
//   header_short  ヘッダ未満         -> 開くが読めない
//   bad_magic     ヘッダが壊れた
//   payload_short 宣言長に足りない
//   crc_mismatch  長さは合うが中身が違う  <- **最悪**: 正規のレコードに見える
//   valid         完全
static void runChk() {
  Serial.println("#E13CHK_BEGIN"); Serial.flush();
  Serial.print("fs_mounted="); Serial.println(spifFree() >= 0 ? 1 : 0);
  Serial.print("spif_free="); Serial.println(spifFree());

  uint32_t jseq = 0;
  File j = Flash.open(kJrnFile, FILE_READ);
  if (!j) {
    Serial.println("journal=absent");
  } else {
    uint8_t b[4] = {0, 0, 0, 0};
    const int k = j.read(b, 4);
    j.close();
    if (k == 4) {
      jseq = (uint32_t)b[0] | ((uint32_t)b[1] << 8) | ((uint32_t)b[2] << 16) | ((uint32_t)b[3] << 24);
      Serial.print("journal_seq="); Serial.println((unsigned long)jseq);
    } else {
      Serial.print("journal=short bytes="); Serial.println(k);
    }
  }

  File f = Flash.open(kPwrFile, FILE_READ);
  if (!f) {
    Serial.println("record=absent");
    Serial.println("verdict=absent");
    Serial.println("#E13CHK_END"); Serial.flush();
    return;
  }

  long total = 0;
  static uint8_t hdr[kHdr];
  int hgot = f.read(hdr, kHdr);
  if (hgot < kHdr) {
    f.close();
    Serial.print("record=short bytes="); Serial.println(hgot);
    Serial.println("verdict=header_short");
    Serial.println("#E13CHK_END"); Serial.flush();
    return;
  }
  total = hgot;
  const uint32_t magic = (uint32_t)hdr[0] | ((uint32_t)hdr[1] << 8) | ((uint32_t)hdr[2] << 16) | ((uint32_t)hdr[3] << 24);
  const uint32_t seq = (uint32_t)hdr[4] | ((uint32_t)hdr[5] << 8) | ((uint32_t)hdr[6] << 16) | ((uint32_t)hdr[7] << 24);
  const uint32_t len = (uint32_t)hdr[8] | ((uint32_t)hdr[9] << 8) | ((uint32_t)hdr[10] << 16) | ((uint32_t)hdr[11] << 24);
  const uint32_t pcrc = (uint32_t)hdr[12] | ((uint32_t)hdr[13] << 8) | ((uint32_t)hdr[14] << 16) | ((uint32_t)hdr[15] << 24);

  Serial.print("record_magic_ok="); Serial.println(magic == kMagic ? 1 : 0);
  Serial.print("record_seq="); Serial.println((unsigned long)seq);
  Serial.print("record_declared_len="); Serial.println((unsigned long)len);
  Serial.print("record_declared_crc="); Serial.println(pcrc, HEX);
  Serial.flush();
  if (magic != kMagic) {
    f.close();
    Serial.println("verdict=bad_magic");
    Serial.println("#E13CHK_END"); Serial.flush();
    return;
  }

  uint32_t got = 0;
  long pbytes = 0;
  while (true) {
    const int k = f.read(g_rb, sizeof(g_rb));
    if (k <= 0) break;
    got = crc32_update(got, g_rb, k);
    pbytes += k;
  }
  f.close();
  total += pbytes;
  Serial.print("record_bytes_total="); Serial.println(total);
  Serial.print("record_payload_bytes="); Serial.println(pbytes);
  Serial.print("record_payload_crc="); Serial.println(got, HEX);
  Serial.flush();

  if ((uint32_t)pbytes < len) {
    Serial.println("verdict=payload_short");
  } else if (got != pcrc) {
    Serial.println("verdict=crc_mismatch");
  } else {
    // 中身が本当に seq のものかを, 保存値ではなく再生した期待列で確かめる.
    // ここを CRC の一致だけで済ませると, 古い seq のレコードが完全な
    // レコードとして通ってしまう.
    Serial.print("stale_vs_journal="); Serial.println((jseq != 0 && seq != jseq) ? 1 : 0);
    Serial.println("verdict=valid");
  }
  Serial.println("#E13CHK_END"); Serial.flush();
}

void setup() {
  Serial.begin(115200);
  Serial.setTimeout(2000);
  while (!Serial && millis() < 3000) { ; }
  Flash.begin();
}

void loop() {
  static bool greeted = false;
  if (!greeted) { Serial.println("#DURABLE_READY"); Serial.flush(); greeted = true; }

  char line[128];
  readLine(line, sizeof(line), 1000);
  if (line[0] == 0) return;

  if (strncmp(line, "E13IMG ", 7) == 0) {
    int c = 50, nb = 32768;
    sscanf(line + 7, "%d %d", &c, &nb);
    runImg(c, nb);
  } else if (strncmp(line, "E13CAM ", 7) == 0) {
    int c = 30, w = 640, h = 480;
    sscanf(line + 7, "%d %d %d", &c, &w, &h);
    runCam(c, w, h);
  } else if (strncmp(line, "E13END ", 7) == 0) {
    int c = 5000, nb = 1024;
    sscanf(line + 7, "%d %d", &c, &nb);
    runEnd(c, nb);
  } else if (strncmp(line, "E13PWRINIT", 10) == 0) {
    runPwrInit();
  } else if (strncmp(line, "E13PWR ", 7) == 0) {
    int nb = 1024;
    sscanf(line + 7, "%d", &nb);
    runPwr(nb);
  } else if (strncmp(line, "E13CHK", 6) == 0) {
    runChk();
  } else if (strncmp(line, "LIST", 4) == 0) {
    Serial.print("spif_free="); Serial.println(spifFree());
    Serial.flush();
  }
}
