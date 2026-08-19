# Drone deployment study — ASSUMPTION-BASED DESIGN STUDY

> ## ⚠ NOTHING IN THIS FOLDER WAS MEASURED
>
> Every quantity here is either an assumption, or is derived from assumptions.
> **No hardware was built, no flight was flown, no bench test was run, and no
> on-board inference has ever executed in this project** — the firmware's
> `captureInferenceFrame()` is an unimplemented stub returning `{}`, and the
> quality gate of Eq. (1) exists only in offline Python/MATLAB.
>
> ## ⚠ NONE OF THIS APPEARS IN THE PAPER
>
> The IEEE ISR/SIAS 2026 extended abstract
> (`Paper/IEEE_ISR_SIAS_2026_ExtendedAbstract_EN.pdf`) reports **only**
> measured stored-image processing, MATLAB/Simulink model-in-the-loop results,
> and work explicitly labelled *planned*. This folder is the answer to
> "what would deploying the monitor on an actual inspection drone entail?",
> which is proposal RQ4 — a question the paper deliberately does not answer
> because it cannot be answered without measurement.
>
> Containment was checked by grep over both manuscripts on 2026-08-08: no
> vocabulary unique to this study (propeller, thrust, LiPo, hover, ESC, drag,
> quadrotor, flight, watt, supercap, MIPI, 空気抵抗, 推力, 飛行, 消費電力)
> appears in either. The only matches were `esc` inside "escalate"/"descends"
> and "safety-critical" inside the *title of cited reference [3]*.
>
> **Re-checked 2026-08-08 after the 02 repair, on a wider term list** — the
> original list plus `rotor`, `aerodynam`, `standoff`, `blockage`, `プロペラ`,
> `ホバリング`. Still zero hits in either manuscript beyond `esc` inside
> "escalate" / "descends" / "description". The manuscript files were not opened
> for writing by the repair; their timestamps are unchanged.

Written 2026-08-08. Tags used throughout: `[ASSUMED]` (chosen, with a stated
range and reason), `[DERIVED]` (computed from assumed values, arithmetic shown),
`[DATASHEET]` (from a named part with a URL).

---

## 1. Contents

| File | What it works out |
|---|---|
| `01_power_and_energy_budget.md` | Component-level power budget, energy per classifier inference vs per gate evaluation, the break-even rejection rate at which pre-classifier gating pays for itself, battery sizing, and how the measured 6.2 % / 84.26 % rejection rates convert into lost mission coverage. |
| `02_aerodynamics_and_confined_flight.md` | Why parasitic drag is irrelevant at 0.3–1.0 m/s and wall proximity may not be: ground/ceiling effect, the multirotor recirculation term (and the `K_b` band that governs it), blockage ratio in 1.5/2.0/3.0 m bores, the self-induced return flow the vehicle creates in its own bore, and the standoff threshold at which wall influence stops mattering. Opens with a §0 reconciling its assumptions against every sibling. |
| `03_control_and_reobservation_loop_design.md` | The nested loop hierarchy, the re-observation cycle as a state machine over the paper's real semantics (consume-once, audit-always, `N_max`=2, one complete (q,s,frame-ID) tuple), cycle-latency decomposition, boundedness/no-livelock, and delay margin. |
| `04_electrical_architecture_and_schematics.md` | Power tree and rail budget, bus map, the hold-up capacitance needed for the "complete retention" flag to mean anything, the LED driver as *part of the quality gate*, and EMI coupling into the image sensor and IMU. |
| `05_cyber_physical_integration.md` | The edge / evidence-store / human tiers, evidence-package byte budget, store-and-forward queue survival and `Q_max` sizing, identity and time without GNSS, the operator tier, and a modelled-vs-proposed failure-mode table. |

## 2. Headline quantities (read from the files, not from any agent's summary)

