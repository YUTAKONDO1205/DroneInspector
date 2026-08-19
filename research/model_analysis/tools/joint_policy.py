#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""
査読指摘への追加解析 (2026-08-07).

なぜ必要か:
  現行の manuscript は「gate と confidence monitor の失敗集合がほぼ排反で,
  和集合なら 124/125 を捕捉する」と書いている. しかしその 124 は
  **評価データ上で事後に決めた 2 閾値の OR** であり,
    (a) clean 予算が gate 単独の 6.20% から 11.70% へ倍増している
    (b) 閾値が test データを見て選ばれている
  の二重の意味で結果として使えない. 本スクリプトはそこを埋める:

  1. joint_calibration_test : 1,000 patch を **uid 単位で排反な**
     calibration / test に割り, calibration 上で clean 予算 alpha を満たす
     (q_min, tau) を共同選定し, **触っていない test** で評価する.
     分割ノイズを見るため N_SPLIT 回繰り返して分布で報告する.
  2. risk_coverage        : accepted set 上の selective risk と coverage.
  3. random_rejection     : 同一棄却率のランダム棄却ベースライン.
  4. cluster_bootstrap    : patch を cluster にした bootstrap CI.

注意: ここでの calibration/test 分割は **patch 単位** である. 元画像 (458枚) の
      識別子がデータセットに無いため source 単位の排反化はできない.
      したがって本解析はリークを完全には除去していない (本文で開示する).
