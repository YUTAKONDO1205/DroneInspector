#!/usr/bin/env python
"""Run a deliberately tiny OOD probe on published water-supply pipe panels.

The full 1,936-image corpus described by Wang et al. is available only on
request.  This script therefore downloads the article's open-access Figure 2,
verifies its bytes, crops the three author-labelled panels, and applies the
same frozen classifier, q gate, decision-margin monitors, and nine controlled
conditions used elsewhere in this package.  The result is an illustrative
literature-figure sanity probe, never an accuracy estimate or dataset-level
validation.
"""

from __future__ import annotations

import hashlib
import json
import os
import platform
import sys
import urllib.request
from pathlib import Path

os.environ.setdefault("TF_CPP_MIN_LOG_LEVEL", "2")

import cv2
import numpy as np
import pandas as pd
import tensorflow as tf
from PIL import Image


ROOT = Path(__file__).resolve().parents[1]
REPO = ROOT.parent
DATA = ROOT / "data" / "water_supply_mdpi"
RESULTS = ROOT / "results"
SOURCE = DATA / "water-17-02781-g002.png"
SOURCE_URL = (
    "https://mdpi-res.com/d_attachment/water/water-17-02781/"
    "article_deploy/html/images/water-17-02781-g002.png"
)
ARTICLE_URL = "https://www.mdpi.com/2073-4441/17/18/2781"
DOI = "10.3390/w17182781"
LICENSE_URL = "https://creativecommons.org/licenses/by/4.0/"
EXPECTED_SOURCE_SHA256 = "a43c4966a829dcce355b057c9a258c881609a097164e6235a02cd05e2b64bbed"

