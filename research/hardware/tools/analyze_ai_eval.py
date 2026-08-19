#!/usr/bin/env python
# -*- coding: utf-8 -*-
r"""
E20 step 3 -- analyse the on-target campaign.

INDEPENDENCE
------------
The confusion matrix and every derived rate are computed from the **device
records only** (`dev_out_int8`), through a code path that never reads the host's
predicted output.  The host prediction is loaded afterwards and compared.  Two
independent paths that agree is evidence; one path that reports agreement with
itself is not.

The int8 output is mapped to a score exactly as the artifact declares it:
score = (out_int8 - zero_point) * scale = (out_int8 + 128) / 256.  Nothing here
re-derives a threshold: delta comes from the manuscript, and the accept
condition for the margin rule comes from E19's recorded m_min.

Intervals are Clopper-Pearson (exact), not normal-approximation: at n = 36 a
Wald interval on a proportion near 1.0 is meaningless and would be an overclaim
in the direction that flatters the result.

USAGE
    python _hardware/tools/analyze_ai_eval.py
"""

from __future__ import annotations

import argparse
import collections
import json
from pathlib import Path

import pandas as pd
from scipy.stats import beta

HERE = Path(__file__).resolve().parent
PKG = HERE.parent.parent
AI = PKG / "_hardware" / "results" / "ai_eval"

O_SCALE, O_ZP = 0.00390625, -128
DELTAS = (0.30, 0.50)
MARGIN_MIN = {0.30: 0.298584, 0.50: 0.498244}
NOMINAL_MS = 94326


def score_of(out_int8: int) -> float:
    return (out_int8 - O_ZP) * O_SCALE


def clopper_pearson(k: int, n: int, alpha: float = 0.05) -> tuple[float, float]:
    """Exact two-sided interval. k successes of n."""
    lo = 0.0 if k == 0 else float(beta.ppf(alpha / 2, k, n - k + 1))
    hi = 1.0 if k == n else float(beta.ppf(1 - alpha / 2, k + 1, n - k))
    return lo, hi


def one_sided_lower(k: int, n: int, alpha: float = 0.05) -> float:
    return 0.0 if k == 0 else float(beta.ppf(alpha, k, n - k + 1))


