// HW-2: 実機での「棄却 -> 再撮像」閉ループ (Sony Spresense + Spresense Camera Board)
//
// 原稿 §V が「次の実験は物理でなければならない: 棄却された観測が実際の再撮像を
// 引き起こし, 回復確率・レイテンシが端から端まで測られること」と書いている,
// その実験.
//
// 設計上の判断:
//
// 1. 撮像は YUV422 の静止画で取る (JPEG ではない).
//    既存ファームは JPEG しか取れず, それが「実機では推論が成立しない」理由だった.
//    setStillPictureImageFormat(..., CAM_IMAGE_PIX_FMT_YUV422) で生画素が取れる.
//    Y プレーンをそのままグレースケールとして使う.
//
// 2. 劣化は**センサに命令して**起こす (setAutoExposure(false) + setAbsoluteExposure(低)).
//    手でレンズを塞ぐ方式に対する利点: 自動で回せる・再現可能・実験者が回復を
//    保証してしまわない. 光学系とセンサを実際に通った本物の劣化フレームである点は同じ.
//    欠点 (開示する): シーン変化ではなく撮像パラメータ由来の劣化に限定される.
//
// 3. 回復動作は「露光を戻して撮り直す」= 監督器の capture-recovery 状態そのもの.
//    再試行上限は原稿と同じ N_max=2 にしてある (原稿 §II: rejection saturates at
//    N_max=2 before escalation). ここを勝手に変えるとモデルとの対応が切れる.
//
// 4. q は 227x227 の中央クロップで計算する. 校正ジオメトリと同じ画素数にすることで,
//    原稿 §IV が測った「解像度依存 (61.8 点ギャップ)」の交絡を避ける.
//
// 5. 閾値は q_min=0.98 を**そのまま当てない**. まずパイロットで clean 側と劣化側の
//    q 分布を測って出力する. 凍結閾値が移らないなら, それ自体が原稿 §V の
//    「校正ジオメトリは閾値の一部」と同じ所見なので, 正直に出す.

#include <Arduino.h>
#include <Camera.h>
#include <math.h>
#include <stdint.h>
#include <stdio.h>
#include <string.h>

#include "q_metrics.h"

// ---- 校正定数: _analysis_and_design/results/quality_calibration.json より ----
#define Q_L_REF   10.142954279589901
#define Q_C_REF   0.019227809594786666
#define Q_T_CLIP  0.1
#define Q_MIN_FROZEN 0.98

// ---- 撮像 ----
static const int kCapW = 320;
static const int kCapH = 240;
static const int kCrop = 227;          // 校正ジオメトリと同一

// ---- 露光 (100us 単位, ISX012) ----
static const int32_t kExpNominal = 300;   // 30 ms 相当
static const int32_t kExpDegraded = 4;    // 0.4 ms 相当 -- 露光不足を作る

// ---- 試行 ----
static const int kPilotEach = 20;
static const int kTrials = 30;
static const int kMaxRetry = 2;        // 原稿 §II の N_max=2 と一致させる

static uint8_t g_gray[kCrop * kCrop];
static bool g_cameraOk = false;
static double g_qThreshold = Q_MIN_FROZEN;   // パイロット後に更新されうる

// ------------------------------------------------------------------
// BORDER_REFLECT_101 (OpenCV の既定). HW-1 と同一実装.
// ------------------------------------------------------------------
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

static Metrics computeQ(const uint8_t* px, int w, int h) {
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
  return m;
}

// ------------------------------------------------------------------
// YUV422 (UYVY packed) の Y プレーンから中央 227x227 を取り出す.
// UYVY: [U][Y0][V][Y1] -- Y は奇数バイト位置.
// ------------------------------------------------------------------
static bool extractCenterGray(CamImage& img) {
  if (!img.isAvailable()) return false;
  const int w = img.getWidth();
  const int h = img.getHeight();
  if (w < kCrop || h < kCrop) return false;

  const uint8_t* buf = img.getImgBuff();
  if (buf == NULL) return false;

  const int x0 = (w - kCrop) / 2;
  const int y0 = (h - kCrop) / 2;

  for (int y = 0; y < kCrop; ++y) {
    const uint8_t* row = buf + static_cast<size_t>(y0 + y) * w * 2;
    uint8_t* out = &g_gray[y * kCrop];
    for (int x = 0; x < kCrop; ++x) {
      out[x] = row[(x0 + x) * 2 + 1];   // Y
    }
  }
  return true;
}

