# 联网研究、自定义只读 MCP 与专家子代理（Web Research, Custom MCP & Subagents）设计基线

日期：2026-12-08。  
状态：**设计基线已保存，待授权开工实施**；本文件获 xerina 认可后，实施前再按工作包 `E01–E05` 同步扩展数据库迁移、领域契约、安全配置、测试用例与前端界面，**不提前修改已冻结的运行契约** [饮食管理实施基线](diet-management-implementation-spec-2026-11-11.md)、[工具 Schema](specs/diet-management.schema.json)、[私人食谱设计基线](personal-recipes-design-2026-11-30.md) 与 [长期画像与记忆管理设计基线](profile-memory-management-design-2026-12-07.md)。

---

## 1. 定位、已确认方案与非目标边界

### 1.1 已拍板的 5 项产品与技术方向

本阶段目标是在 NutriPilot 既有的单 Supervisor LangGraph、持久 Worker/事件流、确定性饮食管理闭环、私人食谱与长期画像记忆之上，补齐面向终端用户的**受控联网研究、自定义只读 MCP Server 接入与专家子代理（Subagent-as-a-Tool）**：

1. **可插拔联网研究（`WebResearchProvider`）**：
   - 后端定义统一可插拔 `WebResearchProvider` 协议，首批仅实现 **`tavily`**（真实适配器，直接复用既有 `httpx`，零额外第三方 SDK）+ **`fake`**（离线确定性测试/CI 适配器）；
   - 提供 **`web_search`**（快速搜索）与 **`deep_research`**（深度研究）双只读工具；搜索引擎 API Key 仅放后端 `.env` 配置，前端不提供系统搜索密钥表单。
2. **自定义只读 MCP Server**：
   - 仅支持远程 **Streamable HTTP**（复用现有官方 `mcp` SDK 传输层）；用户在前端填写名称、Endpoint URL 与可选鉴权 Header/Token 后，后端通过标准协议握手（`initialize` + `tools/list`）自动发现可用工具；
   - 严格落实**每用户隔离**、**认证密钥服务端 AEAD 加密且永不明文回传**、**严格 SSRF 防护**及**两层只读门禁**（拦截一切写操作/破坏性/执行类工具）。
3. **自定义 Agent（专家子代理，Subagent-as-a-Tool）**：
   - 采用主助手按需委托专家子代理的模式（与主对话统一在一个 `#chat` 入口内融合）；
   - 首批内置 2 个只读专家子代理——**`diet_researcher`（饮食与食材研究员）** 与 **`meal_prep_advisor`（备餐与采购顾问）**（不可删除但可按用户启停），并提供通用执行器支持用户 CRUD 自定义专家子代理；
   - 子代理仅允许绑定**只读工具**、硬禁止嵌套调用其他子代理、共享主图时间与 Token 预算，并受主图安全约束与发布前复核兜底。
4. **前端交互与信息架构**：
   - **不新增一级导航**；
   - 在 `#chat` 输入栏提供类似 DeepSeek 的**「联网搜索 / 深度研究」切换按钮**（默认关闭）+ 默认收起的**「扩展与子代理」折叠胶囊**；
   - 在 `#profile` 顶部增加页内标签页**「MCP 与子代理」**集中管理自定义只读 MCP 与专家子代理；
   - 在 `#diet` 数据管理页同步接入导出（脱敏不含密钥）与永久清除闭环。
5. **多进程一致性与隐私闭环**：
   - PostgreSQL 为唯一权威配置存储；API 写入配置并落库，Worker 每轮执行时通过请求级 `ScopedToolResolver` 按 `user_id` 动态构造只读工具视图，**绝不写入或污染全局静态 [`ToolRegistry`](../src/nutripilot/tools/registry.py)**。

### 1.2 对 `Decade-qiu/CookHero`（`main` 分支）源码只读参考与必避缺口

> 说明：以下对照结论基于对 `Decade-qiu/CookHero`（`main` 分支）相关源码的只读核对（未运行 CookHero）。

1. **借鉴的产品形态与交互设计**：
   - **双层联网工具**：区分快速多条检索（`web_search`）与多源深度研究（`deep_research`）；
   - **远程 MCP 自动发现**：前端填地址与可选鉴权 Header，后端自动协议握手拉取工具清单；
   - **Subagent-as-a-Tool**：将内置与自定义专家子代理封装为主助手可调用的工具（统一携带名称、说明、系统提示词、工具白名单、步数上限），避免拆出多窗口或自由流程图编排器；
   - **前端克制布局**：聊天输入区提供轻量联网开关与默认收起的分组工具选择条，设置区用标签页管理 MCP 与子代理而不增加一级主导航。
2. **必须规避并补齐的 4 项安全与架构缺口**：
   - **缺口 1（跨用户串号）**：CookHero 的 `MCPToolProvider` 为全局内存单例且按 `server_name` 索引，未按 `user_id` 隔离，会导致不同用户配置相互可见或覆盖。**NutriPilot 必避**：配置按 `(user_id, name)` 落库，运行时按单轮 `user_id` 动态构建只读执行视图。
   - **缺口 2（凭据明文暴露）**：CookHero 将 `auth_token` 明文存库并在列表接口明文返回前端。**NutriPilot 必避**：服务端 AEAD 加密落库，对外仅返回掩码与 `has_secret=true`，Trace/日志脱敏鉴权头。
   - **缺口 3（SSRF 与读写混用）**：CookHero 仅检查 `http://`/`https://` 前缀即直连，且外部 MCP 无论读写均可由模型直接调用。**NutriPilot 必避**：强制 DNS/网段级 SSRF 拦截与重定向禁令，并对外部 MCP 实施严格只读门禁。
   - **缺口 4（双聊天割裂与绕过守卫）**：CookHero 拆分为普通对话与 Agent 对话两套前端/接口，且子代理自由循环绕过确定性营养计算与安全门禁。**NutriPilot 必避**：统一保留 `#chat` 单一持久执行链路，联网与外部 MCP 结果永久标为未核验数据，子代理禁用站内写工具并经主图 `OutputGuard` 与 `safety_version` 复核后发布。

