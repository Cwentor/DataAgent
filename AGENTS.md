# AGENTS.md

本文件面向 AI 编码代理（Cursor, Windsurf, Trae, Claude Code 等）与协作者，规定项目的技术栈约束、工程标准、架构铁律与协作流程。

---

## 交互与沟通规范 (Agent Behavior)

- **语言要求**：除代码、变量名、英文错误日志、Commit 规范外，所有思考过程、方案解释、终端反馈和代码审阅**必须一律使用简体中文**。
- **边界划分**：
  - 解释与设计沟通：简体中文。
  - 核心名词首提建议双语：如“行级安全控制 (RLS)”、“语义目录 (Semantic Catalog)”。
  - 代码、测试函数名、英文注释与提交信息：严格使用英文。
- **严禁私自越权**：
  - **LLM 产出的 SQL 永不直接执行**（十九期修订）：必须经提升闸门
    （`core/retrieval/sql_lift.py`）转译为 DSL 契约后由确定性编译器重新生成，
    或经探索层审批门（第四类 interrupt）后在按 principal 生成的安全视图上受
    治理执行（`core/retrieval/exploration.py`——表名重写 + 三护栏 + PII 脱敏）；
    一切执行只发生在治理管道内。
  - 严禁在未更新 `semantic/catalog.py` 的前提下引入未声明字段。
- **开工前置：先同步远端快照（强制）**：
  - 每次开始任务前——尤其是读代码、判断分支是否合并、动手修改之前——必须先执行
    `git fetch --all --prune`，再用 `git status -sb` 与 `git log --oneline -1` 核对
    本地分支相对 `origin/<branch>` 的领先 / 落后状态；
  - 本地分支落后（`behind > 0`）时必须先 `git pull --rebase origin <branch>`，
    确认工作区干净后再动手；
  - **严禁依据未 fetch 的陈旧远端引用判断"是否已合并 / 是否最新"**：本地快照落后
    曾导致已合并进 master 的功能（#35、#36 共 3772 行）被误判为"未合并"，据此得出
    的任何结论都不可信；
  - 判断分支是否真正合并，以 `git diff --stat master <branch>` 是否为空为准，
    不以 GitHub PR 的 merged 标记或 `git branch --merged` 单独作为依据（squash merge
    会让 SHA 不同，`--merged` 判不出来）。
- **开工前置：先开分支（强制）**：
  - 任何会改变受版本管理文件的操作（代码、文档、配置、脚本、CI 定义），**动手编辑之前**
    必须先建分支：`git switch -c <type>/<topic>`，`type` 取 `feat | fix | docs |
    refactor | chore`，`topic` 用 kebab-case 英文。
  - **禁止「先在 master 上改或提交、事后再补分支」**：这种顺序必须额外用
    `git branch -f master origin/master` 把 master 指针归位，而误用 `git reset --hard`
    会把未提交改动一并丢弃；且 master 受 ruleset 强制，落在 master 上的提交无法直接
    交付（见下方「仓库保护现状」）。
  - 分支即交付单元：一次分支只承载一个功能 / 修复，改完即 push 并开 PR，
    不允许多个不相关改动共用一个分支。
  - **例外**：只读操作（阅读代码、跑测试、查日志与 CI 状态）与 `.workbuddy/` 下被
    gitignore 的本地记忆文件，不属于「项目内容改动」，无需建分支。
