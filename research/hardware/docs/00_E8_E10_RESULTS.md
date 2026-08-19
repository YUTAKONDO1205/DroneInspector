# E8–E10 — on-device inference, real link, real evidence store

All numbers below were produced on the actual board (Sony Spresense, CXD5602,
Cortex-M4F) on 2026-08-10 and recomputed from the committed artifacts in
`results/`. Every firmware here was built and flashed from `arduino-cli`
(Spresense core 3.4.5) by `tools/flash.ps1`; nothing was done through the IDE.

---

## 0. What the board actually has (E8 prerequisite)

`tools/../firmware/QCapProbe`, artifact `results/capprobe_raw.txt`. These four
numbers decide everything that follows, and none of them was assumed.

| quantity | measured |
|---|---:|
| largest contiguous `malloc` at MainCore Memory = 1536 KB | **1,337,344 B** |
| SPI-Flash `/mnt/spif` total | 4,194,304 B |
| SPI-Flash `/mnt/spif` free | **4,161,536 B** |
| microSD | **absent** (`sd_begin=0`) |
| SPI-Flash write, 64 KiB, then full read-back | 327,417 µs, **0 byte mismatches** |

The microSD result also settles the link question **for this run**: on
2026-08-10 no extension board was fitted, so there was no LTE modem and no card
slot, and E9 and E10 are scoped accordingly.

> **This is no longer the board's configuration.** A Spresense camera board and
> a BLE1507 (nRF52832) add-on were fitted later the same day for E13–E15, and
> the board re-enumerated from COM3 to COM4. The numbers above were produced
> before that, on the bare main board; do not read "no extension board is
> fitted" as a standing statement about the rig. See
> `01_E13_E15_RESULTS.md`.

---

## 1. E8 — MobileNetV2 int8 inference on the target

### 1.1 The opening E7 left

E7 priced sixteen post-training configurations of the frozen checkpoint against
the 1.5 MB SRAM budget and concluded that **nothing fits**, because at
full-integer int8 the weights alone are 2,259,279 B — 1.44× the whole budget —
while the peak activation arena is only 768,000 B.

That conclusion is correct *for an execution model that keeps the weights in
SRAM*. E7's own second finding is that the binding term is the parameters, not
the activations. The board has 4,161,536 B of free flash, measured above. So:

> **keep the weights in flash and stream them per output-channel tile; put only
> the activation arena in SRAM.**

| | bytes | against what | ratio |
|---|---:|---|---:|
| int8 weights | 2,259,279 | 1.5 MB SRAM budget | 1.44× — does not fit |
| int8 weights | 2,259,279 | 4,161,536 B measured free flash | **0.54× — fits** |
| activation arena | 768,000 | 1,337,344 B measured contiguous SRAM | **0.57× — fits** |

### 1.2 Model identity

`tools/build_int8_artifact.py` reproduces E7's `full_int8 @ 160` row from the
frozen checkpoint (SHA-256 `ac3081…2e5c`, verified) by replaying the same 200
representative rows E7 recorded, rather than resampling them.

The artifact comes out at 2,711,968 B against E7's recorded 2,711,712 B — a
**+256 B difference in TensorFlow conversion metadata**, the same effect E7 itself
documented for the dynamic-range arm (264 B). A SHA-256 gate would reject a
numerically identical model, so the gate is on the quantity that decides the
numerics: **the constant tensors total 2,259,279 B, exactly E7's recorded
`weight_bytes`.**

`tools/export_plan.py` then emits the execution plan. Its arena allocator lands
on **768,000 B — E7's liveness lower bound exactly, zero planner overhead.**

### 1.3 Bit-exactness was earned, not assumed

The device kernels are transcriptions of TFLite's *reference* integer arithmetic,
and the host simulator runs the identical arithmetic in NumPy so that any gap is
caught before flashing. Getting to 68/68 ops exact required finding two real
traps:

1. **`SaturatingRoundingDoublingHighMul` ends in a division, not a shift.**
   gemmlowp computes `(ab + nudge) / (1ll << 31)`, which truncates toward zero;
   an arithmetic right shift floors. They differ by exactly 1 for every negative
   non-exact quotient, and that single LSB propagates through 68 ops into a
   changed final decision. Before the fix, 63 of 68 ops deviated.

2. **TFLite's quantized `MEAN` does not carry the zero point exactly.** Its
   reference goes through float, and its effective additive constant is
   **+0.062483 ≈ 1/16 LSB** away from the algebraically exact one. Rather than
   guess at the kernel, the map was *identified*: the op is a function of one
   int32 channel sum, so `calibrate_mean` intersects the observations into a
   narrow interval for the constant and then verifies the resulting integer
   affine map against the interpreter on **2,914 distinct sums with 0
   mismatches**.

