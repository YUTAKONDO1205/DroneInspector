#!/usr/bin/env python
# -*- coding: utf-8 -*-
r"""
E8 step 5 -- reduce the on-target inference runs to a report, and check them.

The checks are the experiment.  Running a network on a microcontroller proves
nothing on its own; what makes it evidence is that the target produced the same
numbers as the reference interpreter, on inputs the target itself hashed.

Gates
  A  every pattern's output int8 equals the host's BUILTIN_REF interpreter
  B  every pattern's input hash, computed ON THE TARGET, equals the host's
     (this is what stops a "match" that scored a different input)
  C  the arena the plan asked for is the arena E7 priced
  D  the weights actually streamed are the E7 weight bytes

Usage
    python _hardware\tools\analyze_ondevice.py
"""

from __future__ import annotations

import json
import re
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
PKG = HERE.parent.parent
RESULTS = PKG / "_hardware" / "results"

RUNS = [
    ("baseline", RESULTS / "ondevice_raw.txt",
     "portable C, channel-outer 1x1 loop"),
    ("opt", RESULTS / "ondevice_opt_raw.txt",
     "explicit truncating shift in SRDHM, 4-way unrolled 1x1"),
    ("opt2", RESULTS / "ondevice_opt2_raw.txt",
     "pixel-outer 1x1 loop, contiguous output stores"),
]

E7_WEIGHT_BYTES = 2_259_279
E7_ARENA_BYTES = 768_000
TOTAL_MACS = 152_804_480          # counted from the graph, see dump_graph.py


def parse(path: Path) -> dict:
    txt = path.read_text(encoding="utf-8", errors="replace")
    out = {"path": path.name, "results": [], "ops": [], "kv": {}}
    for m in re.finditer(r"^(\w+)=(-?[0-9A-Fa-f]+)\s*$", txt, re.M):
        out["kv"].setdefault(m.group(1), m.group(2))
    for m in re.finditer(r"RESULT pattern=(\d+) out=(-?\d+) ms=(\d+)", txt):
        out["results"].append({"pattern": int(m.group(1)),
                               "out_int8": int(m.group(2)),
                               "ms": int(m.group(3))})
    for m in re.finditer(r"in_fnv1a=([0-9A-Fa-f]+)", txt):
        out["ops"].append(m.group(1))
    hashes = [m.group(1) for m in re.finditer(r"in_fnv1a=([0-9A-Fa-f]+)", txt)]
    for r, h in zip(out["results"], hashes):
        r["in_fnv1a"] = h.upper().lstrip("0")
    out["op_us"] = [int(m.group(3)) for m in
                    re.finditer(r"op (\d+) kind=(\d+) us=(\d+)", txt)]
    return out


