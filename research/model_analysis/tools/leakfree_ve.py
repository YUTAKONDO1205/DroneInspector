#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""
T2-2: 正規化定数のリークを除去した §V-E.

問題:
  現行の V_ref / C_ref は quality_calibration.py の校正 split
  (seed=42, Negative 300 枚) の **clean negative** に fit されており,
  そのうち 5 枚 (1.67%) が本編 1,000 パッチの評価対象に含まれている.
  つまり §V-E の calibration/test 分割は閾値選択のリークは構成上消しているが,
  正規化定数のリークは残している.

やること:
  budget_sweep.py / joint_policy.joint_calibration_test と **同一の**
  patch-disjoint 50/50 分割 (seed=20260807, n_split=200) を回し, 各分割で

    (a) 校正半分の clean negative だけから V_ref / C_ref を再推定
        (元実装と同じ 5 パーセンタイル: quality_calibration.json の
         basis = "Negative(smooth-surface) clean p5" で確認済み)
    (b) その定数で 9,000 観測の q を再計算 (成分は components_1000.csv にあるので
        画像処理は不要. q は成分の純関数)
    (c) 校正半分で clean 予算 alpha を満たす (q_min, tau) を選ぶ
    (d) 触っていない test 半分で捕捉率とクラス差を評価

  比較のため, **同一の分割の上で** 3 つの variant を並走させる:

    current   : 公開版の q_image (joint_table.csv). 外部 300 枚に fit した
                リークあり定数.  -> v3_stats.json の budget_sweep["0.062"] を再現する
    refit_all : 本編 1,000 パッチの clean negative 500 枚**全部**から p5 で再推定した
                定数. 推定量と標本族を leakfree と揃えた **リークあり**の対照.
                current との差は「定数の推定標本が変わったこと」,
                leakfree との差は「リークそのもの」に帰属する.
    leakfree  : (a) の分割ごと再推定. リーク除去版.

  分割が同一なので 3 variant はペア比較できる (miss 件数の分母も分割ごとに同一).

注意:
  - joint_policy.py は改変しない. _select / _evaluate はそこから import する.
  - 分割の乱数手順は budget_sweep.budget_sweep と同一 (rng.choice の呼び順まで).

