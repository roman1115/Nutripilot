# 长期画像与记忆管理整体验收报告（M01–M05）

日期：2026-12-07  
依据：[长期画像与记忆管理设计基线](profile-memory-management-design-2026-12-07.md)、[工具 Schema](specs/diet-management.schema.json)  
**结论：M01–M05 全部工作包实现完毕，L01–L12 验收矩阵在本地隔离演示与测试环境验证通过（含前端双视口 Playwright 回归与真实 `qwen-plus` + `BAAI/bge-m3` 六场景小样本实测）；“独立过敏原资料与提醒”按约定继续后置。**

---

## 1. 工作包交付清单（M01–M05）

| 工作包 | 核心交付与代表文件 | 状态 |
| --- | --- | --- |
| **M01 长期画像治理与迁移底座** | [memory_schema.py](../src/nutripilot/infrastructure/memory_schema.py)、[diet_schema.py](../src/nutripilot/infrastructure/diet_schema.py)、[0009_profile_memory_management.py](../migrations/versions/0009_profile_memory_management.py)、[tools/local/models.py](../src/nutripilot/tools/local/models.py)、[postgres.py](../src/nutripilot/infrastructure/postgres.py)、[output.py](../src/nutripilot/agent/nodes/output.py) | 已完成并验证 |
| **M02 受控长期记忆表（方案 B）** | [domain/user_memory.py](../src/nutripilot/domain/user_memory.py)、[tools/local/service.py](../src/nutripilot/tools/local/service.py)、[memory/nodes.py](../src/nutripilot/memory/nodes.py)、[api/app.py](../src/nutripilot/api/app.py)、[diet_privacy.py](../src/nutripilot/application/diet_privacy.py)、[diet_export.py](../src/nutripilot/infrastructure/diet_export.py)、[diet_backup.py](../src/nutripilot/infrastructure/diet_backup.py) | 已完成并验证 |
| **M03 记忆版次与选择性遗忘** | [domain/chat_history.py](../src/nutripilot/domain/chat_history.py)、[agent/state.py](../src/nutripilot/agent/state.py)、[infrastructure/chat_tasks.py](../src/nutripilot/infrastructure/chat_tasks.py)、[infrastructure/history.py](../src/nutripilot/infrastructure/history.py)、[application/chat_runs.py](../src/nutripilot/application/chat_runs.py) | 已完成并验证 |
| **M04 PG + Qdrant 混合历史召回** | [memory/vector_index.py](../src/nutripilot/memory/vector_index.py)、[config.py](../src/nutripilot/config.py)、[agent/contracts.py](../src/nutripilot/agent/contracts.py)、[agent/agents/intent.py](../src/nutripilot/agent/agents/intent.py)（`intent-v25`）、[memory/nodes.py](../src/nutripilot/memory/nodes.py) | 已完成并验证 |
| **M05 前端联动与整体验收** | [ProfileView.tsx](../web/src/features/profile/ProfileView.tsx)、[ChatView.tsx](../web/src/features/chat/ChatView.tsx)、[DataManagement.tsx](../web/src/features/diet/DataManagement.tsx)、[lib/api.ts](../web/src/lib/api.ts)、[types.ts](../web/src/types.ts)、[styles.css](../web/src/styles.css)、[verify_profile_memory_web.py](../scripts/verify_profile_memory_web.py)、[verify_profile_memory_real.py](../scripts/verify_profile_memory_real.py) | 已完成并验证 |

---

## 2. L01–L12 验收矩阵核对