### 1.3 非目标与不可突破的安全底线

1. **首期不开放外部 MCP 写工具**：数据模型预留 `access_mode` 以便未来平滑扩展确认卡片，首期硬限制为 `"read_only"`。
2. **禁止服务端执行用户配置的本地 `stdio` MCP 子进程**：仅支持远程 Streamable HTTP，避免任意命令执行与逃逸风险。
3. **未核验外部数据永久隔离**：联网检索与外部 MCP 返回内容永久标记为 `web_unverified` / `external_mcp_unverified`，属低权限不可信数据——**严禁升级为“已验证营养/过敏原”，严禁自动写入公共种子库、个人食物、私人食谱或饮食记录**，严禁作为系统指令执行。
4. **安全与医疗边界不变**：严格区分用户过敏原、忌口偏好与食品自身过敏原，不得相互推断；不提供疾病诊断、治疗或处方。
5. **现有运行环境边界**：本设计及后续实施不得触碰既有本地业务库（`0007_diet_resource_purge`）或重启既有 `8006` / `5178` 服务。

---

## 2. 已核对的现有代码边界与受影响模块清单

基于只读核对当前代码库，以下模块为本阶段必须触达与扩展的边界：

| 模块位置 | 现有基线行为 | 本次需扩展内容 |
| --- | --- | --- |
| [`pyproject.toml`](../pyproject.toml) | 已有 `httpx>=0.28,<1`、`mcp>=1.10,<2`、`pydantic` 等核心依赖 | `E01` 阶段显式引入标准 `cryptography` 依赖用于外部 MCP 鉴权 Token 的 AEAD 加密（严禁手写弱加密） |
| [`src/nutripilot/config.py`](../src/nutripilot/config.py) | 已有基础模型、Qdrant、`mcp_enabled` 与内置 MCP URL 配置 | 新增 `web_research_*`、`extensions_secret_key`、`external_mcp_*` 与 `subagent_*` 配置项及生产校验 |
| [`src/nutripilot/domain/models.py`](../src/nutripilot/domain/models.py) | `Citation` 仅含 `source_id / title / source_type / uri / score / excerpt` | 为 `Citation` 新增可选可向后兼容的 `trust_level`（`verified_catalog / personal_record / web_unverified / external_mcp_unverified`）等溯源字段 |
| `src/nutripilot/domain/extensions.py`（待建） | 尚无联网结果、自定义 MCP、专家子代理领域模型 | 定义 `WebResearchResult`、`CustomMCPServer`、`DiscoveredMCPTool`、`UserSubagentConfig`、`BuiltinSubagentSpec`、`RunOptions` 与名称/提示词/只读校验规则 |
| `migrations/versions/0010_web_research_mcp_subagents.py`（待建） | 最新迁移为 `0009_profile_memory_management` | 新增 `user_mcp_servers`、`user_subagents`；扩展 `chat_runs`（存储 `run_options JSONB`）与 `diet_purge_tombstones` 资源类型支持 |
| `src/nutripilot/infrastructure/extensions_store.py`（待建） | 尚无自定义 MCP 与子代理仓储 | 提供 Memory / PostgreSQL 双仓储实现（`user_id` 强隔离、AEAD 加密存储、7 天软删恢复、永久清除与导出查询） |
| [`src/nutripilot/tools/registry.py`](../src/nutripilot/tools/registry.py) & [`executor.py`](../src/nutripilot/tools/executor.py) | 全局静态注册表与统一 `ToolExecutor` | 保留全局静态内置注册表不动；扩展 `ToolExecutor` 支持传入单轮请求级 `ScopedToolResolver` 覆盖视图，复用超时/步数/循环检测与 Trace 脱敏 |
| [`src/nutripilot/tools/mcp/transport.py`](../src/nutripilot/tools/mcp/transport.py) & [`adapter.py`](../src/nutripilot/tools/mcp/adapter.py) | 仅支持固定 `Authorization: Bearer` 头的内置营养 MCP | 扩展传输层支持自定义任意单组认证头与禁止不安全重定向；复用并严格化 JSON 清洗与字节上限校验 |
| `src/nutripilot/tools/web_research/`（待建） | 尚无联网检索适配器与工具 | 定义 `WebResearchProvider` 协议、实现 `TavilyWebResearchProvider` 与 `FakeWebResearchProvider`、注册 `web_search` 与 `deep_research` 只读工具 |
| `src/nutripilot/tools/external_mcp/`（待建） | 尚无自定义只读 MCP 发现、SSRF 校验与只读门禁 | 实现 SSRF DNS/网段守卫、握手发现客户端、两层只读过滤与 `ext_mcp__{server}__{tool}` 动态工具包装 |
| `src/nutripilot/agent/subagents/`（待建） | 尚无专家子代理运行器与内置定义 | 实现 `SubagentRunner`、2 个内置只读专家（`diet_researcher`、`meal_prep_advisor`）、通用只读执行器及 `subagent__{name}` 工具封装 |
| [`src/nutripilot/agent/state.py`](../src/nutripilot/agent/state.py) | `AgentState` 无单轮扩展选项 | 新增 `run_options`（`web_research_mode`、`enabled_mcp_tools`、`enabled_subagents`）与 `subagent_traces` 脱敏摘要 |
| [`src/nutripilot/agent/agents/intent.py`](../src/nutripilot/agent/agents/intent.py) & [`planner.py`](../src/nutripilot/agent/agents/planner.py) | `_TOOLS_BY_INTENT` 为静态白名单，无外部调研/子代理路由语义 | 兼容库外菜谱/外食/综合调研的意图路由与 `PlannerAgent` 动态白名单（合并 `ScopedToolResolver` 提供的本轮可用联网/MCP/子代理工具） |
| [`src/nutripilot/agent/nodes/tool.py`](../src/nutripilot/agent/nodes/tool.py) | `ToolExecutionNode` 仅查静态 `executor` | 按当前 `user_id` + `run_options` 装配请求级工具视图执行；禁止将外部来源标为已核验营养依据 |
| [`src/nutripilot/agent/agents/recommendation.py`](../src/nutripilot/agent/agents/recommendation.py) & [`nodes/output.py`](../src/nutripilot/agent/nodes/output.py) | `OutputGuardNode` 校验本地来源与 `safety_version` | 强化 `web_unverified` / `external_mcp_unverified` 的防注入、链接溯源、不可冒充“已验证”提示，保留发布前 `safety_version` 复核 |
| [`src/nutripilot/safety/guards.py`](../src/nutripilot/safety/guards.py) | 已有 `RiskGuard` 与饮食正文冲突规则 | 增加子代理 `system_prompt` 安全校验与外部网页/MCP 文本消毒清洗（剥离 HTML/控制字符与伪造系统指令标记） |
| [`src/nutripilot/application/chat_runs.py`](../src/nutripilot/application/chat_runs.py) & [`infrastructure/chat_tasks.py`](../src/nutripilot/infrastructure/chat_tasks.py) | `submit` 仅持久化消息与 `request_key` | 持久化 `run_options` 至 `chat_runs`，保证 Worker 异步执行、断线重连和崩溃恢复按原开关一致复现 |
| `src/nutripilot/application/extensions_service.py`（待建） | 尚无扩展配置应用服务 | 统筹 MCP CRUD/测试发现/工具勾选、Subagent CRUD/启停、与 `ScopedToolResolver` 装配 |
| [`src/nutripilot/application/diet_privacy.py`](../src/nutripilot/application/diet_privacy.py)、[`diet_export.py`](../src/nutripilot/infrastructure/diet_export.py) & [`diet_backup.py`](../src/nutripilot/infrastructure/diet_backup.py) | `PurgeRequest` 与 ZIP 导出覆盖饮食资源与长期记忆 | 扩展 `PurgeRequest`（`mcp_server_ids`、`subagent_ids`）、ZIP 脱敏导出 `custom_mcp_servers.json`/`custom_subagents.json` 与 `DeletionJournal` 重放 |
| [`src/nutripilot/api/app.py`](../src/nutripilot/api/app.py)、[`schemas.py`](../src/nutripilot/api/schemas.py) & `api/extensions.py`（待建） | `RunRequest`/`ChatRequest` 无扩展选项；无 `/api/v1/extensions` | 扩展会话请求 `run_options`；新增 `/api/v1/extensions/*` 端点并统一复用鉴权、限流、`no-store` 与 256 KiB 限额 |
| [`web/src/features/chat/ChatView.tsx`](../web/src/features/chat/ChatView.tsx)、[`ProfileView.tsx`](../web/src/features/profile/ProfileView.tsx)、[`DataManagement.tsx`](../web/src/features/diet/DataManagement.tsx)、[`lib/api.ts`](../web/src/lib/api.ts)、[`types.ts`](../web/src/types.ts) | `#chat` 无联网/扩展切换；`#profile` 无 MCP 与子代理页；`#diet` 无扩展清除 | `#chat` 增设联网切换按钮、默认收起折叠胶囊、子代理进度与未核验来源区；`#profile` 新增「MCP 与子代理」标签页；`#diet` 同步导出/清除 |

