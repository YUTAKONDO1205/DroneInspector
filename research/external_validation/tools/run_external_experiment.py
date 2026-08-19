#!/usr/bin/env python
"""Run the frozen classifier and image-quality gate on real external images."""

from __future__ import annotations

import csv
import hashlib
import json
import logging
import os
import platform
import sys
import zipfile
from pathlib import Path

os.environ.setdefault("TF_CPP_MIN_LOG_LEVEL", "2")

import cv2
import numpy as np
import pandas as pd
import tensorflow as tf
from sklearn.metrics import (
    accuracy_score,
    balanced_accuracy_score,
    confusion_matrix,
    f1_score,
    precision_score,
    recall_score,
    roc_auc_score,
)


ROOT = Path(__file__).resolve().parents[1]
REPO = ROOT.parent
RESULTS = ROOT / "results"
LOGS = ROOT / "logs"
MANIFEST = RESULTS / "data_manifest.csv"
MODEL = Path(os.environ.get(
    "ISR_SIAS_MODEL_PATH",
    r"C:\Users\PC_User\crack_v11\models\crack_classifier_best.keras",
))
SOURCE_RESULTS = REPO / "_analysis_and_design" / "results"
SOURCE_TOOLS = REPO / "_analysis_and_design" / "tools"
DELTAS = (0.30, 0.50)
BATCH_SIZE = 64
EXPECTED_MODEL_SHA256 = "ac3081953737b07ed351c61b93a5268460ea3c7bb2f862ea5538bd8d10ea2e5c"

sys.path.insert(0, str(SOURCE_TOOLS))
from generate_joint_table import DEGRADATIONS, degrade_rgb, measure, q_image  # noqa: E402


def configure_logging() -> None:
    LOGS.mkdir(parents=True, exist_ok=True)
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s %(levelname)s %(message)s",
        handlers=[
            logging.StreamHandler(sys.stdout),
            logging.FileHandler(LOGS / "experiment.log", mode="w", encoding="utf-8"),
        ],
    )


def sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def validate_serialized_preprocessing(model_path: Path) -> dict[str, object]:
    """Prove input scaling from the serialized graph, without performance probing."""
    model_sha256 = sha256_file(model_path)
    if model_sha256 != EXPECTED_MODEL_SHA256:
        raise ValueError(
            f"checkpoint SHA-256 mismatch: {model_sha256}; expected {EXPECTED_MODEL_SHA256}"
        )
    with zipfile.ZipFile(model_path) as archive:
        config = json.loads(archive.read("config.json"))
        metadata = json.loads(archive.read("metadata.json"))
    layers = config["config"]["layers"]
    first = layers[:4]
    classes = [layer["class_name"] for layer in first]
    if classes != ["InputLayer", "Multiply", "TrueDivide", "Subtract"]:
        raise ValueError(f"unexpected serialized preprocessing layers: {classes}")
    input_shape = first[0]["config"].get("batch_shape")
    if input_shape != [None, 160, 160, 3]:
        raise ValueError(f"unexpected serialized model input: {input_shape}")

    def scalar(layer: dict[str, object]) -> float:
        nodes = layer["inbound_nodes"]  # type: ignore[index]
        return float(nodes[0]["args"][1])  # type: ignore[index]

    multiply = scalar(first[1])
    divide = scalar(first[2])
    subtract = scalar(first[3])
    if (multiply, divide, subtract) != (255.0, 127.5, 1.0):
        raise ValueError(f"unexpected serialized preprocessing constants: {(multiply, divide, subtract)}")
    return {
        "model_sha256": model_sha256,
        "keras_metadata": metadata,
        "input_shape": input_shape,
        "first_layer_classes": classes,
        "serialized_expression": "x * 255.0 / 127.5 - 1.0",
        "required_host_input": "RGB float32 in [0,1]",
        "preprocessing_selected_by_external_performance": False,
    }