`LOGISTIC` is exact by construction: its input is a `[1,1]` tensor, so 256 values
is the entire reachable domain and a 256-entry table *is* the op.

Comparison is against the **`BUILTIN_REF` interpreter**, not the default one —
the default installs the XNNPACK delegate, whose int8 kernels are a different
implementation and were measured to differ.

### 1.4 Result

`firmware/QOnDevice`, artifacts `results/ondevice_{,opt_,opt2_}raw.txt`,
`results/ondevice_report.json`.

| check | result |
|---|---|
| target output == host `BUILTIN_REF` output | **12/12 exact** (3 builds × 4 inputs) |
| target-computed input hash == host input hash | **12/12 exact** |
| arena on target == E7 peak arena | 768,000 B == 768,000 B |
| streamed weight file == exported blob | 2,396,736 B == 2,396,736 B |
| export const bytes == E7 weight bytes | 2,259,279 B |
| host simulation bit-exact vs TFLite | 0 ops deviating |

The input hash is not decoration. The input tensor's arena slot is legitimately
reused after op 0, and the first run hashed it *after* it had been overwritten —
the mismatch is what caught the instrumentation bug. Hashing on the target before
inference is what stops a "match" that scored a different input.

**Latency: 94.3 s median per 160×160 inference** (builds measured at 99.3 s,
93.6 s, 94.3 s). The graph is 152,804,480 MACs, so that is 1.62 M MAC/s
effective. The same board and build reach **11.97 M MAC/s** in a tight int8
dot-product loop, giving an arithmetic floor of 12.8 s and **7.4× of headroom
still in the kernels** — they are portable C reference arithmetic, not
CMSIS-NN/SIMD. Power was not measured.

### 1.5 What this does to the speed bound

E6 derived the admissible traverse speed from evidence identity: a hold-in-place
re-observation must still image the patch it was ordered to re-observe, which at
v = 0.6 m/s needs a decision latency τ ≤ 0.0968 s for 50% overlap. The measured
on-target τ is **94.3 s**. On-device inference at this model size therefore does
not permit continuous traverse at all — it forces a stop-and-inspect duty cycle.
That is a design conclusion, and it is now measured on the target rather than
extrapolated from a vendor benchmark for a different board.

---

## 2. E9 — store-and-forward over a real link

`firmware/QLinkStore`, artifacts `results/link_*_raw.txt`,
`results/link_report.json`.

**Method.** The link medium used for the runs recorded here is stated in
`LINK_AND_FLIGHT_CONFIG.md`, which is the single place it is declared. What is
measured is congestion, backpressure and link loss at the protocol level.

### 2.1 A negative control that had to be run first

The intended outage was "the host stops reading". It does not work: with read
stalls of 1 s, 2 s and **4 s** the device still reported `deferred=0` and
`peak_queue=1`. `Serial.availableForWrite()` on this CDC stack does not reflect
link state. Reporting an outage experiment without checking this would have
reported an outage that never happened.

Real outages were therefore produced by **closing the port outright**.

### 2.2 The finding: silent evidence loss

Unacknowledged arm — the sender treats "the write call returned" as delivery,
which is what the modelled store-and-forward assumes:

| | |
|---|---:|
| records produced | 4,000 |
| **device reported delivered** | **4,000** |
| **receiver actually got** | **1,478** |
| **silently lost** | **2,522 (63.0%)** |
| device-reported discards | **0** |

The supervisor believed it had delivered every record. Nothing in its own
accounting could have told it otherwise. This is hazard H-8 / UCA-12 realised on
real hardware.

### 2.3 The fix, and what it costs

Acknowledged arm — a record stays queued until the *receiver* confirms it
(stop-and-wait ARQ over the same link), with two real 2.5 s link losses per run:

| Qmax | produced | acked | dropped | peak queue | host unique | duplicates |
|---:|---:|---:|---:|---:|---:|---:|
| 64 | 1,000 | 306 | 694 | 64 | 306 | 0 |
| 128 | 1,000 | 370 | 630 | 128 | 370 | 0 |
| 256 | 1,000 | 498 | 502 | 256 | 498 | 0 |
| 512 | 1,000 | 754 | 246 | 512 | 754 | 0 |
| 2,048 | 1,000 | **1,000** | **0** | **758** | 1,000 | 0 |

Three properties hold in **every** arm:

