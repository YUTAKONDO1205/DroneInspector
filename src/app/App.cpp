#include "App.h"

#include <Arduino.h>
#include <math.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

#include "../core/config.h"
#include "../core/types.h"
#include "../core/utils.h"

#include "../modules/ble/ble_module.h"
#include "../modules/camera/camera_module.h"
#include "../modules/classifier/classifier_module.h"
#include "../modules/evidence/evidence_store.h"
#include "../modules/imu/imu_module.h"
#include "../modules/logger/logger_module.h"
#include "../modules/quality/quality_module.h"
#include "../modules/storage/storage_module.h"
#include "../modules/supervisor/supervisor_module.h"

// ============================================================
// グローバル状態
// ============================================================
static unsigned long g_lastCaptureMs = 0;
static unsigned long g_lastImuMs = 0;
static uint32_t g_frameId = 0;

static ImuSample g_latestImu = {};
static char g_runId[16] = RUN_ID_DEFAULT;
static bool g_loggedCaptureFallback = false;

#if QUALITY_GATE_ENABLED
// 227x227 = 51,529 B。毎周期 malloc すると断片化するので静的に持つ。
static uint8_t g_grayPatch[Q_PATCH_SIZE * Q_PATCH_SIZE];
static bool g_announcedLatch = false;
#endif

// ============================================================
// 内部ヘルパー
// ============================================================
static EventRecord makeEventRecord(const InferenceResult& result, unsigned long nowMs) {
  EventRecord rec = {};

  rec.frame_id = g_frameId++;
  rec.ts_ms = nowMs;
  rec.detected = result.detected;
  rec.confidence = result.confidence;
  rec.imu = g_latestImu;

  safeCopyRunId(rec.run_id, sizeof(rec.run_id), g_runId);
  makeImageName(rec.image_name, sizeof(rec.image_name), rec.frame_id);

  return rec;
}

#if !QUALITY_GATE_ENABLED
static bool shouldHandleAsEvent(const InferenceResult& result) {
  if (ALWAYS_SAVE_DEBUG) {
    return true;
  }

  return (result.confidence >= CONF_THRESHOLD);
}

static bool shouldPersistCapture(const InferenceResult& result, bool hasInferenceFrame) {
  if (!hasInferenceFrame) {
    return ENABLE_CAPTURE_FALLBACK || ALWAYS_SAVE_DEBUG;
  }

  return shouldHandleAsEvent(result);
}
#endif

static void logModuleStatus(const char* name, bool ready) {
  Serial.print("[setup] ");
  Serial.print(name);
  Serial.print(": ");
  Serial.println(ready ? "ready" : "unavailable");
}

#if QUALITY_GATE_ENABLED
// ------------------------------------------------------------
// ラッチ解除コマンド
// ------------------------------------------------------------
// 書式:  RELEASE <nonce> <crc32>
//
// 何ができて、何ができないか (誇張しないこと):
//   できる    -- 破損したコマンド、宛先違い、発行していないナンス、再送を弾く
//   できない  -- 送信元の認証。CRC-32 は鍵なしで、ナンスは同じ経路に平文で出る。
//                経路を読める者は受理されるコマンドを組み立てられる。
// 実測: 99 件の不正コマンドを拒否 (malformed 20 / bad-CRC 20 / bad-id 20 /
//       bad-nonce 20 / replay 19)。正規の解除は 20/20 で通り、
//       以後の劣化フレーム受理は 0 件。
//       research/hardware/docs/01_E13_E15_RESULTS.md
// ------------------------------------------------------------
static void handleReleaseCommand(const char* line) {
  unsigned long nonce = 0;
  unsigned long crc = 0;

  if (sscanf(line, "RELEASE %lu %lu", &nonce, &crc) != 2) {
    Serial.println("[release] refused: malformed");
    return;
  }

  const bool ok = supervisorRelease(static_cast<uint32_t>(nonce),
                                    static_cast<uint32_t>(crc));

  Serial.print("[release] ");
  Serial.println(ok ? "accepted" : "refused");

  if (ok) {
    g_announcedLatch = false;
    cameraSetNominalExposure();
  }
}

static void pollSerialCommands() {
  static char buf[64];
  static size_t len = 0;

  while (Serial.available() > 0) {
    const int c = Serial.read();
    if (c < 0) {
      break;
    }
    if (c == '\n' || c == '\r') {
      if (len > 0) {
        buf[len] = '\0';
        if (strncmp(buf, "RELEASE", 7) == 0) {
          handleReleaseCommand(buf);
        }
        len = 0;
      }
      continue;
    }
    if (len < sizeof(buf) - 1) {
      buf[len++] = static_cast<char>(c);
    }
  }
}

