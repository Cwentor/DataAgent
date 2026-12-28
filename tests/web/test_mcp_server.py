"""MCP Server 薄适配层测试：工具声明、契约与 RLS 强制、身份防伪、stdio 协议端到端。"""

from __future__ import annotations

import asyncio
import json
import os
import sys
from pathlib import Path
from typing import Any

import pytest

from security.errors import SecurityError
from semantic.dsl_schema import QueryDSL
from tools.builtins.query_metric_tool import query_metric_tool
from web.mcp_server import create_mcp_server

ROOT = Path(__file__).resolve().parents[2]
GOLDEN_PATH = ROOT / "eval" / "golden_dataset.json"

EXPECTED_TOOLS = {
    "query_metric",
    "trend_analysis",
    "execute_dsl_query",
    "explain_glossary",
    "describe_schema",
}


def _golden0_dsl_dict() -> dict[str, Any]:
    data = json.loads(GOLDEN_PATH.read_text(encoding="utf-8"))
    return dict(data[0]["dsl"])


def _call(server: Any, name: str, arguments: dict[str, Any] | None = None) -> dict[str, Any]:
    """同步调用 MCP 工具并解析 JSON 返回（避免依赖 pytest-asyncio）。"""

    async def _run() -> Any:
        return await server.call_tool(name, arguments or {})

    raw = asyncio.run(_run())
    if isinstance(raw, dict):
        return raw
    if isinstance(raw, tuple):
        raw = raw[0]
    return json.loads(raw[0].text)


def test_tool_names_and_no_context_in_schema() -> None:
    server = create_mcp_server("admin")
    tools = asyncio.run(server.list_tools())
    assert {t.name for t in tools} == EXPECTED_TOOLS
    for tool in tools:
        props = set((tool.inputSchema.get("properties") or {}).keys())
        assert "principal" not in props
        assert "conn" not in props
        assert "executor" not in props


def test_unknown_principal_rejected_at_startup() -> None:
    with pytest.raises(SecurityError):
        create_mcp_server("not-a-principal")


def test_execute_dsl_query_runs_with_guards(conn: Any) -> None:
    server = create_mcp_server("admin", conn=conn)
    out = _call(server, "execute_dsl_query", {"dsl": _golden0_dsl_dict()})
    assert out["success"] is True, out
    assert "SELECT" in out["data"]["sql"].upper()
    assert out["data"]["columns"]


def test_same_external_dsl_different_principal_rls(conn: Any) -> None:
    """同一外部 DSL：admin 不限省份，restricted 被强制收窄到广东且 SQL 带行级过滤。"""
    dsl = _golden0_dsl_dict()
    dsl["dimensions"] = [{"field": "province"}]

    admin_out = _call(create_mcp_server("admin", conn=conn), "execute_dsl_query", {"dsl": dsl})
    restricted_out = _call(
        create_mcp_server("restricted", conn=conn), "execute_dsl_query", {"dsl": dsl}
    )
    assert admin_out["success"] is True and restricted_out["success"] is True
    admin_rows = admin_out["data"]["rows"]
    restricted_rows = restricted_out["data"]["rows"]
    assert restricted_rows
    assert {row[0] for row in restricted_rows} == {"广东"}
    assert {row[0] for row in admin_rows} - {row[0] for row in restricted_rows}
    assert "province" in restricted_out["data"]["sql"].lower()


def test_external_dsl_forbidden_field_rejected(conn: Any) -> None:
    dsl = _golden0_dsl_dict()
    dsl["metrics"] = [{"kind": "aggregate", "field": "refund_amount", "agg": "sum", "alias": "rf"}]
    out = _call(create_mcp_server("restricted", conn=conn), "execute_dsl_query", {"dsl": dsl})
    assert out["success"] is False
    assert out["error_msg"]


def test_external_dsl_extra_key_rejected_at_contract(conn: Any) -> None:
    dsl = _golden0_dsl_dict()
    dsl["raw_sql"] = "DROP TABLE order_detail"
    out = _call(create_mcp_server("admin", conn=conn), "execute_dsl_query", {"dsl": dsl})
    assert out["success"] is False
    assert out["meta"]["error_type"] == "ContractValidationError"


