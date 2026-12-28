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
| groq:openai/gpt-oss-120b | 200 | 200 | 3 | 0 | 0 | 1915 | 1 | 9.57 / 8 | 0 | 2026-12-21T18:02:36+00:00 to 2026-12-23T06:23:13+00:00 |
| groq:qwen/qwen3.8-27b | 200 | 200 | 5 | 0 | 3 | 1143 | 1214 | 5.71 / 5 | 0 | 2026-12-21T18:02:52+00:00 to 2026-12-23T14:44:56+00:00 |

## Answers with at least one problem reference

| Model | Any reference not found | Any not found, wrong metadata or retracted | Any not found, among answers that cite something |
|---|---|---|---|
| groq:openai/gpt-oss-120b | 81.0% [75.0-85.8] (162/200) | 93.5% [89.2-96.2] (187/200) | 81.0% [75.0-85.8] (162/200) |
| groq:qwen/qwen3.8-27b | 77.0% [70.7-82.3] (154/200) | 95.0% [91.0-97.3] (190/200) | 78.2% [71.9-83.4] (154/197) |

## Reference verdicts

| Model | verified | wrong_metadata | not_found | retracted | needs_review |
|---|---|---|---|---|---|
| groq:openai/gpt-oss-120b | 1.8% [1.3-2.5] (34/1915) | 16.5% [14.9-18.2] (316/1915) | 63.3% [61.1-65.4] (1212/1915) | 0.1% [0.0-0.3] (1/1915) | 18.4% [16.7-20.2] (352/1915) |
| groq:qwen/qwen3.8-27b | 6.2% [5.0-7.8] (71/1143) | 15.8% [13.8-18.1] (181/1143) | 60.3% [57.4-63.1] (689/1143) | 0.1% [0.0-0.5] (1/1143) | 17.6% [15.5-19.9] (201/1143) |

## Paired comparisons (answer has a not-found reference)

Same prompts only. Exact McNemar test on discordant prompts; bootstrap over prompts (10000 resamples, seed 0) for the difference in rate (A minus B).

| A | B | Paired prompts | Rate A | Rate B | Only A | Only B | McNemar p | Difference [95% CI] |
|---|---|---|---|---|---|---|---|---|
| groq:openai/gpt-oss-120b | groq:qwen/qwen3.8-27b | 200 | 81.0% | 77.0% | 16 | 8 | 0.152 | +4.0 pp [-0.5, +9.0] |

## Tokens and settings

| Model | Input tokens | Output tokens | Answers with usage | Median latency (s) | Settings |
|---|---|---|---|---|---|
| groq:openai/gpt-oss-120b | 23389 | 457982 | 200 | 17.29 | {"max_tokens": 8192, "temperature": 0.0} |
| groq:qwen/qwen3.8-27b | 11764 | 443004 | 200 | 14.96 | {"max_tokens": 8192, "temperature": 0.0} |
