#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""
q_image (画像品質指標) の実測校正スクリプト.

設計書 DES-ISR-SIAS-2026-01 §5.2 が定義する部分指標
  - Laplacian variance (ぼけ)
  - Mean luminance     (露出)
  - Contrast           (低コントラスト)
から単一の q_image を合成し, §5.3 の閾値 q_min に測定上の根拠を与える.

重要 — 本スクリプトが出す値は「測定値」である. 設計目標値ではない.
damage_score は算出しない (TensorFlow 未導入のため). 品質チャネルのみを扱う.

--------------------------------------------------------------------------
版の履歴 — 設計上の判断が2度変わっているので記録を残す
--------------------------------------------------------------------------
v1: expo を「平均輝度が clean 分布の 5-95 パーセンタイル帯の中心からどれだけ
    離れているか」で定義した.
    → 構成上 clean の 10% が必ず帯外に落ち, 幾何平均が 0 へ潰れ,
      正常画像の 46% が q < 0.65 になった (実測). 破棄.

v2: expo をクリップ (飽和) 画素率で定義し直した.
    → clean 通過率は改善したが, ラベル別に集計すると
      Positive(ひび有) の q 中央値 0.9996 / Negative(ひび無) 0.6324,
      lap_var 中央値 76.3 vs 22.5 と, **指標がクラスそのものと交絡**していた.
      ひび割れは表面テクスチャなので Laplacian 分散が高い. つまり v2 の
      q_image は「ぼけ」ではなく「ひびの有無」を測っていた.
      正常な平滑壁面の 29.7% が低品質判定になり, 再観測しても
      テクスチャは恒常特性なので解消しない. 破棄.

v3 (本版): 正規化基準 L_ref / C_ref を **Negative(平滑面) の clean 分布**から
    導出する. 平滑面が「鮮鋭に撮れている」状態を基準 1.0 に置くことで,
    テクスチャの豊かさではなく撮像の劣化を測る指標になる.
    加えて,
      - 校正 split と評価 split を **別 seed で分離** (in-sample 評価の排除)
      - 通過率・検出率を **クラス別に報告** (交絡の再発を検知できるようにする)
      - q_min の探索を clean vs 中劣化を含む全劣化条件で行う
--------------------------------------------------------------------------

使い方:
    python quality_calibration.py --per-class 300 --calib-seed 42 --eval-seed 7