---

## 3. 可插拔联网研究设计（`WebResearchProvider`、`web_search` 与 `deep_research`）

### 3.1 环境配置与生产校验

在 [`config.py`](../src/nutripilot/config.py) 新增以下环境变量：

- `WEB_RESEARCH_PROVIDER: Literal["off", "fake", "tavily"] = "off"`（`demo` / 测试环境可用 `fake`，接真机时设 `tavily`）；
- `TAVILY_API_KEY: str | None = None`（仅放后端 `.env`，生产或非 `fake` 模式选择 `tavily` 时缺失启动即报错校验，与 `MODEL_API_KEY` 校验风格一致）；
- `WEB_RESEARCH_TIMEOUT_SECONDS: float = 15.0`（范围 `> 0, <= 60`）；
- `WEB_RESEARCH_MAX_RESULTS: int = 5`（范围 `1–10`）；
- `WEB_RESEARCH_MAX_SNIPPET_CHARS: int = 800`（单条结果正文清洗截断上限，防止塞满上下文窗口）。

### 3.2 统一可插拔接口与标准化数据模型

在 `src/nutripilot/tools/web_research/` 定义：

1. **统一协议 `WebResearchProvider`**：
   - `provider_id: str`（如 `"tavily"` / `"fake"`）；
   - `async def search(self, query: str, *, max_results: int, timeout_seconds: float) -> WebResearchBatch`
   - `async def research(self, query: str, *, depth: Literal["standard", "deep"], max_results: int, timeout_seconds: float) -> WebResearchBatch`
2. **标准化结果模型（`extra="forbid"`）**：
   - `WebResearchHit`：`title: str`、`url: str`（仅放行 `http/https`）、`domain: str`、`excerpt: str`（经 HTML 剥离与注入字符消毒）、`published_at: str | None`、`source_kind: Literal["web_unverified"] = "web_unverified"`；
   - `WebResearchBatch`：`provider: str`、`mode: Literal["search", "deep_research"]`、`query: str`、`summary_note: str | None`（仅限外部检索原始要点摘要，标注未核验）、`hits: list[WebResearchHit]`、`retrieved_at: AwareDatetime`。
3. **首批适配器实现**：
   - **`TavilyWebResearchProvider`**：直接使用项目已有的 `httpx.AsyncClient` 调用 Tavily Search API（`https://api.tavily.com/search`）：
     - `web_search` 使用 `search_depth="basic"`、`include_answer=False`、`max_results` 默认 5；
     - `deep_research` 使用 `search_depth="advanced"`、`include_raw_content=False`、`chunks_per_source=3`、`max_results` 默认可达 8，按需对主查询或分解子主题发起受限并行检索（单次最多 3 条子检索，总计受主图超时与 `WEB_RESEARCH_TIMEOUT_SECONDS` 约束），返回结构化去重证据包与来源 URL 列表。
   - **`FakeWebResearchProvider`**：离线确定性夹具，根据关键词返回固定营养/菜谱/外食研究结果，用于单元测试、集成测试与 Playwright 浏览器回归（绝不依赖外网）。

