# CiteProof

[![PyPI](https://img.shields.io/pypi/v/citeproof-bio)](https://pypi.org/project/citeproof-bio/) [![CI](https://github.com/SunnyKK007/citeproof/actions/workflows/ci.yml/badge.svg)](https://github.com/SunnyKK007/citeproof/actions/workflows/ci.yml) [![Docker](https://github.com/SunnyKK007/citeproof/actions/workflows/docker.yml/badge.svg)](https://github.com/SunnyKK007/citeproof/actions/workflows/docker.yml) [![Pipeline](https://github.com/SunnyKK007/citeproof/actions/workflows/pipeline.yml/badge.svg)](https://github.com/SunnyKK007/citeproof/actions/workflows/pipeline.yml) [![License: MIT](https://img.shields.io/badge/license-MIT-blue)](LICENSE)

**Check biomedical citations before a reviewer does.** Paste a reference list or upload a paper. CiteProof checks every reference against PubMed, Crossref and Europe PMC and tells you which are real, which have wrong details, which cannot be found anywhere, and which have been retracted.

<p align="center">
  <img src="docs/assets/how-it-works.svg" alt="Four references go in. CiteProof parses each one, looks it up in PubMed, Crossref, Europe PMC and a retraction index, compares every field, and returns verified, wrong details, not found or retracted." width="100%">
</p>

## Why

Chat assistants write references that look real but are not: a plausible title, real-sounding authors, a real journal and a DOI in the right format. In CiteProof's own benchmark, open models cited at least one paper that CiteProof could not find in PubMed, Crossref or Europe PMC in **about four out of five answers**. Checking by hand means opening every DOI and comparing every field. CiteProof does it in seconds and shows its evidence, so a person makes the final call.

## See it work

<p align="center">
  <img src="docs/assets/cli-demo.svg" alt="Running citeproof on four references prints verified, wrong details with the year and first page that differ, not found, and retracted, then a summary line." width="100%">
</p>

Real output for [`examples/refs.txt`](examples/refs.txt): a correct NEJM trial, the AlphaFold paper with the wrong year and first page, an invented paper, and the retracted 1998 Lancet MMR paper.

| Verdict | Meaning |
|---|---|
| `verified` | A real paper matches every field the reference states. |
| `wrong_metadata` | The paper exists, but some details differ. The differences are listed. |
| `not_found` | No match in PubMed, Crossref or Europe PMC. Possibly fabricated. |
| `retracted` | The paper exists but has been retracted. |
| `needs_review` | The evidence is mixed. Check by hand. |

CiteProof never calls a reference "fake": missing from three indexes is evidence, not proof. If a source is down, the result says so instead of guessing.

## Quick start

```bash
pip install citeproof-bio
citeproof refs.txt                 # or: cat refs.txt | citeproof
```

Web app, with PDF and Word upload:

```bash
pip install "citeproof-bio[api]"
uvicorn citeproof.api:app          # open http://localhost:8000
```

| Also available as | Install |
|---|---|
| REST API | `pip install "citeproof-bio[api]"` |
| MCP server for Claude, Cursor and other assistants | `uvx --from "citeproof-bio[mcp]" citeproof-mcp` |
| Claim checker (does the paper support your sentence?) | `pip install "citeproof-bio[claims]"` |
| Docker image | `docker build -t citeproof .` |

Full setup, API endpoints and MCP config: [docs/usage.md](docs/usage.md).

## How it fits together

<p align="center">
  <img src="docs/assets/architecture.svg" alt="Command line, web app, REST API and MCP server all call one CiteProof package that parses, resolves and judges each reference against PubMed, Crossref, Europe PMC and a daily retraction index." width="100%">
</p>

A daily data pipeline builds the offline retraction index from PubMed update files and Retraction Watch, with quality checks at every step, so retraction status still works when an API is down.

## Checking claims, not just references

<p align="center">
  <img src="docs/assets/claim-check.svg" alt="A claim and its citation go in. CiteProof picks the most relevant sentences from the cited paper, and a fine-tuned verifier labels it SUPPORTS, MISREPRESENTS or UNRELATED, with an LLM second opinion when it is unsure." width="100%">
</p>

Step-by-step details: [docs/how-it-works.md](docs/how-it-works.md).

## Results

<p align="center">
  <img src="docs/assets/results.svg" alt="Reference checker on 763 test references: 98.9% of flawed references flagged, 100% of retracted papers flagged, 6.3% false alarms, 0.7% of real papers reported not found. Chatbot answers citing a paper CiteProof could not find: gpt-oss-120b 81.0%, Qwen3.8-27B 77.0%, gpt-oss-20b 81.7% of the answers it wrote." width="100%">
</p>

| Test | Result |
|---|---|
| 763 references with planted errors and retracted papers | 98.9% of flawed references flagged, 100% of retractions, 6.3% false alarms |
| Chatbot benchmark, 200 biomedical prompts per model | About 4 in 5 answers cite a paper that cannot be found |
| CiteProof's verdicts against blind labels | Cohen's kappa 0.89 |
| Prompt-injection guardrails | Every test attack blocked, no false alarms on 78,380 real sentences |

Methods, confidence intervals and every report: [docs/results.md](docs/results.md).

## Limits

- "Not found" usually means fabricated, but not always: some are real papers with badly wrong details.
- The claim checker is a helper, not a judge. Read the paper when it says MISREPRESENTS.
- Scanned PDFs and old `.doc` files are not supported. Books and theses are poorly covered by the indexes.

## More

- [How it works](docs/how-it-works.md), [results](docs/results.md), [usage](docs/usage.md)
- [Model card](docs/model-card.md), [data card](docs/data-card.md), [benchmark protocol](docs/benchmark-protocol.md)

Data comes from PubMed (US National Library of Medicine), Crossref, Europe PMC and the Retraction Watch database, made openly available by Crossref. CiteProof is not endorsed by any of them. MIT licence.
