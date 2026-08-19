#!/usr/bin/env python
"""Resumable optional content-duplicate audit for all 1,952 sewer images.

Failures are recorded, never promoted to a nonzero process exit, and do not
invalidate the mandatory selected-sample experiment.
"""

from __future__ import annotations

import argparse
import csv
import hashlib
import json
import logging
import os
from concurrent.futures import ThreadPoolExecutor, as_completed
from itertools import combinations
from pathlib import Path

import cv2
import numpy as np
from huggingface_hub import hf_hub_download
from huggingface_hub.utils import disable_progress_bars


ROOT = Path(__file__).resolve().parents[1]
DATA = ROOT / "data"
RESULTS = ROOT / "results"
LOGS = ROOT / "logs"
REPO_ID = "SRuibo/Sewer-pipe-defects"
REVISION = "7fafcbe676aad60f38d8fe39cde93cf599f8362e"
PREFIX = "Sewer pipe defects/images/"
HASH_CSV = RESULTS / "sewer_repository_image_hashes.csv"
AUDIT_JSON = RESULTS / "sewer_content_duplicate_audit.json"


def group_id(stem: str) -> str:
    for suffix in ("_000", "__001"):
        if stem.endswith(suffix):
            return stem[: -len(suffix)]
    return stem


def sha256(payload: bytes) -> str:
    return hashlib.sha256(payload).hexdigest()


def phash64(payload: bytes) -> str:
    image = cv2.imdecode(np.frombuffer(payload, dtype=np.uint8), cv2.IMREAD_GRAYSCALE)
    if image is None:
        raise ValueError("decode failed")
    small = cv2.resize(image, (32, 32), interpolation=cv2.INTER_AREA).astype(np.float32)
    low = cv2.dct(small)[:8, :8].reshape(-1)
    threshold = float(np.median(low[1:]))
    value = 0
    for bit in low > threshold:
        value = (value << 1) | int(bool(bit))
    return f"{value:016x}"


def hamming(left: str, right: str) -> int:
    return (int(left, 16) ^ int(right, 16)).bit_count()


def load_paths() -> list[str]:
    metadata = DATA / "sewer_pipe" / "metadata" / "repo_api.json"
    payload = json.loads(metadata.read_text(encoding="utf-8"))
    return sorted(
        item["rfilename"] for item in payload.get("siblings", [])
        if item["rfilename"].startswith(PREFIX)
        and Path(item["rfilename"]).suffix.lower() in {".png", ".jpg", ".jpeg"}
    )


def load_existing() -> dict[str, dict[str, object]]:
    if not HASH_CSV.is_file():
        return {}
    with HASH_CSV.open(newline="", encoding="utf-8") as handle:
        return {row["repo_path"]: dict(row) for row in csv.DictReader(handle)}


def write_hashes(rows: dict[str, dict[str, object]]) -> None:
    fields = ["repo_path", "split", "group_id", "bytes", "sha256", "phash64"]
    with HASH_CSV.open("w", newline="", encoding="utf-8") as handle:
        writer = csv.DictWriter(handle, fieldnames=fields)
        writer.writeheader()
        for path in sorted(rows):
            writer.writerow(rows[path])


def fetch_hash(repo_path: str) -> dict[str, object]:
    local = Path(hf_hub_download(
        repo_id=REPO_ID,
        repo_type="dataset",
        revision=REVISION,
        filename=repo_path,
        cache_dir=DATA / "hf_cache",
    ))
    payload = local.read_bytes()
    return {
        "repo_path": repo_path,
        "split": Path(repo_path).parent.name,
        "group_id": group_id(Path(repo_path).stem),
        "bytes": len(payload),
        "sha256": sha256(payload),
        "phash64": phash64(payload),
    }


def pair_record(left: dict[str, object], right: dict[str, object]) -> dict[str, object]:
    return {
        "left": left["repo_path"], "left_split": left["split"],
        "left_group_id": left["group_id"], "right": right["repo_path"],
        "right_split": right["split"], "right_group_id": right["group_id"],
        "exact_sha256": left["sha256"] == right["sha256"],
        "phash_hamming": hamming(str(left["phash64"]), str(right["phash64"])),
    }


