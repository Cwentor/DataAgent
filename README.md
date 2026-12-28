<div align="center">
  <img src="docs/assets/logo.svg" width="96" alt="DataAgent Logo"/>

  # DataAgent

  <sub><b>中文</b> · <a href="README.en.md">English</a></sub>

  用自然语言问数：模型只输出受控 JSON，SQL 由确定性编译器生成，权限和指标口径在编译期注入。

  <p>
    <img alt="CI" src="https://img.shields.io/github/actions/workflow/status/Cwentor/DataAgent/ci.yml?branch=master&style=flat-square&label=CI"/>
    <img alt="Python" src="https://img.shields.io/badge/Python-3.12-3776AB?style=flat-square&logo=python&logoColor=white"/>
    <img alt="DuckDB" src="https://img.shields.io/badge/DuckDB-local%20warehouse-FFF000?style=flat-square&logo=duckdb&logoColor=black"/>
    <img alt="License" src="https://img.shields.io/badge/License-MIT-green?style=flat-square"/>
  </p>
</div>

---

## 它拦什么

拿「2024 年 6 月 GMV 多少」问一个直接写 SQL 的模型，翻车点通常不是语法，而是下面几条。这里每条都有对应的处理：

| 常见问题 | 这里怎么处理 |
| --- | --- |
| 编造不存在的字段或表 | 逻辑字段必须登记在 `config/semantic.json`，编译器只认白名单里的字段，未登记的在生成 SQL 前就被拒绝 |
| 口径各问各的 | 指标定义和 DSL 形状统一登记在 `config/semantic.json`；`order_detail` 是明细宽表，订单数固定用 `COUNT(DISTINCT order_id)`，`count(*)` 会重复计数 |
| 越权看数 | 生成前按身份收窄可见的表和字段，生成 SQL 时服务端强制注入行级过滤，不靠提示词约束 |
| JOIN 写错、笛卡尔积把金额放大 | 编译期按登记的连表规则生成 JOIN；执行前再用 sqlglot 审计，笛卡尔积直接拒绝 |
| 数字编造、答非所问 | 回答里的数字要能溯源到 SQL 结果，对不上就重写或降级；31 条固定评测 + 12 条意图评测随 CI 跑 |

## 30 秒跑起来

不需要任何 API Key：

```bash
conda create -n dataagent python=3.12 -y && conda activate dataagent
pip install -r requirements-dev.txt
python -m mock.init_duckdb     # 幂等生成本地 DuckDB 数仓
python -m web.server 8000
```

打开 <http://127.0.0.1:8000>，用 `admin / admin123` 登录（`analyst`、`bob` 两个受限账号见[安全模型](docs/guides/security.md)）。

没配 `LLM_API_KEY` 时，Agent 自动改走规则兜底（不调用模型），常见问数能答，答不了的会明说。想看模型链路又不想花钱：`python tools/mock_llm_server.py 8765` 起本地模拟端点，再把 `LLM_BASE_URL` 指到 `http://127.0.0.1:8765/v1`。接真模型就复制 `.env.example` 为 `.env`，填 `LLM_API_KEY` / `LLM_BASE_URL` / `LLM_MODEL`。详见[快速开始](docs/guides/quickstart.md)。

## 一个真实例子

`eval/golden_dataset.json` 的 Q01：问「2024 年 6 月已支付订单的总销售额(GMV)是多少？」。模型只填这份 DSL（节选，省略无关字段）：

```json
{
  "metrics": [{"kind": "aggregate", "field": "split_total_amount", "agg": "sum", "alias": "gmv"}],
  "time_filter": {
    "granularity": "day", "range_type": "absolute",
    "absolute": {"start": "2024-06-01", "end": "2024-07-01"}
  },
  "filters": [{"field": "order_status", "operator": "eq", "value": "1002"}]
}
```

编译器产出（即 Q01 的期望 SQL）：

```sql
SELECT SUM(f.split_total_amount) AS "gmv"
FROM order_detail f
WHERE f.order_status = '1002'
  AND f.order_time >= TIMESTAMP '2024-06-01 00:00:00'
  AND f.order_time < TIMESTAMP '2024-07-01 00:00:00'
```

## 两个可以深聊的取舍

