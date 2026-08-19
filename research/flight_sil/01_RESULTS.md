# E6 results — flight-in-the-loop re-observation

All numbers below were recomputed from the committed artifacts. Scope is unchanged: no
vehicle was flown, no site was visited, and no on-device inference ran. See `00_README.md`.

Reference configuration unless stated: **concrete corridor, 1,000 stations, M7-class
monitor, hold-in-place re-observation, body-rate gust σ = 1.0 rad/s, δ = 0.30, both
monitors active.** Artifacts: `results/flight_loop_runs.csv` (1,664 runs),
`flight_loop_latency.csv` (648), `flight_loop_stations.csv` (4,000),
`flight_loop.json`, `flight_loop_equivalence.json`.

---

## 1. Validation before any result

| Check | Result |
|---|---|
| Reproduces the study's published Sec. 5 envelope (`v_1`, `t_dec`, `t_settle`, `x_stop`, `M`, `T_obs`, `T_reobs,1`), both compute classes | worst abs. diff **2.62×10⁻⁴** against 4-decimal published values |
| Measured surface equals the paper's own measurement at L = 1, 15, 25 vs `joint_table.csv`, 1,000 uids, q and score | worst **5.0×10⁻⁷** — the CSV's 6-decimal storage limit |
| Cross-language: MATLAB oracle vs Python, 4 arms × 1,000 stations | **4,000 stations, every discrete column exact**; worst continuous 2.71×10⁻¹¹ (cumulative time) |
| Perfect-flight limit collapses onto the published static number | δ = 0.50: **117 escalations = the published 117/1,000 clean union referral**. δ = 0.30: 118, the one extra being `N_06930.jpg` at \|s−δ\| = 0.298583740 against m_min = 0.298584 — a 2.6×10⁻⁷ gap where `joint_table.csv`'s 6-decimal storage rounds the other way |
| Same limit, TACK corridor | **117/156 = 75.0% = the published clean TACK union referral exactly**; its margin component is 101/156 = **64.7%**, the manuscript's figure |

The last two matter most: with a good enough flight and identity preserved, the closed
loop reproduces the static measurement and adds nothing spurious.

## 2. The mechanism E4 could not see: evidence identity

A rejection is published τ after the shutter and the vehicle then needs `x_stop` to
arrest, so a hold-in-place re-capture images the surface `d_b = v·τ + x_stop`
downstream. The gate patch spans `G = 227 × 2.203×10⁻³ = 0.500081 m`.

| | τ (s) | x_stop (m) | d_b (m) | overlap with the rejected patch |
|---|---:|---:|---:|---:|
| M7-class, v = 0.6 | 0.6336 | 0.19196 | **0.5721** | **0.0%** |
| NPU-class, v = 0.6 | 0.0574 | 0.19196 | 0.2264 | 54.7% |

At the study's own nominal cruise speed and its own M7-class latency, the
re-observation contains **none** of the surface it was ordered to re-observe. The
supervisor cannot detect this: it retains one complete `(q, score, frame-ID)` tuple and
the tuple is well formed.

Solving for the boundaries:

* ≥50% overlap requires **v ≤ 0.3032 m/s** (M7) or **v ≤ 0.6350 m/s** (NPU).
* Zero overlap at **v ≥ 0.5402 m/s** (M7), **v ≥ 0.9323 m/s** (NPU).
* At v = 0.6 m/s, 50% overlap needs **τ ≤ 0.0968 s** and any overlap at all needs
  τ ≤ 0.5135 s. At v = 1.0 m/s no non-negative τ preserves overlap.

So **the admissible traverse speed is set by the decision latency through evidence
identity, not by blur** — and the M7-class limit, 0.303 m/s, is essentially the
constant slow sweep E4 already found cheapest, arrived at by an unrelated mechanism.

The latency sweep shows this as a **step, not a gradient**: for v = 0.6 the
misattributed-record count goes 0 → 387 between τ = 0.075 s and τ = 0.100 s, bracketing
the analytic 0.0968 s.

## 3. What it costs at the supervisory boundary

Reference configuration, hold-in-place, M7 (`flight_loop_runs.csv`):

| arm | time (s) | re-obs | escalations | silent misses | misattributed records | decisions on another patch | accepted positives |
|---|---:|---:|---:|---:|---:|---:|---:|
| TEXP_1PX_1.00 | 939.8 | 259 | 31 | 6 | 201 | 228 | 587 |
| TEXP_PHOTON_0.60 | 1013.7 | 134 | 14 | 7 | 78 | 120 | 538 |
| TEXP_1PX_0.60 | 1096.1 | 196 | 23 | 6 | 140 | 173 | 566 |
| FIXED_0.60 *(study nominal)* | 1431.0 | 441 | 45 | 20 | **387** | **395** | **643** |
| FIXED_1.00 | 1473.0 | 567 | 61 | 34 | 489 | 505 | 660 |
| **FIXED_0.30** | 2092.2 | 411 | 94 | **0** | **0** | **0** | **486** |
| PA_1_1 | 2346.5 | 465 | 75 | 10 | 223 | 229 | 589 |
| PA_HOLD_1_1_K20 | 2864.6 | 389 | 98 | **0** | **0** | **0** | 486 |

Three things follow.

**The nominal design point corrupts 39.6% of its own evidence.** At v = 0.6 with the
M7 monitor, **all 396 of 396** hold re-observation episodes image a different surface;
387 records retain a tuple from the wrong patch and 395 of 1,000 class decisions are
taken on a neighbour's pixels.

**It inflates the damage count rather than suppressing it.** There are 500 damaged
stations. Across all 33 runs where identity is preserved the loop accepts **482–488**
positives; across the 19 where it breaks, **490–660**. The nominal point accepts **643
— 157 spurious damage events, +32%**, on the same corridor and the same pixels.
For comparison, E3's deployment-format shift removed 39 accepted damage events; this
is four times larger and in the opposite direction.

