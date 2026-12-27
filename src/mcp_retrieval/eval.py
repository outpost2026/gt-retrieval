"""Reproducible retrieval evaluation for mcp-retrieval.

Run:
    python -X utf8 -m mcp_retrieval.eval
    python -X utf8 -m mcp_retrieval.eval --variant legacy --json out.json

The golden set lives in ``data/golden_queries.json``. Metrics are computed
from the public ``GTRetriever.search`` contract so the harness measures what
MCP clients actually receive.
"""

import argparse
import hashlib
import json
import math
import sys
import time
from collections import defaultdict
from pathlib import Path

from .retrieval import DATA_DIR, GTRetriever

GOLDEN_PATH = Path(DATA_DIR) / "golden_queries.json"

# Variant name -> GTRetriever keyword overrides. Populated as ablation flags
# exist; "default" is always the production configuration.
VARIANTS = {
    "default": {},
    "legacy": {
        "normalize_diacritics": False,
        "diacritics_fallback": False,
        "include_aliases": False,
        "include_id": False,
        "include_provenance": False,
        "dedupe_expansion": False,
        "exclude_zero_fuzzy": False,
        "use_expansion": True,
        "skip_unchanged_expansion": False,
        "use_concepts": False,
        "include_rule_text": False,
        "use_rule_signal": False,
    },
    "skip_unchanged_expansion": {"skip_unchanged_expansion": True},
    "always_normalize": {"diacritics_fallback": False},
    "no_normalize": {"normalize_diacritics": False},
    "no_aliases": {"include_aliases": False},
    "no_ids": {"include_id": False},
    "no_expansion": {"use_expansion": False},
    "duplicate_expansion": {"dedupe_expansion": False},
    "keep_zero_fuzzy": {"exclude_zero_fuzzy": False},
    "index_provenance": {"include_provenance": True},
    "concepts": {"use_concepts": True},
    "rule_text": {"include_rule_text": True},
    "rule_signal": {"use_rule_signal": True},
    "concepts_rule_text": {"use_concepts": True, "include_rule_text": True},
    "concepts_rule_signal": {"use_concepts": True, "use_rule_signal": True},
    "no_concepts": {"use_concepts": False},
    "no_rule_signal": {"use_rule_signal": False},
}

ABLATION_ORDER = [
    "legacy",
    "default",
    "always_normalize",
    "no_normalize",
    "no_aliases",
    "no_ids",
    "no_expansion",
    "skip_unchanged_expansion",
    "duplicate_expansion",
    "keep_zero_fuzzy",
    "index_provenance",
    "no_concepts",
    "no_rule_signal",
    "concepts",
    "rule_text",
    "rule_signal",
    "concepts_rule_text",
    "concepts_rule_signal",
]


def _sha256_file(path):
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def load_golden(path=None):
    """Load and validate the golden query set."""
    golden_path = Path(path) if path is not None else GOLDEN_PATH
    payload = json.loads(golden_path.read_text(encoding="utf-8"))
    if not isinstance(payload, dict) or not isinstance(payload.get("queries"), list):
        raise ValueError(f"invalid golden set: {golden_path}")

    queries = payload["queries"]
    if not queries:
        raise ValueError(f"golden set has no queries: {golden_path}")
    seen = set()
    for item in queries:
        if not isinstance(item, dict):
            raise ValueError("invalid golden query item")
        qid = item.get("id")
        if not qid or qid in seen:
            raise ValueError(f"missing or duplicate query id: {qid!r}")
        seen.add(qid)
        if not isinstance(item.get("query"), str) or not item["query"].strip():
            raise ValueError(f"empty query for {qid}")
        if not isinstance(item.get("expected"), list):
            raise ValueError(f"expected must be a list for {qid}")
        if not isinstance(item.get("answerable"), bool):
            raise ValueError(f"answerable must be bool for {qid}")
        if item["answerable"] and not item["expected"]:
            raise ValueError(f"answerable query needs expected ids: {qid}")
        if not item["answerable"] and item["expected"]:
            raise ValueError(f"unanswerable query must not have expected ids: {qid}")
        if "filters" in item and not isinstance(item["filters"], dict):
            raise ValueError(f"filters must be an object for {qid}")
    return payload


