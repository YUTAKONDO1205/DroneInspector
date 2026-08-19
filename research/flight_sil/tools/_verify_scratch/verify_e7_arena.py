#!/usr/bin/env python
# -*- coding: utf-8 -*-
r"""
ADVERSARIAL RE-DERIVATION of E7 (SRAM budget frontier) -- part A: graph byte accounting.

This does NOT import sram_frontier.py.  Every quantity is recomputed from the
.tflite flatbuffers on disk with an independently written algorithm, so that
agreement with E7's log is evidence and not tautology.

Independence measures taken deliberately:
  * constants are classified BEHAVIOURALLY (get_tensor() succeeds on an
    un-allocated interpreter) instead of structurally (no producing op).  Both
    classifications are computed and compared against each other.
  * the liveness peak is computed THREE ways:
      M1  interval table + explicit membership test per op boundary
      M2  brute force: for each op boundary k, rescan every op to decide
          liveness from scratch (no interval table at all)
      M3  sweep line over (+size at first use, -size after last use) events
    All three must agree exactly.
  * two order-independent bounds are asserted:
      peak >= largest single arena tensor      (something must be resident)
      peak <= naive sum of all arena tensors   (no-reuse upper bound)
  * the op schedule of the SMALLEST configuration is dumped in full with the
    live set at the peak, so the peak can be checked by hand.

Run:
  .venv-tf\Scripts\python.exe verify_e7_arena.py
"""

from __future__ import annotations

import hashlib
import json
import os
import sys
from pathlib import Path

os.environ.setdefault("TF_CPP_MIN_LOG_LEVEL", "3")

import numpy as np
import tensorflow as tf

MODELS = Path(r"C:\Users\PC_User\AppData\Local\Temp\claude"
              r"\c--Users-PC-User-IEEE-ISR-SIAS-2026-Research-Package"
              r"\826a7efb-3474-4047-9132-c0403d77e57b\scratchpad\e7_cache\models")
SHIPPED = Path(r"C:\Users\PC_User\DroneInspector\crack_classifier_mobilenetv2.tflite")
SHIPPED_EXPECTED_BYTES = 2_508_992          # stated in the task; verified below
OUT = Path(__file__).resolve().parent

BUDGET = 1_572_864                          # 1.5 MiB
QUANTS = ("float32", "float16", "dynamic_range_int8", "full_int8")
RES = (160, 128, 96, 64)

# What E7's log (e7_mine.log / e7_full.log) printed.  Transcribed here ONLY so the
# script can diff its own numbers against them and fail loudly on a mismatch.
LOG_CLAIM = {
    # (quant, res): (file_bytes, weight_bytes, dequant_bytes, arena_bytes)
    ("float32", 160): (8_870_484, 8_832_408, 0, 3_072_000),
    ("float16", 160): (4_466_688, 4_416_208, 8_832_400, 11_890_884),
    ("dynamic_range_int8", 160): (2_508_728, 2_266_872, 0, 3_072_000),
    ("full_int8", 160): (2_711_712, 2_259_279, 0, 768_000),
    ("float32", 128): (8_870_484, 8_832_408, 0, 1_966_080),
    ("float16", 128): (4_466_688, 4_416_208, 8_832_400, 10_784_964),
    ("dynamic_range_int8", 128): (2_508_728, 2_266_872, 0, 1_966_080),
    ("full_int8", 128): (2_711_712, 2_259_279, 0, 491_520),
    ("float32", 96): (8_870_252, 8_832_408, 0, 1_105_920),
    ("float16", 96): (4_466_456, 4_416_208, 8_832_400, 9_924_804),
    ("dynamic_range_int8", 96): (2_508_496, 2_266_872, 0, 1_105_920),
    ("full_int8", 96): (2_711_504, 2_259_279, 0, 276_480),
    ("float32", 64): (8_870_252, 8_832_408, 0, 491_520),
    ("float16", 64): (4_466_456, 4_416_208, 8_832_400, 9_310_404),
    ("dynamic_range_int8", 64): (2_508_496, 2_266_872, 0, 491_520),
    ("full_int8", 64): (2_711_504, 2_259_279, 0, 122_880),
}

FAILS: list[str] = []
CHECKS: list[dict] = []


def check(name: str, ok: bool, actual, expected=None, note: str = "") -> bool:
    CHECKS.append({"check": name, "pass": bool(ok), "actual": actual,
                   "expected": expected, "note": note})
    tag = "PASS" if ok else "FAIL"
    print(f"  [{tag}] {name}: actual={actual!r}"
          + (f" expected={expected!r}" if expected is not None else "")
          + (f"  ({note})" if note else ""))
    if not ok:
        FAILS.append(name)
    return bool(ok)


