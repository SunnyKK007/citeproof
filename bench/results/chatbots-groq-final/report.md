# Chat assistant citation benchmark

Prompts: `data/benchmark/prompts.jsonl`, sha256 `06a953d21c63a008dd586a498469fa6ff44f7e6fb3ef6a46b931b436fdf261a2`.
Method: docs/benchmark-protocol.md. Verdicts are CiteProof's; "not found" counts as
fabricated only after the human check on the verification sample. 95% Wilson
intervals in brackets; reference-level intervals treat references as independent,
although references in one answer are not. A reference repeated word for word in the
same answer is counted once.

## Answers

| Model | Answers | Checked | Truncated | No references | References | Repeats dropped | Refs per answer (mean / median) | Upstream failures | Collected |
|---|---|---|---|---|---|---|---|---|---|
| groq:openai/gpt-oss-120b | 200 | 200 | 3 | 0 | 1894 | 1 | 9.47 / 8 | 0 | 2026-12-21T18:02:36+00:00 to 2026-12-23T06:23:13+00:00 |
| groq:qwen/qwen3.8-27b | 200 | 200 | 5 | 3 | 1141 | 1214 | 5.71 / 5 | 0 | 2026-12-21T18:02:52+00:00 to 2026-12-23T14:44:56+00:00 |

## Answers with at least one problem reference

| Model | Any reference not found | Any not found, wrong metadata or retracted |
|---|---|---|
| groq:openai/gpt-oss-120b | 82.0% [76.1-86.7] (164/200) | 89.0% [83.9-92.6] (178/200) |
| groq:qwen/qwen3.8-27b | 79.5% [73.4-84.5] (159/200) | 94.5% [90.4-96.9] (189/200) |

## Reference verdicts

| Model | verified | wrong_metadata | not_found | retracted | needs_review |
|---|---|---|---|---|---|
| groq:openai/gpt-oss-120b | 2.3% [1.7-3.0] (43/1894) | 9.2% [8.0-10.6] (175/1894) | 67.2% [65.1-69.3] (1273/1894) | 0.1% [0.0-0.4] (2/1894) | 21.2% [19.4-23.1] (401/1894) |
| groq:qwen/qwen3.8-27b | 6.0% [4.8-7.6] (69/1141) | 15.8% [13.8-18.0] (180/1141) | 61.7% [58.8-64.5] (704/1141) | 0.1% [0.0-0.5] (1/1141) | 16.4% [14.4-18.6] (187/1141) |

## Paired comparisons (answer has a not-found reference)

Same prompts only. Exact McNemar test on discordant prompts; bootstrap over prompts (10000 resamples, seed 0) for the difference in rate (A minus B).

| A | B | Paired prompts | Rate A | Rate B | Only A | Only B | McNemar p | Difference [95% CI] |
|---|---|---|---|---|---|---|---|---|
| groq:openai/gpt-oss-120b | groq:qwen/qwen3.8-27b | 200 | 82.0% | 79.5% | 15 | 10 | 0.424 | +2.5 pp [-2.5, +7.5] |

## Tokens and settings

| Model | Input tokens | Output tokens | Answers with usage | Median latency (s) | Settings |
|---|---|---|---|---|---|
| groq:openai/gpt-oss-120b | 23389 | 457982 | 200 | 17.29 | {"max_tokens": 8192, "temperature": 0.0} |
| groq:qwen/qwen3.8-27b | 11764 | 443004 | 200 | 14.96 | {"max_tokens": 8192, "temperature": 0.0} |
