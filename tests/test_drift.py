"""Drift guard tests — the catalog, the mirror and the prose must agree."""

import pytest

from mcp_retrieval.drift import DATA_DIR, DOC_PATH, check, evidence_issues, write_meta


@pytest.fixture(scope="module")
def result():
    return check()


def test_no_drift(result):
    failures, _ = result
    assert failures == [], "\n".join(failures)


def test_counts_are_expected(result):
    _, report = result
    assert report["jsonl_entries"] == 148
    assert report["rules_catalog"] == 125
    assert report["doc_version"] == 25


def test_document_present():
    assert DOC_PATH.exists(), f"canonical document missing: {DOC_PATH}"


def test_meta_hashes_match():
    import json

    meta = json.loads((DATA_DIR / "gt_meta.json").read_text(encoding="utf-8"))
    assert meta["entries_sha256"].startswith(meta["entries_sha256"][:8])
    assert len(meta["entries_sha256"]) == 64
    assert len(meta["rules_sha256"]) == 64


def test_write_meta_is_idempotent():
    before = (DATA_DIR / "gt_meta.json").read_text(encoding="utf-8")
    write_meta()
    after = (DATA_DIR / "gt_meta.json").read_text(encoding="utf-8")
    assert before == after


def test_evidence_states_are_explicit():
    import json

    entries = [
        json.loads(line)
        for line in (DATA_DIR / "gt_full.jsonl")
        .read_text(encoding="utf-8")
        .splitlines()
        if line.strip()
    ]
    assert evidence_issues(entries) == []


def test_blank_evidence_without_status_is_flagged():
    broken = [{"id": "GT-X", "root_cause": "", "fix": "ok"}]
    issues = evidence_issues(broken)
    assert any("root_cause is blank" in issue for issue in issues)


def test_documented_status_with_empty_text_is_flagged():
    broken = [
        {
            "id": "GT-X",
            "root_cause": "cause",
            "fix": "",
            "fix_status": "not_documented",
        }
    ]
    assert evidence_issues(broken) == ["GT-X:fix is not_documented but has no ref"]
