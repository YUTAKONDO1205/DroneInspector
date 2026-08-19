#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""
劣化条件下の (q_image, damage_score, 正解ラベル) 同時表を作る.

なぜ必要か:
  clean 画像では分類器が飽和している (test split 3000件で AUC 1.0000, FN 1件).
  つまり **clean 条件では Score-only ベースラインが既にほぼ完璧で, 提案手法が
  改善する余地が無い**. 提案手法の価値は「認識が壊れる劣化条件で, 品質判定が
  それを検知して再観測させる」ことにしかない.

  したがって評価の中心は劣化条件であり, そこでの damage_score の分布を
  実測しない限り, RQ1/H1 は設計できない. 本スクリプトがその一次データを作る.

出力 results/joint_table.csv は MIL のログ再生入力そのものである:
  image, label, condition, q_image, damage_score

注意:
  劣化は RGB に対して適用し, q_image はその劣化 RGB のグレースケールから計算する
  (実機が劣化した画像そのものを見るのと同じ順序). 正規化基準 L_ref/C_ref は
  quality_calibration.py v3 と同一の値を使う.
"""

from __future__ import annotations

import argparse
import json
import os
import sys
from pathlib import Path

os.environ.setdefault("TF_CPP_MIN_LOG_LEVEL", "2")

import cv2
import numpy as np
import pandas as pd
import tensorflow as tf

sys.path.insert(0, str(Path(__file__).resolve().parent))
from quality_calibration import DEGRADATIONS, measure, q_image  # noqa: E402
from generate_scores import build_split, MODEL, IMG_SIZE        # noqa: E402


def degrade_rgb(rgb: np.ndarray, spec) -> np.ndarray:
    """quality_calibration.degrade と同一の処理を RGB に適用する."""
    if spec is None:
        return rgb
    kind, param = spec
    if kind == "gauss":
        k = int(param)
        return cv2.GaussianBlur(rgb, (k, k), 0)
    if kind == "motion":
        k = int(param)
        kernel = np.zeros((k, k), np.float32)
        kernel[k // 2, :] = 1.0 / k
        return cv2.filter2D(rgb, -1, kernel)
    if kind == "gain":
        return np.clip(rgb.astype(np.float32) * float(param), 0, 255).astype(np.uint8)
    if kind == "contrast":
        m = rgb.mean()
        return np.clip((rgb.astype(np.float32) - m) * float(param) + m, 0, 255).astype(np.uint8)
    raise ValueError(kind)


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--n", type=int, default=1000,
                    help="test split から使う枚数 (クラス均衡)")
    ap.add_argument("--batch", type=int, default=64)
    ap.add_argument("--out", type=Path,
                    default=Path(__file__).resolve().parent.parent / "results")
    args = ap.parse_args()

    calib = json.loads((args.out / "quality_calibration.json").read_text(encoding="utf-8"))
    ref = calib["normalization_reference"]
    q_min = calib["q_min"]
    print(f"q_image 基準: L_ref={ref['L_ref']:.4f} C_ref={ref['C_ref']:.4f} "
          f"T_clip={ref['T_clip']} q_min={q_min}")

    _, _, test_df = build_split()
    half = args.n // 2
    sub = pd.concat([
        test_df[test_df["label"] == 1].sample(min(half, int((test_df["label"] == 1).sum())),
                                              random_state=0),
        test_df[test_df["label"] == 0].sample(min(half, int((test_df["label"] == 0).sum())),
                                              random_state=0),
    ]).reset_index(drop=True)
    print(f"test split から n={len(sub)} を抽出 "
          f"(Positive {int((sub['label']==1).sum())} / Negative {int((sub['label']==0).sum())})")

    model = tf.keras.models.load_model(MODEL)
    print(f"model {model.input_shape} -> {model.output_shape}\n")

    records = []
    for cond_name, spec in DEGRADATIONS:
        imgs, qs = [], []
        for fp in sub["filepath"]:
            bgr = cv2.imdecode(np.fromfile(fp, dtype=np.uint8), cv2.IMREAD_COLOR)
            rgb = cv2.cvtColor(bgr, cv2.COLOR_BGR2RGB)
            deg = degrade_rgb(rgb, spec)
            gray = cv2.cvtColor(deg, cv2.COLOR_RGB2GRAY)
            qs.append(q_image(measure(gray), ref))
            imgs.append(cv2.resize(deg, IMG_SIZE, interpolation=cv2.INTER_LINEAR))
        x = np.stack(imgs).astype(np.float32) / 255.0        # 学習時と同じ [0,1]
        p = model.predict(x, batch_size=args.batch, verbose=0).ravel()
        for name, lab, q, s in zip(sub["filepath"], sub["label"], qs, p):
            base = Path(str(name)).name
            # 注意: Positive/ と Negative/ でファイル名が衝突する (実測で31件).
            #       image 単独は一意キーにならないので uid を明示的に持たせる.
            records.append({"uid": f"{'P' if lab == 1 else 'N'}_{base}",
                            "image": base, "label": int(lab),
                            "condition": cond_name, "q_image": float(q),
                            "damage_score": float(s)})
        pos = np.array([r["damage_score"] for r in records[-len(sub):]])[sub["label"].to_numpy() == 1]
        neg = np.array([r["damage_score"] for r in records[-len(sub):]])[sub["label"].to_numpy() == 0]
        qa = np.array(qs)
        print(f"{cond_name:18s} score: Pos med={np.median(pos):.4f} Neg med={np.median(neg):.4f} "
              f"| Recall@0.5={float((pos>=0.5).mean())*100:5.1f}% "
              f"| q<q_min={float((qa<q_min).mean())*100:5.1f}%")

    df = pd.DataFrame(records)
    out = args.out / "joint_table.csv"
    df.to_csv(out, index=False, float_format="%.6f")
    print(f"\nwrote: {out}  ({len(df)} rows = {len(sub)} images x {len(DEGRADATIONS)} conditions)")

    # ---- 提案手法が効く余地があるかの一次判定 ----
    print("\n=== 品質ゲートが「認識が壊れた観測」を捕まえられているか ===")
    print(f"{'condition':18s} {'Recall@0.5':>11s} {'見落とし':>9s} "
          f"{'うちq<q_min':>11s} {'捕捉率':>8s}")
    for cond_name, _ in DEGRADATIONS:
        d = df[(df.condition == cond_name) & (df.label == 1)]
        miss = d[d.damage_score < 0.5]
        caught = miss[miss.q_image < q_min]
        rate = len(caught) / len(miss) * 100 if len(miss) else float("nan")
        print(f"{cond_name:18s} {float((d.damage_score>=0.5).mean())*100:10.1f}% "
              f"{len(miss):8d} {len(caught):10d} "
              f"{rate:7.1f}%" if len(miss) else
              f"{cond_name:18s} {float((d.damage_score>=0.5).mean())*100:10.1f}% "
              f"{0:8d} {0:10d} {'--':>8s}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