def verify_manifest_files(manifest: pd.DataFrame) -> dict[str, object]:
    checked = 0
    bytes_total = 0
    for row in manifest.itertuples(index=False):
        local = ROOT / str(row.local_path)
        if not local.is_file():
            raise FileNotFoundError(local)
        actual = sha256_file(local)
        if actual != str(row.sha256):
            raise ValueError(f"manifest SHA mismatch: {local}")
        if local.stat().st_size != int(row.bytes):
            raise ValueError(f"manifest byte-count mismatch: {local}")
        checked += 1
        bytes_total += local.stat().st_size
    return {"files_checked": checked, "bytes_checked": bytes_total, "all_sha256_match": True}


def frozen_monitor_thresholds() -> dict[str, dict[str, float]]:
    audit_path = SOURCE_RESULTS / "scientific_audit.json"
    audit = json.loads(audit_path.read_text(encoding="utf-8"))
    source = pd.read_csv(SOURCE_RESULTS / "joint_table.csv")
    clean = source.loc[source["condition"] == "clean", "damage_score"].to_numpy(float)
    if len(clean) != 1000:
        raise ValueError(f"expected 1000 source clean observations, got {len(clean)}")
    out: dict[str, dict[str, float]] = {}
    for delta in DELTAS:
        point = audit["fixed_operating_points"][f"{delta:g}"]
        threshold = float(point["decision_margin_tau"])
        margins = np.abs(clean - delta)
        achieved_count = int(np.sum(margins < threshold))
        expected_count = int(point["clean_monitor_rejected"])
        if achieved_count != expected_count or expected_count != 62:
            raise ValueError(
                f"scientific-audit monitor mismatch at delta={delta}: "
                f"observed={achieved_count}, expected={expected_count}"
            )
        out[f"{delta:.2f}"] = {
            "delta": delta,
            "decision_margin_threshold": threshold,
            "comparison": "strict margin < threshold",
            "source_clean_referral_count": achieved_count,
            "source_clean_referral_rate": achieved_count / len(clean),
            "source_clean_n": int(len(clean)),
            "provenance": "_analysis_and_design/results/scientific_audit.json fixed_operating_points",
            "scientific_audit_input_sha256": audit["input_sha256"],
        }
    return out


def read_rgb(path: Path) -> np.ndarray:
    bgr = cv2.imdecode(np.fromfile(str(path), dtype=np.uint8), cv2.IMREAD_COLOR)
    if bgr is None:
        raise ValueError(f"image decode failed: {path}")
    return cv2.cvtColor(bgr, cv2.COLOR_BGR2RGB)


def base_image_rows(manifest: pd.DataFrame, dataset: str) -> pd.DataFrame:
    images = manifest[(manifest["dataset"] == dataset) & (manifest["kind"] == "image")].copy()
    images = images.sort_values("repo_path").reset_index(drop=True)
    if dataset == "tack" and len(images) != 156:
        raise ValueError(f"expected 156 TACK images, got {len(images)}")
    if dataset == "sewer_pipe" and not (1 <= len(images) <= 180):
        raise ValueError(f"unexpected selected sewer image count: {len(images)}")
    return images


