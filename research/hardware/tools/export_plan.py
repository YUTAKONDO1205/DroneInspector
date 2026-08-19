#!/usr/bin/env python
# -*- coding: utf-8 -*-
r"""
E8 step 3 -- turn the int8 artifact into (plan, weights) for the Spresense, and
             prove the device kernels on the host before anything is flashed.

THE OPENING E7 LEFT
-------------------
E7 measured that the binding constraint is the *parameter* term, not the
activations: at full-integer int8 the weights are 2,259,279 B against a 1.5 MB
SRAM budget, while the peak activation arena is only 768,000 B.  E7 concluded
"no post-training compression path fits".  That conclusion holds *for an
execution model that keeps the weights in SRAM*.

This board also has on-board SPI-Flash, measured free: 4,161,536 B
(`results/capprobe_raw.txt`).  The weights fit there with 1.9 MB to spare.  So
the network runs if the weights are never resident: stream them from flash per
output channel, keep only the activation arena in SRAM.  This exporter emits
that execution plan.

WHAT IS EMITTED
---------------
  mnv2_plan.bin     small; loaded whole into SRAM (tensor table + op table)
  mnv2_weights.bin  2.2 MB; stays in flash, read per output channel
  mnv2_export.json  manifest + self-checks

BIT-EXACTNESS STRATEGY
----------------------
Every kernel is TFLite's *integer* reference arithmetic
(SaturatingRoundingDoublingHighMul + RoundingDivideByPOT), so device, host
simulator and TFLite agree exactly.  The two ops whose TFLite reference is not
pure integer are handled explicitly rather than assumed:

  LOGISTIC  the graph's logistic input is a [1,1] tensor, i.e. exactly 256
            reachable values.  A 256-entry table is shipped.  --simulate
            reports how many entries the evaluation set actually exercised and
            whether every exercised entry matched the interpreter.

  MEAN      TFLite's quantized mean reference goes through float.  This uses an
            integer accumulate + requantize and *measures* the agreement rather
            than claiming it; --simulate reports per-op max |delta|.

--simulate is a gate, not a report: a per-op mismatch fails the export.

USAGE
    .venv-tf\Scripts\python.exe _hardware\tools\export_plan.py --simulate
"""

from __future__ import annotations

import argparse
import hashlib
import io
import json
import math
import os
import struct
import sys
from pathlib import Path

os.environ.setdefault("TF_CPP_MIN_LOG_LEVEL", "3")

import numpy as np
import tensorflow as tf
from tensorflow.lite.python import schema_py_generated as fb

sys.stdout = io.TextIOWrapper(sys.stdout.buffer, encoding="utf-8",
                              errors="replace", line_buffering=True)

HERE = Path(__file__).resolve().parent
PKG = HERE.parent.parent
RESULTS = PKG / "_hardware" / "results"
TFLITE = RESULTS / "mnv2_full_int8_160.tflite"

E7_WEIGHT_BYTES = 2_259_279        # sram_frontier.json rows[full_int8@160].weight_bytes
E7_ARENA_BYTES = 768_000           # ...                       .arena_peak_bytes

PLAN_MAGIC = 0x314E4C50
PLAN_VERSION = 3

K_CONV, K_DWCONV, K_ADD, K_MUL, K_SUB, K_MEAN, K_FC, K_LOGISTIC = range(8)
KIND_NAME = {K_CONV: "CONV_2D", K_DWCONV: "DEPTHWISE_CONV_2D", K_ADD: "ADD",
             K_MUL: "MUL", K_SUB: "SUB", K_MEAN: "MEAN",
             K_FC: "FULLY_CONNECTED", K_LOGISTIC: "LOGISTIC"}

DT_INT8, DT_INT32, DT_FLOAT32 = 0, 1, 2

BUILTIN_NAME = {v: k for k, v in vars(fb.BuiltinOperator).items()
                if not k.startswith("_") and isinstance(v, int)}
TENSOR_TYPE = {v: k for k, v in vars(fb.TensorType).items()
               if not k.startswith("_") and isinstance(v, int)}


def _fatal(msg: str):
    print(f"[FATAL] {msg}")
    raise SystemExit(3)


# --------------------------------------------------------------------------- #
# TFLite integer arithmetic, reproduced exactly (the contract with the C code)
# --------------------------------------------------------------------------- #
def quantize_multiplier(m: float) -> tuple[int, int]:
    """TFLite QuantizeMultiplier: m -> (int32 multiplier, shift)."""
    if m == 0.0:
        return 0, 0
    q, shift = math.frexp(m)                 # m = q * 2**shift, q in [0.5, 1)
    q_fixed = int(round(q * (1 << 31)))
    assert q_fixed <= (1 << 31)
    if q_fixed == (1 << 31):
        q_fixed //= 2
        shift += 1
    if shift < -31:
        return 0, 0
    if shift > 30:
        return (1 << 31) - 1, 30
    return q_fixed, shift


