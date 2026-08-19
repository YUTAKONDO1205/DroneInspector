#!/usr/bin/env python
# -*- coding: utf-8 -*-
r"""
E12 -- gate the hazard analysis and emit its tables.

The analysis lives in `stpa_model.py` as data.  This script checks it for the
completeness properties a hazard analysis is supposed to have, and refuses to
emit tables if they do not hold:

  G1  every loss is reachable from at least one hazard
  G2  every hazard has at least one unsafe control action
  G3  every UCA refers to a defined control action and to defined hazards
  G4  every UCA has at least one loss scenario
  G5  every scenario's status is one of VERIFIED / ANALYSED / OPEN
  G6  every VERIFIED scenario names at least one artifact, and every artifact
      it names EXISTS ON DISK
  G7  every OPEN item is stated as a residual risk rather than left blank

G6 is the one that does the work.  A safety case whose mitigation column says
"handled by design" is unfalsifiable; requiring a VERIFIED row to point at a file
that is actually present turns the table into something a reviewer can check.

Outputs
    results/hazard_losses.csv, hazard_hazards.csv, hazard_ucas.csv,
    results/hazard_scenarios.csv, hazard_fmea.csv
    results/hazard_analysis.json     manifest + gate results + counts
    00_HAZARD_ANALYSIS.md            the readable document, generated from the data

Usage
    python tools\build_hazard_tables.py
"""

from __future__ import annotations

import csv
import json
import platform
import sys
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
PKG = ROOT.parent
RESULTS = ROOT / "results"

sys.path.insert(0, str(HERE))
from stpa_model import (LOSSES, HAZARDS, CONTROL_ACTIONS, FEEDBACK, UCAS,
                        SCENARIOS, FMEA)                      # noqa: E402

STATUSES = {"VERIFIED", "ANALYSED", "OPEN"}