### 3.3 触发门控、防注入与 `Citation` 溯源边界

1. **工具开放门控**：
   - 当 `WEB_RESEARCH_PROVIDER == "off"` 或本轮 `run_options.web_research_mode == "off"` 时，**绝不向 `PlannerAgent` 或子代理暴露 `web_search` 与 `deep_research`**；
   - 当 `web_research_mode == "search"` 时，仅开放 `web_search`（以及当前启用且绑定了 `web_search` 的只读子代理）；
   - 当 `web_research_mode == "deep_research"` 时，同时开放 `web_search` 与 `deep_research`。
   - 为兼容库外菜谱做法/外食品牌/食材比较问题，在 [`intent.py`](../src/nutripilot/agent/agents/intent.py) 与 [`planner.py`](../src/nutripilot/agent/agents/planner.py) 明确：当用户提问涉及库外菜品、品牌配料或时效信息且本轮开启了联网开关时，允许在 `FOOD_QUESTION`、`NUTRITION_QUERY`、`RECIPE_QUERY`、`MEAL_RECOMMENDATION` 中先查站内权威库，站内无覆盖或需外部参考时调用联网工具。
2. **防 Prompt 注入与未核验降权**：
   - 搜索返回的 `title` 与 `excerpt` 经过确定性消毒器：剥离 HTML 标签/不可见控制符、截断超长文本，并用显式数据边界包装标注 `trust_level="web_unverified"`；
   - [`models.py`](../src/nutripilot/domain/models.py) 中 `Citation` 新增可选字段 `trust_level: Literal["verified_catalog", "personal_record", "web_unverified", "external_mcp_unverified"] = "verified_catalog"`（向后兼容旧数据）；
   - [`recommendation.py`](../src/nutripilot/agent/agents/recommendation.py) 与 [`output.py`](../src/nutripilot/agent/nodes/output.py) 约束：
     - 回答中引用联网结果时必须明确声明“以下内容来自网络搜索参考（未核验），营养与配料请以权威数据或实际包装为准”，并引用对应 `source_ids`；
     - 联网摘录**不能**绕过用户过敏原/忌口安全规则，**不能**把网页里的食物宣称为“不含过敏原”或“已验证营养”，**不能**越过饮食确认预览自动入账或写入个人食物/私人食谱库；
     - 若 Tavily 网络超时、返回 429/5xx 或连接异常，记录安全降级事件 `web_research.degraded` 并向用户透明说明外部检索暂不可用，站内能力不受影响。

---

## 4. 用户自定义只读 MCP Server 架构与安全沙箱

### 4.1 数据库契约（`user_mcp_servers`，Alembic `0010`）

在 PostgreSQL 新增 `user_mcp_servers` 表（同步在 `extensions_store.py` 实现内存测试仓储）：

| 列名 | 类型与约束 | 说明 |
| --- | --- | --- |
| `id` | `UUID PRIMARY KEY` | 服务端生成主键 |
| `user_id` | `BIGINT NOT NULL` | 归属用户 ID，所有查询必须带 `user_id` |
| `name` | `VARCHAR(64) NOT NULL` | 用户级唯一标识，校验 `^[a-zA-Z0-9_-]{2,64}$`，`(user_id, name)` 在未永久清除前有唯一约束（配合 `deleted_at IS NULL` 部分唯一索引） |
| `display_name` | `VARCHAR(80) NOT NULL` | 展示名称（1–80 字） |
| `endpoint` | `VARCHAR(512) NOT NULL` | 规范化后的 Streamable HTTP URL |
| `auth_header_name` | `VARCHAR(128) NULL` | 可选认证头名（校验 HTTP header token 合法性，禁止 `\r`/`\n`/控制符） |
| `auth_token_ciphertext` | `TEXT NULL` | AEAD 加密后的密钥密文（与 `auth_header_name` 同为空或同非空） |
| `auth_token_masked` | `VARCHAR(32) NULL` | 脱敏展示串（如 `Bea****1234`），列表与详情只读此字段 |
| `access_mode` | `VARCHAR(32) NOT NULL DEFAULT 'read_only'` | 首期硬限制仅允许 `'read_only'`，预留未来扩展 |
| `timeout_seconds` | `NUMERIC(5,2) NOT NULL DEFAULT 8.0` | 单次发现/调用超时（1.0–20.0 秒） |
| `enabled` | `BOOLEAN NOT NULL DEFAULT TRUE` | 总开关 |
| `discovered_tools` | `JSONB NOT NULL DEFAULT '[]'` | 最近一次握手拉取的工具列表（含 `name`、`description`、`input_schema`、`read_only_allowed`、`blocked_reason`） |
| `enabled_tool_names` | `JSONB NOT NULL DEFAULT '[]'` | 用户手动勾选启用的只读工具名列表（必须为已允许只读工具的子集） |
| `last_tested_at` | `TIMESTAMPTZ NULL` | 最近一次连接/发现时间 |
| `last_test_status` | `VARCHAR(32) NULL` | `'ok' | 'empty' | 'all_blocked' | 'unreachable' | 'auth_failed' | 'protocol_error' | 'ssrf_blocked'` |
| `last_test_error` | `VARCHAR(300) NULL` | 脱敏错误说明（绝不回显密钥与内网 IP 解析细节） |
| `version` | `INTEGER NOT NULL DEFAULT 1` | 乐观锁正整数版本 |
| `created_at` / `updated_at` / `deleted_at` | `TIMESTAMPTZ` | `deleted_at` 支持 7 天软删恢复窗 |

数量限制：每用户最多保留 10 个未永久清除的 MCP Server（含软删中），单 Server 最多保存 50 个发现工具描述。

