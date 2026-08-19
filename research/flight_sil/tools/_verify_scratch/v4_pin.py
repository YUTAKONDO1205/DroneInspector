#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""
v4 -- pin down the two loose ends.

P1  the "'%.8f' draft flipped 6/1000 uids by exactly 1e-6" claim.  Enumerate the
    double-rounding flips for EVERY one of the six mandated comparisons, under
    both np.round (what agree() uses) and python round, so the number 6 either
    appears somewhere or it does not.
P2  the saturated q_image values: split the constant-over-L uids by value and
    explain 0.001 (= (1e-9)^(1/3), the eps floor of a fully clipped exposure term).
"""
from __future__ import annotations

import json
import sys
from pathlib import Path

import numpy as np
import pandas as pd

REPO = Path(r"C:\Users\PC_User\IEEE_ISR_SIAS_2026_Research_Package")
JOINT = REPO / "_analysis_and_design" / "results" / "joint_table.csv"
EXTOBS = REPO / "_external_validation" / "results" / "external_observations.csv"
C_CSV = REPO / "_flight_sil" / "results" / "blur_response_concrete.csv"
T_CSV = REPO / "_flight_sil" / "results" / "blur_response_tack.csv"

c = pd.read_csv(C_CSV, float_precision="round_trip")
t = pd.read_csv(T_CSV, float_precision="round_trip")
joint = pd.read_csv(JOINT, float_precision="round_trip")
ext_tack = pd.read_csv(EXTOBS, float_precision="round_trip")
ext_tack = ext_tack[ext_tack.dataset == "tack"]

LEVEL_TO_COND = {1: "clean", 15: "motion_blur_15", 25: "motion_blur_25"}

print("=" * 100)
print("P1  double-rounding flips under a '%.8f' draft, per comparison")
print("=" * 100)
total_np = 0
total_py = 0
uid_union: set[str] = set()
for corridor, surf, ref, dec in (("concrete", c, joint, 6), ("tack", t, ext_tack, 8)):
    for L, cond in LEVEL_TO_COND.items():
        mine_blk = surf[surf.blur_px == L].reset_index(drop=True)
        ref_blk = ref[ref.condition == cond].reset_index(drop=True)
        assert mine_blk.uid.tolist() == ref_blk.uid.tolist()
        for metric in ("q_image", "damage_score"):
            m = mine_blk[metric].to_numpy(float)
            r = ref_blk[metric].to_numpy(float)
            # lossless path (what shipped)
            direct = int((np.round(m, dec) != r).sum())
            # the discarded draft: write %.8f, read back, then round to `dec`
            m8 = np.array([float(f"{v:.8f}") for v in m])
            drafted_np = int((np.round(m8, dec) != r).sum())
            drafted_py = int((np.array([round(v, dec) for v in m8]) != r).sum())
            if drafted_np:
                flips = [mine_blk.uid[i] for i in range(len(m))
                         if np.round(m8[i], dec) != r[i]]
                if corridor == "concrete":
                    uid_union.update(flips)
            if corridor == "concrete":
                total_np += drafted_np
                total_py += drafted_py
            print(f"  {corridor:8s} L={L:2d} {metric:12s} dec={dec}: shipped_flips={direct}  "
                  f"'%.8f'-draft flips np.round={drafted_np} pyround={drafted_py}")
print(f"\n  concrete total '%.8f'-draft flips over the 6 concrete comparisons: "
      f"np.round={total_np} pyround={total_py}")
print(f"  distinct concrete uids involved: {len(uid_union)} -> {sorted(uid_union)}")
print(f"  ('6 of 1000 uids' is reproducible only as this union count: {len(uid_union)})")

print()
print("=" * 100)
print("P2  saturated q_image: value breakdown and mechanism")
print("=" * 100)
eps_floor = (1e-9) ** (1.0 / 3.0)
print(f"  (1e-9)^(1/3) = {eps_floor!r}  <- q when one factor is floored at eps")
for nm, df, n in (("concrete", c, 1000), ("tack", t, 156)):
    g = df.groupby("uid")["q_image"]
    const_ids = g.nunique()[g.nunique() == 1].index.tolist()
    vals = df[df.uid.isin(const_ids)].groupby("uid")["q_image"].first()
    vc = pd.Series(vals.to_numpy(float)).value_counts()
    print(f"  {nm}: {len(const_ids)}/{n} uids constant over all 40 L; value counts:")
    for v, k in vc.items():
        print(f"      q_image == {v!r}  for {k} uids"
              + ("   <- eps floor: exposure term fully clipped, q insensitive to blur"
                 if abs(v - eps_floor) < 1e-15 else
                 "   <- saturated ceiling: lap_var>=L_ref and contrast>=C_ref at every L"))
    # how many rows overall sit at the eps floor
    at_eps = int((np.abs(df.q_image.to_numpy(float) - eps_floor) < 1e-15).sum())
    print(f"      rows at the eps floor anywhere in the sweep: {at_eps}/{len(df)} "
          f"({at_eps/len(df)*100:.2f}%)")
    at_one = int((df.q_image.to_numpy(float) == 1.0).sum())
    print(f"      rows at exactly 1.0: {at_one}/{len(df)} ({at_one/len(df)*100:.2f}%)")

print()
print("=" * 100)
print("P3  median damage_score: where is the actual minimum?")
print("=" * 100)
for nm, df in (("concrete", c), ("tack", t)):
    ms = df.groupby("blur_px")["damage_score"].median()
    i = int(np.argmin(ms.to_numpy()))
    print(f"  {nm}: min median damage_score = {ms.iloc[i]:.8f} at L={ms.index[i]}   "
          f"(L=13 -> {ms.loc[13]:.8f}, L=14 -> {ms.loc[14]:.8f}, L=15 -> {ms.loc[15]:.8f})")
sys.exit(0)
