// HW-2 の前段: 露光を命令したときにセンサが**本当に**違うフレームを返すかを確かめる.
//
// なぜこれが要るか (実測で踏んだ失敗):
//   setAbsoluteExposure(4) で撮ったフレームは 40 枚すべて FNV ハッシュが同一
//   (chk=9F8B62F), V=0, C=0, clip_frac=0 だった. つまり「一様で, 真っ黒ですらない」.
//   本物の短時間露光なら輝度は 0 付近に潰れて clip_frac が 1 に張り付くはずで,
//   ノイズがある以上ハッシュが 40 枚一致することはありえない.
//   -> あれはセンサ出力ではなく, 未更新/定数のバッファだった.
//
//   この状態で「劣化フレームは q=1e-6 で棄却された」と書けば, 測っていないものを
//   測ったことにしてしまう. なので先にここを潰す.
//
// 出すもの: 露光値ごとの CamErr, 平均輝度, V, C, clip_frac, q, フレームハッシュ.
//   - 平均輝度が露光に追随しているか  -> 命令が効いているか
//   - 同一露光の3枚でハッシュが違うか  -> 本物のセンサ出力か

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

static const int kCapW = 320;
static const int kCapH = 240;
static const int kCrop = 227;
static const int kRepeat = 3;

static uint8_t g_gray[kCrop * kCrop];

static const int32_t kExposures[] = {
  2, 4, 8, 16, 32, 64, 100, 150, 200, 300, 500, 800, 1200, 2000
};
static const int kExposureCount = sizeof(kExposures) / sizeof(kExposures[0]);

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

static Metrics computeQ(const uint8_t* px, int w, int h, double& meanOut,
                        uint8_t& minOut, uint8_t& maxOut) {
  const int32_t n = w * h;
  int64_t sumG = 0, sumL = 0, clipped = 0;
  uint8_t lo = 255, hi = 0;

  for (int y = 0; y < h; ++y) {
    for (int x = 0; x < w; ++x) {
      const uint8_t v = px[y * w + x];
      sumG += v;
      if (v < lo) lo = v;
      if (v > hi) hi = v;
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
  minOut = lo;
  maxOut = hi;
  return m;
}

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
    for (int x = 0; x < kCrop; ++x) out[x] = row[(x0 + x) * 2 + 1];  // UYVY -> Y
  }
  return true;
}

static uint32_t frameHash() {
  uint32_t s = 2166136261u;
  for (int i = 0; i < kCrop * kCrop; ++i) { s ^= g_gray[i]; s *= 16777619u; }
  return s;
}

static void putD(const char* key, double v) {
  uint64_t b; memcpy(&b, &v, sizeof(b));
  char buf[64];
  snprintf(buf, sizeof(buf), "%s=%08lx%08lx", key,
           static_cast<unsigned long>((b >> 32) & 0xffffffffUL),
           static_cast<unsigned long>(b & 0xffffffffUL));
  Serial.print(buf);
}

static void runProbe() {
  Serial.println();
  Serial.println("#PROBE_BEGIN");

  // AE 有効のままの基準も1組取る (AE off が効いているかの対照).
  theCamera.setAutoExposure(true);
  delay(600);
  for (int r = 0; r < kRepeat; ++r) {
    CamImage img = theCamera.takePicture();
    if (!extractCenterGray(img)) { Serial.println("PROBE_FAIL ae"); continue; }
    double mean; uint8_t lo, hi;
    Metrics m = computeQ(g_gray, kCrop, kCrop, mean, lo, hi);
    Serial.print("PROBE exp=AE err=0 rep="); Serial.print(r);
    Serial.print(" "); putD("mean", mean);
    Serial.print(" min="); Serial.print(lo);
    Serial.print(" max="); Serial.print(hi);
    Serial.print(" "); putD("V", m.lap_var);
    Serial.print(" "); putD("C", m.rms_contrast);
    Serial.print(" "); putD("K", m.clip_frac);
    Serial.print(" "); putD("Q", m.q);
    Serial.print(" chk="); Serial.println(frameHash(), HEX);
  }

  theCamera.setAutoExposure(false);
  delay(200);

  for (int e = 0; e < kExposureCount; ++e) {
    const int32_t ex = kExposures[e];
    const CamErr err = theCamera.setAbsoluteExposure(ex);
    delay(600);                       // センサが落ち着くまで待つ

    for (int r = 0; r < kRepeat; ++r) {
      CamImage img = theCamera.takePicture();
      if (!extractCenterGray(img)) {
        Serial.print("PROBE_FAIL exp="); Serial.println(ex);
        continue;
      }
      double mean; uint8_t lo, hi;
      Metrics m = computeQ(g_gray, kCrop, kCrop, mean, lo, hi);
      Serial.print("PROBE exp="); Serial.print(ex);
      Serial.print(" err="); Serial.print(static_cast<int>(err));
      Serial.print(" rep="); Serial.print(r);
      Serial.print(" "); putD("mean", mean);
      Serial.print(" min="); Serial.print(lo);
      Serial.print(" max="); Serial.print(hi);
      Serial.print(" "); putD("V", m.lap_var);
      Serial.print(" "); putD("C", m.rms_contrast);
      Serial.print(" "); putD("K", m.clip_frac);
      Serial.print(" "); putD("Q", m.q);
      Serial.print(" chk="); Serial.println(frameHash(), HEX);
    }
  }

  Serial.println("#PROBE_END");
}

void setup() {
  Serial.begin(115200);
  while (!Serial && millis() < 3000) { ; }

  CamErr err = theCamera.begin(1, CAM_VIDEO_FPS_30, kCapW, kCapH,
                               CAM_IMAGE_PIX_FMT_YUV422);
  Serial.print("#camera_begin="); Serial.println(static_cast<int>(err));
  err = theCamera.setStillPictureImageFormat(kCapW, kCapH, CAM_IMAGE_PIX_FMT_YUV422);
  Serial.print("#still_format="); Serial.println(static_cast<int>(err));

  theCamera.setAutoWhiteBalance(false);
  theCamera.setAutoISOSensitivity(false);
  CamErr ie = theCamera.setISOSensitivity(CAM_ISO_SENSITIVITY_100);
  Serial.print("#iso_set="); Serial.println(static_cast<int>(ie));
  Serial.print("#device_type="); Serial.println(static_cast<int>(theCamera.getDeviceType()));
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
