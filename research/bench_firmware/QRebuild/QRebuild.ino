// QRebuild -- E18: 索引を「保存しない」ストアが, 中断のあとで実際に復元できるか.
//
// これまでに分かっていること:
//
//   E13 (01_E13_E15_RESULTS.md §3)  実ケーブル抜き 18 回. record+index の
//       2 ファイル手続きは 18/18 でレコードと索引が食い違った.
//   E17 (02_E16_E17_RESULTS.md §2)  中断位置を掃引して 316 回. 2つ目の物を
//       触る手続きは全て損失窓を持ち, **1 レコード 1 不変ファイル**だけが
//       観測された損失窓を持たなかった. ただし §2.3 に書いたとおり,
//       これは**書き込み側**についての結果である.
//
// そこから原稿が導いた設計上の帰結が「索引は保存するのではなく再構築せよ」で,
// これは 02_E16_E17_RESULTS.md §2.3 に "not itself measured as a whole
// protocol, and is stated as a design consequence rather than a result" と
// 明記して出してある. つまり**復元手続きそのものは一度も走っていない**.
//
// ここで走らせるのはその復元手続きである:
//
//   1. 1 レコード 1 不変ファイルで N 件コミットする (これがグラウンドトゥルース)
//   2. N+1 件目の書き込み中にウォッチドッグで実行を止める
//   3. 再起動後, ディレクトリ走査 -> ヘッダ検証 -> CRC 検証 -> 索引を RAM 上に
//      再構築し, 1..N と突き合わせる
//
// 測るのは4つ:
//   (a) コミット済み N 件が全部戻るか (追記ログは E17 で 43/79 消えた. 不変
//       ファイル方式が同じ壊れ方をしないことは, 主張であって結果ではなかった)
//   (b) 幽霊項目 = 実体のない索引項目が出るか. 出るはずがない設計だが,
//       「出るはずがない」は測定ではない
//   (c) **名前と中身が食い違う**レコードが出るか. 原稿の中心が
//       local integrity != referential integrity なので, CRC が通ることと
//       「その ID のレコードであること」を分けて判定する
//   (d) 復元の所要時間 (索引を保存しない代償はここに出る)
//
// ウォッチドッグは電源断ではない (E10/E17 と同じ限界). レール電圧喪失は E13 の
// 18 回だけであり, この実験もそれを置き換えない.
//
// コマンド:
//   E18INIT                          ev*.bin を全消去 + カナリア作成
//   E18SEED  <from> <to> <bytes>     不変ファイルとして from..to を確定させる
//   E18ARM   <seq> <bytes> <delay>   delay ms 後に強制リセット. 戻らない想定
//   E18SCAN  <expected> <target> <bytes>   再起動後の索引再構築と突き合わせ
//   E18CAN                           カナリアだけ検査
//   LIST

#include <Arduino.h>
#include <Flash.h>
#include <File.h>
#include <Watchdog.h>

#include <stdint.h>
#include <stdio.h>
#include <string.h>
#include <sys/statvfs.h>

static const int kHdr = 16;                   // magic seq len crc
static const uint32_t kMagic = 0x31525645u;   // 'EVR1'

static const int kCanCount = 4;
static const int kCanBytes = 2048;

static const int kBufMax = 4096;
static const int kMaxId  = 1024;              // 索引ビットマップの上限

static uint8_t g_buf[kBufMax];                // 書き込み用 (hdr + payload)
static uint8_t g_gen[kBufMax];                // 期待ペイロード再生用
static uint8_t g_rb[1024];                    // 読み出しチャンク
static uint8_t g_seen[kMaxId];                // 再構築した索引: ID ごとの件数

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

static void putHdr(uint8_t* b, uint32_t seq, uint32_t len, uint32_t crc) {
  uint32_t* h = (uint32_t*)b;
  h[0] = kMagic; h[1] = seq; h[2] = len; h[3] = crc;
}

static uint32_t rd32(const uint8_t* b) {
  return (uint32_t)b[0] | ((uint32_t)b[1] << 8) | ((uint32_t)b[2] << 16) | ((uint32_t)b[3] << 24);
}

