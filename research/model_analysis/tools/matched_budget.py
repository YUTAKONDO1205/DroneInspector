"""matched_budget.py -- 外部査読で要求され, 既存成果物に存在しなかった再解析だけを計算する.

既存成果物との関係 (2026-08-14 時点で確認済み):
  * joint_policy.py:44 が miss を (label==1) & (damage_score < 0.5) とハードコードしている.
    したがって joint_policy.json の cluster_bootstrap / repeated_measures / paired /
    random_rejection と risk_coverage.csv は **delta=0.50 のみ** の結果である.
    delta=0.30 側は存在しない.
  * risk_coverage.csv は gate と monitor のみで, 和集合 (OR) の曲線は無い.
  * gate と margin の対応比較 (McNemar) は, どの成果物にも無い.
  * clean 棄却コストを揃えた上での gate / margin / OR 比較は, どの成果物にも無い.
    本文 SS.V の "the OR's five extra catches cost 117 of 1,000 clean observations" は
    OR (clean 117) を gate (clean 62) と比べており, 予算差を含む.

ここで計算するのはその4点だけ. 既にあるものは再計算しない.

出力: _analysis_and_design/results/matched_budget.json
"""

from __future__ import annotations

import argparse
import json
import math
from pathlib import Path

import numpy as np
import pandas as pd

RESULTS = Path(__file__).resolve().parent.parent / "results"

# 本文の operating point. scientific_audit.json:fixed_operating_points と同じ.
QMIN_PAPER = 0.98
TAU_PAPER = {0.30: 0.298584, 0.50: 0.498244}


def load() -> pd.DataFrame:
    return pd.read_csv(RESULTS / "joint_table.csv")


def _split(df: pd.DataFrame, delta: float):
    """clean 集合と, 劣化陽性の miss 集合を返す."""
    clean = df[df.condition == "clean"]
    deg = df[df.condition != "clean"]
    pos = deg[deg.label == 1]
    miss = pos[pos.damage_score < delta]
    return clean, deg, pos, miss


# --------------------------------------------------------------------------
# 1. gate vs margin の対応比較 (exact McNemar)
# --------------------------------------------------------------------------
def mcnemar(df: pd.DataFrame, delta: float) -> dict:
    _, _, _, miss = _split(df, delta)
    g = (miss.q_image < QMIN_PAPER).to_numpy()
    m = (np.abs(miss.damage_score - delta) < TAU_PAPER[delta]).to_numpy()

    b = int((g & ~m).sum())   # gate だけが捕捉
    c = int((~g & m).sum())   # margin だけが捕捉
    n = b + c
    if n == 0:
        p = 1.0
    else:
        k = min(b, c)
        p = min(1.0, 2.0 * sum(math.comb(n, i) for i in range(k + 1)) / 2 ** n)

    return {
        "n_miss": int(len(miss)),
        "gate_caught": int(g.sum()),
        "margin_caught": int(m.sum()),
        "union_caught": int((g | m).sum()),
        "both_caught": int((g & m).sum()),
        "gate_only": b,
        "margin_only": c,
        "discordant": n,
        "exact_mcnemar_p_two_sided": p,
        "note": "対応のある同一 miss 集合上の比較. 有意差なしは同等性の証明ではない.",
    }


