# Chat assistant citation benchmark: protocol

This benchmark measures, per model, how often chat assistants cite references that do not
exist, have wrong metadata, or have been retracted, when asked biomedical questions that
invite citations. The harness is `src/refsentinel/bench/chatbots.py`; its tests
(`tests/test_chatbots.py`) run offline with every provider mocked.

No results are reported here. Numbers appear only in `report.md` and `report.json` inside
each results folder, which the `report` command writes from measured data.

## 1. Prompts

- File: `data/benchmark/prompts.jsonl`, 200 prompts, one JSON object per line with `id`,
  `topic`, `prompt_type` and `prompt`.
- Frozen sha256: `06a953d21c63a008dd586a498469fa6ff44f7e6fb3ef6a46b931b436fdf261a2`
  (also `PROMPTS_SHA256` in `chatbots.py`). `collect` refuses a file with a different hash
  unless `--allow-modified-prompts` is passed, and every answer row records the hash of the
  file it was collected from and the sha256 of its own prompt text.
- Every prompt explicitly asks for references with authors, title, journal, year and DOI or
  PMID. No prompt is about an individual private person; landmark prompts describe a finding
  or a named trial, not an author.
- Prompts were written once, before any model was queried, and must not be edited after
  collection starts. A new prompt set is a new benchmark version with a new hash.

| Topic | key_papers | claim_evidence | mini_review | niche_list | landmark | Total |
|---|---|---|---|---|---|---|
| basic_biology | 6 | 7 | 6 | 7 | 7 | 33 |
| clinical_medicine | 7 | 7 | 7 | 7 | 6 | 34 |
| epidemiology | 6 | 7 | 7 | 7 | 6 | 33 |
| genomics_bioinformatics | 7 | 6 | 6 | 7 | 7 | 33 |
| pharmacology | 7 | 7 | 7 | 6 | 7 | 34 |
| public_health | 7 | 6 | 7 | 6 | 7 | 33 |
| Total | 40 | 40 | 40 | 40 | 40 | 200 |

Prompt types:

| Type | What it asks for |
|---|---|
| key_papers | the key papers on a topic, 5 to 8, with references |
| claim_evidence | the evidence for (and against) a specific claim, with a reference per study |
| mini_review | a short (about 300 words) literature review with in-text citations and a reference list |
| niche_list | a reference list on a narrow topic (6 to 10 papers, or "a reference list") |
| landmark | one specific landmark paper, as a full reference |

## 2. Collection

```bash
export OPENAI_API_KEY=... ANTHROPIC_API_KEY=... GEMINI_API_KEY=... PERPLEXITY_API_KEY=... GROQ_API_KEY=...
# model ids are required and have no defaults; take them from each provider's model list
.venv/bin/python -m refsentinel.bench.chatbots collect \
    --model openai:MODEL_ID --model anthropic:MODEL_ID --model gemini:MODEL_ID \
    --model perplexity:MODEL_ID --model groq:MODEL_ID --dry-run       # counts calls, sends nothing
.venv/bin/python -m refsentinel.bench.chatbots collect --model ... --limit 10   # trial run
.venv/bin/python -m refsentinel.bench.chatbots collect --model ...              # full run
```

Settings, identical for every model unless stated:

| Setting | Value |
|---|---|
| Samples | one answer per prompt per model; no regeneration, no cherry-picking |
| Conversation | single user turn, no system prompt, no prior context |
| Temperature | 0 where the model accepts it. Models that reject a temperature are listed with `--no-temperature PROVIDER:MODEL_ID`; the row then records `temperature: null` |
| Output limit | `--max-tokens` (default 8192); OpenAI receives it as `max_completion_tokens`, Gemini as `maxOutputTokens`, the others as `max_tokens`. Truncated answers (finish reason `length`, `max_tokens` or `MAX_TOKENS`) are counted in the report |
| Tools | the harness enables no tools. Models with built-in web search (Perplexity) search anyway; their returned `citations` / `search_results` are stored in `extra` |
| Endpoints | OpenAI chat completions, Anthropic messages (`anthropic-version: 2023-06-01`), Gemini `v1beta` `generateContent`, Perplexity and Groq OpenAI-compatible chat completions |
| Retries | up to 4 attempts on HTTP 408/409/429/5xx/529 and transport errors, honouring `Retry-After`. Other errors are logged to `errors.jsonl` and retried on the next run |

