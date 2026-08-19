# Aerodynamics, Drag and Confined-Space Flight

> **Provenance banner.** Nothing in this document was measured, tested, flown or
> deployed by this project. No on-board inference has ever run here;
> `captureInferenceFrame()` is an unimplemented stub returning `{}`, and the
> quality gate `q` of Eq. (1) exists in no firmware. Every number below is either
> a stated assumption, a value computed from stated assumptions, or a figure
> reported by a third party in the cited reference. This is a paper study of what
> deployment *would* entail.
>
> **Tags.** `[ASSUMED]` — chosen here, with rationale and range. `[DERIVED]` —
> computed from tagged inputs; formula shown. Two declared extensions to the
> three mandated tags: `[LIT]` — a figure or relation reported in a cited
> third-party publication (URL given); `[PAPER]` — a constant frozen in this
> project's extended abstract, an *input* to this study rather than a result of
> it. `[LIT]` is used rather than `[DATASHEET]` because **no component datasheet
> figure was verified** for this section: the one vendor page attempted returned
> HTTP 403, so no part-specific thrust or current value is claimed below. Calling
> peer-reviewed measurements `[ASSUMED]` would understate their provenance;
> calling them `[DATASHEET]` would overstate it.
>
> **Repair pass, 2026-08-08.** This section's first draft was attacked by three
> critics (physics/dimensional, honesty/tagging, coverage) and the repair that
> answered them failed to land. This revision answers them. Every `[DERIVED]`
> value in the first draft was independently recomputed during this repair and
> **all reproduce** — no baseline number changed except three rounding slips
> (§7: 257 → 256 m; §7: `E_reobs` 742.6 → 742.7 J; §8: 1 124 → 1 125 J). What
> changed is provenance, ranges, sibling reconciliation (new §0), and two
> substantive corrections: a withdrawn citation in §5 and an omitted manoeuvre
> leg disclosed in §0-A.
>
> **`[PAPER]` constants were checked against the manuscript**, not asserted:
> `q_min = 0.98`, `m_min = 0.298584` and `N_max = 2` all appear verbatim in
> `Paper/IEEE_ISR_SIAS_2026_ExtendedAbstract_EN` (checked 2026-08-08). The
> ground sample distance used in §7 does **not** appear there and is therefore
> `[ASSUMED]`, not `[PAPER]` — see §0.5.

---

## 0. Reconciliation with the sibling sections

The first draft of this section cited no sibling. Every other file in this
folder reconciles against its neighbours, and three quantities are defined more
than once in the folder with different answers. **The rule applied here is:
harmonise only where one side is actually better argued; otherwise disclose and
leave both standing.** Averaging two unmeasured guesses would manufacture a
precision nobody measured.

| # | Quantity | This section | Sibling | Disposition |
|---|---|---|---|---|
| 0.1 | `m` | 1.20 kg | `01` §1: 0.90 kg | **Disclose.** `01` already carries this reconciliation from its side and states that the two model *different vehicles*. Induced hover power scales as `m^{3/2}`, so the gap is ≈ **+54 %** (`(1.20/0.90)^{1.5} = 1.5396`) `[DERIVED]` — not a rounding difference. 1.20 kg is the top of `01`'s own 0.70–1.20 kg range. |
| 0.2 | `ρ` | 1.20 kg m⁻³ | `01` §1: 1.225 | **Disclose.** ~2 %, immaterial beside 0.1. |
| 0.3 | `FM` / drive efficiency | 0.65 / 0.80 | `01` §1: 0.55 / 0.75 | **Disclose.** `01` adopted the union range 0.50–0.72 for `FM`. These offset 0.1 — this section is heavier with better rotors, `01` is lighter with worse ones — which is why the two totals (247.7 vs 246.2 W) agree to 0.6 %. **That agreement is coincidence, not corroboration**; `01` §1 says so, and this section endorses it. |
| 0.4 | Illumination inside `P_aux` | LED ≈ 15 W (of `P_aux` = 25 W) | `01` §2.2: 44.4 W; `04` §1.4: 43.33 W | **Disclose + quantify** (§7, lamp sensitivity). The two siblings agree with each other to 2.4 %; this section is the outlier by ~3×. Not rebaselined, because that would ripple through every power, energy and endurance figure in §4 and §7 and stamp false precision onto a three-way disagreement. |
| 0.5 | GSD | 0.5 mm px⁻¹ `[ASSUMED]` | `03` §3 derives 0.625 / **2.203** / 3.125 mm px⁻¹ and adopts 2.203 | **Disclose.** `03`'s value follows from its derived optics; this one is a bare round number. `01` §5 imports it tagged `[PAPER]`, which is legal under `01`'s own glossary (that tag admits sibling constants, not only manuscript ones) but reads as if the extended abstract fixed it. **It does not — the abstract contains no ground sample distance** (checked 2026-08-08). `01` now says so at the point of use. The §7 blur *crossover* `ω` is GSD-independent; only the pixel counts move. |
| 0.6 | `d_s` (camera standoff) | was 0.5 m → **now 0.75 m nominal** | `03` §3 adopts `d_s = 0.75 m` (range 0.50–1.50), naming this section | **Harmonised — this section yields.** `03` derives the standoff from bore-centring plus its ToF ring and carries it into its optics; this section merely assumed 0.5 m. `03` is right that bore-centring and a 0.5 m standoff cannot both hold in a 1.5 m bore. The 0.5 m case is retained throughout as the labelled alternative, because it changes a headline conclusion — see §3.3. |
| 0.7 | `t_reobs` | 2.917 s, absolute wall clock | `01` §4: 4.7 s absolute; `03` §5: 1.414 / 0.838 s *excess over cruise*; `03` §6: 4.808 / 2.862 s excess, back-up variant | **Disclose, never harmonise.** See §0-A. |
| 0.8 | Detection latency | `t_det` = 0.15 s `[ASSUMED]` | `03` §5 *derives* `τ` = 0.634 s (M7) / 0.057 s (NPU) | **Disclose + sensitivity** (§7). This section invented a third number where a sibling derived one; §7 now spans `03`'s range. |
| 0.9 | Pack usable-energy chain | 44.4 Wh × 0.80 DoD `[ASSUMED]` | `01` §2.5: explicit chain `0.85 × 0.96 × 0.977 = 0.797` | **Disclose.** The 0.4 % agreement is coincidence; `01`'s chain is the better-argued form. Baseline kept at 0.80 so §7 stays comparable with the draft. |
| 0.10 | Confinement penalty | **explicit**: blockage + return flow, +3.1 % at a 1.5 m bore (§4) | `01` §1: a single lumped `k_conf` = **1.10** `[ASSUMED]`, range 1.00–1.25 | **Disclose — and note this is the one place this section is the stronger of the two.** `01` multiplies `P_prop` by a lumped factor and its §5 shows that factor swinging endurance +8.1 % / −10.2 %; this section derives the same physics from continuity and gets 1.031, a **3.2× smaller** penalty. `01` §1 already pairs the two ("different treatments of the same physics"); the first version of this §0 omitted the row entirely. Neither is measured, so the 1.10 is not "wrong" — but a reader comparing endurance figures between the two files is comparing a derived correction against a guessed one. |
| 0.11 | `t_exp` (exposure) | 5 ms `[ASSUMED]`, range 2–10 | `03` §3: 10 ms | **Disclose.** A 2× difference that feeds every blur number in §7. Note a **cross-file transcription error in the sibling**: `03` line 221 says "sibling §7 of `02_…` gets the same 6.00 mm at a different assumed GSD". It does not — this section gets `0.6 × 0.005 = 3.00 mm`, which is *6.0 **px*** at 0.5 mm px⁻¹. `03` read this section's px count as mm, and the actual difference is the exposure above, not the GSD. Recorded here because `03` is otherwise settled and was not edited by this repair. |
| 0.12 | `v_jit` (residual jitter in the hold) | 0.15 m s⁻¹ `[ASSUMED]`, range 0.05–0.30 | `03` §3 sets the settle-release gate at `v_res` = 0.1101 m s⁻¹, `ω_res` = 0.1468 rad s⁻¹ | **Disclose — and it is a real tension, not a rounding difference.** This section's assumed residual jitter is **larger than the speed at which `03` would declare the hold settled at all** (0.15 > 0.1101), so §7's "settled hold" is one `03`'s L2 logic would not release. Worse, `03` §5 shows this section's own `t_settle` = 1.5 s implies `v_res = 0.300·e^{−5} = 2.02 mm s⁻¹` under its first-order model — ~74× *smaller* than the 0.15 m s⁻¹ assumed here at the same instant. **This section assumes both and they are not compatible.** The §7 blur conclusion should be read with that in mind; it is flagged again in §8. |

