# E13–E15 — image payloads, real power loss, operator action, wireless link

All numbers below were produced on the actual board (Sony Spresense, CXD5602,
Cortex-M4F, with the Spresense camera board and a BLE1507 / nRF52832 add-on) on
2026-08-10 and recomputed from the committed artifacts in `results/` by
`tools/analyze_durable.py`, `tools/analyze_operator.py` and
`tools/analyze_blelink.py`. Every firmware was built and flashed from
`arduino-cli` (Spresense core 3.4.5) by `tools/flash.ps1`.

**Why these three.** The manuscripts closed with a list of nine things the
package had not executed. Six of them are executed here:

| was untested | now |
|---|---|
| image-payload durability | E13 §1 — 90 real camera JPEGs, CRC-verified |
| flash endurance past 600 cycles | E13 §2 — 20,000 cycles |
| real loss of power | E13 §3 — 18 cable pulls |
| operator action | E14 §2 — 20 human-in-the-loop trials |
| remote command | E14 §1 — 20 trials against 99 injected commands |
| wireless / field link | E15 — BLE GATT, five arms |

**Three remain untested and are not claimed:** power consumption (no instrument
was available), an actual flight (no airframe was built), and field accuracy (no
site). E15's radio is an indoor bench link, so "field" survives even though
"wireless" does not.

> **Port note.** The board enumerates as COM4 in this session, not the COM3 used
> in `00_E8_E10_RESULTS.md`. It re-enumerated when the camera and BLE boards were
> re-seated. All reproduction commands below use COM4.

---

## 1. E13 §1 — image payloads

`firmware/QDurable`, command `E13CAM`, artifacts `results/e13cam_*_raw.txt`.

E10 wrote **1 KB** records. An inspection evidence store does not hold 1 KB
records; it holds images. Here the camera's own JPEG output is written to
SPI-Flash, closed, re-opened and read back, and the read-back is compared by
CRC-32 against the buffer that was written.

| capture | JPEG bytes (min–max, mean) | write+close | read-back | verified | distinct frames |
|---|---|---:|---:|---:|---:|
| 320×240 | 4,416 – 4,640 (4,487) | **90.3 ms** | 20.3 ms | 30/30 | 30/30 |
| 640×480 | 21,792 – 22,944 (22,057) | **182.4 ms** | 53.7 ms | 30/30 | 30/30 |
| 1280×960 | 92,448 – 102,560 (97,716) | **596.2 ms** | 202.8 ms | 30/30 | 30/30 |

**90 JPEGs, 0 open failures, 0 write failures, 0 short reads, 0 CRC mismatches.**
Every stored length equals the JPEG length, so what was verified is the whole
payload and not a prefix. Every frame hash is distinct, which is not decoration:
`takePicture()` on this sensor will return a constant non-sensor buffer at
settings it cannot honour, and a run of identical hashes is the only way to
detect it.

### 1.1 What this does to E10's number

Fitting write cost against payload size on the **camera arms only** gives

```text
write+close  =  64.3 ms  +  5.4397 us/B          (179 KiB/s marginal)
```

Extrapolated down to 1 KB — a size that is *not* in the fit — this predicts
**69.9 ms**, against two independent measurements:

| independent 1 KB measurement | measured | predicted | error |
|---|---:|---:|---:|
| E13's own endurance arm (same firmware) | 72.6 ms | 69.9 ms | 3.8% |
| **E10** (different firmware, earlier run) | **69.3 ms** | 69.9 ms | **0.8%** |

So the two runs describe the same device, and — the point —

> **92% of the 1 KB write time E10 reported is fixed filesystem cost.** E10's
> number was very nearly independent of what was being written, so it said
> almost nothing about image payloads. The window an interruption can land in is
> **8.6× wider** for a 1280×960 JPEG than for the record E10 timed.

The 1 KB point is deliberately excluded from the fit. Including it would make
the check an interpolation through a measured point and would demonstrate
nothing.

---

## 2. E13 §2 — endurance past the exercised cycles

`firmware/QDurable`, command `E13END 20000 1024`, artifact
`results/e13end_1k_raw.txt`.