- **交付分级：按风险分流，而非按改动行数（强制）**：
  - 判据只有两条——**可逆性**与**影响面**。改动行数不是判据：改 300 行文档风险趋近于
    零，改 1 行扫描行数熔断阈值是可逆性极差的事故。
  - 编号统一用 `T`（Tier），**禁用 `L0/L1/L2` 表述**：`L1-L4` 已被
    `core/orchestrator/autonomy.py` 的自主性分级占用，`L1/L2/L3` 又被三层同心圆取数
    架构（`core/retrieval/`）占用，再用 `L` 作交付等级会导致一词三义。
  - **T0 轻交付**（分支 + PR，零审批自合）：必须**同时**满足 ① 仅改 `docs/`、`*.md`、
    注释、示例文本、`.gitignore` 等不参与运行的内容；② 不触碰 `semantic/`、
    `compiler/`、`exec/`、`security/`、`auth/`、`core/`、`agent/`、`web/` 任何一行；
    ③ 不改依赖版本。提交前本机跑 `black --check . && ruff check . &&
    python scripts/check_docs_links.py`。
  - **T1 自合**（分支 + PR + 自审自合）：触及代码但影响面局部——单模块内改动、补测试、
    行为等价的纯重构。提交前跑**受影响的** pytest 子集，PR 用
    `gh pr merge --squash --delete-branch` 即时合并，不在本地等 CI。
  - **仓库保护现状（2026-12-02 实测；改动前先复核）**：master 由 ruleset
    `protect-master`（id 22439908）强制——禁止删除分支、禁止 force push、
    **必须经 PR 合并，且 `bypass_actors` 为空（admin 亦无法直推）**；
    `required_approving_review_count = 0`（自审自合，无需他人批准）、
    未配置 required status checks；`allow_auto_merge = false`。
    因此「直推 master」在本仓库物理上不可行，`--auto` 参数亦不可用；
    **分级描述的是「验证强度」，不是「要不要开 PR」**——三级都必须经 PR。
  - **T2 评审**（分支 + PR + 全量验证 + 评审落盘）：触碰 `semantic/catalog.py` 与 DSL
    契约、`exec/` 护栏（限流 / 熔断 / LIMIT / 超时）、`security/`（RLS / 禁列 / 视图）、
    `auth/`、`.github/workflows/`、`requirements*.txt`、`mock/` DDL 与种子。必须全量
    `pytest` + 受影响后端的 `*-parity` 回归，评审结论按本文「评审落盘规范」写入
    `docs/reviews/`。
  - **判定存疑一律就高**：拿不准是 T1 还是 T2，按 T2 走。
- **提交纪律：完整、功能相关的原子提交（强制）**：
  - 一次 commit 只承载一个功能 / 修复，禁止半成品提交，禁止跨功能混杂；
  - 若某段代码或某个依赖包的改动会影响其他功能，必须先逐一检查并测试**所有受影响的
    模块**（至少相关 pytest 子集 + `black --check .` + `ruff check .`），确认无误再提交；
  - 提交前自查 `git diff --stat` 是否只覆盖本功能，受影响的调用方与测试是否已同步更新。

---

## 项目简介与核心架构

**DataAgent** 是一款规格驱动（Spec-Driven）的企业级 Data Agent：
自然语言 -> 结构化 DSL(JSON) -> 确定性 SQL 编译器 -> DuckDB 执行。

- **架构核心铁律**：LLM 仅允许产出强契约受控 JSON（DSL），严禁直接生成裸 SQL，从根源上杜绝幻觉、越权与 SQL 注入。
- **自愈闭环**：执行层报错与编译精确异常允许反哺给 LLM 重写 DSL 自愈（受控重试上限），兜底模式严禁隐式吞错。

---

## 运行环境（Conda 虚拟环境）

- **环境管理器**：Miniconda / Anaconda（`conda 26.x+`）
- **虚拟环境名**：`dataagent`
- **Python 版本**：`3.12.x`（`requires-python = ">=3.11"`，锁定 3.12）
- **依赖管理**：conda 管理 Python 运行时 + pip 安装开发依赖（`requirements-dev.txt`）

### 环境配置与激活

```bash
# 创建并初始化环境
conda create -n dataagent python=3.12 -y
conda activate dataagent
pip install -r requirements-dev.txt
```

> 注：历史环境 `futurebi`（更名前创建）已于 2026-10-07 清理删除，本机现为重建后的干净
> `dataagent` 环境（Python 3.12，`C:\Users\<user>\.conda\envs\dataagent`，依赖以
> requirements-dev.txt 全新安装）。执行任何命令前必须确认已激活 `dataagent`。

## 常用命令

