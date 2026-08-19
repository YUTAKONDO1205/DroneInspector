#!/usr/bin/env python
# -*- coding: utf-8 -*-
r"""
E19 step 1 -- score the E3 replay stimulus with the *target* artifact.

WHY
---
E3 replays the shipped `crack_classifier_mobilenetv2.tflite` (dynamic-range
int8 weights, float32 I/O) through the supervisor and reports 1,181 changed
decisions.  E8 runs a *different* artifact on the board: `mnv2_full_int8_160`
(full-integer int8, E7's `full_int8 @ 160` row), bit-exact against the host
reference interpreter.  So the artifact whose supervisory consequences the
paper measures is not the artifact the vehicle executes.

This script closes that gap by scoring the identical 9,000-row stimulus with
the target artifact, so that `runDeploymentReplay` can be run a second time and
report the shift count in the same currency as E3's 1,181.

ARITHMETIC IDENTITY
-------------------
The interpreter is instantiated with `OpResolverType.BUILTIN_REF`, the same
resolver `expected_ondevice.py` used for the 12/12 bit-exact device comparison
in E8.  It is therefore the arithmetic the board was shown to reproduce, not a
faster kernel that merely agrees to some tolerance.

The artifact's input quantization is scale=1/255, zero_point=-128, so the int8
input is `uint8_pixel - 128` exactly: the input carries no quantization error
for these images and every score difference comes from the weights and
activations.  The output quantization is scale=1/256, zero_point=-128, so the
target's damage score is confined to a 256-level grid.

PREPROCESSING GATE
------------------
The pixel pipeline is reproduced from the same sources as
`deployment_inference.py`.  That reproduction is not assumed: with
`--verify-n N` the script re-scores N of the reconstructed tensors with the
*shipped* dynamic-range artifact and requires them to reproduce the recorded
`score_tflite` column.  If the preprocessing had drifted, that check fails
before any int8 number is written.

USAGE
    .venv-tf\Scripts\python.exe _hardware\tools\score_int8_target.py
"""

from __future__ import annotations

import argparse
import hashlib
import io
import json
import os
import sys
import time
from pathlib import Path

os.environ.setdefault("TF_CPP_MIN_LOG_LEVEL", "3")

import cv2
import numpy as np
import pandas as pd
import tensorflow as tf

HERE = Path(__file__).resolve().parent
PKG = HERE.parent.parent
sys.path.insert(0, str(HERE))
sys.path.insert(0, str(PKG / "_analysis_and_design" / "tools"))

from export_plan import read_graph, E7_WEIGHT_BYTES                             # noqa: E402

from quality_calibration import DEGRADATIONS                                    # noqa: E402
from generate_scores import build_split, IMG_SIZE                               # noqa: E402
from generate_joint_table import degrade_rgb                                    # noqa: E402

TARGET_TFLITE = PKG / "_hardware" / "results" / "mnv2_full_int8_160.tflite"
TARGET_META = PKG / "_hardware" / "results" / "mnv2_full_int8_160.meta.json"
SHIPPED_TFLITE = Path(r"C:\Users\PC_User\DroneInspector\crack_classifier_mobilenetv2.tflite")
DEPLOY_CSV = PKG / "_analysis_and_design" / "results" / "deployment_inference.csv"
OUT_DIR = PKG / "_hardware" / "results"

N_UIDS = 1000
DELTAS = (0.30, 0.50)
MARGIN_MIN = {0.30: 0.298584, 0.50: 0.498244}
Q_MIN = 0.98
# E7's recorded constant-tensor total for full_int8 @ 160.  This, not the
# SHA-256, is the quantity that decides the numerics (see build_int8_artifact);
# it is counted exactly as export_plan.py's gate counts it.
EXPECTED_WEIGHT_BYTES = E7_WEIGHT_BYTES


def sha256_bytes(b: bytes) -> str:
    return hashlib.sha256(b).hexdigest()


