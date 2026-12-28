"""MCP Server：把受控问数能力暴露给外部 MCP 客户端的薄协议适配层。

运行入口（默认 stdio，供 Claude Desktop / Cursor 作为本地子进程拉起）：
    python -m web.mcp_server
    python -m web.mcp_server --principal analyst
    python -m web.mcp_server --transport streamable-http --port 8001

安全红线：
1. 主体身份由服务端启动配置绑定（--principal / MCP_PRINCIPAL / AUTH_DEFAULT_PRINCIPAL），
   不接受 MCP 工具入参传入 principal / conn / executor（ToolContext 由本层构造）；
2. 所有取数只走既有受控管道：内置工具经 ``BaseTool.run``（args_schema extra="forbid"），
   外部传入的 DSL 经 ``QueryDSL.model_validate`` 后走 ``run_guarded_query``，
   强制 ``apply_policy``（表/列/行级 RLS）+ ``compile_sql`` + ``execute_sql`` 执行护栏；
3. 不暴露裸 SQL 执行工具，也不暴露 ``export_report``（其下载链接面向 Web 文件导出场景）。
"""

from __future__ import annotations

import argparse
import asyncio
import json
import os
import uuid
from typing import Any

from mcp.server.fastmcp import FastMCP
from pydantic import ValidationError

from agent.glossary import scoped_glossary
from audit.logging import get_logger
from config import settings
from present.explain import explain
from security.scope import resolve_policy, scoped_catalog, scoped_tables
from semantic.dsl_schema import QueryDSL
from tools.base import BaseTool, ToolContext
from tools.builtins._query_core import run_guarded_query
from tools.builtins.explain_glossary_tool import explain_glossary_tool
from tools.builtins.query_metric_tool import query_metric_tool
from tools.builtins.trend_analysis_tool import trend_analysis_tool

logger = get_logger("web.mcp_server")

DEFAULT_HTTP_PORT = 8001

__all__ = ["DEFAULT_HTTP_PORT", "create_mcp_server", "main", "resolve_principal"]


def resolve_principal(principal: str | None = None) -> str:
    """解析并校验数据权限主体；未登记主体立即抛 SecurityError（启动快速失败）。"""
    resolved = principal or os.environ.get("MCP_PRINCIPAL") or settings.AUTH_DEFAULT_PRINCIPAL
    resolve_policy(resolved)
    return resolved


