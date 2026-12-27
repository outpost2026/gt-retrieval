# Golden label audit — 2026-12-27

Scope: `data/golden_queries.json` v1.0 -> v1.1. Canonical GT data (`gt_full.jsonl`,
`gt_rules.json`, `gt_meta.json`) and the KB canon were **not** modified.
Dataset SHA stayed `ea7420b706a8237e6f33dbd0fa9b83924d6c3b4563694d5b9be810547c29980d`
(148 entries / 125 rules / `source_version` 25).

## Method

Every failing query was checked against the expected entry text in `gt_full.jsonl`,
the English original in `<mirror-repo>/data/test_queries.json`, and the actual
top-ranked entries. Only defects independently provable from those sources were
corrected; no `expected` id was weakened merely to turn a failure green.

## Corrections (v1.1)

| ID | Field | Before | After | Evidence |
|---|---|---|---|---|
| Q12-cs | `query` | `platba za scraping portaly` | `scraping platovych udaju z portalu` | Q12-en is `salary scraping from portals`; `platba` = payment, not salary. Expected `GT-031` (P16 salary filter) / `GT-095` (P80 salary extraction) match the English original. |
| Q13-cs | `query` | `kognitivni preteceni pri debugovani` | `kognitivni pretizeni pri debugovani` | `preteceni` = overflow, `pretizeni` = overload; Q13-en is `cognitive overload during debugging`, GT-GCP-005 describes cognitive overload. |
| Q23-cs | `expected` | `["GT-045"]` | `["GT-119"]` | GT-045 (P30) is Cerebras `message.content=None` — already covered by Q15-cs/en. Token clipping of an LLM message is GT-119 (P31: `LLM_MAX_TOKENS=5000`, `finish_reason=length`, prazdny obsah), rank #2 for this query. |
| Q23-en | `expected` | `["GT-045"]` | `["GT-119"]` | Same mislabeled expected id; GT-119 rank #3. The old pass on GT-045 was a false positive from lexical overlap on `message`. |

## Open — author decision required

| IDs | Issue | Options |
|---|---|---|
| Q16-cs, Q16-en | `expected: ["GT-GCP-001"]` (GCP 403 / 5-layer auth, covered by Q8-cs/en) does not describe `inaccessible filesystem test`. Actual catalog entry is `GT-GCP-004` / `P-GCP-04` (`OSError: [Errno 30] Read-only file system` in Cloud Functions), but current BM25 does not surface it in top 10 (`Read-only file system` is two tokens; expansion is ASCII). | (A) relabel to `GT-GCP-004` + add a read-only/filesystem concept group; (B) add a new canonical GT entry for inaccessible FS tests; (C) keep current label as a known open defect. |

## Measured impact (same dataset SHA `ea7420b7...`)

| Golden | Variant | Hits@5 | MRR@5 | Recall@5 | Abstain (answerable) | Abstention gate |
|---|---|---:|---:|---:|---:|---:|
| v1.0 `96b2b422...` | legacy | 41/58 | 0.5787 | 0.5934 | 7 | 0.8833 |
| v1.0 `96b2b422...` | default | 54/58 | 0.8362 | 0.8060 | 0 | 1.0000 |
| v1.1 `70cdd9be...` | legacy | 42/58 | 0.6003 | 0.6106 | 7 | 0.8833 |
| v1.1 `70cdd9be...` | default | **56/58** | **0.8454** | **0.8319** | 0 | **1.0000** |

Remaining failures on v1.1 / default: `Q16-cs`, `Q16-en` only.
