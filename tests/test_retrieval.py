"""Tests for mcp_retrieval.retrieval module."""

import json
import os

import pytest

from mcp_retrieval.retrieval import (
    BM25,
    GTRetriever,
    build_searchable_text,
    expand_query,
    fuzzy_score,
    rrf_fusion,
    search_fuzzy,
    tokenize,
)

DATA_DIR = os.path.join(os.path.dirname(__file__), "..", "src", "mcp_retrieval", "data")
ENTRY_COUNT = 148
RULE_COUNT = 125


class TestTokenize:
    def test_lowercase(self):
        assert tokenize("Hello World") == ["hello", "world"]

    def test_short_tokens_removed(self):
        assert tokenize("a bb ccc") == ["bb", "ccc"]

    def test_special_chars(self):
        assert tokenize("timeout@#$vMCP") == ["timeout", "vmcp"]

    def test_czech_chars_fold_to_ascii(self):
        result = tokenize("příliš žluťoučký")
        assert result == ["prilis", "zlutoucky"]

    def test_czech_chars_preserved_without_normalization(self):
        result = tokenize("příliš žluťoučký", normalize=False)
        assert "příliš" in result
        assert "žluťoučký" in result


class TestBM25:
    def test_fit_and_search(self):
        docs = ["timeout v serveru", "encoding problem", "cache invalidace"]
        bm25 = BM25()
        bm25.fit(docs)
        results = bm25.search("timeout", top_k=1)
        assert len(results) == 1
        assert results[0][0] == 0

    def test_empty_query(self):
        docs = ["test document"]
        bm25 = BM25()
        bm25.fit(docs)
        results = bm25.search("", top_k=5)
        assert len(results) == 1

    def test_max_score_zero_without_overlap(self):
        bm25 = BM25().fit(["timeout v serveru", "cache invalidace"])
        assert bm25.max_score("xyzzy") == 0.0
        assert bm25.max_score("timeout") > 0.0


class TestExpandQuery:
    def test_synonyms(self):
        expanded = expand_query("timeout")
        assert "deadlock" in expanded
        assert "timeout" in expanded

    def test_no_synonyms(self):
        expanded = expand_query("xyzabc")
        assert expanded == ["xyzabc"]

    def test_deduplicates_original_and_synonym_terms(self):
        expanded = expand_query("timeout timeout")
        assert expanded.count("timeout") == 1
        assert expanded.count("deadlock") == 1
        assert expanded == ["timeout", "deadlock", "zaseknuti"]

    def test_legacy_duplicate_terms_are_opt_in(self):
        expanded = expand_query("timeout", dedupe=False)
        assert expanded == ["timeout", "deadlock", "zaseknuti"]
        expanded = expand_query("timeout timeout", dedupe=False)
        assert expanded.count("timeout") == 2


class TestFuzzyScore:
    def test_exact_match(self):
        assert fuzzy_score("timeout", "timeout problem") == 1.0

    def test_partial_match(self):
        score = fuzzy_score("timeout server", "timeout na serveru")
        assert score > 0.3

    def test_no_match(self):
        score = fuzzy_score("xyzabc", "nothing related")
        assert score < 0.3


class TestSearchFuzzy:
    def test_min_score_filters(self):
        texts = ["timeout v serveru", "uplne jina vec"]
        kept = search_fuzzy("timeout", texts, top_k=5, min_score=0.9)
        assert [i for i, _ in kept] == [0]

    def test_no_min_score_excludes_zero_by_default(self):
        texts = ["aaa", "bbb"]
        kept = search_fuzzy("zzz", texts, top_k=5, min_score=0.0)
        assert kept == []

    def test_legacy_zero_inclusion_is_opt_in(self):
        texts = ["aaa", "bbb"]
        kept = search_fuzzy("zzz", texts, top_k=5, min_score=0.0, exclude_zero=False)
        assert len(kept) == 2

    def test_diacritics_are_normalized_for_fuzzy_matching(self):
        kept = search_fuzzy("paměť", ["pametovy problem", "xyzqvw"], top_k=5)
        assert kept and kept[0][0] == 0


