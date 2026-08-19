#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""
T2-3: Eq.(1) の 3 因子アブレーションを **本編 1,000 パッチ x 9 条件** で再実行する.

計画 §1-5(b) は 596 パッチの別標本 (quality_metrics.csv) で
  劣化集約クラス差 31.3 pt / sharpness 除去 34.7 / contrast 除去 29.8 / clip 除去 43.2
を報告している. 計画 §7-3 は「本編 1,000 パッチで再実行するまで原稿に載せるな」と明示.
本スクリプトがそれを実行する.

定義 (596 標本の 31.3/34.7/29.8/43.2 pt を厳密に再現する定義を逆算して固定した):
  * 母集団 = clean を除く 8 劣化条件をプールしたもの (1,000 x 8 = 8,000 観測)
  * 棄却    = q < q_min (既定 0.98)
  * クラス差 = (negative の棄却率) - (positive の棄却率) [pt]
  * アブレーション版でも **閾値は 0.98 に固定** する (等 coverage ではない)
  -> 596 標本で 31.29 / 34.67 / 29.79 / 43.21 pt を再現 (計画表と一致).

閾値固定は「同じゲートを部分指標で置き換えたら何が起きるか」を測るが, 版ごとに
棄却総量 (coverage) が変わるので, 差の一部は「厳しさの違い」に由来する.
そこで **等 coverage 版** も併せて計算する: 各アブレーション版の閾値を,
全 3 項版と同じ全体棄却率になるように選び直してからクラス差を測る.
両方を JSON に出す.

成分は components_1000.csv (T2-1 が抽出, joint_table.csv を max|err| 5.0e-7 で再現する
経路A = RGB に劣化 -> RGB2GRAY) をそのまま使う. 画像処理は一切しない.

出力: results/ablation_3factor.json
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

import numpy as np
import pandas as pd

try:                                    # Windows の cp932 コンソールでも日本語を落とさない
    sys.stdout.reconfigure(encoding="utf-8")
except Exception:                       # pragma: no cover
    pass

RESULTS = Path(__file__).resolve().parent.parent / "results"

EPS = 1e-9
DEGRADED = ["gauss_blur_k5", "gauss_blur_k9", "gauss_blur_k15",
            "motion_blur_15", "motion_blur_25",
            "underexpose_0.35", "overexpose_2.2", "lowcontrast_0.30"]

# keep = (sharpness, contrast, clip)
VARIANTS = {
    "all3":       (1, 1, 1),
    "drop_sharp": (0, 1, 1),
    "drop_contr": (1, 0, 1),
    "drop_clip":  (1, 1, 0),
}


# ---------------------------------------------------------------- 因子と q
def factors(df: pd.DataFrame, ref: dict, cols=("lap_var", "rms_contrast", "clip_frac")):
    """quality_calibration.q_image と同じ床止め (1e-9) を掛けた 3 因子を返す."""
    lv, rc, cf = cols
    sharp = np.minimum(1.0, df[lv].to_numpy(float) / ref["L_ref"])
    contr = np.minimum(1.0, df[rc].to_numpy(float) / ref["C_ref"])
    expo = np.maximum(0.0, 1.0 - df[cf].to_numpy(float) / ref["T_clip"])
    return (np.maximum(sharp, EPS), np.maximum(contr, EPS), np.maximum(expo, EPS))


def q_variant(df: pd.DataFrame, ref: dict, keep, cols=("lap_var", "rms_contrast", "clip_frac")):
    f = factors(df, ref, cols)
    idx = [i for i in range(3) if keep[i]]
    p = np.ones(len(df), dtype=float)
    for i in idx:
        p = p * f[i]
    return p ** (1.0 / len(idx))


# ------------------------------------------------------------ 棄却率まわり
def gap_fixed(q: np.ndarray, lab: np.ndarray, thr: float) -> dict:
    rej = q < thr
    kn, np_ = int(rej[lab == 0].sum()), int(rej[lab == 1].sum())
    nn, npp = int((lab == 0).sum()), int((lab == 1).sum())
    rn, rp = kn / nn * 100.0, np_ / npp * 100.0
    return {"threshold": float(thr),
            "n_rej_neg": kn, "n_neg": nn, "n_rej_pos": np_, "n_pos": npp,
            "rej_neg_pct": rn, "rej_pos_pct": rp,
            # 有理数で厳密に (float の演算順で末尾桁が揺れるのを避ける)
            "gap_pt": (kn * npp - np_ * nn) / (nn * npp) * 100.0,
            "coverage_pct": float(rej.mean()) * 100.0}


