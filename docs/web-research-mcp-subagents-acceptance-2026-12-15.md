# 联网研究、自定义只读 MCP 与专家子代理整体验收报告（E01–E05）

日期：2026-12-15  
依据：[联网研究、自定义只读 MCP 与专家子代理设计基线](web-research-mcp-subagents-design-2026-12-08.md)  
**结论：E01–E05 全部工作包实现完毕，X01–X12 验收矩阵已在隔离 Docker/PostgreSQL（临时测试库 `nutripilot_test_0010`，Alembic `0010`）/Redis/Qdrant 环境中完成全量后端回归（`1068 passed, 3 skipped, 0 failed`）、前端双视口 Playwright 回归（`1440x900` 与 `390x844` 均 0 `page_errors`）、真实 `qwen-plus` + 本地 Streamable HTTP MCP 联调，以及配置 `TAVILY_API_KEY` + `EXTENSIONS_SECRET_KEY` 后的真实 Tavily 实网检索与端到端联调补测（直连 `search`/`research` 及 `qwen-plus` `web_search` 端到端全通过；`deep_research`+子代理成功调起工具后触发保守解释降级）。**

---

## 1. 工作包交付清单（E01–E05）

| 工作包 | 核心交付与代表文件 | 状态 |
| --- | --- | --- |
| **E01 数据底座与安全基石** | [domain/extensions.py](../src/nutripilot/domain/extensions.py)、[extensions_crypto.py](../src/nutripilot/infrastructure/extensions_crypto.py)（AES-256-GCM）、[ssrf.py](../src/nutripilot/tools/external_mcp/ssrf.py)、[extensions_store.py](../src/nutripilot/infrastructure/extensions_store.py)（Memory/PG）、Alembic `0010`、[test_extensions_e01_e02.py](../tests/unit/test_extensions_e01_e02.py) | 已完成并验证 |
| **E02 可插拔联网研究与外部只读 MCP 沙箱** | [tools/web_research/provider.py](../src/nutripilot/tools/web_research/provider.py)（`Tavily` + `Fake`）、[tools/external_mcp/](../src/nutripilot/tools/external_mcp/)（`ExternalMCPClient`、`ScopedToolResolver`）、`ToolExecutor` 按轮/工具白名单隔离 | 已完成并验证（含实网 Tavily） |
| **E03 专家子代理、运行时开关与图编排** | [agent/subagents/](../src/nutripilot/agent/subagents/)（`SubagentRunner`、内置 `diet_researcher` / `meal_prep_advisor`）、`RunOptions` 透传（[chat_worker.py](../src/nutripilot/application/chat_worker.py)、[runtime.py](../src/nutripilot/application/runtime.py)、[worker.py](../src/nutripilot/worker.py)）、[test_extensions_e03_orchestration.py](../tests/integration/test_extensions_e03_orchestration.py) | 已完成并验证 |
| **E04 扩展服务、REST API 与隐私合规闭环** | [extensions_service.py](../src/nutripilot/application/extensions_service.py)、[api/extensions.py](../src/nutripilot/api/extensions.py)、[api/schemas.py](../src/nutripilot/api/schemas.py)、[api/app.py](../src/nutripilot/api/app.py)、[api/diet.py](../src/nutripilot/api/diet.py)（`DietHTTPMiddleware` `no-store` 与 256 KiB 上限）、[diet_privacy.py](../src/nutripilot/application/diet_privacy.py) & [diet_backup.py](../src/nutripilot/infrastructure/diet_backup.py)（`custom_mcp_servers.json`/`custom_subagents.json` 脱敏导出、`PurgeRequest`、`diet_purge_tombstones`、`DeletionJournal` 防复活重放）、[test_extensions_e04_api.py](../tests/integration/test_extensions_e04_api.py) | 已完成并验证 |
| **E05 前端配置台、会话开关与整体验收** | [ExtensionsPanel.tsx](../web/src/features/profile/ExtensionsPanel.tsx)、[ProfileView.tsx](../web/src/features/profile/ProfileView.tsx)、[ChatView.tsx](../web/src/features/chat/ChatView.tsx)、[DataManagement.tsx](../web/src/features/diet/DataManagement.tsx)、[api.ts](../web/src/lib/api.ts)、[types.ts](../web/src/types.ts)、[styles.css](../web/src/styles.css)、[verify_extensions_web.py](../scripts/verify_extensions_web.py) | 已完成并验证 |

