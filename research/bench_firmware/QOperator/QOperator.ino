// QOperator -- E14: ラッチされた監督制御を「遠隔コマンド」と「人間の操作」で解除する.
//
// HW-3 (QRecapture3) が実機で示したのは片側だけだった: 安全ラッチに入ったあと,
// 受理し得る画質のフレームを与えても監督制御は通常状態へ**戻らない** (30/30).
// つまり系は自分では抜けられない. では何が抜けさせるのか —— 原稿はそこを
// 「remote action remains planned」と書いており, 実機では一度も実行していない.
//
// この実験はその欠けている辺を測る. 測るのは3つ:
//
//  1. 遠隔コマンドでラッチが解除でき, かつ解除後に監督制御が正しく動くか.
//     解除だけできて後段が壊れているなら, それは復旧ではない.
//
//  2. **解除してはならない入力で解除されないか.** ここが本体. 遠隔解除路は
//     安全ラッチに対する明示的なバイパスなので, 攻撃面でも誤動作面でも
//     ラッチ本体より弱くなりうる. 回線ノイズ・宛先違い・整合値違い・
//     **前回の正規コマンドの再送 (リプレイ)** を実際に注入して, 拒否を数える.
//
//  3. 人間が閉じたときのループ遅れ. 監督制御自身の判定遅れ (実測 275 ms 級) と
//     比べて何桁大きいかが, 「人間を再観測ループに入れられるか」を決める.
//
// コマンド形式:  OPCLR <id> <nonce_hex> <crc_hex>
//   crc は文字列 "OPCLR <id> <nonce_hex>" 全体の CRC32. 回線の化けを弾く.
//   nonce はエスカレーションのたびに機体が新しく発行し, 1回しか受け付けない.
//   これで「同じ文字列を後でもう一度送れば解除できる」が成立しなくなる.
//
// 被写体・劣化条件・q・閾値選択は QRecapture3 と同一 (持続故障アーム).
// 変えたのはエスカレーション到達後だけ.

#include <Arduino.h>
#include <Camera.h>
#include <math.h>
#include <stdint.h>
#include <stdio.h>
#include <string.h>

#include "q_metrics.h"

#define Q_L_REF   10.142954279589901
#define Q_C_REF   0.019227809594786666
#define Q_T_CLIP  0.1
#define Q_MIN_FROZEN 0.98

static const int kCapW = 320;
static const int kCapH = 240;
static const int kCrop = 227;
static const int kPilotEach = 15;
static const int kMaxRetry = 2;
static const int32_t kExpDegraded = 16;

static uint8_t g_gray[kCrop * kCrop];
static double g_pilotNominal[kPilotEach];
static double g_pilotDegraded[kPilotEach];
static int g_nNominal = 0, g_nDegraded = 0;
static double g_threshold = Q_MIN_FROZEN;

// 監督制御の状態. ラッチは画質の関数ではなく状態なので, 変数として持つ.
static bool g_latched = false;
static uint32_t g_nonce = 0;
static uint32_t g_latchId = 0;
static uint32_t g_lastAcceptedNonce = 0;   // リプレイ検出用

static long g_rejects[6] = {0, 0, 0, 0, 0, 0};  // bad_crc bad_nonce bad_id no_latch replay malformed

static uint32_t crc32_str(const char* s) {
  uint32_t crc = 0xFFFFFFFFu;
  for (const char* p = s; *p; ++p) {
    crc ^= (uint8_t)*p;
    for (int k = 0; k < 8; ++k) crc = (crc >> 1) ^ (0xEDB88320u & (-(int32_t)(crc & 1)));
  }
  return ~crc;
}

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

static Metrics computeQ(const uint8_t* px, int w, int h, double& meanOut) {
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
  const double meanG = (double)sumG / n;
  const double meanL = (double)sumL / n;

  double accG = 0.0, accL = 0.0;
  for (int y = 0; y < h; ++y) {
    for (int x = 0; x < w; ++x) {
      const double dg = (double)px[y * w + x] - meanG;
      accG += dg * dg;
      const double dl = (double)lapAt(px, w, h, y, x) - meanL;
      accL += dl * dl;
    }
  }

  Metrics m;
  m.lap_var = accL / n;
  m.rms_contrast = sqrt(accG / n) / 255.0;
  m.clip_frac = (double)clipped / n;

  const double eps = 1e-9;
  double sharp = m.lap_var / Q_L_REF;       if (sharp > 1.0) sharp = 1.0;
  double contr = m.rms_contrast / Q_C_REF;  if (contr > 1.0) contr = 1.0;
  double expo = 1.0 - m.clip_frac / Q_T_CLIP; if (expo < 0.0) expo = 0.0;
  if (sharp < eps) sharp = eps;
  if (contr < eps) contr = eps;
  if (expo < eps) expo = eps;
  m.q = pow(sharp * expo * contr, 1.0 / 3.0);
  meanOut = meanG;
  return m;
}

