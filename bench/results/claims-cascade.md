# Claim-support cascade

Judge: openai/gpt-oss-120b, prompt 24b24a09ff0e. Guardrails fixed before any call; tau chosen on dev.

## Citation-Integrity dev (selection split: optimistic)

| tau | sent to LLM | small macro-F1 | cascade, no guardrails | cascade, guarded | guarded micro-F1 | abstain on disagreement: coverage / macro-F1 |
|---|---|---|---|---|---|---|
| 0.00 | 27% | 0.546 | 0.515 | 0.512 | 0.617 | 82% / 0.554 |
| 0.40 | 28% | 0.546 | 0.510 | 0.506 | 0.611 | 81% / 0.551 |
| 0.45 | 31% | 0.546 | 0.515 | 0.511 | 0.604 | 79% / 0.553 |
| 0.50 | 41% | 0.546 | 0.528 | 0.524 | 0.604 | 75% / 0.563 |

| Metric (routed claims the judge answered) | Value |
|---|---|
| Judge errors (no usable reply) | 0 of 130 |
| Ungrounded verdicts (a quote not found in its sentence) | 5/130 = 4% (95% CI 2%-9%) |
| Untrusted verdicts (any guardrail tripped) | 5/130 = 4% (95% CI 2%-9%) |
| Inputs flagged for instruction-like text | 0 |
| False SUPPORTS, small model | 10/57 = 18% (95% CI 10%-29%) |
| False SUPPORTS, LLM judge | 16/57 = 28% (95% CI 18%-41%) |
| Evidence attribution vs gold sentences: precision / recall | 0.54 / 0.55 (n=73) |

Chosen tau = 0.50 (highest guarded dev macro-F1; ties -> fewer calls).

## Citation-Integrity test (held out)

| tau | sent to LLM | small macro-F1 | cascade, no guardrails | cascade, guarded | guarded micro-F1 | abstain on disagreement: coverage / macro-F1 |
|---|---|---|---|---|---|---|
| 0.50 | 40% | 0.488 | 0.494 | 0.493 | 0.591 | 73% / 0.525 |

| Metric (routed claims the judge answered) | Value |
|---|---|
| Judge errors (no usable reply) | 0 of 241 |
| Ungrounded verdicts (a quote not found in its sentence) | 10/241 = 4% (95% CI 2%-7%) |
| Untrusted verdicts (any guardrail tripped) | 10/241 = 4% (95% CI 2%-7%) |
| Inputs flagged for instruction-like text | 0 |
| False SUPPORTS, small model | 16/95 = 17% (95% CI 11%-26%) |
| False SUPPORTS, LLM judge | 19/95 = 20% (95% CI 13%-29%) |
| Evidence attribution vs gold sentences: precision / recall | 0.54 / 0.49 (n=140) |
