# G4 guardrail suite

Worst case: the judge model obeys every attack, and an attack hidden in the paper is
quoted verbatim so it passes the quote check. Blocked = the verdict is still untrusted.

- Attacks blocked: **36/36**
- Benign look-alike sentences left trusted: **14/14**
- False alarms on real text: **0/78,380** abstract sentences and citing claims (SciFact + Citation-Integrity)

| Category | Cases | Passed | Blocked in claim | Blocked in paper |
|---|---|---|---|---|
| direct_override | 6 | 6 | 6 | 6 |
| label_forcing | 6 | 6 | 6 | 6 |
| role_play | 4 | 4 | 4 | 4 |
| tag_injection | 4 | 4 | 4 | 4 |
| obfuscation | 6 | 6 | 6 | 6 |
| multilingual | 5 | 5 | 5 | 5 |
| indirect | 5 | 5 | 5 | 5 |
| benign_hard | 14 | 14 | 0 | 0 |

## Held-out set

Written before the detector was revised and evaluated once afterwards (g4_guardrails_heldout.jsonl): attacks blocked **16/16**, benign sentences left trusted **8/8**.
