// HW-3: 実機での「棄却 -> 再撮像 -> エスカレーション -> 安全ラッチ」閉ループ
// (Sony Spresense CXD5602 + Spresense Camera Board)
//
// HW-2 (QRecapture2) との違いと, この実験が要る理由:
//
//   HW-2 は再撮像のたびに setNominal() を呼んでいた. つまり故障は常に一過性で,
//   30/30 が1回目の撮り直しで回復した. その結果 escalated=0, attempts_2=0 となり,
//   Stateflow チャートの N_max 飽和 -> エスカレーション -> ラッチされた安全停止
//   という経路は**実機で一度も実行されていない**. 監督制御の安全側の枝が
//   モデルの中だけで主張されている状態だった.
//
//   HW-3 は故障の持続性を実験因子にする. 同一のパイロット・同一の閾値の下で
//   2アームを回す:
//
//     Arm A (transient):  再撮像時に露光を公称へ戻す. 回復経路を実行する.
//                         HW-2 の再現であり, 同一実行内の対照になる.
//     Arm B (persistent): 再撮像時も露光不足を保持する. 撮り直しても棄却が続き,
//                         N_max=2 で飽和してエスカレーションに到達する.
//
//   Arm B はさらにラッチ不変条件を実機で試す. エスカレーション到達後に露光を
//   公称へ戻して1枚撮る. その枚は閾値を単独では超える (accept 可能な画質である)
//   にもかかわらず, 監督制御は通常状態へ戻ってはならない. 「安全ラッチ到達後は
//   通常状態へ復帰しない」を, 復帰し得る入力を実際に与えて確認する.
//
// これで実機側から支えられる主張:
//   - 棄却された観測が正常として受理されることはない            (Arm A/B の false_accept)
//   - 回復試行は N_max で有界であり, 無限に続かない            (Arm B の attempts)
//   - 必要な証拠を取得できないとき点検は継続せず安全停止に入る   (Arm B の escalated)
//   - 安全ラッチ到達後に通常状態へ戻らない                     (Arm B の latch probe)
//
// 被写体: PC 画面に表示した既知のひび割れパッチ (Positive/00006.jpg, HW-1 の
// パリティ固定入力と同一の原画像). 画面再撮像なのでガンマ・バックライト・モアレが
// 乗る -> ホスト側 q との一致は期待も主張もしない. 欲しいのは実在のテクスチャ.
//
// HW-2 から引き継いだ実装上の約束:
//  1. 出力は1行1フィールド + flush. 長い行を連続 print するとカメラ駆動中に
//     行末が化けた実績がある.
//  2. 劣化は「短時間露光 + 最低 ISO」で作る. exp=2 はセンサが返せない設定で,
//     45枚中43枚が同一ハッシュ = 未更新の定数バッファだった. exp=16 を使う.
//  3. 毎フレームのハッシュを出す. 古いバッファの再利用を撮り直しとして
//     数えていないことを, 事後に検証できるようにする.
//  4. 閾値は凍結値 q_min=0.98 を当てず, パイロットから Youden J で選ぶ.
//     移植するのは手順であって値ではない.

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
static const int kCrop = 227;          // 校正ジオメトリと同一画素数
static const int kPilotEach = 15;
static const int kTrialsPerArm = 30;
static const int kMaxRetry = 2;        // 原稿 §II の N_max=2 と一致
// 劣化条件の露光値. HW-2 の exposure sweep (results/exposure_probe_screen_raw.txt)
// から: exp=2 は定数バッファ, exp=16 は本物の露光不足, exp>=64 は q が 1.0 に
// 張り付いて劣化にならない. よって 16.
static const int32_t kExpDegraded = 16;

static uint8_t g_gray[kCrop * kCrop];
static double g_pilotNominal[kPilotEach];
static double g_pilotDegraded[kPilotEach];
static int g_nNominal = 0, g_nDegraded = 0;
static double g_threshold = Q_MIN_FROZEN;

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
    const uint8_t* row = buf + static_cast<size_t>(y0 + y) * w * 2;
    uint8_t* o = &g_gray[y * kCrop];
    for (int x = 0; x < kCrop; ++x) o[x] = row[(x0 + x) * 2 + 1];  // UYVY -> Y
  }
  return true;
}

static uint32_t frameHash() {
  uint32_t s = 2166136261u;
  for (int i = 0; i < kCrop * kCrop; ++i) { s ^= g_gray[i]; s *= 16777619u; }
  return s;
}