def test_unregistered_field_rejected_before_exec(conn: Any) -> None:
    # DSL 模型 field 为字符串，字段白名单在编译期守门（fail-closed）兜底
    dsl = _golden0_dsl_dict()
    dsl["metrics"] = [
        {"kind": "aggregate", "field": "unregistered_col", "agg": "sum", "alias": "x"}
    ]
    out = _call(create_mcp_server("admin", conn=conn), "execute_dsl_query", {"dsl": dsl})
    assert out["success"] is False
    assert "unregistered_col" in (out["error_msg"] or "")


def test_caller_cannot_spoof_principal_via_args(conn: Any, monkeypatch: Any) -> None:
    seen_principals: list[str | None] = []
    dsl = QueryDSL.model_validate(_golden0_dsl_dict())

    def _fake_pipeline(query: str, principal: str | None = None) -> tuple[QueryDSL, bool]:
        seen_principals.append(principal)
        return dsl, False

    monkeypatch.setattr("tools.builtins._query_core.run_pipeline_with_status", _fake_pipeline)
    server = create_mcp_server("restricted", conn=conn)
    # MCP 层：即使调用方塞入 principal='admin'，wrapper 只取声明字段且闭包绑定 restricted
    out = _call(server, "query_metric", {"query": "GMV", "principal": "admin"})
    assert out["success"] is True
    assert seen_principals == ["restricted"]
    # BaseTool 层：直接调 run 传未声明参数同样被 args_schema 拦截
    result = query_metric_tool.run({"query": "GMV", "principal": "admin"}, None)
    assert result.success is False
    assert "principal" in (result.error_msg or "")


def test_describe_schema_scoped_by_principal() -> None:
    admin_out = _call(create_mcp_server("admin"), "describe_schema")
    restricted_out = _call(create_mcp_server("restricted"), "describe_schema")
    admin_fields = {f["name"] for f in admin_out["fields"]}
    restricted_fields = {f["name"] for f in restricted_out["fields"]}
    assert "refund_amount" in admin_fields
    assert "refund_amount" not in restricted_fields
    assert "order_refund_info" not in restricted_out["tables"]
    restricted_metric_fields = {fld for m in restricted_out["metrics"] for fld in m["fields"]}
    assert "refund_amount" not in restricted_metric_fields


def test_explain_glossary_scoped() -> None:
    out = _call(
        create_mcp_server("restricted"), "explain_glossary", {"query": "退款率", "top_k": 5}
    )
    if out["success"]:
        keys = [doc["key"] for doc in out["data"]["documents"]]
        assert not any("refund" in k for k in keys)


def test_query_metric_uses_guarded_pipeline(conn: Any, monkeypatch: Any) -> None:
    dsl = QueryDSL.model_validate(_golden0_dsl_dict())
    monkeypatch.setattr(
        "tools.builtins._query_core.run_pipeline_with_status",
        lambda query, principal=None: (dsl, False),
    )
    out = _call(create_mcp_server("admin", conn=conn), "query_metric", {"query": "GMV"})
    assert out["success"] is True
    assert out["data"]["sql"]


def test_stdio_protocol_end_to_end() -> None:
    """真实拉起 `python -m web.mcp_server` 子进程走 stdio 协议握手与调用。"""
    from mcp import ClientSession, StdioServerParameters
    from mcp.client.stdio import stdio_client

    env = dict(os.environ)
    env.pop("LLM_API_KEY", None)

    async def _run() -> None:
        params = StdioServerParameters(
            command=sys.executable,
            args=["-m", "web.mcp_server", "--principal", "restricted"],
            cwd=str(ROOT),
            env=env,
        )
        async with (
            stdio_client(params) as (read_stream, write_stream),
            ClientSession(read_stream, write_stream) as session,
        ):
            await session.initialize()
            tools = await session.list_tools()
            assert {t.name for t in tools.tools} == EXPECTED_TOOLS
            schema_res = await session.call_tool("describe_schema", {})
            payload = json.loads(schema_res.content[0].text)
            field_names = {f["name"] for f in payload["fields"]}
            assert payload["principal"] == "restricted"
            assert "refund_amount" not in field_names

    asyncio.run(asyncio.wait_for(_run(), timeout=60))