// レコードの識別子は **ファイル名の中**にある. 索引を保存しない設計の要は
// そこなので, 命名も解析もこの 2 関数に閉じ込める.
static void recordName(char* out, size_t cap, uint32_t seq) {
  snprintf(out, cap, "ev%06lu.bin", (unsigned long)seq);
}

// File::openNextFile() は親の _name を前置して返すので, 実際に来るのは
// "/mnt/spif/ev000042.bin" である (Spresense core 3.4.5, File.cpp:237-256).
// 一方 Flash.open()/Flash.remove() は StorageClass::_realpath() が**無条件に**
// マウント点を前置するので (Storage.cpp:43-53), 絶対パスを渡すと
// "/mnt/spif//mnt/spif/ev000042.bin" になって黙って失敗する. 最初の実装が
// これを踏み, INIT が「消した」と数えながら 1 件も消していなかった.
// 走査で得た名前を Flash.* に渡すときは必ず基底名へ落とすこと.
static const char* baseName(const char* name) {
  const char* p = name;
  for (const char* q = name; *q; ++q) { if (*q == '/') p = q + 1; }
  return p;
}

// "ev000042.bin" -> 42.  一致しなければ -1.
static long parseRecordName(const char* name) {
  const char* p = baseName(name);
  if (strncmp(p, "ev", 2) != 0) return -1;
  long v = 0;
  int digits = 0;
  const char* q = p + 2;
  while (*q >= '0' && *q <= '9') { v = v * 10 + (*q - '0'); ++q; ++digits; }
  if (digits != 6) return -1;
  if (strcmp(q, ".bin") != 0) return -1;
  return v;
}

// ------------------------------------------------------------------ カナリア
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

// -------------------------------------------------------- 1 レコード 1 ファイル
//
// E17 の mode 0 と同じ手続き. 触る対象は 1 つだけで, close() がコミット点.
static void writeRecord(uint32_t seq, int nbytes) {
  char nm[24]; recordName(nm, sizeof(nm), seq);
  fillPayload(g_buf + kHdr, nbytes, seq);
  putHdr(g_buf, seq, (uint32_t)nbytes, crc32_update(0, g_buf + kHdr, nbytes));
  Flash.remove(nm);
  File f = Flash.open(nm, FILE_WRITE);
  if (f) { f.write(g_buf, kHdr + nbytes); f.close(); }
}