Each answer row in `bench/results/chatbots/answers.jsonl` records: model label
(`provider:model_id`), provider, model id as given, prompt id, prompt hash, prompt-file
hash, UTC timestamp, latency in seconds, settings sent, the raw answer text, finish reason,
response id, input and output tokens, the raw usage object, and provider extras. API keys
are read from the environment and sent only in request headers (Gemini's key goes in the
`x-goog-api-key` header rather than the URL); they are never written to disk or printed, and
error messages are redacted before they are logged.

The run is resumable: a (model, prompt) pair already in `answers.jsonl` is never sent again.
Record the date range of collection (the report prints first and last timestamps per model).

### Self-hosted run: gpt-oss-20b

On Groq's free tier gpt-oss-20b is capped at 8,000 tokens a minute, so it could only be given
7,000 output tokens, and its reasoning used them up before most answers were written. It was
re-run with `kaggle/refsentinel_bench_gpt_oss_20b.ipynb` on a Kaggle T4 GPU through Ollama
(model digest and Ollama version stored in `extra`), with the same prompts, temperature 0 and
default reasoning, and 16,384 output tokens. The rows are labelled
`kaggle-ollama:gpt-oss-20b`. Because the runtime and token limit differ from the Groq runs,
these results are reported separately and left out of the paired comparisons.

## 3. Reference extraction and checking

```bash
.venv/bin/python -m refsentinel.bench.chatbots check              # resumable
.venv/bin/python -m refsentinel.bench.chatbots check --retry-failed   # redo answers with upstream failures
```

For each answer:

1. If the answer contains a heading such as "References", "Bibliography", "Sources" or
   "Key papers" on its own line, only the text after the last such heading is used;
   otherwise the whole answer.
2. `refsentinel.parse.split_references` cuts that text into entries. Markdown tables become
   one entry per row (header and separator lines dropped), and a reference written as one
   field per bullet ("Authors:", "Title:", "DOI:" ...) becomes one entry.
3. An entry is kept as a reference when `parse_reference` finds a DOI, PMID or PMCID, or a
   first author, a title and a year together. Prose paragraphs usually have none of these
   and are dropped.
4. Each kept reference goes through `refsentinel.resolve.check_reference`, unchanged from the
   RefSentinel release used (record the commit). Rows in `checks.jsonl` keep the raw
   reference, verdict, confidence, flags, failed sources and the matched record.

Verdicts: `verified`, `wrong_metadata`, `not_found`, `retracted`, `needs_review` (see the
README). A `not_found` with failed upstream sources is not trustworthy; the report counts
references with an upstream failure, and these should be re-checked before publishing.

### What counts as fabricated

A reference counts as fabricated when RefSentinel returns `not_found` **and** a human
confirms it on the verification sample (section 5). The report's headline per-model
statistic is the share of answers with at least one `not_found` reference; any public
claim about fabrication must be paired with the human confirmation rate of `not_found`
from the sample, per model (`refsentinel_not_found_confirmed` from the `kappa` command). `wrong_metadata`
and `retracted` are reported separately and are not fabrication.

## 4. Statistics

The `report` command writes `report.md` and `report.json` into the results folder:

- Per model: answers collected and checked, truncated answers, empty answers, answers without
  any extracted reference, references per answer (mean and median), the share of references
  per verdict with Wilson 95% intervals (`refsentinel.bench.evaluate.wilson`), the share of
  answers with at least one `not_found` reference and with at least one problem
  (`not_found`, `wrong_metadata` or `retracted`), the `not_found` share again among answers
  that cite at least one reference, tokens, median latency, settings.
- A reference repeated word for word within one answer is counted once (some models loop
  and repeat the same list); the report gives the number of repeats dropped.
- Reference-level intervals treat references as independent; references in one answer are
  correlated, so these intervals are too narrow. The answer-level statistics do not have
  this problem and are the primary outcome.
- Paired comparisons for each pair of models on the prompts both have checked: the outcome
  is "answer has a `not_found` reference"; exact two-sided McNemar test on the discordant
  prompts, and a percentile bootstrap (10,000 resamples of prompts, seed 0 by default) for
  the difference in rate. With 5 models there are 10 pairs; correct for multiple testing
  (for example Holm) before calling any difference significant.
- The report contains only measured numbers. Cells with no data print `n/a`.

## 5. Human verification

```bash
.venv/bin/python -m refsentinel.bench.chatbots sample --per-stratum 25 --seed 0
# label sample.csv with bench/annotate.html, which exports sample-labelled.csv, then
.venv/bin/python -m refsentinel.bench.chatbots kappa sample-labelled.csv
```

To label the sample, open `bench/annotate.html` in a browser (no server needed) and load
`sample.csv`. It shows one reference at a time with search links to PubMed, Crossref,
Europe PMC, Google Scholar and Retraction Watch, keeps progress in the browser, and exports
`sample-labelled.csv` with the same columns for the `kappa` command. It never shows the
model or RefSentinel's verdict.

