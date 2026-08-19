// QLinkStore -- E9 (実通信) と E10 (保存耐久) を実機で測る.
//
// これまで原稿が「モデル上の量」としか言えなかった2つを実測に置き換える:
//   - store-and-forward の保持率: 有界キュー + 実際の通信路 + 実際の輻輳
//   - 証拠ファイルの保存耐久:     実際の書き込み・読み返し・電源断相当の中断
//
// E9 の通信路について正直に書いておく:
// この基板に載っているのは USB-CDC のシリアルリンクだけで, 無線ではない.
// LTE 拡張ボードも microSD も刺さっていない (capprobe の sd_begin=0).
// したがってここで測るのは **物理リンク上の実際の輻輳・バックプレッシャ・
// 取りこぼし**であって, 電波伝搬ではない. 無線チャネルの主張はしない.
// それでもモデルとの差は出る: モデルは「不通率」を外から与えるが, 実機では
// 受信側が読まなくなると送信バッファが埋まり, 送信が失敗し, キューが伸び,
// あふれた分が落ちる —— その連鎖が実際に起きるかどうかが測れる.
//
// E10 の中断について:
// 電源を物理的に切ることはホストからはできないので, **書き込みの最中に
// ウォッチドッグでリセットを起こす**. ファイルシステムから見れば
// 「書いている途中で突然実行が止まる」という点で電源断と同じ経路を通る.
// 電源断そのものではないので, そう明示する.
//
// コマンド:
//   E9 <qmax> <n> <period_ms> <blackout_ms> <blackout_every>
//   E10 <cycles> <bytes>
//   E10WDT <bytes>        書き込み中にウォッチドッグでリセット
//   E10CHECK              再起動後にファイルの生存を確認
//   LIST

#include <Arduino.h>
#include <Flash.h>
#include <File.h>
#include <Watchdog.h>

#include <stdio.h>
#include <string.h>
#include <sys/statvfs.h>

static const int kRecLen = 48;         // 1件の証拠レコードのバイト数
static const int kMaxQ = 2048;         // 断の長さ x 生成レートを飲めるだけ要る

struct Rec {
  uint32_t id;
  int32_t q_micro;                     // q を 1e6 倍した整数 (浮動小数を出さない)
  int32_t s_micro;
  uint8_t decision;                    // 0=accept 1=refer 2=escalate
};

static Rec g_q[kMaxQ];
static int g_head = 0, g_tail = 0, g_count = 0, g_qmax = 16;

