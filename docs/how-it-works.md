# How CiteProof works

[Back to the README](../README.md)

### The big picture

```mermaid
flowchart LR
    IN["Ways in<br/>command line, web app,<br/>REST API, MCP server"] --> P["Parser<br/>8 citation styles"]
    P --> R["Resolver<br/>search, then validate"]
    R <--> SRC["Public sources<br/>PubMed, Crossref, Europe PMC,<br/>DOI Handle System"]
    R --> J["Judge<br/>verdict, field diffs, flags"]
    IX["Retraction index<br/>rebuilt daily"] --> J
    J --> OUT["Result<br/>per reference"]
    J --> C["Claim verifier<br/>BioLinkBERT +<br/>LLM second opinion"]
    C --> OUT
```

Everything runs in one Python package. The command line, the web app, the REST API and the MCP server all call the same resolver, so they always give the same verdict. Responses from the public APIs are cached in SQLite, and every source has its own rate and concurrency limit ([upstream limits](upstream-limits.md)).

## Checking one reference, step by step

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
- When prose comes before a citation, CiteProof checks whether the title of the cited DOI's paper appears word for word in the text, and if so judges the reference against that paper.

## Checking whether a paper supports a claim

```mermaid
flowchart TD
    A["Citing sentence<br/>+ PMID or reference"] --> B["Fetch abstract,<br/>or open-access full text"]
    B --> C["Pick the 8 most relevant sentences<br/>bm25, dense, hybrid or reranked"]
    C --> D["Fine-tuned BioLinkBERT<br/>SUPPORTS / MISREPRESENTS / UNRELATED"]
    D --> E{"Confident?"}
    E -- "yes: probability 0.5+,<br/>not MISREPRESENTS" --> F["Return label,<br/>probabilities, evidence sentences"]
    E -- no --> G["LLM second opinion<br/>must quote the abstract verbatim,<br/>prompt-injection guardrails"]
    G --> H{"Agrees, quotes<br/>verbatim?"}
    H -- yes --> F
    H -- no --> I["Keep the verifier's label,<br/>mark needs_review"]
```

