// QBleLink -- E15: E9 と同じ問いを **無線リンク** で測り直す.
//
// E9 で実測したのは有線 (USB-CDC) だった. 主結果は
// 「送信関数の戻り値を配信とみなすと 4,000 件中 2,522 件が黙って消え,
//  機体はそれを 0 discards と報告する」. 直し方は配信の定義を受信側の ACK に
// 移すこと. これは無線でこそ効くはずの結論だが, 無線では一度も実行していない.
// 原稿はそこを「無線・実地リンクは未実施」と書いている.
//
// ここでは同じ 3 つの量を BLE (BLE1507 / nRF52832 アドオン, 機体側は
// GATT peripheral) で測る:
//
//   Arm A  健全な接続で n 件を notify する.               送信成功数 vs 受信数
//   Arm B  途中でセントラル側のドングルを物理的に抜く.     断の間に「成功」を
//          何件返すか = 無線での黙った消失の窓.
//   Arm C  セントラルからの GATT write を ACK として使う  stop-and-wait.
//          有界キュー + 再送. 保持率・重複・必要キュー深さ.
//
// 有線との違いで予想される点 (どちらに転んでも結果):
//   - BLE は購読状態を持つので, 購読が切れていれば writeNotify は false を返す.
//     つまり CDC の availableForWrite() より正直でありうる.
//   - ただし「圏外になったが接続監視タイムアウトがまだ切れていない」窓では
//     リンクは接続中と見えるので, その間の送信は成功を返しうる. 有線の窓が
//     無制限だったのに対し, 無線の窓は監視タイムアウトで**有界**になる —— なら
//     その窓が何件ぶんかを測るのがこの実験の要点になる.
//
// 制御チャネルは有線シリアルのままにしてある. 測っているのは
// **証拠データ経路**であって, 実験の進行そのものではない.

#include <Arduino.h>
#include <stdint.h>
#include <stdio.h>
#include <string.h>

#include "BLE1507.h"
#include "ble_ack_state.h"

#define UUID_SERVICE  0x3802
#define UUID_CHAR     0x4a02

static BT_ADDR addr = {{0x19, 0x84, 0x06, 0x14, 0xAB, 0xCD}};
static char ble_name[BT_NAME_LEN] = "SPR-EVIDENCE";

static BLE1507* ble1507 = NULL;

static const int kRecLen = 20;
static const int kMaxQ = 1024;

struct Rec {
  uint32_t id;
  int32_t q_micro;
  int32_t s_micro;
  uint8_t decision;
};

static Rec g_q[kMaxQ];
static int g_head = 0, g_tail = 0, g_count = 0, g_qmax = 64;

static volatile uint32_t g_ackId = 0;
static volatile bool g_ackFlag = false;
static volatile uint32_t g_writeCbCount = 0;

static uint32_t crc32_update(uint32_t crc, const uint8_t* d, size_t n) {
  crc = ~crc;
  for (size_t i = 0; i < n; ++i) {
    crc ^= d[i];
    for (int k = 0; k < 8; ++k) crc = (crc >> 1) ^ (0xEDB88320u & (-(int32_t)(crc & 1)));
  }
  return ~crc;
}

// セントラルからの GATT write を ACK として解釈する.
// 形式: 'A' + id(4, LE).  ACK の定義を受信側に置くのが E9 の修正そのもの.
static void BleWriteCB(struct ble_gatt_char_s* c) {
  ++g_writeCbCount;
  if (c == NULL) return;
  if (c->value.length < 5) return;
  const uint8_t* d = c->value.data;
  if (d[0] != 'A') return;
  g_ackId = (uint32_t)d[1] | ((uint32_t)d[2] << 8) | ((uint32_t)d[3] << 16) | ((uint32_t)d[4] << 24);
  g_ackFlag = true;
}

static void packRec(uint8_t* b, const Rec& r) {
  b[0] = 'R';
  memcpy(b + 1, &r.id, 4);
  memcpy(b + 5, &r.q_micro, 4);
  memcpy(b + 9, &r.s_micro, 4);
  b[13] = r.decision;
  const uint32_t c = crc32_update(0, b, 14);
  memcpy(b + 14, &c, 4);
  b[18] = 0; b[19] = 0;
}