### 0-A The three re-observation times, and why none is adopted

| File | Symbol | Value | Accounting basis |
|---|---|---:|---|
| `01` §4 | `t_re` | 4.7 s | absolute; five round-number phases (1.0 decel + 1.0 back-up + 1.5 settle + 0.2 recapture + **1.0 re-accel**) |
| `02` §7 (here) | `t_reobs` | 2.917 s | absolute; itemised from an assumed 1.730 m s⁻² deceleration authority, **no re-accel leg** |
| `03` §5 | `T_reobs,1` | 1.414 / 0.838 s | *excess over uninterrupted cruise*; station-hold only, no back-up |
| `03` §6 | `T_reobs,back` | 4.808 / 2.862 s | *excess*; back-up variant incl. re-settle and forward re-traverse |

`03`'s difference is **definitional and legitimate** — it charges manoeuvre
excess once per episode rather than absolute duration, and states this. The `01`
versus `02` gap is a **genuine unreconciled conflict**: same accounting basis,
same 1.5 s settle assumption, 1.6× apart. Two contributions are identifiable,
and neither closes it:

1. **This section omits a leg the other two charge.** `01` bills 1.0 s of
   re-acceleration and `03` bills a 1.253 s forward re-traverse; §7's phase list
   has neither. Re-accelerating 0 → 0.6 m s⁻¹ at this section's own
   `a = 1.730 m s⁻²` takes 0.347 s and covers 0.104 m; re-covering the whole
   0.1941 m of backed-up ground takes `0.347 + 0.090/0.6 = 0.497 s` `[DERIVED]`.
   Including it would put `t_reobs` at **3.264 s** (re-accel only) or **3.414 s**
   (full re-traverse) `[DERIVED]`, closing **19.5 %–27.9 %** of the 1.783 s gap
   to 4.7 s (`0.347/1.783` and `0.497/1.783`) `[DERIVED]` — a fifth to a bit over
   a quarter, not more. On `03`'s excess-over-cruise basis the same leg adds only
   `0.497 − 0.1941/0.6 = 0.174 s` `[DERIVED]`, since uninterrupted cruise would
   have spent 0.324 s covering that ground anyway.
2. **Detection latency is the second lever, and it is uncertain over 11×.**
   Precisely: `03` *derives* 0.057 s (NPU) and 0.634 s (M7), an **11× spread
   across compute platforms** (`0.634/0.057`); this section's assumed 0.15 s sits
   between them and is **4.2× below** the M7 value (`0.634/0.15`) `[DERIVED]`.
   The M7 end is the one that moves `t_reobs` toward `01`'s figure. §7 sweeps the
   whole spread and gets `t_reobs` = 2.638–4.369 s.

**The baseline stays at 2.917 s.** It is imported verbatim by `00_README` §2 and
quoted by `03` §5, and — decisively — the corrections above are themselves
unmeasured. That 4.369 s (M7 latency) lands near `01`'s 4.7 s is **coincidence**:
`01`'s phases are round placeholders with no latency model behind them. Nothing
here reconciles the two. It only names which assumptions the disagreement lives in.

### 0-B Values this section exports

`247.73 W` and `254.6 W` (§2, §4), `2.917 s` (§7), `0.301 m s⁻¹` (§4), the
`2.87 / 1.61 / 0.72 %` blockage row (§4), `1.00101` (§3.1) and `1.0113` (§3.2)
are imported by `01` §1, `03` §4–§5 and `00_README` §2. **Changing any of them
cascades into files that are otherwise settled.** None was changed by this repair.

**Two further exports this repair turned from point values into bands, without
updating the importer.** `03` §4 imports both as points, tagged `[SIB]`:

| Export | `03` imports | After this repair | Status |
|---|---|---|---|
| Ceiling-proximity thrust bias at `z` = 0.2 m | "+5.3 % at z = 0.2 m" (`03` §4) | +3.64 % … +7.05 % over `K_b` ∈ [1,3] `[DERIVED]` | **`03` not updated** — its point value is still this section's `K_b` = 2 nominal, which remains the nominal here, so `03` is not *wrong*; it is narrower than this section now claims to know. |
| Draught force fluctuation | "0.105 N ⇒ 0.0875 m s⁻²" (`03` §4) | 0.035–0.175 N over the 5–25 % turbulence range now stated in §6 `[DERIVED]` | **`03` not updated** — same situation. |

Recorded rather than propagated, because `03` is settled and editing it to carry
bands would mean re-deriving its downstream disturbance-rejection argument, which
this repair is not scoped to do. A reader taking either number *from `03`* should
read the band here.

---

## 1. Reference vehicle and air state