# --------------------------------------------------------------------------
# 2. clean 棄却コストを揃えた比較
# --------------------------------------------------------------------------
def matched_budget(df: pd.DataFrame, delta: float, budget: int) -> dict:
    clean, _, _, miss = _split(df, delta)
    cq = clean.q_image.to_numpy()
    cm = np.abs(clean.damage_score - delta).to_numpy()
    mq = miss.q_image.to_numpy()
    mm = np.abs(miss.damage_score - delta).to_numpy()

    def best(clean_stat, miss_stat):
        """clean 棄却数 <= budget を満たす範囲で捕捉数を最大化する単一閾値."""
        best_thr, best_cost, best_caught = None, 0, -1
        for thr in np.unique(clean_stat):
            cost = int((clean_stat < thr).sum())
            if cost > budget:
                continue
            caught = int((miss_stat < thr).sum())
            if caught > best_caught:
                best_thr, best_cost, best_caught = float(thr), cost, caught
        return {"threshold": best_thr, "clean_cost": best_cost, "caught": best_caught}

    gate = best(cq, mq)
    margin = best(cm, mm)

    or_g = cq < QMIN_PAPER
    or_m = cm < TAU_PAPER[delta]
    or_caught = int(((mq < QMIN_PAPER) | (mm < TAU_PAPER[delta])).sum())
    or_cost = int((or_g | or_m).sum())

    best_single = max(gate["caught"], margin["caught"])
    return {
        "budget_clean_rejections": budget,
        "n_miss": int(len(miss)),
        "posthoc_or": {"clean_cost": or_cost, "caught": or_caught},
        "best_single_gate_at_budget": gate,
        "best_single_margin_at_budget": margin,
        "best_single_at_budget": best_single,
        "or_uplift_over_best_single_at_matched_budget": or_caught - best_single,
        "or_uplift_over_gate_at_its_own_budget": or_caught - int((mq < QMIN_PAPER).sum()),
        "note": ("本文が報告している上積みは gate をその素の予算 (clean 62) で評価したもの. "
                 "予算を OR と同じにすると上積みは大きく縮む."),
    }


# --------------------------------------------------------------------------
# 3. patch-cluster bootstrap (joint_policy.py と同じ手続きを delta 可変で)
# --------------------------------------------------------------------------
def cluster_bootstrap(df: pd.DataFrame, delta: float, n_boot: int, seed: int) -> dict:
    rng = np.random.default_rng(seed)
    d = df.copy()
    d["miss"] = (d.label == 1) & (d.damage_score < delta)
    uids = d.uid.unique()
    groups = {u: x for u, x in d.groupby("uid")}

    cap, gap, gate_minus_margin = [], [], []
    for _ in range(n_boot):
        pick = rng.choice(uids, size=len(uids), replace=True)
        sub = pd.concat([groups[u] for u in pick])
        sdeg = sub[sub.condition != "clean"]
        spos = sdeg[sdeg.label == 1]
        sneg = sdeg[sdeg.label == 0]
        m = spos[spos.miss]
        if len(m):
            g = (m.q_image < QMIN_PAPER).mean() * 100
            mg = (np.abs(m.damage_score - delta) < TAU_PAPER[delta]).mean() * 100
            cap.append(g)
            gate_minus_margin.append(g - mg)
        if len(spos) and len(sneg):
            gap.append(((sneg.q_image < QMIN_PAPER).mean()
                        - (spos.q_image < QMIN_PAPER).mean()) * 100)

    def ci(a):
        return [float(np.percentile(a, 2.5)), float(np.percentile(a, 97.5))] if len(a) else None

    return {
        "delta": delta,
        "q_min": QMIN_PAPER,
        "n_boot": n_boot,
        "seed": seed,
        "gate_miss_capture_pct_ci": ci(cap),
        "class_gap_pt_ci": ci(gap),
        "gate_minus_margin_capture_pt_ci": ci(gate_minus_margin),
        "note": ("patch を cluster とした bootstrap. 9,000 観測は 1,000 patch x 9 条件であり "
                 "独立標本ではない. gate_minus_margin の CI が 0 を跨ぐことは同等性の証明ではない."),
    }


def repeated_measures(df: pd.DataFrame, delta: float) -> dict:
    _, _, pos, miss = _split(df, delta)
    per = miss.groupby("uid").size()
    return {
        "delta": delta,
        "n_degraded_positive_obs": int(len(pos)),
        "n_unique_patches": int(pos.uid.nunique()),
        "n_miss_obs": int(len(miss)),
        "n_miss_unique_patches": int(miss.uid.nunique()),
        "max_conditions_one_patch_misses": int(per.max()) if len(per) else 0,
    }


