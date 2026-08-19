# External real-image sources

## TACK Tunnel Data (TTD)

- Official repository: <https://huggingface.co/datasets/TACK-project/TACK_Tunnel_Data>
- Pinned revision: `352da6d82b7d2fb2097ffb93baab2ddbdce820b8`
- Dataset card states that the images come from three tunnels and include crack,
  water-infiltration, and leaching annotations.  The three official test CSVs
  (`TA_test.csv`, `TB_test.csv`, `TC_test.csv`) contain 70, 48, and 38 binary
  crack/no-crack examples respectively (156 total).
- Dataset paper/preprint cited by the official card:
  <https://arxiv.org/abs/2512.14477>
- A pinned audit of all nine official CSVs parses the filename prefix through
  camera/frame number.  It finds 369 such groups, 223 spanning published
  train/validation/test partitions (`results/tack_split_group_audit.json`).
  This is a filename-derived grouping result, not a claim of pixel identity.
- **License caveat:** the pinned Hugging Face dataset card and repository
  metadata do not declare a license.  Raw TTD files are therefore downloaded
  only to the local ignored `data/` directory and are not copied into the paper
  package.  This experiment publishes only identifiers, hashes, and aggregate
  derived measurements.

## Sewer-pipe-defects derivative

- Repository: <https://huggingface.co/datasets/SRuibo/Sewer-pipe-defects>
- Pinned revision: `7fafcbe676aad60f38d8fe39cde93cf599f8362e`
- Accompanying PLOS ONE paper:
  <https://doi.org/10.1371/journal.pone.0330677>
- Upstream Sewer-ML source and terms:
  <https://vap.aau.dk/sewer-ml/>
- The derivative repository card declares CC BY 4.0.  The upstream Sewer-ML
  repository states CC BY-NC-SA 4.0.  These declarations are not equivalent.
  We do not resolve that conflict or assert that the derivative relicensing is
  valid.  Raw sewer images and labels remain in the ignored local `data/`
  directory and are not redistributed.
- The repository exposes numeric YOLO class IDs and the code list
  `CK, PL, SG, SL, TL, ZW`.  This experiment does **not** infer natural-language
  meanings for those abbreviations and does not convert them into crack/no-crack
  ground truth.  Sewer results are therefore limited to OOD score behavior and
  image-quality stress response; no classification accuracy is claimed.

## Published water-supply pipe panels

- Article: Q. Wang *et al.*, “A Method for Improving the Efficiency and
  Effectiveness of Automatic Image Analysis of Water Pipes,” *Water*, 17(18),
  2781, 2025, <https://doi.org/10.3390/w17182781>.
- Figure source: <https://mdpi-res.com/d_attachment/water/water-17-02781/article_deploy/html/images/water-17-02781-g002.png>
- Pinned source SHA-256:
  `a43c4966a829dcce355b057c9a258c881609a097164e6235a02cd05e2b64bbed`.
- The article describes 1,936 real frames from four municipal water-distribution
  systems, acquired by a Snake701 in-pipe robot, but states that the corpus is
  available only on request.  We did not obtain or claim that corpus.
- The supplemental probe uses only the three author-labelled panels in the
  open-access article's Fig. 2: corrosion, tuberculation, and foreign matter.
  Exact crop boxes, hashes, and bytes are recorded in
  `results/water_supply_figure_manifest.csv`.
- The article is distributed under CC BY 4.0.  Any reproduced/cropped panel is
  attributed to the article and license.  The three panels are an illustrative
  OOD/quality sanity probe—not a representative sample, binary ground truth,
  or dataset-level validation—and no accuracy is reported.

## Reproducibility and leakage rule

Every remote URL in `results/data_manifest.csv` contains the immutable commit.
Each downloaded item is recorded with byte count and SHA-256. Sewer filenames
ending in the repository's `_000` or `__001` augmentation suffix are normalized
to their base stem for the leakage audit. The rule intentionally does not strip
class-coded originals such as `PL_100`. Sampling is deterministic by SHA-256
ordering of `seed | group_id`; only canonical unsuffixed images are eligible,
and each normalized group can appear at most once in the selected sample. A
second, content-based audit records exact SHA-256 duplicates and 64-bit pHash
pairs at Hamming distance <=4.  It is complete for the selected 174 images
(zero pairs) but incomplete repository-wide: 375/1,952 images were hashed and
eight potential cross-split pHash pairs were found in that partial set.  The
saved JSON sets `audit_complete=false`; no repository-wide completeness claim
is made.