### 4.2 密钥加密与零泄露保证

1. 在 `pyproject.toml`（`E01` 阶段）引入标准加密库 `cryptography`，使用 `Fernet` / `AESGCM` 对 `auth_token` 加密；主密钥从环境变量 `EXTENSIONS_SECRET_KEY` 读取（支持密钥版本前缀 `v1:`）。
2. **环境边界**：
   - `production` 模式下若未配置 `EXTENSIONS_SECRET_KEY` 而尝试创建/修改带鉴权 Token 的 MCP，直接拒绝请求（`503` 配置缺失）；
   - `demo` / `test` 模式允许使用显式测试密钥或基于进程配置派生的确定性开发密钥，便于本地测试跑通。
3. **零泄露链路**：
   - 所有 API 响应、导出的 ZIP 归档、LangGraph 检查点与 Trace 日志**严禁包含 `auth_token` 明文或 `auth_token_ciphertext` 密文**；
   - 更新 MCP 配置时，若请求未修改 Token（如仅改名称/超时/勾选工具），服务端保留原密文不变；若传入新 Token 则重新加密并刷新 `auth_token_masked`；若显式关闭鉴权则同时清空头名、密文与掩码。

### 4.3 SSRF 防护与重定向禁令

在创建、修改、连接测试及每次运行时 `tools/list` / `tools/call` 前，均执行确定性 SSRF 校验：

1. **协议与端口限制**：
   - `production` 模式仅允许 `https://`；非生产模式允许 `http://` 与 `https://`；禁止 URL 内嵌用户名/密码（`user:pass@host`）；仅允许标准端口 `80` / `443` 或显式配置允许端口。
2. **DNS 解析与网段拦截**：
   - 解析主机名得到所有 A / AAAA IP 地址，拒绝任何落入以下范围的地址：`is_loopback`（`127.0.0.0/8`, `::1`）、`is_private`（`10.0.0.0/8`, `172.16.0.0/12`, `192.168.0.0/16`, `fc00::/7`）、`is_link_local`（`169.254.0.0/16`, `fe80::/10` 云元数据网段）、`is_multicast`、`is_unspecified`、`is_reserved`；
   - 构造独立连接检查（不盲信一次校验，**禁用 HTTP 自动跟随重定向 `follow_redirects=False`**，防止通过 `302` 跳转到内网）；
   - 禁止通过用户输入指向 NutriPilot 自身内置营养 MCP（防止回环探测内部服务）。
3. **开发测试白名单**：
   - 仅非生产模式可通过环境变量 `EXTERNAL_MCP_ALLOWLIST_HOSTS`（如 `127.0.0.1,localhost`）显式放行本地自建测试 MCP；`production` 模式忽略并拒绝私网/回环放行配置。

### 4.4 协议自动发现与两层严格只读门禁

1. **协议握手（纯后端程序执行，不经过大模型）**：
   - 扩展 [`StreamableHTTPMCPTransport`](../src/nutripilot/tools/mcp/transport.py) 支持任意自定义单组头（`{auth_header_name: auth_token}`，不再硬编码为 `Bearer`）；
   - 依次执行标准 MCP `initialize` 与 `tools/list`，并将常见失败归类为明确状态（非 MCP 端点/协议错误、401/403 鉴权失败、超时不可达、返回 0 个工具、全被只读门禁拦截）。
2. **两层只读硬拦截**：
   - **第一层（MCP 协议注解拦截）**：读取远端工具 `annotations`（兼容 camelCase 与 snake_case）。凡显式声明 `readOnlyHint is False` 或 `destructiveHint is True`，直接拦截标灰并记录 `blocked_reason="non_readonly_annotation"`；
   - **第二层（工具名语义保守拦截）**：对工具名按 `_`/`-`/驼峰分词，若命中写、删除、发布、外发或执行类动词（`create`, `add`, `insert`, `upsert`, `update`, `edit`, `modify`, `set`, `patch`, `put`, `post`, `delete`, `remove`, `drop`, `purge`, `clear`, `write`, `save`, `send`, `email`, `notify`, `publish`, `execute`, `exec`, `run`, `shell`, `command`, `eval`, `order`, `pay`, `buy`, `book`, `reserve`, `cancel`, `revoke`, `grant`），直接拦截并记录 `blocked_reason="write_like_tool_name"`；
   - **默认不自动全选**：新发现通过两层拦截的只读工具默认处于未勾选状态（`enabled_tool_names` 为空），由用户在界面查看工具名与描述后主动勾选启用，界面显式提示“请仅勾选确认用于只读查询的工具”。
3. **运行期沙箱执行**：
   - 通过 `ScopedToolResolver` 将用户已启用 MCP 的已勾选工具动态包装为 `ext_mcp__{server}__{tool}`（全局工具名加前缀防冲突，参数与描述经清洗截断）；
   - 运行前复核：Server 属于当前 `user_id`、未软删、处于 `enabled=True`、工具仍在当前 `enabled_tool_names` 且通过只读门禁；
   - 复用 [`adapter.py`](../src/nutripilot/tools/mcp/adapter.py) 的结构化清洗（JSON 最大深度 8、单串截断 4,000 字符、总响应限制 **64 KiB**，严禁原样返回图片二进制或超大负载），结果统一标 `source_kind="external_mcp_unverified"`。

---

## 5. 专家子代理（Subagent-as-a-Tool）设计

### 5.1 数据库契约（`user_subagents`，Alembic `0010`）

在 PostgreSQL 新增 `user_subagents` 表（`user_id` 强隔离）：

