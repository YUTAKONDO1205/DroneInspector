#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""Second pass: independently re-verify the 36 conflict-only literal citations
that the builder counts toward line_citations_verified=114, plus every narrative
provenance claim the report makes, by printing the actual cited lines."""
import os
import re
import sys

ROOT = r"C:\Users\PC_User\IEEE_ISR_SIAS_2026_Research_Package"
D = os.path.join(ROOT, r"_supplementary\drone_deployment")
F = {"00": "00_README.md", "01": "01_power_and_energy_budget.md",
     "02": "02_aerodynamics_and_confined_flight.md",
     "03": "03_control_and_reobservation_loop_design.md",
     "04": "04_electrical_architecture_and_schematics.md",
     "05": "05_cyber_physical_integration.md"}
L = {k: open(os.path.join(D, v), encoding="utf-8").read().split("\n") for k, v in F.items()}

# ---- the 36 conflict-only citations, retyped by hand from the builder source
EXTRA = [
    ("04", 184, "`t_exp = 5 ms [ASSUMED]`"),
    ("02", 68, "| `01` \u00a74 | `t_re` | 4.7 s |"),
    ("02", 525, "| **Total `t_reobs`** | sum | **2.917 s** |"),
    ("02", 514, "= 1.730 m s\u207b\u00b2` `[DERIVED]`"),
    ("02", 518, "`[ASSUMED]` 0.15 s (gate + classifier + supervisor)"),
    ("02", 524, "| Strobe + expose + read `t_cap` | `[ASSUMED]`"),
    ("02", 552, "| **2.638** |"),
    ("02", 554, "| **4.369** |"),
    ("02", 296, "A 0.5 m camera standoff `[ASSUMED]` in a 1.5 m bore"),
    ("03", 429, "`v_res = v_1 e^{\u22121.5/0.30} = 0.300 \u00d7 e^{\u22125} = 2.02 mm/s`"),
    ("03", 430, "The three numbers are"),
    ("02", 542, "`N_max = 2` `[PAPER]`"),
    ("02", 33, "`m_min = 0.298584`"),
    ("03", 156, "`N_max = 2` re-observations"),
    ("03", 833, "`V_ref = 10.142954` and `C_ref = 0.019228` `[SIB]`"),
    ("02", 75, "genuine unreconciled conflict"),
    ("05", 151, "Geometry `1280 \u00d7 720 px` `[DATASHEET]`"),
    ("05", 153, "1280 \u00d7 800 active array"),
    ("04", 107, "1280\u00d7800 global-shutter part of the onsemi AR0144 class"),
    ("00", 274, "Says \"sibling \u00a77 of `02_\u2026` gets the same 6.00 mm"),
    ("00", 244, "the abstract contains no GSD at all"),
    ("01", 501, "GSD 0.5 mm\u00b7px\u207b\u00b9 `[PAPER]`"),
    ("02", 55, "`03` \u00a73 derives 0.625 / **2.203** / 3.125 mm px\u207b\u00b9 and adopts 2.203"),
    ("02", 56, "**Harmonised \u2014 this section yields.**"),
    ("02", 57, "**Disclose, never harmonise.**"),
    ("02", 58, "This section invented a third number where a sibling derived one"),
    ("02", 61, "cross-file transcription error in the sibling"),
    ("02", 62, "it is a real tension, not a rounding difference"),
    ("02", 621, "`V\u00b7t_exp = 0.6 \u00d7 0.005 = 3.00 mm = 6.0 px`"),
    ("02", 684, "Incompatible with the sibling that owns the settle"),
    ("03", 220, "`v\u00b7t_exp = 6.00 mm` `[DERIVED]`"),
    ("03", 221, "gets the same 6.00 mm at a different assumed GSD"),
    ("03", 412, "Fixed: `a_dec = a_acc = 1.0 m/s\u00b2`"),
    ("03", 451, "= 5.76120 s"),
    ("03", 452, "baseline over the same ground = d_b/v = 0.572094/0.600"),
    ("03", 452, "= 0.95349 s"),
]
print("=" * 78)
print("36 CONFLICT-ONLY CITATIONS (114 = 78 params + 36 of these)")
print("=" * 78)
nbad = 0
for k, n, lit in EXTRA:
    ok = 1 <= n <= len(L[k]) and lit in L[k][n - 1]
    if not ok:
        nbad += 1
    print("%s %s:%d  %r" % ("OK  " if ok else "BAD ", k, n, lit))
    if not ok:
        print("      actual line: %r" % (L[k][n - 1] if 1 <= n <= len(L[k]) else "<oob>"))
print("bad:", nbad, "of", len(EXTRA))

RANGES = [
    ("03", 20, 24, "the study's own tagging rule (report cites 03:22)"),
    ("03", 3, 12, "provenance banner quoted in provenance_rule"),
    ("01", 145, 149, "report claims 01:147 is LED optical-drive power"),
    ("01", 368, 372, "report claims 01:370 is the real v envelope"),
    ("05", 283, 287, "report claims 05:285 mis-cites 01:147"),
    ("03", 288, 304, "kinematic block v_1/t_dec/t_settle/x_stop/t_acc/x_acc"),
    ("03", 310, 322, "t_cap / t_q"),
    ("03", 326, 337, "DATASHEET anchors + version pinning admission"),
    ("03", 366, 372, "cycle table T_obs / M / T_reobs"),
    ("03", 449, 457, "back-up variant operands"),
    ("03", 652, 656, "f_p,max line that carries tau"),
    ("03", 740, 746, "settle gate table"),
    ("03", 831, 835, "Eq.(1) reference values"),
    ("03", 197, 215, "GSD table + settle gates"),
    ("03", 205, 227, "blur / smear block"),
    ("02", 53, 63, "sec.0 reconciliation entries"),
    ("02", 73, 78, "the 01-vs-02 status disagreement"),
    ("00", 272, 277, "00's record of the 6.00 mm error and the status disagreement"),
    ("02", 373, 389, "blockage / return-flow block"),
]
for k, a, b, why in RANGES:
    print()
    print("---- %s:%d-%d  (%s)" % (k, a, b, why))
    for n in range(a, b + 1):
        print("%5d | %s" % (n, L[k][n - 1]))

print()
print("=" * 78)
print("IS tau_v REALLY UNTAGGED?  every 03 line mentioning tau_v / 0.30 s loop const")
print("=" * 78)
pat = re.compile(r"(tau_v|\u03c4_v|\u03c4\u1d65)")
for k in ("01", "02", "03", "04", "05"):
    for i, t in enumerate(L[k], 1):
        if pat.search(t):
            tags = re.findall(r"\[(ASSUMED|DERIVED|DATASHEET|SIB|LIT|PAPER)\]", t)
            print("%s:%-4d tags=%-12s %s" % (k, i, ",".join(tags) or "-", t.strip()[:150]))

print()
print("=" * 78)
print("[LIT]-TAGGED LINES IN THE STUDY (is 'zero [LIT]' a fact or a selection?)")
print("=" * 78)
for k in ("00", "01", "02", "03", "04", "05"):
    for i, t in enumerate(L[k], 1):
        if "[LIT]" in t:
            print("%s:%-4d %s" % (k, i, t.strip()[:170]))

print()
print("=" * 78)
print("DOES ANY FILE DISCLOSE THE t_cap OR SENSOR-ROW CONFLICT? (negative claim)")
print("=" * 78)
for k in ("00", "01", "02", "03", "04", "05"):
    for i, t in enumerate(L[k], 1):
        low = t.lower()
        if "t_cap" in low:
            print("t_cap  %s:%-4d %s" % (k, i, t.strip()[:150]))
print("-" * 40)
for k in ("00", "02", "03"):
    for i, t in enumerate(L[k], 1):
        if ("720" in t and ("800" in t or "row" in t.lower())) or "windowed" in t.lower():
            print("rows   %s:%-4d %s" % (k, i, t.strip()[:150]))
sys.exit(1 if nbad else 0)
