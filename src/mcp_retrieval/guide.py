"""GT retrieval DB update guide + harvest prompt loader.

Standalone copy: the guide document is vendored inside the package as
``data/gt_update_guide.md`` (a sanitized publication snapshot of the workspace
canonical document ``GT_RETRIEVAL_DB_UPDATE_PRINCIPLES.md``, version marker
preserved). The harvest prompt is the block between `harvest-prompt` markers;
it is returned separately so callers can use it as a standalone base prompt.

Missing or malformed guide document is a hard error: no fallback text is
synthesized (GIGO stop).
"""

import hashlib
import re
from pathlib import Path

DATA_DIR = Path(__file__).resolve().parent / "data"
GUIDE_PATH = DATA_DIR / "gt_update_guide.md"


PROMPT_START = "<!-- harvest-prompt:start -->"
PROMPT_END = "<!-- harvest-prompt:end -->"
EPISTEMIC_START = "<!-- epistemic-rules:start -->"
EPISTEMIC_END = "<!-- epistemic-rules:end -->"
VERSION_RE = re.compile(r"\*\*Verze:\*\*\s*([0-9][0-9A-Za-z._-]*)")
EPISTEMIC_FIELD_RE = re.compile(
    r"^\*\*(Purpose|When to use|Why not inferable|Usage):\*\*\s*(.+)$"
)
EPISTEMIC_ROW_RE = re.compile(r"^\|\s*(F\d+)\s*\|(.*?)\|(.*?)\|(.*?)\|\s*$")
EPISTEMIC_REQUIRED_FIELDS = (
    "Purpose",
    "When to use",
    "Why not inferable",
    "Usage",
)
EPISTEMIC_EXPECTED_IDS = [f"F{i}" for i in range(1, 8)]
HEADING_RE = re.compile(r"^(#{1,4})\s+(.+?)\s*$")
SECTION_ID_RE = re.compile(r"^(\d+(?:\.\d+)*)\b")


def _markdown_sections(raw):
    """Split markdown into heading sections (ignoring headings in code fences)."""
    headings = []
    offset = 0
    in_fence = False
    for line in raw.splitlines(keepends=True):
        stripped = line.strip()
        if stripped.startswith("```"):
            in_fence = not in_fence
        elif not in_fence:
            match = HEADING_RE.match(line.rstrip("\r\n"))
            if match:
                title = match.group(2).strip()
                id_match = SECTION_ID_RE.match(title)
                headings.append(
                    {
                        "level": len(match.group(1)),
                        "title": title,
                        "id": id_match.group(1) if id_match else "",
                        "start": offset,
                    }
                )
        offset += len(line)

    sections = []
    for index, heading in enumerate(headings):
        end = len(raw)
        for following in headings[index + 1 :]:
            if following["level"] <= heading["level"]:
                end = following["start"]
                break
        text = raw[heading["start"] : end].rstrip()
        text = "\n".join(
            line
            for line in text.splitlines()
            if line.strip() not in (PROMPT_START, PROMPT_END)
        )
        sections.append(
            {
                "id": heading["id"],
                "title": heading["title"],
                "level": heading["level"],
                "chars": len(text),
                "text": text,
            }
        )
    return sections


def _find_section(sections, query):
    needle = (query or "").strip().lower()
    if not needle:
        return None
    for section in sections:
        if section["id"].lower() == needle:
            return section
    for section in sections:
        if section["title"].lower() == needle:
            return section
    matches = [s for s in sections if needle in s["title"].lower()]
    if not matches:
        return None
    return min(matches, key=lambda s: len(s["title"]))


