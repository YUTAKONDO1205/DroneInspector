#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""
v2 -- INDEPENDENT re-measurement of the blur-response surface from the original
images, written from scratch against the mandated helpers.

This does not read blur_response.py.  It rebuilds the pipeline the paper's own
generate_joint_table.py uses (read BGR -> RGB -> degrade -> RGB2GRAY -> q_image;
resize -> /255 -> predict) and then triangulates three ways at each probed L:

    mine  vs  blur_response_*.csv   (is the shipped artifact what it claims?)
    mine  vs  joint_table.csv / external_observations.csv   (is it the paper's number?)
    artifact vs reference           (the agent's own claim, recomputed)

Probed levels deliberately include levels the agent's agreement checks do NOT
cover (7, 33), so a surface that was only genuinely measured at 1/15/25 and
fabricated elsewhere would be caught.

Full corridors are used (1000 concrete / 156 tack) in the corridor order, so
predict() batch composition is identical to the artifact's and any residual
difference is real rather than a batching artefact.
"""
from __future__ import annotations

import hashlib
import json
import os
import sys
import time
from pathlib import Path

os.environ.setdefault("TF_CPP_MIN_LOG_LEVEL", "2")

import cv2
import numpy as np
import pandas as pd
import tensorflow as tf

REPO = Path(r"C:\Users\PC_User\IEEE_ISR_SIAS_2026_Research_Package")
AND_TOOLS = REPO / "_analysis_and_design" / "tools"
sys.path.insert(0, str(AND_TOOLS))
from quality_calibration import measure, q_image                             # noqa: E402
from generate_joint_table import degrade_rgb                                 # noqa: E402
from generate_scores import MODEL, IMG_SIZE, EXPECTED_MODEL_SHA256, build_split  # noqa: E402

JOINT = REPO / "_analysis_and_design" / "results" / "joint_table.csv"
QCAL = REPO / "_analysis_and_design" / "results" / "quality_calibration.json"
EXTOBS = REPO / "_external_validation" / "results" / "external_observations.csv"
DMAN = REPO / "_external_validation" / "results" / "data_manifest.csv"
EXT_ROOT = REPO / "_external_validation"
C_CSV = REPO / "_flight_sil" / "results" / "blur_response_concrete.csv"
T_CSV = REPO / "_flight_sil" / "results" / "blur_response_tack.csv"
CONCRETE_DATASET = Path(
    r"C:\Users\PC_User\OneDrive - 近畿大学\ドキュメント\Concrete Crack Images for Classification")

PROBE_LEVELS = [1, 7, 15, 25, 33]      # 7 and 33 are NOT covered by the agent's checks
BATCH = 64
SEED = 987654321                        # my own seed, deliberately not the artifact's

np.random.seed(SEED)
tf.keras.utils.set_random_seed(SEED)

FAILS: list[str] = []


def chk(name: str, ok: bool, detail: str = "") -> bool:
    print(f"[{'PASS' if ok else 'FAIL'}] {name:62s} {detail}")
    if not ok:
        FAILS.append(f"{name}: {detail}")
    return ok


def sha(p: Path) -> str:
    h = hashlib.sha256()
    with p.open("rb") as fh:
        for c in iter(lambda: fh.read(1 << 20), b""):
            h.update(c)
    return h.hexdigest()


def read_rgb(p: Path) -> np.ndarray:
    bgr = cv2.imdecode(np.fromfile(str(p), dtype=np.uint8), cv2.IMREAD_COLOR)
    if bgr is None:
        raise ValueError(f"decode failed: {p}")
    return cv2.cvtColor(bgr, cv2.COLOR_BGR2RGB)


# ----------------------------------------------------------------- provenance
print("=== provenance (assert before use) ===")
d = sha(MODEL)
if d != EXPECTED_MODEL_SHA256:
    print(f"ABORT: model digest {d} != {EXPECTED_MODEL_SHA256}", file=sys.stderr)
    sys.exit(2)
chk("model sha256 == frozen digest", True, d)
chk("frozen digest == the one the task mandates",
    d == "ac3081953737b07ed351c61b93a5268460ea3c7bb2f862ea5538bd8d10ea2e5c", d[:16])

qcal = json.loads(QCAL.read_text(encoding="utf-8"))
ref = qcal["normalization_reference"]
q_min = float(qcal["q_min"])
print(f"  q ref read from disk: L_ref={ref['L_ref']!r} C_ref={ref['C_ref']!r} "
      f"T_clip={ref['T_clip']!r} q_min={q_min!r}")
chk("q reference matches the frozen values stated in the task",
    abs(ref["L_ref"] - 10.142954) < 1e-6 and abs(ref["C_ref"] - 0.019228) < 1e-6
    and ref["T_clip"] == 0.1, "")

model = tf.keras.models.load_model(MODEL)
print(f"  tf {tf.__version__}  model {model.input_shape} -> {model.output_shape}")

# ------------------------------------------------------- concrete corridor
print("\n=== concrete corridor rebuilt from joint_table.csv (independent) ===")
joint = pd.read_csv(JOINT, float_precision="round_trip")
clean = joint[joint.condition == "clean"].reset_index(drop=True)
c_uids = clean.uid.astype(str).tolist()
c_labels = clean.label.astype(int).tolist()
c_paths, missing, label_bad, base_bad = [], [], [], []
for uid, lab, img in zip(c_uids, c_labels, clean.image.astype(str)):
    folder = "Positive" if uid.startswith("P_") else "Negative"
    base = uid[2:]
    if base != img:
        base_bad.append(uid)
    if (folder == "Positive") != (lab == 1):
        label_bad.append(uid)
    fp = CONCRETE_DATASET / folder / base
    if not fp.is_file():
        missing.append(str(fp))
    c_paths.append(fp)
chk("concrete: 1000 uids", len(c_uids) == 1000, f"{len(c_uids)}")
chk("concrete: uid basename == image column", not base_bad, f"bad={len(base_bad)}")
chk("concrete: label agrees with resolved folder", not label_bad, f"mismatches={len(label_bad)}")
chk("concrete: every resolved file exists", not missing, f"missing={len(missing)}")
coll = int((clean.image.value_counts() > 1).sum())
chk("concrete: basename collisions across classes exist (uid needed)", coll > 0,
    f"colliding basenames={coll}")
chk("concrete: class balance 500/500", c_labels.count(1) == 500 and c_labels.count(0) == 500,
    f"pos={c_labels.count(1)} neg={c_labels.count(0)}")

# second, disjoint route to the same 1000 files
_, _, test_df = build_split()
sub = pd.concat([test_df[test_df.label == 1].sample(500, random_state=0),
                 test_df[test_df.label == 0].sample(500, random_state=0)]).reset_index(drop=True)
derived = {str(p) for p in sub.filepath}
resolved = {str(p) for p in c_paths}
chk("concrete: uid resolution == build_split()+sample(500,500,rs=0)", derived == resolved,
    f"only_derived={len(derived-resolved)} only_resolved={len(resolved-derived)} "
    f"n={len(derived)}/{len(resolved)}")

# ---------------------------------------------------------- tack corridor
print("\n=== tack corridor rebuilt from data_manifest.csv (independent) ===")
man = pd.read_csv(DMAN)
timg = man[(man.dataset == "tack") & (man.kind == "image")].sort_values(
    "repo_path").reset_index(drop=True)
t_uids = timg.group_id.astype(str).tolist()
t_labels = [int(x) for x in timg.target.tolist()]
t_paths = [EXT_ROOT / str(x) for x in timg.local_path]
chk("tack: 156 images", len(timg) == 156, f"{len(timg)}")
chk("tack: label string vs target int", all(
    ({"no_crack": 0, "crack": 1}.get(s) == t) for s, t in zip(timg.label.astype(str), t_labels)),
    f"crack={t_labels.count(1)} no_crack={t_labels.count(0)}")
sha_bad = [str(p) for p, s in zip(t_paths, timg.sha256.astype(str)) if sha(p) != s]
chk("tack: all 156 files match manifest sha256", not sha_bad, f"mismatches={len(sha_bad)}")

# ------------------------------------------------- artifact CSVs and reference
c_art = pd.read_csv(C_CSV, float_precision="round_trip")
t_art = pd.read_csv(T_CSV, float_precision="round_trip")
ext_tack = pd.read_csv(EXTOBS, float_precision="round_trip")
ext_tack = ext_tack[ext_tack.dataset == "tack"]
LEVEL_TO_COND = {1: "clean", 15: "motion_blur_15", 25: "motion_blur_25"}

# corridor order must match the artifact's block order, else batching differs
for nm, art, uids in (("concrete", c_art, c_uids), ("tack", t_art, t_uids)):
    ok = art[art.blur_px == 1].uid.astype(str).tolist() == uids
    chk(f"{nm}: my corridor order == artifact L-block order", ok,
        "identical ordering -> identical predict() batching")
    lab_ok = art[art.blur_px == 1].label.to_numpy().tolist() == (
        c_labels if nm == "concrete" else t_labels)
    chk(f"{nm}: artifact label column == my independently sourced labels", lab_ok, "")


def sweep(name, uids, labels, paths, art, refdf, decimals, levels):
    print(f"\n=== re-measuring {name} at L={levels} (full corridor, order preserved) ===")
    t0 = time.time()
    decoded = [read_rgb(p) for p in paths]
    shapes = sorted({d.shape for d in decoded})
    print(f"  decoded {len(decoded)} images shapes={shapes} ({time.time()-t0:.1f}s)")
    chk(f"{name}: identity kernel at L=1 (degrade_rgb('motion',1) == input)",
        all(np.array_equal(degrade_rgb(r, ("motion", 1)), r) for r in decoded),
        f"n={len(decoded)}")
    res = {}
    for L in levels:
        tL = time.time()
        qs, xs = [], []
        for rgb in decoded:
            deg = degrade_rgb(rgb, ("motion", L))
            gray = cv2.cvtColor(deg, cv2.COLOR_RGB2GRAY)
            qs.append(q_image(measure(gray), ref))
            xs.append(cv2.resize(deg, IMG_SIZE, interpolation=cv2.INTER_LINEAR))
        x = np.stack(xs).astype(np.float32) / 255.0
        s = np.asarray(model.predict(x, batch_size=BATCH, verbose=0)).reshape(-1)
        q = np.asarray(qs, dtype=np.float64)
        s = s.astype(np.float64)
        res[L] = (q, s)
        # ---- mine vs the shipped artifact, at full float64
        blk = art[art.blur_px == L].reset_index(drop=True)
        assert blk.uid.astype(str).tolist() == list(uids)
        dq = np.abs(q - blk.q_image.to_numpy(float))
        ds = np.abs(s - blk.damage_score.to_numpy(float))
        print(f"  L={L:2d} ({time.time()-tL:.1f}s)  vs ARTIFACT: max|dq|={dq.max():.3e} "
              f"max|ds|={ds.max():.3e}  exact_q={int((dq==0).sum())}/{len(dq)} "
              f"exact_s={int((ds==0).sum())}/{len(ds)}")
        chk(f"{name} L={L}: my q_image == artifact q_image (bit-exact)", dq.max() == 0.0,
            f"max|dq|={dq.max():.3e} nonzero={int((dq>0).sum())}")
        chk(f"{name} L={L}: my damage_score == artifact damage_score (<=1e-6)",
            ds.max() <= 1e-6, f"max|ds|={ds.max():.3e} bit_exact={int((ds==0).sum())}/{len(ds)}")
        print(f"       median q={np.median(q):.6f}  median score={np.median(s):.6f}  "
              f"q<q_min={float((q<q_min).mean())*100:.1f}%")
        # ---- mine vs the paper's reference table, where one exists
        if L in LEVEL_TO_COND:
            cond = LEVEL_TO_COND[L]
            r = refdf[refdf.condition == cond].set_index(refdf[refdf.condition == cond]
                                                         .uid.astype(str))
            rq = r.loc[list(uids), "q_image"].to_numpy(float)
            rs = r.loc[list(uids), "damage_score"].to_numpy(float)
            for metric, mine_v, ref_v in (("q_image", q, rq), ("damage_score", s, rs)):
                raw = np.abs(mine_v - ref_v)
                quant = np.abs(np.round(mine_v, decimals) - ref_v)
                half_ulp = 0.5 * 10 ** (-decimals)
                print(f"       vs REFERENCE({cond}) {metric:12s}: raw_max={raw.max():.6e} "
                      f"quant_max={quant.max():.3e} nonzero_quant={int((quant>0).sum())} "
                      f"n={len(raw)} raw>halfULP={int((raw>half_ulp+1e-18).sum())}")
                chk(f"{name} L={L} {metric}: mine vs reference raw <= half-ULP({half_ulp:g})",
                    raw.max() <= half_ulp + 1e-18, f"raw_max={raw.max():.6e}")
                chk(f"{name} L={L} {metric}: mine vs reference quantized == 0",
                    quant.max() == 0.0, f"quant_max={quant.max():.3e} "
                    f"nonzero={int((quant>0).sum())}/{len(quant)}")
        del xs, x
    return res, shapes


c_res, c_shapes = sweep("concrete", c_uids, c_labels, c_paths, c_art, joint, 6, PROBE_LEVELS)
chk("concrete image shapes == (227,227,3)", c_shapes == [(227, 227, 3)], str(c_shapes))
t_res, t_shapes = sweep("tack", t_uids, t_labels, t_paths, t_art, ext_tack, 8, PROBE_LEVELS)
chk("tack image shapes == (512,512,3)", t_shapes == [(512, 512, 3)], str(t_shapes))

# --------------------------------------------- tack q rise at L=1->2->3, explained?
print("\n=== is the tack median-q rise at L=1->2->3 the exposure term, as claimed? ===")
tp = [read_rgb(p) for p in t_paths]
rows = []
for L in (1, 2, 3, 4):
    cf, sh, ct = [], [], []
    for rgb in tp:
        g = cv2.cvtColor(degrade_rgb(rgb, ("motion", L)), cv2.COLOR_RGB2GRAY)
        m = measure(g)
        cf.append(m.clip_frac)
        sh.append(min(1.0, m.lap_var / ref["L_ref"]))
        ct.append(min(1.0, m.rms_contrast / ref["C_ref"]))
    rows.append((L, float(np.median(cf)), float(np.mean(cf)),
                 float(np.median(sh)), float(np.median(ct)),
                 int(sum(1 for v in cf if v > 0))))
print("   L  median_clip_frac   mean_clip_frac  median_sharp  median_contr  n_tiles_with_clipping")
for L, mcf, acf, msh, mct, n in rows:
    print(f"  {L:2d}  {mcf:.8f}      {acf:.8f}     {msh:.6f}      {mct:.6f}      {n}/156")
clip_falls = all(rows[i][2] >= rows[i + 1][2] for i in range(len(rows) - 1))
chk("tack: mean clip_frac is non-increasing over L=1..4 (the claimed mechanism)",
    clip_falls, f"means={[round(r[2],8) for r in rows]}")

print("\n" + "=" * 100)
print(f"FAILURES: {len(FAILS)}")
for f in FAILS:
    print("   -", f)
out = Path(__file__).parent / "v2_remeasure_result.json"
out.write_text(json.dumps({
    "probe_levels": PROBE_LEVELS,
    "fails": FAILS,
    "concrete_median_q": {str(L): float(np.median(c_res[L][0])) for L in PROBE_LEVELS},
    "concrete_median_s": {str(L): float(np.median(c_res[L][1])) for L in PROBE_LEVELS},
    "tack_median_q": {str(L): float(np.median(t_res[L][0])) for L in PROBE_LEVELS},
    "tack_median_s": {str(L): float(np.median(t_res[L][1])) for L in PROBE_LEVELS},
    "tack_clip_frac_by_L": rows,
}, indent=2), encoding="utf-8")
print(f"wrote {out}")
sys.exit(1 if FAILS else 0)