```bash
# 运行测试
python -m pytest -q

# 代码格式检查（black）
black --check .

# 代码格式自动修复
black .

# Lint 检查（ruff）
ruff check .

# Lint 自动修复
ruff check --fix .

# 文档链接完整性检查（docs 五类目录规范配套；目录迁移/改名后必跑，CI lint job 已挂）
python scripts/check_docs_links.py

# 重建本地数仓（幂等，Gmall 电商模型：业务表 + 埋点日志解析入仓）
python -m mock.init_duckdb

# 重建 MySQL 版数仓（二十一期可选后端：DDL 运行时转译 + 同源数据；
# 需 .env 配置 MYSQL_* 与可写账号，库需预先存在）
python -m mock.init_mysql

# 重建 PostgreSQL 版数仓（二十二期可选后端：DDL 运行时转译 + 同源数据；
# 需 .env 配置 POSTGRES_* 与可写账号，库需预先存在）
python -m mock.init_postgres

# 重建 ClickHouse 版数仓（二十三期可选后端：DDL 运行时转译 + 同源数据；
# 需 .env 配置 CLICKHOUSE_* 与可写账号，库需预先存在）
python -m mock.init_clickhouse

# 重建埋点日志解析链路的种子数据（仅种子变更时需要，需 mock/gmall/upstream/gmall.sql）
python -m mock.gmall.seed_extract

# 评测（oracle / agent 双模式；--backend mysql/postgres/clickhouse 仅做连通性冒烟——golden 锚定 DuckDB 方言）
python -m eval.eval_runner
python -m eval.eval_runner --pipeline agent

# 双后端一致性回归（需 MYSQL_TEST_* 指向已 init_mysql 的测试库，未配置自动跳过）
python -m pytest tests/test_dual_backend_parity.py -q

# 双后端一致性回归（需 POSTGRES_TEST_* 指向已 init_postgres 的测试库，未配置自动跳过）
python -m pytest tests/test_pg_backend_parity.py -q

# 双后端一致性回归（需 CLICKHOUSE_TEST_* 指向已 init_clickhouse 的测试库，未配置自动跳过）
python -m pytest tests/test_clickhouse_backend_parity.py -q

# 五后端本地实测矩阵（Docker 起 mysql/postgres/clickhouse/hive 四容器，
# 跑连通性 / 实用性 / 调度链路稳定性三档体检；端口偏移 3307/5433/8124/10001，
# 说明见 docker/README.md，实测结论见
# docs/reviews/2026-10-27-audit-five-backend-docker-matrix.md）
docker compose -f docker/docker-compose.backends.yml up -d
python scripts/backend_matrix.py

# 启动 Web 可视化 UI（默认 8000）
python -m web.server 8000

# 风险巡检报告（issue #26 最小闭环；确定性零 LLM，供外部 cron 调度；
# 退出码 0 无红项 / 1 有红项 / 2 执行失败，报告落 logs/risk_reports/）
python -m risk --date 2025-12-31
```

## 目录结构

