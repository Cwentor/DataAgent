# AGENTS.md

本文件面向 AI 编码代理（Cursor、Windsurf、Trae、Claude Code 等）与协作者，只收录
**对全项目生效的约束**：不可违反的红线、必须走的流程、唯一的权威入口。

单个后端、单个模块的踩坑与实现取舍**不进本文件**，见文末「延伸阅读」的对应设计文档。

---

## 一、交互与沟通

- **语言**：除代码、变量名、SQL 关键字、终端命令、commit 类型词与原始错误堆栈外，所有
  思考过程、方案说明、终端反馈、代码审阅**一律使用简体中文**。即使提问或粘贴的报错全为
  英文，分析与回复仍用中文；禁止 "Now let me…" 这类英文过渡句。
- **术语**：核心概念首提双语（如「行级安全控制 (Row-Level Security, RLS)」）；代码实体
  不得拼音化或意译（`moving_avg`、`catalog`、`fill_gaps` 保持原样）。
- **注释**：新增或修改的 Python docstring 与行内注释用简体中文，专有名词保留英文。
- **提交信息**：`feat / fix / docs` 等类型词保留英文，其余描述用简体中文。

## 二、红线（任何情况不得违反）

1. **LLM 产出的 SQL 永不直接执行**：必须经提升闸门（`core/retrieval/sql_lift.py`）转译为
   DSL 契约、由确定性编译器重新生成；或经探索层审批门（第四类 interrupt）后在按 principal
   生成的安全视图上受治理执行（`core/retrieval/exploration.py`——表名重写 + 三护栏 +
   PII 脱敏）。一切执行只发生在治理管道内。
2. **未登记字段不得引入**：新增逻辑字段必须登记 `semantic/catalog.py` 的 `COLUMNS`
   白名单，否则编译器拒绝；DSL 模型一律 `extra="forbid"`，Agent 只能产出契约内字段。
3. **业务事实单一来源**：`config/semantic.json` 是唯一静态业务事实源（字段 / 别名 / 指标
   口径 / 连接规则 / 支付口径 / 枚举标签 / 大区映射等），`semantic/catalog.py` 为 import 时
   直读，缺必要节快速失败。**严禁**在 heuristic / nodes / glossary / prompts / labels 里新增
   业务映射；问法层触发词统一放 `agent/lexicon.py`。改 json 后跑
   `python -m semantic.catalog_loader` 校验。
4. **后端差异不得上浮到语义层**：`semantic/catalog_loader` 禁止出现 `if backend == ...`；
   物理列一律经 `EngineAdapter.physical_columns()` 读取，物理类型归一统一走
   `exec/engine/type_map.map_dtype`——**未知类型 fail-closed 抛错，严禁静默降级为 `str`**
   （降级会让字面量转义走错分支）。库名 / schema 名一律由各 adapter 以驱动原生参数绑定注入，
   **禁止字符串拼接**。新增后端只登记 adapter 与类型清单；非 duckdb 后端读不到物理元数据
   必须报错，不得回退内置默认目录（duckdb 保留离线回退）。
5. **沙箱封死取数通道**：`connect / database` 调用永久封死，取数权只在执行层。
6. **依赖方向**：orchestrator → retrieval / sandbox / skills / agent；
   retrieval 不依赖 orchestrator；sandbox 不感知业务语义；
   skills 只依赖 numpy / pandas + 标准库。

## 三、开工流程（强制）

### 3.1 先同步远端快照

- 开始任务前（尤其读代码、判断是否已合并、动手修改之前）先 `git fetch --all --prune`，
  再用 `git status -sb` 与 `git rev-list --left-right --count origin/<branch>...<branch>` 核对。
- 落后（`behind > 0`）必须先 `git pull --rebase origin <branch>`，工作区干净后再动手。
- **禁止依据未 fetch 的陈旧引用判断「是否已合并 / 是否最新」**：曾因此把已合并进 master 的
  #35、#36（3772 行）误判为未合并。
- 判断分支是否真合并，以 `git diff --stat master <branch>` 为空为准，**不以** PR 的 merged
  标记或 `git branch --merged` 为唯一依据（squash merge 后 SHA 不同，`--merged` 判不出来）。

### 3.2 先开分支

- 任何会改变受版本管理文件的操作（代码、文档、配置、脚本、CI 定义），**动手编辑之前**必须
  先 `git switch -c <type>/<topic>`，`type` 取 `feat | fix | docs | refactor | chore`。
