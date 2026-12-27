"""Standalone portability gate (publication contract, P83-style).

The public copy must be self-contained: no references to workspace-local
sibling repositories, user paths or environment-specific locations may remain
in the package. The two human artifacts the tools rely on must be vendored
inside the package (data/gt_canon.md, data/gt_update_guide.md).
"""

import re
from pathlib import Path

import mcp_retrieval

PKG = Path(mcp_retrieval.__file__).resolve().parent

FORBIDDEN_SUBSTRINGS = [
    "C:\\\\Users",
    "C:/Users",
    "C:\\Users",
    "AppData",
    "_github",
    "ML_Ops_edukace",
    "B2B-Knowledge-Base",
    "Repozitar_Dev",
]


def _package_text_files():
    for pattern in ("*.py", "*.json", "*.jsonl", "*.md"):
        yield from PKG.rglob(pattern)


def test_vendored_canon_is_present_and_consistent():
    canon = (PKG / "data" / "gt_canon.md").read_text(encoding="utf-8")
    entries = re.findall(r"^#### (GT-(?:GCP-)?\d{3})", canon, re.M)
    rules = re.findall(r"^### (P(?:-GCP-)?\d{1,3}) \u2014 ", canon, re.M)
    assert len(entries) == 148
    assert len(rules) == 125
    assert re.findall(r"\*\*Verze:\*\*\s*(\d+)", canon) == ["25"]


def test_vendored_guide_is_present_with_blocks():
    guide = (PKG / "data" / "gt_update_guide.md").read_text(encoding="utf-8")
    assert guide.count("<!-- harvest-prompt:") == 2
    assert guide.count("<!-- epistemic-rules:") == 2
    assert re.findall(r"\*\*Verze:\*\*\s*([0-9][0-9A-Za-z._-]*)", guide) == ["1.1"]


def test_no_workspace_paths_remain_in_package():
    offenders = []
    for path in _package_text_files():
        text = path.read_text(encoding="utf-8")
        for needle in FORBIDDEN_SUBSTRINGS:
            if needle in text:
                offenders.append((path.relative_to(PKG).as_posix(), needle))
    assert offenders == []
