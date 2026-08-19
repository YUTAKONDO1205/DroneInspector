#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""改訂 v3 の新数値を **本家 seed (20260807)** で再生成する.

なぜ別ファイルか:
  joint_policy.py は manuscript v2 の 45 項目を生んだスクリプトであり,
  既存 CHECKS の再現性を守るため本体は改変しない. ここは import して使う.

なぜ必要か (01_REVISION_PLAN_v3.md §7-1):
  計画 §1 の数値は seed=2026 で計算されている. 原稿に載せる数値は
  本家 seed で再生成したものでなければならない.

出力: results/v3_stats.json
"""
from __future__ import annotations

import json
import sys
from pathlib import Path

import numpy as np
import pandas as pd
from scipy import stats

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))

from joint_policy import (  # noqa: E402
    RESULTS, QMIN_PAPER, TAU_PAPER, load, _select, _evaluate,
)

SEED = 20260807
N_SPLIT = 200
ALPHAS = [0.005, 0.010, 0.020, 0.040, 0.062, 0.100, 0.200]


# --------------------------------------------------------------------------
# T1-1 予算掃引 (held-out).  joint_policy.joint_calibration_test と同じ分割を
# 使うが, 3 mode x 複数 alpha を 1 回の分割ループで回すことで
# 「同じ分割の上での gate/monitor/joint 比較」を保証する.
# --------------------------------------------------------------------------
def budget_sweep(df: pd.DataFrame, alphas, n_split: int, seed: int) -> dict:
    rng = np.random.default_rng(seed)
    lab = df.groupby("uid").label.first()
    pos_u = lab[lab == 1].index.to_numpy()
    neg_u = lab[lab == 0].index.to_numpy()

    rows = {a: {m: [] for m in ("gate", "monitor", "joint")} for a in alphas}
    for _ in range(n_split):
        cal_u = np.concatenate([
            rng.choice(pos_u, len(pos_u) // 2, replace=False),
            rng.choice(neg_u, len(neg_u) // 2, replace=False)])
        is_cal = df.uid.isin(set(cal_u))
        cal, te = df[is_cal], df[~is_cal]
        for a in alphas:
            for m in ("gate", "monitor", "joint"):
                q, t = _select(cal, a, m)
                rows[a][m].append(_evaluate(te, q, t))

    out = {}
    for a in alphas:
        rec = {}
        frames = {m: pd.DataFrame(rows[a][m]) for m in rows[a]}
        for m, r in frames.items():
            cap = r.caught / r.n_miss * 100
            rec[m] = {
                "capture_pct_median": float(cap.median()),
                "capture_pct_iqr": [float(cap.quantile(.25)), float(cap.quantile(.75))],
                "residual_incidence_pct_median": float(r.residual_incidence_pct.median()),
                "clean_cost_pct_median": float(r.clean_cost_pct.median()),
                "deg_cost_pct_median": float(r.deg_cost_pct.median()),
                "q_min_median": float(r.q_min.median()),
                "tau_median": float(r.tau.median()),
            }
        g, mo, j = frames["gate"], frames["monitor"], frames["joint"]
        best_single = max(rec["gate"]["capture_pct_median"],
                          rec["monitor"]["capture_pct_median"])
        rec["joint_minus_best_single_pt"] = rec["joint"]["capture_pct_median"] - best_single
        rec["winner"] = ("gate" if rec["gate"]["capture_pct_median"]
                         > rec["monitor"]["capture_pct_median"] else "monitor")
        # T1-7 ペア差分: 同一分割上での joint - gate
        d = (j.caught - g.caught) / j.n_miss * 100
        rec["paired_joint_minus_gate_pt"] = {
            "median": float(d.median()),
            "ci95": [float(d.quantile(.025)), float(d.quantile(.975))],
        }
        dm = (j.caught - mo.caught) / j.n_miss * 100
        rec["paired_joint_minus_monitor_pt"] = {
            "median": float(dm.median()),
            "ci95": [float(dm.quantile(.025)), float(dm.quantile(.975))],
        }
        rec["joint_ties_or_beats_both_frac"] = float(
            ((j.caught >= g.caught) & (j.caught >= mo.caught)).mean())
        out[f"{a:.3f}"] = rec
    return out


# --------------------------------------------------------------------------
# T1-2 後知恵フロンティア: clean 予算 alpha を全データ post-hoc で払ったとき,
# gate / monitor が 125 件の miss を何件捕捉するか.
# --------------------------------------------------------------------------
def posthoc_frontier(df: pd.DataFrame, alphas) -> dict:
    clean = df[df.condition == "clean"]
    deg = df[df.condition != "clean"]
    miss = deg[(deg.label == 1) & deg.miss]
    n_clean = len(clean)
    out = {}
    for a in alphas:
        budget = a * n_clean
        rec = {}
        for name, col in (("gate", "q_image"), ("monitor", "conf")):
            cv = clean[col].values
            mv = miss[col].values
            # 候補閾値は joint_policy._select と同じ流儀: clean 実測値そのもの.
            # thr=v は "v 未満を落とす" ので, v を採ると予算内で最大の閾値になり,
            # 予算-捕捉フロンティアを漏れなく張る. alpha=0 でも
            # thr=min(clean) は clean を 1 枚も落とさずに, それより低品質な
            # 劣化観測だけを捕捉する (これが §1-2 の 0% 行の意味).
            grid = np.concatenate([[0.0], np.unique(cv)])
            cost = (cv[None, :] < grid[:, None]).sum(1)
            caught = (mv[None, :] < grid[:, None]).sum(1)
            feasible = cost <= budget + 1e-9
            # 予算内で最大捕捉. 同点なら閾値の低い (= clean コストの安い) 方.
            score = np.where(feasible, caught, -1)
            i = int(score.argmax())
            rec[name] = {
                "threshold": float(grid[i]),
                "caught": int(caught[i]),
                "caught_pct": float(caught[i] / len(mv) * 100),
                "clean_cost_pct": float(cost[i] / n_clean * 100),
            }
        out[f"{a:.3f}"] = rec
    return out


# --------------------------------------------------------------------------
# T1-3 構造的天井 / T1-4 q_min 感度 / T1-5 / T1-6 / §6-5 の重複 7 件
# --------------------------------------------------------------------------
def structural_and_sensitivity(df: pd.DataFrame) -> dict:
    clean = df[df.condition == "clean"]
    deg = df[df.condition != "clean"]
    dpos, dneg = deg[deg.label == 1], deg[deg.label == 0]
    miss = dpos[dpos.miss]

    sat = int((miss.q_image >= 1.0).sum())
    out = {
        "n_miss": int(len(miss)),
        "gate_saturated_misses": sat,
        "gate_structural_ceiling": int(len(miss) - sat),
        "monitor_ceiling": int(len(miss)),
        "dpos_saturated": int((dpos.q_image >= 1.0).sum()),
        "dneg_saturated": int((dneg.q_image >= 1.0).sum()),
    }

    # q_min 感度
    sens = []
    for q in (0.90, 0.95, 0.97, 0.98, 0.99, 1.00):
        gap = ((dneg.q_image < q).mean() - (dpos.q_image < q).mean()) * 100
        sens.append({
            "q_min": q,
            "caught": int((miss.q_image < q).sum()),
            "clean_cost_pct": float((clean.q_image < q).mean() * 100),
            "class_gap_pt": float(gap),
        })
    out["q_min_sensitivity"] = sens

    # §6-5: clean で gate と monitor の両方が反応した観測数
    cg = clean.q_image < QMIN_PAPER
    cm = clean.conf < TAU_PAPER
    out["clean_gate_flag"] = int(cg.sum())
    out["clean_monitor_flag"] = int(cm.sum())
    out["clean_both_flag"] = int((cg & cm).sum())
    out["clean_union_flag"] = int((cg | cm).sum())

    # T1-6 厳密二項
    rate = float((deg.q_image < QMIN_PAPER).mean())
    obs = int((miss.q_image < QMIN_PAPER).sum())
    out["random_rate"] = rate
    out["random_expected"] = rate * len(miss)
    out["exact_binom_p"] = float(stats.binom.sf(obs - 1, len(miss), rate))

    # V-C 機序: 正規化基準からの余裕 (quality_metrics.csv, 596 パッチ標本)
    qm_path = RESULTS / "quality_metrics.csv"
    if qm_path.exists():
        qm = pd.read_csv(qm_path)
        qc = json.loads((RESULTS / "quality_calibration.json").read_text(encoding="utf-8"))
        out["_quality_calibration_keys"] = list(qc.keys())
        out["quality_metrics_rows"] = int(len(qm))
        out["quality_metrics_clean_rows"] = int((qm.condition == "clean").sum())
    return out


def main() -> int:
    df = load()
    print(f"joint_table.csv rows={len(df)}  seed={SEED}  n_split={N_SPLIT}")

    print("\n=== A. 本家 seed での再現確認 (alpha=6.2%) ===")
    sweep = budget_sweep(df, ALPHAS, N_SPLIT, SEED)
    s = sweep["0.062"]
    print(f"  gate    {s['gate']['capture_pct_median']:.2f}%")
    print(f"  monitor {s['monitor']['capture_pct_median']:.2f}%")
    print(f"  joint   {s['joint']['capture_pct_median']:.2f}%")
    print("  (manuscript v2 = 91.98 / 94.03 / 97.32)")

    print("\n=== B. 予算掃引 (held-out, 本家 seed) ===")
    print(f"  {'alpha':>7} {'gate':>8} {'monitor':>8} {'joint':>8} {'j-best':>8}  winner")
    for a in ALPHAS:
        r = sweep[f"{a:.3f}"]
        print(f"  {a*100:6.1f}% {r['gate']['capture_pct_median']:7.2f}% "
              f"{r['monitor']['capture_pct_median']:7.2f}% "
              f"{r['joint']['capture_pct_median']:7.2f}% "
              f"{r['joint_minus_best_single_pt']:+7.2f}  {r['winner']}")

    print("\n=== C. 後知恵フロンティア (post-hoc, 全データ) ===")
    front = posthoc_frontier(df, [0.0, 0.01, 0.02, 0.05, 0.062, 0.20])
    for k, v in front.items():
        print(f"  alpha={float(k)*100:5.1f}%  gate {v['gate']['caught']:3d} "
              f"({v['gate']['caught_pct']:5.1f}%)   monitor {v['monitor']['caught']:3d} "
              f"({v['monitor']['caught_pct']:5.1f}%)")

    print("\n=== D. 構造的天井 / 感度 / 厳密二項 ===")
    st = structural_and_sensitivity(df)
    print(f"  saturated misses (q=1.0): {st['gate_saturated_misses']}  -> gate ceiling "
          f"{st['gate_structural_ceiling']}/{st['n_miss']}")
    print(f"  clean: gate {st['clean_gate_flag']}, monitor {st['clean_monitor_flag']}, "
          f"BOTH {st['clean_both_flag']}, union {st['clean_union_flag']}")
    print(f"  exact binomial P = {st['exact_binom_p']:.6g}")
    for r in st["q_min_sensitivity"]:
        print(f"  q_min={r['q_min']:.2f}  caught {r['caught']:3d}  "
              f"clean {r['clean_cost_pct']:5.2f}%  gap {r['class_gap_pt']:5.2f} pt")

    out = {"_seed": SEED, "_n_split": N_SPLIT, "_alphas": ALPHAS,
           "budget_sweep": sweep, "posthoc_frontier": front,
           "structural": st}
    dest = RESULTS / "v3_stats.json"
    dest.write_text(json.dumps(out, indent=2, ensure_ascii=False), encoding="utf-8")
    print(f"\nwrote: {dest}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
