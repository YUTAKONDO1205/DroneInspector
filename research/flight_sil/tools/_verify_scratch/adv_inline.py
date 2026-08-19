#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""Third pass: do the ledger's *prose* citations say what the ledger claims?

The builder and the shipped auditor only read-back `source` / `tag_source` and
conflict `sources`. Everything asserted inside `note` and
`resolution_for_simulation` prose is unverified by both. This script checks a
hand-picked set of the load-bearing prose claims by looking for the claimed
number (or literal) on the cited line or line span.
"""
import io
import os
import re
import sys
import unicodedata

D = r"C:\Users\PC_User\IEEE_ISR_SIAS_2026_Research_Package\_supplementary\drone_deployment"
F = {"00": "00_README.md", "01": "01_power_and_energy_budget.md",
     "02": "02_aerodynamics_and_confined_flight.md",
     "03": "03_control_and_reobservation_loop_design.md",
     "04": "04_electrical_architecture_and_schematics.md",
     "05": "05_cyber_physical_integration.md"}
L = {k: io.open(os.path.join(D, v), encoding="utf-8").read().split("\n") for k, v in F.items()}

SUP = {"⁰": "0", "¹": "1", "²": "2", "³": "3", "⁴": "4", "⁵": "5", "⁶": "6",
       "⁷": "7", "⁸": "8", "⁹": "9", "⁻": "-"}


def norm(s):
    s = unicodedata.normalize("NFKC", s)
    for a, b in SUP.items():
        s = s.replace(a, b)
    return (s.replace("\u00d7", "x").replace("\u2212", "-").replace("\u2013", "-")
             .replace("\u00b7", ".").replace("\u2009", " ").replace("\u00a0", " "))


# (which parameter's note, file, line-span, literal we expect to find there)
CLAIMS = [
    ("v_nom", "03", (409, 409), "v in [0.3, 1.0]"),
    ("v_nom", "02", (512, 512), "0.6"),
    ("v_nom", "03", (752, 752), "0.600"),
    ("v_nom", "03", (662, 662), "0.316"),
    ("a_dec", "03", (251, 251), "5.82"),
    ("a_dec", "02", (514, 514), "1.730"),
    ("a_dec", "03", (796, 796), "+30.4"),
    ("a_acc", "03", (412, 412), "a_dec = a_acc = 1.0"),
    ("a_acc", "03", (306, 306), "re-acceler"),
    ("tau_v", "03", (410, 410), "[0.2, 0.5]"),
    ("tau_v", "03", (798, 798), "0.20 / 0.50"),
    ("tau_v", "03", (743, 743), "5 "),
    ("v_res", "03", (214, 215), "0.03125"),
    ("v_res", "03", (215, 215), "0.15625"),
    ("v_res", "03", (271, 277), "2.72"),
    ("v_res", "03", (742, 742), "0.110"),
    ("omega_res", "03", (400, 400), "0.147"),
    ("t_settle", "03", (429, 429), "2.02 mm/s"),
    ("t_settle", "02", (523, 523), "1.5"),
    ("t_settle", "03", (741, 746), "settle_timeout"),
    ("t_exp", "03", (243, 243), "conservative choice"),
    ("t_exp", "03", (797, 797), "-10.8"),
    ("t_read", "03", (184, 185), "12.0 mm"),
    ("t_read", "04", (614, 614), "28.1 ms"),
    ("t_fmt", "03", (74, 74), "5.0"),
    ("t_q", "03", (320, 320), "1.9-9.7 ms"),
    ("t_q", "03", (322, 322), "1.93 ms"),
    ("t_illum", "03", (373, 374), "0.05"),
    ("t_inf_M7", "03", (355, 356), "570.5"),
    ("t_inf_M7", "03", (350, 350), "43.17"),
    ("t_inf_M7", "03", (844, 847), "160"),
    ("t_inf_NPU", "03", (355, 357), "49"),
    ("t_inf_NPU", "03", (352, 352), "10.48"),
    ("tau_M7", "03", (88, 88), "317"),
    ("tau_M7", "03", (688, 688), "4.1"),
    ("tau_M7", "03", (367, 367), "0.6336"),
    ("tau_NPU", "03", (87, 87), "28.7"),
    ("M", "03", (379, 382), "rest"),
    ("T_reobs_1_M7", "03", (424, 424), "3.48"),
    ("T_reobs_2_M7", "03", (508, 510), "12.906"),
    ("GSD", "03", (189, 189), "unresolved"),
    ("GSD", "03", (819, 831), "81.6"),
    ("GSD", "03", (819, 831), "19.9"),
    ("GSD", "03", (794, 794), "+29.1"),
    ("GSD_160", "03", (794, 794), "5.9"),
    ("GSD_alt_02", "01", (501, 505), "[PAPER]"),
    ("GSD_alt_02", "00", (244, 244), "no GSD at all"),
    ("d_s", "03", (163, 165), "0.5 m"),
    ("d_s", "03", (167, 167), "0.50"),
    ("d_s", "02", (294, 306), "6 mm"),
    ("sensor_px", "03", (172, 173), "datasheet"),
    ("d_b_M7", "03", (758, 763), "5.7 mm"),
    ("t_back_M7", "03", (737, 737), "3.874"),
    ("T_reobs_back_R1_M7", "03", (459, 459), "3.40"),
    ("T_reobs_back_R1_M7", "03", (462, 463), "corner"),
    ("D_bore", "02", (382, 384), "3.0"),
    ("D_bore", "02", (337, 337), "1.012"),
    ("D_bore", "02", (334, 345), "3.0 m"),
    ("sigma_rotor_D1p5", "02", (417, 431), "Upfal"),
    ("u_ret_D1p5", "02", (392, 399), "3.1"),
    ("u_ret_D1p5", "02", (500, 503), "fountain"),
    ("u_ret_D1p5", "03", (272, 272), "0.30"),
    ("u_ret_D3p0", "02", (404, 404), "1/D"),
    ("v_jit", "02", (684, 684), "5"),
    ("omega_star", "02", (645, 645), "0.73"),
    ("omega_star", "02", (634, 636), "GSD"),
    ("omega_star", "02", (642, 648), "number"),
    ("omega_star_ds0p5", "02", (637, 637), "more demanding"),
    ("omega_pass", "03", (218, 219), "entire point of stopping"),
    ("Delta", "03", (469, 469), "75"),
    ("Delta", "03", (811, 811), "87.5"),
    ("Delta", "03", (666, 668), "0.380"),
    ("t_settle_max", "03", (744, 746), "captures anyway"),
    ("standoff_err_gate", "03", (752, 753), "0.05"),
    ("v_eg", "03", (756, 756), "100 s from 100 m"),
    ("N_max", "03", (813, 813), "4.168"),
    ("m_min", "02", (32, 34), "0.298584"),
    ("t_exp_photon_min", "03", (236, 236), "5000"),
    ("t_exp_photon_min", "03", (242, 242), "1.57"),
    ("t_exp_max_2px_01", "01", (501, 505), "PAPER"),
    ("q_min", "03", (153, 153), "0.98"),
]
print("=" * 96)
print("PROSE (note/resolution) CITATIONS -- neither the builder nor the shipped auditor checks these")
print("=" * 96)
bad = []
for who, k, (a, b), lit in CLAIMS:
    span = "\n".join(L[k][a - 1:b])
    ok = lit in span or norm(lit) in norm(span)
    if not ok:
        bad.append((who, "%s:%d%s" % (k, a, "" if a == b else "-%d" % b), lit))
    print("%-4s %-20s %s:%-9s %r" % ("OK" if ok else "BAD", who, k,
                                     ("%d" % a) if a == b else "%d-%d" % (a, b), lit))
print()
print("prose citations checked: %d | not found on the cited line(s): %d" % (len(CLAIMS), len(bad)))
for b in bad:
    print("   BAD PROSE CITATION:", b)

print()
print("=" * 96)
print("CODE CITATIONS the ledger makes (the builder never reads these files back)")
print("=" * 96)
MAT = r"C:\Users\PC_User\IEEE_ISR_SIAS_2026_Research_Package\matlab\runSimulinkFaultCampaign.m"
ml = io.open(MAT, encoding="utf-8", errors="replace").read().split("\n")
print("runSimulinkFaultCampaign.m has %d lines" % len(ml))
for n in (219, 220, 221, 222, 223, 224):
    print("  %d | %s" % (n, ml[n - 1].strip()))
for lit in ('"qMin",0.98', '"NMax",uint16(2)'):
    hits = [i + 1 for i, t in enumerate(ml) if lit in t]
    print('  literal %-18s occurs at line(s) %s -- ledger/study cite :224' % (lit, hits))
    if 224 not in hits:
        bad.append(("q_min/N_max note", "runSimulinkFaultCampaign.m:224", lit))
MIL = r"C:\Users\PC_User\IEEE_ISR_SIAS_2026_Research_Package\matlab\buildInspectionMIL.m"
bl = io.open(MIL, encoding="utf-8", errors="replace").read().split("\n")
for n in (33, 34):
    print("  buildInspectionMIL.m %d | %s" % (n, bl[n - 1].strip()))
print()
print("TOTAL bad citations found by this pass:", len(bad))
sys.exit(0)