def thr_for_coverage(q: np.ndarray, target_rate: float) -> float:
    """mean(q < thr) が target_rate に最も近くなる閾値を返す (同値は上に丸める)."""
    n = len(q)
    k = int(round(target_rate * n))
    s = np.sort(q)
    if k <= 0:
        return float(np.nextafter(s[0], -np.inf))
    if k >= n:
        return float(np.nextafter(s[-1], np.inf))
    return float(s[k])          # 厳密不等号なので下位 k 個 (同値がなければ) が棄却される


def gap_equal_coverage(q: np.ndarray, lab: np.ndarray, target_rate: float) -> dict:
    thr = thr_for_coverage(q, target_rate)
    d = gap_fixed(q, lab, thr)
    d["target_coverage_pct"] = target_rate * 100.0
    # q は 1.0 で飽和するので, q=1.0 の質量が大きい版は目標 coverage に届かないことがある.
    d["max_attainable_coverage_pct"] = float((q < q.max()).mean()) * 100.0
    d["coverage_attained"] = bool(abs(d["coverage_pct"] - target_rate * 100.0) < 0.5)
    return d


def auc_neg_worse(q: np.ndarray, lab: np.ndarray) -> float:
    """P(negative の q < positive の q) — 閾値に依存しないクラス偏りの尺度. 0.5 = 偏りなし."""
    order = np.argsort(q, kind="mergesort")
    ranks = np.empty(len(q), dtype=float)
    # 同値は平均ランク (Mann-Whitney)
    sq = q[order]
    i = 0
    r = np.empty(len(q), dtype=float)
    while i < len(sq):
        j = i
        while j + 1 < len(sq) and sq[j + 1] == sq[i]:
            j += 1
        r[i:j + 1] = (i + j) / 2.0 + 1.0
        i = j + 1
    ranks[order] = r
    n0, n1 = int((lab == 0).sum()), int((lab == 1).sum())
    if n0 == 0 or n1 == 0:
        return float("nan")
    u1 = ranks[lab == 1].sum() - n1 * (n1 + 1) / 2.0   # positive が高い側にいる度合い
    return float(u1 / (n0 * n1))


def block(df: pd.DataFrame, ref: dict, q_min: float, cols) -> dict:
    """1 つの母集団 (プール or 単一条件) について 4 版 x {固定閾値, 等 coverage}."""
    lab = df["label"].to_numpy(int)
    qs = {name: q_variant(df, ref, keep, cols) for name, keep in VARIANTS.items()}
    base_cov = float((qs["all3"] < q_min).mean())

    out = {"n": int(len(df)), "n_neg": int((lab == 0).sum()), "n_pos": int((lab == 1).sum()),
           "base_coverage_pct": base_cov * 100.0,
           "fixed_threshold": {}, "equal_coverage": {}, "matched_coverage": {}, "auc": {}}
    for name in VARIANTS:
        out["fixed_threshold"][name] = gap_fixed(qs[name], lab, q_min)
        out["equal_coverage"][name] = gap_equal_coverage(qs[name], lab, base_cov)
        out["auc"][name] = auc_neg_worse(qs[name], lab)

    # --- 到達可能な共通 coverage で対比較する ---
    # 素朴な等 coverage は, アブレーション版の q が 1.0 に飽和して基準 coverage に
    # 届かないと退化する. そこで版ごとに c* = min(基準 coverage, 両版の到達可能上限)
    # を取り, **全3項版もその c* に合わせ直して** 比較する.
    for name in VARIANTS:
        if name == "all3":
            continue
        cap = min(float((qs["all3"] < qs["all3"].max()).mean()),
                  float((qs[name] < qs[name].max()).mean()))
        c = min(base_cov, cap)
        a = gap_equal_coverage(qs["all3"], lab, c)
        v = gap_equal_coverage(qs[name], lab, c)
        out["matched_coverage"][name] = {
            "target_coverage_pct": c * 100.0,
            "all3": a, "ablated": v,
            "delta_gap_pt": v["gap_pt"] - a["gap_pt"],
        }
    return out


# ------------------------------------------------------------------ 余裕
def headroom(df: pd.DataFrame, ref: dict, cols) -> dict:
    """クラス別の 中央 V/V_ref, C/C_ref (min 飽和を掛ける前の生比)."""
    lv, rc, _ = cols
    o = {}
    for lb, key in ((1, "cracked"), (0, "intact")):
        s = df[df["label"] == lb]
        o[key] = {
            "n": int(len(s)),
            "median_V_over_Vref": float(np.median(s[lv].to_numpy(float) / ref["L_ref"])),
            "median_C_over_Cref": float(np.median(s[rc].to_numpy(float) / ref["C_ref"])),
        }
    return o


