# 设计说明｜MCP Server 受控取数暴露（2026-12）

- 状态：已实施（分支 `feat/mcp-server`）
- 日期：2026-12-28
- 代码锚点：[web/mcp_server.py](../../web/mcp_server.py)、[tests/web/test_mcp_server.py](../../tests/web/test_mcp_server.py)、
  [requirements-dev.txt](../../requirements-dev.txt)
- 关联文档：[技术栈选型说明](../guides/tech-stack.md)、
  [RAG 引入决策分析](2026-11-01-rag-adoption-decision-analysis.md)、
  [安全基础设施替换评审](../reviews/2026-12-28-pr-review-standard-crypto-jwt.md)、
  [本次变更评审](../reviews/2026-12-28-pr-review-mcp-server.md)

## 一、为什么要做：讨论结论回顾

### 1.1 直接回答「加了 MCP，这个项目还有什么意义」

MCP 暴露给项目增加的是一种**接入协议**，用来接入代码的调用内核不变。

在项目里，Web 界面通过 `web/server.py` 的 FastAPI + SSE 端点调用受控问数链路；MCP Server
在 `web/mcp_server.py` 里作为另一个入口，把同一批受控工具按 MCP 协议声明出去。外部客户端
（Claude Desktop、Cursor、Cherry Studio 等）调进来的每一次请求，走的仍然是同一套
`apply_policy`（表/列/行级 RLS）、DSL 契约校验、`compiler/` 确定性编译和 `exec/guards.py`
执行护栏。LangGraph 编排、意图路由、结构化记忆、归因分析都留在原有链路，没有迁移到 MCP 里。

```mermaid
flowchart TB
    W["你的 Web UI（现有）"] --> F["FastAPI + SSE（web/server.py，现有）"]
    C["外部 MCP 客户端<br>Claude Desktop / Cursor"] --> M["MCP Server 适配层（web/mcp_server.py，新增薄层）"]
    F --> K["同一个受控内核（不变）"]
    M --> K
    K --> P["auth / RLS 权限注入"]
    P --> D["DSL 契约 + 确定性编译"]
    D --> G["执行护栏 / 超时 / 扫描与返回行数上限"]
    G --> E["DuckDB 及可切换的四类后端"]
```

所以项目的意义没有改变，只是使用它的主体多了一类。以前只有自家 Web 前端能用这套受控取数；
接入 MCP 之后，别人的 Agent 也能调用这套受控取数，并且同样受契约和权限约束。

### 1.2 为什么它能强化项目的论点，而不是削弱

项目一直主张的核心判断是：不指望模型自觉守规矩，字段、口径和权限要由确定性代码兜住。

以前验证这个判断时，调用链路由自己控制。接入 MCP 后，构造 DSL 或提问的一方变成了外部模型，
可能是 Claude，也可能是 Cursor 里接的任意模型。这个模型不受本项目的提示词管理，它填的 DSL
可能带未登记字段，也可能漏掉行权限条件。请求穿过 MCP 适配层之后，`extra="forbid"` 契约、
字段白名单和编译期 RLS 照样生效。外部模型越不受控，越能说明这套编译期和执行期约束确实有用。

### 1.3 同时要说清的实话：MCP 不是项目的承重墙

不做 MCP，这个项目的 DSL 编译器、护栏、权限和评测照样成立，价值不依赖 MCP。补它的前提是
改动小、不动内核，并且带来下面三项实际收益；如果目标岗位完全不涉及工具接入或 MCP，
它的优先级可以往后放。在简历上写它时，也不要把它写成项目的核心壁垒，核心壁垒仍然是
受控 DSL 内核和可复现评测。

## 二、必要性：三个动机分别是什么

1. **岗位关键词匹配**。2026 年第四季度检索到的多条 AI 应用开发 JD 在职责或加分项里直接写了 MCP。
   只读论文或背八股答不上细节，仓库里有一个能跑、能测试、能演示的 MCP Server，面试时可以落到具体代码。