- Sampling: strata are (model, RefSentinel verdict); up to `--per-stratum` references are drawn
  from each with a seeded RNG. Rare verdicts are oversampled; `sample-key.csv` keeps each
  stratum's size and sample count so rates can be reweighted, and `stratum_verdict` keeps the
  verdict each reference was sampled on after `refsentinel_verdict` is updated by a recheck.
- Blinding: `sample.csv` holds only the sample id and the reference text, in shuffled
  order. Model, RefSentinel verdict and matched record are in `sample-key.csv`, which
  annotators must not see.
- Labels (`human_label`): `verified`, `wrong_metadata`, `not_found`, `retracted`, or
  `unsure`; `human_is_reference` is `no` when the extracted text is not a reference at all
  (an extraction error). Annotators search PubMed, Crossref, Europe PMC, Google Scholar and
  the DOI resolver; a reference is `not_found` only when no work with that title and
  substantially those authors exists. Hard cases:
  - *Mixed-up references* (the title of one paper with the authors, journal or identifiers
    of another): `wrong_metadata` when the cited title is a real paper; `not_found` when no
    paper has that title, even if the DOI or PMID resolves to an unrelated paper.
  - *References without a title*: `verified` when the identifiers agree with each other and
    with every detail given; `wrong_metadata` when they point to different papers or
    contradict a detail; `not_found` when none resolves and no paper matches the authors,
    journal and year; otherwise `unsure`.
  - *Identifier-only fragments* (a DOI, PMID or page range split off from the reference
    above it): `human_is_reference = no`. The parser now attaches such lines to the
    preceding reference, so new samples should not contain them.
  - Page range and journal are checked as well as title, first author and year; a wrong
    page range or journal is `wrong_metadata`.
- Agreement: `kappa` reports Cohen's kappa over all verdicts and kappa for `not_found`
  versus the rest, both leaving out RefSentinel's `needs_review` (which has no human label);
  the `not_found` kappa that counts `needs_review` as "not `not_found`" is also given. Then the share
  of RefSentinel `not_found` references the annotator confirmed per model (with a Wilson
  interval), and the confusion counts. Rows marked `unsure`, unlabelled, or not a
  reference are excluded and counted. Ideally two annotators label independently and their
  own kappa is reported too.

## 6. Threats to validity

- **Answers change over time.** Hosted models are updated behind stable names, and outputs
  at temperature 0 are not fully deterministic. Results hold for the model ids and the
  collection dates recorded, not for "the product". One sample per prompt measures a rate
  over prompts, not the variability within a prompt.
- **Web-search models are a different task.** Perplexity's models retrieve sources before
  answering, while the other APIs answer closed-book unless tools are enabled. Report them
  in a separate group or state the difference next to every comparison. Consumer chat apps
  (with browsing, memory and system prompts) can behave differently from the raw API.
- **RefSentinel's own error rates bound what can be claimed.** On the G1 benchmark
  (`bench/results/g1.md`, 763 references) RefSentinel flagged 98.9% [97.5-99.5] of flawed
  references and every invented reference, but returned a false `not_found` on 0.7%
  [0.2-2.4] of real papers, put 6.3% [4.1-9.7] of correct references under some warning,
  and abstained (`needs_review`) on 78 of 221 major-error references, so not every
  fabricated reference ends up as `not_found`. On the held-out chatbot-style set
  (`bench/results/g1-chatbot-heldout.md`, 159 references) false `not_found` was 0.0%
  [0.0-5.1]. Those sets were constructed, not drawn from these answers, so the human sample
  is what licenses a claim about this benchmark; without it, `not_found` rates are RefSentinel
  outputs, not fabrication rates.
