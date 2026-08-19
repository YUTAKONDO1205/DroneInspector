#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""Solve for TFLite's int8 MEAN by comparing candidate formulas against it.

Guessing at a reference kernel and shipping the guess is how a one-LSB error
reaches a conclusion.  This enumerates the plausible formulations and reports
which one reproduces the interpreter exactly, on real graph data.
"""
from __future__ import annotations

import io
import os
import sys
from pathlib import Path

os.environ.setdefault("TF_CPP_MIN_LOG_LEVEL", "3")
import numpy as np
import tensorflow as tf

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
# export_plan re-wraps sys.stdout on import; wrapping it here too would leave the
# first wrapper to be collected and close the underlying buffer.
from export_plan import (TFLITE, read_graph, quantize_multiplier, mbqm)  # noqa: E402

MEAN_IN, MEAN_OUT = 175, 176


def main() -> int:
    blob = TFLITE.read_bytes()
    tensors, ops, gin, gout = read_graph(blob)
    it = tf.lite.Interpreter(
        model_content=blob, experimental_preserve_all_tensors=True,
        experimental_op_resolver_type=tf.lite.experimental.OpResolverType.BUILTIN_REF)
    it.allocate_tensors()
    inp = it.get_input_details()[0]

    xt, ot = tensors[MEAN_IN], tensors[MEAN_OUT]
    i_scale, i_zp = float(xt.scales[0]), int(xt.zps[0])
    o_scale, o_zp = float(ot.scales[0]), int(ot.zps[0])
    _, ih, iw, ch = xt.shape
    n = ih * iw
    print(f"in  scale={i_scale!r} zp={i_zp} shape={xt.shape}")
    print(f"out scale={o_scale!r} zp={o_zp} shape={ot.shape}  N={n}")

    m_n, s_n = quantize_multiplier(i_scale / (o_scale * n))
    m_1, s_1 = quantize_multiplier(i_scale / o_scale)
    print(f"multiplier(in/(N*out)) = ({m_n}, {s_n})")
    print(f"multiplier(in/out)     = ({m_1}, {s_1})")

    rng = np.random.default_rng(7)
    tally = {}
    for trial in range(4):
        x = rng.integers(-128, 128, size=list(inp["shape"]), dtype=np.int64).astype(np.int8)
        it.set_tensor(inp["index"], x)
        it.invoke()
        a = it.get_tensor(MEAN_IN)[0].astype(np.int64)      # (5,5,1280)
        want = it.get_tensor(MEAN_OUT).reshape(-1).astype(np.int64)
        raw = a.sum(axis=(0, 1))
        cent = (a - i_zp).sum(axis=(0, 1))

        cands = {}

        # A: raw sum, requantize, add float-rounded zero-point bias (float32)
        t = np.float32(i_zp) * np.float32(i_scale) / np.float32(o_scale)
        t = t + np.float32(0.5) if t > 0 else t - np.float32(0.5)
        biasA = int(o_zp) - int(np.int32(t))
        cands["A raw+MBQM+bias(f32,trunc)"] = mbqm(raw, m_n, s_n) + biasA

        # A2: same but bias rounded in double
        t2 = float(i_zp) * float(i_scale) / float(o_scale)
        t2 = t2 + 0.5 if t2 > 0 else t2 - 0.5
        biasA2 = int(o_zp) - int(t2)
        cands["A2 raw+MBQM+bias(f64,trunc)"] = mbqm(raw, m_n, s_n) + biasA2

        # B: zero-point-centred sum, requantize, add out_zp
        cands["B centred+MBQM+out_zp"] = mbqm(cent, m_n, s_n) + o_zp

        # C: float mean then float requantize, round-half-away-from-zero
        meanf = raw.astype(np.float64) / n
        cands["C float mean, round"] = np.floor(
            (meanf - i_zp) * i_scale / o_scale + 0.5).astype(np.int64) + o_zp

        # D: integer divide the sum by N first, then requantize per element
        cands["D MBQM(raw)/N"] = mbqm(raw, m_1, s_1) // n + o_zp

        # E: float32 accumulate as TFLite's QuantizedMeanOrSum does
        scale32 = np.float32(i_scale) / np.float32(o_scale)
        bias32 = -np.float32(i_zp) * scale32
        vf = raw.astype(np.float32) / np.float32(n)
        cands["E f32 mean*scale+bias, round"] = np.array(
            [int(np.rint(v * scale32 + bias32 + np.float32(o_zp))) for v in vf],
            dtype=np.int64)

        for k, v in cands.items():
            v = np.clip(v, -128, 127)
            d = int(np.abs(v - want).max())
            nb = int((v != want).sum())
            tally.setdefault(k, []).append((d, nb))

    print("\ncandidate                        max|delta| (per trial)   #mismatch/1280")
    for k, rows in tally.items():
        ds = ",".join(str(d) for d, _ in rows)
        ns = ",".join(str(m) for _, m in rows)
        flag = "  <== EXACT" if all(d == 0 for d, _ in rows) else ""
        print(f"  {k:34s} [{ds}]   [{ns}]{flag}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
