# Control and Re-observation Loop Design

> **Provenance banner.** Supplementary engineering study, **not** part of the IEEE
> ISR/SIAS 2026 extended abstract. Nothing here was measured, tested, flown or
> deployed. No on-board inference has ever run in this project: the firmware's
> `captureInferenceFrame()` is an unimplemented stub returning `{}`, and the Eq. (1)
> quality gate exists only in Python/MATLAB and in the generated `inspection_mil.slx`.
> That model uses a `FixedStepDiscrete` solver with `FixedStep = 1`, `StopTime = 10`
> (`matlab/buildInspectionMIL.m:33`) — a **dimensionless step index**. No second,
> hertz or metre appears anywhere in the executed model. Every rate, latency,
> distance and energy below is proposed here, not reproduced.
>
> **Tags.** Every numeric value carries exactly one:
> `[ASSUMED]` — chosen here, with rationale and range;
> `[DERIVED]` — computed from tagged inputs, formula shown;
> `[DATASHEET]` — a vendor-published figure for a **named part**, cited by URL;
> `[LIT]` — a figure reported by a cited third-party publication that is not a
> component datasheet (declared extension, same convention as sibling file
> `02_aerodynamics_and_confined_flight.md`);
> `[SIB]` — a value imported from a sibling supplementary file of this study,
> carrying that file's own tag, cited by file and section.
> A number with no tag is a defect; none is intended to remain.

---

## 1. Multi-rate loop hierarchy

The re-observation behaviour is an outer supervisory loop that rewrites
*references*, never actuator commands. **Five** loops are proposed, L0–L4
(the innermost four are nested; L4 is off the flight path entirely).

```mermaid
flowchart TD
    subgraph FLIGHT["Stabilising path — must never depend on perception"]
        L0["<b>L0 Attitude / body rate</b><br/>500 Hz (400–1000 Hz) [ASSUMED]<br/>gyro + accel<br/>&rarr; motor torque setpoints"]
        L1["<b>L1 Position / velocity</b><br/>100 Hz (50–100 Hz) [ASSUMED]<br/>VIO + downward/radial ToF + baro<br/>&rarr; attitude + thrust setpoint"]
        L2["<b>L2 Bore guidance</b><br/>10 Hz (10–20 Hz) [ASSUMED]<br/>radial ToF ring, standoff hold<br/>&rarr; velocity setpoint along bore"]
    end
    subgraph PERC["Reference-shaping path — this project"]
        L3["<b>L3 Perception–decision</b><br/>10 Hz assumed; 1.58 Hz achievable on M7,<br/>17.4 Hz on NPU (Sec. 8) [DERIVED]<br/>camera frame + LED sync<br/>&rarr; CONTINUE / REOBSERVE / ESCALATE"]
    end
    subgraph EVID["Non-real-time"]
        L4["<b>L4 Evidence / comms</b><br/>event-driven, mean 3.00 rec/s at p=0 [DERIVED]<br/>&rarr; microSD record, bounded FIFO, ACK/timeout"]
    end
    L3 -->|"discrete mode + v_ref override"| L2
    L2 -->|"velocity setpoint along bore"| L1
    L1 -->|"attitude + thrust setpoint"| L0
    L0 -->|"torque"| ESC["4x ESC + motors"]
    L3 -->|"observation tuple (familyId, V, C, clip, score, q)"| L4
    L2 -.->|"pose / standoff for the record"| L4
    L4 -.->|"no flight authority"| L4
```

**Interfaces and latency budgets.** The budget column is `[DERIVED]` as the sum of
the itemised transport delays in the decomposition below — it is not asserted.
"Sensor-to-output" means the *transport* delay from the physical event to the
publication of that loop's own output, excluding first-order actuator lag.

| # | Loop | Rate `[ASSUMED]` | Period `[DERIVED]` | Sensing | Output / actuation | Delay budget `[DERIVED]` |
|---|---|---:|---:|---|---|---:|
| L0 | Attitude / body-rate | 500 Hz (400–1000 Hz) | 2.0 ms | 3-axis gyro + accel | Motor torque setpoints → ESCs | ≤ 4.0 ms |
| L1 | Position / velocity | 100 Hz (50–100 Hz) | 10 ms | VIO, downward + radial ToF, baro | Attitude + thrust setpoint → L0 | ≤ 30 ms |
| L2 | Bore guidance (standoff hold) | 10 Hz (10–20 Hz) | 100 ms | Radial ToF ring, VIO pose | Velocity setpoint along bore → L1 | ≤ 150 ms |
| L3 | **Perception–decision** (this project) | 10 Hz assumed (5–15 Hz) | 100 ms | Camera frame + LED sync | Discrete mode `CONTINUE`/`REOBSERVE`/`ESCALATE` + `v_ref` override → L2 | ≤ 200 ms |
| L4 | Evidence / comms | Event-driven | mean 0.333 s between records at `p = 0`; 0.333–0.860 s over the Sec. 7 grid `[DERIVED]` | Supervisor outputs, microSD status, link ACK/timeout (no physical sensor) | microSD record, bounded FIFO, ACK/timeout | Not real-time |

**Decomposition of the budgets** — every item `[ASSUMED]` unless marked:

| Loop | Items (ms) | Sum |
|---|---|---:|
| L0 | gyro sample interval @2 kHz 0.5; SPI burst 0.1; **gyro LPF group delay @120 Hz cutoff 1.9** `[LIT]`; rate-controller execution 0.2; DShot frame + ESC commutation 0.5 | **3.2 ms** `[DERIVED]` |
| L1 | VIO exposure+readout 10; VIO front-end + IMU pre-integration 10; EKF update + publish 1.5; half-sample @100 Hz 5.0 `[DERIVED]`; inner L0 3.2 `[DERIVED]` | **29.7 ms** `[DERIVED]` |
| L2 | ToF ring measure+integrate @30 Hz 33.3 `[DERIVED]`; 2-sample median outlier filter 33.3 `[DERIVED]`; guidance execute+publish 1.0; half-sample @10 Hz 50.0 `[DERIVED]`; inner L1 29.7 `[DERIVED]` | **147.3 ms** `[DERIVED]` |
| L3 | `t_cap` 30 `[DERIVED]`; format/resample 5.0; `t_q` 3.865 `[DERIVED]`; `t_inf` **591.7 (M7)** / **15.57 (NPU)** `[DERIVED]`; `t_logic` 1.0; mode publish on internal bus 2.0 | **633.6 ms (M7)** / **57.4 ms (NPU)** `[DERIVED]` |

