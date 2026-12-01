# 项目概述

这是一个规格驱动（Spec-Driven）的企业级 Data Agent 项目：主语言 Python 3.12
（`requires-python >= 3.11`），FastAPI + uvicorn 提供服务，LangGraph 做单引擎图式编排，
Pydantic V2 做契约校验，sqlglot 做 SQL 静态审计，默认分析引擎为 DuckDB，可切换
MySQL / PostgreSQL / ClickHouse / Hive 四种后端。

架构核心是「自然语言 → DSL(JSON) → 确定性 SQL → 执行引擎」三段式：LLM 只产出契约内的
DSL，SQL 一律由确定性编译器生成，从根源杜绝裸 SQL、越权与注入。

---

## 开工前

- **同步远端**
  - `git fetch --all --prune`
  - 用 `git status -sb` 与 `git rev-list --left-right --count origin/<branch>...<branch>` 核对领先 / 落后
  - 落后（`behind > 0`）先 `git pull --rebase origin <branch>`，工作区干净再动手
  - 禁止依据未 fetch 的陈旧引用判断「是否已合并 / 是否最新」
  - 判断分支是否真合并，以 `git diff --stat master <branch>` 为空为准
  - 不以 PR 的 merged 标记或 `git branch --merged` 作为唯一依据（squash merge 后 SHA 不同）
- **开分支**
  - `git switch -c <type>/<topic>`，`type` 取 `feat | fix | docs | refactor | chore`
  - 禁止「先在 master 上改或提交、事后再补分支」
  - 该顺序需额外 `git branch -f master origin/master` 归位
  - 误用 `git reset --hard` 会丢未提交改动
  - 一个分支只承载一个功能 / 修复
  - 例外：只读操作、`.workbuddy/` 下 gitignore 的记忆文件
- **提交前跑门禁**
  - `black --check .`
  - `ruff check .`
  - 相关 `pytest`
  - 仅文档改动：另跑 `python scripts/check_docs_links.py`
  - 涉及 `semantic/catalog.py` 与 DSL 契约、`exec/` 护栏、`security/`、`auth/`、`.github/workflows/`、`requirements*.txt`、`mock/` DDL 与种子：跑全量 `pytest` + 受影响后端 `*-parity`
- **原子提交**
  - 一次 commit 只承载一个功能 / 修复
  - 禁止半成品，禁止跨功能混杂
  - 改动会影响其他模块时，先逐一检查并测试所有受影响的模块
  - `git diff --stat` 自查只覆盖本功能

## 改代码的禁令

- **不得绕过既有闸门**
  - LLM 仅产出契约内 DSL(JSON)，严禁直接生成裸 SQL
  - SQL 生成与取数只走既有管道：`compiler/`、`core/retrieval/sql_lift.py`、`exploration.py`
  - 产出的 SQL 永不直接执行
  - 沙箱 `connect / database` 永久封死，取数权只在执行层
- **不得引入未登记字段**
  - 逻辑字段必须登记 `semantic/catalog.py` 的 `COLUMNS` 白名单
  - 未登记则编译器拒绝
  - DSL 模型一律 `extra="forbid"`，Agent 只能产出契约内字段
- **不得把业务事实写进代码**
  - 业务事实一律登记 `config/semantic.json`（唯一静态业务事实源）
  - `semantic/catalog.py` import 时直读，缺必要节快速失败
  - 严禁在 heuristic / nodes / glossary / prompts / labels 新增业务映射
  - 问法层触发词只放 `agent/lexicon.py`
  - 意图词表以 `FieldMeta.aliases` 为单一事实源，严禁在 `intent.py` 维护字面词表
  - 指标词表新增或修改：同步登记 `semantic.json` 或内置 `COLUMNS`，并补意图评测用例
  - 改 json 后跑 `python -m semantic.catalog_loader` 校验
- **不得让后端差异上浮到语义层**
  - `semantic/catalog_loader` 禁出现 `if backend == ...`
  - 物理列经 `EngineAdapter.physical_columns()` 读取
  - 库名 / schema 由驱动原生参数绑定注入，禁字符串拼接
  - 类型归一走 `exec/engine/type_map.map_dtype`
  - 未知类型 fail-closed 抛错，严禁静默降级为 `str`（降级会让字面量转义走错分支）
  - 新增后端只登记 adapter 与类型清单
  - 非 duckdb 后端读不到物理元数据必须报错，不得回退内置默认目录（duckdb 保留离线回退）
- **不得违反依赖方向**
  - orchestrator → retrieval / sandbox / skills / agent
  - retrieval 不依赖 orchestrator
  - sandbox 不感知业务语义
  - skills 只依赖 numpy / pandas + 标准库
