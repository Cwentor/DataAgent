# 技术栈选型说明与技术对比

本文件汇总 DataAgent 全项目的技术栈选型结论，供项目维护与面试问答统一使用。
每一节回答四件事：选了什么、和哪些主流候选比过、为什么选它、承担了什么代价。
所有结论以当前仓库代码为准（更新至 2026-12-28 安全基础库替换、MCP 服务端接入与后端取舍口径整理之后）。

与既有[选型复盘矩阵](../designs/2026-10-26-tech-stack-selection-retrospective-analysis.md)
的关系：那份文档按演进期次补记历史决策，保留作档案；本文件面向当前代码做全栈梳理。
两份文档在细节上不一致时以本文件和代码为准。两处具体修正：

- 模型网关 `providers/adapters.py` 的 HTTP 传输实际用 Python 标准库 `http.client`，
  不是旧复盘里写的 `httpx`（`httpx` 只出现在开发依赖里供测试使用）；
- API Key 落盘加密与 JWT 原先为纯标准库手写实现，自 2026-12-28 起已分别替换为
  `cryptography`（AES-256-GCM）与 `PyJWT`，替换原因见 S20、S21。

## 阅读索引

| 领域 | 当前选定 | 面试最常被拿来对比的替代 |
| --- | --- | --- |
| 编程语言 | Python 3.12 | Java（Spring AI / LangChain4j）、TypeScript |
| NL2SQL 主链路 | LLM 产受控 DSL(JSON) → 自研确定性编译器 | LLM 直出 SQL + 校验、Function Calling 逐查 |
| 编排框架 | LangGraph（精确 pin） | 自研状态机、LangChain、Dify / Coze、AutoGen |
| Web 与流式 | FastAPI + uvicorn、SSE | Flask / Django、WebSocket、轮询 |
| 模型网关 | 自研四协议适配 + `http.client` | OpenAI SDK、litellm、LangChain ChatModel |
| 默认分析引擎 | DuckDB（锁 `<2.0`） | SQLite、MySQL、PostgreSQL、ClickHouse |
| 检索 / RAG | bigram TF-IDF 口径检索，不建外挂文档库 | Milvus / Chroma 向量库 + Embedding + Reranker |
| 认证与安全存储 | PyJWT（JWT + Session 双轨）、AESGCM、PBKDF2 | 纯 Session / 纯 JWT、bcrypt / Argon2、不加密 |
| 工具对外暴露 | 官方 `mcp` SDK（FastMCP）薄适配暴露受控工具 | 自写 MCP 协议、直开放数据库连接、MCP 客户端网关 |
| 评测 | Golden Dataset 契约/快照分层断言 | LLM-as-a-Judge、纯单元测试 |

---

## 第一部分 语言、运行时与依赖治理

### S1 语言与版本：Python 3.12（为什么不用 Java / TypeScript）

约束位置：`pyproject.toml` 中 `requires-python = ">=3.11"`，README 与本地 `.venv` 统一用 3.12。

| 候选 | 本项目相关生态 | 代价与结论 |
| --- | --- | --- |
| Python 3.12（选定） | Pydantic、sqlglot、DuckDB 官方 Python 绑定、numpy/pandas、LangGraph 都在 Python 侧是一等支持 | 选定。问数解析、编译校验、模型调用、数据分析四种负载在同一语言内完成 |
| Java 17+（Spring AI / LangChain4j） | JVM 工程化与后端接口强；SQL 解析可用 JSqlParser，图编排也有对应库 | SQL 方言 AST 生态里 Python 的 sqlglot 方言覆盖更直接；DuckDB、numpy 数值栈接入不如 Python 原生。放弃在本项目上复用 JVM 工程习惯 |
| Node.js / TypeScript | LLM SDK 与前端友好 | DuckDB 绑定、SQL AST 多方言解析和数值计算库需要跨语言调用或原生扩展，链路更碎 |

面试若被问「你简历写 Java 最熟，为什么这个项目用 Python」：

> 我主力语言确实是 Java，后端接口和工程结构上的经验可以平移。这个项目选 Python
> 是因为核心环节吃 Python 生态：SQL 解析用 sqlglot，数据契约用 Pydantic，本地数仓用
> DuckDB 官方绑定，后面接 LangGraph 编排也是 Python 侧文档和原语最完整。Java 做这套
> 也能做，但 SQL 多方言 AST 和嵌入式 OLAP 引擎都要多接一层桥接。我在项目里把动态类型
> 带来的风险交给 Pydantic 运行时校验和 pytest 回归兜住。

诚实边界：SQL 编译、契约、护栏用 Python 写，工程组织（分层、接口隔离、不可变契约）
借鉴的是后端工程习惯；Python 手写量大时靠测试和类型注解兜底。

### S2 依赖管理：pip + requirements 上下界锁定（为什么不用 Poetry / uv / 全放开版本）

| 候选 | 做法 | 结论 |
| --- | --- | --- |
| pip + `requirements.txt` / `requirements-dev.txt`（选定） | 核心包写上界锁（如 `duckdb>=1.5.6,<2.0`、`sqlglot>=25.0,<31`），LangGraph/FastAPI/uvicorn 等快速演进包在 `requirements-dev.txt` 精确 pin 到版本号 | 选定。跟 conda 和 CI 直接兼容，零额外工具链 |
| Poetry / uv + lock 文件 | 依赖解析与锁文件自动化 | 也能做，但项目跨 conda 教学环境与多平台 CI，requirements 直观可见；对打包分发需求低 |
| 全部只写下界不锁上界 | 升级省事 | 明确否决，见下两个实测事故 |

锁上界的两个真实依据（都写在 [requirements.txt](../../requirements.txt) 注释里，可直接翻给面试官看）：

1. **DuckDB 2.0**：CI 事故（2026-10-22）显示，2.0.0 起部分聚合走元数据快路径，执行计划折叠为
   单算子，`EXPLAIN ANALYZE` 只输出 Summary 块，不再渲染算子行数。`exec/guards.py` 的扫描行
   熔断依赖该数字，放开上界后熔断会静默失效。升级前必须换计量口径并跑全量回归。
2. **sqlglot 主版本**：sqlglot 大版本会改 AST 节点结构和生成器输出，可能产出「语法合法但语义错误」
   的方言 SQL。单测断言写死的字符串抓不到所有这类漂移，所以锁主版本并要求升级走独立 PR。

## 第二部分 问数主链路

### S3 NL2SQL 形态：受控 DSL(JSON) → 确定性编译器（最核心一题）

代码锚点：[semantic/dsl_schema.py](../../semantic/dsl_schema.py)、
[compiler/sql_compiler.py](../../compiler/sql_compiler.py)。

| 候选 | 模型自由度 | 口径 / 权限控制 | 可测试性 |
| --- | --- | --- | --- |
| LLM 产受控 DSL，编译器产 SQL（选定） | 只能选契约内的指标、维度、过滤、算子 | 指标口径、连表规则、列级与行级权限在编译期强制注入 | 给定 DSL 产出 SQL 完全确定，可逐字节锚定 |
| LLM 直出 SQL + 事后校验 | 任意 SQL 语法 | 只读检查能拦写操作，但拦不住口径写错（如 GMV 用 `count(*)` 重复计数）、JOIN 连错表、漏带权限过滤 | 同一问题每次 SQL 写法不同，回归只能靠执行结果碰运气 |
| Function Calling 暴露细粒度查表工具 | 模型决定先查哪张表再拼逻辑 | 工具参数仍要校验，多步取数的口径合并责任落到模型身上，token 和轮次都增加 | 轨迹概率分叉大 |
| 固定指标 API 直接映射 | 只支持预置指标 | 口径绝对可控 | 无法回答契约外组合问法 |

选定理由：

- 模型最容易出错的三件事（编字段、算错口径、连错表）在编译期被白名单和规则挡住，不依赖提示词恳求。
- 权限注入（行级安全控制 (Row-Level Security, RLS)）放在编译侧，模型看不到被禁止的行，也绕不过编译器。

明确代价与兜底（README 也已写明，面试不要回避）：

- DSL 表达能力有上限，超出契约的问题接不住。
- 处置方式：先由 [core/retrieval/sql_lift.py](../../core/retrieval/sql_lift.py)
  尝试把探索需求转译回 DSL；转译不回来，经人工审批在受限视图上做探索查询
  （[core/retrieval/exploration.py](../../core/retrieval/exploration.py)）。模型产出的裸 SQL 始终不直接执行。

### S4 契约校验：Pydantic V2 `extra="forbid"`

| 候选 | 额外字段处理 | 错误消息质量 | 结论 |
| --- | --- | --- | --- |
| Pydantic V2 + `extra="forbid"`（选定） | 未声明字段直接拒绝 | 给出具体字段路径与错误类型，可直接拼进自愈提示词 | 选定，[dsl_schema.py](../../semantic/dsl_schema.py) 与编排 `AgentState` 全用这套契约 |
| `dataclasses` / `TypedDict` | 本身不做运行时强校验，需另写校验 | 需自建 | 仍需引入校验层，重复劳动 |
| `jsonschema` 库校验字典 | 支持 `additionalProperties: false` | 报错嵌套层级深、格式偏技术化 | 校验能力够，但返回对象还要手工构造类型类 |

