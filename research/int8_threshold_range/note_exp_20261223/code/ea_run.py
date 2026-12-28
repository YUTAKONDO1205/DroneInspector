"""実験A: 学習 -> 4形式へ変換 -> 試験用画像の採点. 1回の起動で1つの (データ, 構造, 乱数) を扱い, h と f の両方を作る."""
import argparse, os, json, time, hashlib
os.environ["TF_CPP_MIN_LOG_LEVEL"] = "3"
from pathlib import Path
import numpy as np, ctypes
# 優先度は通常のまま (下げると, 同じPCの別の処理がある間ほとんど進まない)
ap = argparse.ArgumentParser()
for a in ("data", "arch", "npz", "out"): ap.add_argument("--" + a)
ap.add_argument("--seed", type=int); ap.add_argument("--threads", type=int, default=2); ap.add_argument("--i16", type=int, default=0); ap.add_argument("--per_class", type=int, default=1500)
a = ap.parse_args()
import tensorflow as tf
tf.config.threading.set_intra_op_parallelism_threads(a.threads); tf.config.threading.set_inter_op_parallelism_threads(1)
K = tf.keras; tf.get_logger().setLevel("ERROR")
CUT = dict(MobileNet="conv_pw_10_relu", MobileNetV2="block_12_add", MobileNetV3Small="expanded_conv_8_project_bn", EfficientNetB0="block6c_add")[a.arch]
out = Path(a.out); out.mkdir(parents=True, exist_ok=True); tag = f"{a.data}_{a.arch}_s{a.seed}"
d = {k: np.load(f"{a.npz}/{k}.npy", mmap_mode="r") for k in ("Xp", "yp", "Xt", "yt", "gt")}; rng = np.random.default_rng(1000 + a.seed); K.utils.set_random_seed(1000 + a.seed)
yp = np.array(d["yp"]); idx = np.concatenate([rng.permutation(np.flatnonzero(yp == c))[:a.per_class] for c in (1, 0)]); rng.shuffle(idx)
_, ytr, Xt, yt = np.sort(idx), yp[idx].astype("float32"), d["Xt"], np.array(d["yt"])
t0 = time.time(); log = {}
base = getattr(K.applications, a.arch)(weights="imagenet", include_top=False, input_shape=(160, 160, 3)); base.trainable = False
front = K.Model(base.input, base.get_layer(CUT).output); tail = K.Model(base.get_layer(CUT).output, base.output)
pre = (lambda x: x / 127.5 - 1.0) if a.arch in ("MobileNet", "MobileNetV2") else (lambda x: x)
ff = tf.function(lambda x: front(pre(x), training=False), input_signature=[tf.TensorSpec((None, 160, 160, 3))]); mm = out / f"{tag}.features.tmp"; F = np.memmap(mm, np.float16 if len(idx) > 5000 else np.float32, "w+", shape=(len(idx),) + front.output_shape[1:])
for k in range(0, len(idx), 20): b = idx[k:k + 20]; F[k:k + 20] = ff(d["Xp"][np.sort(b)][np.argsort(np.argsort(b))].astype("float32")).numpy(); log["t_front"] = time.time() - t0
z = K.Input(F.shape[1:]); h = tail(z, training=False); h = K.layers.GlobalAveragePooling2D()(h); h = K.layers.Dropout(0.2)(h)
head = K.layers.Dense(1, name="logit"); clf = K.Model(z, K.layers.Activation("sigmoid")(head(h)))
def full(logit):
    i = K.Input((160, 160, 3)); x = i * 255.0
    if a.arch in ("MobileNet", "MobileNetV2"): x = x / 127.5 - 1.0
    y = head(K.layers.GlobalAveragePooling2D()(tail(front(x, training=False), training=False)))
    return K.Model(i, y if logit else K.layers.Activation("sigmoid")(y))
rep = d["Xp"][np.sort(rng.permutation(idx)[:200])].astype("float32") / 255.0
def convert(m, kind):
    c = tf.lite.TFLiteConverter.from_keras_model(m)
    if kind != "F":
        c.optimizations = [tf.lite.Optimize.DEFAULT]; c.representative_dataset = lambda: ([r[None]] for r in rep)
        if kind == "I16": c.target_spec.supported_ops = [tf.lite.OpsSet.EXPERIMENTAL_TFLITE_BUILTINS_ACTIVATIONS_INT16_WEIGHTS_INT8]; c.inference_input_type = c.inference_output_type = tf.int16
        else: c.target_spec.supported_ops = [tf.lite.OpsSet.TFLITE_BUILTINS_INT8]; c.inference_input_type = c.inference_output_type = tf.int8
    return c.convert()
