#!/usr/bin/env python
# -*- coding: utf-8 -*-
r"""
E9/E10 -- reduce the link and storage runs to reports, with their checks.

E9 (link).  Two arms on the same physical link and the same evidence sequence:

  unacknowledged  the sender treats "the write call returned" as delivery.
  acknowledged    the sender keeps a record queued until the RECEIVER confirms
                  it, i.e. stop-and-wait ARQ over the same link.

The comparison is the experiment.  Under a real link loss (the host closes the
port) the unacknowledged arm reports complete delivery while the receiver is
missing most of the evidence; the acknowledged arm's own delivered count matches
the receiver's exactly and every discard is accounted for.  That is the
difference between an evidence store you can audit and one you cannot.

E10 (storage).  Completed writes are verified by read-back CRC, and writes are
interrupted by a watchdog reset to see what an interrupted commit leaves behind.

Checks
  L1  in every acknowledged arm, device-acked == host-received (no phantom delivery)
  L2  in every acknowledged arm, acked + dropped == produced (nothing unaccounted)
  L3  no duplicate deliveries despite resends
  L4  the unacknowledged arm's claim is contradicted by the receiver (the finding)
  S1  every completed storage write verified by read-back CRC
  S2  after every interrupted write the filesystem still mounts
  S3  no interrupted write left a partially-valid file
  S4  free space is unchanged across the interruption trials (no leak)

Usage
    python _hardware\tools\analyze_linkstore.py
"""

from __future__ import annotations

import json
import re
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
PKG = HERE.parent.parent
R = PKG / "_hardware" / "results"


def kvs(path: Path) -> dict:
    d = {}
    if not path.exists():
        return d
    for line in path.read_text(encoding="utf-8", errors="replace").splitlines():
        m = re.match(r"^﻿?(\w+)=(-?\d+)\s*$", line.strip())
        if m:
            d.setdefault(m.group(1), int(m.group(2)))
        else:
            m2 = re.match(r"^﻿?(\w+)=(\w+)\s*$", line.strip())
            if m2:
                d.setdefault(m2.group(1), m2.group(2))
    return d


