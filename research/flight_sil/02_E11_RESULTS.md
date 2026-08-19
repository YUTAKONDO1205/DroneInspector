# E11 — six-degree-of-freedom virtual flight

Artifacts: `results/flight6dof_runs.csv` (11 runs), `flight6dof_stations.csv`,
`flight6dof.json`. Tools: `tools/flight6dof.py` (model), `tools/flight6dof_run.py`
(driver and gates). Reference cell unless stated: concrete corridor, 120
stations (**60 damaged / 60 sound**, drawn stratified with a fixed seed so every
arm flies the same corridor), mass 0.9 kg, turbulence 1.0 × the study's own
`u_ret`, v = 0.60 m/s, M7-class decision latency, hold-in-place re-observation,
δ = 0.30.

The execution environment for these runs is declared in
`LINK_AND_FLIGHT_CONFIG.md`, which is the single place it is stated. What changed
since E6 is that the vehicle is now a rigid body with attitude, flown by a
controller, rather than a 1-D acceleration profile.

---

## 1. What E6 left open, and what replaces it

E6's own limitations section names two gaps. E11 closes both.

**(a) There was no airframe.** The arrest was a two-phase acceleration profile,
so the camera could not point anywhere but straight at the wall and lateral or
vertical excursions did not exist.

**(b) The body rate had no spectrum.** ω supplies up to 57% of the image smear
in E6's own accounting, and it was an exogenous knob drawn from a half-normal
chosen for convenience.

## 2. The airframe is derived, not invented

A 6-DOF body needs mass and inertia, which the supplementary study does not give.
They are not free parameters here:

| quantity | value | how it is fixed |
|---|---:|---|
| rotor radius | 63.5 mm | from the study's own blockage ratio σ_rotor = 0.0287 at D_bore = 1.5 m |
| arm | 89.8 mm | quad-X with non-overlapping discs |
| span | 179.7 mm | 2 × arm |
| J_xx = J_yy | 2.179 × 10⁻³ kg·m² | point-rotor model on that arm |
| J_zz | 4.359 × 10⁻³ kg·m² | as above |
| gust coupling τ_d | 0.6022 s | **solved** so the velocity jitter equals the study's own v_jit = 0.15 m/s under the study's own u_ret |
| velocity loop gain | 1/τ_v | the study's τ_v |
| acceleration limit | a_dec | the study's a_dec |
| mass | 0.6 / 0.9 / 1.2 kg | **ASSUMED, and swept** — sensitivity reported in §6 |
| attitude bandwidth | 20 rad/s | ASSUMED |

**Dryden (MIL-F-8785C) was deliberately not used.** It is an atmospheric model
whose integral scales are hundreds of metres, describing an aircraft in free air.
This vehicle is inside a 1.5 m bore where the disturbance is rotor-wash
recirculation and the turbulence integral scale is the duct diameter. Using
Dryden here would have been *less* justified than what E6 did. The gust field is
an Ornstein–Uhlenbeck process with RMS `u_ret` and integral scale `D_bore`, and
the moment disturbance is the velocity difference across the rotor span scaled
into the inertial subrange as (b/Λ)^(1/3) — one field, two constants, both the
study's.

## 3. Validation before any result

The controller was not tuned to hit the study's envelope; the corner falls out of
it, because v₁ = a_dec · τ_v = 0.30 m/s is exactly the study's published v₁.

| check | measured | published | Δ |
|---|---:|---:|---:|
| x_stop, fast-attitude limit | **0.19218 m** | 0.19196 m | 0.22 mm |
| v₁ at t_dec, fast-attitude limit | **0.3005 m/s** | 0.3000 m/s | 0.5 mm/s |

The limit is taken as the attitude loop is made arbitrarily fast, with the
integrator step refined to resolve it — that isolates the implementation from the
physics. (Taking the limit without refining the step produced 0.23114 m, which is
numerical noise, not a limit; the step must resolve the fastest loop being
integrated.)

## 4. Result 1 — the kinematic arrest is optimistic by 11.8%

At the real attitude bandwidth the vehicle must tilt before it can decelerate:

> **x_stop = 0.21454 m against the study's kinematic 0.19196 m — +22.6 mm,
> +11.8%.**

This matters because evidence identity depends on `d_b = v·τ + x_stop`. Every
overlap bound E6 derived from the kinematic stopping distance is therefore
slightly optimistic, in the direction that hurts.

## 5. Result 2 — ω is now derived, and it exceeds the study's own threshold

The study defines ω\* = 0.6 rad/s as the body rate above which the rotation term
d_s·ω exceeds the translation term v in the smear. E6 could only sweep ω past it.
Here ω is the closed-loop response of the airframe to the duct's own disturbance:

| turbulence (× study u_ret) | 0.0 | 0.5 | **1.0** | 2.0 |
|---|---:|---:|---:|---:|
| ω_rms (rad/s) | 0.247 | 0.948 | **1.060** | 1.581 |
| mean smear (px) | 2.45 | 2.93 | **3.22** | 7.61 |
| escalations / 120 | 14 | 18 | **23** | 47 |
| misattributed records | 23 | 12 | **17** | 32 |

ω is monotone in the turbulence driving it, which is the model-validity check the
build gates on. (It does **not** gate on ω landing in any particular band: that
would be a criterion chosen to be passed rather than a property of the model.)

**At the study's own nominal recirculation velocity the derived body rate is
1.23 rad/s across the nominal arms — 2.04× the study's own ω\* = 0.6.** So
rotation dominates the smear at the nominal design point: E6 inferred this from a
swept parameter, and here it follows from the airframe and the duct. E6's
conclusion that a speed controller "is pulling the smaller of two levers"
survives being derived rather than assumed.

Note the ω_rms at zero turbulence is 0.247 rad/s, not zero: the attitude loop's
own response to the commanded manoeuvres supplies body rate even in still air.

## 6. Result 3 — backing up no longer fully restores identity

This is the finding a 1-D model cannot produce. In E6, the back-up policy gave
**0 misattributed records in all thirteen arms**. In 6-DOF it does not:

| arm | time (s) | escalations | misattributed | zero-overlap |
|---|---:|---:|---:|---:|
| M7, hold | 131.2 | 23 | 17 | 17 |
| M7, **back up** | 455.0 | 19 | **19** | 19 |
| NPU, hold | 24.5 | 18 | **0** | 0 |
| NPU, **back up** | 57.4 | 16 | 2 | 2 |

Backing up returns the vehicle to the ordered *along-corridor* station, which was
the whole of identity in a 1-D model. With attitude and lateral freedom the
footprint also depends on where the boresight points and where the vehicle sits
across the bore, and returning x does not return those. Backing up costs **3.5×
the mission time and does not reduce misattribution at all** (17 → 19, i.e. no
improvement outside run-to-run variation).

**Cutting the decision latency is what actually fixes identity here**: M7 → NPU
takes misattribution from 17 to **0** and mission time from 131.2 s to 24.5 s.

## 7. Result 4 — a divergence from E6 that should be reported, not smoothed

E6 found that cutting decision latency **raised** escalations (45 → 91 at
FIXED_0.60), because the faster monitor re-images the correct surface and finds
it still referable, so a latency regression presents as an improvement on every
metric except the one nobody measures.

Under 6-DOF the escalation count **falls** with the faster monitor (23 → 18) even
though misattribution goes 17 → 0. The mechanism E6 identified is real and its
identity consequence replicates exactly; the *sign of the escalation count* does
not. The two models differ in what happens during the settle, so the escalation
count is not a stable proxy for identity in either direction. The identity
counters are, which is why they are the ones reported.

## 8. Sensitivity to the one assumed constant

Mass is the only vehicle constant not derived from the study, so it is swept:

| mass (kg) | 0.6 | **0.9** | 1.2 |
|---|---:|---:|---:|
| ω_rms (rad/s) | 1.405 | **1.060** | 1.098 |
| misattributed | 16 | **17** | 22 |
| escalations | 27 | **23** | 22 |
| mission time (s) | 142.4 | **131.2** | 130.3 |

Nothing qualitative moves across a 2× mass range: ω stays above ω\*,
misattribution stays in the same band, and the ordering of the arms is unchanged.

### A defect found and fixed, recorded here rather than quietly corrected

The first run of this experiment reported `accepted_positives = 0` and
`silent_misses = 0` in **every** arm. The cause was the station list: `uids` is
sorted and the prefixes are `N_` and `P_`, so taking the first *n* gave an
all-negative corridor. The escalation and identity counters were still
meaningful, but the corridor was not representative and the two damage counters
were degenerate. Stations are now drawn stratified (60/60) with a fixed seed
shared across arms. All numbers in this document are from the corrected run.

## 9. What this does not establish

The disturbance is calibrated to the study's recirculation velocity and swept
around it; no flow field was independently characterised. The attitude bandwidth
and the mass are assumed, and the mass is swept (§8). The perception numbers are
not re-derived — smear in pixels indexes the same measured blur-response surface
as E6, so the pixels remain measured. Speed and latency values here are the
study's compute classes, not the on-target latency measured in E8; the two are
joined in the manuscript, not inside this model.

The execution environment is declared once, in `LINK_AND_FLIGHT_CONFIG.md`.