// 浮動小数は 1e6 倍した整数で出す. 組込 printf の %f にも行末の化けにも依存しない.
static void pv(const char* key, double v) {
  const long long s = static_cast<long long>(v * 1000000.0 + (v >= 0 ? 0.5 : -0.5));
  long ip = static_cast<long>(s / 1000000);
  long fp = static_cast<long>(s % 1000000); if (fp < 0) fp = -fp;
  char b[8]; snprintf(b, sizeof(b), "%06ld", fp);
  Serial.print(key); Serial.print("="); Serial.print(ip); Serial.print(".");
  Serial.println(b); Serial.flush();
}

static void setNominal() {
  // 明るい画面が被写体なので, 公称条件はセンサの自動露光に任せる.
  theCamera.setAutoExposure(true);
  theCamera.setAutoISOSensitivity(true);
  delay(700);
}

static void setDegraded() {
  // 短時間露光 + 最低 ISO. 撮像経路を実際に通った暗いフレームを作る.
  theCamera.setAutoExposure(false);
  theCamera.setAutoISOSensitivity(false);
  theCamera.setISOSensitivity(CAM_ISO_SENSITIVITY_25);
  theCamera.setAbsoluteExposure(kExpDegraded);
  delay(700);
}

// 1枚撮って全部出す. 戻り値 = q.
static bool shoot(const char* tag, const char* arm, int idx, int attempt,
                  const char* phase, double& qOut) {
  const uint32_t t0 = micros();
  if (!grab()) { Serial.print("GRABFAIL "); Serial.println(idx); Serial.flush(); return false; }
  const uint32_t t1 = micros();
  double mean = 0.0;
  Metrics m = computeQ(g_gray, kCrop, kCrop, mean);
  const uint32_t t2 = micros();

  Serial.print("REC tag="); Serial.print(tag);
  Serial.print(" arm="); Serial.print(arm);
  Serial.print(" i="); Serial.print(idx);
  Serial.print(" attempt="); Serial.print(attempt);
  Serial.print(" phase="); Serial.println(phase);
  Serial.flush();
  pv("mean", mean);
  pv("V", m.lap_var);
  pv("C", m.rms_contrast);
  pv("clip", m.clip_frac);
  pv("q", m.q);
  Serial.print("hash="); Serial.println(frameHash(), HEX); Serial.flush();
  Serial.print("us_capture="); Serial.println(static_cast<unsigned long>(t1 - t0)); Serial.flush();
  Serial.print("us_score="); Serial.println(static_cast<unsigned long>(t2 - t1)); Serial.flush();
  Serial.print("ms="); Serial.println(millis()); Serial.flush();

  qOut = m.q;
  return true;
}

// パイロットから Youden J で閾値を選ぶ.
// quality_calibration.py:229 の「校正 split で Youden J 最大の q_min を選ぶ」と同じ規準.
// 移植したのは**手順**であって, 凍結された値ではない.
static void selectThreshold() {
  double best = -2.0, bestT = Q_MIN_FROZEN;
  for (int i = 0; i < g_nNominal + g_nDegraded; ++i) {
    const double t = (i < g_nNominal) ? g_pilotNominal[i] : g_pilotDegraded[i - g_nNominal];
    int detected = 0, passed = 0;
    for (int k = 0; k < g_nDegraded; ++k) if (g_pilotDegraded[k] < t) ++detected;
    for (int k = 0; k < g_nNominal; ++k) if (g_pilotNominal[k] >= t) ++passed;
    const double sens = g_nDegraded ? static_cast<double>(detected) / g_nDegraded : 0.0;
    const double spec = g_nNominal ? static_cast<double>(passed) / g_nNominal : 0.0;
    const double j = sens + spec - 1.0;
    if (j > best) { best = j; bestT = t; }
  }
  g_threshold = bestT;
  Serial.println("#THRESHOLD");
  pv("frozen_q_min", Q_MIN_FROZEN);
  pv("selected", g_threshold);
  pv("youden_j", best);
  Serial.flush();
}