```
semantic/   语义目录 + DSL 契约（Single Source of Truth）
compiler/   DSL -> SQL 确定性编译器
agent/      NL -> DSL Agent（LLM + 启发式兜底 + 意图路由 + 多轮记忆 + 多工具调度）
exec/       SQL 执行层（P0/P1 资源治理：执行前审计门 / 超时取消 / 扫描行数熔断 / LIMIT 硬上限 /
            只读连接池 / 查询结果缓存；二十一期 engine/ 执行引擎抽象层：EngineAdapter
            协议 + duckdb/mysql/postgres/clickhouse 四 adapter（二十二期增 postgres、
            二十三期增 clickhouse）——连接/取消/计划解析/异常归一/加固按引擎下沉，
            护栏框架引擎无关）
core/retrieval/ 追加（十九期）：sql_lift.py 提升闸门（LLM SQL -> DSL 转译，
            拒升精确清单喂回自愈）；exploration.py 探索执行器（审批门 + 安全
            视图受治理执行）；二者构成三层同心圆取数架构的 L2/L3 层

eval/       Golden 评测骨架与用例（oracle / agent 双模式）+ 意图路由评测（intent_eval）
mock/       确定性 Gmall 电商 mock 数仓（DuckDB）：mock/init_duckdb.py 入口 +
            mock/gmall/ 生成器（种子表提取 / 会话行为链模拟 / 埋点 JSON 日志 /
            日志解析入仓；反向解析规格见 docs/designs/2026-10-06-gmall-mock-reverse-design.md）
present/    展示层（解释 + 可视化推荐）
risk/       风险巡检与风险报表（issue #26 最小闭环）：rules.py 判定规则契约
            （config/risk_rules.json 独立登记，fail-closed loader）+ executor.py
            确定性巡检执行器（规则引用语义目录指标 shape 直产 DSL，经
            execute_dsl_query 全护栏取数，零 LLM 不进 LangGraph）+ report.py
            报告确定性渲染（红黄绿/异常清单/结论前置/证据链）+ CLI 入口
            python -m risk（外部 cron 调度，退出码三态）；订阅/调度器/投递渠道
            后置（见 docs/designs/2026-11-03-risk-report-mvp-design.md §9）
security/   权限控制（表级/列级/行级 RLS + 生成前作用域收窄 + views.py 会话级
            安全视图：禁列物理投影 / RLS 固化 / 连接加固）
auth/       统一身份认证（JWT + Session + 登录限流）
audit/      审计快照 + 结构化日志 + 可观测性指标（/api/metrics）
persistence/ 可选 SQLite KV 状态外置（Session / 澄清槽位 / 限流共享）
core/       Data Agent 核心（企业级升级层，见下方四包说明）
providers/  多模型供应商网关（四协议适配 / API Key 加密存储 / 连通性探测）
config/     全局配置（settings.py + semantic.json + policies.json + providers.json）
tests/      测试（子目录与源码包一一对应：tests/core、tests/compiler 等；
            跨层回归用例与共享 fixture 留在 tests/ 根：test_remediation_fixes、
            conftest、fixture_keys）
tools/      生产工具包（工具注册中心、内置工具等）
web/        Web 服务与工作台（FastAPI 服务 + service 编排链路 + static 前端）
scripts/    脚本（生产验证一次性入口：P0-1 端到端 / 渗透用例 / Top10 复核；
            常驻工具：check_docs_links.py 文档链接完整性检查，CI lint job 已挂；
            scan_precheck_calibration.py 扫描行预检安全系数校准，见
            designs/2026-10-27-scan-precheck-two-stage-design.md §6）
docs/       项目文档（分类规范与总索引见 docs/README.md：guides 稳定指南 /
            designs 设计方案 / plans 实施计划 / tasks 任务记录 / reviews 评审归档 /
            assets 静态资源；logs/ 与根目录 analytics_sandbox.duckdb 为运行期产物）
```

### core/ 四包（Data Agent 升级层）

```
core/retrieval/     检索门面：DSL 管道 typed Tool 化（execute_dsl_query -> ParquetRef）、
                    PII 脱敏导出、裸 SQL 网关守卫（GuardrailViolation）、
                    动态 profiling（低基数字段枚举值注入规划上下文）、
                    DataQA 结果断言（空结果 / NULL 率 / 负值 / 维度唯一性，
                    发现随 ParquetRef.audit 输出，编排与 web 双链路同源）
core/orchestrator/  图式编排（LangGraph 单引擎，M4 收敛）：六节点 + interrupt 泛化
                    （clarify/plan_review/high_risk 审批门）+ L1-L4 自主性分级
                    （L3 = 计划确认 + 沙箱代码执行高危确认；L1 step_confirm 逐节点
                    确认未落地）+ Subagent fan-out（受限任务卡 + 工具白名单执行路径
                    裁剪 + 四节点子图 + 预算硬顶）+ 反思重规划 ≤3 次自愈 +
                    自愈错误上下文注入 Planner；Planner/Coder/Reflector 提示词与
                    Few-Shot
core/sandbox/       沙箱代码解释器：AST 静态守卫 + 限权 runner（模块白名单 import +
                    workspace 受限 open）+ 可插拔后端（SANDBOX_BACKEND 配置：默认
                    subprocess / auto 探测 Docker 优先 / docker 显式强隔离）
core/skills/        归因技能包：熵下钻 / 指标分解树（乘法对数链式 + 加法）/
                    DTW / Holt-Winters 异常检测 / Shapley 值归因
```

