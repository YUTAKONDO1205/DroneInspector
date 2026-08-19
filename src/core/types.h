#pragma once

#include <Arduino.h>
#include <stdint.h>
#include <stddef.h>

// ============================================================
// IMU sample
// ============================================================
struct ImuSample {
  float ax = 0.0f;
  float ay = 0.0f;
  float az = 0.0f;

  float gx = 0.0f;
  float gy = 0.0f;
  float gz = 0.0f;

  float acc_norm = 0.0f;
  float gyro_norm = 0.0f;

  unsigned long ts_ms = 0;
};

// ============================================================
// Inference result
// ============================================================
struct InferenceResult {
  bool detected = false;
  float confidence = 0.0f;
  unsigned long ts_ms = 0;
};

// ============================================================
// Image buffer
// ============================================================
struct ImageBuffer {
  uint8_t* data = nullptr;
  size_t size = 0;

  uint16_t width = 0;
  uint16_t height = 0;
};

// ============================================================
// Event record
// ============================================================
struct EventRecord {
  char run_id[16] = {0};

  uint32_t frame_id = 0;
  unsigned long ts_ms = 0;

  bool detected = false;
  float confidence = 0.0f;

  ImuSample imu = {};

  char image_name[32] = {0};

  // ---- 実行時監督制御が付与するフィールド ----
  float q = 0.0f;                 // Eq.(1) の画質
  bool score_valid = false;       // 分類器が実際にスコアを返したか
  float decision_margin = 0.0f;   // |score - delta|
  uint32_t frame_hash = 0;        // 撮像したフレームの FNV-1a ハッシュ
  uint8_t state = 1;              // SupervisorState
  uint8_t transition = 0;         // SupervisorTransition
  uint8_t reason = 0;             // RejectReason
  uint8_t retry_count = 0;
  bool rejected = false;
  bool human_review = false;
};

// ============================================================
// Image quality metrics (Eq. 1)
// ============================================================
// q = [ min(1, V/V_ref) * min(1, C/C_ref) * max(0, 1 - f_clip/T_clip) ]^(1/3)
struct QualityMetrics {
  float lap_var = 0.0f;       // Laplacian variance (鮮鋭度)
  float rms_contrast = 0.0f;  // RMS contrast / 255
  float clip_frac = 0.0f;     // 黒潰れ + 白飛び画素の割合
  float q = 0.0f;             // 合成品質 [0,1]
  bool valid = false;         // 計算が成立したか
};

// ============================================================
// Supervisor
// ============================================================
// research/matlab/buildStateflowSupervisor.m の 5 状態と同じ符号化。
enum SupervisorState : uint8_t {
  SUP_NORMAL_INSPECTION = 1,
  SUP_REOBSERVATION     = 2,
  SUP_CAPTURE_RECOVERY  = 3,
  SUP_STORAGE_RECOVERY  = 4,
  SUP_SAFE_TERMINATION  = 5   // ラッチ。ここからは自力で戻らない
};

enum SupervisorTransition : uint8_t {
  SUP_TR_NONE = 0,
  SUP_TR_ACCEPT_NEGATIVE,
  SUP_TR_ACCEPT_POSITIVE,
  SUP_TR_REOBSERVE,
  SUP_TR_ESCALATE,
  SUP_TR_CAPTURE_FAIL,
  SUP_TR_STORAGE_FAIL,
  SUP_TR_LATCHED,      // すでに安全停止中で、入力は評価されない
  SUP_TR_RELEASED
};

enum RejectReason : uint8_t {
  REJ_NONE = 0,
  REJ_LOW_QUALITY,
  REJ_LOW_MARGIN,
  REJ_QUALITY_AND_MARGIN,
  REJ_CAPTURE_FAILED,
  REJ_STORAGE_FAILED,
  REJ_RETRY_EXHAUSTED,
  REJ_SCORE_MISSING     // 分類器のスコアが無い。受理してはならない
};

// 監督制御に渡す 1 観測。
struct Observation {
  uint32_t frame_id = 0;
  bool capture_ok = false;    // 撮像そのものが成立したか
  bool storage_ok = false;    // 証跡のコミットが成立したか
  float q = 0.0f;
  float score = 0.0f;         // 分類器の damage score
  bool score_valid = false;   // 分類器が実際にスコアを返したか
  uint32_t frame_hash = 0;    // FNV-1a。古いバッファの使い回しを検出する
  unsigned long ts_ms = 0;
};

// 監督制御の 1 ステップ出力。
struct SupervisorOutput {
  SupervisorState state = SUP_NORMAL_INSPECTION;
  SupervisorTransition transition = SUP_TR_NONE;
  RejectReason reason = REJ_NONE;

  bool quality_reject = false;
  bool margin_reject = false;
  bool fused_reject = false;
  bool class_positive = false;
  bool damage_event = false;
  bool human_review = false;
  bool latched = false;

  uint8_t retry_count = 0;

  // 再撮像をまたいで保持する (q, score, frame_id) の組。
  // 「コミット済みの観測」からしか選ばない。
  bool selected_valid = false;
  uint32_t selected_frame_id = 0;
  float selected_q = 0.0f;
  float selected_score = 0.0f;
};

// ============================================================
// Evidence store
// ============================================================
struct EvidenceScanResult {
  uint32_t files_seen = 0;
  uint32_t indexed = 0;         // 索引に載った健全なレコード
  uint32_t bad_magic = 0;
  uint32_t short_record = 0;
  uint32_t crc_mismatch = 0;
  uint32_t name_mismatch = 0;   // 名前の ID とヘッダの ID が食い違う
  uint32_t quarantined = 0;
  unsigned long elapsed_ms = 0;
};
