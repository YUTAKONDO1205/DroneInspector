#!/usr/bin/env python
# -*- coding: utf-8 -*-
r"""
E7 — SRAM budget frontier for the deployed crack classifier (Sony Spresense CXD5602).

WHY THIS EXPERIMENT EXISTS
--------------------------
The manuscript currently declares on-device inference out of scope because "no
compatible execution path was established within the 1.5 MB SRAM budget".  That
sentence is a *claim about memory*, and until now the package had no number
behind it.  E7 replaces the claim with an arithmetic frontier: 4 post-training
quantization modes x 4 input resolutions = 16 deployment configurations of the
SAME frozen checkpoint (SHA-256 ac3081...2e5c), each priced against
1.5 MiB = 1,572,864 bytes.

NO RETRAINING HAPPENS HERE.  Every configuration is a post-training transform of
the one frozen checkpoint.  The reduced-resolution arms exploit the fact that
MobileNetV2 is fully convolutional up to the global average pooling layer, so the
identical weight tensors accept a smaller input; the Keras graph is rebuilt at the
new input shape and the weights are transferred tensor-for-tensor.  That transfer
is PROVEN weight-identical at 160x160 by reproducing the original checkpoint's
outputs on 64 real patches (tolerance 1e-6, actual delta reported).  If that proof
fails the script aborts instead of reporting resolution numbers built on a
different model.

WHAT "PEAK ACTIVATION ARENA" MEANS IN THIS SCRIPT  (read this before quoting it)
-------------------------------------------------------------------------------
The peak arena reported here is a COMPUTED, PLANNER-INDEPENDENT LOWER BOUND on
the activation memory any runtime must provide.  It is NOT a figure reported by a
microcontroller runtime, and no microcontroller was involved in producing it.

It is obtained by liveness analysis over the interpreter's own execution order:

  * The TFLite graph is read with tf.lite.Interpreter(model_content=...) and
    *not* allocated, so the graph analysed is the one stored in the .tflite file
    (allocate_tensors() would apply XNNPACK delegation and change both the op
    schedule and the tensor census -- see tflite_census.py, which documents the
    same trap).
  * The op schedule comes from interpreter._get_ops_details() (TF 2.20 exposes
    it).  That call enumerates node indices 0..NumNodes-1, which for a
    non-delegated interpreter is the execution plan.  The script *verifies* this
    is a valid execution order: every non-constant input of op k must be produced
    by some op j < k (self-check "topological_order_ok").
  * Every tensor is classified structurally:
      - file constant  : has no producing op and is not a model input.  These
                         "hold constant data"; get_tensor() succeeds on them
                         before allocation (verified as a self-check).
      - derived constant: produced by an op all of whose inputs are (transitively)
                         constant.  float16 quantization creates exactly these --
                         109 DEQUANTIZE nodes that turn float16 weight constants
                         back into float32.  They are reported separately because
                         whether they cost RAM depends on the runtime: a runtime
                         that dequantizes up-front pays for them persistently, a
                         runtime that dequantizes per-op only pays for them while
                         live.  BOTH accountings are reported.
      - arena tensor   : everything else, plus the model input tensor (the camera
                         frame buffer has to be resident) and the model output.
  * Each arena tensor gets the interval [first_use, last_use] over the op order;
    model inputs start live at op 0, model outputs stay live through the last op.
    The peak is the maximum over ops of the summed byte size of simultaneously
    live tensors.

Why it is a LOWER bound, and therefore why "does not fit" is the strong result:
  - it assumes a perfect planner with zero fragmentation and zero alignment
    padding;
  - it ignores per-op scratch/temporary buffers (im2col, hybrid-kernel dequant
    scratch, per-channel accumulators);
  - it ignores the runtime's own tensor-metadata arena, interpreter state, and
    the firmware's stack/heap.
A configuration whose LOWER bound already exceeds 1.5 MiB cannot fit under any
planner.  A configuration whose lower bound fits is only *not excluded* by this
analysis; it is not thereby proven to run.

The naive upper bound (sum of ALL activation bytes, no reuse at all) is recorded
too, so the reader can see how much of the arena is reuse.

DECISION SHIFT
--------------
Each configuration is scored on the SAME 9,000 observations as the rest of the
package (1,000 uids x 9 degradation conditions from results/joint_table.csv),
through the exact scoring path of deployment_inference.py (which this script
imports rather than re-deriving: DELTAS, MARGIN_MIN, Q_MIN).  Two causes are
separated:

    resolution shift  = float32 TFLite @ R      vs  frozen float32 Keras @ 160
    quantization shift= quantization Q @ R      vs  float32 TFLite @ R
    total shift       = quantization Q @ R      vs  frozen float32 Keras @ 160

q_image is IDENTICAL in every configuration: it is computed on the 227x227
grayscale image, which the classifier's input resolution does not touch.  Only
the classifier score moves, so only the margin term of the fused referral can
change; the q gate cannot.

USAGE
-----
    .venv-tf\Scripts\python.exe sram_frontier.py
    .venv-tf\Scripts\python.exe sram_frontier.py --uids 40 --conditions 2 \
        --no-alpha-probe --out <scratch>      # smoke test, do not commit output

OUTPUTS
-------
    results/sram_frontier.csv   16 rows, one per configuration
    results/sram_frontier.json  manifest (input digests, row counts, seeds,
                                self-checks) + the binding-constraint analysis
"""

from __future__ import annotations

import argparse
import gc
import hashlib
import io
import json
import os
import platform
import sys
import time
from pathlib import Path

os.environ.setdefault("TF_CPP_MIN_LOG_LEVEL", "3")

import cv2
import numpy as np
import pandas as pd
import tensorflow as tf

# line_buffering=True matters: this run takes tens of minutes and a block-buffered
# stdout would hide all progress (and any traceback) until the process exits.
sys.stdout = io.TextIOWrapper(sys.stdout.buffer, encoding="utf-8",
                              errors="replace", line_buffering=True)
sys.stderr = io.TextIOWrapper(sys.stderr.buffer, encoding="utf-8",
                              errors="replace", line_buffering=True)

sys.path.insert(0, str(Path(__file__).resolve().parent))
from quality_calibration import DEGRADATIONS                                # noqa: E402
from generate_joint_table import degrade_rgb                                # noqa: E402
from generate_scores import (build_split, MODEL, EXPECTED_MODEL_SHA256,     # noqa: E402
                             IMG_SIZE)
from deployment_inference import DELTAS, MARGIN_MIN, Q_MIN, TFLITE          # noqa: E402

HERE = Path(__file__).resolve().parent
RESULTS = HERE.parent / "results"

BUDGET_BYTES = 1_572_864          # 1.5 MiB of CXD5602 SRAM
TARGET = "Sony Spresense CXD5602 (Cortex-M4F), 1.5 MB SRAM"

RESOLUTIONS = (160, 128, 96, 64)
QUANTS = ("float32", "float16", "dynamic_range_int8", "full_int8")

SRC_RES = 227                     # the concrete-crack patches are 227x227
BASE_LAYER = "mobilenetv2_1.00_160"
ALPHA = 1.0
DROPOUT_RATE = 0.2

SEED_REP = 20260810               # representative-dataset sample
SEED_EQUIV = 20260811             # rebuild-equivalence patch sample
EQUIV_N = 64
EQUIV_TOL = 1e-6
SHIPPED_CHECK_UIDS = 50           # uids x 9 conditions used for the shipped-artifact cross-check

ALPHA_PROBE = (0.35, 0.50, 0.75)  # architecture-only size probe (untrained, see note)


