#!/usr/bin/env python
# -*- coding: utf-8 -*-
r"""
MEASURED motion-blur response surface:  (image, smear length L) -> (q_image, damage_score).

WHY THIS EXISTS
---------------
Experiment E4 modelled traverse speed as a choice among three *discrete* measured
conditions (clean / motion_blur_15 / motion_blur_25).  The flight simulator needs
something continuous: it computes a smear length in pixels from vehicle motion and
must look up what the quality gate and the classifier actually do at that smear
length.  So we measure the same pipeline on the same images at every integer
L in 1..40 instead of at three points.

The surface must *be* the paper's measurement, not a lookalike.  Two structural
guarantees, both checked at runtime and recorded in the JSON manifest:

  1. The kernel used here is literally generate_joint_table.degrade_rgb(rgb, ("motion", L)).
     For L = 1 that kernel is [[1.0]] -- the identity -- so L=1 must reproduce
     the 'clean' rows bit-for-bit, and L=15 / L=25 must reproduce
     'motion_blur_15' / 'motion_blur_25'.
  2. Nothing about the corridors is re-derived.  The concrete uid list is READ from
     _analysis_and_design/results/joint_table.csv and resolved back to files; the TACK
     list is READ from _external_validation/results/data_manifest.csv exactly the way
     run_external_experiment.py reads it.

CORRIDORS
---------
CONCRETE  1,000 test patches.  uid list comes from joint_table.csv (9 conditions x
          1,000 uids = 9,000 rows).  uid is 'P_<basename>' / 'N_<basename>' because
          basenames collide across Positive/ and Negative/ (31 collisions measured),
          so the basename alone is not a key.  Row order inside each L-block is the
          order of joint_table.csv's 'clean' block, i.e. the paper's split order.

TACK      156 real tunnel-lining tiles, preprocessed exactly as
          run_external_experiment.py does: read_rgb -> degrade_rgb -> RGB2GRAY ->
          q_image(measure(gray), ref) -> resize(160,160,INTER_LINEAR) -> /255.0.
          Image list = data_manifest.csv rows with dataset=='tack' and kind=='image',
          sorted by repo_path.  Labels come from that same manifest ('label' string
          and 'target' int) -- run_external_experiment.py's own label source -- so
          external_observations.csv is NOT needed for labels, only as the reference
          table for the agreement checks.

PER-(image, L) PIPELINE  (identical in structure to generate_joint_table.py)
    rgb -> deg = degrade_rgb(rgb, ("motion", L))
        -> gray = cvtColor(deg, RGB2GRAY)
        -> q    = q_image(measure(gray), ref)
        -> x    = resize(deg, (160,160), INTER_LINEAR).astype(float32) / 255.0
        -> s    = model.predict(whole L-level batch, batch_size=64)

AGREEMENT CHECKS (the whole point)
----------------------------------
For each corridor, 3 conditions x 2 metrics = 6 deltas; 12 in total.
Each delta is reported twice, because the reference CSVs are quantized on disk
(joint_table.csv was written with float_format='%.6f', external_observations.csv
with '%.8f'):

  raw       max |mine - reference_on_disk|        -- includes <=5e-7 (concrete) /
                                                     <=5e-9 (TACK) of pure CSV rounding
  quantized max |round(mine, d) - reference|      -- CSV rounding removed; 0.0 here
                                                     means bit-identical recomputation

q_image is pure float64 OpenCV/NumPy and is expected to be exactly 0.0 quantized.
damage_score comes from a CPU conv net whose reduction order across threads is not
pinned, so a residual of order 1e-7 is expected there; the ACTUAL maximum is reported
either way and never suppressed.

DETERMINISM NOTE
----------------
Python / NumPy / TensorFlow seeds are pinned, but tf.config.experimental.
enable_op_determinism() is deliberately left OFF by default (--deterministic-ops to
turn it on).  The reference artifacts were produced without it; enabling it here
could shift inference results relative to the very artifacts we are checking against.
Seeds do not affect inference anyway -- there is no sampling, augmentation, or dropout
in this script.  The residual damage_score delta is reported as measured evidence
rather than hidden behind a determinism switch.

USAGE
    .venv-tf\Scripts\python.exe _flight_sil\tools\blur_response.py
    .venv-tf\Scripts\python.exe _flight_sil\tools\blur_response.py --max-blur 40 --batch 64
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import platform
import random
import sys
import time
from pathlib import Path

os.environ.setdefault("TF_CPP_MIN_LOG_LEVEL", "2")

import cv2
import numpy as np
import pandas as pd
import tensorflow as tf

# ---------------------------------------------------------------- repo layout
TOOLS = Path(__file__).resolve().parent
FLIGHT_SIL = TOOLS.parent
REPO = FLIGHT_SIL.parent
AND_TOOLS = REPO / "_analysis_and_design" / "tools"
AND_RESULTS = REPO / "_analysis_and_design" / "results"
EXT_ROOT = REPO / "_external_validation"
EXT_RESULTS = EXT_ROOT / "results"
OUT_DIR = FLIGHT_SIL / "results"

JOINT_TABLE = AND_RESULTS / "joint_table.csv"
QCAL_JSON = AND_RESULTS / "quality_calibration.json"
DATA_MANIFEST = EXT_RESULTS / "data_manifest.csv"
EXT_OBS = EXT_RESULTS / "external_observations.csv"

CONCRETE_DATASET = Path(
    r"C:\Users\PC_User\OneDrive - 近畿大学\ドキュメント\Concrete Crack Images for Classification"
)

# Reuse, do not reimplement.  These are the paper's own measurement functions.
sys.path.insert(0, str(AND_TOOLS))
from quality_calibration import measure, q_image                      # noqa: E402
from generate_joint_table import degrade_rgb                          # noqa: E402
from generate_scores import MODEL, IMG_SIZE, EXPECTED_MODEL_SHA256, build_split  # noqa: E402

# Seeds.  Pinned for the record; inference here is seed-independent.
PY_SEED = 20260810
NP_SEED = 20260810
TF_SEED = 20260810

# Which discrete measured condition each L level must reproduce.
LEVEL_TO_CONDITION = {1: "clean", 15: "motion_blur_15", 25: "motion_blur_25"}

TACK_LABEL_ENCODING = {"no_crack": 0, "crack": 1}

# Pass criteria for the agreement checks.
TOL_Q_RAW = 1e-6            # q_image, reference read straight off disk
TOL_SCORE_RAW = 1e-5        # damage_score, reference read straight off disk
TOL_Q_QUANT = 0.0           # q_image, CSV rounding removed -> must be exact
TOL_SCORE_QUANT = 1e-5      # damage_score, CSV rounding removed


# ---------------------------------------------------------------- utilities
def sha256_file(path: Path) -> str:
    d = hashlib.sha256()
    with path.open("rb") as fh:
        for chunk in iter(lambda: fh.read(1 << 20), b""):
            d.update(chunk)
    return d.hexdigest()


def read_rgb(path: Path) -> np.ndarray:
    """Byte-identical to run_external_experiment.read_rgb (non-ASCII paths exist)."""
    bgr = cv2.imdecode(np.fromfile(str(path), dtype=np.uint8), cv2.IMREAD_COLOR)
    if bgr is None:
        raise ValueError(f"image decode failed: {path}")
    return cv2.cvtColor(bgr, cv2.COLOR_BGR2RGB)


class CheckLog:
    """
    Every self-check lands here so the run can report pass/fail with real numbers.

    hard=True  -> a correctness requirement; failing one fails the run.
    hard=False -> a measured diagnostic recorded for the record.  It is still
                  printed and still stored, but it does not fail the run, because
                  it describes what the data does rather than whether the
                  recomputation is faithful.  (Example: median q vs L is not
                  globally monotone -- see the monotonicity section.)
    """

    def __init__(self) -> None:
        self.items: list[dict] = []

    def add(self, name: str, passed: bool, detail: dict, note: str = "",
            hard: bool = True) -> bool:
        passed = bool(passed)
        clean_detail = {k: (bool(v) if isinstance(v, (bool, np.bool_)) else
                            int(v) if isinstance(v, (np.integer,)) else
                            float(v) if isinstance(v, (np.floating,)) else v)
                        for k, v in detail.items()}
        self.items.append({"check": name, "pass": passed, "hard": bool(hard),
                           "note": note, **clean_detail})
        flag = ("PASS" if passed else "FAIL") if hard else ("yes " if passed else "no  ")
        extras = " ".join(
            f"{k}={v:.3e}" if isinstance(v, float) else f"{k}={v}"
            for k, v in clean_detail.items()
        )
        print(f"  [{flag}] {name:52s} {extras}" + (f"  ({note})" if note else ""))
        return passed

    @property
    def all_passed(self) -> bool:
        return all(i["pass"] for i in self.items if i["hard"])

    @property
    def failures(self) -> list[str]:
        return [i["check"] for i in self.items if i["hard"] and not i["pass"]]

    @property
    def diagnostics_false(self) -> list[str]:
        return [i["check"] for i in self.items if not i["hard"] and not i["pass"]]


# ---------------------------------------------------------------- corridors
def build_concrete_corridor(checks: CheckLog) -> tuple[list[str], list[int], list[Path], pd.DataFrame]:
    """
    Read the uid list out of joint_table.csv and resolve every uid back to its file.
    The split is NOT re-derived here; build_split() is used later only as an
    independent corroboration that the resolution recovered the paper's split.
    """
    jt = pd.read_csv(JOINT_TABLE)
    checks.add("concrete/joint_table_shape",
               len(jt) == 9000 and jt["uid"].nunique() == 1000 and jt["condition"].nunique() == 9,
               {"rows": len(jt), "uids": int(jt["uid"].nunique()),
                "conditions": int(jt["condition"].nunique())})

    clean = jt[jt["condition"] == "clean"].reset_index(drop=True)
    checks.add("concrete/clean_block_is_1000_unique_uids",
               len(clean) == 1000 and clean["uid"].nunique() == 1000,
               {"rows": len(clean), "unique": int(clean["uid"].nunique())})

    uids = clean["uid"].astype(str).tolist()
    labels = clean["label"].astype(int).tolist()

    # uid -> file.  'P_' -> Positive/, 'N_' -> Negative/.
    paths: list[Path] = []
    prefix_bad, image_col_bad, label_bad, missing = [], [], [], []
    for uid, lab, img_col in zip(uids, labels, clean["image"].astype(str)):
        if uid[:2] not in ("P_", "N_"):
            prefix_bad.append(uid)
            paths.append(Path("<unresolved>"))
            continue
        folder = "Positive" if uid[0] == "P" else "Negative"
        base = uid[2:]
        if base != img_col:
            image_col_bad.append(uid)
        # The mandated cross-check: joint_table's label must agree with the folder
        # the uid resolves to.  Positive/ <-> label 1, Negative/ <-> label 0.
        if (folder == "Positive") != (lab == 1):
            label_bad.append(uid)
        fp = CONCRETE_DATASET / folder / base
        if not fp.is_file():
            missing.append(str(fp))
        paths.append(fp)

    checks.add("concrete/uid_prefix_wellformed", not prefix_bad, {"bad": len(prefix_bad)})
    checks.add("concrete/uid_basename_matches_image_column", not image_col_bad,
               {"mismatches": len(image_col_bad)})
    checks.add("concrete/label_matches_resolved_folder", not label_bad,
               {"mismatches": len(label_bad), "n": len(uids)},
               "hard failure if nonzero -- uid resolution would be wrong")
    checks.add("concrete/all_files_exist", not missing, {"missing": len(missing)})
    if missing:
        print("    first missing:", missing[:3])

    # 31 basename collisions across the two class folders are why uid exists at all.
    coll = int((clean["image"].value_counts() > 1).sum())
    checks.add("concrete/basename_collisions_present", coll > 0,
               {"colliding_basenames": coll},
               "uid is required because basenames are not unique across classes")

    checks.add("concrete/class_balance", labels.count(1) == 500 and labels.count(0) == 500,
               {"positive": labels.count(1), "negative": labels.count(0)})
    return uids, labels, paths, jt


def corroborate_split(paths: list[Path], checks: CheckLog) -> dict:
    """
    Independent corroboration: generate_joint_table.py drew its 1,000 images from
    build_split()'s test_df with random_state=0, 500 per class.  Re-deriving that
    here is not how the corridor is defined -- it is a second, disjoint route to
    the same file set.  If the two routes disagree, the uid resolution is wrong.
    """
    _, _, test_df = build_split()
    half = 500
    sub = pd.concat([
        test_df[test_df["label"] == 1].sample(half, random_state=0),
        test_df[test_df["label"] == 0].sample(half, random_state=0),
    ]).reset_index(drop=True)
    derived = {str(p) for p in sub["filepath"]}
    resolved = {str(p) for p in paths}
    ok = derived == resolved
    detail = {"n_derived": len(derived), "n_resolved": len(resolved),
              "only_in_derived": len(derived - resolved),
              "only_in_resolved": len(resolved - derived)}
    checks.add("concrete/uid_resolution_matches_build_split", ok, detail,
               "second independent route to the same 1,000 files")
    return detail


def build_tack_corridor(checks: CheckLog) -> tuple[list[str], list[int], list[Path], pd.DataFrame]:
    """Same list, same order, same label source as run_external_experiment.py."""
    manifest = pd.read_csv(DATA_MANIFEST, keep_default_na=True)
    images = manifest[(manifest["dataset"] == "tack") & (manifest["kind"] == "image")].copy()
    images = images.sort_values("repo_path").reset_index(drop=True)
    checks.add("tack/image_count_is_156", len(images) == 156, {"n": len(images)})

    uids = images["group_id"].astype(str).tolist()
    label_str = images["label"].astype(str).tolist()
    targets = [int(t) for t in images["target"].tolist()]

    # Labels ARE available in the manifest (columns 'label' and 'target'), which is
    # exactly where run_external_experiment.py takes them from, so
    # external_observations.csv is not consulted for labels.
    enc_bad = [u for u, s, t in zip(uids, label_str, targets)
               if TACK_LABEL_ENCODING.get(s) != t]
    checks.add("tack/label_string_matches_target_int", not enc_bad,
               {"mismatches": len(enc_bad),
                "crack": targets.count(1), "no_crack": targets.count(0)},
               "labels from data_manifest.csv, same source as run_external_experiment.py")

    # Verify the 156 tack files against the manifest digests before measuring them.
    paths, sha_bad, byte_bad = [], [], []
    for row in images.itertuples(index=False):
        local = EXT_ROOT / str(row.local_path)
        if not local.is_file():
            raise FileNotFoundError(local)
        if sha256_file(local) != str(row.sha256):
            sha_bad.append(str(local))
        if local.stat().st_size != int(row.bytes):
            byte_bad.append(str(local))
        paths.append(local)
    checks.add("tack/file_sha256_matches_manifest", not sha_bad and not byte_bad,
               {"files_checked": len(paths), "sha_mismatch": len(sha_bad),
                "byte_mismatch": len(byte_bad)})
    checks.add("tack/uid_unique", len(set(uids)) == len(uids), {"unique": len(set(uids))})
    return uids, targets, paths, images


# ---------------------------------------------------------------- measurement
def sweep(model, name: str, uids, labels, paths, ref, levels, batch, checks: CheckLog):
    """Measure (q_image, damage_score) for every image at every L.  L-level batches."""
    t0 = time.time()
    decoded = [read_rgb(p) for p in paths]
    shapes = sorted({d.shape for d in decoded})
    print(f"  {name}: decoded {len(decoded)} images, shapes={shapes} "
          f"({time.time() - t0:.1f}s)")

    q_grid = np.zeros((len(levels), len(decoded)), dtype=np.float64)
    s_grid = np.zeros((len(levels), len(decoded)), dtype=np.float64)
    identity_ok = 0

    for li, L in enumerate(levels):
        tL = time.time()
        qs, xs = [], []
        for rgb in decoded:
            deg = degrade_rgb(rgb, ("motion", L))
            if L == 1 and np.array_equal(deg, rgb):
                identity_ok += 1
            gray = cv2.cvtColor(deg, cv2.COLOR_RGB2GRAY)
            qs.append(q_image(measure(gray), ref))
            xs.append(cv2.resize(deg, IMG_SIZE, interpolation=cv2.INTER_LINEAR))
        x = np.stack(xs).astype(np.float32) / 255.0
        if float(x.min()) < 0.0 or float(x.max()) > 1.0:
            raise ValueError(f"{name}: model inputs escaped [0,1] at L={L}")
        s = np.asarray(model.predict(x, batch_size=batch, verbose=0)).reshape(-1)
        if len(s) != len(decoded):
            raise ValueError(f"{name}: model output length mismatch at L={L}")
        q_grid[li] = qs
        s_grid[li] = s
        del xs, x
        if L in LEVEL_TO_CONDITION or L % 10 == 0:
            print(f"    L={L:2d}  q_med={np.median(q_grid[li]):.6f} "
                  f"score_med={np.median(s_grid[li]):.6f}  ({time.time() - tL:.1f}s)")

    checks.add(f"{name}/L1_kernel_is_identity", identity_ok == len(decoded),
               {"identical": identity_ok, "n": len(decoded)},
               "degrade_rgb(rgb, ('motion',1)) must return rgb unchanged")

    rows = []
    for li, L in enumerate(levels):
        for j, (uid, lab) in enumerate(zip(uids, labels)):
            rows.append({"uid": uid, "label": int(lab), "blur_px": int(L),
                         "q_image": float(q_grid[li, j]),
                         "damage_score": float(s_grid[li, j])})
    df = pd.DataFrame(rows, columns=["uid", "label", "blur_px", "q_image", "damage_score"])
    return df, q_grid, s_grid, shapes, time.time() - t0


# ---------------------------------------------------------------- agreement
def agree(name, uids, q_grid, s_grid, levels, ref_table, decimals, checks: CheckLog) -> dict:
    """
    Compare the surface against the paper's discrete measured conditions.
    Reference tables are quantized on disk, so each delta is reported twice:
    raw (includes CSV rounding) and quantized (CSV rounding removed).
    """
    out = {}
    lvl_index = {L: i for i, L in enumerate(levels)}
    for L, cond in LEVEL_TO_CONDITION.items():
        if L not in lvl_index:
            checks.add(f"{name}/L{L}_vs_{cond}/level_measured", False,
                       {"requested_L": L, "max_L": max(levels)},
                       "mandatory comparison level was not swept")
            continue
        sub = ref_table[ref_table["condition"] == cond]
        by_uid = sub.set_index(sub["uid"].astype(str))
        if len(by_uid) != len(uids) or not set(uids).issubset(set(by_uid.index)):
            checks.add(f"{name}/L{L}_vs_{cond}/uid_coverage", False,
                       {"ref_rows": len(by_uid), "corridor": len(uids)})
            continue
        checks.add(f"{name}/L{L}_vs_{cond}/uid_coverage", True,
                   {"ref_rows": len(by_uid), "corridor": len(uids)})
        i = lvl_index[L]
        for metric, grid in (("q_image", q_grid), ("damage_score", s_grid)):
            mine = grid[i]
            theirs = by_uid.loc[uids, metric].to_numpy(float)
            raw = np.abs(mine - theirs)
            quant = np.abs(np.round(mine, decimals) - theirs)
            k = int(np.argmax(raw))
            tol_raw = TOL_Q_RAW if metric == "q_image" else TOL_SCORE_RAW
            tol_quant = TOL_Q_QUANT if metric == "q_image" else TOL_SCORE_QUANT
            d = {
                "n": int(len(mine)),
                "max_abs_diff_raw": float(raw.max()),
                "max_abs_diff_quantized": float(quant.max()),
                "mean_abs_diff_raw": float(raw.mean()),
                "n_nonzero_quantized": int((quant > 0).sum()),
                "argmax_uid": uids[k],
                "mine_at_argmax": float(mine[k]),
                "reference_at_argmax": float(theirs[k]),
                "reference_decimals_on_disk": decimals,
            }
            passed = bool(raw.max() < tol_raw and quant.max() <= tol_quant)
            checks.add(f"{name}/L{L}_vs_{cond}/{metric}", passed,
                       {"max_raw": d["max_abs_diff_raw"],
                        "max_quantized": d["max_abs_diff_quantized"],
                        "nonzero_quantized": d["n_nonzero_quantized"]},
                       f"tol raw<{tol_raw:g}, quantized<={tol_quant:g}")
            d["pass"] = passed
            out[f"L{L}_vs_{cond}__{metric}"] = d
    return out


def monotonicity(q_grid, s_grid, levels) -> dict:
    """
    Describe median q (and median damage_score) as a function of L.

    This is a DIAGNOSTIC, not a correctness gate.  q_image is the geometric mean of
    sharpness, contrast and exposure terms, and the exposure term is 1 - clip_frac/T_clip:
    smearing an image with clipped (blown-out or crushed) pixels averages them back
    inside range, so a small kernel can RAISE q before sharpness starts to dominate.
    Any non-monotone step is therefore reported with its size and location rather than
    treated as a failure.
    """
    med_q = [float(np.median(q_grid[i])) for i in range(len(levels))]
    med_s = [float(np.median(s_grid[i])) for i in range(len(levels))]
    dq = np.diff(med_q)
    viol = [{"from_L": int(levels[i]), "to_L": int(levels[i + 1]),
             "delta": float(dq[i])} for i in range(len(dq)) if dq[i] > 0]
    # Monotone once past the exposure-recovery region: check from the argmax onward.
    peak = int(np.argmax(med_q))
    tail_dq = np.diff(med_q[peak:])
    tail_viol = [{"from_L": int(levels[peak + i]), "to_L": int(levels[peak + i + 1]),
                  "delta": float(tail_dq[i])} for i in range(len(tail_dq)) if tail_dq[i] > 0]
    return {
        "levels": [int(L) for L in levels],
        "median_q_image": med_q,
        "median_damage_score": med_s,
        "q_non_increasing_over_full_range": len(viol) == 0,
        "q_increase_violations": viol,
        "q_peak_at_L": int(levels[peak]),
        "q_peak_value": med_q[peak],
        "q_non_increasing_after_peak": len(tail_viol) == 0,
        "q_increase_violations_after_peak": tail_viol,
        "q_first": med_q[0], "q_last": med_q[-1],
        "q_total_drop": med_q[0] - med_q[-1],
        "q_largest_single_step_decrease": float(max(0.0, -dq.min())),
        "q_largest_single_step_decrease_at_L": int(levels[int(np.argmin(dq)) + 1]),
        "q_largest_single_step_increase": float(max(0.0, dq.max())),
        "q_largest_single_step_increase_at_L": int(levels[int(np.argmax(dq)) + 1]),
        "s_first": med_s[0], "s_last": med_s[-1],
    }


# ---------------------------------------------------------------- main
def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--max-blur", type=int, default=40, help="highest integer L (px)")
    ap.add_argument("--batch", type=int, default=64)
    ap.add_argument("--deterministic-ops", action="store_true",
                    help="enable TF op determinism (OFF by default: the reference "
                         "artifacts were produced without it)")
    ap.add_argument("--out", type=Path, default=OUT_DIR)
    args = ap.parse_args()

    random.seed(PY_SEED)
    np.random.seed(NP_SEED)
    tf.keras.utils.set_random_seed(TF_SEED)
    if args.deterministic_ops:
        tf.config.experimental.enable_op_determinism()

    t_start = time.time()
    checks = CheckLog()
    args.out.mkdir(parents=True, exist_ok=True)
    levels = list(range(1, args.max_blur + 1))

    print("=== provenance ===")
    if not MODEL.is_file():
        print(f"ERROR: model not found: {MODEL}", file=sys.stderr)
        return 2
    model_sha = sha256_file(MODEL)
    if model_sha != EXPECTED_MODEL_SHA256:
        print(f"ABORT: checkpoint SHA-256 mismatch\n  got      {model_sha}\n"
              f"  expected {EXPECTED_MODEL_SHA256}", file=sys.stderr)
        return 2
    print(f"  model        {MODEL}\n  model sha256 {model_sha}  (matches frozen digest)")

    input_digests = {
        "model": {"path": str(MODEL), "sha256": model_sha},
        "joint_table_csv": {"path": str(JOINT_TABLE), "sha256": sha256_file(JOINT_TABLE)},
        "quality_calibration_json": {"path": str(QCAL_JSON), "sha256": sha256_file(QCAL_JSON)},
        "data_manifest_csv": {"path": str(DATA_MANIFEST), "sha256": sha256_file(DATA_MANIFEST)},
        "external_observations_csv": {"path": str(EXT_OBS), "sha256": sha256_file(EXT_OBS)},
    }

    calib = json.loads(QCAL_JSON.read_text(encoding="utf-8"))
    ref = calib["normalization_reference"]
    q_min = float(calib["q_min"])
    print(f"  q reference  L_ref={ref['L_ref']:.6f} C_ref={ref['C_ref']:.6f} "
          f"T_clip={ref['T_clip']} q_min={q_min}  (read from disk, not retyped)")

    model = tf.keras.models.load_model(MODEL)
    if list(model.input_shape) != [None, 160, 160, 3] or int(model.output_shape[-1]) != 1:
        print(f"ABORT: model I/O mismatch {model.input_shape} -> {model.output_shape}",
              file=sys.stderr)
        return 2
    print(f"  model I/O    {model.input_shape} -> {model.output_shape}")
    print(f"  L levels     {levels[0]}..{levels[-1]} ({len(levels)} levels)")

    print("\n=== corridor construction ===")
    c_uids, c_labels, c_paths, joint = build_concrete_corridor(checks)
    split_detail = corroborate_split(c_paths, checks)
    t_uids, t_labels, t_paths, tack_manifest = build_tack_corridor(checks)

    print("\n=== measuring CONCRETE corridor ===")
    c_df, c_q, c_s, c_shapes, c_secs = sweep(
        model, "concrete", c_uids, c_labels, c_paths, ref, levels, args.batch, checks)
    print("\n=== measuring TACK corridor ===")
    t_df, t_q, t_s, t_shapes, t_secs = sweep(
        model, "tack", t_uids, t_labels, t_paths, ref, levels, args.batch, checks)

    # Written WITHOUT float_format on purpose: pandas' default repr round-trips
    # float64 exactly.  A fixed float_format (e.g. '%.8f') quantizes the artifact,
    # and anyone later re-rounding it to joint_table.csv's 6 decimals then hits
    # double-rounding ties -- measured: 6 of 1000 uids flipped by exactly 1e-6 on
    # an '%.8f' draft of this file even though the float64 values agreed exactly.
    # A response surface that is going to be interpolated should be lossless.
    c_csv = args.out / "blur_response_concrete.csv"
    t_csv = args.out / "blur_response_tack.csv"
    c_df.to_csv(c_csv, index=False)
    t_df.to_csv(t_csv, index=False)
    print(f"\nwrote: {c_csv}  ({len(c_df)} rows)")
    print(f"wrote: {t_csv}  ({len(t_df)} rows)")

    # Artifact integrity: what is on disk must be exactly what was measured.
    for nm, path, df_mem, uids, grids in (
        ("concrete", c_csv, c_df, c_uids, (c_q, c_s)),
        ("tack", t_csv, t_df, t_uids, (t_q, t_s)),
    ):
        # float_precision='round_trip' is REQUIRED on the read side.  pandas'
        # default C parser ('high') is a fast approximate strtod and drifts by up
        # to 1 ULP -- measured here as 1.110e-16, which is the reader, not the file.
        back = pd.read_csv(path, float_precision="round_trip")
        same_shape = len(back) == len(df_mem) and list(back.columns) == list(df_mem.columns)
        worst = {"q_image": 0.0, "damage_score": 0.0}
        if same_shape:
            for metric, grid in zip(("q_image", "damage_score"), grids):
                flat = grid.reshape(-1)
                worst[metric] = float(np.abs(back[metric].to_numpy(float) - flat).max())
        checks.add(f"{nm}/csv_roundtrip_exact",
                   same_shape and worst["q_image"] == 0.0 and worst["damage_score"] == 0.0,
                   {"rows": len(back), "max_q_drift": worst["q_image"],
                    "max_score_drift": worst["damage_score"]},
                   "CSV must round-trip float64 exactly")

    print("\n=== agreement with the paper's discrete measured conditions ===")
    print("  CONCRETE vs _analysis_and_design/results/joint_table.csv")
    c_agree = agree("concrete", c_uids, c_q, c_s, levels, joint, 6, checks)
    ext = pd.read_csv(EXT_OBS)
    ext_tack = ext[ext["dataset"] == "tack"].copy()
    print("  TACK vs _external_validation/results/external_observations.csv")
    t_agree = agree("tack", t_uids, t_q, t_s, levels, ext_tack, 8, checks)

    print("\n=== monotonicity of median q vs L ===")
    c_mono = monotonicity(c_q, c_s, levels)
    t_mono = monotonicity(t_q, t_s, levels)
    for nm, mono in (("concrete", c_mono), ("tack", t_mono)):
        # Diagnostics (hard=False): these describe the surface, they do not judge
        # whether the recomputation is faithful.  See monotonicity() docstring.
        checks.add(f"{nm}/median_q_non_increasing_over_full_L_range",
                   mono["q_non_increasing_over_full_range"],
                   {"increase_steps": len(mono["q_increase_violations"]),
                    "q_at_L1": mono["q_first"], "q_at_Lmax": mono["q_last"]},
                   "diagnostic", hard=False)
        checks.add(f"{nm}/median_q_non_increasing_after_peak",
                   mono["q_non_increasing_after_peak"],
                   {"peak_at_L": mono["q_peak_at_L"],
                    "increase_steps_after_peak": len(mono["q_increase_violations_after_peak"])},
                   "diagnostic", hard=False)
        print(f"  {nm}: median q {mono['q_first']:.6f} (L=1) -> {mono['q_last']:.6f} "
              f"(L={levels[-1]}), total drop {mono['q_total_drop']:.6f}; "
              f"peak {mono['q_peak_value']:.6f} at L={mono['q_peak_at_L']}; "
              f"largest decrease {mono['q_largest_single_step_decrease']:.6f} "
              f"at L={mono['q_largest_single_step_decrease_at_L']}; "
              f"largest increase {mono['q_largest_single_step_increase']:.3e} "
              f"at L={mono['q_largest_single_step_increase_at_L']}")
        print(f"  {nm}: median damage_score {mono['s_first']:.6f} (L=1) -> "
              f"{mono['s_last']:.6f} (L={levels[-1]})")
        if mono["q_increase_violations"]:
            print(f"    non-monotone steps ({len(mono['q_increase_violations'])}): "
                  f"{mono['q_increase_violations'][:6]}"
                  f"{' ...' if len(mono['q_increase_violations']) > 6 else ''}")

    print("\n=== median q_image / median damage_score / q<q_min rate, per L ===")
    print(f"  {'L':>3s} | {'concrete q':>10s} {'score':>8s} {'q<qmin':>7s} "
          f"| {'tack q':>10s} {'score':>8s} {'q<qmin':>7s}")
    c_rate = [float(np.mean(c_q[i] < q_min)) for i in range(len(levels))]
    t_rate = [float(np.mean(t_q[i] < q_min)) for i in range(len(levels))]
    for i, L in enumerate(levels):
        print(f"  {L:3d} | {c_mono['median_q_image'][i]:10.6f} "
              f"{c_mono['median_damage_score'][i]:8.5f} {c_rate[i]*100:6.1f}% "
              f"| {t_mono['median_q_image'][i]:10.6f} "
              f"{t_mono['median_damage_score'][i]:8.5f} {t_rate[i]*100:6.1f}%")

    # First L at which median q crosses below the frozen q_min: the number the
    # simulator actually needs (a measured smear budget, not a design target).
    crossings = {}
    for nm, mono, rate in (("concrete", c_mono, c_rate), ("tack", t_mono, t_rate)):
        below = [L for L, q in zip(levels, mono["median_q_image"]) if q < q_min]
        half = [L for L, r in zip(levels, rate) if r >= 0.5]
        crossings[nm] = {
            "q_min": q_min,
            "first_L_with_median_q_below_q_min": int(below[0]) if below else None,
            "first_L_with_half_the_corridor_below_q_min": int(half[0]) if half else None,
            "quality_referral_rate_by_L": rate,
        }
        print(f"  {nm}: first L with median q < q_min({q_min}) = "
              f"{crossings[nm]['first_L_with_median_q_below_q_min']}; "
              f"first L with >=50% of the corridor below q_min = "
              f"{crossings[nm]['first_L_with_half_the_corridor_below_q_min']}")

    elapsed = time.time() - t_start
    manifest = {
        "artifact": "measured motion-blur response surface (q_image, damage_score) vs smear length",
        "purpose": "continuous physical replacement for E4's three discrete blur conditions",
        "generated_by": str(Path(__file__).resolve()),
        "runtime": {
            "python_executable": sys.executable,
            "python_version": platform.python_version(),
            "platform": platform.platform(),
            "tensorflow_version": tf.__version__,
            "keras_version": tf.keras.__version__,
            "opencv_version": cv2.__version__,
            "numpy_version": np.__version__,
            "pandas_version": pd.__version__,
        },
        "seeds": {"python_random": PY_SEED, "numpy": NP_SEED, "tensorflow": TF_SEED,
                  "tf_op_determinism_enabled": bool(args.deterministic_ops),
                  "note": "inference is seed-independent here (no sampling/augmentation/"
                          "dropout); op determinism left off to match the reference artifacts"},
        "input_digests": input_digests,
        "q_reference": {**ref, "q_min": q_min,
                        "source": "_analysis_and_design/results/quality_calibration.json"},
        "blur_levels": {"kind": "motion", "unit": "kernel length in pixels",
                        "levels": levels,
                        "kernel": "generate_joint_table.degrade_rgb(rgb, ('motion', L)); "
                                  "L x L kernel, centre row = 1/L; L=1 is the identity"},
        "pipeline": ["read_rgb (imdecode of np.fromfile)",
                     "degrade_rgb(rgb, ('motion', L))",
                     "cvtColor RGB2GRAY", "q_image(measure(gray), reference)",
                     "cv2.resize(deg, (160,160), INTER_LINEAR)", "astype(float32)/255.0",
                     f"model.predict(batch_size={args.batch}) per L level"],
        "corridors": {
            "concrete": {
                "n_images": len(c_uids),
                "positive": int(sum(c_labels)), "negative": int(len(c_labels) - sum(c_labels)),
                "uid_source": "_analysis_and_design/results/joint_table.csv column 'uid' "
                              "(condition=='clean' block, split order preserved)",
                "uid_resolution": "P_<basename> -> Positive/<basename>, N_<basename> -> Negative/<basename>",
                "dataset_root": str(CONCRETE_DATASET),
                "image_shapes": [str(s) for s in c_shapes],
                "label_column_cross_check": "joint_table label vs resolved folder, all 1000",
                "independent_split_corroboration": split_detail,
                "seconds": round(c_secs, 1),
                "rows": len(c_df),
            },
            "tack": {
                "n_images": len(t_uids),
                "crack": int(sum(t_labels)), "no_crack": int(len(t_labels) - sum(t_labels)),
                "image_source": "_external_validation/results/data_manifest.csv "
                                "(dataset=='tack' & kind=='image', sorted by repo_path)",
                "label_source": "same data_manifest.csv columns 'label'/'target' -- the source "
                                "run_external_experiment.py uses; external_observations.csv was "
                                "NOT needed for labels, only as the agreement reference",
                "label_encoding": TACK_LABEL_ENCODING,
                "image_shapes": [str(s) for s in t_shapes],
                "seconds": round(t_secs, 1),
                "rows": len(t_df),
            },
        },
        "row_counts": {
            "blur_response_concrete.csv": len(c_df),
            "blur_response_tack.csv": len(t_df),
            "expected_concrete": len(c_uids) * len(levels),
            "expected_tack": len(t_uids) * len(levels),
        },
        "output_format": {
            "columns": ["uid", "label", "blur_px", "q_image", "damage_score"],
            "row_order": "L outer (1..N), image inner; the image order inside every "
                         "L-block is the corridor order, i.e. joint_table.csv's 'clean' "
                         "block order for concrete and repo_path order for TACK",
            "float_encoding": "lossless: pandas default shortest-repr, which round-trips "
                              "float64 exactly.  No fixed float_format, so re-rounding to a "
                              "reference CSV's precision cannot introduce double-rounding ties "
                              "(an '%.8f' draft of this file flipped 6/1000 uids by exactly "
                              "1e-6 that way).",
            "how_to_read": "pd.read_csv(path, float_precision='round_trip').  pandas' default "
                           "'high' float parser is approximate and drifts up to 1 ULP "
                           "(measured 1.110e-16); the drift is in the reader, not the file.",
            "concrete_label": "int 0/1 exactly as joint_table.csv's 'label'",
            "tack_label": "int 0/1 = data_manifest.csv 'target'; string 'label' encoding "
                          "is recorded under corridors.tack.label_encoding",
        },
        "agreement": {
            "method": "raw = |mine - reference_on_disk|; quantized = |round(mine, d) - reference| "
                      "with d = the reference CSV's float_format decimals "
                      "(joint_table.csv 6, external_observations.csv 8)",
            "tolerances": {"q_raw": TOL_Q_RAW, "score_raw": TOL_SCORE_RAW,
                           "q_quantized": TOL_Q_QUANT, "score_quantized": TOL_SCORE_QUANT},
            "concrete_vs_joint_table": c_agree,
            "tack_vs_external_observations": t_agree,
        },
        "monotonicity": {"concrete": c_mono, "tack": t_mono},
        "q_min_crossing": crossings,
        "self_checks": checks.items,
        "self_checks_summary": {
            "hard_total": sum(1 for i in checks.items if i["hard"]),
            "hard_passed": sum(1 for i in checks.items if i["hard"] and i["pass"]),
            "hard_failed": checks.failures,
            "diagnostics_total": sum(1 for i in checks.items if not i["hard"]),
            "diagnostics_false": checks.diagnostics_false,
        },
        "timing_seconds": {"total": round(elapsed, 1),
                           "concrete_sweep": round(c_secs, 1), "tack_sweep": round(t_secs, 1)},
    }
    j_path = args.out / "blur_response.json"
    j_path.write_text(json.dumps(manifest, indent=2, ensure_ascii=False, allow_nan=False),
                      encoding="utf-8")
    print(f"wrote: {j_path}")

    s = manifest["self_checks_summary"]
    print(f"\n=== self-check summary: {s['hard_passed']}/{s['hard_total']} hard checks passed; "
          f"{s['diagnostics_total']} diagnostics recorded ({elapsed:.1f}s total) ===")
    if s["diagnostics_false"]:
        print("  diagnostics that came back false (measured properties, not failures): "
              + ", ".join(s["diagnostics_false"]))
    if not checks.all_passed:
        print("FAILED CHECKS: " + ", ".join(checks.failures), file=sys.stderr)
        print("Outputs were still written so the failure is inspectable.", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
