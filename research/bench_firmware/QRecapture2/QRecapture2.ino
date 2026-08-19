// HW-2: 実機での「棄却 -> 再撮像」閉ループ (Sony Spresense + Spresense Camera Board)
//
// 原稿 §V の「次の実験は物理でなければならない: 棄却された観測が実際の再撮像を
// 引き起こし, 回復確率とレイテンシが端から端まで測られること」に対応する実験.
//
// 被写体: PC 画面に表示した既知のひび割れパッチ (Positive/00006.jpg, HW-1 の
// パリティ固定入力と同一の原画像). 画面再撮像なのでガンマ・バックライト・モアレが
// 乗る -> ホスト側 q との一致は期待も主張もしない. 欲しいのは実在のテクスチャ.
//
// 前回からの修正:
//  1. 出力を1行1フィールド + flush にした. 長い行を連続 print すると
//     カメラ駆動中に行末が化けた (K=/Q= が不正なビット列になった) 実績がある.
//  2. 劣化は「短時間露光 + 最低 ISO」で作る. 前回 exp=4 だけでは
//     40 枚すべて同一ハッシュ = センサ出力ですらない定数バッファを掴んでいた.
//     毎フレームのハッシュと平均輝度を出して, 本物であることを毎回示す.
//  3. 閾値は凍結値 q_min=0.98 を当てない. パイロットから Youden J で選ぶ.
//     凍結値が移らないこと自体が原稿 §V の所見 (校正ジオメトリは閾値の一部) と
//     整合するので, 手順が移って値が移らないことを正直に出す.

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
static const int kTrials = 30;
static const int kMaxRetry = 2;        // 原稿 §II の N_max=2 と一致
// 劣化条件の露光値.
//
// 最初 2 を使ったが, これはセンサが返せない設定で, 45 枚中 43 枚が同一ハッシュ
// (mean=30.00, V=0, C=0 = 全画素同値) になった. 実センサ出力にノイズが乗らない
// ことはありえないので, あれは未更新の定数バッファだった.
// 明るい被写体に対して露光をスイープしたところ (results/exposure_probe_screen_raw.txt):
//   exp=2  -> min=max=16, 3枚とも同一ハッシュ   = センサ出力ではない
//   exp=16 -> min 16..21 / max 22..29, 全て相異なる = 本物の露光不足フレーム
//   exp>=64 -> V も C も正規化基準を超えて飽和し, q が 1.0 に張り付く = 劣化にならない
// よって 16 を使う. 露光不足による実際のコントラスト・鮮鋭度の低下が測れる.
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

static void runExperiment() {
  Serial.println("#RECAP2_BEGIN"); Serial.flush();

  CamErr e1 = theCamera.begin(1, CAM_VIDEO_FPS_30, kCapW, kCapH, CAM_IMAGE_PIX_FMT_YUV422);
  Serial.print("camera_begin="); Serial.println(static_cast<int>(e1)); Serial.flush();
  CamErr e2 = theCamera.setStillPictureImageFormat(kCapW, kCapH, CAM_IMAGE_PIX_FMT_YUV422);
  Serial.print("still_format="); Serial.println(static_cast<int>(e2)); Serial.flush();
  theCamera.setAutoWhiteBalance(false);
  Serial.print("crop="); Serial.println(kCrop); Serial.flush();
  Serial.print("exp_degraded="); Serial.println(kExpDegraded); Serial.flush();
  Serial.print("max_retry="); Serial.println(kMaxRetry); Serial.flush();

  // ---- パイロット ----
  Serial.println("#PILOT_BEGIN"); Serial.flush();
  setNominal();
  for (int i = 0; i < kPilotEach; ++i) {
    double q;
    if (shoot("PILOT", i, 0, "nominal", q)) g_pilotNominal[g_nNominal++] = q;
  }
  setDegraded();
  for (int i = 0; i < kPilotEach; ++i) {
    double q;
    if (shoot("PILOT", i, 0, "degraded", q)) g_pilotDegraded[g_nDegraded++] = q;
  }
  Serial.println("#PILOT_END"); Serial.flush();

  selectThreshold();

  // ---- 閉ループ試行 ----
  Serial.println("#TRIALS_BEGIN"); Serial.flush();
  for (int t = 0; t < kTrials; ++t) {
    double q;
    setDegraded();
    const uint32_t tStart = millis();
    if (!shoot("TRIAL", t, 0, "degraded", q)) continue;

    if (q >= g_threshold) {
      // 劣化させたのに通った = 偽受理. 隠さず出す.
      Serial.print("OUTCOME t="); Serial.print(t);
      Serial.println(" result=false_accept attempts=0 recovery_ms=0");
      Serial.flush();
      continue;
    }

    int attempt = 0;
    bool recovered = false;
    uint32_t recoveryMs = 0;
    while (attempt < kMaxRetry && !recovered) {
      ++attempt;
      setNominal();                       // capture-recovery 動作
      if (!shoot("TRIAL", t, attempt, "recapture", q)) break;
      recovered = (q >= g_threshold);
      recoveryMs = millis() - tStart;
    }

    Serial.print("OUTCOME t="); Serial.print(t);
    Serial.print(recovered ? " result=recovered" : " result=escalated");
    Serial.print(" attempts="); Serial.print(attempt);
    Serial.print(" recovery_ms="); Serial.println(recoveryMs);
    Serial.flush();
  }
  Serial.println("#TRIALS_END"); Serial.flush();
  Serial.println("#RECAP2_END"); Serial.flush();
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