Two consequences follow immediately and are carried forward. First, the **L0
4.0 ms budget holds only with a 120 Hz gyro low-pass cutoff**: PX4 documents
approximately 1.9 ms of added delay at 120 Hz, 3.8 ms at 60 Hz and 8 ms at 30 Hz
`[LIT]`, and documents that 4 kHz gyro publication "is only recommended for
controllers with STM32H7 processor or newer (2 kHz value is near the limit for
less capable processors)" `[LIT]`
([PX4 MC Filter Tuning & Control Latency](https://docs.px4.io/main/en/config_mc/filter_tuning),
retrieved 2026-08-08). Substituting a 60 Hz cutoff raises the L0 sum to 5.1 ms
and a 30 Hz cutoff to 9.3 ms `[DERIVED]`, both over budget — filter tuning, not
CPU speed, is what spends the inner budget.

Second, **the L3 ≤ 200 ms budget is met by the NPU class only** (57.4 ms, 28.7 %
`[DERIVED]`); the M7 class consumes 317 % of it `[DERIVED]`. Note that this
budget is the *decision* latency `τ` (shutter → mode published), which is a
different quantity from the re-observation cycle time `T_reobs,1` of Sec. 5
(1.414 s M7 / 0.838 s NPU): the cycle additionally contains manoeuvre and
illumination time during which no decision is pending. The two are not in
conflict and are not comparable.

L2 and L3 rates are `[ASSUMED]` for this concept; no autopilot publishes them.

## 2. The re-observation state machine

Transition names and IDs are the *executed* ones, read from
`matlab/buildInspectionMIL.m:185` and `matlab/runSimulinkFaultCampaign.m:826–836`.
There are **nine**, IDs 1–9. IDs 8 and 9 are the accept path — the only
transitions that close an inspection family successfully — and they are the
nominal outcome of a re-observation loop that works.

```mermaid
stateDiagram-v2
    direction LR
    [*] --> IDLE
    IDLE --> DUP: 1 DUPLICATE_IGNORED<br/>guard obsId <= lastId<br/>no consume, no audit
    DUP --> IDLE
    IDLE --> CONSUMED: consume=true, audit=true<br/>(unconditional, before any branch)
    CONSUMED --> CAPRETRY: 2 CAPTURE_RETRY<br/>guard ~obsValid, cameraFails<3
    CAPRETRY --> CONSUMED
    CONSUMED --> SAFECAP: 3 SAFE_CAPTURE<br/>guard cameraFails>=3
    CONSUMED --> STORETRY: 4 STORAGE_RETRY<br/>guard ~storageOk, storageFails<3
    STORETRY --> CONSUMED
    CONSUMED --> SAFESTO: 5 SAFE_STORAGE<br/>guard storageFails>=3
    CONSUMED --> REOBS: 6 REOBSERVE<br/>guard reject AND retry<2<br/>action retry++
    REOBS --> CONSUMED: next observation of same family
    CONSUMED --> ESC: 7 ESCALATE<br/>guard reject AND retry>=2<br/>action review, emit best-q tuple
    CONSUMED --> ACCP: 8 ACCEPT_POSITIVE<br/>guard ~reject AND score>=delta
    CONSUMED --> ACCN: 9 ACCEPT_NEGATIVE<br/>guard ~reject AND score<delta
    ESC --> IDLE: family closes, retry:=0
    ACCP --> IDLE: family closes, retry:=0
    ACCN --> IDLE: family closes, retry:=0
    SAFECAP --> [*]: absorbing
    SAFESTO --> [*]: absorbing
```

| ID | Transition | Guard (as executed) | Action | Next | Flight binding proposed here |
|---:|---|---|---|---|---|
| 1 | `DUPLICATE_IGNORED` | `hasLast && obsId <= lastId` | none; assert `duplicate_tuple_violation` if the replayed `(familyId,V,C,clip,score)` differs | idle | none — the vehicle keeps flying |
| 2 | `CAPTURE_RETRY` | `~obsValid`, `cameraFails < 3` | `cameraFails++`, `review=true` | consumed | re-trigger shutter in place; no manoeuvre |
| 3 | `SAFE_CAPTURE` | `cameraFails >= 3` | `safe=true`, `safeTerm=true`, family closes | **absorbing** | abort + egress (Sec. 11) |
| 4 | `STORAGE_RETRY` | `~storageOk`, `storageFails < 3` | `storageFails++`, `review=true` | consumed | retry microSD write; no manoeuvre |
| 5 | `SAFE_STORAGE` | `storageFails >= 3` | `safe=true`, `safeTerm=true`, family closes | **absorbing** | abort + egress |
| 6 | `REOBSERVE` | `reject && retry < 2` | `retry++` | consumed | **stop, settle, re-illuminate, re-capture** (Sec. 5) |
| 7 | `ESCALATE` | `reject && retry >= 2` | `review=true`, emit `(bestQ,bestScore,bestId)`, `retry:=0`, family closes | idle | queue the review record, **continue the traverse**; do not wait for the operator |
| 8 | `ACCEPT_POSITIVE` | `~reject && score >= delta` | emit best tuple, `retry:=0`, family closes | idle | resume/continue cruise; release any `v_ref` override |
| 9 | `ACCEPT_NEGATIVE` | `~reject && score < delta` | emit best tuple, `retry:=0`, family closes | idle | resume/continue cruise; release any `v_ref` override |

Four properties of the executed logic that the deployment design must preserve:

- **Consume-once.** A replayed `obsId` yields ID 1 with no consume and no audit.
- **Audit-always.** `consume=true; audit=true` are set *before* any branch, so
  low-`q`, low-margin and negative observations all attempt an audit.
- **One complete tuple.** `bestQ/bestScore/bestId` are written together under the
  single test `if q > bestQ`, so no synthetic max-`q`/max-score pair can arise.
- **Enqueue precedes the reject branch** (`buildInspectionMIL.m:343`): *every*
  valid, storable observation asserts `enqueue`, including ones later rejected
  and retried. Re-observation multiplies outbound records, not only flight time.

Rejection is `r = 1[q < q_min ∨ |s − δ| < m_min]` with `q_min = 0.98` `[SIB]`
(frozen in the extended abstract; `runSimulinkFaultCampaign.m:224` sets
`"qMin",0.98`). One episode therefore consumes **at most three observations**:
the original plus `N_max = 2` re-observations (`"NMax",uint16(2)`, same line).

## 3. Sensing geometry, standoff, and the blur criterion

**Standoff must be reconciled with the ToF ring before any optics follow.** A
strictly bore-centred vehicle in a 1.5–3.0 m bore `[ASSUMED]` sees a wall
standoff of 0.75–1.50 m, not 0.5 m; sibling `02_aerodynamics_and_confined_flight.md`
§3.3 makes the same point in reverse ("A 0.5 m camera standoff in a 1.5 m bore
places the vehicle 0.25 m off-axis"). **Bore-centring and a 0.5 m standoff cannot
both hold in a 1.5 m bore.** This section therefore renames L2 *standoff hold*
rather than bore centring, and adopts a nominal `d_s = 0.75 m` `[ASSUMED]`
(range 0.50–1.50 m), which is bore-centred in a 1.5 m bore and eccentric
elsewhere; the unused ToF returns become clearance monitors, not a centring
reference.

**Optics.** Global-shutter sensor, 1280 × 800 px at 3.0 µm pitch `[ASSUMED]`
(representative of readily available machine-vision modules; **no component
datasheet was verified for this section**, so this is not tagged `[DATASHEET]`),
lens `f = 3.6 mm` `[ASSUMED]`, aperture `f/2.0` `[ASSUMED]`.

```
sensor width  S_w = 1280 px x 3.0 um                 = 3.840 mm            [DERIVED]
HFOV          = 2 atan(S_w / 2f) = 2 atan(3.84/7.2)  = 56.1 deg            [DERIVED]
along-bore footprint W = d_s S_w / f = 0.75 x 3.84/3.6 = 0.800 m           [DERIVED]
cross-bore footprint H = d_s S_h / f = 0.75 x 2.40/3.6 = 0.500 m           [DERIVED]
```

**Global shutter is a requirement, not a preference.** A rolling shutter with a
20 ms readout at `v = 0.6 m/s` skews the frame top-to-bottom by
`v·t_read = 0.6 × 0.020 = 12.0 mm` `[DERIVED]` — 5.4 px at the gate scale below,
19.2 px at native — which Eq. (1)'s Laplacian-variance term reads as directional
blur it was never calibrated against.

**Which GSD governs is unresolved, so all three are carried.** Eq. (1) was
calibrated on 227×227 patches (`_external_validation/tools/run_commons_conduit_probe.py:26`:
"the calibration basis is 227x227"), and `_analysis_and_design/tools/generate_joint_table.py`
computes `q_image` on a **227×227 grayscale** array while feeding a separate
`cv2.resize(deg,(160,160))` RGB array to the classifier (α = 1.00 — fact ledger
`_extended_abstract/00_FACT_LEDGER.md:299`, B9 at :186). The two are different
arrays from the same frame *by construction*. So `t_q` is charged at 227² and
`t_inf` at 160², and the open question is only what *physical extent* the 227×227
gate patch spans. Three candidates, all carried through Sec. 12:

| Gate geometry | Pixels `N` | Physical extent | `GSD = extent/px` `[DERIVED]` |
|---|---:|---|---:|
| Native sensor row | 1280 | 0.800 m | 6.250×10⁻⁴ m/px |
| **227×227 resample of the 0.500 m square (adopted nominal)** | 227 | 0.500 m | **2.203×10⁻³ m/px** |
| 160×160 network input over the same square | 160 | 0.500 m | 3.125×10⁻³ m/px |

**Blur criterion, translation *and* rotation.** For a multirotor the residual
body rate contributes `d_s·ω` to image-plane velocity, and at `d_s = 0.75 m` it
dominates modest translation. One pixel of smear at exposure `t_exp = 10 ms`
`[ASSUMED]` therefore requires

```
v_res + d_s w_res  <=  GSD / t_exp                                     [DERIVED]
adopted nominal:   2.203e-3 / 0.010            = 0.2203 m/s smear-rate budget
50/50 split [ASSUMED]:  v_res = 0.1101 m/s ;  w_res = 0.1101/0.75 = 0.1468 rad/s
native  scale:  budget 0.0625 m/s -> v_res 0.03125 m/s
160-px  scale:  budget 0.3125 m/s -> v_res 0.15625 m/s
```

**The first (moving) observation deliberately does not meet this criterion, and
that is the entire point of stopping.** At `v = 0.6 m/s` the pass smear is
`v·t_exp = 6.00 mm` `[DERIVED]` = 2.72 px at the gate scale, 9.60 px at native
(sibling §7 of `02_…` gets the same 6.00 mm at a different assumed GSD). Adding
`ω = 0.2 rad/s` `[ASSUMED]` gives 7.50 mm = 3.40 px `[DERIVED]`. So the pass is
~3× the settled budget and the re-observation is genuinely sharper — there is no
contradiction between a moving nominal capture and a 1-px settle criterion, only
a factor. The alternative design fix is a **strobed short exposure on the pass**:
`t_exp,pass ≤ GSD/v = 2.203×10⁻³ / 0.6 = 3.67 ms` `[DERIVED]` would make the
pass 1-px-clean and eliminate a class of re-observations outright.

That fix is photometrically affordable, which is worth showing rather than
asserting. With 4000 lm `[SIB]` (`01_power_and_energy_budget.md` §2), 50 % of
flux inside the 0.800 × 0.500 m frame `[ASSUMED]`, diffuse surface reflectance
`ρ_s = 0.25` `[ASSUMED]`, `f/2.0`, sensitivity `S = 400` `[ASSUMED]` and
`K = 12.5`:

```
E_v = 0.5 x 4000 lm / 0.400 m^2                    = 5000 lx             [DERIVED]
L_v = rho_s E_v / pi = 0.25 x 5000 / pi            = 397.9 cd/m^2        [DERIVED]
t   = N^2 K / (L_v S) = (2.0^2 x 12.5)/(397.9x400) = 3.14e-4 s = 0.31 ms [DERIVED]
wet/dark lining, rho_s = 0.05 [ASSUMED]            = 1.57 ms             [DERIVED]
```

Even a black, wet lining needs only ~1.6 ms, comfortably under the 3.67 ms
1-px-pass limit. **`t_exp = 10 ms` is a conservative choice, not a photon-limited
one** — which makes it a free design variable and is why Sec. 12 sweeps it.

## 4. Deceleration authority in a confined bore

`a_dec` is a *tilt* decision, not a thrust decision, and is mass-independent:

```
theta_dec = atan(a_dec/g) = atan(1.0/9.81)         = 5.82 deg            [DERIVED]
```

with `a_dec = 1.0 m/s²` `[ASSUMED]`, range 0.5–2.0 m/s². Sibling `02_…` §7 takes
`θ_max = 10°` → `a = 1.730 m/s²` as the *tilt-limited maximum*; this section
deliberately uses 58 % of that, for reasons that are physical rather than
stylistic and that the word "conservative" alone does not establish:

- **Reference vehicle** `m = 1.2 kg` `[SIB]` (`02_…` §1; sibling `01_…` uses
  0.90 kg — the two supplementary files differ and neither is measured),
  thrust-to-weight `T/W = 2.0` `[ASSUMED]`, motor+prop first-order lag
  `τ_m = 30 ms` `[ASSUMED]` (range 15–60 ms). The tilt itself costs only
  `1/cos 5.82° = 1.005` `[DERIVED]` of extra thrust; the lag, not the authority,
  is what limits how fast the tilt can be commanded inside a bore.
- **Un-modelled disturbances already consume authority.** Ceiling/wall
  proximity gives an un-modelled thrust bias of order **+5.3 % at z = 0.2 m**
  `[SIB]` (`02_…` §3.2) with *positive* feedback and no restoring term
  (`02_…` §3.4); tunnel draught turbulence contributes a fluctuating
  **0.105 N ⇒ 0.0875 m/s²** `[SIB]` (`02_…` §6). Commanding 1.73 m/s² in a 1.5 m
  bore excites exactly this feedback during the manoeuvre the monitor triggers.
- **The self-induced return flow is the binding physical objection.** In a 1.5 m
  dead-end bore the vehicle generates an ambient flow of **0.30 m/s** `[SIB]`
  (`02_…` §4). That is **2.72×** the `v_res = 0.110 m/s` settle criterion of
  Sec. 3 `[DERIVED]`. If that estimate is even approximately right, **the settle
  criterion is unattainable in the smallest bore**: the vehicle's own wake, not
  the lining, would consume the retry budget, and Sec. 7's `p → 1` row becomes
  the operating point rather than a bound. No term in this document models it.

## 5. Latency of one re-observation cycle

**Two-phase arrest, one model, no double counting.** The previous formulation
summed a constant-deceleration stop-to-zero with a first-order decay restarted
from a non-zero speed — two incompatible models of the same transient. The
corrected model is a single profile with a *derived* crossover:

- **Phase A, rate-limited.** Constant `a_dec` from `v` down to `v_1`, the speed
  below which the velocity loop is no longer deceleration-saturated. A
  first-order loop of time constant `τ_v` commanding a stop from `v_1` produces
  initial deceleration `v_1/τ_v`; that equals `a_dec` exactly at
  **`v_1 = a_dec τ_v = 1.0 × 0.30 = 0.300 m/s`** `[DERIVED]`. (This replaces the
  previously untagged "initial residual 0.30 m/s"; it is now a consequence of
  `a_dec` and `τ_v`, not a free number.)
- **Phase B, linear.** First-order decay from `v_1` to `v_res`.

```
t_dec    = (v - v_1)/a_dec = (0.600 - 0.300)/1.0            = 0.3000 s    [DERIVED]
t_settle = tau_v ln(v_1/v_res) = 0.30 ln(0.300/0.110132)
         = 0.30 x 1.00210                                    = 0.30063 s   [DERIVED]
x_stop   = (v^2 - v_1^2)/(2 a_dec) + tau_v (v_1 - v_res)
         = (0.360-0.090)/2 + 0.30(0.300-0.110132)
         = 0.135000 + 0.056960                               = 0.19196 m   [DERIVED]
t_acc    = v/a_acc = 0.600/1.0 (a_acc = a_dec [ASSUMED])      = 0.6000 s    [DERIVED]
x_acc    = v^2/(2 a_acc) = 0.360/2.0                          = 0.18000 m   [DERIVED]
```

Re-acceleration is **not** blur-constrained (no capture occurs during it), so a
constant-acceleration model suffices there.

**Per-observation compute terms.**

```
t_cap = t_exp + t_read = 0.010 + 0.020 [both ASSUMED]         = 0.0300 s   [DERIVED]
t_q   = 15 N / (eta f_clk),  N = 227^2 = 51,529 px [DERIVED, Sec. 3]
      = 15 x 51,529 / (0.5 x 4.0e8)
      = 7.72935e5 ops / 2.0e8 ops/s                           = 3.865 ms   [DERIVED]
```

with ≈ 15 integer ops/px `[ASSUMED]` (5-tap Laplacian + Σ/Σ² ≈ 9; RMS contrast
Σ/Σ² ≈ 3; two clip compares + counter ≈ 3; range 10–25), effective throughput
`η = 0.5 op/cycle` `[ASSUMED]` at `f_clk = 400 MHz` `[ASSUMED]`. Range 1.9–9.7 ms
across `η` and the three gate geometries. On an 800 MHz Cortex-M55-class host
`t_q` halves to 1.93 ms `[DERIVED]`, which is immaterial against `T_obs`.

**Inference — anchored on this project's actual network.** The classifier is
MobileNetV2 **α = 1.00** at 160×160 (`00_FACT_LEDGER.md:299`; sibling `05_…` §1
and `01_…` §3 use the same width). ST's model-zoo benchmark table
`image_classification/mobilenetv2/README.md` reports, for **int8 MobileNet v2 1.0,
imagenet, 224×224×3**: **1118.27 ms** on STM32H747I-DISCO (Cortex-M7, 400 MHz,
1 CPU) and **20.45 ms** on STM32N6570-DK (NPU) `[DATASHEET]`
([stm32ai-modelzoo, image_classification/mobilenetv2/README.md](https://github.com/STMicroelectronics/stm32ai-modelzoo/blob/main/image_classification/mobilenetv2/README.md),
retrieved 2026-08-08; **no commit or release tag was available at retrieval, so
the citation is not version-pinned**). An earlier draft of this section anchored
on the *0.35-width* rows (96.75 / 298.62 ms, which are additionally the
`0.35 fft | Flowers` variant, not the plain `0.35 | imagenet` rows at 113.43 /
321.76 ms on the same board) — that substituted a different network for this
project's and is corrected here; the α = 1.00 anchor is **3.8× slower**.

160×160 is not a benchmarked input, so it must be extrapolated. Convolutional
work scales with spatial area but a fixed per-inference overhead does not, so the
overhead fraction is estimated from the only pair of resolutions the same board
reports for the same model (`0.35 | imagenet`, 128² and 224²) and then applied to
the α = 1.00 point:

```
M7:  slope = (321.76-113.43)/(50,176-16,384)            = 6.1651e-3 ms/px  [DERIVED]
     intercept = 113.43 - 6.1651e-3 x 16,384            = 12.42 ms        [DERIVED]
     overhead fraction at 224^2 = 12.42/321.76          = 3.86 %          [DERIVED]
     alpha=1.00 overhead = 0.0386 x 1118.27             = 43.17 ms        [DERIVED]
     pixel term = (1118.27-43.17)/50,176                = 2.1427e-2 ms/px [DERIVED]
     t_inf,M7(25,600 px) = 43.17 + 2.1427e-2 x 25,600   = 591.7 ms        [DERIVED]
NPU: same method on (5.83 @128^2, 8.68 @224^2) -> overhead fraction 51.2 % [DERIVED]
     t_inf,NPU(25,600 px) = 10.48 + 1.9889e-4 x 25,600  = 15.57 ms        [DERIVED]
```

Pure area scaling without the overhead correction gives 570.5 ms (M7) and
10.43 ms (NPU) `[DERIVED]`, so the two methods bracket the M7 figure within
3.7 % and the NPU figure within 49 %. The NPU-class value is now `[DERIVED]`
rather than a 15 ms pick from a composite 2.47–34.74 ms interval that no single
model spans (2.47 ms is `0.35 fft | Person`; 34.74 ms is `1.4 | imagenet`).
`t_logic` (fusion + supervisor) = **1 ms** `[ASSUMED]`; format/resample 5 ms and
mode publish 2 ms `[ASSUMED]` per Sec. 1.

**Cycle decomposition.** Charge each term where it actually occurs:

| Symbol | Meaning | M7-class | NPU-class | Tag |
|---|---|---:|---:|---|
| `τ = t_cap + t_fmt + t_q + t_inf + t_logic + t_pub` | shutter → mode published | 0.6336 s | 0.0574 s | `[DERIVED]` |
| `T_obs = t_illum + τ` | one further observation from a standing hold | 0.8336 s | 0.2574 s | `[DERIVED]` |
| `M = (t_dec + t_settle − x_stop/v) + (t_acc − x_acc/v)` | manoeuvre excess over uninterrupted cruise, charged **once per episode** | 0.5807 s | 0.5807 s | `[DERIVED]` |
| `T_reobs,1 = M + T_obs` | episode with one re-observation | **1.414 s** | **0.838 s** | `[DERIVED]` |
| `T_reobs,2 = M + 2 T_obs` | episode saturating `N_max = 2` | **2.248 s** | **1.096 s** | `[DERIVED]` |

with `t_illum = 0.200 s` `[ASSUMED]` (two auto-exposure frames at 10 Hz; 0.05 s
with fixed LED current and locked exposure, 0.50 s with slow AE). Worked
substitution for `M`:
`(0.3000 + 0.30063 − 0.19196/0.600) + (0.6000 − 0.18000/0.600)`
`= (0.60063 − 0.31993) + (0.6000 − 0.30000) = 0.28070 + 0.30000 = 0.58070 s`.

**The re-acceleration term now exists and deceleration is no longer
double-charged.** Retries 2 and 3 of an episode begin from rest, so they cost
`T_obs` only; the arrest and the return to cruise are charged once, and each is
credited the cruise time it displaces.

```mermaid
sequenceDiagram
    autonumber
    participant L3 as L3 perception
    participant L2 as L2 guidance
    participant V as Vehicle
    Note over V: t = 0.000 s, cruising at 0.600 m/s
    L3->>L3: t=0.000 shutter opens (t_exp 10 ms)
    L3->>L3: t=0.030 frame read out
    L3->>L3: t=0.035 resample / format
    L3->>L3: t=0.0389 q evaluated (Eq. 1, 227x227)
    L3->>L3: t=0.6306 classifier output (160x160, M7)
    L3->>L3: t=0.6316 fusion + supervisor -> REOBSERVE (ID 6)
    L3->>L2: t=0.6336 mode + v_ref := 0 published (tau ends; 0.380 m overshot)
    L2->>V: t=0.6336 rate-limited decel at 1.0 m/s2
    V-->>L2: t=0.9336 v = v_1 = 0.300 m/s (end of phase A)
    V-->>L2: t=1.2343 v <= v_res = 0.110 m/s, w <= 0.147 rad/s (settle gate passed)
    L2->>L3: t=1.2343 hold confirmed, 0.192 m further travelled
    L3->>L3: t=1.4343 LED / AE re-armed (t_illum 0.200 s)
    L3->>L3: t=1.4643 observation 2 read out
    L3->>L2: t=2.0679 mode published (ACCEPT, ID 8 or 9)
    L2->>V: t=2.0679 re-accelerate to 0.600 m/s
    Note over V: t = 2.668 s cruise restored, 0.752 m covered<br/>uninterrupted cruise would have taken 1.253 s<br/>excess = 1.414 s = T_reobs,1
```

**Envelope, with the corner arithmetic shown.** Swept: `v ∈ [0.3, 1.0] m/s`,
`τ_v ∈ [0.2, 0.5] s`, `t_illum ∈ [0.05, 0.50] s`, gate geometry ∈ {native, 227,
160} (which sets both `v_res` and `N` for `t_q`), compute class ∈ {M7, NPU}.
Fixed: `a_dec = a_acc = 1.0 m/s²`, `t_exp = 10 ms`, `t_cap`, `t_fmt`, `t_logic`,
`t_pub`.

| Corner | `v` | `τ_v` | gate | `t_illum` | class | `v_1` | `t_dec` | `t_settle` | `x_stop` | `M` | `T_obs` | **`T_reobs,1`** |
|---|---:|---:|---|---:|---|---:|---:|---:|---:|---:|---:|---:|
| Low | 0.3 | 0.2 | 160 | 0.05 | NPU | 0.200 | 0.100 s | 0.0494 s | 0.0337 m | 0.1869 s | 0.1055 s | **0.292 s** |
| Nominal | 0.6 | 0.3 | 227 | 0.20 | NPU | 0.300 | 0.300 s | 0.3006 s | 0.1920 m | 0.5807 s | 0.2574 s | **0.838 s** |
| Nominal | 0.6 | 0.3 | 227 | 0.20 | M7 | 0.300 | 0.300 s | 0.3006 s | 0.1920 m | 0.5807 s | 0.8336 s | **1.414 s** |
| High | 1.0 | 0.5 | native | 0.50 | M7 | 0.500 | 0.500 s | 1.3863 s | 0.6094 m | 1.7769 s | 1.2065 s | **2.983 s** |

**`T_reobs,1` ∈ [0.292, 2.983] s** `[DERIVED]`. Every endpoint is reproducible
from the formulae above and the swept ranges; the previously published
[0.61, 3.48] s was not, and is withdrawn.

**Reconciliation with the sibling files.** `02_…` §7 gives `t_reobs = 2.917 s`
and `01_…` §4 gives `t_re = 4.7 s`. Both assume `t_settle = 1.5 s` as a fixed
guess; under this section's first-order model a 1.5 s settle corresponds to
`v_res = v_1 e^{−1.5/0.30} = 0.300 × e^{−5} = 2.02 mm/s` `[DERIVED]`, roughly
50× tighter than any 1-px blur criterion requires. The three numbers are
consistent once that is seen: this file derives the settle from a blur budget
instead of assuming it, `02_…` includes a back-up leg (compare Sec. 6 below,
4.808 s), and `01_…` adds a 1.0 s re-acceleration on top of the same 1.5 s guess.

## 6. Back-up variant, fully accounted

If the *same* patch must be re-imaged at the same geometry, the vehicle must
return the ground it gave up — both legs, plus a second settle after moving.

```
overshoot d_b = v tau + x_stop = 0.600 x 0.633556 + 0.191960
              = 0.380133 + 0.191960                        = 0.572094 m   [DERIVED]
back-up, triangular at a_b = 0.5 m/s^2 [ASSUMED]:
  t_back = 2 sqrt(d_b/a_b) = 2 sqrt(1.144188) = 2 x 1.069667 = 2.13933 s  [DERIVED]
  peak back-up speed = sqrt(a_b d_b) = sqrt(0.286047)        = 0.5348 m/s [DERIVED]
forward re-traverse: accelerate 0.180 m in 0.600 s, then
  (0.572094-0.180)/0.600                                     = 0.65349 s
  t_fwd = 0.600 + 0.65349                                    = 1.25349 s  [DERIVED]
total from shutter (R = 1) = tau 0.633556 + (t_dec+t_settle) 0.600630
  + t_back 2.139334 + re-settle 0.300630 + T_obs 0.833556 + t_fwd 1.253490
                                                             = 5.76120 s  [DERIVED]
baseline over the same ground = d_b/v = 0.572094/0.600       = 0.95349 s  [DERIVED]
T_reobs,back(R=1) = 5.76120 - 0.95349                        = 4.808 s    [DERIVED]
T_reobs,back(R=2) = 4.808 + T_obs                            = 5.641 s    [DERIVED]
NPU equivalents: d_b = 0.226419 m, t_back = 1.34587 s
  T_reobs,back(R=1) = 2.862 s ; (R=2) = 3.119 s              [DERIVED]
```

**Backing up costs 3.40× (M7) / 3.42× (NPU) the station-hold cycle** `[DERIVED]`
(4.808/1.414; 2.862/0.838). The earlier "3.07 s" charged the backward leg only
and omitted the forward re-traverse and the re-settle; it is withdrawn. These are
values at the **nominal** operating point, not an envelope — no corner sweep is
performed for the back-up variant, and none is claimed.

## 7. Boundedness, worst case per metre, no livelock

`Δ = 0.20 m` along-bore capture stride `[ASSUMED]`, giving
`n_obs = 1/Δ = 5 obs/m` `[DERIVED]` and along-bore overlap
`(W − Δ)/W = (0.800 − 0.200)/0.800 = 75 %` `[DERIVED]` on the Sec. 3 footprint.

**Retries of the same patch are not independent, so independence is a swept
parameter, not an assumption.** Rejection is driven by persistent properties of
that patch — texture, standoff, illumination, and (Sec. 4) the vehicle's own
wake. Let `p` `[ASSUMED]` be the first-observation rejection probability and
`ρ ∈ [0,1]` `[ASSUMED]` the retry correlation, with conditional re-rejection
probability `p_r = ρ + (1−ρ)p`. Then with `R` capped at `N_max = 2`:

```
E[R] = p(1 - p_r) x 1 + p p_r x 2 = p(1 + p_r)                            [DERIVED]
  rho = 0 (independent):   p_r = p  -> E[R] = p + p^2   (the old formula)
  rho = 1 (fully correlated): p_r = 1 -> E[R] = 2p
```

Extra time per metre charges the manoeuvre once per *episode that stops at all*
and `T_obs` once per re-observation:

```
t_per_m = 1/v + n_obs [ p M + E[R] T_obs ]                                [DERIVED]
```

| `p` `[ASSUMED]` | `ρ` `[ASSUMED]` | `E[R]` `[DERIVED]` | `t_per_m` (M7) `[DERIVED]` | `v_eff` `[DERIVED]` | × nominal |
|---:|---:|---:|---:|---:|---:|
| 0.00 | — | 0.000 | 1.667 s/m | 0.600 m/s | 1.00 |
| 0.10 | 0 | 0.110 | 2.416 s/m | 0.414 m/s | 1.45 |
| 0.10 | 1 | 0.200 | 2.791 s/m | 0.358 m/s | 1.67 |
| 0.30 | 0 | 0.390 | 4.163 s/m | 0.240 m/s | 2.50 |
| 0.30 | 1 | 0.600 | 5.038 s/m | 0.199 m/s | 3.02 |
| 1.00 (persistently unusable) | any | **2.000** | **12.906 s/m** | 0.078 m/s | **7.74** |
| 1.00, NPU class | any | 2.000 | 7.145 s/m | 0.140 m/s | 4.29 |
| 1.00, M7 + back-up variant | any | 2.000 | 29.873 s/m | 0.033 m/s | 17.92 |

Worked substitution for the `p = 0.10, ρ = 0` row:
`1.6667 + 5 × (0.10 × 0.58070 + 0.110 × 0.83356) = 1.6667 + 5 × 0.149768 = 2.4155 s/m`.
Correlation is worth 15.5 % at `p = 0.10` and 21.0 % at `p = 0.30` `[DERIVED]` —
material, but it does not change the sign of any conclusion, which is why the old
independence-only table was wrong in magnitude, not in kind.

**Livelock argument, unchanged in substance.** Because the `retry < 2` guard
forces `ESCALATE` on the third rejection and clears the counter, a surface that
*never* satisfies the gate still yields a **finite** 12.906 s/m — 7.74× nominal,
not unbounded. Over a **100 m** traverse `[ASSUMED]` (inside the 54.6–232.6 m
single-pack coverage band of sibling `01_…` §4 `[SIB]`):

| Case | `t_per_m` | 100 m elapsed `[DERIVED]` |
|---|---:|---:|
| Nominal, `p = 0` | 1.667 s/m | **167 s (2.8 min)** |
| `p = 1`, NPU, station hold | 7.145 s/m | 714 s (11.9 min) |
| `p = 1`, M7, station hold | 12.906 s/m | **1,291 s (21.5 min)** |
| `p = 1`, M7, back-up variant (nominal operating point, **not** an envelope bound) | 29.873 s/m | 2,987 s (49.8 min) |

## 8. Mission-level abort predicate, with numbers

Sibling `01_…` §4 gives usable energy `E_usable = 1.279×10⁵ J` `[SIB]` and total
vehicle power `P_total = 244.4 W` `[SIB]`, hence `t_hover = 523.3 s` `[SIB]`.
At `p = 0` this reproduces that file's coverage independently:
`523.3/1.6667 = 314.0 m` versus its 313.9 m `[DERIVED]` — a consistency check,
not a new result. **Every worst case in Sec. 7 exceeds one pack**: 1,291 s is
2.47× the 523 s endurance `[DERIVED]`.

Egress must be reserved, so define penetration depth `L` by
`L·t_per_m·P + k·(L/v_eg)·P = E_usable`, with egress speed `v_eg = 1.0 m/s`
`[ASSUMED]` (no observation on the way out) and reserve factor `k = 1.5`
`[ASSUMED]`:

```
L = E_usable / [ P (t_per_m + k/v_eg) ] = 523.3 / (t_per_m + 1.5)          [DERIVED]
```

| Case | `L` reachable `[DERIVED]` |
|---|---:|
| `p = 0` | 165.3 m |
| `p = 1`, NPU, hold | 60.5 m |
| `p = 1`, M7, hold | **36.3 m** |
| `p = 1`, M7, back-up | 16.7 m |

**The predicate.** For a mission planned to 100 m, the feasible per-metre cost is
`t_per_m ≤ 523.3/100 − 1.5 = 3.733 s/m` `[DERIVED]`, i.e. an extra-time budget of
2.067 s/m. Solving `n_obs[pM + E[R]T_obs] = 2.067` for `p`:

| Compute class | `p_crit` at `ρ = 1` `[DERIVED]` | `p_crit` at `ρ = 0` `[DERIVED]` |
|---|---:|---:|
| M7 | **0.184** | 0.254 |
| NPU | 0.377 | 0.435 |

Compare against this project's own simulation-derived referral rates
(`_analysis_and_design/results/joint_policy.json`, `gate_paper_point`,
`q_min = 0.98`): **clean 6.2 %** `[SIB]` is comfortably inside every `p_crit`;
**degraded 84.26 %** `[SIB]` is far outside all of them. A degraded conduit is
not merely slower on the M7 path — a 100 m sortie is infeasible by a factor of
3.5 in per-metre cost, and no amount of retry tuning recovers it.

Proposed online predicate — **it does not exist in the MIL model**:

```
ABORT_AND_EGRESS  when  E_remaining  <  k P_total (s_travelled / v_eg)
DEGRADE           when  p_hat over the last L_w = 5 m [ASSUMED] exceeds p_crit
                        -> widen stride Delta (Sec. 12 gives d t_per_m / d Delta)
                           or drop to gate-only screening, before aborting
```

At 100 m penetration the abort threshold is
`1.5 × 244.4 × 100/1.0 = 3.67×10⁴ J = 28.7 % of usable energy` `[DERIVED]` — the
vehicle must turn back once 71.3 % is spent.

## 9. Outbound FIFO: arrivals, service, and sizing

**Arrivals.** Because `enqueue` is asserted before the reject branch,
`λ_rec = n_obs(1 + E[R]) / t_per_m` `[DERIVED]`:

| Case | `λ_rec` `[DERIVED]` |
|---|---:|
| `p = 0` | **3.000 rec/s** |
| `p = 0.10, ρ = 0` | 2.298 rec/s |
| `p = 0.10, ρ = 1` | 2.150 rec/s |
| `p = 0.30, ρ = 0` | 1.669 rec/s |
| `p = 1`, M7 | 1.162 rec/s |
| `p = 1`, NPU | 2.100 rec/s |

Counter-intuitively, heavy re-observation *lowers* records per second, because
station-keeping consumes wall-clock time faster than it generates frames.
**Peak FIFO pressure occurs at `p = 0`, not under retry storms** — a statement
about the mean arrival rate, now paired with the burst and service models below.

**Service.** Record payload 128 B `[ASSUMED]` (obsId, familyId, transitionId,
`V`, `C`, clip, `q`, `score`, `δ`, pose, timestamp, CRC — imagery stays on the
microSD and is never queued), downlink `R_link = 50 kbit/s` `[ASSUMED]`
(range 10–250 kbit/s; heavy in-pipe attenuation, consistent with the 5 % TX duty
of `01_…` §2), round-trip 0.20 s `[ASSUMED]`, ACK timeout `t_ack = 0.5 s`
`[ASSUMED]` (> 2× RTT + service), retransmission depth `A_max = 3` (executed:
`runSimulinkFaultCampaign.m:224`, `"AMax",uint16(3)`).

```
t_tx  = 1024 bit / 50,000 bit/s                          = 20.48 ms       [DERIVED]
mu    = 1/t_tx                                           = 48.83 rec/s    [DERIVED]
utilisation at lambda = 3.000                            = 6.14 %         [DERIVED]
worst-case service (3 attempts, each timing out)
      = 3 (t_tx + t_ack) = 3 x 0.52048                   = 1.5614 s       [DERIVED]
mu_worst                                                 = 0.640 rec/s    [DERIVED]
queue fill rate during a loss burst = 3.000 - 0.640      = 2.360 rec/s    [DERIVED]
```

**Maximum drainable payload.** In the Good state, stability needs
`t_tx ≤ 1/λ = 0.3333 s` → **2,083 B** `[DERIVED]`. Under the campaign's
steady-state bad fraction `π_B = pGB/(pGB+pBG) = 0.08/0.23 = 34.78 %` `[DERIVED]`
(executed: `pGB=0.08; pBG=0.15`, `runSimulinkFaultCampaign.m:227–228`), mean
attempts ≈ `1/(1−π_B) = 1.533` `[DERIVED]` and
`1.533 t_tx + 0.533 × 0.5 ≤ 0.3333` → **272 B** `[DERIVED]`. A 128 B metadata
record fits; a 4 kB JPEG thumbnail (0.655 s of air time, 1.53 rec/s capacity)
does **not** and would make the queue unstable at `λ = 3.000 rec/s`. That is the
architectural conclusion of this section: **evidence imagery must never enter the
outbound FIFO.** (The attempt model ignores burst correlation and the `A_max = 3`
cap; it is an estimate, not a queueing proof.)

**Outage lengths from the executed link model.** In the Bad state the return
probability is `pBG = 0.15` per step, so outage length is geometric with mean
`1/0.15 = 6.67 steps` `[DERIVED]`. The MIL model has **no time unit**, so binding
a step to seconds is an assumption; take one step = one observation cycle
`[ASSUMED]`, i.e. `1/λ_rec = 0.333 s` at `p = 0`.

| Coverage | Steps `[DERIVED]` | Seconds at `p = 0` `[DERIVED]` | Records at zero drain |
|---|---:|---:|---:|
| Mean | 6.67 | 2.22 s | 6.7 |
| 95th percentile | 19 | 6.33 s | 19 |
| 99th percentile | 29 | 9.67 s | 29 |

Hence `P(L ≤ 8) = 72.75 %` and `P(L ≤ 16) = 92.57 %` `[DERIVED]`: **`Q_max = 8`
loses a record in 27.3 % of outages, `Q_max = 16` in 7.4 %, and `Q_max = 29` in
0.90 %.** `Q_max ∈ {8,16}` is a MIL stress value (`runSimulinkFaultCampaign.m:223`;
the model's buffer is a fixed `zeros(1,16)`), not a sizing result; **29 records is
the sizing result** `[DERIVED]`. With zero drain the queues saturate in
`8/3.000 = 2.67 s` and `16/3.000 = 5.33 s` `[DERIVED]`; with the worst-case
service above, in 3.39 s and 6.78 s `[DERIVED]`.

An arbitrary "60 s outage" requirement is *not* supported by the executed link
model: 60 s is 180 steps, and `P(L ≥ 180) = 0.85^179 = 2.3×10⁻¹³` `[DERIVED]`
(2.3×10⁻¹³ even under a 1 step = 1 s binding it is `0.85^59 = 6.9×10⁻⁵`). The
earlier `Q_max ≥ 180` figure came from that arbitrary 60 s, and is replaced by
the percentile sizing above. On refusal the model keeps the local record intact
and never overwrites, so refusals cost telemetry timeliness, not evidence.

## 10. Sample rate, delay margin, and aperiodic sampling

```
f_p,max = 1/tau : M7 = 1/0.633556 = 1.578 Hz ; NPU = 1/0.057431 = 17.41 Hz [DERIVED]
```

**The M7 anchor cannot sustain the assumed 10 Hz L3 rate**, and every downstream
number is therefore evaluated at its own achievable rate — not at 10 Hz.
Coverage imposes a speed cap `v ≤ Δ f_p`:

```
M7:  0.20 x 1.578                                        = 0.316 m/s      [DERIVED]
NPU: 0.20 x 17.41 = 3.48 m/s ; at the assumed 10 Hz       = 2.00 m/s      [DERIVED]
```

**The M7 cap of 0.316 m/s is below the concept's own 0.6 m/s nominal cruise.**
Holding 0.6 m/s on that part forces `Δ ≥ v/f_p = 0.380 m`, dropping along-bore
overlap from 75 % to 52.5 % `[DERIVED]`. This is spatial aliasing of the lining,
not a stability limit.

**Delay margin.** Pure transport delay costs phase `φ = ω_c τ_total`, with
`τ_total = τ + T_p/2` (half-sample hold). L2 crossover `ω_c = 1.5 rad/s`
`[ASSUMED]` (range 1.0–3.0 rad/s). Design margin 65° and required retained margin
45° `[ASSUMED]` — both are engineering conventions chosen here, neither is
measured, and the budget is exactly `Δφ/ω_c`, so it is inversely proportional to
`ω_c` and linear in the 20° difference:

```
budget = (65-45) deg = 0.349066 rad ; /1.5 rad/s          = 0.2327 s       [DERIVED]
M7  at its own f_p,max: 0.633556 + 0.633556/2 = 0.950334 s
     -> phi = 1.4255 rad = 81.7 deg -> 408 % of budget                     [DERIVED]
NPU at the assumed 10 Hz: 0.057431 + 0.050 = 0.107431 s
     -> phi = 0.1611 rad =  9.2 deg ->  46.2 % of budget                   [DERIVED]
NPU at its own f_p,max:   0.057431 + 0.028716 = 0.086147 s
     -> phi = 0.1292 rad =  7.4 deg ->  37.0 % of budget                   [DERIVED]
```

**The M7 path does not close the loop with 45° retained margin; it overruns the
budget by 4.1×.** The earlier claim that it "exhausts it exactly (0.235 s)"
charged the M7 a 10 Hz half-sample one sentence after proving it cannot reach
10 Hz, and is withdrawn. Sweeping the two untagged-before inputs:

| `ω_c` `[ASSUMED]` | Budget `[DERIVED]` | NPU @10 Hz uses | M7 uses |
|---:|---:|---:|---:|
| 1.0 rad/s | 0.3491 s | 30.8 % | 272 % |
| 1.5 rad/s | 0.2327 s | 46.2 % | 408 % |
| 2.0 rad/s | 0.1745 s | 61.6 % | 545 % |
| 3.0 rad/s | 0.1164 s | 92.3 % | 817 % |

**The NPU path retains ≥ 45° for any L2 crossover below `ω_c = 3.25 rad/s`**
`[DERIVED]` (`0.349066/0.107431`). Relaxing the retained margin to 40° raises the
budget to 0.2909 s at `ω_c = 1.5`; tightening to 50° lowers it to 0.1745 s — the
NPU path survives both, the M7 path neither.

**Aperiodic sampling — the argument, and its limit.** L3 output is aperiodic by
construction: while re-observing, no new mode is published. The maximum
inter-publication interval is

```
max gap = (t_dec + t_settle) + T_obs : M7 hold 1.434 s ; NPU hold 0.858 s  [DERIVED]
          back-up variant, M7: + t_back + re-settle    = 3.874 s           [DERIVED]
min gap = T_p = 1/f_p                : M7 0.634 s ; NPU 0.100 s @10 Hz     [DERIVED]
jitter  = max - min                  : M7 0.801 s ; NPU 0.758 s            [DERIVED]
```

The admissibility claim rests on a **hold-safe structure**, not on a stability
certificate: the gap occurs precisely while the commanded reference is
`v_ref = 0`, so a missed update leaves L2 holding zero along-bore velocity — the
conservative value — while L1 and L0 continue at their own periodic rates. The
only interval in which an L3 update rewrites a *non-zero* reference is the
`CONTINUE → CONTINUE` path, whose interval is the periodic `T_p`. **No formal
MATI, sampled-data or event-triggered-control bound is offered**, and the
constant-delay line `φ = ω_c τ` above does not cover the jittered case; deriving
a maximum-allowable-transfer-interval for L2 under this jitter is open work.
The same structure is inadmissible inside L0/L1, where a held reference is not
a safe default.

## 11. Degradation, watchdogs, and deadline-miss policy

Every timeout `[ASSUMED]`; none exists in firmware.

| Loop | Watchdog | Stall detection | Degraded action | Recovery |
|---|---:|---|---|---|
| L0 | 8 ms (4× period) | independent hardware WDT, separate from the applications core | **Not survivable in a bore.** Therefore L0 **must** run on a core/MCU physically separate from L3 — this is the architectural consequence of the 633.6 ms L3 path | MCU reset; vehicle is lost. Design so it cannot occur |
| L1 | 50 ms (5× period) | missing EKF publication counter | latch attitude-hold + hover thrust; zero velocity reference | 2 consecutive valid publications |
| L2 | 500 ms (5× period) | missing guidance publication | latch `v_ref = 0`, hold last standoff reference | 2 consecutive valid publications |
| L3 | **4.0 s** — must exceed the 3.874 s max gap of Sec. 10 when the back-up variant is enabled; 2.0 s suffices for hold-only `[DERIVED]` | missing mode publication | L2 latches `v_ref = 0` (hover-hold); mode latches to `REOBSERVE`-hold; **never** loss of attitude control | valid mode publication; L2 releases after 2 consecutive |
| L3 sustained | 10 s | L3 stall persists | escalate to `SAFE_*` and egress | operator only |
| L4 | none (not real-time) | — | records accumulate on microSD; FIFO refuses, never overwrites | link recovery |

**Settle is gated, not timed.** Capture is released when
`v ≤ v_res = 0.110 m/s` **and** `ω ≤ ω_res = 0.147 rad/s` **and** standoff error
≤ 0.05 m `[ASSUMED]`, with a hard cap `t_settle,max = 1.5 s` `[ASSUMED]` (5 τ_v).
On timeout the vehicle **captures anyway** and flags the record `settle_timeout`
— escalating on a settle timeout would let vehicle disturbance masquerade as a
lining defect, which is exactly the confound Sec. 4 warns about.

## 12. The physical control interface

| Discrete mode | L2 command | Profile | Tolerance | Timing |
|---|---|---|---|---|
| `CONTINUE` (IDs 8, 9) | release override; `v_ref = 0.600 m/s` along bore | constant-`a_acc` ramp, `t_acc = 0.600 s` `[DERIVED]` | standoff ±0.05 m, heading ±2° `[ASSUMED]` | published every `T_p` |
| `REOBSERVE` (ID 6) | `v_ref = 0`; hold standoff; re-arm LED/AE; re-trigger shutter | two-phase arrest (Sec. 5): rate-limited to `v_1 = 0.300 m/s`, then first-order to `v_res` | `v ≤ 0.110 m/s`, `ω ≤ 0.147 rad/s`, position box ±0.05 m `[ASSUMED]` | `t_dec` 0.300 s + `t_settle` 0.301 s + `t_illum` 0.200 s `[DERIVED]` |
| `REOBSERVE` (back-up variant) | as above, then `v_ref = −` back-up along bore | triangular, `a_b = 0.5 m/s²`, peak 0.535 m/s `[DERIVED]`, distance `d_b = 0.572 m` `[DERIVED]` | as above, plus re-settle after the move | `t_back` 2.139 s + re-settle 0.301 s `[DERIVED]` |
| `ESCALATE` (ID 7) | **no** manoeuvre; queue the review record and continue | — | — | zero added flight time |
| `SAFE_CAPTURE` / `SAFE_STORAGE` (IDs 3, 5) | abort: hold standoff, reverse along bore on rear ToF (no yaw-around in a 1.5 m bore), gate and classifier disabled, LED reduced | constant `v_eg = 1.0 m/s` `[ASSUMED]` | clearance ≥ 0.15 m `[ASSUMED]` | 100 s from 100 m `[DERIVED]` |

**Re-localisation of the offending patch** is dead-reckoned VIO over
`d_b ≤ 0.572 m`. At 1 % of distance travelled `[ASSUMED]`, drift is 5.7 mm
`[DERIVED]` — 0.71 % of the 0.800 m footprint, so *geometric* re-acquisition is
safe even with poor VIO scale. The risk is not the position estimate but the
**velocity** estimate, which is what gates capture (Sec. 11) and which degrades
under precisely the low-texture, LED-lit conditions that make `q` fail.

**Operator interface.** `ESCALATE` records are queued for asynchronous review;
the vehicle never waits. Expected operator visibility lag is the Sec. 9 outage
distribution (mean 2.2 s, 99th percentile 9.7 s) plus queueing. **No
operator-in-the-loop timing requirement is imposed on any flight loop**, by
design.

## 13. What is executed versus what is proposed here

| Element | Status |
|---|---|
| Consume-once, audit-always, **transition IDs 1–9 including ACCEPT_POSITIVE (8) and ACCEPT_NEGATIVE (9)** | **Executed in Simulink MIL** (66,222 live rows, zero all-step oracle mismatch) |
| Retry saturation `N_max = 2` → `ESCALATE` | **Executed** (`retry < uint8(2)` guard) |
| Best-`q` single-tuple retention; no independent maxima | **Executed** |
| Capture/storage 3-strike latch to absorbing safe state | **Executed** |
| Bounded FIFO, refuse-on-full, no overwrite, `Q_max ∈ {8,16}`, `A_max = 3` | **Executed** |
| ACK processed before a coincident timeout (`ackWins`) | **Executed** |
| Gilbert–Elliott link, `pGB = 0.08`, `pBG = 0.15` (per **step**, dimensionless) | **Executed** |
| All Hz, all seconds, all metres, all joules in this document | **Proposed here only** |
| L0/L1/L2 loops, standoff hold, station-keep, back-up, LED/AE re-arm, watchdogs, egress | **Proposed here only** — no firmware exists |
| `t_q`, `t_inf`, phase margins, speed caps, `Q_max = 29`, `p_crit`, the abort predicate | **Proposed here only** |
| Any pixel geometry inside the MIL model | **Absent** — `buildInspectionMIL.m` contains no 160, 227 or 1280; `N` is wholly assumed here |

## 14. Sensitivity

All perturbations one-at-a-time from the M7 nominal `T_reobs,1 = 1.414 s`,
recomputed through the full Sec. 5 model (not linearised).

| Parameter | Perturbation | `T_reobs,1` `[DERIVED]` | Δ |
|---|---|---:|---:|
| **Gate geometry** (sets `v_res` and `N`) | 160-px / native | 1.330 / 1.826 s | **−5.9 % / +29.1 %** |
| Cruise `v` | 0.3 / 1.0 m/s | 1.094 / 1.822 s | −22.6 % / +28.8 % |
| Deceleration `a_dec` | 0.5 / 2.0 m/s² | 1.844 / 1.247 s | +30.4 % / −11.8 % |
| Exposure `t_exp` | 5 / 20 ms | 1.261 / 1.595 s | −10.8 % / +12.8 % |
| Velocity-loop `τ_v` | 0.20 / 0.50 s | 1.356 / 1.573 s | −4.1 % / +11.3 % |
| Compute class | NPU / M7 | 0.838 / 1.414 s | −40.7 % / — |

`τ_v` is **much weaker than previously claimed** (+11.3 % for 0.30 → 0.50 s, not
+24 %) because `v_1 = a_dec τ_v` now couples the two phases: a slower loop starts
the exponential from a higher speed but shortens the rate-limited phase, and the
terms partly cancel. The earlier `∂T_reobs/∂τ_v = ln(v_res0/v_res) = 1.854`
assumed a fixed initial residual and is superseded.

Mission-level sensitivities (from Sec. 7, at the stated base case):

| Parameter | Perturbation | Effect `[DERIVED]` |
|---|---|---|
| Stride `Δ` (at `p = 0.1, ρ = 0`) | 0.10 / 0.40 m | `t_per_m` 3.164 / 2.041 s/m → **+31.0 % / −15.5 %**; overlap 87.5 % / 50 % |
| Retry correlation `ρ` | 0 → 1 | `t_per_m` +15.5 % at `p = 0.1`; +21.0 % at `p = 0.3` |
| **`N_max`** (the sole livelock bound) | 1 / 2 / 3 | `t_per_m` at `p = 1`: 8.738 / 12.906 / 17.074 s/m — **linear, +4.168 s/m per unit** (`n_obs·T_obs`), i.e. 5.24× / 7.74× / 10.24× nominal |
| L2 crossover `ω_c` | 1.0–3.0 rad/s | delay budget 0.349–0.116 s; NPU margin holds to `ω_c = 3.25 rad/s`, M7 fails throughout |
| `p` vs. project referral rates | 6.2 % clean / 84.26 % degraded `[SIB]` | clean is inside every `p_crit` (0.184–0.435); degraded is outside all of them |

## 15. Weakest assumption

**The weakest assumption is the mapping from runtime frame geometry to Eq. (1)'s
227×227 calibration basis** — not `τ_v`, which the corrected model shows to be
weakly leveraged. It is weakest because it moves *two* things at once and one of
them is the dominant mission term:

1. It sets `v_res` and `t_q`, worth −5.9 % / +29.1 % on `T_reobs,1` (Sec. 14).
2. It sets `p`. This project's own external-validation probe records gate
   rejection of **111/136 = 81.6 %** at native scan resolution versus
   **27/136 = 19.9 %** on the same imagery resampled to 227×227 `[SIB]`
   (`00_FACT_LEDGER.md:591`) — a **4.1× swing in `p` from resampling alone**.
   Per Sec. 8 that swing straddles `p_crit` (0.184–0.435) in both directions: at
   19.9 % a 100 m sortie is feasible on the NPU path and marginal on the M7 path;
   at 81.6 % it is infeasible on both.

Eq. (1)'s frozen `V_ref = 10.142954` and `C_ref = 0.019228` `[SIB]`
(`buildInspectionMIL.m`, gain `1/10.142954279589901`) were fixed on stored
227×227 patches, and Laplacian variance scales with resampling, so a runtime
mismatch invalidates `q_min = 0.98` before any timing argument matters.

Runners-up, in order: (i) the **retry correlation `ρ`**, which is asserted
nowhere in the executed model and is worth 15–21 % of `t_per_m` — the executed
supervisor is agnostic to it, so it is purely a physical-world claim; (ii) the
**0.30 m/s self-induced return flow** of sibling `02_…` §4, which at 2.72× the
`v_res` settle criterion would make the settle gate untimeoutable in a 1.5 m
bore and drive `p → 1` for reasons that have nothing to do with the lining;
(iii) the **`t_inf` extrapolation to 160×160**, which is an interpolation between
two benchmarked resolutions of a *different width* network applied as an overhead
fraction to a single benchmarked point of the right one — no error bound is
available, and 160×160 is not a benchmarked input on either board.