关键作用：契约拒绝原因进入 LLM 自愈上下文（`SQL_SELF_HEAL_MAX_RETRIES`，默认 3），
模型看到「哪个字段不在白名单、哪个枚举值非法」，能针对性改 DSL，减少无信息盲重试。

### S5 语义与业务事实来源：`config/semantic.json` 单一事实源

代码锚点：[config/semantic.json](../../config/semantic.json)、
[semantic/catalog.py](../../semantic/catalog.py)、
[semantic/catalog_loader.py](../../semantic/catalog_loader.py)。

| 候选 | 业务口径维护位置 | 结论 |
| --- | --- | --- |
| 集中 JSON 语义目录，import 时直读 + 校验（选定） | `config/semantic.json`，缺必要节快速失败 | 选定。指标定义、字段别名、连表规则、大区映射集中一处审查 |
| 散落在提示词与解析代码里 | prompts / heuristic / labels 各写一份 | 否决。改一个口径要改多处，漂移无报错（AGENTS.md 明令禁止） |
| 每次从数据库 `information_schema` 现场读 | 数据库物理元数据 | 物理元数据给的是列名和类型，给不了「订单数必须 `COUNT(DISTINCT order_id)`」这类业务口径 |
| 引入 dbt MetricFlow 等外部指标平台 | 外部 YAML 指标层 | 语义能力强，但引入 dbt 运行时与数仓模型约定，本项目 60 个逻辑字段体量下运维过重 |

后端物理差异的隔离：表名、schema、物理列和类型映射走 `EngineAdapter.physical_columns()` 与
[exec/engine/type_map.py](../../exec/engine/type_map.py)，`catalog_loader` 禁止出现
`if backend == ...`。未知数据类型抛错（fail-closed），不静默当字符串处理，防止字面量转义走错分支。

### S6 SQL 生成与静态审计：自研编译器 + sqlglot

代码锚点：[compiler/dialect/base.py](../../compiler/dialect/base.py)、
[exec/audit.py](../../exec/audit.py)。

SQL 编译为什么不用 SQLAlchemy Core 或 sqlglot 直接生成：

| 候选 | 优势 | 未选原因 |
| --- | --- | --- |
| 自研 `compiler/` + `dialect/` 五方言渲染（选定） | 每种 DSL 结构的 SQL 形状可控、可读，golden SQL 可逐条核对；RLS 与禁列注入位置明确 | 选定 |
| SQLAlchemy Core 表达式拼 SQL | 方言支持广 | 编译层要额外学习其表达式模型，权限注入和自定义比率/补零结构受抽象层限制，依赖也重 |
| sqlglot AST 拼树再 `generate()` | 自带多方言转译 | 转译产物的语义细节和别名在版本升级时可能漂移（二十一期设计 D4 复评后否决） |
| Jinja2 字符串模板填 SQL | 模板直观 | 片段拼接容易带出引号与类型转义问题，失去 AST 级结构约束 |

SQL 静态审计为什么用 sqlglot（见 `exec/` 下审计模块）：

- `sqlglot` 把 SQL 解析成抽象语法树（Abstract Syntax Tree, AST）再按方言 `read` 解析，能精确检查
  语句类型、函数调用、表列引用，识别笛卡尔积。
- 纯正则黑名单会被注释、引号包裹、嵌套子查询绕过，项目历史渗透测试已验证过这类绕过。
- `sqlparse` 擅长分词和格式化，语法树语义深度不足，难以支撑多方言表引用与函数级审计。

## 第三部分 编排、Web 与模型网关

### S7 编排框架：LangGraph（为什么不是自研状态机 / LangChain / Dify / AutoGen）

代码锚点：[core/orchestrator/langgraph_engine.py](../../core/orchestrator/langgraph_engine.py)、
[core/orchestrator/nodes.py](../../core/orchestrator/nodes.py)、
[core/orchestrator/autonomy.py](../../core/orchestrator/autonomy.py)。

| 候选 | 长任务挂起/恢复 | 人工审批中断 | 并发子任务 | 结论 |
| --- | --- | --- | --- | --- |
| LangGraph（选定，`langgraph==1.2.12`） | `Checkpointer` + `SqliteSaver` 原生落盘 | `interrupt()` + `Command(resume=...)` 原生 | `Send` 扇出（fan-out）+ 子图 | 选定。需要的四种原语开箱可用，Pydantic state 直接支持 |
| 继续自研 StateGraph | 需自己实现快照存取与序列化 | 需自己维护挂起状态机 | 需自己调度并发与汇合 | 早期用过（六节点自研图），到需要持久化挂起与审批门时，补齐这些原语成本高于迁移 |
| LangChain LCEL 链 | 侧重链式组合，长流程状态机非其强项 | 需自行封装 | 并行批处理为主，不等同图分支汇合 | 链条式组合适合简单管道，本项目是多分支循环 + 审批挂起 |
| AutoGen / CrewAI | 偏角色对话式多智能体协作 | 可定制但非图状态原语 | 自由对话或角色分工 | 本项目希望步骤、路由、预算（`recursion_limit`）确定可控，角色式对话自治度高但难做确定性预算约束 |
| Dify / Coze / n8n 工作流平台 | 平台托管画布执行 | 平台表单节点 | 平台编排 | 适合业务人员搭流程；本项目核心要求契约、编译、护栏代码级自测和 CI 门禁，依赖外部平台拖拽后难以用 pytest 锚定内部状态 |

迁移过程的工程事实（有设计文档和设计评审可查证，面试讲这段能证明真懂）：

- 设计文档：[2026-09-24-agent-harness-evolution-design.md](../designs/2026-09-24-agent-harness-evolution-design.md) §4.3。
- 做法是三阶段灰度迁移：先把状态契约改为 LangGraph 可编译的 Pydantic schema（节点函数不改），
  加 `ORCHESTRATOR_ENGINE` 开关让旧自研引擎和 LangGraph 并存，双跑对比 golden 结果和 SSE 事件类型，
  验收通过后删除旧引擎和开关，收敛为单引擎。
- 收益实例：澄清与计划审批共用一个 `interrupt()` 原语，挂起状态经 `SqliteSaver` 持久化，
  服务重启后审批门不丢（自研内存图做不到）。
- 代价：`langgraph` 迭代快，精确 pin 版本号并写进 `requirements-dev.txt`，升级必须单独 PR 跑全量回归。

### S8 事件总线：保留自研九类事件，暂不直接用 LangGraph `stream_mode`

代码锚点：[core/orchestrator/events.py](../../core/orchestrator/events.py)。

- 现状：节点内部按自研 `events.py` 发射九类语义事件（规划、审批请求、工具进度、报告等），
  迁移到 LangGraph 时刻意没换成 `astream` 的 `stream_mode`。
- 理由：SSE 前端契约需要逐字节兼容，换事件源会让前端工作台整套渲染重写；自研事件只发射业务语义，
  不受图引擎流式格式调整影响（迁移设计 §4.2 决策 1）。
- 代价（面试被追问要如实承认）：当前流式是**步骤与事件级**推送，不是逐 token 吐字。
  逐 token 流式（对接 LangGraph `stream_mode="messages"`）在设计文档里列为后续增强，尚未实施。

### S9 Web 服务：FastAPI + uvicorn（为什么不用 Flask / Django / 自研 HTTP 服务）

代码锚点：[web/api.py](../../web/api.py)、[web/server.py](../../web/server.py)。

| 候选 | 与 Pydantic 契约的关系 | 流式与并发 |
| --- | --- | --- |
| FastAPI + uvicorn（选定） | 请求/响应模型直接复用 Pydantic | `StreamingResponse` 原生支持 SSE；同步阻塞 LLM/DB 调用经线程池调度（`run_in_threadpool`） |
| Flask | 需另配 marshmallow / pydantic 手工校验 | 可做 SSE，但异步与类型声明支持不如 FastAPI 直接 |
| Django / Django REST Framework | 围绕 ORM 与后台管理建模，本项目 SQL 由自研编译器出，不用 ORM | 框架偏重 |
| 早期自研 `ThreadingHTTPServer` | 路由、JSON 解析、鉴权分发手写 | 迁移前方案，HTTP 协议边界与中间件都要自己维护 |

为什么同步阻塞调用不全部改 `async def`：LLM 传输（`http.client`）和 DuckDB 驱动都是阻塞 IO，
编排层在 LangGraph 同步节点里执行；用 FastAPI 的线程池调度同步链路，比全仓改成 async 适配驱动更可控。

### S10 流式协议：SSE + `seq` 游标重放（为什么不用 WebSocket / 轮询）

代码锚点：[web/runs.py](../../web/runs.py)、[web/api.py](../../web/api.py)、
[web/static/app.js](../../web/static/app.js)。

