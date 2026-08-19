#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""E8 step 4 -- host-side expected outputs for the on-device patterns.

The firmware synthesises its own inputs so that no image has to be pushed over
the serial link before the arithmetic can be checked.  This reproduces those
patterns bit-for-bit on the host, runs the TFLite *reference* interpreter, and
prints what the board must print.  It also prints the FNV-1a hash of each input
so that a device/host comparison cannot be fooled by the board scoring a
different input than the one the host scored.
"""
from __future__ import annotations

import io
import json
import os
import sys
from pathlib import Path

os.environ.setdefault("TF_CPP_MIN_LOG_LEVEL", "3")
import numpy as np
import tensorflow as tf

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
from export_plan import TFLITE, read_graph, RESULTS  # noqa: E402


def make_pattern(p: int, n: int) -> np.ndarray:
    """Mirror of fillInput() in QOnDevice.ino."""
    if p == 0:
        return np.full(n, -128, np.int8)
    if p == 1:
        return np.full(n, 127, np.int8)
    s = np.uint32(2463534242 + p)
    out = np.empty(n, np.int8)
    for i in range(n):
        s ^= np.uint32(s << np.uint32(13))
        s ^= np.uint32(s >> np.uint32(17))
        s ^= np.uint32(s << np.uint32(5))
        out[i] = np.int8(np.uint8(s & np.uint32(0xFF)))
    return out


def fnv1a(b: np.ndarray) -> int:
    h = np.uint32(2166136261)
    for v in b.view(np.uint8):
        h ^= np.uint32(v)
        h = np.uint32(h * np.uint32(16777619))
    return int(h)


def main() -> int:
    blob = TFLITE.read_bytes()
    tensors, ops, gin, gout = read_graph(blob)
    it = tf.lite.Interpreter(
        model_content=blob,
        experimental_op_resolver_type=tf.lite.experimental.OpResolverType.BUILTIN_REF)
    it.allocate_tensors()
    inp = it.get_input_details()[0]
    out = it.get_output_details()[0]
    shape = list(inp["shape"])
    n = int(np.prod(shape))
    o_scale = float(out["quantization"][0])
    o_zp = int(out["quantization"][1])

    rows = []
    print(f"input {shape} = {n:,} int8; output scale={o_scale!r} zp={o_zp}")
    print(f"{'pat':>3} {'in_fnv1a':>10} {'out_int8':>9} {'damage_score':>13}")
    for p in range(4):
        x = make_pattern(p, n)
        h = fnv1a(x)
        it.set_tensor(inp["index"], x.reshape(shape))
        it.invoke()
        y = int(it.get_tensor(out["index"]).reshape(-1)[0])
        score = (y - o_zp) * o_scale
        print(f"{p:>3} {h:>10X} {y:>9} {score:>13.6f}")
        rows.append({"pattern": p, "in_fnv1a": f"{h:X}", "out_int8": y,
                     "damage_score": score})

    (RESULTS / "ondevice_expected.json").write_text(json.dumps({
        "tflite": TFLITE.name,
        "interpreter": "BUILTIN_REF (no XNNPACK delegate)",
        "output_scale": o_scale, "output_zero_point": o_zp,
        "rows": rows,
    }, indent=2), encoding="utf-8")
    print(f"\nwrote {RESULTS / 'ondevice_expected.json'}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
