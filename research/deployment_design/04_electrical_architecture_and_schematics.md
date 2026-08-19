# Electrical Architecture and Circuit Design

**Status.** Paper study only. No board exists, no rail current has been observed on
an instrument, no bench setup exists, nothing here has been built or flown. The
quality gate of Eq. (1) is not present in any firmware in this project;
`captureInferenceFrame()` is an unimplemented stub returning `{}`, so no on-board
inference has ever run. Everything below is design intent and arithmetic.

**Tagging rule, and how it is enforced.** Every numeric value carries `[ASSUMED]`
(chosen here, with a reason and a range), `[DERIVED]` (computed from tagged inputs,
formula shown) or `[DATASHEET]` (read from a named, cited published datasheet). A
`[DATASHEET]` tag is used **only** where a part number is given and the URL appears
in the Sources list; parameters of components that are named as a *class* but not
selected are `[ASSUMED]`, not `[DATASHEET]`. §1.2 lists which components are
actually selected. There is no blanket exemption: capacitances, clock rates,
distances, masses, durations, geometry, full-scale voltages and efficiencies are
tagged individually.

**Revision note.** This section previously (a) charged a hold-up capacitor above
the rail that feeds it, (b) computed inrush for the smallest capacitor in the
system and ignored the largest, (c) compared LED powers on two different
references, (d) specified a step-down LED driver with less headroom than its own
switch drop, (e) used `eta = 0.90` where `eta_33 = 0.92` was declared, (f) claimed
a `[DATASHEET]` quiescent current for two unnamed parts, and (g) asserted that
supply banding raises `q` without computing `dq`. Those are corrected below and the
corrections are flagged where they change a conclusion.

---

## 0. Reconciliation with Sec. 01 (power and energy budget)

The two sections disagreed silently. They are reconciled here; where they still
differ, the difference and its consequence are stated.

| Quantity | Sec. 01 | This section | Resolution |
|---|---|---|---|
| Hover propulsion `P_prop` | 198.6 W `[DERIVED]` | — | **01 is authoritative.** The earlier "180 W assumed" here is withdrawn; 198.6 W is used throughout below. |
| LED electrical input | 44.4 W `[DERIVED]` (4,000 lm ÷ 100 lm/W ÷ 0.90) | 43.33 W `[DERIVED]`, §1.4 | Agree to 2.4 %. The earlier 9.43 W here was a single 4-LED head, not the whole 4,000 lm array; the array is now sized to 01's flux target. |
| Delivered flux | 4,000 lm `[ASSUMED]` | 3,900 lm `[DERIVED]` | −2.5 %, inside 01's own assumption band. |
| Payload electronics (non-LED) | 1.446 W `[ASSUMED]`, coarse line items | 3.033 W `[DERIVED]`, rail-by-rail, §1.3 | **This section is authoritative** (it resolves rails and converter losses that 01 lumps). Vehicle total rises 244.4 W → 246.0 W, +0.65 %, endurance −0.6 %: below the resolution of 01's own assumptions, so 01's tables are not invalidated. **Refreshed 2026-08-08:** 01 has since absorbed this section's rail figure (it adopts 3.157 W and books the 1.713 W difference, its §2.5) and now totals **246.2 W**; the 244.4 W here is 01's superseded draft value, retained only to show the direction of the correction. |
| Strobing benefit | +19.6 % endurance at 10 % duty | +17.6 % at 15 % duty `[DERIVED]`, §1.5 | Consistent. The earlier "~4 % of mission time" here was a consequence of the 9.43 W error and is withdrawn. |
| Re-observation energy | `E_reobs = 296.4 W × 4.7 s = 1,393 J` `[DERIVED, Sec. 01 §4]` | uses 1,393 J | **01 is authoritative.** The earlier "1.5 s at 180 W = 270 J" here is withdrawn. **Refreshed 2026-08-08:** this row previously quoted 01's superseded `244.4 W × 4.7 s = 1149 J`; 01's repair bills the manoeuvre at 296.4 W (a 1.2043 manoeuvre-power factor over 246.2 W hover), not at hover power. Only §3.2's ratio below depends on it. |
| ToF rangefinder count | 4 | 4 (was 2) | Corrected to 4, at 6.1 mA each to match 01's 4 × 20 mW. |
| Observation rate | `v/d = 0.6/0.5 = 1.2 s⁻¹` `[DERIVED]` | uses 1.2 s⁻¹ | The earlier "5 frame/s nominal" here is withdrawn. |
| Evidence frame size | 200 kB `[ASSUMED]` | 200 kB | Was 150 kB here; harmonised. |
| Sensor frame rate | — | 30 frame/s `[ASSUMED]`, single value | Was 20 fps in §1.3/§4 and 30 fps in §2. One value now, used everywhere. |

---

## 1. Power tree

### 1.1 Topology

```mermaid
flowchart TD
    BAT["4S Li-Po pack<br/>12.8-16.8 V, 3.0 Ah, 44.4 Wh<br/>Z_pack ~ 30 mOhm [ASSUMED]"]
    BAT --> ESC["4x ESC + motors<br/>direct from VBAT, unfused by design<br/>198.6 W hover [DERIVED, Sec. 01]"]
    BAT --> TVS["TVS clamp, 18 V stand-off class<br/>[ASSUMED]"]
    BAT --> FUSE["eFuse TPS2663-class<br/>4.5-60 V, 6 A, adj. ILIM 0.6-6 A [DATASHEET]<br/>ILIM set 5.0 A, OVP cut-off 18 V [ASSUMED]<br/>output slew 168 V/s -> 100 ms ramp [DERIVED]<br/>reverse-current blocking = the OR-ing element"]
    FUSE --> VH["VHOLD node 11.4-16.8 V"]
    VH --> HOLD["Hold-up bank<br/>4x 1000 uF / 25 V polymer = 4.0 mF<br/>3.78 mF required [DERIVED, Sec. 3]"]
    VH --> B5["Front-end buck VBAT -> 5.0 V<br/>60 V-class, >=1.5 A, part NOT selected<br/>eta_1 = 0.90, Iq_1 = 5 mA [both ASSUMED]"]
    VH --> LEDD["4x constant-current LED driver<br/>TPS92515, buck, 5.5-42 V, 2 A<br/>RDSon 290 mOhm typ, Icq 1.5 mA max [DATASHEET]<br/>1.00 A per head [ASSUMED]"]
    VH --> SUP["Supervisor TPS3808<br/>Iq 2.4 uA, 0.5 % accuracy, delay 1.25 ms-10 s [DATASHEET]<br/>trip 11.4 V, delay 5 ms [both ASSUMED]"]
    LEDD --> LEDS["4 heads x 3 white LED in series<br/>Vf 3.25 V @ 1.00 A [ASSUMED]<br/>V_string = 9.75 V [DERIVED]"]
    B5 --> B33["Buck 5.0 V -> 3.3 V<br/>TPS62913, Vin 3.0-17 V, 3 A, Iq 5 mA [DATASHEET]<br/>eta_33 = 0.92 [ASSUMED]"]
    B5 --> B11["Buck 5.0 V -> 1.1 V core<br/>part NOT selected<br/>eta_11 = 0.85, Iq_11 = 5 mA [both ASSUMED]"]
    B5 --> D5["5 V direct loads<br/>50 mA [ASSUMED]"]
    B33 --> LDO["LDO 3.3 V -> 1.8 V<br/>eta = 1.8/3.3 = 0.545 [DERIVED]"]
    B33 --> D33["MCU I/O, IMU, 4x ToF, microSD, radio"]
    LDO --> SENS["Image-sensor analogue + I/O rail"]
    B11 --> NPU["Compute core / NPU"]
    SUP -. "nBROWNOUT IRQ" .-> NPU
    SENS -. "FSTROBE / XVS, advanced 100 us [ASSUMED]" .-> LEDD
```

Three changes from the previous topology, each forced by an arithmetic error found
in review:

1. **The LED drivers are now behind the eFuse.** The previous figure hung them
   directly off the pack while the text argued that the limiter "is not optional if
   LED bulk shares a connector with the ESCs". The figure now matches the argument.
2. **The TPS62913 is demoted to the 5.0 V → 3.3 V stage.** Its absolute-maximum
   input is 17 V `[DATASHEET]`; a 4S pack at full charge is 16.8 V `[ASSUMED]`,
   leaving 0.2 V = 1.2 % of margin before any switching-node ringing or the
   regenerative bus transient produced when four ESCs decelerate together. That is
   not a design margin. A 60 V-class front-end buck now takes the pack, and the
   low-noise part sits where its noise floor actually matters (feeding the LDO and
   the sensor). The eFuse's 18 V overvoltage cut-off `[ASSUMED]` and an 18 V-class
   TVS `[ASSUMED]` protect the front end; when the eFuse cuts off on overvoltage
   the hold-up bank carries the 3.3 V rail through the event, which is the same
   mechanism §3 needs anyway.
3. **The hold-up bank moved to VBAT** (§3.2), which is what the corrected energy
   arithmetic demands.

The 1.8 V sensor rail is deliberately an **LDO**, not a fourth buck; §5.3 derives
quantitatively why its 45 % conversion penalty is bought.

### 1.2 Component selection status

