# Classifier checkpoint boundary

## Identity used for the reported experiments

- Artifact name: `crack_classifier_best.keras`
- Reported-run path: `C:\Users\PC_User\crack_v11\models\crack_classifier_best.keras`
- Override for replay: environment variable `ISR_SIAS_MODEL_PATH`
- File size: 21,871,767 bytes
- SHA-256: `ac3081953737b07ed351c61b93a5268460ea3c7bb2f862ea5538bd8d10ea2e5c`
- Keras save metadata: Keras 3.13.2, `2026-03-25@10:21:02`

Every image-level result in this package was produced with that exact hash.  A
replay must abort if its checkpoint hash differs.

## Serialized interface verified from the checkpoint

- Input: `(None, 160, 160, 3)`, RGB float32 supplied by the host in `[0,1]`
- First serialized operations: `x * 255 / 127.5 - 1`
- Backbone node: `mobilenetv2_1.00_160`
- Head: global average pooling, dropout 0.2, one sigmoid output
- Saved compile configuration: Adam (`1e-5`), binary cross-entropy

These statements are inspections of the serialized artifact; they do not prove
how its weights were initialized or selected.

## Source-split reconstruction used for scoring

The available scoring script enumerates the first 10,000 sorted filenames per
class from Concrete Crack Images for Classification, shuffles with seed 42, and
constructs stratified 70/15/15 train/validation/test partitions with seed 42.
The reported source experiment samples 500 positive and 500 negative files from
that reconstructed test partition with seed 0.  On their clean images the
checkpoint gives TP/FP/FN/TN = 500/2/0/498 at delta 0.30 and
499/1/1/499 at delta 0.50.

## Reproducibility limitation

The checkpoint binary, training filename manifest, initialization record, epoch
log, and checkpoint-selection record are not present in this repository.  The
training program is present: `uav_model.py` at the repository root uses the split
procedure described above and saves a checkpoint under the same file name.

Re-running that split on 2026-12-23 (file names `00001.jpg` to `10000.jpg` in
each class) places all 1,000 reported evaluation files in the test partition,
with 0 in train and 0 in validation.  This is a file-level result: patches cut
from one source photograph can still fall on both sides.  No surviving record
shows that the reported checkpoint was trained on that split.  Consequently, the
repository cannot independently establish that the evaluation files were unseen
during training, nor can it reproduce the reported checkpoint.  It does support:

1. numerical/statistical replay from the stored score tables;
2. image-to-score replay when the user supplies the hash-matching checkpoint;
3. verification of the serialized input scaling and architecture boundary.

No stronger end-to-end reproducibility claim is made.
