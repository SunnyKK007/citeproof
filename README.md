# CiteProof

Check biomedical citations before a reviewer does. Paste a reference list and CiteProof tells you, for each reference:

- **Does the paper exist?** It searches PubMed, Crossref and Europe PMC.
- **Are the details right?** It compares author, year, volume, page, DOI and PMID field by field.
- **Has it been retracted?** It reads PubMed's retraction links and Crossref's update notices, which include the Retraction Watch database. Expressions of concern and corrections are reported too.
- **Was it fabricated?** It catches the patterns documented in studies of LLM-made references: real DOIs attached to the wrong paper, DOIs that were never registered, real titles with invented authors, references stitched together from two papers, one-word title edits and placeholder text. See [docs/failure-modes.md](docs/failure-modes.md).
- **Does it support your claim?** A fine-tuned BioLinkBERT verifier reads the cited abstract and labels the claim SUPPORTS, MISREPRESENTS or UNRELATED, showing the sentences it used.

Large language models now produce citations that look real but aren't. CiteProof checks each one against the public record and shows its evidence.

## Status

Working now: reference parsing for eight citation styles, the PubMed / Crossref / Europe PMC clients, candidate scoring, verdicts with field-level diffs and machine-readable flags, retraction detection, the claim-support verifier, a guardrailed LLM second opinion, a CLI, a REST API and an MCP server. 238 tests: 233 offline (including a 65-reference parser regression set), 5 against the live APIs.

| Stage | What it does | Status |
|---|---|---|
| 0. Resolve | Find the real paper, diff the metadata, flag retractions | working |
| 1. Small verifier | Fine-tuned BioLinkBERT judges claim support from the cited abstract (test micro-F1 0.55 on Citation-Integrity) | working |
| 2. LLM judge | Uncertain claims get a second opinion that must quote the abstract verbatim; disagreements are flagged, never overwritten | working |
| MCP server | Use CiteProof from Claude, Cursor and other MCP clients | working |
| Pipeline | Daily PubMed update files and Retraction Watch data into a bronze, silver and gold lake | planned |
| Benchmark | Public measurement of citation hallucination across chatbots | planned |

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
| `check_claim` | a citing sentence plus `pmid`, `reference` or `abstract` | SUPPORTS / MISREPRESENTS / UNRELATED from the fine-tuned verifier, calibrated probabilities, the abstract sentences it read, `needs_review` |

All three tools are marked read-only. `check_claim` reads the abstract only, so a claim
about a result reported only in the full text can come back UNRELATED. When an LLM key is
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

Metadata comes from the US National Library of Medicine (PubMed), Crossref and Europe PMC; DOI registration checks use the Handle System proxy. CiteProof is not endorsed by any of them. NLM data may not reflect the most current records.

## Licence

MIT
