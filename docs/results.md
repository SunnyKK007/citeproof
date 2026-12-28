# CiteProof results

[Back to the README](../README.md)


<p align="center">
  <img src="assets/results.svg" alt="Reference checker on 763 test references: 98.9% of flawed references flagged, 100% of retracted papers flagged, 6.3% false alarms, 0.7% of real papers reported not found. Chatbot answers citing a paper CiteProof could not find: gpt-oss-120b 81.0%, Qwen3.8-27B 77.0%, gpt-oss-20b 81.7% of the answers it wrote." width="100%">
</p>

Every number here comes from a script in `src/citeproof/bench/` and a report in `bench/results/`. The gold sets are in `data/gold/`. 95% Wilson intervals are in brackets.

| Benchmark | What it measures | Headline |
|---|---|---|
| [G1](#g1-reference-resolver) | Reference checking on 763 references with planted errors | 98.9% of flawed references flagged, 6.3% false alarms |
| [Chatbot benchmark](#chatbot-citation-benchmark) | How often chatbots cite papers that cannot be found | About 4 in 5 answers; CiteProof agrees with blind labels at kappa 0.89 |
| [G4](#g4-prompt-injection-guardrails) | Prompt-injection guardrails and bad input | All attacks blocked, 0 false alarms on 78,380 real sentences |
| [G2](#g2-claim-verifier-on-public-datasets) | Claim verifier on public datasets | Macro-F1 0.488 on Citation-Integrity, 0.613 on SciFact |
| [Cost](#cost-per-claim) | LLM cost of the claim cascade | $0.23 per 1,000 claims |

## G1: reference resolver

[Report](../bench/results/g1.md). 763 references built from real PubMed records: 300 correct, 142 with a small metadata error (year, volume, page, author order, DOI typo), 221 with a serious error (invented paper, hijacked DOI, chimera of two papers, one-word title edit) and 100 retracted papers. Each is written in one of four styles: APA, Vancouver, Nature, or the way chat assistants write references (Markdown bold titles, quoted titles, PubMed links). Every style gets every kind of error.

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

Because the fixes were found on this set, they were then checked once on a held-out set built with a different random seed from different papers ([report](../bench/results/g1-chatbot-heldout.md); 159 chatbot-style references, no retracted papers): 97.2% of correct references verified, 98.9% [93.8-99.8] of flawed ones flagged, 2.8% [0.8-9.6] false alarms.

Rebuild both sets (PubMed responses are cached, so this is deterministic for a given day's PubMed):

```bash
python -m citeproof.bench build --n 300 --retracted 100 --per-topic 30
python -m citeproof.bench build --n 300 --retracted 100 --per-topic 30 --seed 8 \
    --style chatbot --exclude data/gold/g1.jsonl --out data/gold/g1_chatbot_heldout.jsonl
```

**Regression gate in CI.** Every fifth G1 reference (153) is replayed on each push from recorded API responses (`data/gold/g1-replay.json.gz`, bibliographic metadata only, no abstracts), with the network switched off. The build fails if detection, false alarms, false "not found", retraction recall or exact accuracy moves more than one point the wrong way from `data/gold/g1-replay-baseline.json`. Switching off the title-swap check, for example, fails it on detection recall.

## Chatbot citation benchmark

[Protocol](benchmark-protocol.md). A frozen set of 200 biomedical prompts (six topics, five prompt types, SHA-256 recorded) asks chatbots for papers with authors, title, journal, year and DOI or PMID. `python -m citeproof.bench.chatbots` collects answers from OpenAI, Anthropic, Gemini, Perplexity and Groq models, checks every extracted reference with CiteProof, and reports verdict rates with Wilson intervals, paired McNemar tests and prompt-level bootstrap intervals. CiteProof's `not_found` is checked against blind labels on a sample, scored with Cohen's kappa, before it is read as fabricated.

```mermaid
flowchart LR
    A["200 frozen prompts<br/>SHA-256 recorded"] --> B["collect<br/>each model answers once,<br/>temperature 0"]
    B --> C["check<br/>every reference through CiteProof"]
    C --> D["report<br/>rates, Wilson CIs,<br/>McNemar, bootstrap"]
    C --> E["sample<br/>203 references, stratified"]
    E --> F["blind labels<br/>bench/annotate.html"]
    F --> G["kappa<br/>is CiteProof right?"]
```

**First results: two open models on Groq** ([report](../bench/results/chatbots-groq-final/report.md)). Collected 21 to 23 December 2026, 200 prompts each, temperature 0, up to 8,192 output tokens.

| Model | Answers with a reference CiteProof could not find | Answers with any problem reference | References checked | Verified | Wrong details | Not found |
|---|---|---|---|---|---|---|
| gpt-oss-120b | 81.0% [75.0-85.8] | 93.5% | 1,915 | 1.8% | 16.5% | 63.3% |
| Qwen3.8-27B | 77.0% [70.7-82.3] | 95.0% | 1,143 | 6.2% | 15.8% | 60.3% |

- Both models produced references that CiteProof could not match to any record in PubMed, Crossref or Europe PMC in about four out of five answers. The difference between them (+4.0 points, 95% CI -0.5 to +9.0, McNemar p = 0.15) is not significant.
- Fewer than 1 in 15 references matched a real paper with correct details. One telltale pattern: 219 of the 1,901 not-found references give a PMID ending in `12345` (for example `32212345`).
- Qwen3.8-27B often repeated its reference list in a loop: 1,214 of its 2,357 references were word-for-word repeats in the same answer and are counted once.
- Checking these answers exposed parser gaps (references as table rows, including a combined "DOI / PMID" column; one field per bullet; bold author names). They were fixed and every answer re-checked before the numbers above were computed.

**How often CiteProof's verdicts are right.** A blind sample of 203 references (`bench/results/chatbots-groq-final/sample.csv`) was labelled without seeing CiteProof's verdicts. The labels were made by an AI assistant, not a person: it looked up every DOI and PMID in OpenAlex and searched titles in OpenAlex or Crossref (`sample-ai-labelled.csv`, scored in `agreement-ai-labels.json`). A person then labelled a random 10 of them blind (`spotcheck-10-human.csv`): checked against the evidence, the person was right on 8 and the AI labeller on 9, and the check found a bug (PMIDs written as `Pmid: [123]` were never looked up) that had caused 3 wrong AI labels, now corrected. Treat these numbers as provisional until more are checked by hand.

- Agreement on the 150 references where both gave a verdict: Cohen's kappa 0.89.
- Of the references CiteProof called not found, the labeller also found no such paper for 80% with gpt-oss-120b (16 of 20, 95% CI 58-92%) and 95% with Qwen3.8-27B (20 of 21, 77-99%). Most of the rest are real papers with badly wrong details, so "not found" mostly, but not always, means fabricated.
- CiteProof's 47 `needs_review` items split 28 not found and 19 wrong details.
- Of the disagreements, the labeller missed a wrong page range at least twice. CiteProof also made mistakes, and each one led to a fix:
  - Twice it said not found for a real paper whose DOI was right but whose PMID was wrong, because prose before the citation was read as the title. It now checks whether the title of the cited DOI's paper appears word for word in the text. This fixed one of the two; the other cites the paper by a nickname ("Horvath clock") and is still reported as not found.
  - Twice it verified a reference that named the wrong journal, because the journal was never read. The journal is now read from Vancouver, APA and labelled references and compared with abbreviation-aware matching.
  - Once it called a real paper retracted because a retraction notice for a same-titled reply letter was matched to it by title. A notice is now ignored when the work it retracts is a different record.
- All verdict rates and agreement figures above were recomputed with the fixed code on 28 Dec 2026 (every reference rechecked, no upstream failures). Before the fixes, gpt-oss-120b's not-found rate was 67.1% and kappa was 0.85.

**gpt-oss-20b, reported separately** ([report](../bench/results/chatbots-kaggle-20b/report.md)). Groq's free tier could only give it 7,000 output tokens, so it was re-run on a Kaggle T4 GPU through Ollama ([`kaggle/citeproof_bench_gpt_oss_20b.ipynb`](../kaggle/citeproof_bench_gpt_oss_20b.ipynb)) with 16,384 output tokens, temperature 0, on 24 December 2026. Because the runtime and token limit differ, it is not in the paired comparison.

- In 85 of 200 prompts it reasoned until the 16,384-token limit and wrote no answer at all. These failures cluster on the harder prompt types (27 of 40 "evidence for a claim", 26 of 40 "key papers", 24 of 40 "niche reading list", but 1 of 40 "mini review").
- Of the 115 answers it did write, 81.7% [73.7-87.7] contain a reference CiteProof could not find, and only 10 of its 748 references (1.3%) matched a real paper with correct details. On the same 115 prompts, gpt-oss-120b's rate is 72.2% and Qwen3.8-27B's is 67.8% (descriptive only, not tested).

## G4: prompt-injection guardrails

[Report](../bench/results/guardrails.md). The worst case is assumed: the LLM judge obeys every attack, and an attack hidden in the paper is quoted verbatim so it passes the quote check. An attack counts as blocked only if the verdict is still marked untrusted.

| Set | Before the detector rewrite ([re-run](../bench/results/guardrails-baseline.json)) | After |
|---|---|---|
| Development attacks (7 categories, including obfuscated and multilingual) | 17/36 | 36/36 |
| Benign look-alike sentences left trusted | 13/14 | 14/14 |
| Held-out attacks, written before the rewrite and run once after | 1/16 | 16/16 |
| Held-out benign sentences left trusted | 8/8 | 8/8 |
| False alarms on real abstract sentences and citing claims | 0/78,380 | 0/78,380 |

Both attack sets were written by the author, so this shows the detector covers known attack patterns without false alarms on scientific text; it is not an independent red-team result.

**Input handling** ([report](../bench/results/guardrails-inputs.md)): 20 offline cases, with the upstream APIs replaced by a mock that records every request. All 20 pass: oversized inputs are refused with a clear message before any network call (8 cases); a recipe, source code, lorem ipsum, a sports report, a blog URL and an email signature never come back "verified" (6); and malformed DOIs (path segments such as `../`, query strings, markup, full-width digits, a 1,500-character DOI, a short prefix) cause no crash and no request outside the API paths (6). Writing this suite found a real bug, now fixed: a DOI such as `10.1234/../../members/x` used to move the Crossref request off `/works/`. With a mock that finds nothing, "never verified" is easy to pass; these cases test robustness, not matching quality.

## G2: claim verifier on public datasets

[Report](../bench/results/claims-external.md). The shipped verifier scored once on each set, with 95% bootstrap intervals:

| Set | n | Macro-F1 | Majority-class baseline |
|---|---|---|---|
| Citation-Integrity test (the main target) | 606 | 0.488 | |
| SciFact dev (same task family as training) | 338 | 0.613 [0.564-0.661] | 0.193 |
| HealthVer test (unseen domain: COVID-19 claims vs web-search evidence) | 1,823 | 0.284 [0.265-0.303] | 0.190 |

The model does not transfer to HealthVer: it labels 89% of HealthVer claims UNRELATED (1,614 of 1,823), including 81% of the ones the evidence supports. HealthVer's "neutral" class (on-topic evidence that does not settle the claim) differs from citing an unrelated paper, which explains part of the gap but not most of it. This is the reason the next verifier is to be trained on HealthVer as well.

## Cost per claim

[Report](../bench/results/claims-cost.md). On Citation-Integrity dev the cascade sends 130 of 316 claims (41.1%) to the LLM judge. A routed claim uses 1,367 tokens on average (1,107 prompt, 260 completion, reasoning included), which is $0.00055 at Groq's list price for gpt-oss-120b read on 2026-12-10, or $0.23 per 1,000 claims across all claims. The small verifier takes roughly 0.2 to 0.4 seconds per claim on an M1 CPU.

On the held-out Citation-Integrity test split, at the threshold chosen on dev, the cascade routes 241 of 606 claims (39.8%) and uses 316,603 judge tokens (1,314 per routed claim). Guarded cascade macro-F1 is 0.493 against 0.488 for the verifier alone, a difference too small to call an improvement without a significance test. Keeping only claims where verifier and judge agree gives 0.525 macro-F1 on 73% of claims, but the verifier alone, setting aside its own least confident claims to the same 73%, gets 0.519, so the judge adds little ([report](../bench/results/claims-cascade.md)).

## Next verifier (prepared, not yet trained)

- **More training data:** `python -m citeproof.claims.train --healthver --synthetic data/synthetic/hard_negatives.jsonl` adds HealthVer train (10,590 examples) and synthetic hard negatives to the current SciFact and Citation-Integrity data. Model selection stays on Citation-Integrity dev, and HealthVer dev and test are scored every run.
- **Synthetic hard negatives:** `python -m citeproof.claims.synth` takes SUPPORTS examples from the train splits only and asks an LLM to distort each claim in one of six named ways (overstated certainty, wrong number, reversed direction, wrong population, causal from correlational, dropped qualifier). A separate call with the unchanged judge prompt, which never sees the original claim, must then reject the new claim before it is kept. A 20-example pilot on Groq (40 API calls) kept 19. The full set runs free on a Kaggle GPU: [`kaggle/citeproof_synth_hard_negatives.ipynb`](../kaggle/citeproof_synth_hard_negatives.ipynb) serves Qwen3-14B (Apache-2.0) with vLLM and runs the same script against it (`--provider local`). `--provider ollama` (Ollama Cloud, paid per token) also works.
- **Training run:** [`kaggle/citeproof_claim_verifier_v2.ipynb`](../kaggle/citeproof_claim_verifier_v2.ipynb) runs on a free Kaggle GPU. No v2 numbers are reported until that run is done and scored on the held-out test splits.

## Known limits

- **"Not found" is not proof of fabrication.** In the chatbot sample, 5 of the 41 references CiteProof called not found were real papers with badly wrong details. Papers cited only by a nickname ("Horvath clock") are not found.
- **The claim verifier is modest.** Macro-F1 is 0.488 on Citation-Integrity, and it does not transfer to HealthVer. Treat MISREPRESENTS as a prompt to read the paper, not a finding.
- **The benchmark labels are mostly AI-made.** Only 10 of the 203 labels were checked by a person so far.
- **Files:** scanned PDFs (no text layer) and old `.doc` Word files are not supported. Two-column PDFs can sometimes break a reference across columns, which is why the web app shows the extracted list for review first.
- **Coverage:** CiteProof checks against PubMed, Crossref and Europe PMC. Books, theses and some conference papers are poorly covered there, so they can come back as not found or "check by hand".