依赖方向铁律：orchestrator -> retrieval / sandbox / skills / agent；retrieval 不依赖
orchestrator；sandbox 不感知业务语义；skills 只依赖 numpy / pandas + 标准库（pandas 属
开发依赖，随沙箱数值栈一并安装）。

## 语言与交互铁律 (Strict Language & Output Rules)

- **全局输出语言**：除了代码块、变量名、SQL 关键字、终端命令、Git Commit 信息及原始错误堆栈外，所有思考过程（Thinking/Chain of Thought）、问题拆解、技术方案设计、改动说明与交互对话，**必须且仅能使用简体中文**。
- **英文输入时的语言锁定**：即使用户的提问包含英文、粘贴了全英文的报错日志（Traceback）或引用了英文技术文档，**回复与分析依然必须使用简体中文**，严禁不自觉切换为英文输出。
- **术语规范**：
  - 核心计算机与数据架构术语优先采用业界通行中文译名；
  - 首次出现或易歧义的概念建议双语对照，例如：“行级数据权限 (Row-Level Security, RLS)”、“抽象语法树 (AST)”、“模式校验 (Schema Validation)”；
  - 严禁对代码实体进行拼音化或意译（如代码中的变量名 `moving_avg`、`catalog`、`fill_gaps` 必须保持原样英文）。
- **代码注释规范**：新增或修改 Python 代码中的 docstring 和行内注释，统一使用简洁清晰的**简体中文**进行说明（专有名词保留英文）。
- **Git 提交信息**: 除了类似feat,fix,debug等之类的Git开发术语，其他和项目相关的描述和表达，如果不是必要的专业术语需要使用英文，其他通用表达统一使用**简体中文**进行说明

## 关键约定

- 所有新增逻辑字段必须登记在 `semantic/catalog.py` 的 `COLUMNS` 白名单，否则编译器拒绝；
- 物理元数据面（二十四期）：语义目录的物理列一律经 `EngineAdapter.physical_columns()`
  读取——DuckDB/MySQL/PostgreSQL 走 `information_schema.columns`（库名/schema 名由各
  adapter 以驱动原生参数绑定注入，禁止字符串拼接），ClickHouse 走 `system.columns`；
  物理类型归一统一走 `exec/engine/type_map.map_dtype`（未知类型 fail-closed 抛错，
  **严禁静默降级为 `str`**——降级会让字面量转义走错分支）。`semantic/catalog_loader`
  不再自带任何后端类型判断：新增后端只登记 adapter 与 `type_map` 类型清单，**禁止**在
  catalog_loader 里加 `if backend == ...` 分支；非 duckdb 后端读不到物理元数据时必须
  报错，不得回退内置默认目录（duckdb 保留离线回退）。
