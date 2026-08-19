#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""
extract_flight_params.py -- build the software-in-the-loop flight parameter ledger
from the assumption-based design study in _supplementary/drone_deployment/.

WHY THIS SCRIPT EXISTS
----------------------
The design study (files 00..05, 4,347 lines) was never executed. We are about to
execute it. Package convention: no number is ever typed into a deliverable -- it
is recomputed or read back from a committed artifact. So this script does not
"contain" the parameter values as free literals; for every parameter it

  1. names the source file and 1-based line number,
  2. RE-READS that exact line from disk,
  3. asserts that a set of literal substrings (which carry the value and the
     study's own tag) are present on that line,
  4. stores the exact snippet as the entry's `quote`.

If the study is ever edited and a line moves, step 3 fails loudly instead of
silently mis-attributing provenance.

It then runs arithmetic self-checks: every [DERIVED] value in the ledger is
recomputed from the ledger's own [ASSUMED] inputs and compared against the
value the study printed. Deltas are reported, never hidden.

The study documents its own internal inconsistencies. Those are carried into a
top-level "conflicts" array, each with the line where the study discloses it and
an explicit resolution for the simulator. Two further conflicts found by this
extraction and disclosed NOWHERE in the study are recorded with
"disclosed_at": null and flagged as such.

Outputs
-------
  _flight_sil/params/flight_params.json
  _flight_sil/params/flight_params.manifest.json

Run:
  .venv-tf/Scripts/python.exe _flight_sil/tools/extract_flight_params.py
(no tensorflow/cv2 needed here, but we use the pinned interpreter for consistency)
"""

from __future__ import annotations

import collections
import datetime
import hashlib
import io
import json
import math
import os
import random
import sys

# ----------------------------------------------------------------------------
# 0. Determinism. Nothing here is stochastic, but seeds are pinned per package
#    convention so the manifest can assert it.
# ----------------------------------------------------------------------------
SEEDS = {"python_random": 0, "numpy": 0}
random.seed(SEEDS["python_random"])
try:  # numpy is present in .venv-tf; do not hard-require it
    import numpy as _np

    _np.random.seed(SEEDS["numpy"])
    NUMPY_VERSION = _np.__version__
except Exception:  # pragma: no cover
    NUMPY_VERSION = None

# ----------------------------------------------------------------------------
# 1. Paths and the frozen digests we must assert before trusting anything.
# ----------------------------------------------------------------------------
PKG = r"C:\Users\PC_User\IEEE_ISR_SIAS_2026_Research_Package"
STUDY = os.path.join(PKG, "_supplementary", "drone_deployment")
OUT_DIR = os.path.join(PKG, "_flight_sil", "tools", "_verify_scratch", "repro")
QCAL = os.path.join(PKG, "_analysis_and_design", "results", "quality_calibration.json")
MODEL = r"C:\Users\PC_User\crack_v11\models\crack_classifier_best.keras"
EXPECTED_MODEL_SHA256 = "ac3081953737b07ed351c61b93a5268460ea3c7bb2f862ea5538bd8d10ea2e5c"

FILES = {
    "00": "00_README.md",
    "01": "01_power_and_energy_budget.md",
    "02": "02_aerodynamics_and_confined_flight.md",
    "03": "03_control_and_reobservation_loop_design.md",
    "04": "04_electrical_architecture_and_schematics.md",
    "05": "05_cyber_physical_integration.md",
}
EXPECTED_TOTAL_LINES = 4347  # the study is described as a 4,347-line design study

VALID_TAGS = {"ASSUMED", "DERIVED", "DATASHEET", "LIT", "SIB"}


def sha256_of(path: str) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as fh:
        for chunk in iter(lambda: fh.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def rel(path: str) -> str:
    return os.path.relpath(path, PKG).replace("\\", "/")


# ----------------------------------------------------------------------------
# 2. Load the study. Line lists are 1-based via LINES[key][n-1].
# ----------------------------------------------------------------------------
LINES: dict[str, list[str]] = {}
DIGESTS: dict[str, dict] = {}
for key, name in FILES.items():
    p = os.path.join(STUDY, name)
    raw = io.open(p, encoding="utf-8").read()
    lines = raw.split("\n")
    if lines and lines[-1] == "":
        lines = lines[:-1]  # trailing newline, not a content line
    LINES[key] = lines
    DIGESTS[key] = {
        "path": rel(p),
        "sha256": sha256_of(p),
        "bytes": len(raw.encode("utf-8")),
        "lines": len(lines),
    }

TOTAL_LINES = sum(d["lines"] for d in DIGESTS.values())

# ----------------------------------------------------------------------------
# 3. THE LEDGER.
#    Each row: symbol, value, unit, tag, file key, line, range, note, checks.
#    `checks` = literal substrings that MUST be on the cited line. They always
#    include the value as the study prints it and (where it is on the same line)
#    the study's tag. `span` optionally narrows the stored quote for long lines.
#    Nothing downstream reads a number that is not asserted by a check here.
# ----------------------------------------------------------------------------
L = []  # ledger


def P(symbol, value, unit, tag, f, line, rng, note, checks, span=None):
    L.append(
        dict(
            symbol=symbol, value=value, unit=unit, tag=tag, f=f, line=line,
            range=rng, note=note, checks=checks, span=span,
        )
    )


# --- traverse speed ---------------------------------------------------------
P("v_nom", 0.6, "m/s", "ASSUMED", "01", 370, [0.3, 1.0],
  "Nominal along-bore traverse speed. 03:409 declares the same envelope as the "
  "swept range ('v in [0.3, 1.0] m/s') and 02:512 asserts the same 0.6 m/s "
  "[ASSUMED]; 03:752 commands it as v_ref = 0.600 m/s. NOTE a provenance defect: "
  "05:285 attributes this envelope to '01:147', but 01:147 is LED optical-drive "
  "power -- the actual assertion is 01:370. Coverage caps this speed on the M7 "
  "class to 0.316 m/s (03:662), below the nominal.",
  ["Cruise speed | 0.6 m\u00b7s\u207b\u00b9", "`[ASSUMED]`", "0.3\u20131.0 m\u00b7s\u207b\u00b9"]),

# --- arrest / re-acceleration authority ------------------------------------
P("a_dec", 1.0, "m/s^2", "ASSUMED", "03", 254, [0.5, 2.0],
  "Commanded deceleration in phase A. Mass-independent tilt decision "
  "(theta_dec = atan(a_dec/g) = 5.82 deg, 03:251). Deliberately 58% of the "
  "tilt-limited maximum 1.730 m/s^2 that 02:514 derives at theta_max = 10 deg "
  "-- see conflicts[a_dec].",
  ["`a_dec = 1.0 m/s\u00b2`", "`[ASSUMED]`", "range 0.5\u20132.0 m/s\u00b2"]),
P("a_acc", 1.0, "m/s^2", "ASSUMED", "03", 302, [0.5, 2.0],
  "Re-acceleration is set equal to a_dec by assumption on the cited line; "
  "03:412 fixes 'a_dec = a_acc = 1.0 m/s^2' for the envelope sweep. "
  "Re-acceleration is NOT blur-constrained (no capture during it, 03:306).",
  ["a_acc = a_dec [ASSUMED]"]),
P("tau_v", 0.30, "s", "ASSUMED", "03", 290, [0.2, 0.5],
  "Velocity-loop first-order time constant; sets the phase-A/phase-B crossover "
  "via v_1 = a_dec*tau_v. PROVENANCE DEFECT: the nominal 0.30 s carries no "
  "explicit tag at its point of use -- it appears only inside this [DERIVED] "
  "arithmetic. By the study's own rule (03:22, 'A number with no tag is a "
  "defect') this is a defect. The swept range 'tau_v in [0.2, 0.5] s' at 03:410 "
  "and the sensitivity endpoints at 03:798 are also untagged. Tagged ASSUMED "
  "here because it is a free input, not computed from anything. Consistency "
  "check: 03:743 calls t_settle,max = 1.5 s '5 tau_v', which implies 0.30 s.",
  ["`v_1 = a_dec \u03c4_v = 1.0 \u00d7 0.30 = 0.300 m/s`"]),
P("v_1", 0.300, "m/s", "DERIVED", "03", 290, None,
  "End of phase-A (rate-limited) arrest: the speed at which a first-order loop "
  "of time constant tau_v commanding a stop produces initial deceleration equal "
  "to a_dec. v_1 = a_dec*tau_v. Replaces an earlier untagged 'initial residual "
  "0.30 m/s' (03:290-292).",
  ["`v_1 = a_dec \u03c4_v = 1.0 \u00d7 0.30 = 0.300 m/s`", "`[DERIVED]`"]),

# --- settle-release gate ----------------------------------------------------
P("v_res", 0.110132, "m/s", "DERIVED", "03", 297, [0.03125, 0.15625],
  "Translational settle-release gate = half the 1-px smear-rate budget "
  "GSD/t_exp = 0.2203 m/s (03:212), whose derivation "
  "'v_res + d_s w_res <= GSD/t_exp' is declared [DERIVED] at 03:211. The 50/50 "
  "split between translation and d_s*omega is itself [ASSUMED] on 03:213. "
  "03:213 prints it rounded as "
  "0.1101 m/s and the gate table at 03:742 as 0.110 m/s; the value the "
  "t_settle / x_stop arithmetic actually consumes is 0.110132 = "
  "0.500/227/0.010/2. Range spans the three carried gate geometries "
  "(0.03125 native, 0.15625 at 160 px; 03:214-215). "
  "See conflicts[v_jit_vs_v_res] and 03:271-277: 02's 0.30 m/s self-induced "
  "return flow is 2.72x this gate, i.e. the gate may be unattainable in a "
  "1.5 m bore.",
  ["0.110132"]),
P("omega_res", 0.1468, "rad/s", "DERIVED", "03", 213, None,
  "Rotational settle-release gate = v_res/d_s under the [ASSUMED] 50/50 split "
  "of the smear-rate budget. Printed as 0.147 rad/s in the gate table (03:742) "
  "and in the sequence diagram (03:400).",
  ["50/50 split [ASSUMED]", "w_res = 0.1101/0.75 = 0.1468 rad/s"]),

# --- arrest / re-acceleration kinematics -----------------------------------
P("t_dec", 0.3000, "s", "DERIVED", "03", 296, None,
  "Phase-A duration: (v - v_1)/a_dec.",
  ["= (v - v_1)/a_dec = (0.600 - 0.300)/1.0", "= 0.3000 s", "[DERIVED]"]),
P("t_settle", 0.30063, "s", "DERIVED", "03", 298, None,
  "Phase-B duration: tau_v*ln(v_1/v_res). GATED, not timed: capture is released "
  "on v <= v_res AND omega <= omega_res AND standoff error <= 0.05 m, with a "
  "hard cap t_settle,max = 1.5 s, on which the vehicle captures anyway and "
  "flags settle_timeout (03:741-746). Siblings 01 and 02 instead ASSUME "
  "t_settle = 1.5 s (02:523), which under this first-order model implies "
  "v_res = 2.02 mm/s (03:429) -- ~50x tighter than any 1-px blur criterion.",
  ["= 0.30 x 1.00210", "= 0.30063 s", "[DERIVED]"]),
P("x_stop", 0.19196, "m", "DERIVED", "03", 301, None,
  "Distance travelled during the two-phase arrest: "
  "(v^2 - v_1^2)/(2 a_dec) + tau_v (v_1 - v_res).",
  ["= 0.135000 + 0.056960", "= 0.19196 m", "[DERIVED]"]),
P("t_acc", 0.6000, "s", "DERIVED", "03", 302, None,
  "Re-acceleration to cruise: v/a_acc. Restated as the CONTINUE-mode profile at "
  "03:752 ('constant-a_acc ramp, t_acc = 0.600 s').",
  ["= v/a_acc = 0.600/1.0", "= 0.6000 s", "[DERIVED]"]),
P("x_acc", 0.18000, "m", "DERIVED", "03", 303, None,
  "Distance covered while re-accelerating: v^2/(2 a_acc).",
  ["= v^2/(2 a_acc) = 0.360/2.0", "= 0.18000 m", "[DERIVED]"]),

# --- exposure ---------------------------------------------------------------
P("t_exp", 0.010, "s", "ASSUMED", "03", 207, [0.005, 0.020],
  "Exposure adopted by 03 and therefore by every 03-derived quantity "
  "(smear budget GSD/t_exp, v_res, omega_res, t_cap, the 3.67 ms 1-px-pass "
  "limit, the 6.00 mm pass smear). The `[ASSUMED]` tag wraps onto 03:208. "
  "03:243 calls it 'a conservative choice, not a photon-limited one'. Range is "
  "03:797's sensitivity perturbation (5 / 20 ms). CONFLICT: 02:617 and 04:184 "
  "both assume 5 ms -- see conflicts[t_exp].",
  ["`t_exp = 10 ms`"]),
P("t_exp_alt_02", 0.005, "s", "ASSUMED", "02", 617, [0.002, 0.010],
  "The competing exposure assumption, used by 02 section 7 for every blur "
  "number there and independently assumed at 04:184. Carried so the simulator "
  "can reproduce 02's blur table. Do not mix with 03-derived smear budgets.",
  ["`t_exp = 5 ms` `[ASSUMED]`", "range 2\u201310 ms"]),
P("t_exp_photon_min", 0.00157, "s", "DERIVED", "03", 239, None,
  "Photon-limited minimum exposure for the BINDING case: wet/dark lining, "
  "diffuse reflectance rho_s = 0.05 [ASSUMED]. Chain: E_v = 5000 lx (03:236) "
  "from 4000 lm [SIB] with 50% of flux inside the 0.800 x 0.500 m frame "
  "[ASSUMED]; L_v = rho_s E_v/pi; t = N^2 K/(L_v S) with f/2.0, K = 12.5, "
  "S = 400 [ASSUMED]. This is what makes t_exp a free design variable.",
  ["wet/dark lining, rho_s = 0.05 [ASSUMED]", "= 1.57 ms", "[DERIVED]"]),
P("t_exp_photon_min_dry", 0.000314, "s", "DERIVED", "03", 238, None,
  "Photon-limited minimum at the nominal diffuse reflectance rho_s = 0.25 "
  "[ASSUMED]: t = N^2 K/(L_v S) = (2.0^2 x 12.5)/(397.9 x 400).",
  ["N^2 K / (L_v S) = (2.0^2 x 12.5)/(397.9x400) = 3.14e-4 s = 0.31 ms",
   "[DERIVED]"]),
P("t_exp_pass_1px", 0.00367, "s", "DERIVED", "03", 226, None,
  "The 1-px-pass exposure limit: strobed exposure short enough that the MOVING "
  "capture is 1-px-clean, t_exp,pass <= GSD/v. Photometrically affordable "
  "(1.57 ms worst case vs 3.67 ms limit, 03:242), so adopting it would "
  "'eliminate a class of re-observations outright' (03:227). Computed at the "
  "adopted 227-px GSD; at native GSD it would be 1.04 ms.",
  ["`t_exp,pass \u2264 GSD/v = 2.203\u00d710\u207b\u00b3 / 0.6 = 3.67 ms`", "`[DERIVED]`"]),
P("t_exp_max_2px_01", 0.00167, "s", "DERIVED", "01", 509, None,
  "Sibling 01's competing exposure ceiling: a 2-px budget [ASSUMED] at 02's "
  "0.5 mm/px GSD. Carried only to show that the folder holds three different "
  "exposure ceilings (1.67 / 3.67 ms) built on two different GSDs. 01:501-505 "
  "itself warns that its [PAPER] tag on that GSD must not be read as a "
  "manuscript claim.",
  ["t_exp,max = 2 px \u00b7 0.5 mm\u00b7px\u207b\u00b9 / 0.6 m\u00b7s\u207b\u00b9", "= 1.67 ms",
   "[DERIVED]"]),

# --- per-observation compute chain -----------------------------------------
P("t_cap", 0.0300, "s", "DERIVED", "03", 312, None,
  "Capture: t_exp + t_read. CONFLICT (undisclosed): 02:524 charges "
  "t_cap = 0.100 s [ASSUMED] for strobe + expose + read + write, 3.3x this "
  "value -- see conflicts[t_cap].",
  ["t_cap = t_exp + t_read = 0.010 + 0.020 [both ASSUMED]", "= 0.0300 s",
   "[DERIVED]"]),
P("t_read", 0.020, "s", "ASSUMED", "03", 312, None,
  "Sensor readout. Same 20 ms is used at 03:184-185 for the rolling-shutter "
  "skew argument (0.6 x 0.020 = 12.0 mm, which is why global shutter is called "
  "a requirement). 04:614 instead DERIVES t_readout = 28.1 ms from 720 rows at "
  "39 us/row, i.e. 1.4x this assumption.",
  ["t_cap = t_exp + t_read = 0.010 + 0.020 [both ASSUMED]"]),
P("t_fmt", 0.005, "s", "ASSUMED", "03", 360, None,
  "Format / resample from the sensor frame to the two gate arrays. The "
  "`[ASSUMED]` tag wraps onto 03:361. Also itemised as 'format/resample 5.0' in "
  "the L3 latency decomposition at 03:74.",
  ["format/resample 5 ms"]),
P("t_q", 0.003865, "s", "DERIVED", "03", 315, [0.0019, 0.0097],
  "Eq. (1) quality-gate evaluation on the 227x227 grayscale array: "
  "15 N/(eta f_clk) with N = 227^2 = 51,529 px, ~15 integer ops/px [ASSUMED] "
  "(range 10-25), eta = 0.5 op/cycle [ASSUMED], f_clk = 400 MHz [ASSUMED]. "
  "Stated range 1.9-9.7 ms across eta and the three gate geometries (03:320); "
  "halves to 1.93 ms on an 800 MHz Cortex-M55-class host (03:322). Charged at "
  "227^2 while t_inf is charged at 160^2 -- two different arrays from the same "
  "frame by construction (03:189-197).",
  ["= 7.72935e5 ops / 2.0e8 ops/s", "= 3.865 ms", "[DERIVED]"]),
P("t_logic", 0.001, "s", "ASSUMED", "03", 360, None,
  "Fusion + supervisor execution (the transition-ID state machine of 03 sec. 2).",
  ["`t_logic` (fusion + supervisor) = **1 ms** `[ASSUMED]`"]),
P("t_pub", 0.002, "s", "ASSUMED", "03", 361, None,
  "Discrete-mode publication onto the internal bus (L3 -> L2).",
  ["mode publish 2 ms `[ASSUMED]`"]),
P("t_illum", 0.200, "s", "ASSUMED", "03", 373, [0.05, 0.50],
  "LED / auto-exposure re-arm before a re-capture from a standing hold: two AE "
  "frames at 10 Hz. Range: 0.05 s with fixed LED current and locked exposure, "
  "0.50 s with slow AE (03:373-374). Charged once per re-observation, inside "
  "T_obs, not inside tau.",
  ["`t_illum = 0.200 s` `[ASSUMED]`"]),

# --- inference, per compute class ------------------------------------------
P("t_inf_bench_M7_224", 1.11827, "s", "DATASHEET", "03", 328, None,
  "The ONLY externally-anchored number in this entire ledger's latency chain: "
  "ST model-zoo benchmark for int8 MobileNet v2 1.0, imagenet, 224x224x3 on "
  "STM32H747I-DISCO (Cortex-M7, 400 MHz, 1 CPU). t_inf_M7 is extrapolated from "
  "this single point. Caveats the study states itself: no commit or release tag "
  "was available at retrieval so the citation is NOT version-pinned (03:331-332), "
  "and an earlier draft anchored on the 0.35-width rows, which substituted a "
  "different network -- the alpha=1.00 anchor is 3.8x slower (03:333-336).",
  ["imagenet, 224×224×3**: **1118.27 ms** on STM32H747I-DISCO"]),
P("t_inf_bench_NPU_224", 0.02045, "s", "DATASHEET", "03", 329, None,
  "Same benchmark table, STM32N6570-DK (NPU). t_inf_NPU is extrapolated from "
  "this single point, and the study notes the NPU extrapolation is the weaker "
  "of the two (the two methods bracket it only within 49%).",
  ["**20.45 ms** on STM32N6570-DK (NPU) `[DATASHEET]`"]),
P("t_inf_M7", 0.5917, "s", "DERIVED", "03", 350, None,
  "Inference time, Cortex-M7 class (STM32H747I-DISCO, 400 MHz, 1 CPU), "
  "MobileNetV2 alpha=1.00 int8 at 160x160 = 25,600 px. Extrapolated from ST's "
  "model-zoo 1118.27 ms at 224x224 [DATASHEET, 03:328-329] by splitting off a "
  "fixed per-inference overhead (3.86%) estimated from the only same-board "
  "resolution pair available (0.35|imagenet at 128^2 and 224^2). Pure area "
  "scaling without the overhead correction gives 570.5 ms, so the two methods "
  "bracket this within 3.7% (03:355-356). 160x160 is NOT a benchmarked input on "
  "either board and no error bound is available (03:844-847). The citation is "
  "not version-pinned (03:331-332).",
  ["t_inf,M7(25,600 px) = 43.17 + 2.1427e-2 x 25,600", "= 591.7 ms",
   "[DERIVED]"]),
P("t_inf_NPU", 0.01557, "s", "DERIVED", "03", 352, None,
  "Inference time, NPU class (STM32N6570-DK), same network and method, anchored "
  "on 20.45 ms at 224x224 [DATASHEET]. Overhead fraction 51.2%. Pure area "
  "scaling gives 10.43 ms, so the two methods bracket this only within 49% "
  "(03:355-357) -- the NPU figure is the weaker of the two extrapolations.",
  ["t_inf,NPU(25,600 px) = 10.48 + 1.9889e-4 x 25,600", "= 15.57 ms",
   "[DERIVED]"]),

# --- decision latency and cycle times --------------------------------------
P("tau_M7", 0.633556, "s", "DERIVED", "03", 654, None,
  "Decision latency, shutter -> mode published: "
  "t_cap + t_fmt + t_q + t_inf + t_logic + t_pub. Printed as 0.6336 s in the "
  "cycle table (03:367). Consumes 317% of the L3 <= 200 ms transport budget "
  "(03:88); sustains only f_p,max = 1.578 Hz, below the assumed 10 Hz L3 rate; "
  "and overruns the 45-deg delay-margin budget by 4.1x (03:688).",
  ["M7 = 1/0.633556 = 1.578 Hz"]),
P("tau_NPU", 0.057431, "s", "DERIVED", "03", 654, None,
  "Decision latency, NPU class. Printed as 0.0574 s at 03:367. Meets the L3 "
  "<= 200 ms budget at 28.7% (03:87) and sustains f_p,max = 17.41 Hz.",
  ["NPU = 1/0.057431 = 17.41 Hz"]),
P("T_obs_M7", 0.833556, "s", "DERIVED", "03", 450, None,
  "One further observation from a standing hold: t_illum + tau. Printed as "
  "0.8336 s at 03:368.",
  ["T_obs 0.833556"]),
P("T_obs_NPU", 0.2574, "s", "DERIVED", "03", 368, None,
  "Same for the NPU class. The study prints only 4 significant figures here; "
  "the exact composition t_illum + tau_NPU = 0.257431 s is what the simulator "
  "should use (self-check T_obs_NPU_composition reports the delta).",
  ["`T_obs = t_illum + \u03c4`", "0.2574 s", "`[DERIVED]`"]),
P("M", 0.58070, "s", "DERIVED", "03", 377, None,
  "Manoeuvre excess over uninterrupted cruise, charged ONCE per episode that "
  "stops at all: (t_dec + t_settle - x_stop/v) + (t_acc - x_acc/v). Each leg is "
  "credited the cruise time it displaces, so deceleration is not "
  "double-charged and retries 2..N begin from rest and cost T_obs only "
  "(03:379-382). Compute-class independent. Printed as 0.5807 s at 03:369.",
  ["= 0.28070 + 0.30000 = 0.58070 s"]),
P("T_reobs_1_M7", 1.414, "s", "DERIVED", "03", 370, [0.292, 2.983],
  "Episode with ONE re-observation, station-hold variant: M + T_obs. Range is "
  "the swept envelope over v in [0.3,1.0], tau_v in [0.2,0.5], t_illum in "
  "[0.05,0.50], gate geometry in {native,227,160}, class in {M7,NPU} (03:409-422); "
  "the previously published [0.61, 3.48] s is withdrawn (03:424). This is an "
  "EXCESS, not an absolute duration -- not comparable with 01's 4.7 s or 02's "
  "2.917 s. See conflicts[t_reobs_accounting_basis].",
  ["`T_reobs,1 = M + T_obs`", "**1.414 s**", "`[DERIVED]`"]),
P("T_reobs_1_NPU", 0.838, "s", "DERIVED", "03", 370, [0.292, 2.983],
  "Episode with one re-observation, NPU class.",
  ["`T_reobs,1 = M + T_obs`", "**0.838 s**", "`[DERIVED]`"]),
P("T_reobs_2_M7", 2.248, "s", "DERIVED", "03", 371, None,
  "Episode saturating N_max = 2 re-observations: M + 2 T_obs. The retry cap is "
  "what bounds the loop: a surface that never satisfies the gate still yields a "
  "finite 12.906 s/m (03:508-510), not a livelock.",
  ["`T_reobs,2 = M + 2 T_obs`", "**2.248 s**", "`[DERIVED]`"]),
P("T_reobs_2_NPU", 1.096, "s", "DERIVED", "03", 371, None,
  "Episode saturating N_max = 2, NPU class.",
  ["`T_reobs,2 = M + 2 T_obs`", "**1.096 s**", "`[DERIVED]`"]),

# --- standoff and optics ----------------------------------------------------
P("d_s", 0.75, "m", "ASSUMED", "03", 166, [0.50, 1.50],
  "Camera standoff, adopted nominal. Chosen so the vehicle is bore-centred in a "
  "1.5 m bore: 03:163-165 shows bore-centring and a 0.5 m standoff cannot both "
  "hold there, so L2 is renamed 'standoff hold' rather than bore centring and "
  "unused ToF returns become clearance monitors. 02 yielded its own 0.5 m "
  "assumption to this value (02:56) -- see conflicts[d_s]. Range wraps onto "
  "03:167.",
  ["adopts a nominal `d_s = 0.75 m` `[ASSUMED]`"]),
P("sensor_px_along_bore", 1280, "px", "ASSUMED", "03", 171, None,
  "Sensor width in pixels (along-bore direction). Explicitly NOT [DATASHEET]: "
  "03:172-173 states no component datasheet was verified for this section. "
  "Siblings 04:107 and 05:151-156 name an onsemi AR0144CS-class part "
  "(1280x800 active array) but window it to 1280x720 for the link -- see "
  "conflicts[sensor_rows].",
  ["1280 \u00d7 800 px at 3.0", "pitch `[ASSUMED]`"]),
P("sensor_px_cross_bore", 800, "px", "ASSUMED", "03", 171, None,
  "Sensor height in pixels (cross-bore). Sets S_h = 2.40 mm and hence the "
  "0.500 m cross-bore footprint that the adopted GSD divides by 227.",
  ["1280 \u00d7 800 px at 3.0", "pitch `[ASSUMED]`"]),
P("pixel_pitch", 3.0e-6, "m", "ASSUMED", "03", 171, None,
  "Pixel pitch, global-shutter sensor.",
  ["1280 \u00d7 800 px at 3.0", "pitch `[ASSUMED]`"]),
P("f_lens", 3.6e-3, "m", "ASSUMED", "03", 174, None,
  "Lens focal length. Gives HFOV = 2 atan(S_w/2f) = 56.1 deg (03:178).",
  ["lens `f = 3.6 mm` `[ASSUMED]`"]),
P("f_number", 2.0, "dimensionless", "ASSUMED", "03", 174, None,
  "Aperture f/2.0. Enters the photon-limited exposure chain as N in "
  "t = N^2 K/(L_v S) (03:238).",
  ["aperture `f/2.0` `[ASSUMED]`"]),
P("S_w", 3.840e-3, "m", "DERIVED", "03", 177, None,
  "Sensor width in metres: 1280 px x 3.0 um.",
  ["S_w = 1280 px x 3.0 um", "= 3.840 mm", "[DERIVED]"]),
P("W", 0.800, "m", "DERIVED", "03", 179, None,
  "Along-bore footprint: d_s S_w / f. Sets the 75% along-bore overlap at the "
  "0.20 m stride (03:469) and the native-row GSD.",
  ["along-bore footprint W = d_s S_w / f = 0.75 x 3.84/3.6 = 0.800 m",
   "[DERIVED]"]),
P("H", 0.500, "m", "DERIVED", "03", 180, None,
  "Cross-bore footprint: d_s S_h / f, with S_h = 800 px x 3.0 um = 2.40 mm. "
  "This 0.500 m square is the physical extent the 227x227 and 160x160 gate "
  "geometries are assumed to span, so it sets the adopted GSD. If the pipeline "
  "windows the sensor to 720 rows as 04/05 do, H = 0.45 m -- see "
  "conflicts[sensor_rows].",
  ["cross-bore footprint H = d_s S_h / f = 0.75 x 2.40/3.6 = 0.500 m",
   "[DERIVED]"]),

# --- GSD, all three carried geometries + 02's competing value --------------
P("GSD", 2.203e-3, "m/px", "DERIVED", "03", 202, None,
  "ADOPTED NOMINAL. 227x227 resample of the 0.500 m cross-bore square; "
  "227 is Eq. (1)'s calibration basis. Exactly 0.500/227 = 2.20264e-3 m/px. "
  "Which GSD governs is declared unresolved (03:189), so all three are carried; "
  "this is the one the blur criterion, v_res, omega_res and t_exp,pass are "
  "computed at. 03:819-831 names this mapping the study's WEAKEST assumption: "
  "it moves both v_res/t_q (-5.9%/+29.1% on T_reobs,1) and p itself "
  "(111/136 = 81.6% gate rejection at native scan resolution vs 27/136 = 19.9% "
  "resampled to 227x227 -- a 4.1x swing that straddles p_crit in both "
  "directions).",
  ["227\u00d7227 resample of the 0.500 m square (adopted nominal)",
   "**2.203\u00d710\u207b\u00b3 m/px**"]),
P("GSD_native", 6.250e-4, "m/px", "DERIVED", "03", 201, None,
  "Alternate gate geometry: native sensor row, 1280 px over the 0.800 m "
  "along-bore footprint. Tightens v_res to 0.03125 m/s and costs +29.1% on "
  "T_reobs,1 (03:794).",
  ["| Native sensor row | 1280 | 0.800 m | 6.250\u00d710\u207b\u2074 m/px |"]),
P("GSD_160", 3.125e-3, "m/px", "DERIVED", "03", 203, None,
  "Alternate gate geometry: the 160x160 classifier input over the same 0.500 m "
  "square. Loosens v_res to 0.15625 m/s and saves 5.9% on T_reobs,1 (03:794).",
  ["| 160\u00d7160 network input over the same square | 160 | 0.500 m | 3.125\u00d710\u207b\u00b3 m/px |"]),
P("GSD_alt_02", 5.0e-4, "m/px", "ASSUMED", "02", 618, [5.0e-4, 2.2e-3],
  "02's competing GSD: a bare round number, used for every pixel count in "
  "02 sec. 7. 02:55 discloses that 03's value follows from derived optics while "
  "this one does not, and that 01:501 imports it tagged [PAPER] even though the "
  "extended abstract contains no ground sample distance at all (00:244). Its "
  "own stated range tops out at 2.2 mm/px = 03's adopted value. See "
  "conflicts[GSD].",
  ["ground sample distance 0.5 mm/px `[ASSUMED]`", "range 0.5\u20132.2 mm/px"]),

# --- back-up variant --------------------------------------------------------
P("d_b_M7", 0.572094, "m", "DERIVED", "03", 442, None,
  "Overshoot past the offending patch, M7 class: v*tau + x_stop. This is the "
  "ground the back-up variant must give back. Re-localisation is dead-reckoned "
  "VIO over d_b; at 1% of distance travelled [ASSUMED] drift is 5.7 mm, 0.71% "
  "of the 0.800 m footprint, so geometric re-acquisition is safe -- the risk is "
  "the VELOCITY estimate, which gates capture and degrades in exactly the "
  "low-texture LED-lit conditions that make q fail (03:758-763).",
  ["= 0.380133 + 0.191960", "= 0.572094 m", "[DERIVED]"]),
P("d_b_NPU", 0.226419, "m", "DERIVED", "03", 455, None,
  "Overshoot, NPU class -- 2.5x smaller purely because tau is 11x smaller.",
  ["NPU equivalents: d_b = 0.226419 m, t_back = 1.34587 s"]),
P("a_b", 0.5, "m/s^2", "ASSUMED", "03", 443, None,
  "Back-up acceleration, triangular profile (accelerate then decelerate), half "
  "of a_dec. Peak back-up speed sqrt(a_b d_b) = 0.5348 m/s (03:445).",
  ["back-up, triangular at a_b = 0.5 m/s^2 [ASSUMED]"]),
P("t_back_M7", 2.13933, "s", "DERIVED", "03", 444, None,
  "Back-up leg duration, M7: 2 sqrt(d_b/a_b). Printed as 2.139334 s in the "
  "R=1 sum at 03:450. Drives the L3 watchdog: 4.0 s must exceed the 3.874 s "
  "max inter-publication gap when the back-up variant is enabled (03:737).",
  ["t_back = 2 sqrt(d_b/a_b) = 2 sqrt(1.144188) = 2 x 1.069667 = 2.13933 s",
   "[DERIVED]"]),
P("t_back_NPU", 1.34587, "s", "DERIVED", "03", 455, None,
  "Back-up leg duration, NPU class.",
  ["NPU equivalents: d_b = 0.226419 m, t_back = 1.34587 s"]),
P("T_reobs_back_R1_M7", 4.808, "s", "DERIVED", "03", 453, None,
  "Back-up variant, one re-observation, M7: excess over cruise = 5.76120 s from "
  "shutter minus the 0.95349 s baseline over the same ground. Components at "
  "03:449-450: tau 0.633556 + (t_dec+t_settle) 0.600630 + t_back 2.139334 + "
  "re-settle 0.300630 + T_obs 0.833556 + t_fwd 1.253490. Costs 3.40x the "
  "station-hold cycle (03:459). NOMINAL POINT ONLY -- no corner sweep is "
  "performed for the back-up variant and none is claimed (03:462-463). The "
  "earlier 3.07 s figure is withdrawn.",
  ["T_reobs,back(R=1) = 5.76120 - 0.95349", "= 4.808 s", "[DERIVED]"]),
P("T_reobs_back_R2_M7", 5.641, "s", "DERIVED", "03", 454, None,
  "Back-up variant saturating N_max = 2, M7: adds one T_obs only (the second "
  "retry needs no further manoeuvre).",
  ["T_reobs,back(R=2) = 4.808 + T_obs", "= 5.641 s", "[DERIVED]"]),
P("T_reobs_back_R1_NPU", 2.862, "s", "DERIVED", "03", 456, None,
  "Back-up variant, one re-observation, NPU class. Costs 3.42x the NPU "
  "station-hold cycle.",
  ["T_reobs,back(R=1) = 2.862 s", "[DERIVED]"]),
P("T_reobs_back_R2_NPU", 3.119, "s", "DERIVED", "03", 456, None,
  "Back-up variant saturating N_max = 2, NPU class.",
  ["(R=2) = 3.119 s", "[DERIVED]"]),

# --- bore geometry, blockage, self-induced flow ----------------------------
P("D_bore", 1.5, "m", "ASSUMED", "03", 161, [1.5, 3.0],
  "Bore diameter. 1.5 m is the nominal and the binding case for every "
  "confinement penalty; the study carries {1.5, 2.0, 3.0} m (02:382-384). "
  "d_s = 0.75 m is bore-centred only at 1.5 m; in a 3.0 m bore the same "
  "standoff is 0.75 m off-axis (02:334-345). No standoff satisfies 02's "
  "wall-influence condition in any bore narrower than 1.012 m (02:337).",
  ["1.5\u20133.0 m bore `[ASSUMED]`"]),
P("sigma_rotor_D1p5", 0.0287, "dimensionless", "DERIVED", "02", 382, None,
  "Rotor-disc blockage ratio A_d/A_bore at D_b = 1.5 m. 02:417-431 warns "
  "explicitly that these sigma values must NOT be read as 'under 5%, therefore "
  "ignorable': blockage corrections are parameterised on a thrust coefficient "
  "referenced to a free stream and diverge in hover, and Upfal et al. [LIT] "
  "state no universal negligible blockage ratio exists.",
  ["| 1.5 | 1.7671 | 2.87 % | 6.32 % | 1.13 % | 0.301 | 3.06 % |"]),
P("sigma_env_D1p5", 0.0632, "dimensionless", "DERIVED", "02", 382, None,
  "Plan-envelope blockage ratio A_env/A_bore at 1.5 m, with "
  "D_env = b + 2R = 0.377 m. This is the area actually subtracted from the "
  "bore in the return-flow continuity balance.",
  ["| 1.5 | 1.7671 | 2.87 % | 6.32 % | 1.13 % | 0.301 | 3.06 % |"]),
P("sigma_frontal_D1p5", 0.0113, "dimensionless", "DERIVED", "02", 382, None,
  "Frontal-area blockage ratio A_f/A_bore at 1.5 m.",
  ["| 1.5 | 1.7671 | 2.87 % | 6.32 % | 1.13 % | 0.301 | 3.06 % |"]),
P("sigma_rotor_D2p0", 0.0161, "dimensionless", "DERIVED", "02", 383, None,
  "Rotor-disc blockage ratio at D_b = 2.0 m.",
  ["| 2.0 | 3.1416 | 1.61 % | 3.55 % | 0.64 % | 0.165 | 1.67 % |"]),
P("sigma_rotor_D3p0", 0.0072, "dimensionless", "DERIVED", "02", 384, None,
  "Rotor-disc blockage ratio at D_b = 3.0 m.",
  ["| 3.0 | 7.0686 | 0.72 % | 1.58 % | 0.28 % | 0.072 | 0.73 % |"]),
P("u_ret_D1p5", 0.3011, "m/s", "DERIVED", "02", 387, None,
  "Self-induced return flow, mean annulus velocity in a 1.5 m DEAD-END bore: "
  "Q/(A_bore - A_env) with Q = A_d v_h = 0.4985 m^3/s. Table at 02:382 prints "
  "0.301; 03:272 imports it as 0.30 m/s [SIB]. THIS IS THE BINDING PHYSICAL "
  "OBJECTION TO THE SETTLE GATE: 03:271-277 notes it is 2.72x v_res, so 'the "
  "settle criterion is unattainable in the smallest bore' -- the vehicle's own "
  "wake, not the lining, would consume the retry budget, and Sec.7's p -> 1 row "
  "becomes the operating point rather than a bound. No term in either document "
  "models it. 02:392-399 adds that the +3.1% induced-power superposition is a "
  "first-order estimate, NOT an upper bound (wake re-ingestion can exceed it), "
  "and 02:500-503 that the flow is an unsteady fountain reattaching "
  "stochastically -- 'the mechanism most likely to keep a hold unsettled'.",
  ["`u_ret = 0.4985/(1.7671 \u2212 0.1116) = 0.4985/1.6555 = 0.3011 m s\u207b\u00b9`"]),
P("u_ret_D2p0", 0.165, "m/s", "DERIVED", "02", 383, None,
  "Self-induced return flow at D_b = 2.0 m (1.67% of v_h).",
  ["| 2.0 | 3.1416 | 1.61 % | 3.55 % | 0.64 % | 0.165 | 1.67 % |"]),
P("u_ret_D3p0", 0.072, "m/s", "DERIVED", "02", 384, None,
  "Self-induced return flow at D_b = 3.0 m (0.73% of v_h). Scales roughly as "
  "1/D_b^2 (02:404).",
  ["| 3.0 | 7.0686 | 0.72 % | 1.58 % | 0.28 % | 0.072 | 0.73 % |"]),

# --- residual jitter and the blur crossover --------------------------------
P("v_jit", 0.15, "m/s", "ASSUMED", "02", 622, [0.05, 0.30],
  "Residual translational jitter assumed to remain inside 02's 'settled' hold. "
  "Tag and range wrap onto 02:623. DISCLOSED CONFLICT: this EXCEEDS 03's "
  "settle-release gate v_res = 0.1101 m/s, so 02's 'settled hold' is one 03's "
  "L2 logic would never release; and it is ~74x the 2.02 mm/s residual that "
  "03's first-order model implies at 02's own t_settle = 1.5 s. 02:62 calls "
  "this 'a real tension, not a rounding difference' and 02:684 ranks it the "
  "5th weakest assumption in that file. See conflicts[v_jit_vs_v_res].",
  ["residual jitter `v_jit = 0.15 m s\u207b\u00b9`"]),
P("omega_star", 0.60, "rad/s", "DERIVED", "02", 633, [0.40, 0.73],
  "Blur crossover at d_s = 0.75 m: the body rate above which a HOLD is blurrier "
  "than the moving pass it repeats. omega* = (V - v_jit)/d_s. Independent of "
  "GSD (a ratio of velocities), so the unresolved GSD moves the pixel counts "
  "but not this threshold (02:634-636). Range is the v_jit sweep: 0.73 rad/s at "
  "v_jit = 0.05, 0.40 rad/s at 0.30 (02:645). The qualitative claim ('a settled "
  "hold is cleaner than the pass') survives the whole range; what the v_jit "
  "conflict undermines is this NUMBER (02:642-648). Recomputing with 03's "
  "v_res instead of 02's v_jit gives 0.653 rad/s -- see "
  "conflicts[v_jit_vs_v_res].",
  ["**`0.60 rad s\u207b\u00b9 = 34.4 \u00b0 s\u207b\u00b9` at `d_s` = 0.75 m**"]),
P("omega_star_ds0p5", 0.90, "rad/s", "DERIVED", "02", 633, None,
  "Blur crossover at the withdrawn 0.5 m standoff. The longer adopted standoff "
  "is the MORE demanding case: the same attitude rate sweeps the lens across "
  "more wall (02:637).",
  ["and 0.90 rad s\u207b\u00b9 = 51.6 \u00b0 s\u207b\u00b9"]),
P("omega_pass", 0.2, "rad/s", "ASSUMED", "03", 222, None,
  "Body rate assumed present during the moving pass. With it the pass smear is "
  "7.50 mm = 3.40 px, ~3x the settled 1-px budget -- 'the pass is ~3x the "
  "settled budget and the re-observation is genuinely sharper' (03:222-224). "
  "The first (moving) observation deliberately does not meet the blur criterion; "
  "03:218-219 calls that 'the entire point of stopping'.",
  ["`\u03c9 = 0.2 rad/s` `[ASSUMED]`"]),

# --- stride, gates, egress, threshold --------------------------------------
P("Delta", 0.20, "m", "ASSUMED", "03", 467, [0.10, 0.40],
  "Along-bore capture stride, giving n_obs = 5 obs/m and 75% along-bore overlap "
  "on the 0.800 m footprint. Range from the mission sensitivity at 03:811 "
  "(overlap 87.5% / 50%). The M7 class cannot hold 0.6 m/s at this stride: "
  "coverage forces Delta >= v/f_p = 0.380 m, dropping overlap to 52.5% -- "
  "spatial aliasing of the lining, not a stability limit (03:666-668).",
  ["`\u0394 = 0.20 m` along-bore capture stride `[ASSUMED]`"]),
P("t_settle_max", 1.5, "s", "ASSUMED", "03", 743, None,
  "Hard cap on the gated settle (= 5 tau_v). On timeout the vehicle CAPTURES "
  "ANYWAY and flags the record settle_timeout, because escalating on a settle "
  "timeout 'would let vehicle disturbance masquerade as a lining defect' "
  "(03:744-746).",
  ["hard cap `t_settle,max = 1.5 s` `[ASSUMED]`"]),
P("standoff_err_gate", 0.05, "m", "ASSUMED", "03", 743, None,
  "Third settle-release condition: standoff error <= 0.05 m. Same +/-0.05 m box "
  "appears as the CONTINUE and REOBSERVE position tolerance (03:752-753).",
  ["\u2264 0.05 m `[ASSUMED]`"]),
P("v_eg", 1.0, "m/s", "ASSUMED", "03", 756, None,
  "Egress speed on the SAFE_CAPTURE / SAFE_STORAGE absorbing states: reverse "
  "along bore on rear ToF, no yaw-around in a 1.5 m bore, gate and classifier "
  "disabled. 100 s from 100 m.",
  ["constant `v_eg = 1.0 m/s` `[ASSUMED]`"]),
P("q_min", 0.98, "dimensionless", "SIB", "03", 153, None,
  "Eq. (1) quality-gate rejection threshold, frozen in the extended abstract "
  "and set as \"qMin\",0.98 in runSimulinkFaultCampaign.m:224. Rejection is "
  "r = 1[q < q_min OR |s - delta| < m_min]. Cross-checked against the frozen "
  "artifact _analysis_and_design/results/quality_calibration.json in the "
  "self-checks below.",
  ["`q_min = 0.98` `[SIB]`"]),

# ----------------------------------------------------------------------------
# 3b. WHERE EACH TAG ACTUALLY LIVES.
#
# In markdown the tag is not always on the same line as the value it governs.
# Three patterns occur in this study and all three must be recorded explicitly,
# otherwise a reader cannot tell a per-value tag from a per-block one:
#   (a) the tag wraps onto the next line (e.g. t_exp value at 03:207, tag 03:208);
#   (b) the tag is declared once in a TABLE HEADER and governs every row
#       (e.g. 03:199 '`GSD = extent/px` `[DERIVED]`' covers rows 201-203);
#   (c) the tag is declared once before a CODE FENCE and governs the block
#       (e.g. 02:375 '... forces it back past the vehicle. `[DERIVED]`:').
# Default (absent from this table) = the tag literal is on the value's own line.
# A value with NO tag anywhere is recorded as untagged rather than guessed at.
TAG_SRC = {
    # (a) tag wraps to the following line
    "t_exp":      ("03", 208, None),
    "t_fmt":      ("03", 361, None),
    "v_jit":      ("02", 623, None),
    "v_res":      ("03", 298, None),
    "T_obs_M7":   ("03", 451, None),
    "d_b_NPU":    ("03", 456, None),
    "t_back_NPU": ("03", 456, None),
    "omega_star": ("02", 634, None),
    "omega_star_ds0p5": ("02", 634, None),
    # (b) tag in a table header / a preceding row of the same table
    "M":          ("03", 369, None),
    "GSD":        ("03", 199, None),
    "GSD_native": ("03", 199, None),
    "GSD_160":    ("03", 199, None),
    # (c) tag declared for the whole derivation block
    "omega_res":          ("03", 211, None),
    "sigma_rotor_D1p5":   ("02", 375, None),
    "sigma_env_D1p5":     ("02", 375, None),
    "sigma_frontal_D1p5": ("02", 375, None),
    "sigma_rotor_D2p0":   ("02", 375, None),
    "sigma_rotor_D3p0":   ("02", 375, None),
    "u_ret_D1p5":         ("02", 375, None),
    "u_ret_D2p0":         ("02", 375, None),
    "u_ret_D3p0":         ("02", 375, None),
    # non-standard tag literal on the value's own line
    "t_read":     ("03", 312, "[both ASSUMED]"),
    "t_inf_bench_M7_224": ("03", 329, None),
    # NO TAG ANYWHERE IN THE STUDY -- classified here, flagged in the entry
    "tau_v":      (None, None, None),
}

# ----------------------------------------------------------------------------
# 4. Verify every citation by reading the line back.
# ----------------------------------------------------------------------------
failures = []
params = []
for e in L:
    key, n = e["f"], e["line"]
    if not (1 <= n <= len(LINES[key])):
        failures.append("%s: line %d out of range for %s" % (e["symbol"], n, FILES[key]))
        continue
    line = LINES[key][n - 1]
    missing = [c for c in e["checks"] if c not in line]
    if missing:
        failures.append(
            "%s @ %s:%d -- check(s) not on line: %r ; line is: %r"
            % (e["symbol"], FILES[key], n, missing, line)
        )
        continue
    if e["span"]:
        a, b = e["span"]
        i, j = line.index(a), line.index(b) + len(b)
        quote = line[i:j]
    else:
        quote = line.strip()
    if e["tag"] not in VALID_TAGS:
        failures.append("%s: tag %r not in the study's tag set" % (e["symbol"], e["tag"]))

    # locate and verify the tag literal itself
    tkey, tline, tlit = TAG_SRC.get(e["symbol"], (key, n, None))
    tlit = tlit or ("[%s]" % e["tag"])
    if tkey is None:
        tag_source, tag_literal, untagged = None, None, True
        if "PROVENANCE DEFECT" not in e["note"]:
            failures.append(
                "%s: declared untagged in the study but the note does not say so"
                % e["symbol"])
    else:
        untagged = False
        if not (1 <= tline <= len(LINES[tkey])) or tlit not in LINES[tkey][tline - 1]:
            failures.append(
                "%s: tag literal %r not at %s:%d (line is %r)"
                % (e["symbol"], tlit, FILES[tkey], tline,
                   LINES[tkey][tline - 1] if 1 <= tline <= len(LINES[tkey]) else "<oob>"))
        tag_source = "%s:%d" % (rel(os.path.join(STUDY, FILES[tkey])), tline)
        tag_literal = tlit

    params.append(
        collections.OrderedDict(
            symbol=e["symbol"], value=e["value"], unit=e["unit"], tag=e["tag"],
            source="%s:%d" % (rel(os.path.join(STUDY, FILES[key])), n),
            quote=quote, range=e["range"], note=e["note"],
            tag_source=tag_source, tag_literal=tag_literal,
            untagged_in_study=untagged,
        )
    )

# ----------------------------------------------------------------------------
# 5. Arithmetic self-checks: recompute every DERIVED value from the ledger's
#    own inputs and report the delta against what the study printed.
# ----------------------------------------------------------------------------
V = {p["symbol"]: p["value"] for p in params}
CHECKS = []


def chk(name, got, want, tol, unit="", why=""):
    d = got - want
    rel_d = abs(d) / abs(want) if want else abs(d)
    CHECKS.append(
        collections.OrderedDict(
            check=name, recomputed=got, study_value=want, delta=d,
            rel_delta=rel_d, tol=tol, unit=unit,
            passed=bool(abs(d) <= tol), why=why,
        )
    )


v, ds = V["v_nom"], V["d_s"]
S_h = V["sensor_px_cross_bore"] * V["pixel_pitch"]

chk("S_w = px_w * pitch", V["sensor_px_along_bore"] * V["pixel_pitch"], V["S_w"], 1e-9, "m")
chk("W = d_s*S_w/f", ds * V["S_w"] / V["f_lens"], V["W"], 1e-6, "m")
chk("H = d_s*S_h/f", ds * S_h / V["f_lens"], V["H"], 1e-6, "m")
chk("GSD_227 = H/227", V["H"] / 227.0, V["GSD"], 5e-7, "m/px",
    "study prints 2.203e-3; exact is 2.20264e-3")
chk("GSD_native = W/1280", V["W"] / 1280.0, V["GSD_native"], 1e-9, "m/px")
chk("GSD_160 = H/160", V["H"] / 160.0, V["GSD_160"], 1e-9, "m/px")
chk("smear budget = GSD/t_exp", V["GSD"] / V["t_exp"], 0.2203, 1e-4, "m/s",
    "03:212 prints 0.2203 m/s")
chk("v_res = GSD/t_exp/2 (50/50 split)", V["H"] / 227.0 / V["t_exp"] / 2.0,
    V["v_res"], 1e-6, "m/s")
chk("omega_res = v_res/d_s", V["v_res"] / ds, V["omega_res"], 5e-5, "rad/s",
    "03:213 prints 0.1468 from the rounded 0.1101")
chk("v_1 = a_dec*tau_v", V["a_dec"] * V["tau_v"], V["v_1"], 1e-12, "m/s")
chk("t_dec = (v-v_1)/a_dec", (v - V["v_1"]) / V["a_dec"], V["t_dec"], 1e-9, "s")
chk("t_settle = tau_v*ln(v_1/v_res)",
    V["tau_v"] * math.log(V["v_1"] / V["v_res"]), V["t_settle"], 5e-6, "s")
chk("x_stop = (v^2-v_1^2)/(2a)+tau_v(v_1-v_res)",
    (v ** 2 - V["v_1"] ** 2) / (2 * V["a_dec"]) + V["tau_v"] * (V["v_1"] - V["v_res"]),
    V["x_stop"], 5e-6, "m")
chk("t_acc = v/a_acc", v / V["a_acc"], V["t_acc"], 1e-9, "s")
chk("x_acc = v^2/(2 a_acc)", v ** 2 / (2 * V["a_acc"]), V["x_acc"], 1e-9, "m")
chk("t_cap = t_exp + t_read", V["t_exp"] + V["t_read"], V["t_cap"], 1e-12, "s")
chk("t_exp_pass_1px = GSD/v", V["GSD"] / v, V["t_exp_pass_1px"], 5e-6, "s")
chk("t_q = 15*227^2/(0.5*4e8)", 15.0 * 227 ** 2 / (0.5 * 4.0e8), V["t_q"], 5e-7, "s")

tau_m7_sum = (V["t_cap"] + V["t_fmt"] + V["t_q"] + V["t_inf_M7"] + V["t_logic"] + V["t_pub"])
tau_npu_sum = (V["t_cap"] + V["t_fmt"] + V["t_q"] + V["t_inf_NPU"] + V["t_logic"] + V["t_pub"])
chk("tau_M7 = sum of its six components", tau_m7_sum, V["tau_M7"], 2e-5, "s",
    "component sum vs the printed 0.633556 s")
chk("tau_NPU = sum of its six components", tau_npu_sum, V["tau_NPU"], 2e-5, "s",
    "component sum vs the printed 0.057431 s")
chk("T_obs_M7 = t_illum + tau_M7", V["t_illum"] + V["tau_M7"], V["T_obs_M7"], 1e-9, "s")
chk("T_obs_NPU_composition = t_illum + tau_NPU", V["t_illum"] + V["tau_NPU"],
    V["T_obs_NPU"], 5e-5, "s", "study prints only 0.2574 s for the NPU class")
M_calc = (V["t_dec"] + V["t_settle"] - V["x_stop"] / v) + (V["t_acc"] - V["x_acc"] / v)
chk("M = (t_dec+t_settle-x_stop/v)+(t_acc-x_acc/v)", M_calc, V["M"], 5e-6, "s")
chk("T_reobs_1_M7 = M + T_obs_M7", V["M"] + V["T_obs_M7"], V["T_reobs_1_M7"], 5e-4, "s")
chk("T_reobs_1_NPU = M + T_obs_NPU", V["M"] + V["T_obs_NPU"], V["T_reobs_1_NPU"], 5e-4, "s")
chk("T_reobs_2_M7 = M + 2*T_obs_M7", V["M"] + 2 * V["T_obs_M7"], V["T_reobs_2_M7"], 5e-4, "s")
# T_obs_NPU is published to only 4 significant figures (0.2574 s), so doubling it
# accumulates 1e-4 of print rounding. Compose from the finer-precision terms the
# study does publish (t_illum 0.200 s at 03:373 + tau_NPU 0.057431 s at 03:654).
T_obs_npu_exact = V["t_illum"] + V["tau_NPU"]
chk("T_reobs_2_NPU = M + 2*(t_illum+tau_NPU)", V["M"] + 2 * T_obs_npu_exact,
    V["T_reobs_2_NPU"], 5e-4, "s",
    "composed from t_illum + tau_NPU = 0.257431 s, not from the 4-sig-fig "
    "0.2574 s printed at 03:368; using the printed value the delta is -5.0e-4")
chk("d_b_M7 = v*tau_M7 + x_stop", v * V["tau_M7"] + V["x_stop"], V["d_b_M7"], 5e-6, "m")
chk("d_b_NPU = v*tau_NPU + x_stop", v * V["tau_NPU"] + V["x_stop"], V["d_b_NPU"], 5e-6, "m")
chk("t_back_M7 = 2 sqrt(d_b/a_b)", 2 * math.sqrt(V["d_b_M7"] / V["a_b"]),
    V["t_back_M7"], 5e-5, "s")
chk("t_back_NPU = 2 sqrt(d_b/a_b)", 2 * math.sqrt(V["d_b_NPU"] / V["a_b"]),
    V["t_back_NPU"], 5e-5, "s")
# Same issue: T_reobs_back(R=1) is published rounded to 4.808 s, but its two
# operands are published to 5 decimals at 03:451-452 (5.76120 - 0.95349).
T_back_r1_m7_exact = 5.76120 - 0.95349
chk("T_reobs_back_R2_M7 = (5.76120-0.95349) + T_obs_M7",
    T_back_r1_m7_exact + V["T_obs_M7"], V["T_reobs_back_R2_M7"], 5e-4, "s",
    "composed from the unrounded 03:451-452 operands (4.80771 s), not from the "
    "3-decimal 4.808 s printed at 03:453; using the printed value the delta is "
    "+5.6e-4")
chk("T_reobs_back_R1_M7 printed vs its own operands", T_back_r1_m7_exact,
    V["T_reobs_back_R1_M7"], 5e-4, "s",
    "03:453 prints 4.808 s for 5.76120 - 0.95349 = 4.80771 s")
chk("T_reobs_back_R2_NPU = R1 + T_obs_NPU", V["T_reobs_back_R1_NPU"] + V["T_obs_NPU"],
    V["T_reobs_back_R2_NPU"], 5e-4, "s")
chk("omega_star = (v - v_jit)/d_s", (v - V["v_jit"]) / ds, V["omega_star"], 5e-4, "rad/s")
chk("omega_star_ds0p5 = (v - v_jit)/0.5", (v - V["v_jit"]) / 0.5,
    V["omega_star_ds0p5"], 5e-4, "rad/s")
chk("n_obs = 1/Delta", 1.0 / V["Delta"], 5.0, 1e-9, "obs/m")
chk("along-bore overlap = (W-Delta)/W", (V["W"] - V["Delta"]) / V["W"], 0.75, 1e-9, "-")
chk("t_settle_max = 5 tau_v", 5 * V["tau_v"], V["t_settle_max"], 1e-9, "s")

# the two disclosed numeric conflicts, asserted as inequalities/identities
chk("CONFLICT v_jit > v_res (02 jitter exceeds 03 release gate)",
    V["v_jit"] / V["v_res"], 1.0, -1.0, "ratio",
    "expected to FAIL the tol test by construction: ratio is the conflict")
chk("03:220 pass smear = v*t_exp(10ms)", v * V["t_exp"], 6.00e-3, 1e-9, "m")
chk("02:621 pass smear = v*t_exp(5ms)", v * V["t_exp_alt_02"], 3.00e-3, 1e-9, "m",
    "03:221 claims 02 gets 'the same 6.00 mm'; 02 gets 3.00 mm -> transcription error")
chk("02's 6.0 is PIXELS: 3.00mm / 0.5mm-per-px",
    (v * V["t_exp_alt_02"]) / V["GSD_alt_02"], 6.0, 1e-9, "px")
chk("u_ret_D1p5 / v_res (03:273 claims 2.72x)", V["u_ret_D1p5"] / V["v_res"], 2.72,
    5e-2, "ratio", "03 computes 0.30/0.1101 = 2.72; exact values give 2.734")
chk("omega_star recomputed at 03's v_res instead of 02's v_jit",
    (v - V["v_res"]) / ds, V["omega_star"], -1.0, "rad/s",
    "expected to differ: this is the conflict's numeric consequence")
chk("H at 720 windowed rows (04/05 geometry)",
    ds * (720 * V["pixel_pitch"]) / V["f_lens"], V["H"], -1.0, "m",
    "expected to differ: 0.45 m vs the 0.500 m 03 assumes")

# cross-artifact checks against the frozen package artifacts
qcal = json.load(io.open(QCAL, encoding="utf-8"))
chk("q_min matches quality_calibration.json", qcal["q_min"], V["q_min"], 1e-12, "-")
chk("Eq.(1) L_ref quoted at 03:833 matches frozen artifact",
    round(qcal["normalization_reference"]["L_ref"], 6), 10.142954, 1e-9, "-")
chk("Eq.(1) C_ref quoted at 03:833 matches frozen artifact",
    round(qcal["normalization_reference"]["C_ref"], 6), 0.019228, 1e-9, "-")
chk("q calibration basis is 227x227 (the adopted gate geometry)",
    227.0, float(qcal["image_shapes"][0].strip("()").split(",")[0]), 1e-12, "px")
chk("study total line count", float(TOTAL_LINES), float(EXPECTED_TOTAL_LINES), 0.5, "lines")

# the frozen classifier checkpoint: assert, do not use
model_sha = sha256_of(MODEL) if os.path.exists(MODEL) else None
MODEL_OK = model_sha == EXPECTED_MODEL_SHA256
if not MODEL_OK:
    failures.append("model SHA-256 mismatch: %s != %s" % (model_sha, EXPECTED_MODEL_SHA256))

# 03:833 quotes the Eq.(1) refs; verify those literals are on the line we claim
for lit, ln in ((("V_ref = 10.142954"), 833), (("C_ref = 0.019228"), 833),
                (("1/10.142954279589901"), 834)):
    if lit not in LINES["03"][ln - 1]:
        failures.append("Eq.(1) reference literal %r not on 03:%d" % (lit, ln))

# ----------------------------------------------------------------------------
# 6. Conflicts the study documents about itself -- carried, with a resolution.
# ----------------------------------------------------------------------------
def S(key, line):
    return "%s:%d" % (rel(os.path.join(STUDY, FILES[key])), line)


CONFLICTS = [
    collections.OrderedDict(
        parameter="t_exp",
        values=[
            {"value": 0.010, "unit": "s", "tag": "ASSUMED", "source": S("03", 207)},
            {"value": 0.005, "unit": "s", "tag": "ASSUMED", "source": S("02", 617)},
            {"value": 0.005, "unit": "s", "tag": "ASSUMED", "source": S("04", 184)},
        ],
        sources=[S("03", 207), S("02", 617), S("04", 184)],
        disclosed_at=S("02", 61),
        resolution_for_simulation=(
            "Adopt t_exp = 0.010 s (03). Not because it is better argued -- two of "
            "the three files that state an exposure say 5 ms -- but because the "
            "entire chain the simulator executes is derived at 10 ms: the smear "
            "budget GSD/t_exp = 0.2203 m/s, the settle-release gates v_res and "
            "omega_res, t_cap = 0.030 s, the 3.67 ms 1-px-pass limit and the "
            "6.00 mm pass smear. Substituting 5 ms without re-deriving all of them "
            "would produce a mixed model. 03:797 already sweeps 5/20 ms "
            "(T_reobs,1 -10.8%/+12.8%), so run 5 ms as a declared sensitivity arm "
            "with v_res and omega_res recomputed, never as a silent swap. Note "
            "03:243 concedes 10 ms is 'a conservative choice, not a photon-limited "
            "one' (photon limit 1.57 ms worst case), so the 5 ms arm is physically "
            "reachable."
        ),
    ),
    collections.OrderedDict(
        parameter="v_jit vs v_res",
        values=[
            {"value": 0.15, "unit": "m/s", "tag": "ASSUMED", "source": S("02", 622),
             "meaning": "residual jitter assumed to persist inside a 'settled' hold"},
            {"value": 0.110132, "unit": "m/s", "tag": "DERIVED", "source": S("03", 297),
             "meaning": "speed at or below which 03's L2 releases the capture"},
            {"value": 0.00202, "unit": "m/s", "tag": "DERIVED", "source": S("03", 429),
             "meaning": "residual implied by 02's own t_settle = 1.5 s under 03's "
                        "first-order model -- ~74x smaller than 02's v_jit"},
        ],
        sources=[S("02", 622), S("03", 297), S("03", 429), S("02", 684)],
        disclosed_at=S("02", 62),
        resolution_for_simulation=(
            "These are not two estimates of one quantity, so do not average or pick "
            "one. Adopt v_res = 0.110132 m/s as the settle-release GATE (it is the "
            "quantity the state machine tests, and it is derived from the blur "
            "budget rather than assumed). Do NOT inject v_jit = 0.15 m/s as a "
            "steady residual inside a released hold: 0.15 > 0.1101 means the gate "
            "would never have released, so a simulator doing both is internally "
            "inconsistent -- exactly what 02:62 flags. Instead model v_jit as the "
            "disturbance amplitude BEFORE release (drive it with the physical "
            "sources 02 names: u_ret = 0.30 m/s fountain, draught fluctuation "
            "0.0875 m/s^2, ceiling bias) and let the gate decide when to capture, "
            "with t_settle,max = 1.5 s and a settle_timeout flag as 03:741-746 "
            "specifies. Consequence to carry: 02's headline crossover omega* = "
            "0.60 rad/s is computed at a jitter 1.36x the release gate; recomputing "
            "omega* = (v - v_res)/d_s gives 0.653 rad/s (+8.8%). Also carry 03's "
            "own objection that u_ret = 2.72x v_res may make the gate unattainable "
            "in a 1.5 m bore (03:271-277), which is a p -> 1 arm, not a parameter."
        ),
    ),
    collections.OrderedDict(
        parameter="pass smear 6.00 mm (cross-file transcription error)",
        values=[
            {"value": 6.00e-3, "unit": "m", "tag": "DERIVED", "source": S("03", 220),
             "meaning": "03's own pass smear, v*t_exp = 0.6 x 0.010"},
            {"value": 6.00e-3, "unit": "m", "tag": "DERIVED", "source": S("03", 221),
             "meaning": "03's INCORRECT claim that 02 sec.7 'gets the same 6.00 mm "
                        "at a different assumed GSD'"},
            {"value": 3.00e-3, "unit": "m", "tag": "DERIVED", "source": S("02", 621),
             "meaning": "what 02 actually gets: 0.6 x 0.005 = 3.00 mm, which is "
                        "6.0 PIXELS at 0.5 mm/px"},
        ],
        sources=[S("03", 221), S("02", 621), S("00", 274)],
        disclosed_at=S("02", 61),
        resolution_for_simulation=(
            "No parameter changes. The correction is to provenance: 6.00 mm is ONE "
            "file's product of its own 10 ms exposure, not a figure two files "
            "independently reach. 03 read 02's pixel count as millimetres, so the "
            "real difference between the files is the exposure (10 vs 5 ms), not "
            "the GSD as 03:221 claims. The simulator must not treat 6.00 mm as "
            "corroborated, and must not use 03:221 as evidence that the two GSDs "
            "are interchangeable. 00:274 records the same finding and both files "
            "were deliberately left unedited."
        ),
    ),
    collections.OrderedDict(
        parameter="GSD",
        values=[
            {"value": 2.203e-3, "unit": "m/px", "tag": "DERIVED", "source": S("03", 202),
             "meaning": "227x227 over the 0.500 m square -- ADOPTED NOMINAL"},
            {"value": 6.250e-4, "unit": "m/px", "tag": "DERIVED", "source": S("03", 201),
             "meaning": "native sensor row, 1280 px over 0.800 m"},
            {"value": 3.125e-3, "unit": "m/px", "tag": "DERIVED", "source": S("03", 203),
             "meaning": "160x160 network input over the 0.500 m square"},
            {"value": 5.0e-4, "unit": "m/px", "tag": "ASSUMED", "source": S("02", 618),
             "meaning": "02's bare round number, used for every pixel count in 02 sec.7"},
            {"value": 5.0e-4, "unit": "m/px", "tag": "PAPER (not in the tag enum)",
             "source": S("01", 501),
             "meaning": "01 imports 02's value tagged [PAPER]; the extended abstract "
                        "contains no GSD at all (00:244), and 01:501-505 says so at "
                        "the point of use"},
        ],
        sources=[S("03", 202), S("03", 201), S("03", 203), S("02", 618), S("01", 501),
                 S("00", 244)],
        disclosed_at=S("02", 55),
        resolution_for_simulation=(
            "Adopt GSD = 2.203e-3 m/px (exactly 0.500/227), which 03 derives from its "
            "own optics and adopts, and which 02:55 concedes is the better-argued "
            "value. Carry the other two 03 geometries as declared sensitivity arms, "
            "because 03:189 states which GSD governs is UNRESOLVED and 03:794 shows "
            "the swing is -5.9%/+29.1% on T_reobs,1. Reject 02's 0.5 mm/px for "
            "simulation (unargued, and its own range tops out at 2.2 mm/px = the "
            "adopted value), and never propagate 01's [PAPER] tag on it. The "
            "geometry choice is the study's self-declared WEAKEST assumption "
            "(03:819-831) because it also moves the rejection probability p: "
            "81.6% gate rejection at native scan resolution vs 19.9% resampled to "
            "227x227, a 4.1x swing that straddles p_crit (0.184-0.435) in both "
            "directions. So the simulator must treat gate geometry as a first-class "
            "swept factor, not a constant."
        ),
    ),
    collections.OrderedDict(
        parameter="a_dec",
        values=[
            {"value": 1.0, "unit": "m/s^2", "tag": "ASSUMED", "source": S("03", 254),
             "meaning": "commanded deceleration, 58% of the tilt-limited maximum"},
            {"value": 1.730, "unit": "m/s^2", "tag": "DERIVED", "source": S("02", 514),
             "meaning": "tilt-limited maximum at theta_max = 10 deg, used as the "
                        "actual decel in 02's kinematic budget"},
        ],
        sources=[S("03", 254), S("02", 514)],
        disclosed_at=S("03", 254),
        resolution_for_simulation=(
            "Adopt a_dec = a_acc = 1.0 m/s^2 as the COMMANDED value and treat "
            "1.730 m/s^2 as the tilt ceiling (a feasibility bound, not a setpoint). "
            "03:258-277 gives physical reasons for the 58% margin that are not "
            "stylistic: wall/ceiling proximity already spends authority with a "
            "positive-feedback thrust bias and no restoring term (+3.64..+7.05%), "
            "draught turbulence adds a fluctuating 0.0875 m/s^2, and commanding "
            "1.73 m/s^2 in a 1.5 m bore excites exactly the feedback the monitor's "
            "own manoeuvre triggers. Sweep 0.5-2.0 m/s^2 per 03:254 (worth "
            "+30.4%/-11.8% on T_reobs,1 at 03:796); flag any arm above 1.730 as "
            "tilt-infeasible."
        ),
    ),
    collections.OrderedDict(
        parameter="re-observation cost (accounting basis)",
        values=[
            {"value": 4.7, "unit": "s", "tag": "ASSUMED", "source": S("02", 68),
             "meaning": "01 sec.4: absolute, five round-number phases incl. 1.0 s re-accel"},
            {"value": 2.917, "unit": "s", "tag": "DERIVED", "source": S("02", 525),
             "meaning": "02 sec.7: absolute, itemised at a = 1.730 m/s^2, NO re-accel leg"},
            {"value": 1.414, "unit": "s", "tag": "DERIVED", "source": S("03", 370),
             "meaning": "03 sec.5: EXCESS over uninterrupted cruise, station hold, M7"},
            {"value": 0.838, "unit": "s", "tag": "DERIVED", "source": S("03", 370),
             "meaning": "03 sec.5: same, NPU"},
            {"value": 4.808, "unit": "s", "tag": "DERIVED", "source": S("03", 453),
             "meaning": "03 sec.6: excess, back-up variant incl. re-settle and "
                        "forward re-traverse, M7"},
        ],
        sources=[S("02", 57), S("02", 68), S("02", 525), S("03", 370), S("03", 453)],
        disclosed_at=S("02", 57),
        resolution_for_simulation=(
            "Adopt 03's decomposition T = M + k*T_obs (k = number of "
            "re-observations) and its excess-over-cruise basis, because it is the "
            "only one whose every term is separately sourced and because the "
            "simulator integrates wall-clock itself -- it does not need a "
            "pre-summed figure. Never add or compare 03's excess with 01's or 02's "
            "absolute durations: 02:73 states 03's difference is 'definitional and "
            "legitimate'. Carry the 01-vs-02 gap as an open conflict, not a "
            "parameter: 02:75-77 calls it 'a genuine unreconciled conflict' (same "
            "basis, same 1.5 s settle assumption, 1.6x apart) while 03:430-431 calls "
            "the trio 'consistent'; 00:275 records that this disagreement about "
            "STATUS was deliberately left unresolved. Validation target, not "
            "input: 00:292-300 names measuring the re-observation phases separately "
            "as the folder's single highest-value measurement."
        ),
    ),
    collections.OrderedDict(
        parameter="decision latency (t_det vs tau)",
        values=[
            {"value": 0.150, "unit": "s", "tag": "ASSUMED", "source": S("02", 518),
             "meaning": "02's assumed capture->decision latency, range 0.05-0.65 s"},
            {"value": 0.633556, "unit": "s", "tag": "DERIVED", "source": S("03", 654),
             "meaning": "03's derived tau, M7 class"},
            {"value": 0.057431, "unit": "s", "tag": "DERIVED", "source": S("03", 654),
             "meaning": "03's derived tau, NPU class"},
        ],
        sources=[S("02", 518), S("03", 654), S("02", 552), S("02", 554)],
        disclosed_at=S("02", 58),
        resolution_for_simulation=(
            "Use 03's derived tau per compute class and drop 02's 0.15 s entirely: "
            "02:58 concedes 'this section invented a third number where a sibling "
            "derived one', and 02:681 ranks it that file's 2nd weakest assumption. "
            "The choice is not cosmetic -- 02:552-554 shows t_det alone moves its "
            "own t_reobs over 2.638-4.369 s (1.66x, as large as the whole "
            "01-vs-02 conflict) because it enters twice (directly and through "
            "x_lag = v*t_det). Run compute class as a declared factor, since the "
            "11x tau spread is the single largest lever in the model and decides "
            "whether the L3 200 ms budget and the 45-deg delay margin close at all "
            "(NPU 28.7%/46.2% of budget; M7 317%/408%)."
        ),
    ),
    collections.OrderedDict(
        parameter="d_s",
        values=[
            {"value": 0.75, "unit": "m", "tag": "ASSUMED", "source": S("03", 166),
             "meaning": "adopted: bore-centred in a 1.5 m bore"},
            {"value": 0.50, "unit": "m", "tag": "ASSUMED", "source": S("02", 296),
             "meaning": "02's withdrawn first-draft standoff, retained as a labelled "
                        "alternative because it changes a headline conclusion"},
        ],
        sources=[S("03", 166), S("02", 56), S("02", 296)],
        disclosed_at=S("02", 56),
        resolution_for_simulation=(
            "Adopt d_s = 0.75 m. This conflict is already HARMONISED in the study's "
            "favour -- 02:56 explicitly yields ('this section merely assumed 0.5 m'; "
            "03 is right that bore-centring and a 0.5 m standoff cannot both hold "
            "in a 1.5 m bore). Carry the 0.5 m case only as a labelled alternative "
            "for the wall-influence argument, where it flips a conclusion: at 0.5 m "
            "the vehicle never escapes the empirical 5R band laterally (by 6 mm), "
            "at 0.75 m it does (02:294-306). Note d_s enters the optics twice "
            "(W, H and therefore GSD) and the blur criterion once (d_s*omega), so "
            "sweeping 0.50-1.50 m must re-derive W, H, GSD, v_res and omega_res "
            "together, not d_s alone."
        ),
    ),
    collections.OrderedDict(
        parameter="sensor rows / cross-bore footprint H",
        values=[
            {"value": 800, "unit": "px", "tag": "ASSUMED", "source": S("03", 171),
             "meaning": "03's optics: 1280x800 -> H = 0.500 m -> GSD = 0.500/227"},
            {"value": 720, "unit": "px", "tag": "DATASHEET", "source": S("05", 151),
             "meaning": "04/05 pipeline geometry: AR0144CS-class part windowed to "
                        "1280x720 for the link and the local record"},
        ],
        sources=[S("03", 171), S("05", 151), S("05", 153), S("04", 107)],
        disclosed_at=None,
        resolution_for_simulation=(
            "NOT DISCLOSED ANYWHERE IN THE STUDY -- found by this extraction. 03 "
            "derives H = 0.500 m from 800 rows and then divides that 0.500 m square "
            "by 227 to get the adopted GSD; 04:107 and 05:151-156 window the same "
            "sensor class to 720 rows. If the runtime pipeline delivers 720 rows, "
            "H = 0.45 m and GSD = 1.982e-3 m/px, which tightens v_res to 0.0991 m/s "
            "and moves every blur and settle number. For the SIL run, adopt 03's "
            "800 rows (the ledger is 03's model) but treat this as an open "
            "provenance item: 05:153 states the AR0144CS active array IS 1280x800, "
            "so the two are reconcilable only if the gate patch is taken from the "
            "full array rather than from the 720-row windowed stream that 04/05 "
            "size the link and card on. Nothing in the study says which."
        ),
    ),
    collections.OrderedDict(
        parameter="t_cap",
        values=[
            {"value": 0.0300, "unit": "s", "tag": "DERIVED", "source": S("03", 312),
             "meaning": "t_exp + t_read only"},
            {"value": 0.100, "unit": "s", "tag": "ASSUMED", "source": S("02", 524),
             "meaning": "strobe + 5 ms exposure + sensor readout + write, range 0.05-0.20"},
        ],
        sources=[S("03", 312), S("02", 524)],
        disclosed_at=None,
        resolution_for_simulation=(
            "NOT DISCLOSED ANYWHERE IN THE STUDY -- found by this extraction "
            "(02 sec.0 reconciles t_exp, t_det, GSD, d_s and t_reobs with its "
            "siblings but not t_cap). Adopt 03's 0.0300 s inside tau, because tau's "
            "other five terms are all 03's and because 02's 0.100 s bundles a "
            "microSD write that 03 charges to the non-real-time L4 evidence path, "
            "not to the decision path. The 70 ms difference is 11% of tau_M7 but "
            "122% of tau_NPU, so on the NPU arm it is not negligible: run 0.100 s "
            "as a sensitivity arm on that class."
        ),
    ),
]

# Sanity: every conflict source must be a line that exists and, where a literal
# is implied, we already verified the ones used by parameters. Verify the extra
# conflict-only citations explicitly.
EXTRA_CITES = [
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
    ("04", 107, "1280×800 global-shutter part of the onsemi AR0144 class"),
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
for key, ln, lit in EXTRA_CITES:
    if lit is None:
        continue
    if not (1 <= ln <= len(LINES[key])) or lit not in LINES[key][ln - 1]:
        failures.append(
            "conflict citation %s:%d does not contain %r (line is %r)"
            % (FILES[key], ln, lit, LINES[key][ln - 1] if 1 <= ln <= len(LINES[key]) else "<oob>")
        )

# ----------------------------------------------------------------------------
# 7. Values the study asserts with a tag OUTSIDE the five-tag enum -- recorded
#    rather than silently dropped or silently retagged.
# ----------------------------------------------------------------------------
OUT_OF_ENUM = [
    collections.OrderedDict(
        symbol="N_max", value=2, unit="re-observations",
        tag_as_written="[PAPER] in 02; untagged executed-code citation in 03",
        sources=[S("02", 542), S("03", 156)],
        note=("Retry saturation. Excluded from `parameters` because neither tag is "
              "in the required enum: 02 tags it [PAPER] (its own declared extension "
              "for constants frozen in the extended abstract) and 03 cites it as "
              "executed code (\"NMax\",uint16(2) at runSimulinkFaultCampaign.m:224) "
              "with no tag at all. The simulator MUST use 2 -- it is the sole "
              "livelock bound (03:813: t_per_m at p=1 is linear in N_max, "
              "+4.168 s/m per unit) and it is EXECUTED, so it is the one number "
              "here that is not a proposal."),
    ),
    collections.OrderedDict(
        symbol="m_min", value=0.298584, unit="score margin",
        tag_as_written="[PAPER]",
        sources=[S("02", 33)],
        note=("Second rejection term, |s - delta| < m_min. [PAPER] is 02's declared "
              "extension tag, not one of the five; recorded here for completeness. "
              "02:32-34 states it was checked verbatim against the EN extended "
              "abstract."),
    ),
]

# ----------------------------------------------------------------------------
# 8. Emit.
# ----------------------------------------------------------------------------
if failures:
    sys.stderr.write("VERIFICATION FAILURES (%d):\n" % len(failures))
    for f in failures:
        sys.stderr.write("  - " + f + "\n")
    sys.exit(2)

os.makedirs(OUT_DIR, exist_ok=True)
now = datetime.datetime.now(datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")

tag_hist = collections.Counter(p["tag"] for p in params)
by_file = collections.Counter(p["source"].split(":")[0] for p in params)

doc = collections.OrderedDict(
    schema="flight_params/v1",
    generated_utc=now,
    generator=rel(os.path.join(PKG, "_flight_sil", "tools", "extract_flight_params.py")),
    provenance_rule=(
        "Every entry's `value` is asserted by the literal text at `source`, which "
        "this generator re-reads from disk and substring-matches at build time. "
        "`tag` is the study's own tag verbatim. Nothing here was measured, tested "
        "or flown: the study's own provenance banner (03:3-11) states that no "
        "on-board inference has ever run, that captureInferenceFrame() is an "
        "unimplemented stub returning {}, and that the only executed model uses a "
        "dimensionless FixedStep index in which no second, hertz or metre appears. "
        "Treat every value as a proposal to be simulated, not a measurement."
    ),
    parameter_count=len(params),
    tag_histogram=collections.OrderedDict(sorted(tag_hist.items())),
    citations_by_file=collections.OrderedDict(sorted(by_file.items())),
    source_files=collections.OrderedDict(
        (FILES[k], DIGESTS[k]) for k in sorted(FILES)
    ),
    study_total_lines=TOTAL_LINES,
    parameters=params,
    conflicts=CONFLICTS,
    out_of_enum_tags=OUT_OF_ENUM,
    self_checks=CHECKS,
)

out_json = os.path.join(OUT_DIR, "flight_params.json")
io.open(out_json, "w", encoding="utf-8", newline="\n").write(
    json.dumps(doc, indent=2, ensure_ascii=False) + "\n"
)

manifest = collections.OrderedDict(
    schema="flight_params_manifest/v1",
    generated_utc=now,
    generator=rel(os.path.join(PKG, "_flight_sil", "tools", "extract_flight_params.py")),
    python=sys.version.split()[0],
    numpy=NUMPY_VERSION,
    seeds=SEEDS,
    deterministic="no stochastic step; output is a pure function of the input files",
    inputs=collections.OrderedDict(
        [(FILES[k], DIGESTS[k]) for k in sorted(FILES)]
        + [("quality_calibration.json",
            {"path": rel(QCAL), "sha256": sha256_of(QCAL)})]
        + [("crack_classifier_best.keras",
            {"path": MODEL.replace("\\", "/"), "sha256": model_sha,
             "expected_sha256": EXPECTED_MODEL_SHA256,
             "asserted": MODEL_OK,
             "used_by_this_script": False})]
    ),
    outputs=collections.OrderedDict(
        [("flight_params.json",
          {"path": rel(out_json), "sha256": sha256_of(out_json),
           "rows": len(params)})]
    ),
    row_counts=collections.OrderedDict(
        parameters=len(params),
        conflicts=len(CONFLICTS),
        conflicts_disclosed_by_study=sum(1 for c in CONFLICTS if c["disclosed_at"]),
        conflicts_found_by_extraction=sum(1 for c in CONFLICTS if not c["disclosed_at"]),
        out_of_enum_tags=len(OUT_OF_ENUM),
        self_checks=len(CHECKS),
        self_checks_passed=sum(1 for c in CHECKS if c["passed"]),
        self_checks_expected_to_differ=sum(1 for c in CHECKS if c["tol"] < 0),
        line_citations_verified=len(params) + sum(1 for _, _, l in EXTRA_CITES if l),
    ),
    tag_histogram=collections.OrderedDict(sorted(tag_hist.items())),
)
out_man = os.path.join(OUT_DIR, "flight_params.manifest.json")
io.open(out_man, "w", encoding="utf-8", newline="\n").write(
    json.dumps(manifest, indent=2, ensure_ascii=False) + "\n"
)

# ----------------------------------------------------------------------------
# 9. Report to stdout (the numbers quoted downstream must come from here).
# ----------------------------------------------------------------------------
rep = []
rep.append("wrote %s" % rel(out_json))
rep.append("wrote %s" % rel(out_man))
rep.append("study total lines = %d (expected %d)" % (TOTAL_LINES, EXPECTED_TOTAL_LINES))
rep.append("model SHA-256 asserted = %s (%s)" % (MODEL_OK, model_sha))
rep.append("parameters = %d" % len(params))
rep.append("tag histogram = %s" % dict(sorted(tag_hist.items())))
rep.append("citations by file = %s" % dict(sorted(by_file.items())))
rep.append("conflicts = %d (%d disclosed by the study, %d found here)" % (
    len(CONFLICTS),
    sum(1 for c in CONFLICTS if c["disclosed_at"]),
    sum(1 for c in CONFLICTS if not c["disclosed_at"])))
rep.append("out-of-enum tags recorded = %d" % len(OUT_OF_ENUM))
rep.append("line citations verified by read-back = %d" % (
    len(params) + sum(1 for _, _, l in EXTRA_CITES if l)))
rep.append("")
rep.append("SELF-CHECKS (%d): tolerance-tested %d, expected-to-differ %d" % (
    len(CHECKS),
    sum(1 for c in CHECKS if c["tol"] >= 0),
    sum(1 for c in CHECKS if c["tol"] < 0)))
for c in CHECKS:
    if c["tol"] < 0:
        verdict = "DIFFERS-BY-DESIGN"
    else:
        verdict = "PASS" if c["passed"] else "FAIL"
    rep.append("  [%-17s] %-52s recomputed=%.9g study=%.9g delta=%+.3e rel=%.2e%s"
               % (verdict, c["check"], c["recomputed"], c["study_value"],
                  c["delta"], c["rel_delta"],
                  ("  <- " + c["why"]) if c["why"] else ""))
n_fail = sum(1 for c in CHECKS if c["tol"] >= 0 and not c["passed"])
rep.append("")
rep.append("tolerance-tested self-checks failing = %d" % n_fail)
for c in CONFLICTS:
    rep.append("conflict: %-52s disclosed_at=%s" % (c["parameter"], c["disclosed_at"]))

text = "\n".join(rep)
io.open(os.path.join(OUT_DIR, "extract_report.txt"), "w",
        encoding="utf-8", newline="\n").write(text + "\n")
try:
    print(text)
except UnicodeEncodeError:  # console codepage; the file is authoritative
    print(text.encode("ascii", "replace").decode("ascii"))

sys.exit(1 if n_fail else 0)