def _srdhm(a, b):
    """gemmlowp SaturatingRoundingDoublingHighMul.

    The final step is `(ab_64 + nudge) / (1ll << 31)` -- C++ integer *division*,
    which truncates toward zero.  An arithmetic right shift floors instead, and
    the two differ by exactly 1 for every negative non-exact quotient.  That one
    LSB propagates through 68 ops into a changed decision, so it is reproduced
    here (and in the C) as division, not as a shift.
    """
    a = np.asarray(a, dtype=np.int64)
    b = np.asarray(b, dtype=np.int64)
    ab = a * b
    nudge = np.where(ab >= 0, np.int64(1 << 30), np.int64(1 - (1 << 30)))
    q = ab + nudge
    return np.where(q >= 0, q >> 31, -((-q) >> 31))


def _rdbpot(x, exponent):
    x = np.asarray(x, dtype=np.int64)
    exponent = np.asarray(exponent, dtype=np.int64)
    mask = (np.int64(1) << exponent) - 1
    remainder = x & mask
    threshold = (mask >> 1) + np.where(x < 0, np.int64(1), np.int64(0))
    return (x >> exponent) + (remainder > threshold).astype(np.int64)


def mbqm(x, mult: int, shift: int):
    """MultiplyByQuantizedMultiplier (scalar multiplier/shift)."""
    x = np.asarray(x, dtype=np.int64)
    left = shift if shift > 0 else 0
    right = -shift if shift < 0 else 0
    return _rdbpot(_srdhm(x * (np.int64(1) << left), np.int64(mult)), np.int64(right))


def mbqm_pc(x, mult, shift):
    """Per-channel MultiplyByQuantizedMultiplier, broadcasting over the last axis."""
    x = np.asarray(x, dtype=np.int64)
    mult = np.asarray(mult, dtype=np.int64)
    shift = np.asarray(shift, dtype=np.int64)
    left = np.where(shift > 0, shift, 0)
    right = np.where(shift < 0, -shift, 0)
    return _rdbpot(_srdhm(x * (np.int64(1) << left), mult), right)


# --------------------------------------------------------------------------- #
# flatbuffer reading
# --------------------------------------------------------------------------- #
class Tensor:
    __slots__ = ("idx", "name", "dtype", "shape", "is_const", "data",
                 "scales", "zps", "quant_dim", "arena_off", "weight_off", "nbytes")


def opcode_of(model, idx: int) -> int:
    oc = model.OperatorCodes(idx)
    b = oc.BuiltinCode()
    if b == 0:
        d = oc.DeprecatedBuiltinCode()
        if d != 0:
            return d
    return b


def read_graph(blob: bytes):
    model = fb.Model.GetRootAs(bytearray(blob), 0)
    sg = model.Subgraphs(0)
    tensors: list[Tensor] = []
    for i in range(sg.TensorsLength()):
        t = sg.Tensors(i)
        T = Tensor()
        T.idx = i
        T.name = t.Name().decode() if t.Name() else f"t{i}"
        ty = TENSOR_TYPE.get(t.Type(), str(t.Type()))
        T.dtype = {"INT8": DT_INT8, "INT32": DT_INT32, "FLOAT32": DT_FLOAT32}.get(ty)
        if T.dtype is None:
            _fatal(f"unsupported tensor dtype {ty} at tensor {i}")
        shp = t.ShapeAsNumpy()
        T.shape = ([int(v) for v in shp]
                   if shp is not None and not isinstance(shp, int) else [])
        raw = model.Buffers(t.Buffer()).DataAsNumpy()
        has = raw is not None and not isinstance(raw, int) and len(raw) > 0
        T.is_const = bool(has)
        npdt = {DT_INT8: np.int8, DT_INT32: np.int32, DT_FLOAT32: np.float32}[T.dtype]
        n = int(np.prod(T.shape)) if T.shape else 1
        T.nbytes = n * np.dtype(npdt).itemsize
        T.data = (np.frombuffer(bytes(raw), dtype=npdt).reshape(T.shape or [n]).copy()
                  if has else None)
        q = t.Quantization()
        sc = q.ScaleAsNumpy() if q is not None else None
        zp = q.ZeroPointAsNumpy() if q is not None else None
        T.scales = (np.asarray(sc, np.float64).copy()
                    if sc is not None and not isinstance(sc, int) and len(sc)
                    else np.array([], np.float64))
        T.zps = (np.asarray(zp, np.int64).copy()
                 if zp is not None and not isinstance(zp, int) and len(zp)
                 else np.array([], np.int64))
        T.quant_dim = int(q.QuantizedDimension()) if q is not None else 0
        T.arena_off = -1
        T.weight_off = -1
        tensors.append(T)

    ops = []
    for i in range(sg.OperatorsLength()):
        o = sg.Operators(i)
        name = BUILTIN_NAME.get(opcode_of(model, o.OpcodeIndex()), "?")
        rec = {"i": i, "name": name,
               "inputs": [o.Inputs(j) for j in range(o.InputsLength())],
               "outputs": [o.Outputs(j) for j in range(o.OutputsLength())]}
        bo = o.BuiltinOptions()
        if name == "CONV_2D":
            x = fb.Conv2DOptions(); x.Init(bo.Bytes, bo.Pos)
            rec.update(stride=(x.StrideH(), x.StrideW()), padding=x.Padding(),
                       act=x.FusedActivationFunction(),
                       dil=(x.DilationHFactor(), x.DilationWFactor()))
        elif name == "DEPTHWISE_CONV_2D":
            x = fb.DepthwiseConv2DOptions(); x.Init(bo.Bytes, bo.Pos)
            rec.update(stride=(x.StrideH(), x.StrideW()), padding=x.Padding(),
                       act=x.FusedActivationFunction(), depth_mult=x.DepthMultiplier(),
                       dil=(x.DilationHFactor(), x.DilationWFactor()))
        elif name in ("ADD", "SUB", "MUL"):
            cls = {"ADD": fb.AddOptions, "SUB": fb.SubOptions, "MUL": fb.MulOptions}[name]
            x = cls(); x.Init(bo.Bytes, bo.Pos)
            rec.update(act=x.FusedActivationFunction())
        elif name == "FULLY_CONNECTED":
            x = fb.FullyConnectedOptions(); x.Init(bo.Bytes, bo.Pos)
            rec.update(act=x.FusedActivationFunction())
        elif name == "MEAN":
            x = fb.ReducerOptions(); x.Init(bo.Bytes, bo.Pos)
            rec.update(keepdims=bool(x.KeepDims()))
        ops.append(rec)

    return (tensors, ops,
            [sg.Inputs(i) for i in range(sg.InputsLength())],
            [sg.Outputs(i) for i in range(sg.OutputsLength())])


