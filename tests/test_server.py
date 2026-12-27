"""Tests for mcp_retrieval.server module."""

import json

import pytest

from mcp_retrieval.server import (
    gt_epistemic_rules,
    gt_get_entry,
    gt_list_rules,
    gt_reload,
    gt_search,
    gt_stats,
    gt_update_guide,
)
from mcp_retrieval.guide import load_epistemic_rules, load_guide


class TestGtSearch:
    def test_basic(self):
        result = gt_search("timeout", top_k=3)
        assert result["matched"] is True
        assert result["count"] == 3
        assert all("id" in r for r in result["results"])

    def test_empty_query(self):
        result = gt_search("")
        assert result["matched"] is False
        assert result["reason"] == "empty_query"

    def test_abstains_without_overlap(self):
        result = gt_search("zzzqxwv qwertyuiop")
        assert result["matched"] is False
        assert result["reason"] == "no_token_overlap"
        assert result["results"] == []

    def test_top_k_clamped(self):
        result = gt_search("timeout", top_k=100)
        assert result["count"] <= 20

    def test_top_k_min(self):
        result = gt_search("timeout", top_k=0)
        assert result["count"] >= 1

    def test_filters_and_truncation_metadata(self):
        result = gt_search("encoding", top_k=10, server="mcp-jobs")
        assert result["matched"] is True
        assert all(hit["server"] == "mcp-jobs" for hit in result["results"])
        assert result["filters"]["server"] == "mcp-jobs"
        hit = gt_search("GT-107", top_k=1)["results"][0]
        assert "root_cause" in hit["truncated_fields"]
        assert hit["provenance"] is not None
        assert hit["evidence_status"] in {"complete", "partial", "missing"}

    def test_no_filter_match_reason(self):
        result = gt_search("encoding", server="no-such-server")
        assert result["matched"] is False
        assert result["reason"] == "no_filter_match"


class TestGtGetEntry:
    def test_valid_id(self):
        entry = gt_get_entry("GT-010")
        assert entry["id"] == "GT-010"

    def test_gcp_id_accepted(self):
        entry = gt_get_entry("GT-GCP-001")
        assert entry["id"] == "GT-GCP-001"

    def test_rule_details_present(self):
        entry = gt_get_entry("GT-010")
        assert entry["rule_details"]
        assert all(d["text"] for d in entry["rule_details"])

    def test_invalid_id_format(self):
        assert "error" in gt_get_entry("invalid")

    def test_not_found(self):
        assert "error" in gt_get_entry("GT-999")


class TestGtListRules:
    def test_default_page_is_bounded(self):
        page = gt_list_rules()
        assert page["total"] == 125
        assert page["offset"] == 0
        assert page["returned"] == 15
        assert page["has_more"] is True
        assert page["next_offset"] == 15
        assert all("id" in r for r in page["rules"])
        assert all("title" in r for r in page["rules"])
        assert all("text" in r for r in page["rules"])
        assert len(json.dumps(page, ensure_ascii=False)) < 10000

    def test_pagination_covers_full_catalog_once(self):
        seen = []
        offset = 0
        while offset is not None:
            page = gt_list_rules(limit=50, offset=offset)
            seen.extend(r["id"] for r in page["rules"])
            offset = page["next_offset"] if page["has_more"] else None
        assert len(seen) == 125
        assert len(set(seen)) == 125

    def test_metadata_only_page_omits_text(self):
        page = gt_list_rules(limit=5, include_text=False)
        assert page["returned"] == 5
        assert all("text" not in r for r in page["rules"])
        assert all(r["text_chars"] > 0 for r in page["rules"])


class TestGtStats:
    def test_basic(self):
        stats = gt_stats()
        assert stats["total_entries"] == 148
        assert stats["rules_catalog"] == 125
        assert "servers" in stats
        assert "unique_rules" in stats

    def test_data_version(self):
        version = gt_stats()["data_version"]
        assert version["source_version"] == 25
        assert len(version["dataset_sha256"]) == 64


class TestGtReload:
    def test_reload_returns_version(self):
        version = gt_reload()
        assert version["entries"] == 148
        assert version["rules"] == 125


class TestGtUpdateGuide:
    def test_summary_payload_is_small(self):
        guide = gt_update_guide()
        assert "error" not in guide
        assert guide["guide_version"] == "1.1"
        assert len(guide["sha256"]) == 64
        assert guide["detail"] == "summary"
        assert guide["principles_chars"] > 0
        assert guide["harvest_prompt_chars"] > 0
        assert guide["sections"]
        assert "principles" not in guide
        assert "harvest_prompt" not in guide
        assert len(str(guide)) < 6000

    def test_full_payload_retains_original_contract(self):
        guide = gt_update_guide(detail="full")
        assert "error" not in guide
        assert guide["guide_version"] == "1.1"
        assert len(guide["sha256"]) == 64
        assert "INV-1" in guide["principles"]
        assert "harvest-prompt:" not in guide["principles"]
        assert "gt_search" in guide["harvest_prompt"]
        assert "screening" in guide["harvest_prompt"]
        assert "JSON" in guide["harvest_prompt"]

    def test_section_payload(self):
        guide = gt_update_guide(section="5")
        assert "error" not in guide
        assert guide["detail"] == "section"
        assert guide["section"]["id"] == "5"
        assert "harvest" in guide["section"]["title"].lower()
        assert guide["section"]["chars"] == len(guide["section"]["text"])
        assert "harvest-prompt:" not in guide["section"]["text"]

    def test_unknown_section_and_invalid_detail_are_errors(self):
        assert "error" in gt_update_guide(section="999")
        assert "error" in gt_update_guide(detail="bogus")

    def test_missing_guide_is_error(self, tmp_path):
        guide = load_guide(tmp_path / "missing.md")
        assert "error" in guide


class TestGtEpistemicRules:
    def test_payload(self):
        payload = gt_epistemic_rules()
        assert "error" not in payload
        assert payload["guide_version"] == "1.1"
        assert len(payload["sha256"]) == 64
        assert payload["purpose"]
        assert payload["when_to_use"]
        assert payload["why_not_inferable"]
        assert payload["usage"]
        assert [r["id"] for r in payload["rules"]] == [
            "F1",
            "F2",
            "F3",
            "F4",
            "F5",
            "F6",
            "F7",
        ]
        assert all(
            r["principle"] and r["test"] and r["invariant"] for r in payload["rules"]
        )
        assert "Napsal by to LLM" in payload["rules"][0]["test"]
        assert "INV-2" in payload["rules"][0]["invariant"]
        assert "DEFER" in payload["rules"][3]["test"]

    def test_missing_block_is_error(self, tmp_path):
        path = tmp_path / "guide.md"
        path.write_text("# no block\n", encoding="utf-8")
        assert "error" in load_epistemic_rules(path)
