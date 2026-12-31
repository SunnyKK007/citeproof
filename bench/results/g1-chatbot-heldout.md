# G1 resolver benchmark

159 references. 95% Wilson intervals in brackets.

## Headline

| Metric | Value |
|---|---|
| Problem detection recall (any warning on a flawed reference) | 100.0% [95.8-100.0] |
| Problem detection precision | 100.0% |
| False alarm rate on correct references | 0.0% [0.0-5.1] |
| False "not found" on real papers | 0.0% [0.0-5.1] |
| Retraction recall | n/a (no retracted papers in this set) |
| Strict 4-class accuracy ("check by hand" counts as wrong) | 85.5% [79.2-90.2] |
| Strict macro-F1 | 0.885 |
| "Check by hand" rate | 11.3% |
| Latency p50 / p95 (s, with cache warm-up effects) | 11.1 / 15.1 |
| References with an upstream failure | 1 |

## Per class

| Class | Precision | Recall | F1 | Support |
|---|---|---|---|---|
| exact | 1.000 | 1.000 | 1.000 | 72 |
| minor | 0.872 | 1.000 | 0.932 | 34 |
| major | 1.000 | 0.566 | 0.723 | 53 |
| retracted | 0.000 | 0.000 | 0.000 | 0 |

## Confusion matrix (rows: gold, columns: predicted)

| gold \ pred | exact | minor | major | retracted | abstain |
|---|---|---|---|---|---|
| exact | 72 | 0 | 0 | 0 | 0 |
| minor | 0 | 34 | 0 | 0 | 0 |
| major | 0 | 5 | 30 | 0 | 18 |
| retracted | 0 | 0 | 0 | 0 | 0 |

## Detection rate by corruption

| Corruption | Flagged | n |
|---|---|---|
| major:chimera | 100.0% | 12 |
| major:hijacked_doi | 100.0% | 14 |
| major:invented | 100.0% | 14 |
| major:title_edit | 100.0% | 13 |
| minor:author_order | 100.0% | 3 |
| minor:doi_typo | 100.0% | 11 |
| minor:page | 100.0% | 5 |
| minor:volume | 100.0% | 7 |
| minor:year | 100.0% | 8 |

## Correct references verified, by citation style

| Style | Verified |
|---|---|
| chatbot | 100.0% |
