#include "camera_module.h"

#include <Arduino.h>
#include <Camera.h>
#include <stdlib.h>
#include <string.h>

#include "../../core/config.h"

// ============================================================
// Spresense HDR Camera Board 用カメラモジュール
//
// 撮像フォーマットは 2 モードのどちらかで固定する。両立はしない。
//
//   QUALITY_GATE_ENABLED == true   -> YUV422 (UYVY)
//       生の輝度が要る。Eq.(1) の q は画素から計算するので、
//       JPEG に落としてから測ると測っている対象が変わる。
//       証跡は 227x227 のグレースケールとして evidence store に入る。
//
//   QUALITY_GATE_ENABLED == false  -> JPEG
//       従来動作。画質ゲートなしで JPEG を microSD に保存する。
//
// 途中でフォーマットを切り替えないのは意図的である。
// 「ゲート用に 1 枚、保存用にもう 1 枚」は、判定した対象と残した対象が
// 別物になる経路をわざわざ作ることになる。
// ============================================================

namespace {
  bool g_cameraReady = false;
  bool g_yuvMode = false;
  bool g_warnedJpegUnavailable = false;

  // 初期統合とデバッグを優先して、まずは軽めの QVGA で運用する。
  constexpr int kStillWidth = CAM_IMGSIZE_QVGA_H;   // 320
  constexpr int kStillHeight = CAM_IMGSIZE_QVGA_V;  // 240
  constexpr int kPatch = Q_PATCH_SIZE;              // 227

  void printCamError(const char* label, CamErr err) {
#if ENABLE_SERIAL_DEBUG
    Serial.print("[camera] ");
    Serial.print(label);
    Serial.print(" failed. err=");
    Serial.println(static_cast<int>(err));
#else
    (void)label;
    (void)err;
#endif
  }

  ImageBuffer captureStillJpeg() {
    ImageBuffer out = {};

    if (!g_cameraReady) {
#if ENABLE_SERIAL_DEBUG
      Serial.println("[camera] capture skipped: camera not ready");
#endif
      return out;
    }

    if (g_yuvMode) {
      if (!g_warnedJpegUnavailable) {
#if ENABLE_SERIAL_DEBUG
        Serial.println("[camera] JPEG path is off while the quality gate is on (YUV422 mode)");
#endif
        g_warnedJpegUnavailable = true;
      }
      return out;
    }

    CamImage img = theCamera.takePicture();
    if (!img.isAvailable()) {
#if ENABLE_SERIAL_DEBUG
      Serial.println("[camera] takePicture returned unavailable image");
#endif
      return out;
    }

    const uint8_t* src = reinterpret_cast<const uint8_t*>(img.getImgBuff());
    const size_t srcSize = img.getImgSize();

    if (src == nullptr || srcSize == 0) {
#if ENABLE_SERIAL_DEBUG
      Serial.println("[camera] invalid image buffer");
#endif
      return out;
    }

    uint8_t* copied = static_cast<uint8_t*>(malloc(srcSize));
    if (copied == nullptr) {
#if ENABLE_SERIAL_DEBUG
      Serial.println("[camera] malloc failed");
#endif
      return out;
    }

    memcpy(copied, src, srcSize);

    out.data = copied;
    out.size = srcSize;
    out.width = kStillWidth;
    out.height = kStillHeight;

#if ENABLE_SERIAL_DEBUG
    Serial.print("[camera] captured JPEG bytes=");
    Serial.println(static_cast<unsigned long>(out.size));
#endif

    return out;
  }
}