E10 exercised 600 cycles and said so; 600 cycles bound nothing beyond 600.

| | |
|---|---:|
| cycles of write → close → re-open → read-back → CRC | **20,000** |
| verified | **20,000** |
| open / write / short-read / **CRC** failures | 0 / 0 / 0 / **0** |
| first failure at cycle | **none** (`first_fail_at = -1`) |
| per-record write+close | 69.5 min, **72.6 mean**, 78.4 max ms |
| per-record read-back | 12.3 ms mean |
| free space, start and end | 3,252,224 B, unchanged |

That is **33× the exercised count of E10** with no degradation in the write time
and no failure onset. It still bounds only what was exercised: nothing here
speaks to 10⁵ cycles, to temperature, or to ageing.

> **Reproduction note.** The raw log is assembled from three host attachments to
> one continuous device run. The host listener timed out twice because the
> per-cycle wall time is ~184 ms — the 72.6 ms write plus the read-back, the
> `Flash.remove`, and the serial output — so 20,000 cycles took ~61 min and
> overran the host deadline. The device ran throughout; the progress lines for
> c=15000 and c=15500 were emitted while no host was attached and are lost. The
> device-side final counters are authoritative, and the header of the raw file
> records this.

---

## 3. E13 §3 — real loss of rail voltage

`firmware/QDurable`, commands `E13PWRINIT` / `E13PWR` / `E13CHK`, driver
`tools/power_cut.ps1`, artifacts `results/e13pwr_{1k,img}_raw.txt`.

E10 interrupted a write with a **watchdog reset** and said, correctly, that this
is not a power cut: it reproduces "execution stops mid-write" but not loss of
rail voltage during a flash program cycle. The host cannot remove rail voltage,
so here **a human pulls the USB cable** while the commit loop is running.

**Method.** The firmware loops: build a record, remove the previous file, write
`[magic | seq | length | payload CRC | payload]`, close, then update a one-word
journal file naming the committed `seq`. It prints `W`/`C`/`J` continuously. The
operator pulls the cable at a time of their choosing — they are told explicitly
not to aim for the write, because aiming would bias the sample. After the board
reboots, the same firmware classifies what survived.

Two arms, because whether a partial record can survive may depend on how long
the write window is:

| arm | record | cuts | verdicts |
|---|---:|---:|---|
| 1k | 1,024 B | 8 | 4 `valid`, 4 `absent` |
| img | 98,304 B (≈ the measured 1280×960 JPEG mean) | 10 | **0 `valid`, 10 `absent`** |

### 3.1 Single-file integrity holds

| | |
|---|---:|
| cuts | **18** |
| filesystem remounted afterwards | **18/18** |
| records that opened but were wrong (`crc_mismatch` or `payload_short`) | **0** |

E10's conclusion survives contact with a real power cut, and now for image
payloads too: an interrupted commit leaves **nothing**, not a truncated file
that opens and verifies against a shorter CRC. For an evidence store that is the
preferable failure, because a half-record cannot masquerade as a record.

The arm difference is the write window, and it behaves as the cost model
predicts. At 1 KB the record commit and the journal commit are about the same
length, and half the cuts found a completed record. At 96 KB the record commit is
~600 ms against a ~70 ms journal commit, so essentially every cut lands inside
the record write — and **10 of 10 left nothing**.

### 3.2 The two-file commit tears every time

E10 only ever examined one file. It could not see this:

| index state after the cut | count |
|---|---:|
| `dangling_index` — the index names a record that is no longer there | 14 |
| `orphan_record` — the record survived, the index naming it did not | 4 |
| `consistent` | **0** |
| | **18/18 torn** |

> Under real rail-voltage loss the payload and the index that names it disagreed
> on **every one of 18 cuts**. Per-record integrity is not per-store integrity: a
> store that indexes its evidence needs the index inside the record's own commit,
> or it needs to be able to rebuild the index from the records.

