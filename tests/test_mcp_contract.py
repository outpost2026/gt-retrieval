"""MCP contract smoke tests through FastMCP's tool dispatcher."""

import asyncio
import json

from mcp_retrieval.server import mcp

EXPECTED_TOOLS = {
    "gt_search",
    "gt_get_entry",
    "gt_list_rules",
    "gt_stats",
    "gt_reload",
    "gt_update_guide",
    "gt_epistemic_rules",
}


def _call(name, arguments=None):
    async def run():
        result = await mcp.call_tool(name, arguments or {})
        assert len(result) == 1
        return result[0].text

    text = asyncio.run(run())
    return json.loads(text), text


def test_tool_list_is_stable():
    tools = asyncio.run(mcp.list_tools())
    assert {tool.name for tool in tools} == EXPECTED_TOOLS


def test_all_tools_return_json_without_error():
    calls = [
        ("gt_search", {"query": "timeout", "top_k": 3}),
        ("gt_get_entry", {"entry_id": "GT-010"}),
        ("gt_list_rules", {}),
        ("gt_stats", {}),
        ("gt_reload", {}),
        ("gt_update_guide", {}),
        ("gt_epistemic_rules", {}),
    ]
    for name, arguments in calls:
        payload, _ = _call(name, arguments)
        assert isinstance(payload, dict)
        assert "error" not in payload, (name, payload)


def test_default_payload_size_budgets_over_mcp():
    rules, rules_text = _call("gt_list_rules")
    guide, guide_text = _call("gt_update_guide")
    search, _ = _call("gt_search", {"query": "encoding", "server": "mcp-jobs"})
    assert rules["returned"] == 15
    assert rules["has_more"] is True
    assert len(rules_text) < 10000
    assert guide["detail"] == "summary"
    assert len(guide_text) < 6000
    assert search["matched"] is True
    assert all(hit["server"] == "mcp-jobs" for hit in search["results"])
    assert "truncated_fields" in search["results"][0]
