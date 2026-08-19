#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""
T2-1: joint_table.csv (1,000 パッチ x 9 条件 = 9,000 行) の決定性検証と成分抽出.

やること:
  1. joint_table.csv の 1,000 パッチを実データセットから読み直し, 9 条件で
     q_image を再計算して, 保存値との最大絶対誤差を出す (決定性検証).
  2. 通れば lap_var / rms_contrast / clip_frac を components_1000.csv に保存する.
     これで T2-2 / T2-3 / T2-4 は画像処理なしの純算術になる.

重要 — 再現するのは「joint_table.csv を作った経路」であること:
  generate_joint_table.py は劣化を **RGB** に適用し, その劣化 RGB を
  cv2.cvtColor(..., COLOR_RGB2GRAY) でグレー化してから measure() している.
  quality_calibration.py 単体の経路 (load_gray で直接グレー読み -> degrade) とは
  非線形演算 (gain のクリップ, contrast の平均) で結果が変わりうる.
  本スクリプトは **両方** を計算し, どちらが joint_table.csv を再現するかを報告する.

  なお generate_joint_table.degrade_rgb は quality_calibration.degrade と
  完全に同一実装 (contrast の m = arr.mean() も 3ch 全体平均で一致) なので,
  degrade は quality_calibration から import したものを RGB に適用すれば足りる.
  measure() / q_image() も同様に import して使う (コピー実装はしない).

出力:
  results/components_1000.csv
