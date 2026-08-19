# Power and Energy Budget for the Dual-Monitor Re-Observation Loop

**Status of every number in this document.** Nothing here was measured on hardware.
No on-board inference has ever run in this project: `camera_module.cpp:132`
`captureInferenceFrame()` returns `{}`, so `runInference()` receives an empty
buffer, and the q gate of Eq. (1) exists in no firmware. This is a paper study of
what deployment *would* cost.

**Tags.** `[ASSUMED]` = chosen here, with justification and a range.
`[DERIVED]` = computed from tagged inputs, formula shown. `[DATASHEET]` = from a
named component datasheet, cited. Two declared extensions, matching
`02_aerodynamics_and_confined_flight.md`: `[LIT]` = a figure reported in a cited
third-party publication that is *not* a component datasheet (a network-complexity
figure, a vendor product page); `[PAPER]` = a constant frozen in this project's
extended abstract or its companion supplementary sections, an *input* here.

The two referral rates driving this analysis are taken from the offline
simulation study, `_analysis_and_design/results/joint_policy.json`
→ `gate_paper_point` (`q_min = 0.98`): `clean_cost_pct = 6.2`,
`deg_cost_pct = 84.2625` `[PAPER]`. These are simulation-derived referral rates
on a 227×227 concrete-patch corpus, not field rates. The same file carries
held-out alternatives (`calibration_test.gate`: 5.4 % / 83.75 % medians) and a
5,000-draw cluster bootstrap (`degraded_flag_pct_ci = [82.86, 85.61]`) `[PAPER]`;
§5 perturbs the operating point over all of them rather than presenting the
single fitted pair.

---

## 1. Reference vehicle and propulsion power

| Symbol | Quantity | Value | Tag / range |
|---|---|---|---|
| `m` | All-up mass (incl. battery, cage, LED head and its heatsink) | 0.90 kg | `[ASSUMED]` — 250 mm class with confined-space guard; range 0.70–1.20 kg |
| `n` | Rotor count | 4 | `[ASSUMED]` — quadrotor, fixed by the deployment concept |
| `R` | Rotor radius (5 in prop) | 0.0635 m | `[ASSUMED]` — fits 250 mm diagonal; range 0.051–0.076 m |
| `ρ` | Air density | 1.225 kg·m⁻³ | `[ASSUMED]` — ISA sea level; range 1.15–1.23 kg·m⁻³ |
| `FM` | Rotor figure of merit | 0.55 | `[ASSUMED]` — range **0.50–0.72**, reconciled below |
| `η_e` | Motor + ESC electrical efficiency | 0.75 | `[ASSUMED]` — range 0.65–0.85 |
| `k_conf` | Confinement / disturbance-rejection penalty | 1.10 | `[ASSUMED]` — recirculation and station-hold effort in a 1.5–3.0 m duct; range 1.00–1.25 |