**Only two arms are clean, and both are slow.** `FIXED_0.30` and `PA_HOLD_1_1_K20` are
the only hold arms with zero silent misses and zero misattribution. E4's winner
survives the added fidelity — but its real merit is not cost, it is that 0.30 m/s is
the fastest speed at which a hold-in-place re-capture still sees its own patch.

## 4. Two levers E4 did not have

**Shorten the exposure instead of slowing the vehicle.** Smear is `(v + d_s·ω)·t_exp`,
so exposure scales *both* terms while speed scales one. The study's own photometry
(Sec. 3) shows `t_exp = 10 ms` is a conservative choice, not a photon-limited one:
even a wet, dark lining needs ~1.57 ms. Shortening it is **feed-forward** — it acts
before the bad frame exists, which is precisely the failure E4 diagnosed in reactive
speed control. `TEXP_PHOTON_0.60` cuts re-observations from 441 to 134 and time from
1431.0 s to 1013.7 s.

**Back up, and identity is restored for every arm.** Under the back-up policy all
thirteen arms record **0 misattributed records and 0 silent misses**. The price is
1.3–2.3× the mission time. Combining the two levers:

| configuration | time (s) | misattributed | silent misses |
|---|---:|---:|---:|
| TEXP_PHOTON_0.60 + back-up (M7) | **1428.8** | 0 | 0 |
| FIXED_0.30 + hold (M7) | 2092.2 | 0 | 0 |
| FIXED_1.00 + back-up (M7) | 3445.9 | 0 | 0 |

So the cheapest configuration that keeps every record on its own surface is
**shorten the exposure and back up — 1.46× cheaper than the constant slow sweep** at
the same zero-miss, zero-misattribution guarantee. This is the one place where the
usual intuition is vindicated rather than overturned, and it is a lever the abstraction
in E4 could not express.

**Reactive speed laws still lose.** Every `PA_*` arm costs more than `FIXED_0.30`
(2346.5 s vs 2092.2 s) and misattributes more. E4's negative result replicates under
vehicle dynamics, real latency and seconds-based accounting.

## 5. Why speed control has so little authority

At d_s = 0.75 m the rotation term `d_s·ω` exceeds the translation term whenever
ω > v/d_s — that is, above **0.8 rad/s at v = 0.6 m/s**. Measured mean rotation share
of the smear over the gust sweep (`FIXED_0.60`, M7, hold):

| gust σ (rad/s) | 0.0 | 0.5 | 1.0 | 2.0 |
|---|---:|---:|---:|---:|
| mean smear (px) | 2.734 | 3.580 | 4.392 | 5.806 |
| rotation share | 0.231 | 0.409 | 0.490 | 0.567 |
| re-observations | 282 | 378 | 441 | 571 |
| escalations | 30 | 42 | 45 | 60 |
| silent misses | 8 | 10 | 20 | 44 |
| time (s) | 1214.9 | 1343.7 | 1431.0 | 1606.2 |

From half the disturbance range upward the majority of the blur comes from body rate —
which the architecture forbids the perception loop to touch, since L0/L1 must never
depend on perception. A speed controller is pulling the smaller of two levers. ω is
swept, not derived: the study specifies no body-rate spectrum.

## 6. The result that would have been read backwards

Comparing compute classes at the same arm, hold-in-place:

| arm | escalations M7 → NPU | misattributed | silent misses | accepted positives |
|---|---|---|---|---|
| FIXED_0.60 | 45 → **91** (×2.0) | 387 → 0 | 20 → 0 | 643 → 487 |
| TEXP_PHOTON_0.60 | 14 → **117** (×8.4) | 78 → 0 | 7 → 0 | 538 → 482 |

Cutting the decision latency by 11× **doubles to octuples the escalation count**. The
slower monitor looked better because it was clearing stations with a neighbour's
pixels; the faster one re-images the right surface, finds it still referable, and
escalates honestly. Cost falls at the same step, so **a latency regression presents as
an improvement on every metric except the one nobody measures.** This is the same
failure class as E2's unacknowledged baseline: the metric charges the wrong component.

## 7. TACK corridor

156 real tunnel-lining tiles at 512×512, held at the same physical gate extent, so the
same physical motion produces **2.256×** the smear in pixels (227/512 sampling ratio).
Measured mean smear at `FIXED_0.60`, M7, hold: **7.23 px** against the concrete
corridor's 4.39 px. Escalations run 83–100 of 156 (53–64%), consistent with the
published finding that a source-matched 6.2% margin referral expands to 64.7% on clean
TACK. `FIXED_0.30` again reaches 0 misattributed records, at 99 escalations and 13
silent misses. No capture exceeded the surface's 40 px support in any run
(`blur_clipped_captures` = 0 everywhere).

## 8. What this does not establish

The vehicle model is the supplementary study's, and that study is assumption-based:
`a_dec`, `τ_v`, `t_illum`, `t_exp`, `d_s` and the optics are `[ASSUMED]`, and the
inference times are extrapolated from a vendor benchmark for a different board at a
different input size. The body-rate disturbance has no spectrum in the study and is
swept here. `params/flight_params.json` records all 78 constants with file:line
provenance and carries the study's ten internal conflicts, two of which this
extraction found and the study does not disclose (sensor rows 800 vs 720; `t_cap`
0.030 s vs 0.100 s).

No airframe, no site, no on-device inference, no image payload, no filesystem write, no
link. What E6 establishes is a property of the *loop* — that the geometry of arresting
a moving vehicle can silently substitute one surface for another inside an evidence
record the supervisor considers valid — and the price of the two fixes.
