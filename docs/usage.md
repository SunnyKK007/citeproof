# Using CiteProof

[Back to the README](../README.md)

## Environment variables

| Variable | Effect |
|---|---|
| `NCBI_API_KEY` | Raises the PubMed rate limit from 3 to 10 requests per second |
| `CITEPROOF_MAILTO` | Uses Crossref's polite pool (3 parallel queries instead of 1) and identifies you to NCBI. Use a real address. |
| `CITEPROOF_CACHE` | Path of the SQLite response cache (default `~/.cache/citeproof/http.db`; `:none:` turns it off) |
| `CITEPROOF_CORS_ORIGINS` | Comma-separated origins allowed to call the API from a browser |
| `CITEPROOF_VERIFIER` | Checkpoint directory for `check_claim` (default `models/claim-verifier`) |
| `CITEPROOF_LLM_API_KEY` or `GROQ_API_KEY` | Turns on the LLM reviewer in `check_claim`; read from the environment or a git-ignored `.env` |


## Web app

`uvicorn citeproof.api:app` serves a web page at `/` with two tabs:

- **Reference list:** paste references, or upload a paper as PDF, Word .docx or text (up to 10 MB). CiteProof finds the last "References" or "Bibliography" heading, stops at an appendix or acknowledgements, numbers the references for you to review, then checks them and shows a verdict and field differences for each.
- **Claim support:** a claim plus a reference or PMID, checked against the abstract or open-access full text.

The page is plain HTML and JavaScript, has light and dark themes, writes all upstream text with `textContent`, and is served with a strict Content-Security-Policy.

## REST API

```bash
uvicorn citeproof.api:app --reload
curl -s localhost:8000/v1/check -H 'content-type: application/json' \
  -d '{"text": "Jumper J, et al. Highly accurate protein structure prediction with AlphaFold. Nature. 2021;596:583-589."}'
```

| Endpoint | Purpose |
|---|---|
| `POST /v1/check` | Check a reference list |
| `POST /v1/extract` | Send a PDF, .docx or text file as the raw body (up to 10 MB); returns its reference list, numbered |
| `POST /v1/claim` | Check one claim against its cited paper (503 if no verifier is installed) |
| `GET /v1/status` | Version, retraction index date, whether the verifier and LLM reviewer are on |
| `GET /v1/metrics` | Request counts, latency p50 and p95, verdict counts, upstream failures |
| `GET /healthz` | Liveness |

## MCP server

CiteProof also runs as an [MCP](https://modelcontextprotocol.io) server, so an assistant such as Claude can check citations before it presents them. Install with `pip install "citeproof-bio[mcp]"`; the `citeproof-mcp` command starts the server over stdio.

| Tool | Input | Returns |
|---|---|---|
| `check_reference` | one free-text reference | verdict (verified, wrong_metadata, not_found, retracted, needs_review), matched record, field differences |
| `check_references` | a pasted reference list (at most 50) | one result per reference and counts per verdict |
| `check_claim` | a citing sentence plus `pmid`, `reference` or `abstract`; optional `source="full_text"` and `retrieval` | SUPPORTS / MISREPRESENTS / UNRELATED from the fine-tuned verifier, calibrated probabilities, the sentences it read (with their sections for full text), `needs_review` |

All three tools are marked read-only.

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

## Docker and Hugging Face Spaces

Docker image with CPU-only torch, running as a non-root user on port 7860:

```bash
docker build -t citeproof .
docker run --rm -p 7860:7860 -e CITEPROOF_VERIFIER_REPO=<hub-model-repo> citeproof
```

On start the container downloads the verifier from the Hugging Face Hub if `CITEPROOF_VERIFIER_REPO` is set, fetches the latest retraction index, then starts the server. Without a verifier the reference checker still works and the claim tab says it is unavailable. [`.github/workflows/docker.yml`](../.github/workflows/docker.yml) builds the image and smoke-tests it on every push; [`.github/workflows/deploy-space.yml`](../.github/workflows/deploy-space.yml) pushes it to a Hugging Face Space when run by hand (secrets `HF_TOKEN` and `HF_SPACE`).

## Releases

Releases are built and published by [`.github/workflows/release.yml`](../.github/workflows/release.yml) on a `v*` tag, using PyPI trusted publishing (no token stored in the repository). The workflow refuses a tag that does not match the package version and smoke-tests the wheel before uploading.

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

497 tests run offline (including a 65-reference parser regression set) and 5 against the live APIs. CI runs lint, type checks, the offline tests and the replay gate on every push.

Model and data documentation:

- [docs/model-card.md](model-card.md): the claim verifier and the LLM judge, training data, metrics, limits and intended use.
- [docs/data-card.md](data-card.md): the gold sets, their construction, licences and known biases.