- **不得吞错或盲重试**
  - 执行层报错与编译精确异常可反哺 LLM 重写 DSL 自愈，`SQL_SELF_HEAL_MAX_RETRIES` 至少 1 次
  - 确定性兜底模式必须透传原始报错，严禁隐式吞错
  - 编排失败回 plan 必须注入 `error_context`（最近失败摘要），严禁盲重试

## 拿不准时的判断准则

- **无界输出只 WARNING，勿升 REJECTED**
  - 真实边界由返回行数硬上限承担
  - 只有笛卡尔积与只读结构违规才 REJECTED
  - 拒绝原因进入自愈上下文
- **结果断言发现不否决执行**
  - 空结果可能是合法答案，处置权在 critic 与报告层
  - 不误杀，不吞错
  - ratio / window 派生指标不做负值断言
- **拒升 ≠ 拒答**
  - 提升闸门拒绝转译时，把精确清单喂回自愈（≤2 次）
  - 不是拒绝用户
- **不信任 LLM 回传的意图**
  - 意图-DSL 错位守卫依据确定性硬匹配
  - CARDINALITY 只限制聚合与投影目标，不限制过滤条件
  - Grounding 数值溯源重试上限 1 次，超阈值降级确定性渲染
- **二轮歧义转「带假设作答」**
  - 假设经 `assumptions` 契约字段随报告头部呈现
  - 拒答是最后手段，严禁静默猜口径

## 确定性底线

- **锚点与种子不得改动**
  - `AS_OF_DATE = 2025-12-31`（数据域 2021-01-01 ~ 2025-12-31）
  - 随机种子 42
  - 改了 golden 全部失效
- **mock 数仓三原则**
  - 种子 42、锚点固定、单 rng 顺序消费
  - 改生成器逻辑先跑行数 / 指纹对照，再重固化 golden（`eval/rebuild_golden.py`）
- **golden 评测一律锚定 DuckDB 方言**，不随后端切换
- **业务域事实**（锚点、订单数口径、流量域切分）见
  [guides/features.md](docs/guides/features.md)

## 代码地图

只记不可从目录名推导的职责：

- `semantic/` —— 语义目录 + DSL 契约（Single Source of Truth）
- `compiler/` —— DSL → SQL 确定性编译器，`dialect/` 为方言渲染层
- `agent/` —— NL → DSL Agent，问法层词表在 `lexicon.py`，业务映射不在此处
- `exec/` —— SQL 执行与资源治理 + `engine/` 多引擎适配层
- `core/` —— `retrieval` 检索门面 / `orchestrator` 图式编排 / `sandbox` / `skills` 归因
- `security/` —— 表 / 列 / 行级 RLS + 会话级安全视图（禁列物理投影）
- `risk/` —— 风险巡检与报表，确定性零 LLM，不进编排
- `mock/` —— 确定性 Gmall 数仓生成器，golden 的输入源
- `tests/` —— 子目录与源码包一一对应；跨层用例与共享 fixture 留在根

## 沟通与提交约定

- **语言**
  - 除代码、变量名、SQL 关键字、终端命令、commit 类型词与原始错误堆栈外，一律简体中文
  - 即使输入全英文也不切换
  - 禁止 "Now let me…" 这类英文过渡句
- **术语**
  - 核心概念首提双语（如「行级安全控制 (RLS)」）
  - 代码实体不得拼音化或意译（`moving_avg`、`catalog` 保持原样）
- **注释** —— Python docstring 与行内注释用简体中文，专有名词保留英文
- **提交信息** —— `feat / fix / docs` 等类型词保留英文，其余描述用简体中文

## 交付与评审

- **合入必须经 PR**
  - 本仓库无直推通道（ruleset `protect-master`，`bypass_actors` 为空）
  - 批准数 0、无必需 status checks
  - `gh pr merge --squash --delete-branch` 可即时自合
- **评审落 `docs/reviews/`**
  - PR 评审、代码审计、生产就绪度、安全评审的落盘文件必须放此目录，严禁散落
  - 命名与标题格式见 [docs/reviews/README.md](docs/reviews/README.md)

## 去哪查

| 需要什么 | 去哪 |
|---|---|
| 环境搭建、测试 / 评测命令、多后端验证 | [guides/development.md](docs/guides/development.md) |
| 架构机制、核心原则、防御管线、三层同心圆 | [guides/architecture.md](docs/guides/architecture.md) |
| MySQL / PostgreSQL / ClickHouse / Hive 后端差异 | `docs/designs/2026-10-2{5,6,7}-*-backend*.md` |
| 语义去耦、能力边界、意图路由的设计取舍 | `docs/designs/2026-10-0{2,7}-*.md`、`2026-09-27-*.md` |
| 安全模型 / 质量保障 | [guides/security.md](docs/guides/security.md)、[guides/quality.md](docs/guides/quality.md) |
| 全部文档分类与索引 | [docs/README.md](docs/README.md) |

改代码前若涉及上表任一项，先读对应文档再动手，不要凭本文件的一句摘要推断机制。
