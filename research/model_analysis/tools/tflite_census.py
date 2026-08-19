#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""実機に載る .tflite のテンソル dtype を数えて JSON に固定する.

なぜ別ファイルにするか:
  check_closedloop.py は素の python で走る (TensorFlow は .venv-tf にしかない).
  ゲート側に TF を要求すると, ゲートが環境依存で落ちるようになる.
  そこで census はここで生成し, ゲートは「JSON が記録した sha256 が実ファイルと
  一致するか」だけを見る. artifact が差し替われば sha256 が変わって落ちる.

数え方の注意 (2026-08-09 に実測して決着):
  allocate_tensors() の**前後**で数が変わる.
    前 (ファイルのグラフ)          : float32=129 / int32=1  / int8=49  計 179
    後 (XNNPACK 委譲後のランタイム): float32=144 / int32=16 / int8=64  計 224
  記録すべきはファイルの中身なので allocate 前を使う. allocate 後を使うと
  TF/XNNPACK を上げただけで数が動く.

使い方: .venv-tf\\Scripts\\python.exe tflite_census.py
"""
from __future__ import annotations

import collections
import hashlib
import io
import json
import os
import pathlib
import sys

os.environ.setdefault("TF_CPP_MIN_LOG_LEVEL", "3")

import numpy as np
import tensorflow as tf

sys.stdout = io.TextIOWrapper(sys.stdout.buffer, encoding="utf-8", errors="replace")

HERE = pathlib.Path(__file__).resolve().parent
RES = HERE.parent / "results"
TFLITE = pathlib.Path(r"C:\Users\PC_User\DroneInspector\crack_classifier_mobilenetv2.tflite")


def main() -> int:
    raw = TFLITE.read_bytes()

    it = tf.lite.Interpreter(model_content=raw)          # allocate しない
    det = it.get_tensor_details()
    file_census = collections.Counter(str(np.dtype(d["dtype"])) for d in det)

    it2 = tf.lite.Interpreter(model_content=raw)
    it2.allocate_tensors()
    rt_census = collections.Counter(str(np.dtype(d["dtype"])) for d in it2.get_tensor_details())

    inp = it2.get_input_details()[0]
    out = it2.get_output_details()[0]

    doc = {
        "path": str(TFLITE),
        "sha256": hashlib.sha256(raw).hexdigest(),
        "bytes": len(raw),
        "tf_version": tf.__version__,
        "file_graph_census": dict(file_census),
        "file_graph_tensors": len(det),
        "runtime_graph_census_after_allocate": dict(rt_census),
        "input_dtype": str(np.dtype(inp["dtype"])),
        "output_dtype": str(np.dtype(out["dtype"])),
        "input_quantization": list(inp["quantization"]),
        "output_quantization": list(out["quantization"]),
        "interpretation": "float32 input and output with int8 weight constants = "
                          "dynamic-range (weights-only) post-training quantization",
    }
    (RES / "tflite_census.json").write_text(
        json.dumps(doc, ensure_ascii=False, indent=2), encoding="utf-8")

    print(f"sha256 {doc['sha256'][:16]}...  bytes {doc['bytes']:,}")
    print(f"file graph    : {doc['file_graph_census']}  total {doc['file_graph_tensors']}")
    print(f"after allocate: {doc['runtime_graph_census_after_allocate']}")
    print(f"io dtypes     : in {doc['input_dtype']} / out {doc['output_dtype']}")
    print(f"wrote {RES / 'tflite_census.json'}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
