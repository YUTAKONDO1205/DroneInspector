# Cyber-Physical Integration: Edge, Evidence Store, and Human Tier

**Status of every number here.** Nothing in this document was measured on hardware.
No on-board inference has ever run in this project. Verified directly in the
firmware repository, which is a **sibling repository at the absolute path
`C:\Users\PC_User\DroneInspector`** (it is *not* inside
`IEEE_ISR_SIAS_2026_Research_Package`, which is why a search of the research
package alone finds no `.cpp`):

- `src/modules/camera/camera_module.cpp:132-136` — `captureInferenceFrame()`
  returns `{}` with the comment "推論用の生画像経路はまだ未実装" (the raw-image
  inference path is not yet implemented).
- `grep -rniE "q_image|q_min|laplacian|rms_contrast|clip_frac|quality"` over
  `*.cpp *.h *.hpp *.ino` in that repository returns **zero hits**. The Eq. (1)
  gate is in no firmware.

This is a paper design study of what deployment *would* cost.

**Tag contract.** The sibling documents state a three-tag contract
(`03_control_and_reobservation_loop_design.md:3`). This document **deviates from
it deliberately** by adding two *provenance* tags, which are orthogonal to the
three value tags and never substitute for them:

| Tag | Meaning |
|---|---|
| `[ASSUMED]` | Chosen by the author. **A range is always given.** |
| `[DERIVED]` | Computed; equation shown with symbols, then substituted numbers. |
| `[DATASHEET]` | Named published part or benchmark, with URL. A standards class is not a part. |
| `[MIL]` | Read out of the Simulink/MATLAB model or its output CSVs. **Simulation, never hardware.** Path always given. |
| `[REPO]` | Read out of a source file in the firmware/training repository. **Code as written, never code that has run on a vehicle.** Path always given. |

**Unit convention** (stated once, held throughout): SI decimal prefixes for all
data volumes and rates — `kB = 10³ B`, `MB = 10⁶ B`. Memory and flash capacities
are *binary* and are written with explicit byte counts and `MiB`
(`1.5 MiB = 1,572,864 B`). Times are seconds, milliseconds, microseconds.

**Eq. (1), reproduced** so this document is self-contained (it is defined in
`02_aerodynamics_and_confined_flight.md` and `04_electrical_architecture_and_schematics.md`):

```
q = [ min(1, Var(∇²I)/V_ref) · min(1, RMS_contrast(I)/C_ref) · (1 − f_clip) ]^(1/3)
accept if q ≥ q_min = 0.98
```

with `V_ref = 10.142954`, `C_ref = 0.019228` frozen from the offline study, and
`f_clip` the fraction of pixels outside the clip thresholds `T_clip`. `δ` is the
classifier decision boundary and `margin_min` the minimum required `|s − δ|`.

---

## 1. The three tiers and what crosses each boundary

```mermaid
flowchart TD
    subgraph T1["TIER 1 — on-vehicle edge (Spresense CXD5602, [REPO])"]
        CAM["Image sensor<br/>1280x720 windowed<br/>AR0144CS class [DATASHEET]"]
        GATE["q gate, Eq. 1<br/>on 160x160 [REPO]"]
        CLS["MobileNetV2 alpha=1.00 @160x160<br/>[REPO] uav_model.py:188"]
        SUP["isr.monitorDecision<br/>-> isr.policyStep supervisor [MIL]"]
        SD["microSD evidence store<br/>0.415 MB/s [DERIVED]"]
        FIFO["bounded FIFO, IDs only<br/>Q_max = 4096 x uint64 [DERIVED]"]
        CAM --> GATE --> CLS --> SUP
        SUP -->|"write image, then record"| SD
        SD -->|"then enqueue ID"| FIFO
    end
    subgraph T2["TIER 2 — off-vehicle event store"]
        UPS["Idempotent upsert on frame_id<br/>holds chain head H_i, Sec. 7"]
        RQ["Review queue<br/>ordered by (reason, abs(s - delta))"]
        UPS --> RQ
    end
    subgraph T3["TIER 3 — human review"]
        HUM["accept / re-inspect / escalate<br/>appended as a record, Sec. 5"]
    end
    FIFO -->|"NORTHBOUND over BLE1507 NUS<br/>E_mean = 930 B/obs, 2790 B/s at lambda=3<br/>[DERIVED]"| UPS
    UPS -->|"SOUTHBOUND<br/>ACK 13 B + challenge 21 B + abort 5 B<br/>41.1 B/s = 0.54% of R_link [DERIVED]"| FIFO
    RQ --> HUM
    SD -.->|"PHYSICAL MEDIA after landing<br/>216.9 MB/sortie, never over the link<br/>[DERIVED], Sec. 5.1"| UPS
```

**Tier 1 — on-vehicle edge.** Capture → q gate → classifier →
`isr.monitorDecision` → `isr.policyStep` supervisor → local evidence store
(microSD) → bounded FIFO (`isr.queueStep`). The FIFO holds **event identifiers
only**, not payloads: `matlab/+isr/queueStep.m:47` is
`state.items(end + 1) = eventId;` with `eventId` a `uint64` `[MIL]`.

**On the ordering of store and send — stated precisely, because the earlier
version of this section overclaimed it.** Two separate artefacts are involved and
neither establishes physical durability:

- In the MIL, `matlab/+isr/policyStep.m:109` is literally
  `out.imageRetained = true;` and `:112` is `out.enqueue = true;`. These are
  **boolean field assignments in a MATLAB output struct**, in that textual order,
  inside one function. The MIL contains **no storage model, no write, no fsync
  and no microSD** `[MIL]`. Field-assignment order is not evidence of durability
  and this document does not treat it as such.
- In the firmware, `C:\Users\PC_User\DroneInspector\app\App.cpp:174-184` does
  call `saveJpeg(...)`, then `appendEventCsv(...)`, then `notifyBle(...)` in that
  order, and `storage_module.cpp:114-115` is `f.write(...)` followed by
  `f.close()` `[REPO]`. So store-before-transmit is the *sequencing the firmware
  actually expresses*. But `close()` on the Arduino `SDHCI` wrapper is not a
  verified `fsync` to media, no write is checked against a read-back, and this
  code path has never been exercised with a real inference frame (the frame is
  `{}`).

The correct statement is therefore: **store-before-send is the design intent,
present as ordering in both artefacts and as no durability guarantee in either.**
The §3 sizing result is stated below in a form that does not depend on it — the
FIFO is sized so it never overflows even under total link loss, so the question
"is the local copy really durable?" changes the *consequence* of overflow, not
the *depth* required.

**Tier 2 — off-vehicle event store.** Idempotent upsert keyed by `frame_id`;
holds the chain head (§7); emits the ACK only on *durable* commit, never on
receipt.

**Tier 3 — human review.** §5.

