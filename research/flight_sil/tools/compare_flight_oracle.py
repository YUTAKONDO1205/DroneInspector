#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""
Cross-language equivalence check for E6.

`_flight_sil/tools/flight_loop.py` (Python) and `matlab/runFlightLoop.m` (MATLAB,
routing its decision through the paper's own `isr.monitorDecision`) are independent
implementations of the same specification.  This script compares them station by
station on the four reference arms and exits non-zero on any disagreement, in the
same spirit as E1's Stateflow equivalence check and E4's standalone oracle.

Compared per station: commanded speed, integer smear length, exact smear in pixels,
the current-frame (q, score), the retained (q, score), the re-observation count, the
identity-broken flag, the overlap, d_b, the escalation flag and cumulative time.

    python tools\\compare_flight_oracle.py
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

import numpy as np
import pandas as pd

ROOT = Path(__file__).resolve().parents[1]
REPO = ROOT.parent
PY_TRACE = ROOT / "results" / "flight_loop_stations.csv"
ML_TRACE = REPO / "matlab" / "results" / "flight_loop_oracle.csv"
OUT = ROOT / "results" / "flight_loop_equivalence.json"

# column -> absolute tolerance.  Times accumulate over 1,000 stations so they are
# allowed float64 accumulation noise; discrete flags must match exactly.
TOL = {
    "v": 1e-12, "blur_px": 0, "blur_px_exact": 1e-12,
    "q": 1e-12, "s": 1e-12, "retained_q": 1e-12, "retained_s": 1e-12,
    "reobs": 0, "identity_broken": 0, "overlap": 1e-12, "d_b_m": 1e-12,
    "escalated": 0, "elapsed_s": 1e-9,
}
ARMS = ["FIXED_0.30", "FIXED_0.60", "PA_1_1", "TEXP_1PX_0.60"]


def main() -> int:
    for p in (PY_TRACE, ML_TRACE):
        if not p.is_file():
            print(f"ERROR: missing {p}", file=sys.stderr)
            return 1
    py = pd.read_csv(PY_TRACE)
    ml = pd.read_csv(ML_TRACE)
    # Python indexes stations from 0, MATLAB from 1.  Normalise before comparing so a
    # convention difference cannot masquerade as a disagreement (or hide one).
    ml["station"] = ml["station"] - 1

    # The python trace is emitted only for the reference configuration.
    py = py[py["arm"].isin(ARMS)].copy()
    report: dict[str, object] = {"arms": {}, "columns": list(TOL)}
    worst_overall = 0.0
    failures: list[str] = []

    for arm in ARMS:
        a = py[py["arm"] == arm].sort_values("station").reset_index(drop=True)
        b = ml[ml["arm"] == arm].sort_values("station").reset_index(drop=True)
        entry: dict[str, object] = {"python_rows": int(len(a)), "matlab_rows": int(len(b))}
        if len(a) == 0 or len(b) == 0:
            entry["status"] = "MISSING"
            failures.append(f"{arm}: python {len(a)} rows, matlab {len(b)} rows")
            report["arms"][arm] = entry
            continue
        if len(a) != len(b):
            entry["status"] = "ROW_COUNT_MISMATCH"
            failures.append(f"{arm}: python {len(a)} rows vs matlab {len(b)} rows")
            report["arms"][arm] = entry
            continue
        if not (a["station"].to_numpy() == b["station"].to_numpy()).all():
            entry["status"] = "STATION_ORDER_MISMATCH"
            failures.append(f"{arm}: station indices differ")
            report["arms"][arm] = entry
            continue

        cols: dict[str, object] = {}
        arm_worst = 0.0
        for col, tol in TOL.items():
            if col not in a.columns or col not in b.columns:
                cols[col] = {"status": "ABSENT"}
                failures.append(f"{arm}.{col}: column absent")
                continue
            d = np.abs(a[col].to_numpy(dtype=float) - b[col].to_numpy(dtype=float))
            mx = float(d.max())
            n_bad = int((d > tol).sum())
            first_bad = int(np.argmax(d > tol)) if n_bad else -1
            cols[col] = {"max_abs_diff": mx, "tolerance": tol,
                         "rows_over_tolerance": n_bad, "first_bad_station": first_bad}
            arm_worst = max(arm_worst, mx)
            if n_bad:
                failures.append(f"{arm}.{col}: {n_bad} rows over tol, "
                                f"max {mx:.3e} (first at station {first_bad})")
        entry["columns"] = cols
        entry["worst_abs_diff"] = arm_worst
        entry["status"] = "EQUIVALENT" if not any(
            isinstance(v, dict) and v.get("rows_over_tolerance") for v in cols.values()
        ) else "MISMATCH"
        worst_overall = max(worst_overall, arm_worst)
        report["arms"][arm] = entry

    report["worst_abs_diff_overall"] = worst_overall
    report["total_stations_compared"] = int(sum(
        v.get("python_rows", 0) for v in report["arms"].values()  # type: ignore[union-attr]
    ))
    report["failures"] = failures
    report["verdict"] = "EQUIVALENT" if not failures else "MISMATCH"
    OUT.write_text(json.dumps(report, indent=2), encoding="utf-8")

    print(f"stations compared : {report['total_stations_compared']}")
    print(f"worst |diff|      : {worst_overall:.3e}")
    for arm, e in report["arms"].items():  # type: ignore[union-attr]
        print(f"  {arm:18s} {e.get('status')}  worst={e.get('worst_abs_diff', float('nan')):.3e}")
    if failures:
        print("\nFAILURES:")
        for f in failures:
            print("  " + f)
        return 3
    print("\nEQUIVALENT: the MATLAB oracle reproduces the Python model on every "
          "compared column.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