static void putD(const char* key, double v) {
  uint64_t b;
  memcpy(&b, &v, sizeof(b));
  char buf[64];
  snprintf(buf, sizeof(buf), "%s=%08lx%08lx", key,
           static_cast<unsigned long>((b >> 32) & 0xffffffffUL),
           static_cast<unsigned long>(b & 0xffffffffUL));
  Serial.print(buf);
}

// 露光を設定して, センサが落ち着くまで待つ.
// 待たずに撮ると前の設定のフレームを掴む (= 偽の「回復」の温床).
static void setExposure(int32_t exp100us) {
  theCamera.setAutoExposure(false);
  theCamera.setAbsoluteExposure(exp100us);
  delay(400);
}

// 1枚撮って q を出す. 戻り値は成功可否.
static bool captureAndScore(Metrics& out, uint32_t& usCapture, uint32_t& usScore,
                            uint32_t& checksum) {
  const uint32_t t0 = micros();
  CamImage img = theCamera.takePicture();
  const uint32_t t1 = micros();
  if (!img.isAvailable()) return false;
  if (!extractCenterGray(img)) return false;

  // フレームが本当に更新されているかの確認用. 連続する2枚が
  // ビット単位で同一なら, それは撮り直しではなくバッファの使い回し.
  uint32_t sum = 2166136261u;
  for (int i = 0; i < kCrop * kCrop; ++i) {
    sum ^= g_gray[i];
    sum *= 16777619u;
  }
  checksum = sum;

  const uint32_t t2 = micros();
  out = computeQ(g_gray, kCrop, kCrop);
  const uint32_t t3 = micros();

  usCapture = t1 - t0;
  usScore = t3 - t2;
  return true;
}

static void emit(const char* tag, int idx, int attempt, const char* phase,
                 const Metrics& m, uint32_t usCap, uint32_t usScore,
                 uint32_t checksum, int32_t expo, bool accepted) {
  Serial.print(tag);
  Serial.print(" i="); Serial.print(idx);
  Serial.print(" attempt="); Serial.print(attempt);
  Serial.print(" phase="); Serial.print(phase);
  Serial.print(" exp="); Serial.print(expo);
  Serial.print(" ");
  putD("V", m.lap_var);      Serial.print(" ");
  putD("C", m.rms_contrast); Serial.print(" ");
  putD("K", m.clip_frac);    Serial.print(" ");
  putD("Q", m.q);            Serial.print(" ");
  Serial.print("chk="); Serial.print(checksum, HEX);
  Serial.print(" us_capture="); Serial.print(usCap);
  Serial.print(" us_score="); Serial.print(usScore);
  Serial.print(" ms="); Serial.print(millis());
  Serial.print(" accept="); Serial.println(accepted ? 1 : 0);
}

// ------------------------------------------------------------------
// パイロット: clean 側と劣化側の q 分布を測る.
// 凍結閾値 q_min=0.98 がこの撮像経路に移るかを判断する材料.
// ------------------------------------------------------------------
static void runPilot() {
  Serial.println("#PILOT_BEGIN");

  Metrics m; uint32_t uc, us, chk;

  setExposure(kExpNominal);
  for (int i = 0; i < kPilotEach; ++i) {
    if (captureAndScore(m, uc, us, chk)) {
      emit("PILOT", i, 0, "nominal", m, uc, us, chk, kExpNominal, false);
    } else {
      Serial.print("PILOT_FAIL i="); Serial.println(i);
    }
  }

  setExposure(kExpDegraded);
  for (int i = 0; i < kPilotEach; ++i) {
    if (captureAndScore(m, uc, us, chk)) {
      emit("PILOT", i, 0, "degraded", m, uc, us, chk, kExpDegraded, false);
    } else {
      Serial.print("PILOT_FAIL i="); Serial.println(i);
    }
  }

  Serial.println("#PILOT_END");
}

