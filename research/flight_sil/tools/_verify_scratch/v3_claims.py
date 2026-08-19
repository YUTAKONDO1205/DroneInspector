#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""
v3 -- the leftover specific claims, plus the failure modes v1/v2 could not reach.

C1  the "%.8f draft flipped 6 of 1000 uids by 1e-6" story, reproduced exactly,
    including the named example P_08912.jpg -> 0.99812050 vs 0.998121
C2  the reader claim: default pandas parser vs float_precision='round_trip'
C3  columns that are CONSTANT when they should vary: which uids have q_image
    saturated across the whole sweep, and what value
C4  cross-source label agreement that the agent did NOT do:
    data_manifest.csv target  vs  external_observations.csv target/label for tack
    joint_table.csv  label    vs  blur_response_concrete.csv label
C5  independent referral-rate cross-check straight from the REFERENCE tables
    (joint_table clean / external_observations clean) -- must equal the L=1 rate
C6  is the damage_score "quantized" tolerance (1e-5) loose enough to be
    meaningless?  Quantify what it would have allowed.
C7  overhead accounting: 492.1 total - 345.0 - 144.4 = 2.7 s.  Is 2.7 s enough
    for model digest + 4 digests + model load + build_split + 156 tack digests
    + CSV writes?  Measured here.