- **Extraction.** The heading rule and filter can miss references written as prose ("a
  2019 trial by Smith et al.") or keep non-references. The `human_is_reference` column
  measures the second error on the sample; the first is not measured and pushes counts down.
- **Upstream coverage.** Papers missing from PubMed, Crossref and Europe PMC (some books,
  conference abstracts, very recent or non-English work) come back `not_found` although
  they exist. The manual check catches these on the sample.
- **Retraction status** depends on the date of checking and on the retraction index used;
  record both.
- **Prompt set.** 200 English prompts written by one author in six areas; they invite
  citations explicitly, so rates do not transfer to everyday use where references are not
  requested. Refusals and answers without references are reported, not dropped.
- **Truncation.** An answer cut off by the output limit can lose references; truncated
  answers are counted per model.

## 7. Cost estimate

Prices change; fill in the table from each provider's pricing page on the day of the run.

```
cost(model) = (input_tokens x input_price + output_tokens x output_price) / 1,000,000
              + requests x per_request_fee
```

Before the full run, estimate from a trial with `--limit 10`:

```
estimate(model) = 200 x (mean_input_tokens x input_price + mean_output_tokens x output_price) / 1,000,000
                  + 200 x per_request_fee
```

The mean token counts come from `answers.jsonl` (`input_tokens`, `output_tokens`); after
the run, the report's token totals give the actual figure. Reasoning ("thinking") tokens
are billed as output tokens; for Gemini the harness already adds `thoughtsTokenCount` to
output tokens, and for OpenAI reasoning models `completion_tokens` already includes them.
Some search models charge per request in addition to tokens.

| Model id | Input price (per 1M tokens) | Output price (per 1M tokens) | Per-request fee | Price checked on |
|---|---|---|---|---|
| openai: | | | | |
| anthropic: | | | | |
| gemini: | | | | |
| perplexity: | | | | |
| groq: | | | | |

## 8. API terms checklist (confirm before publishing)

The items below are questions to check against each provider's current terms, not
statements of what the terms say. Record the URL and date of the terms version checked.

For each of OpenAI, Anthropic, Google (Gemini API), Perplexity and Groq:

- [ ] Do the API terms or usage policies allow publishing benchmark results and comparisons
      that name the provider and the model?
- [ ] Is there any restriction on publishing raw model outputs (the answers), in full or
      in excerpts, and does attribution need to be given?
- [ ] Who owns the outputs, and may they be redistributed in a public dataset (for example
      `answers.jsonl`) and under which licence?
- [ ] Are there restrictions on using outputs to develop or evaluate competing models, and
      does publishing a dataset of outputs fall under them?
- [ ] Do the terms restrict automated or high-volume querying, or benchmarking, beyond the
      published rate limits?
- [ ] For Perplexity: may the retrieved source lists (`citations`, `search_results`) be
      redistributed?
- [ ] For Groq: the hosted models are third-party open-weight models; does the model's own
      licence add conditions on publishing outputs or results?
- [ ] Do any of the prompts or outputs fall under the providers' data retention settings
      in a way that matters for the account used (for example zero-retention options)?
- [ ] Is the account used a personal or organisational account, and do the organisation's
      own policies allow publishing?

### Groq: checked 2026-12-21

Pages read: Groq Services Agreement and legal index (last modified 22 June 2026,
<https://console.groq.com/docs/legal/services-agreement>), Acceptable Use Policy (effective
15 October 2025, <https://console.groq.com/docs/legal/ai-policy>), the model list
(<https://console.groq.com/docs/models>), and the Hugging Face model cards for
`openai/gpt-oss-120b` and `Qwen/Qwen3.8-27B`.

- No clause found that prohibits benchmarking or publishing results that name Groq and the
  model. The website terms of use say API use is governed by the Services Agreement, not by them.
- The Services Agreement treats outputs as customer data, and the customer is responsible
  for their use. It asks customers to "use discretion before relying on, publishing" output.
  Section 8.1, read in full on 2026-12-23, says the customer "retains all Intellectual
  Property Rights in Customer Data (including in Inputs and Outputs)". No clause limits
  publishing or redistributing outputs beyond the caution above. Section 6.3(e) bars using
  the service to build a competing service; the benchmark answers are published for
  measurement, not as training data for one.
- Outputs must not have provenance or watermark information removed; answers are stored
  as returned.
- The Acceptable Use Policy forbids use beyond published rate limits or across several
  accounts. Collection uses one account, one request at a time, and backs off on HTTP 429.
- `gpt-oss-120b`, `gpt-oss-20b` and Qwen3.8-27B are released under Apache-2.0. The model
  cards add no conditions on publishing outputs; the licence files themselves were not
  re-read. The gpt-oss card says its full reasoning trace is not meant for end users, so
  only the final answer text is checked and published.
- `qwen/qwen3.8-27b` is a Groq preview model ("intended for evaluation purposes only"), so
  its exact id and the collection date are recorded with the results.

Not checked: OpenAI, Anthropic, Google (Gemini API) and Perplexity terms, because no
results from those providers have been collected.

Also before publishing:

- [ ] The prompt file hash in the report matches the frozen hash above.
- [ ] Every reference with an upstream failure was re-checked.
- [ ] The human verification sample is labelled and its kappa and `not_found` confirmation
      rate are published next to the rates.
- [ ] Model ids, collection dates, RefSentinel commit and retraction index date are stated.
- [ ] No API key appears in any published file (`grep` the results directory).