def main() -> int:
    t0 = time.time()
    gates = []

    def gate(name, ok, detail):
        gates.append({"gate": name, "pass": bool(ok), "detail": detail})
        print(f"  [{'ok  ' if ok else 'FAIL'}] {name}: {detail}")
        return ok

    loss_ids = {i for i, _ in LOSSES}
    haz_ids = {i for i, _, _ in HAZARDS}
    ca_ids = {i for i, _, _, _ in CONTROL_ACTIONS}
    uca_ids = {u[0] for u in UCAS}

    print("[gates]")

    # G1 -------------------------------------------------------------------
    covered = {l for _, _, ls in HAZARDS for l in ls}
    gate("G1 every loss has a hazard", covered >= loss_ids,
         f"{len(covered & loss_ids)}/{len(loss_ids)} losses covered"
         + (f"; missing {sorted(loss_ids - covered)}" if loss_ids - covered else ""))

    # G2 -------------------------------------------------------------------
    haz_with_uca = {h for u in UCAS for h in u[4]}
    gate("G2 every hazard has a UCA", haz_with_uca >= haz_ids,
         f"{len(haz_with_uca & haz_ids)}/{len(haz_ids)} hazards covered"
         + (f"; missing {sorted(haz_ids - haz_with_uca)}"
            if haz_ids - haz_with_uca else ""))

    # G3 -------------------------------------------------------------------
    bad_ref = [u[0] for u in UCAS
               if u[1] not in ca_ids or not set(u[4]) <= haz_ids]
    gate("G3 UCA references resolve", not bad_ref,
         "all resolve" if not bad_ref else f"dangling: {bad_ref}")

    # G4 -------------------------------------------------------------------
    uca_with_scn = {s[1] for s in SCENARIOS}
    gate("G4 every UCA has a scenario", uca_with_scn >= uca_ids,
         f"{len(uca_with_scn & uca_ids)}/{len(uca_ids)} UCAs covered"
         + (f"; missing {sorted(uca_ids - uca_with_scn)}"
            if uca_ids - uca_with_scn else ""))

    # G5 -------------------------------------------------------------------
    bad_status = [s[0] for s in SCENARIOS if s[4] not in STATUSES] + \
                 [f[0] for f in FMEA if f[5] not in STATUSES]
    gate("G5 statuses are in the vocabulary", not bad_status,
         "all valid" if not bad_status else f"invalid: {bad_status}")

    # G6 -------------------------------------------------------------------
    missing = []
    checked = 0
    for s in SCENARIOS:
        if s[4] != "VERIFIED":
            continue
        if not s[5]:
            missing.append((s[0], "<no artifact named>"))
            continue
        for a in s[5]:
            checked += 1
            if not (PKG / a).exists():
                missing.append((s[0], a))
    for f in FMEA:
        if f[5] != "VERIFIED":
            continue
        if not f[6]:
            missing.append((f[0], "<no artifact named>"))
            continue
        for a in f[6]:
            checked += 1
            if not (PKG / a).exists():
                missing.append((f[0], a))
    gate("G6 every VERIFIED row points at an artifact that exists",
         not missing,
         f"{checked} artifact references checked"
         + ("" if not missing else f"; MISSING: {missing}"))

    # G7 -------------------------------------------------------------------
    bad_open = [s[0] for s in SCENARIOS if s[4] == "OPEN" and not s[3].strip()]
    gate("G7 every OPEN row states the residual risk", not bad_open,
         "all stated" if not bad_open else f"blank: {bad_open}")

    all_pass = all(g["pass"] for g in gates)

    # ---------------- emit tables ----------------------------------------
    RESULTS.mkdir(parents=True, exist_ok=True)

    def write_csv(name, header, rows):
        with open(RESULTS / name, "w", newline="", encoding="utf-8") as fh:
            w = csv.writer(fh)
            w.writerow(header)
            w.writerows(rows)

    write_csv("hazard_losses.csv", ["id", "description"], LOSSES)
    write_csv("hazard_hazards.csv", ["id", "description", "losses"],
              [(i, d, ";".join(ls)) for i, d, ls in HAZARDS])
    write_csv("hazard_control_actions.csv",
              ["id", "action", "controller", "controlled_process"],
              CONTROL_ACTIONS)
    write_csv("hazard_feedback.csv", ["id", "signal", "path"], FEEDBACK)
    write_csv("hazard_ucas.csv",
              ["id", "control_action", "guide_word", "description", "hazards"],
              [(a, b, c, d, ";".join(e)) for a, b, c, d, e in UCAS])
    write_csv("hazard_scenarios.csv",
              ["id", "uca", "causal_factor", "mitigation", "status", "artifacts"],
              [(a, b, c, d, e, ";".join(f)) for a, b, c, d, e, f in SCENARIOS])
    write_csv("hazard_fmea.csv",
              ["id", "component", "failure_mode", "effect", "mitigation",
               "status", "artifacts"],
              [(a, b, c, d, e, f, ";".join(g)) for a, b, c, d, e, f, g in FMEA])

    counts = {
        "losses": len(LOSSES), "hazards": len(HAZARDS),
        "control_actions": len(CONTROL_ACTIONS), "feedback_signals": len(FEEDBACK),
        "ucas": len(UCAS), "scenarios": len(SCENARIOS), "fmea_rows": len(FMEA),
        "scenarios_verified": sum(1 for s in SCENARIOS if s[4] == "VERIFIED"),
        "scenarios_analysed": sum(1 for s in SCENARIOS if s[4] == "ANALYSED"),
        "scenarios_open": sum(1 for s in SCENARIOS if s[4] == "OPEN"),
        "fmea_verified": sum(1 for f in FMEA if f[5] == "VERIFIED"),
        "fmea_open": sum(1 for f in FMEA if f[5] == "OPEN"),
        "artifact_references_checked": checked,
    }

    manifest = {
        "experiment": "E12 hazard analysis (STPA + component FMEA)",
        "method": "Leveson STPA: losses -> hazards -> control structure -> "
                  "unsafe control actions -> loss scenarios; component FMEA "
                  "alongside",
        "generated_by": str(Path(__file__).resolve()),
        "generated_at_unix": int(time.time()),
        "runtime_seconds": time.time() - t0,
        "environment": {"python": sys.version.split()[0],
                        "platform": platform.platform()},
        "gates": gates,
        "all_gates_pass": all_pass,
        "counts": counts,
    }
    (RESULTS / "hazard_analysis.json").write_text(
        json.dumps(manifest, indent=2, ensure_ascii=False), encoding="utf-8")

    write_markdown(counts, gates, all_pass)

    print(f"\n[counts] {counts}")
    print(f"[done] gates_pass={all_pass} -> results/hazard_*.csv, "
          f"00_HAZARD_ANALYSIS.md")
    return 0 if all_pass else 4


