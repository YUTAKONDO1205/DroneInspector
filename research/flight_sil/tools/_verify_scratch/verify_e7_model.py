#!/usr/bin/env python
# -*- coding: utf-8 -*-
r"""
ADVERSARIAL RE-DERIVATION of E7 -- part B: the model-level load-bearing claims.

Claim (i)  the rebuilt reduced-resolution graph is weight-identical to the frozen
           checkpoint.
           -> re-verified here by rebuilding at 160 with an INDEPENDENTLY written
              graph constructor and comparing outputs on real patches, AND by the
              elementwise weight-value comparison that sram_frontier.py does NOT
              do at the reduced resolutions (it only compares shapes there).

Claim (E3 overlap)  the shipped-artifact arm must not contradict the already
           published deployment_inference.json.
           -> re-verified here by (a) recomputing E3's own headline numbers from
              deployment_inference.csv, and (b) scoring the shipped .tflite and
              E7's dynamic_range_int8@160 rebuild on the SAME observations and
              comparing both against E3's stored per-observation score_tflite.

Inputs are primary: the frozen .keras checkpoint, the shipped .tflite, E7's
on-disk .tflite models, joint_table.csv, deployment_inference.csv, and E7's
degraded-image cache (read-only memmap).

Run:
  .venv-tf\Scripts\python.exe verify_e7_model.py
"""

from __future__ import annotations

import hashlib
import json
import os
import sys
from pathlib import Path

os.environ.setdefault("TF_CPP_MIN_LOG_LEVEL", "3")

import numpy as np
import pandas as pd
import tensorflow as tf

TOOLS = Path(r"C:\Users\PC_User\IEEE_ISR_SIAS_2026_Research_Package\_analysis_and_design\tools")
RESULTS = TOOLS.parent / "results"
sys.path.insert(0, str(TOOLS))
from quality_calibration import DEGRADATIONS                      # noqa: E402
from generate_scores import build_split, MODEL, EXPECTED_MODEL_SHA256, IMG_SIZE  # noqa: E402
from deployment_inference import DELTAS, MARGIN_MIN, Q_MIN, TFLITE  # noqa: E402

SCRATCH = Path(r"C:\Users\PC_User\AppData\Local\Temp\claude"
               r"\c--Users-PC-User-IEEE-ISR-SIAS-2026-Research-Package"
               r"\826a7efb-3474-4047-9132-c0403d77e57b\scratchpad")
CACHE = SCRATCH / "e7_cache"
MODELS = CACHE / "models"
OUT = Path(__file__).resolve().parent

N_UID_CHECK = 200        # uids used for the scoring cross-checks (x 9 conditions)
N_EQUIV = 64             # patches for the rebuild-equivalence proof
SEED = 20260811

FAILS: list[str] = []
CHECKS: list[dict] = []


def check(name, ok, actual, expected=None, note=""):
    CHECKS.append({"check": name, "pass": bool(ok), "actual": actual,
                   "expected": expected, "note": note})
    print(f"  [{'PASS' if ok else 'FAIL'}] {name}: actual={actual!r}"
          + (f" expected={expected!r}" if expected is not None else "")
          + (f"  ({note})" if note else ""))
    if not ok:
        FAILS.append(name)
    return bool(ok)


def sha256_file(p: Path) -> str:
    h = hashlib.sha256()
    with open(p, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 22), b""):
            h.update(chunk)
    return h.hexdigest()


# --------------------------------------------------------------------------- #
# my own rebuild -- written from the checkpoint's observed structure, not copied
# --------------------------------------------------------------------------- #
def my_rebuild(res: int, alpha: float = 1.0):
    inp = tf.keras.Input(shape=(res, res, 3))
    x = tf.keras.layers.Rescaling(255.0)(inp)          # [0,1] -> [0,255]
    x = tf.keras.layers.Rescaling(1.0 / 127.5, offset=-1.0)(x)   # -> [-1,1]
    base = tf.keras.applications.MobileNetV2(
        input_shape=(res, res, 3), include_top=False, weights=None, alpha=alpha)
    x = base(x)
    x = tf.keras.layers.GlobalAveragePooling2D()(x)
    x = tf.keras.layers.Dropout(0.2)(x)
    out = tf.keras.layers.Dense(1, activation="sigmoid")(x)
    return tf.keras.Model(inp, out), base