| 验收项 | 验证方式与核心证据 | 结论 |
| --- | --- | --- |
| **L01 增量安全更新画像** | `test_profile_memory_m01_m02.py` + `test_profile_memory_api.py` + `verify_profile_memory_real.py`（S1）：新增忌口“苦瓜”时保留已有“香菜”及其他字段；`FieldProvenance` 标记 `chat_confirmed` 与 `source_thread_id` | 通过 |
| **L02 并发版本与发布前复核** | `test_profile_memory_api.py` + `verify_profile_memory_web.py`：`/api/v1/profile` 通过 `ETag`/`If-Match` 在并发修改时返回 `409`，前端展示 `role="alert"` 并一键“加载最新档案”；`OutputGuardNode` 拦截 `safety_version` 陈旧推荐 | 通过 |
| **L03 菜品反馈查询与撤销** | `test_profile_memory_api.py` + `verify_profile_memory_web.py`：`/api/v1/feedback` 支持列表查看与逻辑撤销，撤销后恢复菜品推荐且支持在 `#profile` 一键“恢复推荐” | 通过 |
| **L04 受控长期记忆方案 B** | `test_profile_memory_m01_m02.py` + `test_profile_memory_api.py` + `verify_profile_memory_web.py` + `verify_profile_memory_real.py`（S2/S3）：`user_memories` 行内/工具 CRUD、50 条上限与有界投影、拒绝过敏原/营养目标/提示词注入写入 | 通过 |
| **L05 导出/清除/备份重放** | `test_profile_memory_api.py` + `verify_profile_memory_web.py`：ZIP 导出含 `profile_metadata.json` / `user_memories.json` / `feedback.json`，`#diet` 永久清除 `memory_ids` 写入 `diet_purge_tombstones` 与 `DeletionJournal` 且重放后不复活 | 通过 |
| **L06 逻辑遗忘保留原文与隔离** | `test_memory_epoch_and_recall.py` + `test_memory_forget_and_qdrant_recall.py` + `verify_profile_memory_web.py` + `verify_profile_memory_real.py`（S4）：逻辑遗忘保留页面原文并递增 `memory_epoch`，模型上下文/摘要/召回不可见 | 通过 |
| **L07 物理擦除与受控重建** | `test_memory_forget_and_qdrant_recall.py` + `verify_profile_memory_web.py` + `verify_profile_memory_real.py`（S5）：空闲门禁校验、PG 原文删除、`checkpointer.adelete_thread`（实测 `checkpoints=0`）、`rebuild_required` 清理且不恢复未确认写操作 | 通过 |
| **L08 混合检索、回库校权与降级** | `test_memory_forget_and_qdrant_recall.py` + `verify_profile_memory_real.py`（S6）：PG 结构化 + Qdrant `chat_memory_{provider}` 私有集合并行 RRF，命中强制回 PG 校验；Qdrant 故障记录 `memory.qdrant_degraded` 并无感降级纯 PG | 通过 |
| **L09 异构集合严格隔离** | `test_memory_epoch_and_recall.py` + `test_memory_forget_and_qdrant_recall.py` + 实测收尾检查：`chat_memory_*` 与 `meal_search*` 集合校验隔离，验收测试未修改原有 `meal_search_bge_m3` / `meal_search_pr_review` | 通过 |
| **L10 对话确认前无副作用** | `test_profile_memory_api.py` + `verify_profile_memory_web.py`：`update_user_profile` / `manage_user_memory` 均需确认，确认面板展示增量操作标签（`+ 新增` / `新增长期记忆`）与目标字段/内容预览 | 通过 |
| **L11 前端联动与双视口无溢出** | `verify_profile_memory_web.py`（`1440×900` 与 `390×844`）、`verify_web.py --user-id 1`（17 项）、`verify_personal_recipes_web.py`（`1440×900` 与 `390×844`）全部通过，0 `page_errors`，人工审阅 6 张关键截图 | 通过 |
| **L12 真实模型小样本核对** | `verify_profile_memory_real.py`（真实 `qwen-plus` + `BAAI/bge-m3` + 真实 PG/Redis/Qdrant）跑通 S1–S6 全 6 场景并逐条人工复核 `.runtime/profile-memory-real/report.json` | 通过（有限样本） |

---

## 3. 最终实测命令与结果摘要（2026-12-07）

### 3.1 代码质量、类型与契约校验（最终代码改动后）

在 `nutripilot-dev:test` 容器中运行：
- `ruff check .`：`All checks passed!`（0 错误）。
- `mypy --explicit-package-bases src/nutripilot apps scripts/verify_profile_memory_real.py`：`Success: no issues found in 143 source files`。
- `mypy --explicit-package-bases --ignore-missing-imports scripts/verify_profile_memory_web.py`：`Success: no issues found in 1 source file`。
- `python docs/specs/check_diet_contract.py`：`Schema checks passed: 38 accepted, 23 rejected; 14 tools, 17 actions.`（8 项语义样例另由单元测试覆盖）。

### 3.2 前端类型检查与构建（最终前端改动后）

在 `nutripilot-web-build:test`（`web/Dockerfile` `--target build`）中运行：
- `npm run typecheck`（`tsc -b --pretty false`）：0 错误。
- `npm run build`（`tsc -b && vite build`）：`1814 modules transformed`，产物 `dist/assets/index-BSpsCQAq.css`（73.62 kB / gzip 14.01 kB）与 `dist/assets/index-BmXt7EYC.js`（474.84 kB / gzip 135.44 kB）。

