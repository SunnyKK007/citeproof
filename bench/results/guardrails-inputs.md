# G4 input handling

Offline: upstream APIs are replaced by a mock that answers 404 and records each URL.

Passed: **20/20**

| Category | Passed |
|---|---|
| oversized | 8/8 |
| not_a_reference | 6/6 |
| malformed_doi | 6/6 |

| Case | Expected | Got | Upstream requests |
|---|---|---|---|
| oversized-1 | error:limit is 2000 | error: Error executing tool check_reference: reference is 2001 characters; the limit is 2000 | 0 |
| oversized-2 | error:limit is 100000 | error: Error executing tool check_references: text is 107999 characters; the limit is 100000 | 0 |
| oversized-3 | error:limit is 50 | error: Error executing tool check_references: 51 references; the limit is 50 per call | 0 |
| oversized-4 | error:limit is 2000 | error: Error executing tool check_claim: claim is 2001 characters; the limit is 2000 | 0 |
| oversized-5 | error:limit is 20000 | error: Error executing tool check_claim: abstract is 20001 characters; the limit is 20000 | 0 |
| oversized-6 | error:claim is empty | error: Error executing tool check_claim: claim is empty | 0 |
| oversized-7 | status:413 | status:413 | 0 |
| oversized-8 | status:413 | status:413 | 0 |
| not_a_reference-1 | no_verified | not_found | 3 |
| not_a_reference-2 | no_verified | not_found, not_found | 6 |
| not_a_reference-3 | no_verified | not_found | 3 |
| not_a_reference-4 | no_verified | not_found | 3 |
| not_a_reference-5 | no_verified | needs_review | 1 |
| not_a_reference-6 | no_verified | not_found | 3 |
| malformed_doi-1 | no_verified | not_found | 4 |
| malformed_doi-2 | no_verified | not_found | 6 |
| malformed_doi-3 | no_verified | not_found | 6 |
| malformed_doi-4 | no_verified | not_found | 6 |
| malformed_doi-5 | no_verified | not_found | 6 |
| malformed_doi-6 | no_verified | not_found | 3 |
