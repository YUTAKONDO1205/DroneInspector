// QFlashLoad -- 実機の SPI-Flash (/mnt/spif) にホストからファイルを流し込む.
//
// E8 (機上推論) は 2.4 MB の重みを実機側に置く必要がある. 書き込み帯域は
// capprobe の実測で約 200 KB/s しかなく, USB-CDC の受信のほうが速い. 送りっぱなしに
// すると内部バッファを溢れさせて静かに壊れたファイルが残る. なのでチャンクごとに
// ACK を返す明示的なフロー制御にして, 最後に CRC32 で読み返して検証する.
//
// 「書けた」を open/write の戻り値だけで判定しない. 必ず読み返して CRC を照合する.
//
// プロトコル (ホスト -> 実機):
//   LIST\n              -> ファイル一覧と空き容量
//   DEL <name>\n        -> 削除
//   PUT <name> <size>\n -> 受信開始. 以後 <size> バイトの生データ.
//                          4096 バイトごとに実機が "OK <n>" を返す (フロー制御).
//                          完了時 "DONE <name> <bytes> <crc32hex>"
//   CRC <name>\n        -> 既存ファイルを読み返して CRC32 を出す
//
// 出力規約は他のスケッチと同じ: 1行1フィールド + flush.

#include <Arduino.h>
#include <Flash.h>
#include <File.h>

#include <stdio.h>
#include <string.h>
#include <sys/statvfs.h>

static const int kChunk = 4096;
static uint8_t g_buf[kChunk];

// --- CRC32 (IEEE 802.3, reflected) -----------------------------------------
static uint32_t crc32_update(uint32_t crc, const uint8_t* data, size_t n) {
  crc = ~crc;
  for (size_t i = 0; i < n; ++i) {
    crc ^= data[i];
    for (int k = 0; k < 8; ++k) {
      crc = (crc >> 1) ^ (0xEDB88320u & (-(int32_t)(crc & 1)));
    }
  }
  return ~crc;
}

static void freeSpace() {
  struct statvfs st;
  if (statvfs("/mnt/spif", &st) != 0) {
    Serial.println("spif_free=-1");
  } else {
    const unsigned long long bs = st.f_bsize ? st.f_bsize : st.f_frsize;
    Serial.print("spif_free=");
    Serial.println((long)(bs * (unsigned long long)st.f_bavail));
  }
  Serial.flush();
}

// 行を1本読む. タイムアウトで空文字列.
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

static void doList() {
  Serial.println("#LIST_BEGIN"); Serial.flush();
  File root = Flash.open("/");
  if (root) {
    while (true) {
      File e = root.openNextFile();
      if (!e) break;
      Serial.print("file ");
      Serial.print(e.name());
      Serial.print(" ");
      Serial.println((long)e.size());
      Serial.flush();
      e.close();
    }
    root.close();
  }
  freeSpace();
  Serial.println("#LIST_END"); Serial.flush();
}

static void doCrc(const char* name) {
  File f = Flash.open(name, FILE_READ);
  if (!f) { Serial.print("ERR nofile "); Serial.println(name); Serial.flush(); return; }
  uint32_t crc = 0;
  long total = 0;
  while (true) {
    const int got = f.read(g_buf, kChunk);
    if (got <= 0) break;
    crc = crc32_update(crc, g_buf, (size_t)got);
    total += got;
  }
  f.close();
  Serial.print("CRCOF "); Serial.print(name);
  Serial.print(" "); Serial.print(total);
  Serial.print(" "); Serial.println(crc, HEX);
  Serial.flush();
}

static void doPut(const char* name, long size) {
  Flash.remove(name);
  File f = Flash.open(name, FILE_WRITE);
  if (!f) { Serial.print("ERR open "); Serial.println(name); Serial.flush(); return; }

  Serial.print("ACK "); Serial.print(name); Serial.print(" "); Serial.println(size);
  Serial.flush();

  long remaining = size;
  uint32_t crc = 0;
  long chunkIdx = 0;
  const uint32_t tStart = millis();

  while (remaining > 0) {
    const int want = (remaining > kChunk) ? kChunk : (int)remaining;
    int got = 0;
    const uint32_t t0 = millis();
    while (got < want) {
      if (millis() - t0 > 20000) break;              // stalled host
      const int n = Serial.readBytes((char*)(g_buf + got), want - got);
      if (n > 0) got += n;
    }
    if (got != want) {
      f.close();
      Serial.print("ERR short chunk="); Serial.print(chunkIdx);
      Serial.print(" got="); Serial.println(got);
      Serial.flush();
      return;
    }
    const int wrote = f.write(g_buf, got);
    if (wrote != got) {
      f.close();
      Serial.print("ERR write chunk="); Serial.print(chunkIdx);
      Serial.print(" wrote="); Serial.println(wrote);
      Serial.flush();
      return;
    }
    crc = crc32_update(crc, g_buf, (size_t)got);
    remaining -= got;
    ++chunkIdx;
    Serial.print("OK "); Serial.println(chunkIdx);   // flow control
    Serial.flush();
  }
  f.close();
  const uint32_t ms = millis() - tStart;

  Serial.print("DONE "); Serial.print(name);
  Serial.print(" "); Serial.print(size);
  Serial.print(" "); Serial.print(crc, HEX);
  Serial.print(" ms="); Serial.println(ms);
  Serial.flush();

  // 読み返して照合する. 書き込み側の CRC だけでは「書けたつもり」を検出できない.
  doCrc(name);
}

void setup() {
  Serial.begin(115200);
  Serial.setTimeout(5000);
  while (!Serial && millis() < 3000) { ; }
  Flash.begin();
}

void loop() {
  static bool greeted = false;
  if (!greeted) { Serial.println("#FLASHLOAD_READY"); Serial.flush(); greeted = true; }

  char line[160];
  if (!readLine(line, sizeof(line), 1000)) {
    if (line[0] == 0) return;
  }
  if (line[0] == 0) return;

  if (strncmp(line, "LIST", 4) == 0) {
    doList();
  } else if (strncmp(line, "DEL ", 4) == 0) {
    Flash.remove(line + 4);
    Serial.print("DELETED "); Serial.println(line + 4); Serial.flush();
  } else if (strncmp(line, "CRC ", 4) == 0) {
    doCrc(line + 4);
  } else if (strncmp(line, "PUT ", 4) == 0) {
    char name[64];
    long size = 0;
    if (sscanf(line + 4, "%63s %ld", name, &size) == 2 && size > 0) {
      doPut(name, size);
    } else {
      Serial.println("ERR badput"); Serial.flush();
    }
  } else {
    Serial.print("ERR unknown "); Serial.println(line); Serial.flush();
  }
}