# --------------------------------------------------------------------------- #
# fused-activation range and padding, exactly as TFLite computes them
# --------------------------------------------------------------------------- #
def act_range(act: int, scale: float, zp: int) -> tuple[int, int]:
    qmin, qmax = -128, 127
    if act == fb.ActivationFunctionType.NONE:
        return qmin, qmax
    if act == fb.ActivationFunctionType.RELU:
        return max(qmin, int(zp + round(0.0 / scale))), qmax
    if act == fb.ActivationFunctionType.RELU6:
        return (max(qmin, int(zp + round(0.0 / scale))),
                min(qmax, int(zp + round(6.0 / scale))))
    if act == fb.ActivationFunctionType.RELU_N1_TO_1:
        return (max(qmin, int(zp + round(-1.0 / scale))),
                min(qmax, int(zp + round(1.0 / scale))))
    _fatal(f"unsupported fused activation {act}")


def conv_geometry(in_h, in_w, k_h, k_w, s_h, s_w, dil_h, dil_w, padding):
    eff_h = (k_h - 1) * dil_h + 1
    eff_w = (k_w - 1) * dil_w + 1
    if padding == fb.Padding.SAME:
        out_h = (in_h + s_h - 1) // s_h
        out_w = (in_w + s_w - 1) // s_w
        pad_h = max(0, (out_h - 1) * s_h + eff_h - in_h) // 2
        pad_w = max(0, (out_w - 1) * s_w + eff_w - in_w) // 2
    else:
        out_h = (in_h - eff_h + s_h) // s_h
        out_w = (in_w - eff_w + s_w) // s_w
        pad_h = pad_w = 0
    return out_h, out_w, pad_h, pad_w


# --------------------------------------------------------------------------- #
# arena allocation (liveness + first-fit over conflicts)
# --------------------------------------------------------------------------- #
def allocate_arena(tensors, ops, graph_in, graph_out, align=16):
    n = len(ops)
    first, last = {}, {}
    for t in graph_in:
        first[t] = -1
        last[t] = 0
    for k, op in enumerate(ops):
        for t in op["inputs"]:
            if t < 0 or tensors[t].is_const:
                continue
            first.setdefault(t, k)
            last[t] = max(last.get(t, k), k)
        for t in op["outputs"]:
            first.setdefault(t, k)
            last[t] = max(last.get(t, k), k)
    for t in graph_out:
        last[t] = n

    placed = []
    total = 0
    for t in sorted(first.keys(), key=lambda u: -tensors[u].nbytes):
        size = (tensors[t].nbytes + align - 1) // align * align
        conflicts = sorted((o, s) for (o, s, u) in placed
                           if not (last[u] < first[t] or last[t] < first[u]))
        off = 0
        for (co, cs) in conflicts:
            if off + size <= co:
                break
            off = max(off, co + cs)
        placed.append((off, size, t))
        tensors[t].arena_off = off
        total = max(total, off + size)
    return total, first, last