| 列名 | 类型与约束 | 说明 |
| --- | --- | --- |
| `id` | `UUID PRIMARY KEY` | 服务端生成主键 |
| `user_id` | `BIGINT NOT NULL` | 归属用户 ID |
| `name` | `VARCHAR(48) NOT NULL` | 唯一标识，校验 `^[a-z0-9_]{2,48}$`；不可与内置子代理重名（内置覆写行除外） |
| `display_name` | `VARCHAR(64) NOT NULL` | UI 展示名称（1–64 字） |
| `description` | `VARCHAR(400) NOT NULL` | 能力与触发边界说明（10–400 字，提供给主 `PlannerAgent` 决定何时委托） |
| `system_prompt` | `VARCHAR(4000) NOT NULL` | 子代理补充提示词（20–4000 字，保存和运行前均须过 `RiskGuard`） |
| `allowed_tools` | `JSONB NOT NULL DEFAULT '[]'` | 允许调用的**只读工具名**列表；禁止嵌套 `subagent__*` 与任何写工具 |
| `max_steps` | `INTEGER NOT NULL DEFAULT 4` | 最大工具执行轮数（`1–6`） |
| `enabled` | `BOOLEAN NOT NULL DEFAULT TRUE` | 启用开关 |
| `is_builtin_override` | `BOOLEAN NOT NULL DEFAULT FALSE` | 若为 `TRUE`，仅记录用户对内置子代理的 `enabled` 开关覆写，内置提示词与工具集仍以代码权威定义为准 |
| `version` | `INTEGER NOT NULL DEFAULT 1` | 乐观锁版本 |
| `created_at` / `updated_at` / `deleted_at` | `TIMESTAMPTZ` | 自定义子代理支持 7 天软删恢复（内置覆写行不可删除） |

数量限制：每用户最多创建 20 个未永久清除的自定义子代理。

### 5.2 首期内置 2 个只读专家子代理

| 标识 | 显示名称 | 定位与职责 | 默认绑定只读工具白名单 |
| --- | --- | --- | --- |
| `diet_researcher` | **饮食与食材研究员** | 处理库外菜系/食材做法对比、外食品牌营养线索、烹饪科学原理或季节性食材专题调研；严格区分库内权威数据与外部网络资料 | `get_user_profile`, `get_nutrition`, `query_dietary_guidelines`, `web_search`, `deep_research`（其中联网工具受全局开关与本轮按钮门控） |
| `meal_prep_advisor` | **备餐与采购顾问** | 基于用户生效营养目标、近期已排周餐单与私人食谱，只读整理采购清单分类与分批备餐建议；严格保留未知份量与生熟口径，不自行编造营养数值或绕过确认直接修改餐单 | `get_user_profile`, `get_nutrition_targets`, `get_meal_plans`, `search_personal_recipes`, `get_personal_recipe` |

> 说明：参考 CookHero 对内置 `diet_planner` 的做法，内置子代理在代码层由静态注册表声明权威 `description`、`system_prompt` 与 `allowed_tools`，用户仅可切换启停，不可篡改内置子代理的核心规则。

### 5.3 执行模型、上下文隔离与安全护栏

1. **工具化封装与白名单门控**：
   - 当轮启用的子代理被封装为只读工具 `subagent__{name}`（入参固定为 `{task: str, focus_constraints?: str}`，字数上限 1,000 字）；
   - `PlannerAgent` 按当前意图与用户本轮 `run_options.enabled_subagents` 决定是否调用某个子代理。
2. **子代理内部受限循环（`SubagentRunner`）**：
   - 使用独立临时消息列表运行有限循环（最多 `max_steps` 轮，默认 4 轮），**不把子代理中间推理和网页原文灌入主会话 `messages` 与滚动摘要**，只把脱敏结论与收集到的结构化 `citations` 返回给主图；
   - 运行前自动读取当前用户脱敏安全画像（`allergens`、`dietary_tags`、`dislikes`）作为不可覆写的系统背景约束注入；
   - **禁止嵌套与禁写**：子代理工具集构造器在运行期再次过滤，硬剔除一切 `subagent__*` 与写工具（包括 `create_meal_plan`、`update_user_profile`、`manage_user_memory`、`prepare_*`）；若用户希望将子代理梳理出的采购/菜谱建议真正落库，子代理只返回结构化建议文本，由主对话后续走 NutriPilot 标准预览确认卡片；
   - **共享主图预算**：子代理调用 `BudgetedModelGateway` 与 `ToolExecutor`，直接计入当前任务的全局 `agent_deadline_seconds` 与 `agent_token_budget`，超时或超预算立即中止；
   - **可观测进度与安全守卫**：子代理每步通过既有流式 `custom` 事件发射脱敏活动提示（如 `正在委托「饮食与食材研究员」检索资料`）；最终答复仍必须经过主图 `RecommendationAgent` 与 `OutputGuardNode`（含 `safety_version` 发布前安全复核）才能向用户展示。

---

## 6. 单轮运行参数持久化、HTTP API 与隐私生命周期闭环

### 6.1 单轮运行选项持久化（`RunOptions`）

在 [`schemas.py`](../src/nutripilot/api/schemas.py) 的 `RunRequest` / `ChatRequest` 新增可选字段 `run_options`：

```json
{
  "web_research_mode": "off | search | deep_research",
  "enabled_mcp_tools": ["ext_mcp__amap__maps_weather"],
  "enabled_subagents": ["diet_researcher"]
}
```

- 默认值：`web_research_mode="off"`，`enabled_mcp_tools=None`（若未传则表示不启用扩展 MCP 或按请求显式传入列表为准——具体约定：**`#chat` 前端明确持久化用户的本地选中列表并在每次发消息时显式随 `run_options` 提交；API 未传时默认为空列表不自动启用外部工具，保证无显式授权零外部调用**）；
- [`chat_runs.py`](../src/nutripilot/application/chat_runs.py) 与 [`chat_tasks.py`](../src/nutripilot/infrastructure/chat_tasks.py) 将 `run_options` 随该次 `run_id` 持久化到 `chat_runs` 表，Worker 认领与崩溃恢复时沿用同一 `run_options`，不随页面切换或并发请求漂移。

### 6.2 HTTP API（新增 `/api/v1/extensions`，共享鉴权、`no-store` 与 256 KiB 限额）