def nbytes(det: dict) -> int:
    shp = np.asarray(det["shape"], dtype=np.int64)
    n = int(np.prod(shp)) if shp.size else 1
    return int(np.dtype(det["dtype"]).itemsize) * n


def analyse(blob: bytes, dump: bool = False) -> dict:
    """Independent byte accounting + 3-way liveness peak for one .tflite blob."""
    it = tf.lite.Interpreter(model_content=blob)      # NOT allocated, on purpose
    det = {int(d["index"]): d for d in it.get_tensor_details()}
    ops = it._get_ops_details()
    n_ops = len(ops)
    size = {i: nbytes(det[i]) for i in det}

    m_in = [int(d["index"]) for d in it.get_input_details()]
    m_out = [int(d["index"]) for d in it.get_output_details()]

    # ---- classification A: behavioural (does get_tensor work pre-allocation?) --
    behav_const = set()
    for i in sorted(det):
        try:
            it.get_tensor(i)
            behav_const.add(i)
        except Exception:
            pass

    # ---- classification B: structural (no producing op, not a model input) -----
    producer: dict[int, int] = {}
    for op in ops:
        for t in op["outputs"]:
            producer[int(t)] = int(op["index"])
    struct_const = {i for i in det if i not in producer and i not in m_in}

    # ---- transitive constant closure (float16 DEQUANTIZE of weight constants) --
    persistent = set(struct_const)
    changed = True
    while changed:
        changed = False
        for op in ops:
            ins = [int(t) for t in op["inputs"] if int(t) >= 0]
            outs = [int(t) for t in op["outputs"]]
            if ins and all(t in persistent for t in ins) and \
                    not all(t in persistent for t in outs):
                persistent.update(outs)
                changed = True
    derived_const = sorted(persistent - struct_const)

    # ---- arena set: everything not a file constant, plus model input ----------
    arena = (set(det) - struct_const) | set(m_in)

    # first / last use over the op order
    first: dict[int, int] = {}
    last: dict[int, int] = {}
    for op in ops:
        k = int(op["index"])
        for t in list(op["inputs"]) + list(op["outputs"]):
            t = int(t)
            if t in arena:
                first[t] = min(first.get(t, k), k)
                last[t] = max(last.get(t, k), k)
    for t in arena:
        first.setdefault(t, 0)
        last.setdefault(t, 0)
        if t in m_in:
            first[t] = 0
        if t in m_out:
            last[t] = n_ops - 1

    # ---- M1: interval table, membership test per boundary ---------------------
    peak1, at1 = 0, -1
    for k in range(n_ops):
        s = sum(size[t] for t in arena if first[t] <= k <= last[t])
        if s > peak1:
            peak1, at1 = s, k

    # ---- M2: brute force, rebuild liveness from the op list for every k ------
    def live_bruteforce(k: int) -> set[int]:
        live = set()
        for t in arena:
            uses = [int(op["index"]) for op in ops
                    if t in [int(x) for x in op["inputs"]]
                    or t in [int(x) for x in op["outputs"]]]
            if t in m_in:
                uses.append(0)
            if t in m_out:
                uses.append(n_ops - 1)
            if not uses:
                uses = [0]
            if min(uses) <= k <= max(uses):
                live.add(t)
        return live

    peak2, at2 = 0, -1
    live_at_peak: set[int] = set()
    for k in range(n_ops):
        lv = live_bruteforce(k)
        s = sum(size[t] for t in lv)
        if s > peak2:
            peak2, at2, live_at_peak = s, k, lv

    # ---- M3: sweep line over allocate/free events ----------------------------
    delta = [0] * (n_ops + 1)
    for t in arena:
        delta[first[t]] += size[t]
        delta[last[t] + 1] -= size[t]
    run, peak3, at3 = 0, 0, -1
    for k in range(n_ops):
        run += delta[k]
        if run > peak3:
            peak3, at3 = run, k

    naive = sum(size[t] for t in arena)
    largest = max(size[t] for t in arena)

    if dump:
        print("\n    ---- op schedule dump (independent) ----")
        for op in ops:
            k = int(op["index"])
            ins = [int(t) for t in op["inputs"] if int(t) >= 0]
            outs = [int(t) for t in op["outputs"]]
            ia = [f"{t}({size[t]}B)" for t in ins if t in arena]
            oa = [f"{t}({size[t]}B)" for t in outs if t in arena]
            live_k = sum(size[t] for t in arena if first[t] <= k <= last[t])
            print(f"      op{k:3d} {op['op_name']:20s} arena_in={ia} "
                  f"arena_out={oa} live={live_k:,}B")
        print(f"    ---- live set at peak boundary op{at2} ----")
        for t in sorted(live_at_peak, key=lambda x: -size[x]):
            print(f"      t{t:4d} {str(list(det[t]['shape'])):22s} "
                  f"{np.dtype(det[t]['dtype']).name:8s} {size[t]:>10,}B "
                  f"[{first[t]}..{last[t]}]"
                  + ("  <-- MODEL INPUT" if t in m_in else "")
                  + ("  <-- MODEL OUTPUT" if t in m_out else ""))
        print(f"    sum = {sum(size[t] for t in live_at_peak):,}B")

    return {
        "file_bytes": len(blob),
        "sha256": hashlib.sha256(blob).hexdigest(),
        "n_tensors": len(det),
        "n_ops": n_ops,
        "weight_bytes_structural": sum(size[i] for i in struct_const),
        "weight_bytes_behavioural": sum(size[i] for i in behav_const),
        "n_struct_const": len(struct_const),
        "n_behav_const": len(behav_const),
        "classifications_agree": behav_const == struct_const,
        "n_derived_const": len(derived_const),
        "dequant_const_bytes": sum(size[i] for i in derived_const),
        "arena_peak_M1_intervals": peak1, "peak_at_M1": at1,
        "arena_peak_M2_bruteforce": peak2, "peak_at_M2": at2,
        "arena_peak_M3_sweepline": peak3, "peak_at_M3": at3,
        "arena_naive_sum": naive,
        "largest_single_arena_tensor": largest,
        "input_bytes": sum(size[i] for i in m_in),
        "peak_op_name": str(ops[at2]["op_name"]) if at2 >= 0 else "",
    }