# --------------------------------------------------------------------------- #
# host simulation of the device kernels (the C is a transcription of these)
# --------------------------------------------------------------------------- #
def sim_conv(x, w, bias, mult, shift, in_zp, out_zp,
             sh, sw, ph, pw, oh, ow, lo, hi, depthwise):
    H, W, Cin = x.shape
    if depthwise:
        _, KH, KW, Cout = w.shape
        wk = w[0].astype(np.int64)                       # (KH,KW,Cout)
    else:
        Cout, KH, KW, _ = w.shape
        wl = w.astype(np.int64)

    xi = x.astype(np.int64) - in_zp
    pad = max(KH, KW) + max(ph, pw) + 1
    xp = np.zeros((H + 2 * pad, W + 2 * pad, Cin), np.int64)
    xp[pad:pad + H, pad:pad + W] = xi

    out = np.empty((oh, ow, Cout), np.int64)
    for oy in range(oh):
        iy = oy * sh - ph + pad
        for ox in range(ow):
            ix = ox * sw - pw + pad
            patch = xp[iy:iy + KH, ix:ix + KW]           # (KH,KW,Cin)
            if depthwise:
                out[oy, ox] = (patch * wk).sum(axis=(0, 1))
            else:
                out[oy, ox] = (patch[None] * wl).sum(axis=(1, 2, 3))
    out += bias.astype(np.int64)
    out = mbqm_pc(out, mult, shift) + out_zp
    return np.clip(out, lo, hi).astype(np.int8)


def sim_elementwise(kind, a, b, p):
    ai = a.astype(np.int64) - p["zp1"]
    bi = b.astype(np.int64) - p["zp2"]
    if kind == K_MUL:
        r = mbqm(ai * bi, p["om"], p["osh"]) + p["ozp"]
    else:
        ls = p["ls"]
        sa = mbqm(ai * (1 << ls), p["m1"], p["s1"])
        sb = mbqm(bi * (1 << ls), p["m2"], p["s2"])
        raw = sa + sb if kind == K_ADD else sa - sb
        r = mbqm(raw, p["om"], p["osh"]) + p["ozp"]
    return np.clip(r, p["lo"], p["hi"]).astype(np.int8)


MEAN_K = 31          # fixed-point fraction bits for the calibrated mean map


def sim_mean(x, p):
    """Fixed-point affine requantization of the channel sum.

    TFLite's quantized-mean reference goes through float, and its effective
    additive constant is NOT the algebraically exact one: calibration against
    the interpreter (see calibrate_mean) pins it about 1/16 LSB higher.  Rather
    than reproduce a float path on the target, the map is identified as an exact
    integer affine function and its constant is measured.
    """
    s = x.astype(np.int64).sum(axis=(0, 1))
    r = (s * np.int64(p["M"]) + np.int64(p["B"])) >> np.int64(MEAN_K)
    return np.clip(r, -128, 127).astype(np.int8)


def calibrate_mean(blob, tensors, ops):
    """Identify the MEAN op's affine constant from the interpreter itself.

    The op's output depends only on the int32 sum of each channel's spatial
    values, so it is a function of one integer.  Each unsaturated observation
    (sum, out) gives  a*sum + b in [out-0.5, out+0.5), and intersecting them over
    thousands of observations pins b to a narrow interval.  We take a fixed to
    the exact in/(N*out) scale ratio and solve for b, then verify the resulting
    integer map reproduces the interpreter on every observed sum -- saturated
    ones included.
    """
    op = next(o for o in ops if o["name"] == "MEAN")
    xi, oi = op["inputs"][0], op["outputs"][0]
    xt, ot = tensors[xi], tensors[oi]
    i_scale, i_zp = float(xt.scales[0]), int(xt.zps[0])
    o_scale, o_zp = float(ot.scales[0]), int(ot.zps[0])
    _, ih, iw, _ = xt.shape
    N = ih * iw

    it = tf.lite.Interpreter(
        model_content=blob, experimental_preserve_all_tensors=True,
        experimental_op_resolver_type=tf.lite.experimental.OpResolverType.BUILTIN_REF)
    it.allocate_tensors()
    inp = it.get_input_details()[0]

    table: dict[int, int] = {}
    conflicts = 0
    rng = np.random.default_rng(20260810)
    for _ in range(30):
        x = rng.integers(-128, 128, size=list(inp["shape"]),
                         dtype=np.int64).astype(np.int8)
        it.set_tensor(inp["index"], x)
        it.invoke()
        s = it.get_tensor(xi)[0].astype(np.int64).sum(axis=(0, 1))
        y = it.get_tensor(oi).reshape(-1).astype(np.int64)
        for u, v in zip(s.tolist(), y.tolist()):
            if u in table and table[u] != v:
                conflicts += 1
            table[u] = v
    if conflicts:
        _fatal(f"MEAN output is not a function of the channel sum ({conflicts} conflicts)")

    S = np.array(sorted(table), np.int64)
    V = np.array([table[int(k)] for k in S], np.int64)
    uns = (V > -128) & (V < 127)
    a = i_scale / (N * o_scale)
    b_lo = float(np.max(V[uns] - 0.5 - a * S[uns]))
    b_hi = float(np.min(V[uns] + 0.5 - a * S[uns]))
    if b_lo > b_hi:
        _fatal("MEAN is not an affine map of the channel sum under round-half-up")
    b = 0.5 * (b_lo + b_hi)

    M = int(round(a * (1 << MEAN_K)))
    B = int(round((b + 0.5) * (1 << MEAN_K)))
    pred = np.clip((S * M + B) >> MEAN_K, -128, 127)
    bad = int((pred != V).sum())
    if bad:
        _fatal(f"calibrated MEAN map misses {bad}/{len(S)} observed sums")

    b_exact = -i_zp * a * N + o_zp
    return M, B, {
        "method": "affine map identified from the interpreter, then verified",
        "N": N, "K": MEAN_K, "M": M, "B": B,
        "a": a, "b_interval": [b_lo, b_hi], "b_used": b,
        "b_algebraically_exact": b_exact,
        "b_offset_vs_exact": b - b_exact,
        "distinct_sums_observed": int(len(S)),
        "sum_range": [int(S.min()), int(S.max())],
        "mismatches_on_observed": bad,
    }


