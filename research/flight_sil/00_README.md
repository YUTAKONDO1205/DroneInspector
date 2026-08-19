# E6 — Flight-in-the-loop re-observation (software-in-the-loop)

> **What this is.** The supervisory loop of the extended abstract, executed against a
> simulated confined-space flight: vehicle dynamics, decision latency and manoeuvre
> cost are inside the loop, and the pixels the gate scores are still measured.
>
> **What this is not.** No vehicle was flown and no site was visited. The extended
> abstract's scope sentence — "no flight or field trial is claimed" — is unchanged and
> is enforced by `_extended_abstract/tools/check_release.py`. Nothing here is evidence
> about a real airframe; it is evidence about the *loop*, at a fidelity the previous
> experiments did not reach.

## 1. Why this experiment exists

Two things in the package were specified but never executed.

**E4 measured a traverse controller without a vehicle.** `matlab/runPerceptionSpeedMIL.m`
modelled traverse speed as *selecting* one of three measured degradation conditions
(clean / motion_blur_15 / motion_blur_25) through two assumed velocity band edges, and
reported cost in dimensionless station spacings. `TABLE II` of the extended abstract
lists "vehicle dynamics" as explicitly excluded, and the conclusion — no
perception-aware speed law beats a constant slow sweep, because feedback arrives after
the bad frame exists — was therefore a statement about an abstraction, not a vehicle.

**The drone deployment study was never run.** `_supplementary/drone_deployment/` is
4,347 lines of assumption-based design: loop rates, latency decomposition, the
two-phase arrest, the blur criterion, the re-observation cycle, the back-up variant.
Its own banner says nothing in it was measured, tested, flown or deployed. Every
number in it is `[ASSUMED]` or `[DERIVED]`, and none of them had ever been put through
the supervisor they were designed for.

E6 executes the second against the first.

## 2. What is measured, modelled, and swept

| Layer | Status in E6 |
|---|---|
| pixels, q, damage score | **measured** — the frozen checkpoint on real patches, at the smear the simulated motion produces |
| supervisor decision | the paper's own semantics (`matlab/+isr/policyStep.m`, `isr.monitorDecision`) |
| vehicle dynamics, arrest, settle, re-acceleration | **modelled**, from the supplementary study's derived formulae |
| decision latency τ | **modelled**, from the study's own decomposition; also swept |
| body-rate disturbance ω | **swept**, including 0 — the study specifies no spectrum |
| flight, site, airframe, power, thrust | **absent**. Not claimed. |

## 3. The measured blur-response surface

E4's three bands are replaced by a continuous physical mapping. During the exposure
the image plane smears by

```
smear_m  = (v + d_s * omega) * t_exp
smear_px = smear_m / GSD
```

and `(q_image, damage_score)` are read from a surface measured at that integer pixel
length. `tools/blur_response.py` builds it by applying the *same* horizontal
motion-blur kernel the paper's degradation battery uses —
`generate_joint_table.degrade_rgb(rgb, ("motion", L))` — for every `L` in 1..40, then
running the identical pipeline: grayscale → `q_image(measure(gray), ref)` for the gate,
and `resize(160,160) / 255` → frozen checkpoint for the score.

The surface is therefore not a lookalike of the paper's measurement, it *is* that
measurement extended along one axis, and the build asserts so: `L = 1` (the identity
kernel), `L = 15` and `L = 25` must reproduce the published `clean`,
`motion_blur_15` and `motion_blur_25` rows of
`_analysis_and_design/results/joint_table.csv` on both q and score. Those agreement
deltas are recorded in `results/blur_response.json` and are the load-bearing check of
this experiment.

Two corridors:

* **concrete** — the same 1,000 test patches the paper uses, 227×227, the Eq. (1)
  calibration basis, GSD 2.203×10⁻³ m/px.
* **TACK** — the 156 real tunnel-lining tiles, 512×512, preprocessed exactly as
  `_external_validation/tools/run_external_experiment.py` does.

Both corridors are held at the **same physical gate extent** (the adopted 0.500 m
square) and differ only in sampling density, so the same physical motion produces
2.26× more blur pixels on the TACK corridor. TACK's true ground sample distance is
not published, so that corridor is a sampling-density variation, not a claim about
TACK's camera geometry.

## 4. Patch identity — the mechanism E4 could not see

A rejection is published τ seconds after the shutter, and the vehicle then needs
`x_stop` to arrest. The re-capture from a standing hold therefore images the surface

```
d_b = v * tau + x_stop
```

downstream of the station it was ordered to re-observe. When `d_b` exceeds the gate
patch extent `G`, the "re-observation" contains **none** of the surface that was
rejected — and the supervisor cannot tell, because it retains one complete
`(q, score, frame-ID)` tuple and the tuple looks valid.

The model therefore tracks which physical patch every capture imaged, and counts
records whose retained tuple came from a different surface than their frame ID,
stations whose class decision was taken on a neighbour's pixels, and damaged stations
lost that way.

The alternative is the study's back-up variant: return to the patch, at the cost its
Sec. 6 derives.

## 5. Arms

* constant sweep at v ∈ {0.30, 0.60, 1.00} m/s — E4's winner
* reactive laws `v = v_max q^a (1-s)^b` for (a,b) ∈ {(1,0),(0,1),(1,1),(2,1)} — E4's losers
* the same with a minimum-speed hold for K ∈ {2,5,20} stations after a re-observation
* **exposure control**: `t_exp` shortened to the study's 1-px-pass limit (3.67 ms) and
  its photon limit on a wet dark lining (1.57 ms) — a *feed-forward* lever that acts
  before the bad frame exists, which is the failure mode E4 diagnosed
* re-observation policy ∈ {hold in place, back up to the patch}
* compute class ∈ {M7-class, NPU-class}, and a sweep of τ over both
* boundary δ ∈ {0.30, 0.50}, with and without the margin monitor

## 6. Validation

1. **The study's own corners.** Before running anything, the model reproduces the
   published Sec. 5 envelope (`v_1`, `t_dec`, `t_settle`, `x_stop`, `M`, `T_obs`,
   `T_reobs,1`) for both compute classes, or it aborts.
2. **Cross-language.** `matlab/runFlightLoop.m` is an independent re-implementation
   that routes its decision through the paper's own `isr.monitorDecision`.
   `tools/compare_flight_oracle.py` compares the two station by station on speed,
   smear, q, score, retained tuple, re-observation count, identity flag, escalation
   and cumulative time, and exits non-zero on any disagreement.
3. **Measured-surface agreement.** As in §3.

## 7. Files

```
tools/blur_response.py          builds the measured blur-response surface
tools/flight_loop.py            the simulator (primary implementation)
tools/compare_flight_oracle.py  cross-language equivalence check
../matlab/runFlightLoop.m       independent MATLAB oracle
params/flight_params.json       every vehicle constant with file:line provenance
results/blur_response_*.csv     the measured surface
results/flight_loop_runs.csv    one row per arm x configuration
results/flight_loop_latency.csv the decision-latency sweep
results/flight_loop_stations.csv per-station trace, reference arms
results/flight_loop_equivalence.json  the cross-language verdict
results/flight_loop.json        manifest, corner validation, aggregates
```

Reproduce with:

```
.venv-tf\Scripts\python.exe _flight_sil\tools\blur_response.py
.venv-tf\Scripts\python.exe _flight_sil\tools\flight_loop.py
matlab -batch "cd matlab; runFlightLoop"
.venv-tf\Scripts\python.exe _flight_sil\tools\compare_flight_oracle.py
```

Results and their reading are in `01_RESULTS.md`.