This is a stronger statement than "the commit is not atomic", because the two
failure directions are not symmetric. `orphan_record` loses the *ability to find*
evidence that exists. `dangling_index` makes the store *claim* evidence it does
not have — the storage-side analogue of E9's send-side count reporting delivery
the receiver never saw.

### 3.3 What the cut-phase column is and is not

`power_cut.ps1` records the last `W`/`C`/`J` line the host received before the
port died. It is a **lagging estimate**, not the cut point: bytes already in the
USB driver's buffer are lost when the cable is pulled, so the device was in
general further along than the last line seen. The authoritative signal is the
post-reboot classification, and no claim here rests on the phase column.

---

## 4. E14 — operator action and remote command

`firmware/QOperator`, driver `tools/operator_run.ps1`, artifacts
`results/e14_{inject,operator}_raw.txt`.

HW-3 established that the safe latch **holds**: after escalation the supervisor
did not return to normal inspection even when shown 30 frames it would otherwise
have accepted. That is half of a safety argument. What *releases* it, and whether
anything else can, was never executed — the manuscripts recorded remote action as
planned.

The supervisor, degradation, q and threshold selection are HW-3's, unchanged.
Only what happens after escalation is new: the vehicle issues a single-use nonce
with the alert, and releases only on `OPCLR <id> <nonce> <crc32>` whose integrity
value matches the exact canonical string.

### 4.1 What must not release the latch

For every one of 20 escalations the host injected, before the valid command:
a malformed line; a command with a corrupted integrity value; a command
addressed to another trial; a nonce that was never issued; and, from the second
trial on, **the previous trial's genuine command replayed verbatim**.

| rejected, latch retained | count |
|---|---:|
| malformed | 20 |
| bad integrity value | 20 |
| wrong trial id | 20 |
| never-issued nonce | 20 |
| **replay of a genuine command** | **19** (19 opportunities) |
| released by a non-authorised command | **0** |
| | **99 rejections** |

The valid command released the latch in **20 of 20** trials.

### 4.2 The operator in the loop

Same supervisor, 20 more escalations, a human at the console instead of the
injection battery.

| | min | median | max |
|---|---:|---:|---:|
| human response (alert shown → keypress) | 680 | **1,186** | 5,695 ms |
| alert → latch released | 899 | **1,424** | 5,949 ms |

Read against the latencies it has to compete with:

* **5.2×** the 275 ms the board itself takes to score one 227×227 frame;
* **14.7×** the 96.8 ms decision latency E6 derived as the requirement for a
  re-observation to still image the patch it was ordered to re-observe.

> A human cannot be inside the re-observation loop. The operator loop is an order
> of magnitude past the bound that makes the re-captured frame describe the same
> surface, so a design that asks an operator to authorise a re-capture in flight
> has already given up evidence identity. Operator action belongs where this
> experiment put it — releasing a stopped vehicle — and not in the loop that
> decides whether a frame is usable.

The inject arm's alert→release figures (median 647.5 ms) are **not** a command
round-trip measurement: they contain the ~594 ms of deliberate spacing between
the five injected commands, leaving ~54 ms of residual.

### 4.3 Release restores function, not just state

After each release the supervisor was shown one nominal frame and one degraded
frame.

| | |
|---|---:|
| post-release probes | 40 |
| degraded frames accepted after release (**dangerous**) | **0** |
| nominal frames rejected after release (conservative) | 2 |

The two rejections are the zero-margin effect HW-3 already recorded, in a third
instance. The on-board Youden-J selection landed on **1.000** here — the ceiling
of its own nominal pilot, because at this scene brightness q saturates — leaving
no margin at all, and in the last two trials the nominal frame's q fell from 1.0
to 0.60 as the scene changed. The supervisor rejected them, which is the correct
direction.

That threshold is also a fourth data point for a claim the manuscripts make from
two:

| on-board run, same Youden-J procedure | selected q<sub>min</sub> |
|---|---:|
| HW-2 (`QRecapture2`) | 0.919419 |
| HW-3 (`QRecapture3`) | 0.851196 |
| E14 inject | 1.000000 |
| E14 operator | 1.000000 |

