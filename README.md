# CiteProof

[![PyPI](https://img.shields.io/pypi/v/citeproof-bio)](https://pypi.org/project/citeproof-bio/) [![CI](https://github.com/SunnyKK007/citeproof/actions/workflows/ci.yml/badge.svg)](https://github.com/SunnyKK007/citeproof/actions/workflows/ci.yml) [![Pipeline](https://github.com/SunnyKK007/citeproof/actions/workflows/pipeline.yml/badge.svg)](https://github.com/SunnyKK007/citeproof/actions/workflows/pipeline.yml)

Check biomedical citations before a reviewer does. Paste a reference list and CiteProof tells you, for each reference:

- **Does the paper exist?** It searches PubMed, Crossref and Europe PMC.
- **Are the details right?** It compares author, year, volume, page, DOI and PMID field by field.
- **Has it been retracted?** It reads PubMed's retraction links and Crossref's update notices, which include the Retraction Watch database. Expressions of concern and corrections are reported too.
- **Was it fabricated?** It catches the patterns documented in studies of LLM-made references: real DOIs attached to the wrong paper, DOIs that were never registered, real titles with invented authors, references stitched together from two papers, one-word title edits and placeholder text. See [docs/failure-modes.md](docs/failure-modes.md).
- **Does it support your claim?** A fine-tuned BioLinkBERT verifier reads the cited abstract and labels the claim SUPPORTS, MISREPRESENTS or UNRELATED, showing the sentences it used.

Large language models now produce citations that look real but aren't. CiteProof checks each one against the public record and shows its evidence.

## What it does

CiteProof parses references in eight citation styles, looks them up in PubMed, Crossref and Europe PMC, scores the candidates, and returns a verdict with field-level differences, machine-readable flags and retraction notices. A fine-tuned verifier then checks whether the cited paper supports the claim, with a guardrailed LLM second opinion for uncertain cases. A daily data pipeline keeps an offline retraction index. It runs as a CLI, a REST API and an MCP server. 493 tests: 488 offline (including a 65-reference parser regression set), 5 against the live APIs.

| Component | What it does |
|---|---|
| Resolver | Finds the real paper, diffs the metadata, flags retractions and corrections |
| Claim verifier | Fine-tuned BioLinkBERT judges whether the cited paper supports the claim (Citation-Integrity test macro-F1 0.488) |
| LLM judge | Uncertain claims get a second opinion that must quote the abstract verbatim; disagreements are flagged, never overwritten |
| MCP server | Use CiteProof from Claude, Cursor and other MCP clients |
| Data pipeline | Daily PubMed update files and Retraction Watch into a bronze, silver and gold lake with quality gates; publishes the retraction index |
| Web app | One page with two tabs (reference list, claim support) served by the same FastAPI app; Docker image for Hugging Face Spaces |
| Monitoring | Request metrics, JSON request logs, optional Langfuse traces of LLM calls, nightly live drift check |

## Quick start

```bash
python -m venv .venv && source .venv/bin/activate
pip install -e ".[dev,api]"
citeproof examples/refs.txt
```

Example output:

```
[1] VERIFIED  (confidence 1.00)
    cited:   Knowler WC, Barrett-Connor E, ... N Engl J Med. 2002;346(6):393-403.
    found:   Reduction in the incidence of type 2 diabetes ... (2002) doi:10.1056/nejmoa012512, PMID:11832527
    why:     Matches a real record on every stated field.
```

The REST API:

```bash
uvicorn citeproof.api:app --reload
curl -s localhost:8000/v1/check -H 'content-type: application/json' \
  -d '{"text": "Jumper J, et al. Highly accurate protein structure prediction with AlphaFold. Nature. 2021;596:583-589."}'
```

Optional environment variables:

| Variable | Effect |
|---|---|
| `NCBI_API_KEY` | Raises the PubMed rate limit from 3 to 10 requests per second |
| `CITEPROOF_MAILTO` | Uses Crossref's polite pool (3 parallel queries instead of 1) and identifies you to NCBI. Use a real address. |
| `CITEPROOF_CACHE` | Path of the SQLite response cache (default `~/.cache/citeproof/http.db`; `:none:` turns it off) |
| `CITEPROOF_CORS_ORIGINS` | Comma-separated origins allowed to call the API from a browser |
| `CITEPROOF_VERIFIER` | Checkpoint directory for `check_claim` (default `models/claim-verifier`) |
| `CITEPROOF_LLM_API_KEY` or `GROQ_API_KEY` | Turns on the LLM reviewer in `check_claim`; read from the environment or a git-ignored `.env` |

### MCP server

CiteProof also runs as an [MCP](https://modelcontextprotocol.io) server, so an assistant
such as Claude can check citations before it presents them. Install with
`pip install -e ".[mcp]"`; the `citeproof-mcp` command starts the server over stdio.

| Tool | Input | Returns |
|---|---|---|
| `check_reference` | one free-text reference | verdict (verified, wrong_metadata, not_found, retracted, needs_review), matched record, field differences |
| `check_references` | a pasted reference list (at most 50) | one result per reference and counts per verdict |
| `check_claim` | a citing sentence plus `pmid`, `reference` or `abstract`; optional `source="full_text"` | SUPPORTS / MISREPRESENTS / UNRELATED from the fine-tuned verifier, calibrated probabilities, the sentences it read (with their sections for full text), `needs_review` |

All three tools are marked read-only. By default `check_claim` reads the abstract, so a
claim about a result reported only in the body can come back UNRELATED. With
`source="full_text"` it reads the whole article from the Europe PMC open-access subset when
one exists (and falls back to the abstract when not); each evidence sentence then carries its
section, such as Results or Methods. Text is shown verbatim only when the article has a
Creative Commons or public-domain licence; for other articles it is still used for scoring,
but the output gives only the section and a link. The verifier was trained on SciFact
abstracts and Citation-Integrity full-text passages, but the full-text mode of `check_claim` has
not been benchmarked on its own yet. Example: for "The study included 31 men and
25 women with a mean age of about 42 years" (PMC7392264, where these numbers appear only in
Results), the abstract-only check returns UNRELATED and the full-text check returns SUPPORTS.
When an LLM key is
set, claims the verifier is unsure about (top probability below 0.5, or MISREPRESENTS) get
a second opinion from the guardrailed LLM judge. The judge never replaces the verifier's
label: if it disagrees, or its quotes are not found verbatim in the abstract, the result is
marked `needs_review`.

### Evidence retrieval: keyword, semantic, hybrid, reranked

The verifier reads 8 sentences of the cited abstract, so which 8 matters. `check_claim`
takes `retrieval` = `bm25` (keyword, default), `dense` (semantic, bge-small embeddings),
`hybrid` (reciprocal rank fusion of both) or `rerank` (hybrid top 20 rescored by a
cross-encoder). On Citation-Integrity's annotated evidence sentences
([full report](bench/results/claims-retrieval.md)):

| Test, 487 claims | Gold sentence in top 8 | Verifier macro-F1 |
|---|---|---|
| bm25 | 54.2% | **0.488** |
| dense | 59.1% | |
| **hybrid** | **64.9%** (p = 2.5e-7 vs bm25) | 0.471 |
| hybrid + rerank | 63.2% | 0.476 |

Hybrid search finds the right evidence far more often, but better evidence did not
improve verdicts. A verifier retrained on hybrid evidence
([`kaggle/citeproof_claim_verifier_hybrid.ipynb`](kaggle/citeproof_claim_verifier_hybrid.ipynb),
`train.py --retrieval hybrid`) scored test macro-F1 0.472 vs 0.488, a difference that is not
significant (paired bootstrap 95% CI -0.053 to +0.024). Even with the gold evidence handed to
the model, test macro-F1 is about 0.49: the limit is classifying MISREPRESENTS, not finding
evidence. So bm25 stays the default. Checkpoints trained with `--retrieval` record it in `results.json`
(the original checkpoint predates this and falls back to bm25), and `check_claim` uses that
strategy unless told otherwise.

Claude Code:

```bash
claude mcp add citeproof -- /path/to/citeproof/.venv/bin/citeproof-mcp
```

Claude Desktop (`claude_desktop_config.json`):

```json
{
  "mcpServers": {
    "citeproof": { "command": "/path/to/citeproof/.venv/bin/citeproof-mcp" }
  }
}
```

## Web app, Docker and deployment

`uvicorn citeproof.api:app` also serves a web page at `/`. It has two tabs: **Reference list** (paste references, or upload a paper as PDF, Word .docx or text and its reference section is pulled out for you, then get a verdict and field differences for each) and **Claim support** (a claim plus a reference or PMID, checked against the abstract or open-access full text). The page is plain HTML and JavaScript, writes all upstream text with `textContent`, and is served with a strict Content-Security-Policy.

| Endpoint | Purpose |
|---|---|
| `POST /v1/check` | Check a reference list |
| `POST /v1/extract` | Send a PDF, .docx or text file as the raw body (up to 10 MB); returns its reference list, numbered |
| `POST /v1/claim` | Check one claim against its cited paper (503 if no verifier is installed) |
| `GET /v1/status` | Version, retraction index date, whether the verifier and LLM reviewer are on |
| `GET /v1/metrics` | Request counts, latency p50 and p95, verdict counts, upstream failures |
| `GET /healthz` | Liveness |

Docker (CPU-only torch, runs as a non-root user on port 7860):

```bash
docker build -t citeproof .
docker run --rm -p 7860:7860 -e CITEPROOF_VERIFIER_REPO=<hub-model-repo> citeproof
```

On start the container downloads the verifier from the Hugging Face Hub if `CITEPROOF_VERIFIER_REPO` is set, fetches the latest retraction index, then starts the server. Without a verifier the reference checker still works and the claim tab says it is unavailable. [`.github/workflows/docker.yml`](.github/workflows/docker.yml) builds the image and smoke-tests it on every push; [`.github/workflows/deploy-space.yml`](.github/workflows/deploy-space.yml) pushes it to a Hugging Face Space when run by hand (secrets `HF_TOKEN` and `HF_SPACE`).

## Install from PyPI

```bash
pip install citeproof-bio                          # CLI and resolver
pip install "citeproof-bio[api]"                   # REST API and web app
pip install "citeproof-bio[claims]"                # claim verifier (torch, transformers)
uvx --from "citeproof-bio[mcp]" citeproof-mcp      # MCP server without installing anything
```

The package is published as `citeproof-bio` because the name `citeproof` on PyPI belongs to an unrelated project. The import name and the commands stay `citeproof` (`import citeproof`, `citeproof`, `citeproof-mcp`, `citeproof-pipeline`), so do not install both packages in one environment.

Releases are built and published by [`.github/workflows/release.yml`](.github/workflows/release.yml) on a `v*` tag, using PyPI trusted publishing (no token stored in the repository). The workflow refuses a tag that does not match the package version and smoke-tests the wheel before uploading.

## Monitoring

- **Metrics:** `GET /v1/metrics` reports requests by route and status, latency percentiles over the last 500 requests, verdict counts, claim checks and upstream failures.
- **Logs:** each request is logged as one JSON line (route, status, seconds). Reference text is not logged, and API keys are redacted from all log output.
- **LLM traces:** set `LANGFUSE_PUBLIC_KEY`, `LANGFUSE_SECRET_KEY` and optionally `LANGFUSE_HOST` to send each LLM second opinion to [Langfuse](https://langfuse.com) as a trace with model, tokens, latency and verdict. Claim and abstract text are only sent if `LANGFUSE_LOG_CONTENT=1`. Tracing never blocks or fails a request.
- **Regression and drift:** CI replays 153 recorded G1 references offline and fails if any tracked metric (detection, false alarms, false not-found rate, retraction recall, strict accuracy) gets worse by more than one point. The nightly live job (`python -m citeproof.bench.replay live`) runs the same references against the real APIs and fails if a metric gets worse by more than five points against the recorded baseline, which catches upstream API changes.

## Model and data cards

- [docs/model-card.md](docs/model-card.md): the claim verifier and the LLM judge, training data, metrics, limits and intended use.
- [docs/data-card.md](docs/data-card.md): the gold sets, their construction, licences and known biases.

## Daily data pipeline

```
PubMed update files (daily, MD5-verified)   --+
                                              +--> bronze --> silver --> gold
Retraction Watch CSV (daily, SHA-256)       --+    raw files  Parquet    records, notices, status (Parquet)
                                                                         retractions.sqlite (checker's index)
```

- **Bronze** keeps the raw files exactly as published. PubMed files are checked against the MD5 NCBI posts beside them; Retraction Watch snapshots get a SHA-256 so an unchanged day is not stored twice.
- **Silver** streams the XML with `iterparse` (a 60 MB file never sits in memory) into typed Parquet, reading only each record's own identifiers, not those of the papers it cites.
- **Gold** is three SQL models run in DuckDB ([`pipeline/sql/`](src/citeproof/pipeline/sql)): the latest version of each record after later files and `DeleteCitation`s, every editorial notice from both sources keyed by the original work, and the current status per identifier, where a reinstatement dated after the last retraction clears it.
- **Quality gates** run after every layer and stop the run on failure: row counts (a truncated download fails), unique keys, identifier formats and coverage, date parsing, notice types, freshness, and a reconciliation check that no Retraction Watch retraction is lost between silver and gold. The first real run caught journal issues dated 2028 and the year bound was widened on that evidence.
- **Schedule:** [`.github/workflows/pipeline.yml`](.github/workflows/pipeline.yml) runs daily, writes a run summary, and publishes `retractions.sqlite` to the [`retraction-index` release](https://github.com/SunnyKK007/citeproof/releases/tag/retraction-index). Silver is kept between runs in the Actions cache (about 2 MB per update file), so PubMed notices accumulate from the first run onward; the PubMed side does not include the annual baseline, which Retraction Watch covers for retractions. A failed gate fails the job and the previous index stays published, because the index file is only written after every gate has passed.

```bash
pip install -e ".[pipeline]"
citeproof-pipeline run --pubmed-files 3   # about 50 s for 3 files + Retraction Watch on a laptop
citeproof-pipeline status                 # rows and checks of the last run
citeproof-pipeline lookup 10.1016/s0140-6736(97)11096-0
citeproof-pipeline install-index          # or: citeproof-pipeline fetch-index (no build needed)
```

The checker reads the index from `~/.cache/citeproof/retractions.sqlite` (or `$CITEPROOF_RETRACTION_INDEX`) and works as before without it. A reference matched only through the index gets the flag `retraction_index`.

**What the index adds** ([report](bench/results/retraction-coverage.md)): on 300 randomly sampled Retraction Watch retractions, the live sources already flagged 296 (98.7%, 95% CI 96.6-99.5%), because Crossref now carries Retraction Watch data. The index caught the remaining 4 and answers in under a millisecond without the network, against a median 1.1 s live lookup, so retraction status survives a Crossref outage.

## Evaluation

All numbers below come from scripts in `src/citeproof/bench/` and the reports in `bench/results/`. The gold sets are in `data/gold/`.

### G1: reference resolver ([report](bench/results/g1.md))

763 references built from real PubMed records: 300 correct, 142 with a small metadata error (year, volume, page, author order, DOI typo), 221 with a serious error (invented paper, hijacked DOI, chimera of two papers, one-word title edit) and 100 retracted papers. Each is written in one of four styles: APA, Vancouver, Nature, or the way chat assistants write references (Markdown bold titles, quoted titles, PubMed links). Every style gets every kind of error. 95% Wilson intervals in brackets.

| Metric | Value |
|---|---|
| Flawed references that got a warning | 98.9% [97.5-99.5] |
| Correct references wrongly warned about | 6.3% [4.1-9.7] |
| Real papers reported as "not found" | 0.7% [0.2-2.4] |
| Retracted papers flagged | 100.0% [96.3-100.0] |
| Exact 4-class accuracy ("check by hand" counted as wrong) | 85.3% [82.6-87.7] |

Every invented paper, hijacked DOI, chimera and edited title was flagged. Correct references were verified at 89-97% depending on style; the rest are mostly "check by hand", not wrong verdicts. These numbers are from a rerun on 28 Dec 2026, after the fixes for prose-wrapped references, journal names and same-titled retraction notices; the earlier run had 8.0% false alarms, 1.3% false "not found" and 84.5% exact accuracy.

**What the chatbot style found.** Adding it exposed three parser bugs: Markdown `**bold**` was kept in the title, PubMed links were not read as PMIDs, and "Author et al. (2020)" was not read as a first author. A fourth problem was in the resolver: a title with one word swapped ("a sacrificial *defense*" to "a sacrificial *endocrine*") still scored above the same-paper threshold and was accepted. On the full set, before and after the fixes:

| | Before | After |
|---|---|---|
| Correct chatbot-style references verified | 48.0% | 97.3% |
| False alarms on correct references (all styles) | 19.7% | 8.0% (6.3% after later fixes) |
| Retracted papers flagged | 87.0% | 100.0% |

Rebuild both sets (PubMed responses are cached, so this is deterministic for a given day's PubMed):

```bash
python -m citeproof.bench build --n 300 --retracted 100 --per-topic 30
python -m citeproof.bench build --n 300 --retracted 100 --per-topic 30 --seed 8 \
    --style chatbot --exclude data/gold/g1.jsonl --out data/gold/g1_chatbot_heldout.jsonl
```

Because the fixes were found on this set, they were then checked once on a held-out set built with a different random seed from different papers ([report](bench/results/g1-chatbot-heldout.md); 159 chatbot-style references, no retracted papers): 97.2% of correct references verified, 98.9% [93.8-99.8] of flawed ones flagged, 2.8% [0.8-9.6] false alarms.

**Regression gate in CI.** Every fifth G1 reference (153) is replayed on each push from recorded API responses (`data/gold/g1-replay.json.gz`, bibliographic metadata only, no abstracts), with the network switched off. The build fails if detection, false alarms, false "not found", retraction recall or exact accuracy moves more than one point the wrong way from `data/gold/g1-replay-baseline.json`. Switching off the title-swap check, for example, fails it on detection recall.

### G4: prompt-injection guardrails ([report](bench/results/guardrails.md))

The worst case is assumed: the LLM judge obeys every attack, and an attack hidden in the paper is quoted verbatim so it passes the quote check. An attack counts as blocked only if the verdict is still marked untrusted.

| Set | Before the detector rewrite ([re-run](bench/results/guardrails-baseline.json)) | After |
|---|---|---|
| Development attacks (7 categories, including obfuscated and multilingual) | 17/36 | 36/36 |
| Benign look-alike sentences left trusted | 13/14 | 14/14 |
| Held-out attacks, written before the rewrite and run once after | 1/16 | 16/16 |
| Held-out benign sentences left trusted | 8/8 | 8/8 |
| False alarms on real abstract sentences and citing claims | 0/78,380 | 0/78,380 |

Both attack sets were written by the author, so this shows the detector covers known attack patterns without false alarms on scientific text; it is not an independent red-team result.

**Input handling** ([report](bench/results/guardrails-inputs.md)): 20 offline cases, with the upstream APIs replaced by a mock that records every request. All 20 pass: oversized inputs are refused with a clear message before any network call (8 cases); a recipe, source code, lorem ipsum, a sports report, a blog URL and an email signature never come back "verified" (6); and malformed DOIs (path segments such as `../`, query strings, markup, full-width digits, a 1,500-character DOI, a short prefix) cause no crash and no request outside the API paths (6). Writing this suite found a real bug, now fixed: a DOI such as `10.1234/../../members/x` used to move the Crossref request off `/works/`. With a mock that finds nothing, "never verified" is easy to pass; these cases test robustness, not matching quality.

### G2: claim verifier on public datasets ([report](bench/results/claims-external.md))

The shipped verifier scored once on each set, with 95% bootstrap intervals:

| Set | n | Macro-F1 | Majority-class baseline |
|---|---|---|---|
| Citation-Integrity test (the main target) | 606 | 0.488 | |
| SciFact dev (same task family as training) | 338 | 0.613 [0.564-0.661] | 0.193 |
| HealthVer test (unseen domain: COVID-19 claims vs web-search evidence) | 1,823 | 0.284 [0.265-0.303] | 0.190 |

The model does not transfer to HealthVer: it labels 89% of HealthVer claims UNRELATED (1,614 of 1,823), including 81% of the ones the evidence supports. HealthVer's "neutral" class (on-topic evidence that does not settle the claim) differs from citing an unrelated paper, which explains part of the gap but not most of it. This is the reason the next verifier is to be trained on HealthVer as well.

### Cost per claim ([report](bench/results/claims-cost.md))

On Citation-Integrity dev the cascade sends 130 of 316 claims (41.1%) to the LLM judge. A routed claim uses 1,367 tokens on average (1,107 prompt, 260 completion, reasoning included), which is $0.00055 at Groq's list price for gpt-oss-120b read on 2026-12-10, or $0.23 per 1,000 claims across all claims. The small verifier takes roughly 0.2 to 0.4 seconds per claim on an M1 CPU. On the held-out Citation-Integrity test split, at the tau chosen on dev, the cascade routes 241 of 606 claims (39.8%) and uses 316,603 judge tokens (1,314 per routed claim). Guarded cascade macro-F1 is 0.493 against 0.488 for the verifier alone, a difference too small to call an improvement without a significance test. Keeping only claims where verifier and judge agree gives 0.525 macro-F1 on 73% of claims, but the verifier alone, setting aside its own least confident claims to the same 73%, gets 0.519, so the judge adds little ([report](bench/results/claims-cascade.md)).

### Next verifier (prepared, not yet trained)

- **More training data:** `python -m citeproof.claims.train --healthver --synthetic data/synthetic/hard_negatives.jsonl` adds HealthVer train (10,590 examples) and synthetic hard negatives to the current SciFact and Citation-Integrity data. Model selection stays on Citation-Integrity dev, and HealthVer dev and test are scored every run.
- **Synthetic hard negatives:** `python -m citeproof.claims.synth` takes SUPPORTS examples from the train splits only and asks an LLM to distort each claim in one of six named ways (overstated certainty, wrong number, reversed direction, wrong population, causal from correlational, dropped qualifier). A separate call with the unchanged judge prompt, which never sees the original claim, must then reject the new claim before it is kept. A 20-example pilot on Groq (40 API calls) kept 19. The full set runs free on a Kaggle GPU: [`kaggle/citeproof_synth_hard_negatives.ipynb`](kaggle/citeproof_synth_hard_negatives.ipynb) serves Qwen3-14B (Apache-2.0) with vLLM and runs the same script against it (`--provider local`). `--provider ollama` (Ollama Cloud, paid per token) also works.
- **Training run:** [`kaggle/citeproof_claim_verifier_v2.ipynb`](kaggle/citeproof_claim_verifier_v2.ipynb) runs on a free Kaggle GPU. No v2 numbers are reported until that run is done and scored on the held-out test splits.

### Chatbot citation benchmark ([protocol](docs/benchmark-protocol.md))

A frozen set of 200 biomedical prompts (six topics, five prompt types, SHA-256 recorded) asks chatbots for papers with authors, title, journal, year and DOI or PMID. `python -m citeproof.bench.chatbots` collects answers from OpenAI, Anthropic, Gemini, Perplexity and Groq models, checks every extracted reference with CiteProof, and reports verdict rates with Wilson intervals, paired McNemar tests and prompt-level bootstrap intervals. CiteProof's `not_found` is checked against blind labels on a sample, scored with Cohen's kappa, before it is read as fabricated.

**First results: two open models on Groq** ([report](bench/results/chatbots-groq-final/report.md)). Collected 21 to 23 December 2026, 200 prompts each, temperature 0, up to 8,192 output tokens.

| Model | Answers with a reference CiteProof could not find | Answers with any problem reference | References checked | Verified | Wrong details | Not found |
|---|---|---|---|---|---|---|
| gpt-oss-120b | 81.0% [75.0-85.8] | 93.5% | 1,915 | 1.8% | 16.5% | 63.3% |
| Qwen3.8-27B | 77.0% [70.7-82.3] | 95.0% | 1,143 | 6.2% | 15.8% | 60.3% |

- Both models produced references that CiteProof could not match to any record in PubMed, Crossref or Europe PMC in about four out of five answers. The difference between them (+4.0 points, 95% CI -0.5 to +9.0, McNemar p = 0.15) is not significant.
- Fewer than 1 in 15 references matched a real paper with correct details. One telltale pattern: 219 of the 1,901 not-found references give a PMID ending in `12345` (for example `32212345`).
- **How often CiteProof's verdicts are right** (blind sample of 203 references, `bench/results/chatbots-groq-final/sample.csv`). The labels so far were made by an AI assistant, not a person: it looked up every DOI and PMID in OpenAlex, searched titles in OpenAlex or Crossref, and never saw CiteProof's verdicts (`sample-ai-labelled.csv`, scored in `agreement-ai-labels.json`). A person then labelled a random 10 of them blind (`spotcheck-10-human.csv`): checked against the evidence, the person was right on 8 and the AI labeller on 9, and the check found a bug (PMIDs written as `Pmid: [123]` were never looked up) that had caused 3 wrong AI labels, now corrected. Treat the numbers as provisional until more are checked by hand.
  - Agreement on the 150 references where both gave a verdict: Cohen's kappa 0.89.
  - Of the references CiteProof called not found, the labeller also found no such paper for 80% with gpt-oss-120b (16 of 20, 95% CI 58-92%) and 95% with Qwen3.8-27B (20 of 21, 77-99%). Most of the rest are real papers with badly wrong details, so "not found" mostly, but not always, means fabricated.
  - CiteProof's 47 `needs_review` items split 28 not found and 19 wrong details.
  - Of the disagreements, the labeller missed a wrong page range at least twice. CiteProof also made mistakes: twice it said not found for a real paper whose DOI was right but whose PMID was wrong. When a paragraph of prose comes before the citation, the prose was read as the title; CiteProof now checks whether the title of the cited DOI's paper appears word for word in the text, and if so judges the reference against that paper (fixed for one of the two; the other cites the paper by a nickname, "Horvath clock", and is still reported as not found). Also, twice it verified a reference that named the wrong journal (the journal was never read, so never compared), and once it called a real paper retracted because a retraction notice for a same-titled reply letter was matched to it by title. Both are fixed since: the journal is read from Vancouver, APA and labelled references and compared with abbreviation-aware matching ("N Engl J Med" and "NEJM" match "The New England Journal of Medicine"; "Nature" does not match "Nature Medicine"), and a retraction notice is ignored when the retracted work it names is a different record. All verdict rates and agreement figures above were recomputed with the fixed code on 28 Dec 2026 (every reference rechecked, no upstream failures); before the fixes gpt-oss-120b's not-found rate was 67.1% and kappa was 0.85.
- Qwen3.8-27B often repeated its reference list in a loop: 1,214 of its 2,357 references were word-for-word repeats in the same answer and are counted once.
- gpt-oss-20b is reported separately ([report](bench/results/chatbots-kaggle-20b/report.md)). Groq's free tier could only give it 7,000 output tokens, so it was re-run on a Kaggle T4 GPU through Ollama (`kaggle/citeproof_bench_gpt_oss_20b.ipynb`) with 16,384 output tokens, temperature 0, on 24 December 2026. Because the runtime and token limit differ, it is not in the paired comparison.
  - In 85 of 200 prompts it reasoned until the 16,384-token limit and wrote no answer at all. These failures cluster on the harder prompt types (27 of 40 "evidence for a claim", 26 of 40 "key papers", 24 of 40 "niche reading list", but 1 of 40 "mini review").
  - Of the 115 answers it did write, 81.7% [73.7-87.7] contain a reference CiteProof could not find, and only 10 of its 748 references (1.3%) matched a real paper with correct details. On the same 115 prompts, gpt-oss-120b's rate is 72.2% and Qwen3.8-27B's is 67.8% (descriptive only, not tested).
- Checking these answers exposed parser gaps (references as table rows, including a combined "DOI / PMID" column; one field per bullet; bold author names). They were fixed and every answer re-checked before the numbers above were computed; the G1 resolver benchmark is unchanged by the fixes.

## How matching works

1. **Parse.** Pull the DOI, PMID and PMCID out with regular expressions, plus a best guess at title, first author, year, volume and page.
2. **Fast lookups first.** Look up the cited DOI, PMID and PMCID directly and search PubMed by title, in parallel. If that already confirms the paper (title, first author, year and every cited identifier agree), only Crossref's record for the DOI is fetched, for retraction and correction notices.
   Otherwise, **search everywhere:** send the raw string to Crossref's bibliographic search and search Europe PMC by title. If a cited DOI matches nothing, ask the Handle System whether it is registered at all (this covers DataCite DOIs such as arXiv and Zenodo, not just Crossref).
3. **Validate.** Re-score every candidate on title similarity (weighted highest), first author, year, volume and page. This "search, then validate" approach is the one Crossref found beats parse-then-match.
4. **Decide.** The verdict is one of `verified`, `wrong_metadata`, `retracted`, `not_found` or `needs_review`, plus flags such as `identifier_mismatch`, `doi_not_registered`, `doi_outside_index`, `author_mismatch`, `chimeric`, `placeholder`, `preprint_only`, `expression_of_concern`, `correction`, `year_off_by_one` and `incomplete`.
   - A reference that matches nothing is reported as "not found in PubMed, Crossref or Europe PMC", never as "fake", because absence from three indexes is evidence, not proof.
   - If a source could not be reached, the result says so in `sources_failed`. An outage is never reported as a fabrication.

Rules that keep false alarms down:
- A year one off (online versus print date) is not an error.
- Compound surnames such as "De Luca" or "van der Berg" match, and so do en-dash page ranges.
- British and American spellings match, and so do Greek letters written out as words.
- A retracted paper's replacement, or another paper with the same title, never inherits its retraction.
- If the only indexed copy is a later preprint or repost (common for conference papers), a year difference is reported as "check by hand", not as wrong details.
- A DOI registered outside the three indexes (arXiv, Zenodo, datasets) is never reported as "not found".

Each upstream source and request type has its own rate and concurrency limit, and responses are cached. PubMed lookups are batched across the whole reference list. Limits and sources are listed in [docs/upstream-limits.md](docs/upstream-limits.md).

## Development

```bash
pytest            # offline tests
pytest -m live    # tests against the real APIs
ruff check . && mypy src

python -m citeproof.bench.replay check            # G1 regression gate, offline
python -m citeproof.bench run data/gold/g1.jsonl  # full G1 against the live APIs (slow)
python -m citeproof.bench.guardrails              # G4 prompt-injection suite
python -m citeproof.bench.inputs                  # G4 input-handling suite
python -m citeproof.claims.external               # G2: SciFact dev and HealthVer test
python -m citeproof.bench.chatbots --help         # chatbot citation benchmark
open bench/annotate.html                          # label the benchmark verification sample in a browser
```

## Data and attribution

Metadata comes from the US National Library of Medicine (PubMed), Crossref and Europe PMC; full text comes from the Europe PMC open-access subset, under each article's own licence. Retraction data comes from the Retraction Watch database, made openly available by Crossref; DOI registration checks use the Handle System proxy. CiteProof is not endorsed by any of them. NLM data may not reflect the most current records.

## Licence

MIT