def load_guide(path=None, detail="full", section=None):
    """Load the update principles and the canonical harvest prompt.

    detail="full" (library default) returns the complete principles and
    harvest_prompt. detail="summary" returns metadata and a compact section
    index. detail="section" returns one section selected by its number or a
    title substring. Missing or malformed guide is always a hard error.
    """
    guide_path = Path(path) if path is not None else GUIDE_PATH
    if section is not None and detail == "summary":
        detail = "section"
    if detail not in ("summary", "section", "full"):
        return {"error": f"invalid detail: {detail!r} (use summary, section or full)"}
    try:
        raw = guide_path.read_text(encoding="utf-8")
    except OSError as exc:
        return {"error": f"update guide missing: {guide_path} ({exc})"}

    start = raw.find(PROMPT_START)
    end = raw.find(PROMPT_END)
    if start == -1 or end == -1 or end <= start:
        return {
            "error": (
                f"update guide malformed: harvest prompt markers missing ({guide_path})"
            )
        }

    prompt = raw[start + len(PROMPT_START) : end].strip()
    if not prompt:
        return {
            "error": (
                f"update guide malformed: harvest prompt block is empty ({guide_path})"
            )
        }

    before = raw[:start].rstrip()
    after = raw[end + len(PROMPT_END) :].lstrip()
    placeholder = (
        "_(Harvest prompt je vrácen v samostatném poli `harvest_prompt`; "
        "v kanonickém dokumentu je v §5.)_"
    )
    principles = (before + "\n\n" + placeholder + "\n\n" + after).strip() + "\n"

    vm = VERSION_RE.search(raw)
    base = {
        "guide_version": vm.group(1) if vm else None,
        "source": str(guide_path),
        "sha256": hashlib.sha256(raw.encode("utf-8")).hexdigest(),
        "detail": detail,
    }

    if detail == "full":
        base.update({"principles": principles, "harvest_prompt": prompt})
        return base

    sections = _markdown_sections(raw)
    if detail == "section":
        found = _find_section(sections, section)
        if found is None:
            available = [f"{item['id']} {item['title']}".strip() for item in sections]
            return {
                "error": (
                    f"section not found: {section!r}. Available: "
                    + "; ".join(available)
                )
            }
        base["section"] = found
        return base

    base.update(
        {
            "principles_chars": len(principles),
            "harvest_prompt_chars": len(prompt),
            "sections": [
                {
                    "id": item["id"],
                    "title": item["title"],
                    "level": item["level"],
                    "chars": item["chars"],
                    "preview": " ".join(item["text"].split())[:160],
                }
                for item in sections
            ],
            "next": (
                "Use detail='section' with a section id/title, or "
                "detail='full' for complete principles + harvest_prompt."
            ),
        }
    )
    return base


def parse_epistemic_rules(raw):
    """Parse the canonical F1-F7 epistemic block from guide markdown.

    Returns a dict with purpose/when_to_use/why_not_inferable/usage/rules
    or `{"error": ...}` when the block is missing or malformed.
    """
    start = raw.find(EPISTEMIC_START)
    end = raw.find(EPISTEMIC_END)
    if start == -1 or end == -1 or end <= start:
        return {"error": "guide malformed: epistemic-rules markers missing"}

    block = raw[start + len(EPISTEMIC_START) : end].strip()
    if not block:
        return {"error": "guide malformed: epistemic-rules block is empty"}

    fields = {}
    rules = []
    for line in block.splitlines():
        line = line.strip()
        fm = EPISTEMIC_FIELD_RE.match(line)
        if fm:
            fields[fm.group(1)] = fm.group(2).strip()
            continue
        rm = EPISTEMIC_ROW_RE.match(line)
        if rm:
            rules.append(
                {
                    "id": rm.group(1),
                    "principle": rm.group(2).strip(),
                    "test": rm.group(3).strip(),
                    "invariant": rm.group(4).strip(),
                }
            )

    missing_fields = [f for f in EPISTEMIC_REQUIRED_FIELDS if not fields.get(f)]
    if missing_fields:
        return {
            "error": (
                "guide malformed: epistemic-rules missing fields: "
                + ", ".join(missing_fields)
            )
        }

    ids = [r["id"] for r in rules]
    if ids != EPISTEMIC_EXPECTED_IDS:
        return {
            "error": (
                f"guide malformed: epistemic-rules must contain F1..F7 once, got {ids}"
            )
        }
    incomplete = [
        r["id"] for r in rules if not (r["principle"] and r["test"] and r["invariant"])
    ]
    if incomplete:
        return {
            "error": (
                "guide malformed: epistemic-rules empty columns for "
                + ", ".join(incomplete)
            )
        }

    return {
        "purpose": fields["Purpose"],
        "when_to_use": fields["When to use"],
        "why_not_inferable": fields["Why not inferable"],
        "usage": fields["Usage"],
        "rules": rules,
    }


def load_epistemic_rules(path=None):
    """Load standalone general epistemic rules F1-F7 from the canonical guide.

    Returns a dict with:
        guide_version     — version parsed from the document header
        source            — path of the canonical document
        sha256            — SHA-256 of the canonical document bytes
        purpose           — why the rules exist / what they protect
        when_to_use       — when an agent should call this tool
        why_not_inferable — why these operational rules are not LLM prior
        usage             — compact workflow hint
        rules             — list of {id, principle, test, invariant} for F1-F7
    or `{"error": ...}` when the canonical file/block is missing or malformed.
    """
    guide_path = Path(path) if path is not None else GUIDE_PATH
    try:
        raw = guide_path.read_text(encoding="utf-8")
    except OSError as exc:
        return {"error": f"epistemic rules guide missing: {guide_path} ({exc})"}

    parsed = parse_epistemic_rules(raw)
    if "error" in parsed:
        return {"error": f"{parsed['error']} ({guide_path})"}

    vm = VERSION_RE.search(raw)
    result = {
        "guide_version": vm.group(1) if vm else None,
        "source": str(guide_path),
        "sha256": hashlib.sha256(raw.encode("utf-8")).hexdigest(),
    }
    result.update(parsed)
    return result