- **禁止「先在 master 上改或提交、事后再补分支」**：该顺序需额外
  `git branch -f master origin/master` 归位，误用 `git reset --hard` 会丢未提交改动；且
  master 受 ruleset 强制，落在 master 上的提交无法交付。
- 一个分支只承载一个功能 / 修复，改完即 push 并开 PR。
- 例外：只读操作（读代码、跑测试、查日志与 CI）与 `.workbuddy/` 下 gitignore 的本地记忆文件。

### 3.3 交付分级（按风险，不按改动行数）

判据只有两条——**可逆性**与**影响面**。改 300 行文档风险趋零；改 1 行熔断阈值可能是事故。

编号统一用 `T`，**禁用 `L0/L1/L2` 表述**：`L1-L4` 已被 `core/orchestrator/autonomy.py` 的
自主性分级占用，`L1/L2/L3` 又被三层同心圆取数架构占用，再借 `L` 作交付等级会一词三义。

| 级别 | 触发条件 | 验证强度 |
|------|---------|---------|
| **T0 轻交付** | 仅 `docs/`、`*.md`、注释、示例文本、`.gitignore`；不碰 `semantic/ compiler/ exec/ security/ auth/ core/ agent/ web/`；不改依赖版本 | 本地 `black --check . && ruff check . && python scripts/check_docs_links.py` |
| **T1 自合** | 局部代码：单模块内改动、补测试、行为等价的纯重构 | 受影响的 pytest 子集 + `black --check .` + `ruff check .` |
| **T2 评审** | `semantic/catalog.py` 与 DSL 契约、`exec/` 护栏（限流 / 熔断 / LIMIT / 超时）、`security/`（RLS / 禁列 / 视图）、`auth/`、`.github/workflows/`、`requirements*.txt`、`mock/` DDL 与种子 | 全量 `pytest` + 受影响后端 `*-parity` + 评审落 `docs/reviews/` |

- **三级都必须经 PR**：本仓库没有直推通道。master 由 ruleset `protect-master` 强制——
  禁删分支、禁 force push、必须经 PR 合并，且 `bypass_actors` 为空（admin 亦无法直推）；
  `required_approving_review_count = 0`、无 required status checks，故
  `gh pr merge --squash --delete-branch` 即可即时自合；`allow_auto_merge = false`，
  `--auto` 不可用。**分级描述的是验证强度，不是「要不要开 PR」。**
- **判定存疑一律就高**：拿不准 T1 还是 T2，按 T2 走。

### 3.4 原子提交

- 一次 commit 只承载一个功能 / 修复，禁止半成品，禁止跨功能混杂。
- 改动会影响其他功能时（含某个依赖包的升级），先逐一检查并测试**所有受影响的模块**，
  确认无误再提交。
- 提交前自查 `git diff --stat` 只覆盖本功能；受影响的调用方与测试已同步更新。

## 四、项目定位与架构约束

**DataAgent** 是规格驱动（Spec-Driven）的企业级 Data Agent：
自然语言 → 结构化 DSL(JSON) → 确定性 SQL 编译器 → 执行引擎。

- **架构铁律**：LLM 仅产出强契约受控 JSON（DSL），严禁直接生成裸 SQL——从根源杜绝幻觉、
  越权与 SQL 注入。
- **自愈闭环**：执行层报错与编译精确异常可反哺 LLM 重写 DSL（受控重试，
  `SQL_SELF_HEAL_MAX_RETRIES` 至少 1 次）；确定性兜底模式透传原始报错，**严禁隐式吞错**。
- **重规划**：编排失败回 plan 时必须注入 `error_context`（最近失败摘要），严禁让 LLM 盲重试。
- **能力边界** = 治理管道边界（只读 + RLS + 敏感数据保护 + 资源上限），不是 DSL 表达力。
- **诚实原则**：不虚构、假设透明（`assumptions` 契约字段随报告头部呈现）；二轮歧义转
  「带假设作答」，拒答是最后手段，严禁静默猜口径。

架构总览、三层同心圆、编排状态机、受控查询防御管线见
[guides/architecture.md](docs/guides/architecture.md)。

### 4.1 契约要点

- DSL 进阶语义：`WindowMetric`（cumsum / moving_avg，需时间维度）、`fill_gaps`（需时间维度
  + 明确窗口，支持 day/week/month/quarter）、分组 `TopN`（ROW_NUMBER 分区过滤）；
  `comparison / top_n / fill_gaps / window` 的互斥组合由编译器显式抛 `CompileError`。