出力: results/leakfree_ve.json
"""

from __future__ import annotations

import argparse
import json
import sys
import time
from pathlib import Path

import numpy as np
import pandas as pd

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))

from joint_policy import RESULTS, load, _select, _evaluate  # noqa: E402

SEED = 20260807
N_SPLIT = 200
ALPHA = 0.062
REF_PCT = 5.0          # quality_calibration.json: basis "Negative clean p5"
T_CLIP = 0.10
MODES = ("gate", "monitor", "joint")
VARIANTS = ("current", "refit_all", "leakfree")

# 公開版の定数 (quality_calibration.json / normalization_reference)
L_REF_PUB = 10.142954279589901
C_REF_PUB = 0.019227809594786666


# --------------------------------------------------------------------------
# q_image を成分から再計算する (quality_calibration.q_image の vector 版)
# --------------------------------------------------------------------------
def qvec(lap: np.ndarray, rms: np.ndarray, clip: np.ndarray,
         L: float, C: float, T: float = T_CLIP) -> np.ndarray:
    eps = 1e-9
    sharp = np.minimum(1.0, lap / L)
    contr = np.minimum(1.0, rms / C)
    expo = np.maximum(0.0, 1.0 - clip / T)
    return (np.maximum(sharp, eps) * np.maximum(expo, eps)
            * np.maximum(contr, eps)) ** (1.0 / 3.0)


def class_gap_pt(te: pd.DataFrame, q: float, t: float) -> float:
    """test 半分の劣化観測での (negative 棄却率 - positive 棄却率), 単位 pt.

    v3_stats.structural.q_min_sensitivity[*].class_gap_pt と同じ定義だが,
    (i) 全データではなく test 半分, (ii) 固定 0.98 ではなくその分割で選ばれた閾値,
    (iii) flag 条件はモードの規則 (gate なら q のみ) で評価する.
    """
    deg = te[te.condition != "clean"]
    dpos, dneg = deg[deg.label == 1], deg[deg.label == 0]
    fp = ((dpos.q_image < q) | (dpos.conf < t)).mean()
    fn = ((dneg.q_image < q) | (dneg.conf < t)).mean()
    return float((fn - fp) * 100)


def qstats(a: np.ndarray) -> dict:
    a = np.asarray(a, dtype=float)
    return {"median": float(np.median(a)),
            "iqr": [float(np.percentile(a, 25)), float(np.percentile(a, 75))],
            "mean": float(a.mean()),
            "min": float(a.min()), "max": float(a.max())}


def paired(d: np.ndarray) -> dict:
    d = np.asarray(d, dtype=float)
    return {"median": float(np.median(d)),
            "ci95": [float(np.percentile(d, 2.5)), float(np.percentile(d, 97.5))],
            "mean": float(d.mean()),
            "frac_positive": float((d > 0).mean()),
            "frac_zero": float((d == 0).mean())}


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--alpha", type=float, default=ALPHA)
    ap.add_argument("--n-split", type=int, default=N_SPLIT)
    ap.add_argument("--seed", type=int, default=SEED)
    ap.add_argument("--ref-pct", type=float, default=REF_PCT)
    args = ap.parse_args()

    # ---------------- データ ----------------
    df = load()                      # joint_table.csv + conf + miss
    comp = pd.read_csv(RESULTS / "components_1000.csv")
    key = ["uid", "condition"]
    merged = df.merge(comp[key + ["lap_var", "rms_contrast", "clip_frac"]],
                      on=key, how="left", validate="one_to_one")
    assert len(merged) == len(df), "merge が行数を変えた"
    assert merged[["lap_var", "rms_contrast", "clip_frac"]].notna().all().all(), \
        "components_1000.csv に欠測がある"
    df = merged.reset_index(drop=True)

    lap = df.lap_var.values
    rms = df.rms_contrast.values
    clip = df.clip_frac.values

    # 成分から公開定数で再計算した q が公開 q_image を再現するか (実装の検算)
    q_chk = qvec(lap, rms, clip, L_REF_PUB, C_REF_PUB)
    err = np.abs(q_chk - df.q_image.values)
    print(f"[check] 成分 -> q 再計算 vs joint_table.q_image : max|err| = {err.max():.3e}")
    if err.max() > 1e-4:
        print("[FAIL] 成分から公開 q を再現できない。中止する。", file=sys.stderr)
        return 2

    is_clean_neg = (df.condition == "clean").values & (df.label == 0).values
    print(f"clean negative rows = {int(is_clean_neg.sum())}  (全 {len(df)} 行)")

    # refit_all: 1,000 パッチの clean negative 500 枚全部から再推定 (リークあり対照)
    L_all = float(np.percentile(lap[is_clean_neg], args.ref_pct))
    C_all = float(np.percentile(rms[is_clean_neg], args.ref_pct))
    print(f"published  L_ref={L_REF_PUB:.6f}  C_ref={C_REF_PUB:.8f}")
    print(f"refit_all  L_ref={L_all:.6f}  C_ref={C_all:.8f}   "
          f"(published の x{L_all/L_REF_PUB:.4f} / x{C_all/C_REF_PUB:.4f})")

    q_current = df.q_image.values.copy()
    q_refit_all = qvec(lap, rms, clip, L_all, C_all)
    base = df[["uid", "label", "condition", "conf", "miss"]].copy()

    # ---------------- 分割ループ ----------------
    lab = df.groupby("uid").label.first()
    pos_u = lab[lab == 1].index.to_numpy()
    neg_u = lab[lab == 0].index.to_numpy()
    rng = np.random.default_rng(args.seed)

    rows = {v: {m: [] for m in MODES} for v in VARIANTS}
    refs = []
    t0 = time.time()
    for s in range(args.n_split):
        cal_u = np.concatenate([
            rng.choice(pos_u, len(pos_u) // 2, replace=False),
            rng.choice(neg_u, len(neg_u) // 2, replace=False)])
        is_cal = df.uid.isin(set(cal_u)).values

        # (a) 校正半分の clean negative だけから再推定
        m_ref = is_cal & is_clean_neg
        L_s = float(np.percentile(lap[m_ref], args.ref_pct))
        C_s = float(np.percentile(rms[m_ref], args.ref_pct))
        refs.append({"split": s, "n_ref_images": int(m_ref.sum()),
                     "L_ref": L_s, "C_ref": C_s})
        q_leakfree = qvec(lap, rms, clip, L_s, C_s)

        for v, qarr in (("current", q_current),
                        ("refit_all", q_refit_all),
                        ("leakfree", q_leakfree)):
            d = base.copy()
            d["q_image"] = qarr
            cal, te = d[is_cal], d[~is_cal]
            for m in MODES:
                q, t = _select(cal, args.alpha, m)
                r = _evaluate(te, q, t)
                r["class_gap_pt"] = class_gap_pt(te, q, t)
                r["split"] = s
                rows[v][m].append(r)

        if (s + 1) % 20 == 0 or s + 1 == args.n_split:
            el = time.time() - t0
            print(f"  [{s+1}/{args.n_split}] {el:6.1f}s "
                  f"({el/(s+1):.2f} s/split)", flush=True)

    # ---------------- 集計 ----------------
    frames = {v: {m: pd.DataFrame(rows[v][m]) for m in MODES} for v in VARIANTS}
    summary = {}
    for v in VARIANTS:
        rec = {}
        for m in MODES:
            r = frames[v][m]
            cap = (r.caught / r.n_miss * 100).values
            rec[m] = {
                "capture_pct_median": float(np.median(cap)),
                "capture_pct_iqr": [float(np.percentile(cap, 25)),
                                    float(np.percentile(cap, 75))],
                "capture_pct_mean": float(cap.mean()),
                "residual_incidence_pct_median": float(r.residual_incidence_pct.median()),
                "selective_risk_pct_median": float(r.selective_risk_pct.median()),
                "clean_cost_pct_median": float(r.clean_cost_pct.median()),
                "deg_cost_pct_median": float(r.deg_cost_pct.median()),
                "q_min_median": float(r.q_min.median()),
                "tau_median": float(r.tau.median()),
                "class_gap_pt_median": float(r.class_gap_pt.median()),
                "class_gap_pt_iqr": [float(r.class_gap_pt.quantile(.25)),
                                     float(r.class_gap_pt.quantile(.75))],
                "test_misses_median": float(r.n_miss.median()),
            }
        g, mo, j = frames[v]["gate"], frames[v]["monitor"], frames[v]["joint"]
        rec["winner_single"] = ("gate" if rec["gate"]["capture_pct_median"]
                                > rec["monitor"]["capture_pct_median"] else "monitor")
        rec["joint_minus_best_single_pt"] = (
            rec["joint"]["capture_pct_median"]
            - max(rec["gate"]["capture_pct_median"], rec["monitor"]["capture_pct_median"]))
        rec["paired_joint_minus_gate_pt"] = paired(((j.caught - g.caught) / j.n_miss * 100).values)
        rec["paired_joint_minus_monitor_pt"] = paired(((j.caught - mo.caught) / j.n_miss * 100).values)
        rec["joint_ties_or_beats_both_frac"] = float(
            ((j.caught >= g.caught) & (j.caught >= mo.caught)).mean())
        rec["joint_beats_gate_frac"] = float((j.caught > g.caught).mean())
        rec["joint_beats_monitor_frac"] = float((j.caught > mo.caught).mean())
        summary[v] = rec

    # variant 間のペア差 (同一分割)
    contrasts = {}
    for a, b in (("leakfree", "current"), ("leakfree", "refit_all"),
                 ("refit_all", "current")):
        c = {}
        for m in MODES:
            ra, rb = frames[a][m], frames[b][m]
            assert (ra.n_miss.values == rb.n_miss.values).all(), "分割がずれている"
            d = ((ra.caught - rb.caught) / ra.n_miss * 100).values
            c[m] = {"capture_pt": paired(d),
                    "class_gap_pt": paired((ra.class_gap_pt - rb.class_gap_pt).values),
                    "clean_cost_pt": paired((ra.clean_cost_pct - rb.clean_cost_pct).values)}
        contrasts[f"{a}_minus_{b}"] = c

    ref_df = pd.DataFrame(refs)
    ref_summary = {
        "n_ref_images_per_split": int(ref_df.n_ref_images.iloc[0]),
        "L_ref": qstats(ref_df.L_ref.values),
        "C_ref": qstats(ref_df.C_ref.values),
        "L_ref_published": L_REF_PUB,
        "C_ref_published": C_REF_PUB,
        "L_ref_refit_all": L_all,
        "C_ref_refit_all": C_all,
        "L_ref_cv_pct": float(ref_df.L_ref.std(ddof=1) / ref_df.L_ref.mean() * 100),
        "C_ref_cv_pct": float(ref_df.C_ref.std(ddof=1) / ref_df.C_ref.mean() * 100),
    }

    # 参考: 全データ固定閾値でのクラス差 (v3_stats.structural.q_min_sensitivity の再現と
    # refit_all 定数での等 clean コスト対応点)
    deg = df[df.condition != "clean"]
    dpos, dneg = deg[deg.label == 1], deg[deg.label == 0]
    clean = df[df.condition == "clean"]
    miss = dpos[dpos.miss]
    fixed = []
    for qm in (0.90, 0.95, 0.97, 0.98, 0.99, 1.00):
        cc = float((clean.q_image < qm).mean() * 100)
        row = {"q_min_published": qm,
               "published": {
                   "caught": int((miss.q_image < qm).sum()),
                   "clean_cost_pct": cc,
                   "class_gap_pt": float(((dneg.q_image < qm).mean()
                                          - (dpos.q_image < qm).mean()) * 100)}}
        # refit_all 定数で同じ clean コスト以下になる最大閾値
        cq = q_refit_all[(df.condition == "clean").values]
        grid = np.concatenate([[0.0], np.unique(cq)])
        cost = (cq[None, :] < grid[:, None]).mean(1) * 100
        ok = np.where(cost <= cc + 1e-9)[0]
        thr = float(grid[ok[-1]]) if len(ok) else 0.0
        qa = q_refit_all
        dm = df.index.isin(miss.index)
        dp = df.index.isin(dpos.index)
        dn = df.index.isin(dneg.index)
        row["refit_all_matched_cost"] = {
            "threshold": thr,
            "caught": int((qa[dm] < thr).sum()),
            "clean_cost_pct": float((cq < thr).mean() * 100),
            "class_gap_pt": float(((qa[dn] < thr).mean() - (qa[dp] < thr).mean()) * 100)}
        fixed.append(row)

    out = {
        "_seed": args.seed, "_n_split": args.n_split, "_alpha": args.alpha,
        "_ref_pct": args.ref_pct, "_t_clip": T_CLIP,
        "_note": ("current = 公開 q_image (外部300枚 fit, リークあり); "
                  "refit_all = 本編 clean negative 500 枚全部から p5 再推定 (リークあり対照); "
                  "leakfree = 分割ごとに校正半分の clean negative だけから p5 再推定"),
        "reference_constants": ref_summary,
        "summary": summary,
        "paired_contrasts": contrasts,
        "fixed_threshold_class_gap": fixed,
        "_components_recompute_max_abs_err": float(err.max()),
    }
    dest = RESULTS / "leakfree_ve.json"
    dest.write_text(json.dumps(out, indent=2, ensure_ascii=False), encoding="utf-8")

    # ---------------- 表示 ----------------
    print(f"\n=== 分割ごとの正規化定数 (n={args.n_split}, 校正半分 250 枚の clean negative) ===")
    print(f"  L_ref  median {ref_summary['L_ref']['median']:.4f}  "
          f"IQR {ref_summary['L_ref']['iqr'][0]:.4f}-{ref_summary['L_ref']['iqr'][1]:.4f}  "
          f"range {ref_summary['L_ref']['min']:.4f}-{ref_summary['L_ref']['max']:.4f}  "
          f"CV {ref_summary['L_ref_cv_pct']:.2f}%   (published {L_REF_PUB:.4f})")
    print(f"  C_ref  median {ref_summary['C_ref']['median']:.6f}  "
          f"IQR {ref_summary['C_ref']['iqr'][0]:.6f}-{ref_summary['C_ref']['iqr'][1]:.6f}  "
          f"range {ref_summary['C_ref']['min']:.6f}-{ref_summary['C_ref']['max']:.6f}  "
          f"CV {ref_summary['C_ref_cv_pct']:.2f}%   (published {C_REF_PUB:.6f})")

    print(f"\n=== 捕捉率 (test 半分, alpha={args.alpha:.1%}, {args.n_split} splits) ===")
    print(f"  {'variant':10s} {'mode':8s} {'median':>8s} {'IQR':>18s} {'q_min':>9s} "
          f"{'tau':>9s} {'clean%':>7s} {'gap pt':>8s}")
    for v in VARIANTS:
        for m in MODES:
            s = summary[v][m]
            print(f"  {v:10s} {m:8s} {s['capture_pct_median']:7.2f}% "
                  f"{s['capture_pct_iqr'][0]:8.2f}-{s['capture_pct_iqr'][1]:.2f} "
                  f"{s['q_min_median']:9.6f} {s['tau_median']:9.6f} "
                  f"{s['clean_cost_pct_median']:6.2f}% {s['class_gap_pt_median']:7.2f}")
        print(f"  {'':10s} joint-best_single {summary[v]['joint_minus_best_single_pt']:+.2f} pt  "
              f"winner(single)={summary[v]['winner_single']}  "
              f"joint>=both {summary[v]['joint_ties_or_beats_both_frac']*100:.1f}%")

    print(f"\n=== 同一分割上のペア差 (pt, 95%CI) ===")
    for k, c in contrasts.items():
        print(f"  {k}")
        for m in MODES:
            p = c[m]["capture_pt"]
            gp = c[m]["class_gap_pt"]
            print(f"    {m:8s} capture {p['median']:+6.2f} "
                  f"[{p['ci95'][0]:+6.2f},{p['ci95'][1]:+6.2f}]  "
                  f"(>0 in {p['frac_positive']*100:4.1f}%, =0 in {p['frac_zero']*100:4.1f}%)   "
                  f"gap {gp['median']:+6.2f} [{gp['ci95'][0]:+6.2f},{gp['ci95'][1]:+6.2f}]")

    print(f"\n=== 参考: 全データ固定閾値のクラス差 ===")
    print(f"  {'q_min':>6s} {'caught':>7s} {'clean%':>7s} {'gap pt':>7s} | "
          f"{'thr(refit)':>10s} {'caught':>7s} {'clean%':>7s} {'gap pt':>7s}")
    for r in fixed:
        p, a = r["published"], r["refit_all_matched_cost"]
        print(f"  {r['q_min_published']:6.2f} {p['caught']:7d} {p['clean_cost_pct']:6.2f}% "
              f"{p['class_gap_pt']:7.2f} | {a['threshold']:10.6f} {a['caught']:7d} "
              f"{a['clean_cost_pct']:6.2f}% {a['class_gap_pt']:7.2f}")

    print(f"\nwrote: {dest}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
