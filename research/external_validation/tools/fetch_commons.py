#!/usr/bin/env python
"""Download a pinned set of Wikimedia Commons files and record provenance.

Every downloaded file is hashed. The manifest records the Commons title, the
file URL, the description page, the licence short name, the attribution string
and the SHA-256 of the bytes we actually received, so a reviewer can re-fetch
and compare.

Run:
  python fetch_commons.py --candidates ../results/commons_candidates.json \
      --select ../results/commons_shortlist.txt \
      --outdir ../data/commons --manifest ../results/commons_manifest.csv
"""
from __future__ import annotations

import argparse
import csv
import hashlib
import html
import json
import re
import sys
import time
from pathlib import Path

import requests

UA = {
    "User-Agent": "IEEE-ISR-SIAS-2026-research/1.0 "
    "(kondo.yuta.02@gmail.com) python-requests"
}


def strip_html(s: str) -> str:
    s = re.sub(r"<[^>]+>", " ", s or "")
    return re.sub(r"\s+", " ", html.unescape(s)).strip()


def safe_name(title: str) -> str:
    stem = title[5:] if title.startswith("File:") else title
    stem = re.sub(r"[^A-Za-z0-9._-]+", "_", stem)
    return stem[:120]


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--candidates", required=True)
    ap.add_argument("--select", required=True,
                    help="text file, one Commons title per line")
    ap.add_argument("--outdir", required=True)
    ap.add_argument("--manifest", required=True)
    args = ap.parse_args()

    cand = {
        c["title"]: c
        for c in json.loads(
            Path(args.candidates).read_text(encoding="utf-8"))["candidates"]
    }
    wanted = [
        ln.strip() for ln in Path(args.select).read_text(encoding="utf-8")
        .splitlines() if ln.strip() and not ln.startswith("#")
    ]

    outdir = Path(args.outdir)
    outdir.mkdir(parents=True, exist_ok=True)
    rows = []
    for title in wanted:
        rec = cand.get(title)
        if rec is None:
            print(f"!! not in candidate set: {title}", file=sys.stderr)
            continue
        if not rec["reproducible"]:
            print(f"!! refusing non-reproducible licence: {title}",
                  file=sys.stderr)
            continue
        dest = outdir / safe_name(title)
        if not dest.suffix:
            dest = dest.with_suffix(".jpg")
        if not dest.exists():
            r = requests.get(rec["url"], headers=UA, timeout=180)
            r.raise_for_status()
            dest.write_bytes(r.content)
            time.sleep(0.4)
        digest = hashlib.sha256(dest.read_bytes()).hexdigest()
        rows.append({
            "local_file": dest.name,
            "commons_title": title,
            "description_page": rec["descriptionurl"],
            "file_url": rec["url"],
            "license_short": rec["license_short"],
            "usage_terms": strip_html(rec["usage_terms"]),
            "attribution": strip_html(rec["artist_html"]) or "see description page",
            "credit": strip_html(rec["credit_html"]),
            "width": rec["width"],
            "height": rec["height"],
            "sha256": digest,
            "bytes": dest.stat().st_size,
        })
        print(f"ok  {dest.name}  {rec['license_short']}  {digest[:16]}")

    man = Path(args.manifest)
    man.parent.mkdir(parents=True, exist_ok=True)
    with man.open("w", newline="", encoding="utf-8") as fh:
        w = csv.DictWriter(fh, fieldnames=list(rows[0].keys()))
        w.writeheader()
        w.writerows(rows)
    print(f"\n{len(rows)} files -> {man}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