def main() -> int:
    exp = json.loads((RESULTS / "ondevice_expected.json").read_text(encoding="utf-8"))
    want = {r["pattern"]: r for r in exp["rows"]}
    export = json.loads((RESULTS / "mnv2_export.json").read_text(encoding="utf-8"))

    checks = []

    def check(name, ok, detail):
        checks.append({"name": name, "pass": bool(ok), "detail": detail})
        print(f"  [{'ok  ' if ok else 'FAIL'}] {name}: {detail}")
        return ok

    runs = []
    print("[runs]")
    for label, path, note in RUNS:
        if not path.exists():
            print(f"  (skip {label}: {path.name} absent)")
            continue
        d = parse(path)
        n = len(d["results"])
        ms = [r["ms"] for r in d["results"]]
        runs.append({
            "label": label, "note": note, "file": path.name,
            "n_patterns": n,
            "ms_min": min(ms) if ms else None,
            "ms_max": max(ms) if ms else None,
            "ms_median": sorted(ms)[len(ms) // 2] if ms else None,
            "bench_macs_per_sec": int(d["kv"].get("bench_macs_per_sec", 0)),
            "arena_bytes": int(d["kv"].get("arena_bytes", 0)),
            "weight_file_bytes": int(d["kv"].get("weight_file_bytes", 0)),
            "results": d["results"],
        })
        print(f"  {label:8s} n={n} ms={min(ms) if ms else '-'}..{max(ms) if ms else '-'} "
              f"({note})")

    if not runs:
        print("[FATAL] no run logs found")
        return 2

    final = runs[-1]

    print("\n[gates]")
    # A / B on every run that completed all four patterns
    bad_out, bad_hash, n_cmp = [], [], 0
    for r in runs:
        for res in r["results"]:
            w = want[res["pattern"]]
            n_cmp += 1
            if res["out_int8"] != w["out_int8"]:
                bad_out.append((r["label"], res["pattern"], res["out_int8"],
                                w["out_int8"]))
            if res.get("in_fnv1a") != w["in_fnv1a"].upper().lstrip("0"):
                bad_hash.append((r["label"], res["pattern"],
                                 res.get("in_fnv1a"), w["in_fnv1a"]))
    check("A target output == host BUILTIN_REF output", not bad_out,
          f"{n_cmp} comparisons across {len(runs)} builds"
          + ("" if not bad_out else f"; mismatches {bad_out}"))
    check("B target-computed input hash == host input hash", not bad_hash,
          f"{n_cmp} comparisons"
          + ("" if not bad_hash else f"; mismatches {bad_hash}"))
    check("C arena on target == E7 peak arena",
          final["arena_bytes"] == E7_ARENA_BYTES,
          f"{final['arena_bytes']:,} B vs E7 {E7_ARENA_BYTES:,} B")
    check("D streamed weight file == exported weight blob",
          final["weight_file_bytes"] == export["weights_bin_bytes"],
          f"{final['weight_file_bytes']:,} B vs export "
          f"{export['weights_bin_bytes']:,} B")
    check("E export const bytes == E7 weight bytes",
          export["const_bytes"] == E7_WEIGHT_BYTES,
          f"{export['const_bytes']:,} B")
    check("F host simulation was bit-exact against TFLite",
          bool(export.get("simulation", {}).get("bitexact_vs_tflite")),
          str(export.get("simulation", {}).get("ops_with_deviation", "n/a")))

    all_pass = all(c["pass"] for c in checks)

    ms = final["ms_median"]
    mac_rate = TOTAL_MACS / (ms / 1000.0) if ms else 0.0
    floor_s = TOTAL_MACS / final["bench_macs_per_sec"] if final["bench_macs_per_sec"] else 0.0

    print("\n[latency]")
    print(f"  measured inference        : {ms / 1000:.1f} s "
          f"({mac_rate / 1e6:.2f} M MAC/s effective)")
    print(f"  tight-loop MAC benchmark  : "
          f"{final['bench_macs_per_sec'] / 1e6:.2f} M MAC/s on this build")
    print(f"  arithmetic floor at that rate: {floor_s:.1f} s "
          f"({ms / 1000 / floor_s:.1f}x headroom left in the kernels)")

    report = {
        "experiment": "E8 on-target MobileNetV2 int8 inference",
        "target": "Sony Spresense CXD5602 (Cortex-M4F), MainCore Memory=1536 KB",
        "execution_model": "weights resident in on-board SPI-Flash and streamed "
                           "per output-channel tile; only the activation arena "
                           "is in SRAM",
        "model": {
            "artifact": export["tflite"],
            "quantization": "full-integer int8",
            "input_resolution": 160,
            "const_bytes": export["const_bytes"],
            "arena_bytes": export["arena_bytes"],
            "weights_bin_bytes": export["weights_bin_bytes"],
            "total_macs": TOTAL_MACS,
        },
        "budget": {
            "sram_contiguous_measured_B": 1_337_344,
            "spif_free_measured_B": 4_161_536,
            "arena_B": E7_ARENA_BYTES,
            "note": "E7 priced the weights against SRAM and concluded nothing "
                    "fits; the weights are 1.44x the SRAM budget but 0.54x the "
                    "measured free flash, and the arena is 0.57x the measured "
                    "contiguous SRAM",
        },
        "runs": runs,
        "final_build": final["label"],
        "latency": {
            "median_ms": ms,
            "effective_macs_per_sec": mac_rate,
            "tight_loop_macs_per_sec": final["bench_macs_per_sec"],
            "arithmetic_floor_s": floor_s,
            "kernel_headroom_x": (ms / 1000 / floor_s) if floor_s else None,
            "caveat": "the kernels are portable C reference arithmetic, not "
                      "CMSIS-NN/SIMD; the floor above is what the same board "
                      "reaches in a tight int8 dot-product loop",
        },
        "checks": checks,
        "all_checks_pass": all_pass,
    }
    (RESULTS / "ondevice_report.json").write_text(
        json.dumps(report, indent=2), encoding="utf-8")
    print(f"\n[done] checks_pass={all_pass} -> ondevice_report.json")
    return 0 if all_pass else 4


if __name__ == "__main__":
    raise SystemExit(main())
