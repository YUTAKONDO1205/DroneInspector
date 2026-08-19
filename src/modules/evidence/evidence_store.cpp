#include "evidence_store.h"

#include <Arduino.h>
#include <SDHCI.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

#include "../../core/config.h"

namespace {

  SDClass EvSD;
  bool g_ready = false;
  EvidenceScanResult g_lastScan;

  // 走査用の読み出しバッファ。スタックに置かない。
  uint8_t g_scanBuf[512];

  void logEv(const char* msg) {
#if ENABLE_SERIAL_DEBUG
    Serial.print("[evidence] ");
    Serial.println(msg);
#else
    (void)msg;
#endif
  }

  uint32_t crc32Update(uint32_t crc, const uint8_t* d, size_t n) {
    crc = ~crc;
    for (size_t i = 0; i < n; ++i) {
      crc ^= d[i];
      for (int k = 0; k < 8; ++k) {
        crc = (crc >> 1) ^ (0xEDB88320u & (-static_cast<int32_t>(crc & 1)));
      }
    }
    return ~crc;
  }

  void put32(uint8_t* b, uint32_t v) {
    b[0] = static_cast<uint8_t>(v & 0xFF);
    b[1] = static_cast<uint8_t>((v >> 8) & 0xFF);
    b[2] = static_cast<uint8_t>((v >> 16) & 0xFF);
    b[3] = static_cast<uint8_t>((v >> 24) & 0xFF);
  }

  uint32_t get32(const uint8_t* b) {
    return static_cast<uint32_t>(b[0]) |
           (static_cast<uint32_t>(b[1]) << 8) |
           (static_cast<uint32_t>(b[2]) << 16) |
           (static_cast<uint32_t>(b[3]) << 24);
  }

  void recordPath(char* out, size_t out_size, uint32_t frame_id) {
    snprintf(out, out_size, "%s/%08lu%s",
             EVIDENCE_DIR,
             static_cast<unsigned long>(frame_id),
             EVIDENCE_EXT);
  }

  // ファイル名から frame_id を復元する。復元できなければ -1。
  long frameIdFromName(const char* name) {
    if (name == nullptr) return -1;

    // ディレクトリを含むパスで来ることがあるので、末尾の要素だけを見る。
    const char* base = name;
    for (const char* p = name; *p; ++p) {
      if (*p == '/' || *p == '\\') base = p + 1;
    }

    long v = 0;
    int digits = 0;
    const char* p = base;
    while (*p >= '0' && *p <= '9') {
      v = v * 10 + (*p - '0');
      ++digits;
      ++p;
    }
    if (digits == 0) return -1;
    if (strncasecmp(p, EVIDENCE_EXT, strlen(EVIDENCE_EXT)) != 0) return -1;
    return v;
  }

  // レコードのメタデータ行。
  //
  // ここに入るのは **観測** だけで、監督制御の判定は入らない。
  // 理由: コミットは監督制御より前に走る。コミットできなかったフレームを
  // 「保持する最良のタプル」に選ぶと、ストアに存在しない証拠を指す組が残る。
  // 順序を入れ替えられない以上、判定はこのファイルには書けない。
  //
  // 判定はここから再生できる。監督制御は観測列の純関数なので、
  // レコードを順に読めばホスト側で同じ状態遷移が復元できる
  // (tools/replay_supervisor.py)。索引もこの行から作り直せる。
  int formatMeta(char* out, size_t out_size, const EventRecord& rec) {
    return snprintf(
      out, out_size,
      "run=%s frame=%lu ts=%lu conf=%.6f sval=%d q=%.6f hash=%08lX "
      "ax=%.6f ay=%.6f az=%.6f gx=%.6f gy=%.6f gz=%.6f\n",
      rec.run_id,
      static_cast<unsigned long>(rec.frame_id),
      static_cast<unsigned long>(rec.ts_ms),
      rec.confidence,
      rec.score_valid ? 1 : 0,
      rec.q,
      static_cast<unsigned long>(rec.frame_hash),
      rec.imu.ax, rec.imu.ay, rec.imu.az,
      rec.imu.gx, rec.imu.gy, rec.imu.gz);
  }

}  // namespace

void evidenceInit() {
  g_ready = false;

  if (!EvSD.begin()) {
    logEv("SD.begin() failed");
    return;
  }

  if (!EvSD.exists(EVIDENCE_DIR)) {
    EvSD.mkdir(EVIDENCE_DIR);
  }

  g_ready = true;
  logEv("store ready");
}

bool isEvidenceReady() {
  return g_ready;
}

