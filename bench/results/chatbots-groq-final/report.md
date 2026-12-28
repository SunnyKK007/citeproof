# Chat assistant citation benchmark

Prompts: `data/benchmark/prompts.jsonl`, sha256 `06a953d21c63a008dd586a498469fa6ff44f7e6fb3ef6a46b931b436fdf261a2`.
Method: docs/benchmark-protocol.md. Verdicts are RefSentinel's; "not found" counts as
fabricated only after the manual check on the verification sample. 95% Wilson
intervals in brackets; reference-level intervals treat references as independent,
although references in one answer are not. A reference repeated word for word in the
same answer is counted once.

## Answers

| Model | Answers | Checked | Truncated | Empty | No references | References | Repeats dropped | Refs per answer (mean / median) | Upstream failures | Collected |
|---|---|---|---|---|---|---|---|---|---|---|
| groq:openai/gpt-oss-120b | 200 | 200 | 3 | 0 | 0 | 1909 | 1 | 9.54 / 8 | 0 | 2026-12-21T18:02:36+00:00 to 2026-12-23T06:23:13+00:00 |
| groq:qwen/qwen3.8-27b | 200 | 200 | 5 | 0 | 3 | 1078 | 1111 | 5.39 / 5 | 0 | 2026-12-21T18:02:52+00:00 to 2026-12-23T14:44:56+00:00 |

## Answers with at least one problem reference

| Model | Any reference not found | Any not found, wrong metadata or retracted | Any not found, among answers that cite something |
|---|---|---|---|
| groq:openai/gpt-oss-120b | 81.0% [75.0-85.8] (162/200) | 93.0% [88.6-95.8] (186/200) | 81.0% [75.0-85.8] (162/200) |
| groq:qwen/qwen3.8-27b | 78.5% [72.3-83.6] (157/200) | 93.5% [89.2-96.2] (187/200) | 79.7% [73.5-84.7] (157/197) |

## Reference verdicts

| Model | verified | wrong_metadata | not_found | retracted | needs_review |
|---|---|---|---|---|---|
| groq:openai/gpt-oss-120b | 1.6% [1.1-2.2] (30/1909) | 16.2% [14.6-17.9] (309/1909) | 63.7% [61.5-65.8] (1216/1909) | 0.1% [0.0-0.3] (1/1909) | 18.5% [16.8-20.3] (353/1909) |
| groq:qwen/qwen3.8-27b | 2.8% [2.0-3.9] (30/1078) | 14.5% [12.5-16.7] (156/1078) | 63.5% [60.5-66.3] (684/1078) | 0.1% [0.0-0.5] (1/1078) | 19.2% [17.0-21.7] (207/1078) |

## Paired comparisons (answer has a not-found reference)

Same prompts only. Exact McNemar test on discordant prompts; bootstrap over prompts (10000 resamples, seed 0) for the difference in rate (A minus B).

| A | B | Paired prompts | Rate A | Rate B | Only A | Only B | McNemar p | Difference [95% CI] |
|---|---|---|---|---|---|---|---|---|
| groq:openai/gpt-oss-120b | groq:qwen/qwen3.8-27b | 200 | 81.0% | 78.5% | 14 | 9 | 0.405 | +2.5 pp [-2.0, +7.5] |

## Tokens and settings

| Model | Input tokens | Output tokens | Answers with usage | Median latency (s) | Settings |
|---|---|---|---|---|---|
| groq:openai/gpt-oss-120b | 23389 | 457982 | 200 | 17.29 | {"max_tokens": 8192, "temperature": 0.0} |
| groq:qwen/qwen3.8-27b | 11764 | 443004 | 200 | 14.96 | {"max_tokens": 8192, "temperature": 0.0} |