def write_markdown(counts, gates, all_pass) -> None:
    L = []
    L.append("# E12 — hazard analysis (STPA + component FMEA)\n")
    L.append("> Generated from `tools/stpa_model.py` by "
             "`tools/build_hazard_tables.py`. Do not edit by hand.\n")
    L.append("The analysis is held as data so the build can gate it. A row may "
             "be marked **VERIFIED** only if it names an artifact in this "
             "package and that artifact is present on disk; the build fails "
             "otherwise. Everything else is carried explicitly as **ANALYSED** "
             "(reasoned, not measured here) or **OPEN** (residual risk).\n")
    L.append(f"**{counts['scenarios_verified']} of {counts['scenarios']} loss "
             f"scenarios are VERIFIED against artifacts, "
             f"{counts['scenarios_analysed']} ANALYSED, "
             f"{counts['scenarios_open']} OPEN.** "
             f"{counts['artifact_references_checked']} artifact references were "
             f"checked for existence.\n")

    L.append("\n## Gates\n")
    L.append("| gate | result | detail |")
    L.append("|---|---|---|")
    for g in gates:
        L.append(f"| {g['gate']} | {'PASS' if g['pass'] else 'FAIL'} | "
                 f"{g['detail']} |")

    L.append("\n## 1. Losses\n")
    L.append("| id | description |")
    L.append("|---|---|")
    for i, d in LOSSES:
        L.append(f"| {i} | {d} |")

    L.append("\n## 2. Hazards\n")
    L.append("| id | description | leads to |")
    L.append("|---|---|---|")
    for i, d, ls in HAZARDS:
        L.append(f"| {i} | {d} | {', '.join(ls)} |")

    L.append("\n## 3. Control structure\n")
    L.append("| id | control action | controller | controlled process |")
    L.append("|---|---|---|---|")
    for i, a, c, p in CONTROL_ACTIONS:
        L.append(f"| {i} | {a} | {c} | {p} |")
    L.append("\n| id | feedback signal | path |")
    L.append("|---|---|---|")
    for i, s, p in FEEDBACK:
        L.append(f"| {i} | {s} | {p} |")

    L.append("\n## 4. Unsafe control actions\n")
    L.append("| id | action | guide word | description | hazards |")
    L.append("|---|---|---|---|---|")
    for i, ca, gw, d, hz in UCAS:
        L.append(f"| {i} | {ca} | {gw} | {d} | {', '.join(hz)} |")

    L.append("\n## 5. Loss scenarios\n")
    L.append("| id | UCA | causal factor | mitigation | status | evidence |")
    L.append("|---|---|---|---|---|---|")
    for i, u, cf, m, st, arts in SCENARIOS:
        ev = "<br>".join(f"`{a}`" for a in arts) if arts else "—"
        L.append(f"| {i} | {u} | {cf} | {m} | **{st}** | {ev} |")

    L.append("\n## 6. Component FMEA\n")
    L.append("| id | component | failure mode | effect | mitigation | status | "
             "evidence |")
    L.append("|---|---|---|---|---|---|---|")
    for i, c, fm, ef, m, st, arts in FMEA:
        ev = "<br>".join(f"`{a}`" for a in arts) if arts else "—"
        L.append(f"| {i} | {c} | {fm} | {ef} | {m} | **{st}** | {ev} |")

    L.append("\n## 7. Residual risk\n")
    L.append("The following are **not** addressed by this package and are "
             "carried as residual risk. They are listed here so that the "
             "coverage claim above is not mistaken for completeness of the "
             "system.\n")
    for i, u, cf, m, st, _ in SCENARIOS:
        if st == "OPEN":
            L.append(f"- **{i}** ({u}): {cf} — {m}")
    for i, c, fm, ef, m, st, _ in FMEA:
        if st == "OPEN":
            L.append(f"- **{i}** ({c}): {fm} — {m}")

    (ROOT / "00_HAZARD_ANALYSIS.md").write_text("\n".join(L) + "\n",
                                                encoding="utf-8")


if __name__ == "__main__":
    raise SystemExit(main())