void initCamera() {
  if (g_cameraReady) {
    return;
  }

  g_yuvMode = QUALITY_GATE_ENABLED;

  // YUV422 では begin() の側でもフォーマットを合わせる必要がある。
  // JPEG モードのときは既定のバッファ設定のまま begin() する。
  CamErr err = g_yuvMode
    ? theCamera.begin(1, CAM_VIDEO_FPS_30, kStillWidth, kStillHeight,
                      CAM_IMAGE_PIX_FMT_YUV422)
    : theCamera.begin();

  if (err != CAM_ERR_SUCCESS) {
    printCamError("begin", err);
    g_cameraReady = false;
    return;
  }

  err = theCamera.setStillPictureImageFormat(
    kStillWidth,
    kStillHeight,
    g_yuvMode ? CAM_IMAGE_PIX_FMT_YUV422 : CAM_IMAGE_PIX_FMT_JPG
  );

  if (err != CAM_ERR_SUCCESS) {
    printCamError("setStillPictureImageFormat", err);
    theCamera.end();
    g_cameraReady = false;
    return;
  }

#if ENABLE_SERIAL_DEBUG
  Serial.print("[camera] ready. still=");
  Serial.print(kStillWidth);
  Serial.print("x");
  Serial.print(kStillHeight);
  Serial.print(" fmt=");
  Serial.println(g_yuvMode ? "YUV422" : "JPEG");
  if (g_yuvMode) {
    Serial.print("[camera] quality patch=");
    Serial.print(kPatch);
    Serial.print("x");
    Serial.println(kPatch);
  }
#endif

  g_cameraReady = true;
}

bool isCameraReady() {
  return g_cameraReady;
}

ImageBuffer captureJpeg() {
  return captureStillJpeg();
}

ImageBuffer captureInferenceFrame() {
  // 分類器 (MobileNetV2, 160x160x3) 用の入力経路はまだ実装していない。
  // 品質ゲートの経路とは別物である点に注意:
  //   ゲートは 227x227 グレースケールを見る (校正時のジオメトリ)
  //   分類器は 160x160 RGB を要求する
  // 両者をつなぐリサイズ / 色変換は未実装で、ここでは主張しない。
  return {};
}

ImageBuffer captureImage() {
  return captureJpeg();
}

bool captureGrayPatch(uint8_t* out, size_t out_size, uint16_t* w_out, uint16_t* h_out) {
  if (out == nullptr || out_size < static_cast<size_t>(kPatch) * kPatch) {
    return false;
  }
  if (!g_cameraReady || !g_yuvMode) {
    return false;
  }

  CamImage img = theCamera.takePicture();
  if (!img.isAvailable()) {
    return false;
  }

  const int w = img.getWidth();
  const int h = img.getHeight();
  const uint8_t* buf = img.getImgBuff();

  if (buf == nullptr || w < kPatch || h < kPatch) {
    return false;
  }

  // UYVY: 2 バイトで 1 画素、輝度 Y は奇数バイト側。
  const int x0 = (w - kPatch) / 2;
  const int y0 = (h - kPatch) / 2;

  for (int y = 0; y < kPatch; ++y) {
    const uint8_t* row = buf + static_cast<size_t>(y0 + y) * w * 2;
    uint8_t* o = &out[y * kPatch];
    for (int x = 0; x < kPatch; ++x) {
      o[x] = row[(x0 + x) * 2 + 1];
    }
  }

  if (w_out != nullptr) *w_out = static_cast<uint16_t>(kPatch);
  if (h_out != nullptr) *h_out = static_cast<uint16_t>(kPatch);
  return true;
}

void cameraSetNominalExposure() {
  if (!g_cameraReady) {
    return;
  }
  theCamera.setAutoExposure(true);
  theCamera.setAutoISOSensitivity(true);
}

void cameraSetDegradedExposure() {
  if (!g_cameraReady) {
    return;
  }
  // 短時間露光 + 最低 ISO。撮像経路を実際に通った暗いフレームを作る。
  //
  // 実測の落とし穴 (research/hardware/docs/00_E8_E10_RESULTS.md):
  //   絶対露光 2 はセンサが返せない設定で、45 枚中 43 枚が同一ハッシュ =
  //   更新されていない定数バッファだった。16 は本物の露光不足になり、
  //   64 以上では q が 1.0 に張り付いて劣化にならない。
  theCamera.setAutoExposure(false);
  theCamera.setAutoISOSensitivity(false);
  theCamera.setISOSensitivity(CAM_ISO_SENSITIVITY_25);
  theCamera.setAbsoluteExposure(16);
}

void releaseImage(ImageBuffer& img) {
  if (img.data != nullptr) {
    free(img.data);
    img.data = nullptr;
  }

  img.size = 0;
  img.width = 0;
  img.height = 0;
}

void endCamera() {
  if (!g_cameraReady) {
    return;
  }

  theCamera.end();
  g_cameraReady = false;

#if ENABLE_SERIAL_DEBUG
  Serial.println("[camera] ended");
#endif
}