def _first_rank(ids, expected):
    expected = set(expected)
    return next((i + 1 for i, doc_id in enumerate(ids) if doc_id in expected), None)


def _ndcg_at(ids, expected, k):
    expected = set(expected)
    dcg = sum(
        1.0 / math.log2(rank + 1)
        for rank, doc_id in enumerate(ids[:k], 1)
        if doc_id in expected
    )
    ideal_hits = min(k, len(expected))
    idcg = sum(1.0 / math.log2(rank + 1) for rank in range(1, ideal_hits + 1))
    return dcg / idcg if idcg else 0.0


def _mean(values):
    return sum(values) / len(values) if values else 0.0


def _latency(values, quantile):
    if not values:
        return 0.0
    ordered = sorted(values)
    index = max(0, math.ceil(quantile * len(ordered)) - 1)
    return ordered[index]


def benchmark_performance(loads=10, warm_queries=200, top_k=5):
    """Measure cold loads, the first lazy fallback query and warm search latency."""
    cold = []
    for _ in range(loads):
        started = time.perf_counter()
        GTRetriever().load()
        cold.append((time.perf_counter() - started) * 1000.0)

    fresh = GTRetriever().load()
    started = time.perf_counter()
    fresh.search("formatovani cisla platy", top_k=top_k)
    first_fallback_ms = (time.perf_counter() - started) * 1000.0

    retriever = GTRetriever().load()
    golden = load_golden()
    queries = [q["query"] for q in golden["queries"] if q.get("answerable")]
    for index in range(20):
        retriever.search(queries[index % len(queries)], top_k=top_k)
    retriever.search("formatovani cisla platy", top_k=top_k)
    warm = []
    for index in range(warm_queries):
        started = time.perf_counter()
        retriever.search(queries[index % len(queries)], top_k=top_k)
        warm.append((time.perf_counter() - started) * 1000.0)
    return {
        "entries": len(retriever.entries),
        "rules": len(retriever.rules),
        "dataset_sha256": retriever.data_version()["dataset_sha256"],
        "cold_loads": loads,
        "cold_p50_ms": round(_latency(cold, 0.50), 2),
        "cold_p95_ms": round(_latency(cold, 0.95), 2),
        "first_fallback_ms": round(first_fallback_ms, 2),
        "warm_queries": warm_queries,
        "top_k": top_k,
        "warm_p50_ms": round(_latency(warm, 0.50), 2),
        "warm_p95_ms": round(_latency(warm, 0.95), 2),
        "warm_max_ms": round(max(warm), 2) if warm else 0.0,
    }


def aggregate(records):
    """Aggregate per-query records into retrieval and abstention metrics."""
    answerable = [r for r in records if r["answerable"]]
    negative = [r for r in records if not r["answerable"]]
    precisions = []
    for record in answerable:
        hits = len(set(record["top_ids"][:5]) & set(record["expected"]))
        precisions.append(hits / 5.0)
    latencies = [r["latency_ms"] for r in records]
    answerable_abstained = sum(1 for r in answerable if r["abstained"])
    negative_abstained = sum(1 for r in negative if r["abstained"])
    gate_correct = sum(
        1
        for r in records
        if (r["answerable"] and not r["abstained"])
        or (not r["answerable"] and r["abstained"])
    )
    return {
        "queries": len(records),
        "answerable_queries": len(answerable),
        "unanswerable_queries": len(negative),
        "mrr@5": round(_mean([r["rr@5"] for r in answerable]), 4),
        "mrr@10": round(_mean([r["rr@10"] for r in answerable]), 4),
        "ndcg@5": round(_mean([r["ndcg@5"] for r in answerable]), 4),
        "ndcg@10": round(_mean([r["ndcg@10"] for r in answerable]), 4),
        "recall@5": round(_mean([r["recall@5"] for r in answerable]), 4),
        "recall@10": round(_mean([r["recall@10"] for r in answerable]), 4),
        "precision@5": round(_mean(precisions), 4),
        "hits@5": sum(
            1 for r in answerable if r["rank"] is not None and r["rank"] <= 5
        ),
        "hits@10": sum(1 for r in answerable if r["rank"] is not None),
        "answerable_abstained": answerable_abstained,
        "unanswerable_abstained": negative_abstained,
        "abstention_gate_accuracy": round(gate_correct / len(records), 4)
        if records
        else 0.0,
        "latency_p50_ms": round(_latency(latencies, 0.50), 2),
        "latency_p95_ms": round(_latency(latencies, 0.95), 2),
    }


