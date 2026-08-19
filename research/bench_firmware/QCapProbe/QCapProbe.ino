// QCapProbe -- 実機の「予算」を測る事前プローブ.
//
// これから機上推論 (E8) / 実通信 (E9) / 保存耐久 (E10) をやるにあたって,
// 設計の前提になる数値を推測ではなく実機から取る:
//
//   1. 実際に確保できる連続 SRAM は何バイトか (データシートの 1.5 MB ではなく)
//   2. SPI-Flash (/mnt/spif) の総容量と空き -- 重みをここに置けるか
//   3. microSD (/mnt/sd0) が刺さっているか, 空きはいくらか
//   4. 各ストレージの実測 write 帯域 (耐久試験の試行数を決めるのに要る)
//
// 出力規約は QRecapture3 と同じ: 1行1フィールド + flush.

#include <Arduino.h>
#include <Flash.h>
#include <SDHCI.h>
#include <File.h>

#include <stdio.h>
#include <string.h>
#include <sys/statvfs.h>
#include <malloc.h>

SDClass SD;

static void kv(const char* k, long long v) {
  Serial.print(k); Serial.print("="); Serial.println((long)v); Serial.flush();
}

static void kvs(const char* k, const char* v) {
  Serial.print(k); Serial.print("="); Serial.println(v); Serial.flush();
}

// 連続で malloc できる最大バイト数を二分探索で当てる.
// free heap の合計は断片化を隠す. 推論の作業領域は「連続」で要るので実測する.
static size_t largestContiguous() {
  size_t lo = 0, hi = 2u * 1024u * 1024u;
  while (lo + 1024 < hi) {
    const size_t mid = lo + (hi - lo) / 2;
    void* p = malloc(mid);
    if (p) { free(p); lo = mid; } else { hi = mid; }
  }
  return lo;
}

static void reportFs(const char* tag, const char* path) {
  struct statvfs st;
  if (statvfs(path, &st) != 0) {
    Serial.print(tag); Serial.println("_present=0"); Serial.flush();
    return;
  }
  Serial.print(tag); Serial.println("_present=1"); Serial.flush();
  const unsigned long long bs = st.f_bsize ? st.f_bsize : st.f_frsize;
  Serial.print(tag); Serial.print("_bsize="); Serial.println((long)bs); Serial.flush();
  Serial.print(tag); Serial.print("_total="); Serial.println((long)(bs * (unsigned long long)st.f_blocks)); Serial.flush();
  Serial.print(tag); Serial.print("_free=");  Serial.println((long)(bs * (unsigned long long)st.f_bavail)); Serial.flush();
}

// 実測 write 帯域. chunk バイトを n 回書いて fsync まで含めた時間を出す.
static void writeBench(const char* tag, StorageClass& fs, const char* fname,
                       int chunk, int n) {
  static uint8_t buf[4096];
  for (int i = 0; i < chunk && i < 4096; ++i) buf[i] = (uint8_t)(i * 31 + 7);

  fs.remove(fname);
  const uint32_t t0 = micros();
  File f = fs.open(fname, FILE_WRITE);
  if (!f) {
    Serial.print(tag); Serial.println("_bench=open_failed"); Serial.flush();
    return;
  }
  const uint32_t t1 = micros();
  for (int i = 0; i < n; ++i) f.write(buf, chunk);
  const uint32_t t2 = micros();
  f.close();
  const uint32_t t3 = micros();

  Serial.print(tag); Serial.print("_us_open=");  Serial.println((unsigned long)(t1 - t0)); Serial.flush();
  Serial.print(tag); Serial.print("_us_write="); Serial.println((unsigned long)(t2 - t1)); Serial.flush();
  Serial.print(tag); Serial.print("_us_close="); Serial.println((unsigned long)(t3 - t2)); Serial.flush();
  Serial.print(tag); Serial.print("_bytes=");    Serial.println((long)chunk * n); Serial.flush();

  // 読み戻して一致を見る. 「書けた」を open の成否だけで判定しない.
  File r = fs.open(fname, FILE_READ);
  int mismatch = 0, readBack = 0;
  if (r) {
    static uint8_t rb[4096];
    for (int i = 0; i < n; ++i) {
      const int got = r.read(rb, chunk);
      if (got != chunk) { mismatch = -1; break; }
      readBack += got;
      if (memcmp(rb, buf, chunk) != 0) ++mismatch;
    }
    r.close();
  } else {
    mismatch = -2;
  }
  Serial.print(tag); Serial.print("_readback_bytes="); Serial.println((long)readBack); Serial.flush();
  Serial.print(tag); Serial.print("_mismatch=");       Serial.println((long)mismatch); Serial.flush();
  fs.remove(fname);
}

static void runProbe() {
  Serial.println("#CAPPROBE_BEGIN"); Serial.flush();

  struct mallinfo mi = mallinfo();
  kv("heap_arena", mi.arena);
  kv("heap_uordblks", mi.uordblks);
  kv("heap_fordblks", mi.fordblks);
  kv("largest_contiguous", (long long)largestContiguous());

  // --- SPI-Flash ---
  Flash.begin();
  reportFs("spif", "/mnt/spif");

  // --- microSD ---
  const bool sdok = SD.begin();
  kv("sd_begin", sdok ? 1 : 0);
  if (sdok) reportFs("sd", "/mnt/sd0");

  // --- write bench ---
  writeBench("spif", Flash, "probe.bin", 4096, 16);
  if (sdok) writeBench("sd", SD, "probe.bin", 4096, 64);

  Serial.println("#CAPPROBE_END"); Serial.flush();
}

void setup() {
  Serial.begin(115200);
  while (!Serial && millis() < 3000) { ; }
}

void loop() {
  static bool done = false;
  if (!done && Serial.available() > 0) {
    const int c = Serial.read();
    if (c == 'g' || c == 'G') { done = true; runProbe(); }
  }
  if (!done) { Serial.println("#READY send 'g' to start"); delay(1000); }
  else { delay(10000); }
}