def score(blob):
    R = tf.lite.experimental.OpResolverType
    try: it = tf.lite.Interpreter(model_content=blob, num_threads=a.threads); it.allocate_tensors(); rt = "xnnpack"
    except RuntimeError: it = tf.lite.Interpreter(model_content=blob, num_threads=a.threads, experimental_op_resolver_type=R.BUILTIN_WITHOUT_DEFAULT_DELEGATES); it.allocate_tensors(); rt = "builtin"
    i, o = it.get_input_details()[0], it.get_output_details()[0]
    s = np.empty(len(Xt)); q = np.empty(len(Xt), np.int32)
    for k in range(len(Xt)):
        x = Xt[k:k + 1].astype("float32") / 255.0
        if i["dtype"] != np.float32: sc, zp = i["quantization"]; info = np.iinfo(i["dtype"]); x = np.clip(np.round(x / sc) + zp, info.min, info.max).astype(i["dtype"])
        it.set_tensor(i["index"], x); it.invoke(); y = it.get_tensor(o["index"]).ravel()[0]
        if o["dtype"] != np.float32: sc, zp = o["quantization"]; q[k] = y; s[k] = (int(y) - zp) * sc
        else: s[k] = y; q[k] = 0
    return s, q, dict(runtime=rt, dtype=o["dtype"].__name__, scale=float(o["quantization"][0]), zero=int(o["quantization"][1]))
def evaluate(mode):
    t = time.time(); r = {"yt": yt, "gt": np.array(d["gt"])}; meta = {}
    r["keras"] = (lambda m: np.concatenate([m(Xt[k:k + 20].astype("float32") / 255.0).numpy().ravel() for k in range(0, len(Xt), 20)]).astype("float64"))((lambda q: tf.function(lambda x: q(x, training=False), input_signature=[tf.TensorSpec((None, 160, 160, 3))]))(full(False)))
    r["F"] = r["keras"]; meta["F"] = dict(dtype="float32", scale=0.0, zero=0, note="Keras の出力を使う (変換での差は1e-6未満)")
    for kind in ("I8",) + (("I8L",) if mode == "f" else ()) + (("I16",) if a.i16 and mode == "f" else ()):
        try:
            t1 = time.time(); blob = convert(full(kind == "I8L"), kind); t2 = time.time(); s, q, o = score(blob); print("[time]", tag, mode, kind, round(t2 - t1, 1), round(time.time() - t2, 1), flush=True)
            r[kind], r[kind + "_q"] = s, q; meta[kind] = dict(o, bytes=len(blob), sha256=hashlib.sha256(blob).hexdigest())
            if kind in ("F", "I8"): (out / "models").mkdir(exist_ok=True); (out / "models" / f"{tag}_{mode}_{kind}.tflite").write_bytes(blob)
        except Exception as e: meta[kind] = dict(error=f"{type(e).__name__}: {str(e)[:200]}")
    np.savez_compressed(out / f"{tag}_{mode}.npz", **r); log[mode] = dict(meta=meta, t_eval=time.time() - t, acc={k: float(np.mean(((r[k] if k != "I8L" else 1 / (1 + np.exp(-r[k]))) >= .5) == yt)) for k in ("keras", "F", "I8", "I8L", "I16") if k in r})
print("[time]", tag, "front", round(log["t_front"], 1), flush=True)
class Seq(K.utils.PyDataset):          # 特徴をまとめて複製しないための小分け. 各回の前に並べ替える
    def __init__(s): super().__init__(); s.p = rng.permutation(len(F))
    def __len__(s): return int(np.ceil(len(F) / 32))
    def __getitem__(s, k): b = s.p[k * 32:(k + 1) * 32]; return np.asarray(F[b], np.float32), ytr[b]
    def on_epoch_end(s): s.p = rng.permutation(len(F))
def fit(lr, ep):
    clf.compile(K.optimizers.Adam(lr), "binary_crossentropy"); return [float(v) for v in clf.fit(Seq(), epochs=ep, verbose=0).history["loss"]]
t = time.time(); tail.trainable = False; log["loss_h"] = fit(1e-3, 5); log["t_h"] = time.time() - t; evaluate("h")
t = time.time(); tail.trainable = True
for l in tail.layers:                  # Keras 3 では training=False を渡しても fit 中は学習モードになるので, 正規化層は明示的に固定する (変更の記録 14)
    if isinstance(l, K.layers.BatchNormalization): l.trainable = False
    if isinstance(l, K.layers.Dropout): l.rate = 0.0       # EfficientNetB0 の後段にある学習時だけのドロップアウトも切る (変更の記録 19)
gap = float(np.abs(tail(np.asarray(F[:32], np.float32), training=False).numpy() - tail(np.asarray(F[:32], np.float32), training=True).numpy()).max()); assert gap < 1e-4, gap
log["loss_f"] = fit(1e-5, 5); log["t_f"] = time.time() - t; evaluate("f"); del F; mm.unlink(missing_ok=True)
clf.save_weights(out / "models" / f"{tag}_f.weights.h5"); log["train_idx_sha256"] = hashlib.sha256(np.sort(idx).tobytes()).hexdigest(); log["t_total"] = time.time() - t0
(out / f"{tag}.json").write_text(json.dumps(log, indent=1)); print(tag, json.dumps({k: log[k] for k in ("t_front", "t_h", "t_f", "t_total")}), log["h"]["acc"], log["f"]["acc"], {k: v.get("error", (v.get("scale"), v.get("zero"))) for k, v in log["f"]["meta"].items()})
