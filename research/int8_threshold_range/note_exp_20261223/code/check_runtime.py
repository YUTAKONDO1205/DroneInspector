"""XNNPACK と標準の整数演算で, 整数版の出力がどれだけ違うかを一部の画像で測る.
使い方: python check_runtime.py <作業フォルダ>/exp/ea <作業フォルダ>/exp <モデル名 例 A1_MobileNet_s0_f> <枚数>"""
import sys, os; os.environ["TF_CPP_MIN_LOG_LEVEL"] = "3"; import numpy as np, tensorflow as tf; from pathlib import Path
EA, SDX, tag, n = Path(sys.argv[1]), sys.argv[2], sys.argv[3], int(sys.argv[4]); X = np.load(f"{SDX}/{tag.split('_')[0]}/Xt.npy", mmap_mode="r"); ix = np.linspace(0, len(X) - 1, n).astype(int); q = np.load(EA / f"{tag}.npz")["I8_q"][ix]; R = tf.lite.experimental.OpResolverType
for name, r in (("BUILTIN", R.BUILTIN_WITHOUT_DEFAULT_DELEGATES), ("REF", R.BUILTIN_REF)):
    it = tf.lite.Interpreter(model_path=str(EA / "models" / f"{tag}_I8.tflite"), num_threads=2, experimental_op_resolver_type=r); it.allocate_tensors(); i, o = it.get_input_details()[0], it.get_output_details()[0]; sc, zp = i["quantization"]; y = []
    for k in ix: it.set_tensor(i["index"], np.clip(np.round(X[k:k + 1].astype("float32") / 255 / sc) + zp, -128, 127).astype(np.int8)); it.invoke(); y.append(int(it.get_tensor(o["index"]).ravel()[0]))
    d = np.array(y) - q; print(tag, name, "枚数", n, "完全一致", int((d == 0).sum()), "差の最大(刻み)", int(np.abs(d).max()), "上限に達した枚数", int((np.array(y) == 127).sum()), int((q == 127).sum()))