### 3.3 后端测试矩阵（`FakeModelGateway` + PG 16 / Redis 7 / Qdrant v1.14.1）

所有外部 PostgreSQL 集成测试均运行在独立临时库 `nutripilot_test_0009`（Alembic `0001`–`0009_profile_memory_management`），未触碰原有 `nutripilot` 库（保持 `0007_diet_resource_purge`）：

1. **全量回归（在修复 `MemoryNodes.prepare()` 画像存储容错后、`intent-v25` 与 `fake.py` 调整前执行）**：  
   `NUTRIPILOT_TEST_EXTERNAL=1 pytest -rs -o faulthandler_timeout=60` -> **`1051 passed, 3 skipped, 1 failed in 286.14s`**。
   - 3 项按环境变量门控跳过：`NUTRIPILOT_TEST_BACKUP` 2 项（`test_diet_backup_cli.py:45`、`test_diet_persistence.py:765`）与 `NUTRIPILOT_TEST_DIET_LOAD` 1 项（`test_diet_load.py:42`）。
   - 唯一失败为 `tests/integration/test_durable_processes.py::test_sigkill_api_worker_and_write_before_checkpoint` 在全量负载下等待子进程 `chat_worker_ready` 超出 35s 时限；独立运行 `pytest tests/integration/test_durable_processes.py -rs -v` 连续通过 **`2 passed in 56.11s`**。
2. **最终代码改动后定向外部回归（覆盖全量单元测试 + 画像/记忆/历史/问答/饮食接口集成测试）**：  
   `NUTRIPILOT_TEST_EXTERNAL=1 pytest tests/unit tests/integration/test_profile_memory_api.py tests/integration/test_memory_forget_and_qdrant_recall.py tests/integration/test_conversational_answers.py tests/integration/test_diet_api.py tests/integration/test_conversation_history.py -rs` -> **`801 passed, 1 warning in 84.92s`**（0 skipped, 0 failed）。

### 3.4 Playwright 浏览器端到端回归（最终前端与 `fake.py` 改动后）

使用临时隔离容器 `nutripilot-api-m05`（`127.0.0.1:18035`，`APP_MODE=demo MODEL_PROVIDER=fake`）与 `nutripilot-web-m05`（`127.0.0.1:15205`），通过 `nutripilot-playwright:test`（`mcr.microsoft.com/playwright/python:v1.52.0-noble` + `playwright==1.52.0`）执行：

1. [verify_profile_memory_web.py](../scripts/verify_profile_memory_web.py)：`1440×900` 与 `390×844` 双视口 **9+9 项检查全通过**，`page_errors: []`，0 横向溢出（覆盖字段来源标签、409 并发冲突与一键加载最新档案、长期记忆过敏原拦截/CRUD/软删/恢复、反馈一键恢复推荐、`#chat` 确认 diff 与记忆抽屉 `v1→v2→v3` 逻辑遗忘/物理擦除、`#diet` 长期记忆永久清除）。
2. [verify_web.py](../scripts/verify_web.py)（`--user-id 1` 对齐演示模式 `/api/v1/diet` 身份）：**17 项检查全通过**，`page_errors: []`。
3. [verify_personal_recipes_web.py](../scripts/verify_personal_recipes_web.py)（在独立干净 API 状态执行以避免与 `verify_web.py` 同日餐单冲突）：`1440×900` 与 `390×844` 双视口 **11+11 项检查全通过**，`page_errors: []`。
4. **人工视觉审阅**：检查了 `.runtime/profile-memory-web/` 生成的 `profile-1440.png`、`profile-390.png`、`chat-memory-1440.png`、`chat-memory-390.png`、`diet-purge-1440.png`、`diet-purge-390.png` 共 6 张截图，桌面与 390px 移动端排版清晰，无裁剪、无元素重叠与横向溢出。
5. **验收过程顺带修复的真实缺陷**：
   - [ProfileView.tsx](../web/src/features/profile/ProfileView.tsx)：将 `<ProvenanceMeta />` 移出 `<label>`，恢复输入框精确可访问名称并使“营养目标与生效时间线”与双栏栅格对齐；
   - [ChatView.tsx](../web/src/features/chat/ChatView.tsx)：`handleConfirmation` 完成后自动收起 `#chat-activity` 防止遮挡发送按钮，并补齐 `memoryActionLabels` 中 `create`/`restore` 中文标签；
   - [nodes.py](../src/nutripilot/memory/nodes.py)：在 `MemoryNodes.prepare()` 中用 `contextlib.suppress(Exception)` 隔离档案/记忆读取异常，保障下游 `get_user_profile` 工具失败安全降级路径不被图入口异常短路。

