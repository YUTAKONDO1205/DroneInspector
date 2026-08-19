#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""
配備形式 (TFLite) を host で実行し, 学習形式 (Keras) との乖離を実測する.

なぜ必要か:
  論文が使ってきた damage_score は Keras checkpoint (SHA-256 ac3081...2e5c) の
  出力である. しかし実機に載るのは DroneInspector の
  crack_classifier_mobilenetv2.tflite であり, これは同じ重みから変換された
  **別の実行体**である. 変換によってスコアが動けば, 監視器の閾値も監督制御の
  判断も動きうる. その量を測らずに「実機に載る」とは書けない.

  Spresense 実機は動いていない (ファームウェアのカメラ経路は JPEG を返し,
  classifier は RAW RGB を要求するため, 現状の実機では推論が成立しない).
  したがってここで測るのは **配備形式そのものの数値的挙動** であって,
  Spresense 上の時間・電力ではない. latency は x86 + XNNPACK の値である.

出力:
  results/deployment_inference.csv   uid, condition, label, q_image,
                                     score_keras, score_tflite, latency_ms
  results/deployment_inference.json  集計と判定反転数

使い方:
    .venv-tf\\Scripts\\python.exe deployment_inference.py
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import sys
import time
from pathlib import Path

os.environ.setdefault("TF_CPP_MIN_LOG_LEVEL", "2")

import cv2
import numpy as np
import pandas as pd
import tensorflow as tf

sys.path.insert(0, str(Path(__file__).resolve().parent))
from quality_calibration import DEGRADATIONS  # noqa: E402
from generate_scores import build_split, MODEL, EXPECTED_MODEL_SHA256, IMG_SIZE  # noqa: E402
from generate_joint_table import degrade_rgb  # noqa: E402

TFLITE = Path(r"C:\Users\PC_User\DroneInspector\crack_classifier_mobilenetv2.tflite")
DELTAS = (0.30, 0.50)
MARGIN_MIN = {0.30: 0.298584, 0.50: 0.498244}
Q_MIN = 0.98


def sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--n", type=int, default=1000)
    ap.add_argument("--batch", type=int, default=64)
    ap.add_argument("--out", type=Path,
                    default=Path(__file__).resolve().parent.parent / "results")
    args = ap.parse_args()

    if not MODEL.is_file():
        print(f"ERROR: keras checkpoint not found: {MODEL}", file=sys.stderr)
        return 1
    keras_digest = sha256(MODEL)
    if keras_digest != EXPECTED_MODEL_SHA256:
        print(f"ERROR: keras SHA-256 mismatch: {keras_digest}", file=sys.stderr)
        return 1
    if not TFLITE.is_file():
        print(f"ERROR: tflite artifact not found: {TFLITE}", file=sys.stderr)
        return 1
    tflite_digest = sha256(TFLITE)

    joint_path = args.out / "joint_table.csv"
    joint = pd.read_csv(joint_path)

    _, _, test_df = build_split()
    half = args.n // 2
    sub = pd.concat([
        test_df[test_df["label"] == 1].sample(
            min(half, int((test_df["label"] == 1).sum())), random_state=0),
        test_df[test_df["label"] == 0].sample(
            min(half, int((test_df["label"] == 0).sum())), random_state=0),
    ]).reset_index(drop=True)
    print(f"subset n={len(sub)} (identical construction to generate_joint_table.py)")

    keras_model = tf.keras.models.load_model(MODEL)
    interpreter = tf.lite.Interpreter(model_path=str(TFLITE))
    interpreter.allocate_tensors()
    in_detail = interpreter.get_input_details()[0]
    out_detail = interpreter.get_output_details()[0]
    print(f"tflite in {in_detail['shape']} {in_detail['dtype'].__name__} "
          f"out {out_detail['shape']} {out_detail['dtype'].__name__}")

    records = []
    for cond_name, spec in DEGRADATIONS:
        imgs = []
        for fp in sub["filepath"]:
            bgr = cv2.imdecode(np.fromfile(fp, dtype=np.uint8), cv2.IMREAD_COLOR)
            rgb = cv2.cvtColor(bgr, cv2.COLOR_BGR2RGB)
            deg = degrade_rgb(rgb, spec)
            imgs.append(cv2.resize(deg, IMG_SIZE, interpolation=cv2.INTER_LINEAR))
        x = np.stack(imgs).astype(np.float32) / 255.0

        p_keras = keras_model.predict(x, batch_size=args.batch, verbose=0).ravel()

        # Single-sample invoke, the call shape an embedded target would use.
        p_tflite = np.empty(len(x), dtype=np.float64)
        latency_ms = np.empty(len(x), dtype=np.float64)
        for i in range(len(x)):
            sample = x[i:i + 1]
            interpreter.set_tensor(in_detail["index"], sample)
            t0 = time.perf_counter()
            interpreter.invoke()
            latency_ms[i] = (time.perf_counter() - t0) * 1000.0
            p_tflite[i] = float(interpreter.get_tensor(out_detail["index"]).ravel()[0])

        for name, lab, sk, st, lat in zip(sub["filepath"], sub["label"],
                                          p_keras, p_tflite, latency_ms):
            base = Path(str(name)).name
            records.append({
                "uid": f"{'P' if lab == 1 else 'N'}_{base}",
                "image": base,
                "label": int(lab),
                "condition": cond_name,
                "score_keras": float(sk),
                "score_tflite": float(st),
                "latency_ms": float(lat),
            })
        diff = np.abs(p_keras - p_tflite)
        print(f"{cond_name:18s} max|dScore|={diff.max():.3e} "
              f"median|dScore|={np.median(diff):.3e} "
              f"latency median={np.median(latency_ms):.3f} ms")

    df = pd.DataFrame(records)
    df = df.merge(joint[["uid", "condition", "q_image", "damage_score"]],
                  on=["uid", "condition"], how="left", validate="one_to_one")
    if df["q_image"].isna().any():
        print("ERROR: join against joint_table.csv left unmatched rows",
              file=sys.stderr)
        return 1

    # The Keras path must reproduce the stored table; it is the same code path.
    stored_gap = float(np.abs(df["score_keras"] - df["damage_score"]).max())
    print(f"\nkeras vs stored joint_table damage_score: max abs = {stored_gap:.3e} "
          f"(joint_table.csv is printed at 6 decimals)")

    gap = np.abs(df["score_keras"] - df["score_tflite"])
    summary = {
        "schemaVersion": "1.0",
        "keras_model": str(MODEL),
        "keras_sha256": keras_digest,
        "tflite_model": str(TFLITE),
        "tflite_sha256": tflite_digest,
        "tflite_input_shape": [int(v) for v in in_detail["shape"]],
        "tflite_input_dtype": in_detail["dtype"].__name__,
        "tflite_quantization": list(in_detail["quantization"]),
        "tensorflow": tf.__version__,
        "observations": int(len(df)),
        "images": int(len(sub)),
        "conditions": int(len(DEGRADATIONS)),
        "execution_host": "x86-64 CPU with the TensorFlow Lite XNNPACK delegate",
        # 2026-08-12: この文字列は E8 (2026-08-10) より前に書かれたもので,
        # 「機上推論は成立しない」は**もう偽**である. E8 は full-integer int8 の
        # 成果物を重みフラッシュ・ストリームで Spresense 上に走らせ, ホストの
        # reference インタプリタと 12/12 ビット一致させた (94.3 s/推論).
        # ここで測っていないのは, この成果物 (出荷 dynamic-range) の**機上実行**と
        # 時間・電力である. 成果物一式を配る以上, 中の文字列も E8 と矛盾させない.
        "not_measured": ("On-target execution, latency and power for THIS "
                         "artifact. The shipped dynamic-range build was scored "
                         "on a host CPU only. On-device inference itself is no "
                         "longer open: E8 ran the full-integer int8 build on "
                         "the Spresense, bit-exact against the host reference "
                         "interpreter in 12 of 12 comparisons at 94.3 s per "
                         "inference (_hardware/00_E8_E10_RESULTS.md), and E19 "
                         "replayed that build through the same supervisor "
                         "(_hardware/04_E19_RESULTS.md)."),
        "score_gap": {
            "max": float(gap.max()),
            "median": float(np.median(gap)),
            "p99": float(np.percentile(gap, 99)),
            "mean": float(gap.mean()),
        },
        "keras_vs_stored_max_abs": stored_gap,
        "latency_ms": {
            "median": float(df["latency_ms"].median()),
            "mean": float(df["latency_ms"].mean()),
            "p95": float(df["latency_ms"].quantile(0.95)),
            "min": float(df["latency_ms"].min()),
            "max": float(df["latency_ms"].max()),
        },
        "decisions": {},
    }

    for delta in DELTAS:
        m = MARGIN_MIN[delta]
        cls_k = (df["score_keras"] >= delta).to_numpy()
        cls_t = (df["score_tflite"] >= delta).to_numpy()
        mar_k = (np.abs(df["score_keras"] - delta) < m).to_numpy()
        mar_t = (np.abs(df["score_tflite"] - delta) < m).to_numpy()
        gate = (df["q_image"] < Q_MIN).to_numpy()
        fused_k = gate | mar_k
        fused_t = gate | mar_t
        summary["decisions"][f"delta_{delta:.2f}"] = {
            "class_flips": int(np.sum(cls_k != cls_t)),
            "margin_flips": int(np.sum(mar_k != mar_t)),
            "fused_flips": int(np.sum(fused_k != fused_t)),
            "class_positive_keras": int(cls_k.sum()),
            "class_positive_tflite": int(cls_t.sum()),
            "margin_reject_keras": int(mar_k.sum()),
            "margin_reject_tflite": int(mar_t.sum()),
        }
        print(f"delta={delta:.2f}: class flips={np.sum(cls_k != cls_t)} "
              f"margin flips={np.sum(mar_k != mar_t)} "
              f"fused flips={np.sum(fused_k != fused_t)}")

    args.out.mkdir(parents=True, exist_ok=True)
    csv_path = args.out / "deployment_inference.csv"
    df[["uid", "image", "label", "condition", "q_image", "score_keras",
        "score_tflite", "latency_ms"]].to_csv(
            csv_path, index=False, float_format="%.9f")
    (args.out / "deployment_inference.json").write_text(
        json.dumps(summary, indent=2, ensure_ascii=False), encoding="utf-8")
    print(f"\nwrote: {csv_path} ({len(df)} rows)")
    print(f"wrote: {args.out / 'deployment_inference.json'}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