def evaluate(retriever, golden, top_k=10, warmup=3, golden_path=None):
    """Evaluate a loaded retriever against a validated golden payload."""
    queries = golden["queries"]
    known = set(retriever.id_to_entry)
    unknown = sorted(
        {
            doc_id
            for item in queries
            for doc_id in item.get("expected", [])
            if doc_id not in known
        }
    )
    if unknown:
        raise ValueError("golden set references unknown ids: " + ", ".join(unknown))

    for _ in range(warmup):
        retriever.search("timeout MCP server", top_k=5)

    records = []
    for item in queries:
        expected = list(item.get("expected", []))
        filters = dict(item.get("filters", {}))
        started = time.perf_counter()
        output = retriever.search(item["query"], top_k=top_k, **filters)
        latency_ms = (time.perf_counter() - started) * 1000.0
        top_ids = [hit["id"] for hit in output.get("results", [])]
        rank = _first_rank(top_ids, expected) if expected else None
        found = set(top_ids)
        relevant = set(expected)
        records.append(
            {
                "id": item["id"],
                "query": item["query"],
                "lang": item.get("lang"),
                "type": item.get("type"),
                "answerable": item["answerable"],
                "expected": expected,
                "filters": filters,
                "top_ids": top_ids,
                "abstained": not output.get("matched", False),
                "reason": output.get("reason"),
                "rank": rank,
                "rr@5": 1.0 / rank if rank and rank <= 5 else 0.0,
                "rr@10": 1.0 / rank if rank and rank <= 10 else 0.0,
                "ndcg@5": _ndcg_at(top_ids, expected, 5) if expected else 0.0,
                "ndcg@10": _ndcg_at(top_ids, expected, 10) if expected else 0.0,
                "recall@5": len(found & relevant & set(top_ids[:5])) / len(relevant)
                if relevant
                else 0.0,
                "recall@10": len(found & relevant & set(top_ids[:10])) / len(relevant)
                if relevant
                else 0.0,
                "latency_ms": latency_ms,
            }
        )

    summary = aggregate(records)
    groups = defaultdict(list)
    for record in records:
        groups[f"lang:{record['lang']}"].append(record)
        groups[f"type:{record['type']}"].append(record)
    breakdown = {
        name: aggregate(items)
        for name, items in sorted(groups.items())
        if any(item["answerable"] for item in items)
    }

    failures = []
    for record in records:
        if record["answerable"]:
            if record["rank"] is None or record["rank"] > 5:
                failures.append(
                    {
                        "id": record["id"],
                        "query": record["query"],
                        "expected": record["expected"],
                        "top_ids": record["top_ids"][:5],
                        "rank": record["rank"],
                        "abstained": record["abstained"],
                    }
                )
        elif not record["abstained"]:
            failures.append(
                {
                    "id": record["id"],
                    "query": record["query"],
                    "expected": [],
                    "top_ids": record["top_ids"][:5],
                    "rank": None,
                    "abstained": False,
                }
            )

    try:
        data_version = retriever.data_version()
    except Exception:
        data_version = {}
    golden_file = Path(golden_path) if golden_path is not None else GOLDEN_PATH
    return {
        "golden_version": golden.get("version"),
        "golden_sha256": _sha256_file(golden_file),
        "dataset_sha256": data_version.get("dataset_sha256"),
        "entries": len(retriever.entries),
        "rules": len(retriever.rules),
        "retrieval_config": retriever.retrieval_config()
        if hasattr(retriever, "retrieval_config")
        else {},
        "top_k": top_k,
        "summary": summary,
        "breakdown": breakdown,
        "failures": failures,
        "per_query": records,
    }


