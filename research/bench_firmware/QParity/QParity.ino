// HW-1: 品質指標 q の実機パリティ測定 (Sony Spresense CXD5602 / Cortex-M4F)
//
// 何を測るか:
//   ホスト (Python + OpenCV/NumPy, float64) と実機 (gcc-arm-none-eabi 9.2.1) が
//   **同一のバイト列**から Eq.(1) の q を計算したときの差.
//   固定入力はデコード済み 8bit グレースケール配列として焼き込んであるので,
//   画像デコーダの一致は主張しない (原稿の必須 caveat と整合).
//
// なぜ倍精度と単精度を両方出すか:
//   配備先の実装がどちらを選ぶかで結果が変わるなら, それ自体が配備側の設計事項.
//   A-0 で分かった「表現 (int8 量子化) が判断を動かす」と同じ筋の話になる.
//
// 出力形式:
//   浮動小数は **IEEE754 のビット列を16進で**出す. 組込 printf の %e 実装差に
//   結果が依存しないようにするため. ホスト側は struct.unpack で厳密に復元する.

#include <Arduino.h>
#include <math.h>
#include <stdint.h>
#include <stdio.h>
#include <string.h>

#include "q_fixtures.h"
#include "q_metrics.h"

// ------------------------------------------------------------------
// 境界処理: OpenCV の BORDER_REFLECT_101 (= BORDER_DEFAULT).
//   gfedcb|abcdefgh|gfedcba  -- 端の画素を repeat しない鏡映.
//   -1 -> 1,  n -> n-2.
// ここを BORDER_REPLICATE などにすると parity は 1e-3 級で外れる.
// ------------------------------------------------------------------
static inline int reflect101(int i, int n) {
  if (i < 0) return -i;
  if (i >= n) return 2 * n - i - 2;
  return i;
}

// Laplacian(ksize=1) = up + down + left + right - 4*center.
// 入力が uint8 で係数が整数なので, 応答は [-1020, 1020] の**厳密な整数**.
// したがって画素値の和・二乗和は int64 で誤差ゼロに保てる.
static inline int32_t lapAt(const uint8_t* px, int w, int h, int y, int x) {
  const int32_t c = px[y * w + x];
  const int32_t u = px[reflect101(y - 1, h) * w + x];
  const int32_t d = px[reflect101(y + 1, h) * w + x];
  const int32_t l = px[y * w + reflect101(x - 1, w)];
  const int32_t r = px[y * w + reflect101(x + 1, w)];
  return u + d + l + r - 4 * c;
}

// ------------------------------------------------------------------
// 倍精度パス.
// NumPy の var/std は2パス (mean を出してから偏差二乗和) なので, それに合わせる.
// sumsq/N - mean^2 の1パス版にすると桁落ちで無用の差が出る.
// ------------------------------------------------------------------
static Metrics computeDouble(const uint8_t* px, int w, int h) {
  const int32_t n = w * h;

  int64_t sumG = 0;
  int64_t sumL = 0;
  int64_t clipped = 0;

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

  double accG = 0.0;
  double accL = 0.0;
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

  // quality_calibration.py:125-139 と同じ順序・同じ eps.
  const double eps = 1e-9;
  double sharp = m.lap_var / Q_L_REF;  if (sharp > 1.0) sharp = 1.0;
  double contr = m.rms_contrast / Q_C_REF; if (contr > 1.0) contr = 1.0;
  double expo = 1.0 - m.clip_frac / Q_T_CLIP; if (expo < 0.0) expo = 0.0;
  if (sharp < eps) sharp = eps;
  if (contr < eps) contr = eps;
  if (expo < eps) expo = eps;
  m.q = pow(sharp * expo * contr, 1.0 / 3.0);
  return m;
}

