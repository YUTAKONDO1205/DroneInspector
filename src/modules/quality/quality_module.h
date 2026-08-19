#pragma once

#include "../../core/types.h"

// ============================================================
// 実行時画質ゲート (Eq. 1)
// ============================================================
// research/bench_firmware/QParity で実機パリティを測った実装をそのまま持ち込む。
// ホスト側 (Python + OpenCV/NumPy, float64) との差は倍精度経路で 9.0e-14、
// ゲート判定を 1 件も動かさない範囲に収まっている。
//   実測: research/hardware/docs/00_E8_E10_RESULTS.md
//
// 単精度経路は Cortex-M4F の FPU だけで完結し、倍精度より約 3.2 倍速い。
// 一方で入力依存の実行時間は倍精度側にだけ現れる (中央値で 1.514 倍の開き)。
//   実測: research/hardware/docs/02_E16_E17_RESULTS.md

// 8bit グレースケール画像から画質指標を計算する (単精度経路)。
QualityMetrics computeQuality(const uint8_t* gray, int width, int height);

// 倍精度経路。ホストとのパリティを取るときだけ使う。
QualityMetrics computeQualityDouble(const uint8_t* gray, int width, int height);

// q >= Q_MIN なら受理。
bool qualityAccepts(const QualityMetrics& m);

// フレームのハッシュ。カメラが古いバッファを返しているだけの状態を、
// 「撮り直した」と数えないために毎フレーム取る。
//   実測の落とし穴: research/hardware/docs/00_E8_E10_RESULTS.md の露光掃引で、
//   45 枚中 43 枚が同一ハッシュ = センサが返せない設定の定数バッファだった。
uint32_t frameHashFnv1a(const uint8_t* data, size_t len);