def create_mcp_server(
    principal: str | None = None,
    *,
    host: str = "127.0.0.1",
    port: int = DEFAULT_HTTP_PORT,
    conn: Any = None,
) -> FastMCP:
    """构建绑定固定主体的 FastMCP 服务实例（conn 仅供测试注入只读连接）。

    主体在本工厂函数闭包内固定：后续所有工具调用共用该 principal，
    MCP 调用方无法通过工具参数更改身份或连接。
    """
    bound_principal = resolve_principal(principal)
    server = FastMCP(
        "dataagent",
        instructions=(
            "DataAgent 受控问数服务：只执行受控 DSL 查询，不提供裸 SQL 执行。"
            "行级权限与禁用列按服务端绑定主体强制注入；建议先用 describe_schema "
            "查看当前主体可见字段与指标口径，再构造 DSL 调用 execute_dsl_query。"
        ),
        host=host,
        port=port,
    )

    def _ctx() -> ToolContext:
        return ToolContext(
            conn=conn,
            principal=bound_principal,
            request_id=uuid.uuid4().hex,
        )

    def _run_builtin(tool: BaseTool, args: dict[str, Any]) -> dict[str, Any]:
        result = tool.run(args, _ctx())
        logger.info(
            "mcp_tool_call",
            extra={
                "event": "mcp_tool_call",
                "tool": tool.name,
                "principal": bound_principal,
                "success": result.success,
                "duration_ms": result.duration_ms,
            },
        )
        return result.to_dict()

    @server.tool(
        name="query_metric",
        description=query_metric_tool.description,
        structured_output=False,
    )
    def _query_metric(query: str) -> dict[str, Any]:
        """自然语言查指标（点查 / 汇总 / 分布 / 排行），返回 DSL、SQL 与结果集。"""
        return _run_builtin(query_metric_tool, {"query": query})

    @server.tool(
        name="trend_analysis",
        description=trend_analysis_tool.description,
        structured_output=False,
    )
    def _trend_analysis(
        query: str,
        granularity: str | None = None,
        comparison: str | None = None,
        fill_gaps: bool = False,
    ) -> dict[str, Any]:
        """趋势与周期对比查询（granularity: day/week/month；comparison: yoy/mom）。"""
        args: dict[str, Any] = {"query": query, "fill_gaps": fill_gaps}
        if granularity is not None:
            args["granularity"] = granularity
        if comparison is not None:
            args["comparison"] = comparison
        return _run_builtin(trend_analysis_tool, args)

    @server.tool(
        name="execute_dsl_query",
        description=(
            "执行一份外部模型构造的查询 DSL(JSON)：先过 Pydantic 严格契约校验（extra=forbid），"
            "再强制注入当前主体 RLS / 禁用列策略，最后确定性编译 SQL 并过执行护栏。"
            "入参字段须先用 describe_schema 查询；报错原因原样返回，可修正 DSL 后重试。"
        ),
        structured_output=False,
    )
    def _execute_dsl_query(dsl: dict[str, Any], question: str = "") -> dict[str, Any]:
        try:
            parsed_dsl = QueryDSL.model_validate(dsl)
        except ValidationError as exc:
            logger.warning("mcp_dsl_rejected stage=contract principal=%s", bound_principal)
            return {
                "success": False,
                "data": None,
                "error_msg": f"DSL 契约校验失败: {exc}",
                "meta": {"error_type": "ContractValidationError"},
            }
        try:
            result = run_guarded_query(
                question or "MCP 外部 DSL 查询",
                principal=bound_principal,
                conn=conn,
                dsl=parsed_dsl,
            )
        except Exception as exc:
            # 与 BaseTool.run 同一策略：结构化返回精确报错供调用方模型修正，不裸抛堆栈、不吞错
            logger.error(
                "mcp_dsl_rejected stage=exec principal=%s error=%s: %s",
                bound_principal,
                type(exc).__name__,
                exc,
            )
            return {
                "success": False,
                "data": None,
                "error_msg": f"{type(exc).__name__}: {exc}",
                "meta": {"error_type": type(exc).__name__},
            }
        return {
            "success": True,
            "data": {
                "columns": result.columns,
                "rows": result.rows,
                "row_count": len(result.rows),
                "dsl": result.dsl.model_dump(mode="json"),
                "sql": result.sql,
                "explanation": explain(result.dsl),
                "scan_rows": result.scan_rows,
                "rewrites": result.rewrites,
                "qa_findings": result.qa_findings,
            },
            "duration_ms": result.duration_ms,
        }

    @server.tool(
        name="explain_glossary",
        description=explain_glossary_tool.description,
        structured_output=False,
    )
    def _explain_glossary(query: str, top_k: int = 3) -> dict[str, Any]:
        """按当前主体权限检索指标口径（只检索口径词典，不执行 SQL）。"""
        return _run_builtin(explain_glossary_tool, {"query": query, "top_k": top_k})

    @server.tool(
        name="describe_schema",
        description=(
            "返回当前主体可见的表、逻辑字段（名称/中文标签/类型/别名）与指标口径摘要，"
            "供外部模型在调用 execute_dsl_query 前对齐字段名，不执行任何 SQL。"
        ),
        structured_output=False,
    )
    def _describe_schema() -> dict[str, Any]:
        catalog_view = scoped_catalog(bound_principal)
        fields = [
            {
                "name": name,
                "table": meta.table,
                "dtype": meta.dtype,
                "label": meta.label,
                "aliases": list(meta.aliases),
            }
            for name, meta in sorted(catalog_view.items())
        ]
        metrics = [
            {
                "key": doc.key,
                "title": doc.title,
                "formula": doc.formula,
                "fields": list(doc.fields),
            }
            for doc in scoped_glossary(bound_principal)
        ]
        return {
            "success": True,
            "principal": bound_principal,
            "tables": sorted(scoped_tables(bound_principal)),
            "fields": fields,
            "metrics": metrics,
        }

    return server


def main(argv: list[str] | None = None) -> None:
    """CLI 入口：默认 stdio（stdout 只走 MCP 协议帧，禁止 print 普通文本污染协议）。"""
    parser = argparse.ArgumentParser(description="DataAgent MCP Server（受控取数暴露）")
    parser.add_argument(
        "--principal",
        default=None,
        help="数据权限主体（缺省读 MCP_PRINCIPAL，再回退 AUTH_DEFAULT_PRINCIPAL）",
    )
    parser.add_argument(
        "--transport",
        choices=["stdio", "streamable-http"],
        default="stdio",
        help="传输方式：默认 stdio（本地客户端子进程模式）",
    )
    parser.add_argument("--host", default="127.0.0.1", help="HTTP 模式监听地址")
    parser.add_argument("--port", type=int, default=DEFAULT_HTTP_PORT, help="HTTP 模式监听端口")
    parser.add_argument(
        "--check",
        action="store_true",
        help="只做启动自检（校验主体与工具注册）后退出，不启动服务",
    )
    args = parser.parse_args(argv)

    bound_principal = resolve_principal(args.principal)
    server = create_mcp_server(bound_principal, host=args.host, port=args.port)
    if args.check:
        tools = asyncio.run(server.list_tools())
        print(
            json.dumps(
                {
                    "ok": True,
                    "principal": bound_principal,
                    "tools": [t.name for t in tools],
                },
                ensure_ascii=False,
            )
        )
        return

    if args.transport == "stdio":
        server.run(transport="stdio")
        return

    if args.host not in ("127.0.0.1", "localhost", "::1"):
        logger.warning(
            "MCP HTTP 模式暴露非回环地址（当前按单一主体 %s 提供服务，未启用 OAuth 多租户）",
            bound_principal,
        )
    server.run(transport="streamable-http")


if __name__ == "__main__":
    main()
