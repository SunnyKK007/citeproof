# Citation failure modes CiteProof tests for

Patterns documented in studies of LLM-generated references, with the verdict CiteProof should give. Each row has an offline test in `tests/test_scenarios.py`.

| Pattern | Example | Expected | Evidence |
|---|---|---|---|
| Fully fabricated | Plausible title, invented authors | `not_found` | [Ansari 2026](https://arxiv.org/html/2602.05930): 66% of NeurIPS 2025 fabrications |
| Real identifier, wrong paper | Correct-looking DOI that resolves to an unrelated paper | flag `identifier_mismatch` | [Emsley 2023](https://www.ncbi.nlm.nih.gov/pmc/articles/PMC10439949/); 29% of fabrications in Ansari 2026 carried a working link to an unrelated paper |
| Real title, invented authors | | `wrong_metadata`, flag `author_mismatch` | Ansari 2026; GPTZero taxonomy |
| Chimera | Title of paper A, authors and year of paper B | `wrong_metadata`, flag `chimeric` | [Niimi 2025](https://arxiv.org/html/2510.25378) |
| One-token edit | "type 1" for "type 2" | `needs_review` | found in review; character similarity alone scores it 0.99 |
| Placeholder text | "DOI: to be updated" | never `verified`, flag `placeholder` | Ansari 2026 |
| Retracted paper | Wakefield 1998 | `retracted` | Retraction Watch |
| Legitimate drift | Online year one less than the print year; page ranges with en-dashes; compound surnames | `verified` | [RefChecker](https://github.com/markrussinovich/refchecker) excludes drift for the same reason |

**When a source cannot be reached,** the result lists it in `sources_failed`.
- If Crossref did not answer, or fewer than two sources answered, "not found" becomes `needs_review`.
- Otherwise the verdict stays, with lower confidence.