def build_audit(
    all_paths: list[str], hashes: dict[str, dict[str, object]], errors: dict[str, str],
) -> dict[str, object]:
    rows = [hashes[path] for path in sorted(hashes) if path in set(all_paths)]
    exact: list[dict[str, object]] = []
    near: list[dict[str, object]] = []
    for left, right in combinations(rows, 2):
        if left["split"] == right["split"]:
            continue
        is_exact = left["sha256"] == right["sha256"]
        distance = hamming(str(left["phash64"]), str(right["phash64"]))
        if is_exact or distance <= 4:
            record = pair_record(left, right)
            if is_exact:
                exact.append(record)
            if distance <= 4:
                near.append(record)

    selected_paths: set[str] = set()
    manifest = RESULTS / "data_manifest.csv"
    if manifest.is_file():
        with manifest.open(newline="", encoding="utf-8") as handle:
            for row in csv.DictReader(handle):
                if row["dataset"] == "sewer_pipe" and row["kind"] == "image":
                    selected_paths.add(row["repo_path"])
    selected = [row for row in rows if str(row["repo_path"]) in selected_paths]
    selected_exact: list[dict[str, object]] = []
    selected_near: list[dict[str, object]] = []
    for left, right in combinations(selected, 2):
        is_exact = left["sha256"] == right["sha256"]
        distance = hamming(str(left["phash64"]), str(right["phash64"]))
        if is_exact or distance <= 4:
            record = pair_record(left, right)
            if is_exact:
                selected_exact.append(record)
            if distance <= 4:
                selected_near.append(record)

    missing = sorted(set(all_paths) - set(hashes))
    return {
        "audit_complete": not missing,
        "algorithm": {
            "sha256": "SHA-256 over downloaded encoded file bytes",
            "phash64": "grayscale 32x32; 2-D DCT; top-left 8x8; median of 63 AC coefficients; 64 comparison bits",
            "near_duplicate_threshold": "Hamming distance <= 4",
        },
        "repository_images_total": len(all_paths),
        "repository_images_hashed": len(rows),
        "repository_images_missing": missing,
        "download_errors": errors,
        "resume_command": "python _external_validation/tools/audit_sewer_content.py --workers 4",
        "published_split_crossing": {
            "audit_complete": not missing,
            "counts_are_partial": bool(missing),
            "exact_sha256_pair_count": len(exact),
            "phash_distance_le_4_pair_count": len(near),
            "exact_sha256_pairs": exact,
            "phash_distance_le_4_pairs": near,
        },
        "selected_sample": {
            "audit_complete": len(selected) == len(selected_paths),
            "images_hashed": len(selected),
            "exact_sha256_pair_count": len(selected_exact),
            "phash_distance_le_4_pair_count": len(selected_near),
            "exact_sha256_pairs": selected_exact,
            "phash_distance_le_4_pairs": selected_near,
        },
    }


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--workers", type=int, default=4)
    parser.add_argument("--max-new", type=int, default=0,
                        help="0 means all missing files; positive values bound this invocation")
    args = parser.parse_args()
    disable_progress_bars()
    os.environ.setdefault("HF_HUB_DISABLE_PROGRESS_BARS", "1")
    LOGS.mkdir(parents=True, exist_ok=True)
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s %(levelname)s %(message)s",
        handlers=[logging.StreamHandler(), logging.FileHandler(
            LOGS / "sewer_content_audit.log", mode="a", encoding="utf-8")],
    )
    logging.getLogger("httpx").setLevel(logging.WARNING)
    paths = load_paths()
    hashes = load_existing()
    pending = [path for path in paths if path not in hashes]
    if args.max_new > 0:
        pending = pending[: args.max_new]
    logging.info("content audit: total=%d cached-hashes=%d scheduled=%d",
                 len(paths), len(hashes), len(pending))
    errors: dict[str, str] = {}
    completed = 0
    with ThreadPoolExecutor(max_workers=max(1, args.workers)) as pool:
        futures = {pool.submit(fetch_hash, path): path for path in pending}
        for future in as_completed(futures):
            path = futures[future]
            try:
                hashes[path] = future.result()
            except Exception as exc:  # network audit is explicitly non-blocking
                errors[path] = f"{type(exc).__name__}: {exc}"
            completed += 1
            if completed % 25 == 0 or completed == len(futures):
                write_hashes(hashes)
                logging.info("processed %d/%d; hashes=%d errors=%d",
                             completed, len(futures), len(hashes), len(errors))
    write_hashes(hashes)
    audit = build_audit(paths, hashes, errors)
    AUDIT_JSON.write_text(json.dumps(audit, indent=2, ensure_ascii=False), encoding="utf-8")
    download_summary = RESULTS / "download_summary.json"
    if download_summary.is_file():
        summary = json.loads(download_summary.read_text(encoding="utf-8"))
        block = summary["sewer_pipe"]["content_duplicate_audit"]
        block.update({
            "audit_complete": audit["audit_complete"],
            "repository_images_hashed": audit["repository_images_hashed"],
            "repository_images_missing": len(audit["repository_images_missing"]),
            "published_counts_are_partial": audit["published_split_crossing"]["counts_are_partial"],
            "published_cross_split_exact_pairs": audit["published_split_crossing"]["exact_sha256_pair_count"],
            "published_cross_split_phash_le_4_pairs": audit["published_split_crossing"]["phash_distance_le_4_pair_count"],
            "selected_exact_pairs": audit["selected_sample"]["exact_sha256_pair_count"],
            "selected_phash_le_4_pairs": audit["selected_sample"]["phash_distance_le_4_pair_count"],
        })
        download_summary.write_text(
            json.dumps(summary, indent=2, ensure_ascii=False), encoding="utf-8"
        )
    logging.info("audit_complete=%s hashed=%d missing=%d",
                 audit["audit_complete"], audit["repository_images_hashed"],
                 len(audit["repository_images_missing"]))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
