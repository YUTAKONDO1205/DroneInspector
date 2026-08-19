#!/usr/bin/env python
"""Frozen-pipeline probe on independently licensed conduit-interior photographs.

Why this exists
---------------
The TACK, sewer and water-figure sets in this package each come from a single
upstream pipeline.  This probe adds images whose only common property is that
each one carries its OWN machine-readable licence record: they were located on
Wikimedia Commons, screened by eye for confined-conduit geometry, and pinned by
SHA-256.  Heterogeneity of provenance is the point; the sample is small and is
reported as counts.

What is deliberately NOT done
-----------------------------
* No threshold is retuned.  q_min, the reference constants and both decision
  margins are the frozen source-study values.
* No accuracy, recall or AUC is computed.  These images carry no crack labels,
  and most predate the concrete-crack domain the classifier was fitted on by
  roughly a century.  Outputs are OOD and image-quality responses only.
* No image is added to or removed from the corpus after the first run.  The
  selection lives in results/commons_selection.json and was frozen first.

Scale caveat, handled explicitly
--------------------------------
Laplacian variance is resolution dependent, and these scans are 3-5 kpx wide
whereas the calibration basis is 227x227.  The probe therefore reports q twice:
`q_image` at the native crop resolution (the convention the TACK/sewer runner
already uses) and `q_image_227` after an area resize to the calibration
geometry.  Both are written; neither is selected after the fact.
"""

from __future__ import annotations

import json
import os
import platform
import sys
from pathlib import Path

os.environ.setdefault("TF_CPP_MIN_LOG_LEVEL", "2")

import cv2
import numpy as np
import pandas as pd
import tensorflow as tf

ROOT = Path(__file__).resolve().parents[1]
REPO = ROOT.parent
DATA = ROOT / "data" / "commons"
CROPS = ROOT / "data" / "commons_crops"
RESULTS = ROOT / "results"
SELECTION = RESULTS / "commons_selection.json"
MANIFEST = RESULTS / "commons_manifest.csv"

# Uniform central ROI. Chosen before any measurement, applied identically to
# every image, and biased above centre because the archival plates carry a
# burnt-in caption strip along the bottom edge. Verified visually on all 17.
CROP_W, CROP_H, CROP_CY = 0.70, 0.60, 0.44
CROP_POLICY = (
    f"Uniform central ROI: width {CROP_W:.2f}*W, height {CROP_H:.2f}*H, centred "
    f"horizontally and at {CROP_CY:.2f}*H vertically. Excludes plate borders and "
    f"the burnt-in caption strip of the archival scans. Applied identically to "
    f"every image; no per-image tuning."
)

sys.path.insert(0, str(ROOT / "tools"))
from run_external_experiment import (  # noqa: E402
    DELTAS,
    MODEL,
    SOURCE_RESULTS,
    frozen_monitor_thresholds,
    sha256_file,
    validate_serialized_preprocessing,
)

sys.path.insert(0, str(REPO / "_analysis_and_design" / "tools"))
from generate_joint_table import DEGRADATIONS, degrade_rgb, measure, q_image  # noqa: E402


def read_rgb(path: Path) -> np.ndarray:
    bgr = cv2.imdecode(np.fromfile(str(path), dtype=np.uint8), cv2.IMREAD_COLOR)
    if bgr is None:
        raise ValueError(f"image decode failed: {path}")
    return cv2.cvtColor(bgr, cv2.COLOR_BGR2RGB)


