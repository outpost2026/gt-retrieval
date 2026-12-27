"""
MCP Server: mcp-retrieval
GT Postmortem retrieval pro agentní workflow.

Tools:
  gt_search     — BM25 + SeqMatcher + RRF hledání (s abstention, filtry a fallbackem diakritiky)
  gt_get_entry  — detail konkrétní entry + texty jejich pravidel
  gt_list_rules — stránkovaný katalog P-pravidel (title + text + počet použití)
  gt_stats      — statistiky katalogu + evidence přehled + identita dat
  gt_reload     — vynutí reload dat ze disku (freshness guard to dělá sám)
  gt_update_guide — principy aktualizace DB + harvest prompt (summary/section/full)
  gt_epistemic_rules — epistemický rámec F1–F7: proč a kdy hodnotit kandidáty do retrieval DB
"""

import re
import sys

sys.stdout.reconfigure(encoding="utf-8", errors="replace")
sys.stderr.reconfigure(encoding="utf-8", errors="replace")

from mcp.server.fastmcp import FastMCP

from .guide import load_epistemic_rules, load_guide
from .retrieval import GTRetriever

mcp = FastMCP("mcp-retrieval")

retriever = GTRetriever()
retriever.load()

ENTRY_ID_RE = re.compile(r"^GT-(?:GCP-)?\d{3}$")


@mcp.tool()
def gt_search(
    query: str,
    top_k: int = 5,
    server: str | None = None,
    complexity: str | None = None,
    status: str | None = None,
    root_cause_documented: bool | None = None,
    fix_documented: bool | None = None,
) -> dict:
    """Vyhledá relevantní GT postmortem entries podle dotazu.

    Pipeline: BM25 + SequenceMatcher + RRF Fusion, s abstention gate.
    Volitelné filtry zúží katalog před rankingem (server, complexity, status,
    root_cause_documented, fix_documented).

    Vrací:
        matched — false, když dotaz nemá s katalogem žádný lexikální průnik
        reason  — "no_token_overlap" / "empty_query" / "no_filter_match"
        filters — aktivní filtry
        results — top-K; dlouhá pole jsou zkrácená a označená v
                  truncated_fields, plný text vrací gt_get_entry(entry_id)

    Args:
        query: Vyhledávací dotaz (CZ nebo EN), např. "timeout v MCP serveru"
        top_k: Počet výsledků (default 5, max 20)
    """
    top_k = min(max(top_k, 1), 20)

    try:
        return retriever.search(
            query,
            top_k,
            server=server,
            complexity=complexity,
            status=status,
            root_cause_documented=root_cause_documented,
            fix_documented=fix_documented,
        )
    except Exception as e:
        return {"error": f"Chyba při vyhledávání: {e}"}


@mcp.tool()
def gt_get_entry(entry_id: str) -> dict:
    """Vrátí detail konkrétní GT entry včetně textů jejích P-pravidel.

    Args:
        entry_id: GT ID, např. "GT-008", "GT-041", "GT-GCP-001"
    """
    if not entry_id or not ENTRY_ID_RE.match(entry_id):
        return {
            "error": (
                f"Neplatné entry_id: '{entry_id}'. "
                "Formát: GT-XXX nebo GT-GCP-XXX (např. GT-008)"
            )
        }

    try:
        return retriever.get_entry(entry_id)
    except Exception as e:
        return {"error": f"Chyba při načítání entry: {e}"}


@mcp.tool()
def gt_list_rules(limit: int = 15, offset: int = 0, include_text: bool = True) -> dict:
    """Stránkovaný katalog P-pravidel: id, title, text, počet použití.

    Seřazeno podle počtu použití (nejčastější první). Výchozí stránka má 15
    pravidel; další stranu získáš přes offset=next_offset. include_text=False
    vrátí jen metadata + text_chars.

    Args:
        limit: Počet pravidel na stránce (1-100, default 15)
        offset: Počáteční pozice (default 0)
        include_text: Připojit plný text pravidla (default True)
    """
    try:
        return retriever.list_rules_page(
            limit=limit, offset=offset, include_text=include_text
        )
    except Exception as e:
        return {"error": f"Chyba při načítání rules: {e}"}


@mcp.tool()
def gt_stats() -> dict:
    """Statistiky GT katalogu + identita dat (verze, hash datasetu)."""
    try:
        return retriever.stats()
    except Exception as e:
        return {"error": f"Chyba při načítání statistik: {e}"}


@mcp.tool()
def gt_reload() -> dict:
    """Vynutí znovunačtení dat ze disku a vrátí novou identitu dat.

    Freshness guard reloaduje automaticky při změně mtime/size; tento tool
    slouží k explicitnímu ověření, že server vidí aktuální data.
    """
    try:
        retriever.reload()
        return retriever.data_version()
    except Exception as e:
        return {"error": f"Chyba při reloadu dat: {e}"}


@mcp.tool()
def gt_update_guide(detail: str = "summary", section: str | None = None) -> dict:
    """Vrátí principy aktualizace GT DB a harvest prompt.

    Volat na začátku rozšiřování/aktualizace DB a při analýze dlouhé
    vývojové session na kandidátní data. Výchozí summary obsahuje metadata,
    rozměry a obsahovou osu; plný text načítej cíleně.

    Args:
        detail: "summary" (default), "section" nebo "full"
        section: číslo/část názvu sekce; pokud je zadán, vrací danou sekci

    Vrací podle detailu:
        guide_version  — verze kanonického dokumentu principů
        source         — cesta k dokumentu
        sha256         — SHA-256 dokumentu (identita guide)
        summary        — principles_chars, harvest_prompt_chars, sections, next
        section        — id, title, level, chars, text
        full           — principles, harvest_prompt
    """
    try:
        return load_guide(detail=detail, section=section)
    except Exception as e:
        return {"error": f"Chyba při načítání update guide: {e}"}


@mcp.tool()
def gt_epistemic_rules() -> dict:
    """Vrátí obecná epistemická pravidla F1–F7 pro novou analýzu kandidátů do GT retrieval DB.

    PROČ a KDY volat: při nové analýze kandidátních záznamů (harvest) před
    verdiktem accept/reject a před návrhem entry/pravidla. Pravidla vysvětlují,
    co je hodnotný kandidát pro retrieval DB: informační zisk mimo LLM prior
    (F1), MDL/CR>1 bez session konstant (F2), generalizace místo overfittingu
    (F3), GIGO a DEFER při chybějícím fixu/testu (F4), dedup a reuse pravidla
    (F5), information bottleneck na invariant (F6), K0 + lidský gate (F7).

    Není náhrada za gt_update_guide(); kombinuj oba: gt_update_guide() dá
    invarianty/workflow/harvest prompt, gt_epistemic_rules() dá rozhodovací
    epistemické testy.

    Vrací:
        guide_version     — verze kanonického dokumentu principů
        source            — cesta k dokumentu
        sha256            — SHA-256 dokumentu (identita guide)
        purpose           — proč pravidla existují / co chrání
        when_to_use       — kdy nástroj volat
        why_not_inferable — proč operační pravidla nejsou běžný LLM prior
        usage             — stručný workflow hint
        rules             — F1–F7: seznam {id, principle, test, invariant}
    """
    try:
        return load_epistemic_rules()
    except Exception as e:
        return {"error": f"Chyba při načítání epistemických pravidel: {e}"}


def main():
    """Entry point — runs MCP server over STDIO."""
    mcp.run(transport="stdio")


if __name__ == "__main__":
    main()