**为什么不让模型直接写 SQL，再拿校验去卡。** 只读检查和权限校验能拦住破坏性语句，但拦不住口径写错、JOIN 连错表、行级过滤漏带。所以模型输出被收窄成一份枚举受限的 JSON（Pydantic `extra="forbid"`，字段、操作符、聚合只能从白名单里选），SQL 只由 `compiler/` 生成，权限、连表规则和方言都在编译期处理；新增后端只加一个 `compiler/dialect/` 渲染器和两行 adapter 登记。代价是 DSL 能表达的东西有限：超出这个范围的问法，先由 `core/retrieval/sql_lift.py` 尝试转译回 DSL；转不回来的，经人工审批后在受限视图上执行探索查询，而不是放开裸 SQL。

**模型写错或编译失败之后怎么收场。** 编译器和执行层报出的错原样喂回模型改 DSL，重试有上限（`SQL_SELF_HEAL_MAX_RETRIES`，默认 3）；编排链路重规划时把最近一次失败摘要（`error_context`）注入下一次规划，不做无信息重试。转译失败时，把缺的字段或能力列成清单喂回去（≤2 次）。多轮澄清后仍有歧义，不静默猜口径，带 `assumptions` 作答；确实答不了才拒答并说明原因。

更多机制见[架构与设计](docs/guides/architecture.md)与[特性总览](docs/guides/features.md)。

## 边界

- 只读：不写库、不改数据；模型产出的 SQL 永远不会直接执行。
- 只在仓库自带的 Gmall 电商 mock 数仓上验证过。换业务域要改 `config/semantic.json`（字段、指标、枚举值），不是开箱即用的通用 BI。
- 默认单机本地运行。要对外提供服务，先换 `AUTH_JWT_SECRET`、设 `AUTH_STRICT=1`，多 worker 时配 `AUTH_SESSION_DB`，详见[环境配置](docs/guides/configuration.md)的生产注意事项。
- 没配 Key 时走的规则兜底只覆盖常见问法，冷门问法会拒答，不会编。
- 默认执行后端是 DuckDB；MySQL / PostgreSQL / ClickHouse / Hive 需要自备实例，各有真实容器上的服务级 CI 门禁。

| `DB_BACKEND` | 建仓 | 一致性回归 |
| --- | --- | --- |
| `duckdb`（默认） | `python -m mock.init_duckdb` | — |
| `mysql` | `python -m mock.init_mysql` | `tests/test_dual_backend_parity.py` |
| `postgres` | `python -m mock.init_postgres` | `tests/test_pg_backend_parity.py` |
| `clickhouse` | `python -m mock.init_clickhouse` | `tests/test_clickhouse_backend_parity.py` |
| `hive` | `python -m mock.init_hive` | `tests/test_hive_backend_parity.py` |

连接串、CI 镜像等配置见 `.env.example` 与[环境配置](docs/guides/configuration.md)。

## 评测与 CI

```bash
python -m pytest -q
python -m eval.eval_runner                  # oracle：只测编译器和结果，不经过模型
python -m eval.eval_runner --pipeline agent # 端到端；无 Key 时走规则兜底
python -m eval.intent_eval                  # 12 条意图路由用例
```

CI（`.github/workflows/ci.yml`）跑 black / ruff / 文档链接检查、全量 pytest、三套评测，以及 MySQL / PostgreSQL / ClickHouse / Hive 四个真实容器上的 golden 一致性门禁。细节见[质量保障](docs/guides/quality.md)。

## 文档

[快速开始](docs/guides/quickstart.md) · [架构与设计](docs/guides/architecture.md) · [特性总览](docs/guides/features.md)（[EN](docs/guides/features.en.md)） · [环境配置](docs/guides/configuration.md) · [Web UI 与 API](docs/guides/api.md) · [安全模型](docs/guides/security.md) · [质量保障](docs/guides/quality.md) · [技术栈选型](docs/guides/tech-stack.md) · [演进里程碑](docs/guides/roadmap.md) · [交互式架构图](https://cwentor.github.io/DataAgent/) · [文档索引](docs/README.md) · [工程约定](AGENTS.md)

## 贡献

欢迎 Issue 和 PR。改文档时中英双版同步（[README.md](README.md) / [README.en.md](README.en.md)），新增文档按 [docs/README.md](docs/README.md) 的五类归档并登记期次索引。提交前确保：

```bash
black --check .
ruff check .
python scripts/check_docs_links.py
python -m pytest -q
```

## License

[MIT](./LICENSE) © 2026 DataAgent contributors
