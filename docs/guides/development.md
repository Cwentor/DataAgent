# 开发手册

面向在本仓库做二次开发的贡献者与 AI 编码代理：环境准备、质量门禁、测试与评测、多后端验证。

部署与使用（安装、建仓、配置 LLM、启动服务）见仓库根 [README.md](../../README.md)
的「部署与使用指南」与 [quickstart.md](quickstart.md)；架构与核心原则见
[architecture.md](architecture.md)。

## 环境准备

开发环境为 conda `dataagent`（Python `3.12.x`，`requires-python >= 3.11`）：conda 管运行时、
pip 装 `requirements-dev.txt`。**执行任何命令前先激活该环境**，否则会命中错误的解释器。

```bash
conda create -n dataagent python=3.12 -y
conda activate dataagent
pip install -r requirements-dev.txt
```

## 质量门禁（提交前必跑）

```bash
python -m pytest -q                 # 全量测试
black --check .                     # 格式检查（black . 自动修复）
ruff check .                        # Lint（ruff check --fix . 自动修复）
python scripts/check_docs_links.py  # 文档相对链接完整性
```

- 仅文档改动时，至少跑 `check_docs_links.py`——`docs/` 五类目录规范要求跨类目互链用相对
  路径，目录迁移或文件改名最容易让链接失效，而 `docs/...` 全路径 grep 覆盖不到。
- 涉及 `semantic/catalog.py` 与 DSL 契约、`exec/` 护栏、`security/`（RLS / 禁列 / 视图）、
  `auth/`、`.github/workflows/`、`requirements*.txt`、`mock/` DDL 与种子的改动，必须跑全量
  `pytest` + 受影响后端的 `*-parity` 回归。

## 测试

```bash
python -m pytest -q                       # 全量
python -m pytest tests/core -q            # 按子目录（与源码包一一对应）
python -m pytest -q -k "keyword"          # 按用例名筛选
```

测试目录与源码包一一对应（`tests/core`、`tests/compiler` 等）；跨层回归用例与共享 fixture
留在 `tests/` 根（`test_remediation_fixes`、`conftest`、`fixture_keys`）。

## 评测

```bash
python -m eval.eval_runner                  # oracle 模式
python -m eval.eval_runner --pipeline agent # agent 模式
```

- `--backend mysql|postgres|clickhouse` 只做连通性冒烟——**golden 锚定 DuckDB 方言**，
  不随引擎切换。
- 改了 mock 生成器逻辑，须先跑行数 / 指纹对照，再重固化 golden（`eval/rebuild_golden.py`）。
- 意图词表新增枚举 / 基数触发词时，须同步 `intent_golden.json` 锚点并补意图评测用例。

## 多后端本地验证

重建各后端数仓（幂等；非默认后端需 `.env` 配置且库已预先存在，配置项见
[configuration.md](configuration.md) 与 README）：

```bash
python -m mock.init_duckdb          # DuckDB（默认）
python -m mock.init_mysql
python -m mock.init_postgres
python -m mock.init_clickhouse
python -m mock.gmall.seed_extract   # 埋点种子重生成（仅种子变更时）
```

后端一致性回归（未配置对应 `*_TEST_*` 时自动跳过）：

```bash
python -m pytest tests/test_dual_backend_parity.py -q        # MySQL
python -m pytest tests/test_pg_backend_parity.py -q          # PostgreSQL
python -m pytest tests/test_clickhouse_backend_parity.py -q  # ClickHouse
```

五后端本地矩阵（Docker 起 mysql / postgres / clickhouse / hive 四容器，端口偏移
3307 / 5433 / 8124 / 10001，说明见 `docker/README.md`）：

```bash
docker compose -f docker/docker-compose.backends.yml up -d
python scripts/backend_matrix.py
```

实测结论见
[reviews/2026-10-27-audit-five-backend-docker-matrix.md](../reviews/2026-10-27-audit-five-backend-docker-matrix.md)。

## 服务与巡检

```bash
python -m web.server 8000           # Web UI（默认 8000）
python -m risk --date 2025-12-31    # 风险巡检（退出码 0 无红项 / 1 有红项 / 2 执行失败）
```

## 其他脚本

`scripts/` 下除质量门禁外均为一次性验证入口：生产验证（P0-1 端到端 / 渗透用例 / Top10 复核）、
`backend_matrix.py` 多后端体检、`scan_precheck_calibration.py` 扫描行预检安全系数校准
（设计见 [../designs/2026-10-27-scan-precheck-two-stage-design.md](../designs/2026-10-27-scan-precheck-two-stage-design.md) §6）。

## 常见问题

- **命令找不到 `black` / `ruff` / `pytest`**：没激活 conda 环境，或环境里没装
  `requirements-dev.txt`。
- **parity 测试整批 skipped**：未配置对应 `MYSQL_TEST_*` / `POSTGRES_TEST_*` /
  `CLICKHOUSE_TEST_*`，属预期行为而非失败。
- **处置告警**：CI 由 push 到 master、PR 与每日夜跑触发，全量约 4 分钟（含四个后端 parity）。