- **Verifier first, LLM second.** A small fine-tuned model handles every claim cheaply. Only the uncertain ones (about 40%) go to the LLM judge, which never replaces the verifier's label: if it disagrees, or its quotes are not found verbatim in the abstract, the result is marked `needs_review`.
- **Abstract or full text.** By default `check_claim` reads the abstract, so a claim about a result reported only in the body can come back UNRELATED. With `source="full_text"` it reads the whole article from the Europe PMC open-access subset when one exists (and falls back to the abstract when not); each evidence sentence then carries its section, such as Results or Methods. Text is shown verbatim only when the article has a Creative Commons or public-domain licence; for other articles it is still used for scoring, but the output gives only the section and a link. Example: for "The study included 31 men and 25 women with a mean age of about 42 years" (PMC7392264, where these numbers appear only in Results), the abstract-only check returns UNRELATED and the full-text check returns SUPPORTS. The full-text mode has not been benchmarked on its own yet.
- **Guardrails.** Text from a paper can contain instructions aimed at the LLM. A detector marks any verdict untrusted when the evidence contains an injection attempt ([results](results.md#g4-prompt-injection-guardrails)).

**Evidence retrieval: keyword, semantic, hybrid, reranked.** The verifier reads 8 sentences of the cited abstract, so which 8 matters. `check_claim` takes `retrieval` = `bm25` (keyword, default), `dense` (semantic, bge-small embeddings), `hybrid` (reciprocal rank fusion of both) or `rerank` (hybrid top 20 rescored by a cross-encoder). On Citation-Integrity's annotated evidence sentences ([full report](../bench/results/claims-retrieval.md)):

| Test, 487 claims | Gold sentence in top 8 | Verifier macro-F1 |
|---|---|---|
| bm25 | 54.2% | **0.488** |
| dense | 59.1% | |
| **hybrid** | **64.9%** (p = 2.5e-7 vs bm25) | 0.471 |
| hybrid + rerank | 63.2% | 0.476 |

Hybrid search finds the right evidence far more often, but better evidence did not improve verdicts. A verifier retrained on hybrid evidence ([`kaggle/citeproof_claim_verifier_hybrid.ipynb`](../kaggle/citeproof_claim_verifier_hybrid.ipynb), `train.py --retrieval hybrid`) scored test macro-F1 0.472 vs 0.488, a difference that is not significant (paired bootstrap 95% CI -0.053 to +0.024). Even with the gold evidence handed to the model, test macro-F1 is about 0.49: the limit is classifying MISREPRESENTS, not finding evidence. So bm25 stays the default. Checkpoints trained with `--retrieval` record it in `results.json` (the original checkpoint predates this and falls back to bm25), and `check_claim` uses that strategy unless told otherwise.

## The daily retraction pipeline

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
- **Gold** is three SQL models run in DuckDB ([`pipeline/sql/`](../src/citeproof/pipeline/sql)): the latest version of each record after later files and `DeleteCitation`s, every editorial notice from both sources keyed by the original work, and the current status per identifier, where a reinstatement dated after the last retraction clears it.
- **Quality gates** run after every layer and stop the run on failure: row counts (a truncated download fails), unique keys, identifier formats and coverage, date parsing, notice types, freshness, and a reconciliation check that no Retraction Watch retraction is lost between silver and gold. The first real run caught journal issues dated 2028 and the year bound was widened on that evidence.
- **Schedule:** [`.github/workflows/pipeline.yml`](../.github/workflows/pipeline.yml) runs daily, writes a run summary, and publishes `retractions.sqlite` to the [`retraction-index` release](https://github.com/SunnyKK007/citeproof/releases/tag/retraction-index). Silver is kept between runs in the Actions cache (about 2 MB per update file), so PubMed notices accumulate from the first run onward; the PubMed side does not include the annual baseline, which Retraction Watch covers for retractions. A failed gate fails the job and the previous index stays published, because the index file is only written after every gate has passed.

```bash
pip install -e ".[pipeline]"
citeproof-pipeline run --pubmed-files 3   # about 50 s for 3 files + Retraction Watch on a laptop
citeproof-pipeline status                 # rows and checks of the last run
citeproof-pipeline lookup 10.1016/s0140-6736(97)11096-0
citeproof-pipeline install-index          # or: citeproof-pipeline fetch-index (no build needed)
```

The checker reads the index from `~/.cache/citeproof/retractions.sqlite` (or `$CITEPROOF_RETRACTION_INDEX`) and works as before without it. A reference matched only through the index gets the flag `retraction_index`.

**What the index adds** ([report](../bench/results/retraction-coverage.md)): on 300 randomly sampled Retraction Watch retractions, the live sources already flagged 296 (98.7%, 95% CI 96.6-99.5%), because Crossref now carries Retraction Watch data. The index caught the remaining 4 and answers in under a millisecond without the network, against a median 1.1 s live lookup, so retraction status survives a Crossref outage.

## Monitoring

- **Metrics:** `GET /v1/metrics` reports requests by route and status, latency percentiles over the last 500 requests, verdict counts, claim checks and upstream failures.
- **Logs:** each request is logged as one JSON line (route, status, seconds). Reference text is not logged, and API keys are redacted from all log output.
- **LLM traces:** set `LANGFUSE_PUBLIC_KEY`, `LANGFUSE_SECRET_KEY` and optionally `LANGFUSE_HOST` to send each LLM second opinion to [Langfuse](https://langfuse.com) as a trace with model, tokens, latency and verdict. Claim and abstract text are only sent if `LANGFUSE_LOG_CONTENT=1`. Tracing never blocks or fails a request.
- **Regression and drift:** CI replays 153 recorded G1 references offline and fails if any tracked metric gets worse by more than one point. The nightly live job (`python -m citeproof.bench.replay live`) runs the same references against the real APIs and fails if a metric gets worse by more than five points against the recorded baseline, which catches upstream API changes.

## Project layout

```
src/citeproof/
  parse.py            reference parser (8 styles)
  resolve.py          search, validate and decide; verdicts, field diffs, flags
  sources/            PubMed, Crossref, Europe PMC, DOI Handle System, open-access full text
  retractions.py      offline retraction index lookups
  extract.py          pull the reference section out of PDF, Word and text files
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