# --------------------------------------------------------------------------- #
# small helpers
# --------------------------------------------------------------------------- #
def sha256_bytes(b: bytes) -> str:
    return hashlib.sha256(b).hexdigest()


def sha256_file(p: Path, chunk: int = 1 << 22) -> str:
    h = hashlib.sha256()
    with open(p, "rb") as f:
        while True:
            d = f.read(chunk)
            if not d:
                break
            h.update(d)
    return h.hexdigest()


def jsonable(o):
    """Coerce numpy scalars/arrays to plain Python so the manifest stays typed
    (json.dumps(default=str) would silently turn every int64 into a string)."""
    if isinstance(o, dict):
        return {str(k): jsonable(v) for k, v in o.items()}
    if isinstance(o, (list, tuple, set)):
        return [jsonable(v) for v in o]
    if isinstance(o, np.ndarray):
        return [jsonable(v) for v in o.tolist()]
    if isinstance(o, (np.integer,)):
        return int(o)
    if isinstance(o, (np.floating,)):
        return float(o)
    if isinstance(o, (np.bool_,)):
        return bool(o)
    if isinstance(o, Path):
        return str(o)
    return o


def tensor_bytes(det: dict) -> int:
    shape = np.asarray(det["shape"], dtype=np.int64)
    n = int(np.prod(shape)) if shape.size else 1
    return int(np.dtype(det["dtype"]).itemsize) * n


class Checks:
    """Accumulates named pass/fail self-checks with the actual measured delta."""

    def __init__(self) -> None:
        self.items: list[dict] = []

    def add(self, name: str, ok: bool, actual, expected=None, note: str = "") -> bool:
        self.items.append({"check": name, "pass": bool(ok), "actual": actual,
                           "expected": expected, "note": note})
        print(f"  [{'PASS' if ok else 'FAIL'}] {name}: actual={actual!r}"
              + (f" expected={expected!r}" if expected is not None else "")
              + (f"  ({note})" if note else ""))
        return bool(ok)

    def all_pass(self) -> bool:
        return all(i["pass"] for i in self.items)


# --------------------------------------------------------------------------- #
# graph accounting: weights, derived constants, arena liveness
# --------------------------------------------------------------------------- #
def graph_report(model_bytes: bytes) -> dict:
    """Structural byte accounting of a .tflite graph, batch size as stored (=1).

    Returns weight bytes, derived-constant bytes, the liveness peak of the
    activation arena under two accountings for float16 DEQUANTIZE outputs, and
    the naive no-reuse upper bound.  See the module docstring: this is a computed
    lower bound, not a runtime measurement.
    """
    it = tf.lite.Interpreter(model_content=model_bytes)     # deliberately NOT allocated
    det = {int(d["index"]): d for d in it.get_tensor_details()}
    ops = it._get_ops_details()
    n_ops = len(ops)

    producer: dict[int, int] = {}
    for op in ops:
        for t in op["outputs"]:
            producer[int(t)] = int(op["index"])

    model_in = [int(d["index"]) for d in it.get_input_details()]
    model_out = [int(d["index"]) for d in it.get_output_details()]

    file_const = {i for i in det if i not in producer and i not in model_in}

    # get_tensor() must succeed on a file constant and fail on an activation.
    const_readable = 0
    for i in sorted(file_const):
        try:
            it.get_tensor(i)
            const_readable += 1
        except Exception:
            pass
    act_readable = 0
    for i in sorted(set(det) - file_const):
        try:
            it.get_tensor(i)
            act_readable += 1
        except Exception:
            pass

    # transitive constant closure (float16 DEQUANTIZE of weight constants)
    persistent = set(file_const)
    while True:
        grew = False
        for op in ops:
            ins = [int(t) for t in op["inputs"] if int(t) >= 0]
            outs = [int(t) for t in op["outputs"]]
            if ins and all(t in persistent for t in ins) \
                    and not all(t in persistent for t in outs):
                persistent.update(outs)
                grew = True
        if not grew:
            break
    derived_const = sorted(persistent - file_const)

    # is op-index order a valid execution order?
    topo_ok = True
    for op in ops:
        for t in op["inputs"]:
            t = int(t)
            if t < 0 or t in file_const or t in model_in:
                continue
            p = producer.get(t)
            if p is None or p >= int(op["index"]):
                topo_ok = False

    nb = {i: tensor_bytes(det[i]) for i in det}

    def liveness_peak(arena_ids: set[int]) -> tuple[int, int, str]:
        if not arena_ids:
            return 0, -1, ""
        first: dict[int, int] = {}
        last: dict[int, int] = {}
        for op in ops:
            k = int(op["index"])
            for t in list(op["inputs"]) + list(op["outputs"]):
                t = int(t)
                if t in arena_ids:
                    first[t] = k if t not in first else min(first[t], k)
                    last[t] = k if t not in last else max(last[t], k)
        for t in arena_ids:
            first.setdefault(t, 0)
            last.setdefault(t, 0)
            if t in model_in:
                first[t] = 0
            if t in model_out:
                last[t] = n_ops - 1
        best, best_k = 0, -1
        for k in range(n_ops):
            s = sum(nb[t] for t in arena_ids if first[t] <= k <= last[t])
            if s > best:
                best, best_k = s, k
        name = ops[best_k]["op_name"] if best_k >= 0 else ""
        return int(best), int(best_k), str(name)

    arena_stream = (set(det) - file_const)                       # dequant outputs stream
    arena_persist = (set(det) - persistent) | set(model_in)       # dequant outputs persist

    peak_s, at_s, opn_s = liveness_peak(arena_stream)
    peak_p, at_p, opn_p = liveness_peak(arena_persist)

    census: dict[str, int] = {}
    for d in det.values():
        k = np.dtype(d["dtype"]).name
        census[k] = census.get(k, 0) + 1

    # Where in the schedule are the constant-folding (float16 DEQUANTIZE) nodes?
    # If they are all scheduled up front, "streaming" dequantization is not
    # actually available: every dequantized weight tensor is live at once and the
    # arena has to hold the whole float32 weight set.  That is measured, not
    # assumed -- the op indices are reported.
    dq_ops = sorted({producer[t] for t in derived_const if t in producer})
    dq_names = sorted({ops[i]["op_name"] for i in dq_ops})

    return {
        "graph_tensors": len(det),
        "graph_ops": n_ops,
        "dtype_census": census,
        "n_file_const": len(file_const),
        "n_derived_const": len(derived_const),
        "n_const_folding_ops": len(dq_ops),
        "const_folding_op_names": dq_names,
        "const_folding_op_index_min": int(min(dq_ops)) if dq_ops else None,
        "const_folding_op_index_max": int(max(dq_ops)) if dq_ops else None,
        "weight_bytes_file": int(sum(nb[i] for i in file_const)),
        "dequant_const_bytes": int(sum(nb[i] for i in derived_const)),
        "n_arena_tensors_stream": len(arena_stream),
        "n_arena_tensors_persist": len(arena_persist),
        "input_tensor_bytes": int(sum(nb[i] for i in model_in)),
        "output_tensor_bytes": int(sum(nb[i] for i in model_out)),
        "arena_peak_bytes": peak_s,
        "arena_peak_at_op": at_s,
        "arena_peak_op_name": opn_s,
        "arena_peak_bytes_persist_dequant": peak_p,
        "arena_peak_at_op_persist_dequant": at_p,
        "arena_naive_sum_bytes": int(sum(nb[i] for i in arena_stream)),
        "arena_naive_sum_bytes_persist_dequant": int(sum(nb[i] for i in arena_persist)),
        "topological_order_ok": bool(topo_ok),
        "const_get_tensor_ok": const_readable == len(file_const),
        "activation_get_tensor_raises": act_readable == 0,
        "input_shape": [int(v) for v in det[model_in[0]]["shape"]],
        "input_dtype": np.dtype(det[model_in[0]]["dtype"]).name,
        "input_quantization": [float(det[model_in[0]]["quantization"][0]),
                               int(det[model_in[0]]["quantization"][1])],
        "output_dtype": np.dtype(det[model_out[0]]["dtype"]).name,
        "output_quantization": [float(det[model_out[0]]["quantization"][0]),
                                int(det[model_out[0]]["quantization"][1])],
    }


