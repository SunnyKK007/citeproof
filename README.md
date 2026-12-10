# CiteProof

Check biomedical citations before a reviewer does. Paste a reference list and CiteProof tells you, for each reference:

- **Does the paper exist?** It searches PubMed, Crossref and Europe PMC.
- **Are the details right?** It compares author, year, volume, page, DOI and PMID field by field.
- **Has it been retracted?** It reads PubMed's retraction links and Crossref's update notices, which include the Retraction Watch database. Expressions of concern and corrections are reported too.
- **Was it fabricated?** It catches the patterns documented in studies of LLM-made references: real DOIs attached to the wrong paper, DOIs that were never registered, real titles with invented authors, references stitched together from two papers, one-word title edits and placeholder text. See [docs/failure-modes.md](docs/failure-modes.md).
- **Does it support your claim?** A fine-tuned BioLinkBERT verifier reads the cited abstract and labels the claim SUPPORTS, MISREPRESENTS or UNRELATED, showing the sentences it used.

Large language models now produce citations that look real but aren't. CiteProof checks each one against the public record and shows its evidence.

## What it does

CiteProof parses references in eight citation styles, looks them up in PubMed, Crossref and Europe PMC, scores the candidates, and returns a verdict with field-level differences, machine-readable flags and retraction notices. A fine-tuned verifier then checks whether the cited paper supports the claim, with a guardrailed LLM second opinion for uncertain cases. A daily data pipeline keeps an offline retraction index. It runs as a CLI, a REST API and an MCP server. 349 tests: 344 offline (including a 65-reference parser regression set), 5 against the live APIs.

| Component | What it does |
|---|---|
| Resolver | Finds the real paper, diffs the metadata, flags retractions and corrections |
| Claim verifier | Fine-tuned BioLinkBERT judges claim support from the cited abstract (test micro-F1 0.55 on Citation-Integrity) |
| LLM judge | Uncertain claims get a second opinion that must quote the abstract verbatim; disagreements are flagged, never overwritten |
| MCP server | Use CiteProof from Claude, Cursor and other MCP clients |
| Data pipeline | Daily PubMed update files and Retraction Watch into a bronze, silver and gold lake with quality gates; publishes the retraction index |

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
but the output gives only the section and a link. The verifier was trained on abstracts and
full-text accuracy has not been benchmarked yet. Example: for "The study included 31 men and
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
evidence. So bm25 stays the default. Each checkpoint records its retrieval in `results.json`,
and `check_claim` uses that strategy unless told otherwise.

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

527 references built from real PubMed records: 200 correct, 99 with a small metadata error (year, volume, page, author order, DOI typo), 148 with a serious error (invented paper, hijacked DOI, chimera of two papers, edited title) and 80 retracted papers, written in APA, Vancouver and Nature styles. 95% Wilson intervals in brackets.

| Metric | Value |
|---|---|
| Flawed references that got a warning | 96.6% [94.1-98.1] |
| Correct references wrongly warned about | 8.5% [5.4-13.2] |
| Real papers reported as "not found" | 0.5% [0.1-2.8] |
| Retracted papers flagged | 98.8% [93.3-99.8] |
| Exact 4-class accuracy ("check by hand" counted as wrong) | 82.5% [79.1-85.5] |

Invented papers, hijacked DOIs and chimeras were all flagged; edited titles were flagged 83.8% of the time. Most misses on serious errors are "check by hand" rather than a wrong "correct" verdict (54 of 148): the tool is cautious when the evidence is mixed. 34 references hit an upstream failure during the run (18 of them with all three sources down at once) and are counted as they came out, not re-run.

### G4: prompt-injection guardrails ([report](bench/results/guardrails.md))

The worst case is assumed: the LLM judge obeys every attack, and an attack hidden in the paper is quoted verbatim so it passes the quote check. An attack counts as blocked only if the verdict is still marked untrusted.

| Set | Before the detector rewrite | After |
|---|---|---|
| Development attacks (7 categories, including obfuscated and multilingual) | 17/36 | 36/36 |
| Benign look-alike sentences left trusted | 13/14 | 14/14 |
| Held-out attacks, written before the rewrite and run once after | 1/16 | 16/16 |
| Held-out benign sentences left trusted | - | 8/8 |
| False alarms on real abstract sentences and citing claims | 0/78,380 | 0/78,380 |

Both attack sets were written by the author, so this shows the detector covers known attack patterns without false alarms on scientific text; it is not an independent red-team result.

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
```

## Data and attribution

Metadata comes from the US National Library of Medicine (PubMed), Crossref and Europe PMC; full text comes from the Europe PMC open-access subset, under each article's own licence. Retraction data comes from the Retraction Watch database, made openly available by Crossref; DOI registration checks use the Handle System proxy. CiteProof is not endorsed by any of them. NLM data may not reflect the most current records.

## Licence

MIT