static Rec makeRec(uint32_t i, uint32_t& seed) {
  seed ^= seed << 13; seed ^= seed >> 17; seed ^= seed << 5;
  Rec r;
  r.id = i;
  r.q_micro = (int32_t)(900000 + (seed % 100000));
  r.s_micro = (int32_t)(seed % 1000000);
  r.decision = (uint8_t)((r.q_micro < 980000) ? 1 : 0);
  return r;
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

// ----------------------------------------------------------- Arm A / Arm B
//
// 素の送信. 「writeNotify が true を返した = 届いた」と見なす実装.
// 1 件ごとに (id, 戻り値, 購読状態, 時刻) を出す. 断の窓がどこからどこまでで
// その間に何件「成功」したかを, 事後にホスト側の受信ログと突き合わせられる.
static void runUnack(int n, int period_ms) {
  Serial.println("#E15UNACK_BEGIN"); Serial.flush();
  Serial.print("n="); Serial.println(n);
  Serial.print("period_ms="); Serial.println(period_ms);
  Serial.print("rec_len="); Serial.println(kRecLen);
  Serial.flush();

  long send_ok = 0, send_fail = 0;
  long ok_while_unsubscribed = 0;
  uint32_t seed = 12345u;
  uint8_t b[kRecLen];

  const uint32_t t0 = millis();
  for (int i = 0; i < n; ++i) {
    const uint32_t tick = millis();
    Rec r = makeRec((uint32_t)i, seed);
    packRec(b, r);
    const int sub = ble1507->is_ble_notify_enabled() ? 1 : 0;
    const bool ok = ble1507->writeNotify(b, kRecLen);
    if (ok) { ++send_ok; if (!sub) ++ok_while_unsubscribed; } else { ++send_fail; }

    Serial.print("S "); Serial.print(i);
    Serial.print(" "); Serial.print(ok ? 1 : 0);
    Serial.print(" "); Serial.print(sub);
    Serial.print(" "); Serial.println((unsigned long)(millis() - t0));
    Serial.flush();

    while (millis() - tick < (uint32_t)period_ms) { ; }
  }

  Serial.print("produced="); Serial.println(n);
  Serial.print("send_ok="); Serial.println(send_ok);
  Serial.print("send_fail="); Serial.println(send_fail);
  Serial.print("send_ok_while_unsubscribed="); Serial.println(ok_while_unsubscribed);
  Serial.print("elapsed_ms="); Serial.println((unsigned long)(millis() - t0));
  Serial.println("#E15UNACK_END"); Serial.flush();
}

// ----------------------------------------------------------------- Arm C
//
// 受信側 ACK を配信の定義にした stop-and-wait. 有界キューに積み,
// ACK が来るまで先頭を進めない. 断の間はキューが伸び, あふれた分だけを
// **discard として記録して**落とす. 黙って消えることがなくなる.

// リンク側の処理を1回分回す. 送信・ACK 受理・再送判定をここに集約し,
// **生成周期とは独立に**呼べるようにしてある.
//
// なぜ分けたか: 最初の実装はこの処理を生成ループの中に1回だけ置き, 残りの
// 時間を空回しで待っていた. その形では 1 レコードあたりの配信時間が
// 生成周期に量子化されてしまい, 測っているのがリンクの能力ではなく自分の
// ポーリング周期になる (period=400 ms のとき 1 ACK あたり約 800 ms = 2 周期と
// なり, period=100 ms のときの約 370 ms と食い違った). 配信率を主張するなら
// この分離が要る.
static void pumpLink(AckState& st, uint32_t t0, int ack_timeout_ms) {
  uint8_t b[kRecLen];
  if (!st.inflight && g_count > 0) {
    packRec(b, g_q[g_head]);
    if (ble1507->writeNotify(b, kRecLen)) {
      st.inflight = true;
      st.inflight_id = g_q[g_head].id;
      st.inflight_t = millis();
    } else {
      ++st.send_fail;
    }
  }
  if (g_ackFlag) {
    const uint32_t a = g_ackId;
    g_ackFlag = false;
    if (st.inflight && a == st.inflight_id) {
      g_head = (g_head + 1) % kMaxQ;
      --g_count;
      ++st.acked;
      st.inflight = false;
      Serial.print("K "); Serial.print((unsigned long)a);
      Serial.print(" "); Serial.println((unsigned long)(millis() - t0));
      Serial.flush();
    }
  } else if (st.inflight && (millis() - st.inflight_t) > (uint32_t)ack_timeout_ms) {
    st.inflight = false;
    ++st.resends;
  }
}

static void runAck(int qmax, int n, int period_ms, int ack_timeout_ms) {
  g_qmax = (qmax < 1) ? 1 : ((qmax > kMaxQ) ? kMaxQ : qmax);
  g_head = g_tail = g_count = 0;
  g_ackFlag = false;

  Serial.println("#E15ACK_BEGIN"); Serial.flush();
  Serial.print("qmax="); Serial.println(g_qmax);
  Serial.print("n="); Serial.println(n);
  Serial.print("period_ms="); Serial.println(period_ms);
  Serial.print("ack_timeout_ms="); Serial.println(ack_timeout_ms);
  Serial.flush();

  long produced = 0, dropped_full = 0;
  int peak = 0;
  uint32_t seed = 12345u;
  AckState st = {false, 0, 0, 0, 0, 0};

  const uint32_t t0 = millis();
  int produced_n = 0;
  while (produced_n < n || g_count > 0) {
    const uint32_t tick = millis();

    if (produced_n < n) {
      Rec r = makeRec((uint32_t)produced_n, seed);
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

    // 全部積み終わってから 120 秒経っても掃けないなら打ち切る.
    if (produced_n >= n && g_count > 0 && (millis() - t0) > 120000) break;

    // 次の生成までの待ちを空回しにせず, ここでリンクを回し続ける.
    // これで 1 レコードあたりの配信時間が生成周期に量子化されなくなる.
    do {
      pumpLink(st, t0, ack_timeout_ms);
    } while (millis() - tick < (uint32_t)period_ms);
  }

  Serial.print("produced="); Serial.println(produced);
  Serial.print("acked="); Serial.println(st.acked);
  Serial.print("dropped_full="); Serial.println(dropped_full);
  Serial.print("resends="); Serial.println(st.resends);
  Serial.print("send_fail="); Serial.println(st.send_fail);
  Serial.print("residual_in_queue="); Serial.println(g_count);
  Serial.print("peak_queue="); Serial.println(peak);
  Serial.print("write_cb_count="); Serial.println((unsigned long)g_writeCbCount);
  Serial.print("elapsed_ms="); Serial.println((unsigned long)(millis() - t0));
  Serial.println("#E15ACK_END"); Serial.flush();
}

void setup() {
  Serial.begin(115200);
  Serial.setTimeout(2000);
  while (!Serial && millis() < 3000) { ; }
  ble1507 = BLE1507::getInstance();
  const bool ok = ble1507->begin(ble_name, addr, UUID_SERVICE, UUID_CHAR);
  ble1507->setWriteCallback(BleWriteCB);
  Serial.print("#BLE_BEGIN="); Serial.println(ok ? 1 : 0); Serial.flush();
}

void loop() {
  static bool greeted = false;
  if (!greeted) { Serial.println("#BLELINK_READY"); Serial.flush(); greeted = true; }

  char line[96];
  readLine(line, sizeof(line), 1000);
  if (line[0] == 0) return;

  if (strncmp(line, "E15UNACK ", 9) == 0) {
    int n = 1000, per = 20;
    sscanf(line + 9, "%d %d", &n, &per);
    runUnack(n, per);
  } else if (strncmp(line, "E15ACK ", 7) == 0) {
    int qmax = 64, n = 1000, per = 20, ato = 500;
    sscanf(line + 7, "%d %d %d %d", &qmax, &n, &per, &ato);
    runAck(qmax, n, per, ato);
  } else if (strncmp(line, "E15STAT", 7) == 0) {
    Serial.print("notify_enabled="); Serial.println(ble1507->is_ble_notify_enabled() ? 1 : 0);
    Serial.print("write_cb_count="); Serial.println((unsigned long)g_writeCbCount);
    Serial.print("ble_name="); Serial.println(ble_name);
    Serial.flush();
  } else if (strncmp(line, "E15UNBOND", 9) == 0) {
    Serial.print("removeBondInfo="); Serial.println(ble1507->removeBondInfo() ? 1 : 0);
    Serial.flush();
  }
}