// ---------------------------------------------------------------- 索引再構築
//
// これがこの実験の被試験体. 保存された索引は読まない -- そもそも存在しない.
// ディレクトリ走査 -> ヘッダ -> CRC -> 名前と中身の一致, の順で判定し,
// 通ったものだけを RAM 上の索引に載せる.
static void rebuildIndex(long expected, long target, int nbytes) {
  memset(g_seen, 0, sizeof(g_seen));

  long dirEntries = 0, evFiles = 0, indexed = 0, quarantined = 0;
  long nameMismatch = 0, contentMismatch = 0, badMagic = 0, shortRec = 0, crcBad = 0;
  long scannedBytes = 0, outOfRange = 0;
  int targetState = 0;                 // 0=absent 1=indexed 2=quarantined

  const uint32_t t0 = micros();

  File root = Flash.open("/");
  if (!root) {
    Serial.println("scan_open_fail=1");
    Serial.flush();
    return;
  }
  while (true) {
    File e = root.openNextFile();
    if (!e) break;
    ++dirEntries;
    const char* nm = e.name();
    const long id = parseRecordName(nm);
    if (id < 0) { e.close(); continue; }
    ++evFiles;

    uint8_t hdr[kHdr];
    const int hgot = e.read(hdr, kHdr);
    if (hgot < kHdr) {
      ++quarantined; ++shortRec;
      if (id == target) targetState = 2;
      e.close();
      continue;
    }
    scannedBytes += hgot;
    const uint32_t magic = rd32(hdr);
    const uint32_t seq   = rd32(hdr + 4);
    const uint32_t len   = rd32(hdr + 8);
    const uint32_t pcrc  = rd32(hdr + 12);

    uint32_t got = 0; long pbytes = 0;
    while (true) {
      const int k = e.read(g_rb, sizeof(g_rb));
      if (k <= 0) break;
      got = crc32_update(got, g_rb, k);
      pbytes += k;
    }
    e.close();
    scannedBytes += pbytes;

    bool ok = true;
    if (magic != kMagic) { ++badMagic; ok = false; }
    else if (pbytes < (long)len) { ++shortRec; ok = false; }
    else if (got != pcrc) { ++crcBad; ok = false; }

    // ここからが referential integrity 側. CRC が通ることは「このファイルが
    // 自分自身と整合している」までしか言わない. 索引を名前から作る以上,
    // 名前が指す ID と中身の ID が同じであること, そして中身がその ID の
    // レコードであることを, 別々に確かめる必要がある.
    if (ok && (long)seq != id) { ++nameMismatch; ok = false; }
    if (ok) {
      fillPayload(g_gen, (int)len, seq);
      if (crc32_update(0, g_gen, (int)len) != got) { ++contentMismatch; ok = false; }
    }

    if (!ok) {
      ++quarantined;
      if (id == target) targetState = 2;
      continue;
    }
    ++indexed;
    if (id == target) targetState = 1;
    if (id >= 0 && id < kMaxId) {
      if (g_seen[id] < 255) g_seen[id]++;
    } else {
      ++outOfRange;
    }
  }
  root.close();

  const uint32_t rebuildUs = micros() - t0;

  // 突き合わせ. グラウンドトゥルースは 1..expected がコミット済み,
  // target は中断された 1 件 (在っても無くても良いが, 壊れて通ってはいけない).
  long recovered = 0, missing = 0, duplicates = 0, phantom = 0;
  for (long i = 1; i <= expected && i < kMaxId; ++i) {
    if (g_seen[i] >= 1) ++recovered; else ++missing;
    if (g_seen[i] > 1) ++duplicates;
  }
  for (long i = 0; i < kMaxId; ++i) {
    if (g_seen[i] == 0) continue;
    if (i >= 1 && i <= expected) continue;
    if (i == target) continue;
    ++phantom;
  }

  Serial.print("dir_entries="); Serial.println(dirEntries);
  Serial.print("ev_files="); Serial.println(evFiles);
  Serial.print("index_entries="); Serial.println(indexed);
  Serial.print("quarantined="); Serial.println(quarantined);
  Serial.print("bad_magic="); Serial.println(badMagic);
  Serial.print("short_record="); Serial.println(shortRec);
  Serial.print("crc_mismatch="); Serial.println(crcBad);
  Serial.print("name_seq_mismatch="); Serial.println(nameMismatch);
  Serial.print("content_mismatch="); Serial.println(contentMismatch);
  Serial.print("recovered="); Serial.println(recovered);
  Serial.print("missing="); Serial.println(missing);
  Serial.print("duplicate_ids="); Serial.println(duplicates);
  Serial.print("phantom="); Serial.println(phantom);
  Serial.print("out_of_range="); Serial.println(outOfRange);
  Serial.print("target_state=");
  if (targetState == 1) Serial.println("indexed");
  else if (targetState == 2) Serial.println("quarantined");
  else Serial.println("absent");
  Serial.print("scan_bytes="); Serial.println(scannedBytes);
  Serial.print("rebuild_us="); Serial.println((unsigned long)rebuildUs);
  Serial.flush();
}

// ------------------------------------------------------------------ コマンド
static void runInit() {
  Serial.println("#E18INIT_BEGIN"); Serial.flush();
  // 走査しながら消すと実装依存の挙動を踏むので, 名前を集めてから消す.
  long removed = 0;
  for (int pass = 0; pass < 16; ++pass) {
    char names[24][48];
    int n = 0;
    File root = Flash.open("/");
    if (!root) break;
    while (n < 24) {
      File e = root.openNextFile();
      if (!e) break;
      const char* nm = e.name();
      if (parseRecordName(nm) >= 0) {
        strncpy(names[n], baseName(nm), sizeof(names[0]) - 1);
        names[n][sizeof(names[0]) - 1] = 0;
        ++n;
      }
      e.close();
    }
    root.close();
    if (n == 0) break;
    for (int i = 0; i < n; ++i) { if (Flash.remove(names[i])) ++removed; }
  }
  Serial.print("removed="); Serial.println(removed);
  writeCanaries();
  checkCanaries();
  Serial.print("spif_free="); Serial.println(spifFree());
  Serial.println("#E18INIT_END"); Serial.flush();
}

