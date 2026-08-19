#!/usr/bin/env python
"""Download commit-pinned TACK test images and a group-safe sewer sample."""

from __future__ import annotations

import argparse
import csv
import hashlib
import io
import json
import logging
import re
import sys
import time
import urllib.parse
import urllib.request
from concurrent.futures import ThreadPoolExecutor, as_completed
from itertools import combinations
from pathlib import Path
from typing import Iterable

import cv2
import numpy as np


ROOT = Path(__file__).resolve().parents[1]
DATA = ROOT / "data"
RESULTS = ROOT / "results"
LOGS = ROOT / "logs"

TACK_REPO = "TACK-project/TACK_Tunnel_Data"
TACK_REV = "352da6d82b7d2fb2097ffb93baab2ddbdce820b8"
TACK_TEST_CSVS = (
    "2_model_input/TA_test.csv",
    "2_model_input/TB_test.csv",
    "2_model_input/TC_test.csv",
)
SEWER_REPO = "SRuibo/Sewer-pipe-defects"
SEWER_REV = "7fafcbe676aad60f38d8fe39cde93cf599f8362e"
SEWER_PREFIX = "Sewer pipe defects"
SEED = 20260808
USER_AGENT = "IEEE-ISR-SIAS-2026-reproducibility/1.0"
# The repository uses exactly two documented augmentation endings.  The double
# underscore form must be removed as a unit; stripping only the last `_001`
# would leave a trailing underscore and fail to join it to its source image.
AUGMENTATION_SUFFIX = re.compile(r"(?:_000|__001)$")


def configure_logging() -> None:
    LOGS.mkdir(parents=True, exist_ok=True)
    handlers = [
        logging.StreamHandler(sys.stdout),
        logging.FileHandler(LOGS / "download.log", mode="w", encoding="utf-8"),
    ]
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s %(levelname)s %(message)s",
        handlers=handlers,
    )


def sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            h.update(chunk)
    return h.hexdigest()


def hf_url(repo: str, revision: str, repo_path: str) -> str:
    encoded = urllib.parse.quote(repo_path, safe="/")
    return f"https://huggingface.co/datasets/{repo}/resolve/{revision}/{encoded}?download=true"


def api_url(repo: str, revision: str) -> str:
    return f"https://huggingface.co/api/datasets/{repo}/revision/{revision}"


def fetch(url: str, retries: int = 5) -> bytes:
    last: Exception | None = None
    for attempt in range(retries):
        try:
            req = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
            with urllib.request.urlopen(req, timeout=120) as response:
                return response.read()
        except Exception as exc:  # pragma: no cover - network path
            last = exc
            delay = 2 ** attempt
            logging.warning("retry %d/%d for %s: %s", attempt + 1, retries, url, exc)
            time.sleep(delay)
    raise RuntimeError(f"download failed after {retries} attempts: {url}") from last


def materialize(url: str, path: Path) -> tuple[int, str]:
    if path.is_file() and path.stat().st_size > 0:
        return path.stat().st_size, sha256_file(path)
    payload = fetch(url)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(payload)
    return len(payload), sha256_bytes(payload)


def fetch_many(items: Iterable[tuple[str, str]], workers: int) -> dict[str, bytes]:
    pairs = list(items)
    out: dict[str, bytes] = {}
    with ThreadPoolExecutor(max_workers=workers) as pool:
        futures = {pool.submit(fetch, url): key for key, url in pairs}
        for index, future in enumerate(as_completed(futures), 1):
            key = futures[future]
            out[key] = future.result()
            if index % 100 == 0 or index == len(pairs):
                logging.info("fetched %d/%d metadata objects", index, len(pairs))
    return out


def group_id(stem: str) -> str:
    return AUGMENTATION_SUFFIX.sub("", stem)