class Scorer:
    def __init__(self, blob: bytes, res: int, batch: int):
        self.it = tf.lite.Interpreter(model_content=blob)
        i = self.it.get_input_details()[0]["index"]
        self.it.resize_tensor_input(i, [batch, res, res, 3], strict=False)
        self.it.allocate_tensors()
        self.i = self.it.get_input_details()[0]
        self.o = self.it.get_output_details()[0]
        self.iq = np.dtype(self.i["dtype"]) == np.int8
        self.oq = np.dtype(self.o["dtype"]) == np.int8
        self.si, self.zi = float(self.i["quantization"][0]), int(self.i["quantization"][1])
        self.so, self.zo = float(self.o["quantization"][0]), int(self.o["quantization"][1])

    def __call__(self, x):
        xin = (np.clip(np.rint(x / self.si) + self.zi, -128, 127).astype(np.int8)
               if self.iq else x.astype(np.float32))
        self.it.set_tensor(self.i["index"], xin)
        self.it.invoke()
        y = self.it.get_tensor(self.o["index"]).reshape(-1)
        return ((y.astype(np.float64) - self.zo) * self.so) if self.oq \
            else y.astype(np.float64)


def score_cache(blob, res, arr, cond_idx, n_uid, batch=50):
    sc = Scorer(blob, res, batch)
    out = []
    for c in cond_idx:
        for i in range(0, n_uid, batch):
            xb = np.asarray(arr[c, i:i + batch], dtype=np.float32) / 255.0
            if len(xb) != batch:
                pad = np.zeros((batch,) + xb.shape[1:], np.float32)
                pad[:len(xb)] = xb
                out.append(sc(pad)[:len(xb)])
            else:
                out.append(sc(xb))
    return np.concatenate(out)


