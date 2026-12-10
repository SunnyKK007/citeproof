# Retraction coverage: live sources vs the offline index

Random sample of 300 retractions from the Retraction Watch snapshot
2026-12-10 (seeded), each looked up the way the checker
does: Crossref by DOI, PubMed by PMID. 300 lookups completed.

| | Flagged as retracted | 95% CI |
|---|---|---|
| Live sources only (Crossref + PubMed) | 296/300 = 98.7% | 96.6% to 99.5% |
| Live sources + offline index | 300/300 = 100.0% | 98.7% to 100.0% |

- Retractions only the index caught: 4.
- Crossref flagged 97.7% of the 300 sampled retractions that have a DOI.
- Every sampled retraction has a DOI, so PubMed-only coverage is not measured here.
- Median live lookup 1115 ms (with the HTTP cache cold or warm as found);
  index lookup 634.6 microseconds, with no network.

The sample comes from the same database the index is built from, so the "with index" row is
coverage of Retraction Watch by construction; the useful number is the gap between the rows.