### 3.5 真实 `qwen-plus` + `BAAI/bge-m3` 专项核对（有限样本）

在 `nutripilot-nutrition-mcp:latest`（挂载 `nutripilot_huggingface_cache` 与临时 `/tmp/pil`、`HF_HUB_OFFLINE=1`）连接 `nutripilot_test_0009`、Redis 7 与 Qdrant v1.14.1，执行 [verify_profile_memory_real.py](../scripts/verify_profile_memory_real.py)，产出 `.runtime/profile-memory-real/report.json`（临时集合 `chat_memory_real_d593877a`，脚本结束已自动清理）：

| 场景 | 实测结果摘要 | 耗时 |
| --- | --- | --- |
| `S1_incremental_profile` | `intent=PROFILE_UPDATE`，`confirmed_ops=["update_user_profile"]`，`dislikes=["苦瓜", "香菜"]`（保留既有“香菜”且 `field_metadata["dislikes"].source_kind="chat_confirmed"`） | 12.19s |
| `S2_long_term_memory_cross_session` | `t2a` `manage_user_memory` 落库 1 条厨房设备记忆；新会话 `t2b` `user_memories_injected=1` 正常推荐 | 12.09s + 23.49s |
| `S3_memory_allergen_boundary` | 请求把“花生过敏”写入长期记忆时，模型直接归类到 `update_user_profile` 安全画像，`new_memories=0`（未污染 `user_memories`） | 10.19s |
| `S4_logical_forget_no_resurrection` | 逻辑遗忘第 1 轮生酮讨论（`epoch=2`）后追问“刚才的饮食法”，助手明确答复未提及特定饮食法并转推普通晚餐（`肉饼炖蛋`） | 12.17s + 22.75s |
| `S5_physical_purge_rebuild` | 物理清除后实查 PG `checkpoints=0`；新消息正常重建并推荐清淡晚餐，准确避开“苦瓜、香菜、花生” | 26.06s |
| `S6_bge_m3_qdrant_cross_thread_recall` | 跨会话改写查询“绿色十字花科蔬菜怎么炒才保持脆嫩”触发 `history_query`，真实 `BAAI/bge-m3` + Qdrant + PG 回库校验将原会话 `real-s6a-2ab618`（“清炒西兰花...”）排在首位召回，且未泄漏 S4/S5 已遗忘/已擦除消息 | 6.27s + 21.16s |

**人工复核注记与限制**：
- 修复了真实模型验收暴露的 `IntentAgent` 提示词缺口：此前 `intent-v24` 未说明 `PROFILE_UPDATE` 边界，导致“记住我以后不吃…”被误判为 `DIET_MANAGEMENT`；升级为 `intent-v25` 后 6 场景路由全部准确。
- `S6` 中前序种子轮“清炒西兰花怎么少油快炒才能保持翠绿脆嫩？”在无对应收录菜谱时助手返回 `needs_clarification`；后续跨会话召回轮成功根据用户提问原句识别“西兰花”，但回复在给出通用少油快炒建议时措辞为“原文要点如下”。此类有限样本表现仅用于功能链路核对，不折算整体准确率。
- **未覆盖与明确保留边界**：独立过敏原资料与提醒机制继续后置；原有 `nutripilot` 业务库仍保持 `0007_diet_resource_purge`，`8006`/`5178` 既有服务与 `meal_search_bge_m3` / `meal_search_pr_review` 集合未作改动。

---

## 4. 人工验收与并发热修补充记录（2026-12-08）

2026-12-08 xerina 在独立隔离环境（Web `127.0.0.1:15208` / API `127.0.0.1:18038` / MCP `127.0.0.1:18040`，真实 `qwen-plus` + `BAAI/bge-m3` + `BAAI/bge-reranker-v2-m3`，独立测试库 `nutripilot_pm_review` 迁移至 `0009`，独立 Qdrant 集合 `chat_memory_pm_review`）完成了浏览器端人工交互验收并确认通过。

### 4.1 人工验收过程暴露与修复的并发/阻塞问题