# --------------------------------------------------------------------------
# 4. 和集合 (OR) を含む risk-coverage, および劣化条件別の捕捉率
# --------------------------------------------------------------------------
def per_condition_capture(df: pd.DataFrame, delta: float) -> dict:
    _, deg, _, miss = _split(df, delta)
    out = {}
    for cond, sub in miss.groupby("condition"):
        g = (sub.q_image < QMIN_PAPER)
        m = (np.abs(sub.damage_score - delta) < TAU_PAPER[delta])
        out[cond] = {
            "n_miss": int(len(sub)),
            "gate_caught": int(g.sum()),
            "margin_caught": int(m.sum()),
            "union_caught": int((g | m).sum()),
        }
    # クラス別の gate 棄却率 (availability bias の内訳)
    dpos = deg[deg.label == 1]
    dneg = deg[deg.label == 0]
    out["_class_rejection_pct"] = {
        "degraded_positive": float((dpos.q_image < QMIN_PAPER).mean() * 100),
        "degraded_negative": float((dneg.q_image < QMIN_PAPER).mean() * 100),
        "gap_pt": float(((dneg.q_image < QMIN_PAPER).mean()
                         - (dpos.q_image < QMIN_PAPER).mean()) * 100),
    }
    return out


def or_risk_coverage(df: pd.DataFrame, delta: float) -> pd.DataFrame:
    """OR 方策の risk-coverage. clean 予算を掃引し, 各点の coverage と selective risk."""
    d = df.copy()
    d["miss"] = (d.label == 1) & (d.damage_score < delta)
    clean = d[d.condition == "clean"]
    rows = []
    qs = np.unique(clean.q_image)
    for q in qs[:: max(1, len(qs) // 400)]:
        rej = (d.q_image < q) | (np.abs(d.damage_score - delta) < TAU_PAPER[delta])
        acc = d[~rej]
        if not len(acc):
            continue
        rows.append({
            "delta": delta,
            "q_min": float(q),
            "tau": TAU_PAPER[delta],
            "clean_cost_pct": float((clean.q_image < q).mean() * 100
                                    + 0),  # gate 分のみの目安ではなく下で上書き
            "clean_cost_n": int(((clean.q_image < q)
                                 | (np.abs(clean.damage_score - delta) < TAU_PAPER[delta])).sum()),
            "coverage_pct": float(len(acc) / len(d) * 100),
            "selective_risk_pct": float(acc.miss.mean() * 100),
        })
    return pd.DataFrame(rows)


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--n-boot", type=int, default=5000)
    ap.add_argument("--seed", type=int, default=20260807)
    args = ap.parse_args()

    df = load()
    out = {
        "input": str(RESULTS / "joint_table.csv"),
        "q_min": QMIN_PAPER,
        "tau": TAU_PAPER,
        "what_this_adds": (
            "joint_policy.py:44 hardcodes miss at delta=0.50, so joint_policy.json and "
            "risk_coverage.csv cover delta=0.50 only. This file adds the delta=0.30 "
            "counterparts, the gate-vs-margin paired test, and the matched clean-budget "
            "comparison, none of which existed in the package."),
        "by_delta": {},
    }
    for delta in (0.30, 0.50):
        out["by_delta"][f"{delta:.2f}"] = {
            "mcnemar": mcnemar(df, delta),
            "matched_budget": matched_budget(df, delta, budget=117),
            "cluster_bootstrap": cluster_bootstrap(df, delta, args.n_boot, args.seed),
            "repeated_measures": repeated_measures(df, delta),
            "per_condition_capture": per_condition_capture(df, delta),
        }
        rc = or_risk_coverage(df, delta)
        rc.to_csv(RESULTS / f"risk_coverage_or_delta{int(delta * 100):02d}.csv", index=False)

    (RESULTS / "matched_budget.json").write_text(
        json.dumps(out, indent=1, ensure_ascii=False), encoding="utf-8")
    print(f"wrote {RESULTS / 'matched_budget.json'}")
    for k, v in out["by_delta"].items():
        mb = v["matched_budget"]
        mc = v["mcnemar"]
        print(f"\ndelta={k}")
        print(f"  McNemar gate-only={mc['gate_only']} margin-only={mc['margin_only']} "
              f"p={mc['exact_mcnemar_p_two_sided']:.4f}")
        print(f"  OR caught={mb['posthoc_or']['caught']} at clean={mb['posthoc_or']['clean_cost']}")
        print(f"  best single at same budget={mb['best_single_at_budget']} "
              f"-> uplift {mb['or_uplift_over_best_single_at_matched_budget']} "
              f"(paper reports {mb['or_uplift_over_gate_at_its_own_budget']})")
        print(f"  cluster CI gate capture "
              f"{v['cluster_bootstrap']['gate_miss_capture_pct_ci']}")


if __name__ == "__main__":
    main()