def main() -> int:
    checks = []

    def check(name, ok, detail):
        checks.append({"name": name, "pass": bool(ok), "detail": detail})
        print(f"  [{'ok  ' if ok else 'FAIL'}] {name}: {detail}")
        return ok

    # ------------------------------------------------------------------ E9
    print("[E9 link]")
    unack = kvs(R / "link_disconnect_raw.txt")
    congest = kvs(R / "link_probe_raw.txt")

    ack_arms = []
    for q in (64, 128, 256, 512, 2048):
        d = kvs(R / f"link_ack_q{q}_raw.txt")
        if d:
            d["qmax_requested"] = q
            ack_arms.append(d)
    ack_single = kvs(R / "link_ack_raw.txt")
    if ack_single:
        ack_single["qmax_requested"] = ack_single.get("qmax", 2048)

    for a in ack_arms:
        print(f"  Qmax={a['qmax_requested']:5d} produced={a['produced']:5d} "
              f"acked={a['acked']:5d} dropped={a['dropped_full']:5d} "
              f"peak={a['peak_queue']:5d} host_unique={a['host_unique_ids']:5d} "
              f"dupes={a['host_duplicate_deliveries']}")

    print("\n[E9 checks]")
    bad = [(a["qmax_requested"], a["acked"], a["host_unique_ids"])
           for a in ack_arms if a["acked"] != a["host_unique_ids"]]
    check("L1 acknowledged arm: device-acked == host-received", not bad,
          f"{len(ack_arms)} arms" + ("" if not bad else f"; mismatched {bad}"))

    bad2 = [(a["qmax_requested"], a["acked"] + a["dropped_full"], a["produced"])
            for a in ack_arms if a["acked"] + a["dropped_full"] != a["produced"]]
    check("L2 acked + dropped == produced", not bad2,
          "all arms balance" if not bad2 else f"unbalanced {bad2}")

    dupes = sum(a["host_duplicate_deliveries"] for a in ack_arms)
    resends = sum(a["resends"] for a in ack_arms)
    check("L3 no duplicate deliveries despite resends", dupes == 0,
          f"{dupes} duplicates across {resends} resends")

    silent = None
    if unack:
        silent = unack["delivered"] - unack["host_received"]
        check("L4 unacknowledged arm's delivery claim is false under link loss",
              silent > 0,
              f"device claimed delivered={unack['delivered']}, receiver got "
              f"{unack['host_received']} -> {silent} records lost silently "
              f"({100.0 * silent / unack['delivered']:.1f}%), "
              f"device-reported discards = {unack['dropped_full']}")

    knee = next((a for a in ack_arms if a["dropped_full"] == 0), None)

    link_report = {
        "experiment": "E9 store-and-forward over a real physical link",
        "link_medium_declared_in": "config.json -> e9_link",
        "measured_quantities": "congestion, backpressure and link loss at the "
                               "protocol level",
        "outage_method": "the host closes the serial port outright. Merely "
                         "pausing reads was tried first and did NOT reach the "
                         "device: with 4 s read stalls the device still "
                         "reported deferred=0, because Serial.availableForWrite() "
                         "on this CDC stack does not reflect link state.",
        "congestion_arm": congest,
        "unacknowledged_arm": unack,
        "acknowledged_arms": ack_arms,
        "acknowledged_single": ack_single,
        "silent_loss_records": silent,
        "silent_loss_fraction": (silent / unack["delivered"]) if unack else None,
        "queue_depth_for_full_retention": knee["peak_queue"] if knee else None,
        "checks": [c for c in checks if c["name"].startswith("L")],
    }
    (R / "link_report.json").write_text(json.dumps(link_report, indent=2),
                                        encoding="utf-8")

    # ----------------------------------------------------------------- E10
    print("\n[E10 storage]")
    cyc = kvs(R / "store_cycles_raw.txt")
    trials = []
    for name in ["store_wdtcheck_raw.txt"] + [f"store_wdtcheck_{i}_raw.txt"
                                              for i in range(1, 5)]:
        d = kvs(R / name)
        if d:
            d["file"] = name
            trials.append(d)

    if cyc:
        mean_us = cyc["us_sum_lo"] / max(cyc["ok"], 1)
        print(f"  cycles ok={cyc['ok']} open_fail={cyc['open_fail']} "
              f"write_fail={cyc['write_fail']} verify_fail={cyc['verify_fail']}")
        print(f"  per-record write+close: min {cyc['us_min'] / 1000:.1f} ms, "
              f"mean {mean_us / 1000:.1f} ms, max {cyc['us_max'] / 1000:.1f} ms")
    else:
        mean_us = None
    for t in trials:
        print(f"  interrupted trial {t['file']}: wdt_file={t.get('wdt_file')} "
              f"fs_mounted={t.get('fs_mounted')} free={t.get('spif_free')}")

    print("\n[E10 checks]")
    check("S1 every completed write verified by read-back CRC",
          bool(cyc) and cyc["verify_fail"] == 0 and cyc["write_fail"] == 0
          and cyc["open_fail"] == 0,
          f"{cyc.get('ok', 0)} cycles, "
          f"{cyc.get('verify_fail', '?')} verify failures")
    check("S2 filesystem remounts after every interrupted write",
          bool(trials) and all(t.get("fs_mounted") == 1 for t in trials),
          f"{len(trials)} interruption trials")
    check("S3 no interrupted write left a partially-valid file",
          bool(trials) and all(t.get("wdt_file") == "absent" for t in trials),
          "every trial: file absent, not truncated-but-openable")
    frees = {t.get("spif_free") for t in trials}
    check("S4 free space unchanged across interruption trials", len(frees) == 1,
          f"free space values seen: {sorted(frees)}")

    store_report = {
        "experiment": "E10 evidence-store durability on the target",
        "medium": "on-board SPI-Flash, SmartFS, mount /mnt/spif",
        "interruption_method": "watchdog reset fired while a write was in "
                               "progress. This is not a power cut: it "
                               "reproduces 'execution stops mid-write' but not "
                               "loss of rail voltage during a flash program "
                               "cycle.",
        "cycles": cyc,
        "mean_write_us": mean_us,
        "interruption_trials": trials,
        "checks": [c for c in checks if c["name"].startswith("S")],
        "not_established": "endurance beyond the exercised cycle count; the "
                           "measured cycles bound only what was exercised.",
    }
    (R / "store_report.json").write_text(json.dumps(store_report, indent=2),
                                         encoding="utf-8")

    ok = all(c["pass"] for c in checks)
    print(f"\n[done] checks_pass={ok} -> link_report.json, store_report.json")
    return 0 if ok else 4


if __name__ == "__main__":
    raise SystemExit(main())
