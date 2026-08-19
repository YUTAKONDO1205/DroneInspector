#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""
damage_score の生成 — 学習済みモデルを test split に適用してラベル付きスコアを得る.

目的:
  MIL のログ再生に必要な (画像, 正解ラベル, damage_score) の対応表を作る.
  これが無いと Event Recall = TP/(TP+FN) が計算できず, RQ1/H1 が測定不能になる.

重要な設計判断:
  1. **学習時の分割を厳密に再現する。** DroneInspector/uav_model.py と同一の
     ファイル列挙順・shuffle seed・train_test_split の seed を使い, test split
     (全体の15%) だけをスコアリングする. 学習に使った画像でスコアを出すと
     楽観的に偏り, 論文の主張が壊れる.
  2. **前処理も学習時と一致させる。** uav_model.py の decode_img は
     decode_jpeg(channels=3) -> resize(160,160) -> /255.0 で [0,1] に入れる.
     モデル側が preprocess_input(x*255) を内包しているかどうかは保存形式に
     依存するので, **推測せず両方を実測して分離性能の良い方を採る**.

使い方:
    .venv-tf\\Scripts\\python.exe generate_scores.py            # 検証 + 本実行
    .venv-tf\\Scripts\\python.exe generate_scores.py --probe-only  # 前処理の検証だけ
