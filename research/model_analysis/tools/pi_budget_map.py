#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""T1-2: (pi, budget) 2 次元マップ — 「通貨の選択が結論を決めている」の再計算.

改訂計画 v3 §1-4 の表を本家データ (joint_table.csv) で再現し,
**ゲートが信頼度モニタに勝つ領域の境界**を特定する.

問題設定:
  実運用では観測の割合 pi が劣化入力である. 監視器が払うコストは
  clean 側の棄却だけではなく, 劣化側の棄却も含む. そこで

      total_reject_rate(pi) = (1 - pi) * (clean 観測の棄却率)
                            +      pi  * (劣化観測の棄却率)

  を「通貨」とし, これを予算 b 以下に抑えたうえで劣化 Positive の miss を
  最大何件捕捉できるかを, gate (q_image < q_min) と monitor (conf < tau) で比較する.

  この定義は §1-4 の表 35 セルすべてを完全に再現した (定義の逆算については
  `--verify-definition` を参照). 他に試した定義は definitions_tried に記録する.

閾値の選び方:
  §1-2 / §1-4 と同じ **post-hoc フロンティア** (全 9,000 観測を見て最良の閾値を採る).
  上界であって held-out 性能ではない. 併せて calibration/test 排反分割による
  held-out 版も計算し, 境界主張が out-of-sample でも生き残るかを確認する.