依存: numpy, opencv-python (既定 Python 3.14 に導入済みを確認)
"""

from __future__ import annotations

import argparse
import csv
import json
import random
import sys
from dataclasses import dataclass
from pathlib import Path

import cv2
import numpy as np

# データセット既定パス (Positive/Negative 各 20,000 枚の実在を確認済み)
DEFAULT_DATASET = Path(
    r"C:\Users\PC_User\OneDrive - 近畿大学\ドキュメント\Concrete Crack Images for Classification"
)

DEGRADATIONS = [
    ("clean", None),
    ("gauss_blur_k5", ("gauss", 5)),
    ("gauss_blur_k9", ("gauss", 9)),
    ("gauss_blur_k15", ("gauss", 15)),
    ("motion_blur_15", ("motion", 15)),
    ("motion_blur_25", ("motion", 25)),
    ("underexpose_0.35", ("gain", 0.35)),
    ("overexpose_2.2", ("gain", 2.2)),
    ("lowcontrast_0.30", ("contrast", 0.30)),
]

# 「劣化」とみなす条件 (q_min 探索の陽性側). clean 以外すべてを使う.
DEGRADED_CONDITIONS = [name for name, spec in DEGRADATIONS if spec is not None]


@dataclass
class QualityMetrics:
    lap_var: float          # Laplacian variance      小さい = ぼけ
    mean_lum: float         # 平均輝度 [0,255]
    rms_contrast: float     # RMS コントラスト [0,1]  小さい = 低コントラスト
    tenengrad: float        # Sobel 勾配エネルギー
    clip_frac: float        # 黒つぶれ/白飛び画素の割合 [0,1]


def measure(gray: np.ndarray) -> QualityMetrics:
    g = gray.astype(np.float64)
    lap = cv2.Laplacian(gray, cv2.CV_64F)
    gx = cv2.Sobel(gray, cv2.CV_64F, 1, 0, ksize=3)
    gy = cv2.Sobel(gray, cv2.CV_64F, 0, 1, ksize=3)
    clipped = np.count_nonzero((gray <= 5) | (gray >= 250))
    return QualityMetrics(
        lap_var=float(lap.var()),
        mean_lum=float(g.mean()),
        rms_contrast=float(g.std() / 255.0),
        tenengrad=float((gx ** 2 + gy ** 2).mean()),
        clip_frac=float(clipped / gray.size),
    )


def degrade(gray: np.ndarray, spec) -> np.ndarray:
    if spec is None:
        return gray
    kind, param = spec
    if kind == "gauss":
        k = int(param)
        return cv2.GaussianBlur(gray, (k, k), 0)
    if kind == "motion":
        k = int(param)
        kernel = np.zeros((k, k), np.float32)
        kernel[k // 2, :] = 1.0 / k          # 水平方向の等速ブレ
        return cv2.filter2D(gray, -1, kernel)
    if kind == "gain":
        return np.clip(gray.astype(np.float32) * float(param), 0, 255).astype(np.uint8)
    if kind == "contrast":
        m = gray.mean()
        return np.clip((gray.astype(np.float32) - m) * float(param) + m, 0, 255).astype(np.uint8)
    raise ValueError(f"unknown degradation: {kind}")


def q_image(m: QualityMetrics, ref: dict) -> float:
    """
    q_image = (sharp * contr * expo)^(1/3)

    sharp / contr の正規化基準は **Negative(平滑面) の clean 分布の中央値**.
    テクスチャの豊かな Positive は両項が 1.0 に飽和するので, 指標が
    「ひびの有無」ではなく「撮像が劣化しているか」を測るようになる.

    幾何平均を採るのは「どれか一つでも壊れたら不合格」を表現するため.
    """
    sharp = min(1.0, m.lap_var / ref["L_ref"])
    contr = min(1.0, m.rms_contrast / ref["C_ref"])
    expo = max(0.0, 1.0 - m.clip_frac / ref["T_clip"])
    eps = 1e-9
    return float((max(sharp, eps) * max(expo, eps) * max(contr, eps)) ** (1.0 / 3.0))


def load_gray(path: Path):
    return cv2.imdecode(np.fromfile(str(path), dtype=np.uint8), cv2.IMREAD_GRAYSCALE)


def pct(a, p):
    return float(np.percentile(a, p)) if len(a) else float("nan")


def sample_split(pos, neg, n, seed, exclude):
    """exclude に無い画像から各クラス n 枚を引く."""
    rng = random.Random(seed)
    p = [x for x in pos if x not in exclude]
    g = [x for x in neg if x not in exclude]
    return ([(x, 1) for x in rng.sample(p, min(n, len(p)))] +
            [(x, 0) for x in rng.sample(g, min(n, len(g)))])


def evaluate(sample, ref):
    """各画像 × 各劣化条件で q_image を測る. -> rows, per_cond[cond][label] = [q,...]"""
    rows = []
    per = {name: {0: [], 1: []} for name, _ in DEGRADATIONS}
    for path, label in sample:
        g = load_gray(path)
        if g is None:
            continue
        for name, spec in DEGRADATIONS:
            m = measure(degrade(g, spec))
            q = q_image(m, ref)
            per[name][label].append(q)
            rows.append([path.name, label, name,
                         f"{m.lap_var:.4f}", f"{m.mean_lum:.4f}",
                         f"{m.rms_contrast:.6f}", f"{m.tenengrad:.4f}",
                         f"{m.clip_frac:.6f}", f"{q:.6f}"])
    return rows, per


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--dataset", type=Path, default=DEFAULT_DATASET)
    ap.add_argument("--per-class", type=int, default=300)
    ap.add_argument("--calib-seed", type=int, default=42,
                    help="正規化基準と q_min を決める校正 split の seed")
    ap.add_argument("--eval-seed", type=int, default=7,
                    help="通過率・検出率を報告する holdout split の seed")
    ap.add_argument("--ref-pct", type=float, default=10.0,
                    help="正規化基準に使う Negative clean 分布のパーセンタイル. "
                         "低いほど平滑面が飽和し, クラス交絡が減る")
    ap.add_argument("--sweep-ref", action="store_true",
                    help="--ref-pct を掃引してクラス交絡と検出率のトレードオフを表示する")
    ap.add_argument("--out", type=Path, default=Path(__file__).resolve().parent.parent / "results")
    args = ap.parse_args()

    pos_dir, neg_dir = args.dataset / "Positive", args.dataset / "Negative"
    for d in (pos_dir, neg_dir):
        if not d.is_dir():
            print(f"ERROR: not found: {d}", file=sys.stderr)
            return 1

    pos, neg = sorted(pos_dir.glob("*.jpg")), sorted(neg_dir.glob("*.jpg"))
    print(f"dataset: Positive={len(pos)}  Negative={len(neg)}")

    # ---------- 校正 split ----------
    calib = sample_split(pos, neg, args.per_class, args.calib_seed, exclude=set())
    calib_paths = {p for p, _ in calib}
    print(f"calibration split: n={len(calib)} (seed={args.calib_seed})")

    neg_lap, neg_con, shapes = [], [], set()
    for path, label in calib:
        g = load_gray(path)
        if g is None:
            continue
        shapes.add(g.shape)
        if label == 0:                      # ← Negative(平滑面) の clean のみを基準にする
            m = measure(g)
            neg_lap.append(m.lap_var)
            neg_con.append(m.rms_contrast)
    if not neg_lap:
        print("ERROR: no negative image decoded", file=sys.stderr)
        return 1

    print(f"image shapes: {sorted(shapes)}")

    def make_ref(p):
        return {"L_ref": pct(neg_lap, p), "C_ref": pct(neg_con, p), "T_clip": 0.10,
                "basis": f"Negative(smooth-surface) clean p{p:g}"}

    def pick_qmin(r):
        """校正 split で Youden J 最大の q_min を選ぶ."""
        _, pc = evaluate(calib, r)
        cl = np.array(pc["clean"][0] + pc["clean"][1])
        dg = np.concatenate([np.array(pc[n][0] + pc[n][1]) for n in DEGRADED_CONDITIONS])
        b = None
        # 探索上限は 1.0 まで取る。0.96 で打ち切ると採用値が探索境界に張り付き,
        # 「Youden J 最大」という選択基準を満たさなくなる (実際に 0.95 で起きた).
        for thr in np.arange(0.20, 1.001, 0.005):
            tnr, det = float((cl >= thr).mean()), float((dg < thr).mean())
            j = tnr + det - 1.0
            if b is None or j > b[3]:
                b = (round(float(thr), 3), tnr, det, j)
        gap = abs(float((np.array(pc["clean"][1]) >= b[0]).mean())
                  - float((np.array(pc["clean"][0]) >= b[0]).mean()))
        return b, gap

    if args.sweep_ref:
        print("\n--- 正規化基準パーセンタイルの掃引 (校正 split) ---")
        print(f"{'ref_pct':>8s} {'L_ref':>9s} {'q_min':>7s} {'clean通過':>9s} "
              f"{'劣化検出':>9s} {'クラス差':>9s}")
        for p in (1, 2, 5, 10, 20, 30, 50):
            r = make_ref(p)
            b, gap = pick_qmin(r)
            print(f"{p:8g} {r['L_ref']:9.3f} {b[0]:7.2f} {b[1]*100:8.1f}% "
                  f"{b[2]*100:8.1f}% {gap*100:8.1f}pt")
        print("\n(クラス差が小さく, 劣化検出が高いものを --ref-pct に採る)")
        return 0

    ref = make_ref(args.ref_pct)
    print(f"\n--- normalization reference (Negative clean p{args.ref_pct:g} から導出) ---")
    for k in ("L_ref", "C_ref", "T_clip"):
        print(f"  {k:8s} = {ref[k]:.4f}")

    best, calib_gap = pick_qmin(ref)
    q_min = best[0]
    print(f"\n--- q_min の決定 (校正 split, clean vs 全劣化9条件) ---")
    print(f"  Youden J 最大: q_min = {q_min:.2f}  "
          f"(clean 通過 {best[1]*100:.1f}%, 劣化検出 {best[2]*100:.1f}%, J={best[3]:.3f})")

    # ---------- holdout split で報告する ----------
    hold = sample_split(pos, neg, args.per_class, args.eval_seed, exclude=calib_paths)
    print(f"\nholdout split: n={len(hold)} (seed={args.eval_seed}, 校正 split と重複なし)")
    rows, per_h = evaluate(hold, ref)

    args.out.mkdir(parents=True, exist_ok=True)
    csv_path = args.out / "quality_metrics.csv"
    with open(csv_path, "w", newline="", encoding="utf-8") as f:
        w = csv.writer(f)
        w.writerow(["image", "label", "condition", "lap_var", "mean_lum",
                    "rms_contrast", "tenengrad", "clip_frac", "q_image"])
        w.writerows(rows)

    print(f"\n--- holdout: q_image と q<{q_min:.2f} の割合 (クラス別) ---")
    print(f"{'condition':20s} {'med(Pos)':>9s} {'med(Neg)':>9s} "
          f"{'q<thr Pos':>10s} {'q<thr Neg':>10s} {'q<thr all':>10s}")
    summary = {}
    for name, _ in DEGRADATIONS:
        p1 = np.array(per_h[name][1])
        p0 = np.array(per_h[name][0])
        allq = np.concatenate([p1, p0])
        s = {
            "median_positive": pct(p1, 50), "median_negative": pct(p0, 50),
            "frac_below_qmin_positive": float((p1 < q_min).mean()),
            "frac_below_qmin_negative": float((p0 < q_min).mean()),
            "frac_below_qmin_all": float((allq < q_min).mean()),
        }
        summary[name] = s
        print(f"{name:20s} {s['median_positive']:9.4f} {s['median_negative']:9.4f} "
              f"{s['frac_below_qmin_positive']*100:9.1f}% "
              f"{s['frac_below_qmin_negative']*100:9.1f}% "
              f"{s['frac_below_qmin_all']*100:9.1f}%")

    clean_pass_pos = 1 - summary["clean"]["frac_below_qmin_positive"]
    clean_pass_neg = 1 - summary["clean"]["frac_below_qmin_negative"]
    clean_pass_all = 1 - summary["clean"]["frac_below_qmin_all"]
    clean_gap = abs(clean_pass_pos - clean_pass_neg)

    print(f"\n--- 主要数値 (holdout, q_min = {q_min:.3f}) ---")
    print(f"  clean 通過率   全体 {clean_pass_all*100:.1f}%  "
          f"(Positive {clean_pass_pos*100:.1f}% / Negative {clean_pass_neg*100:.1f}%)")
    print(f"  clean のクラス間差 {clean_gap*100:.1f} pt")
    for n in ("gauss_blur_k9", "gauss_blur_k15", "motion_blur_25"):
        print(f"  {n:16s} 検出率 {summary[n]['frac_below_qmin_all']*100:.1f}%")
    for n in ("gauss_blur_k5", "motion_blur_15"):
        print(f"  {n:16s} 検出率 {summary[n]['frac_below_qmin_all']*100:.1f}%  (中程度劣化)")

    # --- クラス交絡は clean だけで判定してはならない ---
    # clean 通過率の差が小さくても, 劣化条件での検出率の差が大きければ
    # 指標は依然としてクラスに依存している. 全条件で最大差を出す.
    print(f"\n--- クラス交絡の点検 (全条件で検出率の Pos/Neg 差) ---")
    worst = ("", 0.0)
    for name, _ in DEGRADATIONS:
        s = summary[name]
        g = abs(s["frac_below_qmin_positive"] - s["frac_below_qmin_negative"])
        flag = "  <<<" if g >= 0.20 else ""
        print(f"  {name:20s} Pos {s['frac_below_qmin_positive']*100:5.1f}%  "
              f"Neg {s['frac_below_qmin_negative']*100:5.1f}%  差 {g*100:5.1f} pt{flag}")
        if g > worst[1]:
            worst = (name, g)
    print(f"\n  最大クラス間差: {worst[0]} で {worst[1]*100:.1f} pt")
    if worst[1] >= 0.20:
        print("  [WARN] 劣化条件でのクラス交絡が大きい。"
              "「交絡を除去した」と書いてはならない。clean 通過率の差だけを根拠にしないこと。")
    else:
        print("  [OK] 全条件でクラス間差が 20 pt 未満。")

    out_json = {
        "version": "v3",
        "per_class": args.per_class,
        "calib_seed": args.calib_seed,
        "eval_seed": args.eval_seed,
        "image_shapes": sorted(str(s) for s in shapes),
        "normalization_reference": ref,
        "q_min": q_min,
        "q_min_selection": {"split": "calibration", "criterion": "Youden J (clean vs all 9 degradations)",
                            "clean_pass": best[1], "degraded_detect": best[2], "youden_j": best[3]},
        "holdout_by_condition": summary,
        "headline_holdout": {
            "clean_pass_all": clean_pass_all,
            "clean_pass_positive": clean_pass_pos,
            "clean_pass_negative": clean_pass_neg,
            # 注意: これは clean 通過率だけの差である。劣化条件の差は別項目を見ること。
            "clean_class_gap": clean_gap,
        },
        "class_gap_by_condition": {
            name: abs(summary[name]["frac_below_qmin_positive"]
                      - summary[name]["frac_below_qmin_negative"])
            for name, _ in DEGRADATIONS
        },
        "worst_class_gap": {"condition": worst[0], "gap": worst[1]},
    }
    (args.out / "quality_calibration.json").write_text(
        json.dumps(out_json, indent=2, ensure_ascii=False), encoding="utf-8")

    print(f"\nwrote: {csv_path}")
    print(f"wrote: {args.out / 'quality_calibration.json'}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