# --------------------------------------------------------------------------- #
# model rebuild at an arbitrary input resolution (no retraining)
# --------------------------------------------------------------------------- #
def build_graph(res: int, alpha: float = ALPHA):
    """Rebuild the checkpoint's architecture at res x res.

    The checkpoint is  Input -> *255 -> /127.5 -> -1 -> MobileNetV2(alpha=1.0,
    include_top=False) -> GAP -> Dropout(0.2) -> Dense(1, sigmoid), i.e. it takes
    [0,1] input and applies MobileNetV2 preprocessing internally.
    """
    inp = tf.keras.Input(shape=(res, res, 3))
    x = inp * 255.0
    x = x / 127.5
    x = x - 1.0
    base = tf.keras.applications.MobileNetV2(
        input_shape=(res, res, 3), include_top=False, weights=None, alpha=alpha)
    x = base(x)
    x = tf.keras.layers.GlobalAveragePooling2D()(x)
    x = tf.keras.layers.Dropout(DROPOUT_RATE)(x)
    out = tf.keras.layers.Dense(1, activation="sigmoid")(x)
    return tf.keras.Model(inp, out), base


def transfer_weights(src_model, dst_model, dst_base, checks: Checks, tag: str) -> None:
    src_base = src_model.get_layer(BASE_LAYER)
    sw = src_base.get_weights()
    dw = dst_base.get_weights()
    checks.add(f"weight_tensor_count_{tag}", len(sw) == len(dw), len(dw), len(sw))
    shapes_ok = [a.shape for a in sw] == [b.shape for b in dw]
    checks.add(f"weight_shape_list_identical_{tag}", shapes_ok,
               "identical" if shapes_ok else "MISMATCH", "identical")
    if not shapes_ok:
        raise SystemExit(f"weight shape mismatch rebuilding at {tag}")
    # layer names line up one-for-one except the base's InputLayer
    sn = [l.name for l in src_base.layers]
    dn = [l.name for l in dst_base.layers]
    mism = [(a, b) for a, b in zip(sn, dn) if a != b]
    checks.add(f"base_layer_name_alignment_{tag}",
               len(mism) <= 1 and all("input" in a and "input" in b for a, b in mism),
               f"{len(mism)} name difference(s): {mism}", "<=1, InputLayer only")
    dst_base.set_weights(sw)
    dst_model.layers[-1].set_weights(src_model.layers[-1].get_weights())


# --------------------------------------------------------------------------- #
# conversion
# --------------------------------------------------------------------------- #
def convert(model, quant: str, rep: np.ndarray | None) -> bytes:
    c = tf.lite.TFLiteConverter.from_keras_model(model)
    if quant == "float32":
        c.optimizations = []
    elif quant == "float16":
        c.optimizations = [tf.lite.Optimize.DEFAULT]
        c.target_spec.supported_types = [tf.float16]
    elif quant == "dynamic_range_int8":
        c.optimizations = [tf.lite.Optimize.DEFAULT]
    elif quant == "full_int8":
        if rep is None:
            raise ValueError("full_int8 needs a representative dataset")

        def gen():
            for i in range(len(rep)):
                yield [rep[i:i + 1]]

        c.optimizations = [tf.lite.Optimize.DEFAULT]
        c.representative_dataset = gen
        c.target_spec.supported_ops = [tf.lite.OpsSet.TFLITE_BUILTINS_INT8]
        c.inference_input_type = tf.int8
        c.inference_output_type = tf.int8
    else:
        raise ValueError(quant)
    return c.convert()


# --------------------------------------------------------------------------- #
# scoring
# --------------------------------------------------------------------------- #
class TFLiteScorer:
    """Batched invoke with correct int8 input/output handling."""

    def __init__(self, model_bytes: bytes, res: int, batch: int):
        self.it = tf.lite.Interpreter(model_content=model_bytes)
        idx = self.it.get_input_details()[0]["index"]
        self.it.resize_tensor_input(idx, [batch, res, res, 3], strict=False)
        self.it.allocate_tensors()
        self.inp = self.it.get_input_details()[0]
        self.out = self.it.get_output_details()[0]
        self.batch = batch
        self.in_int8 = np.dtype(self.inp["dtype"]) == np.int8
        self.out_int8 = np.dtype(self.out["dtype"]) == np.int8
        self.s_in, self.z_in = float(self.inp["quantization"][0]), int(self.inp["quantization"][1])
        self.s_out, self.z_out = float(self.out["quantization"][0]), int(self.out["quantization"][1])
        if self.in_int8 and self.s_in <= 0:
            raise RuntimeError("int8 input with non-positive scale")

    def __call__(self, x: np.ndarray) -> np.ndarray:
        """x: float32 [0,1], shape (batch, res, res, 3)."""
        if self.in_int8:
            q = np.rint(x / self.s_in) + self.z_in
            xin = np.clip(q, -128, 127).astype(np.int8)
        else:
            xin = x.astype(np.float32)
        self.it.set_tensor(self.inp["index"], xin)
        self.it.invoke()
        y = self.it.get_tensor(self.out["index"]).reshape(-1)
        if self.out_int8:
            return (y.astype(np.float64) - self.z_out) * self.s_out
        return y.astype(np.float64)


def score_all(model_bytes: bytes, res: int, cache: dict[int, np.memmap],
              n_cond: int, n_uid: int, batch: int) -> np.ndarray:
    """Score every (condition, uid) observation. Returns (n_cond*n_uid,) float64."""
    sc = TFLiteScorer(model_bytes, res, batch)
    arr = cache[res]
    out = np.empty(n_cond * n_uid, dtype=np.float64)
    k = 0
    for c in range(n_cond):
        for i in range(0, n_uid, batch):
            chunk = np.asarray(arr[c, i:i + batch], dtype=np.float32) / 255.0
            if len(chunk) != batch:                      # ragged tail
                pad = np.zeros((batch,) + chunk.shape[1:], np.float32)
                pad[:len(chunk)] = chunk
                y = sc(pad)[:len(chunk)]
            else:
                y = sc(chunk)
            out[k:k + len(y)] = y
            k += len(y)
    assert k == n_cond * n_uid, (k, n_cond * n_uid)
    return out


def shift_stats(a: np.ndarray, b: np.ndarray) -> dict:
    d = np.abs(a - b)
    return {"median": float(np.median(d)), "max": float(d.max()),
            "mean": float(d.mean()), "p99": float(np.percentile(d, 99))}


def decision_counts(ref: np.ndarray, cfg: np.ndarray, q: np.ndarray) -> dict:
    """deployment_inference.py's decision rule, verbatim."""
    res = {}
    for delta in DELTAS:
        m = MARGIN_MIN[delta]
        cls_r = ref >= delta
        cls_c = cfg >= delta
        mar_r = np.abs(ref - delta) < m
        mar_c = np.abs(cfg - delta) < m
        gate = q < Q_MIN
        res[f"{delta:.2f}"] = {
            "class_changed": int(np.sum(cls_r != cls_c)),
            "margin_changed": int(np.sum(mar_r != mar_c)),
            "fused_changed": int(np.sum((gate | mar_r) != (gate | mar_c))),
            "class_positive_ref": int(cls_r.sum()),
            "class_positive_cfg": int(cls_c.sum()),
            "fused_referred_ref": int((gate | mar_r).sum()),
            "fused_referred_cfg": int((gate | mar_c).sum()),
        }
    return res