Nothing is `[DATASHEET]`-tagged unless it appears in the left column.

| Selected, cited | Not selected — all parameters `[ASSUMED]` | What depends on it |
|---|---|---|
| TPS62913 (5→3.3 V buck) | Front-end VBAT→5 V buck | `eta_1`, `Iq_1`, the 0.284 W it dissipates (§6) |
| TPS92515 ×4 (LED drivers) | 5→1.1 V core buck | `eta_11`, `Iq_11` |
| TPS2663-class eFuse | Image sensor (a 1280×800 global-shutter part of the onsemi AR0144 class is a candidate; **no number below is taken from it**) | the 1.8 V rail, the 250 mA sensor load, the FSTROBE argument, `t_readout` |
| TPS3808 (supervisor) | Compute module (MCU + NPU class) | 1.1 V core current, 30 ms inference time |
| ICM-42688-P (IMU) | LDO, microSD card, radio, ToF | LDO PSRR, `t_hold`, sustained write, link goodput |

### 1.3 Rail budget

Load currents are `[ASSUMED]` unless marked. IMU current is `[DATASHEET]`
(ICM-42688-P, 0.88 mA in 6-axis low-noise mode). Radio (44 mA) and microSD (4.8 mA
average) are `[DERIVED]` from Sec. 01's 0.145 W and 0.016 W at 3.3 V. Every row
carries its source, efficiency and input power; there are no blank cells.

| Node | V | I_load | P_out | Source | eta | P_in (at source node) |
|---|---|---|---|---|---|---|
| 1.8 V sensor analogue + I/O | 1.8 V | 250 mA | 0.450 W | 3.3 V LDO | 0.545 `[DERIVED]` | 0.825 W at 3.3 V |
| 3.3 V own loads: MCU I/O 120 mA, IMU 0.9 mA `[DATASHEET]`, 4× ToF 6.1 mA, microSD 4.8 mA avg `[DERIVED]`, radio 44 mA `[DERIVED]`, supervisor+misc 5 mA | 3.3 V | 199.1 mA | 0.657 W | 3.3 V buck | — | (see row below) |
| **3.3 V node total** = own 199.1 mA + LDO pass-through 250 mA | 3.3 V | 449.1 mA | 1.482 W | 5 V buck (TPS62913) | 0.92 | **1.611 W at 5 V** |
| 1.1 V core, 900 mA active / 300 mA idle, 40 % inference duty → 540 mA avg | 1.1 V | 540 mA | 0.594 W | 5 V buck | 0.85 | **0.699 W at 5 V** |
| 5 V direct (camera carrier input + expansion) | 5.0 V | 50 mA | 0.250 W | 5 V node, no conversion | 1.00 | **0.250 W at 5 V** |
| **5 V node total** | 5.0 V | **512 mA** | **2.560 W** | front-end buck | 0.90 | **2.844 W at VBAT** |
| Hold-up bank leakage, 4 × 1.0 mA at 14.8 V `[ASSUMED, range 0.2–3 mA/cap]` | 14.8 V | 4.0 mA | — | VBAT direct | 1.00 | **0.059 W at VBAT** |

**Avionics draw from the pack** `[DERIVED]`:

```
P_bat = P_5Vnode/eta_1 + Iq_1·V_bat + (Iq_33 + Iq_11)·5 V/eta_1 + P_leak
      = 2.560/0.90 + 0.005·14.8 + 0.010·5.0/0.90 + 0.0592
      = 2.844   + 0.074      + 0.0556          + 0.0592     = 3.033 W
I_bat = 3.033 W / 14.8 V = 0.2049 A = 205 mA
```

The three converter quiescent currents (5 mA each: `[DATASHEET]` for the TPS62913
only, `[ASSUMED]` for the two unselected bucks) contribute 130 mW — 4.3 % of the
avionics budget in flight, but the dominant term in a powered-idle perch, which is
a plausible re-observation posture. Hold-up leakage adds a further 2.0 %; it is
larger than the IMU, the ToF ring and the microSD average combined.

### 1.4 Illumination: sizing the array

The previous version specified one head of 4 LEDs in series (12.4 V at 0.70 A) fed
by a **step-down** driver from a pack whose bottom is 12.8 V. That cannot regulate:
§4.2 shows the required headroom is 0.87 V worst-case, so the driver would fall out
of regulation at 13.9 V and LED current — hence `f_clip` — would drift with state
of charge, which is exactly the failure the constant-current argument claims to
prevent. The string is therefore **3 LEDs**, and the array is scaled to Sec. 01's
flux target.

```
Per head:  V_string  = 3 × 3.25 V                      = 9.75 V     [DERIVED]
           P_head    = 9.75 V × 1.00 A                 = 9.75 W     [DERIVED]
Array:     P_LED_out = 4 heads × 9.75 W                = 39.00 W    [DERIVED]
           P_LED_in  = 39.00 / 0.90                    = 43.33 W    [DERIVED, eta_drv = 0.90 ASSUMED, = Sec. 01's value]
           I_bat_LED = 43.33 / 14.8                    = 2.928 A    [DERIVED]
Flux check: 39.00 W × 100 lm/W [ASSUMED, Sec. 01]      = 3,900 lm   [DERIVED]  vs Sec. 01's 4,000 lm target, −2.5 %
```

`Vf = 3.25 V at 1.00 A` is `[ASSUMED]` — the previous 3.10 V at 0.70 A plus an
assumed 0.5 V/A forward slope; range 3.0–3.5 V. Driver count is four because the
TPS92515 is rated 2 A `[DATASHEET]` and 4.0 A total would need paralleling.

**Flux repeatability is set by the sense comparator, not by the LEDs.** With
`R_sense = 0.21 Ω [DERIVED]` and inductor ripple `ΔI_pp = 0.25 A [ASSUMED]`:

```
I_peak = VCST / R_sense,  VCST = 224 / 240 / 251 mV (min/typ/max) [DATASHEET]
       = 1.067 / 1.143 / 1.195 A                                   [DERIVED]
I_avg  = I_peak − ΔI_pp/2 = 0.942 / 1.018 / 1.070 A                [DERIVED]
```

That is **±6.4 % head-to-head flux spread** `[DERIVED]` before any trim. Since §4
argues `f_clip` is partly a lighting-control error, a ±6.4 % untrimmed spread
across four heads is a first-order contributor and must be removed by per-head
`IADJ` calibration.

### 1.5 Strobing and endurance

Single frame rate for the whole document: **`f_frame = 30 frame/s` `[ASSUMED]`**
(range 15–60; harmonised with the CSI-2 and SDIO budgets of §2), exposure
`t_exp = 5 ms [ASSUMED]`.

```
Duty D_gs   = t_exp · f_frame = 0.005 · 30                    = 0.15         [DERIVED]
P_LED_avg   = D_gs · P_LED_in + N_drv · Icq · V_bat
            = 0.15 · 43.33 + 4 · 0.0015 A · 14.8 V
            = 6.500 + 0.0888                                  = 6.589 W      [DERIVED]
```

`Icq = 1.5 mA` is the TPS92515 **maximum** not-switching operating current
`[DATASHEET]` (0.85 mA typ); using the maximum is deliberately conservative, and it
is conservative twice over because pulling PWM low also asserts the part's UVLO.