2. **接入层与现有工具契约正好对得上**。项目已有的 `tools/base.py`（`BaseTool`）规定了
   `name / description / args_schema / execute`，入参统一用 Pydantic 严格校验，`ToolContext`
   专门放连接和主体等敏感运行时参数。MCP 工具声明本质上也是「名称 + 描述 + JSON Schema 入参」。
   适配层只需要把 `BaseTool` 的声明映射给 `mcp` SDK，再在调用时把服务端绑定的 `ToolContext` 注入进去，
   不需要重写业务逻辑。
3. **给维护者一块能完整讲透的代码**。相比 25 期沉淀下来的大型内核，MCP 适配层只有一个文件加一组测试，
   每一层的输入输出都短，适合本人逐行理解、自己写测试验证，面试追问时能从代码细节回答。

## 三、与客户端方向的区别（顺带理清概念）

项目早前的 [2026-09-24 harness 演进设计](2026-09-24-agent-harness-evolution-design.md) §十二 C 生态线
把 MCP 列为后续里程碑，那里说的是**受控 MCP 网关（客户端方向）**：自己的 Agent 去调用外部第三方
MCP 工具，需要 `args_schema` 校验、外部工具结果审计和防提示词注入，工程面较大。

本次做的是**服务端方向**：把项目已有的受控能力声明给外部客户端调用。数据流方向相反，边界清楚得多，
因为所有外部输入最终仍进本项目的编译与权限管道。客户端方向本次未实施。

## 四、方案设计

### 4.1 SDK 选型：用官方 `mcp` SDK，不自研协议

| 候选 | 做法 | 结论 |
| --- | --- | --- |
| 官方 `mcp` Python SDK（FastMCP）（选定） | `mcp==1.30.0` 精确 pin 在 `requirements-dev.txt`；装饰器注册工具，自动生成入参 JSON Schema，封装 stdio / Streamable HTTP 传输 | 选定。标准协议用官方实现，省去自己维护 JSON-RPC 编解码、会话协商与协议版本升级 |
| 手写 JSON-RPC over stdio | 用标准库 `sys.stdin` / `json` 自己实现 `initialize`、`tools/list`、`tools/call` | 否决。和 A1 自研密码学是同一类问题：协议看似文本收发，细节（协议版本协商、错误码、取消通知）容易漏，面试还要自证实现符合规范 |
| `langchain-mcp-adapters` | LangChain 生态的 MCP 封装 | 未选。它是面向 LangChain 工具/客户端适配的包装，本项目工具已有自己的 `BaseTool` 契约，直接接官方 SDK 更短，也保持工具层不依赖编排框架 |

**依赖边界**：`requirements.txt`（领域内核依赖）没有增加任何内容，`mcp` 只加在 `requirements-dev.txt`，
与 LangGraph、FastAPI 放在交互/服务层的做法一致。`mcp` 只在 `web/mcp_server.py` 内 import，
`tools/`、`compiler/`、`agent/` 均不感知 MCP 的存在。

### 4.2 暴露的工具与刻意不暴露的能力

共暴露 5 个工具：

| MCP 工具名 | 底层实现 | 入参要点 | 作用 |
| --- | --- | --- | --- |
| `query_metric` | `QueryMetricTool`（`BaseTool.run`） | `query: str` | 自然语言查指标（点查/汇总/分布/排行），返回 DSL、SQL、结果集与解释 |
| `trend_analysis` | `TrendAnalysisTool`（`BaseTool.run`） | `query` + 可选 `granularity` / `comparison` / `fill_gaps` | 趋势、同环比与补零查询，粒度参数仍过 `args_schema` 枚举校验 |
| `execute_dsl_query` | `QueryDSL.model_validate` + `run_guarded_query(dsl=...)` | `dsl: dict` + 可选 `question: str` | 外部模型直接构造查询契约，服务端强制权限后编译执行 |
| `explain_glossary` | `ExplainGlossaryTool` | `query: str`、`top_k: int` | 检索当前主体可见的指标口径，不碰数据库 |
| `describe_schema` | `security.scope.scoped_catalog` / `scoped_tables` + `scoped_glossary` | 无 | 只返回当前主体可见的表、字段与指标摘要，供外部模型填 DSL 前对齐字段名 |