def const_tensor_bytes(blob: bytes) -> int:
    """Total bytes of the graph's constant tensors, as E7 counted them."""
    tensors, _ops, _gin, _gout = read_graph(blob)
    return sum(int(t.data.nbytes) for t in tensors if t.is_const)


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--n", type=int, default=N_UIDS)
    ap.add_argument("--verify-n", type=int, default=200,
                    help="rows re-scored with the shipped artifact as a "
                         "preprocessing gate (0 disables)")
    ap.add_argument("--limit-conditions", type=int, default=0,
                    help="debug: score only the first K conditions")
    ap.add_argument("--out", type=Path, default=OUT_DIR)
    args = ap.parse_args()

    # ---- artifact identity -------------------------------------------------
    if not TARGET_TFLITE.is_file():
        print(f"[FATAL] target artifact missing: {TARGET_TFLITE}")
        return 2
    blob = TARGET_TFLITE.read_bytes()
    digest = sha256_bytes(blob)
    meta = json.loads(TARGET_META.read_text(encoding="utf-8"))
    if digest != meta["sha256"]:
        print(f"[FATAL] target artifact digest {digest[:16]} != recorded "
              f"{meta['sha256'][:16]}")
        return 2
    print(f"[ok] target artifact {TARGET_TFLITE.name} {len(blob):,} B "
          f"sha256={digest[:16]}... (E8 artifact, digest matches)")

    it = tf.lite.Interpreter(
        model_content=blob,
        experimental_op_resolver_type=tf.lite.experimental.OpResolverType.BUILTIN_REF)
    it.allocate_tensors()
    tin = it.get_input_details()[0]
    tout = it.get_output_details()[0]
    if tin["dtype"] != np.int8 or tout["dtype"] != np.int8:
        print(f"[FATAL] artifact is not full-integer: in={tin['dtype']} "
              f"out={tout['dtype']}")
        return 2
    i_scale, i_zp = float(tin["quantization"][0]), int(tin["quantization"][1])
    o_scale, o_zp = float(tout["quantization"][0]), int(tout["quantization"][1])
    print(f"[ok] in int8 scale={i_scale!r} zp={i_zp}; "
          f"out int8 scale={o_scale!r} zp={o_zp} "
          f"(score grid step {o_scale:.7f}, {int(round(1 / o_scale))} levels)")

    weight_bytes = const_tensor_bytes(blob)
    if weight_bytes != EXPECTED_WEIGHT_BYTES:
        print(f"[FATAL] constant tensors {weight_bytes:,} B != E7's recorded "
              f"{EXPECTED_WEIGHT_BYTES:,} B -- this is not the network E8 ran")
        return 3
    print(f"[ok] constant tensors {weight_bytes:,} B == E7 `full_int8 @ 160` "
          f"weight_bytes (same network as the board ran)")

    recorded = pd.read_csv(DEPLOY_CSV)
    print(f"[ok] E3 stimulus log {DEPLOY_CSV.name}: {len(recorded)} rows, "
          f"{recorded['uid'].nunique()} uids, "
          f"{recorded['condition'].nunique()} conditions")

    # ---- same 1,000-uid subset as deployment_inference.py ------------------
    _, _, test_df = build_split()
    half = args.n // 2
    sub = pd.concat([
        test_df[test_df["label"] == 1].sample(
            min(half, int((test_df["label"] == 1).sum())), random_state=0),
        test_df[test_df["label"] == 0].sample(
            min(half, int((test_df["label"] == 0).sum())), random_state=0),
    ]).reset_index(drop=True)
    print(f"[ok] uid subset rebuilt: n={len(sub)} "
          f"(identical construction to deployment_inference.py)")

    shipped_it = None
    if args.verify_n > 0:
        if not SHIPPED_TFLITE.is_file():
            print(f"[FATAL] shipped artifact missing, cannot run the "
                  f"preprocessing gate: {SHIPPED_TFLITE}")
            return 2
        shipped_it = tf.lite.Interpreter(model_path=str(SHIPPED_TFLITE))
        shipped_it.allocate_tensors()
        sin = shipped_it.get_input_details()[0]
        sout = shipped_it.get_output_details()[0]

    conditions = DEGRADATIONS
    if args.limit_conditions:
        conditions = DEGRADATIONS[:args.limit_conditions]

    records = []
    gate_gap = 0.0
    gate_rows = 0
    t_start = time.perf_counter()
    for cond_name, spec in conditions:
        imgs = []
        for fp in sub["filepath"]:
            bgr = cv2.imdecode(np.fromfile(fp, dtype=np.uint8), cv2.IMREAD_COLOR)
            rgb = cv2.cvtColor(bgr, cv2.COLOR_BGR2RGB)
            deg = degrade_rgb(rgb, spec)
            imgs.append(cv2.resize(deg, IMG_SIZE, interpolation=cv2.INTER_LINEAR))
        x = np.stack(imgs).astype(np.float32) / 255.0

        # int8 quantization of the identical float tensor
        q = np.rint(x / i_scale) + i_zp
        q = np.clip(q, -128, 127).astype(np.int8)

        scores = np.empty(len(x), dtype=np.float64)
        raw = np.empty(len(x), dtype=np.int16)
        latency_ms = np.empty(len(x), dtype=np.float64)
        for i in range(len(x)):
            it.set_tensor(tin["index"], q[i:i + 1])
            t0 = time.perf_counter()
            it.invoke()
            latency_ms[i] = (time.perf_counter() - t0) * 1000.0
            y = int(it.get_tensor(tout["index"]).reshape(-1)[0])
            raw[i] = y
            scores[i] = (y - o_zp) * o_scale

        # preprocessing gate: the shipped artifact must reproduce the log
        if shipped_it is not None:
            k = min(args.verify_n, len(x))
            for i in range(k):
                shipped_it.set_tensor(sin["index"], x[i:i + 1])
                shipped_it.invoke()
                got = float(shipped_it.get_tensor(sout["index"]).ravel()[0])
                uid = f"{'P' if sub['label'].iloc[i] == 1 else 'N'}_" \
                      f"{Path(str(sub['filepath'].iloc[i])).name}"
                row = recorded[(recorded["uid"] == uid)
                               & (recorded["condition"] == cond_name)]
                if len(row) != 1:
                    print(f"[FATAL] gate: {uid}|{cond_name} not in the log")
                    return 3
                gate_gap = max(gate_gap,
                               abs(got - float(row["score_tflite"].iloc[0])))
                gate_rows += 1

        for name, lab, sc, y, lat in zip(sub["filepath"], sub["label"],
                                         scores, raw, latency_ms):
            base = Path(str(name)).name
            records.append({
                "uid": f"{'P' if lab == 1 else 'N'}_{base}",
                "image": base,
                "label": int(lab),
                "condition": cond_name,
                "score_int8": float(sc),
                "out_int8": int(y),
                "latency_ms": float(lat),
            })
        print(f"{cond_name:18s} n={len(x)} "
              f"score[min={scores.min():.6f} max={scores.max():.6f}] "
              f"ref-interp median={np.median(latency_ms):.1f} ms "
              f"elapsed={time.perf_counter() - t_start:.0f} s")

    if shipped_it is not None:
        print(f"\n[gate] preprocessing: {gate_rows} rows re-scored with the "
              f"shipped artifact, max |gap| vs the recorded log = {gate_gap:.3e}")
        if gate_gap > 1e-6:
            print("[FATAL] the reconstructed pixels do not reproduce "
                  "deployment_inference.csv; preprocessing has drifted")
            return 3

    df = pd.DataFrame(records)
    merged = df.merge(
        recorded[["uid", "condition", "q_image", "score_keras", "score_tflite"]],
        on=["uid", "condition"], how="left", validate="one_to_one")
    if merged["q_image"].isna().any():
        print("[FATAL] join against deployment_inference.csv left unmatched rows")
        return 3
    if not args.limit_conditions and len(merged) != len(recorded):
        print(f"[FATAL] row count {len(merged)} != recorded {len(recorded)}")
        return 3
    print(f"[ok] joined against the E3 log one-to-one: {len(merged)} rows")

    gap_k = np.abs(merged["score_keras"] - merged["score_int8"])
    gap_d = np.abs(merged["score_tflite"] - merged["score_int8"])
    summary = {
        "schemaVersion": "1.0",
        "experiment": "E19 -- the target artifact scored on the E3 stimulus",
        "target_artifact": str(TARGET_TFLITE),
        "target_sha256": digest,
        "target_bytes": len(blob),
        "target_weight_bytes": weight_bytes,
        "target_provenance": ("E7 `full_int8 @ 160`, rebuilt by "
                              "build_int8_artifact.py from checkpoint "
                              "ac3081...2e5c; the artifact E8 ran on the board"),
        "interpreter": "BUILTIN_REF (the resolver E8 matched the board against)",
        "input_quantization": {"scale": i_scale, "zero_point": i_zp,
                               "lossless_for_uint8_pixels": True},
        "output_quantization": {"scale": o_scale, "zero_point": o_zp,
                                "score_levels": int(round(1 / o_scale))},
        "baseline_log": str(DEPLOY_CSV),
        "observations": int(len(merged)),
        "images": int(len(sub)),
        "conditions": int(len(conditions)),
        "preprocessing_gate": {
            "rows": gate_rows,
            "max_abs_gap_vs_recorded_score_tflite": gate_gap,
            "artifact": str(SHIPPED_TFLITE),
        },
        "score_gap_vs_keras": {
            "max": float(gap_k.max()), "median": float(np.median(gap_k)),
            "p99": float(np.percentile(gap_k, 99)), "mean": float(gap_k.mean()),
        },
        "score_gap_vs_shipped_dynamic_range": {
            "max": float(gap_d.max()), "median": float(np.median(gap_d)),
            "p99": float(np.percentile(gap_d, 99)), "mean": float(gap_d.mean()),
        },
        "reference_interpreter_latency_ms": {
            "median": float(merged["latency_ms"].median()),
            "mean": float(merged["latency_ms"].mean()),
        },
        "decisions": {},
        "claim_boundary": ("Host execution of the target artifact under the "
                           "reference resolver. E8 established that the board "
                           "reproduces this resolver bit-exactly on 12 "
                           "synthetic patterns covering all 68 ops; the board "
                           "did not score these images."),
    }

    for delta in DELTAS:
        m = MARGIN_MIN[delta]
        gate = (merged["q_image"] < Q_MIN).to_numpy()
        out = {}
        for tag, col in (("keras", "score_keras"),
                         ("shipped", "score_tflite"),
                         ("int8", "score_int8")):
            s = merged[col].to_numpy()
            out[f"class_positive_{tag}"] = int(np.sum(s >= delta))
            out[f"margin_reject_{tag}"] = int(np.sum(np.abs(s - delta) < m))
            out[f"fused_reject_{tag}"] = int(np.sum(gate | (np.abs(s - delta) < m)))
        for tag, col in (("keras", "score_keras"), ("shipped", "score_tflite")):
            s = merged[col].to_numpy()
            t = merged["score_int8"].to_numpy()
            out[f"class_flips_vs_{tag}"] = int(np.sum((s >= delta) != (t >= delta)))
            out[f"margin_flips_vs_{tag}"] = int(
                np.sum((np.abs(s - delta) < m) != (np.abs(t - delta) < m)))
            out[f"fused_flips_vs_{tag}"] = int(np.sum(
                (gate | (np.abs(s - delta) < m)) != (gate | (np.abs(t - delta) < m))))
        summary["decisions"][f"delta_{delta:.2f}"] = out
        print(f"delta={delta:.2f}: class flips vs keras="
              f"{out['class_flips_vs_keras']} vs shipped="
              f"{out['class_flips_vs_shipped']}; fused flips vs keras="
              f"{out['fused_flips_vs_keras']}")

    args.out.mkdir(parents=True, exist_ok=True)
    csv_path = args.out / "int8_target_inference.csv"
    merged[["uid", "image", "label", "condition", "q_image", "score_keras",
            "score_tflite", "score_int8", "out_int8", "latency_ms"]].to_csv(
        csv_path, index=False, float_format="%.9f")
    json_path = args.out / "int8_target_inference.json"
    json_path.write_text(json.dumps(summary, indent=2, ensure_ascii=False),
                         encoding="utf-8")
    print(f"\nwrote: {csv_path} ({len(merged)} rows)")
    print(f"wrote: {json_path}")
    print(f"score gap vs keras   : max {gap_k.max():.6f} "
          f"median {np.median(gap_k):.3e}")
    print(f"score gap vs shipped : max {gap_d.max():.6f} "
          f"median {np.median(gap_d):.3e}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