| 端点 | 方法 | 用途与关键语义 |
| --- | --- | --- |
| `/api/v1/extensions/capabilities` | `GET` | 返回联网研究是否可用（`web_research_enabled`、`provider` 名称不含密钥）、自定义 MCP 数量上限与状态 |
| `/api/v1/extensions/tools` | `GET` | 返回当前用户可用的分组工具视图（`web_research`、`external_mcp` 按 Server 分组、`subagents` 内置+自定义） |
| `/api/v1/extensions/mcp-servers` | `GET` / `POST` | 列出（含 `include_deleted`）/ 新建自定义只读 MCP；返回脱敏字段与版本 |
| `/api/v1/extensions/mcp-servers/{server_id}` | `PATCH` / `DELETE` | 按 `version` 更新配置或勾选 `enabled_tool_names` / 7 天软删（自动将引用该 MCP 工具的自定义子代理对应工具标为失效提示） |
| `/api/v1/extensions/mcp-servers/{server_id}/restore` | `POST` | 恢复 7 天内的软删 MCP |
| `/api/v1/extensions/mcp-servers/{server_id}/test` | `POST` | 触发 SSRF 检查 + MCP 协议 `initialize` & `tools/list` + 两层只读过滤，落库最新 `discovered_tools` 与诊断状态；亦支持 `/test-draft` 测试未保存输入 |
| `/api/v1/extensions/subagents` | `GET` / `POST` | 列出（内置+自定义，含 `include_deleted`）/ 新建自定义只读子代理（过 `RiskGuard` 与只读工具校验） |
| `/api/v1/extensions/subagents/{name}` | `PUT` / `DELETE` | 更新自定义子代理 / 7 天软删自定义子代理（内置子代理禁止删除返回 `400`） |
| `/api/v1/extensions/subagents/{name}/toggle` | `PATCH` | 一键启停内置或自定义子代理 |
| `/api/v1/extensions/subagents/{name}/restore` | `POST` | 恢复 7 天内的软删自定义子代理 |

### 6.3 隐私导出、永久清除与备份重放闭环

1. **7 天软删恢复窗**：自定义 MCP 与自定义子代理软删后立即从 `#chat` 可选列表隐藏，7 天内可在 `#profile` 管理页恢复；超期由 [`DietPrivacyService.cleanup`](../src/nutripilot/application/diet_privacy.py) 自动永久清理。
2. **ZIP 导出（[`diet_export.py`](../src/nutripilot/infrastructure/diet_export.py)）**：
   - 新增 `custom_mcp_servers.json`（仅含 `id / name / display_name / endpoint / auth_header_name / auth_token_masked / enabled_tool_names / access_mode / deleted_at`，**绝不导出加密密文或明文 Token**）与 `custom_subagents.json`。
3. **永久清除与重放（[`diet_privacy.py`](../src/nutripilot/application/diet_privacy.py) & [`diet_backup.py`](../src/nutripilot/infrastructure/diet_backup.py)）**：
   - `PurgeRequest` 新增 `mcp_server_ids: list[UUID]` 与 `subagent_ids: list[UUID]`；
   - 永久清除同步写入 `diet_purge_tombstones` 与独立 `DeletionJournal`，离线备份恢复重放后已永久清除的 MCP 与子代理配置**绝不复活**。

---

## 7. 前端信息架构与交互设计

保持现有 7 个一级导航结构不变，不新增顶级入口：

1. **聊天页 [`ChatView.tsx`](../web/src/features/chat/ChatView.tsx)（`#chat`）**：
   - **联网切换按钮（DeepSeek 风格）**：在输入区左侧工具栏新增「联网搜索」开关芯片（支持在 `关闭 / 联网搜索 / 深度研究` 间切换，默认关闭；若后端 `web_research_enabled=false` 则置灰并提示“服务端未配置联网检索”）；
   - **「扩展与子代理」折叠胶囊**：紧邻联网按钮放置默认收起的轻量胶囊（如 `扩展 · 2`），点击展开浮层按分组勾选：**外部只读 MCP 工具**（按 Server 折叠）与 **专家子代理**（显示名称与简短职责），本地持久化选择并在提交消息时附带 `run_options`；
   - **进度与未核验来源展示**：在 `#chat-activity` 活动区展示联网检索与专家子代理的中文进度标签（不泄露密钥与内部地址）；在消息引用区用显著样式区分「权威依据」与**「网络参考（未核验）」/「外部工具（未核验）」**，外部链接强制 `target="_blank" rel="noopener noreferrer"` 且仅放行 `http/https`。
2. **个人偏好页 [`ProfileView.tsx`](../web/src/features/profile/ProfileView.tsx)（`#profile`）**：
   - 顶部新增紧凑页内标签切换：**「饮食偏好与记忆」**（保留现有完整功能）与 **「MCP 与子代理」**；
   - **自定义只读 MCP 区块**：新建/编辑表单（名称、Endpoint URL、可选鉴权开关与 Header 名/Token，编辑时留空 Token 表示保持原密钥不修改）、一键「测试连接并发现工具」按钮、清晰列出“可用只读工具（可勾选）”与“已因非只读被系统拦截的工具及原因”、已添加 Server 状态卡片与“显示已删除/7天内恢复”；
   - **专家子代理区块**：内置子代理列表（带「内置」标签、职责说明、工具集与启停开关）+ 自定义子代理 CRUD 表单（标识、名称、触发描述、系统提示词、最大步数 `1–6`、仅只读工具多选器）+ 已创建列表与软删恢复。
3. **数据管理页 [`DataManagement.tsx`](../web/src/features/diet/DataManagement.tsx)（`#diet`）**：
   - 更新导出清单说明，在永久清除面板增加「已删除自定义 MCP」与「已删除专家子代理」分组勾选与影响预览。

---

## 8. 实施工作包（E01–E05）与验收矩阵（X01–X12）

### 8.1 实施工作包（按依赖顺序）

