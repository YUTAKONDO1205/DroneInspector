#!/usr/bin/env python
# -*- coding: utf-8 -*-
r"""
E20 step 1 -- draw the on-target evaluation sample and materialise its tensors.

WHY
---
E8 proved the board reproduces the host reference interpreter bit-exactly, but
only on **4 synthetic tensors** (all -128, all 127, two LCG patterns).  E19 then
measured what the deployed full-integer artifact does to the supervisory
decision over 9,000 rows -- **on the host**.  So the paper's task-level
statements about the artifact the vehicle executes rest on a resolver, not on
the vehicle processor.

This script draws the sample that closes that gap.  The board cannot score 9,000
images: one inference costs 94.3 s, so the campaign budget is ~66 inferences.
The sample is therefore *designed*, seeded, and frozen **before** any board time
is spent, and its composition is recorded so the result cannot be reinterpreted
after the fact.

ARMS
----
U  unbiased    2 per (condition x label) = 36 rows.  A faithful miniature of the
               paper's own stimulus (1,000 patches x 9 conditions, balanced), so
               the on-target confusion matrix is a property of a *stated*
               stimulus rather than of a convenience sample.
M  new misses  14 rows where the checkpoint calls the damaged patch positive and
               the deployed int8 artifact does not (delta=0.30).  Each one buys a
               silent miss *observed on the vehicle processor* rather than
               inferred from a host replay.
B  boundary    15 rows probing the arithmetic where it is most fragile: the
               255/256 output ceiling that makes the delta=0.50 accept region
               unreachable, the rows sitting closest to the delta=0.30 boundary,
               and the rows with the largest checkpoint-vs-int8 score gap.
A  anchor      1 row from U, re-scored at the end of the campaign, to catch
               board-state drift over the ~2 h run.

PREPROCESSING GATE (the trap this script exists to kill)
-------------------------------------------------------
The tensors are regenerated here from the JPEGs, but E19's numbers were produced
in an earlier session.  If the decode path has drifted at all -- OpenCV version,
resize kernel, degradation RNG -- then "the board agrees with the host" would be
measured against bytes that are not the bytes E19 scored, and the equivalence
claim would be silently vacuous.

So every regenerated tensor is re-scored here with the same BUILTIN_REF
interpreter and required to reproduce the archived `out_int8` **exactly**.  A
single mismatch aborts before any board time is spent.

USAGE
    .venv-tf\Scripts\python.exe _hardware\tools\make_ai_eval_sample.py
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import sys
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

from quality_calibration import DEGRADATIONS                                    # noqa: E402
from generate_scores import build_split, IMG_SIZE                               # noqa: E402
from generate_joint_table import degrade_rgb                                    # noqa: E402

TARGET_TFLITE = PKG / "_hardware" / "results" / "mnv2_full_int8_160.tflite"
TARGET_META = PKG / "_hardware" / "results" / "mnv2_full_int8_160.meta.json"
INT8_CSV = PKG / "_hardware" / "results" / "int8_target_inference.csv"
OUT_DIR = PKG / "_hardware" / "results" / "ai_eval"

SEED = 20260813
DELTA = 0.30
N_PER_CELL = 2          # arm U: per (condition x label)
N_MISS = 14             # arm M
N_CEIL = 5              # arm B, out_int8 == 127
N_EDGE = 5              # arm B, closest to delta
N_GAP = 5               # arm B, largest |keras - int8|

FNV_OFFSET = 2166136261
FNV_PRIME = 16777619


def fnv1a(buf: bytes) -> int:
    """Exactly the device's hash (QOnDevice.ino reportRun)."""
    h = FNV_OFFSET
    for b in buf:
        h ^= b
        h = (h * FNV_PRIME) & 0xFFFFFFFF
    return h


def sha256_file(p: Path) -> str:
    return hashlib.sha256(p.read_bytes()).hexdigest()