def run_dataset(
    model: tf.keras.Model,
    images: pd.DataFrame,
    dataset: str,
    reference: dict[str, float],
    q_min: float,
    monitor: dict[str, dict[str, float]],
) -> list[dict[str, object]]:
    records: list[dict[str, object]] = []
    logging.info("%s: %d images x %d conditions", dataset, len(images), len(DEGRADATIONS))
    decoded = [read_rgb(ROOT / str(row.local_path)) for row in images.itertuples(index=False)]
    for condition, spec in DEGRADATIONS:
        model_inputs: list[np.ndarray] = []
        q_values: list[float] = []
        for rgb in decoded:
            degraded = degrade_rgb(rgb, spec)
            gray = cv2.cvtColor(degraded, cv2.COLOR_RGB2GRAY)
            q_values.append(q_image(measure(gray), reference))
            resized = cv2.resize(degraded, (160, 160), interpolation=cv2.INTER_LINEAR)
            # This is fixed by the serialized graph validation above.  There is
            # no external-domain preprocessing sweep or performance selection.
            model_inputs.append(resized.astype(np.float32) / 255.0)
        batch = np.stack(model_inputs)
        if float(batch.min()) < 0.0 or float(batch.max()) > 1.0:
            raise ValueError("host model inputs escaped [0,1]")
        scores = np.asarray(model.predict(batch, batch_size=BATCH_SIZE, verbose=0)).reshape(-1)
        if len(scores) != len(images):
            raise ValueError("model output length mismatch")
        for row, q_value, score in zip(images.itertuples(index=False), q_values, scores):
            record: dict[str, object] = {
                "dataset": dataset,
                "uid": str(row.group_id),
                "repo_path": str(row.repo_path),
                "split": str(row.split),
                "label": str(row.label) if pd.notna(row.label) else "",
                "target": int(row.target) if pd.notna(row.target) else "",
                "class_ids": str(row.class_ids) if pd.notna(row.class_ids) else "",
                "primary_class_id": int(row.primary_class_id) if pd.notna(row.primary_class_id) else "",
                "condition": condition,
                "q_image": float(q_value),
                "q_min": q_min,
                "quality_fail": int(q_value < q_min),
                "damage_score": float(score),
            }
            for delta in DELTAS:
                suffix = f"d{int(round(delta * 100)):02d}"
                margin = abs(float(score) - delta)
                threshold = monitor[f"{delta:.2f}"]["decision_margin_threshold"]
                record[f"pred_{suffix}"] = int(score >= delta)
                record[f"decision_margin_{suffix}"] = margin
                record[f"monitor_threshold_{suffix}"] = threshold
                record[f"monitor_flag_{suffix}"] = int(margin < threshold)
            records.append(record)
        logging.info(
            "%s %-18s q_fail=%5.1f%% score_median=%.4f",
            dataset, condition, 100 * float(np.mean(np.asarray(q_values) < q_min)),
            float(np.median(scores)),
        )
    return records


def safe_auc(y_true: np.ndarray, score: np.ndarray) -> float:
    return float(roc_auc_score(y_true, score)) if len(np.unique(y_true)) == 2 else float("nan")


def tack_metrics(table: pd.DataFrame) -> tuple[pd.DataFrame, dict[str, object]]:
    rows: list[dict[str, object]] = []
    for condition, subset in table.groupby("condition", sort=False):
        y = subset["target"].to_numpy(int)
        score = subset["damage_score"].to_numpy(float)
        for delta in DELTAS:
            suffix = f"d{int(round(delta * 100)):02d}"
            pred = subset[f"pred_{suffix}"].to_numpy(int)
            tn, fp, fn, tp = confusion_matrix(y, pred, labels=[0, 1]).ravel()
            miss = (y == 1) & (pred == 0)
            gate = subset["quality_fail"].to_numpy(bool)
            monitor = subset[f"monitor_flag_{suffix}"].to_numpy(bool)
            rows.append({
                "condition": condition,
                "delta": delta,
                "n": len(subset),
                "positive_n": int(np.sum(y == 1)),
                "negative_n": int(np.sum(y == 0)),
                "tp": int(tp), "fp": int(fp), "fn": int(fn), "tn": int(tn),
                "accuracy": float(accuracy_score(y, pred)),
                "balanced_accuracy": float(balanced_accuracy_score(y, pred)),
                "precision": float(precision_score(y, pred, zero_division=0)),
                "recall": float(recall_score(y, pred, zero_division=0)),
                "specificity": float(tn / (tn + fp)) if tn + fp else float("nan"),
                "f1": float(f1_score(y, pred, zero_division=0)),
                "roc_auc": safe_auc(y, score),
                "misses": int(np.sum(miss)),
                "misses_caught_by_quality": int(np.sum(miss & gate)),
                "misses_caught_by_monitor": int(np.sum(miss & monitor)),
                "misses_caught_by_union": int(np.sum(miss & (gate | monitor))),
                "quality_referral_rate": float(np.mean(gate)),
                "monitor_referral_rate": float(np.mean(monitor)),
                "union_referral_rate": float(np.mean(gate | monitor)),
            })
    metrics = pd.DataFrame(rows)

    degraded = table[table["condition"] != "clean"]
    aggregate: dict[str, object] = {}
    for delta in DELTAS:
        suffix = f"d{int(round(delta * 100)):02d}"
        y = degraded["target"].to_numpy(int)
        pred = degraded[f"pred_{suffix}"].to_numpy(int)
        miss = (y == 1) & (pred == 0)
        gate = degraded["quality_fail"].to_numpy(bool)
        mon = degraded[f"monitor_flag_{suffix}"].to_numpy(bool)
        nmiss = int(np.sum(miss))
        aggregate[f"delta_{delta:.2f}"] = {
            "observations": len(degraded),
            "positive_observations": int(np.sum(y == 1)),
            "misses": nmiss,
            "miss_rate_on_positive_observations": float(nmiss / np.sum(y == 1)),
            "quality_caught": int(np.sum(miss & gate)),
            "monitor_caught": int(np.sum(miss & mon)),
            "union_caught": int(np.sum(miss & (gate | mon))),
            "quality_capture_fraction": float(np.sum(miss & gate) / nmiss) if nmiss else None,
            "monitor_capture_fraction": float(np.sum(miss & mon) / nmiss) if nmiss else None,
            "union_capture_fraction": float(np.sum(miss & (gate | mon)) / nmiss) if nmiss else None,
        }
    return metrics, aggregate