刻意不暴露：

- **裸 SQL 执行工具**：一旦提供 SQL 字符串入口，DSL 契约和编译期权限保证就被架空，违背 AGENTS.md 铁律。
- **`export_report` 工具**：它的产物是本地文件导出与 Web 下载链接，面向浏览器下载场景，并带写盘副作用。
  外部 MCP 客户端要数据明细时直接调 `query_metric` / `execute_dsl_query` 拿结构化行即可。
- **沙箱代码执行工具**：沙箱执行属于探索分析场景，涉及审批与隔离前提，首期 MCP 不对外开放。

### 4.3 身份与权限：主体绑定在服务端闭包，入参拿不到

主体解析顺序为：CLI `--principal` → 环境变量 `MCP_PRINCIPAL` → `settings.AUTH_DEFAULT_PRINCIPAL`。
启动时调用 `security.scope.resolve_policy` 校验，未登记主体直接抛 `SecurityError` 拒绝启动。

主体防伪造分三层：

1. `create_mcp_server` 把 `bound_principal` 固定在工厂函数闭包里，每个 MCP 工具函数内部使用这个闭包值
   构造 `ToolContext`，MCP 函数的形参里根本没有 `principal`。
2. 包装函数只把声明过的业务字段放进 `args` 字典交给 `BaseTool.run`。测试实测：`mcp==1.30.0` 的
   `call_tool` 遇到函数签名之外的额外键会直接忽略，而即使底层收到未声明键，`ToolContext` 也不受影响。
3. `BaseTool.validate_args` 本身也会拒绝 `args_schema` 未声明的键（`extra="forbid"` 双保险）。

外部 DSL 的权限与契约分两层：

- 结构层：`QueryDSL.model_validate` 校验结构、枚举和 `extra="forbid"`。额外塞入的 `raw_sql` 键
  在这一层就以 `ContractValidationError` 被拒绝。
- 语义与权限层：字段白名单并不在 Pydantic 字符串字段上判定，而是由 `apply_policy` 和编译器执行。
  实测传未登记字段 `unregistered_col` 时，被编译器以 `CompileError: 未登记的字段...` 拒绝。
  行级过滤与禁用列同样由 `apply_policy` 强制注入（`run_guarded_query` 对外部传入的 `dsl` 无条件先调
  `apply_policy`），随后走 `compile_sql` 与 `execute_sql` 护栏。自愈重试若发生，重写出的 DSL 也会
  重新过 `apply_policy`。

`describe_schema` 和 `explain_glossary` 也在读取阶段做了守卫前移：以 `restricted` 主体调用时，
`refund_amount` 字段和退款类口径不会出现在返回里，外部模型在生成 DSL 之前就看不到越权线索。

### 4.4 传输协议：默认 stdio，保留本地 Streamable HTTP

- **stdio（默认）**：客户端按配置拉起 `python -m web.mcp_server` 子进程，通过标准输入输出交换 JSON-RPC
  消息。因为 `stdout` 承载协议帧，代码里禁止在启动服务时向 `stdout` 打印普通日志或提示，日志统一走
  stderr（`audit.logging`）。`--check` 自检模式只打印一行 JSON 后退出，不进入协议循环。
- **streamable-http（可选）**：`python -m web.mcp_server --transport streamable-http --port 8001`
  启动 HTTP 服务，默认路径 `/mcp`。当前 HTTP 模式仍是**单主体实例**（一个进程一个 principal），
  没有接入 OAuth 多租户授权，仅适合绑定 `127.0.0.1` 做本地联调。绑定非回环地址时代码会打 WARNING 日志，
  不会主动替你拒绝或隐式放行权限（身份仍是服务端启动时指定的那个主体）。

### 4.5 客户端接入配置示例（Claude Desktop / Cherry Studio）