def pick(df: pd.DataFrame, n: int, rng: np.random.Generator) -> pd.DataFrame:
    if len(df) <= n:
        return df
    idx = rng.choice(len(df), size=n, replace=False)
    return df.iloc[np.sort(idx)]


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", type=Path, default=OUT_DIR)
    ap.add_argument("--per-cell", type=int, default=N_PER_CELL)
    args = ap.parse_args()

    out_dir: Path = args.out
    tdir = out_dir / "tensors"
    tdir.mkdir(parents=True, exist_ok=True)

    # ---- artifact identity -------------------------------------------------
    blob = TARGET_TFLITE.read_bytes()
    meta = json.loads(TARGET_META.read_text(encoding="utf-8"))
    digest = hashlib.sha256(blob).hexdigest()
    if digest != meta["sha256"]:
        print(f"[FATAL] artifact digest {digest[:16]} != recorded {meta['sha256'][:16]}")
        return 2
    print(f"[ok] artifact {TARGET_TFLITE.name} {len(blob):,} B sha256={digest[:16]}...")

    it = tf.lite.Interpreter(
        model_content=blob,
        experimental_op_resolver_type=tf.lite.experimental.OpResolverType.BUILTIN_REF)
    it.allocate_tensors()
    tin, tout = it.get_input_details()[0], it.get_output_details()[0]
    i_scale, i_zp = float(tin["quantization"][0]), int(tin["quantization"][1])
    o_scale, o_zp = float(tout["quantization"][0]), int(tout["quantization"][1])
    n_in = int(np.prod(tin["shape"]))
    print(f"[ok] input {tuple(tin['shape'])} int8 = {n_in:,} B  "
          f"scale={i_scale!r} zp={i_zp}")
    print(f"[ok] output int8 scale={o_scale!r} zp={o_zp} -> "
          f"{int(round(1/o_scale))} levels, max {(127-o_zp)*o_scale:.6f}")

    # ---- the archived host replay -----------------------------------------
    rec = pd.read_csv(INT8_CSV)
    print(f"[ok] E19 log: {len(rec):,} rows, {rec['uid'].nunique()} uids, "
          f"{rec['condition'].nunique()} conditions")

    rng = np.random.default_rng(SEED)
    chosen: dict[tuple[str, str], str] = {}      # (uid, condition) -> arm
    order: list[tuple[str, str, str]] = []

    def take(rows: pd.DataFrame, arm: str) -> int:
        added = 0
        for _, r in rows.iterrows():
            key = (r["uid"], r["condition"])
            if key in chosen:
                continue
            chosen[key] = arm
            order.append((r["uid"], r["condition"], arm))
            added += 1
        return added

    # arm B first (most specific), then M, then U -- priority resolves overlap
    ceil_rows = rec[rec["out_int8"] == 127]
    take(pick(ceil_rows, N_CEIL, rng), "B_ceiling")

    edge = rec.assign(_d=(rec["score_int8"] - DELTA).abs()).nsmallest(N_EDGE * 3, "_d")
    take(pick(edge, N_EDGE, rng), "B_edge")

    gap = rec.assign(_g=(rec["score_keras"] - rec["score_int8"]).abs()) \
             .nlargest(N_GAP * 3, "_g")
    take(pick(gap, N_GAP, rng), "B_gap")

    miss = rec[(rec["label"] == 1)
               & (rec["score_keras"] >= DELTA)
               & (rec["score_int8"] < DELTA)]
    print(f"[ok] deployment-induced misses available at delta={DELTA}: {len(miss)}")
    # Spread over conditions rather than letting low-contrast dominate, then
    # top up to exactly N_MISS from the remainder.  Both steps go through
    # take(), which is idempotent per (uid, condition), so the top-up cannot
    # double-count a row the spread already claimed.
    n_conds = max(1, miss["condition"].nunique())
    per_cond = max(1, N_MISS // n_conds)
    got = 0
    for _, g in miss.groupby("condition"):
        got += take(pick(g, per_cond, rng), "M_miss")
    if got < N_MISS:
        remaining = miss[[(u, c) not in chosen
                          for u, c in zip(miss["uid"], miss["condition"])]]
        take(pick(remaining, N_MISS - got, rng), "M_miss")

    for cond, _ in DEGRADATIONS:
        for lab in (1, 0):
            cell = rec[(rec["condition"] == cond) & (rec["label"] == lab)]
            take(pick(cell, args.per_cell, rng), "U_unbiased")

    anchor = next(k for k, v in zip(order, order) if k[2] == "U_unbiased")
    order.append((anchor[0], anchor[1], "A_anchor"))

    print(f"[ok] sample: {len(order)} inferences, "
          f"{len(chosen)} unique (uid, condition) rows")
    for arm in ("U_unbiased", "M_miss", "B_ceiling", "B_edge", "B_gap", "A_anchor"):
        print(f"       {arm:12s} {sum(1 for o in order if o[2] == arm)}")

    # ---- materialise the tensors ------------------------------------------
    _, _, test_df = build_split()
    half = 1000 // 2
    sub = pd.concat([
        test_df[test_df["label"] == 1].sample(
            min(half, int((test_df["label"] == 1).sum())), random_state=0),
        test_df[test_df["label"] == 0].sample(
            min(half, int((test_df["label"] == 0).sum())), random_state=0),
    ]).reset_index(drop=True)
    uid2path = {
        f"{'P' if r.label == 1 else 'N'}_{Path(str(r.filepath)).name}": str(r.filepath)
        for r in sub.itertuples()
    }
    spec_of = dict(DEGRADATIONS)

    rows = []
    n_gate_fail = 0
    for seq, (uid, cond, arm) in enumerate(order, start=1):
        if arm == "A_anchor":
            continue                          # same tensor as its U twin
        fp = uid2path.get(uid)
        if fp is None:
            print(f"[FATAL] uid {uid} not in the rebuilt subset")
            return 3
        bgr = cv2.imdecode(np.fromfile(fp, dtype=np.uint8), cv2.IMREAD_COLOR)
        rgb = cv2.cvtColor(bgr, cv2.COLOR_BGR2RGB)
        deg = degrade_rgb(rgb, spec_of[cond])
        img = cv2.resize(deg, IMG_SIZE, interpolation=cv2.INTER_LINEAR)
        x = img.astype(np.float32) / 255.0
        q = np.clip(np.rint(x / i_scale) + i_zp, -128, 127).astype(np.int8)
        q = q.reshape(tuple(tin["shape"]))
        if q.size != n_in:
            print(f"[FATAL] tensor size {q.size} != {n_in}")
            return 3

        it.set_tensor(tin["index"], q)
        it.invoke()
        y = int(it.get_tensor(tout["index"]).reshape(-1)[0])

        ref = rec[(rec["uid"] == uid) & (rec["condition"] == cond)]
        if len(ref) != 1:
            print(f"[FATAL] {uid}|{cond} not unique in the E19 log")
            return 3
        want = int(ref["out_int8"].iloc[0])
        if y != want:
            print(f"[GATE FAIL] {uid}|{cond}: regenerated tensor scores {y}, "
                  f"E19 recorded {want} -- the decode path has drifted")
            n_gate_fail += 1

        raw = q.tobytes()
        h = fnv1a(raw)
        name = f"{uid.replace('.jpg','')}__{cond}.bin"
        (tdir / name).write_bytes(raw)
        rows.append({
            "seq": len(rows) + 1,
            "arm": arm,
            "uid": uid,
            "condition": cond,
            "label": int(ref["label"].iloc[0]),
            "tensor": name,
            "bytes": len(raw),
            "in_fnv1a": f"{h:08X}",
            "expect_out_int8": want,
            "expect_score_int8": float(ref["score_int8"].iloc[0]),
            "score_keras": float(ref["score_keras"].iloc[0]),
            "score_tflite": float(ref["score_tflite"].iloc[0]),
            "q_image": float(ref["q_image"].iloc[0]) if "q_image" in ref else float("nan"),
        })
        if len(rows) % 10 == 0:
            print(f"       materialised {len(rows)}/{len(chosen)}")

    if n_gate_fail:
        print(f"[FATAL] preprocessing gate: {n_gate_fail} of {len(rows)} rows "
              f"do not reproduce the E19 log. Board time would measure the "
              f"wrong bytes. Aborting before the campaign.")
        return 4
    print(f"[ok] preprocessing gate: {len(rows)}/{len(rows)} regenerated tensors "
          f"reproduce the E19 out_int8 exactly")

    # anchor row: duplicate of its U twin, appended last
    a = next(r for r in rows if r["uid"] == anchor[0] and r["condition"] == anchor[1])
    rows.append({**a, "seq": len(rows) + 1, "arm": "A_anchor"})

    man = pd.DataFrame(rows)
    man_path = out_dir / "manifest.csv"
    man.to_csv(man_path, index=False, lineterminator="\n")

    meta_out = {
        "experiment": "E20 -- on-target evaluation of the deployed classifier",
        "seed": SEED,
        "delta": DELTA,
        "artifact": TARGET_TFLITE.name,
        "artifact_sha256": digest,
        "input_bytes": n_in,
        "input_quant": {"scale": i_scale, "zero_point": i_zp},
        "output_quant": {"scale": o_scale, "zero_point": o_zp,
                         "levels": int(round(1 / o_scale)),
                         "max_score": (127 - o_zp) * o_scale},
        "n_inferences": len(rows),
        "n_unique_rows": len(chosen),
        "arms": {arm: int((man["arm"] == arm).sum()) for arm in man["arm"].unique()},
        "preprocessing_gate": {
            "rows": len(rows) - 1,
            "mismatches": n_gate_fail,
            "reference": "int8_target_inference.csv out_int8 (E19, BUILTIN_REF)",
        },
        "manifest_sha256": sha256_file(man_path),
        "e8_pinned_reference": {
            "0": {"out_int8": -86, "in_fnv1a": "01658DC5"},
            "1": {"out_int8": -117, "in_fnv1a": "BE6F59C5"},
            "2": {"out_int8": -117, "in_fnv1a": "BA3CF61F"},
            "3": {"out_int8": -122, "in_fnv1a": "F38D8C09"},
        },
    }
    (out_dir / "sample_meta.json").write_text(
        json.dumps(meta_out, indent=2), encoding="utf-8")

    print(f"[ok] wrote {man_path} ({len(rows)} inferences), "
          f"manifest sha256={meta_out['manifest_sha256'][:16]}...")
    print(f"[ok] tensors in {tdir} ({len(chosen)} files x {n_in:,} B)")
    print(f"[ok] estimated board time: {len(rows) * 94.3 / 60:.0f} min at 94.3 s/inference")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