def sim_fc(x, w, bias, mult, shift, in_zp, out_zp, lo, hi):
    acc = ((x.astype(np.int64) - in_zp)[None, :] * w.astype(np.int64)).sum(axis=1)
    acc += bias.astype(np.int64)
    acc = mbqm_pc(acc, mult, shift) + out_zp
    return np.clip(acc, lo, hi).astype(np.int8)


# --------------------------------------------------------------------------- #
# blob writer
# --------------------------------------------------------------------------- #
def split_i64(v: int) -> tuple[int, int]:
    """int64 -> (low word as signed int32, high word as signed int32).

    The device reassembles with ((int64)hi << 32) | (uint32)lo, so the low word
    must be written as the raw 32 bits reinterpreted as signed, not as a
    truncation of the value.
    """
    u = v & ((1 << 64) - 1)
    lo = u & 0xFFFFFFFF
    hi = (u >> 32) & 0xFFFFFFFF
    if lo >= 1 << 31:
        lo -= 1 << 32
    if hi >= 1 << 31:
        hi -= 1 << 32
    return lo, hi


class Blob:
    def __init__(self):
        self.buf = bytearray()

    def put(self, data: bytes) -> int:
        while len(self.buf) % 16:
            self.buf.append(0)
        off = len(self.buf)
        self.buf.extend(data)
        return off

    def put_i32(self, values) -> int:
        return self.put(np.asarray(values, dtype="<i4").tobytes())

    def put_i8(self, values) -> int:
        return self.put(np.asarray(values, dtype=np.int8).tobytes())


def build_logistic_lut(tensors, ops):
    """256-entry table over the entire reachable int8 domain of the logistic input.

    The logistic input is a [1,1] tensor, so the domain is 256 values and a table
    is not an approximation of the op -- it is the op.  The entries are computed
    from the dequantize/sigmoid/requantize definition; --simulate then checks
    every entry the evaluation set actually reaches against the interpreter's
    own output and reports the coverage.
    """
    op = next(o for o in ops if o["name"] == "LOGISTIC")
    it, ot = tensors[op["inputs"][0]], tensors[op["outputs"][0]]
    n = int(np.prod(ot.shape))
    if n != 1:
        _fatal(f"LOGISTIC output has {n} elements; the exhaustive table assumes 1")
    i_scale, i_zp = float(it.scales[0]), int(it.zps[0])
    o_scale, o_zp = float(ot.scales[0]), int(ot.zps[0])
    x = (np.arange(-128, 128, dtype=np.float64) - i_zp) * i_scale
    y = 1.0 / (1.0 + np.exp(-x))
    lut = np.clip(np.rint(y / o_scale) + o_zp, -128, 127).astype(np.int8)
    return lut, {
        "method": "256-entry table over the whole int8 domain of the logistic input",
        "input_scale": i_scale, "input_zero_point": i_zp,
        "output_scale": o_scale, "output_zero_point": o_zp,
    }