def phash64(payload: bytes) -> str:
    """Compute a documented 64-bit DCT perceptual hash."""
    encoded = np.frombuffer(payload, dtype=np.uint8)
    gray = cv2.imdecode(encoded, cv2.IMREAD_GRAYSCALE)
    if gray is None:
        raise ValueError("image decode failed during pHash audit")
    small = cv2.resize(gray, (32, 32), interpolation=cv2.INTER_AREA).astype(np.float32)
    low = cv2.dct(small)[:8, :8].reshape(-1)
    threshold = float(np.median(low[1:]))
    value = 0
    for bit in low > threshold:
        value = (value << 1) | int(bool(bit))
    return f"{value:016x}"


def hamming64(left: str, right: str) -> int:
    return (int(left, 16) ^ int(right, 16)).bit_count()


def stable_key(value: str, seed: int) -> str:
    return hashlib.sha256(f"{seed}|{value}".encode("utf-8")).hexdigest()


def manifest_row(
    *, dataset: str, kind: str, repo: str, revision: str, repo_path: str,
    local_path: Path, byte_count: int, sha256: str, **extra: object,
) -> dict[str, object]:
    row: dict[str, object] = {
        "dataset": dataset,
        "kind": kind,
        "repository": repo,
        "revision": revision,
        "repo_path": repo_path,
        "download_url": hf_url(repo, revision, repo_path),
        "local_path": local_path.relative_to(ROOT).as_posix(),
        "bytes": byte_count,
        "sha256": sha256,
        "seed": SEED if dataset == "sewer_pipe" else "",
        "split": "",
        "group_id": "",
        "label": "",
        "target": "",
        "class_ids": "",
        "primary_class_id": "",
        "selection_rank": "",
    }
    row.update(extra)
    return row


def download_tack(workers: int) -> tuple[list[dict[str, object]], dict[str, object]]:
    logging.info("TACK: pinned revision %s", TACK_REV)
    base = DATA / "tack"
    rows: list[dict[str, object]] = []

    readme_path = base / "metadata" / "README.md"
    nbytes, digest = materialize(hf_url(TACK_REPO, TACK_REV, "README.md"), readme_path)
    rows.append(manifest_row(dataset="tack", kind="metadata", repo=TACK_REPO,
                             revision=TACK_REV, repo_path="README.md", local_path=readme_path,
                             byte_count=nbytes, sha256=digest))

    observations: list[dict[str, str]] = []
    counts: dict[str, int] = {}
    for remote_csv in TACK_TEST_CSVS:
        local_csv = base / "metadata" / Path(remote_csv).name
        nbytes, digest = materialize(hf_url(TACK_REPO, TACK_REV, remote_csv), local_csv)
        rows.append(manifest_row(dataset="tack", kind="test_csv", repo=TACK_REPO,
                                 revision=TACK_REV, repo_path=remote_csv, local_path=local_csv,
                                 byte_count=nbytes, sha256=digest,
                                 split=Path(remote_csv).stem.replace("_test", "")))
        decoded = local_csv.read_text(encoding="utf-8-sig")
        parsed = list(csv.DictReader(io.StringIO(decoded)))
        tunnel = Path(remote_csv).stem.replace("_test", "")
        counts[tunnel] = len(parsed)
        for item in parsed:
            if item["label"] not in {"crack", "no_crack"}:
                raise ValueError(f"unverified TACK label: {item['label']}")
            target = int(item["target"])
            expected = 1 if item["label"] == "crack" else 0
            if target != expected:
                raise ValueError(f"TACK label/target mismatch: {item}")
            repo_path = item["filename"].replace("../", "", 1).replace("\\", "/")
            observations.append({
                "tunnel": tunnel,
                "repo_path": repo_path,
                "label": item["label"],
                "target": str(target),
            })
    if counts != {"TA": 70, "TB": 48, "TC": 38} or len(observations) != 156:
        raise ValueError(f"unexpected TACK test counts: {counts}, total={len(observations)}")
    if len({item["repo_path"] for item in observations}) != 156:
        raise ValueError("TACK test set contains duplicate image paths")

    def one_image(item: dict[str, str]) -> tuple[dict[str, str], int, str, Path]:
        local = base / "images" / Path(item["repo_path"]).name
        n, d = materialize(hf_url(TACK_REPO, TACK_REV, item["repo_path"]), local)
        return item, n, d, local

    with ThreadPoolExecutor(max_workers=workers) as pool:
        futures = [pool.submit(one_image, item) for item in observations]
        for index, future in enumerate(as_completed(futures), 1):
            item, nbytes, digest, local = future.result()
            rows.append(manifest_row(
                dataset="tack", kind="image", repo=TACK_REPO, revision=TACK_REV,
                repo_path=item["repo_path"], local_path=local, byte_count=nbytes,
                sha256=digest, split=item["tunnel"], group_id=Path(item["repo_path"]).stem,
                label=item["label"], target=item["target"],
            ))
            if index % 25 == 0 or index == len(futures):
                logging.info("TACK images %d/%d", index, len(futures))
    summary = {
        "repository": TACK_REPO,
        "revision": TACK_REV,
        "test_counts": counts,
        "total_test_images": len(observations),
        "labels_verified_from_csv": ["crack", "no_crack"],
        "raw_license_declared_in_pinned_card": False,
    }
    return rows, summary


