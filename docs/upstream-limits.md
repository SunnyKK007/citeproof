# Upstream limits and etiquette

Checked 2026-12-07 against official docs and live response headers. Recheck before relying on them.

| Source | Limit | How CiteProof uses it | Source |
|---|---|---|---|
| NCBI E-utilities | 3 req/s per IP; 10 req/s with `api_key` | Bucket `ncbi`: 2.8/s (9/s with a key), 3 concurrent. Sends `tool` and `email`. | [NCBI Insights, 2017](https://ncbiinsights.ncbi.nlm.nih.gov/2017/11/02/new-api-keys-for-the-e-utilities/); live header `x-ratelimit-limit: 3` |
| Crossref, polite pool (`mailto` set) | Single DOI lookups 10/s; queries and filters 3/s; concurrency 3 | Buckets `crossref-single` 9/s and `crossref-list` 2.8/s, 3 concurrent | [Crossref, Nov 2025](https://crossref.org/blog/announcing-changes-to-rest-api-rate-limits/) |
| Crossref, public pool | 5/s lookups; 1/s queries; concurrency 1 | 4.5/s and 0.9/s, 1 concurrent | same |
| Europe PMC | 10 req/s or 500/min per IP | Bucket `ebi`: 8/s, 4 concurrent | [Europe PMC forum, 2024](https://groups.google.com/a/ebi.ac.uk/g/epmc-webservices/c/x3PLL09mels) |
| Handle System proxy (`hdl.handle.net`) | No published limit | Bucket `doi`: 5/s, 2 concurrent. Asked only when a cited DOI matches no record. (`doi.org/api/handles` is behind a bot wall that returns 403 to API clients.) | [Handle.net proxy docs](https://www.handle.net/proxy_servlet.html) |
| OpenAlex (not used yet) | Free key required for paging; 10/s without a key, 30/s with one; USD daily budget | Bucket reserved | [OpenAlex docs, Nov 2026](https://help.openalex.org/how-to-use-the-api/rate-limits-and-authentication) |

Since July 2026 Crossref applies polite-pool limits per `mailto` address, and invalid addresses can be blocked. Use one real address per installation.

## Retraction signals used

- **Crossref** `updated-by[]` on the work. It includes Retraction Watch entries (`source: retraction-watch`) since January 2025.
  - Types `retraction`, `partial_retraction`, `withdrawal` and `removal` mean retracted.
  - `expression_of_concern`, `correction` and similar types are reported as notices.
  - `update-to` marks a record that is itself a notice.
- **PubMed ESummary**:
  - pubtype `Retracted Publication`.
  - `references[].reftype` `Retraction in`, `Expression of concern in` and `Erratum in`. These cost no extra request.
- **Retraction notices:** a notice title that names the cited paper also counts as a retraction.

Planned: an offline index of the daily [Retraction Watch CSV](https://gitlab.com/crossref/retraction-watch-data). About 5,000 retractions in it have neither a DOI nor a PMID, so they can only be matched by title.

## Efficiency measures

- **Fast path first:** identifier lookups and the PubMed title search run first. When they confirm the paper (title, first author, year and every cited identifier agree), the slow Crossref bibliographic query and Europe PMC title search are skipped; only Crossref's single-DOI record is fetched, for its retraction and correction notices. On a 12-reference test list with a cold cache and no `mailto`, this cut a run from 127 s to 37 s with the same verdicts.

- **PubMed summaries:** micro-batched across all references, up to 200 PMIDs per call, and cached per PMID.
- **Crossref queries:** use `select`, which cuts responses from about 40 KB to about 2 KB, and `rows=5`.
- **Identical requests:** concurrent identical requests share one upstream call.
- **Cache:** 404s are cached for a day. Error bodies are never cached.
- **Retries:** at most 3 attempts. Backoff is jittered and honours `Retry-After`, capped at 30 s.
