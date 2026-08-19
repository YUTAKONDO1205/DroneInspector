// カメラが「そもそも像を写しているか」だけを見る最小スケッチ.
//
// 経緯: 露光スイープの出力で K= と Q= のフィールドだけが壊れた値になった.
// 1行が長く, カメラドライバが走っている状態で連続 Serial.print したときに
// 行末が化けている疑いが濃い (mean/min/max/V/C は互いに整合していた).
// ここでは1行1フィールドにして flush する. これで化けが消えるなら原因は出力側,
// 残るなら計算側 -- どちらかを切り分けてから数値を使う.
//
// 同時に本題も見る: mean=30, min=30, max=31 という値は
// 「レンズが塞がれている / 真っ暗な面を向いている」ことを示す.
// 被写体が無ければ再撮像実験は成立しないので, まずここを確定させる.

#include <Arduino.h>
#include <Camera.h>
#include <math.h>
#include <stdint.h>
#include <stdio.h>
#include <string.h>

static const int kCapW = 320;
static const int kCapH = 240;
static const int kCrop = 227;

static uint8_t g_gray[kCrop * kCrop];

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
    for (int x = 0; x < kCrop; ++x) o[x] = row[(x0 + x) * 2 + 1];
  }
  return true;
}

// 浮動小数を使わずに出す: 値を 1e6 倍した整数にして印字する.
// 組込 printf の %f 実装にも, 行末の化けにも依存しない.
static void printScaled(const char* key, double v) {
  const long long s = static_cast<long long>(v * 1000000.0 + (v >= 0 ? 0.5 : -0.5));
  Serial.print(key);
  Serial.print("=");
  Serial.print(static_cast<long>(s / 1000000));
  Serial.print(".");
  long frac = static_cast<long>(s % 1000000);
  if (frac < 0) frac = -frac;
  char b[8];
  snprintf(b, sizeof(b), "%06ld", frac);
  Serial.println(b);
  Serial.flush();
}

static void report(int idx) {
  const int32_t n = kCrop * kCrop;
  int64_t sum = 0, clipped = 0;
  uint8_t lo = 255, hi = 0;
  // 実際に出ている値の広がりを見るためのヒストグラム (32 ビン)
  int32_t histo[32] = {0};

  for (int i = 0; i < n; ++i) {
    const uint8_t v = g_gray[i];
    sum += v;
    if (v < lo) lo = v;
    if (v > hi) hi = v;
    if (v <= 5 || v >= 250) ++clipped;
    ++histo[v >> 3];
  }
  const double mean = static_cast<double>(sum) / n;

  double acc = 0.0;
  for (int i = 0; i < n; ++i) {
    const double dg = static_cast<double>(g_gray[i]) - mean;
    acc += dg * dg;
  }
  const double sd = sqrt(acc / n);

  Serial.print("--- frame "); Serial.println(idx);
  Serial.flush();
  printScaled("mean", mean);
  Serial.print("min="); Serial.println(lo); Serial.flush();
  Serial.print("max="); Serial.println(hi); Serial.flush();
  printScaled("sd", sd);
  printScaled("rms_contrast", sd / 255.0);
  printScaled("clip_frac", static_cast<double>(clipped) / n);

  int occupied = 0;
  for (int b = 0; b < 32; ++b) if (histo[b] > 0) ++occupied;
  Serial.print("occupied_bins="); Serial.println(occupied); Serial.flush();
}

void setup() {
  Serial.begin(115200);
  while (!Serial && millis() < 3000) { ; }
}

void loop() {
  static bool done = false;
  if (!done && Serial.available() > 0) {
    const int c = Serial.read();
    if (c == 'g' || c == 'G') {
      done = true;
      Serial.println("#SCENE_BEGIN");
      Serial.flush();

      CamErr e1 = theCamera.begin(1, CAM_VIDEO_FPS_30, kCapW, kCapH,
                                  CAM_IMAGE_PIX_FMT_YUV422);
      Serial.print("camera_begin="); Serial.println(static_cast<int>(e1)); Serial.flush();
      CamErr e2 = theCamera.setStillPictureImageFormat(kCapW, kCapH,
                                                       CAM_IMAGE_PIX_FMT_YUV422);
      Serial.print("still_format="); Serial.println(static_cast<int>(e2)); Serial.flush();

      // 自動露光に任せる: 被写体があるならセンサが勝手に合わせるはず.
      theCamera.setAutoExposure(true);
      theCamera.setAutoISOSensitivity(true);
      theCamera.setAutoWhiteBalance(true);
      delay(1500);

      for (int i = 0; i < 5; ++i) {
        if (grab()) report(i); else Serial.println("grab_failed");
        Serial.flush();
        delay(700);
      }

      Serial.println("#SCENE_END");
      Serial.flush();
    }
  }
  if (!done) { Serial.println("#READY send 'g' to start"); delay(1000); }
  else { delay(10000); }
}