def parse_yolo_class_ids(payload: bytes, repo_path: str) -> tuple[int, ...]:
    classes: set[int] = set()
    for line in payload.decode("utf-8-sig").splitlines():
        fields = line.strip().split()
        if not fields:
            continue
        try:
            class_id = int(fields[0])
        except ValueError as exc:
            raise ValueError(f"bad YOLO class in {repo_path}: {line}") from exc
        if class_id not in range(6):
            raise ValueError(f"unverified YOLO class id {class_id} in {repo_path}")
        classes.add(class_id)
    return tuple(sorted(classes))


def download_sewer(per_class: int, workers: int) -> tuple[list[dict[str, object]], dict[str, object]]:
    logging.info("Sewer: pinned revision %s", SEWER_REV)
    base = DATA / "sewer_pipe"
    rows: list[dict[str, object]] = []
    api_payload = fetch(api_url(SEWER_REPO, SEWER_REV))
    api_data = json.loads(api_payload)
    api_path = base / "metadata" / "repo_api.json"
    api_path.parent.mkdir(parents=True, exist_ok=True)
    api_path.write_bytes(api_payload)
    siblings = [entry["rfilename"] for entry in api_data.get("siblings", [])]

    for repo_path in ("README.md", f"{SEWER_PREFIX}/classes.txt"):
        local = base / "metadata" / Path(repo_path).name
        nbytes, digest = materialize(hf_url(SEWER_REPO, SEWER_REV, repo_path), local)
        rows.append(manifest_row(dataset="sewer_pipe", kind="metadata", repo=SEWER_REPO,
                                 revision=SEWER_REV, repo_path=repo_path, local_path=local,
                                 byte_count=nbytes, sha256=digest))
    class_codes = [line.strip() for line in (base / "metadata" / "classes.txt").read_text(
        encoding="utf-8-sig").splitlines() if line.strip()]
    if class_codes != ["CK", "PL", "SG", "SL", "TL", "ZW"]:
        raise ValueError(f"unexpected sewer class code list: {class_codes}")

    image_paths = sorted(
        path for path in siblings
        if path.startswith(f"{SEWER_PREFIX}/images/")
        and Path(path).suffix.lower() in {".png", ".jpg", ".jpeg"}
    )
    if len(image_paths) != 1952:
        raise ValueError(f"unexpected sewer image count: {len(image_paths)}")

    group_splits: dict[str, set[str]] = {}
    group_members: dict[str, list[str]] = {}
    for path in image_paths:
        split = Path(path).parent.name
        gid = group_id(Path(path).stem)
        group_splits.setdefault(gid, set()).add(split)
        group_members.setdefault(gid, []).append(path)
    leaked = {gid: sorted(splits) for gid, splits in group_splits.items() if len(splits) > 1}
    audit = {
        "rule": "strip one terminal _000 or __001 augmentation suffix from the filename stem",
        "total_repository_images": len(image_paths),
        "normalized_groups": len(group_members),
        "groups_spanning_published_splits": len(leaked),
        "examples": [
            {"group_id": gid, "splits": leaked[gid], "members": group_members[gid]}
            for gid in sorted(leaked)[:20]
        ],
    }
    audit_path = RESULTS / "sewer_group_audit.json"
    audit_path.parent.mkdir(parents=True, exist_ok=True)
    audit_path.write_text(json.dumps(audit, indent=2, ensure_ascii=False), encoding="utf-8")

    # Select at most one canonical unsuffixed representative per normalized
    # provenance group.  The paper reports 1,158 source images, but the pinned
    # archive itself has a different observable count after its two published
    # augmentation suffixes are normalized; we report the archive observation
    # instead of forcing the paper count.
    originals: list[str] = []
    groups_without_canonical: list[str] = []
    duplicate_canonical_groups: dict[str, list[str]] = {}
    for gid, members in sorted(group_members.items()):
        canonical = [path for path in members if Path(path).stem == gid]
        if not canonical:
            groups_without_canonical.append(gid)
            continue
        canonical.sort(key=lambda path: (stable_key(path, SEED), path))
        originals.append(canonical[0])
        if len(canonical) > 1:
            duplicate_canonical_groups[gid] = canonical
    label_paths = {
        image_path: image_path.replace("/images/", "/labels/").rsplit(".", 1)[0] + ".txt"
        for image_path in originals
    }
    missing = sorted(set(label_paths.values()) - set(siblings))
    if missing:
        raise ValueError(f"missing labels for original sewer images: {missing[:5]}")

    label_payloads = fetch_many(
        ((image_path, hf_url(SEWER_REPO, SEWER_REV, label_path))
         for image_path, label_path in label_paths.items()),
        workers=workers,
    )
    candidates: list[dict[str, object]] = []
    for image_path in originals:
        ids = parse_yolo_class_ids(label_payloads[image_path], label_paths[image_path])
        if not ids:
            continue
        candidates.append({
            "image_path": image_path,
            "label_path": label_paths[image_path],
            "class_ids": ids,
            "primary_class_id": min(ids),
            "split": Path(image_path).parent.name,
            "group_id": group_id(Path(image_path).stem),
        })

    selected: list[dict[str, object]] = []
    per_class_available: dict[str, int] = {}
    for class_id in range(6):
        pool = [item for item in candidates if item["primary_class_id"] == class_id]
        pool.sort(key=lambda item: (stable_key(str(item["group_id"]), SEED), str(item["image_path"])))
        per_class_available[str(class_id)] = len(pool)
        take = pool[: min(per_class, len(pool))]
        for rank, item in enumerate(take, 1):
            item = dict(item)
            item["selection_rank"] = rank
            selected.append(item)
    selected_gids = [str(item["group_id"]) for item in selected]
    if len(selected_gids) != len(set(selected_gids)):
        raise ValueError("normalized sewer group was selected more than once")

    selected_local_paths: dict[str, Path] = {}

    def one_selected(item: dict[str, object]) -> tuple[dict[str, object], int, str, Path, int, str, Path]:
        image_path = str(item["image_path"])
        label_path = str(item["label_path"])
        local_image = base / "images" / Path(image_path).parent.name / Path(image_path).name
        in_bytes, in_hash = materialize(hf_url(SEWER_REPO, SEWER_REV, image_path), local_image)
        local_label = base / "labels" / Path(label_path).parent.name / Path(label_path).name
        local_label.parent.mkdir(parents=True, exist_ok=True)
        label_data = label_payloads[image_path]
        local_label.write_bytes(label_data)
        return item, in_bytes, in_hash, local_image, len(label_data), sha256_bytes(label_data), local_label

    with ThreadPoolExecutor(max_workers=workers) as pool:
        futures = [pool.submit(one_selected, item) for item in selected]
        for index, future in enumerate(as_completed(futures), 1):
            item, in_bytes, in_hash, local_image, lb_bytes, lb_hash, local_label = future.result()
            extra = {
                "split": item["split"],
                "group_id": item["group_id"],
                "class_ids": ";".join(str(v) for v in item["class_ids"]),
                "primary_class_id": item["primary_class_id"],
                "selection_rank": item["selection_rank"],
            }
            rows.append(manifest_row(
                dataset="sewer_pipe", kind="image", repo=SEWER_REPO, revision=SEWER_REV,
                repo_path=str(item["image_path"]), local_path=local_image,
                byte_count=in_bytes, sha256=in_hash, **extra,
            ))
            rows.append(manifest_row(
                dataset="sewer_pipe", kind="label", repo=SEWER_REPO, revision=SEWER_REV,
                repo_path=str(item["label_path"]), local_path=local_label,
                byte_count=lb_bytes, sha256=lb_hash, **extra,
            ))
            selected_local_paths[str(item["image_path"])] = local_image
            if index % 25 == 0 or index == len(futures):
                logging.info("Sewer selected images %d/%d", index, len(futures))

    # The selected-sample content audit is mandatory and entirely local.  The
    # 1,952-image repository-wide audit is intentionally separated into
    # audit_sewer_content.py so transient Hub failures cannot block inference.
    def audit_one(repo_path: str, local_path: Path) -> dict[str, object]:
        payload = local_path.read_bytes()
        return {
            "repo_path": repo_path,
            "split": Path(repo_path).parent.name,
            "group_id": group_id(Path(repo_path).stem),
            "bytes": len(payload),
            "sha256": sha256_bytes(payload),
            "phash64": phash64(payload),
        }

    selected_hashes = [
        audit_one(repo_path, local_path)
        for repo_path, local_path in sorted(selected_local_paths.items())
    ]
    hash_csv = RESULTS / "sewer_repository_image_hashes.csv"
    with hash_csv.open("w", newline="", encoding="utf-8") as handle:
        columns = ["repo_path", "split", "group_id", "bytes", "sha256", "phash64"]
        writer = csv.DictWriter(handle, fieldnames=columns)
        writer.writeheader()
        writer.writerows(selected_hashes)

    def pair_record(left: dict[str, object], right: dict[str, object]) -> dict[str, object]:
        return {
            "left": left["repo_path"],
            "left_split": left["split"],
            "left_group_id": left["group_id"],
            "right": right["repo_path"],
            "right_split": right["split"],
            "right_group_id": right["group_id"],
            "exact_sha256": left["sha256"] == right["sha256"],
            "phash_hamming": hamming64(str(left["phash64"]), str(right["phash64"])),
        }

    selected_exact: list[dict[str, object]] = []
    selected_near: list[dict[str, object]] = []
    for left, right in combinations(selected_hashes, 2):
        exact = left["sha256"] == right["sha256"]
        distance = hamming64(str(left["phash64"]), str(right["phash64"]))
        if exact or distance <= 4:
            record = pair_record(left, right)
            if exact:
                selected_exact.append(record)
            if distance <= 4:
                selected_near.append(record)
    content_audit = {
        "audit_complete": False,
        "algorithm": {
            "sha256": "SHA-256 over downloaded encoded file bytes",
            "phash64": "grayscale 32x32; 2-D DCT; top-left 8x8; median of 63 AC coefficients; 64 comparison bits",
            "near_duplicate_threshold": "Hamming distance <= 4",
        },
        "repository_images_total": len(image_paths),
        "repository_images_hashed": 0,
        "repository_images_missing": image_paths,
        "resume_command": "python _external_validation/tools/audit_sewer_content.py --workers 4",
        "published_split_crossing": {
            "audit_complete": False,
            "exact_sha256_pair_count": None,
            "phash_distance_le_4_pair_count": None,
            "exact_sha256_pairs": [],
            "phash_distance_le_4_pairs": [],
        },
        "selected_sample": {
            "images_hashed": len(selected_hashes),
            "exact_sha256_pair_count": len(selected_exact),
            "phash_distance_le_4_pair_count": len(selected_near),
            "exact_sha256_pairs": selected_exact,
            "phash_distance_le_4_pairs": selected_near,
        },
    }
    content_audit_path = RESULTS / "sewer_content_duplicate_audit.json"
    content_audit_path.write_text(
        json.dumps(content_audit, indent=2, ensure_ascii=False), encoding="utf-8"
    )

    selected_counts = {
        str(class_id): sum(int(item["primary_class_id"]) == class_id for item in selected)
        for class_id in range(6)
    }
    summary = {
        "repository": SEWER_REPO,
        "revision": SEWER_REV,
        "repository_images": len(image_paths),
        "normalized_provenance_groups": len(group_members),
        "canonical_unsuffixed_group_representatives": len(originals),
        "groups_without_canonical_unsuffixed_member": len(groups_without_canonical),
        "duplicate_canonical_group_count": len(duplicate_canonical_groups),
        "paper_reported_pre_augmentation_images": 1158,
        "paper_count_forced_on_archive": False,
        "eligible_labeled_originals": len(candidates),
        "selection_seed": SEED,
        "selection_rule": "SHA256(seed|normalized_group_id), unsuffixed originals only",
        "requested_per_primary_class": per_class,
        "available_by_primary_class_id": per_class_available,
        "selected_by_primary_class_id": selected_counts,
        "selected_total": len(selected),
        "class_code_list_verbatim": class_codes,
        "class_semantics_inferred": False,
        "derivative_card_license": "cc-by-4.0",
        "upstream_sewer_ml_license": "CC BY-NC-SA 4.0",
        "license_conflict_resolved": False,
        "group_audit": audit,
        "content_duplicate_audit": {
            "path": content_audit_path.relative_to(ROOT).as_posix(),
            "audit_complete": False,
            "repository_images_hashed": 0,
            "published_cross_split_exact_pairs": None,
            "published_cross_split_phash_le_4_pairs": None,
            "selected_exact_pairs": len(selected_exact),
            "selected_phash_le_4_pairs": len(selected_near),
        },
    }
    return rows, summary