"""

from __future__ import annotations

import argparse
import hashlib
import os
import sys
from pathlib import Path

os.environ.setdefault("TF_CPP_MIN_LOG_LEVEL", "2")

import numpy as np
import pandas as pd
import tensorflow as tf
from sklearn.model_selection import train_test_split
from sklearn.metrics import (accuracy_score, precision_score, recall_score,
                             f1_score, roc_auc_score, average_precision_score,
                             confusion_matrix)

DATASET = Path(r"C:\Users\PC_User\OneDrive - 近畿大学\ドキュメント\Concrete Crack Images for Classification")
MODEL = Path(os.environ.get(
    "ISR_SIAS_MODEL_PATH",
    r"C:\Users\PC_User\crack_v11\models\crack_classifier_best.keras",
))
EXPECTED_MODEL_SHA256 = "ac3081953737b07ed351c61b93a5268460ea3c7bb2f862ea5538bd8d10ea2e5c"

# uav_model.py と同一の定数
IMG_SIZE = (160, 160)
MAX_PER_CLASS = 10000
SHUFFLE_SEED = 42
SPLIT_SEED = 42
BATCH = 64


def build_split() -> tuple[pd.DataFrame, pd.DataFrame, pd.DataFrame]:
    """uav_model.py の分割を厳密に再現する."""
    pos = sorted((DATASET / "Positive").glob("*.jpg"))[:MAX_PER_CLASS]
    neg = sorted((DATASET / "Negative").glob("*.jpg"))[:MAX_PER_CLASS]
    df = pd.concat([
        pd.DataFrame({"filepath": [str(p) for p in pos], "label": 1}),
        pd.DataFrame({"filepath": [str(p) for p in neg], "label": 0}),
    ], ignore_index=True)
    df = df.sample(frac=1, random_state=SHUFFLE_SEED).reset_index(drop=True)
    train_df, temp_df = train_test_split(
        df, test_size=0.30, stratify=df["label"], random_state=SPLIT_SEED)
    val_df, test_df = train_test_split(
        temp_df, test_size=0.50, stratify=temp_df["label"], random_state=SPLIT_SEED)
    return train_df, val_df, test_df


def make_ds(paths, scale: str):
    """scale='unit' なら [0,1], 'raw' なら [0,255] で流す."""
    def decode(path):
        img = tf.io.read_file(path)
        img = tf.image.decode_jpeg(img, channels=3)
        img = tf.image.resize(img, IMG_SIZE)
        img = tf.cast(img, tf.float32)
        return img / 255.0 if scale == "unit" else img
    ds = tf.data.Dataset.from_tensor_slices(np.array(paths))
    return ds.map(decode, num_parallel_calls=tf.data.AUTOTUNE) \
             .batch(BATCH).prefetch(tf.data.AUTOTUNE)


def score(model, paths, scale: str) -> np.ndarray:
    return model.predict(make_ds(paths, scale), verbose=0).ravel()


def report(name, y_true, y_prob, thr=0.5):
    y_pred = (y_prob >= thr).astype(int)
    tn, fp, fn, tp = confusion_matrix(y_true, y_pred, labels=[0, 1]).ravel()
    print(f"  {name:6s} acc={accuracy_score(y_true, y_pred):.4f} "
          f"prec={precision_score(y_true, y_pred, zero_division=0):.4f} "
          f"rec={recall_score(y_true, y_pred, zero_division=0):.4f} "
          f"f1={f1_score(y_true, y_pred, zero_division=0):.4f} "
          f"auc={roc_auc_score(y_true, y_prob):.4f} "
          f"ap={average_precision_score(y_true, y_prob):.4f}  "
          f"[TP={tp} FP={fp} FN={fn} TN={tn}]")
    return roc_auc_score(y_true, y_prob)


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--probe-n", type=int, default=400,
                    help="前処理の検証に使う枚数 (クラス均衡)")
    ap.add_argument("--probe-only", action="store_true")
    ap.add_argument("--out", type=Path,
                    default=Path(__file__).resolve().parent.parent / "results")
    args = ap.parse_args()

    if not MODEL.is_file():
        print(f"ERROR: model not found: {MODEL}", file=sys.stderr)
        return 1
    digest = hashlib.sha256(MODEL.read_bytes()).hexdigest()
    if digest != EXPECTED_MODEL_SHA256:
        print(f"ERROR: checkpoint SHA-256 mismatch: {digest}", file=sys.stderr)
        return 1

    print(f"tensorflow {tf.__version__}")
    model = tf.keras.models.load_model(MODEL)
    print(f"model input {model.input_shape} output {model.output_shape}")

    train_df, val_df, test_df = build_split()
    print(f"\nsplit (uav_model.py と同一): train={len(train_df)} val={len(val_df)} test={len(test_df)}")
    print(f"test の内訳: {test_df['label'].value_counts().to_dict()}")

    # ---------- 1. 前処理の検証 ----------
    half = args.probe_n // 2
    probe = pd.concat([
        test_df[test_df["label"] == 1].sample(
            min(half, int((test_df["label"] == 1).sum())), random_state=0),
        test_df[test_df["label"] == 0].sample(
            min(half, int((test_df["label"] == 0).sum())), random_state=0),
    ]).reset_index(drop=True)
    probe_paths = probe["filepath"].tolist()
    probe_y = probe["label"].to_numpy()
    print(f"\n--- 前処理の検証 (test から n={len(probe)}) ---")
    aucs = {}
    for scale in ("unit", "raw"):
        p = score(model, probe_paths, scale)
        aucs[scale] = report(scale, probe_y, p)
    chosen = max(aucs, key=aucs.get)
    print(f"  => 採用: scale='{chosen}' (AUC {aucs[chosen]:.4f} vs "
          f"{aucs['raw' if chosen=='unit' else 'unit']:.4f})")
    if chosen != "unit":
        print("  [WARN] uav_model.py の decode_img は /255.0 で [0,1] に入れている。"
              "raw の方が良いのは想定外なので, モデルの保存形式を確認すること。")

    if args.probe_only:
        return 0

    # ---------- 2. test split 全件をスコアリング ----------
    print(f"\n--- test split {len(test_df)} 件をスコアリング (scale='{chosen}') ---")
    y_prob = score(model, test_df["filepath"].tolist(), chosen)
    y_true = test_df["label"].to_numpy()
    print("  全体:")
    report("test", y_true, y_prob)

    args.out.mkdir(parents=True, exist_ok=True)
    out = pd.DataFrame({
        "image": [Path(p).name for p in test_df["filepath"]],
        "filepath": test_df["filepath"].to_numpy(),
        "label": y_true,
        "damage_score": y_prob,
    })
    csv_path = args.out / "scores.csv"
    out.to_csv(csv_path, index=False, float_format="%.6f")

    # ---------- 3. 閾値掃引 (p_mid / p_high の校正材料) ----------
    print("\n--- 閾値掃引 (Baseline B の θ と Proposed の p_mid/p_high の校正材料) ---")
    print(f"{'thr':>5s} {'recall':>8s} {'prec':>8s} {'f1':>8s} {'FN':>6s} {'FP':>6s} "
          f"{'保存率':>8s}")
    rows = []
    for thr in np.arange(0.05, 1.00, 0.05):
        y_pred = (y_prob >= thr).astype(int)
        tn, fp, fn, tp = confusion_matrix(y_true, y_pred, labels=[0, 1]).ravel()
        rec = recall_score(y_true, y_pred, zero_division=0)
        pre = precision_score(y_true, y_pred, zero_division=0)
        keep = float(y_pred.mean())          # 保存/送信されるフレームの割合
        rows.append({"threshold": round(float(thr), 2), "recall": rec, "precision": pre,
                     "f1": f1_score(y_true, y_pred, zero_division=0),
                     "FN": int(fn), "FP": int(fp), "keep_rate": keep})
        print(f"{thr:5.2f} {rec:8.4f} {pre:8.4f} "
              f"{f1_score(y_true, y_pred, zero_division=0):8.4f} {fn:6d} {fp:6d} "
              f"{keep*100:7.1f}%")
    pd.DataFrame(rows).to_csv(args.out / "threshold_sweep.csv", index=False,
                              float_format="%.6f")

    print(f"\nwrote: {csv_path}  ({len(out)} rows)")
    print(f"wrote: {args.out / 'threshold_sweep.csv'}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