| Symbol | Value | Tag | Basis / range |
|---|---|---|---|
| `m` | 1.2 kg | `[ASSUMED]` | 250 mm-class airframe + LED bar + compute + microSD store + guard. Range 0.9–1.5 kg. |
| `g` | 9.81 m s⁻² | `[ASSUMED]` | Standard gravity. |
| `W = mg` | 11.772 N | `[DERIVED]` | `1.2 × 9.81` |
| `R` | 0.0635 m | `[ASSUMED]` | 5-inch (127 mm) rotor. A 250 mm diagonal puts adjacent motor axes `0.125·√2 = 0.177 m` apart, so 5-inch fits and 6-inch does not clear comfortably. Range 0.051–0.076 m. |
| `N` | 4 | `[ASSUMED]` | Quadrotor. |
| `A_d = N·πR²` | 0.05067 m² | `[DERIVED]` | `4 × π × 0.0635²` |
| `b` (opposite-axis diagonal) | 0.250 m | `[ASSUMED]` | Given deployment concept. |
| `d = b/√2` | 0.1768 m | `[DERIVED]` | Adjacent-axis separation. |
| `ρ` | 1.20 kg m⁻³ | `[ASSUMED]` | ~20 °C, near sea level; ISA 15 °C gives 1.225. Damp tunnel air is slightly lower. Range 1.15–1.23. |
| `C_d` | 1.0 | `[ASSUMED]` | Open-frame bluff body with exposed arms/motors/guard. Range 0.8–1.3. |
| `A_f` | 0.020 m² | `[ASSUMED]` | Effective frontal area of body + arms + motors + guard struts. Range 0.010–0.035 m². |
| `FM` | 0.65 | `[ASSUMED]` | Figure of merit for a small, low-Reynolds rotor. Range 0.55–0.72. |
| `η_drive` | 0.80 | `[ASSUMED]` | ESC + motor electrical-to-shaft. Range 0.72–0.85. |
| `P_aux` | 25 W | `[ASSUMED]` | LED ≈15 W, compute ≈8 W, FC/radio ≈2 W. |

## 2. Parasitic drag in translation is negligible — plainly

`D = ½ρV²C_d A_f`, with `½ρC_d A_f = ½ × 1.20 × 1.0 × 0.020 = 0.012 N s² m⁻²`
`[DERIVED]`.

| `V` (m s⁻¹) | `D` (N) `[DERIVED]` | `D/W` `[DERIVED]` | trim tilt `atan(D/W)` `[DERIVED]` | `P = DV` (W) `[DERIVED]` |
|---|---|---|---|---|
| 0.3 | 1.080 × 10⁻³ | 0.0092 % | 0.0053° | 3.24 × 10⁻⁴ |
| 0.6 | 4.320 × 10⁻³ | 0.0367 % | 0.021° | 2.59 × 10⁻³ |
| 1.0 | 1.200 × 10⁻² | 0.102 % | 0.058° | 1.20 × 10⁻² |

Hover power for scale, from momentum theory `[DERIVED]`:
`v_h = √(W/(2ρA_d)) = √(11.772/(2 × 1.20 × 0.05067)) = √96.79 = 9.839 m s⁻¹`;
`P_ideal = W·v_h = 11.772 × 9.839 = 115.82 W`;
`P_mech = P_ideal/FM = 115.82/0.65 = 178.19 W`;
`P_elec = P_mech/η_drive = 178.19/0.80 = 222.73 W`; `P_total = P_elec + P_aux = 247.73 W`.

**Parasitic drag power at 1.0 m s⁻¹ is 0.012 W, i.e. 0.0054 % of the 222.7 W the
rotors already draw just to stay airborne** (`0.012/222.73`) `[DERIVED]`. At
inspection speed the airframe's own drag is irrelevant to endurance, trim tilt
and controllability.