* **`acked` equals the receiver's unique count exactly** — the delivery figure is
  no longer a claim, it is a fact about the receiver.
* **`acked + dropped == produced`** — every record is either delivered or
  recorded as discarded. Nothing is unaccounted for.
* **0 duplicate deliveries across 80 resends.**

The queue depth needed for full retention under these outages is measured rather
than assumed: **peak occupancy 758 records**.

### 2.4 Relation to the modelled result

The Simulink store-and-forward result was that a bounded buffer is *harmful* when
the channel is healthy (−0.05 pt at Qmax = 16, −2.97 pt at Qmax = 8). The real
link does not contradict that; it adds the regime the model could not express,
because the model *assumed a truthful delivery signal*. On real hardware the
delivery signal is the thing that fails first.

---

## 3. E10 — evidence-store durability

`results/store_cycles_raw.txt`, `results/store_wdtcheck*_raw.txt`,
`results/store_report.json`.

**Medium: the board's own SPI-Flash (SmartFS, `/mnt/spif`).** No microSD is
fitted, so this is the target's real non-volatile store, not a card.

### 3.1 Completed writes

600 cycles of write → close → re-open → read back → CRC compare, 1 KB per record:

| | |
|---|---:|
| cycles | 600 |
| open failures | 0 |
| write failures | 0 |
| **read-back CRC failures** | **0** |
| per-record write+close | 66.5 ms min, **69.3 ms mean**, 74.2 ms max |

The CRC read-back is the point: `write()` returning the right count is not
evidence that the record is retrievable.

### 3.2 Interrupted writes

A watchdog reset was fired **while a write was in progress**, five times. This is
not a power cut — it reproduces "execution stops mid-write" but not loss of rail
voltage during a flash program cycle, and is described that way.

| trial | filesystem remounts | interrupted file | free space |
|---|---|---|---:|
| 1–5 (all) | **yes** | **absent** | 1,609,728 B (identical every trial) |

So an interrupted commit leaves **nothing**, not a truncated file that opens and
verifies against a shorter CRC. For an evidence store that is the preferable
failure: a half-record cannot masquerade as a record. Free space is byte-identical
across all five resets, so nothing leaks.

**Not established here:** endurance beyond the 600 exercised cycles, and the
behaviour under an actual loss of rail voltage rather than an interrupted
execution. Both were measured afterwards — 20,000 cycles and 18 cable pulls —
in `01_E13_E15_RESULTS.md`, which also shows that **92% of the 69.3 ms above is
fixed filesystem cost**, so this figure says very little about image payloads.

---

## 4. Reproduction

```powershell
# capability probe
powershell -File tools\flash.ps1 -Sketch firmware\QCapProbe
powershell -File tools\read_serial.ps1 -BeginMarker "#CAPPROBE_BEGIN" -EndMarker "#CAPPROBE_END" -Trigger g -WaitFor "#READY"

# E8
.venv-tf\Scripts\python.exe tools\build_int8_artifact.py
.venv-tf\Scripts\python.exe tools\export_plan.py --simulate
.venv-tf\Scripts\python.exe tools\expected_ondevice.py
powershell -File tools\flash.ps1 -Sketch firmware\QFlashLoad
powershell -File tools\flash_put.ps1 -Path results\mnv2_plan.bin    -Name mnv2p.bin -ExpectedCrc 48C53712
powershell -File tools\flash_put.ps1 -Path results\mnv2_weights.bin -Name mnv2w.bin -ExpectedCrc 586BA56B
powershell -File tools\flash.ps1 -Sketch firmware\QOnDevice
powershell -File tools\read_serial.ps1 -BeginMarker "#ONDEV_BEGIN" -EndMarker "#ONDEV_END" -Trigger g -WaitFor "#READY" -TimeoutSec 1200
.venv-tf\Scripts\python.exe tools\analyze_ondevice.py

# E9 / E10
powershell -File tools\flash.ps1 -Sketch firmware\QLinkStore
powershell -File tools\link_disconnect.ps1 -Out results\link_disconnect_raw.txt
powershell -File tools\link_ack.ps1 -Qmax 2048 -N 1000 -PeriodMs 10 -Out results\link_ack_q2048_raw.txt
powershell -File tools\cmd_run.ps1 -Cmd "E10 600 1024" -Begin "#E10_BEGIN" -End "#E10_END" -Out results\store_cycles_raw.txt
.venv-tf\Scripts\python.exe tools\analyze_linkstore.py
```

Uploading the 2.4 MB weight blob takes about 3.5 minutes at the measured
10.5 KB/s; the transfer is CRC-verified by read-back on the device, not by the
write path.