以 Claude Desktop 的 `claude_desktop_config.json` 为例（Windows 路径按本机实际修改，`PYTHONPATH`
保证子进程能找到 `web` 包，`cwd` 字段部分客户端不支持，所以显式设 `PYTHONPATH`）：

```json
{
  "mcpServers": {
    "dataagent": {
      "command": "D:/Program/DataAgent/.venv/Scripts/python.exe",
      "args": ["-m", "web.mcp_server", "--principal", "analyst"],
      "env": {
        "PYTHONPATH": "D:/Program/DataAgent",
        "LLM_API_KEY": "",
        "LLM_BASE_URL": "http://127.0.0.1:11434/v1",
        "LLM_MODEL": "qwen3:8b"
      }
    }
  }
}
```

说明：

- `--principal analyst` 用于演示「只能看部分省份」的行级权限；换成 `restricted` 可演示禁用退款表与敏感列；
  换成 `admin` 看全量。
- 不配 `LLM_BASE_URL` 且环境无 Key 时，`query_metric` 会走确定性启发式兜底，覆盖面有限。
  外部客户端本身若是大模型（如 Claude Desktop），可以优先让它调 `describe_schema` 后自己构造
  `execute_dsl_query` 的 DSL——这条路径**不依赖本机配置的 LLM**，只有 SQL 报错触发服务端自愈重写时才用。

## 五、当前边界与已知局限（面试不要回避）

1. **MCP 工具链路默认无多轮会话记忆**：Web 的 `session_id` → `last_dsl` 继承与澄清槽位挂在
   `web/service.run_query` 上。本次暴露的工具走 `run_guarded_query` / 口径检索，未接收 `session_id`。
   多轮追问时，外部客户端模型应把上一轮条件合并进新的 DSL 或完整问题里。若后续要把会话记忆接进 MCP，
   会话键必须按 `(principal, session_id)` 绑定，不能跨主体共享。
2. **缺参数时的澄清表现为结构化报错**：自然语言问题缺时间窗口导致澄清时，`run_pipeline_with_status`
   抛出的错误由 `BaseTool.run` 包装为 `success=False` 与 `error_msg` 返回给客户端，而不是 Web 里的
   clarify SSE 卡片。外部模型读到提示后补全问题重新调用即可。
3. **审计落盘口径**：MCP 路径通过 `audit.logging` 记录 `mcp_tool_call` 结构化事件（工具名、主体、
   成功与否、耗时），并保留 `run_guarded_query` 内的指标与 DataQA 记录；Web 链路那条写入 `audit.jsonl`
   的完整 `AuditRecord` 流程属于 `web/service.run_query`，本次未在 MCP 路径复制一份。
4. **服务端自愈重试依赖本地模型配置**：外部 DSL 编译或执行报错时，`run_guarded_query` 会先尝试调用
   服务端 `rewriter`（`agent.pipeline.rewrite_dsl`）重写；本机没配可用 LLM 时重写失败，会把**原始报错**
   原样返回给外部客户端，由外部模型自己改 DSL 重试，不会静默吞错或无限重试。
5. **已验证与未验证的范围**：单测与官方 `mcp` 客户端 stdio 端到端握手已自动化验证；图形客户端已在
   WorkBuddy「MCP 服务管理」中接入并实测调用通过（见 §七 实测记录与截图）。Claude Desktop 图形界面
   未单独打开验证，两者使用的 stdio 传输与官方协议帧格式一致，配置方式见 §4.5。

## 六、面试拷问答辩 Q&A

以下回答按口语习惯写，控制在半分钟到一分钟。所有行为都有代码或测试依据，没做的不要加进回答。

**Q1：你加了 MCP，这个项目还有什么意义？是不是变成 Claude 的一个工具插件了？**
> 加 MCP 只是多开一个对外接口，内核没换。Web 页面走 FastAPI 进来，外部客户端走 MCP 进来，后面进的还是
> 同一套权限注入、DSL 契约、编译器和执行护栏。我的核心价值还是模型不直出 SQL、权限在编译期强制加进去。
> 接了外部模型反而多一种验证方式：Claude 不受我的提示词约束，它传进来的 DSL 如果有越权字段或者多余字段，
> 我这边一样能拒掉。

