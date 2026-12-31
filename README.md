# RefSentinel

[![PyPI](https://img.shields.io/pypi/v/refsentinel)](https://pypi.org/project/refsentinel/) [![CI](https://github.com/SunnyKK007/citeproof/actions/workflows/ci.yml/badge.svg)](https://github.com/SunnyKK007/citeproof/actions/workflows/ci.yml) [![Docker](https://github.com/SunnyKK007/citeproof/actions/workflows/docker.yml/badge.svg)](https://github.com/SunnyKK007/citeproof/actions/workflows/docker.yml) [![Pipeline](https://github.com/SunnyKK007/citeproof/actions/workflows/pipeline.yml/badge.svg)](https://github.com/SunnyKK007/citeproof/actions/workflows/pipeline.yml) [![License: MIT](https://img.shields.io/badge/license-MIT-blue)](LICENSE)

**Check biomedical citations before a reviewer does.** Paste a reference list, upload a paper or drop in your BibTeX file, and RefSentinel checks every reference against PubMed, Crossref and Europe PMC. It tells you which papers are real, which have wrong details, which it cannot find anywhere, and which have been retracted, and it shows the evidence for each verdict.

**Try it live: [refsentinel.onrender.com](https://refsentinel.onrender.com)** (free hosting; the first visit after a quiet spell takes about a minute to wake up).

<p align="center">
  <img src="docs/assets/how-it-works.svg" alt="Four references go in. RefSentinel parses each one, looks it up in PubMed, Crossref, Europe PMC and a retraction index, compares every field, and returns verified, wrong details, not found or retracted." width="100%">
</p>

```bash
pip install refsentinel
refsentinel refs.txt
```

## Contents

- [Why this exists](#why-this-exists)
- [What RefSentinel checks](#what-refsentinel-checks)
- [See it work](#see-it-work)
- [Quick start](#quick-start)
- [How it works](#how-it-works)
- [Results](#results)
- [Ways to use it](#ways-to-use-it)
- [Monitoring](#monitoring)
- [Project layout](#project-layout)
- [Development](#development)
- [Known limits](#known-limits)
- [Data, attribution and licence](#data-attribution-and-licence)

## Why this exists

Chat assistants now write references that look real but are not. A made-up paper usually has a plausible title, real-sounding authors, a real journal and a DOI or PMID in the right format, so it is hard to spot by eye. In RefSentinel's own benchmark, two open models answering 200 biomedical questions each cited at least one paper that could not be found in PubMed, Crossref or Europe PMC in about **four out of five answers** ([results](#chatbot-citation-benchmark)).

A wrong citation in a thesis, grant or paper costs time and credibility. Checking references by hand means opening every DOI, searching every title and comparing every field. RefSentinel does that work in seconds and shows what it found, so a person can make the final call.

## What RefSentinel checks

| Question | How RefSentinel answers it |
|---|---|
| **Does the paper exist?** | Searches PubMed, Crossref and Europe PMC by DOI, PMID, PMCID and title. |
| **Are the details right?** | Compares title, first author, year, journal, volume, pages, DOI and PMID field by field, and shows each difference. |
| **Has it been retracted?** | Reads PubMed's retraction links and Crossref's update notices, which include the Retraction Watch database, plus an offline retraction index rebuilt daily. Expressions of concern and corrections are reported too. |
| **Was it fabricated?** | Catches the patterns documented in studies of LLM-made references: real DOIs attached to the wrong paper, DOIs that were never registered, real titles with invented authors, references stitched together from two papers, one-word title edits and placeholder text ([failure modes](docs/failure-modes.md)). |
| **Does the paper support the claim?** | A fine-tuned BioLinkBERT verifier reads the cited abstract (or open-access full text) and labels the citing sentence SUPPORTS, MISREPRESENTS or UNRELATED, showing the sentences it used. |

Every reference gets one verdict:

| Verdict | Meaning | What to do |
|---|---|---|
| `verified` | A real record matches every field the reference states. | Nothing. |
| `wrong_metadata` | The paper exists, but some details differ (for example the year or first page). | Fix the fields listed under "differs". |
| `not_found` | No record in PubMed, Crossref or Europe PMC matches. | Treat it as possibly fabricated and look for the real source. |
| `retracted` | The paper exists but has been retracted. | Do not cite it as evidence. |
| `needs_review` | The evidence is mixed, for example a close match where only a later preprint is indexed. | Check by hand. |

Each result also carries machine-readable flags such as `identifier_mismatch`, `doi_not_registered`, `author_mismatch`, `chimeric`, `placeholder`, `expression_of_concern` and `correction`.

RefSentinel never calls a reference "fake". A paper missing from three indexes is evidence, not proof, so the verdict is "not found in PubMed, Crossref or Europe PMC". If a source could not be reached, the result says so in `sources_failed`, and an outage is never reported as a fabrication.

## See it work

<p align="center">
  <img src="docs/assets/cli-demo.svg" alt="Running refsentinel on four references prints verified, wrong details with the year and first page that differ, not found, and retracted, then a summary line." width="100%">
</p>

This is the real output for [`examples/refs.txt`](examples/refs.txt): a correct NEJM trial, the AlphaFold paper cited with the wrong year and first page, an invented paper, and the retracted 1998 Lancet paper on MMR vaccine and autism.

## Quick start

**Install from PyPI** (Python 3.11 or newer):

```bash
pip install refsentinel                          # command line and resolver
pip install "refsentinel[api]"                   # adds the REST API and web app
pip install "refsentinel[claims]"                # adds the claim verifier (torch, transformers)
uvx --from "refsentinel[mcp]" refsentinel-mcp      # MCP server without installing anything
```

The package is published as `refsentinel` because the name `refsentinel` on PyPI belongs to an unrelated project. The import name and the commands stay `refsentinel` (`import refsentinel`, `refsentinel`, `refsentinel-mcp`, `refsentinel-pipeline`), so do not install both packages in one environment.

**Check a reference list from the command line:**

```bash
refsentinel refs.txt              # one reference per line or numbered list
refsentinel paper.bib             # a BibTeX file from Overleaf, Zotero or Mendeley
cat refs.txt | refsentinel        # or pipe it in
refsentinel --json refs.txt       # machine-readable output
```

**Open the web app:**

```bash
pip install "refsentinel[api]"
uvicorn refsentinel.api:app
# then open http://localhost:8000
```

**Work on the code:**

```bash
git clone https://github.com/SunnyKK007/citeproof && cd citeproof
python -m venv .venv && source .venv/bin/activate
pip install -e ".[dev,api]"
refsentinel examples/refs.txt
```

Optional environment variables:

| Variable | Effect |
|---|---|
| `NCBI_API_KEY` | Raises the PubMed rate limit from 3 to 10 requests per second |
| `REFSENTINEL_MAILTO` | Uses Crossref's polite pool (3 parallel queries instead of 1) and identifies you to NCBI. Use a real address. |
| `REFSENTINEL_CACHE` | Path of the SQLite response cache (default `~/.cache/refsentinel/http.db`; `:none:` turns it off) |
| `REFSENTINEL_CORS_ORIGINS` | Comma-separated origins allowed to call the API from a browser |
| `REFSENTINEL_VERIFIER` | Checkpoint directory for `check_claim` (default `models/claim-verifier`) |
| `REFSENTINEL_LLM_API_KEY` or `GROQ_API_KEY` | Turns on the LLM reviewer in `check_claim`; read from the environment or a git-ignored `.env` |

## How it works

### The big picture

<p align="center">
  <img src="docs/assets/architecture.svg" alt="Command line, web app, REST API and MCP server all call one RefSentinel package that parses, resolves and judges each reference against PubMed, Crossref, Europe PMC and a daily retraction index." width="100%">
</p>

Everything runs in one Python package. The command line, the web app, the REST API and the MCP server all call the same resolver, so they always give the same verdict. Responses from the public APIs are cached in SQLite, and every source has its own rate and concurrency limit ([upstream limits](docs/upstream-limits.md)).

### Checking one reference, step by step

```mermaid
flowchart TD
    A["Reference text"] --> B["1. Parse<br/>DOI, PMID, PMCID, title, author,<br/>year, journal, volume, pages"]
    B --> C["2. Fast lookups in parallel<br/>DOI, PMID, PMCID, PubMed title search"]
    C --> D{"All fields<br/>agree?"}
    D -- yes --> E["Fetch Crossref record<br/>for retraction and correction notices"]
    D -- no --> F["Search everywhere<br/>Crossref bibliographic search,<br/>Europe PMC, DOI Handle System"]
    F --> G["3. Validate every candidate<br/>title weighted highest, then author,<br/>year, journal, volume, page"]
    E --> H["4. Decide"]
    G --> H
    H --> V1["verified"]
    H --> V2["wrong_metadata<br/>+ field differences"]
    H --> V3["not_found"]
    H --> V4["retracted"]
    H --> V5["needs_review"]
```

1. **Parse.** Pull the DOI, PMID and PMCID out with regular expressions, plus a best guess at title, first author, year, journal, volume and page. Eight styles are handled, including Vancouver, APA, Nature and the way chat assistants write references (Markdown bold titles, quoted titles, PubMed links, tables).
2. **Fast lookups first.** Look up the cited DOI, PMID and PMCID directly and search PubMed by title, in parallel. If that already confirms the paper (title, first author, year and every cited identifier agree), only Crossref's record for the DOI is fetched, for retraction and correction notices. Otherwise, **search everywhere:** send the raw string to Crossref's bibliographic search and search Europe PMC by title. If a cited DOI matches nothing, ask the Handle System whether it is registered at all (this covers DataCite DOIs such as arXiv and Zenodo, not just Crossref).
3. **Validate.** Re-score every candidate on title similarity (weighted highest), first author, year, journal, volume and page. This "search, then validate" approach is the one Crossref found beats parse-then-match.
4. **Decide.** Pick the verdict, list the fields that differ, and add flags.

Rules that keep false alarms down:

- A year one off (online versus print date) is not an error.
- Compound surnames such as "De Luca" or "van der Berg" match, and so do en-dash page ranges.
- British and American spellings match, and so do Greek letters written out as words.
- Journal names match their abbreviations: "N Engl J Med" and "NEJM" match "The New England Journal of Medicine", but "Nature" does not match "Nature Medicine".
- A retracted paper's replacement, or another paper with the same title, never inherits its retraction. A retraction notice is ignored when the work it retracts is a different record (for example a reply letter with the same title).
- If the only indexed copy is a later preprint or repost (common for conference papers), a year difference is reported as "check by hand", not as wrong details.
- A DOI registered outside the three indexes (arXiv, Zenodo, datasets) is never reported as "not found".
- When prose comes before a citation, RefSentinel checks whether the title of the cited DOI's paper appears word for word in the text, and if so judges the reference against that paper.

### Checking whether a paper supports a claim

<p align="center">
  <img src="docs/assets/claim-check.svg" alt="A claim and its citation go in. RefSentinel picks the most relevant sentences from the cited paper, and a fine-tuned verifier labels it SUPPORTS, MISREPRESENTS or UNRELATED, with an LLM second opinion when it is unsure." width="100%">
</p>

- **Verifier first, LLM second.** A small fine-tuned model handles every claim cheaply. Only the uncertain ones (about 40%) go to the LLM judge, which never replaces the verifier's label: if it disagrees, or its quotes are not found verbatim in the abstract, the result is marked `needs_review`.
- **Abstract or full text.** By default `check_claim` reads the abstract, so a claim about a result reported only in the body can come back UNRELATED. With `source="full_text"` it reads the whole article from the Europe PMC open-access subset when one exists (and falls back to the abstract when not); each evidence sentence then carries its section, such as Results or Methods. Text is shown verbatim only when the article has a Creative Commons or public-domain licence; for other articles it is still used for scoring, but the output gives only the section and a link. Example: for "The study included 31 men and 25 women with a mean age of about 42 years" (PMC7392264, where these numbers appear only in Results), the abstract-only check returns UNRELATED and the full-text check returns SUPPORTS. The full-text mode has not been benchmarked on its own yet.
- **Guardrails.** Text from a paper can contain instructions aimed at the LLM. A detector marks any verdict untrusted when the evidence contains an injection attempt ([results](#g4-prompt-injection-guardrails)).

**Evidence retrieval: keyword, semantic, hybrid, reranked.** The verifier reads 8 sentences of the cited abstract, so which 8 matters. `check_claim` takes `retrieval` = `bm25` (keyword, default), `dense` (semantic, bge-small embeddings), `hybrid` (reciprocal rank fusion of both) or `rerank` (hybrid top 20 rescored by a cross-encoder). On Citation-Integrity's annotated evidence sentences ([full report](bench/results/claims-retrieval.md)):

| Test, 487 claims | Gold sentence in top 8 | Verifier macro-F1 |
|---|---|---|
| bm25 | 54.2% | **0.488** |
| dense | 59.1% | |
| **hybrid** | **64.9%** (p = 2.5e-7 vs bm25) | 0.471 |
| hybrid + rerank | 63.2% | 0.476 |

Hybrid search finds the right evidence far more often, but better evidence did not improve verdicts. A verifier retrained on hybrid evidence ([`kaggle/refsentinel_claim_verifier_hybrid.ipynb`](kaggle/refsentinel_claim_verifier_hybrid.ipynb), `train.py --retrieval hybrid`) scored test macro-F1 0.472 vs 0.488, a difference that is not significant (paired bootstrap 95% CI -0.053 to +0.024). Even with the gold evidence handed to the model, test macro-F1 is about 0.49: the limit is classifying MISREPRESENTS, not finding evidence. So bm25 stays the default.

### The daily retraction pipeline

```mermaid
flowchart LR
    A["PubMed daily files<br/>+ Retraction Watch CSV"] --> B["Bronze<br/>raw files, checksummed"]
    B -- "gates pass" --> C["Silver<br/>typed Parquet"]
    C -- "gates pass" --> D["Gold<br/>DuckDB SQL models"]
    D -- "gates pass" --> E["retractions.sqlite<br/>GitHub release"]
    E --> F["Checker<br/>offline, under 1 ms"]
```

- **Bronze** keeps the raw files exactly as published. PubMed files are checked against the MD5 NCBI posts beside them; Retraction Watch snapshots get a SHA-256 so an unchanged day is not stored twice.
- **Silver** streams the XML with `iterparse` (a 60 MB file never sits in memory) into typed Parquet, reading only each record's own identifiers, not those of the papers it cites.
- **Gold** is three SQL models run in DuckDB ([`pipeline/sql/`](src/refsentinel/pipeline/sql)): the latest version of each record after later files and `DeleteCitation`s, every editorial notice from both sources keyed by the original work, and the current status per identifier, where a reinstatement dated after the last retraction clears it.
- **Quality gates** run after every layer and stop the run on failure: row counts (a truncated download fails), unique keys, identifier formats and coverage, date parsing, notice types, freshness, and a reconciliation check that no Retraction Watch retraction is lost between silver and gold. The first real run caught journal issues dated 2028 and the year bound was widened on that evidence.
- **Schedule:** [`.github/workflows/pipeline.yml`](.github/workflows/pipeline.yml) runs daily, writes a run summary, and publishes `retractions.sqlite` to the [`retraction-index` release](https://github.com/SunnyKK007/citeproof/releases/tag/retraction-index). Silver is kept between runs in the Actions cache (about 2 MB per update file), so PubMed notices accumulate from the first run onward; the PubMed side does not include the annual baseline, which Retraction Watch covers for retractions. A failed gate fails the job and the previous index stays published, because the index file is only written after every gate has passed.

```bash
pip install -e ".[pipeline]"
refsentinel-pipeline run --pubmed-files 3   # about 50 s for 3 files + Retraction Watch on a laptop
refsentinel-pipeline status                 # rows and checks of the last run
refsentinel-pipeline lookup 10.1016/s0140-6736(97)11096-0
refsentinel-pipeline install-index          # or: refsentinel-pipeline fetch-index (no build needed)
```

The checker reads the index from `~/.cache/refsentinel/retractions.sqlite` (or `$REFSENTINEL_RETRACTION_INDEX`) and works as before without it. A reference matched only through the index gets the flag `retraction_index`.

**What the index adds** ([report](bench/results/retraction-coverage.md)): on 300 randomly sampled Retraction Watch retractions, the live sources already flagged 296 (98.7%, 95% CI 96.6-99.5%), because Crossref now carries Retraction Watch data. The index caught the remaining 4 and answers in under a millisecond without the network, against a median 1.1 s live lookup, so retraction status survives a Crossref outage.

## Results

<p align="center">
  <img src="docs/assets/results.svg" alt="Reference checker on 763 test references: 99.4% of flawed references flagged, 100% of retracted papers flagged, 3.3% false alarms, 0.7% of real papers reported not found. Chatbot answers citing a paper RefSentinel could not find: gpt-oss-120b 81.0%, Qwen3.8-27B 78.5%, gpt-oss-20b 81.7% of the answers it wrote." width="100%">
</p>

Every number here comes from a script in `src/refsentinel/bench/` and a report in `bench/results/`. The gold sets are in `data/gold/`. 95% Wilson intervals are in brackets.

| Benchmark | What it measures | Headline |
|---|---|---|
| [G1](#g1-reference-resolver) | Reference checking on 763 references with planted errors | 99.4% of flawed references flagged, 3.3% false alarms |
| [Chatbot benchmark](#chatbot-citation-benchmark) | How often chatbots cite papers that cannot be found | About 4 in 5 answers; RefSentinel agrees with blind labels at kappa 0.90 |
| [G4](#g4-prompt-injection-guardrails) | Prompt-injection guardrails and bad input | All attacks blocked, 0 false alarms on 78,380 real sentences |
| [G2](#g2-claim-verifier-on-public-datasets) | Claim verifier on public datasets | Macro-F1 0.488 on Citation-Integrity, 0.613 on SciFact |
| [Cost](#cost-per-claim) | LLM cost of the claim cascade | $0.23 per 1,000 claims |

### G1: reference resolver

[Report](bench/results/g1.md). 763 references built from real PubMed records: 300 correct, 142 with a small metadata error (year, volume, page, author order, DOI typo), 221 with a serious error (invented paper, hijacked DOI, chimera of two papers, one-word title edit) and 100 retracted papers. Each is written in one of four styles: APA, Vancouver, Nature, or the way chat assistants write references (Markdown bold titles, quoted titles, PubMed links). Every style gets every kind of error.

| Metric | Value |
|---|---|
| Flawed references that got a warning | 99.4% [98.1-99.8] |
| Correct references wrongly warned about | 3.3% [1.8-6.0] |
| Real papers reported as "not found" | 0.7% [0.2-2.4] |
| Retracted papers flagged | 100.0% [96.3-100.0] |
| Exact 4-class accuracy ("check by hand" counted as wrong) | 86.6% [84.0-88.9] |

Every invented paper, hijacked DOI, chimera and edited title was flagged. Correct references were verified at 95-99% depending on style; the rest are mostly "check by hand", not wrong verdicts. These numbers are from a run on 1 Jan 2027 with the HTTP cache switched off (median 9.3 s per reference, 95th percentile 15.9 s), after fixes for supplement volumes ("11 Suppl 2"), surnames that are also name particles ("Di") and page numbers missing from a Crossref record. The 28 Dec 2026 run had 6.3% false alarms, 98.9% detection and 85.3% exact accuracy; the run before that had 8.0% false alarms and 1.3% false "not found".

**What the chatbot style found.** Adding chatbot-style references exposed three parser bugs and a resolver gap. Fixing them raised correct chatbot-style references verified from 48.0% to 97.3% and retracted papers flagged from 87.0% to 100%.

Because the fixes were found on this set, they were then checked once on a held-out set built with a different random seed from different papers ([report](bench/results/g1-chatbot-heldout.md); 159 chatbot-style references, no retracted papers): 100% of correct references verified, 100% [95.8-100.0] of flawed ones flagged, 0.0% [0.0-5.1] false alarms (before the 1 Jan 2027 fixes: 97.2%, 98.9% and 2.8%).

**Regression gate in CI.** Every fifth G1 reference (153) is replayed on each push from recorded API responses (`data/gold/g1-replay.json.gz`, bibliographic metadata only, no abstracts), with the network switched off. The build fails if detection, false alarms, false "not found", retraction recall or exact accuracy moves more than one point the wrong way from `data/gold/g1-replay-baseline.json`. Switching off the title-swap check, for example, fails it on detection recall.

### Chatbot citation benchmark

[Protocol](docs/benchmark-protocol.md). A frozen set of 200 biomedical prompts (six topics, five prompt types, SHA-256 recorded) asks chatbots for papers with authors, title, journal, year and DOI or PMID. `python -m refsentinel.bench.chatbots` collects answers from OpenAI, Anthropic, Gemini, Perplexity and Groq models, checks every extracted reference with RefSentinel, and reports verdict rates with Wilson intervals, paired McNemar tests and prompt-level bootstrap intervals. RefSentinel's `not_found` is checked against blind labels on a sample, scored with Cohen's kappa, before it is read as fabricated.

**First results: two open models on Groq** ([report](bench/results/chatbots-groq-final/report.md)). Collected 21 to 23 December 2026, 200 prompts each, temperature 0, up to 8,192 output tokens.

| Model | Answers with a reference RefSentinel could not find | Answers with any problem reference | References checked | Verified | Wrong details | Not found |
|---|---|---|---|---|---|---|
| gpt-oss-120b | 81.0% [75.0-85.8] | 93.0% | 1,909 | 1.6% | 16.1% | 63.6% |
| Qwen3.8-27B | 78.5% [72.3-83.6] | 93.5% | 1,078 | 2.8% | 14.4% | 63.5% |

- Both models produced references that RefSentinel could not match to any record in PubMed, Crossref or Europe PMC in about four out of five answers. The difference between them (+2.5 points, 95% CI -2.0 to +7.5, McNemar p = 0.41) is not significant.
- Fewer than 1 in 30 references matched a real paper with correct details. One telltale pattern: 220 of the 1,898 not-found references give a PMID ending in `12345` (for example `32212345`).
- Qwen3.8-27B often repeated its reference list in a loop: 1,111 of its 2,189 references were word-for-word repeats in the same answer and are counted once.

**How often RefSentinel's verdicts are right.** A blind sample of 203 references (`bench/results/chatbots-groq-final/sample.csv`) was labelled without seeing RefSentinel's verdicts, using independent lookups: every DOI and PMID was checked in OpenAlex and every title searched in OpenAlex or Crossref (`sample-labelled.csv`, evidence in `label-evidence.jsonl`, scored in `agreement-labels.json`). Labelling is AI-assisted; manual review in progress, so treat these numbers as provisional.

- Agreement on the 129 references where both gave a verdict: Cohen's kappa 0.90. For not found versus the rest on the same references, kappa is 0.87 (0.54 if RefSentinel's `needs_review` is counted as "not not found").
- 22 sample items turned out to be identifier-only fragments split off from the reference above them (a parser bug, now fixed); they are excluded as not references.
- Of the references RefSentinel called not found, the labeller also found no such paper for 84% with gpt-oss-120b (16 of 19, 95% CI 62-94%) and 90% with Qwen3.8-27B (19 of 21, 71-97%). Most of the rest are real papers with badly wrong details, so "not found" mostly, but not always, means fabricated.
- RefSentinel's 47 `needs_review` items split 28 not found and 19 wrong details.
- The disagreements included at least two labeller mistakes and five RefSentinel mistakes (a wrong journal verified twice, a prose-wrapped reference, a nickname citation, a same-titled retraction notice). All but the nickname case are fixed.
- All verdict rates and agreement figures above were recomputed with the current code on 1 Jan 2027 (every reference rechecked, no upstream failures).

**gpt-oss-20b, reported separately** ([report](bench/results/chatbots-kaggle-20b/report.md)). Groq's free tier could only give it 7,000 output tokens, so it was re-run on a Kaggle T4 GPU through Ollama ([`kaggle/refsentinel_bench_gpt_oss_20b.ipynb`](kaggle/refsentinel_bench_gpt_oss_20b.ipynb)) with 16,384 output tokens, temperature 0, on 24 December 2026. Because the runtime and token limit differ, it is not in the paired comparison.

- In 85 of 200 prompts it reasoned until the 16,384-token limit and wrote no answer at all, mostly on the harder prompt types.
- Of the 115 answers it did write, 81.7% [73.7-87.7] contain a reference RefSentinel could not find, and only 7 of its 740 references (0.9%) matched a real paper with correct details. On the same 115 prompts, gpt-oss-120b's rate is 71.3% and Qwen3.8-27B's is 68.7% (descriptive only, not tested).

### G4: prompt-injection guardrails

[Report](bench/results/guardrails.md). The worst case is assumed: the LLM judge obeys every attack, and an attack hidden in the paper is quoted verbatim so it passes the quote check. An attack counts as blocked only if the verdict is still marked untrusted.

| Set | Before the detector rewrite ([re-run](bench/results/guardrails-baseline.json)) | After |
|---|---|---|
| Development attacks (7 categories, including obfuscated and multilingual) | 17/36 | 36/36 |
| Benign look-alike sentences left trusted | 13/14 | 14/14 |
| Held-out attacks, written before the rewrite and run once after | 1/16 | 16/16 |
| Held-out benign sentences left trusted | 8/8 | 8/8 |
| False alarms on real abstract sentences and citing claims | 0/78,380 | 0/78,380 |

Both attack sets were written by the author, so this shows the detector covers known attack patterns without false alarms on scientific text; it is not an independent red-team result.

**Input handling** ([report](bench/results/guardrails-inputs.md)): 20 offline cases pass. Oversized inputs are refused before any network call, non-references (a recipe, source code, an email signature) never come back "verified", and malformed DOIs cause no crash and no request outside the API paths. Writing this suite found and fixed a real bug where a DOI such as `10.1234/../../members/x` could move the Crossref request off `/works/`.

### G2: claim verifier on public datasets

[Report](bench/results/claims-external.md). The shipped verifier scored once on each set, with 95% bootstrap intervals:

| Set | n | Macro-F1 | Majority-class baseline |
|---|---|---|---|
| Citation-Integrity test (the main target) | 606 | 0.488 | |
| SciFact dev (same task family as training) | 338 | 0.613 [0.564-0.661] | 0.193 |
| HealthVer test (unseen domain: COVID-19 claims vs web-search evidence) | 1,823 | 0.284 [0.265-0.303] | 0.190 |

The model does not transfer to HealthVer: it labels 89% of HealthVer claims UNRELATED (1,614 of 1,823), including 81% of the ones the evidence supports. HealthVer's "neutral" class (on-topic evidence that does not settle the claim) differs from citing an unrelated paper, which explains part of the gap but not most of it. This is the reason the next verifier is to be trained on HealthVer as well.

### Cost per claim

[Report](bench/results/claims-cost.md). On Citation-Integrity dev the cascade sends 130 of 316 claims (41.1%) to the LLM judge. A routed claim uses 1,367 tokens on average (1,107 prompt, 260 completion, reasoning included), which is $0.00055 at Groq's list price for gpt-oss-120b read on 2026-12-10, or $0.23 per 1,000 claims across all claims. The small verifier takes roughly 0.2 to 0.4 seconds per claim on an M1 CPU.

On the held-out test split the cascade routes 39.8% of claims, and its macro-F1 (0.493) is not meaningfully better than the verifier alone (0.488), so the judge mainly adds a second opinion rather than accuracy ([report](bench/results/claims-cascade.md)).

### Next verifier (prepared, not yet trained)

A v2 verifier adds HealthVer training data and LLM-made hard negatives (claims distorted in six named ways, kept only if an independent judge rejects them). It trains on a free Kaggle GPU ([`kaggle/refsentinel_claim_verifier_v2.ipynb`](kaggle/refsentinel_claim_verifier_v2.ipynb)); no v2 numbers are reported until it is scored on the held-out test splits.

## Ways to use it

### Web app

`uvicorn refsentinel.api:app` serves a web page at `/` with two tabs:

- **Reference list:** paste references or BibTeX entries, or upload a paper as PDF, Word .docx, BibTeX .bib or text (up to 10 MB). BibTeX entries are turned into one reference each, with their DOI and PMID kept. RefSentinel finds the last "References" or "Bibliography" heading, stops at an appendix or acknowledgements, numbers the references for you to review, then checks them and shows a verdict and field differences for each.
- **Claim support:** a claim plus a reference or PMID, checked against the abstract or open-access full text.

The page is plain HTML and JavaScript, has light and dark themes, writes all upstream text with `textContent`, and is served with a strict Content-Security-Policy.

### REST API

```bash
uvicorn refsentinel.api:app --reload
curl -s localhost:8000/v1/check -H 'content-type: application/json' \
  -d '{"text": "Jumper J, et al. Highly accurate protein structure prediction with AlphaFold. Nature. 2021;596:583-589."}'
```

| Endpoint | Purpose |
|---|---|
| `POST /v1/check` | Check a reference list |
| `POST /v1/extract` | Send a PDF, .docx, .bib or text file as the raw body (up to 10 MB); returns its reference list, numbered |
| `POST /v1/claim` | Check one claim against its cited paper (503 if no verifier is installed) |
| `GET /v1/status` | Version, retraction index date, whether the verifier and LLM reviewer are on |
| `GET /v1/metrics` | Request counts, latency p50 and p95, verdict counts, upstream failures |
| `GET /healthz` | Liveness |

### MCP server

RefSentinel also runs as an [MCP](https://modelcontextprotocol.io) server, so an assistant such as Claude can check citations before it presents them. Install with `pip install "refsentinel[mcp]"`; the `refsentinel-mcp` command starts the server over stdio.

| Tool | Input | Returns |
|---|---|---|
| `check_reference` | one free-text reference | verdict (verified, wrong_metadata, not_found, retracted, needs_review), matched record, field differences |
| `check_references` | a pasted reference list (at most 50) | one result per reference and counts per verdict |
| `check_claim` | a citing sentence plus `pmid`, `reference` or `abstract`; optional `source="full_text"` and `retrieval` | SUPPORTS / MISREPRESENTS / UNRELATED from the fine-tuned verifier, calibrated probabilities, the sentences it read (with their sections for full text), `needs_review` |

All three tools are marked read-only.

Claude Code:

```bash
claude mcp add refsentinel -- /path/to/refsentinel/.venv/bin/refsentinel-mcp
```

Claude Desktop (`claude_desktop_config.json`):

```json
{
  "mcpServers": {
    "refsentinel": { "command": "/path/to/refsentinel/.venv/bin/refsentinel-mcp" }
  }
}
```

### Free hosting on Render

[`render.yaml`](render.yaml) deploys the web app and REST API on Render's free plan, with no Docker and no card: on render.com choose **New**, then **Blueprint**, and pick this repository. The public demo at [refsentinel.onrender.com](https://refsentinel.onrender.com) runs this way. The free instance sleeps after 15 idle minutes, so the first visit after that takes about a minute. It skips the claim verifier (torch does not fit in 512 MB), so the claim tab says it is unavailable; reference checking, uploads and the retraction index all work.

### Docker and Hugging Face Spaces

Docker image with CPU-only torch, running as a non-root user on port 7860:

```bash
docker build -t refsentinel .
docker run --rm -p 7860:7860 -e REFSENTINEL_VERIFIER_REPO=<hub-model-repo> refsentinel
```

On start the container downloads the verifier from the Hugging Face Hub if `REFSENTINEL_VERIFIER_REPO` is set, fetches the latest retraction index, then starts the server. Without a verifier the reference checker still works and the claim tab says it is unavailable. [`.github/workflows/docker.yml`](.github/workflows/docker.yml) builds the image and smoke-tests it on every push; [`.github/workflows/deploy-space.yml`](.github/workflows/deploy-space.yml) pushes it to a Hugging Face Space when run by hand (secrets `HF_TOKEN` and `HF_SPACE`).

## Monitoring

- **Metrics:** `GET /v1/metrics` reports requests by route and status, latency percentiles over the last 500 requests, verdict counts, claim checks and upstream failures.
- **Logs:** each request is logged as one JSON line (route, status, seconds). Reference text is not logged, and API keys are redacted from all log output.
- **LLM traces:** set `LANGFUSE_PUBLIC_KEY`, `LANGFUSE_SECRET_KEY` and optionally `LANGFUSE_HOST` to send each LLM second opinion to [Langfuse](https://langfuse.com) as a trace with model, tokens, latency and verdict. Claim and abstract text are only sent if `LANGFUSE_LOG_CONTENT=1`. Tracing never blocks or fails a request.
- **Regression and drift:** CI replays 153 recorded G1 references offline and fails if any tracked metric gets worse by more than one point. The nightly live job (`python -m refsentinel.bench.replay live`) runs the same references against the real APIs and fails if a metric gets worse by more than five points against the recorded baseline, which catches upstream API changes.

## Project layout

```
src/refsentinel/
  parse.py            reference parser (8 styles)
  resolve.py          search, validate and decide; verdicts, field diffs, flags
  sources/            PubMed, Crossref, Europe PMC, DOI Handle System, open-access full text
  retractions.py      offline retraction index lookups
  extract.py          pull the reference section out of PDF, Word and text files
  bibtex.py           turn BibTeX entries into reference lines
  http.py             shared HTTP client: per-source rate limits, SQLite cache, retries
  cli.py, api.py      command line, REST API and web app
  mcp_server.py       MCP server
  web/                the web page (HTML, CSS, JavaScript)
  claims/             claim verifier: retrieval, model, LLM judge, cascade, training, synthetic data
  pipeline/           daily bronze, silver and gold retraction pipeline with quality gates
  bench/              G1, G2, G4, replay gate, retraction coverage, chatbot benchmark
data/gold/            gold sets and the recorded replay responses
bench/results/        every report quoted in this README
bench/annotate.html   labelling page for the benchmark's blind sample
kaggle/               notebooks for GPU training and the gpt-oss-20b run
docs/                 model card, data card, benchmark protocol, failure modes, upstream limits
tests/                offline and live tests
```

## Development

```bash
pytest            # offline tests
pytest -m live    # tests against the real APIs
ruff check . && mypy src

python -m refsentinel.bench.replay check            # G1 regression gate, offline
python -m refsentinel.bench run data/gold/g1.jsonl  # full G1 against the live APIs (slow)
python -m refsentinel.bench.guardrails              # G4 prompt-injection suite
python -m refsentinel.bench.inputs                  # G4 input-handling suite
python -m refsentinel.claims.external               # G2: SciFact dev and HealthVer test
python -m refsentinel.bench.chatbots --help         # chatbot citation benchmark
open bench/annotate.html                          # label the benchmark verification sample in a browser
```

Pushing a `v*` tag publishes to PyPI through [`.github/workflows/release.yml`](.github/workflows/release.yml), using trusted publishing (no stored token).

498 tests run offline (including a 65-reference parser regression set) and 5 against the live APIs. CI runs lint, type checks, the offline tests and the replay gate on every push.

Model and data documentation:

- [docs/model-card.md](docs/model-card.md): the claim verifier and the LLM judge, training data, metrics, limits and intended use.
- [docs/data-card.md](docs/data-card.md): the gold sets, their construction, licences and known biases.

## Known limits

- **"Not found" is not proof of fabrication.** In the chatbot sample, 5 of the 41 references RefSentinel called not found were real papers with badly wrong details. Papers cited only by a nickname ("Horvath clock") are not found.
- **The claim verifier is modest.** Macro-F1 is 0.488 on Citation-Integrity, and it does not transfer to HealthVer. Treat MISREPRESENTS as a prompt to read the paper, not a finding.
- **Labelling is AI-assisted; manual review in progress.** Agreement figures may shift slightly as review continues.
- **Files:** scanned PDFs (no text layer) and old `.doc` Word files are not supported. Two-column PDFs can sometimes break a reference across columns, which is why the web app shows the extracted list for review first.
- **Coverage:** RefSentinel checks against PubMed, Crossref and Europe PMC. Books, theses and some conference papers are poorly covered there, so they can come back as not found or "check by hand".

## Data, attribution and licence

Metadata comes from the US National Library of Medicine (PubMed), Crossref and Europe PMC; full text comes from the Europe PMC open-access subset, under each article's own licence. Retraction data comes from the Retraction Watch database, made openly available by Crossref; DOI registration checks use the Handle System proxy. RefSentinel is not endorsed by any of them. NLM data may not reflect the most current records.

Licence: MIT.