### 1.1 Northbound record

Fixed-layout binary record; the schema is pinned by `config_version`, so no
self-describing framing is needed.

| Field | Encoding | Bytes |
|---|---|---|
| `frame_id` | uint64 monotonic | 8 |
| `q` | float32 | 4 |
| q factors (sharpness, contrast, exposure) | 3 × float32 | 12 |
| `s` (classifier score) | float32 | 4 |
| decision reason enum | uint8 (14 values, §1.3) | 1 |
| transition enum | uint8 (9 values, §1.3) | 1 |
| `model_version` | SHA-256 truncated to 128 bit | 16 |
| `config_version` (q_min, δ, margin_min, N_max, Q_max, A_max, V_ref, C_ref, T_clip) | SHA-256 truncated to 128 bit | 16 |
| **`frame_digest`** (SHA-256 of the retained full frame, truncated to 128 bit) | **new in this revision — see §7** | **16** |
| relative pose | 3×float32 position + 4×float32 quaternion + 1×float32 covariance trace | 32 |
| timestamp | uint64 monotonic µs + uint32 session ID | 12 |
| retry counters (reobs, camera, commit) | 3 × uint8 | 3 |
| link/queue state at commit | uint8 | 1 |
| CRC-32 over the record | uint32 | 4 |
| **E_meta** | | **130** |

`E_meta = 8+4+12+4+1+1+16+16+16+32+12+3+1+4 = 130 B` `[DERIVED]`.

**Thumbnail**, sent only for rejected or positive observations. The 160 × 160
geometry is not an assumption: it is the model input pinned in firmware,
`src/core/config.h:26-27` (`INPUT_WIDTH 160`, `INPUT_HEIGHT 160`) `[REPO]`.

`E_thumb = 160 × 160 px × 1.0 bit/px ÷ 8 bit/B = 3200 B` `[DERIVED]`, where
1.0 bit/px is the grayscale JPEG rate at quality ≈ 70 `[ASSUMED]`, range
0.8–1.5 bit/px. Full package `E_full = 130 + 3200 = 3330 B` `[DERIVED]`.