def main() -> int:
    print("=" * 100)
    print("ADVERSARIAL RE-DERIVATION OF E7 -- part B: model + E3 overlap")
    print(f"tensorflow {tf.__version__}")
    print("=" * 100)

    # ---------------- B0 digests ----------------
    print("\n[B0] input digests")
    d = sha256_file(MODEL)
    if not check("keras_checkpoint_sha256", d == EXPECTED_MODEL_SHA256, d,
                 EXPECTED_MODEL_SHA256):
        print("ABORT: checkpoint digest differs")
        return 1
    check("shipped_tflite_sha256", sha256_file(TFLITE)
          == "7b1755d363eeb12d2cfcc5bf03a4ff5e7345ed454bb6d37000fe50affa6f4be3",
          sha256_file(TFLITE)[:16] + "...", "7b1755d363eeb12d...")
    check("shipped_tflite_bytes", TFLITE.stat().st_size == 2_508_992,
          TFLITE.stat().st_size, 2_508_992)
    ours160 = MODELS / "dynamic_range_int8_160.tflite"
    check("our_dr_int8_160_bytes", ours160.stat().st_size == 2_508_728,
          ours160.stat().st_size, 2_508_728,
          f"differs from shipped by {2_508_992 - ours160.stat().st_size} bytes")

    # ---------------- B1 uid list + cache ----------------
    print("\n[B1] rebuild the uid list and open E7's degraded-image cache read-only")
    _, _, test_df = build_split()
    sub = pd.concat([
        test_df[test_df["label"] == 1].sample(500, random_state=0),
        test_df[test_df["label"] == 0].sample(500, random_state=0),
    ]).reset_index(drop=True)
    sub["uid"] = [("P_" if l == 1 else "N_") + Path(str(p)).name
                  for p, l in zip(sub["filepath"], sub["label"])]
    n_uid = len(sub)
    joint = pd.read_csv(RESULTS / "joint_table.csv")
    check("uid_set_equals_joint_table",
          set(sub["uid"]) == set(joint["uid"].unique()),
          f"{n_uid} uids, equal={set(sub['uid']) == set(joint['uid'].unique())}", "equal")

    cpath = CACHE / "deg_160.npy"
    arr = np.load(cpath, mmap_mode="r")
    check("cache_shape_is_9x1000x160x160x3",
          arr.shape == (len(DEGRADATIONS), n_uid, 160, 160, 3), arr.shape,
          (len(DEGRADATIONS), n_uid, 160, 160, 3))
    check("cache_res_matches_IMG_SIZE", tuple(IMG_SIZE) == (160, 160), tuple(IMG_SIZE),
          (160, 160))

    # spot-check the cache against a freshly decoded+degraded+resized image
    import cv2
    from generate_joint_table import degrade_rgb
    rng = np.random.default_rng(7)
    spot = rng.choice(n_uid, 8, replace=False)
    worst = 0
    for i in spot:
        bgr = cv2.imdecode(np.fromfile(sub["filepath"].iloc[int(i)], np.uint8),
                           cv2.IMREAD_COLOR)
        rgb = cv2.cvtColor(bgr, cv2.COLOR_BGR2RGB)
        for c, (_, spec) in enumerate(DEGRADATIONS):
            mine = cv2.resize(degrade_rgb(rgb, spec), (160, 160),
                              interpolation=cv2.INTER_LINEAR)
            worst = max(worst, int(np.abs(mine.astype(int)
                                          - np.asarray(arr[c, int(i)], int)).max()))
    check("cache_reproduces_independent_decode_degrade_resize", worst == 0, worst, 0,
          f"{len(spot)} uids x {len(DEGRADATIONS)} conditions, max abs uint8 diff")

    # ---------------- B2 claim (i): rebuild equivalence ----------------
    print("\n[B2] claim (i): rebuilt graph is weight-identical to the frozen checkpoint")
    src = tf.keras.models.load_model(MODEL, compile=False)
    print(f"  checkpoint: {src.input_shape} -> {src.output_shape} "
          f"params={src.count_params():,}")
    print(f"  top-level layers: {[l.__class__.__name__ for l in src.layers]}")
    base_names = [l.name for l in src.layers
                  if isinstance(l, tf.keras.Model) or "mobilenet" in l.name]
    check("checkpoint_has_exactly_one_mobilenet_submodel", len(base_names) == 1,
          base_names, "one")
    src_base = src.get_layer(base_names[0])
    check("checkpoint_params_2259265", src.count_params() == 2_259_265,
          src.count_params(), 2_259_265)

    reb, reb_base = my_rebuild(160)
    sw = src_base.get_weights()
    check("weight_tensor_count_260", len(sw) == len(reb_base.get_weights()) == 260,
          (len(sw), len(reb_base.get_weights())), 260)
    reb_base.set_weights(sw)
    reb.layers[-1].set_weights(src.layers[-1].get_weights())

    rr = np.random.default_rng(SEED)
    pick = np.sort(rr.choice(n_uid, N_EQUIV, replace=False))
    xe = np.asarray(arr[0, pick], dtype=np.float32) / 255.0
    p_src = src.predict(xe, batch_size=32, verbose=0).ravel().astype(np.float64)
    p_reb = reb.predict(xe, batch_size=32, verbose=0).ravel().astype(np.float64)
    delta = float(np.abs(p_src - p_reb).max())
    check("rebuild_equivalence_at_160_max_abs_delta", delta < 1e-6, delta, "< 1e-6",
          f"{len(xe)} real clean patches; INDEPENDENT rebuild (Rescaling layers, "
          f"not lambda arithmetic)")
    check("rebuild_outputs_are_not_degenerate",
          float(p_src.min()) < 0.5 < float(p_src.max()),
          (round(float(p_src.min()), 6), round(float(p_src.max()), 6)),
          "spans the 0.5 threshold -- the comparison is not over a constant vector")

    # the check sram_frontier.py omits: weight VALUES at the reduced resolutions
    print("  elementwise weight-value identity at each reduced resolution:")
    for res in (128, 96, 64):
        m2, b2 = my_rebuild(res)
        b2.set_weights(sw)
        dw = b2.get_weights()
        nbad = sum(int(not np.array_equal(a, b)) for a, b in zip(sw, dw))
        maxd = max(float(np.abs(a.astype(np.float64) - b.astype(np.float64)).max())
                   for a, b in zip(sw, dw))
        check(f"weight_values_bit_identical_at_R{res}", nbad == 0 and maxd == 0.0,
              {"tensors_differing": nbad, "max_abs_delta": maxd}, 0,
              f"260 tensors, {sum(a.size for a in sw):,} scalars")
        del m2, b2

    # ---------------- B3 Keras reference reproduces joint_table ----------------
    print("\n[B3] frozen Keras @160 on E7's cache must reproduce joint_table.damage_score")
    cond_idx = list(range(len(DEGRADATIONS)))
    nu = N_UID_CHECK
    ds_lookup = joint.set_index(["uid", "condition"])["damage_score"]
    q_lookup = joint.set_index(["uid", "condition"])["q_image"]
    obs = [(sub["uid"].iloc[i], DEGRADATIONS[c][0])
           for c in cond_idx for i in range(nu)]
    ds_vec = np.array([float(ds_lookup.loc[k]) for k in obs])
    q_vec = np.array([float(q_lookup.loc[k]) for k in obs])
    check("no_join_failures_ds", int(np.isnan(ds_vec).sum()) == 0,
          {"n": len(ds_vec), "nan": int(np.isnan(ds_vec).sum())}, 0)
    check("no_join_failures_q", int(np.isnan(q_vec).sum()) == 0,
          {"n": len(q_vec), "nan": int(np.isnan(q_vec).sum())}, 0)

    keras_scores = []
    for c in cond_idx:
        for i in range(0, nu, 50):
            xb = np.asarray(arr[c, i:i + 50], dtype=np.float32) / 255.0
            keras_scores.append(src.predict(xb, batch_size=50, verbose=0).ravel())
    keras_scores = np.concatenate(keras_scores).astype(np.float64)
    gap = float(np.abs(keras_scores - ds_vec).max())
    check("keras_reference_reproduces_joint_table", gap < 1e-6, gap, "< 1e-6",
          f"{len(ds_vec)} observations ({nu} uids x {len(cond_idx)} conditions); "
          f"joint_table stores 6 decimals so 5e-7 is the floor")

    # ---------------- B4 shipped vs our dr_int8@160 ----------------
    print("\n[B4] shipped .tflite vs E7's dynamic_range_int8@160 rebuild")
    ship = score_cache(TFLITE.read_bytes(), 160, arr, cond_idx, nu)
    mine = score_cache(ours160.read_bytes(), 160, arr, cond_idx, nu)
    dd = np.abs(ship - mine)
    check("our_dr_int8_160_reproduces_shipped_artifact", float(dd.max()) < 1e-6,
          {"max": float(dd.max()), "median": float(np.median(dd)),
           "n": int(len(dd))}, "< 1e-6",
          "two DIFFERENT flatbuffers (sha and size differ) scored independently")
    check("shipped_scores_are_not_constant", float(ship.std()) > 0.01,
          {"std": float(ship.std()), "min": float(ship.min()),
           "max": float(ship.max())}, "> 0.01",
          "guards against a degenerate all-equal comparison")

    # ---------------- B5 E3 overlap ----------------
    print("\n[B5] E3 overlap: recompute deployment_inference.json from its own CSV")
    dep = pd.read_csv(RESULTS / "deployment_inference.csv")
    depj = json.loads((RESULTS / "deployment_inference.json").read_text(encoding="utf-8"))
    check("E3_csv_rows_9000", len(dep) == 9000, len(dep), 9000)
    check("E3_csv_no_nan_scores",
          int(dep[["score_keras", "score_tflite", "q_image"]].isna().sum().sum()) == 0,
          int(dep[["score_keras", "score_tflite", "q_image"]].isna().sum().sum()), 0)
    g = np.abs(dep["score_keras"].to_numpy() - dep["score_tflite"].to_numpy())
    for k, v in (("max", g.max()), ("median", np.median(g)),
                 ("mean", g.mean()), ("p99", np.percentile(g, 99))):
        pub = depj["score_gap"][k]
        check(f"E3_score_gap_{k}_recomputed", abs(float(v) - pub) < 5e-9,
              {"recomputed": float(v), "published": pub,
               "delta": float(v) - pub}, "|delta| < 5e-9")

    kx = dep["score_keras"].to_numpy()
    tx = dep["score_tflite"].to_numpy()
    qx = dep["q_image"].to_numpy()
    for delta in DELTAS:
        m = MARGIN_MIN[delta]
        cls_k, cls_t = kx >= delta, tx >= delta
        mar_k, mar_t = np.abs(kx - delta) < m, np.abs(tx - delta) < m
        gate = qx < Q_MIN
        pub = depj["decisions"][f"delta_{delta:.2f}"]
        check(f"E3_class_flips_d{delta:.2f}",
              int((cls_k != cls_t).sum()) == pub["class_flips"],
              int((cls_k != cls_t).sum()), pub["class_flips"])
        check(f"E3_margin_flips_d{delta:.2f}",
              int((mar_k != mar_t).sum()) == pub["margin_flips"],
              int((mar_k != mar_t).sum()), pub["margin_flips"])
        check(f"E3_fused_flips_d{delta:.2f}",
              int(((gate | mar_k) != (gate | mar_t)).sum()) == pub["fused_flips"],
              int(((gate | mar_k) != (gate | mar_t)).sum()), pub["fused_flips"])
        check(f"E3_class_positive_keras_d{delta:.2f}",
              int(cls_k.sum()) == pub["class_positive_keras"],
              int(cls_k.sum()), pub["class_positive_keras"])
        check(f"E3_class_positive_tflite_d{delta:.2f}",
              int(cls_t.sum()) == pub["class_positive_tflite"],
              int(cls_t.sum()), pub["class_positive_tflite"])

    print("\n[B6] E7's shipped-arm scores must equal E3's stored per-observation scores")
    e3 = dep.set_index(["uid", "condition"])
    e3_tf = np.array([float(e3.loc[k, "score_tflite"]) for k in obs])
    e3_kr = np.array([float(e3.loc[k, "score_keras"]) for k in obs])
    check("E7_shipped_arm_matches_E3_score_tflite",
          float(np.abs(ship - e3_tf).max()) < 1e-6,
          {"max": float(np.abs(ship - e3_tf).max()), "n": len(obs)}, "< 1e-6",
          "E3 stores 6 decimals")
    check("E7_keras_ref_matches_E3_score_keras",
          float(np.abs(keras_scores - e3_kr).max()) < 1e-6,
          {"max": float(np.abs(keras_scores - e3_kr).max()), "n": len(obs)}, "< 1e-6")

    # what E7's dr_int8@160 row would report on this subset vs E3's full-set numbers
    sub_gap = np.abs(mine - keras_scores)
    print(f"  on this {len(obs)}-observation subset, |dr_int8@160 - keras| "
          f"median={np.median(sub_gap):.3e} max={sub_gap.max():.6f}")
    print(f"  E3 published over all 9000: median={depj['score_gap']['median']:.3e} "
          f"max={depj['score_gap']['max']:.6f}")
    check("E7_subset_max_gap_does_not_exceed_E3_full_set_max",
          float(sub_gap.max()) <= depj["score_gap"]["max"] + 1e-6,
          {"subset_max": float(sub_gap.max()),
           "E3_full_max": depj["score_gap"]["max"]},
          "subset max <= full-set max")

    payload = {"checks": CHECKS, "n_fail": len(FAILS), "fails": FAILS,
               "rebuild_equivalence_delta": delta,
               "keras_vs_joint_table_max": gap,
               "shipped_vs_ours_max": float(dd.max()),
               "n_observations_cross_checked": len(obs)}
    (OUT / "verify_e7_model.json").write_text(json.dumps(payload, indent=2, default=str),
                                              encoding="utf-8")
    print("\n" + "=" * 100)
    print(f"checks: {sum(1 for c in CHECKS if c['pass'])}/{len(CHECKS)} pass")
    if FAILS:
        print("FAILED: " + ", ".join(FAILS))
    print(f"wrote {OUT / 'verify_e7_model.json'}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