"""

from __future__ import annotations

import argparse
import json
from pathlib import Path

import numpy as np
import pandas as pd

RESULTS = Path(__file__).resolve().parent.parent / "results"
QMIN_PAPER = 0.98
TAU_PAPER = 0.998244


def load() -> pd.DataFrame:
    df = pd.read_csv(RESULTS / "joint_table.csv")
    df["conf"] = np.maximum(df.damage_score, 1.0 - df.damage_score)
    df["miss"] = (df.label == 1) & (df.damage_score < 0.5)
    return df


# --------------------------------------------------------------------------
# 1. calibration で共同選定 -> 触っていない test で評価
# --------------------------------------------------------------------------
def _or_counts(A: np.ndarray, B: np.ndarray) -> np.ndarray:
    """|A_i OR B_j| を全 (i, j) について一括計算する.

    A: (nq, n) の bool, B: (nt, n) の bool.
    |A|+|B|-|A AND B| で, 積の項は行列積で出る (Python ループを避けるため).
    """
    a = A.sum(1)[:, None]
    b = B.sum(1)[None, :]
    both = A.astype(np.float32) @ B.astype(np.float32).T
    return a + b - both


def _select(cal: pd.DataFrame, alpha: float, mode: str):
    """calibration 上で clean flag 率 <= alpha を満たす閾値を選ぶ.

    mode: 'gate' | 'monitor' | 'joint'
    目的関数は「劣化 Positive の miss をどれだけ捕捉するか」.
    同点は degraded 再観測率の低い方を採る (運用コストが安い).

    閾値の候補は clean 観測の実測値そのものを使う: flag 条件が x < thr なので,
    ある clean 値 v を閾値に採ると「v 未満を落とす」= その予算水準で最大の閾値になり,
    これが予算-捕捉のフロンティアを漏れなく張る.
    """
    cclean = cal[cal.condition == "clean"]
    cdeg = cal[cal.condition != "clean"]
    cmiss = cdeg[cdeg.miss]
    budget = alpha * len(cclean)
    if len(cmiss) == 0:
        return (QMIN_PAPER, TAU_PAPER)

    cq, ct = cclean.q_image.values, cclean.conf.values
    qgrid = np.concatenate([[0.0], np.unique(cq), [np.inf]])
    tgrid = np.concatenate([[0.0], np.unique(ct), [np.inf]])
    if mode == "gate":
        tgrid = np.array([0.0])
    elif mode == "monitor":
        qgrid = np.array([0.0])

    Cq = cq[None, :] < qgrid[:, None]
    Ct = ct[None, :] < tgrid[:, None]
    cost_clean = _or_counts(Cq, Ct)

    mq, mt = cmiss.q_image.values, cmiss.conf.values
    caught = _or_counts(mq[None, :] < qgrid[:, None], mt[None, :] < tgrid[:, None])

    dq, dt = cdeg.q_image.values, cdeg.conf.values
    cost_deg = _or_counts(dq[None, :] < qgrid[:, None], dt[None, :] < tgrid[:, None])

    feasible = cost_clean <= budget + 1e-9
    if not feasible.any():
        return (0.0, 0.0)
    score = np.where(feasible, caught, -1.0)
    best = score.max()
    # 同点のうち degraded 再観測が最小のものを採る
    tie = feasible & (score == best)
    dcost = np.where(tie, cost_deg, np.inf)
    i, j = np.unravel_index(np.argmin(dcost), dcost.shape)
    q, t = float(qgrid[i]), float(tgrid[j])
    return (q if np.isfinite(q) else 2.0, t if np.isfinite(t) else 2.0)


def _evaluate(te: pd.DataFrame, q: float, t: float) -> dict:
    clean = te[te.condition == "clean"]
    deg = te[te.condition != "clean"]
    dpos = deg[deg.label == 1]
    miss = dpos[dpos.miss]
    flag_pos = (dpos.q_image < q) | (dpos.conf < t)
    acc = dpos[~flag_pos]
    acc_miss = acc[acc.miss]
    return {
        "q_min": q, "tau": t,
        "n_miss": len(miss),
        "caught": int(((miss.q_image < q) | (miss.conf < t)).sum()),
        "residual": len(acc_miss),
        "residual_incidence_pct": len(acc_miss) / len(dpos) * 100,
        "selective_risk_pct": (len(acc_miss) / len(acc) * 100) if len(acc) else float("nan"),
        "coverage_pct": len(acc) / len(dpos) * 100,
        "clean_cost_pct": float(((clean.q_image < q) | (clean.conf < t)).mean() * 100),
        "deg_cost_pct": float(((deg.q_image < q) | (deg.conf < t)).mean() * 100),
    }


def joint_calibration_test(df: pd.DataFrame, alpha: float, n_split: int, seed: int) -> dict:
    rng = np.random.default_rng(seed)
    lab = df.groupby("uid").label.first()
    pos_u = lab[lab == 1].index.to_numpy()
    neg_u = lab[lab == 0].index.to_numpy()
    out = {m: [] for m in ("gate", "monitor", "joint")}
    for _ in range(n_split):
        cal_u = np.concatenate([
            rng.choice(pos_u, len(pos_u) // 2, replace=False),
            rng.choice(neg_u, len(neg_u) // 2, replace=False)])
        is_cal = df.uid.isin(set(cal_u))
        cal, te = df[is_cal], df[~is_cal]
        for m in out:
            q, t = _select(cal, alpha, m)
            out[m].append(_evaluate(te, q, t))
    summary = {}
    for m, rows in out.items():
        r = pd.DataFrame(rows)
        summary[m] = {
            "q_min_median": float(r.q_min.median()),
            "tau_median": float(r.tau.median()),
            "test_misses_median": float(r.n_miss.median()),
            "caught_median": float(r.caught.median()),
            "capture_pct_median": float((r.caught / r.n_miss * 100).median()),
            "capture_pct_iqr": [float((r.caught / r.n_miss * 100).quantile(.25)),
                                float((r.caught / r.n_miss * 100).quantile(.75))],
            "residual_incidence_pct_median": float(r.residual_incidence_pct.median()),
            "selective_risk_pct_median": float(r.selective_risk_pct.median()),
            "coverage_pct_median": float(r.coverage_pct.median()),
            "clean_cost_pct_median": float(r.clean_cost_pct.median()),
            "deg_cost_pct_median": float(r.deg_cost_pct.median()),
            "joint_beats_gate_frac": None,
        }
    g = pd.DataFrame(out["gate"]); j = pd.DataFrame(out["joint"]); mo = pd.DataFrame(out["monitor"])
    summary["joint"]["joint_beats_gate_frac"] = float((j.caught > g.caught).mean())
    summary["joint"]["joint_beats_monitor_frac"] = float((j.caught > mo.caught).mean())
    summary["joint"]["joint_ties_or_beats_both_frac"] = float(
        ((j.caught >= g.caught) & (j.caught >= mo.caught)).mean())
    summary["_alpha"] = alpha
    summary["_n_split"] = n_split
    return summary


# --------------------------------------------------------------------------
# 2. risk-coverage (accepted set 上の selective risk)
# --------------------------------------------------------------------------
def risk_coverage(df: pd.DataFrame) -> pd.DataFrame:
    deg = df[df.condition != "clean"]
    dpos = deg[deg.label == 1]
    rows = []
    for name, col, grid in (
            ("gate", "q_image", np.unique(np.round(dpos.q_image.values, 6))),
            ("monitor", "conf", np.unique(np.round(dpos.conf.values, 9)))):
        for thr in grid:
            acc = dpos[dpos[col] >= thr]
            if len(acc) == 0:
                continue
            rows.append({"monitor": name, "threshold": float(thr),
                         "coverage_pct": len(acc) / len(dpos) * 100,
                         "selective_risk_pct": acc.miss.sum() / len(acc) * 100,
                         "escaped_incidence_pct": acc.miss.sum() / len(dpos) * 100})
    return pd.DataFrame(rows)


# --------------------------------------------------------------------------
# 3. ランダム棄却ベースライン
# --------------------------------------------------------------------------
def random_rejection(df: pd.DataFrame, rate: float, n_rep: int, seed: int) -> dict:
    """同じ棄却率でランダムに棄却したとき, miss を何件捕捉するか.

    棄却は observation 単位ではなく **patch x condition の observation 単位** で
    行う (gate と同じ粒度). 期待値は解析的に rate * n_miss.
    """
    rng = np.random.default_rng(seed)
    deg = df[df.condition != "clean"]
    dpos = deg[deg.label == 1]
    n_miss = int(dpos.miss.sum())
    caught = rng.binomial(n_miss, rate, size=n_rep)
    return {"rate": rate, "n_miss": n_miss,
            "expected": rate * n_miss,
            "mean": float(caught.mean()),
            "ci95": [float(np.percentile(caught, 2.5)), float(np.percentile(caught, 97.5))],
            "p_ge_observed": None}


# --------------------------------------------------------------------------
# 4. patch-cluster bootstrap
# --------------------------------------------------------------------------
def cluster_bootstrap(df: pd.DataFrame, q: float, n_boot: int, seed: int) -> dict:
    rng = np.random.default_rng(seed)
    uids = df.uid.unique()
    groups = {u: d for u, d in df.groupby("uid")}
    cap, resid, dflag, srisk, gap = [], [], [], [], []
    for _ in range(n_boot):
        pick = rng.choice(uids, size=len(uids), replace=True)
        sub = pd.concat([groups[u] for u in pick])
        sdeg = sub[sub.condition != "clean"]
        spos = sdeg[sdeg.label == 1]
        sneg = sdeg[sdeg.label == 0]
        m = spos[spos.miss]
        if len(m):
            cap.append((m.q_image < q).mean() * 100)
        acc = spos[spos.q_image >= q]
        resid.append(m[m.q_image >= q].shape[0] / len(spos) * 100)
        if len(acc):
            srisk.append(acc.miss.sum() / len(acc) * 100)
        dflag.append((sdeg.q_image < q).mean() * 100)
        gap.append(((sneg.q_image < q).mean() - (spos.q_image < q).mean()) * 100)

    def ci(a):
        return [float(np.percentile(a, 2.5)), float(np.percentile(a, 97.5))]
    return {"q_min": q, "n_boot": n_boot,
            "miss_capture_pct_ci": ci(cap),
            "residual_incidence_pct_ci": ci(resid),
            "selective_risk_pct_ci": ci(srisk),
            "degraded_flag_pct_ci": ci(dflag),
            "class_gap_pt_ci": ci(gap)}


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--alpha", type=float, default=0.062,
                    help="clean 入力の再観測予算 (gate 単独の実測値 6.20%% に合わせる)")
    ap.add_argument("--n-split", type=int, default=200)
    ap.add_argument("--n-boot", type=int, default=5000)
    ap.add_argument("--seed", type=int, default=20260807)
    args = ap.parse_args()

    df = load()
    deg = df[df.condition != "clean"]
    out = {}

    print("=== 0. 既報値の再確認 ===")
    dpos = deg[deg.label == 1]
    base = _evaluate(df, QMIN_PAPER, 0.0)
    print(f"  gate @0.98: caught {base['caught']}/{base['n_miss']}  residual {base['residual']} "
          f"({base['residual_incidence_pct']:.3f}%)  selective risk {base['selective_risk_pct']:.3f}%  "
          f"coverage {base['coverage_pct']:.2f}%  clean {base['clean_cost_pct']:.2f}%  "
          f"deg {base['deg_cost_pct']:.2f}%")
    out["gate_paper_point"] = base
    mon = _evaluate(df, 0.0, TAU_PAPER)
    print(f"  monitor @tau: caught {mon['caught']}/{mon['n_miss']}  residual {mon['residual']} "
          f"({mon['residual_incidence_pct']:.3f}%)  selective risk {mon['selective_risk_pct']:.3f}%  "
          f"clean {mon['clean_cost_pct']:.2f}%  deg {mon['deg_cost_pct']:.2f}%")
    out["monitor_paper_point"] = mon
    orr = _evaluate(df, QMIN_PAPER, TAU_PAPER)
    print(f"  post-hoc OR: caught {orr['caught']}/{orr['n_miss']}  residual {orr['residual']}  "
          f"clean {orr['clean_cost_pct']:.2f}%  deg {orr['deg_cost_pct']:.2f}%  <- 予算が倍増している")
    out["posthoc_or"] = orr

    print(f"\n=== 1. calibration 選定 -> 排反 test 評価 (alpha={args.alpha:.3%}, "
          f"{args.n_split} splits) ===")
    js = joint_calibration_test(df, args.alpha, args.n_split, args.seed)
    out["calibration_test"] = js
    for m in ("gate", "monitor", "joint"):
        s = js[m]
        print(f"  {m:8s} q_min={s['q_min_median']:.4f} tau={s['tau_median']:.6f} | "
              f"capture {s['capture_pct_median']:.2f}% "
              f"(IQR {s['capture_pct_iqr'][0]:.2f}-{s['capture_pct_iqr'][1]:.2f}) | "
              f"residual {s['residual_incidence_pct_median']:.3f}% | "
              f"sel.risk {s['selective_risk_pct_median']:.3f}% | "
              f"clean {s['clean_cost_pct_median']:.2f}% | deg {s['deg_cost_pct_median']:.2f}%")
    print(f"  joint > gate    in {js['joint']['joint_beats_gate_frac']*100:.1f}% of splits")
    print(f"  joint > monitor in {js['joint']['joint_beats_monitor_frac']*100:.1f}% of splits")
    print(f"  joint >= both   in {js['joint']['joint_ties_or_beats_both_frac']*100:.1f}% of splits")

    print("\n=== 2. risk-coverage ===")
    rc = risk_coverage(df)
    rc.to_csv(RESULTS / "risk_coverage.csv", index=False)
    for name in ("gate", "monitor"):
        sub = rc[rc.monitor == name]
        for cov in (95, 90, 75, 50, 30):
            row = sub.iloc[(sub.coverage_pct - cov).abs().argmin()]
            print(f"  {name:8s} coverage {row.coverage_pct:6.2f}% -> "
                  f"selective risk {row.selective_risk_pct:.3f}%  (thr={row.threshold:.6f})")
    print(f"  wrote {RESULTS / 'risk_coverage.csv'}")

    print("\n=== 3. random rejection at matched rate ===")
    rate = float((deg.q_image < QMIN_PAPER).mean())
    rr = random_rejection(df, rate, 20000, args.seed)
    obs = base["caught"]
    rng = np.random.default_rng(args.seed)
    draws = rng.binomial(rr["n_miss"], rate, size=200000)
    rr["p_ge_observed"] = float((draws >= obs).mean())
    out["random_rejection"] = rr
    print(f"  rate {rate*100:.2f}% -> random catches {rr['mean']:.1f} "
          f"(95% {rr['ci95'][0]:.0f}-{rr['ci95'][1]:.0f}) of {rr['n_miss']}; "
          f"gate catches {obs}; P(random >= {obs}) = {rr['p_ge_observed']:.4g}")

    print("\n=== 4. patch-cluster bootstrap ===")
    cb = cluster_bootstrap(df, QMIN_PAPER, args.n_boot, args.seed)
    out["cluster_bootstrap"] = cb
    for k, v in cb.items():
        if k.endswith("_ci"):
            print(f"  {k:28s} 95% CI {v[0]:.3f} - {v[1]:.3f}")

    print("\n=== 5. unique patch counts (repeated measures) ===")
    miss = dpos[dpos.miss]
    res = miss[miss.q_image >= QMIN_PAPER]
    rm = {"n_obs": len(dpos), "n_unique_patches": int(dpos.uid.nunique()),
          "n_miss_obs": len(miss), "n_miss_patches": int(miss.uid.nunique()),
          "n_residual_obs": len(res), "n_residual_patches": int(res.uid.nunique()),
          "max_conditions_one_patch_misses": int(miss.uid.value_counts().max())}
    out["repeated_measures"] = rm
    print("  " + json.dumps(rm))

    print("\n=== 6. paired clean->degraded transition ===")
    cl = df[df.condition == "clean"].set_index("uid").miss.to_dict()
    miss2 = miss.copy()
    miss2["clean_miss"] = miss2.uid.map(cl)
    new = miss2[~miss2.clean_miss]
    pr = {"degraded_condition_misses": len(miss2),
          "new_transitions_from_correct_clean": len(new),
          "already_missed_when_clean": int(miss2.clean_miss.sum()),
          "already_missed_unique_patches": int(miss2[miss2.clean_miss].uid.nunique()),
          "gate_caught_of_new_transitions": int((new.q_image < QMIN_PAPER).sum()),
          "gate_capture_pct_of_new": float((new.q_image < QMIN_PAPER).mean() * 100)}
    out["paired"] = pr
    print("  " + json.dumps(pr))

    dest = RESULTS / "joint_policy.json"
    dest.write_text(json.dumps(out, indent=2, ensure_ascii=False), encoding="utf-8")
    print(f"\nwrote: {dest}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
