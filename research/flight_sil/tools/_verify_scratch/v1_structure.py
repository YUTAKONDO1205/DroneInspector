#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""
v1 -- structural / CSV-only adversarial verification of the blur-response surface.

Nothing here touches TensorFlow.  Everything is recomputed from the two output
CSVs and from the reference artifacts on disk (joint_table.csv,
external_observations.csv, data_manifest.csv, quality_calibration.json).

Checks:
  S1  file existence, non-empty, sha256, row counts
  S2  blur_px coverage 1..40, exactly n uids per level, no dup (uid, blur_px)
  S3  label is constant per uid across all 40 levels (must be fixed)
  S4  q_image / damage_score actually VARY across levels (must not be constant)
  S5  no NaN / no out-of-range values anywhere
  S6  the six mandated agreement deltas, recomputed from the OUTPUT CSV vs the
      REFERENCE CSV on disk (raw + quantized), including per-row nonzero counts
      and the join accounting (how many uids joined, how many dropped)
  S7  same for TACK vs external_observations.csv (8 decimals)
  S8  median q_image vs blur_px monotonicity, recomputed
  S9  q<q_min referral rate per L, recomputed; first crossing L
  S10 median damage_score vs blur_px, recomputed + argmin
  S11 row order inside each L-block == the reference block order
  S12 uid set per level identical across all levels
  S13 cross-check every number the manifest asserts against what I recomputed
