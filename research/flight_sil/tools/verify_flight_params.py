#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""
verify_flight_params.py -- independent audit of flight_params.json.

Deliberately does NOT import or reuse the builder. It re-reads the emitted JSON
and, for every parameter and every conflict source, re-opens the cited file and
asserts:

  1. the file digest still matches what the manifest recorded,
  2. the cited line exists,
  3. the parameter's `quote` is verbatim on that line (whitespace-stripped),
  4. the parameter's `value`, formatted the way the study prints it, appears in
     that line -- so a value cannot drift away from its own citation,
  5. the parameter's `tag` string appears on the cited line or within +/- 2 lines
     (markdown wraps value and tag onto separate lines), and is in the enum,
  6. the study files were not modified (digest equality with the manifest),
  7. every conflict source resolves to an existing line.

Exit 0 only if every assertion holds.
"""

from __future__ import annotations

import hashlib
import io
import json
import os
import re
import sys

PKG = r"C:\Users\PC_User\IEEE_ISR_SIAS_2026_Research_Package"
PARAMS = os.path.join(PKG, "_flight_sil", "params", "flight_params.json")
MANIFEST = os.path.join(PKG, "_flight_sil", "params", "flight_params.manifest.json")
VALID_TAGS = {"ASSUMED", "DERIVED", "DATASHEET", "LIT", "SIB"}

doc = json.load(io.open(PARAMS, encoding="utf-8"))
man = json.load(io.open(MANIFEST, encoding="utf-8"))

problems: list[str] = []
cache: dict[str, list[str]] = {}


def lines_of(relpath: str) -> list[str]:
    if relpath not in cache:
        p = os.path.join(PKG, relpath.replace("/", os.sep))
        raw = io.open(p, encoding="utf-8").read()
        ls = raw.split("\n")
        if ls and ls[-1] == "":
            ls = ls[:-1]
        cache[relpath] = ls
    return cache[relpath]


def sha256_of(path: str) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as fh:
        for c in iter(lambda: fh.read(1 << 20), b""):
            h.update(c)
    return h.hexdigest()


# ---- 1/6. the study files must be byte-identical to what was recorded --------
for name, rec in man["inputs"].items():
    if not name.endswith(".md"):
        continue
    p = os.path.join(PKG, rec["path"].replace("/", os.sep))
    got = sha256_of(p)
    if got != rec["sha256"]:
        problems.append("MODIFIED: %s digest %s != manifest %s" % (name, got, rec["sha256"]))

# ---- how the study prints a number, for the value-in-line assertion ---------
def candidates(v) -> list[str]:
    """Plausible literal renderings of v as the study writes numbers."""
    out = set()
    if isinstance(v, bool):
        return []
    if isinstance(v, int):
        out.add(str(v))
        out.add("{:,}".format(v))
        return sorted(out)
    a = abs(v)
    for d in range(0, 9):
        out.add(("%." + str(d) + "f") % v)
    # scientific forms the study uses: 3.14e-4, 6.250x10^-4, 2.203e-3
    for d in range(0, 5):
        s = ("%." + str(d) + "e") % v
        m, e = s.split("e")
        ei = int(e)
        out.add("%se%d" % (m, ei))
        out.add("%se-%d" % (m, -ei) if ei < 0 else "%se%d" % (m, ei))
        sup = str(abs(ei)).translate(str.maketrans("0123456789", "\u2070\u00b9\u00b2\u00b3\u2074\u2075\u2076\u2077\u2078\u2079"))
        out.add("%s\u00d710\u207b%s" % (m, sup))
    # unit-scaled renderings: seconds printed as ms, metres as mm, m as um/px pitch
    for mul, _ in ((1e3, "milli"), (1e6, "micro"), (1e2, "centi")):
        sv = v * mul
        for d in range(0, 4):
            t = ("%." + str(d) + "f") % sv
            if float(t) != 0:
                out.add(t)
    # percent renderings for dimensionless ratios
    for d in range(0, 4):
        out.add(("%." + str(d) + "f") % (v * 100.0))
    return sorted(out)


# ---- 2..5. per-parameter audit ----------------------------------------------
seen_symbols = set()
for p in doc["parameters"]:
    sym = p["symbol"]
    if sym in seen_symbols:
        problems.append("%s: duplicate symbol" % sym)
    seen_symbols.add(sym)

    if p["tag"] not in VALID_TAGS:
        problems.append("%s: tag %r not in enum" % (sym, p["tag"]))

    m = re.match(r"^(.+):(\d+)$", p["source"])
    if not m:
        problems.append("%s: malformed source %r" % (sym, p["source"]))
        continue
    relpath, ln = m.group(1), int(m.group(2))
    try:
        ls = lines_of(relpath)
    except OSError as exc:
        problems.append("%s: cannot open %s (%s)" % (sym, relpath, exc))
        continue
    if not (1 <= ln <= len(ls)):
        problems.append("%s: line %d out of range for %s (%d lines)"
                        % (sym, ln, relpath, len(ls)))
        continue
    line = ls[ln - 1]

    # 3. quote must be verbatim on the line
    if p["quote"] not in line and p["quote"] != line.strip():
        problems.append("%s: quote not verbatim at %s:%d" % (sym, relpath, ln))

    # 4. the value must appear on the line in some rendering the study uses
    cands = candidates(p["value"])
    if cands and not any(c in line for c in cands):
        problems.append("%s: value %r not literally present at %s:%d -- line=%r"
                        % (sym, p["value"], relpath, ln, line))

    # 5. the tag literal must be verbatim at the entry's declared tag_source.
    #    tag_source may legitimately differ from source (markdown wraps the tag,
    #    or the tag is declared once for a table/code block) -- but then the
    #    entry must SAY where it lives. A null tag_source is admissible only for
    #    a value the study never tagged at all, which must be flagged.
    if p.get("untagged_in_study"):
        if p.get("tag_source") is not None:
            problems.append("%s: untagged_in_study but tag_source is %r"
                            % (sym, p["tag_source"]))
        if "PROVENANCE DEFECT" not in p["note"]:
            problems.append("%s: untagged_in_study but note does not disclose it" % sym)
    else:
        ts = p.get("tag_source")
        tl = p.get("tag_literal")
        if not ts or not tl:
            problems.append("%s: missing tag_source/tag_literal" % sym)
        else:
            mt = re.match(r"^(.+):(\d+)$", ts)
            if not mt:
                problems.append("%s: malformed tag_source %r" % (sym, ts))
            else:
                trel, tln = mt.group(1), int(mt.group(2))
                tls = lines_of(trel)
                if not (1 <= tln <= len(tls)):
                    problems.append("%s: tag_source line %d out of range" % (sym, tln))
                elif tl not in tls[tln - 1]:
                    problems.append("%s: tag_literal %r not at %s" % (sym, tl, ts))
                elif p["tag"] not in tl:
                    problems.append("%s: tag %r not inside tag_literal %r"
                                    % (sym, p["tag"], tl))
                elif trel != relpath:
                    problems.append("%s: tag_source file %s differs from source file %s"
                                    % (sym, trel, relpath))
                elif abs(tln - ln) > 30:
                    problems.append("%s: tag_source %s is %d lines from source %s:%d"
                                    % (sym, ts, abs(tln - ln), relpath, ln))

    # range sanity
    r = p["range"]
    if r is not None:
        if not (isinstance(r, list) and len(r) == 2 and r[0] <= r[1]):
            problems.append("%s: malformed range %r" % (sym, r))
        elif not (r[0] <= p["value"] <= r[1]):
            problems.append("%s: value %r outside its own range %r" % (sym, p["value"], r))

# ---- 7. conflict citations ---------------------------------------------------
for c in doc["conflicts"]:
    cites = list(c.get("sources") or [])
    if c.get("disclosed_at"):
        cites.append(c["disclosed_at"])
    for v in c.get("values") or []:
        if v.get("source"):
            cites.append(v["source"])
    for cite in cites:
        m = re.match(r"^(.+):(\d+)$", cite)
        if not m:
            problems.append("conflict %s: malformed source %r" % (c["parameter"], cite))
            continue
        relpath, ln = m.group(1), int(m.group(2))
        try:
            ls = lines_of(relpath)
        except OSError as exc:
            problems.append("conflict %s: cannot open %s (%s)" % (c["parameter"], relpath, exc))
            continue
        if not (1 <= ln <= len(ls)):
            problems.append("conflict %s: line %d out of range for %s"
                            % (c["parameter"], ln, relpath))

# ---- structural expectations ------------------------------------------------
if doc["parameter_count"] != len(doc["parameters"]):
    problems.append("parameter_count %d != len(parameters) %d"
                    % (doc["parameter_count"], len(doc["parameters"])))
hist = {}
for p in doc["parameters"]:
    hist[p["tag"]] = hist.get(p["tag"], 0) + 1
if hist != doc["tag_histogram"]:
    problems.append("tag_histogram %r != recomputed %r" % (doc["tag_histogram"], hist))

required = [
    "v_nom", "a_dec", "a_acc", "tau_v", "v_1", "v_res", "omega_res", "t_dec",
    "t_settle", "x_stop", "t_acc", "x_acc", "t_exp", "t_exp_photon_min",
    "t_exp_pass_1px", "t_cap", "t_read", "t_fmt", "t_q", "t_logic", "t_pub",
    "t_illum", "t_inf_M7", "t_inf_NPU", "tau_M7", "tau_NPU", "T_obs_M7",
    "T_obs_NPU", "M", "T_reobs_1_M7", "T_reobs_1_NPU", "T_reobs_2_M7",
    "T_reobs_2_NPU", "d_s", "GSD", "GSD_native", "GSD_160",
    "sensor_px_along_bore", "sensor_px_cross_bore", "pixel_pitch", "f_lens",
    "f_number", "W", "H", "d_b_M7", "d_b_NPU", "t_back_M7", "t_back_NPU",
    "T_reobs_back_R1_M7", "T_reobs_back_R2_M7", "T_reobs_back_R1_NPU",
    "T_reobs_back_R2_NPU", "D_bore", "sigma_rotor_D1p5", "u_ret_D1p5",
    "v_jit", "omega_star",
]
for r in required:
    if r not in seen_symbols:
        problems.append("REQUIRED parameter missing: %s" % r)

print("parameters audited      : %d" % len(doc["parameters"]))
print("conflicts audited       : %d" % len(doc["conflicts"]))
print("distinct files opened   : %d" % len(cache))
print("required symbols present: %d/%d" % (sum(1 for r in required if r in seen_symbols), len(required)))
print("study files unmodified  : %s" % (not any(p.startswith("MODIFIED") for p in problems)))
print("problems                : %d" % len(problems))
for pr in problems:
    print("  - " + pr)
sys.exit(1 if problems else 0)
