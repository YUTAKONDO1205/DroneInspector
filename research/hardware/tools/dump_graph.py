#!/usr/bin/env python
# -*- coding: utf-8 -*-
r"""
E8 step 2 -- read the op schedule out of the int8 artifact's flatbuffer.

Nothing here is inferred from the Keras source.  Every op, every option and
every quantization parameter is read from the .tflite file that will actually be
executed, because the converter fuses, folds and reorders and the Keras layer
list is not the execution plan.

USAGE
    .venv-tf\Scripts\python.exe _hardware\tools\dump_graph.py
"""

from __future__ import annotations

import collections
import io
import sys
from pathlib import Path

import numpy as np
from tensorflow.lite.python import schema_py_generated as fb

sys.stdout = io.TextIOWrapper(sys.stdout.buffer, encoding="utf-8",
                              errors="replace", line_buffering=True)

HERE = Path(__file__).resolve().parent
PKG = HERE.parent.parent
TFLITE = PKG / "_hardware" / "results" / "mnv2_full_int8_160.tflite"

BUILTIN_NAME = {v: k for k, v in vars(fb.BuiltinOperator).items()
                if not k.startswith("_") and isinstance(v, int)}
TENSOR_TYPE = {v: k for k, v in vars(fb.TensorType).items()
               if not k.startswith("_") and isinstance(v, int)}
ACT_NAME = {v: k for k, v in vars(fb.ActivationFunctionType).items()
            if not k.startswith("_") and isinstance(v, int)}
PAD_NAME = {v: k for k, v in vars(fb.Padding).items()
            if not k.startswith("_") and isinstance(v, int)}

DTYPE_BYTES = {"INT8": 1, "UINT8": 1, "INT16": 2, "INT32": 4, "FLOAT32": 4,
               "FLOAT16": 2, "INT64": 8, "BOOL": 1}


def opcode_of(model, idx: int) -> int:
    oc = model.OperatorCodes(idx)
    b = oc.BuiltinCode()
    # Codes <= 127 historically live in DeprecatedBuiltinCode.
    if b == 0:
        d = oc.DeprecatedBuiltinCode()
        if d != 0:
            return d
    return b


