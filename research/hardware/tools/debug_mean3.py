#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""Identify TFLite's int8 MEAN by solving for its affine map from observations.

Assume the kernel computes  out = clamp(round(a*sum + b) + 0, -128, 127)  for
some real a, b and some round rule.  Each unsaturated observation (sum, out) is
then a pair of linear inequalities in (a, b).  Intersecting 1,800+ of them pins
(a, b) to a tiny box, which can be compared against the candidate closed forms:

    a_exact = in_scale / (N * out_scale)
    b_exact = -in_zp * a_exact * N + out_zp     (zero point carried exactly)
    b_int   = out_zp - MBQM(N*in_zp, m, s)      (zero point requantized once)

Whichever the box contains is what the kernel does.  This does not guess.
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


def main() -> int:
    blob = TFLITE.read_bytes()
    tensors, ops, _, _ = read_graph(blob)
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
    rng = np.random.default_rng(23)
    for _ in range(16):
        x = rng.integers(-128, 128, size=list(inp["shape"]),
                         dtype=np.int64).astype(np.int8)
        it.set_tensor(inp["index"], x)
        it.invoke()
        s = it.get_tensor(MEAN_IN)[0].astype(np.int64).sum(axis=(0, 1))
        y = it.get_tensor(MEAN_OUT).reshape(-1).astype(np.int64)
        for a, b in zip(s.tolist(), y.tolist()):
            table[a] = b

    pts = [(s, v) for s, v in sorted(table.items()) if -128 < v < 127]
    S = np.array([p[0] for p in pts], np.float64)
    V = np.array([p[1] for p in pts], np.float64)
    print(f"{len(pts):,} unsaturated observations, sum in [{S.min():.0f}, {S.max():.0f}]")

    a_exact = i_scale / (N * o_scale)
    m_n, s_n = quantize_multiplier(a_exact)
    b_exact = -i_zp * a_exact * N + o_zp
    b_int = o_zp - float(mbqm(np.array([N * i_zp]), m_n, s_n)[0])
    print(f"a_exact = {a_exact!r}")
    print(f"b_exact = {b_exact!r}   (zero point carried exactly)")
    print(f"b_int   = {b_int!r}   (zero point requantized once)")

    # round-half-up:  out = floor(a*S + b + 0.5)  =>  a*S + b in [out-0.5, out+0.5)
    best = None
    lo_a, hi_a = a_exact * (1 - 4e-4), a_exact * (1 + 4e-4)
    for a in np.linspace(lo_a, hi_a, 40001):
        b_lo = float(np.max(V - 0.5 - a * S))
        b_hi = float(np.min(V + 0.5 - a * S))
        if b_lo <= b_hi:
            w = b_hi - b_lo
            if best is None or w > best[3]:
                best = (a, b_lo, b_hi, w)
    if best is None:
        print("no (a,b) satisfies round-half-up; the rule is not affine+round")
        return 4
    a, b_lo, b_hi, _ = best
    print(f"\nfeasible under round-half-up:")
    print(f"  a in a neighbourhood of {a!r}  (a/a_exact = {a / a_exact:.9f})")
    print(f"  b in [{b_lo!r}, {b_hi!r}]")
    print(f"  b_exact inside? {b_lo <= b_exact <= b_hi}")
    print(f"  b_int   inside? {b_lo <= b_int   <= b_hi}")

    # Now fix a = a_exact and report the feasible b, which is the decisive test.
    b_lo = float(np.max(V - 0.5 - a_exact * S))
    b_hi = float(np.min(V + 0.5 - a_exact * S))
    print(f"\nwith a fixed to a_exact, b must lie in [{b_lo!r}, {b_hi!r}]"
          f"  (feasible={b_lo <= b_hi})")
    print(f"  b_exact = {b_exact!r} -> {'IN' if b_lo <= b_exact <= b_hi else 'OUT'}")
    print(f"  b_int   = {b_int!r} -> {'IN' if b_lo <= b_int <= b_hi else 'OUT'}")
    for cand, name in ((b_exact, "b_exact"), (b_int, "b_int"),
                       (float(np.round(b_exact)), "round(b_exact)"),
                       (float(np.floor(b_exact)), "floor(b_exact)"),
                       (float(np.ceil(b_exact)), "ceil(b_exact)")):
        pred = np.clip(np.floor(a_exact * S + cand + 0.5), -128, 127)
        print(f"  {name:16s} = {cand:12.6f}  mismatches={int((pred != V).sum())}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