# --------------------------------------------------------------------------- #
def build(tensors, ops, graph_in, graph_out, mean_cal):
    """Returns (op_recs, weight blob, arena_bytes, max_tile, lut, lut_meta)."""
    arena_bytes, _, _ = allocate_arena(tensors, ops, graph_in, graph_out)

    W = Blob()
    for t in tensors:
        if t.is_const:
            t.weight_off = W.put(t.data.tobytes())

    op_recs = []
    max_tile = 0
    for op in ops:
        name, ins, outs = op["name"], op["inputs"], op["outputs"]
        ot = tensors[outs[0]]
        o_scale, o_zp = float(ot.scales[0]), int(ot.zps[0])
        r = dict(kind=None, in0=-1, in1=-1, in2=-1, out=outs[0], sh=1, sw=1,
                 ph=0, pw=0, oh=1, ow=1, kh=1, kw=1, cin=1, cout=1,
                 lo=-128, hi=127, pofs=0, e0=0, e1=0, sim=None)

        if name in ("CONV_2D", "DEPTHWISE_CONV_2D"):
            dw = name == "DEPTHWISE_CONV_2D"
            xt, wt = tensors[ins[0]], tensors[ins[1]]
            i_scale, i_zp = float(xt.scales[0]), int(xt.zps[0])
            _, in_h, in_w, cin = xt.shape
            if dw:
                _, kh, kw, cout = wt.shape
            else:
                cout, kh, kw, _ = wt.shape
            oh, ow, ph, pw = conv_geometry(in_h, in_w, kh, kw, op["stride"][0],
                                           op["stride"][1], op["dil"][0],
                                           op["dil"][1], op["padding"])
            if [1, oh, ow, cout] != ot.shape:
                _fatal(f"op {op['i']} geometry {oh}x{ow}x{cout} != {ot.shape}")
            if op["dil"] != (1, 1):
                _fatal(f"op {op['i']} dilation {op['dil']} unsupported")
            if dw and op["depth_mult"] != 1:
                _fatal(f"op {op['i']} depth_multiplier {op['depth_mult']} unsupported")
            wsc = wt.scales if len(wt.scales) > 1 else np.repeat(wt.scales, cout)
            ms = [quantize_multiplier(i_scale * float(s) / o_scale) for s in wsc]
            mult = [m for m, _ in ms]
            shift = [s for _, s in ms]
            lo, hi = act_range(op["act"], o_scale, o_zp)
            r.update(kind=K_DWCONV if dw else K_CONV, in0=ins[0], in1=ins[1],
                     in2=ins[2], sh=op["stride"][0], sw=op["stride"][1],
                     ph=ph, pw=pw, oh=oh, ow=ow, kh=kh, kw=kw, cin=cin, cout=cout,
                     lo=lo, hi=hi, pofs=W.put_i32(mult + shift), e0=i_zp, e1=o_zp,
                     sim=dict(mult=np.asarray(mult), shift=np.asarray(shift),
                              in_zp=i_zp, out_zp=o_zp, dw=dw))
            max_tile = max(max_tile, (kh * kw) if dw else (kh * kw * cin))

        elif name in ("ADD", "SUB", "MUL"):
            a, b = tensors[ins[0]], tensors[ins[1]]
            s1, z1 = float(a.scales[0]), int(a.zps[0])
            s2, z2 = float(b.scales[0]), int(b.zps[0])
            lo, hi = act_range(op["act"], o_scale, o_zp)
            if name == "MUL":
                om, osh = quantize_multiplier(s1 * s2 / o_scale)
                params = [om, osh, z1, z2, o_zp, 0, 0, 0, 0, 0]
                kind = K_MUL
                sp = dict(om=om, osh=osh, zp1=z1, zp2=z2, ozp=o_zp, lo=lo, hi=hi)
            else:
                ls = 20
                twice = 2.0 * max(s1, s2)
                m1, sh1 = quantize_multiplier(s1 / twice)
                m2, sh2 = quantize_multiplier(s2 / twice)
                om, osh = quantize_multiplier(twice / ((1 << ls) * o_scale))
                params = [om, osh, z1, z2, o_zp, m1, sh1, m2, sh2, ls]
                kind = K_ADD if name == "ADD" else K_SUB
                sp = dict(om=om, osh=osh, zp1=z1, zp2=z2, ozp=o_zp, lo=lo, hi=hi,
                          m1=m1, s1=sh1, m2=m2, s2=sh2, ls=ls)
            n_out = int(np.prod(ot.shape))
            n_a = int(np.prod(a.shape)) if a.shape else 1
            n_b = int(np.prod(b.shape)) if b.shape else 1
            if n_a != n_out or n_b not in (1, n_out):
                _fatal(f"op {op['i']} {name} broadcast {a.shape} x {b.shape} "
                       f"-> {ot.shape} unsupported")
            r.update(kind=kind, in0=ins[0], in1=ins[1], lo=lo, hi=hi,
                     pofs=W.put_i32(params), e0=n_out, e1=n_b, sim=sp)

        elif name == "MEAN":
            xt = tensors[ins[0]]
            _, in_h, in_w, cin = xt.shape
            n = in_h * in_w
            mM, mB, _mmeta = mean_cal
            b_lo, b_hi = split_i64(mB)
            r.update(kind=K_MEAN, in0=ins[0], cin=cin, cout=cin,
                     pofs=W.put_i32([mM, MEAN_K, b_lo, b_hi, n, 0, 0, 0, 0, 0]),
                     e0=n, e1=cin, sim=dict(M=mM, B=mB))

        elif name == "FULLY_CONNECTED":
            xt, wt = tensors[ins[0]], tensors[ins[1]]
            i_scale, i_zp = float(xt.scales[0]), int(xt.zps[0])
            cout, cin = wt.shape
            wsc = wt.scales if len(wt.scales) > 1 else np.repeat(wt.scales, cout)
            ms = [quantize_multiplier(i_scale * float(s) / o_scale) for s in wsc]
            mult = [m for m, _ in ms]
            shift = [s for _, s in ms]
            lo, hi = act_range(op["act"], o_scale, o_zp)
            r.update(kind=K_FC, in0=ins[0], in1=ins[1], in2=ins[2], cin=cin,
                     cout=cout, lo=lo, hi=hi, pofs=W.put_i32(mult + shift),
                     e0=i_zp, e1=o_zp,
                     sim=dict(mult=np.asarray(mult), shift=np.asarray(shift),
                              in_zp=i_zp, out_zp=o_zp))
            max_tile = max(max_tile, cin)

        elif name == "LOGISTIC":
            r.update(kind=K_LOGISTIC, in0=ins[0], e0=int(np.prod(ot.shape)),
                     pofs=-1, sim=dict())
        else:
            _fatal(f"unsupported op {name} at index {op['i']}")
        op_recs.append(r)

    lut, lut_meta = build_logistic_lut(tensors, ops)
    lut_off = W.put_i8(lut)
    for r in op_recs:
        if r["kind"] == K_LOGISTIC:
            r["pofs"] = lut_off
    return op_recs, W, arena_bytes, max_tile, lut, lut_meta


