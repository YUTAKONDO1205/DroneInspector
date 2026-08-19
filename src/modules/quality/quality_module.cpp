#include "quality_module.h"

#include <math.h>
#include <stdint.h>

#include "../../core/config.h"

namespace {

  // ----------------------------------------------------------
  // 境界処理: OpenCV の BORDER_REFLECT_101 (= BORDER_DEFAULT)。
  //   gfedcb|abcdefgh|gfedcba  -- 端の画素を repeat しない鏡映。
  //   -1 -> 1,  n -> n-2。
  // ここを BORDER_REPLICATE に変えるとホストとの差が 1e-3 級で開く。
  // ----------------------------------------------------------
  inline int reflect101(int i, int n) {
    if (i < 0) return -i;
    if (i >= n) return 2 * n - i - 2;
    return i;
  }

  // Laplacian(ksize=1) = up + down + left + right - 4*center。
  // 入力が uint8 で係数が整数なので、応答は [-1020, 1020] の厳密な整数になる。
  inline int32_t lapAt(const uint8_t* px, int w, int h, int y, int x) {
    const int32_t c = px[y * w + x];
    const int32_t u = px[reflect101(y - 1, h) * w + x];
    const int32_t d = px[reflect101(y + 1, h) * w + x];
    const int32_t l = px[y * w + reflect101(x - 1, w)];
    const int32_t r = px[y * w + reflect101(x + 1, w)];
    return u + d + l + r - 4 * c;
  }

}  // namespace

QualityMetrics computeQuality(const uint8_t* gray, int width, int height) {
  QualityMetrics m;

  if (gray == nullptr || width <= 2 || height <= 2) {
    return m;  // valid = false のまま返す
  }

  const int32_t n = width * height;

  // 1 パス目: 平均。
  // 総和は整数で持つ。float で累積すると 227x227 の時点で桁落ちする。
  int64_t sumG = 0;
  int64_t sumL = 0;
  int64_t clipped = 0;

  for (int y = 0; y < height; ++y) {
    for (int x = 0; x < width; ++x) {
      const uint8_t v = gray[y * width + x];
      sumG += v;
      if (v <= Q_CLIP_LOW || v >= Q_CLIP_HIGH) ++clipped;
      sumL += lapAt(gray, width, height, y, x);
    }
  }

  const float meanG = static_cast<float>(static_cast<double>(sumG) / n);
  const float meanL = static_cast<float>(static_cast<double>(sumL) / n);

  // 2 パス目: 偏差二乗和。
  // NumPy の var/std と同じ 2 パス。sumsq/N - mean^2 の 1 パス版にすると
  // 桁落ちで無用の差が出る。
  float accG = 0.0f;
  float accL = 0.0f;

  for (int y = 0; y < height; ++y) {
    for (int x = 0; x < width; ++x) {
      const float dg = static_cast<float>(gray[y * width + x]) - meanG;
      accG += dg * dg;
      const float dl = static_cast<float>(lapAt(gray, width, height, y, x)) - meanL;
      accL += dl * dl;
    }
  }

  m.lap_var = accL / static_cast<float>(n);
  m.rms_contrast = sqrtf(accG / static_cast<float>(n)) / 255.0f;
  m.clip_frac = static_cast<float>(clipped) / static_cast<float>(n);

  // 校正スクリプト (research/model_analysis/tools/quality_calibration.py) と
  // 同じ順序・同じ eps。順序を変えると端の症例で結果が変わる。
  float sharp = m.lap_var / Q_V_REF;         if (sharp > 1.0f) sharp = 1.0f;
  float contr = m.rms_contrast / Q_C_REF;    if (contr > 1.0f) contr = 1.0f;
  float expo  = 1.0f - m.clip_frac / Q_T_CLIP; if (expo < 0.0f) expo = 0.0f;
  if (sharp < Q_EPS) sharp = Q_EPS;
  if (contr < Q_EPS) contr = Q_EPS;
  if (expo  < Q_EPS) expo  = Q_EPS;

  m.q = powf(sharp * contr * expo, 1.0f / 3.0f);
  m.valid = true;
  return m;
}

QualityMetrics computeQualityDouble(const uint8_t* gray, int width, int height) {
  QualityMetrics m;

  if (gray == nullptr || width <= 2 || height <= 2) {
    return m;
  }

  const int32_t n = width * height;

  int64_t sumG = 0;
  int64_t sumL = 0;
  int64_t clipped = 0;

  for (int y = 0; y < height; ++y) {
    for (int x = 0; x < width; ++x) {
      const uint8_t v = gray[y * width + x];
      sumG += v;
      if (v <= Q_CLIP_LOW || v >= Q_CLIP_HIGH) ++clipped;
      sumL += lapAt(gray, width, height, y, x);
    }
  }

  const double meanG = static_cast<double>(sumG) / n;
  const double meanL = static_cast<double>(sumL) / n;

  double accG = 0.0;
  double accL = 0.0;

  for (int y = 0; y < height; ++y) {
    for (int x = 0; x < width; ++x) {
      const double dg = static_cast<double>(gray[y * width + x]) - meanG;
      accG += dg * dg;
      const double dl = static_cast<double>(lapAt(gray, width, height, y, x)) - meanL;
      accL += dl * dl;
    }
  }

  const double lapVar = accL / n;
  const double rmsC = sqrt(accG / n) / 255.0;
  const double clipF = static_cast<double>(clipped) / n;

  const double eps = 1e-9;
  double sharp = lapVar / static_cast<double>(Q_V_REF);   if (sharp > 1.0) sharp = 1.0;
  double contr = rmsC / static_cast<double>(Q_C_REF);     if (contr > 1.0) contr = 1.0;
  double expo  = 1.0 - clipF / static_cast<double>(Q_T_CLIP); if (expo < 0.0) expo = 0.0;
  if (sharp < eps) sharp = eps;
  if (contr < eps) contr = eps;
  if (expo  < eps) expo  = eps;

  m.lap_var = static_cast<float>(lapVar);
  m.rms_contrast = static_cast<float>(rmsC);
  m.clip_frac = static_cast<float>(clipF);
  m.q = static_cast<float>(pow(sharp * contr * expo, 1.0 / 3.0));
  m.valid = true;
  return m;
}

bool qualityAccepts(const QualityMetrics& m) {
  if (!m.valid) {
    return false;
  }
  return m.q >= Q_MIN;
}

uint32_t frameHashFnv1a(const uint8_t* data, size_t len) {
  uint32_t s = 2166136261u;
  if (data == nullptr) {
    return s;
  }
  for (size_t i = 0; i < len; ++i) {
    s ^= data[i];
    s *= 16777619u;
  }
  return s;
}