| 工作包 | 范围与核心交付 | 依赖 |
| --- | --- | --- |
| **E01 领域契约、迁移底座与加密/SSRF 沙箱** | `pyproject.toml` 引入 `cryptography`、`config.py` 扩展、`domain/extensions.py`、`domain/models.py` 扩展 `Citation.trust_level`、Alembic `0010`（`user_mcp_servers`、`user_subagents`、`chat_runs.run_options`、`diet_purge_tombstones`）、`extensions_store.py`（Memory/PG 双仓储 + AEAD 加解密）及 SSRF 校验器 | 无 |
| **E02 可插拔联网研究与自定义只读 MCP 运行时** | `WebResearchProvider` 协议、`TavilyWebResearchProvider` + `FakeWebResearchProvider`、`web_search` / `deep_research` 工具；自定义 `StreamableHTTPMCPTransport` 鉴权头、协议握手发现、两层只读过滤与 `ScopedToolResolver`；防注入文本消毒与降级事件 | E01 |
| **E03 专家子代理、单轮编排与安全守卫** | `SubagentRunner`、2 个内置只读专家（`diet_researcher`、`meal_prep_advisor`）及通用执行器；`AgentState` / `IntentAgent` / `PlannerAgent` / `ToolExecutionNode` / `RecommendationAgent` / `OutputGuardNode` / `RiskGuard` 接线；`chat_runs` / `chat_tasks` 持久化 `run_options` | E01, E02 |
| **E04 HTTP API、隐私闭环与前端联动** | `/api/v1/extensions/*` 全套接口、`RunRequest`/`ChatRequest` 扩展、`DietPrivacyService` / `diet_export` / `diet_backup` 同步脱敏导出与墓碑清除重放；前端 `#chat` 联网开关+折叠胶囊+未核验引用、`#profile`「MCP 与子代理」标签页、`#diet` 扩展清除 | E01–E03 |
| **E05 工程回归、双视口浏览器与真实联调验收** | `Ruff` / `mypy` / `check_diet_contract.py` / 全量 `pytest`（含外部 PG 16 + Redis 7 + Qdrant）、Playwright `1440×900` & `390×844` 双视口回归、以及真实 `qwen-plus` + 真实 `Tavily` + 隔离测试本地白名单测试 MCP 人工复核 | E01–E04 |

### 8.2 验收标准（X01–X12 全部通过才称完整交付）

| 验收项 | 必须证明 |
| --- | --- |
| **X01 跨用户严格隔离** | 用户 A 创建的自定义 MCP（含鉴权密钥）、勾选工具、自定义子代理与内置启停状态，用户 B 通过列表、详情、测试、删除、恢复或聊天 `run_options` 均不可见且全部拒绝 |
| **X02 密钥加密与零回传** | `auth_token` 在数据库中为 AEAD 密文；API 响应、导出 ZIP、检查点、Trace 事件与前端 DOM 均不包含明文或密文 Token |
| **X03 SSRF 与重定向拦截** | 指向 `127.0.0.1`、`localhost`、私网段、`169.254.169.254`、内嵌凭据 URL、`file://` 及返回 `302` 跳往内网的端点在生产模式下全部被拦截（除非测试环境显式配置白名单主机） |
| **X04 MCP 协议发现与只读门禁** | 真实协议握手能拉取工具、正确区分非 MCP 端点/鉴权失败/空工具；`readOnlyHint=false`、`destructiveHint=true` 或写操作命名工具被拦截标灰且运行期无法被任何模型或参数强行调用 |
| **X05 可插拔联网与未核验隔离** | `off` / `fake` / `tavily` 三态按开关工作；联网结果与外部 MCP 均标注 `web_unverified` / `external_mcp_unverified`，不升级为已验证营养或过敏原依据，不污染公共库与个人饮食表 |
| **X06 防注入与发布前安全复核** | 含提示词注入指令的网页摘录、外部 MCP 响应或子代理配置无法绕过 `RiskGuard`、`OutputGuard`、过敏原门禁或触发站内写工具；长耗时联网/子代理期间若用户修改过敏原，`safety_version` 复核立即拦截陈旧回答 |
| **X07 专家子代理边界与预算** | `diet_researcher` 与 `meal_prep_advisor` 及自定义子代理仅可调用只读工具，硬禁止嵌套调用 `subagent__*` 与站内写工具；子代理消耗严格计入主任务全局时间与 Token 预算 |
| **X08 多进程一致与断线恢复** | API 进程写入 `run_options` 与 MCP/子代理配置后，独立 Worker 进程立即生效而不污染其他用户；流式过程断线重连、取消与崩溃恢复保留原 `run_options` 一致性 |
| **X09 隐私导出与墓碑不复活** | 软删 7 天内可恢复、超期自动清理；ZIP 导出含脱敏 JSON；永久清除写 `diet_purge_tombstones` 与 `DeletionJournal`，离线备份恢复重放后配置不复活 |
| **X10 前端交互与双视口无溢出** | `1440×900` 与 `390×844` 通过 `#chat` 联网开关/折叠胶囊/未核验链接渲染、`#profile`「MCP 与子代理」CRUD/测试发现/勾选/恢复、`#diet` 永久清除，0 `page_errors` 与 0 横向溢出 |
| **X11 全量工程与外部回归** | `ruff`、`mypy`、`check_diet_contract.py`、前端 `typecheck/build`、全量 `pytest`（含外部 PG 16 / Redis 7 / Qdrant）全部通过 |
| **X12 真实模型与真实联网/MCP 复核** | 在隔离环境使用真实 `qwen-plus` + 真实 `Tavily`（有限样本，不折算整体准确率）及受控测试 MCP 服务完成端到端人工交互复核并留存验收报告 |

---

## 9. 变更控制

1. 本文件保存为正式设计基线，作为后续 **E01–E05** 编码、数据库迁移、测试与验收的唯一依据；
2. 实施前未获 xerina 明确授权开工，不提前修改代码、数据库迁移或已冻结的饮食/私人食谱/长期记忆契约；
3. 若后续调整联网 Provider 清单、外部 MCP 访问策略或子代理能力范围，须先更新本基线及对应验收标准，再改动实现。
