# Model card: RefSentinel claim verifier

This card covers the claim-support part of RefSentinel: a fine-tuned BioLinkBERT classifier (stage 1) and a guardrailed LLM judge (stage 2) that gives a second opinion on uncertain claims. The reference resolver is rule-based and is not covered here; its evaluation (G1) is described in [data-card.md](data-card.md).

Every number below names the file it comes from. Where the repo has no measurement, the card says so instead of giving a figure.

## Model details

### Stage 1: fine-tuned verifier

| Field | Value | Source |
|---|---|---|
| Task | Given a citing sentence (claim) and sentences from the cited paper, label SUPPORTS, MISREPRESENTS or UNRELATED | `src/refsentinel/claims/__init__.py` |
| Architecture | `BertForSequenceClassification`, 12 layers, hidden size 768, 12 attention heads, vocabulary 28,895, 3 output labels | `models/claim-verifier/config.json` |
| Base model | `michiyasunaga/BioLinkBERT-base`, revision `a9e582bc5b87540b88661479ccdc4a96868f9c20` (Apache-2.0) | `models/claim-verifier/results.json`, `src/refsentinel/claims/model.py` |
| Input | Claim and top 8 evidence sentences joined, as one sentence pair, truncated `longest_first` to 512 tokens | `results.json` (`evidence_k: 8`, `max_len: 512`), `model.py` |
| Evidence selection | BM25 over the cited text's sentences. The shipped checkpoint was trained on BM25 evidence and is served BM25 evidence by default | `src/refsentinel/claims/datasets.py`, `model.py` (`trained_retrieval`) |
| Output | Label plus temperature-scaled probabilities for the three classes | `model.py` (`Verifier.predict`) |
| Calibration | Temperature scaling, T = 1.35 | `models/claim-verifier/calibration.json` |
| Label ids | 0 SUPPORTS, 1 MISREPRESENTS, 2 UNRELATED | `config.json` |
| Code licence | MIT (repository) | `pyproject.toml` |

Label definitions (`src/refsentinel/claims/__init__.py`):

- **SUPPORTS**: the evidence backs the claim.
- **MISREPRESENTS**: the evidence contradicts, overstates or does not substantiate the claim.
- **UNRELATED**: the retrieved text does not address the claim.