Momentum (disc-actuator) theory for `n` rotors sharing thrust equally gives ideal
induced hover power `P_ideal = T^{3/2} / sqrt(2 ρ A_tot)`, with `A_tot = n π R²`
`[LIT]` ([arXiv:2109.04741](https://arxiv.org/pdf/2109.04741)).

```
A_tot   = 4 · π · (0.0635 m)²                      = 0.050671 m²         [DERIVED]
T       = m g = 0.90 kg · 9.81 m·s⁻²               = 8.829 N             [DERIVED]
P_ideal = (8.829 N)^1.5 / sqrt(2 · 1.225 · 0.050671)
        = 26.234 / 0.35234                         = 74.46 W             [DERIVED]
P_prop  = P_ideal / (FM · η_e) · k_conf
        = 74.46 / (0.55 · 0.75) · 1.10             = 198.6 W             [DERIVED]
```

**Internal consistency note, not external corroboration.** `900 g / 198.6 W =`
**`4.53 g·W⁻¹`** `[DERIVED]` (`4.99 g·W⁻¹` excluding `k_conf` `[DERIVED]`). A
4–6 g·W⁻¹ band for 5-inch-prop quadrotors is `[ASSUMED]` here — it is a
recollected hobby-class range, **not** a retrieved source, so it validates
nothing. Every input above is assumed; a figure derived from assumptions cannot
be "cross-checked" against another assumption. It is recorded only so a reader
holding real thrust-stand data can reject the model in one step.

**Reconciliation with `02_aerodynamics_and_confined_flight.md`.** That section
models a *different vehicle* and the two must not be read as one. Every input
cell below is `[ASSUMED]` in its own section; both totals are `[DERIVED]`, and
the §02 column is `[PAPER]` as an input here.

| Symbol | This section `[ASSUMED]` | §02 `[PAPER]` | Note |
|---|---|---|---|
| `m` | 0.90 kg | 1.20 kg | +33 %; §02's mass sits at the top of this section's assumed range |
| `FM` | 0.55 (range 0.42–0.7 in the earlier draft) | 0.65 (range 0.55–0.72) | The two ranges disagreed. **Adopted here: 0.50–0.72**, the union less the implausible tail |
| `η_e` / `η_drive` | 0.75 | 0.80 | |
| `ρ` | 1.225 kg·m⁻³ | 1.20 kg·m⁻³ | ISA vs ~20 °C damp tunnel air |
| `k_conf` | 1.10 (lumped) | explicit blockage, +3.1 % at 1.5 m bore | Different treatments of the same physics |
| Payload | 45.9 W (LED 44.4) | `P_aux` 25 W (LED ≈15) | §2 below |
| **Total** | **246.2 W** `[DERIVED]` | 247.7 W (254.6 W in-bore) `[PAPER]` | |

The 0.6 % agreement between 246.2 W and 247.7 W is **coincidence — offsetting
assumptions, not corroboration**: §02 is heavier with better rotors and a dimmer
lamp; this section is lighter with worse rotors and a brighter lamp. Neither
constrains the other.

---

## 2. Component-level power budget

### 2.1 Power flow

Where the 246.2 W goes. Edge labels are watts; all `[DERIVED]` in §2.2–§2.5.

```mermaid
flowchart LR
    PACK["4S Li-Po pack<br/>44.4 Wh nominal<br/>17.02 A at cruise, 5.67 C"]
    PACK -->|"198.6 W = 80.7 %"| PROP["4x ESC + motor + rotor<br/>FM 0.55, eta_e 0.75, k_conf 1.10"]
    PACK -->|"44.4 W = 18.0 %"| DRV["LED driver, eta 0.90"]
    PACK -->|"3.16 W = 1.3 %"| RAILS["Buck/LDO rail tree<br/>per 04_electrical Sec. 1.2"]
    PACK -->|"5.80 W burned inside<br/>the pack, I^2 R_int"| IR["Internal resistance<br/>not delivered to any load"]
    DRV -->|"40.0 W"| DIES["12x white LED die<br/>3.1 V at 1.075 A"]
    DIES -->|"13.3 W optical"| LIGHT["4,000 lm on the lining"]
    DIES -->|"26.7 W heat"| HEAT["Heatsink, Sec. 2.4"]
    RAILS -->|"1.44 W at load terminals"| LOADS["FC 0.50 / compute 0.50 / sensor 0.20<br/>radio 0.145 / IMU+ToF 0.083 / microSD 0.016"]
    RAILS -->|"1.71 W"| CONV["Conversion + quiescent losses"]
```

### 2.2 The table

| Component | Typical (W) | Peak (W) | Tag / basis |
|---|---|---|---|
| Propulsion (hover, from pack) | 198.6 | 317.7 | `[DERIVED]` §1; peak = `1.6 × 198.6` `[DERIVED]`, factor 1.6 `[ASSUMED]` for aggressive station recovery, range 1.4–2.0 |
| **LED dies** | **40.0** | **54.0** | `[DERIVED]` §2.3; peak = `1.35 × 40.0` `[DERIVED]`, factor 1.35 `[ASSUMED]` — driver current-overdrive headroom for short-standoff / low-albedo frames, range 1.2–1.6 |
| LED driver loss | 4.4 | 6.0 | `[DERIVED]` — `40.0·(1/0.90 − 1)`; `54.0·(1/0.90 − 1)` |
| Flight controller + ESC logic | 0.50 | 0.80 | `[ASSUMED]` — MCU-class FC plus four ESC gate drivers; range 0.3–0.9 W |
| Compute module (Cortex-M55 + NPU class) | 0.50 | 1.50 | `[ASSUMED]` — module-level average incl. SRAM and rails at ~40 % inference duty; range 0.3–1.5 W |
| Image sensor + optics | 0.20 | 0.35 | `[ASSUMED]` — 1280×720 global-shutter CMOS at 20–30 frame·s⁻¹; range 0.12–0.40 W |
| Radio (idle-listen, 5 % TX duty) | 0.145 | 1.00 | `[ASSUMED]` — 5 % duty `[ASSUMED]`, heavy in-pipe attenuation; range 0.08–0.30 W average |
| IMU + 4× ToF rangefinders | 0.083 | 0.12 | `[DERIVED]` — IMU `0.88 mA × 3.3 V = 2.90 mW` (0.88 mA 6-axis low-noise `[DATASHEET]`, TDK ICM-42688-P, [invensense.tdk.com](https://www.invensense.tdk.com/en-us/products/6-axis/icm-42688-p); 3.3 V is the rail chosen in `04_electrical`, §1.2, within the part's 1.71–3.6 V VDD range) + `4 × 20 mW` `[ASSUMED]` = **82.90 mW** |
| microSD evidence writes (average) | 0.016 | 0.33 | `[DERIVED]` §2.5 — bounding cadence; range 0.0008–0.016 W |
| Rail conversion + quiescent overhead | 1.71 | 2.20 | `[DERIVED]` — `3.157 − 1.444`; see §2.5 |
| **Total from pack** | **246.2** | **384.0** | `[DERIVED]` — sums of the columns |

The earlier draft tabulated the IMU row as 0.085 W; its own stated components sum
to 0.083 W and the table now reproduces from its inputs. The earlier draft also
summed only load *terminals* and left the peak column dashed out; both are fixed
above.

### 2.3 Illumination, derived optically **and** electrically

Confined-space inspection drones in this class carry lighting of order
10³–10⁴ lm: Flyability states the Elios 2 lighting system "produces 10K Lumen of
light" `[LIT]`
([flyability.com](https://www.flyability.com/news/flyability-elios-2-indoor-inspections)).
Taking a 4,000 lm target `[ASSUMED]` (range 2,000–10,000 lm) and an in-situ
efficacy of 100 lm·W⁻¹ `[ASSUMED]` (range 70–130) — deliberately derated from the
Cree XLamp XP-G3 headline of >205 lm·W⁻¹ at 350 mA, 863 lm at 2 A, binned at 85 °C
`[DATASHEET]`
([led-professional](https://www.led-professional.com/products/leds_led_modules/cree-r-xlamp-r-xp-g3-led-delivers-more-than-205-lumens-per-watt))
— with driver efficiency 0.90 `[ASSUMED]` (range 0.85–0.94):

```
P_die = 4,000 lm / 100 lm·W⁻¹                      = 40.0 W              [DERIVED]
P_LED = 40.0 W / 0.90                              = 44.4 W              [DERIVED]
Electrical realisation: N · V_f · I_f = P_die
  N = 12 dies, V_f = 3.1 V [ASSUMED]  ->  I_f = 40.0/(12 · 3.1) = 1.075 A [DERIVED]
```

**Unreconciled 4.7× disagreement across this package, now stated.**
`04_electrical_architecture_and_schematics.md` §1.3 specifies a *different lamp*:
`4 × 3.1 V × 0.70 A = 8.68 W` optical-drive, 9.43 W from the pack `[PAPER]`. At
the same 100 lm·W⁻¹ that head emits ~850 lm; §02's `P_aux` breakdown implies
~15 W ≈ 1,350 lm. So the three sections assume 4,000 / 1,350 / 850 lm. This
section keeps 4,000 lm because a 0.3–1.2 m standoff onto dark lining at a
blur-limited ~1.7 ms exposure (§5) needs flux, but the disagreement is
consequential and §5 carries the 9.43 W point as an explicit sensitivity row
rather than hiding it. **Any of the three sections may be the wrong one; none is
measured.**

### 2.4 Thermal, and its feedback onto mass and efficacy

40.0 W into the dies does not leave as light. With a luminous efficacy of
radiation for cool white of 300 lm·W_opt⁻¹ `[ASSUMED]` (range 250–350):

```
P_opt   = 4,000 lm / 300 lm·W_opt⁻¹                = 13.3 W              [DERIVED]
Q_heat  = 40.0 − 13.3                              = 26.7 W              [DERIVED]
Per die = 26.7 / 12                                = 2.22 W              [DERIVED]
ΔT_JC   = 2.22 W · 3.0 K·W⁻¹                       = 6.7 K               [DERIVED]
          (R_θ,JC = 3.0 K·W⁻¹ [ASSUMED], XP-G3 class, range 3–5)
Budget: T_j ≤ 105 °C [ASSUMED], T_amb = 25 °C [ASSUMED, range 5–40]
  ΔT_total ≤ 80 K; less ΔT_JC 6.7 K and interface ΔT_CS 5 K [ASSUMED]
  ΔT_sink→air ≤ 68 K                                                     [DERIVED]
A_sink  = Q / (h · ΔT) = 26.7 / (30 · 68)          = 0.0131 m² = 131 cm² [DERIVED]
          h = 30 W·m⁻²·K⁻¹ [ASSUMED] — rotor-downwash-assisted forced
          convection; natural convection h = 10 needs 392 cm², h = 50 needs 78 cm²
Sink mass ≈ 131 cm² · 3.5 kg·m⁻² of fin area      ≈ 46 g                 [DERIVED]
```

Two feedback loops, both stated because neither is closed by measurement:

- **Mass.** The ~46 g sink is *assumed to be inside* the 0.90 kg all-up mass. If
  it is not, `m = 0.95 kg` and endurance falls 6.5 % (§5) — the sink is not free.
- **Efficacy.** Undersize the sink (natural convection, 131 cm² instead of
  392 cm²) and the junction runs hot; a ~10 % flux loss takes efficacy to
  90 lm·W⁻¹ and `P_LED = 4,000/(90 · 0.90) = 49.4 W` `[DERIVED]`, **+11.1 %**.
  The 100 lm·W⁻¹ assumption is therefore conditional on the sink actually being
  fitted and actually being in the downwash.

**Pack thermal.** At cruise the pack dissipates 5.80 W internally (§2.5), i.e.
`5.80/(0.340 kg · 1000 J·kg⁻¹·K⁻¹) = 0.017 K·s⁻¹ = 1.0 K·min⁻¹` adiabatic
`[DERIVED]` (`c_p = 1000 J·kg⁻¹·K⁻¹` `[ASSUMED]`); at the 384 W peak, 14.50 W and
2.6 K·min⁻¹. Neither is the binding constraint — the C-rate is.

### 2.5 Pack current, C-rate, and what "usable energy" actually means

The peak column is a load, and the pack has to source it. With
`R_int = 0.020 Ω` `[ASSUMED]` (4S 3.0 Ah LiPo, range 0.010–0.040 Ω), solving
`I = (P + I²R_int)/V` `[DERIVED]`:

| Condition | `P` (W) `[DERIVED]` | `I` (A) `[DERIVED]` | C-rate `[DERIVED]` | Sag `I·R_int` (V) `[DERIVED]` | Pack loss `I²R_int` (W) `[DERIVED]` |
|---|---|---|---|---|---|
| Cruise / hover | 246.2 | 17.02 | 5.67 C | 0.34 | 5.80 |
| Tabulated peak | 384.0 | 26.92 | 8.97 C | 0.54 | 14.50 |

A 9 C burst needs a pack, ESC set and wiring rated for it; a 3.0 Ah cell rated
25 C is comfortable, a 10 C cell is not `[ASSUMED]`. Accordingly the earlier
draft's `E_usable = 44.4 Wh · 0.80` is replaced by an explicit three-term chain:

```
E_nom     = 44.4 Wh · 3600 s·h⁻¹                   = 1.5984 × 10⁵ J      [DERIVED]
f_DoD     = 0.85  usable depth of discharge before the voltage knee     [ASSUMED, 0.75–0.90]
f_rate    = 0.96  capacity derate at ~5.7 C vs the 1 C rating           [ASSUMED, 0.92–0.99]
η_IR      = P/(P + I²R_int) = 246.2/(246.2 + 5.80) = 0.9770             [DERIVED]
E_to_load = 1.5984e5 · 0.85 · 0.96 · 0.9770        = 1.2743 × 10⁵ J     [DERIVED]
t_air     = 1.2743e5 J / 246.2 W                   = 517.7 s = 8.63 min [DERIVED]
```

The combined derate is `0.85 · 0.96 · 0.9770 = 0.797`. That it lands within 0.3 %
of the earlier draft's single `DoD = 0.80` is **coincidence of three independent
derates**, not evidence that 0.80 was right; the earlier figure also conflated
cycle-life margin with mission reserve, which is now split out (§4).

**microSD write rate, stated rather than implied.** Per frame:
`E = 0.33 W · (0.200 MB / 5.0 MB·s⁻¹) = 0.33 W · 0.040 s = 13.2 mJ` `[DERIVED]`
(0.33 W write burst `[ASSUMED]`, range 0.2–0.5 W; 5.0 MB·s⁻¹ `[ASSUMED]`, range
3–12; 200 kB JPEG `[ASSUMED]`, range 100–400 kB). The average depends on a write
*rate* the earlier draft never gave:

| Retention policy | Rate (s⁻¹) | Average (mW) | Tag |
|---|---|---|---|
| Bounding: one write per capture at the pure-cruise cadence `v/d = 0.6/0.5` | 1.200 | **15.84** | `[DERIVED]` |
| One write per capture, mission-average incl. re-observation dwell (clean case, §4) | 0.960 | 12.68 | `[DERIVED]` |
| Referred captures only | 0.059 | 0.78 | `[DERIVED]` |

The table in §2.2 carries the **bounding** 15.84 mW ≈ 0.016 W. Under the paper's
"complete retention" semantics every admitted observation is stored, so the
one-write-per-capture rows are the operative ones; the 0.78 mW row shows the
20× swing if only rejections are archived. At 0.006 % of vehicle power the choice
does not matter energetically — but it had to be stated to be checkable.

**Avionics at the pack, not at the terminals.** The six avionics rows sum to
`0.50 + 0.50 + 0.20 + 0.145 + 0.083 + 0.016 = 1.444 W` at their own terminals
`[DERIVED]`. `04_electrical` §1.2 works the same functional block through the
buck/LDO tree and three 5 mA quiescent currents and gets **3.157 W from the pack**
`[PAPER]`. This section adopts 3.157 W and books the 1.713 W difference as an
explicit conversion-overhead row, so `t_air` divides pack energy by pack draw.

---

## 3. Energy per inference, and per gate evaluation

Anchor: Alif Semiconductor publishes MobileNet V2 1.0 at **0.86 mJ/inference**
with the Ethos-U55 256MAC NPU and **62.4 mJ/inference** CPU-bound on the
Cortex-M55 alone, both at 400 MHz `[DATASHEET]`
([alifsemi.com](https://alifsemi.com/faster-ai-mcu-inferencing-low-power-consumption/)).
Those are 224×224 figures `[ASSUMED]` — the vendor page does not state the input
resolution, and 224×224 is the reference configuration of the network, so this is
an inference about the source, not a quoted fact. MobileNetV2 1.0 at 224×224
costs **300 M multiply-adds** with 3.4 M parameters `[LIT]` (Sandler *et al.*,
CVPR 2018, [arXiv:1801.04381](https://arxiv.org/abs/1801.04381)).

```
s         = (160/224)²                             = 0.5102              [DERIVED]
MACs@160  = 300 MMAC · 0.5102                      = 153.1 MMAC          [DERIVED]
E_cls,CPU = 62.4 mJ · 0.5102                       = 31.84 mJ            [DERIVED]
E_cls,NPU = 0.86 mJ · 0.5102                       = 0.439 mJ            [DERIVED]
```

**The area-scaling caveat is load-bearing, so it is carried, not buried.** Linear
MAC scaling ignores fixed per-inference overhead — and MobileNetV2's 3.4 M weight
fetches are exactly the cost that does *not* shrink with input area. `E_cls,NPU`
is therefore bounded by `0.439 mJ ≤ E_cls,NPU ≤ 0.86 mJ`, and §3.2 evaluates both
ends rather than quoting the lower bound as if it were the value. `E_gate` is
**invariant** to this scaling: it is fixed by `ops_gate` and the per-op energy
implied by `E_cls,CPU/ratio`, in which the factor `s` cancels.

### 3.1 The gate runs on 227×227, not 160×160

The earlier draft sized the gate at 160×160 px. That is wrong, and the project's
own ledger says so: `_extended_abstract/00_FACT_LEDGER.md` items **B9/U7** record
that `q_image` is computed on the **227×227 grayscale** frame while only the
classifier sees a 160×160 RGB resize; `generate_joint_table.py:101` does
`cvtColor(deg, RGB2GRAY)` → `q_image` at native 227×227, and `:103` does
`resize(deg, (160,160))` → classifier `[PAPER]`. The gate therefore processes
**2.01× more pixels** than the earlier draft assumed.

The q gate is three streaming statistics over that grayscale frame: a 3×3
Laplacian plus variance accumulation, an RMS-contrast accumulator, and a
clipped-pixel counter — about **15 integer ops per pixel** `[ASSUMED]` (range
10–25 depending on kernel unrolling), followed by a geometric mean and a cube root
(3 scalar ops, negligible).

```
ops_gate = 227 · 227 px · 15 ops·px⁻¹              = 7.729 × 10⁵ ops     [DERIVED]
ops_cls  = 153.1 MMAC · 2 ops·MAC⁻¹                = 3.061 × 10⁸ ops     [DERIVED]
           (2 ops per MAC = one multiply + one add [ASSUMED]; range 1–2
            on a fused-MAC datapath, which would halve ops_cls)
ratio    = 3.061e8 / 7.729e5                       = 396×                [DERIVED]
E_gate   = 31.84 mJ / 396                          = 0.0804 mJ ≈ 80 µJ   [DERIVED]
```

Correcting the input size alone changes the ratio from the earlier draft's 797×
to **396×** and `E_gate` from 40 µJ to **80 µJ**. Assigning the gate the same
energy per op as the classifier remains deliberately conservative: the gate
streams integers with unit stride and fetches no weights.

### 3.2 Break-even — two different models, which the earlier draft conflated

**Model A — discard on reject.** A rejected observation is dropped, not re-shot.
Gating costs `E_gate + (1−r)·E_cls` per observation versus `E_cls` ungated, so
`r* = E_gate / E_cls` `[DERIVED]`. This is the classic early-exit cascade.

**Model B — re-observe on reject.** The behaviour the deployment concept
specifies, and the one §4 costs — never executed on any vehicle. A rejected frame
is not classified, but the vehicle backs up and re-captures, and *that* frame is
gated and classified. With `N_max = 2` `[PAPER]`
(`03_control_and_reobservation_loop_design.md` §1: `E[R] = p + p²`), expected
captures per inspection location are `1 + r + r²` and expected classifier runs are
`1 − r³` `[DERIVED]`, under an independence assumption between attempts
`[ASSUMED]` that is optimistic for a physically-caused degradation.

| `r` | Model A gated cost (mJ) | A: net win `E_cls/(E_gate+(1−r)E_cls)` | `r/r*` headroom | Model B: Δ compute per location (mJ) |
|---|---|---|---|---|
| 6.2 % (clean) | 29.94 | **1.063×** | 24.6 | **+0.078** (a cost) |
| 25.7 % (`φ = 0.25`) | 23.73 | 1.342× | 101.8 | −0.435 |
| 84.26 % (degraded) | 5.09 | 6.254× | 333.7 | −18.84 |

All `[DERIVED]`, CPU path. Three corrections to the earlier draft are visible here.
(i) `r/r*` is **headroom above break-even**, not an energy win; the earlier draft
printed "50–670× net win" for what is a **1.06× / 6.25×** energy win. A 6 % compute
saving on clean imagery is not "overwhelming". (ii) Under Model B the compute
energy at 6.2 % is **negative saving — gating costs 0.078 mJ more per location**,
because the classifier still runs on the re-shot frame; it is deferred, not
avoided. (iii) The apparent Model-B "savings" at high `r` are not efficiency: they
are locations *abandoned* after `N_max` attempts and escalated to a human, which
is a coverage loss, not a win.

**The NPU conclusion does not survive its own assumption ranges.** With
`φ` mixing as `r_eff = 0.062 + 0.780625 φ`, so `φ* = (r* − 0.062)/0.780625`:

| ops·px⁻¹ | `E_gate` (µJ) | `r*` CPU | `r*` NPU, `E_cls = 0.439 mJ` (area-scaled) | `φ*` | `r*` NPU, `E_cls = 0.86 mJ` (unscaled) | `φ*` |
|---|---|---|---|---|---|---|
| 10 | 53.6 | 0.17 % | 12.21 % | 7.70 % | 6.23 % | **0.04 %** |
| **15** | **80.4** | **0.25 %** | **18.32 %** | **15.53 %** | **9.35 %** | **4.03 %** |
| 25 | 134.0 | 0.42 % | 30.53 % | 31.17 % | 15.58 % | 12.01 % |

All `[DERIVED]`. On the CPU path the break-even is 0.17–0.42 %, so **Model A**
gating wins at any plausible `r` — but the *size* of that win is 1.06× on clean
imagery, not an order of magnitude, and under **Model B** it is still a
+0.078 mJ *cost* per location (0.25 % of one inference), because re-observation
defers the classifier rather than avoiding it. On the NPU path `φ*` spans **0.04 % to
31.2 %** across the document's own stated ranges for two assumptions it never
propagated. The earlier draft reported the single point `φ* = 3.72 %` and
concluded "that is a low bar in a real conduit". Both halves fail: the corrected
centre value is **15.5 %**, and *no data in this package supports any
degraded-fraction estimate for a real conduit* — `φ` is `[ASSUMED]` throughout
(0.15/0.25/0.35 in §5). The honest statement is that **on an NPU the energy case
for pre-classifier gating is undetermined by this analysis**, and that the case
for the gate rests on decision quality, not joules.

A single microSD evidence write (13.2 mJ) still costs **164× the gate** `[DERIVED]`
— evidence storage remains more expensive than the decision to store.

---

## 4. Battery, endurance, and coverage cost of re-observation

| Symbol | Quantity | Value | Tag / range |
|---|---|---|---|
| — | Pack: 4S LiPo, 14.8 V, 3000 mAh | 44.4 Wh, ~340 g | `[ASSUMED]` — ~130 Wh·kg⁻¹, within the 100–265 Wh·kg⁻¹ LiPo band |
| `f_DoD`, `f_rate`, `η_IR` | Pack derate chain | 0.85 / 0.96 / 0.977 | `[ASSUMED]` / `[ASSUMED]` / `[DERIVED]` — §2.5 |
| `t_res` | Landing / approach reserve at hover power | 30 s | `[ASSUMED]` — range 15–60 s; **separate** from `f_DoD` |
| `v` | Cruise speed | 0.6 m·s⁻¹ | `[ASSUMED]` — mid of the concept's 0.3–1.0 m·s⁻¹ |
| `v_ret` | Return speed, no observation | 1.0 m·s⁻¹ | `[ASSUMED]` — top of the concept band; range 0.6–1.5 |
| `d` | Observation pitch | 0.5 m | `[ASSUMED]` — overlap for lining survey; range 0.25–1.0 m |
| `t_re` | Time per re-observation event | 4.7 s | `[ASSUMED]` — 1.0 decel + 1.0 back-up + 1.5 settle + 0.2 recapture + 1.0 re-accel; range 2.5–8.0 s |
| `k_man` | Power multiplier during the 3.2 s accelerated phases of `t_re` | 1.30 | `[ASSUMED]` — range 1.00 (pure hover) to 1.60 (the §2.2 peak factor) |
| `Δx_re` | Net ground recovered during the 1.0 s re-accel | 0.30 m | `[DERIVED]` — `½ · 0.6 m·s⁻¹ · 1.0 s` |

**Re-observation is not billed at hover power.** The earlier draft charged
`244.4 W × 4.7 s`, i.e. hover power for a manoeuvre 3.2 s of which is exactly the
accelerated flight the 1.6× peak row exists to describe:

```
f_re    = (3.2 s · 1.30 + 1.5 s · 1.00) / 4.7 s     = 1.2043              [DERIVED]
P_re    = 246.2 W · 1.2043                          = 296.4 W             [DERIVED]
E_reobs = 296.4 W · 4.7 s                           = 1,393 J per event   [DERIVED]
```

That is **+20.4 %** over the naive hover billing (1,157 J), and it matters most
in exactly the row where the earlier draft claimed conservatism: the all-degraded
case spends nearly all its airborne time in this regime.

**Coverage.** Expected re-observation events per inspection location are
`n_re(r) = r + r²` `[DERIVED]`. Each event costs `t_re` of time but returns
`Δx_re` of ground during its re-accel leg, so the earlier draft's time model
(which charged `t_re` as wholly stationary) understated `L`:

```
E_avail = E_to_load − t_res · P
        = 1.2743e5 − 30 · 246.2                     = 1.2004 × 10⁵ J      [DERIVED]
L = E_avail / [ P/v + (n_re/d)·(t_re·P_re − (Δx_re/v)·P) ]                [DERIVED]
    (add P/v_ret inside the bracket for an out-and-back mission)
Worked, r = 6.2 %:  n_re = 0.062 + 0.062² = 0.065844
  denominator = 246.2/0.6 + (0.065844/0.5)·(4.7·296.4 − (0.30/0.6)·246.2)
              = 410.26 + 0.131688 · 1,270.2 = 410.26 + 167.25 = 577.5 J·m⁻¹
  L = 1.2004e5 / 577.5                              = 207.9 m
```

| Scenario | `r` | `n_re` | `L`, one-way transit | Loss | `L`, out-and-back | Loss |
|---|---|---|---|---|---|---|
| No gate, no re-observation | 0 | 0 | 292.6 m | — | 182.9 m | — |
| Clean-conduit referral | 6.2 % | 0.0658 | **207.9 m** | **29.0 %** | **145.7 m** | 20.3 % |
| Mixed stream, `φ = 0.25` | 25.7 % | 0.3233 | 97.5 m | 66.7 % | 81.2 m | 55.6 % |
| All-degraded referral | 84.26 % | 1.5526 | 27.6 m | **90.6 %** | 26.1 m | 85.7 % |

All `[DERIVED]`. The 84.26 % row is the gate's referral rate on the *degraded
subpopulation*, not a mission-realistic stream; it is a pessimistic bound. At that
rate `n_re · Δx_re = 0.47 m` approaches the 0.5 m pitch, so the kinematic model is
at the edge of validity and the row should be read as "coverage collapses", not as
a precise 27.6 m. A dead-end bore requires the out-and-back column: the earlier
draft allocated 100 % of endurance to one-way forward survey with no egress,
ingress or landing energy at all.

**What the gate actually costs, per battery, clean case** (207.9 m, 461.4 s,
415.7 inspection locations, 443.1 captures, 27.4 re-observation events, all
`[DERIVED]`):

```
Gate compute, whole mission = 443.1 · 0.0804 mJ    = 35.6 mJ             [DERIVED]
Δ compute vs ungated (Model B)                     = +32.5 mJ (a COST)   [DERIVED]
Flight energy spent re-observing = 27.4 · 1,393 J  = 3.81 × 10⁴ J        [DERIVED]
                                                   = 31.8 % of E_avail   [DERIVED]
Flight cost of obeying / gate's own compute        = 1.07 × 10⁶          [DERIVED]
Per decision: 80 µJ to reach a verdict costing 1,393 J = 1.73 × 10⁷      [DERIVED]
```

The earlier draft's "gating saves 0.92 J of compute, so obeying costs 36,000× more
than running it saves" is withdrawn: under the re-observation model there is **no
compute saving to divide by** — gating costs 32.5 mJ more, and the correct
statement is that the gate's own arithmetic is ~10⁶ times cheaper than the flight
its verdict commands.

**Vehicle-level compute draw, at the cadence of the case it belongs to.** Over the
clean mission the capture cadence is `443.1/461.4 s = 0.960 s⁻¹` `[DERIVED]` — not
the pure-cruise `v/d = 1.2 s⁻¹`, because 27.9 % of airborne time is
re-observation dwell. Hence classifier `415.6 · 31.84 mJ / 461.4 s = 28.7 mW`
(**0.0117 %** of 246.2 W) and gate `35.6 mJ / 461.4 s = 77 µW` (3.1 × 10⁻⁵ %),
both `[DERIVED]`.

Deleting the per-inference *energy* alone changes endurance by **+0.012 %**
`[DERIVED]`. Deleting **all inference compute** must also delete the 0.50 W
compute module this document budgets in §2.2, giving 518.8 s, **+0.21 %**
`[DERIVED]` — **17.4× the +0.012 % of the energy term alone**, and 13.0× the
earlier draft's +0.016 %, which had removed only the per-inference term while
claiming to remove the module. The conclusion is
unchanged in sign and still decisive: the compute-energy argument for gating is
first-order per observation and **third-order at the vehicle level**. The real
deployment cost is the flight the gate commands.

---

## 5. Sensitivity

Baseline `t_air = 517.7 s` `[DERIVED]`. Perturbation column `[ASSUMED]`,
endurance and Δ columns `[DERIVED]` from those perturbations through §1–§2.5.

| Assumption | Perturbation `[ASSUMED]` | Endurance `[DERIVED]` | Δ `[DERIVED]` |
|---|---|---|---|
| Vehicle mass `m` | 0.75 / 1.05 / 1.20 kg | 644.5 / 425.7 / 356.9 s | **+24.5 % / −17.8 % / −31.1 %** |
| **LED electrical power** | 4.55 (strobed) / 9.43 (`04_electrical` head) / 88.9 W (2×) | 620.2 / 605.6 / 436.6 s | **+19.8 % / +17.0 % / −15.7 %** |
| Figure of merit `FM` | 0.72 / 0.50 | 642.4 / 478.1 s | +24.1 % / −7.6 % |
| Motor+ESC `η_e` | 0.85 / 0.65 | 573.3 / 459.1 s | +10.7 % / −11.3 % |
| Usable DoD `f_DoD` | 0.90 / 0.75 | 548.1 / 456.8 s | +5.9 % / −11.8 % |
| Confinement `k_conf` | 1.00 / 1.25 | 559.6 / 465.1 s | +8.1 % / −10.2 % |
| In-situ efficacy | 130 / 70 lm·W⁻¹ | 540.7 / 479.6 s | +4.5 % / −7.4 % |
| Heatsink 46 g **not** in the mass budget | `m` 0.90 → 0.95 kg | 483.9 s | **−6.5 %** |
| Pack `R_int` | 0.010 / 0.040 Ω | 523.8 / 504.9 s | +1.2 % / −2.5 % |
| All inference compute (module + energy) | removed entirely | 518.8 s | **+0.21 %** |

Coverage `L`, one-way, baseline 97.5 m at `φ = 0.25` `[DERIVED]`. Same tag
convention.

| Assumption | Perturbation `[ASSUMED]` | Coverage `[DERIVED]` | Δ `[DERIVED]` |
|---|---|---|---|
| **Observation pitch `d`** | 1.0 / 0.25 m | 146.2 / 58.5 m | **+50.0 % / −40.0 %** |
| **Re-observation time `t_re`** | 2.5 / 8.0 s (phases scaled pro rata) | 148.3 / 64.5 m | **+52.1 % / −33.9 %** |
| Degraded fraction `φ` | 0.15 / 0.35 | 126.8 / 77.6 m | +30.1 % / −20.4 % |
| Cruise speed `v` | 1.0 / 0.3 m·s⁻¹ | 109.2 / 76.8 m | +12.0 % / −21.2 % |
| Manoeuvre power `k_man` | 1.00 / 1.60 | 111.3 / 86.7 m | +14.2 % / −11.0 % |
| Mission profile | out-and-back at 1.0 m·s⁻¹ | 81.2 m | **−16.7 %** |
| Landing reserve `t_res` | 0 / 60 s | 103.5 / 91.5 m | +6.2 % / −6.2 % |
| Referral pair: held-out medians `[PAPER]` | 5.4 % / 83.75 % | 99.7 m | +2.3 % |
| Degraded referral, bootstrap 95 % CI `[PAPER]` | 82.86 % / 85.61 % | 98.6 / 96.5 m | +1.1 % / −1.1 % |

**The referral rate is the *least* sensitive input in the table** — swapping the
fitted operating point for the held-out medians or walking the bootstrap CI moves
coverage by ≤2.3 %, an order of magnitude less than `d`, `t_re` or `φ`. The
monitor's calibration uncertainty is not what threatens the mission; the manoeuvre
is.

**Strobing, and why the earlier draft's version of it was self-defeating.** The
exposure must be set by a motion-blur budget, not chosen for convenience. At
GSD 0.5 mm·px⁻¹ `[PAPER]` (`02_aerodynamics`, §7 — imported under this section's
tag glossary, which admits sibling constants, but **`[ASSUMED]` at its source**:
the extended abstract fixes no ground sample distance, and `03_control_and_…`
§3 *derives* 2.203 mm·px⁻¹ for the 227×227 gate patch geometry it adopts. The
`[PAPER]` tag here must not be read as "the manuscript says so") and
`v = 0.6 m·s⁻¹`, with a blur budget of 2 px `[ASSUMED]`:

```
t_exp,max = 2 px · 0.5 mm·px⁻¹ / 0.6 m·s⁻¹         = 1.67 ms             [DERIVED]
duty      = f_cap · t_exp = 1.2 s⁻¹ · 1.67 ms      = 0.20 %              [DERIVED]
P_LED,avg = 0.0020 · 44.4 W + 0.10 · 44.4 W + 0.015 W = 4.55 W           [DERIVED]
            strobe + a 10 % continuous navigation/video floor [ASSUMED,
            range 0–20 %] + driver quiescent 1 mA · 14.8 V [PAPER, 04_electrical]
```

The earlier draft proposed "~10 % duty synchronised to a **20 ms** exposure". At
0.6 m·s⁻¹ a 20 ms exposure smears the surface by 12 mm = **24 px** `[DERIVED]` —
into a gate whose Laplacian-variance term *is* a blur detector. That recommendation
would have manufactured referrals and destroyed far more endurance through
re-observation than the 19.8 % it saves. The correct formulation avoids the
coupling entirely: **strobing at constant peak flux and constant exposure does not
change the image at all** — it removes only the LED's off-time, so `q` is
untouched by construction. `04_electrical` §1.3 assumes 5 ms at 20 frame·s⁻¹ (6 px
blur `[DERIVED]`); this section adopts the tighter 1.67 ms, and the two should be
reconciled before either is used.

Two actionable conclusions survive. First, **the LED is the only payload lever
with real endurance leverage** (+19.8 %), and it is safe to pull once the exposure
is blur-budgeted rather than duty-budgeted. Second, **coverage is governed by the
re-observation manoeuvre, not by the monitor**: `d`, `t_re` and `φ` dominate, and
even `k_man` — merely *how hard* the vehicle brakes and re-accelerates — outweighs
every referral-rate uncertainty in the source data. Effort spent optimising the
gate's arithmetic is misdirected; the engineering that pays is making a
re-observation cheap.

---

## 6. Weakest assumptions

Two, in different domains, and the earlier draft named only the first.

**Coverage (§4–§5): `t_re = 4.7 s`, and `k_man = 1.30` beside it.** `t_re` is a
hand-built sum of five manoeuvre phases with no flight data, no controller model
and no measurement of how long a 250 mm quadrotor needs to arrest, back up 0.3 m
and settle to a focus-stable hover in ducted airflow. It is the strongest coverage
driver (+52 % / −34 % over 2.5–8.0 s) and multiplies directly against the referral
rate. `k_man`, the *power* during those phases, is a second undeclared assumption
that the earlier draft hid by silently using hover power; it is worth ±11–14 % on
its own. If `t_re` is wrong by a factor of two, every coverage number in §4 is
wrong by roughly the same factor.

**Break-even (§3): the gate cost model — 15 ops·px⁻¹ and equal energy per op.**
This has *zero* empirical support by construction: the gate exists in no firmware,
so nothing has been profiled, and the 2 ops·MAC⁻¹ classifier term would halve on a
fused-MAC datapath. Over the document's own 10–25 ops·px⁻¹ range, `φ*` on the NPU
path spans 0.04 %–31.2 % — the qualitative conclusion **reverses sign inside the
assumed range**. It therefore has higher leverage than `FM`, than the LED efficacy,
and than the inference-energy anchors, all of which the earlier draft listed while
omitting this one.

Establishing `t_re` on real hardware is the highest-value next measurement;
profiling the gate kernel on the target MCU is the cheapest, and would settle §3
in an afternoon.
