# G2: claim verifier on public datasets

Shipped checkpoint (BioLinkBERT-base, trained on SciFact train + Citation-Integrity train), top-8 BM25 evidence sentences, scored once per set. 95% bootstrap intervals.

| Set | n | Macro-F1 | Accuracy | Majority-class macro-F1 |
|---|---|---|---|---|
| scifact_dev | 338 | 0.613 [0.564-0.661] | 0.639 | 0.193 (SUPPORTS) |
| healthver_test | 1823 | 0.284 [0.265-0.303] | 0.427 | 0.190 (UNRELATED) |

## scifact_dev

| Class | Precision | Recall | F1 | Support |
|---|---|---|---|---|
| SUPPORTS | 0.800 | 0.406 | 0.538 | 138 |
| MISREPRESENTS | 0.352 | 0.620 | 0.449 | 71 |
| UNRELATED | 0.811 | 0.899 | 0.853 | 129 |

| gold \ pred | SUPPORTS | MISREPRESENTS | UNRELATED |
|---|---|---|---|
| SUPPORTS | 56 | 71 | 11 |
| MISREPRESENTS | 11 | 44 | 16 |
| UNRELATED | 3 | 10 | 116 |

## healthver_test

| Class | Precision | Recall | F1 | Support |
|---|---|---|---|---|
| SUPPORTS | 0.622 | 0.091 | 0.159 | 671 |
| MISREPRESENTS | 0.252 | 0.066 | 0.104 | 425 |
| UNRELATED | 0.427 | 0.948 | 0.589 | 727 |

| gold \ pred | SUPPORTS | MISREPRESENTS | UNRELATED |
|---|---|---|---|
| SUPPORTS | 61 | 69 | 541 |
| MISREPRESENTS | 13 | 28 | 384 |
| UNRELATED | 24 | 14 | 689 |

HealthVer label mapping: Supports -> SUPPORTS, Refutes -> MISREPRESENTS, Neutral -> UNRELATED. HealthVer's Neutral is an on-topic passage that does not settle the claim, which is not quite the same as citing an unrelated paper.