| 候选 | 方向匹配 | 断线与刷新恢复 | 运维穿透性 |
| --- | --- | --- | --- |
| 服务发送事件 (Server-Sent Events, SSE)（选定） | 问数过程是服务端单向推步骤、客户端偶发回审批，匹配 SSE | 每帧带单调 `seq`，重连/刷新带 `?run_id=...&after=<seq>` 重放缓冲后实时续传（`web/runs.py`） | 普通 HTTP 长连接，代理兼容好 |
| WebSocket | 全双工 | 重连回放需自研协议 | 需升级协议，部分反向代理需额外配置 |
| 纯 HTTP 轮询 | 需反复发请求 | 自己做进度偏移 | 请求开销大、实时性差 |

缓冲上限与防泄漏：`AGENT_RUN_MAX_EVENTS`（默认 5000）防长任务事件无限堆积，`AGENT_RUN_MAX_RUNS` 限制
单进程保留 run 数，`thread_id` 绑定 `user_id:session_id` 防跨用户续传别人的事件。

### S11 模型网关：自研四协议适配 + 标准库 `http.client`

代码锚点：[providers/adapters.py](../../providers/adapters.py)、
[providers/factory.py](../../providers/factory.py)。

| 候选 | 协议覆盖方式 | 超时 / 重试 / 流式控制 | 结论 |
| --- | --- | --- | --- |
| 自研四协议适配 + `http.client`（选定） | OpenAI Chat、OpenAI Responses、Anthropic、Gemini 各写一个适配器，归一为 `UnifiedChatResponse` | 传输、流式逐行解析、异常分类全部可见可控，仅依赖标准库 | 选定 |
| OpenAI 官方 SDK | OpenAI 协议最完整，其他供应商走兼容端点 | 封装层内部行为需看源码 | 可用作 OpenAI 单家方案；多协议还是要适配，且不同供应商对 OpenAI 兼容字段支持不一 |
| litellm 统一网关库 | 供应商覆盖最广 | 超时、重试、流式聚合的内部逻辑封装较深 | 遇到流式读超时、中转站不支持 `stream_options` 等问题时排查链路长（`providers/usage.py` 专门处理了 `usage` 缺失记 `missing` 而不估算） |
| LangChain ChatModel 系列 | 与 LangChain 组件联动 | 每接一种协议引入对应 partner 包 | 模型调用层不想绑死编排框架的包结构 |

真实的传输层设计点（面试值得讲的具体细节）：

1. **供应商原生 SSE 流式 + 客户端聚合**：长报告生成耗时长，非流式请求容易触发读超时；
   改成流式接收片段再在客户端拼回完整文本做 JSON 解析（设计文档
   [2026-09-30-llm-streaming-transport-design.md](../designs/2026-09-30-llm-streaming-transport-design.md)）。
2. **握手期与流中期分开处理**：握手期（首字节到达前）允许按独立预算
   `PROVIDER_HANDSHAKE_TIMEOUT` 安全重试；一旦已经开始吐 token 再失败，不自动重发整个生成请求，
   避免重复计费与半截文本拼接错乱（设计文档
   [2026-10-05-llm-handshake-retry-design.md](../designs/2026-10-05-llm-handshake-retry-design.md)）。
3. **阻塞 IO 线程模型**：`http.client` 同步阻塞调用配合线程池使用，简单可控。
   代价是没用上 HTTP/2 与跨请求长连接池，单机并发（`MAX_CONCURRENT_QUERIES` 默认 4）规模下够用。

## 第四部分 数据库、驱动与执行护栏

### S12 默认分析引擎：DuckDB（为什么默认不用 MySQL / SQLite / PostgreSQL / ClickHouse）

代码锚点：[exec/engine/duckdb_adapter.py](../../exec/engine/duckdb_adapter.py)、
[mock/init_duckdb.py](../../mock/init_duckdb.py)、[config/settings.py](../../config/settings.py)
（`DB_BACKEND` 默认 `duckdb`，`DB_PATH` 为项目根目录 `analytics_sandbox.duckdb`）。

先分清两个存储角色，避免把问题问混：
**分析查询引擎**负责数仓表的 `GROUP BY`、多表关联、窗口聚合和趋势补零；
**应用状态存储**负责会话记忆、登录态、限流计数和 LangGraph 执行快照。
本项目分析引擎默认用 DuckDB，而应用状态存储本身就在用 SQLite（`STATE_STORE_DB`、
`ORCHESTRATOR_CHECKPOINT_DB`，见 S23）。所以「为什么分析查询不用 SQLite」不是否定 SQLite，
而是两种负载不匹配同一份引擎。

| 候选 | 存储与执行模型 | 本地启动成本 | 在本项目的适配点与结论 |
| --- | --- | --- | --- |
| **DuckDB**（默认选定） | 嵌入式**列式**分析引擎，向量化执行；原生窗口函数、`generate_series`、时间分桶与日期补零 | `pip install duckdb` 即可，单文件进程内打开，无需起服务、建账号 | 默认引擎。`python -m mock.init_duckdb` 生成单文件后立即查；golden 期望 SQL 与快照哈希都锚定它 |
| **SQLite** | 嵌入式**行式**事务引擎；支持窗口函数和 CTE，但存储布局与执行器面向按行读写的事务负载设计 | 零部署（Python 标准库自带） | 不适合作为聚合分析默认引擎：多表扫描与汇总不走列式向量化路径。在本项目负责状态 KV 与 `SqliteSaver`（S23），各管各的负载 |
| **MySQL**（不作为默认） | InnoDB 行式存储，面向在线事务；MySQL 8 支持窗口函数与 CTE | 需安装/启动 MySQL 服务端，初始化账号、库表与字符集配置 | 作为可切换后端保留并跑 CI parity，命中简历初筛常见关键词；不设为默认是因为本地首次跑通要多维护一个数据库服务 |
| **PostgreSQL**（不作为默认） | 行式存储为主，SQL 与窗口能力完整 | 需安装/启动服务端并配置连接与权限 | 与 MySQL 同理：作为可切换后端保留，通用后端代表性比 Hive 强，但本地默认仍选零服务的 DuckDB |
| **ClickHouse**（不作为默认） | 服务端列式 OLAP，面向大规模明细扫描与高吞吐分析服务 | 需起 ClickHouse 服务容器并灌数，CI 单开 `clickhouse-parity` | 分析能力与 DuckDB 同类，但本地演示和离线评测引入常驻服务成本高；适合作为服务端 OLAP 后端代表而非零配置默认项 |
| pandas 读进内存算 | 进程内 DataFrame 计算 | 零服务 | 不负责 SQL 方言生成、关联执行计划扫描预检和只读护栏，不能替代执行引擎层 |

选 DuckDB 作默认的四个直接原因（面试按这四条讲，不讲「越冷门越高级」）：

1. **负载类型对得上**：智能问数生成的是聚合、窗口、分组和趋势查询，列式向量化引擎就是处理这类 SQL 的；
   事务型行存引擎（MySQL / SQLite）也能跑出结果，但默认引擎要服务的是分析负载。
2. **零服务 + 结果可复现**：数据文件固定在 `analytics_sandbox.duckdb`，配合 `AS_OF_DATE = 2025-12-31`
   与随机种子 `42`（见 S26），换台机器 clone 下来不用装数据库服务就能重建同一份数仓、跑出同一份快照哈希。
   golden 的期望 SQL 字符串固定锚定 DuckDB 方言，保证评测基线唯一。
3. **SQL 由编译器生成，换默认引擎不等于推翻系统**：模型只产 DSL，MySQL / PostgreSQL / ClickHouse
   都能通过 `DB_BACKEND` 切过去跑同一批查询（见 S13），DuckDB 只是「本地默认 + 评测锚点」。
4. **版本上界主动锁在 `<2.0`**（`requirements.txt`）：2026-10-22 CI 事故中 DuckDB 2.0 把部分聚合计划
   折叠成单算子，导致 `EXPLAIN ANALYZE` 缺算子行数、扫描预检熔断静默失效（详见 S2）。锁定有实测事故依据，
   不是为了追新。

外部生态证据（支撑「DuckDB 不是野路子」，不支撑「它比 MySQL 更常见」这类过度说法）：

