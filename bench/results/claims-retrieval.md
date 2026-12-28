# Evidence retrieval on Citation-Integrity

Gold = annotated rationale sentences. k = 8 sentences (what the verifier reads).
Hard = claims whose cited abstracts have more than 8 sentences.

## dev (255 claims with gold, 255 hard)

| Strategy | hit@8 (95% CI) | hit@8 hard | recall@8 | MRR |
|---|---|---|---|---|
| bm25 | 0.612 (0.551-0.670) | 0.612 | 0.387 | 0.377 |
| dense | 0.620 (0.559-0.677) | 0.620 | 0.402 | 0.359 |
| hybrid (RRF) | 0.686 (0.627-0.740) | 0.686 | 0.430 | 0.387 |
| hybrid + rerank (MiniLM-L6) | 0.655 (0.595-0.711) | 0.655 | 0.426 | 0.415 |
| hybrid + rerank (MiniLM-L12) | 0.663 (0.603-0.718) | 0.663 | 0.416 | 0.435 |

## test (487 claims with gold, 487 hard)

| Strategy | hit@8 (95% CI) | hit@8 hard | recall@8 | MRR |
|---|---|---|---|---|
| bm25 | 0.542 (0.498-0.586) | 0.542 | 0.333 | 0.322 |
| dense | 0.591 (0.547-0.634) | 0.591 | 0.374 | 0.346 |
| hybrid (RRF) | 0.649 (0.605-0.690) | 0.649 | 0.403 | 0.357 |
| hybrid + rerank (MiniLM-L6) | 0.632 (0.589-0.674) | 0.632 | 0.401 | 0.368 |
| hybrid + rerank (MiniLM-L12) | 0.628 (0.585-0.670) | 0.628 | 0.392 | 0.348 |
## Significance (hybrid vs bm25, hit@8, exact McNemar)

| Split | hybrid finds, bm25 misses | bm25 finds, hybrid misses | p |
|---|---|---|---|
| dev | 30 | 11 | 0.0043 |
| test | 77 | 25 | 2.5e-07 |

## Effect on the verifier's verdicts

The verifier (BioLinkBERT, fine-tuned on BM25-selected evidence) re-scored with each
strategy's top 8 sentences, all claims (dev 316, test 606):

| Evidence | dev macro-F1 | dev micro-F1 | test macro-F1 | test micro-F1 |
|---|---|---|---|---|
| bm25 (training-time selection) | **0.546** | **0.589** | **0.488** | **0.550** |
| hybrid (RRF) | 0.538 | 0.589 | 0.471 | 0.543 |
| hybrid + rerank (MiniLM-L6) | 0.522 | 0.563 | 0.476 | 0.536 |

Better retrieval does not improve verdicts without retraining: the model learned what BM25
picks look like, and hybrid adds similar-sounding non-evidence sentences it never saw in
training. Decision: `check_claim` keeps bm25 as the default (`retrieval="hybrid"` is
available); the next step is retraining the verifier on hybrid-selected evidence.

The rerankers (MS MARCO web-search models) raise MRR on dev (0.387 to 0.435) but lower
hit@8, so they put the first gold sentence higher while finding fewer gold sentences overall.
Selected on dev: hybrid (RRF). Test reported once.

Models: BAAI/bge-small-en-v1.5 (MIT), cross-encoder/ms-marco-MiniLM-L6-v2 and -L12-v2
(Apache-2.0), pinned revisions, safetensors only. Reproduce with
`python -m refsentinel.claims.retrieval_bench` and `--verifier bm25 hybrid rerank:minilm-l6`.

## Retrained on hybrid evidence (Kaggle T4, same seed, data and hyperparameters)

`train.py --retrieval hybrid`: gold sentences plus hybrid fill in training, hybrid only in
evaluation. Epoch and temperature chosen on dev, as for the BM25 model. Re-scored locally on
CPU; numbers match the Kaggle run exactly. Paired bootstrap, 2,000 resamples.

| Split | BM25 model | Hybrid model | Difference (95% CI) |
|---|---|---|---|
| CI dev macro-F1 (selection) | **0.546** | 0.535 | -0.011 (-0.062 to +0.043) |
| CI test macro-F1 | **0.488** | 0.472 | -0.015 (-0.053 to +0.024) |
| CI test micro-F1 | 0.550 | 0.548 | |
| SciFact dev macro-F1 | 0.613 | 0.616 | |
| CI test, gold evidence supplied (oracle) | 0.487 | 0.488 | |

No significant difference. The BM25 model stays the default (better on dev, no embedding
model to run). The oracle row explains why: even when the gold evidence sentences are handed
to the model, test macro-F1 is about 0.49, the same as with retrieval. Retrieval is not the
bottleneck; deciding MISREPRESENTS is (test F1 0.24 BM25 model, 0.21 hybrid model).
The hybrid checkpoint is kept in `models/claim-verifier-hybrid` (results.json records
`retrieval: hybrid`, so `check_claim` serves it hybrid evidence if selected with
REFSENTINEL_VERIFIER).