static void announceEscalation(const SupervisorOutput& sup) {
  const uint32_t nonce = supervisorPendingNonce();

  Serial.print("[supervisor] ");
  Serial.print(supervisorTransitionName(sup.transition));
  Serial.print(" reason=");
  Serial.print(supervisorReasonName(sup.reason));
  Serial.print(" state=");
  Serial.println(supervisorStateName(sup.state));

  if (sup.latched && nonce != 0) {
    // ナンスと、それに対応する CRC を平文で出す。
    // これは利便性のための設計であって、秘密ではない。
    Serial.print("[supervisor] latched. release with: RELEASE ");
    Serial.print(static_cast<unsigned long>(nonce));
    Serial.print(" ");
    Serial.println(static_cast<unsigned long>(supervisorReleaseCrc(nonce)));
  }
}
#endif  // QUALITY_GATE_ENABLED

// ============================================================
// 公開 API
// ============================================================
void appSetup() {
  Serial.begin(SERIAL_BAUDRATE);

  while (!Serial && millis() < 3000) {
    ;
  }

  safeCopyRunId(g_runId, sizeof(g_runId), RUN_ID_DEFAULT);

  Serial.println("==================================");
  Serial.println(" DroneInspector boot");
  Serial.println("==================================");

  loggerInfo("Initializing storage...");
  initStorage();
  writeCsvHeaderIfNeeded();

  loggerInfo("Initializing camera...");
  initCamera();

  loggerInfo("Initializing IMU...");
  initImu();

  loggerInfo("Initializing BLE...");
  initBle();

  loggerInfo("Initializing classifier...");
  initClassifier();

  logModuleStatus("storage", isStorageReady());
  logModuleStatus("camera", isCameraReady());
  logModuleStatus("imu", isImuReady());
  logModuleStatus("ble", isBleReady());
  logModuleStatus("classifier", isClassifierReady());

  if (!isClassifierReady()) {
    loggerInfo("Classifier is not ready. Capture fallback mode keeps JPEG/IMU logging active.");
  }

#if QUALITY_GATE_ENABLED
  loggerInfo("Initializing evidence store...");
  evidenceInit();
  logModuleStatus("evidence", isEvidenceReady());

  // 起動のたびに索引を走査で作り直す。
  // 前回が異常終了でも、索引が壊れていても、レコード本体が真である限り整合する。
  const EvidenceScanResult scan = evidenceRebuildIndex();
  Serial.print("[setup] evidence index rebuilt: indexed=");
  Serial.print(scan.indexed);
  Serial.print(" quarantined=");
  Serial.print(scan.quarantined);
  Serial.print(" ms=");
  Serial.println(scan.elapsed_ms);

  supervisorInit();
  cameraSetNominalExposure();
  logModuleStatus("supervisor", true);
#endif

  loggerInfo("Setup completed");
}