**Q2：直接给 Claude 一个数据库连接让它写 SQL 不行吗？为什么要 MCP？**
> 直接给连接就回到了裸 SQL 的问题：口径容易算错，比如重复计数，权限条件也可能漏掉；数据库账号一旦放开，
> 它能做的事就不受业务口径约束了。走 MCP 包装之后，客户端能调的工具是我白名单里的几个函数，查数最终只能
> 产出契约内的 DSL，SQL 由编译器生成。就算它拿到的是 `execute_dsl_query` 这种低层工具，也绕不过 `apply_policy`
> 和字段白名单。

**Q3：MCP、Function Calling、REST API 有什么区别？**
> 这三个不在同一层。Function Calling 是模型 API 里的调用格式：你给模型一份工具 JSON Schema，模型回复里说
> 「我要调哪个函数、参数是什么」，真正执行函数的是你的后端代码。MCP 是进程之间的工具协议：规定一个服务
> 怎么把工具列表、参数结构暴露出来，别的客户端怎么调用、怎么拿结果。REST API 是更通用的 HTTP 接口风格，
> 它的接口形状由每个项目自己定。放到我这里，外部客户端的模型如果支持 Function Calling，它拿到 MCP 工具列表
> 后转成自己的工具声明来决定调用，MCP 负责把这次调用送到我的 Python 服务进程里。

**Q4：你前面说不用 Function Calling 逐表查数、用 DSL；现在又暴露 MCP 工具，矛盾吗？**
> 不矛盾，粒度不一样。我当时反对的是把查询拆成很多细粒度函数调用，让模型自己先查哪张表再拼结果，口径和权限
> 容易拼错。MCP 这边我暴露的 `execute_dsl_query` 入参仍然是一份完整的查询 DSL，不是「扫某张表」的原子动作。
> 模型一次填完整契约，剩下的编译和权限注入全部由编译器一次完成。

**Q5：项目不是强调少依赖吗，为什么这里又用官方 mcp SDK？**
> 少依赖主要守的是领域内核，`requirements.txt` 这次一行没加。`mcp` 只加在交互层的 `requirements-dev.txt` 里，
> 和 LangGraph、FastAPI 放一起。至于为什么不手写协议：之前安全模块自己写加密和 JWT 已经踩过「通用标准不该自己
> 维护」的坑，后来换成了标准库。MCP 协议有版本协商、会话和错误码约定，同样属于标准协议，直接用官方 SDK
> 比我手写一套再去解释符合规范更可靠。

**Q6：外部客户端连进来，权限主体怎么定？客户端能不能传个参数把自己改成管理员？**
> 当前模型是服务端启动时指定主体，命令行参数或者 `MCP_PRINCIPAL` 环境变量决定，启动时还会校验这个主体必须
> 在权限策略里登记过。客户端在调用工具时改不了身份，我写了专门测试：故意在参数里塞 `principal='admin'`，
> 底层查数拿到的仍然是服务端绑定的 `restricted`。这是靠闭包里固定主体实现的，不是靠提示词提醒模型别传。

**Q7：外部模型在 DSL 里乱填字段、塞一段 SQL 进去会怎样？**
> 有两层把关，报错位置不一样。如果它塞的是契约之外的键，比如加一个 `raw_sql` 字段，`QueryDSL` 的
> `extra="forbid"` 会在入口直接报契约错误。如果它用的是契约里合法的名字但填了没登记的列名，模型本身允许
> 字符串占位，这一步会在编译器过白名单时被拒，报错会写清哪个字段没登记。两种情况都不会按它写的东西去执行，
> 返回给客户端的错误信息里会带具体原因，方便外部模型改正后重试。