- DSL 模型一律 `extra="forbid"`，Agent 只能产出契约内字段；
- 评测锚点 `AS_OF_DATE = 2025-12-31`（数据域 2021-01-01 ~ 2025-12-31）、随机种子 42，保证确定性可复现；
- DSL 进阶语义：窗口指标 `WindowMetric`（cumsum/moving_avg，需时间维度）、日期补零 `fill_gaps`（需时间维度+明确时间窗口，支持 day/week/month/quarter）、分组 `TopN`（ROW_NUMBER 分区过滤）；编译器对 comparison / top_n / fill_gaps / window 的互斥组合显式抛 `CompileError`；
- SQL 执行层（`exec/`）：statement_timeout 用线程看门狗 + `conn.interrupt()` 取消；扫描行数上限用 `EXPLAIN ANALYZE` 预检熔断；LIMIT 硬上限对返回行数做防御性熔断；执行前审计门（`exec/audit.py`）对编译产物做静态审计——笛卡尔积 / 只读结构违规 REJECTED 熔断（`GuardrailRejected`，拒绝原因可自愈）、无界输出 WARNING（真实边界由返回行数硬上限承担，勿升级为 REJECTED）；编译/引擎精确报错会喂回 LLM 重写 DSL 自愈（至少 1 次，`SQL_SELF_HEAL_MAX_RETRIES`），确定性兜底模式下透传原始报错；
- 结果断言层（`core/retrieval/quality.py`）：执行后、导出前四类确定性质检（空结果 / NULL 率 / 非负指标负值 / 聚合维度组合唯一性），发现随 `ParquetRef.audit`（{guard, qa}）全链路可见（SSE 事件 / critic / 报告质检小节 / 分级日志），不自动否决执行；ratio/window 派生指标不做负值断言；
- 重规划自愈上下文：编排链路失败回 plan 时，`planner_prompt` 必须注入 `error_context`（最近失败摘要）——严禁让 LLM 盲重试；`error_context=None` 时提示词与旧契约逐字一致；
- 语义单一事实源（M-P2 语义去耦，2026-10）：**config/semantic.json 是唯一静态业务事实源**——
  字段/标签/别名/连接规则/指标口径（metrics[]，含 DSL shape）/支付口径（paid_filter）/缺省窗口/
  反思概念/枚举值标签/大区映射/维度成员种子等一律登记 json，semantic/catalog.py 为 import 时
  json 直读（缺必要节快速失败），**严禁在手写代码（heuristic/nodes/glossary/prompts/labels）里
  新增业务映射**；问法层词表（趋势/下钻/排他等触发词）统一放 agent/lexicon.py，不进 json。
  改 json 后跑 python -m semantic.catalog_loader 校验；评价断言分契约层（DSL/SQL 形态，
  --skip-snapshot）与快照层（结果集）两级。

- Gmall mock 数仓与语义域（二十期，2026-10）：mock 数仓为 Gmall 电商模型（种子表取自
  mock/gmall/upstream/gmall.sql 提取的 seed_data.json；用户/购物车/订单/支付/退款/评论由会话行为链模拟生成；
  埋点 JSON 日志落 logs/gmall_applog/ 后经解析链路入仓 4 张行为事实表）。交易域锚点 =
  order_detail 明细宽表（冗余品牌/类目链/用户/省份/订单状态），订单数口径 = count_distinct(order_id)；
  流量域 fact_page_view/fact_action/fact_display/fact_start 为独立查询域（QUERY_DOMAINS 域锚点，
  跨域查询 CompileError，流量域 time_field 用 page_view_time/action_time 等）。确定性三原则不变：
  种子 42、锚点 AS_OF_DATE=2025-12-31（数据域 2021-01-01 ~ 2025-12-31）、单 rng 顺序消费——改生成器逻辑须先跑
  行数/指纹对照并重固化 golden（eval/rebuild_golden.py）。

- MySQL 执行后端（二十一期，2026-10）：`DB_BACKEND=duckdb|mysql`（默认 duckdb 零破坏）；
  执行引擎抽象层 `exec/engine/`（EngineAdapter：连接/取消/计划解析/异常归一/加固）与
  编译方言层 `compiler/dialect/`（DialectRenderer：quote/date_trunc/时间字面量/spine/转义）
  承载引擎差异，消费方零改动；MySQL 侧只读三防线 = 只读账号 + `SET SESSION TRANSACTION
  READ ONLY` + 方言增量黑名单（USE/SHOW/KILL/PREPARE/OUTFILE/sleep/benchmark/load_file 等
  + exp.Lock 锁语句）；超时 = 服务端 max_execution_time（3024 归一）；扫描熔断 =
  EXPLAIN ANALYZE actual rows（cost 估算不混入）；探索层 sec_* 安全面在 MySQL 为
  **内联派生表**（无 TEMP VIEW，投影/RLS 与视图版同一 build_secure_projection）；
  反斜杠双保险（NO_BACKSLASH_ESCAPES 会话 + 转义翻倍）；week 口径 WEEKDAY 周一对齐
  （禁用 WEEK()/YEARWEEK）；MySQL 版本演进须跟随回归（spec §8.1，升级先跑全量 +
  tests/test_dual_backend_parity.py）；golden 评测锚定 DuckDB 方言不随引擎切换。