static void runSeed(long from, long to, int nbytes) {
  Serial.println("#E18SEED_BEGIN"); Serial.flush();
  Serial.print("from="); Serial.println(from);
  Serial.print("to="); Serial.println(to);
  Serial.print("bytes="); Serial.println(nbytes);
  const uint32_t a = micros();
  long written = 0;
  for (long s = from; s <= to; ++s) { writeRecord((uint32_t)s, nbytes); ++written; }
  const uint32_t tot = micros() - a;
  Serial.print("written="); Serial.println(written);
  Serial.print("us_total="); Serial.println((unsigned long)tot);
  if (written > 0) {
    Serial.print("us_per_record="); Serial.println((unsigned long)(tot / (uint32_t)written));
  }
  Serial.print("spif_free="); Serial.println(spifFree());
  Serial.println("#E18SEED_END"); Serial.flush();
}

// 遅延を指定してリセットさせる. 戻ってこないのが正常.
static void runArm(long seq, int nbytes, uint32_t delayMs) {
  Serial.println("#E18ARM_BEGIN"); Serial.flush();
  Serial.print("seq="); Serial.println(seq);
  Serial.print("bytes="); Serial.println(nbytes);
  Serial.print("delay_ms="); Serial.println((unsigned long)delayMs);
  Serial.flush();

  // ペイロード生成はウォッチドッグの外でやる. 中断させたいのは書き込みであって
  // 乱数生成ではない (QAtomic と同じ理由).
  fillPayload(g_buf + kHdr, nbytes, (uint32_t)seq);

  Watchdog.begin();
  Serial.println("armed=1"); Serial.flush();
  Watchdog.start(delayMs);

  const uint32_t a = micros();
  writeRecord((uint32_t)seq, nbytes);
  const uint32_t tot = micros() - a;

  Watchdog.stop();
  Serial.print("survived=1 us_total="); Serial.println((unsigned long)tot);
  Serial.println("#E18ARM_END"); Serial.flush();
}

static void runScan(long expected, long target, int nbytes) {
  Serial.println("#E18SCAN_BEGIN"); Serial.flush();
  Serial.print("expected="); Serial.println(expected);
  Serial.print("target="); Serial.println(target);
  Serial.print("bytes="); Serial.println(nbytes);
  const long fr = spifFree();
  Serial.print("fs_mounted="); Serial.println(fr >= 0 ? 1 : 0);
  Serial.print("spif_free="); Serial.println(fr);
  Serial.flush();
  rebuildIndex(expected, target, nbytes);
  checkCanaries();
  Serial.println("#E18SCAN_END"); Serial.flush();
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
  if (!greeted) { Serial.println("#REBUILD_READY"); Serial.flush(); greeted = true; }

  char line[128];
  readLine(line, sizeof(line), 1000);
  if (line[0] == 0) return;

  if (strncmp(line, "E18INIT", 7) == 0) {
    runInit();
  } else if (strncmp(line, "E18SEED", 7) == 0) {
    long from = 1, to = 1; int nb = 1024;
    sscanf(line + 7, "%ld %ld %d", &from, &to, &nb);
    if (nb > kBufMax - kHdr) nb = kBufMax - kHdr;
    runSeed(from, to, nb);
  } else if (strncmp(line, "E18ARM", 6) == 0) {
    long seq = 1; int nb = 1024, dl = 10;
    sscanf(line + 6, "%ld %d %d", &seq, &nb, &dl);
    if (nb > kBufMax - kHdr) nb = kBufMax - kHdr;
    runArm(seq, nb, (uint32_t)dl);
  } else if (strncmp(line, "E18SCAN", 7) == 0) {
    long expected = 100, target = 101; int nb = 1024;
    sscanf(line + 7, "%ld %ld %d", &expected, &target, &nb);
    runScan(expected, target, nb);
  } else if (strncmp(line, "E18CAN", 6) == 0) {
    Serial.println("#E18CAN_BEGIN"); Serial.flush();
    checkCanaries();
    Serial.println("#E18CAN_END"); Serial.flush();
  } else if (strncmp(line, "LIST", 4) == 0) {
    Serial.print("spif_free="); Serial.println(spifFree());
    Serial.flush();
  }
}