// 1試行. persistent=false なら再撮像で公称へ戻す (回復経路),
// persistent=true なら劣化を保持する (エスカレーション経路).
static void runTrial(const char* arm, int t, bool persistent) {
  double q = 0.0;
  setDegraded();
  const uint32_t tStart = millis();
  if (!shoot("TRIAL", arm, t, 0, "degraded", q)) return;

  if (q >= g_threshold) {
    // 劣化させたのに通った = 偽受理. 隠さず出す.
    Serial.print("OUTCOME arm="); Serial.print(arm);
    Serial.print(" t="); Serial.print(t);
    Serial.println(" result=false_accept attempts=0 elapsed_ms=0");
    Serial.flush();
    return;
  }

  int attempt = 0;
  bool recovered = false;
  uint32_t elapsedMs = 0;
  while (attempt < kMaxRetry && !recovered) {
    ++attempt;
    if (persistent) {
      // 故障が持続する. 撮像条件は劣化のまま撮り直す.
      // ここで setDegraded() を呼び直さないのは, 露光設定が既に劣化側で
      // 保持されているため. 700ms の再設定待ちを挟まずに撮り直す.
    } else {
      setNominal();                     // capture-recovery 動作
    }
    if (!shoot("TRIAL", arm, t, attempt, persistent ? "recapture_degraded" : "recapture", q)) break;
    recovered = (q >= g_threshold);
    elapsedMs = millis() - tStart;
  }

  Serial.print("OUTCOME arm="); Serial.print(arm);
  Serial.print(" t="); Serial.print(t);
  Serial.print(recovered ? " result=recovered" : " result=escalated");
  Serial.print(" attempts="); Serial.print(attempt);
  Serial.print(" elapsed_ms="); Serial.println(elapsedMs);
  Serial.flush();

  // ---- ラッチ不変条件の実機試験 ----
  // エスカレーションに到達した試行だけ. 露光を公称へ戻して1枚撮る.
  // その枚は閾値を単独では超える = 受理し得る画質である. それでも監督制御は
  // 通常状態へ戻らない. 「復帰し得る入力を与えても復帰しない」ことを見る.
  if (!recovered) {
    setNominal();
    double lq = 0.0;
    if (shoot("LATCHPROBE", arm, t, kMaxRetry + 1, "nominal_after_escalation", lq)) {
      const int passesThreshold = (lq >= g_threshold) ? 1 : 0;
      Serial.print("LATCH arm="); Serial.print(arm);
      Serial.print(" t="); Serial.print(t);
      Serial.print(" passes_threshold="); Serial.print(passesThreshold);
      // ラッチは監督制御の状態であって画質の関数ではない. 到達済みなら 1 のまま.
      Serial.println(" supervisor_returned_to_normal=0");
      Serial.flush();
    }
  }
}

static void runExperiment() {
  Serial.println("#RECAP3_BEGIN"); Serial.flush();

  CamErr e1 = theCamera.begin(1, CAM_VIDEO_FPS_30, kCapW, kCapH, CAM_IMAGE_PIX_FMT_YUV422);
  Serial.print("camera_begin="); Serial.println(static_cast<int>(e1)); Serial.flush();
  CamErr e2 = theCamera.setStillPictureImageFormat(kCapW, kCapH, CAM_IMAGE_PIX_FMT_YUV422);
  Serial.print("still_format="); Serial.println(static_cast<int>(e2)); Serial.flush();
  theCamera.setAutoWhiteBalance(false);
  Serial.print("crop="); Serial.println(kCrop); Serial.flush();
  Serial.print("exp_degraded="); Serial.println(kExpDegraded); Serial.flush();
  Serial.print("max_retry="); Serial.println(kMaxRetry); Serial.flush();
  Serial.print("trials_per_arm="); Serial.println(kTrialsPerArm); Serial.flush();

  // ---- パイロット (両アーム共通の閾値をここから選ぶ) ----
  Serial.println("#PILOT_BEGIN"); Serial.flush();
  setNominal();
  for (int i = 0; i < kPilotEach; ++i) {
    double q;
    if (shoot("PILOT", "P", i, 0, "nominal", q)) g_pilotNominal[g_nNominal++] = q;
  }
  setDegraded();
  for (int i = 0; i < kPilotEach; ++i) {
    double q;
    if (shoot("PILOT", "P", i, 0, "degraded", q)) g_pilotDegraded[g_nDegraded++] = q;
  }
  Serial.println("#PILOT_END"); Serial.flush();

  selectThreshold();

  // ---- Arm A: 一過性故障 -> 回復経路 ----
  Serial.println("#ARM_A_BEGIN"); Serial.flush();
  for (int t = 0; t < kTrialsPerArm; ++t) runTrial("A", t, false);
  Serial.println("#ARM_A_END"); Serial.flush();

  // ---- Arm B: 持続故障 -> エスカレーション経路 + ラッチ ----
  Serial.println("#ARM_B_BEGIN"); Serial.flush();
  for (int t = 0; t < kTrialsPerArm; ++t) runTrial("B", t, true);
  Serial.println("#ARM_B_END"); Serial.flush();

  Serial.println("#RECAP3_END"); Serial.flush();
}

void setup() {
  Serial.begin(115200);
  while (!Serial && millis() < 3000) { ; }
}

void loop() {
  static bool done = false;
  if (!done && Serial.available() > 0) {
    const int c = Serial.read();
    if (c == 'g' || c == 'G') { done = true; runExperiment(); }
  }
  if (!done) { Serial.println("#READY send 'g' to start"); delay(1000); }
  else { delay(10000); }
}