- PostgreSQL 执行后端（二十二期，2026-10）：`DB_BACKEND` 三值
  （duckdb|mysql|postgres，默认 duckdb 零破坏）；驱动 psycopg3；
  超时 = statement_timeout（SQLSTATE 57014 归一）；扫描熔断 = EXPLAIN ANALYZE
  actual 段 rows；只读三防线 = 只读账号 + default_transaction_read_only +
  方言增量黑名单（COPY/DO/LISTEN/NOTIFY + pg_* 函数族）；探索层 sec_* 安全面
  走 TEMP 视图（与 DuckDB 同路）；date_trunc/generate_series 全原生（spine
  无递归深度问题）；转义仅单引号翻倍（standard_conforming_strings=on 由
  harden 显式 pin，反斜杠不翻倍）；comparison 对齐走 renderer.date_add
  （PG 加法等价式，spec D17）；CI postgres-parity 门禁锚定 postgres:16，
  兼容基线 >= 13；golden 评测锚定 DuckDB 方言不随引擎切换。

- ClickHouse 执行后端（二十三期，2026-10）：`DB_BACKEND` 四值
  （duckdb|mysql|postgres|clickhouse，默认 duckdb 零破坏）；驱动
  clickhouse-connect（HTTP，无 cancel 方法——超时取消靠服务端
  max_execution_time）；超时/扫描预算由**账号 profile 承载**（readonly=1 +
  max_execution_time + max_rows_to_read），harden 为**验证式加固**（查
  system.settings 与应用预算 fail-closed 比对）；驱动异常无结构化错误码
  （文本 "code: N" 正则归一：159 超时 / 131 扫描超限）；扫描预检诚实不可计量
  （无 EXPLAIN ANALYZE，warning 留痕）；spine 用 numbers(N) +
  addDays/addMonths/addYears（N 纯 Python 桶数计算，周步长归一 7 天）；探索层
  走内联派生表（无 TEMP VIEW 且 readonly=1 无 DDL 权限）；方言增量黑名单
  SYSTEM/KILL/TRUNCATE/OPTIMIZE/SETTINGS/OUTFILE + 外部源表函数族；建仓
  MergeTree ORDER BY (时间列) + 全列 Nullable（Nullable 排序键须
  `SETTINGS allow_nullable_key = 1`）、无 ANALYZE 步骤；兼容基线
  >= 23.8、CI 锚定 24.8；golden 评测锚定 DuckDB 方言不随引擎切换。

- Hive 执行后端（二十五期，2026-10）：`DB_BACKEND` 五值
  （duckdb|mysql|postgres|clickhouse|hive，默认 duckdb 零破坏）；驱动
  PyHive 0.7 + thrift（**HTTP transport**——sasl 包 Windows 无官方 wheel，
  HTTP 是三平台统一 requirements 的唯一通道，spec D2；SASL binary 为部署
  备选）；无会话级只读/预算/取消面——只读防线 = 账号仅 SELECT（SQL 标准
  授权，部署侧）+ 方言黑名单 + 验证式 harden（仅身份回读 current_user 一致，
  fail-closed）；超时 = 客户端 THttpClient 读超时（应用预算 +5s），扫描预检
  诚实不可计量（EXPLAIN 无 actual rows，warning 留痕）；spine 用
  posexplode(split(space(n),' ')) 行生成（N 纯 Python 桶数复用 CH 算术）——
  **Hive 裸标识符禁下划线开头**（__spine/__one 实测 ParseException），编译器
  内部别名经 renderer.internal_aliases 反引号化（其余方言裸名不变）；
  date_trunc 无原生函数（day=to_date / week=pmod(datediff,'1970-01-05') 周一
  锚定 / month、quarter=trunc）；HAVING 别名可用；建仓灌数 = CSV staging +
  LOAD DATA LOCAL INPATH（**LOCAL 是 hiveserver2 进程本地路径**，staging 双
  路径配置；分隔符 \001 规避文本歧义；null 标记 SQL 字面量须双反斜杠
  `'\\N'`；**staging 文件名禁 `_` 开头**——Hadoop 隐藏文件约定 LOAD 直接
  跳过）；元数据面逐表 DESCRIBE 解析（分区段 fail-closed）；方言增量黑名单
  DFS/MSCK/USE/SHOW/DESCRIBE/LOCK 族 + reflect/java_method/system: 函数族；
  PyHive DATE 列原样返回字符串（adapter 定向补 date 转换）；探索层走内联
  派生表（只读账号无 DDL 权限）；兼容基线 >= 3.1、CI 锚定 apache/hive:4.0.0
  （单容器 hiveserver2 + 内嵌 Derby + HTTP transport；/tmp/hive 权限坑须
  chmod 1777、hive-site 挂载须含镜像默认配置）；golden 评测锚定 DuckDB 方言
  不随引擎切换。