def _print_report(result, show_failures=True):
    summary = result["summary"]
    keys = [
        "mrr@5",
        "mrr@10",
        "ndcg@5",
        "ndcg@10",
        "recall@5",
        "recall@10",
        "precision@5",
        "hits@5",
        "hits@10",
        "answerable_abstained",
        "unanswerable_abstained",
        "abstention_gate_accuracy",
        "latency_p50_ms",
        "latency_p95_ms",
    ]
    print("golden", result["golden_version"], result["golden_sha256"][:12])
    print(
        "dataset",
        (result["dataset_sha256"] or "")[:12],
        "entries",
        result["entries"],
        "rules",
        result["rules"],
    )
    print(" ".join(f"{key}={summary[key]}" for key in keys))
    if show_failures:
        print("failures", len(result["failures"]))
        for failure in result["failures"]:
            print(
                "  ",
                failure["id"],
                "|",
                failure["query"],
                "| expected",
                ",".join(failure["expected"]) or "-",
                "| top",
                ",".join(failure["top_ids"]) or "-",
                "| rank",
                failure["rank"],
            )


def main(argv=None):
    parser = argparse.ArgumentParser(
        description="Evaluate mcp-retrieval on the CZ/EN golden set."
    )
    parser.add_argument("--golden", default=str(GOLDEN_PATH))
    parser.add_argument("--variant", choices=sorted(VARIANTS), default="default")
    parser.add_argument("--top-k", type=int, default=10)
    parser.add_argument("--json", dest="json_path")
    parser.add_argument("--show-failures", action="store_true")
    parser.add_argument(
        "--ablation",
        action="store_true",
        help="run every configured retrieval variant and write a compact table",
    )
    parser.add_argument(
        "--perf",
        action="store_true",
        help="measure cold load, first fallback query and warm search latency",
    )
    args = parser.parse_args(argv)

    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")

    golden = load_golden(args.golden)
    if args.perf:
        payload = benchmark_performance(top_k=min(max(args.top_k, 1), 20))
        print(json.dumps(payload, ensure_ascii=False, indent=2))
        if args.json_path:
            out = Path(args.json_path)
            out.parent.mkdir(parents=True, exist_ok=True)
            out.write_text(
                json.dumps(payload, ensure_ascii=False, indent=2) + "\n",
                encoding="utf-8",
            )
            print("written", out)
        return 0
    if args.ablation:
        variants = {}
        dataset_sha = None
        golden_sha = None
        for name in ABLATION_ORDER:
            retriever = GTRetriever(**VARIANTS[name]).load()
            result = evaluate(
                retriever,
                golden,
                top_k=args.top_k,
                golden_path=args.golden,
            )
            dataset_sha = result["dataset_sha256"]
            golden_sha = result["golden_sha256"]
            summary = result["summary"]
            variants[name] = {
                "overrides": VARIANTS[name],
                "summary": summary,
                "failure_count": len(result["failures"]),
            }
            print(
                f"{name:20s}"
                f" mrr@5={summary['mrr@5']:.4f}"
                f" ndcg@5={summary['ndcg@5']:.4f}"
                f" recall@5={summary['recall@5']:.4f}"
                f" hits@5={summary['hits@5']}/{summary['answerable_queries']}"
                f" abstain_ans={summary['answerable_abstained']}"
                f" gate={summary['abstention_gate_accuracy']:.4f}"
                f" p95={summary['latency_p95_ms']:.1f}ms"
                f" fail={len(result['failures'])}"
            )
        payload = {
            "golden_version": golden.get("version"),
            "golden_sha256": golden_sha,
            "dataset_sha256": dataset_sha,
            "top_k": args.top_k,
            "variants": variants,
        }
        if args.json_path:
            out = Path(args.json_path)
            out.parent.mkdir(parents=True, exist_ok=True)
            out.write_text(
                json.dumps(payload, ensure_ascii=False, indent=2) + "\n",
                encoding="utf-8",
            )
            print("written", out)
        return 0

    retriever = GTRetriever(**VARIANTS[args.variant]).load()
    result = evaluate(retriever, golden, top_k=args.top_k, golden_path=args.golden)
    result["variant"] = args.variant
    result["variant_overrides"] = VARIANTS[args.variant]
    _print_report(result, show_failures=args.show_failures)
    if args.json_path:
        out = Path(args.json_path)
        out.parent.mkdir(parents=True, exist_ok=True)
        out.write_text(
            json.dumps(result, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
        )
        print("written", out)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
