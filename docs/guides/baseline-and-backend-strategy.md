# 项目基座稳定性、后端取舍与简历定位说明

本文整理 2026-12-28 围绕「以当前形态投简历、后续迭代会不会推翻底盘、后端与 DuckDB 要不要精简」
的一轮讨论结论，供简历撰写、面试口径和后续迭代边界统一参考。

与 [技术栈选型说明](tech-stack.md) 的分工：
`tech-stack.md` 维护逐项选型的技术对比与口语答案（S12/S13/Q12/Q13 是 DuckDB 与五后端问题的单一来源）；
本文维护整体判断——为什么现在不用重构底盘、五个后端为什么全留代码、简历关键词怎么写、怎么自测能不能讲明白。
两处不一致时以代码和 `tech-stack.md` 的具体对比表为准。

## 一、项目定位与简历使用前提

### 1.1 自我定位口径

- 这是个人项目：结合数据领域经验和 Agent 机制知识做出来并跑通的 Data Agent，用来体现对 Agent 机制、
  数据口径、数据安全（表/列/行权限）和查询流程的理解。
- 不使用超出个人本地验证范围的包装词描述项目（相关历史措辞已在 PR #53 统一清理）；
  简历和自我介绍里也不直接写「练手」，用「个人项目」加具体做了什么、怎么验证的来表达，不暗示有真实企业用户或业务方在用。
- 根目录 [README.md](../../README.md) 当前定位是「本地运行的自然语言问数项目」，可直接作为简历和面试介绍的事实基准。

### 1.2 当前形态能否放简历

**完整度够，现在就可以投。** 后续提升通过率的重点不在继续堆模块，而在把已有核心路径讲明白。
可以直接使用的简历项目描述：

> **DataAgent 智能问数项目（个人项目）**
> 基于 Python、FastAPI 和 LangGraph 实现的智能问数系统，把自然语言查询转成受契约约束的查询 DSL（JSON），
> 再由确定性编译器生成 SQL，减少模型直接写 SQL 带来的口径错误和注入风险。系统包含表/列/行三级权限控制、
> 查询护栏、人工审批中断和失败重规划；支持多轮对话中的查询条件继承，并基于 golden 数据集做编译层与结果层评测。
> 通过官方 MCP SDK 把受控查数能力封装为 MCP Server，已在 WorkBuddy 客户端接入并实测角色权限隔离与越权拦截。

简历上**暂时不要写**的三类表述（对应事实没做或说太满，容易被追问穿）：

1. **本地 Qwen3 部署实测通过率**：本地小模型跑通与量化评测（A3）尚未执行。被问本地模型时照实答：
   `providers/` 兼容 OpenAI 协议可接 Ollama/vLLM，当前通过率数据来自契约层 golden 评测与启发式路径，本地小模型实测还在补。
2. **「零幻觉」**：能保证的是 SQL 不由模型直接拼写、契约外字段与未登记列被拒、权限条件由编译期强制注入；
   不能保证模型每次选的指标和时间窗口都符合用户本意。
3. **「MCP 通道支持多轮对话记忆」**：MCP 暴露走的是无状态查询工具链路，多轮 `last_dsl` 继承挂在 Web `session_id` 链路上
   （见 [MCP 设计文档 §五](../designs/2026-12-28-mcp-server-exposure-design.md)）。

## 二、基座稳定性：后续增删功能会不会触发大重构

**结论：当前形态可以作为稳定基座，后续做功能增减不会逼你重构核心。** 原因是承重组件之间靠稳定契约和协议接口连接，
功能迭代落在边界外的扩展点上。核心大收敛（LangGraph 单引擎、安全件换 PyJWT/AES-GCM、MCP 薄层接入）已经完成。

### 2.1 承重组件与接口证据

| 承重边界 | 代码锚点 | 稳定原因 |
| --- | --- | --- |
| DSL 契约 | [semantic/dsl_schema.py](../../semantic/dsl_schema.py) | Pydantic V2 + `extra="forbid"`，是模型与编译器之间的固定契约；加指标/维度是扩字段登记与枚举，不改契约形状 |
| 编译单入口与多方言 | [compiler/sql_compiler.py](../../compiler/sql_compiler.py)、`compiler/dialect/` | 统一入口 `compile_sql(dsl)`，方言差异走 `DialectRenderer`；加 SQL 能力在编译规则内扩展 |
| 引擎适配协议 | [exec/engine/base.py](../../exec/engine/base.py)、[exec/engine/__init__.py](../../exec/engine/__init__.py) | `EngineAdapter` 协议 + `_ADAPTER_FACTORIES` 注册表 + 惰性 import；加后端是登记 adapter 与方言渲染器 |
| 图编排单引擎 | [core/orchestrator/langgraph_engine.py](../../core/orchestrator/langgraph_engine.py) | 已收敛到 LangGraph 单引擎，旧自研 StateGraph 与引擎开关已删除；节点间通过 `AgentState` 通信 |
| 模型接入抽象 | [providers/adapters.py](../../providers/adapters.py) | `BaseAdapter` 抽象基类 + 分发适配器；换/接本地模型主要改 `LLM_BASE_URL` 等配置 |
| 会话与快照持久化 | [agent/memory.py](../../agent/memory.py)、`langgraph_engine.py` 的 `get_checkpointer()` | 默认进程内存，配置 `STATE_STORE_DB` / `ORCHESTRATOR_CHECKPOINT_DB` 后落 SQLite，「单机重启丢状态」已用开关解决 |

