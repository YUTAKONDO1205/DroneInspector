# E7 — the SRAM budget frontier

> Why on-device inference is out of scope, measured instead of asserted.
> Tool `tools/sram_frontier.py`, artifacts `results/sram_frontier.{csv,json}`.
> No inference ran on the target; this prices the deployment configurations against
> the target's budget on a host.

## The question

The extended abstract used to say only that "within the target's toolchain and its
1.5 MB of SRAM we did not establish a compatible execution path for this network."
That is a statement about what we failed to do, not about the artifact. E7 replaces it
with the measurement.

## Method

Sixteen post-training configurations of the **same frozen checkpoint** — no retraining,
so every arm is the paper's own model:

* quantization ∈ {float32, float16, dynamic-range int8, full-integer int8}
* classifier input ∈ {160, 128, 96, 64} — MobileNetV2 is fully convolutional up to the
  global pooling layer, so the same weights accept a smaller input. The rebuild is
  proven weight-identical before use.

For each: the tflite file size, the persistent (weight) bytes, and the **peak activation
arena** by a liveness analysis over the interpreter's own op schedule — every
non-constant tensor gets a `[first use, last use]` interval and the peak of
simultaneously-live bytes is taken, with a transitive constant closure so float16
`DEQUANTIZE` outputs are not miscounted as activations. This is a computed,
planner-independent lower bound, not a figure reported by a microcontroller runtime.

Budget: 1,572,864 B (1.5 MiB).

## Result — nothing fits, and the reason is not the activations

| quantization | R | weights (B) | peak arena (B) | total (B) | × budget | fits |
|---|---:|---:|---:|---:|---:|:--:|
| float32 | 160 | 8,832,408 | 3,072,000 | 11,904,408 | 7.57 | no |
| float16 | 160 | 4,416,208 | 11,890,884 | 16,307,092 | 10.37 | no |
| dynamic-range int8 | 160 | 2,266,872 | 3,072,000 | 5,338,872 | 3.39 | no |
| **full-integer int8** | 160 | 2,259,279 | 768,000 | 3,027,279 | 1.92 | no |
| full-integer int8 | 128 | 2,259,279 | 491,520 | 2,750,799 | 1.75 | no |
| full-integer int8 | 96 | 2,259,279 | 276,480 | 2,535,759 | 1.61 | no |
| **full-integer int8** | **64** | 2,259,279 | 122,880 | 2,382,159 | **1.51** | **no** |

Three things follow, and the third is the point.

1. **The weights alone are 1.44× the whole budget** at the most aggressive
   post-training quantization available (2,259,279 B against 1,572,864 B). There is no
   room left for a single activation byte.
2. **Input resolution moves the activations and nothing else.** Going 160 → 64 cuts the
   arena from 768,000 B to 122,880 B — it scales exactly with pixel area, verified at
   all four sizes — and moves the weight term by **exactly zero bytes**.
3. Therefore **no post-training compression path fits, and the binding constraint is the
   parameter count.** Making this network fit is a *training-time architectural*
   decision — a narrower backbone, which needs retraining and is outside this package —
   not a deployment-time one. E3 concluded that model conversion belongs inside the
   safety argument; E7 adds that the memory budget belongs inside model selection.

## And the configurations that get closest move the most decisions

Score shift against the frozen checkpoint on the same 9,000 observations
(1,000 patches × 9 conditions), at 160×160 so quantization is the only variable:

| quantization | median shift | max shift | class changes δ=0.30 | fused δ=0.30 | class δ=0.50 | fused δ=0.50 |
|---|---:|---:|---:|---:|---:|---:|
| float32 | 2.0×10⁻⁹ | 3.2×10⁻⁵ | 0 | 0 | 0 | 0 |
| float16 | 4.6×10⁻⁶ | 0.0408 | 1 | 1 | 5 | 7 |
| dynamic-range int8 *(shipped)* | 9.12×10⁻⁵ | 0.646 | 25 | 42 | 40 | 85 |
| full-integer int8 | 3.89×10⁻³ | 0.971 | 125 | 150 | 154 | 1,549 |

The quantization that comes closest to the budget — full-integer int8 — changes **five
times** as many class decisions as the shipped artifact at δ=0.30, and 1,549 of 9,000
fused referrals at δ=0.50. So the deployment lever that would almost fit is also the one
that most disturbs the supervisory decision, and it still misses by 1.51×.

## Independent reproduction of E3

The dynamic-range arm of this separately written tool reproduces the published E3
figures exactly: median shift 9.1229×10⁻⁵ and max 0.646299 against
`deployment_inference.json`'s 9.122927×10⁻⁵ / 0.6462986, and 25/42 and 40/85 changed
decisions — the manuscript's numbers. E3 is therefore reproduced by a second
implementation, not merely re-read.

One discrepancy worth recording: a fresh dynamic-range conversion here is **2,508,728 B**
against the shipped artifact's **2,508,992 B** — 264 bytes, a TensorFlow metadata
difference, with identical weight tensors. The shipped artifact remains the one the
manuscript replays.

## Cross-checks performed

* Arena scales exactly with pixel area at all four resolutions (768,000 → 491,520 →
  276,480 → 122,880), which is what a correct liveness analysis must produce for a
  fully convolutional graph.
* float32 weight bytes / 4 = 2,208,102 parameters, consistent with MobileNetV2 α=1.00
  plus the classification head.
* The rebuilt reduced-resolution graphs are weight-identical to the frozen checkpoint.

## What this does not establish

No inference ran on the Spresense. These are host-side measurements of file size,
weight bytes and a computed arena bound, compared against a datasheet budget. Runtime
overhead of a microcontroller interpreter, flash-resident weight streaming, operator
support in the target toolchain, latency and power are all untouched. The manuscript's
scope sentence — on-device inference is out of scope — is unchanged.
