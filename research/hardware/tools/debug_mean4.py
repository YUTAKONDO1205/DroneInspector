#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""Test the integer-division family for TFLite's int8 MEAN, over every observation."""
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


def trunc_div(a, n):
    """C integer division: truncate toward zero."""
    q = np.abs(a) // n
    return np.where(a < 0, -q, q)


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
    rng = np.random.default_rng(101)
    for _ in range(20):
        x = rng.integers(-128, 128, size=list(inp["shape"]),
                         dtype=np.int64).astype(np.int8)
        it.set_tensor(inp["index"], x)
        it.invoke()
        s = it.get_tensor(MEAN_IN)[0].astype(np.int64).sum(axis=(0, 1))
        y = it.get_tensor(MEAN_OUT).reshape(-1).astype(np.int64)
        for a, b in zip(s.tolist(), y.tolist()):
            table[a] = b
    S = np.array(sorted(table), np.int64)
    V = np.array([table[int(k)] for k in S], np.int64)
    print(f"{len(S):,} distinct sums, range [{S.min()}, {S.max()}]")

    ratio = i_scale / o_scale
    m1, s1 = quantize_multiplier(ratio)
    m_n, s_n = quantize_multiplier(i_scale / (N * o_scale))
    q = trunc_div(S, N)
    qf = np.floor(S / N)

    def rnd_away(v):
        return np.where(v >= 0, np.floor(v + 0.5), np.ceil(v - 0.5))

    cands = {
        "trunc(S/N): round((q-zp)*ratio)+ozp":
            rnd_away((q - i_zp) * ratio) + o_zp,
        "trunc(S/N): MBQM(q-zp)+ozp":
            mbqm(q - i_zp, m1, s1) + o_zp,
        "trunc(S/N): f32 round(q*r + bias)+ozp":
            rnd_away((q.astype(F32) * F32(ratio)
                      + (F32(-i_zp) * F32(ratio))).astype(F32)) + o_zp,
        "floor(S/N): round((q-zp)*ratio)+ozp":
            rnd_away((qf - i_zp) * ratio) + o_zp,
        "floor(S/N): MBQM(q-zp)+ozp":
            mbqm(qf.astype(np.int64) - i_zp, m1, s1) + o_zp,
        "trunc(S/N): f32 trunc(q*r + bias + 0.5)+ozp":
            np.trunc((q.astype(F32) * F32(ratio) + F32(-i_zp) * F32(ratio)
                      + F32(0.5)).astype(F32)) + o_zp,
    }

    print(f"\n{'candidate':46s} bad/{len(S):<6d} max|d|")
    exact = []
    for k, v in cands.items():
        v = np.clip(v, -128, 127).astype(np.int64)
        bad = int((v != V).sum())
        d = int(np.abs(v - V).max())
        flag = ""
        if bad == 0:
            flag = "   <== EXACT"
            exact.append(k)
        print(f"  {k:46s} {bad:6d}   {d}{flag}")

    if exact:
        print(f"\nidentified: {exact[0]}")
        return 0
    k = min(cands, key=lambda kk: int(
        (np.clip(cands[kk], -128, 127).astype(np.int64) != V).sum()))
    v = np.clip(cands[k], -128, 127).astype(np.int64)
    idx = np.flatnonzero(v != V)[:10]
    print(f"\nclosest ({k}); sample failures:")
    for i in idx:
        print(f"  S={int(S[i]):6d} q={int(q[i]):5d} want={int(V[i]):5d} got={int(v[i]):5d}")
    return 4


if __name__ == "__main__":
    raise SystemExit(main())