### 2.2 常见迭代分别动哪里（不碰地基）

- 加指标 / 维度 / 业务口径 → `config/semantic.json` + `semantic/catalog.py` 白名单 + 意图评测用例。
- 加工具 → `tools/builtins/` + `tools/registry.py`。
- 加 MCP 工具 → `web/mcp_server.py` 薄适配层（不动内核）。
- 加后端 → `exec/engine/` adapter + `compiler/dialect/` renderer + `exec/engine/__init__.py` 登记。
- 接本地 Qwen3（A3） → 配置本地 OpenAI 兼容端点 + 评测指标聚合，providers 已兼容，不改编译和编排内核。

### 2.3 三个已知边界（都不是被迫重构的理由）

1. **`core/orchestrator/nodes.py` 体量大（当前 3431 行）**：文件内按节点和私有 helper 分区，职责内聚，
   图结构在 `langgraph_engine.py` 不在它里面。若以后继续膨胀影响阅读，可以把 synthesize 的报告格式化段落机械抽成
   `report.py`（签名不变、属于搬运而非重设计），现在不拆也能正常维护和讲解。
2. **默认单机存储（SQLite / jsonl）**：接口已抽象（`SessionStore`、`UsageLedger`、checkpointer 等），
   只有将来要做多实例同时服务、共享会话与审计时才需要换外部数据库。个人演示和面试不触发该场景，不提前引入 Redis/MQ。
3. **`semantic/catalog_loader.py` 中的 `backend == "duckdb"` 分支**：出现在物理元数据校验路径，
   实现的是「DuckDB 本地库文件存在则读取校验、缺失时允许离线宽松回退；其他后端读不到物理元数据则报错拒绝」，
   不是 DSL 契约本身分后端分叉。面试被问到按这个边界解释即可。

面试一句话口径：

> 我的核心契约是 DSL → 确定性编译器 → 执行护栏，编排放 LangGraph 单引擎，模型、后端和状态存储都走接口抽象加登记。
> 中间做过一次编排收敛（统一到 LangGraph）和安全件标准化（PyJWT / AES-GCM），之后加 MCP、加工具都是薄层扩展，没有改过内核契约。

## 三、偏数据还是偏 Agent：DuckDB 要不要保留

**不需要把「数据」身份剥掉去迎合纯聊天 Agent。** 这个项目的方向就是 Data Agent：数据口径、权限与查询治理是领域，
Agent 是编排与模型交互机制。对 AI 应用开发岗，能讲清「为什么 GMV 不能 `COUNT(*)`、为什么 RLS 要编译期下推而不是查完再过滤」，
比只能聊通用 prompt demo 更有具体抓手。