# A uniform central vertical ROI excludes the top/bottom pixelated privacy and
# publication-metadata bands before every classifier/IQA operation.  Horizontal
# panel boundaries are unchanged.  Coordinates are valid only for the pinned
# 4349 x 951 source bytes above and are recorded in the derived-data manifest.
PANELS = (
    ("corrosion", (27, 220, 1418, 680)),
    ("tuberculation", (1452, 220, 2882, 680)),
    ("foreign_matter", (2917, 220, 4331, 680)),
)
CROP_POLICY = (
    "Uniform central ROI y=220:680; pixelated privacy and publication-metadata "
    "bands excluded before all inference and IQA; horizontal panel bounds retained."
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


def download_source() -> None:
    DATA.mkdir(parents=True, exist_ok=True)
    if SOURCE.is_file() and sha256_file(SOURCE) == EXPECTED_SOURCE_SHA256:
        return
    request = urllib.request.Request(
        SOURCE_URL,
        headers={"User-Agent": "Mozilla/5.0 ISR-SIAS-research-replay/1.0"},
    )
    with urllib.request.urlopen(request, timeout=60) as response:
        payload = response.read()
    actual = hashlib.sha256(payload).hexdigest()
    if actual != EXPECTED_SOURCE_SHA256:
        raise ValueError(f"water-supply source SHA-256 mismatch: {actual}")
    SOURCE.write_bytes(payload)


def crop_panels() -> list[dict[str, object]]:
    with Image.open(SOURCE) as source:
        if source.size != (4349, 951):
            raise ValueError(f"unexpected source dimensions: {source.size}")
        rows: list[dict[str, object]] = []
        for label, box in PANELS:
            path = DATA / f"panel_{label}.png"
            source.crop(box).save(path, format="PNG", optimize=False)
            rows.append({
                "panel": label,
                "crop_box_left_top_right_bottom": list(box),
                "crop_policy": CROP_POLICY,
                "local_path": path.relative_to(ROOT).as_posix(),
                "width": Image.open(path).width,
                "height": Image.open(path).height,
                "bytes": path.stat().st_size,
                "sha256": sha256_file(path),
            })
    return rows


def read_rgb(path: Path) -> np.ndarray:
    bgr = cv2.imdecode(np.fromfile(str(path), dtype=np.uint8), cv2.IMREAD_COLOR)
    if bgr is None:
        raise ValueError(f"image decode failed: {path}")
    return cv2.cvtColor(bgr, cv2.COLOR_BGR2RGB)


def run_probe(panel_rows: list[dict[str, object]]) -> tuple[pd.DataFrame, dict[str, object]]:
    if not MODEL.is_file():
        raise FileNotFoundError(MODEL)
    preprocessing = validate_serialized_preprocessing(MODEL)
    calibration = json.loads(
        (SOURCE_RESULTS / "quality_calibration.json").read_text(encoding="utf-8")
    )
    reference = calibration["normalization_reference"]
    q_min = float(calibration["q_min"])
    monitors = frozen_monitor_thresholds()
    model = tf.keras.models.load_model(MODEL)

    decoded = {
        str(row["panel"]): read_rgb(ROOT / str(row["local_path"]))
        for row in panel_rows
    }
    records: list[dict[str, object]] = []
    for condition, spec in DEGRADATIONS:
        labels = list(decoded)
        degraded = [degrade_rgb(decoded[label], spec) for label in labels]
        batch = np.stack([
            cv2.resize(rgb, (160, 160), interpolation=cv2.INTER_LINEAR).astype(np.float32) / 255.0
            for rgb in degraded
        ])
        scores = np.asarray(model.predict(batch, batch_size=len(batch), verbose=0)).reshape(-1)
        for label, rgb, score in zip(labels, degraded, scores):
            gray = cv2.cvtColor(rgb, cv2.COLOR_RGB2GRAY)
            q_value = float(q_image(measure(gray), reference))
            record: dict[str, object] = {
                "dataset": "water_supply_published_figure",
                "panel": label,
                "source_label_from_article": label,
                "condition": condition,
                "q_image": q_value,
                "q_min": q_min,
                "quality_fail": int(q_value < q_min),
                "damage_score": float(score),
            }
            for delta in DELTAS:
                suffix = f"d{int(round(delta * 100)):02d}"
                threshold = float(monitors[f"{delta:.2f}"]["decision_margin_threshold"])
                margin = abs(float(score) - delta)
                record[f"pred_{suffix}"] = int(score >= delta)
                record[f"decision_margin_{suffix}"] = margin
                record[f"monitor_threshold_{suffix}"] = threshold
                record[f"monitor_flag_{suffix}"] = int(margin < threshold)
                record[f"union_flag_{suffix}"] = int((q_value < q_min) or (margin < threshold))
            records.append(record)

    table = pd.DataFrame(records)
    clean = table[table["condition"] == "clean"]
    by_condition = []
    for condition, subset in table.groupby("condition", sort=False):
        row: dict[str, object] = {
            "condition": condition,
            "n": len(subset),
            "q_median": float(subset["q_image"].median()),
            "q_reject_fraction": float(subset["quality_fail"].mean()),
            "damage_score_median": float(subset["damage_score"].median()),
        }
        for delta in DELTAS:
            suffix = f"d{int(round(delta * 100)):02d}"
            row[f"monitor_referral_fraction_{suffix}"] = float(
                subset[f"monitor_flag_{suffix}"].mean()
            )
            row[f"union_referral_fraction_{suffix}"] = float(
                subset[f"union_flag_{suffix}"].mean()
            )
        by_condition.append(row)

    summary: dict[str, object] = {
        "status": "complete",
        "scope": "three-panel published-figure OOD/quality sanity probe",
        "accuracy_claimed": False,
        "dataset_level_validation_claimed": False,
        "source": {
            "article": "A Method for Improving the Efficiency and Effectiveness of Automatic Image Analysis of Water Pipes",
            "article_url": ARTICLE_URL,
            "doi": DOI,
            "figure": 2,
            "figure_url": SOURCE_URL,
            "source_sha256": EXPECTED_SOURCE_SHA256,
            "source_bytes": SOURCE.stat().st_size,
            "license": "CC BY 4.0",
            "license_url": LICENSE_URL,
            "full_corpus_availability": "1,936-image corpus is available on request from the article authors, not downloaded here",
            "figure_preprocessing": CROP_POLICY,
        },
        "panel_manifest": panel_rows,
        "counts": {
            "published_panels": len(panel_rows),
            "conditions": len(DEGRADATIONS),
            "observation_rows": len(table),
        },
        "quality_gate": {
            "q_min": q_min,
            "normalization_reference": reference,
            "retuned_on_panels": False,
        },
        "monitor": {
            "definition": "abs(damage_score-delta) < frozen source threshold",
            "retuned_on_panels": False,
            "thresholds": monitors,
        },
        "clean": {
            "q_values": [float(v) for v in clean["q_image"]],
            "damage_scores": [float(v) for v in clean["damage_score"]],
            "q_median": float(clean["q_image"].median()),
            "damage_score_median": float(clean["damage_score"].median()),
            "q_reject_fraction": float(clean["quality_fail"].mean()),
        },
        "by_condition": by_condition,
        "model": preprocessing,
        "runtime": {
            "python": platform.python_version(),
            "tensorflow": tf.__version__,
            "opencv": cv2.__version__,
        },
        "limitations": [
            "Only three panels from one composite published figure are available; the sample is not representative.",
            "The panel labels are transcribed from the source caption and were not independently re-annotated.",
            "The classifier target is concrete cracking, not corrosion, tuberculation, or foreign matter.",
            "All scores are OOD responses and no correctness, prevalence, or transfer performance is inferred.",
            "The central ROI intentionally excludes pixelated privacy and publication-metadata bands from the published composite figure.",
        ],
    }
    return table, summary


def main() -> int:
    RESULTS.mkdir(parents=True, exist_ok=True)
    download_source()
    if sha256_file(SOURCE) != EXPECTED_SOURCE_SHA256:
        raise ValueError("source hash changed after download")
    panels = crop_panels()
    table, summary = run_probe(panels)
    table.to_csv(
        RESULTS / "water_supply_figure_observations.csv", index=False, float_format="%.8f"
    )
    (RESULTS / "water_supply_figure_summary.json").write_text(
        json.dumps(summary, indent=2, ensure_ascii=False, allow_nan=False), encoding="utf-8"
    )
    manifest = pd.DataFrame([
        {
            "kind": "source_figure",
            "panel": "composite",
            "local_path": SOURCE.relative_to(ROOT).as_posix(),
            "bytes": SOURCE.stat().st_size,
            "sha256": sha256_file(SOURCE),
            "source_url": SOURCE_URL,
            "doi": DOI,
            "license": "CC BY 4.0",
            "crop_left": "",
            "crop_top": "",
            "crop_right": "",
            "crop_bottom": "",
            "transformation_note": "Pinned source figure; no crop applied to this row.",
        },
        *[
            {
                "kind": "derived_crop",
                "panel": row["panel"],
                "local_path": row["local_path"],
                "bytes": row["bytes"],
                "sha256": row["sha256"],
                "source_url": SOURCE_URL,
                "doi": DOI,
                "license": "CC BY 4.0",
                "crop_left": row["crop_box_left_top_right_bottom"][0],
                "crop_top": row["crop_box_left_top_right_bottom"][1],
                "crop_right": row["crop_box_left_top_right_bottom"][2],
                "crop_bottom": row["crop_box_left_top_right_bottom"][3],
                "transformation_note": CROP_POLICY,
            }
            for row in panels
        ],
    ])
    manifest.to_csv(RESULTS / "water_supply_figure_manifest.csv", index=False)
    print(json.dumps({
        "status": "complete",
        "rows": len(table),
        "clean": summary["clean"],
        "source_sha256": EXPECTED_SOURCE_SHA256,
    }, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
