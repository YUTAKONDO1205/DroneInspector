#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""修正案 A-0 §3: 変換の寄与と量子化の寄与を分離する3アーム比較.

なぜ必要か:
  現状の deployment_inference.py は Keras と「実機に載る .tflite」の2アームしかない.
  この2つの差 (最大 |Δs| = 0.646) は **変換** と **量子化** が混ざった量で,
  査読者に「float32 変換の丸めでそんなに動くわけがない」と言われた時点で反論できない.

  そこで中間アームを足す:
      A: Keras (基準)
      B: 自前の float32 TFLite 変換 (optimizations=[])   -> 変換だけの寄与
      C: 自前の dynamic-range int8 変換                  -> 量子化の寄与
      D: 実機に載っている artifact                       -> 出荷物
  B と D の差が小さければ「D は同一 checkpoint の量子化物」が確定し,
  A-B が丸め以下であることで「動かしているのは量子化」と因果が切れる.

出力: results/conversion_arms.json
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
AND = HERE.parent
ROOT = AND.parent
RES = AND / "results"

KERAS = pathlib.Path(r"C:\Users\PC_User\crack_v11\models\crack_classifier_best.keras")
SHIPPED = pathlib.Path(r"C:\Users\PC_User\DroneInspector\crack_classifier_mobilenetv2.tflite")
IMG = (160, 160)
N = 24
SEED = 20260809


def sha256(b: bytes) -> str:
    return hashlib.sha256(b).hexdigest()


def census(model_bytes: bytes) -> dict:
    it = tf.lite.Interpreter(model_content=model_bytes)
    it.allocate_tensors()
    c = collections.Counter(str(np.dtype(d["dtype"])) for d in it.get_tensor_details())
    return dict(c)


def run_tflite(model_bytes: bytes, x: np.ndarray) -> np.ndarray:
    it = tf.lite.Interpreter(model_content=model_bytes)
    it.allocate_tensors()
    i = it.get_input_details()[0]
    o = it.get_output_details()[0]
    out = np.zeros(len(x), np.float64)
    for k in range(len(x)):
        it.set_tensor(i["index"], x[k:k + 1])
        it.invoke()
        out[k] = float(it.get_tensor(o["index"]).reshape(-1)[0])
    return out


def stats(a: np.ndarray, b: np.ndarray) -> dict:
    d = np.abs(a - b)
    return {"median": float(np.median(d)), "max": float(d.max()), "mean": float(d.mean())}


def main() -> int:
    km = tf.keras.models.load_model(KERAS, compile=False)

    # 合成入力: 実画像を使わないので, データセットのライセンスにも触れない.
    rng = np.random.default_rng(SEED)
    x = rng.random((N, IMG[0], IMG[1], 3), dtype=np.float32)

    p_keras = km.predict(x, batch_size=8, verbose=0).reshape(-1).astype(np.float64)

    conv = tf.lite.TFLiteConverter.from_keras_model(km)
    conv.optimizations = []
    f32 = conv.convert()

    conv2 = tf.lite.TFLiteConverter.from_keras_model(km)
    conv2.optimizations = [tf.lite.Optimize.DEFAULT]   # dynamic range: weights int8
    i8 = conv2.convert()

    shipped = SHIPPED.read_bytes()

    p_f32 = run_tflite(f32, x)
    p_i8 = run_tflite(i8, x)
    p_ship = run_tflite(shipped, x)

    out = {
        "n_inputs": N,
        "seed": SEED,
        "input": "uniform random float32 in [0,1), 160x160x3 (no dataset image is used)",
        "tf_version": tf.__version__,
        "keras_sha256": sha256(KERAS.read_bytes()),
        "arms": {
            "A_keras": {"bytes": None},
            "B_float32_tflite": {"bytes": len(f32), "dtype_census": census(f32),
                                 "sha256": sha256(f32)},
            "C_dynamic_range_int8_tflite": {"bytes": len(i8), "dtype_census": census(i8),
                                            "sha256": sha256(i8)},
            "D_shipped_artifact": {"bytes": len(shipped), "dtype_census": census(shipped),
                                   "sha256": sha256(shipped), "path": str(SHIPPED)},
        },
        "score_differences": {
            "A_vs_B_conversion_only": stats(p_keras, p_f32),
            "A_vs_D_conversion_plus_quantization": stats(p_keras, p_ship),
            "B_vs_D": stats(p_f32, p_ship),
            "C_vs_D_our_quantization_vs_shipped": stats(p_i8, p_ship),
            "A_vs_C": stats(p_keras, p_i8),
        },
        "size_ratio_f32_over_shipped": len(f32) / len(shipped),
    }
    (RES / "conversion_arms.json").write_text(
        json.dumps(out, ensure_ascii=False, indent=2), encoding="utf-8")

    print(f"TF {tf.__version__}   inputs={N} (seed {SEED})")
    print()
    print(f"{'arm':34s} {'bytes':>12s}  dtype census")
    for k, v in out["arms"].items():
        if v["bytes"] is None:
            print(f"{k:34s} {'-':>12s}  (keras)")
        else:
            print(f"{k:34s} {v['bytes']:12,d}  {v['dtype_census']}")
    print()
    for k, v in out["score_differences"].items():
        print(f"{k:38s} median |Ds| = {v['median']:.3e}   max |Ds| = {v['max']:.3e}")
    print()
    print(f"float32 conversion is {out['size_ratio_f32_over_shipped']:.2f}x "
          f"the shipped artifact")
    print(f"wrote {RES / 'conversion_arms.json'}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
