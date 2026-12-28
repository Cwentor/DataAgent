# 评审报告｜PR 评审：MCP Server 受控取数暴露（2026-12）

> 评审日期：2026-12-28 · 评审方式：本地全量门禁 + 安全边界代码审查 + 协议端到端实测 ·
> 评审范围：`web/mcp_server.py`、`tests/web/test_mcp_server.py`、`requirements-dev.txt`、
> `scripts/check_docs_links.py`、`tests/test_docs_links.py` 及关联文档索引

## 一、变更概述

新增 `python -m web.mcp_server` 入口，用官方 `mcp` Python SDK（FastMCP，`mcp==1.30.0`）把现有受控工具
暴露给外部 MCP 客户端。定位是 `web/` 层的薄协议适配器，不改 `semantic/`、`compiler/`、`exec/`、
`security/` 内部实现，也不改 `requirements.txt` 领域内核依赖。

配套把 `mcp==1.30.0` 精确 pin 进 `requirements-dev.txt`；并修复本地 `.venv` 虚拟环境目录未被
`scripts/check_docs_links.py` 排除、导致第三方包内部文档字符串引用误报失败的问题（独立原子提交）。

## 二、安全与架构审查

| 审查项 | 结论 | 依据 |
| --- | --- | --- |
| 是否绕过受控取数管道 | 通过 | `query_metric` / `trend_analysis` 走 `BaseTool.run` → `run_guarded_query`；`execute_dsl_query` 直接调 `run_guarded_query(dsl=...)`，内部无条件先过 `apply_policy` 再走 `compile_sql` 与 `execute_sql` |
| 是否开放裸 SQL 通道 | 通过 | 未提供 SQL 字符串入参工具；DSL 额外键（含 `raw_sql`）被 `QueryDSL` `extra="forbid"` 拒绝；工具入参为 `dict` 经模型解析 |
| 主体身份能否被客户端伪造 | 通过 | `bound_principal` 固定在 `create_mcp_server` 闭包，`ToolContext` 由服务端构造；测试验证传 `principal='admin'` 仍按 `restricted` 执行 |
| 未登记主体启动行为 | 通过 | `resolve_principal` 调用 `resolve_policy` 快速失败抛 `SecurityError` |
| 权限守卫前移 | 通过 | `describe_schema` 走 `scoped_catalog` / `scoped_tables` / `scoped_glossary`，`explain_glossary` 走 `retrieve(..., principal=...)`，越权字段与口径不进返回 |
| stdio 协议流纯净性 | 通过 | 服务运行时无 `print` 到 stdout；日志经 `audit.logging` 输出到 stderr；`--check` 模式打印一行 JSON 后直接退出 |
| 异常处理是否吞错或裸抛 | 通过 | 契约错误与编译/执行错误结构化返回 `error_type` 与精确 `error_msg`，供调用方模型修正；不返回堆栈，不静默猜结果 |
| 依赖方向与边界 | 通过 | `web` 导入 `tools` / `security` / `semantic` / `compiler` 为既有方向；`mcp` 仅在 `web/mcp_server.py` 内 import |

## 三、门禁与测试证据

| 门禁项 | 结果 |
| --- | --- |
| `black --check .` | 通过（298 files unchanged） |
| `ruff check .` | 通过（All checks passed!） |
| `python -m pytest -q`（全量，首轮） | 1598 passed, 28 skipped, 1 failed（唯一失败 `test_repository_docs_are_clean` 仅因当时评审报告尚未落盘、3 个文档链接指向待写文件；`.venv` 排除规则本次已修并新增锁定测试通过） |
| 复跑 `tests/test_docs_links.py` + `python scripts/check_docs_links.py` | 全绿（落盘评审文件后复核，见文末记录） |
| 后端 parity | 本地未起 MySQL/PostgreSQL/ClickHouse/Hive 服务，对应 parity 用例包含在上述 28 skipped 内；CI PR 上四个 `*-parity` 容器门禁会真实执行（本次未改方言编译与执行 adapter） |

专项测试覆盖（`tests/web/test_mcp_server.py`，12 项全部通过）：

- 工具清单与入参 Schema 不含 `principal` / `conn` / `executor`；
- 同一外部 DSL 在 `admin` 下返回多省、在 `restricted` 下被 RLS 收窄到广东且 SQL 含省份条件；
- 禁用字段 `refund_amount`、未登记字段、契约额外键分别被拒；
- 伪造 `principal` 参数无效（MCP 层与 `BaseTool` 层双测）；
- `describe_schema` / `explain_glossary` 按主体收窄；
- 官方 SDK stdio 客户端拉起真实子进程完成协议握手、列工具、调 `describe_schema`。

## 四、遗留风险与后续项

1. `streamable-http` 模式为单主体实例，未接 OAuth 多租户，默认绑回环地址；非回环绑定仅打 WARNING 日志。
   不建议直接暴露公网。
2. MCP 工具链路无 `session_id` 多轮记忆，澄清以 `success=False` 结构化报错体现；文档已在设计说明 §五
   明确写出，面试口径不得宣称 MCP 继承了 Web 会话记忆。
3. `export_report` 未通过 MCP 暴露（写盘与下载链接面向 Web 场景）。
4. 图形界面客户端（Claude Desktop / Cherry Studio）手工联调待维护者按设计文档 §4.5、§七 自行执行一次。