def main() -> int:
    blob = bytearray(TFLITE.read_bytes())
    model = fb.Model.GetRootAs(blob, 0)
    sg = model.Subgraphs(0)
    print(f"file            : {TFLITE.name} ({len(blob):,} B)")
    print(f"subgraphs       : {model.SubgraphsLength()}")
    print(f"operators       : {sg.OperatorsLength()}")
    print(f"tensors         : {sg.TensorsLength()}")
    print(f"inputs          : {[sg.Inputs(i) for i in range(sg.InputsLength())]}")
    print(f"outputs         : {[sg.Outputs(i) for i in range(sg.OutputsLength())]}")

    # ---- tensor census -----------------------------------------------------
    const_bytes = 0
    act_bytes = 0
    n_const = 0
    per_channel = 0
    for i in range(sg.TensorsLength()):
        t = sg.Tensors(i)
        ty = TENSOR_TYPE.get(t.Type(), str(t.Type()))
        shp = t.ShapeAsNumpy()
        n = int(np.prod(shp)) if shp is not None and len(shp) else 1
        nb = n * DTYPE_BYTES.get(ty, 1)
        buf = model.Buffers(t.Buffer())
        data = buf.DataAsNumpy()
        is_const = data is not None and not isinstance(data, int) and len(data) > 0
        if is_const:
            const_bytes += len(data)
            n_const += 1
        else:
            act_bytes += nb
        q = t.Quantization()
        if q is not None and q.ScaleAsNumpy() is not None \
                and not isinstance(q.ScaleAsNumpy(), int) and len(q.ScaleAsNumpy()) > 1:
            per_channel += 1

    print(f"const tensors   : {n_const}  bytes={const_bytes:,}")
    print(f"activation tsrs : {sg.TensorsLength() - n_const}  naive bytes={act_bytes:,}")
    print(f"per-channel quant tensors: {per_channel}")

    # ---- op histogram ------------------------------------------------------
    hist = collections.Counter()
    for i in range(sg.OperatorsLength()):
        hist[BUILTIN_NAME.get(opcode_of(model, sg.Operators(i).OpcodeIndex()), "?")] += 1
    print("\nop histogram:")
    for k, v in hist.most_common():
        print(f"  {k:24s} {v}")

    # ---- full schedule -----------------------------------------------------
    print("\nschedule:")
    for i in range(sg.OperatorsLength()):
        op = sg.Operators(i)
        name = BUILTIN_NAME.get(opcode_of(model, op.OpcodeIndex()), "?")
        ins = [op.Inputs(j) for j in range(op.InputsLength())]
        outs = [op.Outputs(j) for j in range(op.OutputsLength())]
        ot = sg.Tensors(outs[0])
        oshape = ot.ShapeAsNumpy()
        detail = ""
        bo = op.BuiltinOptions()
        if name == "CONV_2D" and bo is not None:
            o = fb.Conv2DOptions(); o.Init(bo.Bytes, bo.Pos)
            detail = (f"stride={o.StrideH()}x{o.StrideW()} pad={PAD_NAME.get(o.Padding())} "
                      f"act={ACT_NAME.get(o.FusedActivationFunction())} "
                      f"dil={o.DilationHFactor()}x{o.DilationWFactor()}")
        elif name == "DEPTHWISE_CONV_2D" and bo is not None:
            o = fb.DepthwiseConv2DOptions(); o.Init(bo.Bytes, bo.Pos)
            detail = (f"stride={o.StrideH()}x{o.StrideW()} pad={PAD_NAME.get(o.Padding())} "
                      f"act={ACT_NAME.get(o.FusedActivationFunction())} "
                      f"mult={o.DepthMultiplier()} dil={o.DilationHFactor()}x{o.DilationWFactor()}")
        elif name == "ADD" and bo is not None:
            o = fb.AddOptions(); o.Init(bo.Bytes, bo.Pos)
            detail = f"act={ACT_NAME.get(o.FusedActivationFunction())}"
        elif name == "FULLY_CONNECTED" and bo is not None:
            o = fb.FullyConnectedOptions(); o.Init(bo.Bytes, bo.Pos)
            detail = (f"act={ACT_NAME.get(o.FusedActivationFunction())} "
                      f"keep_dims={o.KeepNumDims()}")
        elif name == "MEAN" and bo is not None:
            o = fb.ReducerOptions(); o.Init(bo.Bytes, bo.Pos)
            axt = sg.Tensors(ins[1])
            axb = model.Buffers(axt.Buffer()).DataAsNumpy()
            ax = np.frombuffer(bytes(axb), np.int32).tolist() if axb is not None else "?"
            detail = f"axes={ax} keepdims={o.KeepDims()}"
        elif name in ("PAD", "RESHAPE") and len(ins) > 1:
            pt = sg.Tensors(ins[1])
            pb = model.Buffers(pt.Buffer()).DataAsNumpy()
            detail = f"param={np.frombuffer(bytes(pb), np.int32).tolist() if pb is not None else '?'}"

        oq = ot.Quantization()
        osc = oq.ScaleAsNumpy() if oq is not None else None
        oscale = (f"{float(osc[0]):.3e}" if osc is not None and not isinstance(osc, int)
                  and len(osc) else "-")
        ozp = oq.ZeroPointAsNumpy() if oq is not None else None
        ozp = int(ozp[0]) if ozp is not None and not isinstance(ozp, int) and len(ozp) else 0
        print(f"  {i:3d} {name:20s} in={str(ins):20s} out={outs[0]:3d} "
              f"shape={str(list(oshape) if oshape is not None else []):20s} "
              f"os={oscale} ozp={ozp:4d}  {detail}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
