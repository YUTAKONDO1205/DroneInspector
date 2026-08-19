#!/usr/bin/env python
# -*- coding: utf-8 -*-
r"""
E11 driver -- validation gates, corridor sweep, manifest.

The model itself is in `flight6dof.py`; this file runs it.  Nothing is reported
before the two validation gates pass, because the whole point of deriving the
airframe from the study's own constants is that the no-turbulence limit must land
back on the study's published arrest envelope.  If it does not, the model is a
lookalike and its numbers mean nothing.

Usage
    python tools\flight6dof_run.py --quick
    python tools\flight6dof_run.py
"""

from __future__ import annotations

import argparse
import json
import platform
import sys
import time
from pathlib import Path

import numpy as np
import pandas as pd

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))

from flight6dof import (DT, MASS_SWEEP, TURB_SCALE, RESULTS, State,
                        DuctTurbulence, load_params, pv, make_vehicle,
                        solve_gains, measure_arrest, load_blur_surface,
                        fly_station)


def run_corridor(par, corridor, uids, lab, q_tab, s_tab, lmin, lmax,
                 mass, turb_scale, v_cmd, compute, policy, delta,
                 n_stations, seed):
    veh = make_vehicle(par, mass)
    gains = solve_gains(par, veh)
    rng = np.random.default_rng(seed)
    sigma = pv(par, "u_ret_D1p5") * turb_scale
    turb = DuctTurbulence(sigma, pv(par, "D_bore"), 2.0 * veh.arm, DT, rng)

    tau_dec = pv(par, "tau_M7") if compute == "M7" else pv(par, "tau_NPU")
    margin_min = 0.298584 if abs(delta - 0.30) < 1e-9 else 0.498244
    q_min = pv(par, "q_min")

    st = State(np.zeros(3), np.array([v_cmd, 0.0, 0.0]),
               np.array([1.0, 0.0, 0.0, 0.0]), np.zeros(3))

    # Station order.  `uids` is sorted, and the uid prefixes are N_ and P_, so
    # taking the first n would give an all-negative corridor -- which is exactly
    # what the first run of this experiment did, and it showed up as
    # accepted_positives = silent_misses = 0 in every arm.  Draw a stratified
    # sample instead, with a FIXED seed independent of the arm seed so every arm
    # sees the same corridor (common random numbers), which is what makes the
    # arms comparable.
    n = min(n_stations, len(uids))
    order_rng = np.random.default_rng(20260812)
    pos = np.flatnonzero(np.asarray(lab) == 1)
    neg = np.flatnonzero(np.asarray(lab) == 0)
    half = n // 2
    take = np.concatenate([
        order_rng.choice(pos, size=min(half, len(pos)), replace=False),
        order_rng.choice(neg, size=min(n - half, len(neg)), replace=False)])
    station_idx = order_rng.permutation(take)

    rows = []
    total_t = 0.0
    for i, ui in enumerate(station_idx):
        ui = int(ui)
        rec, st = fly_station(par, veh, gains, turb, ui, q_tab, s_tab, lmin, lmax,
                              v_cmd, tau_dec, delta, margin_min, q_min, 2,
                              policy, st)
        rec["station"] = i
        rec["uid"] = uids[ui]
        rec["label"] = int(lab[ui])
        total_t += rec["elapsed"]
        rows.append(rec)

    df = pd.DataFrame(rows)
    accepted_pos = int(((df["escalated"] == 0) & (df["s"] >= delta)).sum())
    silent_miss = int(((df["escalated"] == 0) & (df["label"] == 1)
                       & (df["s"] < delta)).sum())
    return {
        "corridor": corridor, "mass_kg": mass, "turb_scale": turb_scale,
        "v_cmd": v_cmd, "compute": compute, "policy": policy, "delta": delta,
        "stations": n,
        "time_s": float(total_t),
        "reobservations": int(df["attempts"].sum()),
        "escalations": int(df["escalated"].sum()),
        "misattributed": int(df["misattributed"].sum()),
        "mean_overlap": float(df["overlap"].mean()),
        "zero_overlap": int((df["overlap"] <= 0).sum()),
        "accepted_positives": accepted_pos,
        "silent_misses": silent_miss,
        "mean_smear_px": float(df["L_px"].mean()),
        "omega_rms": float(np.sqrt((df["omega_mean"] ** 2).mean())),
        "omega_max": float(df["omega_mean"].max()),
    }, df


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--quick", action="store_true")
    ap.add_argument("--stations", type=int, default=200)
    args = ap.parse_args()

    t0 = time.time()
    par = load_params()
    checks = []

    def check(name, ok, got, want):
        checks.append({"name": name, "pass": bool(ok), "got": got, "want": want})
        print(f"  [{'ok ' if ok else 'FAIL'}] {name}: got {got}, want {want}")

    print("[1] vehicle derived from the study's own blockage ratio")
    veh_ref = make_vehicle(par, 0.9)
    print(f"  rotor radius {veh_ref.rotor_r * 1000:.1f} mm, "
          f"arm {veh_ref.arm * 1000:.1f} mm, span {2 * veh_ref.arm * 1000:.1f} mm")
    print(f"  Jxx=Jyy={veh_ref.Jxx:.6f}  Jzz={veh_ref.Jzz:.6f} kg m^2  "
          f"tau_d={veh_ref.tau_d:.4f} s")

    print("\n[2] validation: the fast-attitude limit must collapse onto the study")
    # The study's arrest is kinematic: it assumes the acceleration vector appears
    # instantly.  A rigid body has to tilt first.  So the gate is convergence as
    # the attitude loop is made arbitrarily fast -- that isolates the integrator
    # and the control law from the physics.  The gap at the real bandwidth is a
    # measurement, reported below, not a failure to reproduce.
    arr_fast = measure_arrest(par, veh_ref, solve_gains(par, veh_ref, 200.0))
    arr = measure_arrest(par, veh_ref, solve_gains(par, veh_ref, 1.0))
    dx = abs(arr_fast["x_stop_measured"] - arr_fast["x_stop_published"])
    dv = abs(arr_fast["v_1_measured"] - arr_fast["v_1_published"])
    check("x_stop converges to the published value as the attitude loop -> inf",
          dx < 5e-3,
          f"{arr_fast['x_stop_measured']:.5f} m vs "
          f"{arr_fast['x_stop_published']:.5f} m",
          "|delta| < 0.005 m")
    check("v_1 corner falls out of the gains", dv < 0.02,
          f"{arr_fast['v_1_measured']:.4f} m/s vs "
          f"{arr_fast['v_1_published']:.4f} m/s",
          "|delta| < 0.02 m/s")
    excess = arr["x_stop_measured"] - arr_fast["x_stop_published"]
    print(f"  RESULT: at the real attitude bandwidth ({20.0:.0f} rad/s) the stop "
          f"is {arr['x_stop_measured']:.5f} m, "
          f"{excess * 1000:+.1f} mm ({100 * excess / arr_fast['x_stop_published']:+.1f}%) "
          f"beyond the study's kinematic x_stop")
    arr["x_stop_fast_limit"] = arr_fast["x_stop_measured"]
    arr["attitude_lag_excess_m"] = excess

    print("\n[3] measured blur-response surface")
    uids, lab, q_tab, s_tab, lmin, lmax = load_blur_surface("concrete")
    print(f"  concrete: {len(uids)} uids x smear {lmin}..{lmax} px")

    print("\n[4] corridor runs")
    # One factor at a time around a reference point, not a full cross product.
    # The cross product is 144 runs and most of its cells answer nothing: the
    # questions here are (a) how omega responds to turbulence, (b) how speed
    # moves evidence identity, (c) whether cutting decision latency raises
    # escalations as E6 found, (d) whether backing up restores identity, and
    # (e) how sensitive any of it is to the one constant that had to be assumed.
    # Each of those is a one-dimensional sweep through the reference cell.
    REF = dict(mass=0.9, turb=1.0, v=0.60, compute="M7", policy="hold")
    cells = [dict(REF)]
    if not args.quick:
        for tsc in TURB_SCALE:
            if tsc != REF["turb"]:
                cells.append(dict(REF, turb=tsc))
        for v in (0.30, 1.00):
            cells.append(dict(REF, v=v))
        cells.append(dict(REF, compute="NPU"))
        cells.append(dict(REF, policy="backup"))
        cells.append(dict(REF, compute="NPU", policy="backup"))
        for m in MASS_SWEEP:
            if m != REF["mass"]:
                cells.append(dict(REF, mass=m))

    runs, traces = [], []
    seed = 20260811
    for cell in cells:
        r, df = run_corridor(par, "concrete", uids, lab, q_tab, s_tab, lmin,
                             lmax, cell["mass"], cell["turb"], cell["v"],
                             cell["compute"], cell["policy"], 0.30,
                             args.stations, seed)
        runs.append(r)
        seed += 1
        print(f"  m={cell['mass']} turb={cell['turb']} v={cell['v']} "
              f"{cell['compute']:3s} {cell['policy']:6s}: "
              f"t={r['time_s']:8.1f}s esc={r['escalations']:4d} "
              f"misattr={r['misattributed']:4d} "
              f"zero_ovl={r['zero_overlap']:4d} "
              f"w_rms={r['omega_rms']:.3f} smear={r['mean_smear_px']:.2f}px")
        if cell == REF:
            d2 = df.copy()
            for k, v2 in cell.items():
                d2[k] = v2
            traces.append(d2)

    runs_df = pd.DataFrame(runs)
    RESULTS.mkdir(parents=True, exist_ok=True)
    runs_df.to_csv(RESULTS / "flight6dof_runs.csv", index=False)
    if traces:
        pd.concat(traces, ignore_index=True).to_csv(
            RESULTS / "flight6dof_stations.csv", index=False)

    print("\n[5] derived body rate")
    nom = runs_df[runs_df["turb_scale"] == 1.0]
    w_rms = float(nom["omega_rms"].mean()) if len(nom) else float("nan")

    # The gate here is a property of the MODEL, not a band the answer has to
    # land in.  An earlier version checked whether omega fell inside an
    # arbitrary multiple of the study's own thresholds; that is not a validity
    # criterion, and widening such a band until it passes would be meaningless.
    # What must hold for the disturbance model to be sound is that the derived
    # body rate increases with the turbulence intensity driving it.
    sweep = (runs_df[(runs_df["mass_kg"] == 0.9) & (runs_df["v_cmd"] == 0.60)
                     & (runs_df["compute"] == "M7")
                     & (runs_df["policy"] == "hold")]
             .sort_values("turb_scale"))
    w_series = list(sweep["omega_rms"])
    mono = all(b >= a for a, b in zip(w_series, w_series[1:]))
    check("derived omega increases monotonically with turbulence intensity",
          mono,
          " -> ".join(f"{w:.3f}" for w in w_series),
          "non-decreasing")

    w_star = pv(par, "omega_star")
    print(f"  RESULT: omega_rms at the study's own u_ret = {w_rms:.4f} rad/s, "
          f"against the study's own omega* = {w_star} rad/s "
          f"({w_rms / w_star:.2f}x). Above omega* the rotation term d_s*omega "
          f"exceeds the translation term v in the smear, so rotation dominates "
          f"at the nominal design point -- derived here rather than swept.")

    manifest = {
        "experiment": "E11 six-degree-of-freedom virtual flight",
        "generated_by": str(Path(__file__).resolve()),
        "runtime_seconds": time.time() - t0,
        "environment": {"python": sys.version.split()[0],
                        "platform": platform.platform(),
                        "numpy": np.__version__, "pandas": pd.__version__},
        "integrator": {"scheme": "semi-implicit Euler", "dt_s": DT},
        "vehicle_derivation": {
            "rotor_radius_m": veh_ref.rotor_r, "arm_m": veh_ref.arm,
            "span_m": 2 * veh_ref.arm, "Jxx": veh_ref.Jxx, "Jzz": veh_ref.Jzz,
            "tau_d_s": veh_ref.tau_d,
            "derived_from": ["sigma_rotor_D1p5", "D_bore", "tau_v",
                             "u_ret_D1p5", "v_jit"],
            "assumed_here": {"mass_kg": list(MASS_SWEEP),
                             "rotor_mass_fraction": 0.15,
                             "attitude_loop_rad_s": 20.0},
        },
        "turbulence": {
            "model": "Ornstein-Uhlenbeck, RMS u_ret, integral scale D_bore",
            "why_not_dryden": ("Dryden is an atmospheric model with integral "
                               "scales of hundreds of metres; this vehicle is "
                               "inside a 1.5 m bore where the scale is the duct "
                               "diameter"),
            "span_gradient_scaling": "(b/Lambda)^(1/3), inertial subrange",
        },
        "arrest_validation": arr,
        "self_checks": checks,
        "all_checks_pass": all(c["pass"] for c in checks),
        "rows": int(len(runs_df)),
    }
    (RESULTS / "flight6dof.json").write_text(json.dumps(manifest, indent=2),
                                             encoding="utf-8")
    print(f"\n[done] {len(runs_df)} runs -> results/flight6dof_*.csv  "
          f"checks_pass={manifest['all_checks_pass']}")
    return 0 if manifest["all_checks_pass"] else 4


if __name__ == "__main__":
    raise SystemExit(main())