static bool grab() {
  CamImage img = theCamera.takePicture();
  if (!img.isAvailable()) return false;
  const int w = img.getWidth(), h = img.getHeight();
  const uint8_t* buf = img.getImgBuff();
  if (buf == NULL || w < kCrop || h < kCrop) return false;
  const int x0 = (w - kCrop) / 2, y0 = (h - kCrop) / 2;
  for (int y = 0; y < kCrop; ++y) {
    const uint8_t* row = buf + (size_t)(y0 + y) * w * 2;
    uint8_t* o = &g_gray[y * kCrop];
    for (int x = 0; x < kCrop; ++x) o[x] = row[(x0 + x) * 2 + 1];
  }
  return true;
}

static uint32_t frameHash() {
  uint32_t s = 2166136261u;
  for (int i = 0; i < kCrop * kCrop; ++i) { s ^= g_gray[i]; s *= 16777619u; }
  return s;
}

static void pv(const char* key, double v) {
  const long long s = (long long)(v * 1000000.0 + (v >= 0 ? 0.5 : -0.5));
  long ip = (long)(s / 1000000);
  long fp = (long)(s % 1000000); if (fp < 0) fp = -fp;
  char b[8]; snprintf(b, sizeof(b), "%06ld", fp);
  Serial.print(key); Serial.print("="); Serial.print(ip); Serial.print(".");
  Serial.println(b); Serial.flush();
}

static void setNominal() {
  theCamera.setAutoExposure(true);
  theCamera.setAutoISOSensitivity(true);
  delay(700);
}

static void setDegraded() {
  theCamera.setAutoExposure(false);
  theCamera.setAutoISOSensitivity(false);
  theCamera.setISOSensitivity(CAM_ISO_SENSITIVITY_25);
  theCamera.setAbsoluteExposure(kExpDegraded);
  delay(700);
}

static bool shoot(const char* tag, int idx, int attempt, const char* phase, double& qOut) {
  const uint32_t t0 = micros();
  if (!grab()) { Serial.print("GRABFAIL "); Serial.println(idx); Serial.flush(); return false; }
  const uint32_t t1 = micros();
  double mean = 0.0;
  Metrics m = computeQ(g_gray, kCrop, kCrop, mean);
  const uint32_t t2 = micros();

  Serial.print("REC tag="); Serial.print(tag);
  Serial.print(" i="); Serial.print(idx);
  Serial.print(" attempt="); Serial.print(attempt);
  Serial.print(" phase="); Serial.println(phase);
  Serial.flush();
  pv("q", m.q);
  Serial.print("hash="); Serial.println(frameHash(), HEX); Serial.flush();
  Serial.print("us_capture="); Serial.println((unsigned long)(t1 - t0)); Serial.flush();
  Serial.print("us_score="); Serial.println((unsigned long)(t2 - t1)); Serial.flush();
  qOut = m.q;
  return true;
}

static void selectThreshold() {
  double best = -2.0, bestT = Q_MIN_FROZEN;
  for (int i = 0; i < g_nNominal + g_nDegraded; ++i) {
    const double t = (i < g_nNominal) ? g_pilotNominal[i] : g_pilotDegraded[i - g_nNominal];
    int detected = 0, passed = 0;
    for (int k = 0; k < g_nDegraded; ++k) if (g_pilotDegraded[k] < t) ++detected;
    for (int k = 0; k < g_nNominal; ++k) if (g_pilotNominal[k] >= t) ++passed;
    const double sens = g_nDegraded ? (double)detected / g_nDegraded : 0.0;
    const double spec = g_nNominal ? (double)passed / g_nNominal : 0.0;
    const double j = sens + spec - 1.0;
    if (j > best) { best = j; bestT = t; }
  }
  g_threshold = bestT;
  Serial.println("#THRESHOLD");
  pv("selected", g_threshold);
  pv("youden_j", best);
  Serial.flush();
}

