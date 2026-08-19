#!/usr/bin/env python
"""Independent, executable audit of the manuscript's central numerical claims.

This script deliberately reads the observation-level table, rather than the
summary JSON used by the document checker.  It recomputes the fixed operating
points for both the nominal decision threshold (0.30) and sensitivity threshold
(0.50), evaluates a decision-boundary-margin monitor at the same fixed-point
clean-input count, repeats the patch-disjoint threshold-selection procedure, and
computes the exact finite-population random-rejection tail.
"""
from __future__ import annotations

import argparse
import hashlib
import json
from pathlib import Path

import numpy as np
import pandas as pd
from scipy.stats import hypergeom

from joint_policy import joint_calibration_test

HERE = Path(__file__).resolve().parent
RESULTS = HERE.parent / "results"
TABLE = RESULTS / "joint_table.csv"


def sha256(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        for chunk in iter(lambda: f.read(1024 * 1024), b""):
            h.update(chunk)
    return h.hexdigest().upper()


def margin_threshold(clean_margin: np.ndarray, max_rejected: int) -> float:
    """Largest strict threshold with at most ``max_rejected`` clean flags."""
    grid = np.r_[0.0, np.unique(clean_margin), np.inf]
    feasible = [float(t) for t in grid if int((clean_margin < t).sum()) <= max_rejected]
    return max(feasible)


def fixed_point(df: pd.DataFrame, delta: float, q_min: float, clean_budget: int) -> dict:
    clean = df[df.condition == "clean"].copy()
    dpos = df[(df.condition != "clean") & (df.label == 1)].copy()
    deg = df[df.condition != "clean"].copy()
    miss = dpos.damage_score < delta
    gate = dpos.q_image < q_min
    tau = margin_threshold(np.abs(clean.damage_score.to_numpy() - delta), clean_budget)
    monitor = np.abs(dpos.damage_score.to_numpy() - delta) < tau
    clean_gate = clean.q_image.to_numpy() < q_min
    clean_monitor = np.abs(clean.damage_score.to_numpy() - delta) < tau
    monitor_all_deg = np.abs(deg.damage_score.to_numpy() - delta) < tau
    return {
        "delta": delta,
        "q_min": q_min,
        "decision_margin_tau": tau,
        "n_degraded_positive": int(len(dpos)),
        "n_miss": int(miss.sum()),
        "gate_caught": int((miss & gate).sum()),
        "gate_residual": int((miss & ~gate).sum()),
        "monitor_caught": int((miss.to_numpy() & monitor).sum()),
        "union_caught": int((miss.to_numpy() & (gate.to_numpy() | monitor)).sum()),
        "clean_gate_rejected": int(clean_gate.sum()),
        "clean_monitor_rejected": int(clean_monitor.sum()),
        "clean_both_rejected": int((clean_gate & clean_monitor).sum()),
        "clean_union_rejected": int((clean_gate | clean_monitor).sum()),
        "degraded_gate_reject_pct": float((deg.q_image < q_min).mean() * 100),
        "degraded_monitor_reject_pct": float(monitor_all_deg.mean() * 100),
    }


def split_sensitivity(df: pd.DataFrame, delta: float, alpha: float,
                      n_split: int, seed: int) -> dict:
    work = df.copy()
    # For a non-0.5 classifier boundary, max(s,1-s) is not the relevant
    # abstention statistic.  Smaller distance to the actual boundary is riskier.
    work["conf"] = np.abs(work.damage_score - delta)
    work["miss"] = (work.label == 1) & (work.damage_score < delta)
    return joint_calibration_test(work, alpha=alpha, n_split=n_split, seed=seed)


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--n-split", type=int, default=200)
    ap.add_argument("--seed", type=int, default=20260807)
    ap.add_argument("--alpha", type=float, default=0.062)
    args = ap.parse_args()

    df = pd.read_csv(TABLE)
    assert len(df) == 9000 and df.uid.nunique() == 1000
    fixed = {str(d): fixed_point(df, d, q_min=0.98, clean_budget=62)
             for d in (0.30, 0.50)}

    # Exact tail for rejecting 6,741 of 8,000 degraded observations uniformly
    # without replacement, with 125 misses in the population.
    N, K, n, observed = 8000, 125, 6741, 116
    random_control = {
        "population": N,
        "misses": K,
        "rejected": n,
        "observed_or_more": observed,
        "expected_caught": n * K / N,
        "p_ge_observed_exact_hypergeometric": float(hypergeom.sf(observed - 1, N, K, n)),
        "central_95_count_interval": [
            int(hypergeom.ppf(0.025, N, K, n)),
            int(hypergeom.ppf(0.975, N, K, n)),
        ],
    }

    split = {str(d): split_sensitivity(df, d, args.alpha, args.n_split, args.seed)
             for d in (0.30, 0.50)}
    out = {
        "input": str(TABLE),
        "input_sha256": sha256(TABLE),
        "seed": args.seed,
        "n_split": args.n_split,
        "alpha": args.alpha,
        "monitor_statistic": "abs(damage_score - delta); reject when margin < tau",
        "fixed_operating_points": fixed,
        "patch_disjoint_split_sensitivity": split,
        "random_rejection_exact": random_control,
        "limitations": [
            "Patch-disjoint splits are not source-image-disjoint because source IDs are unavailable.",
            "Threshold optimization uses labeled degradation misses on each calibration half.",
            "Repeated random splits quantify split variability; they are not an independent external test.",
        ],
    }
    dest = RESULTS / "scientific_audit.json"
    dest.write_text(json.dumps(out, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    print(json.dumps(out, indent=2, ensure_ascii=False))
    print(f"wrote {dest}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