Cross-check: Hattenberger *et al.* fit a **linear** drag law `‖D‖ = kV_a` with
`k/m = 0.276 m⁻¹` for a 547 g, 470 mm quadrotor, valid 2–9 m s⁻¹ `[LIT]`
(<https://journals.sagepub.com/doi/full/10.1177/17568293221148378>; title
"Evaluation of drag coefficient for a quadrotor model", Hattenberger, Bronz &
Condomines, *Int. J. of Micro Air Vehicles*, 2023 — the source states "Between
2 m/s and 9 m/s, the relation between the angle and speed, thus between drag and
speed, is linear", and gives 547 g / 47 cm motor-to-motor). Extrapolated below
that band, `D = (k/m)·m·V = 0.276 × 1.2 × 1.0 = 0.331 N` `[DERIVED]` —
**27.6× the quadratic estimate** (`0.3312/0.012`) `[DERIVED]`, because at low
speed rotor drag (blade flapping / in-plane rotor force), not body form drag,
resists translation. Even so that is 2.8 % of weight and 0.33 W. Either model
gives the same verdict: *translation is cheap; hovering and wall proximity are
not.*

**Two separate liberties are being taken with that number, and only one was
disclosed.** The first is the extrapolation: 1.0 m s⁻¹ is 2× below the band's
lower bound and 0.3 m s⁻¹ is 6.7× below it. The second, undisclosed in the first
draft, is the **airframe transfer** — `k` is fitted to a 547 g, 470 mm vehicle,
and rotor drag depends on rotor count, disc loading, blade geometry and the
in-plane force at the vehicle's own trim, none of which the mass-scaling
`(k/m)·m_here` preserves. That transfer is `[ASSUMED]`, not `[LIT]`; the `[LIT]`
tag covers only the fitted coefficient and its stated validity band. Since both
candidate models put translation power at ≤ 0.15 % of hover power, the verdict
survives either way — which is the only reason this liberty is tolerable here.

## 3. Wall proximity: what actually dominates

### 3.1 Ground effect, single-rotor classical form

`T/T_∞ = 1 / (1 − (R/4z)²)` is the hover limit of the Cheeseman & Bennett model,
whose forward-flight form `T_IGE/T_OGE = [1 − (R/4z)²/(1+(|V|/v_i)²)]⁻¹` is
reproduced as Eq. (4) of the RA-L study `[LIT]`
(<https://par.nsf.gov/servlets/purl/10181219>). Evaluated for `R = 0.0635 m`:

| `z` (m) | `z/R` | `T/T_∞` `[DERIVED]` | thrust gain |
|---|---|---|---|
| 0.03175 | 0.50 | 1.3333 | +33.3 % |
| 0.0635 | 1.00 | 1.0667 | +6.67 % |
| 0.100 | 1.57 | 1.0259 | +2.59 % |
| 0.200 | 3.15 | 1.0063 | +0.63 % |
| 0.300 | 4.72 | 1.0028 | +0.28 % |
| 0.500 | 7.87 | 1.0010 | +0.10 % |
| 0.750 | 11.81 | 1.0005 | +0.045 % |

Worked example at `z = 0.5 m`: `R/4z = 0.0635/2.0 = 0.03175`; squared,
`1.008 × 10⁻³`; `1/(1 − 1.008×10⁻³) = 1.00101`.

The first two rows are evaluated at exact `z/R` (0.03175 m and 0.0635 m); the
first draft displayed them rounded to 0.032 / 0.064 m, at which the ratios would
be 1.3265 and 1.0656 rather than the tabulated 1.3333 and 1.0667. The `z` column
now carries the values actually used. Note also that `z/R = 0.5` is the **lowest
altitude the cited study tested** — nothing retrieved here constrains the model
below it. Within the tested band the study's two proposed models disagree about
where accuracy is worst — its Model 1 is worst at `z = 0.5R`, while its Model 2
is *best* there, though that statement is made **for high-speed flight**, not for
the hover regime this document works in. So this row sits at the edge of the
retrieved evidence rather than at a known weak point of it. See §5.

**The honest, slightly deflating result: for a 250 mm vehicle single-surface
thrust augmentation is under 1 % at any standoff above 0.2 m,** because the
effect scales with `R` and `R` is small. Large ground-effect figures quoted for
bores are quoting helicopter-scale `R`.

### 3.2 The multirotor form, where recirculation appears

The Sánchez-Cuevas *et al.* extension, Eq. (7) of the same source `[LIT]`, adds
three superposed image terms and an empirical **body-lift coefficient `K_b = 2`
that explicitly "accounts for flow recirculation and the central body lift that
it generates"**:

`T_IGE/T_OGE = [1 − (R/4z)² − R²z/(d²+4z²)^{3/2} − (R²/2)·z/(2d²+4z²)^{3/2} − 2R²z·K_b/(b²+4z²)^{3/2}]⁻¹`

With `R = 0.0635`, `d = 0.1768`, `b = 0.250`, `K_b = 2`:

| `z` (m) | `(R/4z)²` | term2 | term3 | `K_b` term | Σ | `T/T_∞` `[DERIVED]` | `K_b` share |
|---|---|---|---|---|---|---|---|
| 0.20 | 0.006300 | 0.009642 | 0.003842 | 0.030736 | 0.050520 | 1.0532 (+5.32 %) | 60.8 % |
| 0.30 | 0.002800 | 0.004943 | 0.002202 | 0.017619 | 0.027565 | 1.0284 (+2.84 %) | 63.9 % |
| 0.50 | 0.001008 | 0.001925 | 0.000920 | 0.007363 | 0.011217 | 1.0113 (+1.13 %) | 65.6 % |
| 0.75 | 0.000448 | 0.000878 | 0.000430 | 0.003440 | 0.005196 | 1.0052 (+0.52 %) | 66.2 % |

At every standoff the recirculation/body-lift term is 60–66 % of the total, and
the multirotor prediction is **~11× the single-rotor prediction** at `z = 0.5 m`
(+1.13 % vs +0.10 %). The single-rotor formula fails here not through bad algebra
but because the dominant physics — wake return under the central body — is absent
from it.

**`K_b = 2` is an empirical constant borrowed from another airframe, and it
carries the result.** The first draft used it without a range, which understated
the uncertainty in the very term it says dominates. `K_b = 2` is `[LIT]` for the
vehicle Sánchez-Cuevas *et al.* characterised; its transfer to a 250 mm frame
with a different body planform and rotor-to-body area ratio is `[ASSUMED]`.
Taking `K_b ∈ [1, 3]` `[ASSUMED]` (a factor-2 band either side, since no
measurement here constrains it) at `z = 0.5 m`, where the non-`K_b` terms sum to
`3.853 × 10⁻³` and the `K_b` term is `3.6817 × 10⁻³` per unit `K_b` `[DERIVED]`:

| `K_b` | Σ `[DERIVED]` | `T/T_∞` `[DERIVED]` | ratio to single-rotor `[DERIVED]` |
|---|---|---|---|
| 1 | 0.007535 | 1.0076 (+0.76 %) | 7.5× |
| **2 (nominal)** | 0.011217 | **1.0113 (+1.13 %)** | **11.2×** |
| 3 | 0.014899 | 1.0151 (+1.51 %) | 15.0× |

So the "~11×" headline is really a **7.5×–15× band**. The *qualitative* claim —
that the single-rotor formula understates a 250 mm multirotor by roughly an order
of magnitude because it omits body recirculation — survives the whole band. The
*quantitative* augmentation does not: it is a sub-2 % thrust effect known to
within a factor of two, which is the honest way to carry it into any control
argument.

### 3.3 Whether a 250 mm vehicle in a 1.5 m bore is out of wall influence depends entirely on the standoff

The first draft titled this subsection "**why** a 250 mm vehicle in a 1.5 m bore
is *never* out of wall influence" and argued it as a property of the geometry.
It is not. It is a consequence of that draft's assumed 0.5 m camera standoff,
and it **fails at the 0.75 m standoff sibling `03` §3 adopts** (§0.6). The
corrected form:

1. **Empirical extent exceeds modelled extent.** The RA-L study reports "the
   influence of the ground is apparent up to heights of `z = 5R`, which is much
   higher than classic predictions" `[LIT]` (verified verbatim in the source);
   `5R = 0.3175 m` `[DERIVED]`. To sit further than 0.3175 m from *every* point
   of a 1.5 m bore wall the rotor tips must lie inside a cylinder of radius
   `0.75 − 0.3175 = 0.4325 m`; the tip envelope radius is
   `b/2 + R = 0.125 + 0.0635 = 0.1885 m` `[DERIVED]`, so the vehicle centre must
   hold within **0.244 m of the bore axis** (`0.4325 − 0.1885`), i.e. a 0.488 m
   corridor `[DERIVED]`, in a GNSS-denied pipe.
2. **There is a sharp standoff threshold, and 0.5 m sits 6 mm on the wrong side
   of it.** Writing the same condition in terms of standoff: the nearest rotor
   tip clears the wall by `d_s − 0.1885 m`, so the vehicle escapes the empirical
   band iff `d_s > 5R + b/2 + R = 0.3175 + 0.1885 =` **`0.506 m`** `[DERIVED]`.
   A 0.5 m camera standoff `[ASSUMED]` in a 1.5 m bore places the vehicle 0.25 m
   off-axis — outside item 1's corridor by exactly 6 mm (`0.250 − 0.244`), and
   equivalently 6 mm short of the clearance threshold
   (`0.3115` against `0.3175`) `[DERIVED]`. The draft's conclusion was true, but
   true by 6 mm, not by construction.
3. **At `03`'s adopted 0.75 m standoff the *lateral* argument reverses.** A
   0.75 m standoff in a 1.5 m bore *is* the bore axis, so eccentricity is zero
   and the nearest rotor tip clears the sidewall by
   `0.75 − 0.1885 = 0.5615 m` `[DERIVED]` — 1.77× the empirical band. Items 1
   and 2 no longer bite.
4. **It does not follow that proximity stops mattering, and the two directions
   must not be mixed.** `z` in §3.1–§3.2 is the rotor-disc-to-surface distance
   measured **along the rotor axis** — i.e. down to the invert or up to the
   crown — not a lateral clearance. Those two geometries change differently with
   standoff, and evaluating the ground model at a sidewall clearance would be a
   category error:

   | Standoff | Lateral tip clearance | Axial (invert/crown) clearance | §3.2 at that axial `z` |
   |---|---|---|---|
   | `d_s` = 0.5 m (old) | 0.3115 m — inside the 5R band | `√(0.75² − 0.25²) = 0.7071 m` `[DERIVED]` | 1.0059 (+0.59 %) `[DERIVED]` |
   | `d_s` = 0.75 m (adopted) | 0.5615 m — outside the band | 0.75 m `[DERIVED]` | 1.0052 (+0.52 %) `[DERIVED]` |

   In a circular bore the axial clearance barely moves between the two standoffs,
   so **the modelled floor/crown augmentation is ~+0.5 % either way** and the
   standoff choice does not change it. What the standoff changes is lateral
   proximity — and that is precisely the direction in which *no relation used in
   this document applies*: `5R` is an empirical extent measured for **ground**
   effect beneath a rotor, and using it as a lateral-wall influence band is
   itself `[ASSUMED]`, with no lateral measurement cited anywhere here.
5. **So the corrected conclusion is narrower than either the draft's or its
   obvious inverse.** At the adopted standoff the confined-flight costs this
   document can actually quantify are the blockage and self-induced return flow
   of §4 (standoff-independent) and the draught of §6. The lateral wall term is
   **un-modelled, not shown to be small** — "outside the 5R band" is a statement
   about an empirical ground-effect extent, not a certificate of undisturbed air.
   And surfaces exist on all sides at once: floor, crown and sidewall effects
   coexist, while every classical relation used here assumes a *single infinite
   plane* (§5).
6. **And the lateral reversal is conditional on bore size.** `d_s = 0.75 m` is
   bore-centred only in a 1.5 m bore. In a 3.0 m bore the same 0.75 m standoff
   puts the vehicle 0.75 m off-axis, still with 0.5615 m lateral tip clearance —
   outside the band — but in any bore narrower than `2 × 0.506 = 1.012 m`
   `[DERIVED]` no standoff satisfies the condition at all, because the corridor
   closes. The axial clearance, meanwhile, must be taken from item 4's chord
   construction and **not** from the bore radius: at `d_s` = 0.75 m the vehicle
   is bore-centred in a 1.5 m bore, so axial clearance is the full 0.75 m, but
   in a 3.0 m bore the same standoff sits 0.75 m off-axis and the axial
   clearance is `√(1.5² − 0.75²) = 1.299 m` `[DERIVED]`, not 1.5 m. §3.2 there
   gives `T/T_∞ = 1.0018` (+0.18 %) `[DERIVED]` — small, but **not** the
   +0.13 % the bore-centred 1.5 m would give.

### 3.4 Ceiling effect: stronger, and destabilising

Ceiling effect raises thrust at constant shaft power and is positive-feedback —
closer → more thrust → closer, with no restoring term. Kocer *et al.* report
battery current falling from ~9.5 A to ~8 A near a ceiling `[LIT]`
(<https://arxiv.org/pdf/1812.11707>), a **15.8 % current reduction**
(`(9.5−8)/9.5`) `[DERIVED]`, from which they compute a 15.77 % cut in
cycling-related battery degradation `[LIT]`. In a bore this is help of the wrong
sign: the crown sits above the vehicle whenever it inspects the arch, and an
un-modelled thrust bias of order +5 % (§3.2 at `z = 0.2 m`) `[DERIVED]` on the
upper rotors is a *disturbance* the position loop must reject during exactly the
manoeuvre — station-keeping — that the monitor triggers.

**That +5 % is a proxy, not a prediction.** §3.2's model is a *ground*-image
system; applying it to a ceiling is `[ASSUMED]`, and the two are not symmetric —
a ceiling adds suction above the disc rather than a pressure cushion below it,
which is why the effect is destabilising in the first place. The cited
ceiling-effect measurement (15.8 % current reduction) implies a considerably
larger thrust change than the ground model predicts at any comparable standoff,
so **+5 % should be read as an order of magnitude with the sign known and the
magnitude not**. Note also that the 15.8 % current figure and the 15.77 %
degradation figure are near-identical numbers describing different quantities —
one measured at the battery terminals, one an outcome of the authors' cycle
counting — and are not two confirmations of the same thing.

## 4. Blockage and the closed-bore return flow

The rotor mass flow has nowhere to go. In free air it convects to a quiescent far
field; in a dead-end pipe continuity forces it back past the vehicle. `[DERIVED]`:
`Q = A_d·v_h = 0.05067 × 9.839 = 0.4985 m³ s⁻¹`; `ṁ = ρQ = 0.598 kg s⁻¹`; plan
envelope `D_env = b + 2R = 0.377 m`, `A_env = π(0.377/2)² = 0.1116 m²`. Mean
annulus return velocity is `u_ret = Q/(A_bore − A_env)`:

| Bore `D_b` (m) | `A_bore` (m²) | `σ_rotor = A_d/A_bore` | `σ_env = A_env/A_bore` | `σ_frontal = A_f/A_bore` | `u_ret` (m s⁻¹) | `u_ret/v_h` |
|---|---|---|---|---|---|---|
| 1.5 | 1.7671 | 2.87 % | 6.32 % | 1.13 % | 0.301 | 3.06 % |
| 2.0 | 3.1416 | 1.61 % | 3.55 % | 0.64 % | 0.165 | 1.67 % |
| 3.0 | 7.0686 | 0.72 % | 1.58 % | 0.28 % | 0.072 | 0.73 % |

Worked example, 1.5 m bore: `A_bore = π(0.75)² = 1.7671 m²`;
`u_ret = 0.4985/(1.7671 − 0.1116) = 0.4985/1.6555 = 0.3011 m s⁻¹`.

**In a 1.5 m dead-end bore the vehicle generates a self-induced ambient flow of
0.30 m s⁻¹ — equal to the *lowest* commanded inspection speed of the concept.**
It is not flying in still air; it is flying in its own weather. Taking a
first-order superposition `v_i,eff ≈ v_h + u_ret` — **a first-order estimate, not
an upper bound and not a verified model** — induced power rises by `u_ret/v_h`.
The first draft called it "a bounding estimate", which was wrong in a way worth
naming: the superposition assumes a uniform annular return that the disc simply
adds to its induced velocity, whereas a rotor re-ingesting its own unsteady wake
in a confined column can enter states (partial wake re-ingestion, the approach to
vortex-ring conditions) whose power penalty **exceeds** the uniform-flow estimate.
+3.1 % is therefore a plausible first correction, not a ceiling:

`P_elec,bore = 222.73 × 1.0306 = 229.55 W`; `P_total,bore = 254.6 W` `[DERIVED]`
(1.5 m bore) → 251.5 W at 2.0 m, 249.4 W at 3.0 m `[DERIVED]`. A free-air
hover-power estimate therefore **under-predicts by ~3.1 % / 1.7 % / 0.7 %** at
1.5 / 2.0 / 3.0 m — scaling roughly as `1/D_b²`, a factor `3.06/0.73 = 4.2`
across a factor 2 in bore diameter `[DERIVED]`.

## 5. Where the classical relations stop being valid

- **Image-system geometry.** Cheeseman & Bennett and its multirotor extensions
  place mirror sources across a *single infinite flat plane*. A circular bore
  needs a full cylindrical image system. Superposing three independent plane
  solutions (floor, crown, sidewall) double-counts induced flow with no error
  bound.
- **The far-field-at-rest assumption.** Free-air momentum theory requires
  `u_∞ → 0` far from the disc; §4 gives `u_ret = 0.30 m s⁻¹` at `D_b = 1.5 m`.
  The size of that violation is the size of the correction.
- **Blockage corrections are undefined in hover.** They are parameterised on a
  thrust coefficient referenced to a free stream, but in hover `U_∞ = 0`, so
  `C_T = T/(½ρU_∞²A)` diverges. Upfal *et al.* state that "existing blockage
  models are largely only applicable to rotors operating at relatively low thrust
  coefficients, such that the assumptions of classical momentum theory are valid"
  `[LIT]` (<https://arxiv.org/pdf/2603.06895>, arXiv:2603.06895v1, 6 Mar 2026,
  "An analytical model for rotors in confined flow across operating regimes",
  Upfal, McClure, Heck, Pieris, Kurelek, Hultmark & Howland — quotation verified
  verbatim in the abstract), and that no universal negligible blockage ratio
  exists because the threshold depends on `C_T`. **The σ values in §4 must not be
  read as "under 5 %, therefore ignorable."** One limit on how far that source
  can be pushed: its subject is an actuator disc in a *channel with axial through
  flow* — wind and water tunnels, hydrokinetic turbines — not a hovering
  multirotor in a dead-end pipe. It supports the negative claim (no universal
  ignorable σ) and does not supply a positive model for the case here.
- **Extreme proximity — and a citation this section previously overstated.** The
  first draft asserted that "Cheeseman & Bennett agreement with flight test is
  reported only for roughly `z/R > 0.6`, and all classical models deviate
  significantly from ceiling data for `z/R < 0.25`", tagged `[LIT]` to the RA-L
  and ceiling-effect sources. **Both halves are withdrawn: neither figure appears
  in either source** (checked against the retrieved PDFs on 2026-08-08). What the
  RA-L study actually supports is narrower, and must be stated per model:
  its test envelope is `z/R ∈ [0.5, 5.0]` for the training vehicle `[LIT]`; of
  its two proposed models, **Model 1 (its Eqs. 11 and 13) is reported best at
  `z = 2R` and worst at `z = 0.5R`**, while **Model 2 is reported the reverse —
  "best and the worst prediction accuracy at `z = 0.5R` and `z = 2R`,
  respectively, for high speed flight"** — and the source says Model 2 "can
  better predict the IGE thrust for small distances from the ground" and "may be
  preferable" when accuracy is the main concern `[LIT]`. The ceiling-effect
  source contains no `z/R`-resolved validity statement at all. So the defensible
  claim is only this: **nothing retrieved here constrains any classical model
  below `z/R = 0.5`**, and *within* the tested band the accuracy ordering depends
  on which proposed model is used, so `z/R = 0.5` cannot be called a
  uniformly-weak point. Below `z/R = 0.5` the correct tool is CFD or physical
  measurement, neither of which exists in this project.

  One caveat on the caveat: Model 2's reversal is stated by the source **for
  high-speed flight**, and this document's regime is hover. It is quoted here
  because it is the only thing the source says about accuracy at `z = 0.5R`, not
  because it transfers.

  (The first version of this withdrawal over-generalised in the same way, saying
  "its own fitted models" unqualified; corrected 2026-08-08 — see `00_README`
  §4.1.) Neither correction changes any computed value in this document; both
  remove unsupported provenance claims.

## 6. Disturbances along the bore

**Piston / draught flow.** Longitudinal road-tunnel airflow is taken as
2.5–4.8 m s⁻¹ and sewer airflow as ≤1.76 m s⁻¹ peak (typically 5–30 % of water
velocity), both `[ASSUMED]`: the ranges are informed by ventilation literature
(<https://www.sciencedirect.com/science/article/abs/pii/S0886779817310908>,
<https://onlinepubs.trb.org/onlinepubs/nchrp/docs/NCHRP20-07(363)_FR.pdf>,
<https://www.sciencedirect.com/science/article/pii/S0043135424019833>) but the
primary texts were **not** retrieved, so they are tagged assumed, not `[LIT]`.
With `V_air = u_draught + 0.6`:

| `u_draught` (m s⁻¹) | `V_air` | `D` (N) `[DERIVED]` | `D/W` | trim tilt | `δD` at 15 % turbulence (N) `[DERIVED]` | drift in 1.5 s uncorrected `[DERIVED]` |
|---|---|---|---|---|---|---|
| 1.76 (sewer) | 2.36 | 0.0668 | 0.57 % | 0.33° | 0.0201 | 1.9 cm |
| 3.2 (tunnel, fans) | 3.80 | 0.1733 | 1.47 % | 0.84° | 0.0520 | 4.9 cm |
| 4.8 (tunnel, natural draught) | 5.40 | 0.3499 | 2.97 % | 1.70° | 0.1050 | 9.8 cm |

`δD = ρ V_air C_d A_f · (0.15 V_air)`, from `dD/dV = ρVC_dA_f`, at 15 % turbulence
intensity `[ASSUMED]` — **range 5–25 %**, the first draft gave no range for it and
the drift column is linear in it. The steady part is a 1.7° trim bias — trivial.
**The fluctuating part is the problem:** 0.105 N on 1.2 kg is 0.0875 m s⁻²
`[DERIVED]`, integrating (`½at²`) to 9.8 cm of drift over a 1.5 s hold — **13 %
of the 0.75 m standoff adopted in §0.6, or 20 % of the 0.5 m the first draft
assumed** `[DERIVED]`. That is a station-keeping cost, not a drag cost.

**What that drift figure is and is not.** It is an *open-loop* number: it assumes
zero control bandwidth and a gust held constant for the entire 1.5 s window. Both
are deliberately pessimistic and neither is the flight case — sibling `03` §1
specifies the loops that reject exactly this disturbance, and `03` §5 derives a
settle from a blur budget rather than assuming one. Read it as the size of the
job handed to the position loop, not as predicted position error. Scaled across
the assumed turbulence range it spans 3.3 cm (5 %) to 16.4 cm (25 %) `[DERIVED]`.

The draught is also **1.8–16× the vehicle's 0.3–1.0 m s⁻¹ groundspeed**
(`1.76/1.0` to `4.8/0.3`), or 2.9–8.0× at the 0.6 m s⁻¹ nominal `[DERIVED]`, so
airspeed is set by the tunnel, not the mission plan.

**Own wake in a dead-end pipe.** The 0.30 m s⁻¹ return flow of §4 is not a steady
column but an unsteady fountain that reattaches stochastically. It is the
mechanism most likely to keep a hold unsettled, and it is worst exactly where
blockage is worst — the smallest bore.

## 7. The link to the monitor: what a re-observation costs

When `q < q_min` (with `q_min = 0.98`, Eq. 1) or `|s − δ| < m_min` (Eq. 2) fires
`[PAPER]`, the vehicle must stop, back up to the capture point, settle and
re-capture. That places it in a **hover** — the regime in which every effect
above is maximal — instead of the translation in which they are all negligible.

Kinematic budget at `V = 0.6 m s⁻¹` `[ASSUMED]`, with tilt capped at
`θ_max = 10°` `[ASSUMED]` (deliberately small: a bore does not tolerate lateral
excursion), giving `a = g·tan θ_max = 9.81 × 0.17633 = 1.730 m s⁻²` `[DERIVED]`:

| Phase | Formula | Value `[DERIVED]` |
|---|---|---|
| Capture→decision latency `t_det` | `[ASSUMED]` 0.15 s (gate + classifier + supervisor), **range 0.05–0.65 s** — sibling `03` §5 *derives* 0.634 s (M7) / 0.057 s (NPU); see below | 0.150 s |
| Overshoot during latency | `x_lag = V·t_det = 0.6 × 0.15` | 0.0900 m |
| Decelerate | `t_dec = V/a = 0.6/1.730`; `x_dec = V²/2a = 0.36/3.460` | 0.347 s; 0.1041 m |
| Back-up distance | `x_back = x_lag + x_dec` | 0.1941 m |
| Back up at `V_back = 0.30 m s⁻¹` `[ASSUMED]`, **range 0.15–0.60** (half cruise; a bore rewards slow reverse) | trapezoid: `2·(V_back/a) + (x_back − V_back²/a)/V_back` = `0.347 + 0.473` | 0.820 s |
| Settle `t_settle` | `[ASSUMED]` 1.5 s ≈ 3 τ for a τ = 0.5 s outer position loop, disturbed per §4/§6; **range 0.8–3.0**, swept in §8 | 1.500 s |
| Strobe + expose + read `t_cap` | `[ASSUMED]`, **range 0.05–0.20** (strobe + 5 ms exposure + sensor readout + write) | 0.100 s |
| **Total `t_reobs`** | sum | **2.917 s** |

**No re-acceleration leg is billed above, and both siblings bill one** — `01` §4
charges 1.0 s of re-accel, `03` §6 charges a 1.253 s forward re-traverse. At this
section's own `a`, re-accelerating to cruise costs 0.347 s and re-covering the
whole 0.1941 m backed-up ground costs 0.497 s, which would put `t_reobs` at
**3.264–3.414 s** `[DERIVED]`. The baseline is deliberately left at 2.917 s
(§0-A explains why, and what it does and does not do to the `01`-vs-`02`
conflict).

Nominal frame cadence: along-track footprint 0.40 m `[ASSUMED]`, range 0.25–0.80
(it follows from the standoff and the lens, which this section does not derive —
`03` §3 does, getting 0.800 m at `d_s` = 0.75 m), at 50 % overlap `[ASSUMED]`,
range 30–70 % → 0.20 m advance → `t_frame = 0.20/0.6 = 0.333 s` `[DERIVED]`.

> **One re-observation costs 2.917 s against the 0.333 s frame it replaces — a
> factor of 8.75.** `[DERIVED]` With the manuscript's rejection saturation at
> `N_max = 2` `[PAPER]`, the worst case per frame is `2 × 2.917 = 5.83 s`
> `[DERIVED]`.

**Sensitivity to detection latency, using `03`'s derived values instead of this
section's assumed 0.15 s.** `t_det` enters twice — directly, and through
`x_lag = V·t_det`, which lengthens the back-up leg — so the dependence is
super-linear. Everything else held at nominal:

| `t_det` source | `t_det` (s) | `x_lag` (m) | `x_back` (m) | back-up (s) | **`t_reobs`** (s) |
|---|---|---|---|---|---|
| `03` §5, NPU path `[DERIVED, sibling]` | 0.057 | 0.0342 | 0.1383 | 0.634 | **2.638** |
| This section `[ASSUMED]` | 0.150 | 0.0900 | 0.1941 | 0.820 | **2.917** |
| `03` §5, Cortex-M7 path `[DERIVED, sibling]` | 0.634 | 0.3804 | 0.4845 | 1.788 | **4.369** |

**This section's model spans 2.638–4.369 s across the compute platforms `03`
actually costs out** `[DERIVED]` — a 1.66× range from one input, comparable to
the entire 1.6× disagreement with `01`. That the M7 figure (4.369 s) lands close
to `01`'s 4.7 s is **coincidence and must not be read as convergence**: `01`'s
4.7 s is five round-number placeholders with no latency model behind it (§0-A).
All three numbers remain unmeasured.

Energy, at the 1.5 m-bore hover power of §4:
`E_reobs = 254.6 W × 2.917 s = 742.7 J = 0.206 Wh` `[DERIVED]`.
For a 4S 3.0 Ah pack, `14.8 V × 3.0 Ah = 44.4 Wh = 159 840 J` `[ASSUMED]` pack,
80 % usable depth of discharge `[ASSUMED]`, range 0.70–0.85 → 127 872 J and
`127 872/254.6 = 502 s = 8.4 min` hover endurance `[DERIVED]`. Each
re-observation therefore consumes **0.58 % of usable energy** `[DERIVED]`; the
whole budget would buy 172 of them `[DERIVED]`. The 301 m nominal single-pack
reach used below is `502 s × 0.6 m s⁻¹ = 301.3 m` `[DERIVED]`, which the first
draft used without showing.

> **The flat 0.80 derate is this section's, not the folder's.** Sibling `01`
> §2.5 replaces it with an explicit three-term chain
> (`f_DoD 0.85 × f_rate 0.96 × η_IR 0.977 = 0.797`) and is the better-argued
> form. The 0.4 % agreement is coincidence — a round guess landing near a
> reasoned product. 0.80 is kept here only so these energy figures stay
> comparable with the rest of this section.

Mission-level effect. With clean-rejection rate `α`, effective survey speed is
`V_eff = V / (1 + α·t_reobs/t_frame)` `[DERIVED]`:

| `α` | inflation `α·t_reobs/t_frame` | `V_eff` (m s⁻¹) | speed loss | range per pack (from 301 m nominal) |
|---|---|---|---|---|
| 0.02 | 17.5 % | 0.511 | −14.9 % | 256 m |
| 0.05 | 43.8 % | 0.417 | −30.4 % | 210 m |
| 0.10 | 87.5 % | 0.320 | −46.7 % | 161 m |

**A 5 % clean-rejection cap costs 30 % of survey speed and 92 m of the 301 m
single-pack reach** `[DERIVED]` — a deployment cost an order of magnitude larger
than anything parasitic drag does. (The first draft printed 257 m in the first
row; `502.2 × 0.5106 = 256.4 m` `[DERIVED]`.)

**What a sibling-consistent lamp would do to all of this.** §0.4 records that
this section assumes ≈15 W of LED inside `P_aux = 25 W`, while `01` §2.2 derives
44.4 W and `04` §1.4 derives 43.33 W for the same illumination job — the two
siblings agreeing with each other to 2.4 % and this section low by ~3×.
Substituting `01`'s figure gives `P_aux′ = 44.4 + 8 + 2 = 54.4 W` `[DERIVED]`
and, at the same in-bore rotor power:

| Quantity | This section | With `01`'s lamp | Change `[DERIVED]` |
|---|---|---|---|
| `P_total,bore` | 254.6 W | 283.9 W | +11.5 % |
| `E_reobs` | 742.7 J | 828.3 J | +11.5 % |
| Hover endurance | 502 s | 450 s | −10.3 % |
| Nominal reach | 301 m | 270 m | −10.3 % |

The *conclusions* of §7 are unchanged — the re-observation penalty is a ratio of
times, and every entry in the `V_eff` table is untouched by lamp power. What
moves is absolute endurance and reach, by about a tenth. This is disclosed rather
than adopted, because rebaselining a three-way disagreement onto one of its three
values would state a precision none of the three has.

### Is a re-observation blurrier than the pass it repeats?

Not automatically — worth being exact rather than assertive. With exposure
`t_exp = 5 ms` `[ASSUMED]`, range 2–10 ms (LED-lit, low-reflectance lining) and
ground sample distance 0.5 mm/px `[ASSUMED]`, range 0.5–2.2 mm/px — the upper end
is what `03` §3 derives and adopts for the gate patch geometry (§0.5):

- Pass blur: `V·t_exp = 0.6 × 0.005 = 3.00 mm = 6.0 px` `[DERIVED]`.
- Hold blur: `(v_jit + d_s·ω)·t_exp`, with residual jitter `v_jit = 0.15 m s⁻¹`
  `[ASSUMED]`, range 0.05–0.30. Tabulated at both standoffs — the 0.75 m adopted
  in §0.6, and the 0.5 m of the first draft:

| `ω` (rad s⁻¹) | blur at `d_s` = 0.75 m `[DERIVED]` | blur at `d_s` = 0.5 m `[DERIVED]` |
|---|---|---|
| 0.2 | 1.50 mm = 3.0 px | 1.25 mm = 2.5 px |
| 0.5 | 2.63 mm = 5.25 px | 2.00 mm = 4.0 px |
| 1.5 | 6.38 mm = 12.75 px | 4.50 mm = 9.0 px |

Crossover: hold blur equals pass blur at `ω = (V − v_jit)/d_s`, i.e.
**`0.60 rad s⁻¹ = 34.4 ° s⁻¹` at `d_s` = 0.75 m**, and 0.90 rad s⁻¹ = 51.6 ° s⁻¹
at 0.5 m `[DERIVED]`. Note the crossover is **independent of GSD** — it is a
ratio of velocities — so the unresolved GSD of §0.5 moves the pixel counts above
but not the threshold. The longer standoff is the more demanding case: the same
attitude rate sweeps the lens across more wall. **A settled hold is cleaner than
the pass; a hold whose attitude rate is driven above ~0.6 rad s⁻¹ by
ceiling-effect bias (§3.4), fountain recirculation (§4) or draught turbulence
(§6) is worse.**

**The qualitative half of that survives the `v_jit` problem of §0.12; only the
threshold moves.** `ω* = (V − v_jit)/d_s` stays positive and well above any
plausible settled attitude rate across the whole assumed `v_jit` range
(0.73 rad s⁻¹ at 0.05 m s⁻¹, 0.40 rad s⁻¹ at 0.30) `[DERIVED]`, so "a settled
hold is cleaner than the pass" is robust. What §0.12 undermines is the *number*
0.6 rad s⁻¹ and, more seriously, whether this section's "settled" means what `03`
means by it.
That is the failure mode to design against: the gate rejects, the re-capture is
taken before the disturbance decays, `q` fails again, and the loop terminates
only by hitting `N_max = 2` `[PAPER]` and escalating — spending 5.83 s and
`2 × 742.7 = 1 485 J` `[DERIVED]` for no accepted evidence. It argues for making
`t_settle` a *gated* quantity (proceed on a settle criterion) rather than a fixed
delay.

## 8. Sensitivity to the weakest assumption

`t_settle = 1.5 s` is the least defensible number in this document: it is
`1.5/2.917 = 51 %` of `t_reobs` `[DERIVED]` and, unlike the deceleration and
back-up terms, it is not kinematically forced — it is a guess about how fast a
disturbed hold decays in a bore, and no such hold has been flown or simulated
here. `∂t_reobs/∂t_settle = 1` exactly.

| `t_settle` | `t_reobs` `[DERIVED]` | `t_reobs/t_frame` | `V_eff` at α = 0.05 | speed loss | `E_reobs` (J) |
|---|---|---|---|---|---|
| 0.8 s | 2.217 s | 6.65 | 0.450 m s⁻¹ | −25.0 % | 564 |
| 1.5 s | 2.917 s | 8.75 | 0.417 m s⁻¹ | −30.4 % | 743 |
| 3.0 s | 4.417 s | 13.25 | 0.361 m s⁻¹ | −39.9 % | 1 125 |

A 3.75× swing in `t_settle` (`3.0/0.8`) moves the headline speed penalty only
from 25 % to 40 % `[DERIVED]`. The *qualitative* claim — re-observation is
expensive at the tens-of-percent level — is therefore robust; the *quantitative*
claim is soft by roughly ±10 percentage points `[DERIVED]`.

**The rest of the ranking, revised by this repair.** The first draft named
`A_f` second; two assumptions the repair exposed are worse than it.

| Rank | Assumption | Why it ranks here | What it moves |
|---|---|---|---|
| 1 | `t_settle` = 1.5 s | 51 % of `t_reobs`, not kinematically forced, never flown or simulated | table above; `∂t_reobs/∂t_settle = 1` exactly |
| 2 | `t_det` = 0.15 s | A sibling *derives* the same quantity and gets 0.057 s / 0.634 s; this section guessed a third value, and it enters twice (§7) | `t_reobs` 2.638–4.369 s — a 1.66× range, as large as the whole `01`-vs-`02` conflict |
| 3 | `K_b` = 2 | Carries 60–66 % of §3.2's augmentation and is an empirical constant borrowed from another airframe | `T/T_∞` at `z` = 0.5 m: 1.0076–1.0151; the "11×" headline becomes 7.5×–15× |
| 4 | `d_s` = 0.75 m (was 0.5 m) | Changes a *conclusion*, not just a number: at 0.5 m the vehicle never escapes the empirical wall-influence band laterally, at 0.75 m it does (§3.3) | §3.3's headline; §7's blur crossover 0.90 → 0.60 rad s⁻¹ |
| 5 | `v_jit` = 0.15 m s⁻¹ | **Incompatible with the sibling that owns the settle** (§0.12): it exceeds `03`'s 0.1101 m s⁻¹ settle-release gate, and is ~74× the residual `03`'s model implies at this section's own 1.5 s settle. It sets a bolded threshold in §7 and appeared in no earlier version of this ranking | §7's blur crossover directly: `ω* = (V − v_jit)/d_s`, so `v_jit` → 0.05 gives 0.73 rad s⁻¹ and → 0.30 gives 0.40 rad s⁻¹ `[DERIVED]` — **+22 % / −33 %** on the headline threshold |
| 6 | LED ≈ 15 W inside `P_aux` | Two siblings independently derive ~44 W for the same job and agree with each other to 2.4 % | absolute endurance and reach by ~10 % (§7); no ratio in this section |
| 7 | `A_f` = 0.020 m² | §2 puts parasitic drag power at 5 × 10⁻⁵ of hover power | nothing except §6's draught-trim column, where `A_f` enters linearly — a 3× error changes no conclusion |

The two the folder should measure first are still the two in `00_README` §5:
`t_settle` in a real bore, and the re-observation time end to end. Ranks 2–5 are
all resolvable on the bench or by arithmetic against a sibling; rank 1 is not.