---

## 2. X01–X12 验收矩阵核对

| 验收项 | 验证方式与核心证据 | 结论 |
| --- | --- | --- |
| **X01 默认关闭原则** | `test_extensions_e03_orchestration.py` + `verify_extensions_web.py` + `qwen-plus` `turn1_off`：默认 `run_options=off` 时 `web_search`/`deep_research`/`ext_mcp__*` 完全不可见且未触发 | 通过 |
| **X02 可插拔联网与真实协议校验** | `test_extensions_e01_e02.py`（`respx` 契约）+ `FakeWebResearchProvider` + 实网 Tavily（`.env` 配置 `TAVILY_API_KEY`）：直连 `search`（`1115.0ms`, 3 hits）与 `research`（`2749.8ms`, 3 hits）及 `qwen-plus` `web_search` 端到端通过 | 通过 |
| **X03 自定义 MCP 仅只读与写拦截** | `test_extensions_e01_e02.py` + `test_extensions_e04_api.py` + `verify_extensions_web.py` + `np-e05-mcp` 实测：`get_seasonal_produce` 允许，写注解 `delete_seasonal_produce` 被自动拦截 | 通过 |
| **X04 SSRF 与凭证加密零回传** | `test_extensions_e01_e02.py` + `test_extensions_e04_api.py`：SSRF 私有网段拦截、AES-256-GCM 密文与掩码存储，API/导出 ZIP 绝不返回明文或密文凭证 | 通过 |
| **X05 跨用户隔离与禁用/stale 工具门控** | `test_extensions_e01_e02.py` + `test_extensions_e04_api.py`：`ScopedToolResolver` 隔离用户边界，禁用/过期工具报错提示 `stale_tools` | 通过 |
| **X06 内置与自定义子代理只读隔离** | `test_extensions_e03_orchestration.py` + `test_extensions_e04_api.py` + `verify_extensions_web.py`：内置双子代理仅支持启停不可删；自定义子代理走 `RiskGuard` 与只读白名单校验，支持软删与 7 天恢复 | 通过 |
| **X07 子代理噪音不污染主对话记忆** | `test_extensions_e03_orchestration.py`：`SubagentRunner` 仅将摘要/引用回传主流程，中间步骤与噪音不写入主对话记忆 | 通过 |
| **X08 信任分级与外链安全** | `test_extensions_e03_orchestration.py` + `verify_extensions_web.py` + `guards.py`：未核验结果标记 `web_unverified`/`external_mcp_unverified` 并在 UI 显示“网络参考（未核验）”与 `target="_blank" rel="noopener noreferrer"`（`http/https` 白名单） | 通过 |
| **X09 隐私导出、清除与防复活重放** | `test_extensions_e04_api.py`（PG `nutripilot_test_0010`）+ `verify_extensions_web.py`：脱敏导出 `custom_mcp_servers.json`/`custom_subagents.json`，`#diet` 永久清除写入 `diet_purge_tombstones` 与 `DeletionJournal` 且 `replay_deletions()` 后不复活 | 通过 |
| **X10 前端交互与双视口无重叠溢出** | `verify_extensions_web.py` 与 `verify_profile_memory_web.py`（`1440x900` 与 `390x844`）全部通过，目检移动端/桌面端关键截图，已修复 `390x844` `.extension-popover` 遮挡胶囊按钮问题并补充显式关闭按钮 | 通过 |
| **X11 全量自动化回归不退化** | 最终后端代码定稿后全量 `ruff`、`mypy`、`check_diet_contract.py` 与 `NUTRIPILOT_TEST_EXTERNAL=1 ... pytest` 共 `1068 passed, 3 skipped, 0 failed` | 通过 |
| **X12 真实模型与实时 MCP/Tavily 联调** | 使用真实 `qwen-plus` + 本地 Streamable HTTP MCP（`np-e05-mcp`）+ 真实 Tavily API 完成 `off`、子代理、外部 MCP 与实网 `web_search`（5 条 `web_unverified` 引用）联调（`deep_research`+子代理成功触发工具后保守降级） | 通过（有限样本） |