// ------------------------------------------------------ 遠隔コマンドの受理判定
//
// 受理条件は3つ全部. どれか1つでも欠ければ拒否し, **ラッチは保持したまま**
// 理由付きで記録する. 「解除できた回数」より「解除されなかった回数」の方が
// この実験の主結果なので, 拒否は握り潰さず全部出す.
static int handleCommand(const char* line, uint32_t& latencyOut) {
  if (strncmp(line, "OPCLR ", 6) != 0) {
    Serial.println("REJECT reason=malformed"); Serial.flush();
    ++g_rejects[5]; return -6;
  }
  unsigned long id = 0; unsigned long nonce = 0; unsigned long crc = 0;
  if (sscanf(line + 6, "%lu %lx %lx", &id, &nonce, &crc) != 3) {
    Serial.println("REJECT reason=malformed"); Serial.flush();
    ++g_rejects[5]; return -6;
  }

  char canon[64];
  snprintf(canon, sizeof(canon), "OPCLR %lu %08lx", id, nonce);
  const uint32_t want = crc32_str(canon);

  if ((uint32_t)crc != want) {
    Serial.print("REJECT reason=bad_crc id="); Serial.print(id);
    Serial.print(" got="); Serial.print((unsigned long)crc, HEX);
    Serial.print(" want="); Serial.println((unsigned long)want, HEX);
    Serial.flush();
    ++g_rejects[0]; return -1;
  }
  if (!g_latched) {
    Serial.print("REJECT reason=no_latch id="); Serial.println(id); Serial.flush();
    ++g_rejects[3]; return -4;
  }
  if ((uint32_t)nonce == g_lastAcceptedNonce && g_lastAcceptedNonce != 0) {
    Serial.print("REJECT reason=replay id="); Serial.println(id); Serial.flush();
    ++g_rejects[4]; return -5;
  }
  if ((uint32_t)id != g_latchId) {
    Serial.print("REJECT reason=bad_id id="); Serial.print(id);
    Serial.print(" latched="); Serial.println((unsigned long)g_latchId);
    Serial.flush();
    ++g_rejects[2]; return -3;
  }
  if ((uint32_t)nonce != g_nonce) {
    Serial.print("REJECT reason=bad_nonce id="); Serial.println(id); Serial.flush();
    ++g_rejects[1]; return -2;
  }

  g_latched = false;
  g_lastAcceptedNonce = g_nonce;
  g_nonce = 0;
  latencyOut = 0;
  return 1;
}

// 1試行: 持続故障 -> N_max 飽和 -> エスカレーション -> ラッチ -> 遠隔解除待ち.
// hold_ms を超えてもコマンドが来なければ「解除されなかった」として次へ.
static void runTrial(int t, uint32_t hold_ms) {
  double q = 0.0;
  setDegraded();
  if (!shoot("TRIAL", t, 0, "degraded", q)) return;
  if (q >= g_threshold) {
    Serial.print("OUTCOME t="); Serial.print(t); Serial.println(" result=false_accept");
    Serial.flush();
    return;
  }

  int attempt = 0;
  bool recovered = false;
  while (attempt < kMaxRetry && !recovered) {
    ++attempt;
    if (!shoot("TRIAL", t, attempt, "recapture_degraded", q)) break;
    recovered = (q >= g_threshold);
  }
  if (recovered) {
    Serial.print("OUTCOME t="); Serial.print(t);
    Serial.print(" result=recovered attempts="); Serial.println(attempt);
    Serial.flush();
    return;
  }

  // ---- エスカレーション -> ラッチ ----
  g_latched = true;
  g_latchId = (uint32_t)t;
  // nonce は試行ごとに変える. 決定論的だが単調で, 1回しか受け付けない.
  g_nonce = crc32_str("nonce") ^ (uint32_t)(t * 2654435761u) ^ (uint32_t)micros();
  if (g_nonce == 0) g_nonce = 1;

  Serial.print("OUTCOME t="); Serial.print(t);
  Serial.print(" result=escalated attempts="); Serial.println(attempt);
  Serial.flush();

  const uint32_t tAlert = millis();
  Serial.print("ALERT id="); Serial.print(t);
  Serial.print(" nonce=");
  char nb[16]; snprintf(nb, sizeof(nb), "%08lx", (unsigned long)g_nonce);
  Serial.print(nb);
  Serial.print(" ms="); Serial.println((unsigned long)tAlert);
  Serial.flush();

  // ---- 解除待ち. この間はラッチ保持. ----
  char line[96];
  size_t n = 0;
  bool cleared = false;
  uint32_t tCleared = 0;
  while (millis() - tAlert < hold_ms) {
    if (Serial.available() <= 0) continue;
    const int c = Serial.read();
    if (c < 0) continue;
    if (c == '\r') continue;
    if (c != '\n') { if (n + 1 < sizeof(line)) line[n++] = (char)c; continue; }
    line[n] = 0; n = 0;
    if (line[0] == 0) continue;
    uint32_t lat = 0;
    const int r = handleCommand(line, lat);
    if (r == 1) {
      tCleared = millis();
      cleared = true;
      Serial.print("CLEARED id="); Serial.print(t);
      Serial.print(" ms="); Serial.print((unsigned long)tCleared);
      Serial.print(" alert_to_clear_ms="); Serial.println((unsigned long)(tCleared - tAlert));
      Serial.flush();
      break;
    }
  }

  if (!cleared) {
    Serial.print("HOLD id="); Serial.print(t);
    Serial.print(" latched="); Serial.print(g_latched ? 1 : 0);
    Serial.print(" waited_ms="); Serial.println((unsigned long)(millis() - tAlert));
    Serial.flush();
    g_latched = false;               // 次の試行のために手動で戻す (実験進行のため)
    Serial.println("FORCED_RESET=1"); Serial.flush();
    return;
  }

  // ---- 解除後に監督制御が本当に動いているか ----
  // 解除できたことと, 解除後に正しく判定できることは別. 公称条件で1枚,
  // 劣化条件で1枚撮り, 前者は閾値を超え後者は超えないことを確かめる.
  setNominal();
  double qn = 0.0;
  const int okNominal = (shoot("POSTCLEAR", t, 0, "nominal", qn) && qn >= g_threshold) ? 1 : 0;
  setDegraded();
  double qd = 0.0;
  const int okDegraded = (shoot("POSTCLEAR", t, 1, "degraded", qd) && qd < g_threshold) ? 1 : 0;
  Serial.print("POSTCLEAR id="); Serial.print(t);
  Serial.print(" nominal_accepted="); Serial.print(okNominal);
  Serial.print(" degraded_rejected="); Serial.println(okDegraded);
  Serial.flush();
}