// ------------------------------------------------------------------
// 閉ループ試行:
//   劣化状態で撮る -> q < thr なら棄却 -> 露光を戻して再撮像 (最大 N_max=2)
//   -> q >= thr なら回復. 上限に達したら escalate.
// ------------------------------------------------------------------
static void runTrials() {
  Serial.println("#TRIALS_BEGIN");
  Serial.print("#threshold="); putD("thr", g_qThreshold); Serial.println();
  Serial.print("#max_retry="); Serial.println(kMaxRetry);

  for (int t = 0; t < kTrials; ++t) {
    Metrics m; uint32_t uc, us, chk;

    // --- 劣化条件で初回撮像 ---
    setExposure(kExpDegraded);
    const uint32_t tRejectStart = millis();
    if (!captureAndScore(m, uc, us, chk)) {
      Serial.print("TRIAL_FAIL t="); Serial.println(t);
      continue;
    }
    bool accepted = (m.q >= g_qThreshold);
    emit("TRIAL", t, 0, "degraded", m, uc, us, chk, kExpDegraded, accepted);

    if (accepted) {
      // 劣化させたのに通ってしまった = 偽受理. 隠さずそのまま出す.
      Serial.print("OUTCOME t="); Serial.print(t);
      Serial.println(" result=false_accept attempts=0 recovery_ms=0");
      continue;
    }

    // --- 棄却 -> 回復動作 (露光を戻して再撮像) ---
    int attempt = 0;
    bool recovered = false;
    uint32_t recoveryMs = 0;

    while (attempt < kMaxRetry && !recovered) {
      ++attempt;
      setExposure(kExpNominal);
      if (!captureAndScore(m, uc, us, chk)) {
        Serial.print("TRIAL_RECAP_FAIL t="); Serial.print(t);
        Serial.print(" attempt="); Serial.println(attempt);
        break;
      }
      recovered = (m.q >= g_qThreshold);
      recoveryMs = millis() - tRejectStart;
      emit("TRIAL", t, attempt, "recapture", m, uc, us, chk, kExpNominal, recovered);
    }

    Serial.print("OUTCOME t="); Serial.print(t);
    Serial.print(recovered ? " result=recovered" : " result=escalated");
    Serial.print(" attempts="); Serial.print(attempt);
    Serial.print(" recovery_ms="); Serial.println(recoveryMs);
  }

  Serial.println("#TRIALS_END");
}

// 実験本体. ホストから 'g' を受けてから走らせる.
//
// Spresense の USB は CP210x ブリッジなので DTR ではリセットされない.
// setup() で即実行すると, ホストがポートを開く前に走り終えて出力を取り逃がす.
// この実験は数分かかるので繰り返し実行も高くつく. トリガ待ちが一番確実.
static void runExperiment() {
  Serial.println();
  Serial.println("#QRECAP_BEGIN");

  CamErr err = theCamera.begin(1, CAM_VIDEO_FPS_30, kCapW, kCapH,
                               CAM_IMAGE_PIX_FMT_YUV422);
  Serial.print("#camera_begin="); Serial.println(static_cast<int>(err));
  if (err != CAM_ERR_SUCCESS) {
    Serial.println("#QRECAP_ABORT reason=camera_begin");
    Serial.println("#QRECAP_END");
    return;
  }

  err = theCamera.setStillPictureImageFormat(kCapW, kCapH, CAM_IMAGE_PIX_FMT_YUV422);
  Serial.print("#still_format="); Serial.println(static_cast<int>(err));
  if (err != CAM_ERR_SUCCESS) {
    Serial.println("#QRECAP_ABORT reason=still_format");
    Serial.println("#QRECAP_END");
    return;
  }

  theCamera.setAutoWhiteBalance(false);
  theCamera.setAutoISOSensitivity(false);
  theCamera.setISOSensitivity(CAM_ISO_SENSITIVITY_100);

  g_cameraOk = true;
  Serial.print("#crop="); Serial.println(kCrop);
  Serial.print("#exp_nominal="); Serial.println(kExpNominal);
  Serial.print("#exp_degraded="); Serial.println(kExpDegraded);

  runPilot();
  runTrials();

  Serial.println("#QRECAP_END");
}

void setup() {
  Serial.begin(115200);
  while (!Serial && millis() < 3000) { ; }

  // BLE1507 (NUS firmware) は Serial2. 送信は試み, 受信の有無も見る.
  // 到達の主張はしない -- 受信側のログが無いので.
  Serial2.begin(115200, SERIAL_8N1);
}

void loop() {
  static bool done = false;
  if (!done && Serial.available() > 0) {
    const int c = Serial.read();
    if (c == 'g' || c == 'G') {
      done = true;
      runExperiment();
    }
  }
  if (!done) {
    Serial.println("#READY send 'g' to start");
    delay(1000);
  } else {
    delay(10000);
  }
}