def write_manifest(rows: list[dict[str, object]]) -> None:
    RESULTS.mkdir(parents=True, exist_ok=True)
    rows.sort(key=lambda row: (str(row["dataset"]), str(row["kind"]), str(row["repo_path"])))
    columns = [
        "dataset", "kind", "repository", "revision", "repo_path", "download_url",
        "local_path", "bytes", "sha256", "seed", "split", "group_id", "label",
        "target", "class_ids", "primary_class_id", "selection_rank",
    ]
    with (RESULTS / "data_manifest.csv").open("w", newline="", encoding="utf-8") as handle:
        writer = csv.DictWriter(handle, fieldnames=columns)
        writer.writeheader()
        writer.writerows(rows)


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--sewer-per-class", type=int, default=30)
    parser.add_argument("--workers", type=int, default=12)
    args = parser.parse_args()
    configure_logging()
    logging.info("starting commit-pinned external data acquisition")
    tack_rows, tack_summary = download_tack(args.workers)
    sewer_rows, sewer_summary = download_sewer(args.sewer_per_class, args.workers)
    all_rows = tack_rows + sewer_rows
    write_manifest(all_rows)
    summary = {
        "script": Path(__file__).relative_to(ROOT).as_posix(),
        "tack": tack_summary,
        "sewer_pipe": sewer_summary,
        "manifest_rows": len(all_rows),
    }
    (RESULTS / "download_summary.json").write_text(
        json.dumps(summary, indent=2, ensure_ascii=False), encoding="utf-8"
    )
    logging.info("wrote %s (%d rows)", RESULTS / "data_manifest.csv", len(all_rows))
    logging.info("download complete: TACK=%d, Sewer=%d images",
                 tack_summary["total_test_images"], sewer_summary["selected_total"])
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