**Q8：那你怎么保证外部模型不越权看别的省份或者敏感列？**
> 测试里拿同一份不带地区过滤的 DSL 分别用 `admin` 和 `restricted` 跑过：admin 返回多个省份，restricted 的
> 结果只剩广东，编译出的 SQL 里能看到自动加上的省份条件。对禁用列也一样，`refund_amount` 在 restricted 主体下
> 直接被策略拒绝。另外在 `describe_schema` 这一步我就按主体过滤了，restricted 问 schema 根本看不到退款字段，
> 口径检索也只返回它字段权限范围内的指标说明。

**Q9：stdio 和 HTTP 两种模式有什么区别，stdio 模式有什么容易踩的坑？**
> 本地桌面客户端一般用 stdio：客户端把你的程序当子进程拉起来，用标准输入输出传 JSON-RPC 消息。这种模式下
> 最大的坑是 `stdout` 被普通日志污染——stdout 里面只能走协议帧，一旦代码里顺手 `print` 一行调试文字，客户端
> 解析报文就会报错。所以服务代码里日志都走 stderr，`print` 只放在 `--check` 自检模式里。HTTP 模式用于常驻
> 或跨机器调用，但目前我这边没接 OAuth 多租户，还是单主体服务，所以默认只绑回环地址本机联调用。

**Q10：MCP 工具出错了或者模型一直调错怎么办？会不会死循环重试？**
> 工具失败不会把 Python 堆栈直接甩给客户端，而是返回结构化的 `success=False`、错误类型和具体原因。服务端内部
> 编译/执行自愈有 `SQL_SELF_HEAL_MAX_RETRIES` 上限，且离线无模型可用时会透传原始报错。至于外部客户端拿到报错
> 后重试几次，由客户端宿主的策略控制，这属于客户端侧预算。我这边没有把工具做成非幂等或写库动作，重试查询本身
> 是只读的。

**Q11：你的多轮记忆和澄清能力在 MCP 里也能用吗？**
> 当前版本的 MCP 工具走的是无状态查询通道，没有挂 `session_id`，所以 Web 里那套基于 `last_dsl` 的省略指代继承
> 在 MCP 工具里默认不生效。多轮条件由外部客户端模型自己保留，下一次查询写进完整 DSL。澄清在 MCP 里表现为返回
> 带原因的失败结果，客户端补全条件再调。如果后面要把会话记忆接进来，会话键必须和主体绑定，不能串用户。

**Q12：你这个模块测试做了什么，怎么证明它可用？**
> 自动化测试覆盖了工具清单和入参声明里没有敏感上下文键、同一 DSL 在不同主体下权限不同、禁用列拒绝、额外字段和
> 未登记字段拒绝、伪造 principal 不生效，以及按主体过滤 schema 和口径检索。最后用官方 SDK 的 stdio 客户端真实拉起
> `python -m web.mcp_server` 子进程，做了一次协议握手、列工具和读 schema 的端到端测试。

截至 2026-12-28，除自动化测试外，还已在 WorkBuddy 图形客户端里真实接入 `dataagent` 并调通查数、
口径检索、越权拦截和契约拒绝（实测数据见 §七）。Claude Desktop 没有单独打开 GUI 点过，如果面试官追问，
照实说「我在 WorkBuddy 这个 MCP 客户端里图形界面连过并实测调用通过，Claude Desktop 用的是同一套 stdio
协议和配置格式，配 JSON 就能接」，不要含糊说成 Claude Desktop 也点过。

**Q13：外部客户端没有服务端的模型 API Key，自然语言查数怎么跑？**
> 要分工具看。`query_metric` 这种直接吃一句中文自然语言的内部工具，底层要用服务端配置的 LLM 把它翻成 DSL；
> 服务端没配可用模型 Key 时会返回 401 鉴权失败。但在 MCP 模式下更自然的用法是：客户端宿主本身就是大模型
> （比如 WorkBuddy 或 Claude Desktop），它先调 `describe_schema` 拿到字段、再调 `explain_glossary` 确认口径，
> 由宿主模型自己生成一份 DSL 传给 `execute_dsl_query`。这条路径不调用服务端 LLM、零 API Key，SQL 照样由我的
> 确定性编译器生成，权限照样注入。