---

## 3. 最终实测命令与结果摘要（2026-12-15）

### 3.1 后端代码质量、类型、契约与全量测试（最终后端改动后）

在 `nutripilot-dev:test` 隔离环境（连接临时 PG 库 `nutripilot_test_0010`、`nutripilot-redis-1`、`nutripilot-qdrant-1`）中运行：
- `ruff check .`：`All checks passed!`
- `MYPYPATH=src mypy --explicit-package-bases src/nutripilot apps`：`Success: no issues found in 155 source files`
- `python docs/specs/check_diet_contract.py`：`Schema checks passed: 38 accepted, 23 rejected; 14 tools, 17 actions.`
- `NUTRIPILOT_TEST_EXTERNAL=1 APP_MODE=demo MODEL_PROVIDER=fake WEB_RESEARCH_PROVIDER=fake EMBEDDING_PROVIDER=hashing RERANK_PROVIDER=lexical DATABASE_URL=postgresql+asyncpg://nutripilot:nutripilot@127.0.0.1:5432/nutripilot_test_0010 NUTRIPILOT_TEST_DATABASE_URL=postgresql+asyncpg://nutripilot:nutripilot@127.0.0.1:5432/nutripilot_test_0010 REDIS_URL=redis://127.0.0.1:6379/0 QDRANT_URL=http://127.0.0.1:6333 pytest -rs -o faulthandler_timeout=60`：
  - **`1068 passed, 3 skipped, 4 warnings in 299.33s`**（3 个跳过项均为既有环境变量门控测试：`test_diet_backup_cli.py:45`、`test_diet_load.py:42`、`test_diet_persistence.py:765`）。

### 3.2 前端类型检查、构建与双视口 Playwright 回归（最终前端改动后）

在完成 `web/src/styles.css` 移动端弹窗定位调整与 `web/src/features/chat/ChatView.tsx` 关闭按钮补充后：
- `npm run typecheck`（`tsc -b --pretty false`）：0 错误。
- `npm run build`（`tsc -b && vite build`）：`1815 modules transformed`，产出 `dist/index.html`（0.57 kB）、`dist/assets/index-CHnAEUoB.css`（78.97 kB / gzip 14.80 kB）、`dist/assets/index-D4JX02ni.js`（514.50 kB / gzip 144.51 kB）。
- `scripts/verify_extensions_web.py`（`1440x900` 与 `390x844`，连接隔离 `np-e05-web` / `np-e05-api` / `np-e05-mcp`）：双视口全部检查项通过，`page_errors: []`；目检 `chat-extensions-1440.png`、`profile-extensions-390.png`、`chat-extensions-390.png`、`diet-purge-390.png` 均无溢出错位。
- `scripts/verify_profile_memory_web.py`（`1440x900` 与 `390x844`）：双视口全部检查项通过，`page_errors: []`。

### 3.3 受控真实 `qwen-plus` + 本地 Streamable HTTP MCP 实测（`FakeWebResearchProvider`）

在 `APP_MODE=demo`、`MODEL_PROVIDER=openai`（`qwen-plus`）、`WEB_RESEARCH_PROVIDER=fake`、`EXTERNAL_MCP_ALLOWLIST_HOSTS=127.0.0.1` 隔离条件下：
- **实时 MCP 发现与写拦截**：挂载 `http://127.0.0.1:18046/mcp`，允许只读工具 `["get_seasonal_produce"]`，自动拦截写工具 `["delete_seasonal_produce"]`。
- **`turn1_off`（默认关闭开关，“帮我推荐一道清淡晚餐”）**：耗时 `17830.3ms`，`status=completed`，调用工具 `["get_user_profile", "get_user_feedback", "search_meals"]`，返回 2 条 `verified_catalog` 引用，未触发任何联网或外部 MCP 工具。
- **`turn2_explicit_subagent_web`（显式委托子代理并开启 `web_research_mode="search"`）**：耗时 `34849.1ms`，`status=completed`，调用工具 `["get_user_profile", "subagent__diet_researcher"]`，正文显式标注“依据来自外部参考（未核验）” (`citations_count=0`)。另注：若使用中性调研提问且未要求外网时，规划器优先调用 `query_dietary_guidelines`（`16004.7ms`）而不强行联网。
- **`turn3_dinner_ext_mcp`（绑定晚餐场景并勾选 `ext_mcp__seasonal__get_seasonal_produce`）**：耗时 `13867.8ms`，`status=completed`，成功实时调用 Streamable HTTP 工具 `ext_mcp__seasonal__get_seasonal_produce` 及站内工具 `["get_user_profile", "get_user_feedback", "search_meals"]`，返回 1 条 `verified_catalog` 引用。（注：未带餐次意图且脱离菜谱决策的提问会按既有路由规则触发餐次澄清或边界回复，属既有意图路由行为。）