def confusion(rows: list[dict], score_key, delta: float) -> dict:
    tp = fn = fp = tn = 0
    for r in rows:
        y = int(r["label"])
        p = 1 if score_key(r) >= delta else 0
        if y == 1 and p == 1:
            tp += 1
        elif y == 1 and p == 0:
            fn += 1
        elif y == 0 and p == 1:
            fp += 1
        else:
            tn += 1
    n = tp + fn + fp + tn
    return {"TP": tp, "FN": fn, "FP": fp, "TN": tn, "n": n,
            "accuracy": (tp + tn) / n if n else 0.0,
            "recall": tp / (tp + fn) if (tp + fn) else float("nan"),
            "n_pos": tp + fn, "n_neg": fp + tn}


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--records", type=Path, default=AI / "e20_records.json")
    ap.add_argument("--out", type=Path, default=AI / "e20_report.json")
    args = ap.parse_args()

    doc = json.loads(args.records.read_text(encoding="utf-8"))
    rec = doc["records"]
    print(f"[ok] {len(rec)} device records, nonce={doc['nonce']}, "
          f"manifest={doc['manifest_sha256'][:16]}...")

    # ---- integrity of the log itself ---------------------------------------
    problems = []
    # A campaign may legitimately span more than one attachment (the reporting
    # run aborted on its final inference because of a host-side bug in the
    # duplicate-hash guard, and the anchor was scored in a second attachment).
    # That is recorded, not hidden: sequence numbers restart per attachment, so
    # monotonicity is required WITHIN an attachment, and the attachment count is
    # reported rather than silently tolerated.
    by_nonce: dict = collections.defaultdict(list)
    for r in rec:
        by_nonce[r["nonce"]].append(r)
    if len(by_nonce) > 1:
        print(f"[note] campaign ran in {len(by_nonce)} attachments: "
              + ", ".join(f"nonce {n} -> {len(v)} records"
                          for n, v in by_nonce.items()))
    for n, v in by_nonce.items():
        seqs = [x["dev_seq"] for x in v]
        if seqs != sorted(seqs) or len(set(seqs)) != len(seqs):
            problems.append(f"attachment {n}: device sequence numbers are not "
                            f"strictly increasing")

    unique_rows = [r for r in rec if r["arm"] != "A_anchor"]
    hashes = collections.Counter(r["dev_in_fnv1a"] for r in unique_rows)
    dup = {h: c for h, c in hashes.items() if c > 1}
    if dup:
        problems.append(f"repeated on-device input hashes among unique rows: {dup}")

    anchor = [r for r in rec if r["arm"] == "A_anchor"]
    anchor_ok = None
    if anchor:
        a = anchor[0]
        twin = [r for r in rec if r["uid"] == a["uid"]
                and r["condition"] == a["condition"] and r["arm"] != "A_anchor"]
        if twin:
            anchor_ok = (a["dev_out_int8"] == twin[0]["dev_out_int8"]
                         and a["dev_in_fnv1a"] == twin[0]["dev_in_fnv1a"])
            if not anchor_ok:
                problems.append("anchor repeat disagrees with its first run")

    lat = sorted(r["dev_ms"] for r in rec)
    lat_med = lat[len(lat) // 2]
    out_of_band = [r["dev_ms"] for r in rec
                   if abs(r["dev_ms"] - NOMINAL_MS) > NOMINAL_MS * 0.25]
    if out_of_band:
        problems.append(f"{len(out_of_band)} inferences outside 94.3 s +/-25%")

    # ---- bit-exactness (device vs host, computed here, not trusted) --------
    exact = [r for r in rec if int(r["dev_out_int8"]) == int(r["expect_out_int8"])]
    n_ex, n_all = len(exact), len(rec)
    print(f"[ok] bit-exact device vs host BUILTIN_REF: {n_ex}/{n_all}")
    if n_ex < n_all:
        # A divergence is the single most consequential outcome this campaign can
        # produce, and until 2026-08-13 it was printed and then ignored: it was
        # not added to `problems`, so the analyser exited 0 with divergent rows
        # in the log.  It is now a hard failure.
        problems.append(f"{n_all - n_ex} of {n_all} device outputs differ from the host")
        for r in rec:
            if int(r["dev_out_int8"]) != int(r["expect_out_int8"]):
                print(f"     DIVERGENCE {r['uid']}|{r['condition']}: "
                      f"device {r['dev_out_int8']} vs host {r['expect_out_int8']}")

    # A partial campaign must not be analysable into a publishable-looking
    # report.  The manuscript quotes the *designed* sample size, so a report
    # built from a half-finished run would silently understate coverage.
    man = pd.read_csv(AI / "manifest.csv")
    if n_all != len(man):
        problems.append(f"INCOMPLETE CAMPAIGN: {n_all} records against "
                        f"{len(man)} planned inferences in manifest.csv")

    # ---- the on-target confusion matrix, from device output only -----------
    dev_rows = [{**r, "_s": score_of(int(r["dev_out_int8"]))} for r in unique_rows]
    unbiased = [r for r in dev_rows if r["arm"] == "U_unbiased"]

    report: dict = {
        "experiment": "E20 -- the deployed classifier evaluated on the target",
        "nonce": doc["nonce"],
        "manifest_sha256": doc["manifest_sha256"],
        "n_inferences": n_all,
        "n_unique_rows": len(unique_rows),
        "arms": dict(collections.Counter(r["arm"] for r in rec)),
        "bit_exact": {"k": n_ex, "n": n_all,
                      "all": n_ex == n_all,
                      "note": "device int8 output == host BUILTIN_REF int8 output"},
        "distinct_input_hashes": len(hashes),
        "anchor_repeat_matches": anchor_ok,
        "latency_ms": {"min": lat[0], "median": lat_med, "max": lat[-1],
                       "e8_median": NOMINAL_MS},
        "integrity_problems": problems,
    }

    for d in DELTAS:
        cm_dev = confusion(unbiased, lambda r: r["_s"], d)
        cm_ck = confusion(unbiased, lambda r: float(r["score_keras"]), d)
        acc_lo, acc_hi = clopper_pearson(cm_dev["TP"] + cm_dev["TN"], cm_dev["n"])
        rec_lo, rec_hi = clopper_pearson(cm_dev["TP"], cm_dev["n_pos"])
        report[f"unbiased_delta_{d:.2f}"] = {
            "on_target": cm_dev,
            "checkpoint_same_images": cm_ck,
            "accuracy_ci95": [acc_lo, acc_hi],
            "accuracy_lower_one_sided_95": one_sided_lower(
                cm_dev["TP"] + cm_dev["TN"], cm_dev["n"]),
            "recall_ci95": [rec_lo, rec_hi],
            "recall_lower_one_sided_95": one_sided_lower(cm_dev["TP"], cm_dev["n_pos"]),
        }
        print(f"[ok] delta={d:.2f} arm U (n={cm_dev['n']}): on-target "
              f"TP{cm_dev['TP']} FN{cm_dev['FN']} FP{cm_dev['FP']} TN{cm_dev['TN']} "
              f"acc={cm_dev['accuracy']:.3f} rec={cm_dev['recall']:.3f} "
              f"| checkpoint acc={cm_ck['accuracy']:.3f} rec={cm_ck['recall']:.3f}")

    # ---- arm M: were the host-predicted new misses reproduced on target? ---
    miss = [r for r in dev_rows if r["arm"] == "M_miss"]
    d = 0.30
    reproduced = [r for r in miss if r["_s"] < d and float(r["score_keras"]) >= d]
    report["arm_M"] = {
        "n": len(miss),
        "reproduced_on_target": len(reproduced),
        "delta": d,
        "meaning": "rows the checkpoint calls positive and the deployed artifact "
                   "does not; counted from the board's own output",
    }
    print(f"[ok] arm M: {len(reproduced)}/{len(miss)} deployment-induced misses "
          f"reproduced on the board at delta={d}")

    # ---- arm B: the output ceiling, measured on the board ------------------
    ceil = [r for r in dev_rows if r["arm"] == "B_ceiling"]
    max_out = max((int(r["dev_out_int8"]) for r in dev_rows), default=None)
    accept_needs = MARGIN_MIN[0.50] + 0.50
    report["arm_B"] = {
        "n_ceiling": len(ceil),
        "max_out_int8_on_target": max_out,
        "max_score_on_target": score_of(max_out) if max_out is not None else None,
        "delta_050_accept_threshold": accept_needs,
        "accept_region_reachable": (score_of(max_out) > accept_needs)
        if max_out is not None else None,
        "distinct_scores_on_target": len({int(r["dev_out_int8"]) for r in dev_rows}),
    }
    print(f"[ok] arm B: highest board output {max_out} -> "
          f"{score_of(max_out):.6f}; delta=0.50 accept needs > {accept_needs:.6f} "
          f"-> reachable={report['arm_B']['accept_region_reachable']}")

    if problems:
        print("\n[WARN] integrity problems:")
        for p in problems:
            print(f"       - {p}")
    else:
        print(f"[ok] integrity: {len(by_nonce)} attachment(s), monotone seq within "
              f"each, distinct hashes, anchor matches, latency in band")

    args.out.write_text(json.dumps(report, indent=2), encoding="utf-8")
    print(f"[ok] wrote {args.out}")

    pd.DataFrame(rec).to_csv(AI / "e20_records.csv", index=False,
                             lineterminator="\n")
    return 0 if not problems else 1


if __name__ == "__main__":
    raise SystemExit(main())