static uint32_t crc32_update(uint32_t crc, const uint8_t* d, size_t n) {
  crc = ~crc;
  for (size_t i = 0; i < n; ++i) {
    crc ^= d[i];
    for (int k = 0; k < 8; ++k) crc = (crc >> 1) ^ (0xEDB88320u & (-(int32_t)(crc & 1)));
  }
  return ~crc;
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

// --------------------------------------------------------------- E9: link
//
// 1件を1行で出す. 送信を試みる前に availableForWrite() を見て, 入り切らない
// なら**送らずにキューに残す**. ここが要点で, ブロッキング送信にすると
// 「詰まった」ことが観測できずに時間だけが伸びる.
static bool trySend(const Rec& r) {
  char line[80];
  const int n = snprintf(line, sizeof(line), "R %lu %ld %ld %u\n",
                         (unsigned long)r.id, (long)r.q_micro,
                         (long)r.s_micro, (unsigned)r.decision);
  if (n <= 0) return false;
  if (Serial.availableForWrite() < n + 2) return false;   // 輻輳: 送らない
  Serial.write((const uint8_t*)line, n);
  return true;
}

static void runE9(int qmax, int n, int period_ms, int blackout_ms, int blackout_every) {
  g_qmax = (qmax < 0) ? 0 : ((qmax > kMaxQ) ? kMaxQ : qmax);
  g_head = g_tail = g_count = 0;

  long produced = 0, delivered = 0, dropped_full = 0, deferred = 0;
  int peak = 0;
  uint32_t seed = 12345u;

  Serial.println("#E9_BEGIN"); Serial.flush();
  Serial.print("qmax="); Serial.println(g_qmax);
  Serial.print("n="); Serial.println(n);
  Serial.print("period_ms="); Serial.println(period_ms);
  Serial.print("blackout_ms="); Serial.println(blackout_ms);
  Serial.print("blackout_every="); Serial.println(blackout_every);
  Serial.flush();

  const uint32_t t0 = millis();
  for (int i = 0; i < n; ++i) {
    const uint32_t tick = millis();

    // --- 証拠レコードを1件作る (決定論的な擬似系列) ---
    seed ^= seed << 13; seed ^= seed >> 17; seed ^= seed << 5;
    Rec r;
    r.id = (uint32_t)i;
    r.q_micro = (int32_t)(900000 + (seed % 100000));
    r.s_micro = (int32_t)(seed % 1000000);
    r.decision = (uint8_t)((r.q_micro < 980000) ? 1 : 0);
    ++produced;

    if (g_qmax == 0) {
      // no-queue ベースライン: 送れなければその場で捨てる
      if (trySend(r)) ++delivered; else ++dropped_full;
    } else {
      if (g_count >= g_qmax) {
        ++dropped_full;                      // あふれ: 新しい方を捨てる
      } else {
        g_q[g_tail] = r;
        g_tail = (g_tail + 1) % kMaxQ;
        ++g_count;
        if (g_count > peak) peak = g_count;
      }
      // ヘッドから送れるだけ送る
      while (g_count > 0) {
        if (!trySend(g_q[g_head])) { ++deferred; break; }
        g_head = (g_head + 1) % kMaxQ;
        --g_count;
        ++delivered;
      }
    }

    while (millis() - tick < (uint32_t)period_ms) { ; }
  }

  // 残りを吐き出す (最大5秒)
  const uint32_t tflush = millis();
  while (g_count > 0 && millis() - tflush < 5000) {
    if (trySend(g_q[g_head])) {
      g_head = (g_head + 1) % kMaxQ;
      --g_count;
      ++delivered;
    }
  }

  Serial.print("produced="); Serial.println(produced);
  Serial.print("delivered="); Serial.println(delivered);
  Serial.print("dropped_full="); Serial.println(dropped_full);
  Serial.print("deferred="); Serial.println(deferred);
  Serial.print("residual_in_queue="); Serial.println(g_count);
  Serial.print("peak_queue="); Serial.println(peak);
  Serial.print("elapsed_ms="); Serial.println((unsigned long)(millis() - t0));
  Serial.println("#E9_END"); Serial.flush();
}

// ------------------------------------------------- E9A: end-to-end acknowledged
//
// E9 の素の送信は「送信関数が成功を返した = 届いた」と見なす. 実測では
// ホストがポートを閉じても availableForWrite() は下がらず, 実機は
// delivered=4000 を報告しながら受信側は 1,478 件しか受け取っていなかった.
// つまり **証拠が黙って消える**. これは監督制御にとって最悪の壊れ方で,
// キューを積んでも直らない (キューが空だと信じているため).
//
// 直し方は「届いた」の定義を受信側に移すこと: 受信側の ACK を受け取るまで
// 先頭を出さない stop-and-wait. これで断の間はキューが伸び, 復旧後に
// 出し直される. 伸びしろは Qmax なので, 必要な深さ = 断の長さ x 生成レート
// が実測できる.
static bool sendHead(uint32_t& inflight_id) {
  const Rec& r = g_q[g_head];
  char line[80];
  const int n = snprintf(line, sizeof(line), "R %lu %ld %ld %u\n",
                         (unsigned long)r.id, (long)r.q_micro,
                         (long)r.s_micro, (unsigned)r.decision);
  if (n <= 0) return false;
  Serial.write((const uint8_t*)line, n);
  inflight_id = r.id;
  return true;
}

// 受信バッファから "A <id>" を拾う. 行の途中で切れても壊れないように
// 1文字ずつ状態機械で読む.
static bool pollAck(uint32_t& acked) {
  static char buf[24];
  static int n = 0;
  bool got = false;
  while (Serial.available() > 0) {
    const int c = Serial.read();
    if (c < 0) break;
    if (c == '\n' || c == '\r') {
      buf[n] = 0;
      if (n >= 3 && buf[0] == 'A' && buf[1] == ' ') {
        acked = (uint32_t)strtoul(buf + 2, NULL, 10);
        got = true;
      }
      n = 0;
      if (got) return true;
    } else if (n + 1 < (int)sizeof(buf)) {
      buf[n++] = (char)c;
    } else {
      n = 0;
    }
  }
  return got;
}

static void runE9A(int qmax, int n, int period_ms, int ack_timeout_ms) {
  g_qmax = (qmax < 1) ? 1 : ((qmax > kMaxQ) ? kMaxQ : qmax);
  g_head = g_tail = g_count = 0;

  long produced = 0, acked_total = 0, dropped_full = 0, resends = 0;
  int peak = 0;
  uint32_t seed = 12345u;
  bool inflight = false;
  uint32_t inflight_id = 0, inflight_t = 0;

  Serial.println("#E9A_BEGIN"); Serial.flush();
  Serial.print("qmax="); Serial.println(g_qmax);
  Serial.print("n="); Serial.println(n);
  Serial.print("period_ms="); Serial.println(period_ms);
  Serial.print("ack_timeout_ms="); Serial.println(ack_timeout_ms);
  Serial.flush();

  const uint32_t t0 = millis();
  int produced_n = 0;
  while (produced_n < n || g_count > 0) {
    const uint32_t tick = millis();

    if (produced_n < n) {
      seed ^= seed << 13; seed ^= seed >> 17; seed ^= seed << 5;
      Rec r;
      r.id = (uint32_t)produced_n;
      r.q_micro = (int32_t)(900000 + (seed % 100000));
      r.s_micro = (int32_t)(seed % 1000000);
      r.decision = (uint8_t)((r.q_micro < 980000) ? 1 : 0);
      ++produced; ++produced_n;
      if (g_count >= g_qmax) {
        ++dropped_full;
      } else {
        g_q[g_tail] = r;
        g_tail = (g_tail + 1) % kMaxQ;
        ++g_count;
        if (g_count > peak) peak = g_count;
      }
    }

    if (!inflight && g_count > 0) {
      if (sendHead(inflight_id)) { inflight = true; inflight_t = millis(); }
    }
    uint32_t a = 0;
    if (pollAck(a) && inflight && a == inflight_id) {
      g_head = (g_head + 1) % kMaxQ;
      --g_count;
      ++acked_total;
      inflight = false;
    } else if (inflight && (millis() - inflight_t) > (uint32_t)ack_timeout_ms) {
      inflight = false;                 // 再送する
      ++resends;
    }

    if (produced_n >= n && g_count > 0 && (millis() - t0) > 60000) break;
    while (millis() - tick < (uint32_t)period_ms) { ; }
  }

  Serial.print("produced="); Serial.println(produced);
  Serial.print("acked="); Serial.println(acked_total);
  Serial.print("dropped_full="); Serial.println(dropped_full);
  Serial.print("resends="); Serial.println(resends);
  Serial.print("residual_in_queue="); Serial.println(g_count);
  Serial.print("peak_queue="); Serial.println(peak);
  Serial.print("elapsed_ms="); Serial.println((unsigned long)(millis() - t0));
  Serial.println("#E9A_END"); Serial.flush();
}

// ------------------------------------------------------------- E10: storage
static uint8_t g_blk[2048];

static void runE10(int cycles, int nbytes) {
  Serial.println("#E10_BEGIN"); Serial.flush();
  Serial.print("cycles="); Serial.println(cycles);
  Serial.print("bytes="); Serial.println(nbytes);
  Serial.flush();

  long ok = 0, open_fail = 0, write_fail = 0, verify_fail = 0;
  uint32_t us_min = 0xFFFFFFFFu, us_max = 0, us_sum_hi = 0, us_sum_lo = 0;

  for (int c = 0; c < cycles; ++c) {
    for (int i = 0; i < nbytes && i < (int)sizeof(g_blk); ++i) {
      g_blk[i] = (uint8_t)((i * 37 + c * 11) & 0xFF);
    }
    const uint32_t want = crc32_update(0, g_blk, nbytes);

    char name[24];
    snprintf(name, sizeof(name), "ev%03d.bin", c % 32);
    Flash.remove(name);

    const uint32_t t0 = micros();
    File f = Flash.open(name, FILE_WRITE);
    if (!f) { ++open_fail; continue; }
    const int wrote = f.write(g_blk, nbytes);
    f.close();
    const uint32_t us = micros() - t0;
    if (wrote != nbytes) { ++write_fail; continue; }

    if (us < us_min) us_min = us;
    if (us > us_max) us_max = us;
    us_sum_lo += us;
    if (us_sum_lo < us) ++us_sum_hi;

    // 読み返して CRC を照合する. write の戻り値だけでは「書けたつもり」が残る.
    File r = Flash.open(name, FILE_READ);
    if (!r) { ++verify_fail; continue; }
    static uint8_t rb[2048];
    const int got = r.read(rb, nbytes);
    r.close();
    if (got != nbytes || crc32_update(0, rb, nbytes) != want) { ++verify_fail; continue; }
    ++ok;

    if ((c % 50) == 0) {
      Serial.print("progress c="); Serial.print(c);
      Serial.print(" ok="); Serial.println(ok);
      Serial.flush();
    }
  }

  Serial.print("ok="); Serial.println(ok);
  Serial.print("open_fail="); Serial.println(open_fail);
  Serial.print("write_fail="); Serial.println(write_fail);
  Serial.print("verify_fail="); Serial.println(verify_fail);
  Serial.print("us_min="); Serial.println((unsigned long)us_min);
  Serial.print("us_max="); Serial.println((unsigned long)us_max);
  Serial.print("us_sum_lo="); Serial.println((unsigned long)us_sum_lo);
  Serial.print("us_sum_hi="); Serial.println((unsigned long)us_sum_hi);

  struct statvfs st;
  if (statvfs("/mnt/spif", &st) == 0) {
    const unsigned long long bs = st.f_bsize ? st.f_bsize : st.f_frsize;
    Serial.print("spif_free="); Serial.println((long)(bs * (unsigned long long)st.f_bavail));
  }
  Serial.println("#E10_END"); Serial.flush();
}

// 書き込みの最中にウォッチドッグでリセットさせる.
// 電源断そのものではないが, 「書いている途中で実行が消える」経路は同じ.
static void runE10Wdt(int nbytes) {
  Serial.println("#E10WDT_BEGIN"); Serial.flush();
  for (int i = 0; i < nbytes && i < (int)sizeof(g_blk); ++i) g_blk[i] = (uint8_t)(i & 0xFF);
  const uint32_t want = crc32_update(0, g_blk, nbytes);
  Serial.print("target_crc="); Serial.println(want, HEX);
  Serial.print("bytes="); Serial.println(nbytes);
  Serial.flush();

  Flash.remove("wdt.bin");
  Watchdog.begin();
  Watchdog.start(120);                    // 120 ms 後に強制リセット
  Serial.println("armed=120ms"); Serial.flush();

  File f = Flash.open("wdt.bin", FILE_WRITE);
  if (f) {
    for (int i = 0; i < 64; ++i) f.write(g_blk, nbytes);   // 途中でリセットが来る
    f.close();
  }
  Watchdog.stop();
  Serial.println("survived=1");           // ここに来たらリセットが間に合わなかった
  Serial.println("#E10WDT_END"); Serial.flush();
}

static void runE10Check() {
  Serial.println("#E10CHECK_BEGIN"); Serial.flush();
  File f = Flash.open("wdt.bin", FILE_READ);
  if (!f) {
    Serial.println("wdt_file=absent");
  } else {
    long total = 0;
    uint32_t crc = 0;
    static uint8_t rb[2048];
    while (true) {
      const int got = f.read(rb, sizeof(rb));
      if (got <= 0) break;
      crc = crc32_update(crc, rb, got);
      total += got;
    }
    f.close();
    Serial.print("wdt_file=present bytes="); Serial.println(total);
    Serial.print("wdt_crc="); Serial.println(crc, HEX);
  }
  struct statvfs st;
  if (statvfs("/mnt/spif", &st) == 0) {
    const unsigned long long bs = st.f_bsize ? st.f_bsize : st.f_frsize;
    Serial.print("spif_free="); Serial.println((long)(bs * (unsigned long long)st.f_bavail));
    Serial.println("fs_mounted=1");
  } else {
    Serial.println("fs_mounted=0");
  }
  Serial.println("#E10CHECK_END"); Serial.flush();
}

void setup() {
  Serial.begin(115200);
  Serial.setTimeout(2000);
  while (!Serial && millis() < 3000) { ; }
  Flash.begin();
}

void loop() {
  static bool greeted = false;
  if (!greeted) { Serial.println("#LINKSTORE_READY"); Serial.flush(); greeted = true; }

  char line[128];
  readLine(line, sizeof(line), 1000);
  if (line[0] == 0) return;

  if (strncmp(line, "E9A ", 4) == 0) {
    int qmax = 16, n = 2000, per = 2, ato = 200;
    sscanf(line + 4, "%d %d %d %d", &qmax, &n, &per, &ato);
    runE9A(qmax, n, per, ato);
  } else if (strncmp(line, "E9 ", 3) == 0) {
    int qmax = 16, n = 200, per = 20, bo = 0, be = 0;
    sscanf(line + 3, "%d %d %d %d %d", &qmax, &n, &per, &bo, &be);
    runE9(qmax, n, per, bo, be);
  } else if (strncmp(line, "E10WDT", 6) == 0) {
    int nb = 1024;
    sscanf(line + 6, "%d", &nb);
    runE10Wdt(nb);
  } else if (strncmp(line, "E10CHECK", 8) == 0) {
    runE10Check();
  } else if (strncmp(line, "E10 ", 4) == 0) {
    int cyc = 200, nb = 1024;
    sscanf(line + 4, "%d %d", &cyc, &nb);
    runE10(cyc, nb);
  } else if (strncmp(line, "LIST", 4) == 0) {
    struct statvfs st;
    if (statvfs("/mnt/spif", &st) == 0) {
      const unsigned long long bs = st.f_bsize ? st.f_bsize : st.f_frsize;
      Serial.print("spif_free="); Serial.println((long)(bs * (unsigned long long)st.f_bavail));
    }
    Serial.flush();
  }
}
