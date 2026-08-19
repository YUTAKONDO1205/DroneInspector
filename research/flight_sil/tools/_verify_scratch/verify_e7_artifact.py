#!/usr/bin/env python
# -*- coding: utf-8 -*-
r"""
ADVERSARIAL RE-DERIVATION of E7 -- part C: diff the COMMITTED artifact against the
numbers parts A and B derived independently, and audit its self-checks for the
classic ways a "pass" can be vacuous.

Reads:
  _analysis_and_design/results/sram_frontier.csv / .json   (the artifact)
  _flight_sil/tools/_verify_scratch/verify_e7_arena.json   (my part-A numbers)
  _analysis_and_design/results/deployment_inference.json   (published E3)

Run:
  .venv-tf\Scripts\python.exe verify_e7_artifact.py
"""

from __future__ import annotations

import hashlib
import json
from pathlib import Path

import numpy as np
import pandas as pd

RESULTS = Path(r"C:\Users\PC_User\IEEE_ISR_SIAS_2026_Research_Package"
               r"\_analysis_and_design\results")
OUT = Path(__file__).resolve().parent
BUDGET = 1_572_864
QUANTS = ("float32", "float16", "dynamic_range_int8", "full_int8")
RES = (160, 128, 96, 64)

FAILS: list[str] = []
CHECKS: list[dict] = []


def check(name, ok, actual, expected=None, note=""):
    CHECKS.append({"check": name, "pass": bool(ok), "actual": actual,
                   "expected": expected, "note": note})
    print(f"  [{'PASS' if ok else 'FAIL'}] {name}: actual={actual!r}"
          + (f" expected={expected!r}" if expected is not None else "")
          + (f"  ({note})" if note else ""))
    if not ok:
        FAILS.append(name)
    return bool(ok)


