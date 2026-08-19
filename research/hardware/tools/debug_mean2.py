#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""Identify TFLite's int8 MEAN exactly by fitting it as a function of one integer.

For this op every constant (scales, zero points, N) is fixed, so the output of a
channel depends only on the int32 sum of that channel's 25 input values.  The
sum ranges over [-3200, 3175], i.e. 6,376 possible values, so the op is a small
integer->integer function that can be *identified*, not guessed.

Step 1 tabulates the true function from the interpreter over many random inputs.
Step 2 tests candidate closed forms against every observed point.  A candidate
that matches on thousands of distinct sums, including both signs and the
saturating ends, is the implementation.
"""
from __future__ import annotations

import os
import sys
from pathlib import Path

os.environ.setdefault("TF_CPP_MIN_LOG_LEVEL", "3")
import numpy as np
import tensorflow as tf

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
from export_plan import TFLITE, read_graph, quantize_multiplier, mbqm  # noqa: E402

MEAN_IN, MEAN_OUT = 175, 176
F32 = np.float32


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
    _, ih, iw, _ = xt.shape
    N = ih * iw

    # ---- step 1: tabulate the true function --------------------------------
    table: dict[int, int] = {}
    conflicts = 0
    rng = np.random.default_rng(11)
    for trial in range(12):
        x = rng.integers(-128, 128, size=list(inp["shape"]),
                         dtype=np.int64).astype(np.int8)
        it.set_tensor(inp["index"], x)
        it.invoke()
        s = it.get_tensor(MEAN_IN)[0].astype(np.int64).sum(axis=(0, 1))
        y = it.get_tensor(MEAN_OUT).reshape(-1).astype(np.int64)
        for a, b in zip(s.tolist(), y.tolist()):
            if a in table and table[a] != b:
                conflicts += 1
            table[a] = b
    sums = np.array(sorted(table), dtype=np.int64)
    outs = np.array([table[int(k)] for k in sums], dtype=np.int64)
    print(f"observed {len(table):,} distinct sums in [{sums.min()}, {sums.max()}], "
          f"conflicts={conflicts}")
    if conflicts:
        print("[FATAL] output is not a function of the sum alone")
        return 3

    scale = i_scale / o_scale
    m_n, s_n = quantize_multiplier(i_scale / (o_scale * N))

    def rnd_away(v):                 # std::round: half away from zero
        return np.where(v >= 0, np.floor(v + 0.5), np.ceil(v - 0.5))

    cands = {}

    # float64 forms
    cands["f64 round(sum/N*scale + (-zp*scale)) + ozp"] = \
        rnd_away(sums / N * scale + (-i_zp * scale)) + o_zp
    cands["f64 round(sum*scale/N) + round(-zp*scale) + ozp"] = \
        rnd_away(sums * scale / N) + rnd_away(np.array(-i_zp * scale)) + o_zp

    # float32 forms, mirroring reference_ops::QuantizedMeanOrSum
    s32 = F32(scale)
    bias32 = F32(-i_zp) * s32
    mean32 = (sums.astype(F32) / F32(N)).astype(F32)
    cands["f32 round(mean*scale + bias) + ozp"] = \
        rnd_away((mean32 * s32 + bias32).astype(F32)) + o_zp
    cands["f32 trunc(mean*scale + bias + 0.5) + ozp"] = \
        np.trunc((mean32 * s32 + bias32 + F32(0.5)).astype(F32)) + o_zp
    cands["f32 trunc(mean*scale + (bias+0.5)) + ozp"] = \
        np.trunc((mean32 * s32 + (bias32 + F32(0.5))).astype(F32)) + o_zp
    biasp = (F32(-i_zp) * s32 * F32(N) + F32(0.5)).astype(F32)
    cands["f32 round(mean*scale + bias*N+0.5) + ozp"] = \
        rnd_away((mean32 * s32 + biasp).astype(F32)) + o_zp

    # integer forms
    cands["int MBQM(sum - N*zp) + ozp"] = mbqm(sums - N * i_zp, m_n, s_n) + o_zp
    t = F32(i_zp) * F32(i_scale) / F32(o_scale)
    t = t + F32(0.5) if t > 0 else t - F32(0.5)
    cands["int MBQM(sum) + (ozp - trunc(t))"] = \
        mbqm(sums, m_n, s_n) + (o_zp - int(np.int32(t)))

    # float32 with the multiply-before-divide order
    cands["f32 round(sum*scale/N + bias) + ozp"] = \
        rnd_away(((sums.astype(F32) * s32).astype(F32) / F32(N) + bias32).astype(F32)) + o_zp

    # integer bias: requantize the zero-point term with the same multiplier
    bias_int = o_zp - int(mbqm(np.array([N * i_zp]), m_n, s_n)[0])
    cands[f"int MBQM(sum) + (ozp - MBQM(N*zp))={bias_int}"] = \
        mbqm(sums, m_n, s_n) + bias_int

    # the same, but with the sum offset applied inside the requantization and
    # the *rounding* done once (this is what a fused kernel would do)
    cands["int MBQM(sum) - MBQM(N*zp) + ozp"] = \
        mbqm(sums, m_n, s_n) - mbqm(np.array([N * i_zp]), m_n, s_n)[0] + o_zp

    print("\ncandidate                                        mismatches / "
          f"{len(sums):,}   max|delta|")
    best = None
    for k, v in cands.items():
        v = np.clip(v, -128, 127).astype(np.int64)
        bad = int((v != outs).sum())
        d = int(np.abs(v - outs).max())
        flag = ""
        if bad == 0:
            flag = "   <== EXACT"
            best = k
        print(f"  {k:46s} {bad:6d}          {d}{flag}")

    if best is None:
        print("\nno candidate is exact; disagreements for the two closest forms:")
        ranked = sorted(cands, key=lambda kk: int(
            (np.clip(cands[kk], -128, 127).astype(np.int64) != outs).sum()))
        for k in ranked[:2]:
            v = np.clip(cands[k], -128, 127).astype(np.int64)
            idx = np.flatnonzero(v != outs)
            print(f"\n  ({k})  {len(idx)} bad")
            print("     sum  want   got   exact_real   frac    sign")
            for i in idx[:12]:
                s = int(sums[i])
                exact = (s / N - i_zp) * scale + o_zp
                print(f"  {s:6d} {int(outs[i]):5d} {int(v[i]):5d} "
                      f"{exact:12.6f}  {exact - np.floor(exact):6.3f}  "
                      f"{'neg' if s < 0 else 'pos'}")
            neg = int((sums[idx] < 0).sum())
            print(f"     negative sums among failures: {neg}/{len(idx)}")
        return 4
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