**Three distinct values in four on-board runs.** The procedure transfers; the
value does not.

---

## 5. E15 — store-and-forward over a real wireless link

`firmware/QBleLink`, driver `tools/e15_run.py` (BLE central via Bleak + the
wired serial control channel in one process, one clock), artifacts
`results/e15_*_{serial.txt,ble.csv,events.txt}`.

E9 measured a **wired** interface and found the failure that matters: the naive
implementation reports delivery it cannot know about — 4,000 records "delivered",
0 discards, 1,478 actually received. The manuscripts therefore kept "a wireless
or field link" untested. Here the evidence path is a BLE GATT link: the vehicle
is the peripheral on a BLE1507 (nRF52832) add-on, the ground station is a BLE
central on the host, 20-byte records. The wired serial channel carries experiment
control only — what is under test is the data path, not the harness.

Outages are produced by **physically unplugging the central's radio**. A clean
`disconnect()` would not do: it tells the peripheral immediately, and then the
window in which a sender believes it is delivering does not exist at all.

### 5.1 The negative control

With no central subscribed, `writeNotify` returned **false for 5 of 5** records.
The BLE stack tracks subscription state and reports it. `Serial.availableForWrite()`
on the CDC stack never did — which is exactly what produced E9's 63.0% silent
loss. On this one point the radio is more honest than the wire.

### 5.2 Unacknowledged

| arm | produced | device counted sent | device counted failed | receiver holds | silently lost |
|---|---:|---:|---:|---:|---:|
| healthy | 300 | 300 | 0 | **300** | 0 |
| **outage** | 600 | 181 | **419** | 173 | **8** |

All received records were CRC-valid; no duplicates in any arm.

The eight lost records are contiguous — ids 173–180 — and span **715 ms**. That
is the link-supervision window: the interval after the peer vanished in which the
peripheral still believed it was connected and its transmit calls still
succeeded. From id 181 on, the device knew.

> **On the wired link the silent window was unbounded**: the host had closed the
> port and the device still reported 4,000 delivered with 0 discards for the whole
> run. **On the radio it is bounded by link supervision**, here 8 records and
> 715 ms, and the remaining 419 records were reported as failures by the vehicle
> itself. A connection-oriented radio link does not remove the hazard, but it
> caps it — and the cap is measurable.

### 5.3 Acknowledged

A record stays queued until the **central** writes an acknowledgement back.

| arm | rate | produced | acked | discarded (recorded) | still queued | peak queue | resends | receiver unique | duplicates |
|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| sustainable | 2.5/s | 150 | **150** | 0 | 0 | **1** | 0 | 150 | 0 |
| over capacity | 10/s | 300 | 209 | **91** | 0 | 64 (=Q<sub>max</sub>) | 0 | 209 | 0 |
| **outage** | 2.5/s | 200 | 60 | **76** | 64 | 64 (=Q<sub>max</sub>) | 10 | 60 | 0 |

Three properties hold in **every** arm, as they did on the wire:

* **`acked` equals the receiver's unique count exactly** — delivery is a fact
  about the receiver, not a claim by the sender;
* **`acked + discarded + still-queued == produced`** — nothing is unaccounted
  for. Under the real radio outage, **zero records were lost silently**: 60
  delivered, 76 recorded as discarded, 64 still held when the run was cut off;
* **0 duplicate deliveries**, across 10 retransmissions.

Note the accounting closes with the residual term. E9's wired arms drained
completely so `acked + dropped` sufficed; the outage arm here was truncated by
the firmware's 120 s drain cap with 64 records still in the queue. Those are not
missing, and the check says so rather than being weakened.

### 5.4 What acknowledgement costs on the radio

The sustainable acknowledged rate is **4.86 records/s — 206 ms per acknowledged
record**, measured over 43.0 s. At 2.5/s the queue never exceeds depth **1** and
retention is complete; at 10/s the link is over capacity, the bounded queue
saturates at Q<sub>max</sub>, and the excess appears as **recorded discards**.
Unacknowledged notification sustained at least 10/s in the healthy arm.