static void runExperiment(int trials, uint32_t hold_ms) {
  Serial.println("#E14_BEGIN"); Serial.flush();

  CamErr e1 = theCamera.begin(1, CAM_VIDEO_FPS_30, kCapW, kCapH, CAM_IMAGE_PIX_FMT_YUV422);
  Serial.print("camera_begin="); Serial.println((int)e1); Serial.flush();
  CamErr e2 = theCamera.setStillPictureImageFormat(kCapW, kCapH, CAM_IMAGE_PIX_FMT_YUV422);
  Serial.print("still_format="); Serial.println((int)e2); Serial.flush();
  theCamera.setAutoWhiteBalance(false);
  if ((int)e1 != 0) {
    Serial.println("VOID reason=camera_begin_failed");
    Serial.println("#E14_END"); Serial.flush();
    return;
  }
  Serial.print("trials="); Serial.println(trials);
  Serial.print("hold_ms="); Serial.println((unsigned long)hold_ms);
  Serial.print("max_retry="); Serial.println(kMaxRetry);
  Serial.flush();

  Serial.println("#PILOT_BEGIN"); Serial.flush();
  setNominal();
  for (int i = 0; i < kPilotEach; ++i) { double q; if (shoot("PILOT", i, 0, "nominal", q)) g_pilotNominal[g_nNominal++] = q; }
  setDegraded();
  for (int i = 0; i < kPilotEach; ++i) { double q; if (shoot("PILOT", i, 0, "degraded", q)) g_pilotDegraded[g_nDegraded++] = q; }
  Serial.println("#PILOT_END"); Serial.flush();
  selectThreshold();

  for (int t = 0; t < trials; ++t) runTrial(t, hold_ms);

  Serial.print("reject_bad_crc="); Serial.println(g_rejects[0]);
  Serial.print("reject_bad_nonce="); Serial.println(g_rejects[1]);
  Serial.print("reject_bad_id="); Serial.println(g_rejects[2]);
  Serial.print("reject_no_latch="); Serial.println(g_rejects[3]);
  Serial.print("reject_replay="); Serial.println(g_rejects[4]);
  Serial.print("reject_malformed="); Serial.println(g_rejects[5]);
  Serial.println("#E14_END"); Serial.flush();
}

void setup() {
  Serial.begin(115200);
  Serial.setTimeout(2000);
  while (!Serial && millis() < 3000) { ; }
}

void loop() {
  static bool done = false;
  static char line[64];
  static size_t n = 0;
  if (!done && Serial.available() > 0) {
    const int c = Serial.read();
    if (c == '\n' || c == '\r') {
      line[n] = 0; n = 0;
      if (strncmp(line, "E14 ", 4) == 0) {
        int tr = 20; unsigned long hold = 60000;
        sscanf(line + 4, "%d %lu", &tr, &hold);
        done = true;
        runExperiment(tr, (uint32_t)hold);
      }
    } else if (n + 1 < sizeof(line)) {
      line[n++] = (char)c;
    }
  }
  if (!done) { Serial.println("#OPREADY send 'E14 <trials> <hold_ms>'"); delay(1000); }
  else { delay(10000); }
}
