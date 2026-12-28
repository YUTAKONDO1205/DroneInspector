"""R1: 整数版を標準演算 (BUILTIN_REF) で採点し直す. シグモイドの入力 (int8) も同じ推論から読む.
使い方: python ref_score.py <expフォルダ> <出力フォルダ> <mode の順 例 f,h>. 複数同時に起動してよい (.lock で分担する)."""
import os, sys, json, time; os.environ["TF_CPP_MIN_LOG_LEVEL"] = "3"
import warnings; warnings.filterwarnings("ignore")
import numpy as np, tensorflow as tf
from pathlib import Path
EXP, OUT, MODES = Path(sys.argv[1]), Path(sys.argv[2]), sys.argv[3].split(","); OUT.mkdir(parents=True, exist_ok=True)
A4 = ("MobileNetV2", "MobileNet", "EfficientNetB0", "MobileNetV3Small")
JOBS = [f"{d}_{a}_s{s}_{m}" for m in MODES for d, arch in (("A1L", A4[:1]), ("A1", A4), ("A2", A4)) for s in (0, 1, 2) for a in arch]
for tag in JOBS:
    f, lock = OUT / f"{tag}.npz", OUT / f"{tag}.lock"
    if f.exists(): continue
    try: os.close(os.open(lock, os.O_CREAT | os.O_EXCL))
    except FileExistsError: continue
    t = time.time(); X = np.load(EXP / tag.split("_")[0] / "Xt.npy", mmap_mode="r")
    it = tf.lite.Interpreter(model_path=str(EXP / "ea/models" / f"{tag}_I8.tflite"), num_threads=1, experimental_op_resolver_type=tf.lite.experimental.OpResolverType.BUILTIN_REF, experimental_preserve_all_tensors=True)
    it.allocate_tensors(); i, o = it.get_input_details()[0], it.get_output_details()[0]; op = [x for x in it._get_ops_details() if x["op_name"] == "LOGISTIC"][-1]
    assert op["outputs"][0] == o["index"], op; li = int(op["inputs"][0]); L = {x["index"]: x for x in it.get_tensor_details()}[li]; sc, zp = i["quantization"]; q = np.empty(len(X), np.int16); lq = q.copy()
    for k in range(len(X)):
        it.set_tensor(i["index"], np.clip(np.round(X[k:k + 1].astype("float32") / 255.0 / sc) + zp, -128, 127).astype(np.int8)); it.invoke()
        q[k] = it.get_tensor(o["index"]).ravel()[0]; lq[k] = it.get_tensor(li).ravel()[0]
    np.savez_compressed(f, q=q, lq=lq, out=np.array(o["quantization"], float), logit=np.array(L["quantization"], float)); lock.unlink()
    x = np.load(EXP / "ea" / f"{tag}.npz")["I8_q"]; print(tag, "秒", round(time.time() - t), "XNNPACK等と一致", int((x == q).sum()), "/", len(q), "最大差", int(np.abs(x - q).max()), "上限の枚数", int((q == 127).sum()), int((x == 127).sum()), flush=True)
