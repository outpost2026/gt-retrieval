"""Tests for golden-set evaluation harness."""

import copy

import pytest

from mcp_retrieval.eval import (
    GOLDEN_PATH,
    _first_rank,
    _ndcg_at,
    aggregate,
    evaluate,
    load_golden,
)
from mcp_retrieval.retrieval import GTRetriever

DATA_DIR = str(GOLDEN_PATH.parent)


def test_golden_set_loads_and_is_well_formed():
    golden = load_golden()
    queries = golden["queries"]
    assert len(queries) >= 60
    assert len({q["id"] for q in queries}) == len(queries)
    assert sum(1 for q in queries if q["answerable"]) >= 58
    assert any(q["type"] == "unanswerable" for q in queries)
    assert any(q["type"] == "alias" for q in queries)


def test_golden_set_expected_ids_exist():
    golden = load_golden()
    entries = GTRetriever(data_dir=DATA_DIR).load()
    known = set(entries.id_to_entry)
    missing = {
        doc_id
        for item in golden["queries"]
        for doc_id in item["expected"]
        if doc_id not in known
    }
    assert missing == set()


def test_unknown_expected_id_is_rejected():
    golden = load_golden()
    broken = copy.deepcopy(golden)
    broken["queries"][0]["expected"] = ["GT-999"]
    retriever = GTRetriever(data_dir=DATA_DIR).load()
    with pytest.raises(ValueError, match="unknown ids"):
        evaluate(retriever, broken, top_k=5, warmup=0)


def test_metric_math():
    assert _first_rank(["GT-1", "GT-2"], ["GT-2"]) == 2
    assert _first_rank(["GT-2"], ["GT-1"]) is None
    assert _ndcg_at(["GT-1"], ["GT-1"], 5) == 1.0
    assert _ndcg_at([], ["GT-1"], 5) == 0.0


def test_aggregate_separates_answerable_and_unanswerable():
    base = {
        "lang": "cs",
        "type": "keyword",
        "expected": ["GT-1"],
        "filters": {},
        "top_ids": ["GT-1"],
        "abstained": False,
        "reason": None,
        "rank": 1,
        "rr@5": 1.0,
        "rr@10": 1.0,
        "ndcg@5": 1.0,
        "ndcg@10": 1.0,
        "recall@5": 1.0,
        "recall@10": 1.0,
        "latency_ms": 2.0,
    }
    negative = {
        **base,
        "id": "neg",
        "query": "nothing",
        "answerable": False,
        "expected": [],
        "top_ids": [],
        "abstained": True,
        "rank": None,
        "rr@5": 0.0,
        "rr@10": 0.0,
        "ndcg@5": 0.0,
        "ndcg@10": 0.0,
        "recall@5": 0.0,
        "recall@10": 0.0,
    }
    positive = {**base, "id": "pos", "query": "hit", "answerable": True}
    summary = aggregate([positive, negative])
    assert summary["answerable_queries"] == 1
    assert summary["unanswerable_queries"] == 1
    assert summary["mrr@5"] == 1.0
    assert summary["ndcg@5"] == 1.0
    assert summary["unanswerable_abstained"] == 1
    assert summary["abstention_gate_accuracy"] == 1.0


def test_real_evaluate_returns_report():
    golden = load_golden()
    retriever = GTRetriever(data_dir=DATA_DIR).load()
    result = evaluate(retriever, golden, top_k=5, warmup=0)
    assert result["entries"] == 148
    assert result["summary"]["queries"] == len(golden["queries"])
    assert result["summary"]["answerable_queries"] == 58
    assert result["summary"]["unanswerable_queries"] == 2
    assert len(result["per_query"]) == len(golden["queries"])
    assert result["golden_sha256"]
    assert result["dataset_sha256"]
