# CiteProof

Check biomedical citations before a reviewer does. Paste a reference list and CiteProof tells you, for each reference:

- **Does the paper exist?** It searches PubMed, Crossref and Europe PMC.
- **Are the details right?** It compares author, year, volume, page, DOI and PMID field by field.
- **Has it been retracted?** It reads PubMed's retraction tags and Crossref's update notices.
- **Does it support your claim?** *(in progress)* It shows the sentence from the paper that supports or contradicts your sentence.

Large language models now produce citations that look real but aren't. CiteProof checks each one against the public record and shows its evidence.

## Status

Week 1 of a 6-week build. Working now: reference parsing, the PubMed / Crossref / Europe PMC clients, candidate scoring, verdicts with field-level diffs, retraction detection, a CLI and a REST API.

| Stage | What it does | Status |
|---|---|---|
| 0. Resolve | Find the real paper, diff the metadata, flag retractions | working |
| 1. Small verifier | Fine-tuned biomedical encoder judges claim support | planned |
| 2. LLM judge | Hard cases escalated to a frontier model with evidence IDs | planned |
| Pipeline | Daily PubMed update files and Retraction Watch data into a bronze, silver and gold lake | planned |
| MCP server | Use CiteProof from Claude, Cursor and other MCP clients | planned |
| Benchmark | Public measurement of citation hallucination across chatbots | planned |

## Quick start

```bash
python -m venv .venv && source .venv/bin/activate
pip install -e ".[dev,api]"
citeproof examples/refs.txt
```

Example output:

```
[1] VERIFIED  (confidence 0.99)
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
| `CITEPROOF_MAILTO` | Uses Crossref's polite pool and identifies you to NCBI |
| `CITEPROOF_CACHE` | Path of the SQLite response cache (default `~/.cache/citeproof/http.db`) |

## How matching works

1. **Parse.** Pull the DOI, PMID and PMCID out with regular expressions, plus a best guess at title, first author, year, volume and page.
2. **Search everywhere at once.** Look up the identifiers directly, send the raw string to Crossref's bibliographic search, and search PubMed and Europe PMC by title, all in parallel.
3. **Validate.** Re-score every candidate on title similarity (weighted highest), first author, year, volume and page. This "search, then validate" approach is the one Crossref found beats parse-then-match.
4. **Decide.** The verdict is one of `verified`, `wrong_metadata`, `retracted`, `not_found` or `needs_review`. A reference that matches nothing is reported as "not found in PubMed, Crossref or Europe PMC", never as "fake", because absence from three indexes is evidence, not proof.

Every upstream source has its own rate limiter and a local cache, so the tool stays within NCBI, Crossref and Europe PMC usage policies.

## Development

```bash
pytest            # offline tests
pytest -m live    # tests against the real APIs
ruff check . && mypy src
```

## Data and attribution

Metadata comes from the US National Library of Medicine (PubMed), Crossref and Europe PMC. CiteProof is not endorsed by any of them. NLM data may not reflect the most current records.

## Licence

MIT