bool evidenceCommit(const EventRecord& rec, const uint8_t* gray, size_t gray_len) {
  if (!g_ready) {
    return false;
  }

  char meta[320];
  const int metaLen = formatMeta(meta, sizeof(meta), rec);
  if (metaLen <= 0 || static_cast<size_t>(metaLen) >= sizeof(meta)) {
    logEv("metadata line overflow");
    return false;
  }

  const size_t payloadLen = static_cast<size_t>(metaLen) + gray_len;

  // ヘッダと payload を 1 本のバッファに組んでから 1 回で書く。
  // 書き込みを 2 回に割ると、その間が中断されたときに
  // ヘッダだけのファイルが残る = 損失窓を自分で作ることになる。
  uint8_t* buf = static_cast<uint8_t*>(malloc(EVIDENCE_HEADER_BYTES + payloadLen));
  if (buf == nullptr) {
    logEv("malloc failed");
    return false;
  }

  memcpy(buf + EVIDENCE_HEADER_BYTES, meta, static_cast<size_t>(metaLen));
  if (gray != nullptr && gray_len > 0) {
    memcpy(buf + EVIDENCE_HEADER_BYTES + metaLen, gray, gray_len);
  }

  const uint32_t crc = crc32Update(0, buf + EVIDENCE_HEADER_BYTES, payloadLen);

  put32(buf + 0, static_cast<uint32_t>(EVIDENCE_MAGIC));
  put32(buf + 4, rec.frame_id);
  put32(buf + 8, static_cast<uint32_t>(payloadLen));
  put32(buf + 12, crc);

  char path[64];
  recordPath(path, sizeof(path), rec.frame_id);

  // 触る物は 1 つだけ。close() がコミット点。
  // 索引には触らない。索引は evidenceRebuildIndex() が作り直す派生物である。
  File f = EvSD.open(path, FILE_WRITE);
  if (!f) {
    free(buf);
    logEv("record open failed");
    return false;
  }

  const size_t total = EVIDENCE_HEADER_BYTES + payloadLen;
  const size_t written = f.write(buf, total);
  f.close();
  free(buf);

  if (written != total) {
    logEv("record write size mismatch");
    return false;
  }

#if ENABLE_SERIAL_DEBUG
  Serial.print("[evidence] committed ");
  Serial.print(path);
  Serial.print(" bytes=");
  Serial.println(static_cast<unsigned long>(total));
#endif

  return true;
}

EvidenceScanResult evidenceRebuildIndex() {
  EvidenceScanResult r;
  const unsigned long t0 = millis();

  if (!g_ready) {
    g_lastScan = r;
    return r;
  }

  // 索引は毎回捨てて作り直す。前回の異常終了で何が残っていても関係ない。
  char indexPath[64];
  snprintf(indexPath, sizeof(indexPath), "%s/%s", EVIDENCE_DIR, EVIDENCE_INDEX_NAME);
  if (EvSD.exists(indexPath)) {
    EvSD.remove(indexPath);
  }

  File index = EvSD.open(indexPath, FILE_WRITE);
  if (index) {
    index.println("frame_id,bytes,crc32,status");
  }

  File root = EvSD.open(EVIDENCE_DIR);
  if (!root) {
    if (index) index.close();
    g_lastScan = r;
    return r;
  }

  while (true) {
    File e = root.openNextFile();
    if (!e) {
      break;
    }

    const long id = frameIdFromName(e.name());
    if (id < 0) {
      e.close();
      continue;   // index.csv など、レコードでないものは数えない
    }
    ++r.files_seen;

    uint8_t hdr[EVIDENCE_HEADER_BYTES];
    if (e.read(hdr, EVIDENCE_HEADER_BYTES) != EVIDENCE_HEADER_BYTES) {
      ++r.short_record;
      ++r.quarantined;
      e.close();
      continue;
    }

    const uint32_t magic = get32(hdr + 0);
    const uint32_t hdrId = get32(hdr + 4);
    const uint32_t len = get32(hdr + 8);
    const uint32_t pcrc = get32(hdr + 12);

    bool ok = true;

    if (magic != static_cast<uint32_t>(EVIDENCE_MAGIC)) {
      ++r.bad_magic;
      ok = false;
    }

    // 参照完全性: 名前の ID とヘッダの ID が一致しないレコードは、
    // CRC が通っても索引には載せない。
    if (ok && hdrId != static_cast<uint32_t>(id)) {
      ++r.name_mismatch;
      ok = false;
    }

    if (ok) {
      uint32_t got = 0;
      uint32_t remaining = len;
      bool truncated = false;

      while (remaining > 0) {
        const size_t want = (remaining > sizeof(g_scanBuf))
                              ? sizeof(g_scanBuf)
                              : static_cast<size_t>(remaining);
        const int k = e.read(g_scanBuf, want);
        if (k <= 0) {
          truncated = true;
          break;
        }
        got = crc32Update(got, g_scanBuf, static_cast<size_t>(k));
        remaining -= static_cast<uint32_t>(k);
      }

      if (truncated) {
        ++r.short_record;
        ok = false;
      } else if (got != pcrc) {
        ++r.crc_mismatch;
        ok = false;
      }
    }

    e.close();

    if (ok) {
      ++r.indexed;
      if (index) {
        char line[96];
        snprintf(line, sizeof(line), "%lu,%lu,%08lX,ok",
                 static_cast<unsigned long>(id),
                 static_cast<unsigned long>(len),
                 static_cast<unsigned long>(pcrc));
        index.println(line);
      }
    } else {
      ++r.quarantined;
      if (index) {
        char line[96];
        snprintf(line, sizeof(line), "%lu,,,quarantined",
                 static_cast<unsigned long>(id));
        index.println(line);
      }
    }
  }

  root.close();
  if (index) {
    index.close();
  }

  r.elapsed_ms = millis() - t0;
  g_lastScan = r;

#if ENABLE_SERIAL_DEBUG
  Serial.print("[evidence] rebuild indexed=");
  Serial.print(r.indexed);
  Serial.print(" quarantined=");
  Serial.print(r.quarantined);
  Serial.print(" crc_bad=");
  Serial.print(r.crc_mismatch);
  Serial.print(" name_mismatch=");
  Serial.print(r.name_mismatch);
  Serial.print(" ms=");
  Serial.println(r.elapsed_ms);
#endif

  return r;
}

EvidenceScanResult evidenceLastScan() {
  return g_lastScan;
}