**DuckDB 保留为默认分析引擎，理由与 MySQL / SQLite / PostgreSQL / ClickHouse 的逐项技术对比统一见
[技术栈选型说明 S12](tech-stack.md#s12-默认分析引擎duckdb为什么默认不用-mysql--sqlite--postgresql--clickhouse)。**
本处只记讨论中的三个关键判断：

1. **「个人项目少见」推不出「选型错误」**：少见是因为多数个人项目是 CRUD 应用、默认行存事务库；本项目是分析型问数，
   生成的 SQL 以分组聚合、窗口和趋势为主。DuckDB 在数据工程与 Python 本地分析生态里有成熟采用（证据链接见 S12）。
2. **换 SQLite 或默认 MySQL 是降级本地可复现性**：SQLite 在本项目已经承担状态 KV 和图快照存储（S23），不是没用它；
   换成默认 MySQL 则要求每个 clone 仓库的人先装服务端、建库配账号，破坏一条命令重建数仓、快照哈希可复现的评测基础。
3. **DuckDB 不是简历初筛主力词**：它的作用是运行时默认引擎和选型故事；初筛关键词交给 MySQL / PostgreSQL / ClickHouse。

## 四、五个后端怎么取舍：代码全留，简历有侧重

### 4.1 为什么代码端五个全留

- **运行时成本接近零**：[exec/engine/__init__.py](../../exec/engine/__init__.py) 的 `_lazy_factory`
  只在真正使用某个后端时才 import 对应驱动；默认 `DB_BACKEND=duckdb` 且没装其他驱动时，adapter 代码不会被加载。
- **多后端抽象本身是加分证据**：`EngineAdapter` 协议 + `compiler/dialect/` 五种方言渲染器 + CI 真实服务容器 parity，
  证明「后端差异不上浮到语义层」有实现和测试支撑，不是 README 口号。
- **删后端是一次不划算的重构**：以 Hive 为例，2026-12-28 本地按 `git ls-files` 统计（排除 `docs/` 与 `.workbuddy/`），
  非文档文件中有 **38 个文件、631 处**提及 `hive`（统计数字随代码演进变化，仅用于估算删减牵扯面），牵涉：
  `requirements.txt` 驱动声明、`exec/guards.py` 护栏逻辑、`mock/gmall/schema_hive.py` 建表与灌数、前端
  `web/static/` 侧边栏选项、CI 工作流、Docker Compose、方言渲染器和大量测试。为了简历整洁去删这些，风险远大于收益。
- **Hive 本身也不是「错误后端」**，只是面试话题容易拐进 HiveServer2、Thrift transport、Hadoop 权限等与 Agent 无关的运维细节。

### 4.2 如果未来真觉得维护有负担，唯一合理的减负点

不删 adapter 代码，只收窄 CI 中 `hive-parity` 的触发条件或改为手动触发。理由：
Hive 在本地 Docker 和 CI 里链路最长（容器权限、staging 挂载、HTTP transport），最容易出环境抖动。
当前四个 parity 全绿且全量 CI 约 3 分 40 秒量级，**现阶段建议先不动**，保持现有质量证据完整。

### 4.3 ClickHouse 与 Hive 的比重差别

- **ClickHouse**：服务端列式 OLAP 代表，既出现在部分通用数据/AI 岗，也密集出现在 ChatBI、数据智能体类 JD 里。
  样本中有数据智能体岗位写「熟悉 Hive / Spark / Doris / ClickHouse 至少一种」——满足这类「至少一种」要求，
  ClickHouse 一个就够，不需要为了同一个关键词簇再背 Hive 运维细节。面试也更容易结合真实业务讲（行为明细分析、报表聚合）。
- **Hive**：关键词簇偏数仓建设与离线数仓开发（Hive/Spark/Flink/数仓分层建模），不是 AI 应用开发主线。
  所以结论定为：**ClickHouse 写进简历亮点，Hive 留在代码与 CI 里当抽象验证实例**。

## 五、机器 / AI 初筛关键词与简历写法

### 5.1 先分清机制：初筛读简历文字，不读仓库代码

- ATS 关键词匹配和 AI 简历初筛，输入都是你的简历 PDF / 文本，**不会打开 GitHub 仓库数你实现了几个 adapter**。
- 因此「让简历更容易过筛」靠**调整简历里写的技术名词**，不靠删代码。
- **一致性红线**：简历写了的技术，仓库里必须真有、能跑、你能讲清边界。写 `ClickHouse` 可以指着
  `exec/engine/clickhouse_adapter.py` 和 `clickhouse-parity` 讲；不能为了初筛在简历塞仓库里没有的东西。

### 5.2 小样本 JD 关键词观察（仅作方向参考，不作全行业精确统计）

样本来源：2026-12-28 检索的 14 条在招 JD，覆盖通用 AI 应用开发岗与 ChatBI / 数据智能体岗。

| 关键词 | 正文明确提及 | 分布特征 | 简历策略 |
| --- | --- | --- | --- |
| MySQL | 10 条（另 1 条标签含） | 通用 AI 应用开发岗最常见，常与 PG 并列 | 写进数据库技能与项目后端列表，初筛主力词 |
| PostgreSQL | 9 条 | 通用 AI 应用岗高频，部分写「MySQL 或 PostgreSQL」 | 写进数据库技能与项目后端列表，初筛主力词 |
| ClickHouse | 7 条 | 通用岗较少，ChatBI / 数据智能体岗明显密集 | 数据问数方向重点写，通用岗作为 OLAP 加分项 |
| Hive | 4 条（另 2 条标签含） | 集中在数仓 / 数据加工岗，通用 AI 应用岗正文基本不提 | 不写进简历亮点；代码保留，被问照实讲边界 |
| DuckDB | 1 条（「了解/优先」位） | 偶发加分词 | 写在「默认嵌入式 OLAP 引擎」语境里讲选型，不当 ATS 主力词 |

补充观察：这批通用 AI 应用岗里出现频率比 OLAP 数据库更高的存储词是 Redis 和向量数据库。
但仍按既定原则处理：**不为凑关键词往架构里硬塞用不上的组件**；本项目已有 `STATE_STORE_DB` / Redis 对比口径（S23）
和不上向量库的决策依据（S16），面试被问能讲清权衡即可。

### 5.3 推荐的简历与面试写法

简历数据库/后端相关一句（五个后端全有代码证据，侧重四个初筛友好词）：

> 查询执行通过 `EngineAdapter` 适配层支持 **MySQL、PostgreSQL、ClickHouse、DuckDB** 等后端（另实现 Hive 适配）；
> 默认以 DuckDB 嵌入式列存引擎作为本地零配置分析与 golden 评测基线，各服务端后端在 CI 中通过独立数据库容器做结果一致性（parity）校验。

面试被问 Hive 或 ClickHouse 运维细节的诚实口径：

> Hive 和 ClickHouse 是我为了验证「后端差异不上浮到语义层」接进 `EngineAdapter` 抽象的适配器实例，每个都有方言渲染和 CI 真实容器 parity 测试。
> 我讲得最深的是默认 DuckDB、编译器契约和 RLS 注入，以及 adapter 接口和类型归一设计；HiveServer2 / Hadoop 集群运维不是我主攻的方向。

## 六、面试理解自检：8 道 60 秒自测题

判断「现在能不能去面试、会不会卡壳」不看仓库功能数，看你能否在**不翻代码、每题 60 秒内**讲清
「机制 + 一个代码文件/函数锚点 + 一个为什么这么做的理由」。

| 题号 | 自测问题 | 答到这些点算过关 |
| --- | --- | --- |
| 1 | 为什么不让模型直接写 SQL，或直接用 Function Calling 查表？ | 只读审计拦不住口径错和漏过滤；DSL 一次校验完整契约，SQL 由编译器统一生成并注入权限（`semantic/dsl_schema.py`、`compiler/sql_compiler.py`） |
| 2 | 用户一句话进来，从入口到报告走哪几步？ | 能画出 LangGraph 六节点顺序；说清 `AgentState` 里存什么、`interrupt` 审批卡在哪、失败后回 plan 必须带 `error_context`（`langgraph_engine.py`） |
| 3 | SQL 报错后怎么自愈，怎么防止无限重试？ | 精确报错进入自愈提示重写 DSL；上限 `SQL_SELF_HEAL_MAX_RETRIES`；离线/兜底路径透传原始报错不静默吞错 |
| 4 | 用户追问「那再看下广东呢」，条件怎么继承？ | 存结构化 `last_dsl` 而非拼历史聊天文本（`agent/memory.py`）；继承前剥掉上一轮服务端注入的 RLS 条件，合并后重新注入；能顺带说清 MCP 链路目前无状态 |
| 5 | 你项目里 RAG 用在哪，为什么没上向量库？ | 口径词典检索（`agent/rag.py` TF-IDF / bigram），字段规模 60 个全量注入装得下；`semantic.json` 单一事实源；少样本检索是后续可选演进（见 S16） |
| 6 | 怎么证明系统答得准，为什么不用大模型当裁判？ | `oracle` 模式隔离编译器正确性、`agent` 模式测端到端理解；结果集哈希与 SQL 有硬期望可直接断言（`eval/eval_runner.py`）；锚点日期与种子固定（S26） |
| 7 | MCP 是什么，和 Function Calling、REST API 有什么区别？ | MCP 是跨进程工具发现与调用协议；FC 是模型 API 的工具声明格式；本人实测例子：查四川 GMV 时 SQL 同时带 `= '四川' AND IN (...)` 返回 0 行，塞 `raw_sql` 报契约错误（`web/mcp_server.py`） |
| 8 | 沙箱和安全防得住什么、防不住什么？为什么换掉自研 JWT/加密？ | AST 检查 + 只读/行数/超时护栏，Python 沙箱非绝对隔离需容器纵深兜底；通用密码学不自维护所以换 PyJWT / AES-GCM，重点讲旧 `enc1` 密文自动迁移（S20/S21） |

过关参考标准：**8 题里至少 6 题能脱稿讲满 60 秒且不卡壳**，剩下题目即使细节不熟，也能准确说出边界、
已知取舍和对应代码位置。达不到的题，只针对该题回到 `tech-stack.md` 对应条目和源码文件吃透，不需要为此新写功能模块。
