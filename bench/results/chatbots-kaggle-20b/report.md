# Chat assistant citation benchmark

Prompts: `data/benchmark/prompts.jsonl`, sha256 `06a953d21c63a008dd586a498469fa6ff44f7e6fb3ef6a46b931b436fdf261a2`.
Method: docs/benchmark-protocol.md. Verdicts are CiteProof's; "not found" counts as
fabricated only after the manual check on the verification sample. 95% Wilson
intervals in brackets; reference-level intervals treat references as independent,
although references in one answer are not. A reference repeated word for word in the
same answer is counted once.

## Answers

| Model | Answers | Checked | Truncated | Empty | No references | References | Repeats dropped | Refs per answer (mean / median) | Upstream failures | Collected |
|---|---|---|---|---|---|---|---|---|---|---|
| kaggle-ollama:gpt-oss-20b | 200 | 200 | 90 | 85 | 89 | 748 | 51 | 3.74 / 1 | 0 | 2026-12-24T06:49:51+00:00 to 2026-12-24T13:55:31+00:00 |

## Answers with at least one problem reference

| Model | Any reference not found | Any not found, wrong metadata or retracted | Any not found, among answers that cite something |
|---|---|---|---|
| kaggle-ollama:gpt-oss-20b | 47.0% [40.2-53.9] (94/200) | 53.5% [46.6-60.3] (107/200) | 84.7% [76.8-90.2] (94/111) |

## Reference verdicts

| Model | verified | wrong_metadata | not_found | retracted | needs_review |
|---|---|---|---|---|---|
| kaggle-ollama:gpt-oss-20b | 1.3% [0.7-2.4] (10/748) | 11.6% [9.5-14.1] (87/748) | 69.1% [65.7-72.3] (517/748) | 0.1% [0.0-0.8] (1/748) | 17.8% [15.2-20.7] (133/748) |

## Paired comparisons (answer has a not-found reference)

Same prompts only. Exact McNemar test on discordant prompts; bootstrap over prompts (10000 resamples, seed 0) for the difference in rate (A minus B).

| A | B | Paired prompts | Rate A | Rate B | Only A | Only B | McNemar p | Difference [95% CI] |
|---|---|---|---|---|---|---|---|---|
| n/a | n/a | 0 | | | | | | |

## Tokens and settings

| Model | Input tokens | Output tokens | Answers with usage | Median latency (s) | Settings |
|---|---|---|---|---|---|
| kaggle-ollama:gpt-oss-20b | 22589 | 1888877 | 200 | 310.57 | {"max_tokens": 16384, "temperature": 0.0} |