# ------------------------------------------------------------------- main
def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--results", type=Path, default=RESULTS)
    ap.add_argument("--q-min", type=float, default=0.98)
    args = ap.parse_args()

    ref = json.loads((args.results / "quality_calibration.json")
                     .read_text(encoding="utf-8"))["normalization_reference"]
    print(f"ref: L_ref={ref['L_ref']!r} C_ref={ref['C_ref']!r} T_clip={ref['T_clip']!r}")

    COLS = ("lap_var", "rms_contrast", "clip_frac")     # 経路A = joint_table と同じ

    # ---------- 本編 1,000 パッチ ----------
    main_df = pd.read_csv(args.results / "components_1000.csv")
    recon = q_variant(main_df, ref, (1, 1, 1), COLS)
    err_saved = float(np.abs(recon - main_df["q_image_recomputed"].to_numpy(float)).max())
    err_orig = float(np.abs(recon - main_df["q_image_original"].to_numpy(float)).max())
    print(f"[main] rows={len(main_df)} uids={main_df['uid'].nunique()}  "
          f"max|recon - q_recomputed|={err_saved:.3e}  max|recon - q_original|={err_orig:.3e}")
    assert err_saved < 1e-9, "3 因子からの再構成が components_1000.csv と一致しない"

    # ---------- 596 パッチ (計画の出典) ----------
    qm = pd.read_csv(args.results / "quality_metrics.csv")
    err596 = float(np.abs(q_variant(qm, ref, (1, 1, 1), COLS)
                          - qm["q_image"].to_numpy(float)).max())
    print(f"[596 ] rows={len(qm)}  max|recon - q_image|={err596:.3e} "
          "(CSV が 6 桁丸めのため 1e-5 台)")

    res = {
        "definition": {
            "population": "clean を除く 8 劣化条件のプール",
            "reject": "q < q_min",
            "class_gap": "(negative の棄却率) - (positive の棄却率), pt",
            "q_min": args.q_min,
            "components_source": "components_1000.csv 経路A (RGB劣化 -> RGB2GRAY)",
            "floor_eps": EPS,
        },
        "reconstruction_error": {
            "main_1000_vs_q_image_recomputed": err_saved,
            "main_1000_vs_q_image_original": err_orig,
            "sample_596_vs_q_image": err596,
        },
    }

    # ---------- (b) 劣化集約 ----------
    for tag, df in (("main_1000", main_df), ("sample_596", qm)):
        d = df[df["condition"].isin(DEGRADED)]
        res.setdefault("pooled_degraded", {})[tag] = block(d, ref, args.q_min, COLS)

    print("\n=== (b) 劣化 8 条件プール, q_min = %.2f ===" % args.q_min)
    for tag in ("sample_596", "main_1000"):
        b = res["pooled_degraded"][tag]
        print(f"\n-- {tag} (n={b['n']}, base coverage {b['base_coverage_pct']:.2f}%) --")
        print(f"{'variant':12s} | {'fixed thr 0.98':>28s} | {'equal coverage':>30s}")
        print(f"{'':12s} | {'neg%':>7s}{'pos%':>7s}{'gap pt':>8s}{'cov%':>6s} | "
              f"{'thr':>8s}{'neg%':>7s}{'pos%':>7s}{'gap pt':>8s}{'cov%':>6s}")
        for v in VARIANTS:
            f_, e_ = b["fixed_threshold"][v], b["equal_coverage"][v]
            flag = "" if e_["coverage_attained"] else "  <- 目標 coverage 到達不能"
            print(f"{v:12s} | {f_['rej_neg_pct']:7.2f}{f_['rej_pos_pct']:7.2f}"
                  f"{f_['gap_pt']:8.2f}{f_['coverage_pct']:6.1f} | "
                  f"{e_['threshold']:8.4f}{e_['rej_neg_pct']:7.2f}{e_['rej_pos_pct']:7.2f}"
                  f"{e_['gap_pt']:8.2f}{e_['coverage_pct']:6.1f}{flag}")
        print("   -- 到達可能な共通 coverage での対比較 (all3 も同じ coverage に合わせ直す) --")
        for v, m in b["matched_coverage"].items():
            print(f"   {v:12s} c*={m['target_coverage_pct']:5.1f}%  "
                  f"all3 gap={m['all3']['gap_pt']:6.2f} (cov {m['all3']['coverage_pct']:5.1f}%)  "
                  f"ablated gap={m['ablated']['gap_pt']:6.2f} "
                  f"(cov {m['ablated']['coverage_pct']:5.1f}%)  "
                  f"delta={m['delta_gap_pt']:+6.2f} pt")

    # ---------- 条件別 ----------
    for tag, df in (("main_1000", main_df), ("sample_596", qm)):
        per = {}
        for cond in DEGRADED + ["clean"]:
            s = df[df["condition"] == cond]
            if len(s):
                per[cond] = block(s, ref, args.q_min, COLS)
        res.setdefault("per_condition", {})[tag] = per

    for tag in ("sample_596", "main_1000"):
        print(f"\n=== per-condition class gap [pt] :: {tag} ===")
        print(f"{'condition':18s} {'all3':>8s} {'-sharp':>8s} {'-contr':>8s} {'-clip':>8s}"
              f"   | {'all3':>7s} {'-sharp':>7s} {'-contr':>7s} {'-clip':>7s}  (right = equal-cov)")
        for cond in DEGRADED + ["clean"]:
            b = res["per_condition"][tag][cond]
            f_ = b["fixed_threshold"]
            e_ = b["equal_coverage"]
            print(f"{cond:18s} " +
                  "".join(f"{f_[v]['gap_pt']:8.1f}" for v in VARIANTS) + "   | " +
                  "".join(f"{e_[v]['gap_pt']:8.1f}" for v in VARIANTS))

        print(f"\n=== per-condition AUC P(neg ranked worse) :: {tag}  (0.5 = no class bias) ===")
        print(f"{'condition':18s} {'all3':>8s} {'-sharp':>8s} {'-contr':>8s} {'-clip':>8s}")
        for cond in DEGRADED + ["clean"]:
            a = res["per_condition"][tag][cond]["auc"]
            print(f"{cond:18s} " + "".join(f"{a[v]:8.4f}" for v in VARIANTS))
        pb = res["pooled_degraded"][tag]["auc"]
        print(f"{'POOLED degraded':18s} " + "".join(f"{pb[v]:8.4f}" for v in VARIANTS))

    # ---------- q_min 感度 (固定閾値, 劣化プール) ----------
    print("\n=== q_min sensitivity :: pooled degraded, fixed threshold, class gap [pt] ===")
    print(f"{'sample':11s} {'q_min':>6s} {'all3':>8s} {'-sharp':>8s} {'-contr':>8s} {'-clip':>8s}")
    for tag, df in (("sample_596", qm), ("main_1000", main_df)):
        d = df[df["condition"].isin(DEGRADED)]
        lab = d["label"].to_numpy(int)
        qs = {n: q_variant(d, ref, k, COLS) for n, k in VARIANTS.items()}
        rows = {}
        for thr in (0.90, 0.95, 0.97, 0.98, 0.99, 1.00):
            rows[f"{thr:.2f}"] = {n: gap_fixed(qs[n], lab, thr)["gap_pt"] for n in VARIANTS}
            print(f"{tag:11s} {thr:6.2f} " +
                  "".join(f"{rows[f'{thr:.2f}'][n]:8.2f}" for n in VARIANTS))
        res.setdefault("qmin_sensitivity_pooled_degraded", {})[tag] = rows

    # ---------- §4-2 との突合 (joint_table.csv の保存 q_image を直接使う) ----------
    jt = pd.read_csv(args.results / "joint_table.csv")
    jd = jt[jt["condition"].isin(DEGRADED)]
    jl = jd["label"].to_numpy(int)
    jq = jd["q_image"].to_numpy(float)
    xchk = {f"{t:.2f}": gap_fixed(jq, jl, t)["gap_pt"] for t in (0.90, 0.95, 0.97, 0.98, 0.99, 1.00)}
    res["crosscheck_joint_table_saved_q"] = xchk
    print("\n=== cross-check: joint_table.csv の保存 q_image (6桁丸め) で同じ量 ===")
    print("  " + "  ".join(f"q_min={k}:{v:.2f}pt" for k, v in xchk.items()))
    print("  (計画 §4-2 の「クラス差」列 36.05/29.62/26.98/25.32/23.75/17.80 pt と対応)")

    # ---------- (a) 正規化基準からの余裕 ----------
    scopes = {
        "clean_only": lambda d: d[d["condition"] == "clean"],
        "degraded_pooled": lambda d: d[d["condition"].isin(DEGRADED)],
        "all9_pooled": lambda d: d,
    }
    for tag, df in (("main_1000", main_df), ("sample_596", qm)):
        res.setdefault("headroom", {})[tag] = {
            k: headroom(fn(df), ref, COLS) for k, fn in scopes.items()
        }

    print("\n=== (a) 正規化基準からの余裕 (中央値) ===")
    print(f"{'sample':11s} {'scope':17s} {'cracked V/Vref':>15s} {'cracked C/Cref':>15s} "
          f"{'intact V/Vref':>14s} {'intact C/Cref':>14s}")
    for tag in ("sample_596", "main_1000"):
        for k in scopes:
            h = res["headroom"][tag][k]
            print(f"{tag:11s} {k:17s} {h['cracked']['median_V_over_Vref']:15.2f} "
                  f"{h['cracked']['median_C_over_Cref']:15.2f} "
                  f"{h['intact']['median_V_over_Vref']:14.2f} "
                  f"{h['intact']['median_C_over_Cref']:14.2f}")

    out = args.results / "ablation_3factor.json"
    out.write_text(json.dumps(res, indent=2, ensure_ascii=False), encoding="utf-8")
    print(f"\nwrote: {out}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