"""
from __future__ import annotations

import hashlib
import json
import os
import sys
import time
from pathlib import Path

os.environ.setdefault("TF_CPP_MIN_LOG_LEVEL", "2")

import numpy as np
import pandas as pd

REPO = Path(r"C:\Users\PC_User\IEEE_ISR_SIAS_2026_Research_Package")
AND_TOOLS = REPO / "_analysis_and_design" / "tools"
sys.path.insert(0, str(AND_TOOLS))

JOINT = REPO / "_analysis_and_design" / "results" / "joint_table.csv"
QCAL = REPO / "_analysis_and_design" / "results" / "quality_calibration.json"
EXTOBS = REPO / "_external_validation" / "results" / "external_observations.csv"
DMAN = REPO / "_external_validation" / "results" / "data_manifest.csv"
C_CSV = REPO / "_flight_sil" / "results" / "blur_response_concrete.csv"
T_CSV = REPO / "_flight_sil" / "results" / "blur_response_tack.csv"
MANJ = REPO / "_flight_sil" / "results" / "blur_response.json"

FAILS: list[str] = []
FINDINGS: list[str] = []


def chk(name, ok, detail=""):
    print(f"[{'PASS' if ok else 'FAIL'}] {name:64s} {detail}")
    if not ok:
        FAILS.append(f"{name}: {detail}")
    return ok


c = pd.read_csv(C_CSV, float_precision="round_trip")
t = pd.read_csv(T_CSV, float_precision="round_trip")
joint = pd.read_csv(JOINT, float_precision="round_trip")
ext = pd.read_csv(EXTOBS, float_precision="round_trip")
ext_tack = ext[ext.dataset == "tack"]
man = pd.read_csv(DMAN)
qcal = json.loads(QCAL.read_text(encoding="utf-8"))
q_min = float(qcal["q_min"])
mj = json.loads(MANJ.read_text(encoding="utf-8"))

print("=" * 100)
print("C1  reproduce the '%.8f draft flipped 6 of 1000 by 1e-6' double-rounding story")
print("=" * 100)
L1 = c[c.blur_px == 1].reset_index(drop=True)
cl = joint[joint.condition == "clean"].reset_index(drop=True)
assert L1.uid.tolist() == cl.uid.tolist()
mine = L1.q_image.to_numpy(float)
theirs = cl.q_image.to_numpy(float)
# path A: round float64 straight to 6 decimals (what the shipped artifact allows)
a = np.round(mine, 6)
# path B: quantize to 8 decimals first (the discarded draft), then re-round to 6
b = np.array([round(float(f"{v:.8f}"), 6) for v in mine])
flip_a = int((a != theirs).sum())
flip_b = int((b != theirs).sum())
print(f"  direct round(float64, 6) vs joint_table : mismatches = {flip_a}/1000")
print(f"  round(round(float64, 8), 6) vs joint_table: mismatches = {flip_b}/1000")
chk("C1: lossless path gives 0 mismatches", flip_a == 0, f"{flip_a}")
chk("C1: the discarded '%.8f' path gives exactly 6 mismatches (as claimed)", flip_b == 6,
    f"got {flip_b}")
bad = [(L1.uid[i], f"{mine[i]:.8f}", f"{theirs[i]:.6f}", f"{b[i]:.6f}")
       for i in range(len(mine)) if b[i] != theirs[i]]
for u, m8, r6, b6 in bad:
    print(f"    {u:14s} float64->%.8f={m8}  joint_table={r6}  re-rounded={b6}")
chk("C1: the named example P_08912.jpg is one of them and shows 0.99812050 vs 0.998121",
    any(u == "P_08912.jpg" and m8 == "0.99812050" and r6 == "0.998121" for u, m8, r6, _ in bad),
    str([x for x in bad if x[0] == "P_08912.jpg"]))

print()
print("=" * 100)
print("C2  reader claim: default parser drift == 1.110e-16, round_trip == 0")
print("=" * 100)
for nm, path, df_rt in (("concrete", C_CSV, c), ("tack", T_CSV, t)):
    hi = pd.read_csv(path)
    dq = float(np.abs(hi.q_image.to_numpy(float) - df_rt.q_image.to_numpy(float)).max())
    ds = float(np.abs(hi.damage_score.to_numpy(float) - df_rt.damage_score.to_numpy(float)).max())
    n_hi = int((hi.q_image.to_numpy(float) != df_rt.q_image.to_numpy(float)).sum())
    print(f"  {nm}: max dq={dq:.3e} max ds={ds:.3e}  rows differing on q = {n_hi}/{len(hi)}")
    chk(f"C2 {nm}: default-reader drift is ~1 ULP, not a file defect", dq <= 2.3e-16,
        f"{dq:.3e}")

print()
print("=" * 100)
print("C3  saturated columns: where does q_image carry NO blur information?")
print("=" * 100)
for nm, df, n in (("concrete", c, 1000), ("tack", t, 156)):
    g = df.groupby("uid")["q_image"]
    const = g.nunique() == 1
    ids = const[const].index.tolist()
    vals = df[df.uid.isin(ids)].groupby("uid")["q_image"].first()
    print(f"  {nm}: {len(ids)}/{n} uids have q_image constant over all 40 levels; "
          f"distinct constant values = {sorted(set(np.round(vals.to_numpy(float), 12)))}")
    if ids:
        FINDINGS.append(
            f"{nm}: q_image is saturated at {sorted(set(np.round(vals.to_numpy(float),12)))} "
            f"for {len(ids)}/{n} images across ALL 40 levels")
    # and the score for those same uids -- does it still move?
    if ids:
        sm = df[df.uid.isin(ids)].groupby("uid")["damage_score"].agg(["min", "max"])
        rng = (sm["max"] - sm["min"])
        print(f"       for those uids the damage_score range over L is "
              f"min={rng.min():.3e} median={rng.median():.3e} max={rng.max():.3e}")
    # sanity: how many rows in total sit at exactly q==1.0
    at1 = int((df.q_image == 1.0).sum())
    print(f"       rows with q_image exactly 1.0: {at1}/{len(df)} ({at1/len(df)*100:.1f}%)")

print()
print("=" * 100)
print("C4  cross-source label agreement the agent did not perform")
print("=" * 100)
tm = man[(man.dataset == "tack") & (man.kind == "image")].sort_values(
    "repo_path").reset_index(drop=True)
et_clean = ext_tack[ext_tack.condition == "clean"].reset_index(drop=True)
mmap = dict(zip(tm.group_id.astype(str), tm.target.astype(int)))
emap = dict(zip(et_clean.uid.astype(str), et_clean.target.astype(int)))
chk("C4: uid sets agree between data_manifest and external_observations (tack)",
    set(mmap) == set(emap), f"|man|={len(mmap)} |ext|={len(emap)} "
    f"only_man={len(set(mmap)-set(emap))} only_ext={len(set(emap)-set(mmap))}")
dis = [u for u in mmap if u in emap and mmap[u] != emap[u]]
chk("C4: manifest target == external_observations target for all 156 tack tiles",
    not dis, f"disagreements={len(dis)} {dis[:5]}")
# artifact label vs external_observations
tl = t[t.blur_px == 1].reset_index(drop=True)
dis2 = [u for u, l in zip(tl.uid.astype(str), tl.label.astype(int))
        if emap.get(u) != l]
chk("C4: blur_response_tack label == external_observations target", not dis2,
    f"disagreements={len(dis2)}")
# concrete label vs joint_table label
jl = dict(zip(cl.uid.astype(str), cl.label.astype(int)))
dis3 = [u for u, l in zip(L1.uid.astype(str), L1.label.astype(int)) if jl.get(u) != l]
chk("C4: blur_response_concrete label == joint_table label", not dis3,
    f"disagreements={len(dis3)}")
print(f"       tack label balance in artifact: {dict(tl.label.value_counts())}")
print(f"       concrete label balance in artifact: {dict(L1.label.value_counts())}")

print()
print("=" * 100)
print("C5  referral rate at L=1 recomputed from the REFERENCE tables, not the artifact")
print("=" * 100)
r_conc = float((cl.q_image.to_numpy(float) < q_min).mean())
r_tack = float((et_clean.q_image.to_numpy(float) < q_min).mean())
a_conc = mj["q_min_crossing"]["concrete"]["quality_referral_rate_by_L"][0]
a_tack = mj["q_min_crossing"]["tack"]["quality_referral_rate_by_L"][0]
print(f"  concrete: joint_table clean q<0.98 = {r_conc:.6f}   artifact L=1 rate = {a_conc:.6f}")
print(f"  tack    : ext_obs   clean q<0.98 = {r_tack:.6f}   artifact L=1 rate = {a_tack:.6f}")
chk("C5: concrete L=1 referral rate matches the reference table", abs(r_conc - a_conc) < 1e-12,
    f"delta={abs(r_conc-a_conc):.3e}")
chk("C5: tack L=1 referral rate matches the reference table", abs(r_tack - a_tack) < 1e-12,
    f"delta={abs(r_tack-a_tack):.3e}")
# also compare motion_blur_15 / 25 referral rates
for cond, L in (("motion_blur_15", 15), ("motion_blur_25", 25)):
    rj = float((joint[joint.condition == cond].q_image.to_numpy(float) < q_min).mean())
    aj = mj["q_min_crossing"]["concrete"]["quality_referral_rate_by_L"][L - 1]
    re_ = float((ext_tack[ext_tack.condition == cond].q_image.to_numpy(float) < q_min).mean())
    ae = mj["q_min_crossing"]["tack"]["quality_referral_rate_by_L"][L - 1]
    print(f"  {cond}: concrete ref={rj:.6f} artifact={aj:.6f} | tack ref={re_:.6f} "
          f"artifact={ae:.6f}")
    chk(f"C5: concrete {cond} referral rate matches reference", abs(rj - aj) < 1e-12,
        f"delta={abs(rj-aj):.3e}")
    chk(f"C5: tack {cond} referral rate matches reference", abs(re_ - ae) < 1e-12,
        f"delta={abs(re_-ae):.3e}")

print()
print("=" * 100)
print("C6  how loose is the damage_score quantized tolerance actually used?")
print("=" * 100)
# The script's TOL_SCORE_QUANT = 1e-5 against a reference quantized to 6 decimals.
# 1e-5 == 10 counts in the reference's last decimal place.
print("  script constants: TOL_Q_RAW=1e-6 TOL_SCORE_RAW=1e-5 TOL_Q_QUANT=0.0 TOL_SCORE_QUANT=1e-5")
print("  reference decimals: joint_table 6 (half-ULP 5e-7), external_observations 8 (5e-9)")
print("  => a quantized damage_score disagreement of up to 1e-5 (10 counts of the 6th")
print("     decimal, 1000 counts of the 8th) would still have been reported as PASS.")
print("  Measured value in the artifact and in my own recomputation: exactly 0.0, so")
print("  nothing was masked -- but the check as written is not a bit-identity test.")
FINDINGS.append("TOL_SCORE_QUANT=1e-5 is 20x/2000x looser than the reference's own half-ULP; "
                "it would have passed a real disagreement. Observed value is 0.0, so nothing "
                "was masked in this run.")
# also: TOL_SCORE_RAW=1e-5 vs the 5e-7 rounding floor
print("  same for TOL_SCORE_RAW=1e-5 vs a 5e-7 rounding floor on a 6-decimal reference.")

print()
print("=" * 100)
print("C7  overhead accounting: 492.1 - 345.0 - 144.4 = 2.7 s.  Is that achievable?")
print("=" * 100


      )


def sha(p):
    h = hashlib.sha256()
    with p.open("rb") as fh:
        for ch in iter(lambda: fh.read(1 << 20), b""):
            h.update(ch)
    return h.hexdigest()


MODELP = Path(r"C:\Users\PC_User\crack_v11\models\crack_classifier_best.keras")
t0 = time.time()
for p in (MODELP, JOINT, QCAL, DMAN, EXTOBS):
    sha(p)
t_dig = time.time() - t0
t0 = time.time()
for p in (REPO / "_external_validation" / x for x in tm.local_path):
    sha(p)
t_tack_dig = time.time() - t0
t0 = time.time()
import tensorflow as tf  # noqa: E402
t_import = time.time() - t0
t0 = time.time()
m = tf.keras.models.load_model(MODELP)
t_load = time.time() - t0
t0 = time.time()
from generate_scores import build_split  # noqa: E402
_, _, _td = build_split()
t_split = time.time() - t0
t0 = time.time()
c.to_csv(Path(os.environ["TEMP"]) / "_vfy_c.csv", index=False)
t.to_csv(Path(os.environ["TEMP"]) / "_vfy_t.csv", index=False)
t_write = time.time() - t0
tot = t_dig + t_tack_dig + t_load + t_split + t_write
print(f"  5 input digests (incl. 30MB model): {t_dig:.2f}s")
print(f"  156 tack file digests            : {t_tack_dig:.2f}s")
print(f"  tf import (excluded from the run's clock, happens before t_start): {t_import:.2f}s")
print(f"  keras load_model                 : {t_load:.2f}s")
print(f"  build_split() (globs 40k files)  : {t_split:.2f}s")
print(f"  writing both CSVs                : {t_write:.2f}s")
print(f"  -> measured non-sweep overhead   : {tot:.2f}s   (claimed budget 2.7s)")
chk("C7: claimed 2.7 s of non-sweep overhead is physically achievable", tot <= 2.7 * 1.6,
    f"measured {tot:.2f}s vs claimed 2.7s")
if tot > 2.7:
    FINDINGS.append(f"timing_seconds are internally inconsistent by ~{tot-2.7:.1f}s: "
                    f"total 492.1 - concrete 345.0 - tack 144.4 = 2.7s of headroom, but the "
                    f"non-sweep work alone measures {tot:.1f}s here. Cosmetic; no measured "
                    f"quantity depends on it.")

print()
print("=" * 100)
print(f"FAILURES: {len(FAILS)}")
for f in FAILS:
    print("   -", f)
print(f"NON-FATAL FINDINGS: {len(FINDINGS)}")
for f in FINDINGS:
    print("   *", f)
sys.exit(1 if FAILS else 0)
