#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""Solve TFLite's int8 MEAN by residual analysis.

If the kernel is  out = clamp(f(sum) + B)  for a known f and an unknown integer
B, then V - f(S) is constant over every unsaturated observation.  Computing that
residual for each candidate f identifies both f and B in one pass, instead of
proposing whole closed forms and scoring them.
"""
from __future__ import annotations

import collections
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
    tensors, _, _, _ = read_graph(blob)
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

    table: dict[int, int] = {}
    conflicts = 0
    rng = np.random.default_rng(1234)
    for _ in range(24):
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
    S_all = np.array(sorted(table), np.int64)
    V_all = np.array([table[int(k)] for k in S_all], np.int64)
    keep = (V_all > -128) & (V_all < 127)
    S, V = S_all[keep], V_all[keep]
    print(f"{len(S_all):,} distinct sums (conflicts={conflicts}), "
          f"{len(S):,} unsaturated, S in [{S.min()}, {S.max()}]")

    ratio = i_scale / o_scale
    m_n, s_n = quantize_multiplier(i_scale / (N * o_scale))
    m_r, s_r = quantize_multiplier(ratio)
    print(f"multiplier(in/(N*out)) = ({m_n}, {s_n})")

    def f32_round(v):
        return np.where(v >= 0, np.floor(v + 0.5), np.ceil(v - 0.5))

    fs = {
        "MBQM(S, m_N, s_N)": mbqm(S, m_n, s_n),
        "round(S * in/(N*out)) f64": f32_round(S * (i_scale / (N * o_scale))),
        "round(S * in/(N*out)) f32":
            f32_round((S.astype(F32) * F32(i_scale / (N * o_scale))).astype(F32)),
        "round(f32(S)/f32(N) * f32(ratio))":
            f32_round(((S.astype(F32) / F32(N)).astype(F32) * F32(ratio)).astype(F32)),
        "floor(S * in/(N*out) + 0.5) f64":
            np.floor(S * (i_scale / (N * o_scale)) + 0.5),
        "MBQM(S, m_r, s_r) then /N": mbqm(S, m_r, s_r) // N,
    }

    for name, f in fs.items():
        r = V - np.asarray(f, np.int64)
        c = collections.Counter(int(v) for v in r)
        top = c.most_common(4)
        uniq = len(c)
        flag = "   <== CONSTANT" if uniq == 1 else ""
        print(f"\n  f = {name}")
        print(f"    residual V-f: {uniq} distinct value(s); "
              f"top {top}{flag}")
        if uniq <= 3:
            for val, cnt in c.most_common():
                idx = np.flatnonzero(r == val)
                print(f"      B={val:4d} n={cnt:5d}  S range "
                      f"[{int(S[idx].min())}, {int(S[idx].max())}]")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