def sewer_stress(table: pd.DataFrame) -> pd.DataFrame:
    rows: list[dict[str, object]] = []
    for condition, subset in table.groupby("condition", sort=False):
        base = {
            "condition": condition,
            "n": len(subset),
            "q_median": float(subset["q_image"].median()),
            "q_p10": float(subset["q_image"].quantile(0.10)),
            "quality_referral_rate": float(subset["quality_fail"].mean()),
            "damage_score_median": float(subset["damage_score"].median()),
            "damage_score_p10": float(subset["damage_score"].quantile(0.10)),
            "damage_score_p90": float(subset["damage_score"].quantile(0.90)),
        }
        for delta in DELTAS:
            suffix = f"d{int(round(delta * 100)):02d}"
            # This is deliberately called a score-positive fraction, not
            # accuracy, because compatible binary truth is unavailable.
            base[f"score_positive_fraction_{suffix}"] = float(subset[f"pred_{suffix}"].mean())
            base[f"monitor_referral_rate_{suffix}"] = float(subset[f"monitor_flag_{suffix}"].mean())
        rows.append(base)
    return pd.DataFrame(rows)


def main() -> int:
    configure_logging()
    RESULTS.mkdir(parents=True, exist_ok=True)
    logging.info("external experiment starting with %s", sys.executable)
    if not MODEL.is_file():
        raise FileNotFoundError(MODEL)
    preprocessing = validate_serialized_preprocessing(MODEL)
    logging.info("serialized preprocessing verified: %s", preprocessing["serialized_expression"])
    manifest = pd.read_csv(MANIFEST, keep_default_na=True)
    manifest_check = verify_manifest_files(manifest)
    logging.info("manifest verified: %d files, %.1f MiB", manifest_check["files_checked"],
                 manifest_check["bytes_checked"] / 2**20)

    calibration = json.loads((SOURCE_RESULTS / "quality_calibration.json").read_text(encoding="utf-8"))
    reference = calibration["normalization_reference"]
    q_min = float(calibration["q_min"])
    monitor = frozen_monitor_thresholds()
    model = tf.keras.models.load_model(MODEL)
    if list(model.input_shape) != [None, 160, 160, 3] or int(model.output_shape[-1]) != 1:
        raise ValueError(f"loaded model I/O mismatch: {model.input_shape} -> {model.output_shape}")

    all_records: list[dict[str, object]] = []
    for dataset in ("tack", "sewer_pipe"):
        all_records.extend(run_dataset(
            model, base_image_rows(manifest, dataset), dataset, reference, q_min, monitor
        ))
    table = pd.DataFrame(all_records)
    table.to_csv(RESULTS / "external_observations.csv", index=False, float_format="%.8f")

    tack = table[table["dataset"] == "tack"].copy()
    sewer = table[table["dataset"] == "sewer_pipe"].copy()
    metrics, degraded_aggregate = tack_metrics(tack)
    metrics.to_csv(RESULTS / "tack_zero_shot_metrics.csv", index=False, float_format="%.8f")
    sewer_summary = sewer_stress(sewer)
    sewer_summary.to_csv(RESULTS / "sewer_ood_quality_summary.csv", index=False, float_format="%.8f")

    clean_rows = metrics[metrics["condition"] == "clean"]
    summary = {
        "status": "complete",
        "interpretation": {
            "tack": "zero-shot binary crack/no-crack domain-transfer probe; no retraining or external calibration",
            "sewer_pipe": "OOD score and image-quality stress only; no compatible binary accuracy claim",
        },
        "runtime": {
            "python_executable": sys.executable,
            "python_version": platform.python_version(),
            "platform": platform.platform(),
            "tensorflow_version": tf.__version__,
            "keras_version": tf.keras.__version__,
            "opencv_version": cv2.__version__,
            "numpy_version": np.__version__,
        },
        "model": preprocessing,
        "manifest_verification": manifest_check,
        "quality_gate": {
            "q_min": q_min,
            "normalization_reference": reference,
            "frozen_source": "_analysis_and_design/results/quality_calibration.json",
            "retuned_on_external_data": False,
        },
        "monitor": {
            "definition": "abs(damage_score - delta) < frozen_threshold (strict)",
            "threshold_provenance": "_analysis_and_design/results/scientific_audit.json",
            "matched_source_clean_budget": "62/1000 = 6.2%",
            "thresholds": monitor,
            "retuned_on_external_data": False,
        },
        "conditions": [name for name, _ in DEGRADATIONS],
        "counts": {
            "tack_images": int(tack["uid"].nunique()),
            "sewer_images": int(sewer["repo_path"].nunique()),
            "conditions": len(DEGRADATIONS),
            "observation_rows": len(table),
        },
        "tack_clean_zero_shot": {
            f"delta_{float(row.delta):.2f}": {
                "accuracy": float(row.accuracy),
                "balanced_accuracy": float(row.balanced_accuracy),
                "recall": float(row.recall),
                "specificity": float(row.specificity),
                "roc_auc": float(row.roc_auc),
                "tp": int(row.tp), "fp": int(row.fp), "fn": int(row.fn), "tn": int(row.tn),
            }
            for row in clean_rows.itertuples(index=False)
        },
        "tack_all_degraded_observations": degraded_aggregate,
        "sewer_accuracy_claimed": False,
        "sewer_class_code_semantics_inferred": False,
        "limitations": [
            "The external probe is not an estimate of deployment prevalence or calibrated field risk.",
            "TACK licensing is not declared in the pinned dataset card; no raw pixels are redistributed.",
            "The Sewer derivative card and upstream Sewer-ML license declarations conflict; raw files are not redistributed.",
            "Synthetic degradations are controlled stressors and do not span all real tunnel or pipe failure modes.",
        ],
    }
    (RESULTS / "external_summary.json").write_text(
        json.dumps(summary, indent=2, ensure_ascii=False, allow_nan=False), encoding="utf-8"
    )
    logging.info("wrote %d observation rows", len(table))
    for key, value in summary["tack_clean_zero_shot"].items():
        logging.info("TACK clean %s: acc=%.3f recall=%.3f specificity=%.3f AUC=%.3f",
                     key, value["accuracy"], value["recall"], value["specificity"], value["roc_auc"])
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