def central_crop(rgb: np.ndarray) -> np.ndarray:
    h, w = rgb.shape[:2]
    cw, chh = int(w * CROP_W), int(h * CROP_H)
    cx, cy = w // 2, int(h * CROP_CY)
    x0, y0 = max(0, cx - cw // 2), max(0, cy - chh // 2)
    x1, y1 = min(w, x0 + cw), min(h, y0 + chh)
    return rgb[y0:y1, x0:x1]


def main() -> int:
    selection = json.loads(SELECTION.read_text(encoding="utf-8"))
    included = selection["included"]
    manifest = pd.read_csv(MANIFEST).set_index("local_file")

    if not MODEL.is_file():
        raise FileNotFoundError(MODEL)
    preprocessing = validate_serialized_preprocessing(MODEL)
    calibration = json.loads(
        (SOURCE_RESULTS / "quality_calibration.json").read_text(encoding="utf-8"))
    reference = calibration["normalization_reference"]
    q_min = float(calibration["q_min"])
    monitors = frozen_monitor_thresholds()
    model = tf.keras.models.load_model(MODEL)

    # The crops are persisted so that the MATLAB IQA pass reads byte-identical
    # pixels rather than re-deriving the ROI from its own arithmetic. Anything
    # else would make a cross-language comparison meaningless.
    CROPS.mkdir(parents=True, exist_ok=True)
    crops, meta = [], []
    for idx, entry in enumerate(included):
        name = entry["file"]
        if name not in manifest.index:
            raise KeyError(f"selected file missing from manifest: {name}")
        row = manifest.loc[name]
        path = DATA / name
        if sha256_file(path) != row["sha256"]:
            raise ValueError(f"SHA-256 drift since download: {name}")
        crop = central_crop(read_rgb(path))
        crop_name = f"crop_{idx:02d}_{entry['stratum']}.png"
        crop_path = CROPS / crop_name
        if not cv2.imwrite(str(crop_path), cv2.cvtColor(crop, cv2.COLOR_RGB2BGR)):
            raise IOError(f"crop write failed: {crop_path}")
        crops.append(crop)
        meta.append({
            "local_file": name,
            "crop_file": crop_name,
            "crop_sha256": sha256_file(crop_path),
            "stratum": entry["stratum"],
            "commons_title": row["commons_title"],
            "license_short": row["license_short"],
            "source_sha256": row["sha256"],
            "native_width": int(crop.shape[1]),
            "native_height": int(crop.shape[0]),
        })

    records: list[dict[str, object]] = []
    for condition, spec in DEGRADATIONS:
        degraded = [degrade_rgb(c, spec) for c in crops]
        batch = np.stack([
            cv2.resize(d, (160, 160), interpolation=cv2.INTER_LINEAR).astype(np.float32) / 255.0
            for d in degraded
        ])
        if float(batch.min()) < 0.0 or float(batch.max()) > 1.0:
            raise ValueError("host model inputs escaped [0,1]")
        scores = np.asarray(
            model.predict(batch, batch_size=len(batch), verbose=0)).reshape(-1)
        if len(scores) != len(crops):
            raise ValueError("model output length mismatch")

        for info, rgb, score in zip(meta, degraded, scores):
            gray = cv2.cvtColor(rgb, cv2.COLOR_RGB2GRAY)
            q_native = float(q_image(measure(gray), reference))
            gray227 = cv2.resize(gray, (227, 227), interpolation=cv2.INTER_AREA)
            q_227 = float(q_image(measure(gray227), reference))
            rec: dict[str, object] = {
                "dataset": "commons_conduit",
                **info,
                "condition": condition,
                "q_image": q_native,
                "q_image_227": q_227,
                "q_min": q_min,
                "quality_fail": int(q_native < q_min),
                "quality_fail_227": int(q_227 < q_min),
                "damage_score": float(score),
            }
            for delta in DELTAS:
                sfx = f"d{int(round(delta * 100)):02d}"
                thr = float(monitors[f"{delta:.2f}"]["decision_margin_threshold"])
                margin = abs(float(score) - delta)
                rec[f"pred_{sfx}"] = int(score >= delta)
                rec[f"decision_margin_{sfx}"] = margin
                rec[f"monitor_threshold_{sfx}"] = thr
                rec[f"monitor_flag_{sfx}"] = int(margin < thr)
                rec[f"union_flag_{sfx}"] = int((q_native < q_min) or (margin < thr))
            records.append(rec)

    table = pd.DataFrame(records)
    clean = table[table.condition == "clean"]

    def strat(df: pd.DataFrame) -> dict[str, object]:
        return {
            "n": int(len(df)),
            "q_median": float(df.q_image.median()),
            "q_227_median": float(df.q_image_227.median()),
            "q_reject_count": int(df.quality_fail.sum()),
            "q_reject_count_227": int(df.quality_fail_227.sum()),
            "damage_score_median": float(df.damage_score.median()),
            "monitor_flag_count_d30": int(df.monitor_flag_d30.sum()),
            "monitor_flag_count_d50": int(df.monitor_flag_d50.sum()),
            "union_flag_count_d30": int(df.union_flag_d30.sum()),
            "union_flag_count_d50": int(df.union_flag_d50.sum()),
        }

    summary: dict[str, object] = {
        "status": "complete",
        "scope": "frozen-pipeline probe on individually licensed conduit-interior photographs",
        "accuracy_claimed": False,
        "dataset_level_validation_claimed": False,
        "thresholds_retuned": False,
        "counts": {
            "base_images": len(meta),
            "conditions": len(DEGRADATIONS),
            "observation_rows": len(table),
            "independent_units": len(meta),
        },
        "provenance": {
            "host": "Wikimedia Commons",
            "api": "https://commons.wikimedia.org/w/api.php",
            "discovery": "keyword search of the Commons file namespace; the hosting record, not a search engine, carries the licence",
            "screening": selection["screening"],
            "licences_present": sorted({m["license_short"] for m in meta}),
            "reproduction_class": "all included files are public domain or CC BY; no CC BY-SA, NC or ND file is included",
            "crop_policy": CROP_POLICY,
        },
        "strata": {
            name: strat(clean[clean.stratum == name])
            for name in sorted({m["stratum"] for m in meta})
        },
        "clean": strat(clean),
        "all_conditions": strat(table),
        "by_condition": [
            {"condition": c, **strat(sub)}
            for c, sub in table.groupby("condition", sort=False)
        ],
        "quality_gate": {"q_min": q_min, "normalization_reference": reference},
        "monitor": {"thresholds": monitors,
                    "definition": "abs(damage_score-delta) < frozen source threshold"},
        "model": preprocessing,
        "runtime": {
            "python": platform.python_version(),
            "tensorflow": tf.__version__,
            "opencv": cv2.__version__,
        },
        "limitations": [
            "Fifteen of the seventeen images are archival monochrome film scans dated 1897-1936; their grain, tonal response and lens vignetting differ from any modern digital inspection camera.",
            "The set has no crack labels, so no accuracy, recall or AUC is computed or implied.",
            "The unit of independence is the base image (n=17); the nine conditions multiply observations, not independent units.",
            "Laplacian variance is resolution dependent; q is therefore reported at native crop resolution and after resize to the 227x227 calibration geometry, and the two disagree.",
            "Images were located by keyword search of one host; the sample is opportunistic and not representative of any conduit population.",
        ],
    }

    RESULTS.mkdir(parents=True, exist_ok=True)
    table.to_csv(RESULTS / "commons_conduit_observations.csv",
                 index=False, float_format="%.8f")
    (RESULTS / "commons_conduit_summary.json").write_text(
        json.dumps(summary, indent=2, ensure_ascii=False, allow_nan=False),
        encoding="utf-8")
    print(json.dumps({
        "rows": len(table),
        "base_images": len(meta),
        "clean": summary["clean"],
        "strata": summary["strata"],
    }, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