def main() -> int:
    csvp, jsonp = RESULTS / "sram_frontier.csv", RESULTS / "sram_frontier.json"
    print("=" * 100)
    print("ADVERSARIAL RE-DERIVATION OF E7 -- part C: the committed artifact")
    print("=" * 100)

    print("\n[C0] existence, non-emptiness, row count")
    for p in (csvp, jsonp):
        check(f"exists_{p.name}", p.is_file() and p.stat().st_size > 0,
              {"exists": p.is_file(), "bytes": p.stat().st_size if p.is_file() else 0},
              "> 0 bytes")
    df = pd.read_csv(csvp)
    man = json.loads(jsonp.read_text(encoding="utf-8"))
    check("csv_rows_16", len(df) == 16, len(df), 16)
    check("csv_no_nan", int(df.isna().sum().sum()) == 0,
          {"nan_cells": int(df.isna().sum().sum()),
           "cols_with_nan": [c for c in df.columns if df[c].isna().any()]}, 0)
    check("manifest_csv_rows_agrees", man["outputs"]["csv_rows"] == len(df),
          (man["outputs"]["csv_rows"], len(df)), "equal")
    check("manifest_csv_sha256_matches_file_on_disk",
          man["outputs"]["csv_sha256"] == hashlib.sha256(csvp.read_bytes()).hexdigest(),
          {"manifest": man["outputs"]["csv_sha256"][:16] + "...",
           "on_disk": hashlib.sha256(csvp.read_bytes()).hexdigest()[:16] + "..."},
          "equal")
    check("manifest_status_OK", man.get("status") == "OK", man.get("status"), "OK")
    check("manifest_all_self_checks_pass", man.get("all_self_checks_pass") is True,
          man.get("all_self_checks_pass"), True)
    check("manifest_rows_mirror_csv_rowcount", len(man["rows"]) == len(df),
          (len(man["rows"]), len(df)), "equal")
    check("full_run_flag_true_and_9000_observations",
          man["observations"]["full_run"] is True and man["observations"]["n"] == 9000,
          man["observations"], {"full_run": True, "n": 9000})
    check("config_set_is_the_16_expected",
          set(df["config"]) == {f"{q}@{r}" for q in QUANTS for r in RES},
          len(set(df["config"])), 16)

    print("\n[C1] every byte column diffed against my INDEPENDENT part-A derivation")
    mine = json.loads((OUT / "verify_e7_arena.json").read_text(encoding="utf-8"))
    mc = mine["configs"]
    bad = []
    for _, r in df.iterrows():
        k = r["config"]
        m = mc[k]
        for col, ref, label in (
            ("tflite_bytes", m["file_bytes"], "file"),
            ("weight_bytes", m["weight_bytes_structural"], "weights"),
            ("dequant_const_bytes", m["dequant_const_bytes"], "dequant"),
            ("arena_peak_bytes", m["arena_peak_M1_intervals"], "arena"),
            ("arena_naive_sum_bytes", m["arena_naive_sum"], "naive"),
            ("input_tensor_bytes", m["input_bytes"], "input"),
            ("graph_ops", m["n_ops"], "ops"),
            ("graph_tensors", m["n_tensors"], "tensors"),
        ):
            if int(r[col]) != int(ref):
                bad.append((k, col, int(r[col]), int(ref)))
        if r["tflite_sha256"] != m["sha256"]:
            bad.append((k, "tflite_sha256", r["tflite_sha256"][:12], m["sha256"][:12]))
    check("all_byte_columns_match_independent_derivation", not bad,
          {"n_mismatches": len(bad), "mismatches": bad[:10]}, 0,
          "16 configs x 9 fields = 144 comparisons")

    print("\n[C2] derived columns recomputed from the primitive columns")
    tot = df["weight_bytes"] + df["arena_peak_bytes"]
    check("total_bytes_is_weight_plus_arena",
          bool((df["total_bytes"] == tot).all()),
          int((df["total_bytes"] != tot).sum()), 0)
    over = df["total_bytes"] / BUDGET
    check("total_over_budget_recomputed",
          float(np.abs(df["total_over_budget"] - over).max()) < 1e-9,
          float(np.abs(df["total_over_budget"] - over).max()), "< 1e-9")
    check("fits_is_total_le_budget",
          bool((df["fits"] == (df["total_bytes"] <= BUDGET)).all()),
          int((df["fits"] != (df["total_bytes"] <= BUDGET)).sum()), 0)
    totp = df["weight_bytes"] + df["dequant_const_bytes"] + df["arena_peak_bytes_persist_dequant"]
    check("total_bytes_persist_dequant_recomputed",
          bool((df["total_bytes_persist_dequant"] == totp).all()),
          int((df["total_bytes_persist_dequant"] != totp).sum()), 0)
    check("weight_over_budget_recomputed",
          float(np.abs(df["weight_over_budget"] - df["weight_bytes"] / BUDGET).max()) < 1e-9,
          float(np.abs(df["weight_over_budget"] - df["weight_bytes"] / BUDGET).max()),
          "< 1e-9")
    check("arena_over_budget_recomputed",
          float(np.abs(df["arena_over_budget"] - df["arena_peak_bytes"] / BUDGET).max()) < 1e-9,
          float(np.abs(df["arena_over_budget"] - df["arena_peak_bytes"] / BUDGET).max()),
          "< 1e-9")

    print("\n[C3] constant-vs-varying discipline")
    for q in QUANTS:
        s = df[df.quantization == q]
        check(f"weight_bytes_fixed_within_{q}", s["weight_bytes"].nunique() == 1,
              sorted(set(s["weight_bytes"])), "1 value")
        check(f"arena_varies_within_{q}", s["arena_peak_bytes"].nunique() == 4,
              sorted(set(s["arena_peak_bytes"])), "4 values")
    for r in RES:
        s = df[df.resolution == r]
        check(f"shift_res_identical_within_R{r}",
              s["shift_res_median"].nunique() == 1 and s["shift_res_max"].nunique() == 1,
              {"median_vals": sorted(set(s["shift_res_median"])),
               "max_vals": sorted(set(s["shift_res_max"]))},
              "1 value each (resolution shift is a per-resolution quantity)")
    check("n_obs_is_9000_on_every_row", set(df["n_obs"]) == {9000},
          sorted(set(df["n_obs"])), {9000})

    # float32@R must have ZERO quantization shift by construction (it IS the ref)
    z = df[(df.quantization == "float32")]["shift_quant_max"]
    check("float32_rows_have_zero_quantization_shift", bool((z == 0).all()),
          sorted(set(z)), [0.0],
          "float32@R is the reference for the quantization shift -- must be exactly 0")
    # ...and that is a self-comparison, so it must NOT be the evidence of anything;
    # verify the OTHER quantizations have non-zero shift so the column is informative
    nz = df[(df.quantization != "float32")]["shift_quant_max"]
    check("non_float32_rows_have_nonzero_quantization_shift", bool((nz > 0).all()),
          {"min": float(nz.min()), "max": float(nz.max())}, "> 0")
    # float32@160 vs frozen Keras@160: total shift must be ~0 but NOT exactly 0
    r160 = df[df.config == "float32@160"].iloc[0]
    check("float32_at_160_total_shift_is_tiny_but_not_identically_zero",
          0 < float(r160["shift_total_max"]) < 1e-4,
          {"shift_total_max": float(r160["shift_total_max"]),
           "shift_total_median": float(r160["shift_total_median"])},
          "0 < x < 1e-4 (TFLite float32 vs Keras float32 must differ slightly)")

    print("\n[C4] binding_term / verdict must reflect BOTH terms")
    exp_term = []
    for _, r in df.iterrows():
        w, a, t = r["weight_bytes"] > BUDGET, r["arena_peak_bytes"] > BUDGET, r["total_bytes"] > BUDGET
        exp_term.append("weights+activations" if (w and a) else "weights" if w
                        else "activations" if a else "sum_only" if t else "none")
    df["_exp"] = exp_term
    check("binding_term_matches_its_own_definition",
          bool((df["binding_term"] == df["_exp"]).all()),
          {"mismatches": df.loc[df.binding_term != df._exp,
                                ["config", "binding_term", "_exp"]].to_dict("records")},
          0)
    check("binding_term_is_not_constant", df["binding_term"].nunique() > 1,
          df["binding_term"].value_counts().to_dict(), "> 1 distinct value")
    b = man["binding_constraint"]
    check("verdict_says_BOTH", b["verdict"].strip().upper().startswith("BOTH"),
          b["verdict"][:90] + "...", "starts with BOTH")
    check("n_arena_over_is_8", b["n_configs_whose_arena_alone_exceeds_budget"] == 8,
          b["n_configs_whose_arena_alone_exceeds_budget"], 8)
    check("n_weight_over_is_16", b["n_configs_whose_weight_term_alone_exceeds_budget"] == 16,
          b["n_configs_whose_weight_term_alone_exceeds_budget"], 16)
    check("zero_configs_fit", b["n_configs_fitting_lower_bound"] == 0
          and b["configs_fitting_lower_bound"] == [],
          {"n": b["n_configs_fitting_lower_bound"],
           "list": b["configs_fitting_lower_bound"]}, 0)
    check("smallest_total_matches_my_derivation",
          b["smallest_total_config"] == "full_int8@64"
          and b["smallest_total_bytes"] == mine["totals"]["full_int8@64"] == 2_382_159,
          {"config": b["smallest_total_config"], "bytes": b["smallest_total_bytes"],
           "mine": mine["totals"]["full_int8@64"],
           "over": round(b["smallest_total_over_budget"], 6)},
          {"config": "full_int8@64", "bytes": 2_382_159})
    check("arena_alone_over_budget_set_matches_mine",
          sorted(b.get("configs_whose_arena_alone_exceeds_budget", []))
          == sorted(mine["arena_alone_over_budget"]),
          {"artifact": sorted(b.get("configs_whose_arena_alone_exceeds_budget", [])),
           "mine": sorted(mine["arena_alone_over_budget"])}, "equal")

    print("\n[C5] E3 overlap inside the artifact")
    depj = json.loads((RESULTS / "deployment_inference.json").read_text(encoding="utf-8"))
    sa = man["shipped_artifact_reference"]
    check("artifact_records_shipped_bytes_2508992",
          sa["measurement"]["tflite_bytes"] == 2_508_992,
          sa["measurement"]["tflite_bytes"], 2_508_992)
    check("artifact_shipped_sha_matches_E3",
          man["inputs"]["shipped_tflite"]["sha256"] == depj["tflite_sha256"],
          {"artifact": man["inputs"]["shipped_tflite"]["sha256"][:16] + "...",
           "E3": depj["tflite_sha256"][:16] + "..."}, "equal")
    cmp_ = sa["our_dynamic_range_int8_at_160_vs_shipped"]
    check("shipped_cross_check_selection_is_non_empty", cmp_["n"] > 0, cmp_, "n > 0")
    check("shipped_cross_check_max_is_zero", cmp_["max"] == 0.0, cmp_["max"], 0.0)
    # E7's dr_int8@160 arm must reproduce E3's published Keras-vs-shipped gap
    dr = df[df.config == "dynamic_range_int8@160"].iloc[0]
    for k, col in (("median", "shift_total_median"), ("max", "shift_total_max")):
        pub, got = depj["score_gap"][k], float(dr[col])
        check(f"dr_int8_160_reproduces_E3_score_gap_{k}", abs(got - pub) < 1e-6,
              {"E7": got, "E3": pub, "delta": got - pub}, "|delta| < 1e-6")
    for delta, tag in ((0.30, "d030"), (0.50, "d050")):
        pub = depj["decisions"][f"delta_{delta:.2f}"]
        for e7col, e3key in ((f"class_changed_{tag}", "class_flips"),
                             (f"margin_changed_{tag}", "margin_flips"),
                             (f"fused_changed_{tag}", "fused_flips")):
            check(f"dr_int8_160_reproduces_E3_{e3key}_d{delta:.2f}",
                  int(dr[e7col]) == pub[e3key], {"E7": int(dr[e7col]), "E3": pub[e3key]},
                  pub[e3key])

    print("\n[C6] self-check audit: vacuous passes?")
    sc = man["self_checks"]
    print(f"  {len(sc)} self-checks recorded, {sum(1 for c in sc if c['pass'])} pass")
    names = [c["check"] for c in sc]
    dupes = {n: names.count(n) for n in set(names) if names.count(n) > 1}
    check("no_duplicate_selfcheck_names_hiding_a_result", not dupes, dupes, {},
          "duplicated names would let one instance mask another")
    tol_free = [c["check"] for c in sc
                if isinstance(c["actual"], (int, float))
                and not isinstance(c["actual"], bool)
                and c["actual"] == 0 and c["pass"]]
    print(f"  checks that passed with actual==0 (candidates for tautology): {tol_free}")
    check("rebuild_equivalence_selfcheck_present_and_zero",
          any(c["check"] == "rebuild_equivalence_at_160" and c["pass"]
              and float(c["actual"]) == 0.0 for c in sc),
          [c for c in sc if c["check"] == "rebuild_equivalence_at_160"], "present, 0.0")
    check("uid_set_equality_selfcheck_ran_on_the_full_run",
          any(c["check"] == "uid_set_equals_joint_table" and c["pass"] for c in sc),
          [c["actual"] for c in sc if c["check"] == "uid_set_equals_joint_table"],
          "present")
    bl = b.get("budget_line")
    check("budget_line_present_on_the_full_run", bl is not None,
          "present" if bl else None, "present")
    if bl:
        print(f"  budget line: a={bl['a_intercept_bytes']:,.1f}B "
              f"b={bl['b_bytes_per_param']:.6f}B/param")
        print(f"    max params (weight term alone) = "
              f"{bl['max_params_weight_term_alone']:,.0f} "
              f"({bl['max_params_weight_term_alone_ratio_to_current']:.4f}x of "
              f"{b['current_params']:,}) implied alpha ~ "
              f"{bl['implied_alpha_weight_term_alone']}")
        print(f"    max params (weight+arena)      = "
              f"{bl['max_params_weight_plus_arena']:,.0f} implied alpha ~ "
              f"{bl['implied_alpha_weight_plus_arena']}")
        pts = bl["measured_points"]
        check("budget_line_fitted_on_more_than_two_points", len(pts) >= 3, len(pts),
              ">= 3")
        xs = np.array([v["params"] for v in pts.values()], float)
        ys = np.array([v["weight_bytes"] for v in pts.values()], float)
        bb, aa = np.polyfit(xs, ys, 1)
        check("budget_line_coefficients_recomputed",
              abs(bb - bl["b_bytes_per_param"]) < 1e-6
              and abs(aa - bl["a_intercept_bytes"]) < 1e-3,
              {"b_mine": float(bb), "b_artifact": bl["b_bytes_per_param"],
               "a_mine": float(aa), "a_artifact": bl["a_intercept_bytes"]}, "equal")
        pred = (BUDGET - aa) / bb
        check("max_params_weight_term_alone_recomputed",
              abs(pred - bl["max_params_weight_term_alone"]) < 1.0,
              {"mine": float(pred),
               "artifact": bl["max_params_weight_term_alone"]}, "|delta| < 1")
        check("implied_alpha_is_below_1_ie_the_model_must_shrink",
              bl["implied_alpha_weight_term_alone"] is not None
              and bl["implied_alpha_weight_term_alone"] < 1.0,
              bl["implied_alpha_weight_term_alone"], "< 1.0")
        probe = b["width_multiplier_probe"]
        check("width_probe_has_16_rows", len(probe) == 16, len(probe), 16)
        fitting = [f"alpha={p['alpha']}@{p['resolution']}" for p in probe if p["fits"]]
        print(f"  width-probe configurations that FIT: {fitting or 'NONE'}")
        check("width_probe_reports_at_least_one_fitting_alpha", len(fitting) > 0,
              fitting, "non-empty")

    print("\n[C7] headline table")
    print(f"{'config':24s} {'weights':>10s} {'arena':>11s} {'total':>11s} "
          f"{'/1.5MiB':>8s} {'fits':>5s} {'binding':>20s} {'|ds|med':>10s} "
          f"{'|ds|max':>8s} {'d.30cls':>7s} {'d.50cls':>7s}")
    for _, r in df.iterrows():
        print(f"{r['config']:24s} {r['weight_bytes']:>10,} {r['arena_peak_bytes']:>11,} "
              f"{r['total_bytes']:>11,} {r['total_over_budget']:>8.3f} "
              f"{('YES' if r['fits'] else 'no'):>5s} {r['binding_term']:>20s} "
              f"{r['shift_total_median']:>10.3e} {r['shift_total_max']:>8.4f} "
              f"{r['class_changed_d030']:>7d} {r['class_changed_d050']:>7d}")

    (OUT / "verify_e7_artifact.json").write_text(
        json.dumps({"checks": CHECKS, "n_fail": len(FAILS), "fails": FAILS},
                   indent=2, default=str), encoding="utf-8")
    print("\n" + "=" * 100)
    print(f"checks: {sum(1 for c in CHECKS if c['pass'])}/{len(CHECKS)} pass")
    if FAILS:
        print("FAILED: " + ", ".join(FAILS))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