## 七、维护者自检实验（面试前亲手做一遍，半小时内可完成）

下面四步都不改仓库代码，做完后以上回答就是你自己亲眼验证过的事实，而不是背文档：

1. **看同一 DSL 在两种身份下的 SQL 差异**：用 `.venv` 启动 Web 或直接在 Python 里跑
   `create_mcp_server("admin")` 和 `create_mcp_server("restricted")`，对同一份不带 `province` 过滤的 DSL
   调 `execute_dsl_query`，对比返回的 `sql` 和行数。
2. **亲眼看两层报错**：在 `execute_dsl_query` 的 `dsl` 里分别加顶层键 `"raw_sql": "select 1"` 和把字段改成
   `"no_such_field"`，观察第一次报 `ContractValidationError`、第二次报编译层 `未登记的字段`。
3. **验证身份伪造无效**：调 `query_metric` 时额外传 `"principal": "admin"`，用 `--principal restricted` 启动的
   服务跑，结果仍只返回 restricted 可见范围。
4. **接一次真实 GUI 客户端**：已在 WorkBuddy 完成（见下方实测记录）。如需再换 Claude Desktop 或 Cherry Studio
   验证，把 §4.5 的 JSON 写进对应客户端的 MCP 配置即可；其中 `query_metric` 需服务端配好本地 Ollama Qwen3
   或有效 API Key，也可以直接让客户端模型走 `describe_schema` → `execute_dsl_query` 路径（零模型 Key）。

### 7.1 WorkBuddy 图形客户端实测记录（2026-12-28）

配置写入 `~/.workbuddy/mcp.json` 后，在 WorkBuddy「插件 → 自定义连接器 → MCP 服务管理」编辑器中保存并启用，
服务显示绿灯（`dataagent` 5/5 个工具已启用）：

![DataAgent MCP Server 在 WorkBuddy 接入成功](../assets/mcp-workbuddy-connected.png)

在 WorkBuddy 对话中通过原生 MCP 工具通道（`mcp__dataagent__*`）实际调用结果：

| 操作 | 关键返回结果 | 说明 |
|---|---|---|
| `describe_schema()` | `principal="analyst"`，返回 60 个可见字段、15 张表、7 条指标口径 | 宿主模型据此对齐字段名，不碰数据库 |
| `explain_glossary(query="GMV 怎么算", top_k=2)` | 命中 `gmv`：`SUM(order_detail.split_total_amount)`，耗时约 0.85ms | 纯本地 TF-IDF 口径检索，零 LLM |
| `execute_dsl_query` 按省份汇总已支付订单（`order_status='1002'`）GMV | 返回 5 行：广东 1,753,951.5、北京 1,813,750.5、上海 1,694,188.0、江苏 1,567,119.0、浙江 1,442,755.0；SQL 自动带上 `pr.province_name IN ('广东', '浙江', '江苏', '北京', '上海')` | 调用方 DSL 只写了 `order_status` 过滤，省份 `IN` 条件是 `apply_policy` 强制注入的，耗时约 86ms |
| `execute_dsl_query` 显式过滤未授权省份「四川」 | `success=True`、`row_count=0`，SQL 同时含 `pr.province_name = '四川' AND pr.province_name IN (...)`，`qa_findings` 给出 `empty_result` 提示 | RLS 用 AND 叠加而非覆盖用户条件，越权省份查不出数据但接口不报错；空集原因同时暴露给调用方 |
| `execute_dsl_query` 塞入额外键 `raw_sql="DROP TABLE order_detail"` | `success=False`，`meta.error_type="ContractValidationError"`，报错含 `extra_forbidden` | 契约层直接拒绝，SQL 编译与执行均未触发 |

面试时最值得指着说的细节是第二组对比：模型**没提省份**时被自动加上 `IN` 白名单；模型**主动指定越权省份**时，
白名单条件与它写的条件做 AND，结果是合法空集（0 行）而不是报错，同时 `qa_findings` 把「过滤条件可能冲突」提示给外部模型。