| Quantity | Value | File | Tag |
|---|---|---|---|
| Total system electrical power, typical | 246.2 W | 01 §1 | `[DERIVED]` |
| Total from pack, peak | 384.0 W | 01 §2 | `[DERIVED]` |
| LED dies, typical / peak | 40.0 / 54.0 W | 01 §2 | `[DERIVED]` |
| Re-observation time `t_re` | 4.7 s | 01 §4 | `[ASSUMED]` sum of 5 phases |
| Coverage sensitivity to `t_re` (2.5 / 8.0 s) | +52.1 % / −33.9 % | 01 §5 | `[DERIVED]` |
| Ground-effect thrust ratio, single rotor, z=0.5 m | 1.0010 (+0.10 %) | 02 §3.1 | `[DERIVED]` |
| Multirotor form with recirculation, z=0.5 m | 1.0113 (+1.13 %), band 1.0076–1.0151 over `K_b` ∈ [1,3] | 02 §3.2 | `[DERIVED]` |
| Rotor blockage σ, 1.5 / 2.0 / 3.0 m bore | 2.87 / 1.61 / 0.72 % | 02 §4 | `[DERIVED]` |
| Self-induced return flow, 1.5 m bore | 0.301 m s⁻¹ | 02 §4 | `[DERIVED]` |
| Standoff at which the rotor tips clear the empirical 5R band **laterally** | 0.506 m | 02 §3.3 | `[DERIVED]` |
| Modelled floor/crown augmentation, bore-centred in a 1.5 m bore (axial `z` = 0.75 m) | 1.0052 (+0.52 %) | 02 §3.3 | `[DERIVED]` |
| Camera standoff `d_s`, folder-wide | 0.75 m nominal (range 0.50–1.50) | 03 §3, adopted by 02 §0.6 | `[ASSUMED]` |
| Re-observation cycle `t_reobs` | 2.917 s (2.638–4.369 s across 03's latency range) | 02 §7 | `[DERIVED]` |
| Decision latency τ (M7 / NPU) | 0.634 / 0.057 s | 03 §5 | `[DERIVED]` |
| Episode with one re-observation `T_reobs,1` | 1.414 / 0.838 s | 03 §5 | `[DERIVED]` |
| Episode saturating `N_max`=2 | 2.248 / 1.096 s | 03 §5 | `[DERIVED]` |
| Hold-up capacitance required / bank fitted | 3.78 / 4.0 mF | 04 §3 | `[DERIVED]` |
| 5 V node total | 512 mA, 2.844 W at VBAT | 04 §1 | `[DERIVED]` |
| LED die junction temp, strobed / continuous | 57.3 / 126.9 °C | 04 §6 | `[DERIVED]` |
| Evidence metadata per observation | 130 B | 05 §1 | `[DERIVED]` |
| Mean northbound rate at λ=3 | 930 B/obs, 2790 B/s | 05 §1 | `[DERIVED]` |
| `Q_max` (ID-only FIFO) | 4096 × uint64 | 05 §1 | `[DERIVED]` |

## 3. ⚠ Cross-section conflicts — NOT harmonised

These are recorded rather than silently reconciled, because a reader is entitled
to know that three sections independently invented the same quantity and got
different answers. **Main-agent verification: I recomputed each sum below from
the file's own itemisation and each is internally correct; they disagree with
each other, not with themselves.**

### 3.1 Re-observation time — three values, and only one of the differences is legitimate

| File | Symbol | Value | Accounting |
|---|---|---:|---|
| 01 §4 | `t_re` | **4.7 s** | absolute wall clock; 1.0 decel + 1.0 back-up + 1.5 settle + 0.2 recapture + **1.0 re-accel** |
| 02 §7 | `t_reobs` | **2.917 s** | absolute wall clock; 0.150 detect + 0.347 decel + 0.820 back-up + 1.500 settle + 0.100 capture — **no re-accel leg** |
| 03 §5 | `T_reobs,1` | **1.414 s** (M7) / 0.838 s (NPU) | *excess over uninterrupted cruise* — subtracts the distance the vehicle would have covered anyway; station-hold only |
| 03 §6 | `T_reobs,back` | **4.808 s** (M7) / 2.862 s (NPU) | *excess*, back-up variant incl. re-settle and forward re-traverse — the row genuinely comparable in scope to 02's |

- **03 vs 01/02 is a definitional difference and is defensible.** Section 03
  states it explicitly at its lines 88–93 (`T_reobs,1` "additionally contains
  manoeuvre and illumination time") and charges manoeuvre excess `M` once per
  episode rather than absolute duration at its line 369.
- **01 vs 02 is a genuine unreconciled conflict.** Both use absolute wall-clock
  accounting and both include the same 1.5 s settle, yet differ by 1.6×. The
  difference is in the decelerate/back-up/re-accelerate phases, where
  01 uses round 1.0 s placeholders and 02 derives them from an assumed
  1.730 m s⁻² deceleration authority. **02's itemisation is the better-argued
  of the two; 01's is a placeholder.** Neither was measured, so no reconciliation
  is possible here — only measurement would settle it.
- **02's repair (2026-08-08) narrowed the *causes* without closing the gap**, and
  now discloses the conflict from its side in its new §0.7 and §0-A:
  1. **02 omits a leg both siblings charge.** 01 bills 1.0 s of re-acceleration
     and 03 bills a 1.253 s forward re-traverse; 02's phase list has neither.
     Adding it at 02's own kinematics gives 3.264 s (re-accel only) to 3.414 s
     (full re-traverse) — 19.5 %–27.9 % of the 1.783 s gap, a fifth to a bit
     over a quarter.
  2. **Detection latency is uncertain over 11×** — that is the spread *between
     03's two compute platforms* (0.057 s NPU, 0.634 s M7), not the 02-vs-03
     gap, which is 4.2× on the M7 path. 02 assumes 0.15 s where 03 *derives*
     0.634 s (M7) / 0.057 s (NPU). That term alone spans `t_reobs` = 2.638–4.369 s
     — a range as wide as the disagreement itself.
  **The 4.369 s figure landing near 01's 4.7 s is coincidence, not convergence**,
  and 02 says so: 01's phases carry no latency model. The baselines were left
  unchanged in both files.
- Consequence: every coverage number in 01 §4–§5 is soft by roughly the same
  1.6× that separates the two, on top of the ±52 %/−34 % range 01 itself reports.

### 3.2 Vehicle mass

| File | Value |
|---|---|
| 01 | 0.90 kg `[ASSUMED]`, range 0.70–1.20; 0.95 kg if the LED heatsink is *not* inside it |
| 02 | 1.20 kg `[ASSUMED]` |

Section 01 discloses this at its line 69 ("§02's mass sits at the top of this
section's assumed range"), and **02 now discloses it too** (its §0.1). Hover
power scales as `m^{3/2}`, so a 0.90 → 1.20 kg change is ≈ +54 % on induced
power — not a rounding difference.

### 3.3 Air density

01 uses ρ = 1.225 kg m⁻³ (ISA 15 °C); 02 uses 1.20 kg m⁻³ (~20 °C damp tunnel
air). Disclosed in 01 line 72 and now in 02 §0.2. Effect is ~2 %, immaterial next
to §3.1–§3.2.

### 3.4 Illumination power — a three-way split, only now disclosed from all sides

01 §2.2 derives 44.4 W of LED electrical input and 04 §1.4 derives 43.33 W for the
same illumination job (agreeing to 2.4 %); 02 assumed ≈15 W inside its 25 W
`P_aux`, low by ~3×. **02 §0.4 now discloses this and §7 quantifies it**:
adopting 01's lamp would move 02's in-bore total 254.6 → 283.9 W (+11.5 %) and
its endurance 502 → 450 s (−10.3 %). No ratio in 02 changes — the re-observation
penalty is a ratio of times — so nothing was rebaselined.

### 3.5 Camera standoff — the one conflict that *was* harmonised

02's first draft assumed `d_s` = 0.5 m; 03 §3 derives the standoff from
bore-centring plus its ToF ring, adopts **0.75 m** (range 0.50–1.50), and names
02 while overriding it. **02 §0.6 now yields to 03.** This one was harmonised
rather than merely disclosed because one side is argued and the other was a bare
assumption — and because it changes a conclusion, not just a number: at 0.5 m
standoff the vehicle never escapes the empirical 5R band *laterally*, at 0.75 m
it does. The threshold is `5R + b/2 + R = 0.506 m`, so the old assumption missed
it by 6 mm.

The repair also corrected a confusion the first draft invited: **`z` in 02
§3.1–§3.2 is an axial rotor-disc-to-surface distance — down to the invert or up
to the crown — not a lateral clearance.** In a circular bore the axial clearance
barely changes with standoff (0.707 m at `d_s` = 0.5 m, 0.750 m bore-centred), so
the modelled floor/crown augmentation is ~+0.5 % either way. What the standoff
choice actually moves is *lateral* proximity — the one direction in which no
relation used anywhere in 02 applies. 02 §3.3 therefore now says the lateral term
is **un-modelled, not shown to be small**, which is weaker and more accurate than
either the first draft's claim or its obvious inverse.

## 4. Status of the review pass — read this before trusting any section equally

Each section was drafted, then attacked by three independent critics
(physics/dimensional, honesty/tagging, coverage). **All five were refuted 3/3**
and sent for repair. The repair pass then hit an API session limit, which left 02
unrepaired until a second pass on 2026-08-08:

| File | Repair pass | State |
|---|---|---|
| 01 power | ✅ landed | repaired; gained a §6 "weakest assumptions" section and cross-refs to 02/04. Touched again 2026-08-08: the GSD import at its §5 no longer reads as a manuscript constant (§4.1 below) |
| **02 aero** | ✅ **landed 2026-08-08** | first draft's critics answered in a second repair pass; gained a §0 sibling reconciliation (12 rows), a `K_b` band, a standoff harmonisation, ranges on ~9 assumptions, one **withdrawn citation**, and — after adversarial review — three corrections to the repair's own additions (§4.1) |
| 03 loop | ✅ landed | repaired; **not touched by this pass** — but it carries three confirmed defects against the current 01/02, listed in §4.2 (a, c, d, e). Do not quote its §8 power figures without reading §4.2a |
| 04 circuit | ✅ landed | repaired; gained a §0 reconciliation with 01. Touched again 2026-08-08: **eight** stale quotations of 01's superseded figures refreshed, four of them only after a closing audit caught the first sweep being incomplete (§4.1) |
| 05 cyber | ✅ landed | repaired; `Q_max` and the byte budget changed substantially from the draft. **Not touched by this pass** — but its `T_flight = 523 s` baseline rests on a superseded 01 figure and on a sensitivity table that no longer exists in 01. See §4.2b |

**Main-agent verification of 02, before and after its repair:** every `[DERIVED]`
value in 02 was independently recomputed from the file's own tagged inputs —
the ground-effect ratio (R/4z = 0.03175, squared 1.008×10⁻³, T/T∞ = 1.00101),
all three multirotor image terms at z = 0.5 m (0.001925 / 0.000920 / 0.007363),
the blockage ratios (2.87 / 1.61 / 0.72 %), the return-flow example
(0.4985/1.6555 = 0.3011 m s⁻¹), the full drag, draught, kinematic-budget,
energy, `V_eff` and sensitivity tables. **All reproduce.** Three display
roundings were wrong and were corrected (257 → 256 m, `E_reobs` 742.6 → 742.7 J,
1 124 → 1 125 J); no other pre-existing number changed. 02's physics was sound
before the repair — what it lacked was provenance, ranges and reconciliation.

**The numbers the repair *added* were then checked the same way, and that pass
was not clean.** 77 of 79 added values reproduced; two did not and were fixed
(a `T/T_∞` at the rounded `z` = 0.064 m, printed 1.0662 where it is 1.0656; and
§3.3's axial clearance in a 3.0 m bore, where the text used the bore radius
1.5 m for a vehicle its own sentence places 0.75 m off-axis — the chord value is
1.299 m and the augmentation +0.18 %, not the asserted "below +0.15 %").
A third added claim, the replacement citation in §5, was wrong on provenance and
is described in §4.1. **So the honest summary is: the draft's arithmetic
survived; the repair's own additions needed three corrections, two of them found
by adversarial review rather than by the author.**

### 4.1 What the second repair pass changed that a reader should know about

- **A citation was withdrawn, not softened — and the replacement had to be
  corrected in turn.** 02 §5 had asserted that Cheeseman & Bennett agreement is
  reported only for `z/R > 0.6` and that classical models deviate from ceiling
  data below `z/R < 0.25`, tagged `[LIT]`. **Neither figure appears in either
  cited source.** Both PDFs were retrieved and searched on 2026-08-08: the RA-L
  study's test envelope is `z/R ∈ [0.5, 5.0]`, and the ceiling-effect paper
  contains no `z/R`-resolved statement at all.
  **The first replacement text over-generalised in the same way it was written to
  fix**, saying the study reports "its own fitted models" (plural) least accurate
  at `z = 0.5R`. That is true of its Model 1 only: the source says *"Models (11)
  and (13) both have best prediction accuracy when z = 2R, and worst at
  z = 0.5R"*, but for Model 2 *"the best and the worst prediction accuracy at
  z = 0.5R and z = 2R, respectively, for high speed flight"* — and it calls
  Model 2 the one that *"can better predict the IGE thrust for small distances
  from the ground"* and that *"may be preferable"*. 02 §5 now states it per
  model. Caught by an adversarial reader, not by the author. No computed value
  depended on either version.
- **Six further `[LIT]` claims in 02 were verified against retrieved primary
  sources** and hold: Hattenberger's `k/m = 0.276 m⁻¹` for a 547 g / 470 mm
  quadrotor with the source's own *"Between 2 m/s and 9 m/s … the relation …
  is linear"*; the RA-L *"influence of the ground is apparent up to heights of
  z = 5R"* sentence; its Eq. (4) Cheeseman & Bennett forward-flight form; its
  Eq. (7) with `K_b = 2` as the *"empirical body lift coefficient"* whose term
  *"accounts for flow recirculation and the central body lift that it
  generates"*; Kocer's *"reduced from the range of 9.5 A to 8 A"* and the 15.77 %
  degradation figure; and Upfal *et al.* arXiv:2603.06895 (real, with the quoted
  sentence verbatim in its abstract).
  Two honesty notes on that list: 02's **15.8 % current reduction is its own
  `[DERIVED]` step** from the quoted 9.5 → 8 A, not a quotation (02 shows the
  arithmetic and now also warns that the 15.8 % and 15.77 % figures are different
  quantities that happen to be near-identical); and **§6's three ventilation URLs
  were never retrieved** — 02 says so itself and tags those ranges `[ASSUMED]`
  rather than `[LIT]`, which is the standard the rest of the folder should meet.
- **`[PAPER]` constants were checked against the manuscript.** `q_min = 0.98`,
  `m_min = 0.298584` and `N_max = 2` all appear in the EN extended abstract.
  **The ground sample distance does not** — the abstract contains no GSD at all.
  01 §5 imported it tagged `[PAPER]`, which is legal under 01's own glossary
  (that tag admits sibling constants) but reads as a manuscript claim; 01 now
  says at the point of use that it is `[ASSUMED]` at source. The tag itself was
  left alone, because retagging one of 01's five `[PAPER]` imports and not the
  others would have created a fresh inconsistency.
- **04's quotations of 01 were stale in eight places, found in two passes.** The
  first pass caught four citing 01's superseded `244.4 W × 4.7 s = 1149 J`
  (repaired 01 §4 bills the manoeuvre at 296.4 W for 1,393 J); 04 §3.2's ratio
  moves 0.023 % → 0.019 %. **A closing audit found four more of the same class**,
  which the first pass had missed: the flat `0.80` pack derate at 04 §1.5 (01
  §2.5 now uses the `0.797` chain, so 04's 520.9 s reads ~0.35 % high), a
  "matching 01 exactly" that no longer matches (+19.6 % vs 01's +19.8 %), a peak
  propulsion figure (320 → 317.7 W, `I_pk` 28.4 → 28.2 A), and a mass sensitivity
  taken from 01's superseded table (−17.4 → −17.8 % per 150 g, moving the
  electrolytic mass penalty 7.0 → 7.1 %). All eight are now refreshed. **None
  changes a conclusion in 04; every effect is ≤1 %.**

### 4.2 Confirmed but deliberately NOT fixed — read this before quoting 03 or 05

An adversarial audit of the repair (four independent lenses, then three
refutation votes per surviving finding, then main-agent re-verification against
the primary files) found the following. **Each was confirmed by opening the file;
none was fixed, and the reasons are given so this is a disclosure and not an
oversight.**

| # | Where | What | Why not fixed |
|---|---|---|---|
| a | `03` §8 (its lines 523–524) | Imports 01's **superseded** `P_total = 244.4 W`, `t_hover = 523.3 s` and `E_usable = 1.279×10⁵ J` under `[SIB]` tags. Current 01 §2.5 gives 246.2 W and `t_air = 517.7 s` — the same staleness class fixed in 04. | 03's §8 abort predicate and its 314.0 m coverage cross-check are built on the quoted values. Refreshing the citation without re-deriving the predicate would leave 03 internally inconsistent; re-deriving it is a repair of 03, which this pass is not scoped to do. Size of the error: **−1.1 %** on endurance. |
| b | `05` §3 (its lines 300–302) | Same staleness, plus a citation to a **table that no longer exists**: it cites "`01:195-200`: 431.9 s at m = 1.05 kg, 649.5 s at m = 0.75 kg". Neither number appears anywhere in current 01; its §5 sensitivity table gives **425.7 s** at 1.05 kg and **644.5 s** at 0.75 kg, and it is not at those lines. 05 then *adopts* `T_flight = 523 s` as a baseline. | `T_flight = 523 s` feeds ~8 downstream derivations in 05 (sortie bytes, card sizing, clock drift, anchoring cost). Changing it to 517.7 s is a rebaseline with real cascade, not a citation refresh. 05 §9 already names `T_flight` its second-weakest assumption. Size: **−1.0 %**. |
| c | `03` §3 (its line 221) | Says "sibling §7 of `02_…` gets the same 6.00 mm at a different assumed GSD". 02 gets **3.00 mm**; the 6.0 in 02 is **pixels**, and the real difference is exposure (5 ms here vs 10 ms in 03), not GSD. | An error in 03's prose about 02, not in either file's arithmetic. Recorded in 02 §0.11 so a reader of 02 meets it. |
| d | `03` §5 (its lines 426–433) | Concludes of the 4.7 / 2.917 / 1.414 s trio: "The three numbers are **consistent** once that is seen." 02 §0-A and §3.1 above call the 01-vs-02 pair a **genuine unreconciled conflict**. | A real disagreement about the *status* of the conflict, not about any number. Both readings are argued in their own files. Flagging it is more honest than silently making one side match the other. |
| e | `03` §4 | Imports 02's ceiling bias (+5.3 % at `z` = 0.2 m) and draught fluctuation (0.105 N) as **point values**, which this repair turned into bands (+3.64…+7.05 %, 0.035–0.175 N). | 03's point values are still 02's nominals, so 03 is narrower rather than wrong. Recorded in 02 §0-B. |

The pattern is worth naming: **01's repair moved numbers that three siblings had
already quoted, and only 04 was brought current.** Even in 04 the first sweep
missed half the instances — they were found only by a closing audit. Any future
edit to 01 must grep the whole folder for its exported values, and the grep must
be run to exhaustion rather than over the spots one happens to remember.

> Separately: the workflow's own returned per-section summaries were captured
> *before* the repairs and are therefore stale — e.g. they report `Q_max = 1024`
> and a 36.5 mF hold-up bank, whereas the repaired files say 4096 and 3.78 mF.
> **The files are the truth; those summaries are not.** This README was written
> from the files.

## 5. What would have to be measured, cheapest uncertainty reduction first

1. **`t_re` / `t_reobs` — one stopwatch, one flight.** It is the largest
   disagreement in the whole folder (§3.1), it multiplies directly against the
   measured referral rate, and it needs no instrumentation beyond a video frame
   counter. Nothing else buys as much certainty per unit effort. **Measure the
   phases separately**, because 02's repair showed the disagreement is not one
   error but at least three: a missing re-acceleration leg, an 11× spread in
   assumed detection latency, and the settle time in item 2. A single end-to-end
   stopwatch number would settle the total without telling anyone which
   assumption was wrong.
2. **Settling time `t_settle` in a real bore.** 1.5 s is assumed in both 01 and
   02 and is ~51 % of 02's budget. It is also the term most likely to be *worse*
   than assumed, because VIO degrades in exactly the textureless, LED-lit,
   motion-blurred conditions that make q fail — a coupling no section models.
3. **Hover power at the true all-up mass**, which simultaneously settles §3.2.
4. **microSD program/close window `t_hold`**, which sizes the hold-up bank
   linearly (04 §3) and is not publicly specified for any card.
5. **Sustained link throughput inside a conduit.** Every queue-sizing result in
   05 §3 is downstream of it, and the cited figures are open-air.
6. **Whether runtime q is computed at 227×227 patch geometry or at the 160×160
   network input.** This is not a drone question at all — it is a live issue for
   the paper, and the extended abstract now discloses it: the same degraded
   observations give 111/136 gate rejections at native resolution and 27/136 at
   227×227. Calibration geometry is part of the threshold.
