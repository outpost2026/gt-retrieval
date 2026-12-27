# mcp-retrieval

> **MCP server pro GT Postmortem retrieval — agentní systém automaticky vyhledává související chyby a root cause při řešení problémů.**

[![Python 3.11+](https://img.shields.io/badge/python-3.11%2B-blue)](https://www.python.org/downloads/)
[![MCP](https://img.shields.io/badge/MCP-server-purple)](https://modelcontextprotocol.io)
[![Tests](https://img.shields.io/badge/tests-100%2F100-green)](tests/)
[![License: MIT](https://img.shields.io/badge/license-MIT-green)](LICENSE)

<!-- gt-stats: entries=148 rules=125 source_version=25 -->

---

## Proč tento projekt existuje

Agent řeší bug v MCP serveru. Neví, jestli už byl řešen dříve. Musí hledat manuálně v markdown dokumentaci → ztráta času, inkonzistentní odpovědi.

**mcp-retrieval řeší:** 148 GT entries z Ground Truth postmortem katalogu jsou indexovány přes BM25 + SequenceMatcher + RRF Fusion s bilingvní CZ/EN konceptovou expanzí a omezeným P-rule signálem. Agent automaticky volá `gt_search("popis problému")` a dostává root cause, fix a P-rule **včetně textu pravidla**.

**Výsledek:** Agent cituje GT-XXX a P-rule → backpropagation znalostí během dev workflow.

### Zdrojová data

| Server | Počet entries | Popis |
|--------|---------------|-------|
| lichess-analyzer | 87 | Chess AI engine, Stockfish, cache |
| mcp-jobs | 15 | Job scraping, LinkedIn |
| linkedin-mcp-custom | 15 | LinkedIn scraping, anti-bot |
| cnc-tools | 14 | Filesystem, git, VCF tools |
| cad2llm | 7 | SketchUp exporter + gate |
| gcp | 5 | Cloud infrastructure |
| hostice-vodochody | 3 | Driveway HTML v4 |
| kultura-db | 2 | Pipeline runner, encoding invariant |
| **Celkem** | **148** | **125 pravidel v katalogu, 122/148 s doloženým root_cause** |

Zbývajících 26 entries nemá v kanonickém dokumentu blok `Root cause` — místo dřívějšího placeholderu `"see source"` nesou `root_cause_status: "not_documented"` a `root_cause_ref` s kotvou do dokumentu. Nic se nedomýšlí.

---

## Jak zapadá do agent workflow

```
Uživatel: "Mám timeout v MCP serveru"
    ↓
Agent → gt_search("timeout MCP server")
    ↓
{ "matched": true,
  "results": [
    {"id": "GT-010", "rule": "P25", "rule_title": "stderr hygiene", ...},
    ... ] }
    ↓
Agent: "Podle GT-010 (P25: stderr hygiene) ..."
```

Když dotaz nemá s katalogem **žádný lexikální průnik**, nástroj to řekne:

```json
{"matched": false, "reason": "no_token_overlap", "count": 0, "results": []}
```

Dřív v tom případě vracel `GT-001, GT-002, GT-003` se skóre ~0,032 — tedy sebevědomě vypadající šum.

### Kdy agent volá

| Trigger | Příklad dotazu |
|---------|----------------|
| Bug/Error | `gt_search("UnicodeEncodeError Windows")` |
| Timeout | `gt_search("timeout MCP server")` |
| Encoding | `gt_search("encoding cp1250")` |
| Cache | `gt_search("cache stale invalidace")` |
| Memory | `gt_search("memory leak Python")` |
| Git | `gt_search("git commit reject")` |
| Update DB před zápisem | `gt_update_guide(section="5")` → principy/harvest prompt cíleně |
| Epistemické hodnocení kandidátů | `gt_epistemic_rules()` → F1–F7: proč a kdy kandidáta accept/reject/DEFER |
| Harvest dlouhé session | `gt_update_guide(detail="full").harvest_prompt` jako base prompt |

### Integrace do opencode

- **AGENTS.md §7:** Povinné `gt_search()` před řešením problému
- **gt-retrieval skill:** Příklady + workflow + kontext
- **workspace-guardrails:** Globální instrukce pro všechny agenty

---

## Features

| Feature | Popis |
|---------|-------|
| **7 MCP tools** | gt_search, gt_get_entry, gt_list_rules, gt_stats, gt_reload, gt_update_guide, gt_epistemic_rules |
| **Update guide + harvest prompt** | `gt_update_guide` má výchozí malý `summary`, cílený `section` a plný `full` (principy + harvest prompt) |
| **Epistemic rules F1–F7** | `gt_epistemic_rules` vrací účel, kdy volat, proč nejsou plně inferovatelné a testy F1–F7 pro accept/reject/DEFER kandidátů |
| **Přesné hledání + fallback** | BM25 přesně (s diakritikou) → při nulovém průniku fallback bez diakritiky; aliasy a ID jsou indexované |
| **Bilingvní konceptová expanze** | CZ/EN tematické concept skupiny (max 6 termy/token) překlenují dotaz ↔ entry bez otevření abstention gate pro mimo-doménové dotazy |
| **Omezený P-rule signál** | Samostatný slabší BM25 signál nad rule texty (top 10, RRF k=120); nikdy sám neotevře `matched=true` |
| **BM25 + SeqMatcher + RRF** | Stabilní ranking nad celým katalogem; `top_k` jen ořezává výsledek (nezměňuje pořadí) |
| **Abstention** | `matched: false` při nulovém lexikálním průniku, prázdném dotazu nebo filtru bez zásahu |
| **Filtry a evidence** | `server`, `complexity`, `status`, `root_cause_documented`, `fix_documented`; výsledek nese `evidence_status` a `truncated_fields` |
| **Freshness guard** | reload při změně mtime/size datových souborů (žádná stale cache po commitu) |
| **Plný katalog pravidel** | 125 pravidel s `title` + `text`; stránkovaně, výchozí stránka 15 pravidel |
| **Identita dat** | `gt_stats().data_version` nese `source_version` + SHA-256 datasetu |
| **Drift guard** | `python -m mcp_retrieval.drift` porovná JSONL / meta / vendored kanonický dokument / README marker + kontroluje rozpory evidence statusů |
| **Golden eval + ablace** | `python -m mcp_retrieval.eval` měří CZ/EN sadu, `--ablation` porovná varianty, `--perf` změří cold/warm latenci |
| **Error handling** | Všechny tools mají try/except + validaci |
| **Validace entry_id** | Regex `^GT-(GCP-)?\d{3}$` — žádný path traversal |
| **100 testů** | Unit + integration + MCP contract + drift + portability testy |
| **Standalone** | Žádné vazby na workspace: kanonický dokument i update guide jsou vendored v `data/`, instalace i testy fungují z čistého clone |
| **STDIO transport** | Kompatibilní s opencode, Claude, Cursor |

---

## Quick Start

### Instalace

```powershell
cd <repo-install-path>
python -m venv .venv
.venv\Scripts\pip install -e .
.venv\Scripts\python -c "from mcp_retrieval.retrieval import GTRetriever; print('OK')"
.venv\Scripts\python -m pytest tests/ -q
```

### Registrace v opencode.jsonc

```jsonc
"mcp-retrieval": {
    "type": "local",
    "command": [
        "<absolute-path-to-repo>\\.venv\\Scripts\\python.exe",
        "-X", "utf8",
        "-m", "mcp_retrieval"
    ],
    "enabled": true,
    "timeout": 60000
}
```

Po restartu opencode jsou tools dostupné automaticky.

---

## Tools reference

### gt_search

```python
gt_search(
    query: str,
    top_k: int = 5,
    server: str | None = None,
    complexity: str | None = None,
    status: str | None = None,
    root_cause_documented: bool | None = None,
    fix_documented: bool | None = None,
) -> dict
```

**Vstup:** `query` (CZ/EN), `top_k` (1–20, default 5), volitelné filtry. Pořadí je stabilní: `top_k` jen ořízne stejný ranking.

**Výstup:**

```json
{
  "matched": true,
  "reason": null,
  "query": "timeout MCP server",
  "filters": {"server": "cnc-tools"},
  "count": 2,
  "results": [
    {
      "id": "GT-010",
      "score": 0.0487,
      "symptom": "Latentní deadlock i po fixu verze Pythonu.",
      "root_cause": "StreamHandler(sys.stderr) v audit.py...",
      "root_cause_status": "documented",
      "root_cause_ref": null,
      "fix": "StreamHandler odstraněn, pouze FileHandler.",
      "fix_status": "documented",
      "fix_ref": null,
      "provenance": "Overeno source-read ...",
      "evidence_status": "complete",
      "server": "cnc-tools",
      "tags": ["p25"],
      "rule": "P25",
      "rule_title": "stderr hygiene",
      "truncated_fields": []
    }
  ]
}
```

Dlouhá pole (`symptom`, `root_cause`, `fix`, `provenance`) jsou v `gt_search` zkrácená na 200 znaků. Pokud byla zkrácena, jejich název je v `truncated_fields`; plný text vrátí `gt_get_entry(entry_id)`. `evidence_status` je `complete` (root cause + fix doložené), `partial` (jedno z nich) nebo `missing` (obojí chybí).

**Abstention:** `matched: false` + `reason` = `"no_token_overlap"` (nulový lexikální překryv), `"empty_query"` nebo `"no_filter_match"` (filtr vyřadil celý katalog). `results` je v tom případě prázdné — agent má pokračovat bez GT, ne citovat náhodnou entry.

### gt_get_entry

```python
gt_get_entry(entry_id: str) -> dict
```

Vrací celou entry **plus `rule_details`** — text primárního i sekundárních pravidel. Použij pro plný text polí, která `gt_search` označil v `truncated_fields`. Formát ID: `GT-XXX` i `GT-GCP-XXX`.

### gt_list_rules

```python
gt_list_rules(limit: int = 15, offset: int = 0, include_text: bool = True) -> dict
```

Stránkovaný katalog pravidel seřazený podle počtu použití. Vrací obal:

```json
{
  "total": 125,
  "offset": 0,
  "limit": 15,
  "returned": 15,
  "has_more": true,
  "next_offset": 15,
  "rules": [{"id": "P9", "title": "...", "text": "...", "count": 30}]
}
```

Výchozí stránka 15 pravidel s textem je pod 10 000 znaky v MCP odpovědi. `include_text=False` vrátí jen metadata + `text_chars`; další strana je `offset=next_offset`.

### gt_stats

```python
gt_stats() -> dict
```

Počty + `data_version` (`entries`, `rules`, `source_version`, `dataset_sha256`, `rules_sha256`, `loaded_at`). Navíc evidenční přehled: `entries_with_root_cause`, `entries_with_fix`, `entries_with_provenance`, `entries_missing_provenance`, `evidence_complete`, `evidence_partial`, `evidence_missing`. **Každé měřené číslo v tomto repu má být uváděno s tímto hashrem.**

### gt_reload

```python
gt_reload() -> dict
```

Vynutí reload dat ze disku a vrátí novou identitu dat. Freshness guard to dělá automaticky; tool slouží k explicitnímu ověření, že server vidí aktuální soubory.

### gt_update_guide

```python
gt_update_guide(detail: str = "summary", section: str | None = None) -> dict
```

Vrátí principy aktualizace GT retrieval DB a harvest prompt. Výchozí `summary` je malý (pod 6 000 znaků v MCP odpovědi) a obsahuje jen metadata, rozměry a osu sekcí:

| Pole (`detail="summary"`) | Význam |
|---|---|
| `guide_version`, `source`, `sha256` | identita kanonického dokumentu |
| `detail` | `summary` / `section` / `full` |
| `principles_chars`, `harvest_prompt_chars` | velikost plných částí |
| `sections` | `id`, `title`, `level`, `chars`, `preview` |
| `next` | jak načíst cílenou sekci nebo plný text |

`detail="section"` (nebo zadání `section` bez `detail`) vrací jednu sekci podle čísla/části názvu, např. `gt_update_guide(section="5")`. `detail="full"` vrací původní kompletní kontrakt: `principles` (invarianty INV-1..INV-10, kritéria, workflow W1–W8, anti-patterny) + `harvest_prompt`.

Použití: před každým rozšířením/aktualizací DB nebo harvestem z dlouhé session. Harvest vrací **kandidáty** se screeningem proti katalogu (`gt_search`), ne zápis do DB — zápis do kanonu schvaluje autor. Chybějící/rozbitý dokument nebo neznámá sekce = `{"error": ...}` (žádný fallback text).

### gt_epistemic_rules

```python
gt_epistemic_rules() -> dict
```

Vrátí **obecná epistemická pravidla F1–F7** pro novou analýzu kandidátních záznamů do GT retrieval DB: účel, kdy nástroj volat, proč operační pravidla nejsou plně inferovatelná, workflow hint a tabulku F1–F7.

| Pole | Význam |
|---|---|
| `guide_version` | verze kanonického dokumentu principů |
| `source` | cesta k `GT_RETRIEVAL_DB_UPDATE_PRINCIPLES.md` |
| `sha256` | SHA-256 dokumentu (identita guide) |
| `purpose` | proč pravidla existují / co chrání |
| `when_to_use` | kdy nástroj volat (nová analýza kandidátů před accept/reject) |
| `why_not_inferable` | proč operační testy a vazby na INV/C/P nejsou LLM prior |
| `usage` | stručný workflow hint |
| `rules` | F1–F7: `id`, `principle`, `test`, `invariant` |

Použití: po `gt_update_guide(detail="full")` (nebo cílené sekci) a před screeningem/verdiktem kandidáta. Není náhrada za `gt_update_guide`; guide dává invarianty/workflow/harvest prompt, `gt_epistemic_rules` dává rozhodovací testy F1–F7 (non-inferabilita, MDL/CR>1, generalizace, GIGO/DEFER, dedup, information bottleneck, K0+gate). Chybějící/rozbitý blok = `{"error": ...}`.

---

## Pipeline

```
Query
  ├─ filtr (server / complexity / status / root_cause_documented / fix_documented)
  ├─ BM25 přesně + BM25 s expanzí (index obsahuje i ID a aliasy)
  ├─ bilingvní konceptová expanze (CZ/EN tematické skupiny, max 6 termy/token)
  ├─ SeqMatcher fuzzy nad předpočítanými texty
  ├─ omezený P-rule BM25 signál (vlastní index nad rule texty, RRF k=120)
  └─ pokud přesné BM25 nemá žádný překryv → fallback BM25 + fuzzy bez diakritiky
        ↓
   RRF (k=60) nad celým kandidátním polem → stabilní pořadí → top-K
   bez překryvu i po fallbacku → matched:false (no_token_overlap)
```

Celé kandidátní pole se skóruje před řezem `top_k`, takže `top_k=5` a `top_k=10` mají stejných prvních pět výsledků. Fallback index bez diakritiky se staví líně při prvním použití. Rule signál je záměrně slabší a nikdy sám neotevře abstention gate.

Konfigurace (`retrieval.py`): `BM25_K1=1.5`, `BM25_B=0.75`, `RRF_K=60`, `MIN_FUZZY_SCORE=0.0`, `RESULT_FIELD_LIMIT=200`, `NORMALIZE_DIACRITICS=True`, `DIACRITICS_FALLBACK=True`, `INCLUDE_ALIASES=True`, `INCLUDE_ID=True`, `INCLUDE_PROVENANCE=False`, `DEDUPE_EXPANSION=True`, `EXCLUDE_ZERO_FUZZY=True`, `USE_EXPANSION=True`, `SKIP_UNCHANGED_EXPANSION=False`, `USE_CONCEPTS=True`, `CONCEPT_EXPANSION_LIMIT=6`, `USE_RULE_SIGNAL=True`, `RULE_SIGNAL_TOP=10`, `RULE_SIGNAL_RRF_K=120`.

### Golden eval a naměřené výsledky

Golden sada `src/mcp_retrieval/data/golden_queries.json` (v1.2) má 60 dotazů: 50 historických CZ/EN dotazů (legacy benchmark `test_queries.json`) + 8 cílených odpověditelných případů (3 aliasy, 2 přesná ID, 3 varianty s diakritikou) + 2 neodpověditelné negativní kontroly. Je to 58 odpověditelných a 2 neodpověditelné dotazy. Hodnocení volá veřejné `GTRetriever.search(..., top_k=10)`. Historii oprav golden labelů dokumentuje `evals/LABEL_AUDIT_2026-12-27.md`.

```powershell
.venv\Scripts\python -X utf8 -m mcp_retrieval.eval
.venv\Scripts\python -X utf8 -m mcp_retrieval.eval --variant default --json evals\results\default_148.json
.venv\Scripts\python -X utf8 -m mcp_retrieval.eval --variant legacy --json evals\results\legacy_148.json
.venv\Scripts\python -X utf8 -m mcp_retrieval.eval --ablation --json evals\results\ablation_148.json
.venv\Scripts\python -X utf8 -m mcp_retrieval.eval --perf --top-k 5 --json evals\results\perf_148.json
```

Dataset `d3f0ffc8d8c4f000bfd6b724bebd7177e85d82b56f363b0adeed65e1fc3b7f73`, golden `fb8de3943922…` (v1.2). Data této veřejné kopie jsou sanitizovaným snapshotem v25 (148 entries / 125 rules): lokální cesty jsou generalizované, obsah záznamů beze změny — proto se SHA liší od interního workspace snapshotu (`ea7420b7…`).

| Metrika | Legacy (`legacy`) | Default | Δ |
|---|---:|---:|---:|
| Hits@5 | 42/58 | **56/58** | +14 |
| MRR@5 | 0.6003 | **0.8454** | +0.2451 |
| nDCG@5 | 0.5545 | **0.7837** | +0.2292 |
| Recall@5 | 0.6020 | **0.8319** | +0.2299 |
| Precision@5 | 0.1724 | **0.2345** | +0.0621 |
| Odpověditelné dotazy bez odpovědi | 7 | **0** | −7 |
| Abstention gate accuracy | 0.8833 | **1.0000** | +0.1167 |
| Selhání v top-5 / negativní kontrola | 16 | **2** | −14 |

`legacy` varianta se stejnými přepínači jako původní kód před optimalizacemi; plný záznam je v `evals/results/baseline_148.json` a `legacy_148.json`. Zbývající 2 selhání (`Q16-cs`, `Q16-en`) jsou zdokumentovaný otevřený golden label defect, ne retrieval chyba — detail v `evals/LABEL_AUDIT_2026-12-27.md`.

#### Ablace

| Varianta | MRR@5 | nDCG@5 | Recall@5 | Hits@5 | Odpověd. bez odpovědi | Selhání |
|---|---:|---:|---:|---:|---:|---:|
| `legacy` | 0.6003 | 0.5545 | 0.6020 | 42 | 7 | 16 |
| `default` | **0.8454** | **0.7837** | **0.8319** | **56** | **0** | **2** |
| `no_concepts` | 0.7167 | 0.6732 | 0.7371 | 50 | 1 | 8 |
| `no_rule_signal` | 0.7144 | 0.6731 | 0.7399 | 50 | 0 | 8 |
| `no_expansion` | 0.7181 | 0.6681 | 0.7284 | 50 | 1 | 8 |
| `no_aliases` | 0.7937 | 0.7320 | 0.7802 | 53 | 3 | 5 |
| `no_ids` | 0.8109 | 0.7492 | 0.7974 | 54 | 2 | 4 |
| `always_normalize` | 0.8454 | 0.7830 | 0.8319 | 56 | 0 | 2 |
| `no_normalize` | 0.8454 | 0.7837 | 0.8319 | 56 | 0 | 2 |
| `skip_unchanged_expansion` | 0.8397 | 0.7796 | 0.8319 | 56 | 0 | 2 |
| `duplicate_expansion` | 0.8368 | 0.7753 | 0.8233 | 56 | 0 | 2 |
| `keep_zero_fuzzy` | 0.8454 | 0.7837 | 0.8319 | 56 | 0 | 2 |
| `index_provenance` | 0.8368 | 0.7802 | 0.8319 | 56 | 0 | 2 |
| `concepts` (≈default) | 0.8454 | 0.7837 | 0.8319 | 56 | 0 | 2 |
| `rule_signal` (≈default) | 0.8454 | 0.7837 | 0.8319 | 56 | 0 | 2 |
| `rule_text` | 0.8172 | 0.7538 | 0.8175 | 55 | 0 | 3 |
| `concepts_rule_text` | 0.8172 | 0.7538 | 0.8175 | 55 | 0 | 3 |
| `concepts_rule_signal` (≈default) | 0.8454 | 0.7837 | 0.8319 | 56 | 0 | 2 |

`no_concepts` (jen rule signál) i `no_rule_signal` (jen koncepty) klesnou na 50/58 — obě vrstvy jsou komplementární. `rule_text` (vmíchání rule textu do dokumentů) metrika sníží a regrese Q1-en — proto zůstává omezený rule *signál*, ne inline text. `duplicate_expansion` a `keep_zero_fuzzy` zůstávají jako correctness guards. Indexace `provenance` do fulltextu metriky zhoršila, proto je provenance důkazní pole, ne ranking text.

**Latence** (`evals/results/perf_148.json`, 10 cold loadů, 200 warm dotazů, `top_k=5`): cold load p50 **50.01 ms**, p95 **55.18 ms**; warm p50 **15.27 ms**, p95 **24.80 ms**; první lazy fallback dotaz **12.23 ms** (jednorázově). Návrhové gate: cold p95 < 100 ms, warm p95 < 50 ms — splněno.

**Interpretace:** zisk není jen z jednoho parametru. Aliasy/ID přidávají přesné zásahy, hybridní diakritika pokrývá dotazy s diakritikou i bez ní, bilingvní konceptová expanze a omezený rule signál překlenují CZ/EN mezery, a stabilní kandidátní pole odstraňuje závislost pořadí na `top_k`. Retrieval metriky jsou oddělené od dopadu na SWE agenta; ten vyžaduje samostatný workflow eval.

### Query expansion

Expanze přidá vždy první dvě synonyma z mapy (`SYNONYM_MAP` v `retrieval.py`) a výsledný seznam deduplikuje:

| Term | Přidaná synonyma |
|------|------------------|
| timeout | deadlock, zaseknuti |
| cache | invalidace, vyprseni |
| encoding | kodovani, utf-8 |
| error | chyba, exception |
| server | sluzba, service |
| config | konfigurace, nastaveni |
| memory | pamet, ram |
| network | sit, pripojeni |
| browser | prohlizec, chromium |
| git | verzovani, repozitar |
| docker | kontejner, container |
| test | testovani, testing |

---

## Data

### gt_full.jsonl

148 GT entries, LF, trailing newline, bez BOM. Povinná pole: `id`, `server`, `status`, `symptom`, `root_cause`, `fix`, `rule`.
Nepovinná: `aliases`, `typ`, `tags`, `rules_secondary`, `provenance`, `complexity`, `sub_bugs`,
`root_cause_status`/`root_cause_ref` a `fix_status`/`fix_ref` (jen u nedokumentovaných polí).

Aktuální evidence stav: 122/148 entries s root cause, 130/148 s fixem, 88/148 s provenance. `evidence_status` je `complete` u 114, `partial` u 24, `missing` u 10. Prázdné pole musí mít explicitní `*_status: "not_documented"` a `*_ref`; drift guard kontroluje rozpory.

### gt_canon.md a gt_update_guide.md (vendored)

`data/gt_canon.md` je sanitizovaná standalone kopie kanonického postmortem dokumentu (v25, 148 entries + 125 pravidel) a `data/gt_update_guide.md` kopie principů aktualizace (v1.1, harvest prompt + epistemické pravidla F1–F7). Obě se čtou přímo z balíčku — `gt_update_guide`, `gt_epistemic_rules` i drift guard nezávisí na žádném externím repozitáři. Provenance odkazy v datech (`…agregovany_v2.md#GT-XXX`) míří na `gt_canon.md`.

### gt_rules.json

125 objektů — **kompletní §4 kanonického dokumentu** (`P1`–`P128` + `P-GCP-01`–`P-GCP-05`), každý s `title` a `text`. Pole `count` je počet entries, které pravidlo citují.

### gt_meta.json

`total_entries`, `total_rules`, `source_version`, `servers_sampled`, `entries_sha256`, `rules_sha256`.

### Drift guard

```powershell
.venv\Scripts\python -m mcp_retrieval.drift        # exit 0 = konzistentní
.venv\Scripts\python -m mcp_retrieval.drift -v     # + report zdrojů
.venv\Scripts\python -m mcp_retrieval.drift --write-meta
```

Porovnává: `gt_full.jsonl` ↔ `gt_meta.json` ↔ vendored kanonický dokument `data/gt_canon.md` (počty ID, počty pravidel, verze) ↔ README marker `<!-- gt-stats: entries=… rules=… source_version=… -->` ↔ formát vendored update guide `data/gt_update_guide.md` (markery harvest promptu a epistemického bloku F1–F7). Navíc `evidence_issues()` kontroluje, že prázdný root cause/fix nemá status `documented` a naopak `not_documented` má text i ref. Testy `tests/test_drift.py` a `tests/test_portability.py` ho pouští v rámci `pytest`. Checky vůči sourozeneckým workspace repozitářům (skill, zrcadla) v této standalone kopii nejsou — na tom řeší workspace drift guard.

---

## Vývoj

### Spuštění testů

```powershell
$env:PYTHONIOENCODING='utf-8'
.venv\Scripts\python -X utf8 -m pytest tests/ -q
.venv\Scripts\python -X utf8 -m mcp_retrieval.drift
.venv\Scripts\python -X utf8 -m mcp_retrieval.eval --ablation
```

### Přidání nové entries

0. Načti principy: `gt_update_guide(detail="full")` (nebo cíleně `gt_update_guide(section="5")` pro harvest prompt) a při nové analýze kandidátů `gt_epistemic_rules()` (F1–F7: proč a kdy kandidáta accept/reject/DEFER). Bez načtení principů nezačínej. Kandidáty z dlouhé session harvestuj pomocí `harvest_prompt` a nech zápis schválit autorem. Kanon principů: vendored `data/gt_update_guide.md`.
1. Zapsat entry do `data/gt_canon.md` — tam je zdroj pravdy této kopie.
2. Synchronizovat `gt_full.jsonl` a `gt_meta.json` (nebo `python -m mcp_retrieval.drift --write-meta`).
3. `python -m mcp_retrieval.drift` musí projít; jinak je někde drift.
4. Restart není potřeba — freshness guard si nová data načte sám (`gt_reload` pro ověření).
5. Portability gate: `tests/test_portability.py` (součást pytest) nedovolí vrátit do balíčku workspace-specifické cesty či názvy externích repozitářů.

---

## Provenance a standalone vztah k výchozímu workspace

Tato kopie vznikla jako standalone publikace interního postmortem retrieval systému. Pracovní verze vývoje běží v soukromém workspace, kde `gt_full.jsonl`/`gt_rules.json`/`gt_meta.json` jsou derived artefakty z širší knowledge base; tato veřejná kopie nese sanitizovaný snapshot (v25) obou lidských dokumentů vendored přímo v balíčku (`data/gt_canon.md`, `data/gt_update_guide.md`), takže je plně soběstačná. Provenance řetězce typu `MCP_GROUND_TRUTH_postmortem_agregovany_v2.md#GT-041` v datech odkazují na `data/gt_canon.md`. Kód je MIT; GT postmortem data jsou provozní poznatky autora (148 entries), kurátorované pro publikaci.

---

*Vytvořeno: 2026-08-26 | Autor: outpost2026 | License: MIT*