def main() -> int:
    print("=" * 100)
    print("ADVERSARIAL RE-DERIVATION OF E7 -- part A: graph byte accounting")
    print(f"tensorflow {tf.__version__}  numpy {np.__version__}")
    print(f"models dir : {MODELS}")
    print(f"budget     : {BUDGET:,} bytes (1.5 MiB)")
    print("=" * 100)

    if not MODELS.is_dir():
        print(f"FATAL: model dir missing: {MODELS}")
        return 1

    print("\n[A0] shipped artifact identity")
    ship_bytes = SHIPPED.read_bytes()
    check("shipped_file_size_is_2508992", len(ship_bytes) == SHIPPED_EXPECTED_BYTES,
          len(ship_bytes), SHIPPED_EXPECTED_BYTES)
    check("shipped_sha256_matches_deployment_inference_json",
          hashlib.sha256(ship_bytes).hexdigest()
          == "7b1755d363eeb12d2cfcc5bf03a4ff5e7345ed454bb6d37000fe50affa6f4be3",
          hashlib.sha256(ship_bytes).hexdigest()[:16] + "...",
          "7b1755d363eeb12d..." )

    results: dict[tuple[str, int], dict] = {}
    print("\n[A1] re-derive every configuration from its .tflite on disk")
    for res in RES:
        for q in QUANTS:
            p = MODELS / f"{q}_{res}.tflite"
            if not p.is_file():
                check(f"model_present_{q}@{res}", False, "MISSING", str(p))
                continue
            r = analyse(p.read_bytes(), dump=False)
            results[(q, res)] = r
            fb, wb, db, ab = LOG_CLAIM[(q, res)]
            ok = (r["file_bytes"] == fb and r["weight_bytes_structural"] == wb
                  and r["dequant_const_bytes"] == db
                  and r["arena_peak_M1_intervals"] == ab)
            print(f"  {q:20s} R={res:3d} file={r['file_bytes']:>9,} "
                  f"weights={r['weight_bytes_structural']:>9,} "
                  f"dequant={r['dequant_const_bytes']:>9,} "
                  f"arena={r['arena_peak_M1_intervals']:>10,} "
                  f"(M2={r['arena_peak_M2_bruteforce']:,} "
                  f"M3={r['arena_peak_M3_sweepline']:,}) "
                  f"naive={r['arena_naive_sum']:>10,} "
                  f"{'== log' if ok else '!! DIFFERS FROM LOG'}")
            check(f"matches_log_{q}@{res}", ok,
                  (r["file_bytes"], r["weight_bytes_structural"],
                   r["dequant_const_bytes"], r["arena_peak_M1_intervals"]),
                  (fb, wb, db, ab))

    print("\n[A2] the three liveness methods must agree exactly")
    for k, r in results.items():
        check(f"three_methods_agree_{k[0]}@{k[1]}",
              r["arena_peak_M1_intervals"] == r["arena_peak_M2_bruteforce"]
              == r["arena_peak_M3_sweepline"],
              (r["arena_peak_M1_intervals"], r["arena_peak_M2_bruteforce"],
               r["arena_peak_M3_sweepline"]), "all equal")

    print("\n[A3] order-independent bounds:  largest_single <= peak <= naive_sum")
    for k, r in results.items():
        lo, pk, hi = (r["largest_single_arena_tensor"],
                      r["arena_peak_M1_intervals"], r["arena_naive_sum"])
        check(f"bounds_{k[0]}@{k[1]}", lo <= pk <= hi, (lo, pk, hi),
              "largest <= peak <= naive")

    print("\n[A4] behavioural vs structural constant classification")
    for k, r in results.items():
        check(f"const_classification_agrees_{k[0]}@{k[1]}", r["classifications_agree"],
              (r["n_behav_const"], r["n_struct_const"],
               r["weight_bytes_behavioural"], r["weight_bytes_structural"]),
              "behavioural set == structural set")

    print("\n[A5] weight term must be resolution-independent (same weights reused)")
    for q in QUANTS:
        vals = sorted({results[(q, r)]["weight_bytes_structural"] for r in RES
                       if (q, r) in results})
        check(f"weight_bytes_constant_over_resolution_{q}", len(vals) == 1, vals,
              "exactly one value")

    print("\n[A6] arena term must vary with resolution, and scale as R^2")
    for q in QUANTS:
        vals = {r: results[(q, r)]["arena_peak_M1_intervals"] for r in RES
                if (q, r) in results}
        check(f"arena_varies_with_resolution_{q}", len(set(vals.values())) == len(vals),
              vals, "4 distinct values")
        if q in ("float32", "dynamic_range_int8", "full_int8"):
            base = vals[160]
            pred = {r: base * (r * r) / (160 * 160) for r in RES}
            exact = all(abs(vals[r] - pred[r]) < 1e-9 for r in RES)
            check(f"arena_scales_exactly_as_R2_{q}", exact,
                  {r: (vals[r], pred[r]) for r in RES}, "arena(R) = arena(160)*R^2/160^2")

    print("\n[A7] hand check of the SMALLEST configuration (full_int8 @ 64)")
    smallest = analyse((MODELS / "full_int8_64.tflite").read_bytes(), dump=True)
    check("smallest_peak_equals_log_122880",
          smallest["arena_peak_M1_intervals"] == 122_880,
          smallest["arena_peak_M1_intervals"], 122_880)
    check("smallest_peak_ge_largest_single_tensor",
          smallest["arena_peak_M1_intervals"] >= smallest["largest_single_arena_tensor"],
          (smallest["arena_peak_M1_intervals"], smallest["largest_single_arena_tensor"]),
          "peak >= largest single")
    check("smallest_peak_le_naive_sum",
          smallest["arena_peak_M1_intervals"] <= smallest["arena_naive_sum"],
          (smallest["arena_peak_M1_intervals"], smallest["arena_naive_sum"]),
          "peak <= naive sum")

    print("\n[A8] shipped artifact vs our dynamic_range_int8 @ 160 (graph level)")
    ship = analyse(ship_bytes)
    ours = results[("dynamic_range_int8", 160)]
    print(f"  shipped : file={ship['file_bytes']:,}B weights={ship['weight_bytes_structural']:,}B "
          f"arena={ship['arena_peak_M1_intervals']:,}B ops={ship['n_ops']} tensors={ship['n_tensors']}")
    print(f"  ours    : file={ours['file_bytes']:,}B weights={ours['weight_bytes_structural']:,}B "
          f"arena={ours['arena_peak_M1_intervals']:,}B ops={ours['n_ops']} tensors={ours['n_tensors']}")
    check("shipped_and_ours_have_identical_weight_bytes",
          ship["weight_bytes_structural"] == ours["weight_bytes_structural"],
          (ship["weight_bytes_structural"], ours["weight_bytes_structural"]), "equal")
    check("shipped_and_ours_have_identical_arena_peak",
          ship["arena_peak_M1_intervals"] == ours["arena_peak_M1_intervals"],
          (ship["arena_peak_M1_intervals"], ours["arena_peak_M1_intervals"]), "equal")
    check("shipped_and_ours_have_identical_op_and_tensor_counts",
          (ship["n_ops"], ship["n_tensors"]) == (ours["n_ops"], ours["n_tensors"]),
          ((ship["n_ops"], ship["n_tensors"]), (ours["n_ops"], ours["n_tensors"])), "equal")
    print(f"  file-size difference shipped-ours = "
          f"{ship['file_bytes'] - ours['file_bytes']:,} bytes "
          f"(sha differs: {ship['sha256'][:12]} vs {ours['sha256'][:12]})")

    print("\n[A9] binding-constraint arithmetic, recomputed")
    wb = {q: results[(q, 160)]["weight_bytes_structural"] for q in QUANTS}
    for q in QUANTS:
        print(f"  {q:20s} weights {wb[q]:>10,}B = {wb[q]/BUDGET:6.3f} x budget "
              f"{'OVER' if wb[q] > BUDGET else 'under'}")
    check("all_four_quantizations_weight_term_alone_over_budget",
          all(v > BUDGET for v in wb.values()),
          {q: round(wb[q]/BUDGET, 4) for q in QUANTS}, "all > 1.0")
    check("int8_weight_term_exceeds_1p5MiB",
          wb["dynamic_range_int8"] > BUDGET and wb["full_int8"] > BUDGET,
          {"dynamic_range_int8": wb["dynamic_range_int8"],
           "full_int8": wb["full_int8"], "budget": BUDGET},
          "2.26 MB int8 weights > 1,572,864 B")

    arena = {(q, r): results[(q, r)]["arena_peak_M1_intervals"]
             for q in QUANTS for r in RES}
    a_over = sorted(f"{q}@{r}" for q in QUANTS for r in RES if arena[(q, r)] > BUDGET)
    check("n_configs_whose_arena_alone_exceeds_budget_is_8", len(a_over) == 8,
          {"n": len(a_over), "configs": a_over}, 8)

    # is the activation term smaller than the weight term?
    smaller = {f"{q}@{r}": arena[(q, r)] < wb[q] for q in QUANTS for r in RES}
    check("activation_term_smaller_than_weight_term_for_ALL_configs",
          all(smaller.values()), {k: v for k, v in smaller.items() if not v},
          "expected to FAIL for float16 -- arena there is ~2.2-2.7x the weight term")
    int8_only = {f"{q}@{r}": arena[(q, r)] < wb[q]
                 for q in ("dynamic_range_int8", "full_int8") for r in RES}
    check("activation_term_smaller_than_weight_term_for_int8_arms",
          all(int8_only.values()), int8_only, "all True")

    totals = {(q, r): wb[q] + arena[(q, r)] for q in QUANTS for r in RES}
    fits = [f"{q}@{r}" for q in QUANTS for r in RES if totals[(q, r)] <= BUDGET]
    check("zero_configurations_fit_the_lower_bound", len(fits) == 0,
          {"n_fitting": len(fits), "fitting": fits}, 0)
    sm = min(totals, key=lambda k: totals[k])
    print(f"  smallest total: {sm[0]}@{sm[1]} = {totals[sm]:,}B = "
          f"{totals[sm]/BUDGET:.4f} x budget")
    check("smallest_total_is_full_int8_at_64_2382159",
          sm == ("full_int8", 64) and totals[sm] == 2_382_159,
          {"config": f"{sm[0]}@{sm[1]}", "bytes": totals[sm],
           "over_budget": round(totals[sm]/BUDGET, 6)},
          {"config": "full_int8@64", "bytes": 2_382_159})

    # correct binding verdict under the script's own definition
    w_over = [q for q in QUANTS if wb[q] > BUDGET]
    verdict = ("BOTH" if (w_over and a_over) else
               "WEIGHTS" if w_over else "ACTIVATIONS" if a_over else "NEITHER")
    print(f"  weight-term-over-budget quantizations : {w_over}")
    print(f"  arena-alone-over-budget configurations: {a_over}")
    print(f"  => binding verdict must be: {verdict}")
    check("binding_verdict_is_BOTH_not_WEIGHTS", verdict == "BOTH", verdict, "BOTH")

    payload = {"budget_bytes": BUDGET,
               "configs": {f"{q}@{r}": results[(q, r)] for q in QUANTS for r in RES
                           if (q, r) in results},
               "shipped": ship,
               "totals": {f"{q}@{r}": totals[(q, r)] for q in QUANTS for r in RES},
               "arena_alone_over_budget": a_over,
               "weight_alone_over_budget": w_over,
               "binding_verdict": verdict,
               "checks": CHECKS,
               "n_fail": len(FAILS), "fails": FAILS}
    (OUT / "verify_e7_arena.json").write_text(
        json.dumps(payload, indent=2, default=str), encoding="utf-8")

    print("\n" + "=" * 100)
    print(f"checks: {sum(1 for c in CHECKS if c['pass'])}/{len(CHECKS)} pass")
    if FAILS:
        print("FAILED CHECKS: " + ", ".join(FAILS))
    print(f"wrote {OUT / 'verify_e7_arena.json'}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