出力: ../results/pi_budget_map.json
"""

from __future__ import annotations

import argparse
import json
from pathlib import Path

import numpy as np
import pandas as pd

ROOT = Path(__file__).resolve().parent.parent
RESULTS = ROOT / "results"

PLAN_PIS = [0.005, 0.02, 0.05, 0.10, 0.50]
PLAN_BUDGETS = [0.005, 0.010, 0.020, 0.030, 0.050, 0.075, 0.100]

# 改訂計画 v3 §1-4 の表 (gate 捕捉, monitor 捕捉). 別 seed / 別実装の値なので
# 「一致するか」を確かめる対象であって, 引き写す対象ではない.
PLAN_TABLE = {
    (0.005, 0.005): (78, 65), (0.005, 0.010): (96, 83), (0.005, 0.020): (105, 107),
    (0.005, 0.030): (112, 107), (0.005, 0.050): (114, 115), (0.005, 0.075): (117, 118),
    (0.005, 0.100): (117, 120),
    (0.02, 0.005): (8, 65), (0.02, 0.010): (42, 83), (0.02, 0.020): (96, 105),
    (0.02, 0.030): (104, 107), (0.02, 0.050): (114, 112), (0.02, 0.075): (116, 118),
    (0.02, 0.100): (117, 120),
    (0.05, 0.005): (3, 64), (0.05, 0.010): (6, 80), (0.05, 0.020): (24, 102),
    (0.05, 0.030): (64, 107), (0.05, 0.050): (104, 110), (0.05, 0.075): (114, 117),
    (0.05, 0.100): (116, 119),
    (0.10, 0.005): (1, 55), (0.10, 0.010): (3, 80), (0.10, 0.020): (6, 98),
    (0.10, 0.030): (12, 105), (0.10, 0.050): (42, 109), (0.10, 0.075): (94, 117),
    (0.10, 0.100): (109, 118),
    (0.50, 0.005): (0, 33), (0.50, 0.010): (0, 49), (0.50, 0.020): (0, 76),
    (0.50, 0.030): (3, 92), (0.50, 0.050): (3, 98), (0.50, 0.075): (6, 104),
    (0.50, 0.100): (6, 107),
}

# 計画 §1-2 の後知恵フロンティア (clean 予算のみ). 実装の健全性チェックに使う.
PLAN_CLEAN_ONLY = {0.0: (76, 14), 0.010: (98, 85), 0.020: (109, 107),
                   0.050: (114, 117), 0.062: (117, 117), 0.200: (118, 124)}

MONITORS = {"gate": "q_image", "monitor": "conf"}
EPS = 1e-12


# --------------------------------------------------------------------------
# データ
# --------------------------------------------------------------------------
def load() -> pd.DataFrame:
    df = pd.read_csv(RESULTS / "joint_table.csv")
    df["conf"] = np.maximum(df.damage_score, 1.0 - df.damage_score)
    df["miss"] = (df.label == 1) & (df.damage_score < 0.5)
    return df


def frontier(df: pd.DataFrame, col: str) -> dict:
    """閾値候補の全格子について (clean 棄却率, 劣化棄却率, miss 捕捉数) を返す.

    棄却規則は joint_policy.py と同じ x < thr. 候補は観測値そのもの + {0, inf}.
    x < v を採ると「v 未満を落とす」= その棄却水準で最大の閾値になり,
    予算-捕捉フロンティアを漏れなく張る.
    """
    clean = df[df.condition == "clean"]
    deg = df[df.condition != "clean"]
    dpos = deg[deg.label == 1]
    miss = dpos[dpos.miss]
    grid = np.concatenate([[0.0], np.unique(df[col].values), [np.inf]])

    def rate(sub):
        return np.searchsorted(np.sort(sub[col].values), grid, side="left") / len(sub)

    return {
        "grid": grid,
        "clean": rate(clean),
        "deg": rate(deg),
        "degpos": rate(dpos),
        "all9": rate(df),
        "caught": np.searchsorted(np.sort(miss[col].values), grid, side="left"),
        "n_miss": len(miss),
    }


# --------------------------------------------------------------------------
# コスト定義
# --------------------------------------------------------------------------
def cost_vector(f: dict, defn: str, pi: float) -> np.ndarray:
    if defn == "A_mixture_all_degraded":
        return (1 - pi) * f["clean"] + pi * f["deg"]
    if defn == "B_mixture_degraded_positives":
        return (1 - pi) * f["clean"] + pi * f["degpos"]
    if defn == "C_pooled_9000_ignores_pi":
        return f["all9"]
    if defn == "D_clean_plus_pi_deg_no_discount":
        return f["clean"] + pi * f["deg"]
    raise ValueError(defn)


def best_under(f: dict, defn: str, pi: float, b: float) -> tuple[int, float, float, float]:
    """予算 b 以下で最大の捕捉数と, それを実現する閾値/実コストを返す."""
    cost = cost_vector(f, defn, pi)
    ok = cost <= b + EPS
    if not ok.any():
        return 0, float("nan"), float("nan"), float("nan")
    caught = np.where(ok, f["caught"], -1)
    top = caught.max()
    # 同点は実コストが最小のものを採る (運用が安い側)
    idx = np.flatnonzero((caught == top))
    i = idx[np.argmin(cost[idx])]
    thr = float(f["grid"][i])
    return int(top), thr, float(f["clean"][i]), float(f["deg"][i])


# --------------------------------------------------------------------------
# 1. 定義の逆算
# --------------------------------------------------------------------------
def verify_definition(F: dict) -> dict:
    out = {}
    for defn in ("A_mixture_all_degraded", "B_mixture_degraded_positives",
                 "C_pooled_9000_ignores_pi", "D_clean_plus_pi_deg_no_discount"):
        exact = 0
        l1 = 0
        for pi in PLAN_PIS:
            for b in PLAN_BUDGETS:
                g = best_under(F["gate"], defn, pi, b)[0]
                m = best_under(F["monitor"], defn, pi, b)[0]
                pg, pm = PLAN_TABLE[(pi, b)]
                exact += int((g, m) == (pg, pm))
                l1 += abs(g - pg) + abs(m - pm)
        out[defn] = {"cells_exactly_matching_plan": exact, "n_cells": 35,
                     "total_L1_deviation_from_plan": l1}
    return out


# --------------------------------------------------------------------------
# 2. post-hoc マップ
# --------------------------------------------------------------------------
def make_map(F: dict, defn: str, pis, budgets) -> list:
    rows = []
    for pi in pis:
        for b in budgets:
            gc, gt, gcl, gdg = best_under(F["gate"], defn, pi, b)
            mc, mt, mcl, mdg = best_under(F["monitor"], defn, pi, b)
            rows.append({
                "pi": float(pi), "budget": float(b),
                "gate_caught": gc, "monitor_caught": mc,
                "margin": gc - mc,
                "winner": "gate" if gc > mc else ("monitor" if mc > gc else "tie"),
                "gate_q_min": gt, "gate_clean_reject": gcl, "gate_deg_reject": gdg,
                "monitor_tau": mt, "monitor_clean_reject": mcl, "monitor_deg_reject": mdg,
            })
    return rows


def exact_boundary(F: dict, defn: str, pi_step: float = 1e-4, pi_max: float = 0.20) -> dict:
    """予算格子を使わない厳密判定.

    ある pi のもとで答えが変わりうる予算は「実現可能なコスト値そのもの」だけなので,
    両監視器のコスト値の和集合を予算候補にすれば格子解像度に依存しない結果が出る.
    """
    def best_curve(f, pi, buds):
        cost = cost_vector(f, defn, pi)
        o = np.argsort(cost, kind="stable")
        cummax = np.maximum.accumulate(f["caught"][o])
        idx = np.searchsorted(cost[o], buds, side="right") - 1
        return np.where(idx >= 0, cummax[np.clip(idx, 0, None)], 0)

    last_pi, last = None, None
    widest = (0.0, None)
    for pi in np.arange(0.0, pi_max + 1e-12, pi_step):
        buds = np.unique(np.concatenate([cost_vector(F["gate"], defn, pi),
                                         cost_vector(F["monitor"], defn, pi)]))
        buds = buds[np.isfinite(buds)]
        g = best_curve(F["gate"], pi, buds)
        m = best_curve(F["monitor"], pi, buds)
        w = g > m
        if w.any():
            last_pi = float(pi)
            last = {"pi": float(pi), "min_win_budget": float(buds[w].min()),
                    "max_win_budget": float(buds[w].max()),
                    "max_margin": int((g - m).max())}
            if buds[w].max() > widest[0]:
                widest = (float(buds[w].max()), float(pi))
    return {
        "pi_step": pi_step, "pi_max_scanned": pi_max,
        "largest_pi_with_any_gate_win_exact": last_pi,
        "at_that_pi": last,
        "widest_budget_in_gate_win_region": {"budget": widest[0], "pi": widest[1]},
    }


def runs(vals, step) -> list:
    """連続区間に畳む."""
    if not len(vals):
        return []
    out, s = [], vals[0]
    for a, c in zip(vals, list(vals[1:]) + [None]):
        if c is None or (c - a) > step * 1.5:
            out.append([float(s), float(a)])
            s = c
    return out


def boundary(F: dict, defn: str, bud_step: float, bud_max: float) -> dict:
    """ゲートが勝つ領域の境界を細かい格子で特定する."""
    buds = np.round(np.arange(bud_step, bud_max + EPS, bud_step), 6)
    pis = np.round(np.concatenate([
        np.arange(0.0, 0.05 + EPS, 0.0002),
        np.arange(0.051, 0.101 + EPS, 0.001),
        np.arange(0.11, 0.501 + EPS, 0.01)]), 6)

    per_pi = []
    max_pi_any = None
    max_pi_margin = {k: None for k in (1, 2, 3, 5, 10)}
    for pi in pis:
        gc = np.array([best_under(F["gate"], defn, pi, b)[0] for b in buds])
        mc = np.array([best_under(F["monitor"], defn, pi, b)[0] for b in buds])
        d = gc - mc
        win = buds[d > 0]
        rec = {
            "pi": float(pi),
            "n_winning_budgets": int((d > 0).sum()),
            "win_budget_runs": runs(win, bud_step),
            "max_margin": int(d.max()),
            "budget_at_max_margin": float(buds[int(np.argmax(d))]) if (d > 0).any() else None,
        }
        for k in max_pi_margin:
            if (d >= k).any():
                max_pi_margin[k] = float(pi)
                rec[f"win_runs_margin_ge_{k}"] = runs(buds[d >= k], bud_step)
        if (d > 0).any():
            max_pi_any = float(pi)
        per_pi.append(rec)

    return {
        "budget_grid": {"step": bud_step, "min": float(buds[0]), "max": float(buds[-1])},
        "pi_grid_note": "0-0.05 step 2e-4, 0.05-0.1 step 1e-3, 0.1-0.5 step 1e-2",
        "largest_pi_with_any_gate_win": max_pi_any,
        "largest_pi_with_gate_margin_ge": {str(k): v for k, v in max_pi_margin.items()},
        "per_pi": per_pi,
    }


# --------------------------------------------------------------------------
# 3. held-out 版 (calibration で閾値選定 -> 排反 test で評価)
# --------------------------------------------------------------------------
def heldout_map(df: pd.DataFrame, defn: str, pis, budgets, n_split: int, seed: int) -> list:
    rng = np.random.default_rng(seed)
    lab = df.groupby("uid").label.first()
    pos_u = lab[lab == 1].index.to_numpy()
    neg_u = lab[lab == 0].index.to_numpy()
    acc = {(float(p), float(b)): {"gate": [], "monitor": []} for p in pis for b in budgets}
    n_miss_test = []

    for _ in range(n_split):
        cal_u = np.concatenate([rng.choice(pos_u, len(pos_u) // 2, replace=False),
                                rng.choice(neg_u, len(neg_u) // 2, replace=False)])
        is_cal = df.uid.isin(set(cal_u))
        cal, te = df[is_cal], df[~is_cal]
        te_deg = te[te.condition != "clean"]
        te_miss = te_deg[te_deg.label == 1]
        te_miss = te_miss[te_miss.miss]
        n_miss_test.append(len(te_miss))

        pre = {}
        for name, col in MONITORS.items():
            f = frontier(cal, col)
            # test 側の捕捉数を同じ格子で引けるようにしておく
            tm = np.sort(te_miss[col].values)
            f["test_caught"] = np.searchsorted(tm, f["grid"], side="left")
            pre[name] = f
        for pi in pis:
            for b in budgets:
                for name in MONITORS:
                    f = pre[name]
                    cost = cost_vector(f, defn, pi)
                    ok = cost <= b + EPS
                    if not ok.any():
                        acc[(float(pi), float(b))][name].append(0)
                        continue
                    cc = np.where(ok, f["caught"], -1)
                    top = cc.max()
                    idx = np.flatnonzero(cc == top)
                    i = idx[np.argmin(cost[idx])]      # 同点は実コスト最小
                    acc[(float(pi), float(b))][name].append(int(f["test_caught"][i]))

    rows = []
    for (pi, b), v in acc.items():
        g = np.array(v["gate"], float)
        m = np.array(v["monitor"], float)
        rows.append({
            "pi": pi, "budget": b,
            "gate_caught_median": float(np.median(g)),
            "monitor_caught_median": float(np.median(m)),
            "test_misses_median": float(np.median(n_miss_test)),
            "gate_capture_pct_median": float(np.median(g / np.array(n_miss_test) * 100)),
            "monitor_capture_pct_median": float(np.median(m / np.array(n_miss_test) * 100)),
            "gate_beats_monitor_frac": float((g > m).mean()),
            "monitor_beats_gate_frac": float((m > g).mean()),
            "median_margin": float(np.median(g - m)),
            "winner_by_median": ("gate" if np.median(g) > np.median(m)
                                 else ("monitor" if np.median(m) > np.median(g) else "tie")),
        })
    return sorted(rows, key=lambda r: (r["pi"], r["budget"]))


# --------------------------------------------------------------------------
def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--defn", default="A_mixture_all_degraded")
    ap.add_argument("--n-split", type=int, default=200)
    ap.add_argument("--seed", type=int, default=20260807)
    ap.add_argument("--bud-step", type=float, default=0.0005)
    ap.add_argument("--bud-max", type=float, default=1.0)
    args = ap.parse_args()

    df = load()
    F = {name: frontier(df, col) for name, col in MONITORS.items()}
    out = {}

    print("=== 0. データの健全性 ===")
    sanity = {
        "n_obs": len(df), "n_clean": int((df.condition == "clean").sum()),
        "n_degraded": int((df.condition != "clean").sum()),
        "n_degraded_positive_misses": F["gate"]["n_miss"],
        "n_patches": int(df.uid.nunique()),
        "gate_ceiling_q_min_le_1": int(np.searchsorted(
            np.sort(df[(df.condition != "clean") & df.miss].q_image.values), 1.0, side="left")),
    }
    out["sanity"] = sanity
    print("  " + json.dumps(sanity))

    print("\n=== 0b. 計画 §1-2 (clean 予算のみ) の再現 ===")
    rep = {}
    for b, (pg, pm) in PLAN_CLEAN_ONLY.items():
        g = int(F["gate"]["caught"][F["gate"]["clean"] <= b + EPS].max())
        m = int(F["monitor"]["caught"][F["monitor"]["clean"] <= b + EPS].max())
        rep[f"{b:.3f}"] = {"gate": g, "monitor": m, "plan": [pg, pm],
                           "match": (g, m) == (pg, pm)}
        print(f"  budget {b*100:5.1f}%  gate {g:>3} (plan {pg})  monitor {m:>3} (plan {pm})  "
              f"{'OK' if (g, m) == (pg, pm) else 'MISMATCH'}")
    out["clean_only_frontier_check"] = rep

    print("\n=== 1. コスト定義の逆算 (計画 §1-4 の 35 セルとの一致数) ===")
    defs = verify_definition(F)
    out["definitions_tried"] = {
        "A_mixture_all_degraded":
            "(1-pi)*clean_reject_rate(1,000 obs) + pi*degraded_reject_rate(8,000 obs)",
        "B_mixture_degraded_positives":
            "(1-pi)*clean_reject_rate + pi*degraded_POSITIVE_reject_rate(4,000 obs)",
        "C_pooled_9000_ignores_pi":
            "pooled reject rate over all 9,000 obs (pi を使わない)",
        "D_clean_plus_pi_deg_no_discount":
            "clean_reject_rate + pi*degraded_reject_rate ((1-pi) 割引なし)",
    }
    out["definition_match"] = defs
    for k, v in defs.items():
        print(f"  {k:38s} exact {v['cells_exactly_matching_plan']:>2}/35   L1 {v['total_L1_deviation_from_plan']}")
    out["definition_selected"] = args.defn

    print(f"\n=== 2. post-hoc (pi, budget) マップ / 定義 {args.defn} ===")
    plan_grid = make_map(F, args.defn, PLAN_PIS, PLAN_BUDGETS)
    out["posthoc_plan_grid"] = plan_grid
    hdr = "         " + "".join(f"{b*100:>11.1f}%" for b in PLAN_BUDGETS)
    print(hdr)
    for pi in PLAN_PIS:
        cells = []
        for b in PLAN_BUDGETS:
            r = next(x for x in plan_grid if x["pi"] == pi and x["budget"] == b)
            w = {"gate": "G", "monitor": "M", "tie": "T"}[r["winner"]]
            cells.append(f"{r['gate_caught']:>3}/{r['monitor_caught']:<3}{w}")
        print(f"pi={pi:<6} " + " ".join(cells))
    print("  (gate 捕捉 / monitor 捕捉 / 勝者, miss 総数 125)")

    print(f"\n=== 3. ゲート勝利領域の境界 (budget step {args.bud_step*100:.2f}pp, "
          f"up to {args.bud_max*100:.0f}%) ===")
    bd = boundary(F, args.defn, args.bud_step, args.bud_max)
    out["boundary"] = bd
    print(f"  どの予算でもゲートが勝てなくなる pi の下限:  pi > {bd['largest_pi_with_any_gate_win']:.4f}")
    for k in ("1", "2", "3", "5", "10"):
        v = bd["largest_pi_with_gate_margin_ge"][k]
        print(f"    margin >= {k:>2} 件を取れる最大の pi: {v if v is None else f'{v:.4f}'}")
    print("\n  pi ごとの勝利予算区間:")
    for pi in (0.0, 0.002, 0.005, 0.01, 0.015, 0.02, 0.025, 0.03, 0.033, 0.034,
               0.04, 0.05, 0.10, 0.50):
        r = min(bd["per_pi"], key=lambda x: abs(x["pi"] - pi))
        rr = ", ".join(f"{a*100:.2f}-{b*100:.2f}%" for a, b in r["win_budget_runs"]) or "なし"
        print(f"    pi={r['pi']:<7.4f} max margin {r['max_margin']:>3}  win: {rr}")

    print("\n=== 3b. 予算格子に依存しない厳密境界 ===")
    eb = exact_boundary(F, args.defn)
    out["exact_boundary"] = eb
    print(f"  ゲートがどこかの予算で勝てる最大の pi = {eb['largest_pi_with_any_gate_win_exact']:.4f}")
    print(f"    そこでの勝利予算 {eb['at_that_pi']['min_win_budget']*100:.4f}%"
          f"-{eb['at_that_pi']['max_win_budget']*100:.4f}%, margin {eb['at_that_pi']['max_margin']}")
    print(f"  ゲート勝利領域の予算上端 = {eb['widest_budget_in_gate_win_region']['budget']*100:.4f}% "
          f"(pi={eb['widest_budget_in_gate_win_region']['pi']:.4f})")

    print(f"\n=== 4. held-out 版 ({args.n_split} splits, seed={args.seed}) ===")
    ho = heldout_map(df, args.defn, PLAN_PIS, PLAN_BUDGETS, args.n_split, args.seed)
    out["heldout_plan_grid"] = ho
    print(hdr)
    for pi in PLAN_PIS:
        cells = []
        for b in PLAN_BUDGETS:
            r = next(x for x in ho if x["pi"] == pi and x["budget"] == b)
            w = {"gate": "G", "monitor": "M", "tie": "T"}[r["winner_by_median"]]
            cells.append(f"{r['gate_caught_median']:>5.1f}/{r['monitor_caught_median']:<5.1f}{w}")
        print(f"pi={pi:<6} " + " ".join(cells))
    print("  (test 側 miss 中央値 = "
          f"{ho[0]['test_misses_median']:.1f}; 中央値の比較)")
    ho_gate_wins = [(r["pi"], r["budget"]) for r in ho if r["winner_by_median"] == "gate"]
    out["heldout_gate_win_cells"] = [{"pi": p, "budget": b} for p, b in ho_gate_wins]
    print(f"  held-out でゲートが勝つセル: {ho_gate_wins if ho_gate_wins else 'なし'}")

    print(f"\n=== 4b. held-out の境界 (細かい pi 格子, {args.n_split} splits) ===")
    fine_pis = [0.0, 0.0025, 0.005, 0.0075, 0.01, 0.0125, 0.015, 0.02, 0.025, 0.03, 0.05]
    fine_buds = [0.005, 0.010, 0.015, 0.020, 0.030, 0.040, 0.050, 0.075, 0.100]
    hof = heldout_map(df, args.defn, fine_pis, fine_buds, args.n_split, args.seed)
    out["heldout_fine_grid"] = hof
    print("         " + "".join(f"{b*100:>9.1f}%" for b in fine_buds))
    for pi in fine_pis:
        cells = []
        for b in fine_buds:
            r = next(x for x in hof if x["pi"] == pi and x["budget"] == b)
            w = {"gate": "G", "monitor": "M", "tie": "T"}[r["winner_by_median"]]
            cells.append(f"{r['median_margin']:>+5.1f}{w}")
        print(f"pi={pi:<7}" + " ".join(cells))
    print("  (セル = gate-monitor の split ごと差の中央値 / 勝者)")
    ho_max_pi = max([r["pi"] for r in hof if r["winner_by_median"] == "gate"], default=None)
    out["heldout_largest_pi_with_gate_win"] = ho_max_pi
    print(f"  held-out でゲートが勝つ最大の pi: {ho_max_pi}")

    # 原稿に載せる境界セル
    print("\n=== 5. 境界を定めるセル (原稿候補) ===")
    quote = []
    for pi, b in [(0.005, 0.005), (0.005, 0.030), (0.005, 0.050),
                  (0.02, 0.005), (0.02, 0.050), (0.05, 0.050), (0.05, 0.100),
                  (0.10, 0.100), (0.50, 0.100)]:
        gc = best_under(F["gate"], args.defn, pi, b)
        mc = best_under(F["monitor"], args.defn, pi, b)
        quote.append({"pi": pi, "budget": b, "gate_caught": gc[0], "monitor_caught": mc[0],
                      "winner": "gate" if gc[0] > mc[0] else ("monitor" if mc[0] > gc[0] else "tie")})
        print(f"  pi={pi:<6} budget={b*100:5.2f}%  gate {gc[0]:>3}  monitor {mc[0]:>3}  "
              f"-> {quote[-1]['winner']}")
    # 境界セル (最後にゲートが勝つ pi と, その直上)
    for pi, b in [(0.0330, 0.0495), (0.0332, 0.0495), (0.030, 0.048), (0.035, 0.048)]:
        gc = best_under(F["gate"], args.defn, pi, b)[0]
        mc = best_under(F["monitor"], args.defn, pi, b)[0]
        quote.append({"pi": pi, "budget": b, "gate_caught": gc, "monitor_caught": mc,
                      "winner": "gate" if gc > mc else ("monitor" if mc > gc else "tie")})
        print(f"  pi={pi:<6} budget={b*100:5.2f}%  gate {gc:>3}  monitor {mc:>3}  "
              f"-> {quote[-1]['winner']}")
    out["quotable_cells"] = quote

    dest = RESULTS / "pi_budget_map.json"
    dest.write_text(json.dumps(out, indent=2, ensure_ascii=False), encoding="utf-8")
    print(f"\nwrote: {dest}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