void appLoop() {
  const unsigned long now = millis();

  blePoll();

#if QUALITY_GATE_ENABLED
  pollSerialCommands();
#endif

  // ----------------------------------------------------------
  // 1. IMU の定期更新
  // ----------------------------------------------------------
  if (ENABLE_IMU && (now - g_lastImuMs >= IMU_INTERVAL_MS)) {
    g_latestImu = readImuSample();
    g_lastImuMs = now;
  }

  // ----------------------------------------------------------
  // 2. 画像取得の周期
  // ----------------------------------------------------------
  if (now - g_lastCaptureMs < CAPTURE_INTERVAL_MS) {
    return;
  }
  g_lastCaptureMs = now;

#if QUALITY_GATE_ENABLED
  // ==========================================================
  // 監督制御あり: 撮像 -> 画質 -> 分類 -> コミット -> 監督制御
  // ==========================================================

  // ラッチ中は点検を続けない。安全停止は「速度が落ちる」ではなく「止まる」。
  if (supervisorIsLatched()) {
    if (!g_announcedLatch) {
      Serial.println("[supervisor] SAFE_TERMINATION held. inspection suspended.");
      g_announcedLatch = true;
    }
    return;
  }

  loggerDebug("Capture start");

  Observation obs = {};
  obs.frame_id = g_frameId;
  obs.ts_ms = now;

  uint16_t pw = 0, ph = 0;
  obs.capture_ok = captureGrayPatch(g_grayPatch, sizeof(g_grayPatch), &pw, &ph);

  QualityMetrics qm = {};
  InferenceResult result = {};

  if (obs.capture_ok) {
    // 毎フレームのハッシュを取る。カメラが同じバッファを返し続けている状態を
    // 「撮り直した」と数えないため。
    obs.frame_hash = frameHashFnv1a(g_grayPatch, static_cast<size_t>(pw) * ph);

    qm = computeQuality(g_grayPatch, pw, ph);
    obs.q = qm.q;

    // 分類器はまだ 160x160 RGB 入力経路が無いので、通常は score_valid=false。
    // その場合、監督制御は受理せず人へ回す。黙って陰性にはしない。
    if (isClassifierReady()) {
      ImageBuffer frame = {};
      frame.data = g_grayPatch;
      frame.size = static_cast<size_t>(pw) * ph;
      frame.width = pw;
      frame.height = ph;

      result = runInference(frame);
      obs.score = result.confidence;
      obs.score_valid = true;
    } else if (!g_loggedCaptureFallback) {
      loggerInfo("Classifier unavailable: every observation is referred, never accepted.");
      g_loggedCaptureFallback = true;
    }
  }

  // ----------------------------------------------------------
  // 3. 証跡のコミット。触る物は 1 つだけ。
  //    監督制御より前に走らせる。コミットできなかったフレームを
  //    「保持する最良のタプル」に選ぶと、ストアに無い証拠を指すことになる。
  // ----------------------------------------------------------
  EventRecord rec = makeEventRecord(result, now);
  rec.q = qm.q;
  rec.score_valid = obs.score_valid;
  rec.decision_margin = obs.score_valid ? fabsf(obs.score - CONF_THRESHOLD) : 0.0f;
  rec.frame_hash = obs.frame_hash;

  if (obs.capture_ok) {
    obs.storage_ok = evidenceCommit(rec, g_grayPatch,
                                    static_cast<size_t>(pw) * ph);
  }

  // ----------------------------------------------------------
  // 4. 監督制御
  // ----------------------------------------------------------
  const SupervisorOutput sup = supervisorStep(obs);

  rec.state = static_cast<uint8_t>(sup.state);
  rec.transition = static_cast<uint8_t>(sup.transition);
  rec.reason = static_cast<uint8_t>(sup.reason);
  rec.retry_count = sup.retry_count;
  rec.rejected = sup.fused_reject;
  rec.human_review = sup.human_review;
  rec.detected = sup.damage_event;

  if (ENABLE_LOG) {
    appendEventCsv(rec);
  }
  loggerEvent(rec);

  // ----------------------------------------------------------
  // 5. 通知。実際に受理された検出だけを送る。
  //    棄却された観測を通知に混ぜると、受信側が受理と区別できなくなる。
  // ----------------------------------------------------------
  if (ENABLE_BLE && sup.damage_event) {
    if (!notifyBle(rec)) {
      loggerDebug("notifyBle failed");
    }
  }

  if (sup.transition == SUP_TR_REOBSERVE) {
    Serial.print("[supervisor] REOBSERVE reason=");
    Serial.print(supervisorReasonName(sup.reason));
    Serial.print(" retry=");
    Serial.println(sup.retry_count);
  } else if (sup.human_review || sup.latched) {
    announceEscalation(sup);
  }

#else
  // ==========================================================
  // 監督制御なし (従来動作): JPEG を保存して CSV に追記する
  // ==========================================================
  loggerDebug("Capture start");

  ImageBuffer jpeg = captureJpeg();
  if (jpeg.data == nullptr || jpeg.size == 0) {
    loggerDebug("Capture failed or empty image");
    releaseImage(jpeg);
    return;
  }

  InferenceResult result = {};
  ImageBuffer inferenceFrame = captureInferenceFrame();
  const bool hasInferenceFrame =
    (inferenceFrame.data != nullptr && inferenceFrame.size > 0);

  if (hasInferenceFrame) {
    result = runInference(inferenceFrame);
  } else if (ENABLE_CAPTURE_FALLBACK && !g_loggedCaptureFallback) {
    loggerInfo("Inference frame is unavailable. Saving captures in fallback mode.");
    g_loggedCaptureFallback = true;
  }

  EventRecord rec = makeEventRecord(result, now);

  const bool eventTriggered = shouldPersistCapture(result, hasInferenceFrame);

  if (!eventTriggered) {
    loggerDebug("No event");
    if (inferenceFrame.data != nullptr && inferenceFrame.data != jpeg.data) {
      releaseImage(inferenceFrame);
    }
    releaseImage(jpeg);
    return;
  }

  if (SAVE_JPEG && !saveJpeg(rec.image_name, jpeg)) {
    loggerDebug("saveJpeg failed");
  }

  if (ENABLE_LOG && !appendEventCsv(rec)) {
    loggerDebug("appendEventCsv failed");
  }

  if (ENABLE_BLE && hasInferenceFrame && result.confidence >= CONF_THRESHOLD) {
    if (!notifyBle(rec)) {
      loggerDebug("notifyBle failed");
    }
  }

  loggerEvent(rec);

  if (inferenceFrame.data != nullptr && inferenceFrame.data != jpeg.data) {
    releaseImage(inferenceFrame);
  }
  releaseImage(jpeg);
#endif
}