"""
from __future__ import annotations

import hashlib
import json
import sys
from pathlib import Path

import numpy as np
import pandas as pd

REPO = Path(r"C:\Users\PC_User\IEEE_ISR_SIAS_2026_Research_Package")
RES = REPO / "_flight_sil" / "results"
C_CSV = RES / "blur_response_concrete.csv"
T_CSV = RES / "blur_response_tack.csv"
MAN = RES / "blur_response.json"
JOINT = REPO / "_analysis_and_design" / "results" / "joint_table.csv"
QCAL = REPO / "_analysis_and_design" / "results" / "quality_calibration.json"
EXTOBS = REPO / "_external_validation" / "results" / "external_observations.csv"
DMAN = REPO / "_external_validation" / "results" / "data_manifest.csv"

FAILS: list[str] = []
NOTES: list[str] = []


def chk(name: str, ok: bool, detail: str = "") -> bool:
    tag = "PASS" if ok else "FAIL"
    print(f"[{tag}] {name:60s} {detail}")
    if not ok:
        FAILS.append(f"{name}: {detail}")
    return ok


def sha(p: Path) -> str:
    h = hashlib.sha256()
    with p.open("rb") as fh:
        for c in iter(lambda: fh.read(1 << 20), b""):
            h.update(c)
    return h.hexdigest()


print("=" * 100)
print("S1  files")
print("=" * 100)
for p in (C_CSV, T_CSV, MAN):
    chk(f"exists+nonempty {p.name}", p.is_file() and p.stat().st_size > 0,
        f"{p.stat().st_size if p.is_file() else -1} bytes  sha256={sha(p) if p.is_file() else 'NA'}")

man = json.loads(MAN.read_text(encoding="utf-8"))

# READ with round_trip as the manifest instructs, AND with the default reader, so we
# can see whether the "how_to_read" claim matters.
c = pd.read_csv(C_CSV, float_precision="round_trip")
t = pd.read_csv(T_CSV, float_precision="round_trip")
c_hi = pd.read_csv(C_CSV)  # default 'high' parser
t_hi = pd.read_csv(T_CSV)

chk("concrete row count == 40000", len(c) == 40000, f"got {len(c)}")
chk("tack row count == 6240", len(t) == 6240, f"got {len(t)}")
chk("concrete columns", list(c.columns) == ["uid", "label", "blur_px", "q_image", "damage_score"],
    str(list(c.columns)))
chk("tack columns", list(t.columns) == ["uid", "label", "blur_px", "q_image", "damage_score"],
    str(list(t.columns)))

# how much does the default reader actually differ?  (tests the manifest's claim)
for nm, a, b in (("concrete", c, c_hi), ("tack", t, t_hi)):
    dq = np.abs(a["q_image"].to_numpy(float) - b["q_image"].to_numpy(float)).max()
    ds = np.abs(a["damage_score"].to_numpy(float) - b["damage_score"].to_numpy(float)).max()
    print(f"       [info] {nm}: round_trip vs default-'high' reader  max dq={dq:.3e} ds={ds:.3e}")

print()
print("=" * 100)
print("S2/S3/S4/S5/S12  grid integrity")
print("=" * 100)
for nm, df, n_expect in (("concrete", c, 1000), ("tack", t, 156)):
    lv = sorted(df["blur_px"].unique().tolist())
    chk(f"{nm} blur_px == 1..40", lv == list(range(1, 41)), f"{lv[:3]}..{lv[-3:]} n={len(lv)}")
    vc = df["blur_px"].value_counts()
    chk(f"{nm} exactly {n_expect} rows at every L",
        bool((vc == n_expect).all()), f"min={int(vc.min())} max={int(vc.max())}")
    nun = df.groupby("blur_px")["uid"].nunique()
    chk(f"{nm} exactly {n_expect} UNIQUE uids at every L",
        bool((nun == n_expect).all()), f"min={int(nun.min())} max={int(nun.max())}")
    chk(f"{nm} no duplicate (uid, blur_px)", not df.duplicated(["uid", "blur_px"]).any(),
        f"dups={int(df.duplicated(['uid','blur_px']).sum())}")
    # uid set identical across levels
    sets = {L: frozenset(g["uid"]) for L, g in df.groupby("blur_px")}
    base = sets[1]
    diff_levels = [L for L, s in sets.items() if s != base]
    chk(f"{nm} uid set identical at all 40 levels", not diff_levels, f"differing L: {diff_levels}")
    # label fixed per uid
    lab_n = df.groupby("uid")["label"].nunique()
    chk(f"{nm} label constant per uid", bool((lab_n == 1).all()),
        f"uids with >1 label: {int((lab_n>1).sum())}")
    chk(f"{nm} label values are {{0,1}}", set(df['label'].unique()) <= {0, 1},
        str(sorted(df['label'].unique().tolist())))
    pos = int((df[df.blur_px == 1]["label"] == 1).sum())
    neg = int((df[df.blur_px == 1]["label"] == 0).sum())
    print(f"       [info] {nm} class balance at L=1: pos={pos} neg={neg}")
    # q / score must VARY
    for col in ("q_image", "damage_score"):
        nu = df[col].nunique()
        chk(f"{nm} {col} is not constant", nu > 100, f"nunique={nu}")
        # per-uid variation across L: how many uids have a constant column?
        const_uids = int((df.groupby("uid")[col].nunique() == 1).sum())
        print(f"       [info] {nm} {col}: uids constant across all 40 L = {const_uids}/{df['uid'].nunique()}")
    chk(f"{nm} no NaN", not df.isna().any().any(), f"nan={int(df.isna().sum().sum())}")
    chk(f"{nm} q_image in [0,1]", bool(df.q_image.between(0, 1).all()),
        f"min={df.q_image.min():.6g} max={df.q_image.max():.6g}")
    chk(f"{nm} damage_score in [0,1]", bool(df.damage_score.between(0, 1).all()),
        f"min={df.damage_score.min():.6g} max={df.damage_score.max():.6g}")

print()
print("=" * 100)
print("S6/S7/S11  the six mandated agreement deltas, recomputed from the OUTPUT CSV")
print("=" * 100)
joint = pd.read_csv(JOINT, float_precision="round_trip")
chk("joint_table 9000 rows / 1000 uids / 9 conditions",
    len(joint) == 9000 and joint.uid.nunique() == 1000 and joint.condition.nunique() == 9,
    f"{len(joint)} / {joint.uid.nunique()} / {joint.condition.nunique()}")
ext = pd.read_csv(EXTOBS, float_precision="round_trip")
ext_tack = ext[ext["dataset"] == "tack"]
print(f"       [info] external_observations: {len(ext)} rows, tack rows={len(ext_tack)}, "
      f"tack conditions={sorted(ext_tack.condition.unique().tolist())}")

LEVEL_TO_COND = {1: "clean", 15: "motion_blur_15", 25: "motion_blur_25"}
agree_recomputed: dict[str, dict] = {}

for nm, surf, ref, dec, nexp in (("concrete", c, joint, 6, 1000),
                                 ("tack", t, ext_tack, 8, 156)):
    for L, cond in LEVEL_TO_COND.items():
        mine = surf[surf.blur_px == L].reset_index(drop=True)
        theirs = ref[ref.condition == cond].reset_index(drop=True)
        # --- join accounting: prove nothing is silently dropped
        m_uids = set(mine.uid.astype(str))
        r_uids = set(theirs.uid.astype(str))
        chk(f"{nm} L={L} vs {cond}: uid sets identical",
            m_uids == r_uids and len(mine) == nexp and len(theirs) == nexp,
            f"|mine|={len(mine)} |ref|={len(theirs)} only_mine={len(m_uids-r_uids)} "
            f"only_ref={len(r_uids-m_uids)}")
        # --- ORDER check (S11): is row i of my L-block row i of the reference block?
        order_same = mine.uid.astype(str).tolist() == theirs.uid.astype(str).tolist()
        chk(f"{nm} L={L} vs {cond}: row order matches reference block", order_same,
            "positional pairing is valid" if order_same else "ORDER DIFFERS")
        # --- explicit merge (index-free), so a join failure cannot hide
        mg = mine.merge(theirs, on="uid", how="inner", suffixes=("_mine", "_ref"),
                        validate="one_to_one")
        chk(f"{nm} L={L} vs {cond}: merged rows == {nexp}", len(mg) == nexp, f"got {len(mg)}")
        nan_after = int(mg[["q_image_mine", "q_image_ref",
                            "damage_score_mine", "damage_score_ref"]].isna().sum().sum())
        chk(f"{nm} L={L} vs {cond}: no NaN after merge", nan_after == 0, f"nan={nan_after}")
        for metric in ("q_image", "damage_score"):
            a = mg[f"{metric}_mine"].to_numpy(float)
            b = mg[f"{metric}_ref"].to_numpy(float)
            raw = np.abs(a - b)
            quant = np.abs(np.round(a, dec) - b)
            key = f"{nm}/L{L}_vs_{cond}__{metric}"
            agree_recomputed[key] = {
                "n": int(len(a)),
                "max_abs_diff_raw": float(raw.max()),
                "max_abs_diff_quantized": float(quant.max()),
                "mean_abs_diff_raw": float(raw.mean()),
                "n_nonzero_quantized": int((quant > 0).sum()),
                "n_raw_gt_half_ulp": int((raw > 0.5 * 10 ** (-dec) + 1e-18).sum()),
                "argmax_uid": str(mg.uid.iloc[int(np.argmax(raw))]),
                "mine_at_argmax": float(a[int(np.argmax(raw))]),
                "reference_at_argmax": float(b[int(np.argmax(raw))]),
            }
            d = agree_recomputed[key]
            print(f"       {key:52s} n={d['n']:5d} raw_max={d['max_abs_diff_raw']:.6e} "
                  f"quant_max={d['max_abs_diff_quantized']:.3e} "
                  f"nonzero_quant={d['n_nonzero_quantized']} "
                  f"raw>halfULP={d['n_raw_gt_half_ulp']}")

print()
print("=" * 100)
print("S8/S9/S10  monotonicity, referral rate, score minimum -- recomputed from CSV")
print("=" * 100)
qcal = json.loads(QCAL.read_text(encoding="utf-8"))
q_min = float(qcal["q_min"])
print(f"       [info] q_min read from quality_calibration.json = {q_min}")
mono_recomputed: dict[str, dict] = {}
for nm, df in (("concrete", c), ("tack", t)):
    g = df.groupby("blur_px")
    med_q = g["q_image"].median()
    med_s = g["damage_score"].median()
    rate = g["q_image"].apply(lambda s: float((s < q_min).mean()))
    levels = med_q.index.to_numpy()
    dq = np.diff(med_q.to_numpy())
    viol = [(int(levels[i]), int(levels[i + 1]), float(dq[i])) for i in range(len(dq)) if dq[i] > 0]
    peak = int(np.argmax(med_q.to_numpy()))
    tail = np.diff(med_q.to_numpy()[peak:])
    tail_viol = [(int(levels[peak + i]), int(levels[peak + i + 1]), float(tail[i]))
                 for i in range(len(tail)) if tail[i] > 0]
    below = [int(L) for L, q in zip(levels, med_q.to_numpy()) if q < q_min]
    half = [int(L) for L, r in zip(levels, rate.to_numpy()) if r >= 0.5]
    mono_recomputed[nm] = {
        "median_q_image": med_q.tolist(),
        "median_damage_score": med_s.tolist(),
        "q_increase_violations": viol,
        "q_non_increasing_over_full_range": len(viol) == 0,
        "q_peak_at_L": int(levels[peak]),
        "q_peak_value": float(med_q.to_numpy()[peak]),
        "q_non_increasing_after_peak": len(tail_viol) == 0,
        "q_first": float(med_q.iloc[0]), "q_last": float(med_q.iloc[-1]),
        "q_total_drop": float(med_q.iloc[0] - med_q.iloc[-1]),
        "q_largest_single_step_decrease": float(max(0.0, -dq.min())),
        "q_largest_single_step_decrease_at_L": int(levels[int(np.argmin(dq)) + 1]),
        "quality_referral_rate_by_L": rate.tolist(),
        "first_L_with_median_q_below_q_min": below[0] if below else None,
        "first_L_with_half_below_q_min": half[0] if half else None,
        "argmin_median_score_at_L": int(levels[int(np.argmin(med_s.to_numpy()))]),
        "min_median_score": float(med_s.min()),
        "s_first": float(med_s.iloc[0]), "s_last": float(med_s.iloc[-1]),
        "s_increase_steps": int((np.diff(med_s.to_numpy()) > 0).sum()),
    }
    r = mono_recomputed[nm]
    print(f"  {nm}: median q {r['q_first']:.6f} (L=1) -> {r['q_last']:.6f} (L=40), "
          f"drop {r['q_total_drop']:.6f}; peak {r['q_peak_value']:.6f} at L={r['q_peak_at_L']}; "
          f"largest decrease {r['q_largest_single_step_decrease']:.6f} at "
          f"L={r['q_largest_single_step_decrease_at_L']}")
    print(f"  {nm}: q increase steps over full range = {len(viol)} {viol}")
    print(f"  {nm}: after-peak increase steps = {len(tail_viol)} {tail_viol}")
    print(f"  {nm}: first L median q<q_min = {r['first_L_with_median_q_below_q_min']}, "
          f"first L with >=50% below = {r['first_L_with_half_below_q_min']}")
    print(f"  {nm}: median score {r['s_first']:.5f} -> {r['s_last']:.5f}, min "
          f"{r['min_median_score']:.5f} at L={r['argmin_median_score_at_L']}, "
          f"increase steps={r['s_increase_steps']}")

print()
print("  L |  conc q    conc s    q<qmin |  tack q    tack s    q<qmin")
for i, L in enumerate(range(1, 41)):
    cr = mono_recomputed["concrete"]
    tr = mono_recomputed["tack"]
    print(f" {L:2d} | {cr['median_q_image'][i]:9.6f} {cr['median_damage_score'][i]:9.5f} "
          f"{cr['quality_referral_rate_by_L'][i]*100:6.1f}% | "
          f"{tr['median_q_image'][i]:9.6f} {tr['median_damage_score'][i]:9.5f} "
          f"{tr['quality_referral_rate_by_L'][i]*100:6.1f}%")

print()
print("=" * 100)
print("S13  every manifest number vs my recomputation")
print("=" * 100)


def cmp_num(label, claimed, got, tol=0.0):
    if claimed is None or got is None:
        ok = claimed == got
        d = "None-vs-None" if ok else f"claimed={claimed} got={got}"
    else:
        d_ = abs(float(claimed) - float(got))
        ok = d_ <= tol
        d = f"claimed={claimed!r} got={got!r} delta={d_:.3e}"
    chk(label, ok, d)


# agreement block
for corridor, block in (("concrete", man["agreement"]["concrete_vs_joint_table"]),
                        ("tack", man["agreement"]["tack_vs_external_observations"])):
    for k, v in block.items():
        key = f"{corridor}/{k}"
        got = agree_recomputed[key]
        cmp_num(f"manifest {key} n", v["n"], got["n"])
        cmp_num(f"manifest {key} raw_max", v["max_abs_diff_raw"], got["max_abs_diff_raw"], 1e-15)
        cmp_num(f"manifest {key} quant_max", v["max_abs_diff_quantized"],
                got["max_abs_diff_quantized"], 0.0)
        cmp_num(f"manifest {key} mean_raw", v["mean_abs_diff_raw"], got["mean_abs_diff_raw"], 1e-15)
        cmp_num(f"manifest {key} nonzero_quant", v["n_nonzero_quantized"],
                got["n_nonzero_quantized"])
        chk(f"manifest {key} argmax_uid", v["argmax_uid"] == got["argmax_uid"],
            f"claimed={v['argmax_uid']} got={got['argmax_uid']}")
        cmp_num(f"manifest {key} mine_at_argmax", v["mine_at_argmax"], got["mine_at_argmax"], 0.0)
        cmp_num(f"manifest {key} ref_at_argmax", v["reference_at_argmax"],
                got["reference_at_argmax"], 0.0)

# monotonicity block
for nm in ("concrete", "tack"):
    mm = man["monotonicity"][nm]
    rr = mono_recomputed[nm]
    chk(f"manifest {nm} median_q_image vector (40 values)",
        np.allclose(mm["median_q_image"], rr["median_q_image"], rtol=0, atol=0),
        f"max delta={np.abs(np.array(mm['median_q_image'])-np.array(rr['median_q_image'])).max():.3e}")
    chk(f"manifest {nm} median_damage_score vector (40 values)",
        np.allclose(mm["median_damage_score"], rr["median_damage_score"], rtol=0, atol=0),
        f"max delta={np.abs(np.array(mm['median_damage_score'])-np.array(rr['median_damage_score'])).max():.3e}")
    chk(f"manifest {nm} q_non_increasing_over_full_range",
        mm["q_non_increasing_over_full_range"] == rr["q_non_increasing_over_full_range"],
        f"claimed={mm['q_non_increasing_over_full_range']} got={rr['q_non_increasing_over_full_range']}")
    chk(f"manifest {nm} n q_increase_violations",
        len(mm["q_increase_violations"]) == len(rr["q_increase_violations"]),
        f"claimed={len(mm['q_increase_violations'])} got={len(rr['q_increase_violations'])} "
        f"mine={rr['q_increase_violations']}")
    for a, b in zip(mm["q_increase_violations"], rr["q_increase_violations"]):
        cmp_num(f"manifest {nm} violation {a['from_L']}->{a['to_L']} delta",
                a["delta"], b[2], 0.0)
        chk(f"manifest {nm} violation edge {a['from_L']}->{a['to_L']}",
            (a["from_L"], a["to_L"]) == (b[0], b[1]), f"got {b[:2]}")
    cmp_num(f"manifest {nm} q_peak_at_L", mm["q_peak_at_L"], rr["q_peak_at_L"])
    cmp_num(f"manifest {nm} q_peak_value", mm["q_peak_value"], rr["q_peak_value"], 0.0)
    cmp_num(f"manifest {nm} q_first", mm["q_first"], rr["q_first"], 0.0)
    cmp_num(f"manifest {nm} q_last", mm["q_last"], rr["q_last"], 0.0)
    cmp_num(f"manifest {nm} q_total_drop", mm["q_total_drop"], rr["q_total_drop"], 1e-18)
    cmp_num(f"manifest {nm} q_largest_single_step_decrease",
            mm["q_largest_single_step_decrease"], rr["q_largest_single_step_decrease"], 1e-18)
    cmp_num(f"manifest {nm} q_largest_step_decrease_at_L",
            mm["q_largest_single_step_decrease_at_L"], rr["q_largest_single_step_decrease_at_L"])
    cmp_num(f"manifest {nm} s_first", mm["s_first"], rr["s_first"], 0.0)
    cmp_num(f"manifest {nm} s_last", mm["s_last"], rr["s_last"], 0.0)
    qc = man["q_min_crossing"][nm]
    cmp_num(f"manifest {nm} q_min", qc["q_min"], q_min, 0.0)
    cmp_num(f"manifest {nm} first_L_median_q_below_q_min",
            qc["first_L_with_median_q_below_q_min"], rr["first_L_with_median_q_below_q_min"])
    cmp_num(f"manifest {nm} first_L_half_below_q_min",
            qc["first_L_with_half_the_corridor_below_q_min"], rr["first_L_with_half_below_q_min"])
    chk(f"manifest {nm} quality_referral_rate_by_L (40 values)",
        np.allclose(qc["quality_referral_rate_by_L"], rr["quality_referral_rate_by_L"],
                    rtol=0, atol=0),
        f"max delta={np.abs(np.array(qc['quality_referral_rate_by_L'])-np.array(rr['quality_referral_rate_by_L'])).max():.3e}")

# q reference echoed in the manifest vs the file on disk
qr = man["q_reference"]
nref = qcal["normalization_reference"]
for k in ("L_ref", "C_ref", "T_clip"):
    cmp_num(f"manifest q_reference.{k} == quality_calibration.json", qr[k], nref[k], 0.0)

# input digests
for key, path in (("joint_table_csv", JOINT), ("quality_calibration_json", QCAL),
                  ("data_manifest_csv", DMAN), ("external_observations_csv", EXTOBS),
                  ("model", Path(r"C:\Users\PC_User\crack_v11\models\crack_classifier_best.keras"))):
    claimed = man["input_digests"][key]["sha256"]
    got = sha(path)
    chk(f"input digest {key}", claimed == got, f"claimed={claimed[:16]} got={got[:16]}")

# row counts echoed
cmp_num("manifest row_counts concrete", man["row_counts"]["blur_response_concrete.csv"], len(c))
cmp_num("manifest row_counts tack", man["row_counts"]["blur_response_tack.csv"], len(t))
cmp_num("manifest self_checks_summary hard_total", man["self_checks_summary"]["hard_total"],
        sum(1 for i in man["self_checks"] if i["hard"]))
cmp_num("manifest self_checks_summary hard_passed", man["self_checks_summary"]["hard_passed"],
        sum(1 for i in man["self_checks"] if i["hard"] and i["pass"]))

print()
print("=" * 100)
out = {"agree_recomputed": agree_recomputed, "mono_recomputed": mono_recomputed,
       "fails": FAILS}
(Path(__file__).parent / "v1_structure_result.json").write_text(
    json.dumps(out, indent=2), encoding="utf-8")
print(f"FAILURES: {len(FAILS)}")
for f in FAILS:
    print("   -", f)
sys.exit(1 if FAILS else 0)
