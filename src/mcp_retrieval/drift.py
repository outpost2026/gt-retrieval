"""Drift guard for the GT postmortem catalog (standalone publication copy).

Compares the shipped machine artifacts (gt_full.jsonl, gt_rules.json,
gt_meta.json) against the vendored canonical document (data/gt_canon.md) and
the repository README marker, and fails when their counts disagree.

Machine-readable markers expected in the README:

    <!-- gt-stats: entries=121 rules=106 source_version=24 -->

Run:  python -m mcp_retrieval.drift
Exit: 0 = consistent, 1 = drift, 2 = artifact missing
"""

import json
import re
import sys
from pathlib import Path

from .guide import GUIDE_PATH, load_epistemic_rules, load_guide

MARKER_RE = re.compile(
    r"<!--\s*gt-stats:\s*entries=(\d+)\s+rules=(\d+)\s+source_version=(\d+)\s*-->"
)
DOC_VERSION_RE = re.compile(r"\*\*Verze:\*\*\s*(\d+)")
GT_HEADER_RE = re.compile(r"^#### (GT-(?:GCP-)?\d{3})", re.M)
RULE_HEADER_RE = re.compile(r"^### (P(?:-GCP-)?\d{1,3}) \u2014 ", re.M)
RULE_REF_RE = re.compile(r"^P(?:-GCP-)?\d{1,3}$")

DATA_DIR = Path(__file__).resolve().parent / "data"
REPO_ROOT = DATA_DIR.parents[2]

# Vendored standalone copy of the canonical workspace document
# (MCP_GROUND_TRUTH_postmortem_agregovany_v2.md, sanitized for publication).
DOC_PATH = DATA_DIR / "gt_canon.md"
README_PATH = REPO_ROOT / "README.md"


def _read(path):
    return Path(path).read_text(encoding="utf-8")


def _marker(path):
    m = MARKER_RE.search(_read(path))
    if not m:
        return None
    return {
        "entries": int(m.group(1)),
        "rules": int(m.group(2)),
        "source_version": int(m.group(3)),
    }


def load_artifacts():
    with open(DATA_DIR / "gt_full.jsonl", encoding="utf-8") as f:
        entries = [json.loads(line) for line in f if line.strip()]
    with open(DATA_DIR / "gt_rules.json", encoding="utf-8") as f:
        rules = json.load(f)
    with open(DATA_DIR / "gt_meta.json", encoding="utf-8") as f:
        meta = json.load(f)
    return entries, rules, meta


def evidence_issues(entries):
    """Return entries where blank/documented evidence state contradicts itself."""
    issues = []
    for entry in entries:
        entry_id = entry.get("id", "?")
        for field in ("root_cause", "fix"):
            status_key = f"{field}_status"
            ref_key = f"{field}_ref"
            content = str(entry.get(field) or "").strip()
            status = entry.get(status_key, "documented")
            if content and status == "not_documented":
                issues.append(f"{entry_id}:{field} has text but status=not_documented")
            if not content and status != "not_documented":
                issues.append(
                    f"{entry_id}:{field} is blank without not_documented status"
                )
            if status == "not_documented" and not entry.get(ref_key):
                issues.append(f"{entry_id}:{field} is not_documented but has no ref")
    return issues