**Full frame**, retained locally only. Geometry `1280 × 720 px` `[DATASHEET]`
+ `[ASSUMED]` windowing: the reference sensor is the **onsemi AR0144CS**, a
1/4-inch 1.0 MP **global-shutter** CMOS sensor with a 1280 × 800 active array,
one- or two-lane MIPI CSI-2 output, on-chip windowing, and 60 fps at full
resolution `[DATASHEET]`
(https://www.onsemi.com/products/sensors/image-sensors/ar0144cs). The 1280 × 720
figure is a **windowed readout** of that array, chosen to match
`04_electrical_architecture_and_schematics.md:97,117`, which budgets the CSI-2
link on exactly 1280 × 720 × 10 bit. The previous revision of this section used
1280 × 960, which matched no sensor and contradicted §04; that error is corrected
here and every downstream figure below is recomputed.

```
E_frame = 1280 × 720 px × 1.2 bit/px ÷ 8 bit/B = 138,240 B ≈ 138 kB   [DERIVED]
```

1.2 bit/px for colour JPEG q ≈ 85 `[ASSUMED]`, range 0.8–2.0 bit/px
(→ 92.2 kB to 230.4 kB).

**As-built contrast, disclosed.** The firmware today captures **QVGA
320 × 240 = 76,800 px** (`camera_module.cpp:22-23`,
`kStillWidth = CAM_IMGSIZE_QVGA_H // 320`) `[REPO]`. That is **12.0× fewer
pixels** than 1280 × 720 = 921,600 px `[DERIVED]`. The 1280 × 720 figure is a
proposed deployment configuration, not the current build.

### 1.2 Southbound record — specified and budgeted

The previous revision left southbound as one unbudgeted sentence. Encoding:

| Message | Fields | Bytes | Rate |
|---|---|---|---|
| `ACK(frame_id)` | msg type uint8 + frame_id uint64 + CRC-32 | **13** | one per northbound record, `λ` s⁻¹ |
| Config-version challenge | msg type uint8 + `config_version` (128 bit) + CRC-32 | **21** | 1 per 10 s `[ASSUMED]`, range 1/60 to 1/1 s⁻¹ |
| Abort / return command | msg type uint8 + CRC-32 | **5** | aperiodic, operator-initiated |

The *config-version challenge* is Tier 2 asserting the schema and threshold set it
believes the vehicle is running; the vehicle answers by echoing its own
`config_version` in the next record, and a mismatch invalidates the batch. It is
defined here because it was previously named and never defined.

Southbound rate at nominal `λ = 3.0 s⁻¹`:
`3.0 × 13 + 21/10 = 41.1 B/s` `[DERIVED]` — **0.54 % of `R_link`** (§3). The
Spresense↔radio UART is full-duplex on separate TX/RX nets
(`ble_module.cpp:29`, `Serial2.begin(115200, SERIAL_8N1)`) `[REPO]`, so
southbound does not consume northbound UART bandwidth; it consumes air-side
connection-interval slots, which at 0.54 % is not a binding term. It is now
budgeted rather than ignored.

### 1.3 The two enums, enumerated

Without these the record cannot be decoded from this document. Both lists were
read directly from source.

**Reason enum (14 values)** — every `out.reason = "…"` in
`matlab/+isr/policyStep.m` `[MIL]`, at lines 23, 28, 36, 44, 52, 67, 94, 127,
136, 138, 140, 147, 157, 162:

| Code | Reason | Code | Reason |
|---:|---|---:|---|
| 0 | `SAFE_TERMINATION_LATCHED` | 7 | `METADATA_MISSING` |
| 1 | `PLAN_COMPLETE_LATCHED` | 8 | `QUALITY_AND_MARGIN` |
| 2 | `CONFIG_INVALID` | 9 | `LOW_QUALITY` |
| 3 | `PLAN_COMPLETE` | 10 | `LOW_DECISION_MARGIN` |
| 4 | `OBSERVATION_ALREADY_CONSUMED` | 11 | `RETRY_EXHAUSTED` |
| 5 | `CAPTURE_FAIL` | 12 | `POSITIVE_CLASSIFICATION` |
| 6 | `STORAGE_FAIL` | 13 | `NEGATIVE_CLASSIFICATION` |

**Transition enum (9 values)** — `transitionToId()` in
`matlab/runSimulinkFaultCampaign.m:826-836` `[MIL]`: 1 `DUPLICATE_IGNORED`,
2 `CAPTURE_RETRY`, 3 `SAFE_CAPTURE`, 4 `STORAGE_RETRY`, 5 `SAFE_STORAGE`,
6 `REOBSERVE`, 7 `ESCALATE`, 8 `ACCEPT_POSITIVE`, 9 `ACCEPT_NEGATIVE` (0 = NONE).

---

## 2. Intermittent connectivity: store-and-forward semantics

Three properties are implemented in `matlab/+isr/queueStep.m` `[MIL]`:

- **Refuse-at-full, never overwrite.** `queueStep.m:46-63`: at
  `numel(state.items) >= cfg.QMax` the code increments `overflowCount`, sets
  `out.overflow`, and evicts nothing. Fault `queue_overflow` produced **8,280
  overflows with 9,240/9,240 = 100 % image and 100 % complete retention** `[MIL]`
  (`matlab/results/fault_summary.csv`, row `delta_050,queue_overflow`).
  **Two caveats that the previous revision omitted here, both material to the
  argument this bullet is making:**
  1. That campaign ran at a **lowered bound, `Q_max` 16 → 8** —
     `runSimulinkFaultCampaign.m:223`, `if fault=="queue_overflow", queueMax=8; end`
     `[MIL]` — with a permanently bad link (`pGB=1.0, pBG=0.0`, `:227-228`).
  2. **The 100 % retention figure is a property of the injected stimulus, not a
     result.** `runSimulinkFaultCampaign.m:284-296` sets
     `obsValid=true; storageOk=true; metadataOk=true` and the `switch fault`
     block perturbs **none of them** for `queue_overflow`; only `linkAvailable`
     is forced false (`:318-320`) `[MIL]`. Retention *cannot* fall in that
     campaign. It confirms that overflow does not itself destroy a record in the
     model; it is not evidence that evidence survives overflow in the field.
- **ACK-over-timeout priority.** `queueStep.m:26-42`: an ACK in the same step
  wins over a coincident timeout and sets `timeoutIgnoredByAck`; **843
  ACK/timeout coincidences** were exercised at δ=0.5 `[MIL]`
  (`matlab/results/fault_summary.csv`, sum of `ack_timeout_coincidences` over the
  five `delta_050` rows: 82+78+401+282+0). Enqueue runs *after* dequeue
  (`queueStep.m:44-47`), so an ACK frees a slot within the same step. After
  `A_max = 3` failed retries (`queueStep.m:76`, `cfg.AMax = uint16(3)`) `[MIL]`
  the transition is `TIMEOUT_RETAIN` — retain, not drop.
- **Idempotent replay keyed by ID.** `policyStep.m:50-54` rejects any observation
  with `obs.id <= state.lastConsumedId` *before* any counter, audit record, or
  enqueue request fires. With a duplicate injected every 25th step the campaign
  logged **1,080 `DUPLICATE_IGNORED` transitions at δ=0.5, with 0
  `duplicate_tuple_mismatches`** `[MIL]`
  (`matlab/results/fault_summary.csv`, sums of `total_duplicates_ignored` and
  `duplicate_tuple_mismatches` over the `delta_050` rows).

**ACK timeout, in seconds.** `A_max = 3` is dimensionless in the MIL, which has
no notion of time, so it could not previously enter any timing argument. Propose
`T_ack = 1.0 s` `[ASSUMED]`, range 0.2–3.0 s. The floor is the link round trip:
two 15 ms BLE connection intervals plus host processing ≈ 80 ms `[DERIVED]`, so
0.2 s is a 2.5× margin on the floor and 3.0 s is the point at which a
head-of-line record ties up the queue head longer than a re-observation cycle
(`T_reobs` ≈ 1.5 s, `03:58`). Then head-of-line retry exhaustion completes in
`A_max · T_ack = 3 × 1.0 = 3.0 s` `[DERIVED]`. Because 3.0 s is far below the
outage durations of §3 (60–300 s), **every outage longer than a few seconds
drives the head record to `TIMEOUT_RETAIN` almost immediately and the queue then
simply accumulates** — which is precisely the regime the §3 fluid model assumes,
so `A_max` and the sizing model are now consistent rather than merely coexisting.

---

## 3. Queue survival, and what Q_max actually needs to be

### 3.1 Inputs, all reconciled against the sibling documents

**Observation rate `λ`.** The previous revision assumed `λ = 2 s⁻¹` from a bare,
untagged "0.6 m/s". It is not an independent assumption — `03` already derives
it. Take `n_obs = 1/Δ = 5 obs/m` from `03:66` (`Δ = 0.20 m` along-bore capture
stride) `[DERIVED]`, and `v ∈ [0.3, 1.0] m/s` `[ASSUMED]` (the concept envelope,
also used at `01:147`, nominal `v = 0.6 m·s⁻¹`):

```
λ = n_obs · v = (5 obs/m) × (0.6 m/s) = 3.00 s⁻¹      [DERIVED]   nominal
λ range      = 5 × [0.3, 1.0]        = [1.5, 5.0] s⁻¹ [DERIVED]
```

The nominal reproduces `03:83` exactly ("At p = 0: 5/1.67 = **3.00 rec/s**"). It
is 50 % above the value the previous revision used. `03:83` also establishes the
worst case: **"Peak FIFO pressure occurs at p = 0, not under retry storms"** —
re-observation *lowers* records per second (0.88 rec/s at p = 1), because
station-keeping burns wall-clock faster than it makes frames. So `p = 0` with the
fastest permitted cruise, `λ = 5.0 s⁻¹`, is the FIFO-sizing worst case.

**Endurance `T_flight`.** `01:153` derives
`t_hover = 1.279×10⁵ J / 244.4 W = 523 s` `[DERIVED]`. Adopt
**`T_flight = 523 s`**, range **443–650 s** from `01`'s own sensitivity table
(`01:195-200`: 431.9 s at m = 1.05 kg, 649.5 s at m = 0.75 kg). The previous
revision used an untagged, range-free 720 s — 37.7 % above the package's own
derivation — and five derived results moved by >25 % on it. Corrected here.

**Link rate `R_link`.** This is now reconstructible from a named part, because
the radio is pinned in firmware. `ble_module.cpp:9-17,29` `[REPO]`: a **CRESTEC
BLE1507** expansion board running **Nordic UART Service (NUS)** firmware, driven
from Spresense `Serial2` at `115200, SERIAL_8N1`. The BLE1507 carries an
InsightSiP **ISP1507** module, i.e. a Nordic **nRF52832** (64 MHz Cortex-M4,
512 kB flash, 64 kB RAM, Arm CryptoCell) `[DATASHEET]`
(https://crane-elec.co.jp/products/vol-24/).

```
R_uart = 115200 baud ÷ 10 bit/B  (8N1 = 1 start + 8 data + 1 stop)
       = 11,520 B/s                                          [DERIVED]
```

Air side, for comparison: Memfault's BLE throughput primer gives
**12.2 kB/s** and **100.4 kB/s** `[DATASHEET]`
(https://interrupt.memfault.com/blog/ble-throughput-primer). **Both are
*calculated*, not measured, and the previous revision misdescribed both.** I
fetched the page: 12.2 kB/s is `Data Rate = (4.956 ms / 15 ms) × 36.7 kB/s`, a
calculation for an **iPhone SE** peripheral at 185 B MTU / 15 ms connection
interval; 100.4 kB/s is `(251 bytes × 5 packets) / 12.5 ms`, i.e. **link-layer
PDU bytes with DLE**, not application bytes. Charging L2CAP (4 B) and ATT (3 B)
headers per PDU gives ≈ `244 B / 2.5 ms = 97.6 kB/s` `[DERIVED]` as an
application-level lower bound on that figure.

**The host UART, not the air interface, is the binding constraint**, and it is
the one figure here that belongs to hardware the design actually specifies:
`min(11,520 , 12,200) = 11,520 B/s`. That is why the previous revision's "halve
the favourable figure" step — which in fact halved the *less* favourable of the
two, and applied an untagged, unjustified factor of 2 — is dropped entirely.

**RF loss is modelled as availability, not as a throughput haircut.** The
previous revision applied a linear ×0.5 derate to represent a hostile metal- or
concrete-lined conduit. That is the wrong physics: RF loss in a conduit acts
through packet error rate and retransmission, which is a threshold, strongly
non-linear effect — the link works, then it does not. The correct fluid-model
surrogate is a **duty factor**: use the MIL's own Gilbert–Elliott mean link
availability, `A = 65.76 %` `[MIL]` (`matlab/results/fault_summary.csv`,
`mean_link_available_pct` on the `link_outage` rows, `pGB = 0.08`, `pBG = 0.15`):

```
R_link = R_uart · A = 11,520 B/s × 0.6576 = 7,576 B/s          [DERIVED]
```

This simultaneously repairs the previous revision's other inconsistency, which
drained at a *perfect* link rate twelve lines after quoting 65.76 % availability.
`A` is swept in §3.4.

**Thumbnail fraction** `p_thumb = 0.25` `[ASSUMED]`, range 0.10–0.50 — the share
of observations rejected or positive.

### 3.2 Offered load

```
E_mean = E_meta + p_thumb·E_thumb = 130 + 0.25 × 3200 = 930 B      [DERIVED]
         (450 B at p_thumb = 0.10 ; 1730 B at p_thumb = 0.50)
B      = λ·E_mean = 3.00 s⁻¹ × 930 B = 2790 B/s                   [DERIVED]
margin = R_link/B = 7576 / 2790 = 2.72×                           [DERIVED]
```

### 3.3 Sizing Q_max — on a constraint that genuinely binds

**Survival at the MIL's current bound.** With `Q_max = 16` `[MIL]`
(`queueStep.m:75`, `cfg.QMax = uint16(16)`) and zero drain,
`T_survive = Q_max/λ = 16 / 3.00 s⁻¹ = 5.33 s` `[DERIVED]` — reproducing `03:83`
exactly. The model shows the bound biting: under `link_outage`, mean queue
occupancy at end of trial was **15.84 of 16** with **2,094 overflows** `[MIL]`
(`matlab/results/fault_summary.csv`).

**The binding constraint.** The previous revision sized `Q_max` on
`T_out + T_drain ≤ T_flight`, which holds *only if the outage starts at t = 0*;
for an outage beginning at `t₀` the survivable duration shrinks as
`(T_flight − t₀)/(1 + ρ)`, so that constraint is an upper envelope over the single
most favourable outage timing, and calling it "binding" inverted the direction of
conservatism. The genuinely binding requirement for **queue depth** is the case
that maximises backlog: **the link never returns for the whole sortie.**

```
Q_req(λ, T_flight) = λ · T_flight                                  [DERIVED]
```

| `λ` (s⁻¹) | `T_flight` = 443 s | 523 s (nominal) | 650 s |
|---:|---:|---:|---:|
| 1.5 (v = 0.3 m/s) | 665 | 785 | 975 |
| **3.0 (v = 0.6 m/s, nominal)** | 1,329 | **1,569** | 1,950 |
| 5.0 (v = 1.0 m/s) | 2,215 | 2,615 | **3,250** |

Worst corner: `5.0 s⁻¹ × 650 s = 3,250 entries` `[DERIVED]`. **Choose
`Q_max = 4096 entries`** `[DERIVED]` — 26.0 % headroom over the worst corner of
the reconciled input ranges, and it does not fail anywhere inside them. (The
previous revision's `Q_max = 1024` cleared its own nominal by 2.3 % and was
undersized across most of its own stated λ range.)

**Memory cost, with the competing consumer included.** The previous revision
compared the FIFO against SRAM with no other consumer present, then wrote
"infeasible". The classifier's own footprint is the dominant consumer and is
readable from firmware: `classifier_module.cpp:42`,
`constexpr size_t kTensorArenaSize = 512 * 1024;` = **524,288 B** `[REPO]`.
Platform: Spresense main board, **CXD5602**, ARM Cortex-M4F × 6, max 156 MHz,
SRAM 1.5 MiB = 1,572,864 B, flash 8 MiB = 8,388,608 B `[DATASHEET]`
(https://www.sony-semicon.com/files/62/pdf/p-28_CXD5602GG_technical_manual.pdf).

| Consumer | Bytes | % of 1,572,864 B SRAM | Tag |
|---|---:|---:|---|
| TFLite-Micro tensor arena | 524,288 | 33.33 % | `[REPO]` + `[DERIVED]` |
| ID-only FIFO, `4096 × 8 B` | 32,768 | 2.08 % | `[DERIVED]` |
| **Arena + ID-only FIFO** | **557,056** | **35.42 %** | `[DERIVED]` — feasible |
| Payload FIFO, `4096 × 930 B` | 3,809,280 | 242.2 % | `[DERIVED]` |
| Arena + payload FIFO | 4,333,568 | 275.5 % | `[DERIVED]` — **infeasible** |

The verdict "infeasible" now survives the inclusion of the competing consumer:
the payload FIFO alone exceeds total SRAM by 2.4×. **The ID-only queue buys a
256× increase in `Q_max` for 32.8 kB**, and there is no memory argument for
keeping `Q_max = 16`.

Model weights live in flash, not SRAM: `crack_classifier_mobilenetv2.tflite` is
**2,508,992 B** and `models/model_data.cpp` ends with
`const unsigned int g_model_data_len = 2508992;` `[REPO]` — **29.91 % of 8 MiB
flash** `[DERIVED]`. At 2,259,265 parameters (MobileNetV2 α=1.00 feature
extractor 2,257,984 + a 1,281-parameter binary head) that is
`2,508,992 / 2,259,265 = 1.11 B/parameter` `[DERIVED]`, consistent with **8-bit
weight quantisation**; float32 would need ≥ 9.04 MB and would not fit the part
at all.

**Backlog and recovery.** For an outage of duration `T_out`, backlog is
`λ·E_mean·T_out` and drains at the surplus `R_link − B`:

```
ρ ≡ T_drain/T_out = B/(R_link − B) = 2790/(7576 − 2790) = 0.583   [DERIVED]
```

| `T_out` | Entries queued | Backlog | `T_drain` |
|---:|---:|---:|---:|
| 60 s | 180 | 167.4 kB | 35.0 s |
| 120 s | 360 | 334.8 kB | 70.0 s |
| 300 s | 900 | 837.0 kB | 174.9 s |

`T_out = 120 s` `[ASSUMED]` (vehicle behind a bend, or beyond the operator relay;
range 10–600 s). Recovery capability, stated at the correct worst case rather
than the best: the longest outage that still drains before landing is
`(T_flight − t₀)/(1 + ρ)` `[DERIVED]` = **330 s if it starts at take-off, 165 s
at mid-sortie, 33 s in the last 10 % of the sortie**. Queue depth is unaffected —
`Q_max = 4096` covers total loss regardless of `t₀` — but the *mission* claim
must be quoted at mid-sortie or worse.

**Burst term, stated because a mean-rate fluid model does not capture it.** The
table above is a deterministic fluid model with no peak-to-mean term, and
Gilbert–Elliott arrivals are bursty by construction. `N_max = 2` `[MIL]`
(`runSimulinkFaultCampaign.m:230`, `"NMax",uint16(2)`) means up to 3 frames per
re-observation family are candidates, and `03:30` establishes that *every* valid
observation enqueues, including ones later retried — so a burst can present 3
records where the mean model expects 1. The sizing above absorbs this only
because `Q_max` was set for total link loss over the whole sortie; a sizing based
on `T_out` alone would need an explicit burst allowance.

### 3.4 Sensitivity — including `λ`, which the previous revision never varied

`λ` enters `T_survive`, `B`, `ρ`, `Q_req`, the microSD rate, the hash rate and
the anchor window, and was previously held fixed while only `R_link` and
`p_thumb` were swept. Sweeping `ρ = λE_mean/(R_uart·A − λE_mean)`:

| `A` (link availability) | `R_link` | `λ` = 1.5 | `λ` = 3.0 | `λ` = 5.0 |
|---|---:|---:|---:|---:|
| 1.00 (UART ceiling, no loss) | 11,520 B/s | ρ = 0.138 | ρ = 0.320 | ρ = 0.677 |
| **0.658 (MIL Gilbert–Elliott)** | **7,576 B/s** | ρ = 0.226 | **ρ = 0.583** | ρ = 1.589 |
| 0.30 | 3,456 B/s | ρ = 0.677 | ρ = 4.189 | **UNSTABLE** |
| 0.20 | 2,304 B/s | ρ = 1.535 | **UNSTABLE** | **UNSTABLE** |

**The assumption I trust least is `A`, the link availability**, and the reason is
structural rather than numerical: stability requires `R_uart·A > λ·E_mean`, so
below `A = λE_mean/R_uart` = 0.242 at λ = 3.0 `[DERIVED]` the queue **never**
drains and `Q_max` is irrelevant — the design fails qualitatively, not by a
margin. `A` is the parameter that crosses that cliff, it is taken from a
Gilbert–Elliott model whose `pGB`/`pBG` were chosen as a stress stimulus rather
than fitted to any conduit, and it is exactly the quantity whose true behaviour
is a non-linear function of geometry, lining material and standoff. `Q_max` means
nothing until `A` is characterised in situ. Second-order: `p_thumb = 0.50` gives
`E_mean = 1730 B`, `B = 5190 B/s` at λ = 3.0, `ρ = 2.18` — still stable at
`A = 0.658`, but the drain then takes twice as long as the outage it repairs.

### 3.5 Local store

```
Ė_SD = E_frame·λ = 138,240 B × 3.00 s⁻¹ = 414,720 B/s = 0.415 MB/s   [DERIVED]
```

Named part: **SanDisk High Endurance microSDXC**, **UHS-I Speed Class 10, V30**,
i.e. a specified **minimum sustained sequential write of 30 MB/s** `[DATASHEET]`
(https://www.sandisk.com/products/memory-cards/microsd-cards/sandisk-high-endurance-uhs-i-microsd).
The previous revision cited the SD Association's Speed Class 10 *standards class*
with no manufacturer or model, which is not a part. Margin
`30 MB/s ÷ 0.415 MB/s = 72.3×` `[DERIVED]`; at the worst corner
(λ = 5.0 s⁻¹, 0.691 MB/s) it is 43.4×.

Per sortie: `0.41472 MB/s × 523 s = 216.9 MB` `[DERIVED]`; on a **32 GB card**
`[ASSUMED]` (the smallest capacity in that product line; range 32–256 GB),
`32×10⁹ / 216.9×10⁶ = 147.5 sorties` `[DERIVED]`. Metadata is negligible against
this: `130 B × 3.00 s⁻¹ × 523 s = 204.0 kB/sortie` `[DERIVED]`.

The risk is not mean rate but FTL garbage-collection stalls of order
10²–10³ ms `[ASSUMED]` (range 10–2000 ms; the card's FTL behaviour is not
published, which is why `04:171-175` also flags the hold-up window as its weakest
term), which reach the supervisor as `storageOk = false`.

---

## 4. Edge compute and latency budget — the tier-1 constraint that was missing

The previous revision specified no inference time, MAC count, quantisation scheme
or weight footprint for its own Tier 1, while deriving SHA-256 cost to three
significant figures. It also asserted a platform selectively: `α = 1.00` and a
156 MHz M4F here, against `α = 0.35` on a 400 MHz M7 at `03:47` and a
"Cortex-M55 + NPU class" module at `01:52`. Reconciled:

**Which classifier.** The project's trained model is **MobileNetV2 α = 1.00 at
160 × 160**, not α = 0.35: `uav_model.py:107` `IMG_SIZE = (160, 160)`,
`:188-192` `tf.keras.applications.MobileNetV2(input_shape=(160,160,3), include_top=False, weights="imagenet")`
with the default `alpha=1.0`, and `:359` names the layer `mobilenetv2_1.00_160`
`[REPO]`. `03:47` anchors the package's only inference latency on **α = 0.35**,
a roughly 5× smaller network. At most one of the two describes the deployed
classifier; the repository says it is α = 1.00, so `03`'s latency is optimistic
and this section corrects rather than repeats it.

**Latency, carried onto α = 1.00.** MobileNetV2 MAC counts scale with spatial
area (`01:88`, `s = (160/224)² = 0.5102`). The 224² baselines are the published
MobileNetV2 figures, **300 MMAC at α = 1.00 and 59 MMAC at α = 0.35**
`[DATASHEET]` (Sandler et al., *MobileNetV2*, Table 4,
https://arxiv.org/abs/1801.04381); the α = 1.00 value is the same one `01:89`
uses:

```
MACs(α=0.35, 160²) = 59 MMAC × 0.5102  =  30.1 MMAC                  [DERIVED]
MACs(α=1.00, 160²) = 300 MMAC × 0.5102 = 153.1 MMAC                  [DERIVED]
implied M7 rate    = 30.1 MMAC / 0.1518 s = 198.3 MMAC/s             [DERIVED]
                     (from 03:47's t_inf = 151.8 ms on STM32H747I-DISCO)
t_inf(α=1.00, M7)  = 153.1 / 198.3 = 0.772 s                         [DERIVED]
```

| Compute class | `t_inf` (α = 1.00, 160²) | Budget `1/λ` at λ = 3.0 | Verdict |
|---|---:|---:|---|
| CXD5602 M4F @ 156 MHz (naive clock scale from the M7 anchor) | ≈ 1.98 s `[DERIVED]` | 333 ms | **fails, ~6×** |
| M7 @ 400 MHz (`03:47` anchor) | 0.772 s `[DERIVED]` | 333 ms | **fails, 2.32×** |
| NPU class (`03:47`: 2.47–34.74 ms on STM32N6570-DK `[DATASHEET]`) | 15 ms `[ASSUMED]`, range 2.5–35 ms | 333 ms | passes, 22× margin |

**This is the most consequential result in the document and it is negative.** The
500 ms budget the previous revision implied, and the 333 ms budget implied by the
reconciled λ, are **not met by the platform this section otherwise pins**. The
CXD5602 is the as-built host (`[REPO]`: the firmware compiles for Spresense, uses
`SDHCI.h`, `CAM_IMGSIZE_QVGA_*` and `Serial2`), and it is used below for the
memory and hash budgets because those are the arguments it actually bears; but
the classifier at α = 1.00 requires **NPU-class acceleration**, which is what
`01:52` budgets and what `03:47` offers as its second column. The M4F figures in
§3.3 and §7 are therefore stated for the *storage-and-integrity* subsystem on the
as-built part, not as a claim that the whole perception chain runs there. There
is no WCET watchdog in any artefact (§6).

The q gate itself is cheap and not the problem: `t_q ≈ 1.9 ms` on the M7 anchor
`[DERIVED]` (`03:45`), ~0.6 % of the 333 ms budget.

---

## 5. Time and identity without GNSS

Inside a conduit the CXD5602's integrated GNSS is unusable, so wall-clock time
comes from the board oscillator. At **±20 ppm** `[ASSUMED]` (range ±10 to
±50 ppm, uncompensated crystal):

```
drift(sortie) = 20×10⁻⁶ × 523 s   = 10.46 ms                        [DERIVED]
drift(4 h shift, 14,400 s [ASSUMED], range 1–8 h)
              = 20×10⁻⁶ × 14,400 s = 288 ms                          [DERIVED]
```

**What this does and does not show — corrected.** The previous revision concluded
these figures were "inadequate to order frames". They are not, and the inference
was invalid: a ±20 ppm frequency error is a **monotone scale error on a monotone
counter**, so it cannot invert the order of two timestamps drawn from the *same*
oscillator at any drift magnitude. Drift can never make same-source frames
unorderable. Even as an absolute budget it does not bite: at λ = 3.0 s⁻¹ the
inter-observation interval is 333 ms, which is 32× the whole-sortie drift.

What the figures actually bound is **cross-source correlation**: 10.5 ms per
sortie and 288 ms per shift against an operator's log or a second clock (576 ms
for two independent ±20 ppm sources), which is adequate for log correlation and
marginal against 333 ms frame spacing.

The genuine ordering hazards are the ones §6 lists as **unmodelled**: reboot,
counter reset and session boundary — a clock *discontinuity*, not a clock *rate
error*. Ordering therefore comes from the monotonic `frame_id`, never from the
timestamp, and each record carries `(session_uuid, boot_monotonic_µs)`; one
wall-clock offset per session is recorded from the last GNSS fix at the portal.
Records from different `session_uuid`s are orderable only through that offset.

**Why `(q, s, frame_id)` must be atomic.** `policyStep.m:84-88` updates `bestQ`,
`bestScore`, `bestObsId` under the single guard `if ~state.bestValid || obs.qImage > state.bestQ`
`[MIL]`. Tracking `max(q)` and `max(s)` independently across a re-observation
burst would let the audit record report a `(q, s)` pair drawn from two *different*
frames: a decision no single observation supports. With `N_max = 2` `[MIL]`
(`matlab/runSimulinkFaultCampaign.m:230`, `"NMax",uint16(2)`) up to
3 frames are candidates per burst, so this is not hypothetical. The campaign
asserts the invariant: **`duplicate_tuple_mismatches = 0` and
`same_uid_retry_violations = 0` across all 600 trials per configuration** `[MIL]`
(`matlab/results/fault_summary.csv`, both columns sum to 0 over the five
`delta_050` rows, 120 trials each).

The same atomicity is *proposed* on the storage side: `{frame_id, q, s, reason,
versions, frame_digest, pose, t}` as one CRC-covered write, one fsync, then the
chain head — so a chain head with no matching record is diagnosable as a torn
write rather than as tampering. No artefact implements this (§6).

### 5.1 The bulk evidence path — physical media, and its procedure

216.9 MB/sortie of full frames never traverse the link. A whole sortie of link
time carries only `7576 B/s × 523 s = 3.96 MB` `[DERIVED]`, so the frame store is
**54.7× more than the link could ship even if it were dedicated to frames and
never dropped** `[DERIVED]`. The artefact a human adjudicates therefore moves by
**physical media**, which the previous revision routed off-vehicle in half a
sentence and never designed. Proposed procedure, all steps `[ASSUMED]` in timing:

1. **On landing**, the vehicle writes a session trailer: final chain head `H_N`,
   `N`, `session_uuid`, `config_version`, `model_version`, and the count of
   records whose `frame_digest` was computed. **1 s** `[ASSUMED]`, range
   0.2–5 s (one small append plus one fsync).
2. **Card retention, not card swap, is the default.** Swapping cards moves the
   custody boundary to a loose object; instead the vehicle stays docked and the
   card is read over USB mass storage while still seated. Ingest of 216.9 MB at
   an assumed 20 MB/s `[ASSUMED]` (range 10–40 MB/s) = **10.8 s** `[DERIVED]`.
3. **Verification before acceptance.** Tier 2 recomputes `H_i` over the whole
   session and compares to the head it anchored during flight (§7). Cost is the
   same SHA-256 work as §7 but on a host CPU, seconds not minutes.
4. **Custody record.** Ingest appends its own record — operator ID, time, card
   serial, verification verdict — to the same chain, so the media hop is inside
   the evidence trail rather than a gap in it.

Step 3 is the step that makes the physical hop auditable, and it is the reason
§7's chain must cover the frames rather than only the metadata.

---

## 6. The human tier

Per queued item the operator sees: the thumbnail; `q` with its three factors
(sharpness, contrast, exposure), so a rejection is attributable to a *cause* and
not just a scalar; `s`, `δ`, `|s − δ|`, `margin_min`, `q_min`; the reason enum
(§1.3); relative pose; model and config version; and the whole re-observation
family (up to `N_max + 1 = 3` frames, the selected one flagged by
`selectedObsId`). The full frame is available by `frame_id` once §5.1 step 2 has
run — not during flight.

The decision is **accept / re-inspect / escalate**, itself an appended record
referencing `frame_id`, operator ID and time — so the audit trail covers the
human step, not only the machine step. `policyStep` raises `humanReview` on
`RETRY_EXHAUSTED`, `METADATA_MISSING`, `CAPTURE_FAIL` and `STORAGE_FAIL`
(`policyStep.m:66,93,126,143`) `[MIL]`: **8,808 human-review requests over 32,031
consumed observations at δ = 0.5, i.e. 27.5 %** `[MIL]`
(`matlab/results/fault_summary.csv`, sums of `total_human_reviews` and
`total_consumed` over the five `delta_050` rows; 8808/32031 = 27.50 %). That
ratio is a property of the adversarial fault stimulus, not a prediction of field
workload — **and by the same standard, so are the retention percentages in §7's
table and in §2**, which the previous revision left uncaveated.

On the conference's Human-in-the-Loop topic, stated without overclaiming: this is
a *design* for routing machine uncertainty to a human with enough context to
adjudicate it, evaluated only in simulation. The phrases "hazard-aware design
intent" and "inspection dependability" describe **why the design is shaped this
way**; they are not properties claimed for it. No safety claim, no conformance
claim, and no human has ever used this interface.

---

## 7. Failure modes: modelled vs. proposed

| Failure | Detection signal | Designed response | Artefact status |
|---|---|---|---|
| Link outage | `linkAvailable` false; ACK timeout | Retain; `A_max=3` retries → `TIMEOUT_RETAIN`; refuse-at-full | **Exercised in MIL** — fault `link_outage`, Gilbert–Elliott pGB=0.08/pBG=0.15, availability 65.76 %, 2,094 overflows, 100 % retention `[MIL]` (`matlab/results/fault_summary.csv`) |
| Storage failure | `obs.storageOk == false` | `STORAGE_RETRY` + `humanReview`; `S_max=3` → `SAFE_STORAGE` | **Exercised** — fault `storage`, 120/120 trials reach the `SAFE_STORAGE` absorbing state, 84.22 % mean image retention `[MIL]` (same file) |
| Metadata loss | `obs.metadataOk == false` | Commit anyway; `completeRetention=false`; flag `humanReview` | **Exercised** — fault `metadata` (p=0.15, `runSimulinkFaultCampaign.m:292`), 100 % image retention but **84.07 %** complete retention `[MIL]` (same file) |
| Capture failure | `obs.obsValid == false` | `CAPTURE_RETRY` + `humanReview`; `C_max=3` → `SAFE_CAPTURE` | **Exercised** — fault `capture`, 120/120 reach `SAFE_CAPTURE`, 82.05 % retention `[MIL]` (same file) |
| Queue overflow | `out.overflow` at `Q_max` | Refuse insertion; never overwrite; local record retained | **Exercised** — fault `queue_overflow` at `Q_max` 16→8 (`runSimulinkFaultCampaign.m:223`) + permanent bad link, 8,280 overflows, 0 records lost `[MIL]`. **Tautological:** the stimulus never perturbs `storageOk`/`metadataOk` (`:284-296`), so retention could not have fallen — see §2. |
| **Compute overrun** | — none; the MIL is untimed (logical steps, no sample time on the policy path) | Proposed: WCET watchdog over gate+classifier; deadline miss handled as `CAPTURE_FAIL` | **Proposed only** — and §4 shows the budget is *already violated* at α = 1.00 on both non-NPU anchors |
| **Torn write / power loss** | — not modelled | Proposed: CRC-32 per record; chain head written after fsync; hold-up capacitor (`04:154-165`) | **Proposed only** |
| **Clock discontinuity (reboot / counter reset)** | — not modelled | Proposed: monotonic-only ordering + session UUID + per-session wall-clock offset | **Proposed only** — this, not drift (§5), is the real ordering hazard |
| **Silent truncation / tampering** | — not modelled | Proposed: keyed hash chain over records *and* frame digests (§8) | **Proposed only** |

`120/120 trials reach safe termination` above means the model entered the
`SAFE_CAPTURE` / `SAFE_STORAGE` **absorbing states**, which are state names in
`policyStep.m`, not a demonstrated safety property of any vehicle.

The boundary is sharp: the MIL exercises exactly the five fault families listed
at `runSimulinkFaultCampaign.m:46` — `capture`, `storage`, `metadata`,
`link_outage`, `queue_overflow` `[MIL]`. Everything else here, including every
wall-clock quantity, is proposed. The MIL has **no notion of seconds** — `03:3`
records `FixedStep = 1`, `StopTime = 10` — so mapping its steps to time requires
the `λ` of §3.1 and the `T_ack` of §2.

---

## 8. Integrity: an evidence chain that does not cover the images is not evidence

### 8.1 Adversary model, stated first

The previous revision proposed an unkeyed chain and claimed truncation "becomes
detectable". Against an adversary with write access to the store that is false:
every input to an unkeyed chain is already held by the store, so the adversary
recomputes the whole chain after deleting record *k* and nothing is detectable.
The mechanism only works once the trust boundary is stated.

| Adversary | Controls | Chain resists? |
|---|---|---|
| **A1 — accident** (FTL corruption, torn write, truncated file) | nothing intentional | Yes, unkeyed CRC + chain suffices |
| **A2 — post-hoc editor**, offline access to the card after landing | full read/write on the card | **Only if** the head was anchored off-vehicle *before* the edit (§8.4) — and then only back to the last anchor |
| **A3 — in-flight compromise** of the vehicle | the signing key in SRAM | No. Out of scope; would need a secure element with a non-extractable key |

The design target is A1 and A2. A3 is explicitly not addressed, and neither link
confidentiality nor ACK authentication is specified — both are gaps, named here
rather than left implicit.

### 8.2 The chain, and what it must cover

```
H_i = HMAC-SHA-256( K_session ; H_{i-1} ‖ record_i ‖ SHA-256(frame_i) )
H_0 = HMAC-SHA-256( K_session ; session_uuid ‖ config_version )
```

**The frame digest is the fix for the previous revision's central scope error.**
That version chained only the 114 B metadata record and the 3200 B thumbnail,
while §5.1's full frames — the artefact a human actually adjudicates — sat
outside the chain entirely. Any 138 kB frame could have been deleted or
substituted on the card without breaking `H_i` at any `i`, which contradicts the
section's own title. `frame_digest` is now a field of the record (§1.1, +16 B),
and the chain input includes the full 32-byte frame digest, so a substituted
frame breaks verification.

`K_session` is a per-session key. On this platform it can plausibly be held by
the radio module's Arm CryptoCell (nRF52832, `[DATASHEET]`,
https://crane-elec.co.jp/products/vol-24/) rather than in application SRAM; that
is a proposal, not an implemented mechanism, and it does not defeat A3.

### 8.3 Compute cost — at the derated rate, on both platforms

Published software benchmark: SHA-256 at **2.602 MB/s** on Cortex-M4 at
**160 MHz** (STM32F437I-EVAL, wolfSSL, **no hardware crypto**), and
**7.446 MB/s** on the *same board with* hardware crypto acceleration
`[DATASHEET]`
(https://github.com/wolfSSL/wolfssl/blob/master/IDE/STM32Cube/STM32_Benchmarks.md
— verbatim: "SHA-256 3 MB took 1.004 seconds, 2.602 MB/s" and
"SHA-256 7 MB took 1.000 seconds, 7.446 MB/s").

Carrying this to the CXD5602 at 156 MHz is `[ASSUMED]`: same core family, a
**2.5 % lower clock** (`(160 − 156)/160 = 0.025` `[DERIVED]` — the previous
revision said 4 %, a 60 % relative error on a figure the reader is invited to
check), different flash-wait and cache behaviour. **Treat as 2.5 ± 0.5 MB/s, and
every figure below is quoted across that band** rather than at the optimistic
un-derated benchmark, which is what the previous revision did after declaring the
band.

Per-operation cost:

| Hashed object | @ 2.0 MB/s | @ 2.5 MB/s | @ 3.0 MB/s | @ 7.446 MB/s (HW) |
|---|---:|---:|---:|---:|
| Metadata record, `(130+32) B` | 81.0 µs | 64.8 µs | 54.0 µs | 21.8 µs |
| Thumbnail package, `(3330+32) B` | 1.681 ms | 1.345 ms | 1.121 ms | 0.452 ms |
| **Full frame + record**, `(138,240+130+32) B` | **69.20 ms** | **55.36 ms** | **46.13 ms** | **18.59 ms** |

Sustained load, `λ · (E_frame + E_meta + 32)` = `3.00 × 138,402 = 415,206 B/s`
`[DERIVED]`:

| Chain scope | @ 2.0 | @ 2.5 | @ 3.0 | @ 7.446 (HW) |
|---|---:|---:|---:|---:|
| Metadata only (previous revision's scope) | 0.024 % | 0.019 % | 0.016 % | 0.007 % |
| **Frames included (required scope), λ = 3.0** | **20.76 %** | **16.61 %** | **13.84 %** | **5.58 %** |
| Frames included, λ = 5.0 (worst corner) | 34.60 % | 27.68 % | 23.07 % | 9.29 % |

**The corrected headline reverses the previous conclusion.** Chaining only the
metadata costs ~0.02 % of a core and protects nothing a human looks at. Chaining
what a human adjudicates costs **14–21 % of one M4F core at nominal λ, and up to
35 % at the worst corner** — `16.61 / 0.073 = 228×` the previously quoted
0.073 % `[DERIVED]`.
Integrity is therefore a real budget line, and it has a real design answer on
this part: the CXD5602 has **six** M4F cores `[DATASHEET]`, so a dedicated
hashing core absorbs it, and hardware acceleration would cut it to 5.6 %. The
per-frame 55 ms at 2.5 MB/s also fits inside the 333 ms observation budget of §4
without a dedicated core, provided the classifier is on an accelerator (§4).

### 8.4 Storage cost, with the denominators stated

The previous revision minimised the overhead against a store the chain did not
cover. Both ratios, each against the thing it is actually a fraction of:

- **Against the record the chain is defined over**: a 64 B HMAC per record is
  `64/130 = 49.2 %` metadata inflation `[DERIVED]` (a truncated 32 B tag gives
  `32/130 = 24.6 %`). This is the honest ratio and it is not small.
- **Against the chained artefact including its frame**:
  `64/(138,240 + 130) = 0.046 %` `[DERIVED]`.
- Absolute: `64 B × 3.00 s⁻¹ × 523 s = 100,416 B ≈ 100.4 kB` per sortie
  `[DERIVED]`, against the 216.9 MB frame store of §3.5.

### 8.5 Anchoring is the security mechanism, not a bandwidth line item

Under A2 the chain is worthless unless the head leaves the vehicle before the
adversary can act. Publishing the head to Tier 2 every `N_anchor = 100 records`
`[ASSUMED]` (range 50–200; 50 halves the tamper window at twice the cost, 200 is
the point at which the window exceeds a typical outage) bounds the un-anchored
tamper window:

```
T_tamper = N_anchor/λ = 100 / 3.00 s⁻¹ = 33.3 s of flight            [DERIVED]
rate     = 32 B / 33.3 s = 0.960 B/s = 0.034 % of B                  [DERIVED]
```

Records inside the current un-anchored window remain forgeable by A2; records
before the last anchor do not. That window — not the 0.96 B/s — is the security
parameter, and it is the quantity to argue about.

**What this supports.** Integrity at the scope that matters costs 14–21 % of one
M4F core and 0.046 % of the frame store. It is affordable on a six-core part but
it is **not free**, so its absence from the current design is a genuine
cost-bearing gap rather than an oversight — and the previous revision's claim
that it was "not omitted for cost reasons" rested on a chain that did not protect
the images.

---

## 9. Weakest assumption

`A = 0.658`, the link availability, taken from the MIL's Gilbert–Elliott
parameters. Everything in §3 hangs on it and it is the only input that produces a
**qualitative** failure rather than a proportional error: below `A = 0.242` at
λ = 3.0 `[DERIVED]` the queue never drains and `Q_max` stops meaning anything.
It is not a measurement of anything — `pGB = 0.08`, `pBG = 0.15` were chosen as a
stress stimulus (`runSimulinkFaultCampaign.m:225-226`), and the true value is a
non-linear function of conduit geometry, lining material, standoff and the
2.4 GHz behaviour of a metal or reinforced-concrete waveguide. A single in-situ
packet-error-rate sweep against distance in a representative conduit would tell
us more than every derivation above. Second weakest: `T_flight = 523 s`, inherited
from `01`, whose own weakest term (`t_re = 4.7 s`, `01:221`) has zero empirical
support and moves `Q_req` proportionally.