Vehicle power and endurance, using Sec. 01's `P_prop = 198.6 W`, its 0.5 W flight
controller + ESC logic `[ASSUMED]`, this section's 3.033 W avionics, and
`E_usable = 44.4 Wh × 0.80 × 3600 = 1.279 × 10⁵ J [DERIVED, Sec. 01]` — **note,
refreshed 2026-08-08: Sec. 01 §2.5 has since replaced this flat 0.80 derate with
an explicit chain `0.85 × 0.96 × 0.977 = 0.797`, giving `1.2743 × 10⁵ J`. The
endurance figures below are therefore ~0.35 % high (520.9 s becomes 519.1 s on
01's current chain). The strobing *gain* below is a ratio and is unaffected.**
On the superseded flat figure:

```
Continuous: P = 198.6 + 43.33 + 3.033 + 0.5 = 245.46 W → t = 127872/245.46 = 520.9 s = 8.68 min  [DERIVED]
Strobed:    P = 198.6 +  6.589 + 3.033 + 0.5 = 208.72 W → t = 127872/208.72 = 612.7 s = 10.21 min [DERIVED]
Gain = 612.7/520.9 − 1 = +17.6 %  (+91.8 s)                                                       [DERIVED]
```

This replaces the previous "~4 % of mission time" conclusion, which followed from
the 9.43 W single-head figure being compared against a whole-vehicle budget. At
Sec. 01's 10 % duty the same arithmetic gives +19.6 %, against 01's current
**+19.8 %** — agreeing to 0.2 points, not exactly (the "exactly" here predated
01's repair); the residual difference is the duty cycle, not a disagreement.

### 1.6 Inrush, and the capacitor that was previously ignored

The previous version derived inrush for the 100 µF of 5 V bulk (0.25 A) and then
placed a 0.1 F element on that same node without recomputing anything. Corrected,
with the hold-up bank on VBAT (§3.2):

```
C_downstream of eFuse = C_hold 4.0 mF + LED input 4 × 220 uF [ASSUMED] + 5 V buck input 100 uF [ASSUMED]
                      = 4.0 + 0.88 + 0.10                                  = 4.98 mF      [DERIVED]
At the previously stated 2 ms ramp: I = C·dV/dt = 4.98e-3 · 16.8/2e-3      = 41.8 A       [DERIVED]
```

41.8 A is 7.0× the eFuse's 6 A rating `[DATASHEET]`, so **a 2 ms ramp is not
realisable** and the earlier 0.25 A figure was not the inrush of the system as
designed. Sizing the ramp instead:

```
Choose I_inrush = 0.84 A [ASSUMED, ~17 % of the 5.0 A limit so it never trips]
dV/dt = I/C = 0.84 / 4.98e-3 = 168 V/s                                     [DERIVED]
t_ramp = 16.8 V / 168 V/s = 100 ms                                         [DERIVED]
```

A 100 ms power-up ramp is set by a capacitor on the eFuse's dV/dt pin
`[DATASHEET: adjustable output slew rate]`. Downstream of it the 5 V rail's own
100 µF is charged by the front-end buck's internal soft-start, assumed 2 ms:
`I = 100e-6 · 5.0/2e-3 = 0.25 A [DERIVED]` — a genuinely separate, later event.

Bare-connector hot-plug, for contrast: 0.88 mF of LED bulk across 16.8 V through
~50 mΩ `[ASSUMED]` of loop resistance gives `I_pk = 16.8/0.05 = 336 A` with
`τ = RC = 44 µs [DERIVED]` — order 10² A for tens of microseconds, which is why
connector contacts arc. The limiter is not optional if LED bulk shares a connector
with the ESCs.

### 1.7 Sensitivity of the rail budget

Baseline `P_bat = 3.033 W`. Endurance sensitivity uses the strobed vehicle total
208.72 W.

| Assumption | Perturbation | `P_bat` | Δ`P_bat` | Δ endurance |
|---|---|---|---|---|
| 1.8 V sensor load | 150 / 350 mA | 2.634 / 3.432 W | −13.1 % / +13.1 % | +0.19 % / −0.19 % |
| Core inference duty | 20 % / 70 % | 2.892 / 3.292 W | −4.6 % / +8.5 % | +0.07 % / −0.12 % |
| `eta_1` (front-end buck) | 0.95 / 0.85 | 2.880 / 3.204 W | −5.0 % / +5.6 % | +0.07 % / −0.08 % |
| `eta_33` (TPS62913) | 0.95 / 0.87 | 2.976 / 3.136 W | −1.9 % / +3.4 % | +0.03 % / −0.05 % |
| Hold-up leakage | 0.8 / 12 mA total | 2.986 / 3.151 W | −1.6 % / +3.9 % | +0.02 % / −0.06 % |
| **LED array input** | **21.7 / 65.0 W** | — | — | **+1.6 % / −1.5 % (strobed)**; **+30 % / −16 % (continuous)** |

The whole avionics budget is 1.5 % of strobed vehicle power, so *every* rail
assumption in this section is worth less than ±0.2 % of endurance. The LED array is
worth ±18 % once you choose between strobed and continuous. Effort spent trimming
milliwatts on the 3.3 V rail is misdirected; effort spent on the illumination
architecture is not. This is the same conclusion Sec. 01 reaches from the vehicle
side, reached here independently from the rail side.

---

## 2. Interconnect and bus map

```
                         +-------------------------------------+
  Image sensor  ----->   |                                     |
  global shutter         |     Compute module (MCU-class)      |
  1280x720 [ASSUMED]     |     MobileNetV2-scale @ 160x160     |
  10 bit [ASSUMED]       |     + q gate, Eq. (1)               |
  30 frame/s [ASSUMED]   |                                     |
  MIPI CSI-2, 2 lanes    |                                     |
  346 Mbit/s of 2.0      |                                     |
  Gbit/s  = 17.3 % ----> |                                     |
       ^                 |                                     |
       |  FSTROBE/XVS ---+--> STROBE_EN to 4x LED driver PWM   |
       |                 |     (advanced 100 us [ASSUMED])     |
                         |                                     |
  IMU ICM-42688-P  <---> |  SPI, 24 MHz max [DATASHEET]        |
  1 kHz x 14 B [ASSUMED] |  = 112 kbit/s payload, 0.47 % used  |
                         |                                     |
  4x ToF rangefinder <-> |  I2C fast-mode 400 kHz [ASSUMED]    |
  50 Hz x 10 B [ASSUMED] |  = 16 kbit/s payload, 4.0 % used    |
                         |                                     |
  microSD (evidence) <-> |  SDIO 4-bit @ 50 MHz [ASSUMED]      |
                         |  = 200 Mbit/s = 25 MB/s raw         |
                         |  sustained write 12 MB/s [ASSUMED]  |
                         |                                     |
  Radio module      <--> |  UART/SPI, ~50 kbit/s goodput       |
                         |  [ASSUMED, heavy in-pipe loss]      |
                         +-------------------------------------+
  Supervisor TPS3808 ->  nBROWNOUT (edge-triggered IRQ, §3)
```

Bandwidth arithmetic `[DERIVED]` from the `[ASSUMED]` figures above:

- Pixel rate = 1280 × 720 × 30 = 27.65 Mpixel/s; at 10 bit = 276.5 Mbit/s; ×1.25
  for blanking `[ASSUMED]` = **345.6 Mbit/s** = **17.3 %** of a 2-lane CSI-2 link
  at 1.0 Gbit/s/lane `[ASSUMED]`. A parallel DVP alternative needs
  PCLK = 27.65 × 1.25 = **34.6 MHz** over **11** single-ended nets (10 data +
  clock): adequate for bandwidth, a liability for EMI (§5.4).
- Retained evidence frame 200 kB JPEG `[ASSUMED, from Sec. 01]`. At the nominal
  observation rate `v/d = 0.6/0.5 = 1.2 s⁻¹ [DERIVED, Sec. 01]`: 0.24 MB/s =
  **2.0 %** of assumed sustained SD write. During a rejection burst, where the
  vehicle re-captures at the full 30 frame/s: 6.0 MB/s = **50.0 %**.
- Radio: one 200 kB frame = 1.6 Mbit / 50 kbit/s = **32 s**. Metadata only
  (64 B per observation `[ASSUMED]`: q, margin, timestamp, hash, sequence) at
  1.2 s⁻¹ = 614 bit/s = **1.2 %** of the link.

**Highest-utilisation path, and whether anything actually binds.** The SDIO
sustained write reaches 50 % during a rejection burst against 17.3 % for CSI-2, so
it is the highest-utilisation path in the frame chain. *Nothing saturates* at the
assumed figures — the previous claim that it "binds precisely during rejection
bursts" was not supported by the section's own numbers and is withdrawn as stated.
What can bind is a *transient* stall, and that is bounded:

```
FTL garbage-collection stall  t_stall = 250 ms                    [ASSUMED, range 50-500 ms]
Ingest during burst           4 × 200 kB × 30/s ... = 6.0 MB/s     [DERIVED]
Buffer needed                 6.0 MB/s × 0.25 s = 1.50 MB          [DERIVED]
RAM frame-buffer pool         512 kB                                [ASSUMED]
Time to overflow              0.512/6.0 = 85 ms                     [DERIVED]
```

So a 250 ms card stall during a burst overflows an assumed 512 kB pool after 85 ms,
and the FIFO must then drop — which is exactly the "complete retention" failure §3
is about. That is the real coupling, and it is a *buffer-depth* requirement
(≥1.5 MB), not a bandwidth one.

**Sensitivity of the bottleneck claim.** It rests entirely on the assumed 12 MB/s
sustained write:

| Sustained write `[ASSUMED]` | Burst utilisation | Highest-utilisation path |
|---|---|---|
| 6 MB/s | 100 % | SDIO, saturated — the FIFO drops |
| 12 MB/s (baseline) | 50 % | SDIO |
| 25 MB/s | 24 % | SDIO ≈ CSI-2 (17.3 %); neither dominates |

The claim inverts at ≳25 MB/s, which commonly available cards reach. It is a
consequence of an untested assumption, not a finding about the architecture.

---

## 3. Evidence-integrity electronics

The paper's "complete retention" flag asserts that every admitted observation
reaches the store. A microSD write is not atomic: the card's internal FTL may be
mid-program when Vdd collapses, corrupting the in-flight sector *and* possibly the
card's own mapping structures. A VBAT brown-out (motor current step, contact with
the lining) therefore makes retention fail without any indication.

### 3.1 Brown-out threshold, and the false-trip check the previous version skipped

Brown-out is detected on **VBAT** (specifically on the eFuse output, the VHOLD
node), not on the 5 V rail: the 5 V buck stays in regulation until its input falls
below ~5.5 V, so a 5 V monitor gives no useful warning. The previous threshold of
13.2 V (3.3 V/cell) is refuted by the section's own numbers:

```
Peak vehicle current  I_pk = (P_prop,peak 317.7 W [Sec. 01 §2.2] + P_LED_in 43.33 W)/12.8 V
                           = 28.2 A                                        [DERIVED]
  (was 28.4 A on 01's superseded 320 W; refreshed 2026-08-08, −0.8 %)
ESC share (not through the eFuse) = 320/12.8 = 25.0 A                                          [DERIVED]
Pack sag  ΔV = I_pk · Z_pack = 28.4 A × 0.030 Ω = 0.85 V                                       [DERIVED]
End-of-discharge terminal voltage = 12.8 − 0.85 = 11.95 V < 13.2 V  → false trip on every
aggressive station recovery at low state of charge.
```

Corrected: **trip at 11.4 V (2.85 V/cell) `[ASSUMED]` with a 5 ms delay
`[ASSUMED]`** (TPS3808 programmable delay range 1.25 ms–10 s `[DATASHEET]`). Margin
to the transient minimum is 11.95 − 11.4 = 0.55 V `[DERIVED]`, and the 5 ms delay
blanks a motor current step whose duration is assumed ≲2 ms. The eFuse's own
on-resistance (assumed 100 mΩ, carrying only the 3.1 A payload branch, not the ESC
current) adds 0.31 V of drop at full LED drive, which is inside that margin.

### 3.2 Hold-up energy: the node matters more than the capacitor

The previous derivation put the bank on the 5 V rail and started it at
`V1 = 5.2 V`. It sits behind an OR-ing element fed from a 5.0 V rail; a diode
cannot charge a capacitor above its source, so `V1 ≤ 5.0 V`. It also substituted
`eta_33 = 0.90` where 0.92 was declared everywhere else, and omitted converter
quiescent current although §1.3 calls that the dominant powered-idle term — and
hold-up *is* a powered-idle condition. Both are corrected, and the section's own
`E = ½C(V1² − V2²)` then shows the real lever.

```
Load during hold-up: SD 100 mA + MCU 40 mA at 3.3 V [both ASSUMED]
  P_load  = 3.3 V × 0.140 A                                        = 0.462 W   [DERIVED]
Referred to the 5 V node (1.1 V buck disabled by the supervisor):
  P_5V    = P_load/eta_33 + Iq_33·5 V = 0.462/0.92 + 0.005·5.0
          = 0.5022 + 0.0250                                        = 0.5272 W  [DERIVED]
Referred to VBAT (V_avg = (11.4+5.5)/2 = 8.45 V):
  P_bat   = P_5V/eta_1 + Iq_1·V_avg   = 0.5272/0.90 + 0.005·8.45
          = 0.5858 + 0.0423                                        = 0.6280 W  [DERIVED]
```

**Option A — bank on the 5 V node** (the previous placement, corrected):

```
V1 = 5.00 − 0.03 = 4.97 V  (ideal-diode forward drop 30 mV [ASSUMED])
V2 = 3.60 V      (3.3 V buck min input: 3.3/0.95 D_max [ASSUMED] + 0.13 V FET/DCR drop [ASSUMED])
E  = P_5V · t_hold = 0.5272 × 0.30 s                               = 0.1582 J  [DERIVED]
C  = 2E/(V1² − V2²) = 0.3163/(24.70 − 12.96) = 0.3163/11.74        = 26.9 mF   [DERIVED]
```

(The previously printed 21.9 mF is 19 % low: 17 % from the impossible `V1 = 5.2 V`,
the rest from the `eta` substitution and the omitted `Iq`.)

**Option B — bank on VBAT, behind the eFuse's reverse-blocking FETs** (adopted):

```
V1 = 11.4 V  (= the supervisor trip point; the bank is charged to whatever VHOLD is)
V2 =  5.5 V  (front-end buck min input: 5.0/0.95 [ASSUMED] + 0.24 V drop [ASSUMED])
E  = P_bat · t_hold = 0.6280 × 0.30 s                              = 0.1884 J  [DERIVED]
C  = 2E/(V1² − V2²) = 0.3768/(129.96 − 30.25) = 0.3768/99.71       = 3.78 mF   [DERIVED]
```

**Option B needs 7.1× less capacitance for 19 % more stored energy**, because
`V1² − V2²` rises from 11.74 V² to 99.71 V². The usable *window* is the cheap
lever — but not by stretching `V1` above the rail that charges it, which is
impossible without a boost stage that does not exist in this power tree. The lever
is choosing **which node** to hold up. That is the corrected form of the previous
"the voltage window is the cheaper lever" claim.

### 3.3 ESR, mass, and why the recommended EDLC was wrong

The previous version recommended "an EDLC (~0.1 F, 5.5 V class, order 1 g)" without
ever writing down an ESR. The requirement:

```
Option A hold-up current  I = P_5V/V, from 0.5272/4.97 = 0.106 A to 0.5272/3.60 = 0.146 A  [DERIVED]
Allow 0.10 V of the 1.37 V window to ESR [ASSUMED]  →  ESR ≤ 0.10/0.146 = 0.685 Ω          [DERIVED]
```

A 0.1 F, 5.5 V-class coin EDLC — the family that gives the ~1 g mass — is specified
at ESR of order 30–100 Ω `[ASSUMED, the published range for that form factor]`,
which at 0.146 A drops 4.4–14.6 V. It cannot source the load at all. The 1 g mass
claim and the current requirement were in direct contradiction.

```
Option B hold-up current  I = P_bat/V, from 0.628/11.4 = 0.055 A to 0.628/5.5 = 0.114 A     [DERIVED]
Realisation: 4 × 1000 uF / 25 V aluminium polymer = 4.0 mF, ESR ~15 mΩ each [ASSUMED]
             → ESR_total = 3.75 mΩ, drop = 0.114 A × 0.00375 Ω = 0.43 mV                    [DERIVED]
Mass: 4 × ~2 g [ASSUMED]                                                                    = 8 g
```

Option A in electrolytics: 26.9 mF needs **six** 4700 µF cans (28.2 mF), not the
"roughly four" previously stated — four is 18.8 mF, 30 % short. At 8–15 g each
`[ASSUMED]` that is **48–90 g**, not "order 20 g". Using Sec. 01's mass sensitivity
(−17.8 % endurance for +150 g → −0.119 %/g linearised `[DERIVED]`; refreshed
2026-08-08 from 01's current §5 table, which gives 425.7 s at m = 1.05 kg —
the earlier −17.4 % came from a superseded revision), 60 g of
electrolytic costs ~7.1 % of endurance; the 8 g polymer bank costs ~1.0 %. The mass
argument against Option A is stronger than previously stated, and it now rests on a
capacitance that reproduces.

### 3.4 Sensitivity

`t_hold = 0.30 s` remains the weakest input: it is an assumption about a card whose
FTL behaviour is not public. Perturbing Option B:

| Assumption | Perturbation | `C` | Δ |
|---|---|---|---|
| `t_hold` | 0.50 / 0.15 s | 6.30 / 1.89 mF | +67 % / −50 % |
| `eta_33` | 0.85 | 4.06 mF | +7.3 % |
| 1.1 V buck **not** shed (+5 mA at 5 V) | — | 3.95 mF | +4.4 % |
| Brown-out trip `V1` | 12.0 V | 3.31 mF | −12.3 % |
| Front-end buck min input `V2` | 6.0 V | 4.01 mF | +6.1 % |

No single assumption moves Option B by more than 67 %, and the worst case (6.3 mF,
~13 g) is still airframe-acceptable. The same +67 % applied to Option A gives
45 mF — ten electrolytic cans. Robustness to the least defensible assumption is
itself a reason to hold up VBAT rather than the 5 V node. Pinning `t_hold` for a
specific card would be the first bench task if this were ever built.

Hold-up hardware alone does not make retention checkable. It must be paired with
per-record CRC, a **monotonic sequence number**, and write-then-atomic-rename, so a
gap is detectable after the fact. Without that, "complete retention" is an
assertion rather than a falsifiable claim.

---

## 4. Illumination circuit is part of the quality gate

### 4.1 The clipped-pixel budget

Eq. (1) takes the cube root of the product of a normalised Laplacian-variance term
L, a normalised RMS-contrast term C, and (1 − `f_clip`), and compares it to
`q_min = 0.98`. Invert the threshold `[DERIVED]`:

```
q^3 = 0.98^3 = 0.941192
If L = C = 1 exactly:  f_clip <= 1 − 0.941192          = 0.05881  (5.88 % of pixels)
If L = C = 0.99:       f_clip <= 1 − 0.941192/0.9801   = 0.03970  (3.97 %)
```

A 1 % shortfall in each of the other two factors cuts the clipped-pixel budget by
**32.5 %** `[DERIVED]`. The illumination circuit owns that budget almost entirely.

### 4.2 Constant current — and the dropout derivation that was previously missing

`V_in,min = V_string + I_LED·(R_DS(on) + R_sense + R_L) + V_harness`

```
Typical, 25 °C:  9.75 + 1.00·(0.290 + 0.210 + 0.060) + 0.032 = 10.34 V   [DERIVED]
Worst case:      9.75 + 1.00·(0.600 + 0.210 + 0.060) + 0.032 = 10.65 V   [DERIVED]
```

`R_DS(on)` = 290 mΩ typ / 600 mΩ max at T_J = 150 °C `[DATASHEET]`; `R_sense` from
§1.4; inductor DCR 60 mΩ `[ASSUMED]`; harness drop 32 mV from §8.5 `[DERIVED]`.
Margin to the 11.4 V brown-out trip is **0.75 V** `[DERIVED]`, so LED current holds
constant over the entire usable pack range and collapses only after the supervisor
has already fired. Duty cycle at the bottom of the pack is
`D = 10.65/11.4 = 0.93 [DERIVED]`, which the part supports: TI states that a 0.1 µF
bootstrap capacitor maintains FET on-state for ~5 ms, "allow[ing] conversion
duty-cycles of >> 99 %" `[DATASHEET]`, so the constraint here is resistive, not a
bootstrap-refresh limit.

The **four**-LED string the previous version specified needs
`13.00 + 0.870 + 0.032 = 13.90 V [DERIVED]` and would drop out at roughly 3.48 V per
cell — i.e. LED current, and therefore `f_clip`, would drift with state of charge
from about 60 % SoC downward, which is precisely the behaviour the same paragraph
attributed to a resistor-ballasted string. Three in series removes the failure; the
claim is now supported by its own assumed `Vf` and pack range rather than
contradicted by them.

### 4.3 Dimming: what the driver can and cannot do at 20 kHz

The headline "1000:1 PWM dimming" and a 20 kHz PWM rate cannot be used together,
and the datasheet says why. TI gives the PWM-to-gate plus switch-node slew delay as
≈200 ns total `[DATASHEET]`, so the minimum achievable PWM duty is
`200 ns / T_PWM`:

```
1000:1 requires min duty 0.1 %  →  T_PWM ≥ 200 ns/0.001 = 200 us  →  f_PWM ≤ 5 kHz   [DERIVED]
At f_PWM = 20 kHz (T = 50 us):  min duty = 200 ns/50 us = 0.4 %   →  250:1            [DERIVED]
```

TI's own stated "standard PWM frequency range" for this part is 100 Hz to 2 kHz
`[DATASHEET]`. The design therefore uses **analogue** dimming (200:1 `[DATASHEET]`,
via `IADJ`) for the range compensation of §4.5 and for the ±6.4 % head trim of
§1.4, and uses PWM only as the strobe envelope — one pulse per frame, not a dimming
carrier. The 100 µs strobe lead `[ASSUMED]` is then unambiguous: it is a settling
time for the analogue current loop, not a fraction of a dimming period.

### 4.4 If PWM dimming *were* used inside the exposure

Retained because it sets the boundary of the design choice above. With
`N = f_PWM · t_exp` dimming periods inside one exposure and the exposure window at
arbitrary phase, the on-time inside the window varies by at most one period's worth
of on-time `[DERIVED]`:

```
|Δt_on| ≤ min(D, 1−D)·T_PWM
eps = |Δt_on| / (D·t_exp) ≤ min(D,1−D)/(D·N) ≤ 1/N        since min(D,1−D)/D ≤ 1
f_PWM = 1 kHz,  t_exp = 5 ms:  N =   5,  eps ≤ 20 %       [DERIVED]
f_PWM = 20 kHz, t_exp = 5 ms:  N = 100,  eps ≤  1 %       [DERIVED]
```

**How `eps` reaches Eq. (1) — the step the previous version asserted.** A uniform
frame-luminance scale of (1 + eps) scales both σ and µ, so the RMS-contrast term
σ/µ is invariant to first order, and a Laplacian variance normalised by frame
energy is likewise invariant. `eps` acts through **`f_clip` only**: it shifts the
clipping boundary by `eps` of full scale. With an assumed near-saturation histogram
density `ρ = 0.05 % of pixels per 1 % of full scale [ASSUMED, range 0.005–0.5 %]`:

```
Δf_clip = ρ · (eps in %)
eps = 20 %:  Δf_clip = 1.00 % of pixels = 25.2 % of the 3.97 % budget    [DERIVED]
eps =  1 %:  Δf_clip = 0.05 % of pixels =  1.3 % of the budget           [DERIVED]
```

So `f_PWM ≥ 20 kHz` is a **derived design target conditional on ρ**, not a hard
requirement imposed by Eq. (1) — and at ρ = 0.005 % even 1 kHz would be tolerable,
while at ρ = 0.5 % 20 kHz would not be enough. Since §4.3 shows 20 kHz costs the
dimming range, the design avoids the trade entirely by not PWM-dimming inside the
exposure. §6 shows that intra-pulse thermal droop is a **larger** luminance term
than `eps` anyway.

### 4.5 Range dominates `f_clip`

In a 1.5–3.0 m conduit `[ASSUMED, the reference concept]` the lining sits between
0.3 m (vehicle flown off-axis in the small duct, limited by the 250 mm airframe plus
guard `[ASSUMED]`) and 1.5 m (on-axis in the large duct `[DERIVED]`, = radius).
Inverse-square gives

```
(1.5/0.3)² = 25×  illuminance swing                                      [DERIVED]
```

At fixed exposure and gain that alone saturates close-range frames and manufactures
a rejection — which triggers a re-observation that does not fix the illumination.
The 200:1 analogue dimming range `[DATASHEET]` covers 25×, but the point stands:
**`f_clip` is partly a lighting control error, not an independent quality measure**,
and closing that loop from the ToF range measurement is a firmware requirement the
paper does not state.

### 4.6 Global vs rolling shutter, on one power basis

A rolling-shutter sensor must keep the LED on for the whole row-scan plus exposure:

```
t_readout = 720 rows × 39 us/row [both ASSUMED]                = 28.1 ms  [DERIVED]
D_rs = (t_exp + t_readout)·f_frame = (0.005 + 0.028)·30        = 0.99     [DERIVED]
P_rs = D_rs·P_LED_in + N_drv·Icq·V_bat = 0.99·43.33 + 0.0888   = 42.99 W  [DERIVED]
P_gs (from §1.5)                                               =  6.589 W [DERIVED]
Ratio = 42.99 / 6.589                                          = 6.52×    [DERIVED]
```

Both sides now use `P_LED_in` (battery-referred). The previous version divided a
number built from `P_LED_out` by one built from `P_LED_in` and then quoted the duty
ratio 66/10 = 6.6 as if it were the power ratio. The duty ratio here is
0.99/0.15 = 6.60 and the power ratio is 6.52; they differ by 1.2 % because the
driver quiescent term does not scale with duty. Global shutter is worth 36.4 W of
average LED input — the single largest electrical consequence of a sensor choice in
this design.

### 4.7 Specular return and cross-polarisation

Cross-polarised imaging needs a polariser on the LED **and** an orthogonal analyser
on the camera. Diffuse return from a rough lining is largely depolarised, so:

```
tau = 0.50 (polariser on unpolarised LED emission) × 0.50 (analyser on depolarised return)
    = 0.25                                                                       [DERIVED]
```

— a ~75 % loss and a **4× power penalty**, not the 2× previously assumed. The
previous "~50 % of the light" figure counted only the emitter-side polariser.

```
Cross-polarised continuous: 4 × 43.33 W                       = 173.3 W          [DERIVED]
Cross-polarised strobed:    0.15 × 173.3 + 0.0888             =  26.09 W         [DERIVED]
Vehicle: 198.6 + 26.09 + 3.033 + 0.5 = 228.22 W → t = 560.3 s = 9.34 min         [DERIVED]
vs 612.7 s strobed unpolarised                                = −8.6 % endurance [DERIVED]
```

Continuous cross-polarised illumination is 87 % of hover power and is not a
candidate. Strobed, it costs 8.6 % of endurance — affordable, but it is the second
largest single electrical decision in the section after global-vs-rolling shutter.
The alternatives are worse: accepting 975 lm of effective flux instead of 3,900 lm,
or extending `t_exp` 4× to 20 ms, which at `v = 0.6 m/s [Sec. 01]` smears

```
motion = 0.6 m/s × 0.020 s = 12.0 mm                                          [DERIVED]
at 0.3 m range, HFOV 60° [ASSUMED]: 2·0.3·tan30° = 0.346 m over 1280 px
       = 0.271 mm/px  →  12.0 mm = 44 px of smear                             [DERIVED]
```

which destroys the Laplacian term and manufactures rejections. Even the baseline
5 ms exposure smears 3.0 mm = 11.1 px at 0.3 m range `[DERIVED]`, which is itself a
q-limiting term the paper does not account for; either the vehicle slows to
≲0.15 m/s near the lining or `t_exp` falls to ~1 ms. Shortening `t_exp` at constant
photon count keeps the *average* LED power identical (5× the instantaneous flux at
1/5 the duty) but demands 5 A per head — 2.5× the TPS92515's 2 A rating
`[DATASHEET]` — so **the strobe trade is peak-current limited, not average-power
limited**.

### 4.8 Energy cost of one re-observation

All three terms referred to the pack through this section's own efficiencies:

```
LED:       P_LED_in 43.33 W                      × 5 ms  = 216.7 mJ   [DERIVED]
Inference: 1.1 V × 0.900 A = 0.990 W rail output
           → 0.990/0.85/0.90 = 1.294 W at the pack × 30 ms =  38.8 mJ  [DERIVED, 30 ms ASSUMED]
SD write:  3.3 V × 0.100 A = 0.330 W rail output
           → 0.330/0.92/0.90 = 0.399 W at the pack × 20 ms =   8.0 mJ  [DERIVED, 20 ms ASSUMED]
Total                                                      = 263.5 mJ [DERIVED]
```

(The previous total of ~84 mJ mixed a battery-referred LED term with two
rail-output terms and used the withdrawn 9.43 W single-head figure.) Against
Sec. 01's `E_reobs = 296.4 W × 4.7 s = 1,393 J [DERIVED, Sec. 01 §4]`, the electronics
are **0.019 %** `[DERIVED]` of the cost of a re-observation (0.023 % against 01's
superseded 1149 J — the conclusion is four orders of magnitude clear of the
difference either way). The loop is bounded by
flight energy, not by the payload. This is the most consequential electrical result
here, because it says the payload should be optimised for image quality, not for
milliwatts — and the two largest image-quality levers found above (global shutter,
cross-polarisation) cost 36.4 W and 19.5 W of average LED input respectively, which
is where the electrical engineering effort belongs.

---

## 5. EMI and noise coupling

### 5.1 Source and conducted chain

ESC phase currents of order 5–10 A switching with ~50 ns edges `[ASSUMED]` give
`dI/dt ≈ 2 × 10⁸ A/s [DERIVED]` (used in §5.4), plus a bus ripple of ~3 A p-p
`[ASSUMED, range 1–6 A]` at the 8–24 kHz PWM rate `[ASSUMED]`. Into an assumed
30 mΩ pack + wiring impedance that is `3.0 A × 0.030 Ω =` **90 mV p-p on VBAT**
`[DERIVED]`.

Propagation `[DERIVED]`, using assumed line rejection of 20 dB per buck at 24 kHz
and 50 dB LDO PSRR at 24 kHz `[both ASSUMED]`, with the sensor assumed 10-bit over
1.0 V full scale `[ASSUMED]` so 1 LSB = 0.977 mV `[DERIVED]`:

```
VBAT 90 mV → 5 V rail 9.0 mV → 3.3 V rail 0.90 mV → 1.8 V (LDO) 2.85 uV
  Without the LDO (sensor fed from the 3.3 V buck): 0.90 mV = 0.92 LSB p-p
  With the LDO:                                     2.85 uV = 0.0029 LSB p-p
Degraded case, 10 dB per buck applied to BOTH cascaded stages:
  90 mV / 10^0.5 / 10^0.5 = 9.0 mV = 9.2 LSB p-p without the LDO             [DERIVED]
  9.0 mV / 10^2.5 = 28.5 uV = 0.029 LSB p-p with the LDO                     [DERIVED]
```

The previous version quoted 2.8 mV / 2.9 LSB for this case, which is what you get
if exactly one of the two stages degrades and the other is held at 20 dB — an
understatement of 3.2× relative to the generic statement it was attached to.

### 5.2 Spatial form of the disturbance

The conducted ripple appears as **horizontal banding**, and its spatial period is
set by aliasing against the row rate, not by the ripple frequency:

```
Row time 39 us [ASSUMED, §4.6] → f_row = 25.6 kHz                          [DERIVED]
Ripple at 24 kHz → 24/25.6 = 0.9375 cycle/row, aliases to 0.0625 cycle/row [DERIVED]
Band period p = 16 rows                                                    [DERIVED]
```

### 5.3 Does supply banding actually raise `q`? — the calculation the previous version owed

The previous version asserted, in bold and untagged, that Eq. (1) reads banding as
texture and contrast so ESC noise can raise `q`. The direction is right; the
magnitude was never computed, and it is computable on paper — no hardware and no
firmware are needed. Model the band as `b(i) = a·sin(2πi/p)`, additive and
uncorrelated with the scene, `a` = peak amplitude in LSB:

```
Contrast:  σ_x² = σ_s² + a²/2  (µ unchanged, zero-mean band)
           ΔC/C = sqrt(1 + a²/(2σ_s²)) − 1 ≈ a²/(4σ_s²)                        [DERIVED]
Laplacian: 4-neighbour kernel response to a row-band of period p is
           |H| = 4·sin²(π/p) = 4·sin²(π/16) = 0.1522                           [DERIVED]
           ΔL/L = (a²/2)·|H|² / (κ·σ_s²),  κ = 2 [ASSUMED, range 0.5–8]        [DERIVED]
Gate:      Δq/q = (1/3)(ΔL/L + ΔC/C)   since q = (L·C·(1−f_clip))^(1/3)        [DERIVED]
```

With scene contrast `σ_s [ASSUMED]` and `a` = half the p-p rail ripple from §5.1:

| Case | rail ripple p-p | `a` (LSB) | `σ_s` | ΔC/C | ΔL/L | **Δq/q** |
|---|---|---|---|---|---|---|
| Baseline, no LDO | 0.90 mV | 0.461 | 25 LSB `[ASSUMED]` | 8.5e−5 | 2.0e−6 | **0.0029 %** |
| Degraded bucks, no LDO | 9.0 mV | 4.61 | 25 LSB | 8.5e−3 | 2.0e−4 | **0.29 %** |
| Degraded bucks, no LDO, **low-contrast frame** | 9.0 mV | 4.61 | 8 LSB `[ASSUMED]` | 8.3e−2 | 1.9e−3 | **2.8 %** |
| Degraded bucks, **with LDO** | 28.5 µV | 0.0146 | 8 LSB | 8.3e−7 | — | **2.8e−5 %** |

Solving for the amplitude that moves `q` by the 1 % that §4.1 shows costs a third
of the clipping budget, on a low-contrast frame:

```
(1/3)·a²/(4σ_s²) = 0.01,  σ_s = 8 LSB  →  a² = 7.68  →  a = 2.77 LSB = 2.71 mV peak
                                                        = 5.4 mV p-p on the sensor rail   [DERIVED]
```

So: at mid contrast the mechanism is 340× below mattering; at the assumed
low-contrast condition with degraded buck rejection and no LDO it is 2.8×
**above** it. **The false-pass mechanism is real but it only bites on low-contrast
frames — which are exactly the frames sitting near the gate threshold.** That is
the quantitative justification for the LDO, and it is why the 0.375 W the LDO burns
(`= (3.3 − 1.8) V × 0.25 A [DERIVED]`) is worth it: referred to the pack that
0.375 W costs `0.375/0.92/0.90 = 0.453 W [DERIVED]`, i.e. **14.9 %** of the 3.033 W
avionics budget — not the 11.9 % previously quoted, which compared a 3.3 V-node
dissipation against a battery-referred budget. On the strobed vehicle total it is
0.22 % of endurance.

**This is a paper calculation about an unimplemented gate.** `σ_s`, `κ` and the
banding model are assumed. It is falsifiable today without hardware: inject a
synthetic 16-row sinusoid of known amplitude into the existing offline 227×227
corpus and recompute `q`. That test would settle `σ_s` and `κ` together and is the
cheapest open item in this document.

### 5.4 Mitigations, ranked by computed effect at the sensor

Each entry states the disturbance it removes, so the ranking is checkable.

1. **Star ground at the pack negative terminal** — hover ESC return current
   13.4 A `[DERIVED, 198.6/14.8]` through a shared ground-plane segment of 2 mΩ
   `[ASSUMED]` shifts the sensor's analogue reference by `13.4 × 0.002 = 27 mV`
   `[DERIVED]` = **27 LSB**. Removing the shared return removes all of it. Largest
   single lever.
2. **Separate rails** — the core's 900→300 mA inference step reflects to the 5 V
   node as `0.6 A × 1.1/(5 × 0.85) = 0.155 A [DERIVED]`; on a *shared* 3.3 V output
   node with 20 mΩ output impedance `[ASSUMED]` the raw step is
   `0.6 × 0.020 = 12 mV = 12 LSB [DERIVED]`. Regulating the sensor separately
   attenuates it by the 3.3 V buck (20 dB) and the LDO (50 dB) to ~1.5 µV
   `[DERIVED]`.
3. **The 1.8 V LDO** — 0.90 mV → 2.85 µV (baseline) or 9.0 mV → 28.5 µV
   (degraded), i.e. 0.92 LSB → 0.003 LSB. Cost 0.453 W at the pack (§5.3).
4. **Layout separation of the LED switching loop** — LED switch current step 1.0 A
   in ~20 ns `[ASSUMED]` gives `dI/dt = 5 × 10⁷ A/s [DERIVED]`; at ≥15 mm
   `[ASSUMED]` from the CSI-2 pairs across a ground plane, mutual inductance
   `M ≈ 1 nH [ASSUMED, range 0.1–3 nH]` induces `M·dI/dt = 50 mV` on a
   single-ended net `[DERIVED]`, or 0.5 mV differentially assuming 100:1 pair
   field cancellation `[ASSUMED]` — 0.7 % of the ±70 mV D-PHY HS threshold
   `[ASSUMED]`. It is the worst aggressor after the ESCs precisely because it is
   *synchronised with the exposure*: its noise correlates with the frame and will
   not average out.
5. **CSI-2 over DVP** — the ESC `dI/dt = 2 × 10⁸ A/s` with the same `M = 1 nH`
   induces `0.20 V [DERIVED]` on a single-ended net, which is 32 % of the noise
   margin of a 1.8 V CMOS input `[ASSUMED 0.63 V]` on each of 11 DVP nets; the
   same coupling on a differential pair is `2.0 mV [DERIVED]` = 2.9 % of the D-PHY
   threshold. Two pairs instead of eleven single-ended nets is a ~100× improvement
   per net and an 11× reduction in aggressor count.
6. **Ferrite beads** (~600 Ω at 100 MHz `[ASSUMED]`) plus 10 µF + 100 nF local
   decoupling on the IMU 3.3 V and 1.8 V sensor feeds. With the bypass network's
   100 MHz impedance ~0.63 Ω `[ASSUMED, ESR 5 mΩ + ESL 1 nH]` this is a −60 dB
   divider `[DERIVED]` — **but only above ~1 MHz**; a ferrite is ~0 Ω at 24 kHz and
   does nothing for the conducted path of §5.1. Ranked last for that reason.
   TPS62913-class parts are specified for a second-stage ferrite L-C filter,
   <10 µVRMS `[DATASHEET]`.

### 5.5 Sensitivity

After `t_hold`, the rejection figures are the least defensible assumptions here. A
real buck's line rejection at 24 kHz depends on its compensation and could
plausibly be 10 dB rather than 20 dB; applied to **both** cascaded stages, as the
statement requires, that is 9.0 mV = 9.2 LSB on an unregulated sensor rail, which
§5.3 shows is 2.8× past the 1 % `q` shift on a low-contrast frame — and which
strengthens rather than weakens the case for the LDO. The `M = 1 nH` coupling
assumption in items 4–5 spans a factor of 30 (0.1–3 nH); at the low end the DVP
figure falls to 20 mV (3 % of margin) and item 5's ranking is wrong. Nothing above
has been checked on hardware.

---

## 6. Thermal

The previous version derived a 0.375 W LDO loss and a 39 W LED array without a
single junction temperature. Ambient inside a conduit head is assumed 45 °C
`[ASSUMED, range 20–55 °C]`; all thermal resistances are `[ASSUMED]` because no
package has been selected.

| Element | Dissipation | θ (K/W) | Rise (K) | T_J / T_case (°C) |
|---|---|---|---|---|
| 1.8 V LDO | 0.375 W `[DERIVED]` | 120 (SOT-23-5) | 45.0 | 90.0 — rejected |
| 1.8 V LDO | 0.375 W | 60 (DFN + 100 mm² Cu) | 22.5 | **67.5 — adopted** |
| Front-end buck | 2.844 − 2.560 = 0.284 W `[DERIVED]` | 45 | 12.8 | 57.8 |
| TPS62913 | 1.611 − 1.482 = 0.129 W `[DERIVED]` | 45 | 5.8 | 50.8 |
| TPS92515 (per driver, strobed) | `I²·R_DS(on)·D·D_gs` = 1.0·0.290·0.659·0.15 + Icq = 0.051 W `[DERIVED]` | 50 | 2.6 | 47.6 |
| **LED die, strobed 15 %** | 3.25 W × (1 − 0.30 radiant eff. `[ASSUMED]`) × 0.15 = 0.341 W `[DERIVED]` | 36 (J→ambient, 3 per head sharing a 12 K/W sink) | 12.3 | **57.3** |
| **LED die, continuous** | 2.275 W `[DERIVED]` | 36 | 81.9 | **126.9 — untenable** |

Two results the endurance argument of §1.5 does not capture:

1. **Continuous illumination is thermally impossible, not merely expensive.** At
   127 °C junction the 100 lm/W in-situ efficacy Sec. 01 assumes — already derated
   from an 85 °C bin condition `[DATASHEET via Sec. 01]` — does not hold, so the
   continuous case would deliver less than 3,900 lm while drawing 43.33 W. Strobing
   is a thermal requirement before it is an energy optimisation.
2. **Intra-pulse droop is a larger luminance term than PWM jitter.** With a
   junction-to-board transient impedance `Zθ(5 ms) ≈ 6 K/W [ASSUMED]`, the die
   heats by `2.275 W × 6 = 13.7 K [DERIVED]` *during* the exposure; at an assumed
   efficacy coefficient of −0.2 %/K `[ASSUMED]` that is **2.7 % flux droop across
   one exposure** `[DERIVED]`, against the ≤1 % that §4.4 spends a 20 kHz PWM
   requirement to achieve. Through §4.4's `ρ`, 2.7 % costs
   `0.05 % × 2.7 = 0.135 %` of pixels = 3.4 % of the 3.97 % clipping budget
   `[DERIVED]`. The LED thermal path, not the dimming carrier, is the dominant
   luminance-stability term.

---

## 7. Protection and fault coverage

| Hazard | Element | Setting | Tag |
|---|---|---|---|
| Overcurrent, payload branch | TPS2663-class eFuse, adjustable 0.6–6 A | `I_lim` = 5.0 A vs 3.62 A worst-case continuous (LED 3.385 A at 12.8 V + avionics 0.237 A) → 38 % headroom | limit range `[DATASHEET]`, setting `[ASSUMED]`, current `[DERIVED]` |
| Inrush | same, dV/dt pin | 168 V/s → 0.84 A, 100 ms ramp (§1.6) | `[DERIVED]` |
| Overvoltage (regen from decelerating ESCs) | eFuse OVP cut-off + TVS | cut-off 18 V; TVS 18 V stand-off class | `[ASSUMED]` |
| Reverse polarity | eFuse reverse-current blocking with external N-FET | — | `[DATASHEET]` |
| Brown-out | TPS3808 | 11.4 V, 5 ms delay; false-trip margin 0.55 V (§3.1) | thresholds `[ASSUMED]`, margin `[DERIVED]` |
| Rail collapse mid-write | 4.0 mF hold-up on VHOLD | 0.30 s at 0.628 W (§3.2) | `[DERIVED]` |
| ESD on external connectors | TVS array on microSD, radio, ToF I2C | ±8 kV contact class | `[ASSUMED]` |
| Cell imbalance / over-discharge | **Not covered.** Assumed delegated to the pack's own BMS | — | `[ASSUMED]` |
| Motor/ESC faults | **Not covered.** ESCs are deliberately outside the eFuse | — | — |

The gap worth naming: the ESC branch is unprotected by design (standard multirotor
practice, and a 25 A eFuse would cost mass), so every conducted-EMI and brown-out
argument in §3 and §5 depends on the pack impedance assumption `Z_pack = 30 mΩ`
with no series element to bound it. If `Z_pack` is 60 mΩ at low state of charge —
entirely plausible for a cold, aged 3 Ah pack — the §3.1 sag doubles to 1.70 V and
the terminal voltage reaches 11.10 V, **below** the 11.4 V trip. The brown-out
threshold would then need to fall to ~10.8 V, which pushes `V1` down and raises the
hold-up capacitance to `C = 0.3768/(116.6 − 30.25) = 4.36 mF [DERIVED]`, +15 %.
That chain — pack impedance → brown-out threshold → hold-up capacitance → mass — is
the tightest unexamined coupling in the electrical design.

---

## 8. Schematic-level detail

The filename promises schematics; previously there were none. These are
schematic-level, not layout-ready: no part has a footprint, and the two unselected
bucks and the sensor are placeholders (§1.2).

### 8.1 Protected front end, hold-up and supervisor

```
  PACK 4S  o------+-------------------------------------> ESC bus (4x ESC, direct, unfused by design)
  12.8-16.8 V     |                                        25.0 A peak [DERIVED]
                  |
                  +--[ D1  TVS, 18 V stand-off class ]--o GND        [ASSUMED]
                  |
                  |     U1  eFuse, TPS2663-class
                  +---> IN                     OUT >----+----o VHOLD (11.4 - 16.8 V)
                        ILIM  -- R_ILIM -> 5.0 A        |
                        OVP   -- divider -> 18 V        |
                        dVdT  -- C_dVdT -> 168 V/s      |
                        GND                             |
                                                        |
      C_HOLD  4 x 1000 uF / 25 V polymer  ---------------+   3.78 mF required [DERIVED]
      (ESR 3.75 mOhm total [ASSUMED], drop 0.43 mV [DERIVED])
                                                        |
      U7  TPS3808  IN >--- divider (11.4 V trip) --------+
                   CT >--- C_delay -> 5 ms
                   nRESET >------------------------------------> nBROWNOUT (MCU external IRQ)
                                                        |
                                                        +----> U2 front-end buck  VHOLD -> 5.0 V
                                                        |
                                                        +----> U3..U6  4x TPS92515 LED driver
```

The eFuse's back-to-back FETs are the OR-ing element: they block reverse current
`[DATASHEET]`, so `C_HOLD` cannot back-feed the pack or the ESC bus, and no
separate ideal-diode controller is required. This is why the 30 mV ideal-diode drop
of Option A (§3.2) does not appear in Option B.

### 8.2 One LED head (×4)

Pin numbers and functions read from the TPS92515 datasheet pin table `[DATASHEET]`.

```
  VHOLD o---+---[ C_in 220 uF elec. + 2 x 4.7 uF X7R ]---o GND     [ASSUMED]
            |
            +---[ R_sense 0.21 ohm ]---+------o (8) VIN   <- VIN is also sense positive
            |                          |
            |                          +------o (7) CSN   <- sense negative
            |                                 
            +--------------------------------o (6) DRN    <- internal FET drain, tied to CSN node
                                              (5) SW  ----[ L1 33 uH, DCR 60 mOhm ]----+--> LED+
                                              (4) BOOT --[ 0.1 uF ]-- SW               |
                                                        + diode from VCC               |
                                              (2) VCC  --[ 2.2 uF ]-- GND              |
                                              (1) COFF --[ R_off from VOUT, C_off ]    |
                                             (10) IADJ <--- per-head trim DAC          |
                                                          (200:1 analogue [DATASHEET]) |
                                              (9) PWM  <--- STROBE_EN                  |
                                              (3) GND                                  |
                                                                                       |
     D3 freewheel Schottky, 30 V / 2 A [ASSUMED]  o-----------------------------------+
                                                                                       |
     LED string: 3 x white, Vf 3.25 V @ 1.00 A [ASSUMED], V_string = 9.75 V [DERIVED] -+--> LED- o GND

  R_sense = VCST / I_peak = 0.240 V / 1.143 A = 0.21 ohm  [DERIVED, VCST typ DATASHEET]
  I_avg   = I_peak - dI_pp/2 = 1.143 - 0.125 = 1.018 A    [DERIVED]
```

`STROBE_EN` is the sensor's FSTROBE/XVS output advanced by 100 µs `[ASSUMED]` so
the analogue current loop has settled before the shutter opens. This net appears in
the §1.1 power tree and the §2 bus map; previously it appeared in neither.

### 8.3 PCB stackup

4 layers, 0.8 mm total `[ASSUMED]` — chosen for mass, not for cost.

| Layer | Copper | Use |
|---|---|---|
| L1 | 1 oz `[ASSUMED]` | CSI-2 pairs (100 Ω differential `[ASSUMED]`), sensor analogue, IMU |
| L2 | 0.5 oz | **Solid ground**, unbroken under L1's CSI-2 pairs — the reference for §5.4 item 4 |
| L3 | 0.5 oz | 5 V / 3.3 V / 1.8 V / 1.1 V power pours |
| L4 | 1 oz | VHOLD, LED switching loops, SDIO, radio — the aggressors, on the far side of L2 |

### 8.4 Critical nets

| Net | Constraint | Origin |
|---|---|---|
| CSI-2 D0/D1/CLK | 100 Ω ±10 % differential, intra-pair skew < 5 ps `[ASSUMED]`, ≥15 mm from the LED loop | §5.4 items 4–5 |
| `R_sense` Kelvin pair (VIN, CSN) | routed as a differential pair to the resistor pads; any added mΩ becomes LED current error | §1.4 (±6.4 % flux spread) |
| LED switch loop (VIN → C_in → SW → D3) | loop area minimised, entirely on L4 | §5.4 item 4 |
| STROBE_EN | ≤100 ns propagation, no series RC | §8.2 |
| VHOLD → front-end buck input | ≤10 mΩ; carries the hold-up discharge | §3.2 |
| nBROWNOUT | edge-triggered, must not pass through an I/O expander | §3.1 |
| Sensor analogue ground | single-point tie to L2 at the LDO output cap only | §5.4 item 1 |

### 8.5 Harness and wire gauge

Conductor area from the AWG definition `d = 0.127 mm × 92^((36−n)/39)` with
`ρ_Cu = 1.724 × 10⁻⁸ Ω·m` at 20 °C `[ASSUMED]`; all resistances below are
`[DERIVED]` from those two, and reproduce the standard AWG table.

| Run | Current | 2-way length | AWG | A (mm²) | R (mΩ/m) | R_loop (mΩ) | Drop | Loss |
|---|---|---|---|---|---|---|---|---|
| Pack → ESC bus | 13.4 A hover / 25.0 A peak | 0.30 m `[ASSUMED]` | 14 | 2.081 | 8.28 | 2.48 | 33 / 62 mV | 0.45 / 1.55 W |
| Pack → eFuse → VHOLD | 3.13 A | 0.10 m `[ASSUMED]` | 20 | 0.518 | 33.3 | 3.33 | 10.4 mV | 0.033 W |
| Driver → LED head (×4) | 1.00 A | 0.60 m `[ASSUMED]` | 22 | 0.325 | 53.0 | 31.8 | **31.8 mV** | 0.032 W |
| Camera FPC (CSI-2) | signal | 0.15 m `[ASSUMED]` | — | — | — | — | — | — |

The LED head drop is not cosmetic: its 31.8 mV enters the dropout budget of §4.2
directly. At AWG 24 the same run is 50.5 mΩ and 50.5 mV, which would cut the
regulation margin from 0.75 V to 0.73 V — still acceptable, but the calculation has
to be done, and the previous version did not contain it. Pack-to-ESC loss at hover
is 0.45 W = 0.23 % of `P_prop`, i.e. comparable to the entire 3.3 V rail.

### 8.6 BOM skeleton and mass

All masses `[ASSUMED]`; the point is the total, not any line.

| Item | Qty | Mass (g) |
|---|---|---|
| Front-end buck + eFuse + passives | 1 | 4 |
| TPS62913 + 1.1 V buck + LDO + passives | 1 | 3 |
| Hold-up bank, 1000 µF/25 V polymer | 4 | 8 |
| LED input bulk, 220 µF | 4 | 4 |
| TPS92515 + 33 µH inductor + sense R | 4 | 10 |
| White LED on MCPCB + optic | 12 | 30 |
| Main PCB, 60 × 40 mm, 4-layer 0.8 mm | 1 | 12 |
| Camera module + lens | 1 | 8 |
| microSD + holder, radio, IMU, 4× ToF | — | 12 |
| Harness (AWG 14/20/22) + connectors | — | 12 |
| **Total payload electronics** | | **103 g** |

That is 11.4 % of Sec. 01's 0.90 kg all-up mass `[DERIVED]`. Via 01's mass
sensitivity (−0.116 %/g linearised, §3.3) a 50 g error in this table is worth
±5.8 % of endurance — **thirty times more than the entire avionics rail budget of
§1.7**. The mass column is the load-bearing one in an electrical design for this
vehicle, which is the opposite of the usual instinct.

---

## 9. What is least defensible here

Ranked, with what would settle each:

1. **`σ_s`, the assumed scene contrast in §5.3 (25 LSB nominal, 8 LSB
   low-contrast).** The whole quantitative case for the 1.8 V LDO — and the claim
   that supply banding is a false-pass mechanism at all — scales as `σ_s⁻²`. It is
   also the one assumption here that can be settled *today*, with no hardware and
   no firmware, by injecting a synthetic 16-row band into the existing offline
   corpus and recomputing `q`.
2. **`t_hold = 0.30 s`** (§3.4) — the card's FTL behaviour is not public; ±67 % on
   the hold-up capacitance.
3. **Buck line rejection, 20 dB at 24 kHz** (§5.5) — a factor of 3.2 either way,
   and it decides whether §5.3's mechanism is 340× below mattering or 2.8× above.
4. **`ρ = 0.05 %` near-saturation histogram density** (§4.4) — spans two orders of
   magnitude and is the sole bridge from luminance stability to Eq. (1).
5. **`Z_pack = 30 mΩ`** (§7) — unbounded by any series element, and it propagates
   into the brown-out threshold and then into capacitor mass.

Nothing in this document has been built, measured or flown. The `[DATASHEET]`
values are real and cited; every arithmetic step is shown so that a reader can
recompute it and disagree with the inputs rather than with the conclusion.

---

## Sources for `[DATASHEET]` values

- **TPS62913** (Vin 3.0–17 V, 3 A, Iq 5 mA typ, 1/2.2 MHz, <20 µVRMS 1/f noise,
  <10 µVRMS ripple after ferrite bead):
  https://www.ti.com/product/TPS62913
- **TPS92515** (buck LED driver, Vin 5.5–42 V, 2 A, integrated 290 mΩ typ /
  600 mΩ max at 150 °C N-channel FET, Icq 0.85 mA typ / 1.5 mA max not switching,
  VCST 224/240/251 mV, minimum on-time 75/195/275 ns, PWM-to-gate + slew delay
  ≈200 ns, standard PWM dimming range 100 Hz–2 kHz, 1000:1 PWM / 200:1 analogue
  dimming, 0.1 µF bootstrap sustains on-state ~5 ms allowing duty ≫ 99 %, pin
  table of §8.2):
  https://www.ti.com/product/TPS92515 ·
  datasheet SLUSBZ6A: https://www.ti.com/lit/ds/symlink/tps92515.pdf
- **TPS2663** (industrial eFuse, 4.5–60 V operating / 67 V absolute max, 6 A,
  adjustable current limit 0.6–6 A ±7 %, adjustable overvoltage cut-off,
  adjustable output slew rate / soft start, reverse-polarity and reverse-current
  blocking with external N-FET):
  https://www.ti.com/product/TPS2663
- **TPS3808** (Iq 2.4 µA typ, 0.5 % threshold accuracy, programmable delay
  1.25 ms–10 s): https://www.ti.com/product/TPS3808
- **ICM-42688-P** (0.88 mA in 6-axis low-noise mode, 24 MHz SPI):
  https://invensense.tdk.com/products/motion-tracking/6-axis/icm-42688-p/
- Cross-reference for `P_prop = 198.6 W`, `E_reobs = 1,393 J`, `E_usable`, the
  4,000 lm / 100 lm·W⁻¹ illumination assumption and the mass sensitivity:
  `01_power_and_energy_budget.md` in this directory.