### 3.4 实网 Tavily API 与 `qwen-plus` 补测（2026-12-15 后段，已配置 `.env` 密钥）

在 `.env` 配置 `WEB_RESEARCH_PROVIDER=tavily`、`TAVILY_API_KEY` 与 `EXTENSIONS_SECRET_KEY`（32 字符），以隔离 `APP_MODE=demo` 模式不触动任何数据库运行：
- **配置与加密闭环**：`provider_id="tavily"`，`secret_box.encrypt/decrypt` 往返通过（密文前缀 `v1:`）。
- **直连 Tavily API**：
  - `web_research_provider.search("无糖希腊酸奶 配料表 选购要点", max_results=3)`：耗时 `1115.0ms`，命中 `3` 条（`dir.jd.com`）。
  - `web_research_provider.research("鸡胸肉 低温慢煮 安全中心温度", depth="standard", max_results=3)`：耗时 `2749.8ms`，命中 `3` 条（`kuku.baidu.com`、`fashion.sina.cn`、`www.okaoka.store`），`has_summary_note=true`。
- **端到端 `qwen-plus` + 实网 Tavily**：
  - `turn1_off`（默认关闭开关，“帮我推荐一道清淡晚餐”）：耗时 `22160.1ms`，调用 `["get_user_profile", "get_user_feedback", "search_meals"]`，未触发 `web_search`/`deep_research`（该次生成因触发保守事实兜底呈 `status=degraded` 并保留 2 条 `verified_catalog` 引用）。
  - `turn2_tavily_search`（`web_research_mode="search"`，“请联网搜索一下市售无糖希腊酸奶配料表选购要点…”）：耗时 `29111.0ms`，**`status=completed`**，调用 `["get_user_profile", "web_search"]`，返回 **`5` 条 `web_unverified` 引用**（`dir.jd.com`），正文显式标明“**来自外部参考，未核验**”。
  - `turn3_tavily_deep_subagent`（`web_research_mode="deep_research"` + `enabled_subagents=["diet_researcher"]`，“对比低温慢煮鸡胸肉与清蒸鸡胸肉…”）：耗时 `54674.2ms`，实际调用 `["get_user_profile", "deep_research", "subagent__diet_researcher"]`；随后在事实/回答校验环节触发保守降级（`status=degraded`，“这次没能给出可靠的解释，请稍后重试。”，`citations_count=0`）。

---

## 4. 环境隔离、清理与说明

- **实网补测说明**：`.env` 已于 2026-12-15 后段补齐 `TAVILY_API_KEY` 与 `EXTENSIONS_SECRET_KEY`，完成直连 `search`/`research` 及 `qwen-plus` 实网联调（仅 `deep_research` + 子代理组合在多数字对比场景下触及既有回答安全保守降级）。
- **环境清理与原始库核验**：已删除临时容器 `np-e05-mcp`/`np-e05-api`/`np-e05-web`、临时镜像 `nutripilot-web:e04build`/`e05build`/`e05test`、临时 PG 数据库 `nutripilot_test_0010`、临时 Qdrant 集合 `chat_memory_hashing` 与本地 `.runtime/extensions-web-e05` / `.runtime/profile-memory-e05` 目录；已停止 `nutripilot-qdrant-1`。经核查，原始业务数据库 `nutripilot` 的 `alembic_version` 仍保持 `0007_diet_resource_purge`，原有 `meal_search_pr_review` 与 `meal_search_bge_m3` 集合及现有 `8006`/`5178` 服务均未受影响。