- 执行层护栏（`exec/`）：超时用线程看门狗 + `conn.interrupt()`；扫描行数用
  `EXPLAIN ANALYZE` 预检熔断；LIMIT 对返回行数防御性熔断；执行前审计门（`exec/audit.py`）
  对笛卡尔积 / 只读结构违规 REJECTED（原因可自愈），无界输出仅 WARNING——**勿升级为
  REJECTED**，真实边界由返回行数上限承担。
- 结果断言（`core/retrieval/quality.py`）：执行后、导出前做四类确定性质检（空结果 / NULL 率 /
  非负指标负值 / 聚合维度组合唯一性），随 `ParquetRef.audit` 全链路可见，**不自动否决执行**；
  ratio / window 派生指标不做负值断言。
- 意图路由：兜底准入制——仅诊断 / 基数 / 硬锚定指标三类意图可确定性直答，其余置
  `blocked_reason` 诚实拒答（零 LLM 调用）。L3 意图-DSL 错位守卫依据确定性硬匹配，**不信任
  LLM 回传的意图**；CARDINALITY 守卫只限制聚合与投影目标，不限制过滤条件。Grounding 数值
  溯源重试上限 1 次，仍超阈值必须降级确定性渲染。意图词表以 `FieldMeta.aliases` 为单一事实
  源，**严禁在 `intent.py` 维护字面词表**；指标词表的新增或修改必须同步登记 `semantic.json`
  或内置 `COLUMNS` 并补意图评测用例；新增枚举 / 基数触发词须同步 `intent_golden.json` 锚点。

## 五、运行环境

- conda 环境名 `dataagent`，Python `3.12.x`（`requires-python >= 3.11`）；conda 管运行时、
  pip 装开发依赖（`requirements-dev.txt`）。执行任何命令前确认已激活该环境。

```bash
conda create -n dataagent python=3.12 -y && conda activate dataagent
pip install -r requirements-dev.txt
```

## 六、常用命令

```bash
# 质量门禁（提交前按 3.3 的级别跑）
python -m pytest -q                 # 全量测试
black --check .                     # 格式检查（black . 自动修复）
ruff check .                        # Lint（ruff check --fix . 自动修复）
python scripts/check_docs_links.py  # 文档相对链接完整性（目录迁移/改名后必跑）

# 数仓重建（幂等）
python -m mock.init_duckdb          # DuckDB（默认）
python -m mock.init_mysql           # 需 .env 的 MYSQL_*，库需预先存在
python -m mock.init_postgres        # 需 POSTGRES_*，库需预先存在
python -m mock.init_clickhouse      # 需 CLICKHOUSE_*，库需预先存在
python -m mock.gmall.seed_extract   # 埋点种子重生成（仅种子变更时）

# 评测（oracle / agent 双模式）
python -m eval.eval_runner
python -m eval.eval_runner --pipeline agent

# 后端一致性回归（未配置对应 *_TEST_* 时自动跳过）
python -m pytest tests/test_dual_backend_parity.py -q        # MySQL
python -m pytest tests/test_pg_backend_parity.py -q          # PostgreSQL
python -m pytest tests/test_clickhouse_backend_parity.py -q  # ClickHouse

# 五后端本地矩阵（Docker 起四容器，端口 3307 / 5433 / 8124 / 10001）
docker compose -f docker/docker-compose.backends.yml up -d
python scripts/backend_matrix.py

# 服务与巡检
python -m web.server 8000           # Web UI
python -m risk --date 2025-12-31    # 风险巡检（退出码 0 无红项 / 1 有红项 / 2 失败）
```

## 七、目录结构

