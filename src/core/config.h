#pragma once

// ============================================================
// システム動作
// ============================================================
#define CONF_THRESHOLD          0.30f
#define CAPTURE_INTERVAL_MS     1000UL
#define IMU_INTERVAL_MS         50UL

#define SAVE_JPEG               true
#define ENABLE_BLE              true
#define ENABLE_IMU              true
#define ENABLE_LOG              true

// ============================================================
// デバッグ / 開発
// ============================================================
#define ALWAYS_SAVE_DEBUG       false
#define ENABLE_SERIAL_DEBUG     true
#define ENABLE_CAPTURE_FALLBACK true

// ============================================================
// モデル入力
// ============================================================
// uav_model.py から出力する MobileNetV2 は 160x160 入力で学習している。
#define INPUT_WIDTH             160
#define INPUT_HEIGHT            160
#define INPUT_CHANNELS          3

// ============================================================
// ファイル / 保存設定
// ============================================================
#define EVENTS_CSV_NAME         "events.csv"
#define IMAGE_NAME_PREFIX       "IMG_"
#define IMAGE_NAME_EXT          ".JPG"
#define RUN_ID_DEFAULT          "RUN01"

// ============================================================
// BLE 設定
// ============================================================
#define BLE_DEVICE_NAME         "DroneInspector"

// ============================================================
// ロガー
// ============================================================
#define SERIAL_BAUDRATE         115200

// ============================================================
// 実行時画質ゲート (Runtime image-quality gate)
// ============================================================
// research/ の測定に基づく凍結パラメータ。
//   - V_REF / C_REF: 校正 split (seed 42) の clean negative 300 枚の p5 値
//     research/model_analysis/results/quality_calibration.json
//   - Q_MIN: 同 split で Youden J を最大化する値
// 値そのものは撮像系に依存する。別のカメラ・別の被写体に移すときは、
// 値を持ち込まず research/bench_firmware/QRecapture3 と同じ手順で選び直す。
#define QUALITY_GATE_ENABLED    true

#define Q_V_REF                 10.142954279589901f   // Laplacian variance 基準
#define Q_C_REF                 0.019227809594786666f // RMS contrast 基準
#define Q_T_CLIP                0.1f                  // 飽和画素率の許容
#define Q_MIN                   0.98f                 // 品質ゲート閾値
#define Q_EPS                   1e-9f                 // 因子の下限
#define Q_CLIP_LOW              5                     // これ以下を黒潰れとみなす
#define Q_CLIP_HIGH             250                   // これ以上を白飛びとみなす

// 品質評価に使う正方パッチの一辺。校正時のジオメトリと同一にする。
#define Q_PATCH_SIZE            227

// ============================================================
// 判断マージンによる棄却 (Eq.2)
// ============================================================
// r = 1[ q < Q_MIN  OR  |s - delta| < MARGIN_M_MIN ]
// delta = CONF_THRESHOLD。MARGIN_M_MIN は delta ごとに事後フィットした値で、
// research/model_analysis/tools/deployment_inference.py:51 と一致させること。
//   delta=0.30 -> 0.298584 / delta=0.50 -> 0.498244
#define MARGIN_M_MIN            0.298584f

// ============================================================
// 監督制御 (supervisor)
// ============================================================
#define SUP_N_MAX               2     // 再撮像の飽和回数。これを超えたら人へ回す
#define SUP_CAPTURE_FAIL_MAX    2     // 連続撮像失敗で安全停止に入る回数
#define SUP_STORAGE_FAIL_MAX    2     // 連続保存失敗で安全停止に入る回数
#define SUP_RELEASE_ENABLED     true  // ラッチ解除コマンドを受け付けるか

// ============================================================
// 証跡ストア (evidence store)
// ============================================================
// 1 レコード 1 不変ファイル + 再構築可能な索引。
// 索引は「保存するもの」ではなく「走査して作り直せるもの」として扱う。
#define EVIDENCE_DIR            "EV"
#define EVIDENCE_EXT            ".REC"
#define EVIDENCE_INDEX_NAME     "index.csv"
#define EVIDENCE_MAGIC          0x31525645UL   // 'EVR1'
#define EVIDENCE_HEADER_BYTES   16