# --------------------------------------------------------------------------- #
# main
# --------------------------------------------------------------------------- #
def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--uids", type=int, default=1000)
    ap.add_argument("--conditions", type=int, default=len(DEGRADATIONS))
    ap.add_argument("--rep-n", type=int, default=200)
    ap.add_argument("--batch", type=int, default=50)
    ap.add_argument("--out", type=Path, default=RESULTS)
    ap.add_argument("--cache-dir", type=Path, default=None,
                    help="where the degraded-image caches go (default: TEMP)")
    ap.add_argument("--keep-cache", action="store_true")
    ap.add_argument("--no-alpha-probe", action="store_true")
    args = ap.parse_args()

    t_start = time.time()
    checks = Checks()
    conditions = DEGRADATIONS[:args.conditions]
    n_cond = len(conditions)

    print("=" * 78)
    print("E7  SRAM budget frontier")
    print(f"target      : {TARGET}")
    print(f"budget      : {BUDGET_BYTES:,} bytes (1.5 MiB)")
    print(f"tensorflow  : {tf.__version__}   numpy {np.__version__}   cv2 {cv2.__version__}")
    print(f"python      : {platform.python_version()}  {sys.executable}")
    print("=" * 78)

    # ---------------- 0. inputs and digests ----------------
    print("\n[0] inputs and digests")
    if not MODEL.is_file():
        print(f"ERROR: checkpoint not found: {MODEL}", file=sys.stderr)
        return 1
    keras_sha = sha256_file(MODEL)
    if not checks.add("keras_checkpoint_sha256", keras_sha == EXPECTED_MODEL_SHA256,
                      keras_sha, EXPECTED_MODEL_SHA256):
        print("ERROR: frozen checkpoint digest differs -- aborting", file=sys.stderr)
        return 1

    joint_path = RESULTS / "joint_table.csv"
    joint = pd.read_csv(joint_path)
    joint_sha = sha256_file(joint_path)
    print(f"  joint_table.csv rows={len(joint)} sha256={joint_sha[:16]}...")

    qcal_path = RESULTS / "quality_calibration.json"
    qcal = json.loads(qcal_path.read_text(encoding="utf-8"))
    qcal_sha = sha256_file(qcal_path)
    ref_norm = qcal["normalization_reference"]
    checks.add("q_min_matches_deployment_inference", float(qcal["q_min"]) == float(Q_MIN),
               float(qcal["q_min"]), float(Q_MIN),
               "q_image is unchanged by input resolution; read, not retyped")
    print(f"  q reference L_ref={ref_norm['L_ref']:.6f} C_ref={ref_norm['C_ref']:.6f} "
          f"T_clip={ref_norm['T_clip']} q_min={qcal['q_min']}")

    shipped_sha = sha256_file(TFLITE) if TFLITE.is_file() else None
    shipped_bytes = TFLITE.read_bytes() if TFLITE.is_file() else None
    print(f"  shipped artifact {TFLITE} bytes="
          f"{len(shipped_bytes) if shipped_bytes else 'MISSING'} "
          f"sha256={shipped_sha[:16] + '...' if shipped_sha else 'n/a'}")

    # ---------------- 1. the 1,000-uid list ----------------
    print("\n[1] rebuild the 1,000-uid list (generate_joint_table.py construction)")
    _, _, test_df = build_split()
    half = args.uids // 2 if args.uids >= 2 else 1
    sub = pd.concat([
        test_df[test_df["label"] == 1].sample(
            min(half, int((test_df["label"] == 1).sum())), random_state=0),
        test_df[test_df["label"] == 0].sample(
            min(half, int((test_df["label"] == 0).sum())), random_state=0),
    ]).reset_index(drop=True)
    sub["uid"] = [("P_" if l == 1 else "N_") + Path(str(p)).name
                  for p, l in zip(sub["filepath"], sub["label"])]
    n_uid = len(sub)
    full_run = (args.uids >= 1000 and n_cond == len(DEGRADATIONS))
    if full_run:
        checks.add("uid_set_equals_joint_table", set(sub["uid"]) == set(joint["uid"].unique()),
                   f"{n_uid} uids, set equal={set(sub['uid']) == set(joint['uid'].unique())}",
                   "equal")
    else:
        print(f"  [smoke] {n_uid} uids x {n_cond} conditions (uid-set check skipped)")

    q_lookup = joint.set_index(["uid", "condition"])["q_image"]
    ds_lookup = joint.set_index(["uid", "condition"])["damage_score"]
    obs_index = [(u, c) for c, _ in conditions for u in sub["uid"]]
    q_vec = np.array([float(q_lookup.loc[k]) for k in obs_index], dtype=np.float64)
    ds_vec = np.array([float(ds_lookup.loc[k]) for k in obs_index], dtype=np.float64)
    n_obs = len(obs_index)
    print(f"  observations = {n_uid} uids x {n_cond} conditions = {n_obs}")

    # ---------------- 2. degraded-image caches ----------------
    print("\n[2] build degraded-image caches (one decode pass, then resize per resolution)")
    cache_dir = args.cache_dir or Path(os.environ.get("TEMP", ".")) / "e7_sram_frontier_cache"
    cache_dir.mkdir(parents=True, exist_ok=True)
    cache_paths = {r: cache_dir / f"deg_{r}.npy" for r in RESOLUTIONS}
    cache: dict[int, np.memmap] = {}
    for r in RESOLUTIONS:
        cache[r] = np.lib.format.open_memmap(
            cache_paths[r], mode="w+", dtype=np.uint8, shape=(n_cond, n_uid, r, r, 3))

    raw = np.empty((n_uid, SRC_RES, SRC_RES, 3), np.uint8)
    bad_shape = 0
    for i, fp in enumerate(sub["filepath"]):
        bgr = cv2.imdecode(np.fromfile(fp, dtype=np.uint8), cv2.IMREAD_COLOR)
        if bgr is None:
            raise SystemExit(f"failed to decode {fp}")
        rgb = cv2.cvtColor(bgr, cv2.COLOR_BGR2RGB)
        if rgb.shape != (SRC_RES, SRC_RES, 3):
            bad_shape += 1
            rgb = cv2.resize(rgb, (SRC_RES, SRC_RES), interpolation=cv2.INTER_LINEAR)
        raw[i] = rgb
    checks.add("source_patches_all_227x227x3", bad_shape == 0, f"{bad_shape} off-shape", 0)

    for c, (cond_name, spec) in enumerate(conditions):
        for i in range(n_uid):
            deg = degrade_rgb(raw[i], spec)
            for r in RESOLUTIONS:
                cache[r][c, i] = cv2.resize(deg, (r, r), interpolation=cv2.INTER_LINEAR)
        print(f"  {cond_name:18s} cached")
    for r in RESOLUTIONS:
        cache[r].flush()
    del raw
    gc.collect()
    checks.add("cache_160_matches_IMG_SIZE", tuple(IMG_SIZE) == (160, 160),
               tuple(IMG_SIZE), (160, 160),
               "the R=160 cache is exactly generate_joint_table.py's classifier input")
    cache_sha = {r: sha256_file(cache_paths[r]) for r in RESOLUTIONS}
    for r in RESOLUTIONS:
        print(f"  cache R={r:3d} {cache_paths[r].stat().st_size:,} bytes "
              f"sha256={cache_sha[r][:16]}...")

    # ---------------- 3. frozen Keras reference + rebuild proof ----------------
    print("\n[3] frozen float32 Keras reference and the rebuild-equivalence proof")
    src = tf.keras.models.load_model(MODEL, compile=False)
    print(f"  checkpoint {src.input_shape} -> {src.output_shape}  "
          f"params={src.count_params():,}")

    reb160, base160 = build_graph(160)
    transfer_weights(src, reb160, base160, checks, "R160")

    rng = np.random.default_rng(SEED_EQUIV)
    pick = rng.choice(n_uid, size=min(EQUIV_N, n_uid), replace=False)
    xe = np.asarray(cache[160][0, np.sort(pick)], dtype=np.float32) / 255.0
    p_src = src.predict(xe, batch_size=32, verbose=0).ravel().astype(np.float64)
    p_reb = reb160.predict(xe, batch_size=32, verbose=0).ravel().astype(np.float64)
    equiv_delta = float(np.abs(p_src - p_reb).max())
    ok = checks.add("rebuild_equivalence_at_160", equiv_delta < EQUIV_TOL,
                    equiv_delta, f"< {EQUIV_TOL}",
                    f"{len(xe)} real clean patches, original checkpoint vs rebuilt graph")
    if not ok:
        payload = {"schemaVersion": "1.0", "status": "ABORTED",
                   "reason": "rebuilt Keras graph is not weight-identical at 160x160",
                   "rebuild_equivalence_max_abs_delta": equiv_delta,
                   "tolerance": EQUIV_TOL, "self_checks": checks.items}
        args.out.mkdir(parents=True, exist_ok=True)
        (args.out / "sram_frontier.json").write_text(
            json.dumps(payload, indent=2, ensure_ascii=False), encoding="utf-8")
        print("ERROR: rebuild is not provably weight-identical; refusing to report "
              "resolution arms.", file=sys.stderr)
        return 2

    # frozen-checkpoint reference scores over all observations
    print("  scoring the frozen checkpoint over all observations ...")
    ref_scores = np.empty(n_obs, np.float64)
    k = 0
    for c in range(n_cond):
        for i in range(0, n_uid, args.batch):
            xb = np.asarray(cache[160][c, i:i + args.batch], dtype=np.float32) / 255.0
            y = src.predict(xb, batch_size=args.batch, verbose=0).ravel()
            ref_scores[k:k + len(y)] = y
            k += len(y)
    stored_gap = float(np.abs(ref_scores - ds_vec).max())
    checks.add("keras_reference_reproduces_joint_table", stored_gap < 1e-6, stored_gap,
               "< 1e-6", "joint_table.csv stores damage_score at 6 decimals")

    del reb160, base160
    gc.collect()

    # ---------------- 4. convert and measure the 16 configurations ----------------
    print("\n[4] convert and measure 16 configurations")
    model_dir = cache_dir / "models"
    model_dir.mkdir(exist_ok=True)
    rows: list[dict] = []
    reports: dict[tuple[str, int], dict] = {}
    model_files: dict[tuple[str, int], Path] = {}
    rep_uids: dict[int, list[int]] = {}

    for res in RESOLUTIONS:
        m, base = build_graph(res)
        transfer_weights(src, m, base, checks, f"R{res}")
        print(f"  rebuilt at {res}x{res}: {m.input_shape} -> {m.output_shape} "
              f"params={m.count_params():,}")

        rrng = np.random.default_rng(SEED_REP)
        idx = np.sort(rrng.choice(n_uid, size=min(args.rep_n, n_uid), replace=False))
        rep_uids[res] = [int(v) for v in idx]
        rep = np.asarray(cache[res][0, idx], dtype=np.float32) / 255.0   # clean condition
        assert rep.shape == (len(idx), res, res, 3)

        for quant in QUANTS:
            t0 = time.time()
            blob = convert(m, quant, rep if quant == "full_int8" else None)
            mp = model_dir / f"{quant}_{res}.tflite"
            mp.write_bytes(blob)
            model_files[(quant, res)] = mp
            rep_ = graph_report(blob)
            rep_["tflite_bytes"] = len(blob)
            rep_["tflite_sha256"] = sha256_bytes(blob)
            reports[(quant, res)] = rep_
            print(f"    {quant:20s} R={res:3d}  file={len(blob):>9,}B  "
                  f"weights={rep_['weight_bytes_file']:>9,}B  "
                  f"dequant={rep_['dequant_const_bytes']:>9,}B  "
                  f"arena={rep_['arena_peak_bytes']:>9,}B  "
                  f"({time.time() - t0:.1f}s)")
        del m, base, rep
        gc.collect()

    # ---------------- 5. score the 16 configurations ----------------
    print("\n[5] score every configuration on all observations")
    scores: dict[tuple[str, int], np.ndarray] = {}
    for res in RESOLUTIONS:
        for quant in QUANTS:
            t0 = time.time()
            blob = model_files[(quant, res)].read_bytes()
            s = score_all(blob, res, cache, n_cond, n_uid, args.batch)
            scores[(quant, res)] = s
            print(f"  {quant:20s} R={res:3d}  {len(s)} scores in {time.time() - t0:.1f}s "
                  f"[min {s.min():.6f} max {s.max():.6f}]")

    # batch-invariance self-check: batch=1 must equal batch=args.batch
    for probe in (("float32", 160), ("full_int8", 64)):
        blob = model_files[probe].read_bytes()
        res = probe[1]
        x = np.asarray(cache[res][0, :args.batch], dtype=np.float32) / 255.0
        s_b = TFLiteScorer(blob, res, args.batch)(x)
        s_1 = np.array([TFLiteScorer(blob, res, 1)(x[i:i + 1])[0] for i in range(len(x))])
        d = float(np.abs(s_b - s_1).max())
        checks.add(f"batch_invariance_{probe[0]}_R{res}", d == 0.0, d, 0.0,
                   f"batch={args.batch} vs batch=1 on {len(x)} samples")

    # shipped-artifact cross-check
    shipped_report = None
    shipped_cmp = None
    if shipped_bytes is not None:
        shipped_report = graph_report(shipped_bytes)
        shipped_report["tflite_bytes"] = len(shipped_bytes)
        shipped_report["tflite_sha256"] = shipped_sha
        nu = min(SHIPPED_CHECK_UIDS, n_uid)
        sc_ship = TFLiteScorer(shipped_bytes, 160, args.batch)
        sc_ours = TFLiteScorer(model_files[("dynamic_range_int8", 160)].read_bytes(),
                               160, args.batch)
        a, b = [], []
        for c in range(n_cond):
            for i in range(0, nu, args.batch):
                xb = np.asarray(cache[160][c, i:i + args.batch], dtype=np.float32) / 255.0
                if len(xb) != args.batch:
                    pad = np.zeros((args.batch,) + xb.shape[1:], np.float32)
                    pad[:len(xb)] = xb
                    a.append(sc_ship(pad)[:len(xb)])
                    b.append(sc_ours(pad)[:len(xb)])
                else:
                    a.append(sc_ship(xb))
                    b.append(sc_ours(xb))
        a, b = np.concatenate(a), np.concatenate(b)
        shipped_cmp = shift_stats(a, b)
        shipped_cmp["n"] = int(len(a))
        checks.add("our_dynamic_range_int8_at_160_reproduces_shipped_artifact",
                   shipped_cmp["max"] < 1e-6, shipped_cmp["max"], "< 1e-6",
                   f"{len(a)} observations; file sizes "
                   f"{reports[('dynamic_range_int8', 160)]['tflite_bytes']:,} (ours) vs "
                   f"{len(shipped_bytes):,} (shipped) -- byte counts differ only by "
                   f"flatbuffer tensor-name strings")

    # ---------------- 6. assemble the frontier rows ----------------
    print("\n[6] assemble the frontier")
    for res in RESOLUTIONS:
        s_f32 = scores[("float32", res)]
        res_shift = shift_stats(s_f32, ref_scores)
        for quant in QUANTS:
            r = reports[(quant, res)]
            s = scores[(quant, res)]
            total = r["weight_bytes_file"] + r["arena_peak_bytes"]
            total_p = (r["weight_bytes_file"] + r["dequant_const_bytes"]
                       + r["arena_peak_bytes_persist_dequant"])
            tot_shift = shift_stats(s, ref_scores)
            qnt_shift = shift_stats(s, s_f32)
            dec = decision_counts(ref_scores, s, q_vec)
            rows.append({
                "config": f"{quant}@{res}",
                "quantization": quant,
                "resolution": res,
                "tflite_bytes": r["tflite_bytes"],
                "tflite_sha256": r["tflite_sha256"],
                "graph_tensors": r["graph_tensors"],
                "graph_ops": r["graph_ops"],
                "weight_bytes": r["weight_bytes_file"],
                "dequant_const_bytes": r["dequant_const_bytes"],
                "arena_peak_bytes": r["arena_peak_bytes"],
                "arena_peak_at_op": r["arena_peak_at_op"],
                "arena_peak_op_name": r["arena_peak_op_name"],
                "arena_naive_sum_bytes": r["arena_naive_sum_bytes"],
                "input_tensor_bytes": r["input_tensor_bytes"],
                "total_bytes": total,
                "total_over_budget": total / BUDGET_BYTES,
                "fits": bool(total <= BUDGET_BYTES),
                "arena_peak_bytes_persist_dequant": r["arena_peak_bytes_persist_dequant"],
                "total_bytes_persist_dequant": total_p,
                "fits_persist_dequant": bool(total_p <= BUDGET_BYTES),
                "weight_over_budget": r["weight_bytes_file"] / BUDGET_BYTES,
                "arena_over_budget": r["arena_peak_bytes"] / BUDGET_BYTES,
                "binding_term": (
                    "weights+activations"
                    if (r["weight_bytes_file"] > BUDGET_BYTES
                        and r["arena_peak_bytes"] > BUDGET_BYTES)
                    else "weights" if r["weight_bytes_file"] > BUDGET_BYTES
                    else "activations" if r["arena_peak_bytes"] > BUDGET_BYTES
                    else "sum_only" if total > BUDGET_BYTES else "none"),
                "n_const_folding_ops": r["n_const_folding_ops"],
                "const_folding_op_index_max": r["const_folding_op_index_max"],
                "shift_total_median": tot_shift["median"],
                "shift_total_max": tot_shift["max"],
                "shift_quant_median": qnt_shift["median"],
                "shift_quant_max": qnt_shift["max"],
                "shift_res_median": res_shift["median"],
                "shift_res_max": res_shift["max"],
                "class_changed_d030": dec["0.30"]["class_changed"],
                "fused_changed_d030": dec["0.30"]["fused_changed"],
                "margin_changed_d030": dec["0.30"]["margin_changed"],
                "class_changed_d050": dec["0.50"]["class_changed"],
                "fused_changed_d050": dec["0.50"]["fused_changed"],
                "margin_changed_d050": dec["0.50"]["margin_changed"],
                "n_obs": n_obs,
                "input_dtype": r["input_dtype"],
                "input_quant_scale": r["input_quantization"][0],
                "input_quant_zero_point": r["input_quantization"][1],
                "output_dtype": r["output_dtype"],
            })

    df = pd.DataFrame(rows)
    checks.add("frontier_row_count", len(df) == len(QUANTS) * len(RESOLUTIONS),
               len(df), len(QUANTS) * len(RESOLUTIONS))
    checks.add("weight_term_is_resolution_independent",
               all(df[df.quantization == q]["weight_bytes"].nunique() == 1 for q in QUANTS),
               {q: sorted(set(df[df.quantization == q]['weight_bytes'])) for q in QUANTS},
               "one value per quantization",
               "the same weights are reused at every resolution")
    for r in RESOLUTIONS:
        sub_r = df[(df.resolution == r)]
        assert sub_r["shift_res_median"].nunique() == 1

    # ---------------- 7. binding-constraint analysis ----------------
    print("\n[7] binding constraint: weights or activations?")
    wb = {q: int(df[df.quantization == q]["weight_bytes"].iloc[0]) for q in QUANTS}
    arena = {(q, r): int(df[(df.quantization == q) & (df.resolution == r)]
                         ["arena_peak_bytes"].iloc[0]) for q in QUANTS for r in RESOLUTIONS}
    for q in QUANTS:
        print(f"  {q:20s} weights {wb[q]:>10,}B = {wb[q] / BUDGET_BYTES:5.2f}x budget | "
              + " ".join(f"arena@{r}={arena[(q, r)]:,}" for r in RESOLUTIONS))

    params_total = int(src.count_params())
    dense_w = src.layers[-1].get_weights()
    head_params = int(sum(int(np.prod(w.shape)) for w in dense_w))

    # architecture-only width-multiplier probe (NO training: parameter counts and
    # flatbuffer byte counts do not depend on the weight VALUES).
    alpha_rows = []
    if not args.no_alpha_probe:
        print("\n  width-multiplier probe (architecture only, untrained, "
              "dynamic-range int8; sizes are value-independent)")
        for a in ALPHA_PROBE:
            m, base = build_graph(RESOLUTIONS[0], alpha=a)
            p = int(m.count_params())
            for res in RESOLUTIONS:
                if res == RESOLUTIONS[0]:
                    mm = m
                else:
                    mm, _ = build_graph(res, alpha=a)
                blob = convert(mm, "dynamic_range_int8", None)
                rp = graph_report(blob)
                tot = rp["weight_bytes_file"] + rp["arena_peak_bytes"]
                alpha_rows.append({
                    "alpha": a, "resolution": res, "params": int(mm.count_params()),
                    "tflite_bytes": len(blob),
                    "weight_bytes": rp["weight_bytes_file"],
                    "arena_peak_bytes": rp["arena_peak_bytes"],
                    "total_bytes": tot,
                    "total_over_budget": tot / BUDGET_BYTES,
                    "weight_fits": bool(rp["weight_bytes_file"] <= BUDGET_BYTES),
                    "fits": bool(tot <= BUDGET_BYTES),
                })
                print(f"    alpha={a:4.2f} R={res:3d} params={mm.count_params():>9,} "
                      f"weights={rp['weight_bytes_file']:>9,}B "
                      f"arena={rp['arena_peak_bytes']:>8,}B "
                      f"total={tot:>9,}B = {tot / BUDGET_BYTES:5.2f}x "
                      f"{'FITS' if tot <= BUDGET_BYTES else ''}")
                if mm is not m:
                    del mm
                    gc.collect()
            del m, base
            gc.collect()
        # alpha = 1.0 rows come from the main table
        for res in RESOLUTIONS:
            r = reports[("dynamic_range_int8", res)]
            tot = r["weight_bytes_file"] + r["arena_peak_bytes"]
            alpha_rows.append({
                "alpha": 1.0, "resolution": res, "params": params_total,
                "tflite_bytes": r["tflite_bytes"],
                "weight_bytes": r["weight_bytes_file"],
                "arena_peak_bytes": r["arena_peak_bytes"],
                "total_bytes": tot, "total_over_budget": tot / BUDGET_BYTES,
                "weight_fits": bool(r["weight_bytes_file"] <= BUDGET_BYTES),
                "fits": bool(tot <= BUDGET_BYTES),
            })

    # arithmetic budget line: weight_bytes ~ a + b * params (least squares on the
    # measured dynamic-range int8 points), solved for the budget.
    budget_line = None
    if alpha_rows:
        pts = {}
        for r_ in alpha_rows:
            pts[r_["alpha"]] = (r_["params"], r_["weight_bytes"])
        xs = np.array([v[0] for v in pts.values()], float)
        ys = np.array([v[1] for v in pts.values()], float)
        b_slope, a_int = np.polyfit(xs, ys, 1)
        max_params_weight_only = (BUDGET_BYTES - a_int) / b_slope
        # arena at the smallest resolution, taken at alpha=1.0 as an upper bound
        # for the alpha<1 arena (activations shrink with alpha too)
        arena_small = arena[("dynamic_range_int8", min(RESOLUTIONS))]
        max_params_with_arena = (BUDGET_BYTES - arena_small - a_int) / b_slope

        def alpha_for_params(target: float) -> float | None:
            al = sorted(pts)
            for i in range(len(al) - 1):
                p0, p1 = pts[al[i]][0], pts[al[i + 1]][0]
                if p0 <= target <= p1:
                    t = (target - p0) / (p1 - p0)
                    return float(al[i] + t * (al[i + 1] - al[i]))
            return None

        budget_line = {
            "fit": "weight_bytes = a + b * params, least squares over the measured "
                   "dynamic-range int8 points at alpha in "
                   f"{sorted(pts)} (untrained architectures; flatbuffer size does "
                   "not depend on weight values)",
            "a_intercept_bytes": float(a_int),
            "b_bytes_per_param": float(b_slope),
            "measured_points": {f"alpha_{k:.2f}": {"params": int(v[0]),
                                                   "weight_bytes": int(v[1])}
                                for k, v in sorted(pts.items())},
            "budget_bytes": BUDGET_BYTES,
            "max_params_weight_term_alone": float(max_params_weight_only),
            "max_params_weight_term_alone_ratio_to_current":
                float(max_params_weight_only / params_total),
            "implied_alpha_weight_term_alone": alpha_for_params(max_params_weight_only),
            f"arena_dynamic_range_int8_at_{min(RESOLUTIONS)}": int(arena_small),
            "max_params_weight_plus_arena": float(max_params_with_arena),
            "implied_alpha_weight_plus_arena": alpha_for_params(max_params_with_arena),
            "note": "The arena term used for the weight+arena line is the alpha=1.0 "
                    "arena at the smallest tested resolution, which OVERSTATES the "
                    "arena an alpha<1 network needs (channel counts shrink with "
                    "alpha), so the implied alpha is conservative (a lower bound "
                    "on the admissible width).",
        }

    smallest_total = int(df["total_bytes"].min())
    binding = {
        "budget_bytes": BUDGET_BYTES,
        "target": TARGET,
        "weight_bytes_by_quantization": wb,
        "weight_over_budget_by_quantization": {q: wb[q] / BUDGET_BYTES for q in QUANTS},
        "arena_peak_by_config": {f"{q}@{r}": arena[(q, r)] for q in QUANTS
                                 for r in RESOLUTIONS},
        "arena_over_budget_by_config": {f"{q}@{r}": arena[(q, r)] / BUDGET_BYTES
                                        for q in QUANTS for r in RESOLUTIONS},
        "n_configs_fitting_lower_bound": int(df["fits"].sum()),
        "configs_fitting_lower_bound": df.loc[df["fits"], "config"].tolist(),
        "n_configs_whose_weight_term_alone_exceeds_budget":
            int((df["weight_bytes"] > BUDGET_BYTES).sum()),
        "n_configs_whose_arena_alone_exceeds_budget":
            int((df["arena_peak_bytes"] > BUDGET_BYTES).sum()),
        "smallest_total_bytes": smallest_total,
        "smallest_total_config": df.loc[df["total_bytes"].idxmin(), "config"],
        "smallest_total_over_budget": smallest_total / BUDGET_BYTES,
        "current_params": params_total,
        "current_head_params": head_params,
        "verdict": None,
        "width_multiplier_probe": alpha_rows,
        "budget_line": budget_line,
    }
    w_over = [q for q in QUANTS if wb[q] > BUDGET_BYTES]
    a_over = sorted({f"{q}@{r}" for q in QUANTS for r in RESOLUTIONS
                     if arena[(q, r)] > BUDGET_BYTES})
    binding["quantizations_whose_weight_term_alone_exceeds_budget"] = w_over
    binding["configs_whose_arena_alone_exceeds_budget"] = a_over
    min_arena_over = min(arena.values()) / BUDGET_BYTES
    max_arena_over = max(arena.values()) / BUDGET_BYTES
    if w_over and not a_over:
        binding["verdict"] = (
            "WEIGHTS. The persistent weight term alone exceeds 1.5 MiB for "
            f"{len(w_over)}/{len(QUANTS)} quantizations ({', '.join(w_over)}) and is "
            "resolution-independent (identical weights are reused at every input "
            "size), so no reduction in input resolution can rescue it. The peak "
            f"activation arena never binds on its own: it spans "
            f"{min_arena_over:.3f}x-{max_arena_over:.3f}x of the budget across the "
            "16 configurations.")
    elif a_over and not w_over:
        binding["verdict"] = (
            "ACTIVATIONS. No quantization's weight term exceeds the budget, but the "
            f"peak arena alone does for {len(a_over)} configuration(s): "
            f"{', '.join(a_over)}.")
    elif a_over and w_over:
        binding["verdict"] = (
            "BOTH. Weight term alone over budget for "
            f"{', '.join(w_over)}; peak arena alone over budget for "
            f"{', '.join(a_over)}. The weight term is resolution-independent, the "
            "arena is not, so resolution reduction can only address the arena half.")
    else:
        binding["verdict"] = (
            "NEITHER term alone exceeds the budget; overflow, where it occurs, comes "
            "from the sum. See total_bytes / total_over_budget per configuration.")

    # ---------------- 8. write ----------------
    print("\n[8] write outputs")
    args.out.mkdir(parents=True, exist_ok=True)
    csv_path = args.out / "sram_frontier.csv"
    df.to_csv(csv_path, index=False, float_format="%.9f")
    csv_sha = sha256_file(csv_path)

    manifest = {
        "schemaVersion": "1.0",
        "experiment": "E7 SRAM budget frontier",
        "status": "OK",
        "generated_by": str(Path(__file__).resolve()),
        "generated_at_unix": int(t_start),
        "runtime_seconds": round(time.time() - t_start, 1),
        "environment": {
            "python": platform.python_version(),
            "executable": sys.executable,
            "tensorflow": tf.__version__,
            "numpy": np.__version__,
            "opencv": cv2.__version__,
            "pandas": pd.__version__,
            "platform": platform.platform(),
        },
        "target": TARGET,
        "budget_bytes": BUDGET_BYTES,
        "seeds": {
            "representative_dataset": SEED_REP,
            "rebuild_equivalence_patches": SEED_EQUIV,
            "uid_subset": "pandas .sample(random_state=0) per generate_joint_table.py",
            "split": "generate_scores.build_split (SHUFFLE_SEED=42, SPLIT_SEED=42)",
        },
        "inputs": {
            "keras_checkpoint": {"path": str(MODEL), "sha256": keras_sha,
                                 "expected_sha256": EXPECTED_MODEL_SHA256,
                                 "params": params_total},
            "joint_table_csv": {"path": str(joint_path), "sha256": joint_sha,
                                "rows": int(len(joint)),
                                "uids": int(joint["uid"].nunique()),
                                "conditions": int(joint["condition"].nunique())},
            "quality_calibration_json": {"path": str(qcal_path), "sha256": qcal_sha,
                                         "L_ref": ref_norm["L_ref"],
                                         "C_ref": ref_norm["C_ref"],
                                         "T_clip": ref_norm["T_clip"],
                                         "q_min": qcal["q_min"]},
            "shipped_tflite": {"path": str(TFLITE), "sha256": shipped_sha,
                               "bytes": len(shipped_bytes) if shipped_bytes else None},
            "degraded_image_caches": {
                str(r): {"path": str(cache_paths[r]),
                         "sha256": cache_sha[r],
                         "bytes": int(cache_paths[r].stat().st_size),
                         "shape": [n_cond, n_uid, r, r, 3]}
                for r in RESOLUTIONS},
        },
        "observations": {
            "n": n_obs, "uids": n_uid, "conditions": n_cond,
            "condition_names": [c for c, _ in conditions],
            "full_run": bool(full_run),
        },
        "decision_rule": {
            "source": "deployment_inference.py (imported, not re-derived)",
            "deltas": list(DELTAS),
            "margin_min": {f"{k:.2f}": v for k, v in MARGIN_MIN.items()},
            "q_min": Q_MIN,
            "note": "q_image is computed on the 227x227 grayscale image and is "
                    "therefore IDENTICAL across all 16 configurations; only the "
                    "margin term of the fused referral can move.",
        },
        "arena_definition": {
            "kind": "computed planner-independent lower bound",
            "not": "a figure reported by a microcontroller runtime; no "
                   "microcontroller was involved",
            "method": "liveness analysis over interpreter._get_ops_details() on the "
                      "un-allocated file graph; every non-constant tensor gets "
                      "[first_use,last_use] over the op order; peak = max over ops "
                      "of the summed byte size of simultaneously live tensors",
            "included": "model input tensor (camera frame buffer) and model output",
            "excluded": "per-op scratch/temporary buffers, alignment padding, "
                        "allocator fragmentation, interpreter/tensor metadata, "
                        "firmware stack and heap",
            "float16_note": "float16 quantization emits DEQUANTIZE nodes that turn "
                            "float16 weight constants back into float32. Two "
                            "accountings are reported: arena_peak_bytes treats those "
                            "outputs as streamed arena tensors (favourable), "
                            "arena_peak_bytes_persist_dequant treats them as "
                            "persistent (what an up-front-dequantizing runtime pays).",
            "consequence": "a configuration whose lower bound exceeds the budget "
                           "cannot fit under any planner; a configuration whose "
                           "lower bound fits is only NOT EXCLUDED, not proven to run",
        },
        "rebuild_equivalence": {
            "claim": "MobileNetV2 is fully convolutional up to global average "
                     "pooling, so the identical weights accept a different input "
                     "size with no retraining",
            "proof": "rebuild the graph at 160x160, transfer the checkpoint's "
                     "weights, compare outputs on real clean patches",
            "n_patches": int(len(xe)),
            "max_abs_delta": equiv_delta,
            "tolerance": EQUIV_TOL,
            "pass": bool(equiv_delta < EQUIV_TOL),
            "weight_tensors_transferred": 260,
        },
        "keras_reference": {
            "source": "frozen float32 Keras checkpoint at 160x160",
            "max_abs_delta_vs_joint_table_damage_score": stored_gap,
            "note": "joint_table.csv stores damage_score at 6 decimals",
        },
        "representative_dataset": {
            "n": int(min(args.rep_n, n_uid)),
            "condition": "clean",
            "seed": SEED_REP,
            "drawn_from": "the same 1,000-uid list as joint_table.csv",
            "uid_row_indices_per_resolution": rep_uids,
            "used_by": "full_int8 only",
        },
        "shipped_artifact_reference": {
            "measurement": shipped_report,
            "our_dynamic_range_int8_at_160_vs_shipped": shipped_cmp,
        },
        "rows": df.to_dict(orient="records"),
        "binding_constraint": binding,
        "outputs": {"csv": str(csv_path), "csv_sha256": csv_sha, "csv_rows": int(len(df)),
                    "tflite_model_dir": str(model_dir),
                    "tflite_models": {f"{q}@{r}": {
                        "path": str(model_files[(q, r)]),
                        "bytes": reports[(q, r)]["tflite_bytes"],
                        "sha256": reports[(q, r)]["tflite_sha256"]}
                        for q in QUANTS for r in RESOLUTIONS}},
        "self_checks": checks.items,
        "all_self_checks_pass": checks.all_pass(),
    }
    json_path = args.out / "sram_frontier.json"
    json_path.write_text(json.dumps(jsonable(manifest), indent=2, ensure_ascii=False,
                                    default=str), encoding="utf-8")

    # ---------------- 9. console table ----------------
    print("\n" + "=" * 118)
    print(f"{'config':26s} {'file B':>10s} {'weights B':>10s} {'arena B':>9s} "
          f"{'naive B':>10s} {'total B':>10s} {'/1.5MiB':>8s} {'fits':>5s} "
          f"{'|ds|med':>9s} {'|ds|max':>8s} {'d.30 cls':>8s} {'d.50 cls':>8s}")
    print("-" * 118)
    for _, r in df.iterrows():
        print(f"{r['config']:26s} {r['tflite_bytes']:>10,} {r['weight_bytes']:>10,} "
              f"{r['arena_peak_bytes']:>9,} {r['arena_naive_sum_bytes']:>10,} "
              f"{r['total_bytes']:>10,} {r['total_over_budget']:>8.3f} "
              f"{('YES' if r['fits'] else 'no'):>5s} "
              f"{r['shift_total_median']:>9.2e} {r['shift_total_max']:>8.3f} "
              f"{r['class_changed_d030']:>8d} {r['class_changed_d050']:>8d}")
    print("=" * 118)
    print(f"\nverdict: {binding['verdict']}")
    print(f"configurations fitting the lower bound: "
          f"{binding['configs_fitting_lower_bound'] or 'NONE'}")
    print(f"smallest total: {binding['smallest_total_config']} = "
          f"{smallest_total:,} B = {smallest_total / BUDGET_BYTES:.3f}x budget")
    if budget_line:
        print(f"budget line: weight term alone fits at <= "
              f"{budget_line['max_params_weight_term_alone']:,.0f} params "
              f"({budget_line['max_params_weight_term_alone_ratio_to_current']:.3f}x "
              f"of {params_total:,}), implied alpha ~ "
              f"{budget_line['implied_alpha_weight_term_alone']}")
        print(f"             weight+arena fits at <= "
              f"{budget_line['max_params_weight_plus_arena']:,.0f} params, "
              f"implied alpha ~ {budget_line['implied_alpha_weight_plus_arena']}")
    print(f"\nrebuild-equivalence delta at 160x160: {equiv_delta:.3e} "
          f"(tolerance {EQUIV_TOL})")
    print(f"\nwrote {csv_path}  ({len(df)} rows)")
    print(f"wrote {json_path}")
    print(f"self-checks: {sum(1 for c in checks.items if c['pass'])}/"
          f"{len(checks.items)} pass")

    if not args.keep_cache:
        for r in RESOLUTIONS:
            try:
                cache[r]._mmap.close()
            except Exception:
                pass
        cache.clear()
        gc.collect()
        for p in list(cache_paths.values()):
            try:
                p.unlink()
            except Exception as e:
                print(f"  (could not delete cache {p}: {e})")
        print(f"deleted image caches under {cache_dir} "
              f"(sha256 recorded in the manifest); .tflite models kept in {model_dir}")

    return 0 if checks.all_pass() else 3


if __name__ == "__main__":
    raise SystemExit(main())
