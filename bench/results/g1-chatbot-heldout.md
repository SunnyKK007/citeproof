# G1 resolver benchmark

159 references. 95% Wilson intervals in brackets.

## Headline

| Metric | Value |
|---|---|
| Problem detection recall (any warning on a flawed reference) | 98.9% [93.8-99.8] |
| Problem detection precision | 97.7% |
| False alarm rate on correct references | 2.8% [0.8-9.6] |
| False "not found" on real papers | 0.0% [0.0-5.1] |
| Retraction recall | n/a (no retracted papers in this set) |
| Strict 4-class accuracy ("check by hand" counts as wrong) | 83.6% [77.1-88.6] |
| Strict macro-F1 | 0.865 |
| "Check by hand" rate | 11.3% |
| Latency p50 / p95 (s, with cache warm-up effects) | 4.8 / 62.3 |
| References with an upstream failure | 1 |

## Per class

| Class | Precision | Recall | F1 | Support |
|---|---|---|---|---|
| exact | 0.986 | 0.972 | 0.979 | 72 |
| minor | 0.825 | 0.971 | 0.892 | 34 |
| major | 1.000 | 0.566 | 0.723 | 53 |
| retracted | 0.000 | 0.000 | 0.000 | 0 |

## Confusion matrix (rows: gold, columns: predicted)

| gold \ pred | exact | minor | major | retracted | abstain |
|---|---|---|---|---|---|
| exact | 70 | 2 | 0 | 0 | 0 |
| minor | 1 | 33 | 0 | 0 | 0 |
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
| minor:page | 80.0% | 5 |
| minor:volume | 100.0% | 7 |
| minor:year | 100.0% | 8 |

## Correct references verified, by citation style

| Style | Verified |
|---|---|
| chatbot | 97.2% |
