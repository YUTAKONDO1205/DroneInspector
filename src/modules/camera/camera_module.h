#pragma once
#include "../../core/types.h"

void initCamera();
bool isCameraReady();

ImageBuffer captureJpeg();
ImageBuffer captureInferenceFrame();
ImageBuffer captureImage();  // 既存コード向けの JPEG 取得互換エイリアス。

// ------------------------------------------------------------
// 品質ゲート用の生画像経路。
// ------------------------------------------------------------
// YUV422 (UYVY) で 1 枚撮り、中央から Q_PATCH_SIZE 角の輝度パッチを切り出す。
// 校正時のジオメトリ (227x227 グレースケール) と同じ画素数にそろえてある。
//
// ゲートにかけたフレームと、証跡として保存するフレームは同一でなければならない。
// 「ゲート用に 1 枚、保存用にもう 1 枚」にすると、判定した対象と残した対象が
// 別物になる。これは研究側で実測した誤帰属そのもの
// (research/flight_sil/01_RESULTS.md: 1,000 レコード中 387 件)。
//
// out は少なくとも Q_PATCH_SIZE * Q_PATCH_SIZE バイト必要。
bool captureGrayPatch(uint8_t* out, size_t out_size, uint16_t* w_out, uint16_t* h_out);

// 露光を公称 (自動) に戻す / 意図的に露光不足にする。
// 後者は再撮像経路とエスカレーション経路を実機で走らせるための試験用。
void cameraSetNominalExposure();
void cameraSetDegradedExposure();

void releaseImage(ImageBuffer& img);
void endCamera();