"""

from __future__ import annotations

import argparse
import sys
import time
from pathlib import Path

import cv2
import numpy as np
import pandas as pd

sys.path.insert(0, str(Path(__file__).resolve().parent))
from quality_calibration import (  # noqa: E402
    DEGRADATIONS, degrade, measure, q_image, load_gray, DEFAULT_DATASET,
)

RESULTS = Path(__file__).resolve().parent.parent / "results"
TOL = 1e-4


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--dataset", type=Path, default=DEFAULT_DATASET)
    ap.add_argument("--results", type=Path, default=RESULTS)
    ap.add_argument("--limit", type=int, default=0, help="デバッグ用: 先頭 N パッチだけ")
    args = ap.parse_args()

    # ---------- 正規化基準 (joint_table 生成時と同一) ----------
    import json
    calib = json.loads((args.results / "quality_calibration.json").read_text(encoding="utf-8"))
    ref = calib["normalization_reference"]
    print(f"ref: L_ref={ref['L_ref']!r} C_ref={ref['C_ref']!r} T_clip={ref['T_clip']!r}")

    # ---------- joint_table ----------
    jt = pd.read_csv(args.results / "joint_table.csv")
    print(f"joint_table.csv: {len(jt)} rows, conditions={jt['condition'].nunique()}, "
          f"uids={jt['uid'].nunique()}")

    patches = (jt[["uid", "image", "label"]]
               .drop_duplicates()
               .sort_values("uid")
               .reset_index(drop=True))
    print(f"unique patches: {len(patches)} "
          f"(pos={int((patches.label == 1).sum())} / neg={int((patches.label == 0).sum())})")
    if args.limit:
        patches = patches.head(args.limit)

    # 元 q_image を (uid, condition) で引けるように
    orig = {(r.uid, r.condition): r.q_image for r in jt.itertuples(index=False)}

    pos_dir, neg_dir = args.dataset / "Positive", args.dataset / "Negative"
    for d in (pos_dir, neg_dir):
        if not d.is_dir():
            print(f"ERROR: not found: {d}", file=sys.stderr)
            return 1

    # ---------- 走査 ----------
    rows = []
    missing = []
    t0 = time.time()
    for i, p in enumerate(patches.itertuples(index=False), start=1):
        d = pos_dir if int(p.label) == 1 else neg_dir
        fp = d / str(p.image)
        if not fp.is_file():
            missing.append((p.uid, str(fp)))
            continue

        # 経路A: joint_table.csv と同じ (RGB に劣化 -> RGB2GRAY)
        bgr = cv2.imdecode(np.fromfile(str(fp), dtype=np.uint8), cv2.IMREAD_COLOR)
        if bgr is None:
            missing.append((p.uid, str(fp) + " [decode failed]"))
            continue
        rgb = cv2.cvtColor(bgr, cv2.COLOR_BGR2RGB)

        # 経路B: quality_calibration.py 単体と同じ (load_gray -> グレーに劣化)
        gray0 = load_gray(fp)

        for cond, spec in DEGRADATIONS:
            gA = cv2.cvtColor(degrade(rgb, spec), cv2.COLOR_RGB2GRAY)
            mA = measure(gA)
            qA = q_image(mA, ref)

            mB = measure(degrade(gray0, spec))
            qB = q_image(mB, ref)

            q0 = orig.get((p.uid, cond), float("nan"))
            rows.append({
                "uid": p.uid, "image": p.image, "label": int(p.label), "condition": cond,
                "lap_var": mA.lap_var, "mean_lum": mA.mean_lum,
                "rms_contrast": mA.rms_contrast, "tenengrad": mA.tenengrad,
                "clip_frac": mA.clip_frac,
                "q_image_recomputed": qA,
                "q_image_original": q0,
                "q_image_graypath": qB,
                "lap_var_graypath": mB.lap_var,
                "rms_contrast_graypath": mB.rms_contrast,
                "clip_frac_graypath": mB.clip_frac,
            })

        if i % 100 == 0 or i == len(patches):
            el = time.time() - t0
            print(f"  [{i}/{len(patches)}] {el:6.1f}s  ({el/i*1000:.1f} ms/patch)", flush=True)

    if missing:
        print(f"\n[WARN] 見つからない/読めない画像 {len(missing)} 件:")
        for u, f in missing[:20]:
            print(f"    {u}  {f}")

    df = pd.DataFrame(rows)
    print(f"\n再計算 {len(df)} 行")

    # ---------- 決定性の判定 ----------
    ok = df["q_image_original"].notna()
    n_cmp = int(ok.sum())
    errA = (df.loc[ok, "q_image_recomputed"] - df.loc[ok, "q_image_original"]).abs()
    errB = (df.loc[ok, "q_image_graypath"] - df.loc[ok, "q_image_original"]).abs()
    maxA, maxB = float(errA.max()), float(errB.max())
    print(f"\n=== 決定性 (突合 {n_cmp} 行) ===")
    print(f"  経路A (RGB劣化 -> RGB2GRAY, joint_table と同じ): max|err| = {maxA:.3e}  "
          f"median = {float(errA.median()):.3e}")
    print(f"  経路B (load_gray -> グレー劣化, qc.py 単体)     : max|err| = {maxB:.3e}  "
          f"median = {float(errB.median()):.3e}")

    for tag, err in (("A", errA), ("B", errB)):
        print(f"\n--- 経路{tag}: 条件 x クラス別 max|err| ---")
        t = df.loc[ok].assign(_e=err)
        piv = t.pivot_table(index="condition", columns="label", values="_e", aggfunc="max")
        print(piv.to_string(float_format=lambda v: f"{v:.3e}"))
        print(f"  {tol_line(err)}")

    deterministic = maxA <= TOL
    print(f"\ndeterministic (経路A, tol={TOL}) = {deterministic}")

    if not deterministic:
        print("\n[FAIL] 経路A が joint_table.csv を再現しない。ずれの大きい上位20行:")
        t = df.loc[ok].assign(_e=errA).sort_values("_e", ascending=False)
        print(t.head(20)[["uid", "label", "condition", "q_image_recomputed",
                          "q_image_original", "_e"]].to_string(index=False))
        return 2

    out = args.results / "components_1000.csv"
    df.to_csv(out, index=False)
    print(f"\nwrote: {out}  ({len(df)} rows)")
    return 0


def tol_line(err) -> str:
    return (f"<=1e-6: {float((err <= 1e-6).mean())*100:.2f}%  "
            f"<=1e-4: {float((err <= 1e-4).mean())*100:.2f}%  "
            f">1e-3: {int((err > 1e-3).sum())} 行")


if __name__ == "__main__":
    raise SystemExit(main())
