# Citation failure modes RefSentinel tests for

Patterns documented in studies of LLM-generated references, with the verdict RefSentinel should give. Each row has an offline test in `tests/test_scenarios.py`.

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

## Added after live testing (2026-12-08)

- **Unregistered DOI:** an invented DOI in a real-looking format (for example `10.1038/s41587-021-...`) matches nothing. RefSentinel now asks the Handle System, which knows every registration agency; "not registered anywhere" raises confidence that the reference is fabricated (`doi_not_registered`).
- **Real DOI outside the indexes:** arXiv and Zenodo DOIs are registered with DataCite, not Crossref. Such a reference is real even when no index has it, so it is reported as "check by hand" (`doi_outside_index`), never "not found".
- **Later repost of a real paper:** "Attention is all you need" (2017) has no Crossref record, but a 2025 repost does. Matching the repost used to report "wrong year". Now a year-only difference against a preprint or repost is "check by hand" (`preprint_only`).
