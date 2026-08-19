#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""
Adversarial re-verification of _flight_sil/params/flight_params.json.

Written from scratch. Does NOT import extract_flight_params.py or
verify_flight_params.py. Re-reads every primary source (the six study
markdown files + the frozen quality_calibration.json) and recomputes:

  A. file existence / digests / row counts / histograms
  B. every file:line citation -> does the cited line literally contain the
     quoted text, and does the quote contain the claimed value?
  C. every tag_source -> does that line literally contain tag_literal?
  D. every [DERIVED] value, re-derived arithmetically from its stated inputs
  E. every self_check row: is delta/rel_delta/passed internally consistent,
     is the tolerance meaningful, and is it a self-comparison?
  F. conflict coverage
  G. the frozen-artifact agreements (q_min, L_ref, C_ref, 227 basis)

Seeds: no stochastic step anywhere in this script (documented, not needed).
Writes a JSON manifest next to its CSV output.
"""
import hashlib
import json
import math
import os
import random
import re
import sys
import unicodedata

random.seed(0)
try:
    import numpy as np
    np.random.seed(0)
    NPV = np.__version__
except Exception:
    NPV = "n/a"

ROOT = r"C:\Users\PC_User\IEEE_ISR_SIAS_2026_Research_Package"
LEDGER = os.path.join(ROOT, r"_flight_sil\params\flight_params.json")
MANIFEST = os.path.join(ROOT, r"_flight_sil\params\flight_params.manifest.json")
QCAL = os.path.join(ROOT, r"_analysis_and_design\results\quality_calibration.json")
OUTDIR = os.path.join(ROOT, r"_flight_sil\tools\_verify_scratch")

STUDY_DIR = os.path.join(ROOT, r"_supplementary\drone_deployment")
STUDY = {
    "00": "00_README.md",
    "01": "01_power_and_energy_budget.md",
    "02": "02_aerodynamics_and_confined_flight.md",
    "03": "03_control_and_reobservation_loop_design.md",
    "04": "04_electrical_architecture_and_schematics.md",
    "05": "05_cyber_physical_integration.md",
}

problems = []   # (severity, tag, message)


def P(sev, tag, msg):
    problems.append((sev, tag, msg))


def sha(path):
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for b in iter(lambda: f.read(1 << 20), b""):
            h.update(b)
    return h.hexdigest()


# ---------------------------------------------------------------- load
lines = {}      # "03" -> list of lines (1-indexed access via lines[k][n-1])
raw = {}
for k, fn in STUDY.items():
    p = os.path.join(STUDY_DIR, fn)
    with open(p, "r", encoding="utf-8") as f:
        txt = f.read()
    raw[k] = txt
    lines[k] = txt.split("\n")

led = json.load(open(LEDGER, encoding="utf-8"))
man = json.load(open(MANIFEST, encoding="utf-8"))
qcal = json.load(open(QCAL, encoding="utf-8"))
params = led["parameters"]
By = {e["symbol"]: e for e in params}
V = {e["symbol"]: e["value"] for e in params}

print("=" * 78)
print("A. STRUCTURE / COUNTS")
print("=" * 78)
print("ledger sha256      :", sha(LEDGER))
print("parameters         :", len(params), "| parameter_count field:", led["parameter_count"])
if len(params) != led["parameter_count"] != 78:
    P("fatal", "count", "parameter_count mismatch")
syms = [e["symbol"] for e in params]
print("unique symbols     :", len(set(syms)))
if len(set(syms)) != len(syms):
    dup = [s for s in set(syms) if syms.count(s) > 1]
    P("fatal", "count", "duplicate symbols: %s" % dup)

hist = {}
for e in params:
    hist[e["tag"]] = hist.get(e["tag"], 0) + 1
print("tag hist recomputed:", dict(sorted(hist.items())))
print("tag hist in ledger :", dict(sorted(led["tag_histogram"].items())))
if hist != led["tag_histogram"]:
    P("fatal", "hist", "tag histogram mismatch")

cbf = {}
for e in params:
    f = e["source"].rsplit(":", 1)[0]
    cbf[f] = cbf.get(f, 0) + 1
print("citations_by_file recomputed:", json.dumps(cbf, indent=None))
if cbf != led["citations_by_file"]:
    P("major", "cbf", "citations_by_file mismatch: %r vs %r" % (cbf, led["citations_by_file"]))

tot = sum(len(lines[k]) - (1 if raw[k].endswith("\n") else 0) for k in STUDY)
print("study_total_lines recomputed (wc -l semantics):", tot, "| ledger:", led["study_total_lines"])
if tot != led["study_total_lines"]:
    P("major", "lines", "study_total_lines mismatch")

for k, fn in STUDY.items():
    p = os.path.join(STUDY_DIR, fn)
    d = sha(p)
    b = os.path.getsize(p)
    ref = led["source_files"][fn]
    ok = (d == ref["sha256"]) and (b == ref["bytes"])
    nl = len(lines[k]) - (1 if raw[k].endswith("\n") else 0)
    if not ok or nl != ref["lines"]:
        P("fatal", "digest", "%s digest/bytes/lines mismatch vs ledger" % fn)
    print("  %-46s sha ok=%s bytes ok=%s lines %d/%d" %
          (fn, d == ref["sha256"], b == ref["bytes"], nl, ref["lines"]))

# ---------------------------------------------------------------- helpers
SUP = {"⁰": "0", "¹": "1", "²": "2", "³": "3", "⁴": "4", "⁵": "5",
       "⁶": "6", "⁷": "7", "⁸": "8", "⁹": "9", "⁻": "-", "⁺": "+"}


def norm(s):
    s = unicodedata.normalize("NFKC", s)
    for a, b in SUP.items():
        s = s.replace(a, b)
    s = (s.replace("\u00d7", "x").replace("\u00b7", ".").replace("\u2212", "-")
          .replace("\u2013", "-").replace("\u2014", "-").replace("\u2009", " ")
          .replace("\u00a0", " ").replace("\u03c4", "tau").replace("\u03c9", "w")
          .replace("\u0394", "D").replace("\u03bc", "u").replace("\u00b5", "u"))
    return s


NUMRE = re.compile(r"[-+]?\d+(?:[,\d]*\d)?(?:\.\d+)?(?:\s*[xe]\s*10\s*-?\d+|[eE][-+]?\d+)?")


def numbers_in(text):
    """Every numeric literal in text, as floats (handles 2.203x10-3, 1,118.27)."""
    out = []
    t = norm(text)
    for m in NUMRE.finditer(t):
        s = m.group(0).replace(",", "").replace(" ", "")
        try:
            if "x10" in s:
                mant, ex = s.split("x10")
                out.append(float(mant) * 10 ** int(ex))
            else:
                out.append(float(s))
        except Exception:
            pass
    # also pick up bare percentages etc. already covered
    return out


def value_present(val, text, unit=""):
    """Does `text` assert `val`, allowing unit prefixes the ledger normalises?"""
    if val is None:
        return True
    cands = {float(val)}
    for mul in (1e-3, 1e-6, 1e-9, 1e3, 1e2, 1e6, 100.0, 1 / 100.0):
        cands.add(float(val) * mul)
    nums = numbers_in(text)
    for c in cands:
        for n in nums:
            if c == 0:
                if n == 0:
                    return True
            elif abs(n - c) <= max(abs(c) * 2e-3, 1e-12):
                return True
    return False


def line_of(cit):
    """'_supplementary/.../03_x.md:207' -> (key, lineno, text) or None."""
    path, no = cit.rsplit(":", 1)
    fn = path.rsplit("/", 1)[-1]
    key = None
    for k, v in STUDY.items():
        if v == fn:
            key = k
    if key is None:
        return None
    n = int(no)
    if n < 1 or n > len(lines[key]):
        return None
    return key, n, lines[key][n - 1]


# ---------------------------------------------------------------- B/C citations
print()
print("=" * 78)
print("B. PARAMETER CITATIONS: quote must appear verbatim on the cited line")
print("=" * 78)
bad_quote, bad_val, bad_tag, bad_line = [], [], [], []
cited_pairs = set()
for e in params:
    r = line_of(e["source"])
    if r is None:
        bad_line.append((e["symbol"], e["source"]))
        continue
    k, n, txt = r
    cited_pairs.add((k, n))
    q = e["quote"]
    if q.strip() not in txt:
        # try normalised compare
        if norm(q).strip() not in norm(txt):
            bad_quote.append((e["symbol"], e["source"], q[:60], txt.strip()[:80]))
    if not value_present(e["value"], q, e["unit"]):
        bad_val.append((e["symbol"], e["value"], e["source"], q[:90]))
    ts = e["tag_source"]
    if ts is None:
        if not e["untagged_in_study"]:
            P("major", "tag", "%s has tag_source=null but untagged_in_study=false" % e["symbol"])
    else:
        r2 = line_of(ts)
        if r2 is None:
            bad_line.append((e["symbol"] + ".tag_source", ts))
        else:
            k2, n2, t2 = r2
            cited_pairs.add((k2, n2))
            if e["tag_literal"] is None or e["tag_literal"] not in t2:
                bad_tag.append((e["symbol"], ts, e["tag_literal"], t2.strip()[:90]))

print("citations that do not resolve to an existing line :", len(bad_line))
for b in bad_line:
    print("   BAD LINE", b)
print("quotes NOT found verbatim on their cited line     :", len(bad_quote))
for b in bad_quote:
    print("   QUOTE MISMATCH", b)
print("values NOT present in their own quote             :", len(bad_val))
for b in bad_val:
    print("   VALUE NOT IN QUOTE", b)
print("tag_literal NOT present on tag_source line        :", len(bad_tag))
for b in bad_tag:
    print("   TAG MISMATCH", b)
print("distinct (file,line) pairs cited by source/tag_source:", len(cited_pairs),
      "| manifest line_citations_verified:", man["row_counts"]["line_citations_verified"])

if bad_line:
    P("fatal", "cit", "%d citations point at a nonexistent line" % len(bad_line))
if bad_quote:
    P("fatal", "cit", "%d quotes are not on the cited line" % len(bad_quote))
if bad_val:
    P("major", "cit", "%d values are not asserted by their own quote" % len(bad_val))
if bad_tag:
    P("major", "cit", "%d tag_literals are not on the tag_source line" % len(bad_tag))

# tag enum
ENUM = {"ASSUMED", "DERIVED", "DATASHEET", "SIB", "LIT"}
off = [e["symbol"] for e in params if e["tag"] not in ENUM]
print("parameters whose tag is outside {ASSUMED,DERIVED,DATASHEET,SIB,LIT}:", off)
if off:
    P("major", "enum", "out-of-enum tags inside parameters: %s" % off)

# ---------------------------------------------------------------- inline notes
print()
print("=" * 78)
print("B2. INLINE CITATIONS inside note/resolution prose (NN:LLL and NN:LLL-MMM)")
print("=" * 78)
INL = re.compile(r"\b(0[0-5])\s*:\s*(\d{1,4})(?:\s*-\s*(\d{1,4}))?")
inline_bad = []
inline_n = 0
blob = []
for e in params:
    blob.append((e["symbol"], e["note"]))
for c in led["conflicts"]:
    blob.append(("conflict:" + c["parameter"], c.get("resolution_for_simulation", "")))
for c in led["out_of_enum_tags"]:
    blob.append(("oo:" + c["symbol"], c.get("note", "")))
blob.append(("provenance_rule", led["provenance_rule"]))
for who, text in blob:
    for m in INL.finditer(text or ""):
        k, a, b = m.group(1), int(m.group(2)), m.group(3)
        rng = [a] if b is None else list(range(a, int(b) + 1))
        for n in rng:
            inline_n += 1
            if n < 1 or n > len(lines[k]):
                inline_bad.append((who, "%s:%d" % (k, n), "OUT OF RANGE (file has %d lines)" % len(lines[k])))
print("inline citation line-refs checked:", inline_n, "| out of range:", len(inline_bad))
for b in inline_bad:
    print("   ", b)
if inline_bad:
    P("major", "cit", "%d inline citations out of range" % len(inline_bad))

# ---------------------------------------------------------------- D derivations
print()
print("=" * 78)
print("D. INDEPENDENT RE-DERIVATION OF THE [DERIVED] CHAIN")
print("=" * 78)
v = V["v_nom"]; a_dec = V["a_dec"]; a_acc = V["a_acc"]; tau_v = V["tau_v"]
t_exp = V["t_exp"]; d_s = V["d_s"]; f = V["f_lens"]
pxw = V["sensor_px_along_bore"]; pxh = V["sensor_px_cross_bore"]; pitch = V["pixel_pitch"]

S_w = pxw * pitch
S_h = pxh * pitch
W = d_s * S_w / f
H = d_s * S_h / f
GSD = H / 227.0
GSD_nat = W / 1280.0
GSD_160 = H / 160.0
v_res = GSD / t_exp / 2.0
w_res = v_res / d_s
v_1 = a_dec * tau_v
t_dec = (v - v_1) / a_dec
t_settle = tau_v * math.log(v_1 / v_res)
x_stop = (v ** 2 - v_1 ** 2) / (2 * a_dec) + tau_v * (v_1 - v_res)
t_acc = v / a_acc
x_acc = v ** 2 / (2 * a_acc)
t_cap = t_exp + V["t_read"]
t_q = 15 * 227 ** 2 / (0.5 * 4e8)
tau_M7 = t_cap + V["t_fmt"] + t_q + V["t_inf_M7"] + V["t_logic"] + V["t_pub"]
tau_NPU = t_cap + V["t_fmt"] + t_q + V["t_inf_NPU"] + V["t_logic"] + V["t_pub"]
tau_M7_led = V["t_cap"] + V["t_fmt"] + V["t_q"] + V["t_inf_M7"] + V["t_logic"] + V["t_pub"]
tau_NPU_led = V["t_cap"] + V["t_fmt"] + V["t_q"] + V["t_inf_NPU"] + V["t_logic"] + V["t_pub"]
T_obs_M7 = V["t_illum"] + V["tau_M7"]
T_obs_NPU = V["t_illum"] + V["tau_NPU"]
M = (t_dec + t_settle - x_stop / v) + (t_acc - x_acc / v)
T_r1_M7 = M + T_obs_M7
T_r1_NPU = M + T_obs_NPU
T_r2_M7 = M + 2 * T_obs_M7
T_r2_NPU = M + 2 * T_obs_NPU
d_b_M7 = v * V["tau_M7"] + V["x_stop"]
d_b_NPU = v * V["tau_NPU"] + V["x_stop"]
t_back_M7 = 2 * math.sqrt(V["d_b_M7"] / V["a_b"])
t_back_NPU = 2 * math.sqrt(V["d_b_NPU"] / V["a_b"])
blur_pass = (v + d_s * V["omega_pass"]) * t_exp
blur_pass_px = blur_pass / GSD
omega_star = (v - V["v_jit"]) / d_s
omega_star_res = (v - v_res) / d_s
t_exp_pass = GSD / v
t_exp_pass_led = V["GSD"] / v
Tb_R1 = 5.76120 - 0.95349
comp_R1 = (V["tau_M7"] + (t_dec + t_settle) + V["t_back_M7"] + t_settle + V["T_obs_M7"] + 1.253490)

rows = []


def chk(name, mine, ledger_val, tol, unit="", note=""):
    d = mine - ledger_val if ledger_val is not None else float("nan")
    rel = abs(d) / abs(ledger_val) if ledger_val not in (None, 0) else float("nan")
    ok = abs(d) <= tol
    rows.append(dict(check=name, mine=mine, ledger=ledger_val, delta=d, rel=rel,
                     tol=tol, unit=unit, passed=bool(ok), note=note))
    print("  %-44s mine=%-16.9g ledger=%-14.9g d=%+.3e rel=%.2e tol=%.1e %s%s"
          % (name, mine, ledger_val, d, rel, tol, "PASS" if ok else "**FAIL**",
             (" <- " + note) if note else ""))
    if not ok:
        P("major", "derive", "%s: mine %.9g vs ledger %.9g (delta %+.3e)" % (name, mine, ledger_val, d))
    return ok


chk("S_w = px_w*pitch", S_w, V["S_w"], 1e-12, "m")
chk("W = d_s*S_w/f", W, V["W"], 1e-9, "m")
chk("H = d_s*S_h/f", H, V["H"], 1e-9, "m")
chk("GSD = H/227", GSD, V["GSD"], 5e-7, "m/px", "ledger carries the 4sf print 2.203e-3")
chk("GSD_native = W/1280", GSD_nat, V["GSD_native"], 1e-12, "m/px")
chk("GSD_160 = H/160", GSD_160, V["GSD_160"], 1e-12, "m/px")
chk("v_res = GSD/(2 t_exp)", v_res, V["v_res"], 5e-7, "m/s")
chk("omega_res = v_res/d_s", w_res, V["omega_res"], 5e-5, "rad/s")
chk("v_1 = a_dec*tau_v", v_1, V["v_1"], 1e-12, "m/s")
chk("t_dec = (v-v_1)/a_dec", t_dec, V["t_dec"], 1e-12, "s")
chk("t_settle = tau_v ln(v_1/v_res)", t_settle, V["t_settle"], 5e-6, "s")
chk("x_stop", x_stop, V["x_stop"], 5e-6, "m")
chk("t_acc = v/a_acc", t_acc, V["t_acc"], 1e-12, "s")
chk("x_acc = v^2/2a", x_acc, V["x_acc"], 1e-12, "m")
chk("t_cap = t_exp+t_read", t_cap, V["t_cap"], 1e-12, "s")
chk("t_q = 15 N/(eta f)", t_q, V["t_q"], 5e-7, "s")
chk("t_exp_pass = GSD_exact/v", t_exp_pass, V["t_exp_pass_1px"], 5e-6, "s")
chk("tau_M7 = sum(6) exact ops", tau_M7, V["tau_M7"], 2e-5, "s", "known +9e-6 rounding")
chk("tau_NPU = sum(6) exact ops", tau_NPU, V["tau_NPU"], 2e-5, "s", "known +4e-6")
chk("tau_M7 = sum(6) ledger ops", tau_M7_led, V["tau_M7"], 2e-5, "s")
chk("tau_NPU = sum(6) ledger ops", tau_NPU_led, V["tau_NPU"], 2e-5, "s")
chk("T_obs_M7 = t_illum+tau_M7", T_obs_M7, V["T_obs_M7"], 1e-12, "s")
chk("T_obs_NPU = t_illum+tau_NPU", T_obs_NPU, V["T_obs_NPU"], 5e-5, "s", "ledger keeps 4sf 0.2574")
chk("M", M, V["M"], 5e-6, "s")
chk("T_reobs_1_M7 = M+T_obs", T_r1_M7, V["T_reobs_1_M7"], 5e-4, "s")
chk("T_reobs_1_NPU = M+T_obs", T_r1_NPU, V["T_reobs_1_NPU"], 5e-4, "s")
chk("T_reobs_2_M7 = M+2T_obs", T_r2_M7, V["T_reobs_2_M7"], 5e-4, "s")
chk("T_reobs_2_NPU = M+2T_obs", T_r2_NPU, V["T_reobs_2_NPU"], 5e-4, "s")
chk("d_b_M7 = v*tau+x_stop", d_b_M7, V["d_b_M7"], 5e-6, "m")
chk("d_b_NPU = v*tau+x_stop", d_b_NPU, V["d_b_NPU"], 5e-6, "m")
chk("t_back_M7 = 2sqrt(d_b/a_b)", t_back_M7, V["t_back_M7"], 5e-5, "s")
chk("t_back_NPU = 2sqrt(d_b/a_b)", t_back_NPU, V["t_back_NPU"], 5e-5, "s")
chk("T_reobs_back_R1_M7 operands", Tb_R1, V["T_reobs_back_R1_M7"], 5e-4, "s",
    "5.76120-0.95349=4.80771 vs printed 4.808")
chk("T_reobs_back_R2_M7 = R1+T_obs", Tb_R1 + V["T_obs_M7"], V["T_reobs_back_R2_M7"], 5e-4, "s")
chk("T_reobs_back_R2_NPU = R1+T_obs", V["T_reobs_back_R1_NPU"] + V["T_obs_NPU"],
    V["T_reobs_back_R2_NPU"], 5e-4, "s")
chk("omega_star = (v-v_jit)/d_s", omega_star, V["omega_star"], 5e-4, "rad/s")
chk("omega_star @ d_s=0.5", (v - V["v_jit"]) / 0.5, V["omega_star_ds0p5"], 5e-4, "rad/s")
print("  [context] R=1 component sum from 03:449-450 recomposed = %.6f s (printed sum 5.76120)"
      % comp_R1)
print("  [context] blur_pass = (v + d_s*w)*t_exp = %.6f m = %.4f px at adopted GSD"
      % (blur_pass, blur_pass_px))
print("  [context] omega* at v_res instead of v_jit = %.6f rad/s" % omega_star_res)
print("  [context] H at 720 rows = %.4f m ; GSD = %.6e m/px ; v_res = %.6f m/s"
      % (d_s * 720 * pitch / f, d_s * 720 * pitch / f / 227, d_s * 720 * pitch / f / 227 / t_exp / 2))
print("  [context] u_ret/v_res = %.6f (03 claims 2.72)" % (V["u_ret_D1p5"] / v_res))

# blockage ratios from 02 geometry, as an independent cross-check
A_bore15 = math.pi * (1.5 ** 2) / 4
print("  [context] A_bore(1.5m) = %.4f m^2 (02:382 prints 1.7671)" % A_bore15)
print("  [context] sigma_env*A_bore = %.4f m^2 (02:387 uses 0.1116)" % (V["sigma_env_D1p5"] * A_bore15))
print("  [context] u_ret = 0.4985/(1.7671-0.1116) = %.4f m/s (02:387 prints 0.3011)"
      % (0.4985 / (1.7671 - 0.1116)))

# ---------------------------------------------------------------- E self checks
print()
print("=" * 78)
print("E. AUDIT OF THE LEDGER'S OWN 51 SELF-CHECKS")
print("=" * 78)
sc = led["self_checks"]
n_pass = sum(1 for c in sc if c["passed"])
n_fail = len(sc) - n_pass
print("rows: %d | passed=true: %d | passed=false: %d" % (len(sc), n_pass, n_fail))
bad_logic, loose, selfcmp, zero_delta = [], [], [], []
for c in sc:
    d = c["recomputed"] - c["study_value"]
    if abs(d - c["delta"]) > 1e-12 * max(1.0, abs(d)):
        bad_logic.append((c["check"], "delta field %r != recomputed-study %r" % (c["delta"], d)))
    if c["tol"] > 0:
        want = abs(c["delta"]) <= c["tol"]
        if want != c["passed"]:
            bad_logic.append((c["check"], "passed=%s but |delta|<=tol is %s" % (c["passed"], want)))
        # meaningless tolerance: tol larger than 10% of the value under test
        if c["study_value"] != 0 and c["tol"] / abs(c["study_value"]) > 0.02:
            loose.append((c["check"], c["tol"], c["study_value"], c["tol"] / abs(c["study_value"])))
    else:
        if c["passed"]:
            bad_logic.append((c["check"], "tol<0 sentinel but passed=true"))
    if c["delta"] == 0.0:
        zero_delta.append(c["check"])
print("internally inconsistent rows (delta/passed logic):", len(bad_logic))
for b in bad_logic:
    print("   ", b)
print("rows whose tolerance exceeds 2%% of the value under test:", len(loose))
for b in loose:
    print("    LOOSE", b)
print("rows with delta exactly 0.0 (candidates for self-comparison):", len(zero_delta))
for b in zero_delta:
    print("      ", b)
if bad_logic:
    P("fatal", "selfcheck", "%d self-check rows are internally inconsistent" % len(bad_logic))

# does the report's arithmetic hold: 51 total, 48 tolerance-tested pass, 3 by design
tol_tested = [c for c in sc if c["tol"] > 0]
by_design = [c for c in sc if c["tol"] < 0]
print("tolerance-tested rows: %d (all pass: %s) | sentinel rows: %d"
      % (len(tol_tested), all(c["passed"] for c in tol_tested), len(by_design)))
if len(tol_tested) != 48 or len(by_design) != 3:
    P("minor", "selfcheck", "claimed 48 tolerance-tested + 3 by design; found %d + %d"
      % (len(tol_tested), len(by_design)))

# ---------------------------------------------------------------- G frozen artifacts
print()
print("=" * 78)
print("G. AGREEMENTS AGAINST THE FROZEN PACKAGE ARTIFACT (recomputed by me)")
print("=" * 78)
Lr = qcal["normalization_reference"]["L_ref"]
Cr = qcal["normalization_reference"]["C_ref"]
print("quality_calibration.json  q_min   =", qcal["q_min"], " ledger q_min =", V["q_min"])
print("quality_calibration.json  L_ref   =", Lr, "-> round6 =", round(Lr, 6))
print("quality_calibration.json  C_ref   =", Cr, "-> round6 =", round(Cr, 6))
print("quality_calibration.json  T_clip  =", qcal["normalization_reference"]["T_clip"])
print("quality_calibration.json  shapes  =", qcal["image_shapes"])
if V["q_min"] != qcal["q_min"]:
    P("fatal", "frozen", "q_min disagrees with frozen artifact")
# and does 03:833 really quote them?
for want, label in ((round(Lr, 6), "L_ref"), (round(Cr, 6), "C_ref")):
    hits = [i + 1 for i, t in enumerate(lines["03"]) if ("%.6f" % want) in norm(t)]
    print("  literal %-10s '%s' occurs in 03 at lines %s" % (label, "%.6f" % want, hits))
    if 833 not in hits:
        P("major", "frozen", "%s literal %.6f is NOT on 03:833 (found at %s)" % (label, want, hits))

# model checkpoint digest assertion
MODEL = r"C:\Users\PC_User\crack_v11\models\crack_classifier_best.keras"
EXP = "ac3081953737b07ed351c61b93a5268460ea3c7bb2f862ea5538bd8d10ea2e5c"
if os.path.exists(MODEL):
    got = sha(MODEL)
    print("model sha256 asserted:", got == EXP, got)
    if got != EXP:
        P("fatal", "model", "model digest differs from the frozen expectation")
else:
    print("model MISSING at", MODEL)
    P("fatal", "model", "model checkpoint not found")

# ---------------------------------------------------------------- F conflicts
print()
print("=" * 78)
print("F. CONFLICTS: does every cited line assert the value attributed to it?")
print("=" * 78)
cf = led["conflicts"]
print("conflicts:", len(cf), "| disclosed:", sum(1 for c in cf if c["disclosed_at"]),
      "| undisclosed:", sum(1 for c in cf if not c["disclosed_at"]))
bad_cf = []
for c in cf:
    for vv in c["values"]:
        r = line_of(vv["source"])
        if r is None:
            bad_cf.append((c["parameter"], vv["source"], "NO SUCH LINE"))
            continue
        k, n, txt = r
        if not value_present(vv["value"], txt):
            bad_cf.append((c["parameter"], vv["source"], "%r not on line: %s" % (vv["value"], txt.strip()[:90])))
    for s in c["sources"]:
        if line_of(s) is None:
            bad_cf.append((c["parameter"], s, "NO SUCH LINE (sources[])"))
    if c["disclosed_at"] and line_of(c["disclosed_at"]) is None:
        bad_cf.append((c["parameter"], c["disclosed_at"], "NO SUCH LINE (disclosed_at)"))
for b in bad_cf:
    print("   CONFLICT CITATION PROBLEM", b)
print("conflict citation problems:", len(bad_cf))
if bad_cf:
    P("major", "conflict", "%d conflict citations do not assert their value" % len(bad_cf))
for c in led["out_of_enum_tags"]:
    for s in c["sources"]:
        r = line_of(s)
        print("  out_of_enum %-6s %s -> %s" % (c["symbol"], s, (r[2].strip()[:100] if r else "NO SUCH LINE")))
        if r is None:
            P("major", "conflict", "out_of_enum citation %s does not exist" % s)
        elif not value_present(c["value"], r[2]):
            P("minor", "conflict", "out_of_enum %s: value %r not literally on %s" % (c["symbol"], c["value"], s))

# ---------------------------------------------------------------- tag census
print()
print("=" * 78)
print("H. TAG CENSUS OF THE STUDY ITSELF (is 'zero [LIT]' selection or fact?)")
print("=" * 78)
for t in ("[ASSUMED]", "[DERIVED]", "[DATASHEET]", "[SIB]", "[LIT]", "[PAPER]", "[MEASURED]"):
    per = {k: raw[k].count(t) for k in sorted(STUDY)}
    print("  %-12s total=%4d  %s" % (t, sum(per.values()), per))

# ---------------------------------------------------------------- write outputs
csvp = os.path.join(OUTDIR, "adv_check_derivations.csv")
with open(csvp, "w", encoding="utf-8", newline="") as fh:
    fh.write("check,mine,ledger,delta,rel_delta,tol,unit,passed,note\n")
    for r in rows:
        fh.write('"%s",%.12g,%.12g,%.6e,%.6e,%.1e,%s,%s,"%s"\n' %
                 (r["check"], r["mine"], r["ledger"], r["delta"], r["rel"], r["tol"],
                  r["unit"], r["passed"], r["note"]))
mfp = os.path.join(OUTDIR, "adv_check_derivations.manifest.json")
json.dump({
    "schema": "adv_check/v1",
    "generator": "_flight_sil/tools/_verify_scratch/adv_check.py",
    "python": sys.version.split()[0],
    "numpy": NPV,
    "seeds": {"python_random": 0, "numpy": 0},
    "deterministic": "no stochastic step; pure function of the inputs",
    "inputs": {
        "flight_params.json": {"sha256": sha(LEDGER)},
        "flight_params.manifest.json": {"sha256": sha(MANIFEST)},
        "quality_calibration.json": {"sha256": sha(QCAL)},
        **{fn: {"sha256": sha(os.path.join(STUDY_DIR, fn)),
                "lines": len(lines[k]) - (1 if raw[k].endswith("\n") else 0)}
           for k, fn in STUDY.items()},
    },
    "row_counts": {"derivation_rows": len(rows),
                   "derivation_rows_passed": sum(1 for r in rows if r["passed"]),
                   "ledger_self_checks_audited": len(sc),
                   "parameter_citations_checked": 2 * len(params) - 1,
                   "distinct_cited_lines": len(cited_pairs),
                   "inline_citation_refs_checked": inline_n,
                   "problems": len(problems)},
}, open(mfp, "w", encoding="utf-8"), indent=2)

print()
print("=" * 78)
print("VERDICT INPUTS")
print("=" * 78)
print("derivation rows: %d, failed: %d" % (len(rows), sum(1 for r in rows if not r["passed"])))
print("problems found: %d" % len(problems))
for s, t, m in problems:
    print("  [%s/%s] %s" % (s.upper(), t, m))
print("wrote", csvp)
print("wrote", mfp)
sys.exit(1 if any(s == "fatal" for s, _, _ in problems) else 0)
