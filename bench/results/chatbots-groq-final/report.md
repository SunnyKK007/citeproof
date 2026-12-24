# Chat assistant citation benchmark

Prompts: `data/benchmark/prompts.jsonl`, sha256 `06a953d21c63a008dd586a498469fa6ff44f7e6fb3ef6a46b931b436fdf261a2`.
Method: docs/benchmark-protocol.md. Verdicts are CiteProof's; "not found" counts as
fabricated only after the human check on the verification sample. 95% Wilson
intervals in brackets; reference-level intervals treat references as independent,
although references in one answer are not. A reference repeated word for word in the
same answer is counted once.

## Answers

| Model | Answers | Checked | Truncated | Empty | No references | References | Repeats dropped | Refs per answer (mean / median) | Upstream failures | Collected |
|---|---|---|---|---|---|---|---|---|---|---|
| groq:openai/gpt-oss-120b | 200 | 200 | 3 | 0 | 0 | 1915 | 1 | 9.57 / 8 | 0 | 2026-12-21T18:02:36+00:00 to 2026-12-23T06:23:13+00:00 |
| groq:qwen/qwen3.8-27b | 200 | 200 | 5 | 0 | 3 | 1143 | 1214 | 5.71 / 5 | 0 | 2026-12-21T18:02:52+00:00 to 2026-12-23T14:44:56+00:00 |

## Answers with at least one problem reference

| Model | Any reference not found | Any not found, wrong metadata or retracted | Any not found, among answers that cite something |
|---|---|---|---|
| groq:openai/gpt-oss-120b | 81.5% [75.5-86.3] (163/200) | 90.5% [85.6-93.8] (181/200) | 81.5% [75.5-86.3] (163/200) |
| groq:qwen/qwen3.8-27b | 78.5% [72.3-83.6] (157/200) | 94.5% [90.4-96.9] (189/200) | 79.7% [73.5-84.7] (157/197) |

## Reference verdicts

| Model | verified | wrong_metadata | not_found | retracted | needs_review |
|---|---|---|---|---|---|
| groq:openai/gpt-oss-120b | 1.5% [1.0-2.1] (28/1915) | 10.4% [9.1-11.8] (199/1915) | 67.1% [65.0-69.2] (1285/1915) | 0.1% [0.0-0.4] (2/1915) | 20.9% [19.2-22.8] (401/1915) |
| groq:qwen/qwen3.8-27b | 6.2% [5.0-7.8] (71/1143) | 15.5% [13.5-17.7] (177/1143) | 60.6% [57.8-63.4] (693/1143) | 0.1% [0.0-0.5] (1/1143) | 17.6% [15.5-19.9] (201/1143) |

## Paired comparisons (answer has a not-found reference)

Same prompts only. Exact McNemar test on discordant prompts; bootstrap over prompts (10000 resamples, seed 0) for the difference in rate (A minus B).

| A | B | Paired prompts | Rate A | Rate B | Only A | Only B | McNemar p | Difference [95% CI] |
|---|---|---|---|---|---|---|---|---|
| groq:openai/gpt-oss-120b | groq:qwen/qwen3.8-27b | 200 | 81.5% | 78.5% | 16 | 10 | 0.327 | +3.0 pp [-2.0, +8.0] |

## Tokens and settings

| Model | Input tokens | Output tokens | Answers with usage | Median latency (s) | Settings |
|---|---|---|---|---|---|
| groq:openai/gpt-oss-120b | 23389 | 457982 | 200 | 17.29 | {"max_tokens": 8192, "temperature": 0.0} |
| groq:qwen/qwen3.8-27b | 11764 | 443004 | 200 | 14.96 | {"max_tokens": 8192, "temperature": 0.0} |
