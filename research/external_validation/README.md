# Real tunnel, sewer-pipe, and published water-supply-panel validation

This directory contains a commit-pinned, numerically replayable external-image
experiment for the IEEE ISR/SIAS 2026 package.  It reuses the exact nine
degradations and `q_image` implementation from
`_analysis_and_design/tools/generate_joint_table.py` and the frozen v3
calibration reference from `_analysis_and_design/results/quality_calibration.json`.

The classifier used for the reported run is the existing
`C:\Users\PC_User\crack_v11\models\crack_classifier_best.keras`; a different
location can be supplied with `ISR_SIAS_MODEL_PATH`.  Its serialized
Keras graph is checked before inference: input shape is 160x160x3 and the first
operations implement MobileNetV2 preprocessing (`x*255/127.5-1`).  Therefore the
only allowed host-side input is RGB float32 in `[0,1]`.  No preprocessing variant
is selected from external performance.  The exact checkpoint hash and the
limits of the available training provenance are recorded in `MODEL_CARD.md`.
The checkpoint and a training manifest are not bundled, so this package supports
replay from stored scores and verification with an independently obtained
hash-matching checkpoint, not training-to-inference reproduction by itself.

Run from the repository root:

```powershell
python '_external_validation\tools\download_datasets.py'
& '.venv-tf\Scripts\python.exe' '_external_validation\tools\run_external_experiment.py'
& '.venv-tf\Scripts\python.exe' '_external_validation\tools\run_water_supply_figure_probe.py'
& 'C:\Program Files\MATLAB\R2024a\bin\matlab.exe' -batch "cd('_external_validation/matlab'); run_iqa"
& 'C:\Program Files\MATLAB\R2024a\bin\matlab.exe' -batch "cd('_external_validation/matlab'); run_water_supply_iqa"
python '_external_validation\tools\make_figures.py'
```

The download step selects 30 unsuffixed representatives from filename groups for each
verified numeric primary class (seed 20260808), subject to availability.  The
only recognized augmentation suffixes in this pinned archive are `_000` and
`__001`; class-coded originals such as `PL_100` are not truncated.  It also
supports hashing all 1,952 repository images from a local ignored Hugging Face
cache.  The completed selected-sample audit covers all 174 chosen images; the
repository-wide 64-bit pHash audit is explicitly incomplete (375/1,952 hashed)
and records eight potential cross-split near-duplicate pairs among that partial
set.  These are filename/content heuristics, not verified source identities.
The TACK step uses all 156 official test rows.  Raw files and the cache
are intentionally ignored; publish
`SOURCES.md`, the scripts, `results/`, `figures/`, and `logs/` only.
`tools/audit_tack_splits.py` separately downloads all nine pinned official CSVs
and records a filename-derived base-camera-frame audit: 223 of 369 groups span
published train/validation/test partitions.  This is a grouping warning, not a
pixel-identity claim.

Interpretation boundaries:

- TACK numbers are a zero-shot domain-transfer probe, not a retrained or
  calibrated benchmark.
- Sewer images do not provide compatible binary crack/no-crack labels here;
  only OOD/quality response is summarized.
- The water-supply item is only three CC BY panels cropped from one published
  composite figure. A uniform vertical source interval `y=220:680` excludes
  pixelated privacy and publication-metadata bands before every inference/IQA
  operation; horizontal bounds remain panel-specific and all bounds/hashes are
  recorded in `water_supply_figure_manifest.csv`. The underlying 1,936-image
  corpus is request-only and was not obtained. Panel scores and MATLAB IQA are
  illustrative OOD/quality responses; no accuracy, prevalence, or dataset-level
  transfer is claimed.
- `q_min=0.98` was frozen on the original concrete-patch calibration set.  It is
  not re-tuned on either external dataset.
- The output monitor uses decision margin `|score-delta|`.  Its strict
  `margin < tau` thresholds are frozen from
  `_analysis_and_design/results/scientific_audit.json` at the matched source
  fixed-point clean-referral count 62/1,000 (6.2%), separately for `delta=0.30` and
  `delta=0.50`.
- Standard-IQA site-transfer thresholds use strict comparisons. The analytic
  q-floor candidate is serialized canonically as literal `0.001`; the run
  asserts that this does not alter calibration or TC decisions, so CSV replay
  reproduces the stored 0/38 clean and 12/304 degraded TC referrals.

See `SOURCES.md` for provenance and licensing limitations.