// ------------------------------------------------------------------
// 単精度パス. 蓄積まで float で回す = M4F の FPU だけで完結する実装.
// ------------------------------------------------------------------
static MetricsF computeFloat(const uint8_t* px, int w, int h) {
  const int32_t n = w * h;

  float sumG = 0.0f;
  float sumL = 0.0f;
  int32_t clipped = 0;

  for (int y = 0; y < h; ++y) {
    for (int x = 0; x < w; ++x) {
      const uint8_t v = px[y * w + x];
      sumG += static_cast<float>(v);
      if (v <= 5 || v >= 250) ++clipped;
      sumL += static_cast<float>(lapAt(px, w, h, y, x));
    }
  }

  const float meanG = sumG / static_cast<float>(n);
  const float meanL = sumL / static_cast<float>(n);

  float accG = 0.0f;
  float accL = 0.0f;
  for (int y = 0; y < h; ++y) {
    for (int x = 0; x < w; ++x) {
      const float dg = static_cast<float>(px[y * w + x]) - meanG;
      accG += dg * dg;
      const float dl = static_cast<float>(lapAt(px, w, h, y, x)) - meanL;
      accL += dl * dl;
    }
  }

  MetricsF m;
  m.lap_var = accL / static_cast<float>(n);
  m.rms_contrast = sqrtf(accG / static_cast<float>(n)) / 255.0f;
  m.clip_frac = static_cast<float>(clipped) / static_cast<float>(n);

  const float eps = 1e-9f;
  float sharp = m.lap_var / static_cast<float>(Q_L_REF);  if (sharp > 1.0f) sharp = 1.0f;
  float contr = m.rms_contrast / static_cast<float>(Q_C_REF); if (contr > 1.0f) contr = 1.0f;
  float expo = 1.0f - m.clip_frac / static_cast<float>(Q_T_CLIP); if (expo < 0.0f) expo = 0.0f;
  if (sharp < eps) sharp = eps;
  if (contr < eps) contr = eps;
  if (expo < eps) expo = eps;
  m.q = powf(sharp * expo * contr, 1.0f / 3.0f);
  return m;
}

// ------------------------------------------------------------------
// ビット列で出す. 組込 printf の浮動小数実装に結果を依存させない.
// ------------------------------------------------------------------
static void putD(const char* key, double v) {
  uint64_t b;
  memcpy(&b, &v, sizeof(b));
  char buf[64];
  snprintf(buf, sizeof(buf), "%s=%08lx%08lx",
           key,
           static_cast<unsigned long>((b >> 32) & 0xffffffffUL),
           static_cast<unsigned long>(b & 0xffffffffUL));
  Serial.print(buf);
}

static void putF(const char* key, float v) {
  uint32_t b;
  memcpy(&b, &v, sizeof(b));
  char buf[48];
  snprintf(buf, sizeof(buf), "%s=%08lx", key, static_cast<unsigned long>(b));
  Serial.print(buf);
}

// 計測本体を loop() から繰り返し呼ぶ.
//
// Spresense の USB は CP210x ブリッジ経由なので, ホストが DTR をトグルしても
// ボードはリセットされない (ネイティブ USB の Arduino とはここが違う).
// setup() で1回だけ出力すると, ポートを開く前に出力が終わっていて取り逃がす.
// 繰り返し出せば, いつ開いても 1 ブロックまるごと捕まえられる.
static void runAll() {
  Serial.println();
  Serial.println("#QPARITY_BEGIN");
  Serial.print("#fixtures=");
  Serial.println(kFixtureCount);

  for (int i = 0; i < kFixtureCount; ++i) {
    const QFixture& f = kFixtures[i];

    const uint32_t t0 = micros();
    const Metrics d = computeDouble(f.px, f.w, f.h);
    const uint32_t t1 = micros();
    const MetricsF s = computeFloat(f.px, f.w, f.h);
    const uint32_t t2 = micros();

    Serial.print("FX name=");
    Serial.print(f.name);
    Serial.print(" w=");
    Serial.print(f.w);
    Serial.print(" h=");
    Serial.print(f.h);
    Serial.print(" ");
    putD("dV", d.lap_var);      Serial.print(" ");
    putD("dC", d.rms_contrast); Serial.print(" ");
    putD("dK", d.clip_frac);    Serial.print(" ");
    putD("dQ", d.q);            Serial.print(" ");
    putF("fV", s.lap_var);      Serial.print(" ");
    putF("fC", s.rms_contrast); Serial.print(" ");
    putF("fK", s.clip_frac);    Serial.print(" ");
    putF("fQ", s.q);            Serial.print(" ");
    Serial.print("us_double=");
    Serial.print(static_cast<unsigned long>(t1 - t0));
    Serial.print(" us_float=");
    Serial.println(static_cast<unsigned long>(t2 - t1));
  }

  Serial.println("#QPARITY_END");
}

void setup() {
  Serial.begin(115200);
  while (!Serial && millis() < 3000) { ; }
}

void loop() {
  runAll();
  delay(3000);
}