class TestRRF:
    def test_fusion(self):
        r1 = [(0, 1.0), (1, 0.5)]
        r2 = [(1, 1.0), (0, 0.5)]
        result = rrf_fusion([r1, r2])
        assert len(result) == 2
        assert result[0][1] == result[1][1]

    def test_empty(self):
        assert rrf_fusion([]) == []


class TestBuildSearchableText:
    def test_basic(self):
        entry = {"symptom": "timeout", "root_cause": "deadlock", "fix": "opravit"}
        text = build_searchable_text(entry)
        assert "timeout" in text
        assert "deadlock" in text

    def test_list_field(self):
        entry = {"tags": ["p1", "p2"]}
        text = build_searchable_text(entry)
        assert "p1" in text
        assert "p2" in text

    def test_aliases_and_id_are_indexed_by_default(self):
        entry = {"id": "GT-001", "aliases": ["CNC-001"], "symptom": "x"}
        text = build_searchable_text(entry)
        assert "GT-001" in text
        assert "CNC-001" in text

    def test_provenance_is_not_indexed_by_default(self):
        entry = {"id": "GT-001", "provenance": "source-read unique-token-xyz"}
        assert "unique-token-xyz" not in build_searchable_text(entry)
        assert "unique-token-xyz" in build_searchable_text(
            entry, include_provenance=True
        )