def check(verbose=False):
    """Return (failures, report). failures == [] means consistent."""
    failures = []
    report = {}

    entries, rules, meta = load_artifacts()
    ids = {e["id"] for e in entries}
    rule_ids = {r["id"] for r in rules}

    report["jsonl_entries"] = len(entries)
    report["jsonl_unique_ids"] = len(ids)
    report["rules_catalog"] = len(rules)

    # 0. update guide + harvest prompt (must always be available to agents)
    guide = load_guide(GUIDE_PATH)
    if "error" in guide:
        failures.append(guide["error"])
    else:
        report["guide_version"] = guide.get("guide_version")
        report["guide_sha256"] = guide["sha256"][:12]

    # 0b. epistemic rules F1-F7 (new tool must not drift or silently disappear)
    epistemic = load_epistemic_rules(GUIDE_PATH)
    if "error" in epistemic:
        failures.append(epistemic["error"])
    else:
        report["epistemic_rules"] = [r["id"] for r in epistemic["rules"]]
        report["epistemic_rules_count"] = len(epistemic["rules"])

    # 1. internal consistency
    if len(ids) != len(entries):
        failures.append(
            f"gt_full.jsonl: {len(entries)} entries but only {len(ids)} unique ids"
        )
    if meta.get("total_entries") != len(entries):
        failures.append(
            f"gt_meta.total_entries={meta.get('total_entries')} != jsonl {len(entries)}"
        )
    if meta.get("total_rules") != len(rules):
        failures.append(
            f"gt_meta.total_rules={meta.get('total_rules')} != rules {len(rules)}"
        )
    if meta.get("entries_sha256") != _sha256(DATA_DIR / "gt_full.jsonl"):
        failures.append("gt_meta.entries_sha256 does not match gt_full.jsonl")
    if meta.get("rules_sha256") != _sha256(DATA_DIR / "gt_rules.json"):
        failures.append("gt_meta.rules_sha256 does not match gt_rules.json")

    # 2. rule catalog integrity
    referenced = set()
    bad_refs = []
    for e in entries:
        for field in ("rule", "rules_secondary"):
            val = e.get(field)
            for ref in val if isinstance(val, list) else [val]:
                if not ref:
                    continue
                if not RULE_REF_RE.match(ref):
                    bad_refs.append((e["id"], field, ref))
                    continue
                referenced.add(ref)
    missing = sorted(referenced - rule_ids)
    if missing:
        failures.append(f"rules referenced by entries but absent: {missing}")
    if bad_refs:
        failures.append(f"malformed rule references: {bad_refs}")

    no_text = [r["id"] for r in rules if not r.get("title") or not r.get("text")]
    if no_text:
        failures.append(f"rules without title/text: {no_text}")

    placeholders = [
        e["id"]
        for e in entries
        if "see source" in (e.get("root_cause", "") + str(e.get("fix", ""))).lower()
    ]
    if placeholders:
        failures.append(f"entries still carrying 'see source': {placeholders}")

    evidence_problems = evidence_issues(entries)
    report["evidence_issues"] = len(evidence_problems)
    if evidence_problems:
        failures.append(
            "evidence status contradictions: " + "; ".join(evidence_problems[:5])
        )

    # 3. canonical document
    if not DOC_PATH.exists():
        failures.append(f"canonical document missing: {DOC_PATH}")
    else:
        doc = _read(DOC_PATH)
        doc_ids = set(GT_HEADER_RE.findall(doc))
        report["doc_entries"] = len(doc_ids)
        if doc_ids != ids:
            failures.append(
                "document/JSONL id mismatch: "
                f"only_doc={sorted(doc_ids - ids)} only_jsonl={sorted(ids - doc_ids)}"
            )
        sec_start = doc.find("## 4. Pr")
        sec_end = doc.find("## 5.", sec_start)
        doc_rules = set(RULE_HEADER_RE.findall(doc[sec_start:sec_end]))
        report["doc_rules"] = len(doc_rules)
        if doc_rules != rule_ids:
            failures.append(
                "document/rules mismatch: "
                f"only_doc={sorted(doc_rules - rule_ids)} "
                f"only_catalog={sorted(rule_ids - doc_rules)}"
            )
        m = DOC_VERSION_RE.search(doc)
        doc_version = int(m.group(1)) if m else None
        report["doc_version"] = doc_version
        if doc_version != meta.get("source_version"):
            failures.append(
                f"doc version {doc_version} != gt_meta.source_version "
                f"{meta.get('source_version')}"
            )

    # 4. repository README marker (skipped gracefully when absent, e.g. wheel install)
    expected = {
        "entries": len(entries),
        "rules": len(rules),
        "source_version": meta.get("source_version"),
    }
    if README_PATH.exists():
        got = _marker(README_PATH)
        if got is None:
            failures.append("README.md: missing '<!-- gt-stats: ... -->' marker")
        else:
            report["README.md"] = got
            for key, want in expected.items():
                if got[key] != want:
                    failures.append(f"README.md: {key}={got[key]} != {want}")
    else:
        report["README.md"] = "absent (skipped: installed package)"

    # 5. workspace-only artifacts (skill, mirrors) are intentionally not part of
    # the standalone publication copy; their drift checks live in the workspace.
    report["workspace_only_checks"] = (
        "skipped in standalone copy: skill marker and mirror metadata/render "
        "are validated by the workspace drift guard"
    )

    if verbose:
        for key, value in report.items():
            print(f"  {key}: {value}")
    return failures, report


def _sha256(path):
    import hashlib

    try:
        return hashlib.sha256(Path(path).read_bytes()).hexdigest()
    except OSError:
        return None


def write_meta():
    """Regenerate gt_meta.json from the data files (keeps hashes in sync)."""
    entries, rules, meta = load_artifacts()
    servers = sorted({e.get("server") for e in entries if e.get("server")})
    meta.update(
        {
            "total_entries": len(entries),
            "total_rules": len(rules),
            "servers_sampled": servers,
            "entries_sha256": _sha256(DATA_DIR / "gt_full.jsonl"),
            "rules_sha256": _sha256(DATA_DIR / "gt_rules.json"),
        }
    )
    (DATA_DIR / "gt_meta.json").write_text(
        json.dumps(meta, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
        newline="\n",
    )
    return meta


def main(argv=None):
    argv = argv if argv is not None else sys.argv[1:]
    verbose = "-v" in argv or "--verbose" in argv
    if "--write-meta" in argv:
        meta = write_meta()
        print(
            f"gt_meta.json rewritten: {meta['total_entries']} entries, {meta['total_rules']} rules"
        )

    failures, report = check(verbose=verbose)
    if not failures:
        print(
            "GT drift guard: OK — %d entries, %d rules, source_version %s"
            % (
                report["jsonl_entries"],
                report["rules_catalog"],
                report.get("doc_version"),
            )
        )
        return 0

    print("GT drift guard: %d failure(s)" % len(failures))
    for f in failures:
        print("  - " + f)
    return 1


if __name__ == "__main__":
    sys.exit(main())