> Acknowledgement therefore at least halves the sustainable evidence rate. This
> is E2's model result — "a bounded buffer converts a link failure into a
> capacity failure" — reproduced on a real radio, where the capacity is a
> property of the link rather than a swept parameter. The design consequence is
> that the queue depth needed is set by the *rate mismatch*, not only by the
> outage length.

> **Measurement hygiene.** The first acknowledged arms polled the link once per
> production period, which quantised delivery to the production period and made
> the "rate" a property of the firmware loop rather than of the link (1 ack per
> ~800 ms at a 400 ms period against ~370 ms at a 100 ms period — inconsistent,
> which is how it was caught). `pumpLink()` now runs independently of production,
> and all acknowledged arms reported above use it. One consequence: the device's
> `send_fail` counter now counts *transmit attempts*, not records, since the idle
> loop retries at full speed during an outage — it reaches 7,739,711 in the
> outage arm and must not be read as a record count. The record accounting is
> `acked` / `dropped_full` / `residual_in_queue`.

### 5.5 Scope

Indoor bench, one radio pair, a few metres, no interference or multipath
characterisation, 20-byte records and **no image payload over the radio**. This
settles *wireless*; it does not settle *field*.

---

## 6. Reproduction

```powershell
# E13 -- image payloads, endurance
powershell -File tools\flash.ps1 -Sketch firmware\QDurable -Port COM4
powershell -File tools\cmd_run.ps1 -Cmd "E13CAM 30 640 480" -Begin "#E13CAM_BEGIN" -End "#E13CAM_END" -Port COM4 -Out results\e13cam_640x480_raw.txt
powershell -File tools\cmd_run.ps1 -Cmd "E13END 20000 1024" -Begin "#E13END_BEGIN" -End "#E13END_END" -Port COM4 -TimeoutSec 4200 -Out results\e13end_1k_raw.txt

# E13 -- real power cuts (a human pulls the cable when prompted)
powershell -File tools\run_power_cuts.ps1

# E14 -- remote command, then the operator
powershell -File tools\operator_run.ps1 -Port COM4 -Trials 20 -HoldMs 20000 -Mode inject -Out results\e14_inject_raw.txt
powershell -File tools\run_operator.ps1

# E15 -- wireless. The BLE1507 characteristic requires pairing; if the host has a
# stale bond, clear both ends first (E15UNBOND on the device, BleakClient.unpair()
# on the host -- pnputil /remove-device needs elevation and is not required).
powershell -File tools\flash.ps1 -Sketch firmware\QBleLink -Port COM4
python tools\e15_run.py --arm unack --n 300 --period 100 --out results\e15_unack
python tools\e15_run.py --arm ack --qmax 64 --n 300 --period 100 --out results\e15_ack
python tools\e15_run.py --arm ack --qmax 64 --n 150 --period 400 --out results\e15_ack_slow
powershell -File tools\run_ble_outage.ps1        # the two outage arms

# analysis
python tools\analyze_durable.py
python tools\analyze_operator.py
python tools\analyze_blelink.py
```

**One firmware command here was never exercised.** `QDurable` also implements
`E13IMG <cycles> <bytes>`, a synthetic payload of an exact size, written as a
control that would isolate size from the camera's scene-dependent compression.
It produced no artifact and no claim rests on it: the camera arms cover image
payloads with real JPEGs, which is the stronger measurement. It is left in the
source because deleting it would make the committed firmware differ from the
build that produced `e13cam_*`, `e13end_*` and `e13pwr_*` — but nothing in this
document was measured with it.

Two rig behaviours will waste time if they are not known in advance.
**Opening the serial port with the modem control lines asserted reboots the
board** — `pyserial`'s defaults do this, which killed a live BLE connection and
swallowed the command sent right after; build `serial.Serial()` with no port, set
`.dtr = False` and `.rts = False`, then `.open()`, as every PowerShell tool here
already does. And **a sketch keeps running after the host detaches**, so a host
that reattaches lands mid-run while the device-side counters still hold the
previous attachment's totals; `run_operator.ps1` re-flashes before every run for
exactly this reason.