- 提交前确保 `black --check .`、`ruff check .`、`python -m pytest -q` 全绿。

- 能力边界与三层取数架构（十九期，2026-10）：能力边界 = 治理管道边界（只读 + RLS + 敏感数据保护 + 资源上限），不是 DSL 契约表达力；诚实 = 不虚构 + 假设透明（assumptions 契约字段，报告头部呈现），拒答降为最后手段——二轮歧义转"带假设作答"，严禁静默猜口径；三层同心圆：L1 确定性核（Planner 直产 DSL）/ L2 提升闸门（拒升精确清单喂回自愈 ≤2 次，拒升 ≠ 拒答）/ L3 探索层（第四类 interrupt 审批门 allow_once/allow_session/deny；L4 自动放行硬边界 = SQL 无主体禁列；deny = 诚实告知）；探索 SQL 永不原文执行（表名重写到 sec_* 安全视图 + 三护栏 + PII 脱敏）；沙箱 `connect/database` 调用永久封死（取数权只在执行层）；意图词表新增枚举/基数触发词时须同步 `intent_golden.json` 锚点；
- 意图路由与诚实兜底（`core/orchestrator/intent.py` + `nodes.py`，十八期）：兜底准入制——仅诊断/基数/硬锚定指标三类意图可确定性直答（附缺省口径说明），其余意图置 `blocked_reason` 诚实拒答（critic/synthesize 短路，零 LLM 调用）；L3 意图-DSL 错位守卫依据确定性 L1 硬匹配（不信任 LLM 回传意图），CARDINALITY 守卫只限制聚合与投影目标、不限制过滤条件；Grounding 数值溯源重试上限 1 次、仍超阈值必须降级确定性渲染；意图词表以 `semantic/catalog` 的 `FieldMeta.aliases` 为单一事实源——新增字段时别名随登记自动生效，严禁在 intent.py 维护字面词表；选项式澄清经 `clarification_options` 状态字段透传（前端已消费）；指标词表的新增/修改必须同步登记 `semantic.json` 或内置 `COLUMNS` 并补意图评测用例；

## 评审落盘规范（Review Archive）

- 任何评审（PR 评审、代码审计、生产就绪度评审、安全评审等）的落盘文件**必须统一输出到 `docs/reviews/`**，严禁散落在项目根目录或其他目录；
- 文件命名遵循 `docs/reviews/README.md` 中的规范：`YYYY-MM-DD-`（ISO）归档日期前缀 + kebab-case 英文类型与主题（如 `2026-09-05-pr-review-<主题>.md`、`2026-09-06-audit-<主题>.md`、`2026-09-06-readiness-<主题>.md`）；
- 文件首行标题必须遵循统一格式 `# 评审报告｜<评审类型>：<评审主题>（YYYY-MM）`，内容结构不强制统一；
- 归档规范与清单详见 [`docs/reviews/README.md`](docs/reviews/README.md)。

## Language Rule
- 无论代码、终端日志或测试用例中包含多少英文，你在调用工具之间输出的任何进度说明、思考陈述、计划与总结，**必须始终使用简体中文**。
- 禁止在中途输出如 "Now let me...", "Next, I will..." 等英文过渡句。