```
semantic/     语义目录 + DSL 契约（Single Source of Truth）
compiler/     DSL → SQL 确定性编译器（dialect/ 为方言渲染层）
agent/        NL → DSL Agent（LLM + 启发式兜底 + 意图路由 + 多轮记忆）
exec/         SQL 执行与资源治理（审计门 / 超时取消 / 扫描熔断 / LIMIT 上限 /
              只读连接池 / 结果缓存）+ engine/ 多引擎适配层
core/
  retrieval/       检索门面：DSL 管道 typed Tool、PII 脱敏导出、裸 SQL 守卫、
                   动态 profiling、结果断言
  orchestrator/    图式编排（LangGraph 单引擎）：六节点 + 审批门泛化 +
                   L1-L4 自主性分级 + Subagent fan-out + 反思重规划
  sandbox/         沙箱代码解释器（AST 静态守卫 + 限权 runner + 可插拔后端）
  skills/          归因技能包（熵下钻 / 指标分解树 / DTW / Holt-Winters / Shapley）
eval/         Golden 评测骨架与用例（oracle / agent 双模式）+ 意图路由评测
mock/         确定性 Gmall 电商 mock 数仓（生成器 + 埋点日志解析入仓）
present/      展示层（解释 + 可视化推荐）
risk/         风险巡检与风险报表（确定性零 LLM，CLI：python -m risk）
security/     权限控制（表 / 列 / 行级 RLS + 生成前作用域收窄 + 会话级安全视图）
auth/         统一身份认证（JWT + Session + 登录限流）
audit/        审计快照 + 结构化日志 + 可观测性指标（/api/metrics）
persistence/  可选 SQLite KV 状态外置（Session / 澄清槽位 / 限流共享）
providers/    多模型供应商网关（四协议适配 / API Key 加密存储 / 连通性探测）
config/       全局配置（settings.py + semantic.json + policies.json + providers.json）
tests/        测试（子目录与源码包一一对应；跨层用例与共享 fixture 留在根）
tools/        工具注册中心与内置工具
web/          Web 服务与工作台（FastAPI + service 编排链路 + static 前端）
scripts/      一次性验证入口 + 常驻工具（check_docs_links / backend_matrix /
              scan_precheck_calibration）
docs/         项目文档（分类与总索引见 docs/README.md；logs/ 与根目录
              analytics_sandbox.duckdb 为运行期产物）
```

## 八、确定性要求

- 评测锚点 `AS_OF_DATE = 2025-12-31`（数据域 2021-01-01 ~ 2025-12-31），随机种子 42。
- mock 数仓三原则：种子 42、锚点固定、单 rng 顺序消费——改生成器逻辑须先跑行数 / 指纹
  对照并重固化 golden（`eval/rebuild_golden.py`）。
- **golden 评测一律锚定 DuckDB 方言**，不随后端切换。
- 交易域锚点 `order_detail`，订单数口径 `count_distinct(order_id)`；流量域
  `fact_page_view / fact_action / fact_display / fact_start` 为独立查询域，跨域查询抛
  `CompileError`。

## 九、评审落盘规范

- 任何评审（PR 评审、代码审计、生产就绪度评审、安全评审等）的落盘文件**必须统一输出到
  `docs/reviews/`**，严禁散落在项目根目录或其他目录。
- 命名遵循 `docs/reviews/README.md`：`YYYY-MM-DD-`（ISO）日期前缀 + kebab-case 英文类型
  与主题；首行标题统一为 `# 评审报告｜<评审类型>：<评审主题>（YYYY-MM）`。
- 归档规范与清单详见 [`docs/reviews/README.md`](docs/reviews/README.md)。

## 十、延伸阅读（局部知识的权威出处）

| 主题 | 文档 |
|------|------|
| 架构总览 / 三层同心圆 / 防御管线 | [guides/architecture.md](docs/guides/architecture.md) |
| MySQL 执行后端 | [designs/2026-10-25-mysql-support-design.md](docs/designs/2026-10-25-mysql-support-design.md) |
| PostgreSQL 执行后端 | [designs/2026-10-26-postgres-backend-design.md](docs/designs/2026-10-26-postgres-backend-design.md) |
| ClickHouse 执行后端 | [designs/2026-10-26-clickhouse-backend-design.md](docs/designs/2026-10-26-clickhouse-backend-design.md) |
| Hive 执行后端 | [designs/2026-10-27-hive-backend-design.md](docs/designs/2026-10-27-hive-backend-design.md) |
| Gmall mock 数仓 | [designs/2026-10-06-gmall-mock-reverse-design.md](docs/designs/2026-10-06-gmall-mock-reverse-design.md) |
| 语义去耦（semantic.json 单一事实源） | [designs/2026-10-07-semantic-decoupling-design.md](docs/designs/2026-10-07-semantic-decoupling-design.md) |
| 能力边界（三层同心圆） | [designs/2026-10-02-capability-boundary-expansion-design.md](docs/designs/2026-10-02-capability-boundary-expansion-design.md) |
| 意图路由与诚实兜底 | [designs/2026-09-27-intent-routing-honest-fallback-design.md](docs/designs/2026-09-27-intent-routing-honest-fallback-design.md) |
| 安全模型 | [guides/security.md](docs/guides/security.md) |
| 质量保障 | [guides/quality.md](docs/guides/quality.md) |
| 五后端矩阵实测 | [reviews/2026-10-27-audit-five-backend-docker-matrix.md](docs/reviews/2026-10-27-audit-five-backend-docker-matrix.md) |