- **治理与开源属性稳定**：按 [DuckDB 官方 FAQ](https://duckdb.org/faq)，DuckDB 采用 MIT 许可证，
  知识产权归非营利 DuckDB 基金会持有；核心团队所在的 DuckLabs 于 2026 年 9 月加入 AWS 后，
  项目知识产权与开源归属不变。
- **数据工具链有真实集成**：同一份官方 FAQ 把 `dbt-duckdb` 列为官方关联项目；商业公司 MotherDuck
  的云分析平台直接构建在 DuckDB 之上。说明它不是个人玩具项目，而是数据工程与 BI 工具链里的常见组件。
- **Python 本地分析正是它的主流用法**：DuckDB 官方 2024 年 500+ 人用户调查
  （[DuckDB User Survey Analysis](https://duckdb.org/2024/10/04/duckdb-user-survey-analysis)）显示，
  73% 受访者使用 Python API，87% 在笔记本电脑上运行 DuckDB——与本项目「Python 进程内嵌分析引擎」用法一致。
- **诚实边界**：在通用 CRUD 个人项目里 MySQL/SQLite 确实比 DuckDB 常见；DuckDB 不作为简历机器初筛的
  主力关键词（初筛关键词策略见 S13 与[基座与后端策略说明](baseline-and-backend-strategy.md)），
  它的价值在默认引擎选型合理、本地可复现、面试能讲清列存/行存差别。

### S13 多后端矩阵：EngineAdapter 协议 + dialect 渲染层分离

代码锚点：[exec/engine/base.py](../../exec/engine/base.py)、
[exec/engine/normalize.py](../../exec/engine/normalize.py)、
[compiler/dialect/mysql.py](../../compiler/dialect/mysql.py)。

支持 DuckDB / MySQL / PostgreSQL / ClickHouse / Hive 五种后端，靠两条边界把差异压住：

- **SQL 文本差异**放 `compiler/dialect/`（五种方言渲染器），编译器核心产逻辑结构。
- **运行时差异**（连接、超时取消、计划解析、异常归一、物理列读取、类型归一）放 `exec/engine/` 各 adapter。

为什么不用 SQLAlchemy 一套抽象解决所有后端：本项目要做的很多事 SQLAlchemy 不管，例如物理列权限收窄、
`EXPLAIN` 计划文本解析做扫描行预检、超时后主动取消连接、Hive 通过 HTTP transport 查询、
ClickHouse 取消语义尽力而为。这些能力各引擎差异大，用薄接口 `EngineAdapter` 显式声明比藏在通用 ORM 后面诚实。

golden 一致性策略（`docs/guides/quality.md` 与 CI 有门禁）：

- golden 的期望 SQL 字符串固定锚定 DuckDB 方言；
- 其余四个后端各自在 CI 服务容器里跑 `tests/test_*_backend_parity.py`，比较执行结果与 DSL 契约一致性，
  防止方言渲染分支写错。

五后端保留策略（2026-12-28 结论，详见
[基座稳定性与后端策略说明](baseline-and-backend-strategy.md)）：

- **代码五个全留，不删 adapter**：`exec/engine/__init__.py` 的 `_ADAPTER_FACTORIES` 用
  `_lazy_factory` 惰性 import 非 DuckDB adapter，未装对应驱动且默认走 DuckDB 时不会被 import，
  保留代码的运行时成本接近零；删掉则会牵动护栏、mock DDL、前端、测试与 CI，属于无收益重构。
- **简历关键词与代码保留分开处理**：机器/AI 初筛读的是简历文字，不读仓库目录。简历数据库栏写
  `MySQL / PostgreSQL / ClickHouse / DuckDB`（MySQL、PostgreSQL 吃通用岗初筛；ClickHouse 吃数据问数岗与
  「Hive/Spark/Doris/ClickHouse 至少一种」要求；DuckDB 讲默认选型），**Hive 不写成简历亮点**，
  保留在代码里作为「方言与驱动差异收敛在 adapter 层」的验证实例。
- 一致性红线：简历写上去的每一种后端，仓库里都必须有真实 adapter 和可运行的 parity 证据，不能只堆名词。

### S14 数据库驱动选型（连 Windows 装包问题都能答上来）

驱动声明都在 [requirements.txt](../../requirements.txt)，各期设计文档有逐项对比表。

| 后端 | 选定驱动 | 否决的主要候选与硬理由 |
| --- | --- | --- |
| MySQL | `pymysql>=1.1.1,<2` | `mysqlclient` 是 C 扩展，Windows 与部分 CI 环境需编译工具链；PyMySQL 纯 Python 免编译，读超时参数配合看门狗可控（design D15） |
| PostgreSQL | `psycopg[binary]>=3.2,<4`（psycopg3） | `psycopg2` 已进维护模式；`asyncpg` 全异步模型与同步线程看门狗架构不匹配；`pg8000` 纯 Python 性能偏弱。psycopg3 有二进制 wheel 免编译、可按 SQLSTATE 归一异常（[design](../designs/2026-10-26-postgres-backend-design.md) §S1） |
| ClickHouse | `clickhouse-connect>=0.7,<1.0` | `clickhouse-driver` 走原生 TCP 9000 但维护节奏慢、灌数与取消成本高；`clickhouse-connect` 是官方主推 HTTP 8123 客户端，Arrow 批量 `insert_df` 快，wheel 全平台免编译（[design](../designs/2026-10-26-clickhouse-backend-design.md) §S1） |
| Hive | `pyhive>=0.7,<1` + `thrift`，强制 `transport='http'` | 这是最典型的环境约束案例：SASL 认证通道依赖 `sasl` 包，Windows 无官方 wheel 需本地 C 编译，装不上。HTTP transport 走纯 HTTP 避开 SASL，CI 锚定 Hive 4.0.0。代价是 `PyHive` 维护较慢（0.7.0 较早），所以上界 pin `<1` 并预留 fork 预案（`requirements.txt` 注释与[二十五期设计](../designs/2026-10-27-hive-backend-design.md)） |

### S15 执行护栏与资源治理：预检 + 取消 + 硬上限

代码锚点：[exec/guards.py](../../exec/guards.py)、
[exec/audit.py](../../exec/audit.py)、
[exec/engine/watchdog.py](../../exec/engine/watchdog.py)、
[exec/pool.py](../../exec/pool.py)。

| 机制 | 作用 | 为什么不靠单一手段 |
| --- | --- | --- |
| 执行前 SQL AST 审计 | 非只读语句、黑名单函数、笛卡尔积直接拒绝（REJECTED） | 在接触数据库前拦结构性风险 |
| 扫描行两段预检（`SCAN_PRECHECK_TWO_STAGE=1`） | 先 `EXPLAIN` 拿估算行数，估算 × 安全系数 SF（默认 32）小于阈值就跳过；否则跑 `EXPLAIN ANALYZE` 实测扫描行数，超 `MAX_SCAN_ROWS` 熔断 | 每条 SQL 都跑实测预检等于把查询先执行一遍，太亏；纯估算又可能低估（校准实测最大低估约 3.21 倍，见 [二十六期设计](../designs/2026-10-27-scan-precheck-two-stage-design.md)） |
| 扫描预检缓存 + TTL（默认 300 秒） | 同一 SQL 自愈重试不重复 `EXPLAIN ANALYZE` | 缓存设 TTL 和审计采样（`SCAN_PRECHECK_AUDIT_RATE`），防数据涨上来后旧缓存低估行数导致熔断静默失效 |
| 超时看门狗 | 超时按引擎能力取消（DuckDB `conn.interrupt()` 等）并回收/丢弃连接 | 单靠线程 `join(timeout)` 杀不掉阻塞在 C 扩展里的查询线程 |
| `MAX_RESULT_ROWS` 硬上限 + 结果行数 WARNING | 限制返回给模型与前端的数据量 | 无界输出先记 WARNING 不直接拒答（符合 AGENTS.md「无界输出只 WARNING」原则），行数上限兜底 |

## 第五部分 RAG、记忆与 AI 可靠性

### S16 检索与 RAG：为什么现在只有 TF-IDF 口径检索，不上向量数据库（必背题）

代码锚点：[agent/rag.py](../../agent/rag.py)、
[agent/glossary.py](../../agent/glossary.py)、
[config/semantic.json](../../config/semantic.json)。

决策依据文档：[2026-11-01-rag-adoption-decision-analysis.md](../designs/2026-11-01-rag-adoption-decision-analysis.md)。

| 候选 | 实现 | 本项目的判断 |
| --- | --- | --- |
| bigram + TF-IDF 稀疏向量余弦检索口径词条（当前选定） | 中文按相邻二字切 bigram，IDF 平滑后算余弦，叠加别名/标题命中加权；按身份过滤越权词条 | 当前用于「某指标口径怎么算」这类口径问答，零外部模型、零向量库、跨机器结果完全一致 |
| 向量数据库（Milvus / Chroma / pgvector）+ Embedding + Reranker | 文本切块、向量化、ANN 召回、交叉编码器重排 | 当前不引入，原因见下三条 |
| 纯关键词 `in` 匹配 | 子串包含 | 同义改写召回差，已被 TF-IDF 替代 |

决策文档里不上向量库 / 文档 RAG 的三条硬理由（讲这三条比背 RAG 八股有用）：

1. **规模没到需要检索收窄的程度**：语义目录总共 60 个登记字段（`semantic.catalog.COLUMNS` 实测），
   全量字段说明放进 Planner 提示词完全装得下。做检索反而可能漏掉该用的字段。
2. **外挂文档库会制造第二个业务事实源**：指标口径的唯一来源是 `config/semantic.json`。
   如果另建一套文档知识库讲口径，文档和 `semantic.json` 一旦不一致，检索命中过期文档不会报错，
   但算出来的口径就错了。
3. **概率性检索与确定性约束冲突**：问数链路的字段和口径必须来自登记的目录。检索错召回一段口径描述
   喂进 Planner，最后很难区分是模型自己理解错还是检索带进来的。

同时要说清「这不是永久不做 RAG」，文档已写明两个触发条件和已批准形态：

- 字段规模大到目录全量注入超过 Planner 上下文预算约三分之一（预估阈值 300+ 字段）时，做**语义链接**
  （schema linking）：按字段元数据建向量索引，召回的只是目录内字段引用，不引入目录外事实。
- Planner 一次编译成功率偏低时，独立先做 **golden 少样本检索**：拿 `eval/golden_dataset.json` 里已有的
  「问题 → DSL」配对，按相似度取 top-k 作为 few-shot 注入提示词。索引对象是自家金标对，不含新业务事实，
  是文档里认定与架构零冲突的 RAG 形态。
- 若未来做业务文档问答，作为独立功能面开放，检索结论不得回流改 `semantic.json` 口径，取数照旧走执行层。

面试参考答法（约 40 秒，口语自然）：

> 这个项目里口径问答做了检索，用的是字符 bigram 加 TF-IDF，没有上向量数据库。这是专门写过决策分析
> 权衡后的结果：语义目录只有 60 个字段，全量放进提示词装得下，向量检索收窄没有收益；另外我更在意
> 指标口径只有一个来源，如果外挂一套文档库讲口径，文档和语义配置不一致时不会有报错，算出来的数就偏了。
> 但也留了升级口子，比如字段涨到几百个要做字段召回，或者要做相似问题 few-shot 示例检索来提准，
> 那种只检索目录内引用或自家评测对的形态和现在的契约架构不冲突。

### S17 输出约束与容错：JSON Mode + 契约校验 + 有界自愈（对比约束解码 / Instructor）

代码锚点：[agent/llm.py](../../agent/llm.py)、
[agent/pipeline.py](../../agent/pipeline.py)、
[agent/semantic_check.py](../../agent/semantic_check.py)、
[core/orchestrator/grounding.py](../../core/orchestrator/grounding.py)。

| 候选 | 保障层 | 适用边界 | 结论 |
| --- | --- | --- | --- |
| JSON Mode 抹平 + Pydantic 严格校验 + 精确错误回喂重写（选定） | 供应商 JSON 输出模式尽量约束格式，客户端契约兜底 | 跨四协议、跨云端与本地模型都能用 | 选定 |
| 纯 Prompt 要求「只输出 JSON」 | 只靠模型自觉 | 小模型常夹带 Markdown 代码围栏或解释文字 | 不够，JSON Mode 与客户端解析清洗必须加 |
| 约束解码（Outlines、llama.cpp GBNF 文法、vLLM guided decoding） | 推理引擎层在采样 token 时硬性限定合法字符 | 本地可控推理后端上非常强，几乎保证 schema 合法 | 本项目没绑死单一本地推理引擎，网关要兼容云端多供应商，因此没把编译链建在约束解码上；若后端固定 vLLM/Ollama，叠加它是正交增强 |
| Instructor 库 | 基于 Pydantic 的重试封装 | 主要封装 OpenAI 兼容客户端的重试循环 | 理念一致（Pydantic 报错回喂），项目自写后能把编译器错误、SQL 审计拒绝原因、提升闸门缺失清单一起喂回，粒度比纯 schema 报错更细 |

自愈与诚实边界（面试常追问「模型一直错怎么办」）：

- 编译错、执行错、审计拒绝原因进 `error_context` 喂回重规划，重试有上限（`SQL_SELF_HEAL_MAX_RETRIES`）。
- Grounding 数值溯源：报告里的关键数字要能在 SQL 结果里找到出处，重试上限 1 次，超阈值降级到确定性模板渲染
  （规则拼报告，不再让 LLM 自由发挥），详见 [core/orchestrator/grounding.py](../../core/orchestrator/grounding.py)
  与 `present/explain.py`。
- 意图路由不信模型自报：意图由确定性规则与分类器判定（[agent/router/intent_router.py](../../agent/router/intent_router.py)、
  [core/orchestrator/intent.py](../../core/orchestrator/intent.py)），防止「模型说它是闲聊」绕过检查。
- 多轮澄清仍有歧义：带 `assumptions`（假设说明）作答，不静默猜口径；确实超出能力才拒答并说明原因。

### S18 多轮对话记忆：记结构化 DSL 状态（为什么不是拼历史聊天记录）

代码锚点：[agent/memory.py](../../agent/memory.py)、
[agent/slotfill.py](../../agent/slotfill.py)。

| 候选 | 多轮指代处理 | 主要风险 | 结论 |
| --- | --- | --- | --- |
| 保存上一轮成功执行的 `last_dsl`，按增量合并（选定） | 「那华南呢」继承指标与时间、替换地区过滤；「按天看趋势」走 drilldown；出现新指标词判定话题切换重置 | 规则覆盖不到的复杂指代回退为重新解析或澄清 | 选定，继承结果再过权限与编译护栏 |
| 把最近 N 轮聊天文本直接拼进 Prompt | 模型自己理解上下文 | 模型容易把上一轮的省份过滤漏带或多带，Token 随轮数线性涨 | 可控性不如显式 DSL 状态合并 |
| LLM 摘要历史（Conversation Summary Memory） | 压缩长对话 | 摘要把数字或过滤条件改写的概率始终存在 | 问数对精确值敏感，不适合把过滤条件交给摘要改写 |
| 向量记忆库召回历史片段 | 跨长周期检索旧事 | 召回到旧口径或旧地区条件污染当前查询 | 与确定性口径冲突，未采用 |

两个能体现工程细节的点：

- **RLS 防重复注入与防越权**：落盘的 `last_dsl` 含已经注入的行级权限过滤；继承合并前先用
  `strip_rls_filters` 剥掉旧 RLS，合并完再交给 `security.guard.apply_policy` 统一注入一次，
  避免拼出 `province='广东' AND province IN ('广东',...)` 这类冗余谓词，也防止拿 A 用户的行权限套到 B 用户头上。
- **会话强隔离**：`SessionStore.get` 必须同时匹配 `session_id` 和 `user_id`，跨用户读取直接返回 `None`，
  可选落 SQLite（`STATE_STORE_DB`）持久化，TTL 默认 1800 秒。

### S19 沙箱与归因技能：确定性边界优先

代码锚点：[core/sandbox/ast_guard.py](../../core/sandbox/ast_guard.py)、
[core/sandbox/backends.py](../../core/sandbox/backends.py)、
[core/retrieval/parquet_ref.py](../../core/retrieval/parquet_ref.py)、
[core/skills/shapley.py](../../core/skills/shapley.py)。

沙箱选型对比：

| 候选 | 隔离强度 | 运维成本 | 结论 |
| --- | --- | --- | --- |
| AST 静态守卫 + 模块白名单受限 runner，执行后端可选 subprocess（默认）/ Docker（选定） | AST 挡危险 import 与属性访问；Docker 模式加 `--net=none --cap-drop=ALL` 断网降权 | 默认本地起子进程零依赖；装 Docker 可升级容器隔离 | 选定 |
| 直接在主进程 `exec()` 模型写的代码 | 无 | 低 | 否决。模型生成代码一次死循环或读环境变量就波及主服务与密钥 |
| nsjail / firejail / gVisor | 系统级强隔离 | Linux 内核依赖强，Windows 本机不可用 | 当前 Windows 本地定位不匹配 |

面试必问的诚实点：

- **不要吹 Python AST 沙箱是绝对安全边界**。Python 对象模型复杂，纯 AST 检查存在绕过面。项目的处理是
  纵深防御：沙箱里禁网络、禁 `connect`/`database` 调用，取数权只在执行层；数据以只读物化文件传入，
  强隔离依赖 Docker 后端，Docker 不可用时按配置如实降级子进程并记日志，文档不宣称绝对隔离。

为什么子任务数据交换用 Parquet 物化（`ParquetRef`，带 sha256 文件名）：

- CSV 会丢列类型（Decimal、日期、NULL 语义变形），pickle 反序列化可执行任意代码（RCE 风险）。
- Parquet 保留类型与列式压缩，文件内容哈希做命名可审计；pyarrow 只在沙箱与分析侧使用，不进核心取数主依赖。

归因技能为什么自研算法而不用 scipy / statsmodels / Prophet：

- [core/skills/](../../core/skills/decomposition.py) 下熵下钻、指标分解树、Shapley、DTW / Holt-Winters
  用 numpy + 标准库实现，测试用解析解对拍结果，行为确定、不依赖 LLM 现场写统计代码。
- 诚实边界（避免面试被拆穿夸大）：2026-10-28 的代码冗余审计
  （[报告](../reviews/2026-10-28-audit-code-redundancy.md)）指出过 `core/skills` 部分技能在主链路调用面有限。
  面试时把它们定位成「为归因分析准备的确定性技能包，部分已在分析/工具链路接入，覆盖广度仍在扩展」，
  不要说成「每次问数都跑 Shapley」。

## 第六部分 认证、密钥与数据权限（反映 A1 替换后现状）

### S20 身份认证：JWT + Session 双轨，PyJWT 签发验签

代码锚点：[auth/tokens.py](../../auth/tokens.py)、
[auth/session.py](../../auth/session.py)、
[auth/gateway.py](../../auth/gateway.py)、
[auth/identity.py](../../auth/identity.py)、
[docs/guides/security.md](security.md)。

令牌形态对比：

| 候选 | 优点 | 短板 | 结论 |
| --- | --- | --- | --- |
| JWT（API）+ 服务端 Session（浏览器页面）双轨（选定） | API 客户端用 `Authorization: Bearer` 无状态携带；页面会话服务端可主动吊销（`revoke`） | 要维护两套入口 | 选定。撤销需求强的页面走 Session，程序化调用走 JWT |
| 纯 JWT | 服务端不用查会话表 | 签发后在过期前难以主动作废（除非上黑名单 Redis） | 页面退出登录无法立即让 token 失效 |
| 纯 Session + Cookie | 吊销简单 | API 与脚本调用要管 Cookie 罐 | 工具型调用不方便 |
| 完整 OAuth2 / OIDC 授权服务器 | 标准三方授权、刷新令牌体系完整 | 自建授权服务或接 Keycloak 运维成本大 | 单机单应用不需要完整三方授权体系 |

JWT 算法与库的选择（A1 直接改写的内容）：

- **选 PyJWT 替代自研拼接**：`auth/tokens.py` 现在只做载荷组装与包装 `TokenError`，签名、Base64URL 编码、
  算法白名单由 PyJWT 完成。自研手写 JWT 虽然逻辑简单，但标准库实现更经得起边界输入考验，也不用向面试官
  解释「为什么连 JWT 都自己写」。
- **HS256（对称密钥）而非 RS256（非对称公私钥）**：签发方和验签方是同一个后端进程，共享
  `AUTH_JWT_SECRET`；RS256 适合「认证中心签发、多个微服务只拿公钥验签」的分布式场景，单机项目用 RS256
  只增加密钥对管理负担。
- **权限不信 token 载荷**：`token` 里只有 `sub`（用户名）和标准时间声明，principal（数据权限主体）与
  role 每次请求由 `auth/gateway.py` 从 `IdentityStore` 重新查出。即使有人改 `role` 字段也签不过签名，
  且设计上根本不去读。
- **不验 `jti` 黑名单的诚实口径**：token 带 `jti` 用于日志追踪，但没有建 Redis 黑名单做单个 token 主动吊销；
  需要强撤销的场景走 Session 通道。TTL 默认 3600 秒。
- **登录口令哈希 PBKDF2-SHA256（200,000 次迭代，`hashlib.pbkdf2_hmac`）**：对比 `bcrypt` 与 `Argon2id` 时，
  Argon2id 抗 GPU 暴力破解能力更强，是当下首选推荐；PBKDF2-SHA256 在 Python 标准库内置（不用装 C 扩展），
  存储格式自带随机盐与迭代次数（`pbkdf2_sha256$200000$<salt>$<hash>`），方便以后调迭代数或换算法。
  面试可坦承：个人本地工具按 OWASP 常见基线选 PBKDF2 控制依赖，生产高安全场景优先升级 Argon2id。

### S21 API Key 落盘加密：cryptography AES-256-GCM（「你重构过什么技术债」标准素材）

代码锚点：[providers/crypto.py](../../providers/crypto.py)、
[providers/store.py](../../providers/store.py)、
[评审报告](../reviews/2026-12-28-pr-review-standard-crypto-jwt.md)。

| 候选 | 实现 | 评价 |
| --- | --- | --- |
| `cryptography` 库 AESGCM（AES-256-GCM）（当前选定） | AEAD 认证加密一体化，每条密文 12 字节随机 nonce，自动带完整性标签，AAD 绑定用途 | 标准密码学原语，构造经过广泛审计 |
| 早期自研：HKDF + HMAC 计数器流加密 + 手动 Encrypt-then-MAC（`enc1$`） | 用 `hmac`/`hashlib` 拼流密钥与 MAC | 数学构造思路本身合规（有随机 nonce、有域分隔、恒定时间比对），但属于「不该自己写的通用密码学」，长期维护成本高，面试易遭质疑 |
| 不加密只设文件权限 | 文件系统 ACL 限制读写 | 仓库误提交或备份外泄时直接暴露明文 Key |

为什么改、怎么改（这是可以完整讲成 1 分钟故事的点）：

1. 触发原因：「省一个第三方依赖」不值得拿自研密码算法去换，安全基础设施应当用主流库。
2. 选型 AESGCM 而非手写 CBC 填充分块：AEAD 模式把「机密性 + 篡改检测」绑定在一起，不会漏掉认证环节。
3. 迁移兼容：磁盘上旧 `enc1$` 密文保留旧解密函数读取，`ProviderStore` 加载时发现旧格式就标记迁移，
   解密后用新算法重加密为 `enc2$` 原子写回；历史明文 Key 同样自动加密。用户不需要重填 API Key。
4. 主密钥仍取 `PROVIDERS_ENC_SECRET`（缺省回退 `AUTH_JWT_SECRET`）经 SHA-256 归一成 32 字节。
   没有接入 KMS / HashiCorp Vault：单机本地定位引入外部密钥服务不成比例。

### S22 数据权限：RLS 与禁列在编译/安全视图层注入（为什么不靠查完再过滤）

代码锚点：[security/scope.py](../../security/scope.py)、
[security/guard.py](../../security/guard.py)、
[security/views.py](../../security/views.py)、
[security/policy.py](../../security/policy.py)。

| 层级 | 做法 | 对比替代方案 |
| --- | --- | --- |
| 生成前收窄 | 按主体权限把可见表和字段子集写进提示词（`security/scope.py`） | 减少模型乱点不存在权限的字段，降低自愈轮次 |
| 编译期强制注入 RLS | 行过滤条件由服务端策略 `apply_policy` 加进 DSL 再编译 SQL | 模型改 Prompt 越狱也没用，因为 SQL 是编译器拼的，WHERE 条件不来自模型自由文本 |
| 禁列物理隔离 | 用会话级安全视图 / 物理投影排除敏感列（`security/views.py`） | 如果只是在 SQL 结果出来后在 Python 里删列，敏感数据已经被捞进内存，且聚合 SUM 泄露金额 |
| 执行前 AST 审计复核 | 检查最终 SQL 是否引用禁表/笛卡尔积/非只读 | 多一道独立于模型的静态检查 |

为什么不直接用 PostgreSQL 原生 RLS：

- 默认引擎 DuckDB 以及 Hive / ClickHouse 对原生 RLS 的支持程度不同，业务权限若绑死在 Postgres 上就无法跨后端。
- 应用侧 RLS（编译期注入 + 安全视图）把规则集中放在 `security/policy.py` 配置里，五个后端共用一套策略；
  代价是安全性依赖「所有查询都必须经过编译器与执行门面」，所以 AGENTS.md 同时规定禁止绕过管道直接执行 SQL。
- 过滤下推到 SQL 的好处：只让数据库扫描有权限的行，网络传输、内存驻留、Parquet 物化都不含越权数据。

## 第七部分 状态存储、前端与可视化

### S23 状态持久化：可选 SQLite KV + SqliteSaver（为什么不上 Redis）

代码锚点：[persistence/kvstore.py](../../persistence/kvstore.py)、
[agent/memory.py](../../agent/memory.py)、
[core/orchestrator/langgraph_engine.py](../../core/orchestrator/langgraph_engine.py)、
[exec/query_cache.py](../../exec/query_cache.py)。

| 候选 | 多进程共享 | 部署成本 | 结论 |
| --- | --- | --- | --- |
| 默认进程内存 + 配置路径后落 SQLite（选定） | 单文件多进程可读写（会话/澄清槽位/限流/登录会话各自开关：`STATE_STORE_DB`、`AUTH_SESSION_DB`） | 零额外服务 | 选定，与「本地默认零依赖启动」定位一致 |
| Redis | 分布式共享与 TTL 原语强 | 必须常驻 Redis 服务 | 单机工具引入 Redis 运维成本大于收益；多实例生产扩容时可在现有接口上换 Redis |
| PostgreSQL 存状态 | 事务强 | 复用业务库但增加耦合 | 非默认场景 |

面试容易问「图状态存哪」：LangGraph 的图执行快照由 `langgraph-checkpoint-sqlite`（`SqliteSaver`）存，
配置 `ORCHESTRATOR_CHECKPOINT_DB` 落盘；业务侧多轮问数继承用的 `last_dsl` 由 `SessionStore` 存。
两者分开（迁移设计 §4.2）：前者是图引擎执行断点，后者是给用户展示「已继承上一轮指标」的业务记忆。

查询结果缓存默认关闭（`QUERY_CACHE_ENABLED=0`）：权限主体和数据时间口径一旦隔离没做好，缓存最容易造成
「A 用户查到 B 用户数据」或「改了筛选还返回旧数」，所以宁可默认关，开启时也按主体隔离加 TTL。

### S24 Web 前端：主工作台原生 JS 零构建，架构画布单独用 React + TypeScript

代码锚点：[web/static/app.js](../../web/static/app.js)、
[architecture-ui/package.json](../../architecture-ui/package.json)。

主工作台（`web/`）：

- 原生 JS + CSS，不跑 npm 构建，第三方库（ECharts、PrismJS）直接 vendored 放在静态目录。
- 理由：页面核心是聊天时间线、SSE 增量追加、审批卡片和少量图表。引入 React/Vue + npm 依赖树后，
  构建链、包安全审计、前后端构建联动都要维护。工作台用窗口化虚拟渲染限制长会话同时挂载的 DOM 节点数。
- 替代对比：React/Vue + 组件库在表单复杂的 CRUD 后台更强，本项目交互密度没到非组件化不可的程度。

独立架构画布（`architecture-ui/`）为什么用 React 19 + TypeScript + Vite + `@xyflow/react`：

- 它的功能是大规模节点/连线的画布图交互（拖拽缩放、上下游高亮、分层显隐、自动布局），直接采用专门的
  图组件库 `@xyflow/react` 比自己用原生 DOM 写连线图省大量工作。
- 它是独立静态站点，构建后由 CI 部署到 GitHub Pages，**不进主 Python 服务运行时**。所以被问
  「你不是零前端框架吗怎么还有 React」时直接说明两者的边界即可。

### S25 图表推荐与导出：确定性规则推荐 + openpyxl 真 xlsx

代码锚点：[present/viz.py](../../present/viz.py)。

- **图表推荐不让 LLM 拍板**：`present/viz.py` 根据维度数量、时间粒度、数值列属性按确定性规则评分，
  输出默认图表和按适配度排序的 `candidates` 候选集（`status` 与原因一并给出），用户可切换（issue #24）。
  对比让 LLM 直接指定图表类型：规则结果稳定可单测、不会出现把单行汇总画成饼图还无法解释的随机性。
  对比 Vega-Lite 声明式语法：Vega-Lite 适合复杂可视化描述，但当前前端已用 ECharts，候选集契约已够。
- **真 xlsx 导出用 `openpyxl`**：替代早期把 CSV 改个 `.xlsx` 后缀的做法（issue #28 专门修过这个假 Excel 问题）。
  不直接用 `pandas.DataFrame.to_excel` 因为它底层仍调 openpyxl，直接调 openpyxl 可精确控制表头、列宽与格式。
  PDF 导出选 CSS 打印样式走浏览器打印，不引入 WeasyPrint（要系统级 Pango/Cairo 动态库，Windows 部署麻烦）。

## 第八部分 评测、质量工具与 CI/CD

### S26 评测体系：Golden Dataset 分层断言（为什么不用 LLM 当裁判）

代码锚点：[eval/eval_runner.py](../../eval/eval_runner.py)、
[eval/intent_eval.py](../../eval/intent_eval.py)、
[eval/boundary_eval.py](../../eval/boundary_eval.py)、
[eval/rebuild_golden.py](../../eval/rebuild_golden.py)、
[mock/init_duckdb.py](../../mock/init_duckdb.py)。

| 候选 | 判定依据 | 稳定性与成本 | 结论 |
| --- | --- | --- | --- |
| Golden Dataset：契约断言（DSL 等价 + SQL 归一化相等）+ 快照断言（结果集差分 + sha256）（选定） | 硬期望答案 | 完全确定性，零额外模型调用成本，CI 每次可跑 | 选定 |
| LLM-as-a-Judge 让大模型给回答打分 | 模型主观判断语义对不对 | 同一答案两次评分可能不同，要花 API 费用；对数字口径偏差容易漏判 | 适合开放文本主观质量，本项目问数有精确数值与结果集，不必用概率裁判判概率输出 |
| 只写单元测试 | 函数级断言 | 覆盖不到「自然语言 → 字段 → SQL → 数值」跨层口径错配 | 与 golden 互补，不单靠单测 |

确定性保障（AGENTS.md 的锚点纪律，面试官追「怎么保证评测本身可复现」时答这几条）：

- 时间锚点 `AS_OF_DATE = 2025-12-31`（数据域 2021-01-01 至 2025-12-31），随机种子 `42`。
- 数仓由 [mock/init_duckdb.py](../../mock/init_duckdb.py) 用单个 rng 顺序消费确定性生成，不依赖外部真实数据
  （避免隐私与许可风险，任何人 clone 下来跑出来的行数与指纹一致）。
- 评测分两档：`--pipeline oracle` 用 golden 里的标准 DSL 直接喂编译器，检验「编译器和数仓本身没坏」；
  `--pipeline agent` 走真实模型或规则兜底链路，检验「端到端答得对不对」。两档分开才能区分锅在编译器还是模型。
- 意图路由评测与能力边界评测单独跑，因为「答非所问」「该拒答时拒答」不能只看 SQL 字符串对不对。

### S27 质量工具：black + ruff + pytest（为什么不用 flake8 组合 / 为什么没开 mypy）

代码锚点：[pyproject.toml](../../pyproject.toml)。

- **ruff 替代 flake8 + isort + pyupgrade + 部分 pylint 插件**：单一 Rust 二进制速度快，规则集在
  `pyproject.toml` 明确圈定（`E, F, W, I, UP, B, C4, RUF`），团队配置一个表就够。忽略
  `RUF001/RUF002/RUF003` 是因为中文项目全角标点会被误判为歧义 Unicode 字符。
- **black 管格式**：和 ruff 分工明确，避免 lint 和格式化工具互相打架。行宽统一 100。
- **pytest 做测试**：fixture、`parametrize`、临时目录比标准库 unittest 写起来省事。
- **为什么没全仓启用 mypy**（被问别慌，如实答）：项目把运行时类型正确性押在 Pydantic 边界校验上，
  所有入口数据模型先过契约。全仓历史代码类型注解补齐需要大量窄化（Optional / Any），收益与工作量权衡后
  未设为强制门禁，这是已知工程债，不是不知道 mypy。

### S28 CI/CD 与容器：GitHub Actions + 服务级容器 parity（为什么不上 Kubernetes）

代码锚点：[.github/workflows/ci.yml](../../.github/workflows/ci.yml)、
[docker/docker-compose.backends.yml](../../docker/docker-compose.backends.yml)。

CI 流水线组成（全量一轮约 3 分 40 秒量级，随缓存波动）：

- `lint`：black、ruff、文档链接完整性检查（`scripts/check_docs_links.py`）。
- `test`：重建 DuckDB 数仓 → 全量 pytest → golden 双模式评测 → 意图路由评测。
- 四个 `*-parity`：GitHub Actions 直接起 MySQL 8.0、PostgreSQL 16、ClickHouse 24.8、Hive 4.0 官方服务容器，
  灌同源数据后跑 golden DSL 结果一致性。这样能抓到「单元测试 mock 通过、真实数据库 SQL 语法或类型行为不对」
  的问题（比如 DuckDB 和 MySQL 的 DECIMAL 返回类型差异）。
- `nightly`：定时跑全量 + 边界评测 + RLS 对抗矩阵，捕捉日期推进或非主干边界问题。

为什么用 `docker-compose.backends.yml` 而不是全应用 Docker 一键交付、为什么不用 K8s：

- DuckDB 嵌入式本地 pip 装完直接跑，把应用本身塞进容器反而要挂卷、配网络，首次体验变慢。
  Docker Compose 在本仓库主要承担「起那四个非默认数据库后端供联调」的职责。
- 沙箱执行分析代码时，Docker 容器（`--net=none --cap-drop=ALL`）是安全隔离手段，和部署交付是两回事。
- 不上 Kubernetes：单机嵌入式本地定位，K8s 的控制面、Ingress、存储卷配置对这个项目属于纯增运维负担。
  真有水平扩展需求时，要先解决 SQLite 状态外置与共享缓存（见 S23）再上容器编排。

### S29 模型选择、本地推理与「为什么不微调」（结合个人零预算约束）

代码锚点：[providers/adapters.py](../../providers/adapters.py)、
[tools/mock_llm_server.py](../../tools/mock_llm_server.py)、
[eval/golden_dataset.json](../../eval/golden_dataset.json)、
[.env.example](../../.env.example)。

| 维度 | 当前做法 | 被问时的取舍说明 |
| --- | --- | --- |
| 模型来源 | 通过 OpenAI Chat Completions 兼容接口配置 `LLM_BASE_URL` / `LLM_MODEL` / `LLM_API_KEY`，可接 DeepSeek / Kimi / 本地 Ollama / vLLM（如 Qwen 系列） | 不绑定单一厂商，切换模型不改编译和契约代码。本地 8GB 显存机器可跑 Qwen3 量化模型做零 API 成本实验 |
| 无 Key 离线开发 | 未配 `LLM_API_KEY` 自动切规则兜底 [agent/heuristic.py](../../agent/heuristic.py)；也可用 `tools/mock_llm_server.py` 起本地模拟端点模拟 LLM 响应 | 面试演示断网也能跑。注意要明说规则兜底覆盖面有限，冷门问题会拒答 |
| 采样温度 | `LLM_TEMPERATURE=0.0` | 降低模型输出随机性，配合固定评测集定位回归；温度 0 也不能保证不同供应商后端 100% 逐字节一致，所以客户端契约校验不可省 |
| 是否做 LoRA / SFT 微调 | 当前未做 | 给得出三条理由：① 指标口径、连表规则放在 `config/semantic.json` 显式可审查，微调把业务事实烧进权重后改口径要重新训练且难以审计；② golden 只有 31 条全部留作评测，拿去训练会造成评测集泄漏，指标再好看也不能信；③ 本地 8GB 显存只能做小参数量模型 QLoRA，而当前更缺的是把本地模型跑通后的通过率实测数据 |

## 第九部分 对外工具生态接入

### S30 MCP 服务端暴露：受控取数对外开放（`mcp==1.30.0`）

代码锚点：[web/mcp_server.py](../../web/mcp_server.py)。完整论证、边界与专项问答见
[MCP 服务端暴露设计](../designs/2026-12-28-mcp-server-exposure-design.md)，本节只放定位与选型。

- **定位**：与 `web/server.py` 平级的另一个协议入口，内核一行不动。外部客户端（Claude Desktop、Cursor）
  调进来的请求仍过 `apply_policy`、契约校验、`compile_sql` 和执行护栏；不开放裸 SQL 与文件导出工具。
- **为什么用官方 SDK**：和 S21 把自研加密换 `cryptography` 是同一个判断——标准协议不自己维护。
  `mcp` 只加在 `requirements-dev.txt` 交互层，`requirements.txt` 内核依赖不变。
- **身份模型**：主体在服务端启动时绑定（`--principal` / `MCP_PRINCIPAL`），存在工具闭包里，工具入参没有
  `principal`。`stdio` 默认本机客户端拉起子进程；`streamable-http` 保留给本地联调，未接 OAuth 多租户。
- **与客户端方向的关系**：2026-09-24 设计文档 C 线说的是「自己当客户端去接外部 MCP 工具」，本次未做；
  本次做的是「把自有受控能力作为服务端暴露出去」。

---

## 附：高频面试追问的短答口径

以下每题给一段可以直接照着练的回答，控制在半分钟到一分钟说完。内容均来自上文核实过的事实，
不要在回答里额外加没做过的指标或「线上生产环境」经历。

**Q1：你主力语言是 Java，这个项目为什么用 Python？**
用上面 S1 的答案：如实承认 Java 是主力语言，讲清 sqlglot、Pydantic、DuckDB、LangGraph 都在 Python 侧
最成熟，再说自己怎么用 Pydantic 契约和 pytest 把 Python 动态类型的风险管住。

**Q2：为什么不让模型直接写 SQL，你用 sqlglot 审计不就行了吗？**
只读审计能挡住 `DELETE`、多语句和危险函数，挡不住口径和权限错误。比如 GMV 应该用订单去重还是明细求和、
JOIN 粒度有没有放大金额、当前用户只能看广东有没有在子查询里漏掉，单靠语法审计判不了。所以把模型输出
收进 JSON DSL，由编译器把口径、连表和权限拼进 SQL。代价是表达范围有限，超出契约的走转译，转不了要人工审批。

**Q3：为什么用 LangGraph，不用 LangChain 或 Dify？**
我需要的是带状态的图：中途要挂起等用户审批，批准了接着走，子任务还能并发跑。LangGraph 的 `interrupt`、
`Checkpointer`、`Send` 正好对应这几个原语。LangChain 链式调用更偏线性管道；Dify 适合快速搭业务流，
但挂起恢复和内部状态校验在平台里跑，不方便我用 pytest 做代码级回归。

**Q4：你们项目的 RAG 用了什么向量库？**
如实答没上向量库，按 S16 答法讲：当前检索只用于口径词条，bigram + TF-IDF；字段规模只有 60 个，全量注入
装得下，向量库没有收益；而且外挂文档库会和 `semantic.json` 形成两套口径来源。再补一句已批准的演进方向：
后续做 golden 相似问题 few-shot 检索或大规模字段召回（schema linking）时，检索引用只在契约内，不引入第二事实源。

**Q5：为什么自定义 DSL，不用模型原生 Function Calling？**
Function Calling 解决的是「模型能调哪个函数、参数什么类型」，函数内部如果还是让模型拼 SQL 或拆很多原子工具，
口径和关联问题又回来了。我把 DSL 本身当成一次查询的完整契约，模型填一份 JSON，编译器一次生成带权限的 SQL。
这样一次交互就能校验和拒绝，不用多轮工具往返拼结果。

**Q6：项目早期自研编排、后来迁到 LangGraph，怎么保证没改坏？**
讲 S7 的三阶段迁移：节点和路由函数不动，只换图执行底座；加引擎开关让新旧两套并存跑同一份 golden 评测，
同时对比 SSE 事件类型是否一致；测试和评测全绿后再删旧引擎。升完才拿到的直接好处是审批挂起能落 SQLite，
服务重启后不用重新问。

**Q7：你在项目里做过什么安全相关的重构？**
直接讲 A1 这个故事（S20/S21）：项目早期为了少装依赖，自己写了 API Key 流加密拼接和 JWT 生成。
后来复盘发现通用密码学不该自己维护，就把 Key 加密换成 `cryptography` 的 AES-256-GCM，JWT 换成 PyJWT。
真正花心思的是迁移兼容：老配置文件里的 `enc1` 密文要保留旧解密、加载时自动升级成新格式写回，用户不丢 Key；
JWT 那边把报错类型和测试约定对齐，同时明确固定 `HS256` 白名单拒绝 `alg=none`。

**Q8：行级权限为什么不在查出来之后用 Python 过滤掉？**
查出来再过滤有三个问题：数据已经进过应用内存，内鬼或日志都可能看到；做 SUM、COUNT 聚合时未过滤数据会
先把结果算偏；不同查询写法容易漏过滤。把权限条件在编译 SQL 时强制加进 WHERE，过滤下推给数据库执行，
禁用的敏感列再通过安全视图在投影层挡掉。跨 DuckDB/MySQL 等五个后端也能共用一套策略。

**Q9：多轮对话上下文怎么做的？直接把前几轮聊天发给模型不行吗？**
直接拼聊天文本的问题是模型会漏带条件或者多带条件。我这边每轮查成功后把 `last_dsl` 存在会话里，
下一轮像「那华南呢」这种省略句，只改地区过滤、保留指标和时间；出现新指标词就判定换话题重置。
有个细节是上一轮 DSL 里带服务端注入的 RLS 过滤，继承前要先剥掉，合并后再统一注入一次，防止权限叠加或串用户。

**Q10：你怎么证明模型没乱答？为什么评测不用 LLM 当裁判？**
SQL 对错和结果集对错都有确定答案，可以直接断言，不需要再找一个模型来猜它对不对。评测分两层：契约层比
DSL 和编译出的 SQL 是否和期望一致，快照层在 DuckDB 里真跑出结果比哈希。时间锚点和随机种子全部固定，
换台机器跑出来也一样。`oracle` 模式直接喂标准 DSL，用来区分问题出在编译器还是模型理解。

**Q11：加了 MCP Server，项目还剩什么意义？跟 Function Calling 是什么关系？**
详细口语答案与追问（共 12 题）统一维护在
[MCP 设计文档 §六](../designs/2026-12-28-mcp-server-exposure-design.md)，避免两处各写一份口径漂移。
一句话定位：MCP 只是多开一个协议入口，外部模型（包括不受我提示词约束的 Claude）调进来的请求照样过
编译期 RLS 和契约校验，反而验证了「笼子对不受控模型也成立」。MCP 和 Function Calling 不冲突：前者是
跨进程工具协议，后者是模型 API 的工具声明格式；我在 MCP 里暴露的低层工具入参仍然是一份完整 DSL。

**Q12：默认引擎为什么用 DuckDB，不用大家更熟悉的 MySQL 或 SQLite？DuckDB 会不会太小众？**
按 S12 的事实答，分三层。第一，问数查的是聚合和窗口，DuckDB 是嵌入式列式分析引擎，匹配这类负载；
SQLite 也是嵌入式，但它是行式事务引擎，而且我项目里状态 KV 和图快照本来就用 SQLite，不是不用它，
是让它干擅长的活。MySQL 要起服务端、配账号，不适合当「clone 下来一条命令就跑」的默认项。第二，
DuckDB 不算冷门玩具：MIT 开源、基金会持有产权，官方关联项目里有 `dbt-duckdb`，官方调查里 73% 用户走
Python API，我这个用法正是主流场景。第三，我不拿它当简历初筛的主力数据库词——简历写 MySQL、PostgreSQL、
ClickHouse 吃关键词，它们在我项目里都有真 adapter 和 CI parity 证据；DuckDB 负责本地零配置和 golden 基线。

**Q13：五个后端都是你写的，是不是都很熟？有没有必要砍掉几个？**
不吹都熟，按 S13 和[基座稳定性与后端策略说明](baseline-and-backend-strategy.md)答：
代码五个全留，因为非默认 adapter 是惰性 import，留着不占运行时成本，砍 Hive 反而要动护栏、建表、
前端和测试几十个文件。默认 DuckDB 和抽象层 `EngineAdapter`、方言渲染 `compiler/dialect/` 我讲得最深；
MySQL/PostgreSQL/ClickHouse 能讲连接配置、驱动选型和 parity 验证；Hive 主要是验证 HTTP transport 与
方言差异收敛，HiveServer2 和 Hadoop 运维不是我主攻方向。多后端的意义是证明后端差异没漏进语义层，
不是宣称自己运维过五种数据库集群。