class TestGTRetriever:
    @pytest.fixture
    def retriever(self):
        r = GTRetriever(data_dir=DATA_DIR)
        r.load()
        return r

    def test_load(self, retriever):
        assert len(retriever.entries) == ENTRY_COUNT
        assert retriever._loaded is True

    def test_search_matched(self, retriever):
        result = retriever.search("timeout", top_k=3)
        assert result["matched"] is True
        assert result["reason"] is None
        assert result["count"] == len(result["results"]) == 3
        assert all("id" in r for r in result["results"])

    def test_search_result_shape(self, retriever):
        hit = retriever.search("timeout", top_k=1)["results"][0]
        assert hit["root_cause_status"] == "documented"
        assert hit["rule_title"]

    def test_abstention_without_overlap(self, retriever):
        result = retriever.search("zzzqxwv qwertyuiop")
        assert result["matched"] is False
        assert result["reason"] == "no_token_overlap"
        assert result["results"] == []

    def test_abstention_empty_query(self, retriever):
        result = retriever.search("   ")
        assert result["matched"] is False
        assert result["reason"] == "empty_query"

    def test_get_entry(self, retriever):
        entry = retriever.get_entry("GT-010")
        assert entry["id"] == "GT-010"
        assert "server" in entry

    def test_get_entry_includes_rule_text(self, retriever):
        entry = retriever.get_entry("GT-010")
        details = {d["id"]: d for d in entry["rule_details"]}
        assert entry["rule"] in details
        assert details[entry["rule"]]["text"]

    def test_get_entry_gcp_id(self, retriever):
        entry = retriever.get_entry("GT-GCP-001")
        assert entry["id"] == "GT-GCP-001"

    def test_get_entry_not_found(self, retriever):
        assert "error" in retriever.get_entry("GT-999")

    def test_list_rules(self, retriever):
        rules = retriever.list_rules()
        assert len(rules) == RULE_COUNT
        assert all("id" in r for r in rules)
        assert all("count" in r for r in rules)
        assert all(r["text"] for r in rules)
        # sorted by usage count, descending
        counts = [r["count"] for r in rules]
        assert counts == sorted(counts, reverse=True)

    def test_stats(self, retriever):
        stats = retriever.stats()
        assert stats["total_entries"] == ENTRY_COUNT
        assert stats["rules_catalog"] == RULE_COUNT
        assert stats["unique_rules"] > 0
        assert stats["entries_with_root_cause"] == ENTRY_COUNT - 26
        assert stats["servers"]

    def test_data_version_carries_hash(self, retriever):
        version = retriever.data_version()
        assert version["entries"] == ENTRY_COUNT
        assert version["rules"] == RULE_COUNT
        assert len(version["dataset_sha256"]) == 64

    def test_freshness_guard_reloads(self, tmp_path):
        src = os.path.join(DATA_DIR, "gt_full.jsonl")
        rules_src = os.path.join(DATA_DIR, "gt_rules.json")
        meta_src = os.path.join(DATA_DIR, "gt_meta.json")
        lines = open(src, encoding="utf-8").read().splitlines()
        (tmp_path / "gt_full.jsonl").write_text(
            "\n".join(lines[:5]) + "\n", encoding="utf-8"
        )
        (tmp_path / "gt_rules.json").write_text(
            open(rules_src, encoding="utf-8").read(), encoding="utf-8"
        )
        (tmp_path / "gt_meta.json").write_text(
            open(meta_src, encoding="utf-8").read(), encoding="utf-8"
        )

        r = GTRetriever(data_dir=str(tmp_path)).load()
        assert len(r.entries) == 5

        # rewrite the dataset with three extra entries (mtime+size both change)
        (tmp_path / "gt_full.jsonl").write_text(
            "\n".join(lines[:8]) + "\n", encoding="utf-8"
        )
        # any public call goes through the freshness guard
        assert r.stats()["total_entries"] == 8
        assert len(r.entries) == 8

    def test_reload_rebuilds_id_index(self, retriever):
        before = len(retriever.id_to_entry)
        retriever.reload()
        assert len(retriever.id_to_entry) == before

    def test_alias_query_finds_entry(self, retriever):
        result = retriever.search("CNC-001", top_k=3)
        assert result["matched"] is True
        assert result["results"][0]["id"] == "GT-001"

    def test_exact_id_query_finds_entry(self, retriever):
        result = retriever.search("GT-013", top_k=3)
        assert result["matched"] is True
        assert result["results"][0]["id"] == "GT-013"

    def test_filters_restrict_results(self, retriever):
        result = retriever.search("encoding", top_k=10, server="mcp-jobs")
        assert result["matched"] is True
        assert result["count"] > 0
        assert all(hit["server"] == "mcp-jobs" for hit in result["results"])
        assert result["filters"]["server"] == "mcp-jobs"

    def test_complexity_and_status_filters(self, retriever):
        result = retriever.search(
            "container", top_k=10, complexity="complex", status="fixed"
        )
        assert result["count"] > 0
        assert all(hit["server"] == "cad2llm" for hit in result["results"])

    def test_evidence_filters_and_unknown_filter_value(self, retriever):
        missing = retriever.search("encoding", top_k=10, root_cause_documented=False)
        assert missing["count"] > 0
        assert all(
            hit["root_cause_status"] == "not_documented" for hit in missing["results"]
        )
        none = retriever.search("encoding", server="no-such-server")
        assert none["matched"] is False
        assert none["reason"] == "no_filter_match"
        assert none["count"] == 0

    def test_truncation_is_explicit_and_detail_is_full(self, retriever):
        result = retriever.search("GT-107", top_k=1)
        hit = result["results"][0]
        full = retriever.get_entry("GT-107")
        assert hit["id"] == "GT-107"
        assert len(full["root_cause"]) > 200
        assert len(hit["root_cause"]) == 200
        assert "root_cause" in hit["truncated_fields"]
        assert "fix" in hit["truncated_fields"]
        assert len(hit["fix"]) == 200

    def test_evidence_status_is_visible(self, retriever):
        complete = retriever.search("GT-001", top_k=1)["results"][0]
        missing = retriever.search("GT-041", top_k=1)["results"][0]
        partial = retriever.search("GT-064", top_k=1)["results"][0]
        assert complete["evidence_status"] == "complete"
        assert missing["evidence_status"] == "missing"
        assert missing["root_cause_status"] == "not_documented"
        assert missing["root_cause_ref"]
        assert partial["evidence_status"] == "partial"
        assert partial["root_cause_status"] == "not_documented"
        assert partial["fix_status"] == "documented"
        assert partial["provenance"]

    def test_stats_expose_provenance_coverage(self, retriever):
        stats = retriever.stats()
        assert stats["entries_with_provenance"] == 88
        assert stats["entries_missing_provenance"] == 60
        evidence_total = (
            stats["evidence_complete"]
            + stats["evidence_partial"]
            + stats["evidence_missing"]
        )
        assert evidence_total == ENTRY_COUNT
        assert stats["entries_with_fix"] + stats["fixes_not_documented"] == ENTRY_COUNT

    def test_exact_then_normalized_fallback_cover_both_czech_forms(self, retriever):
        plain = retriever.search("formatovani cisla platy", top_k=5)
        accented = retriever.search("kognitivní přetížení při debugování", top_k=5)
        assert plain["matched"] is True
        assert "GT-031" in [hit["id"] for hit in plain["results"]]
        assert accented["matched"] is True
        assert "GT-GCP-005" in [hit["id"] for hit in accented["results"]]

    def test_top_k_only_truncates_a_stable_ranking(self, retriever):
        for query in ("timeout", "encoding", "kognitivní přetížení při debugování"):
            small = retriever.search(query, top_k=5)
            large = retriever.search(query, top_k=10)
            assert [hit["id"] for hit in small["results"]] == [
                hit["id"] for hit in large["results"][:5]
            ]

    def test_legacy_switches_disable_new_indexing(self, retriever):
        legacy = GTRetriever(
            data_dir=DATA_DIR,
            normalize_diacritics=False,
            include_aliases=False,
            include_id=False,
            dedupe_expansion=False,
            exclude_zero_fuzzy=False,
            skip_unchanged_expansion=False,
            use_concepts=False,
            use_rule_signal=False,
        ).load()
        assert legacy.search("CNC-001")["matched"] is False
        assert legacy.retrieval_config()["normalize_diacritics"] is False
        assert legacy.retrieval_config()["use_concepts"] is False
        assert legacy.retrieval_config()["use_rule_signal"] is False

    def test_bilingual_concept_expansion_is_bounded(self):
        expanded = expand_query("cognitive overload during debugging")
        assert "kognitivni" in expanded
        assert "pretizeni" in expanded
        assert "debug" in expanded
        assert len(expanded) <= 12
        assert expand_query("kvantova chromodynamika") == [
            "kvantova",
            "chromodynamika",
        ]
        assert expand_query("cognitive overload", use_concepts=False) == [
            "cognitive",
            "overload",
        ]

    def test_concept_and_rule_signal_close_bilingual_gaps(self, retriever):
        en = retriever.search("cognitive overload during debugging", top_k=5)
        assert "GT-GCP-005" in [hit["id"] for hit in en["results"]]
        cs = retriever.search("paralelizace vicesmerove operace", top_k=5)
        assert "GT-001" in [hit["id"] for hit in cs["results"]]
        rule_only = retriever.search("getattr default skryva chyby", top_k=5)
        assert "GT-079" in [hit["id"] for hit in rule_only["results"]]

    def test_rule_signal_never_opens_abstention_gate(self, retriever):
        assert retriever.retrieval_config()["use_rule_signal"] is True
        result = retriever.search("zzzqxwv qwertyuiop")
        assert result["matched"] is False
        assert result["reason"] == "no_token_overlap"
        assert result["results"] == []

    def test_expansion_and_rule_index_are_diacritic_symmetric(self, retriever):
        expanded = expand_query("parallelization of multi-target operations")
        assert "paralelizace" in expanded
        assert "threadpoolexecutor" in expanded
        assert "parallelizace" not in expanded
        # Rule index folds Czech diacritics so ASCII expansion can match it.
        rule_hits = retriever._rule_candidates(
            "paralelizace vicesmerove operace", None, retriever.rule_bm25, True
        )
        assert retriever.entries[rule_hits[0][0]]["id"] == "GT-001"

    def test_parallelization_and_repeated_operations_gaps(self, retriever):
        parallel = retriever.search(
            "parallelization of multi-target operations", top_k=5
        )
        assert "GT-001" in [hit["id"] for hit in parallel["results"]]
        repeated_cs = retriever.search("vykon opakovane operace", top_k=5)
        assert "GT-050" in [hit["id"] for hit in repeated_cs["results"]]
        repeated_en = retriever.search("performance of repeated operations", top_k=5)
        assert "GT-050" in [hit["id"] for hit in repeated_en["results"]]
