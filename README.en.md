<div align="center">
  <img src="docs/assets/logo.svg" width="96" alt="DataAgent Logo"/>

  # DataAgent

  <sub><a href="README.md">中文</a> · <b>English</b></sub>

  Ask your warehouse questions in plain language: the model only emits controlled JSON, SQL is produced by a deterministic compiler, and permissions and metric definitions are injected at compile time.

  <p>
    <img alt="CI" src="https://img.shields.io/github/actions/workflow/status/Cwentor/DataAgent/ci.yml?branch=master&style=flat-square&label=CI"/>
    <img alt="Python" src="https://img.shields.io/badge/Python-3.12-3776AB?style=flat-square&logo=python&logoColor=white"/>
    <img alt="DuckDB" src="https://img.shields.io/badge/DuckDB-local%20warehouse-FFF000?style=flat-square&logo=duckdb&logoColor=black"/>
    <img alt="License" src="https://img.shields.io/badge/License-MIT-green?style=flat-square"/>
  </p>
</div>

---

## What it guards against

Ask a model that writes SQL directly "what was GMV in June 2024" and the failures are rarely syntax. They are usually the ones below — each has a matching mechanism here:

| Common failure | How it is handled |
| --- | --- |
| Inventing columns or tables that do not exist | Logical fields must be registered in `config/semantic.json`; the compiler only accepts whitelisted fields and rejects anything unregistered before SQL generation |
| Every answer using its own metric definition | Metric definitions and their DSL shapes live in `config/semantic.json`; `order_detail` is a detail-wide table, so order count is fixed to `COUNT(DISTINCT order_id)` — `count(*)` double-counts |
| Reading data you are not allowed to see | Visible tables and columns are narrowed per identity before generation, and row-level filters are injected server-side when SQL is generated — not left to the prompt |
| Wrong JOINs and cartesian products inflating the number | JOINs are generated from registered join rules at compile time; a sqlglot audit runs before execution and rejects cartesian products outright |
| Fabricated numbers or answers to the wrong question | Every number in an answer must trace back to the SQL result, or the answer is rewritten or downgraded; 31 golden cases and 12 intent cases run in CI |

## Run it in 30 seconds

No API key required:

```bash
conda create -n dataagent python=3.12 -y && conda activate dataagent
pip install -r requirements-dev.txt
python -m mock.init_duckdb     # idempotently builds the local DuckDB warehouse
python -m web.server 8000
```

Open <http://127.0.0.1:8000> and log in as `admin / admin123` (`analyst` and `bob` are restricted demo accounts, see [Security model](docs/guides/security.md)).

With no `LLM_API_KEY`, the Agent falls back to a rule-based path (no model calls): common questions are answered, and those it cannot handle are refused explicitly. To exercise the LLM path for free, start the local mock endpoint with `python tools/mock_llm_server.py 8765` and point `LLM_BASE_URL` at `http://127.0.0.1:8765/v1`. For a real model, copy `.env.example` to `.env` and fill in `LLM_API_KEY` / `LLM_BASE_URL` / `LLM_MODEL`. See [Quick start](docs/guides/quickstart.md).

## A real example

Case Q01 in `eval/golden_dataset.json`: "What was total paid GMV in June 2024?" The model only fills in this DSL (excerpt, unrelated fields omitted):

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