A second checkpoint trained on hybrid (BM25 plus embedding) evidence is kept in `models/claim-verifier-hybrid` (`results.json` records `retrieval: hybrid`, temperature 1.4). It is not the default; see [Evaluation](#evaluation).

### Stage 2: LLM judge

| Field | Value | Source |
|---|---|---|
| Model | `openai/gpt-oss-120b` | `src/refsentinel/claims/judge.py` (`DEFAULT_MODEL`), `bench/results/claims-cascade.json` |
| Provider | Groq, OpenAI-compatible chat-completions endpoint (`https://api.groq.com/openai/v1`); any compatible endpoint can be configured | `judge.py` |
| Decoding | temperature 0, `reasoning_effort: low` for gpt-oss models, at most 2,048 completion tokens | `judge.py` |
| Output | Strict JSON: evidence ids, verbatim quotes, one-sentence reason, then the label | `judge.py` (`SCHEMA`) |
| Prompt version | `v2`; evaluated prompt hash `24b24a09ff0e` | `judge.py`, `bench/results/claims-cascade.md` |
| Activation | Only when `REFSENTINEL_LLM_API_KEY` or `GROQ_API_KEY` is set | `judge.py`, `README.md` |

### Owner and version

- Built by the RefSentinel author as part of this repository. The checkpoint itself is not versioned in git: `models/` is listed in `.gitignore`.
- The `transformers` version that wrote the checkpoint is 5.20.2 (`config.json`).

## Intended use

- **Primary use**: flag citing sentences that may not be supported by the paper they cite, so that a person (author, editor, reviewer) checks them before publication. Exposed as the `check_claim` tool of the MCP server (`src/refsentinel/mcp_server.py`).
- **Intended users**: authors and editors of biomedical manuscripts, and AI assistants checking their own citations through MCP, with a human reading the output.
- **Intended input**: one English citing sentence (at most 2,000 characters, `mcp_server.py`) and the cited paper's abstract, given directly or fetched from Europe PMC by PMID or by a free-text reference.
- **How to read the output**: as a triage signal with its evidence shown. The output always includes the sentences the model read and a `needs_review` flag. `needs_review: true` means a person should check.

## Out-of-scope use

- **Deciding misconduct or accusing authors.** MISREPRESENTS precision on Citation-Integrity test is 0.219 (`models/claim-verifier/results.json`, `citint_test.per_class`): most MISREPRESENTS calls on that set are wrong.
- **Automatic rejection or acceptance of manuscripts**, grants or reviews without a person reading the evidence.
- **Clinical or patient-facing decisions.** The model judges whether a sentence matches a paper, not whether the science is correct.
- **Non-biomedical text, non-English text, and claims outside the training domains.** On HealthVer (COVID-19 claims against web-search evidence) macro-F1 is 0.284 (`bench/results/claims-external.md`).
- **Full-text verification as a validated feature.** `source="full_text"` exists, but full-text accuracy has not been benchmarked (`README.md`, `mcp_server.py` docstring).
- **Claims that cite several papers at once, or that need figures, tables or supplementary material.** The model reads 8 text sentences from one source.
- **Using the LLM judge's label as the answer.** In the shipped tool it never replaces the verifier's label (see [Two-stage design](#two-stage-design-and-guardrails)).

## Training data

Full provenance, licences and limitations of each set are in [data-card.md](data-card.md).

| Split | Use | Examples | Label counts (SUPPORTS / MISREPRESENTS / UNRELATED) | Source of count |
|---|---|---|---|---|
| SciFact train | Training | 919 claim-document pairs | 370 / 194 / 355 | counted from `data/raw/scifact` with `datasets.scifact("train")` |
| Citation-Integrity train | Training | 2,141 claims | 1,308 / 390 / 443 | counted from `data/raw/citint` with `datasets.citation_integrity("train")` |
| Total training | | 3,060 | | `models/claim-verifier/results.json` (`train_examples`) |
| Citation-Integrity dev | Epoch selection and temperature fitting | 316 | 185 / 70 / 61 | `results.json` (`citint_dev` supports) |

Label mapping (`src/refsentinel/claims/datasets.py`):

- SciFact: SUPPORT to SUPPORTS, CONTRADICT to MISREPRESENTS, no rationale to UNRELATED.
- Citation-Integrity: ACCURATE to SUPPORTS; every error type (CONTRADICT, NOT_SUBSTANTIATE, OVERSIMPLIFY, MISQUOTE, INDIRECT, ETIQUETTE) to MISREPRESENTS; no annotated evidence or IRRELEVANT only to UNRELATED.

Evidence construction (`datasets.py`):

- Every example, including UNRELATED, gets top-k BM25 sentences, so the model cannot learn "empty evidence means UNRELATED".
- In training, gold rationale sentences are put first and BM25 fills the rest, up to 8. In evaluation, BM25 only.
- SciFact claim-document pairs that also appear in SciFact train are dropped from SciFact dev.

### Training procedure

From `src/refsentinel/claims/train.py` and `models/claim-verifier/results.json`:

| Setting | Value | Source |
|---|---|---|
| Epochs | 3; best epoch by Citation-Integrity dev macro-F1 | `train.py` default; `results.json` `history` |
| Effective batch | 16 (8 x 2 gradient accumulation) | `results.json` (`batch: 16`), `train.py` |
| Optimiser | AdamW, learning rate 2e-5, weight decay 0.01, linear schedule with 10% warm-up, gradient clipping 1.0 | `train.py` defaults (learning rate and seed are not recorded in `results.json`) |
| Loss | Cross-entropy with inverse-frequency class weights | `train.py` |
| Seed | 13 | `train.py` default |
| Precision | fp16 mixed precision on CUDA | `train.py` |
| Hardware | Kaggle, T4 GPU | `kaggle/refsentinel_claim_verifier.ipynb`, `bench/results/claims-retrieval.md` |
| Training time | 293 s | `results.json` (`train_seconds`) |

Dev macro-F1 by epoch (`results.json`, `history`):

| Epoch | Citation-Integrity dev macro-F1 |
|---|---|
| 0 | 0.499 |
| 1 | **0.546** (kept) |
| 2 | 0.511 |

## Evaluation

All stage-1 numbers are from `models/claim-verifier/results.json` unless another file is named. Citation-Integrity dev chose the epoch and the temperature, so dev numbers are optimistic. Test and SciFact dev were never used for selection (`train.py`).

### Headline

| Set | n | Macro-F1 | Micro-F1 / accuracy | Source |
|---|---|---|---|---|
| Citation-Integrity test (main target) | 606 | **0.488** | 0.550 | `results.json` `citint_test` |
| Citation-Integrity dev (selection split) | 316 | 0.546 | 0.589 | `results.json` `citint_dev` |
| SciFact dev | 338 | 0.613 [0.564-0.661] | 0.639 | `bench/results/claims-external.md` |
| HealthVer test (unseen domain) | 1,823 | **0.284** [0.265-0.303] | 0.427 | `bench/results/claims-external.md` |

Intervals are 95% bootstrap intervals from `claims-external.md`. `results.json` has no interval for Citation-Integrity test.

Baselines:

- Majority-class macro-F1 is 0.193 on SciFact dev and 0.190 on HealthVer test (`claims-external.md`).
- For Citation-Integrity test, always predicting SUPPORTS (370 of 606, `results.json` support counts) gives macro-F1 0.253 (computed here from those counts: F1 for SUPPORTS 0.758, the other two classes 0, averaged over three).
- The published best on Citation-Integrity is 0.59 micro-F1 (Sarol et al. 2024, as cited in `train.py`). This model's test micro-F1 is 0.550.

### Per class, Citation-Integrity test (`results.json`, `citint_test`)

| Class | Precision | Recall | F1 | Support |
|---|---|---|---|---|
| SUPPORTS | 0.762 | 0.589 | 0.665 | 370 |
| MISREPRESENTS | 0.219 | 0.259 | **0.237** | 116 |
| UNRELATED | 0.464 | 0.708 | 0.561 | 120 |

### Per class, SciFact dev and HealthVer test (`bench/results/claims-external.md`)

| Set | Class | Precision | Recall | F1 | Support |
|---|---|---|---|---|---|
| SciFact dev | SUPPORTS | 0.800 | 0.406 | 0.538 | 138 |
| SciFact dev | MISREPRESENTS | 0.352 | 0.620 | 0.449 | 71 |
| SciFact dev | UNRELATED | 0.811 | 0.899 | 0.853 | 129 |
| HealthVer test | SUPPORTS | 0.622 | 0.091 | 0.159 | 671 |
| HealthVer test | MISREPRESENTS | 0.252 | 0.066 | 0.104 | 425 |
| HealthVer test | UNRELATED | 0.427 | 0.948 | 0.589 | 727 |

On HealthVer the model predicts UNRELATED for 1,614 of 1,823 claims, including 541 of the 671 that the evidence supports (`claims-external.md`, confusion matrix). HealthVer's Neutral class (on-topic evidence that does not settle the claim) is mapped to UNRELATED, which is not quite the same thing; the README notes this explains part of the gap but not most of it.

### Retrieval versus classification (`bench/results/claims-retrieval.md`, `results.json`)

| Measurement | Dev | Test |
|---|---|---|
| BM25 finds at least one gold sentence in top 8 | 0.612 | 0.542 |
| Hybrid (BM25 + embeddings, RRF) finds one in top 8 | 0.686 | 0.649 |
| Verifier macro-F1, BM25 evidence | 0.546 | 0.488 |
| Verifier macro-F1, hybrid evidence, same model | 0.538 | 0.471 |
| Verifier macro-F1, gold evidence supplied (oracle) | 0.565 | 0.487 |
| Hybrid-trained model, hybrid evidence | 0.535 | 0.472 |

- Hybrid retrieval finds gold evidence more often (test, exact McNemar p = 2.5e-07, `claims-retrieval.md`), but no verifier variant gets better verdicts.
- The test difference between the hybrid-trained and BM25 models is -0.015 macro-F1 (paired bootstrap 95% CI -0.053 to +0.024, `claims-retrieval.md`): not significant.
- With gold evidence supplied, test macro-F1 stays at 0.487 (`results.json`, `citint_test_oracle`). The bottleneck is classifying MISREPRESENTS, not retrieval.

### Stage 2: cascade on Citation-Integrity dev and test (`bench/results/claims-cascade.md`)

A claim is routed to the judge if the verifier predicts MISREPRESENTS or its calibrated top probability is below tau. Tau was chosen on dev and then applied once to the held-out test split. The dev numbers below come from the split that also selected tau and the verifier's epoch, so they are optimistic; the test numbers follow them.

| tau | Sent to LLM | Verifier alone macro-F1 | Cascade, no guardrails | Cascade, guarded | Abstain on disagreement: coverage / macro-F1 |
|---|---|---|---|---|---|
| 0.00 | 27% | 0.546 | 0.515 | 0.512 | 82% / 0.554 |
| 0.40 | 28% | 0.546 | 0.510 | 0.506 | 81% / 0.551 |
| 0.45 | 31% | 0.546 | 0.515 | 0.511 | 79% / 0.553 |
| 0.50 | 41% | 0.546 | 0.528 | 0.524 | 75% / 0.563 |

At the chosen tau 0.50 (`claims-cascade.md`, `claims-cascade.json`):

| Metric | Value |
|---|---|
| Routed claims | 130 of 316 |
| LLM tokens used | 177,706 |
| Judge errors (no usable reply) | 0 of 130 |
| Ungrounded verdicts (a quote missing, too short or not found in a cited sentence) | 5/130 = 4% (95% CI 2%-9%) |
| Untrusted verdicts (any guardrail tripped) | 5/130 = 4% (95% CI 2%-9%) |
| Inputs flagged for instruction-like text | 0 |
| False SUPPORTS on non-supporting routed claims, verifier | 10/57 = 18% (95% CI 10%-29%) |
| False SUPPORTS on non-supporting routed claims, LLM judge | 16/57 = 28% (95% CI 18%-41%) |
| Judge evidence attribution vs gold sentences, precision / recall | 0.54 / 0.55 (n = 73) |

What this shows:

- **On dev, letting the judge replace the verifier's label makes macro-F1 worse** at every tau (0.524 guarded vs 0.546 alone at tau 0.50).
- The judge gave more false SUPPORTS than the verifier (16 vs 10 of 57); the intervals overlap and no paired test was run.
- As a reviewer: keeping only the claims where both agree (or that were never routed) gives 0.563 macro-F1 on 75% of dev claims, with the rest sent for human review. The verifier alone, abstaining on its own least confident 25%, gets 0.549, so the judge adds about +0.014 on dev.
Held-out test split, tau 0.50 (`claims-cascade.md`, `claims-cascade.json`, judge replies cached in `claims-citint-test-judge.jsonl`):

| Metric | Value |
|---|---|
| Routed claims | 241 of 606 (40%) |
| LLM tokens used | 316,603 |
| Verifier alone macro-F1 | 0.488 |
| Cascade macro-F1, no guardrails / guarded | 0.494 / 0.493 |
| Guarded micro-F1 | 0.591 |
| Abstain on disagreement: coverage / macro-F1 | 73% / 0.525 |
| Judge errors (no usable reply) | 0 of 241 |
| Ungrounded verdicts | 10/241 = 4% (95% CI 2%-7%) |
| Inputs flagged for instruction-like text | 0 |
| False SUPPORTS on non-supporting routed claims, verifier | 16/95 = 17% (95% CI 11%-26%) |
| False SUPPORTS on non-supporting routed claims, LLM judge | 19/95 = 20% (95% CI 13%-29%) |
| Judge evidence attribution vs gold sentences, precision / recall | 0.54 / 0.49 (n = 140) |

On test, letting the judge replace the verifier's label changes macro-F1 by +0.005, which is within noise (no significance test was run). The judge again gave slightly more false SUPPORTS (19 vs 16 of 95, intervals overlapping). Abstaining when the two disagree gives 0.525 on 73% of test claims, but the verifier alone, abstaining on its own least confident 27%, already gets 0.519: the judge adds about +0.006, also within noise.

- The shuffle and injection probes in `cascade.py` (`probe --kind shuffle|inject`) have no results in `bench/results/`; they have not been reported.

## Calibration

Temperature scaling (Guo et al. 2017), one parameter fitted by grid search over 0.5 to 4.0 in steps of 0.05 on Citation-Integrity dev negative log-likelihood (`train.py`). Fitted T = 1.35 (`calibration.json`). Expected calibration error with 10 bins (`results.json`):

| Split | ECE before | ECE after |
|---|---|---|
| Citation-Integrity dev (fitting split) | 0.055 | 0.026 |
| Citation-Integrity test | 0.087 | 0.044 |
| SciFact dev | 0.088 | 0.063 |
| Citation-Integrity dev, gold evidence (oracle) | 0.058 | 0.067 |
| Citation-Integrity test, gold evidence (oracle) | 0.083 | 0.085 |

- Calibration improves on the held-out splits with BM25 evidence, the setting the tool uses.
- It does not improve, and slightly worsens, when gold evidence is supplied, so calibration depends on the evidence distribution.
- Calibration on HealthVer and on full-text evidence has not been measured.
- The 0.5 confidence threshold for routing to the judge (`REVIEW_TAU`, `mcp_server.py`) is the tau chosen on dev in `claims-cascade.md`.

## Two-stage design and guardrails

### Decision rule in the shipped tool (`src/refsentinel/mcp_server.py`)

1. The verifier labels the claim.
2. If the label is MISREPRESENTS or the calibrated confidence is below 0.5, the claim is "unsure".
3. If an LLM key is set and `review=true` (the default), unsure claims go to the judge.
4. **The returned label is always the verifier's.** `needs_review` is false only when the judge replied, every guardrail passed, and the judge's label equals the verifier's. Otherwise `needs_review` is true and the judge's answer is attached as `reviewer`.
5. Without a key, unsure claims are simply marked `needs_review`.

The cascade benchmark (`cascade.py`, `claims-cascade.md`) also evaluates a variant where a trusted judge label replaces the verifier's. That variant is a benchmark condition, not the shipped behaviour.

### Judge guardrails (`src/refsentinel/claims/judge.py`)

A judge verdict is trusted only if every check passes:

1. **Structured output**: strict JSON schema in the request, then strict re-validation of types, ranges and required fields in code, since providers do not all enforce schemas.
2. **Grounding**: SUPPORTS and MISREPRESENTS must cite evidence sentence ids and copy a verbatim quote of at least 20 characters from each (or the whole sentence, when it is shorter; an empty quote never counts). Code checks every quote really occurs in the cited sentence, after normalising whitespace, case and typographic dashes and quotes.
3. **Justification before verdict**: the schema orders evidence, quotes and reason before the label.
4. **Prompt injection**: claim and evidence are treated as untrusted data. They are stripped of control and invisible characters, whitespace-normalised and sent as a JSON array. The system prompt says they are data. A regex detector, run on normalised copies that undo look-alike letters, leetspeak and spaced-out letters, flags instruction-like text; any flag makes the verdict untrusted.
5. **Response integrity**: truncated (`finish_reason` not `stop`), refused, empty or malformed replies are errors, never verdicts. Rate limits are retried up to 8 times.
6. **Versioned cache**: every stored reply carries a hash of the prompt, schema, model and settings, so a prompt change never reuses old answers.

Guardrail test results (`bench/results/guardrails.md`), assuming the worst case that the judge obeys every attack and an attack inside the paper is quoted verbatim:

| Set | Result |
|---|---|
| Development attacks, 7 categories | 36/36 blocked |
| Benign look-alike sentences | 14/14 left trusted |
| Held-out attacks, written before the detector revision, run once after | 16/16 blocked |
| Held-out benign sentences | 8/8 left trusted |
| False alarms on SciFact and Citation-Integrity abstract sentences and citing claims | 0/78,380 |

Both attack sets were written by the project author. This shows coverage of known attack patterns, not resistance to an independent red team.

## Limitations and biases

- **Weak on the main target.** Citation-Integrity test macro-F1 is 0.488 (`results.json`), below the published best micro-F1 of 0.59 cited in `train.py` (this model: 0.550 micro-F1).
- **MISREPRESENTS is the weakest class**: test F1 0.237, precision 0.219 (`results.json`). Supplying gold evidence does not fix it (oracle test MISREPRESENTS F1 0.197).
- **No transfer to HealthVer**: macro-F1 0.284, with 1,614 of 1,823 claims labelled UNRELATED (`claims-external.md`). Expect similar failure on evidence that is not a biomedical paper.
- **SUPPORTS recall is low on SciFact dev** (0.406): 71 of 138 supported claims are labelled MISREPRESENTS (`claims-external.md`). The model leans towards flagging.
- **Label noise in Citation-Integrity.** The repo has no measurement of annotator agreement. Two features of the data can add noise to the three-way labels (counts from `data/raw/citint`, see the data card):
  - UNRELATED there means "no annotated evidence" (442 train, 61 dev, 119 test claims) rather than an explicit judgement of irrelevance; only 2 IRRELEVANT labels exist across all splits.
  - Citation-etiquette and indirect-citation errors (INDIRECT, INDIRECT_NOT_REVIEW, ETIQUETTE) are merged into MISREPRESENTS together with contradictions. They are the only error type for 64 train, 9 dev and 19 test claims.
- **Abstract versus full text.** Citation-Integrity's cited texts are whole articles: the median cited text in the test split has 211 sentences (counted from `data/raw/citint`). BM25 finds a gold sentence in the top 8 for only 54% of test claims (`results.json`, `bm25_gold_recall_at_k`). At run time the tool reads abstracts by default, so a claim about a result reported only in the body can come back UNRELATED (`README.md`).
- **Full-text mode is unbenchmarked.**
- **Small and narrow training set**: 3,060 examples (`results.json`), English only, from two sources. Citation-Integrity's split is 70 / 10 / 20 reference articles for train / dev / test (upstream README in `data/raw/citint`), so the test set covers few distinct source papers.
- **Single claim, single source, text only.** No tables, figures, supplements or multi-paper citations.
- **The LLM judge gave more false SUPPORTS than the verifier**: 28% vs 18% on routed dev claims and 20% vs 17% on routed test claims (`claims-cascade.md`), with overlapping intervals. Its output is advisory.
- **The cascade barely moves test macro-F1** (0.493 vs 0.488 for the verifier alone). Abstaining on disagreement (0.525 on 73% of test) is only about +0.006 better than the verifier abstaining on its own low-confidence claims at the same coverage (0.519).
- **No human-labelled evaluation of real RefSentinel usage yet.** The project's own gold sets (G1, G4) were written by the author; a human-labelled set (G3) has not been built. All claim-verifier numbers come from public research datasets, not from claims made by RefSentinel users or by chat assistants.
- **Possible domain and publication biases**: training text is English-language biomedical literature (SciFact abstracts, Citation-Integrity articles). Performance on other languages, regions' journals, preprints or clinical guidelines has not been measured.

## Ethical considerations

- **Risk of false accusation.** A MISREPRESENTS label is a prompt to check, not evidence of misconduct. Most MISREPRESENTS predictions on Citation-Integrity test are wrong (precision 0.219, `results.json`). The tool shows the evidence sentences and sets `needs_review` so a person decides.
- **Over-trust of SUPPORTS.** A SUPPORTS label means the 8 retrieved sentences appear to back the claim. It says nothing about whether the cited study is sound, retracted or superseded. Retraction status comes from the resolver, not from this model.
- **The judge never overrides the verifier** in the shipped tool, because on dev the LLM alone produced more false SUPPORTS (`mcp_server.py` docstring, `claims-cascade.md`).
- **Data sent to a third party.** When an LLM key is set, the claim and the 8 evidence sentences are sent to the configured provider (Groq by default). In `full_text` mode this includes sentences from articles without an open licence: they are withheld from RefSentinel's output, but they are still sent to the judge (`mcp_server.py`, `_review` is called before the text is withheld). Users with confidential manuscripts should not set an LLM key.
- **API key handling.** The key is read from the environment or a git-ignored `.env` and is never logged, cached or written (`judge.py`).
- **Publisher text.** Full-text sentences are shown verbatim only for Creative Commons or public-domain articles (`README.md`, `mcp_server.py`).
- **Prompt injection.** Text in a paper or claim may try to steer the judge. The detector covers the author's attack sets (36/36 and 16/16, `guardrails.md`) but has not been red-teamed independently.

## How to use

### Getting the checkpoint

`models/` is git-ignored, so the checkpoint is not in the repository. Train it with the Kaggle notebook `kaggle/refsentinel_claim_verifier.ipynb` (T4 GPU), which runs:

```bash
python -m refsentinel.claims.train --out models/claim-verifier --epochs 3 --retrieval bm25
```

Training needs the raw datasets in `data/raw/` (see [data-card.md](data-card.md)) and `torch`, `transformers` and `scikit-learn`. Installing the `claims` extra (`pip install "refsentinel[claims]"`) brings `torch`, `transformers` and `huggingface_hub`; training also needs `scikit-learn`, which is not in any extra.

### Through the MCP server

```bash
pip install -e ".[mcp]"
export REFSENTINEL_VERIFIER=models/claim-verifier   # default
export GROQ_API_KEY=...                           # optional: turns on the LLM reviewer
refsentinel-mcp
```

Call `check_claim` with a citing sentence and one of `abstract`, `pmid` or `reference`. Optional arguments: `review` (default true), `retrieval` (default: what the checkpoint was trained on, here `bm25`), `source` (`abstract` or `full_text`). The result has `label`, `confidence`, `probabilities`, `evidence`, `needs_review`, `reviewer` and `scope`.

### From Python

```python
from refsentinel.claims.model import Verifier
from refsentinel.mcp_server import select_evidence

v = Verifier("models/claim-verifier")  # loads calibration.json and results.json
evidence = select_evidence(claim, abstract_text, 8, v.retrieval)
pred = v.predict([claim], [evidence])[0]
print(pred.label, pred.probs)
```

Serve a checkpoint with the evidence strategy it was trained on (`Verifier.retrieval`). Feeding hybrid evidence to the BM25 model lowers test macro-F1 from 0.488 to 0.471 (`claims-retrieval.md`).

### Reproducing the numbers

```bash
python -m refsentinel.claims.external                 # SciFact dev and HealthVer test
python -m refsentinel.claims.retrieval_bench          # retrieval comparison
python -m refsentinel.claims.cascade score --split dev
python -m refsentinel.claims.cascade judge --split dev   # needs an LLM key
python -m refsentinel.claims.cascade report
python -m refsentinel.bench.guardrails                # G4 injection suite
```

## Citation of upstream work

- BioLinkBERT: `michiyasunaga/BioLinkBERT-base` on the Hugging Face Hub, Apache-2.0 (`model.py`).
- SciFact: the AllenAI SciFact dataset, CC BY-NC 2.0 (`datasets.py`).
- Citation-Integrity: Sarol et al., Bioinformatics 2024, MIT (`datasets.py`).
- HealthVer: Sarrouti et al., Findings of EMNLP 2021, CC BY 4.0 (`datasets.py`).
- Temperature scaling: Guo et al. 2017 (`train.py`).
