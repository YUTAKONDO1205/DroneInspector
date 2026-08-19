#!/usr/bin/env python
"""Audit base-camera-frame grouping across the pinned TACK CSV splits."""
from __future__ import annotations

import csv
import hashlib
import io
import json
import re
import urllib.parse
import urllib.request
from collections import defaultdict
from pathlib import Path

REPO = "TACK-project/TACK_Tunnel_Data"
REVISION = "352da6d82b7d2fb2097ffb93baab2ddbdce820b8"
ROOT = Path(__file__).resolve().parents[1]
OUTPUT = ROOT / "results" / "tack_split_group_audit.json"
PATTERN = re.compile(r"^(T[ABC]_Camera\d+_\d+)")


def main() -> int:
    rows: list[dict[str, str]] = []
    sources: list[dict[str, object]] = []
    for tunnel in ("TA", "TB", "TC"):
        for split in ("train", "val", "test"):
            repo_path = f"2_model_input/{tunnel}_{split}.csv"
            encoded = urllib.parse.quote(repo_path, safe="/")
            url = (f"https://huggingface.co/datasets/{REPO}/resolve/"
                   f"{REVISION}/{encoded}?download=true")
            with urllib.request.urlopen(url, timeout=60) as response:
                payload = response.read()
            sources.append({
                "repo_path": repo_path,
                "bytes": len(payload),
                "sha256": hashlib.sha256(payload).hexdigest(),
            })
            for item in csv.DictReader(io.StringIO(payload.decode("utf-8-sig"))):
                filename = item["filename"].rsplit("/", 1)[-1]
                match = PATTERN.match(filename)
                if match is None:
                    raise ValueError(f"unparsed TACK filename: {filename}")
                rows.append({
                    "tunnel": tunnel,
                    "split": split,
                    "filename": filename,
                    "base_camera_frame": match.group(1),
                })

    groups: dict[str, dict[str, object]] = defaultdict(
        lambda: {"splits": set(), "members": []})
    for row in rows:
        group = groups[row["base_camera_frame"]]
        group["splits"].add(row["split"])
        group["members"].append({"split": row["split"], "filename": row["filename"]})
    crossing = {key: value for key, value in groups.items()
                if len(value["splits"]) > 1}

    examples = []
    for key in sorted(crossing)[:12]:
        value = crossing[key]
        examples.append({
            "base_camera_frame": key,
            "splits": sorted(value["splits"]),
            "members": sorted(value["members"], key=lambda item: (item["split"], item["filename"])),
        })
    result = {
        "repository": REPO,
        "revision": REVISION,
        "group_rule": "regex ^(T[ABC]_Camera[0-9]+_[0-9]+) on the tile filename; suffixes identify tiles/regions within the same named camera frame",
        "source_csvs": sources,
        "rows": len(rows),
        "split_rows": {split: sum(row["split"] == split for row in rows)
                       for split in ("train", "val", "test")},
        "tunnel_rows": {tunnel: sum(row["tunnel"] == tunnel for row in rows)
                        for tunnel in ("TA", "TB", "TC")},
        "base_camera_frame_groups": len(groups),
        "groups_spanning_splits": len(crossing),
        "crossing_groups_by_tunnel": {
            tunnel: sum(key.startswith(tunnel + "_") for key in crossing)
            for tunnel in ("TA", "TB", "TC")
        },
        "examples": examples,
        "interpretation": "The published tile-level CSV partitions are not independent at this filename-derived base-camera-frame grouping. This is a grouping audit, not a pixel-identity claim.",
    }
    OUTPUT.write_text(json.dumps(result, indent=2) + "\n", encoding="utf-8")
    print(json.dumps({key: result[key] for key in (
        "rows", "split_rows", "base_camera_frame_groups", "groups_spanning_splits",
        "crossing_groups_by_tunnel")}, indent=2))
    print(f"wrote {OUTPUT}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
