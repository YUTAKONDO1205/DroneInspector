#!/usr/bin/env python
"""Search Wikimedia Commons for confined-infrastructure interior photographs and
report, per candidate, the machine-readable licence fields Commons publishes.

This is a *scouting* pass only. It downloads nothing. Its output is the
candidate list a human then screens by eye, because the licence field tells you
whether an image may be redistributed, and it does not tell you whether the
image actually shows the inside of a tunnel or a pipe.

Run:  python probe_commons.py --out ../results/commons_candidates.json
"""
from __future__ import annotations

import argparse
import json
import sys
import time
from pathlib import Path

import requests

API = "https://commons.wikimedia.org/w/api.php"
UA = {
    "User-Agent": "IEEE-ISR-SIAS-2026-research/1.0 "
    "(kondo.yuta.02@gmail.com) python-requests"
}

# Queries are deliberately narrow: an image of a pipe from the outside is
# useless to us. "interior"/"inside"/"lining" carry most of the weight.
QUERIES = [
    "tunnel lining concrete interior",
    "tunnel interior wall crack",
    "sewer pipe interior",
    "water pipe interior corrosion",
    "pipeline interior inspection",
    "drainage culvert interior",
    "penstock interior",
    "aqueduct tunnel interior",
    "cast iron pipe tuberculation",
    "utility tunnel interior",
]

# Licences under which a figure may be REPRODUCED in an IEEE paper given
# attribution. Anything NonCommercial or NoDerivatives is excluded: IEEE
# distribution is commercial and cropping is a derivative.
REPRODUCIBLE = {
    "cc0", "cc-zero", "pd", "publicdomain", "public domain",
    "cc by 1.0", "cc by 2.0", "cc by 2.5", "cc by 3.0", "cc by 4.0",
    "cc by-sa 1.0", "cc by-sa 2.0", "cc by-sa 2.5", "cc by-sa 3.0",
    "cc by-sa 4.0",
}


def search(query: str, limit: int = 40) -> list[str]:
    r = requests.get(
        API,
        params={
            "action": "query", "format": "json", "list": "search",
            "srsearch": f"{query} filetype:bitmap", "srnamespace": "6",
            "srlimit": str(limit),
        },
        headers=UA, timeout=60,
    )
    r.raise_for_status()
    return [h["title"] for h in r.json().get("query", {}).get("search", [])]


def metadata(titles: list[str]) -> dict:
    out = {}
    for i in range(0, len(titles), 25):
        chunk = titles[i:i + 25]
        r = requests.get(
            API,
            params={
                "action": "query", "format": "json", "prop": "imageinfo",
                "iiprop": "url|size|mime|extmetadata|sha1",
                "titles": "|".join(chunk),
            },
            headers=UA, timeout=60,
        )
        r.raise_for_status()
        for page in r.json().get("query", {}).get("pages", {}).values():
            info = (page.get("imageinfo") or [{}])[0]
            if not info:
                continue
            ext = info.get("extmetadata", {})

            def field(name: str) -> str:
                return (ext.get(name, {}) or {}).get("value", "") or ""

            out[page["title"]] = {
                "title": page["title"],
                "url": info.get("url", ""),
                "descriptionurl": info.get("descriptionurl", ""),
                "width": info.get("width", 0),
                "height": info.get("height", 0),
                "mime": info.get("mime", ""),
                "sha1": info.get("sha1", ""),
                "license_short": field("LicenseShortName"),
                "license_code": field("License").lower(),
                "artist_html": field("Artist"),
                "credit_html": field("Credit"),
                "usage_terms": field("UsageTerms"),
                "restrictions": field("Restrictions"),
            }
        time.sleep(0.3)
    return out


def reproducible(rec: dict) -> bool:
    code = (rec["license_code"] or "").strip().lower()
    short = (rec["license_short"] or "").strip().lower()
    if rec["restrictions"]:
        return False
    for token in (code, short):
        if token in REPRODUCIBLE:
            return True
        if token.startswith("cc by") and "nc" not in token and "nd" not in token:
            return True
        if "public domain" in token or token.startswith("pd"):
            return True
    return False


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", required=True)
    ap.add_argument("--min-px", type=int, default=480)
    args = ap.parse_args()

    seen: dict[str, dict] = {}
    per_query: dict[str, list[str]] = {}
    for q in QUERIES:
        titles = search(q)
        per_query[q] = titles
        for t in titles:
            seen.setdefault(t, {})
        time.sleep(0.3)

    meta = metadata(sorted(seen))
    rows = []
    for title, rec in sorted(meta.items()):
        rec["queries"] = sorted(q for q, ts in per_query.items() if title in ts)
        rec["reproducible"] = reproducible(rec)
        rec["big_enough"] = (
            min(rec["width"], rec["height"]) >= args.min_px
            and rec["mime"] in ("image/jpeg", "image/png")
        )
        rows.append(rec)

    out = Path(args.out)
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(
        json.dumps(
            {
                "api": API,
                "queries": QUERIES,
                "n_unique": len(rows),
                "n_reproducible": sum(r["reproducible"] for r in rows),
                "n_reproducible_and_big": sum(
                    r["reproducible"] and r["big_enough"] for r in rows
                ),
                "candidates": rows,
            },
            indent=2, ensure_ascii=False,
        ),
        encoding="utf-8",
    )
    print(f"unique={len(rows)} "
          f"reproducible={sum(r['reproducible'] for r in rows)} "
          f"reproducible_and_big="
          f"{sum(r['reproducible'] and r['big_enough'] for r in rows)}")
    print(f"-> {out}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