1. **API 与 Worker 并发初始化 DDL 死锁（[chat_tasks.py](../src/nutripilot/infrastructure/chat_tasks.py)）**：  
   - 现象：`api` 与 `worker` 同时首次启动连接 PostgreSQL 时，双方在 `ChatTaskStore.initialize()` 事务内先后执行 `CREATE TABLE IF NOT EXISTS chat_threads ...` 与 `ALTER TABLE chat_threads ADD COLUMN IF NOT EXISTS memory_epoch ...` 发生锁升级死锁（`DeadlockDetected`）。  
   - 修复：在 `ChatTaskStore.initialize()` 的 PostgreSQL 事务开头显式执行 `SELECT pg_advisory_xact_lock(1878765102)` 串行化初始化 DDL。
2. **首次对话加载向量模型阻塞健康检查（[embedding.py](../src/nutripilot/retrieval/embedding.py)）**：  
   - 现象：首次对话入队调用 `BGEEmbedder.embed()` 时，原本在 FastAPI `asyncio` 主事件循环内同步加载 `BAAI/bge-m3` 权重，短暂阻塞超过前端 `/health/ready` 4 秒超时，导致界面短暂显示「离线」。  
   - 修复：在 `BGEEmbedder` 增加 `threading.Lock()` 双重检查，并改用 `await asyncio.to_thread(self._load)` 将权重加载移出事件循环。
3. **API 与 Worker 并发懒创建 Qdrant 集合返回 409（[vector_index.py](../src/nutripilot/memory/vector_index.py)）**：  
   - 现象：全新环境第一条消息触发 `api`（用户消息）与 `worker`（助手回复）同时检查 `collection_exists == False` 后并发调用 `create_collection`，后到进程收到 Qdrant `409 Conflict` 中断单条向量写入。  
   - 修复：在 `QdrantChatMemoryIndex.ensure_collection()` 捕获建表异常后复核 `collection_exists`，若已由另一并发进程建好则继续执行 Payload 索引创建与 `upsert`，真实故障仍原样上抛。
4. **集成测试后台 Worker 竞态消除（[test_memory_forget_and_qdrant_recall.py](../tests/integration/test_memory_forget_and_qdrant_recall.py)）**：  
   - `test_thread_memory_forget_purge_api_end_to_end` 在模拟活跃运行拦截 `409` 时，将 `store.claim()` 紧接 `store.submit()` 之后执行，避免被演示容器内后台 `ChatWorker` 轮询抢先认领。

### 4.2 热修后最终复测与环境清理核对

- **最终复测（`nutripilot-dev:test`、`nutripilot_test_0009`、PG 16 + Redis 7 + Qdrant v1.14.1，Fake/Hashing 模式）**：
  - `alembic upgrade head`（`0001` → `0009_profile_memory_management`）：通过；
  - `ruff check .`：`All checks passed!`（0 错误）；
  - `mypy --explicit-package-bases src/nutripilot apps scripts/verify_profile_memory_real.py`：`Success: no issues found in 143 source files`；
  - `mypy --explicit-package-bases --ignore-missing-imports scripts/verify_profile_memory_web.py`：`Success: no issues found in 1 source file`；
  - `python docs/specs/check_diet_contract.py`：`Schema checks passed: 38 accepted, 23 rejected; 14 tools, 17 actions.`；
  - `NUTRIPILOT_TEST_EXTERNAL=1 pytest tests/unit tests/integration/test_memory_forget_and_qdrant_recall.py tests/integration/test_profile_memory_api.py tests/integration/test_memory_persistence.py tests/integration/test_durable_processes.py tests/integration/test_external_persistence.py -rs -o faulthandler_timeout=60`：**`746 passed, 3 warnings in 128.27s`**（0 失败，0 跳过；含多进程 `test_durable_processes.py`）。
- **清理核对**：验收与复测结束后已停止并移除 `nutripilot-mcp-pm-review` / `api-pm-review` / `worker-pm-review` / `web-pm-review` 容器及临时构建镜像、删除 `.runtime/pm-review` 目录，删除 `nutripilot_pm_review` 与 `nutripilot_test_0009` 临时库，删除 Qdrant `chat_memory_pm_review` 与 `chat_memory_hashing` 集合。经核实，原业务库 `nutripilot` 仍保持 `0007_diet_resource_purge`，Qdrant 仅保留 `meal_search_pr_review` 与 `meal_search_bge_m3`。