The compiler emits (this is Q01's expected SQL):

```sql
SELECT SUM(f.split_total_amount) AS "gmv"
FROM order_detail f
WHERE f.order_status = '1002'
  AND f.order_time >= TIMESTAMP '2024-06-01 00:00:00'
  AND f.order_time < TIMESTAMP '2024-07-01 00:00:00'
```

## Two trade-offs worth digging into

**Why not let the model write SQL and validate it afterwards.** Read-only checks and permission checks catch destructive statements, but not wrong metric definitions, JOINs against the wrong table, or a missing row-level filter. So the model's output is narrowed to an enum-bounded JSON contract (Pydantic `extra="forbid"`; fields, operators and aggregations must come from a whitelist), and SQL is produced only by `compiler/`. Permissions, join rules and dialect handling all happen at compile time; adding a backend means one renderer under `compiler/dialect/` plus two adapter registrations. The cost is bounded expressiveness: questions beyond the DSL first go through `core/retrieval/sql_lift.py` to be transpiled back into the DSL; what cannot be lifted runs as an exploration query on a restricted view after human approval, rather than raw SQL.

**What happens when the model gets it wrong or compilation fails.** Errors from the compiler and execution layer are fed back verbatim so the model can rewrite the DSL, with a bounded retry budget (`SQL_SELF_HEAL_MAX_RETRIES`, default 3). When the orchestrator replans, a summary of the last failure (`error_context`) is injected into the next plan — no retries without information. When transpiling fails, the missing fields or capabilities are returned as an explicit list (at most 2 more attempts). If ambiguity remains after clarification, the answer carries its `assumptions` instead of silently guessing; refusal with a stated reason is the last resort.

More detail in [Architecture & design](docs/guides/architecture.md) and [Feature overview](docs/guides/features.en.md).

## Boundaries

- Read-only: it never writes to or alters the warehouse, and SQL produced by the model is never executed directly.
- Only verified against the bundled Gmall e-commerce mock warehouse. Another business domain means editing `config/semantic.json` (fields, metrics, enums); this is not a turnkey BI product.
- Local single-machine use by default. Before exposing it, replace `AUTH_JWT_SECRET`, set `AUTH_STRICT=1`, and configure `AUTH_SESSION_DB` for multiple workers — see the production notes in [Configuration](docs/guides/configuration.md).
- With no key, the rule-based fallback covers common questions; rarer phrasings are refused rather than guessed.
- DuckDB is the default execution backend; MySQL / PostgreSQL / ClickHouse / Hive need your own instances and each has a service-level CI gate on real containers.

| `DB_BACKEND` | Build the warehouse | Parity regression |
| --- | --- | --- |
| `duckdb` (default) | `python -m mock.init_duckdb` | — |
| `mysql` | `python -m mock.init_mysql` | `tests/test_dual_backend_parity.py` |
| `postgres` | `python -m mock.init_postgres` | `tests/test_pg_backend_parity.py` |
| `clickhouse` | `python -m mock.init_clickhouse` | `tests/test_clickhouse_backend_parity.py` |
| `hive` | `python -m mock.init_hive` | `tests/test_hive_backend_parity.py` |

Connection strings, CI images and other settings live in `.env.example` and [Configuration](docs/guides/configuration.md).

## Evaluation and CI

```bash
python -m pytest -q
python -m eval.eval_runner                  # oracle: compiler and results only, no model
python -m eval.eval_runner --pipeline agent # end to end; rule-based fallback without a key
python -m eval.intent_eval                  # 12 intent-routing cases
```

CI (`.github/workflows/ci.yml`) runs black / ruff / docs link check, the full pytest suite, the three evaluations, and golden parity gates on real MySQL / PostgreSQL / ClickHouse / Hive containers. Details in [Quality assurance](docs/guides/quality.md).

## Documentation

[Quick start](docs/guides/quickstart.md) · [Architecture & design](docs/guides/architecture.md) · [Feature overview](docs/guides/features.en.md) · [Configuration](docs/guides/configuration.md) · [Web UI & API](docs/guides/api.md) · [Security model](docs/guides/security.md) · [Quality assurance](docs/guides/quality.md) · [Tech stack](docs/guides/tech-stack.md) · [Roadmap](docs/guides/roadmap.md) · [Interactive architecture diagram](https://cwentor.github.io/DataAgent/) · [Docs index](docs/README.md) · [Engineering conventions](AGENTS.md)

## Contributing

Issues and pull requests are welcome. Keep both language versions in sync ([README.md](README.md) / [README.en.md](README.en.md)), and file new docs under the five-category taxonomy in [docs/README.md](docs/README.md), registering them in the phase index. Make sure these pass before committing:

```bash
black --check .
ruff check .
python scripts/check_docs_links.py
python -m pytest -q
```

## License

[MIT](./LICENSE) © 2026 DataAgent contributors