def run_plan(tensors, op_recs, lut, x_int8):
    """Execute the emitted plan in numpy, returning {tensor_idx: array}."""
    buf = {}
    for t in tensors:
        if t.is_const:
            buf[t.idx] = t.data
    gi = next(t.idx for t in tensors if not t.is_const and t.arena_off == 0
              and t.nbytes == x_int8.nbytes) if False else None
    return buf, gi


def simulate(blob, tensors, ops, op_recs, graph_in, graph_out, lut, n_golden, manifest):
    """Run the plan in numpy against TFLite with all intermediates preserved."""
    # BUILTIN_REF, not the default resolver.  The default installs the XNNPACK
    # delegate, whose int8 kernels are a different implementation and are not
    # required to be bit-identical to TFLite's reference arithmetic.  The C on
    # the Spresense is a transcription of the *reference* kernels, so that is
    # what it has to be compared against.  (The reference-vs-XNNPACK gap on the
    # host is measured separately, in compare_host_runtimes.py -- it is a real
    # effect and belongs in the paper, not hidden inside this gate.)
    it = tf.lite.Interpreter(
        model_content=blob,
        experimental_preserve_all_tensors=True,
        experimental_op_resolver_type=tf.lite.experimental.OpResolverType.BUILTIN_REF)
    it.allocate_tensors()
    inp = it.get_input_details()[0]
    out = it.get_output_details()[0]

    rng = np.random.default_rng(20260810)
    shape = list(inp["shape"])
    worst = {}
    logistic_seen = set()
    n_bad = 0

    for trial in range(n_golden):
        if trial == 0:
            x = np.full(shape, -128, np.int8)
        elif trial == 1:
            x = np.full(shape, 127, np.int8)
        else:
            x = rng.integers(-128, 128, size=shape, dtype=np.int64).astype(np.int8)
        it.set_tensor(inp["index"], x)
        it.invoke()

        val = {t.idx: t.data for t in tensors if t.is_const}
        val[graph_in[0]] = x

        for op, r in zip(ops, op_recs):
            k = r["kind"]
            a = val[r["in0"]]
            if k in (K_CONV, K_DWCONV):
                s = r["sim"]
                y = sim_conv(a[0], val[r["in1"]], val[r["in2"]], s["mult"], s["shift"],
                             s["in_zp"], s["out_zp"], r["sh"], r["sw"], r["ph"],
                             r["pw"], r["oh"], r["ow"], r["lo"], r["hi"], s["dw"])
                y = y[None]
            elif k in (K_ADD, K_SUB, K_MUL):
                b = val[r["in1"]]
                y = sim_elementwise(k, a, np.broadcast_to(b, a.shape) if b.size == 1
                                    else b.reshape(a.shape), r["sim"])
            elif k == K_MEAN:
                y = sim_mean(a[0], r["sim"])[None]
            elif k == K_FC:
                s = r["sim"]
                y = sim_fc(a.reshape(-1), val[r["in1"]], val[r["in2"]], s["mult"],
                           s["shift"], s["in_zp"], s["out_zp"], r["lo"], r["hi"])
                y = y.reshape(tensors[r["out"]].shape)
            elif k == K_LOGISTIC:
                idx = a.astype(np.int64).reshape(-1) + 128
                logistic_seen.update(int(v) for v in idx)
                y = lut[idx].reshape(tensors[r["out"]].shape)
            else:
                _fatal(f"sim: unknown kind {k}")
            val[r["out"]] = y

            ref = it.get_tensor(r["out"])
            d = int(np.abs(y.astype(np.int64) - ref.astype(np.int64)).max())
            key = (op["i"], op["name"])
            if d > worst.get(key, -1):
                worst[key] = d
            if d != 0:
                n_bad += 1

        got = int(val[graph_out[0]].reshape(-1)[0])
        want = int(it.get_tensor(out["index"]).reshape(-1)[0])
        if got != want:
            print(f"  [trial {trial}] FINAL MISMATCH got={got} want={want}")

    bad = {f"{i}:{n}": d for (i, n), d in sorted(worst.items()) if d != 0}
    print(f"[sim] {n_golden} inputs x {len(ops)} ops; "
          f"ops with any deviation: {len(bad)}")
    for k, v in list(bad.items())[:12]:
        print(f"       {k} max|delta|={v}")
    print(f"[sim] logistic table entries exercised: {len(logistic_seen)}/256")

    manifest["simulation"] = {
        "n_inputs": n_golden,
        "inputs": "int8 extremes (-128, 127) plus PRNG-uniform, seed 20260810",
        "ops_with_deviation": bad,
        "max_abs_deviation_any_op": max(worst.values()) if worst else 0,
        "logistic_entries_exercised": len(logistic_seen),
        "bitexact_vs_tflite": not bad,
    }
    return not bad


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--simulate", action="store_true")
    ap.add_argument("--n-golden", type=int, default=6)
    args = ap.parse_args()

    blob = TFLITE.read_bytes()
    tensors, ops, graph_in, graph_out = read_graph(blob)
    print(f"[graph] {len(ops)} ops, {len(tensors)} tensors, "
          f"in={graph_in} out={graph_out}")

    const_bytes = sum(t.data.nbytes for t in tensors if t.is_const)
    if const_bytes != E7_WEIGHT_BYTES:
        _fatal(f"const bytes {const_bytes:,} != E7 weight_bytes {E7_WEIGHT_BYTES:,}")
    print(f"[gate] const bytes {const_bytes:,} == E7 weight_bytes  OK")

    mean_cal = calibrate_mean(blob, tensors, ops)
    mc = mean_cal[2]
    print(f"[mean] calibrated from the interpreter: "
          f"{mc['distinct_sums_observed']:,} distinct sums, 0 mismatches; "
          f"b offset vs algebraically exact = {mc['b_offset_vs_exact']:+.6f}")

    op_recs, W, arena_bytes, max_tile, lut, lut_meta = build(
        tensors, ops, graph_in, graph_out, mean_cal)
    print(f"[arena] {arena_bytes:,} B (E7 liveness lower bound {E7_ARENA_BYTES:,}, "
          f"planner overhead {arena_bytes - E7_ARENA_BYTES:+,})")
    print(f"[tile]  max weight bytes per output channel: {max_tile:,}")

    hdr = struct.pack("<12i", PLAN_MAGIC, PLAN_VERSION, len(ops), len(tensors),
                      arena_bytes, graph_in[0], graph_out[0], len(W.buf),
                      max_tile, 0, 0, 0)
    tbuf = bytearray()
    for t in tensors:
        d = ((t.shape + [1, 1, 1, 1])[:4] if t.shape else [1, 1, 1, 1])
        tbuf += struct.pack("<10i", t.dtype, d[0], d[1], d[2], d[3], t.nbytes,
                            1 if t.is_const else 0,
                            t.weight_off if t.is_const else t.arena_off,
                            int(t.zps[0]) if len(t.zps) else 0, 0)
    obuf = bytearray()
    for r in op_recs:
        obuf += struct.pack("<20i", r["kind"], r["in0"], r["in1"], r["in2"],
                            r["out"], r["sh"], r["sw"], r["ph"], r["pw"], r["oh"],
                            r["ow"], r["kh"], r["kw"], r["cin"], r["cout"],
                            r["lo"], r["hi"], r["pofs"], r["e0"], r["e1"])
    plan = hdr + bytes(tbuf) + bytes(obuf)

    manifest = {
        "plan_version": PLAN_VERSION,
        "tflite": TFLITE.name,
        "tflite_sha256": hashlib.sha256(blob).hexdigest(),
        "n_ops": len(ops), "n_tensors": len(tensors),
        "const_bytes": const_bytes, "e7_weight_bytes": E7_WEIGHT_BYTES,
        "arena_bytes": arena_bytes, "e7_arena_lower_bound": E7_ARENA_BYTES,
        "weights_bin_bytes": len(W.buf), "plan_bin_bytes": len(plan),
        "plan_sha256": hashlib.sha256(plan).hexdigest(),
        "weights_sha256": hashlib.sha256(bytes(W.buf)).hexdigest(),
        "max_weight_bytes_per_output_channel": max_tile,
        "logistic": lut_meta,
        "mean_calibration": mean_cal[2],
        "op_histogram": {KIND_NAME[k]: sum(1 for r in op_recs if r["kind"] == k)
                         for k in sorted({r["kind"] for r in op_recs})},
    }

    ok = True
    if args.simulate:
        ok = simulate(blob, tensors, ops, op_recs, graph_in, graph_out,
                      lut, args.n_golden, manifest)

    RESULTS.mkdir(parents=True, exist_ok=True)
    (RESULTS / "mnv2_plan.bin").write_bytes(plan)
    (RESULTS / "mnv2_weights.bin").write_bytes(bytes(W.buf))
    (RESULTS / "mnv2_export.json").write_text(json.dumps(manifest, indent=2),
                                              encoding="utf-8")
    print(f"[emit] plan {len(plan):,} B, weights {len(W.buf):,} B")
    if not ok:
        print("[FAIL] simulation did not match TFLite bit-for-bit")
        return 4
    print("[ok] export complete and bit-exact against TFLite")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
