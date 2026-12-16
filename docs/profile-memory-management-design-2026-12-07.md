# 长期画像与记忆管理（Profile & Memory Management）设计基线

日期：2026-12-07。  
状态：**设计基线已保存，待授权开工实施**；本文件获 xerina 认可后，实施前再按工作包 `M01–M05` 同步扩展数据库迁移、领域契约、工具 Schema、测试用例与前端界面，**不提前修改已冻结的运行契约** [饮食管理实施基线](diet-management-implementation-spec-2026-11-11.md)、[工具 Schema](specs/diet-management.schema.json) 与 [LangGraph 记忆设计基线](context-langgraph-design-2026-11-06.md)。

---

## 1. 定位、已确认方案选择与非目标边界

### 1.1 产品定位与已拍板方向

本阶段目标是在既有的“LangGraph 会话记忆 + 基础用户画像 + 滚动摘要 + 关键词召回”（见 [记忆阶段验收记录](context-memory-acceptance-2026-11-06.md)）之上，补齐**长期画像治理、受控跨会话长期记忆、选择性遗忘与版次防复活、以及 PG+Qdrant 混合历史召回**，使其具备与饮食管理、私人食谱同等完整的版本、隔离、安全与隐私生命周期能力：

1. **长期画像升级**：将扁平覆写式 `UserProfile` 升级为带逐字段来源、时间戳、整体 `profile_version` 乐观锁及安全字段独立 `safety_version` 的结构化档案；`update_user_profile` 改为精确的 `set / add / remove / clear` 操作；在 `OutputGuard` 发布前复核安全字段版本防止推荐过期；补齐 `user_feedback` 屏蔽名单的查看与撤销入口。
2. **受控长期记忆（已确认采用方案 B：`user_memories`）**：在结构化画像之外，于 PostgreSQL（及测试内存仓储）新增受控长期记忆条目表，记录烹饪习惯、厨具设备、家庭就餐场景、备餐节奏、口味补充等跨会话偏好；**过敏原、疾病与营养目标严禁写入此表**；聊天新增/修改/替代必须经用户显式确认且过 `RiskGuard` 防注入。
3. **选择性遗忘与记忆版次（`memory_epoch`）**：区分“逻辑遗忘”（保留聊天可见、标记作废并递增 `memory_epoch`、重算干净摘要）与“物理彻底清除”（空闲门禁下删除原文、清理 LangGraph 旧检查点副本、删向量并受控重建），回收站恢复校验 `memory_epoch` 与 `profile_version`，彻底堵住旧摘要或旧检查点把已忘/已更正信息复活的路径。
4. **PG + Qdrant 混合历史召回（已确认采用路线 2）**：**PostgreSQL 保持唯一权威数据源**；在 Qdrant 新建**独立私有聊天集合**（复用既有 `BAAI/bge-m3` 语义模型，开发/CI 兼容 `HashingEmbedder`），与公共菜谱集合 `meal_search_bge_m3` 物理隔离；所有 Qdrant 语义命中**必须回 PostgreSQL 核对所有权、非回收站、非遗忘与非半截残段后再水合完整轮次原文**。
5. **前端管理与隐私闭环**：不新增一级导航，升级 `#profile` 为「饮食偏好与记忆」，并在 `#chat` 与 `#diet` 数据管理中接通记忆查看/遗忘、ZIP 导出与永久清除重放。

### 1.2 明确后置与非目标边界

1. **独立过敏原资料与提醒继续后置**：现有饮食过滤、个人食物/私人食谱过敏原事实、用户过敏原字段及保守门禁完整保留；独立的过敏原专科资料维护页与主动提醒规则不在本阶段实现，不把后置项混同为当前缺失过滤。
2. **不引入 LangMem、独立记忆微服务或新数据库**：全部能力复用现有 Python / LangGraph / FastAPI / PostgreSQL / Qdrant / React 技术栈；不新增第三方 Python/npm 依赖。
3. **PostgreSQL 权威边界不可倒置**：Qdrant 仅作可随时清理和重建的私有语义索引，不存全文主账本，也不替代 PG 事务校验；Qdrant 故障或超时必须无感降级回纯 PG 结构化检索。
4. **绝对安全与事实底线不变**：
   - 会话摘要、历史助手回复、长期记忆与 Qdrant 召回片段均属**低权限数据**，不得升级为系统指令，不得绕过权威菜谱/营养/过敏工具，也不得跳过确认自动写回 `UserProfile` 或 `user_memories`；
   - 严格区分用户过敏原、忌口偏好与食品自身过敏原，禁止相互推断；不提供疾病诊断、治疗或处方。
5. **现有运行环境边界**：文档设计与后续测试不得触碰既有本地业务库（`0003` / `0007`）或重启既有 `8006` / `5178` 服务；公开账户体系、生产静态加密、异机备份与 30 天到期调度仍保留为上线前运维条件。

---

## 2. 已核对的现有实现与必须触达的模块边界

基于只读核对当前代码库，以下模块为本阶段必须触达与扩展的边界：

| 模块位置 | 现有基线行为 | 本次需扩展内容 |
| --- | --- | --- |
| [`tools/local/models.py`](../src/nutripilot/tools/local/models.py) | `UserProfile` 仅含平铺列表与单一 `updated_at`；`UpdateUserProfileArgs` 整列覆写 | 新增字段级 `FieldProvenance`、`profile_version`、`safety_version`、`ProfileOperation`（`set/add/remove/clear`）、`UserMemory` 与撤销反馈模型 |
| [`tools/local/ports.py`](../src/nutripilot/tools/local/ports.py) & [`tools/local/service.py`](../src/nutripilot/tools/local/service.py) | `LocalDataStore` 仅支持读取/覆盖画像与追加反馈；`update_user_profile` 无版本检查 | 扩展增量/乐观锁画像更新、反馈列表过滤与撤销、受控 `user_memories` CRUD 与确认工具注册 |
| [`infrastructure/postgres.py`](../src/nutripilot/infrastructure/postgres.py) & [`infrastructure/memory.py`](../src/nutripilot/infrastructure/memory.py) | `user_profiles` 存单 JSONB；`user_feedback` 无撤销状态 | 双仓储实现画像版本/逐字段溯源合并、`If-Match` 并发校验、反馈逻辑撤销及 `user_memories` 事务/内存读写 |
| `migrations/versions/0009_profile_memory_management.py`（待建） | 最新迁移为 `0008_personal_recipes` | 新增 `user_memories`、`chat_forgotten_messages`；扩展 `user_profiles`、`user_feedback`、`chat_threads`（`memory_epoch` / `rebuild_required`）与 `chat_messages` 结构化检索字段/索引 |
| [`infrastructure/chat_tasks.py`](../src/nutripilot/infrastructure/chat_tasks.py) & [`application/history.py`](../src/nutripilot/application/history.py) | `search_messages` 仅做 `LIKE` 单串匹配；`ConversationStore` 缺结构化查询与遗忘状态 | 扩展日期/菜品/多关键词查询、`memory_epoch` 原子递增、逻辑遗忘表、`purge_messages` 事务、回收站恢复校验及向量重建扫描 |
| [`infrastructure/qdrant.py`](../src/nutripilot/infrastructure/qdrant.py) | 仅有公共菜谱 `QdrantMealIndex` | 新增私有聊天语义索引 `QdrantChatMemoryIndex`（独立集合 `chat_memory_{provider}`，`user_id` 强制过滤与按条/按会话删除） |
| [`infrastructure/checkpointer.py`](../src/nutripilot/infrastructure/checkpointer.py) | `FencedCheckpointer` 包装读写与 `adelete_thread` | 物理清除遗忘时配合空闲门禁清理旧检查点，并在恢复时核对 `memory_epoch` 与 `profile_version` |
| [`memory/store.py`](../src/nutripilot/memory/store.py)、[`memory/nodes.py`](../src/nutripilot/memory/nodes.py) & [`memory/context.py`](../src/nutripilot/memory/context.py) | `store.py` 为未接线内存占位；`nodes.py` 仅单关键词召回，无 `memory_epoch` 校验 | 加载并注入有界 `user_memories`；`memory_load` 校验 `memory_epoch` 与 `forgotten_sources` 并触发受控重建；`recall` 融合 PG+Qdrant 并回 PG 强校验 |
| [`agent/state.py`](../src/nutripilot/agent/state.py)、[`agent/agents/intent.py`](../src/nutripilot/agent/agents/intent.py)、[`agent/agents/planner.py`](../src/nutripilot/agent/agents/planner.py) | `history_query: str \| None`；仅开放 `update_user_profile` | `AgentState` 新增 `memory_epoch`、`frozen_profile_version`、`frozen_safety_version`、`user_memories`；`intent` 输出结构化 `HistoryQuery`；`planner` 接入长期记忆确认工具 |
| [`agent/nodes/output.py`](../src/nutripilot/agent/nodes/output.py) | `OutputGuardNode` 不校验生成期间画像是否变更 | 发布最终推荐/做法/饮食决策前重查权威 `safety_version`，若已变更则拦截过期回答并按预算重核或安全提示 |
| [`application/chat_service.py`](../src/nutripilot/application/chat_service.py) & [`application/chat_worker.py`](../src/nutripilot/application/chat_worker.py) | 每轮直接基于检查点启动/归档，不触发向量异步索引 | 载入最新画像版本与 `memory_epoch`、执行物理遗忘后的受控重建、归档后异步/收尾触发私有向量写入（跳过残段） |
| [`application/diet_privacy.py`](../src/nutripilot/application/diet_privacy.py)、[`infrastructure/diet_export.py`](../src/nutripilot/infrastructure/diet_export.py)、[`infrastructure/diet_backup.py`](../src/nutripilot/infrastructure/diet_backup.py) | 覆盖饮食记录/个人食物/私人食谱/餐单/目标 | `PurgeRequest` 与 ZIP 导出纳入 `user_memories` / 画像元数据 / 反馈；永久清除与离线恢复重放同步清理 `chat_memory` 向量并支持重放后重建 |
| [`api/app.py`](../src/nutripilot/api/app.py) | `/api/v1/profile` 无 `ETag`/`If-Match`；无记忆与反馈撤销接口 | 升级 `/api/v1/profile`；新增 `/api/v1/feedback*`、`/api/v1/memories*` 与 `/api/v1/chat/threads/{thread_id}/memory*` |
| [`web/src/features/profile/ProfileView.tsx`](../web/src/features/profile/ProfileView.tsx)、[`web/src/features/chat/ChatView.tsx`](../web/src/features/chat/ChatView.tsx)、[`web/src/features/diet/DataManagement.tsx`](../web/src/features/diet/DataManagement.tsx) | `#profile` 仅编辑扁平标签；聊天无记忆查看/遗忘入口 | `#profile` 升级为「饮食偏好与记忆」；`#chat` 增加增量确认卡与会话记忆抽屉/遗忘操作；`#diet` 同步长期记忆导出清除 |

---

## 3. 长期画像升级：字段溯源、版本号、增量操作与发布前安全复核

### 3.1 `UserProfile` 模型与版本元数据

在 [`tools/local/models.py`](../src/nutripilot/tools/local/models.py) 扩展 `UserProfile`（向后兼容旧记录自动补默认值 `version=1`）：

- **双版本计数**：
  - `profile_version: int >= 1`：任意画像字段变更即 `+1`，用于 API `ETag` / `If-Match` 乐观锁并发控制；
  - `safety_version: int >= 1`：**仅当安全敏感字段**（`allergens`、`dietary_tags`、`dislikes`）发生变化时 `+1`，专用于推荐/做法生成期间的发布前安全复核，避免修改昵称或城市等非安全字段无谓打断推荐。
- **逐字段溯源（`field_metadata: dict[str, FieldProvenance]`）**：
  - 记录每个受管字段的 `source_kind: Literal["ui_manual", "chat_confirmed", "seed", "legacy"]`、`source_thread_id: str | None`、`source_message_id: str | None`、`updated_at: datetime`、`field_version: int >= 1`。
  - 历史已有数据首次读取或迁移时标为 `source_kind="legacy"`；任何编辑仅更新本次实际变化的字段元数据，不覆盖未改字段的历史来源。

### 3.2 结构化增量操作与确认展示

升级 `update_user_profile` 与 API 契约（同时保留旧测试或表单提交兼容映射，不再由大模型拼完整列表覆写）：

1. **操作指令（`ProfileOperation`）**：
   - `field`: `display_name | preferences | cuisines | dislikes | allergens | health_goals | dietary_tags | location`；
   - `op`: `Literal["set", "add", "remove", "clear"]`；
   - `values`: `list[str] | str | None`（对标量字段允许 `set / clear`，对列表字段支持 `set / add / remove / clear` 并自动沿用 `casefold` 去重归一化）。
2. **乐观锁与冲突处理**：
   - API `GET /api/v1/profile` 返回 `ETag: "{profile_version}"`；`PUT /api/v1/profile` 支持 `If-Match`（或请求体 `expected_version`），版本不一致返回 `409 Conflict`（`code="PROFILE_VERSION_CONFLICT"`），前端提示刷新后再合并提交。
   - 聊天确认调用执行时同样携带准备确认时读取的 `expected_profile_version`；若用户等待确认期间在 `#profile` 页手动改过，先由后端判断：
     - **同字段无冲突的增量 `add`/`remove`** 可按最新数据库基准重算确认 diff 或提示重新确认；
     - **安全字段存在并发更改**时拒绝直接应用过期确认，要求刷新预览后重新确认。
3. **确认卡片 Diff 投影**：
   - 聊天中触发 `update_user_profile`（`requires_confirmation=True`）时，确认卡片向用户展示逐字段明确变更（如 `忌口：+ 新增 芹菜` / `- 移除 香菜` / `菜系：清空`），确认前零正式写入。
4. **营养目标边界保留**：`daily_calorie_target` 与 `daily_protein_target_g` 继续强制走 [`DietCompatibility`](../src/nutripilot/application/diet_compatibility.py) 独立目标时间线预览确认，不混入普通画像覆盖更新。

### 3.3 发布前安全画像校验（Pre-Publish Safety Re-check）

为防止长耗时回答（如真实模型流式生成）期间外部修改过敏原或饮食限制导致发出过期推荐：

1. 在图进入核心决策的 `context_freeze` 阶段（[`memory/nodes.py`](../src/nutripilot/memory/nodes.py)），将本轮读取的 `frozen_profile_version` 与 `frozen_safety_version` 写入 `AgentState` 与 `context_snapshot`。
2. 在 [`OutputGuardNode.run`](../src/nutripilot/agent/nodes/output.py) 最终发布推荐、配餐、做法或饮食操作回复前，通过注入的只读画像查询重新读取数据库权威 `safety_version`（仅一次轻量主键读取）。
3. **分流处理**：
   - 若 `current_safety_version == frozen_safety_version`（含普通偏好如 `display_name` / `location` 变更）：正常走后续 `OutputGuard` 校验并发布；
   - 若 `current_safety_version != frozen_safety_version`：说明本轮生成期间安全限制（`allergens` / `dietary_tags` / `dislikes`）已变更。**立即拦截本次待发布回答（不保留旧推荐卡片或流式草稿）**：
     - 若本轮剩余时间与 Token 预算充足且安全重跑次数 `< 1`，可附带最新约束触发一次重核（流式通道先发 `stream_reset`）；
     - 否则直接返回确定性安全终端结果（`status="stale_profile_blocked"` 或安全提示，Trace 记录 `safety.profile_stale_blocked`），明确提示“您的过敏原或饮食限制刚更新，请重新提问以按最新安全条件生成推荐”。

### 3.4 菜品反馈与屏蔽名单管理

扩展 `user_feedback`（[`postgres.py`](../src/nutripilot/infrastructure/postgres.py) / [`memory.py`](../src/nutripilot/infrastructure/memory.py)）：

- 新增可空列 `revoked_at TIMESTAMPTZ`（及 `revoked_reason TEXT`）；
- `get_user_feedback` 仅将 `revoked_at IS NULL` 且 `feedback_type in {"dislike", "replace"}` 或低评分（`<= 2`）的记录计入 `excluded_meal_ids`；
- 新增查询与逻辑撤销接口（保留审计记录，支持幂等撤销），让用户在 `#profile` 页可查看历史拉黑/差评菜品并一键“恢复推荐”。

---

## 4. 受控长期记忆表（方案 B：`user_memories`）

### 4.1 数据模型与生命周期状态

在 PostgreSQL 与内存仓储中新增受控长期记忆表 `user_memories`，按 `user_id` 强隔离：

- `id: UUID`（主键）、`user_id: BIGINT`
- `category: Literal["cooking_habit", "kitchen_equipment", "household", "routine", "taste_note"]`
  - 对应中文语义：烹饪习惯、厨具设备、家庭与就餐场景、备餐作息节奏、口味细节补充；
- `content: str`（1–200 字，精简陈述句）
- `status: Literal["active", "superseded", "deleted"]`（默认 `active`；被新记忆替代置为 `superseded`；软删置为 `deleted`）
- `supersedes_id: UUID | None`（指向被替代的旧记忆 ID，形成可追溯链）
- `source_kind: Literal["ui_manual", "chat_confirmed"]`
- `source_thread_id: str | None`、`source_message_id: str | None`
- `version: int >= 1`、`created_at`、`updated_at`、`deleted_at: datetime | None`

### 4.2 确定性安全护栏与写入确认

为防止自由文本记忆表成为“第二套不受控过敏原库”或“持久化 Prompt 注入通道”，实行三道硬门禁：

1. **品类与内容越界硬拦截（Deterministic Boundary Guard）**：
   - 写入前校验 `content` 与 `category`：凡包含**过敏原声明**（如“对花生过敏”“不能吃海鲜”）、**医疗诊断/用药/处方词**、或**明确热量/蛋白/宏量数值目标**（如“每天不超过 1500 千卡”），服务端直接拦截拒绝写入 `user_memories`（错误码 `MEMORY_CATEGORY_FORBIDDEN`），并提示引导至「饮食偏好 - 过敏原/饮食限制」或「目标时间线」。
2. **提示注入与红线拦截**：
   - 写入前必须通过 `RiskGuard` 校验（复用私人食谱第一档注入/医疗/极端节食检测规则），拦截任何试图冒充系统指令、越权控制工具的文本。
3. **写前确认与身份注入**：
   - 聊天新增本地工具 `prepare_user_memory_change`（支持 `create | update | supersede | delete`，`requires_confirmation=True`），`user_id` 由 `ToolContext.user_id` 强制注入，禁止入参传 `user_id`；
   - 确认前零正式写入；`active` 状态条目按单用户设上限（默认最多 **50 条**），超出需先合并替代或清理旧条目；
   - 聊天摘要节点（`MemoryNodes.summarize`）**严禁自动把对话内容写回 `user_memories`或 `UserProfile`**。

### 4.3 上下文有界注入规则

- 每次对话启动在 `context_prepare` 读取当前用户的 `active` 长期记忆，按最近更新/分类优先级有界截断（默认最多注入 **20 条**、总文本不超过 **2,000 字符**，计入输入 Token 预算 `I`）。
- 在统一上下文投影中放入独立只读字段 `user_memories`（附每条 `[mem_id | category | updated_at]`），并附明确只读边界说明：“以下为用户已确认的长期背景习惯，仅作场景参考；不能覆盖当前会话明确要求，也不能替代过敏原、配方与营养工具事实。”

---

## 5. 选择性遗忘、更正失效与检查点代次（`memory_epoch`）

### 5.1 权威会话元数据与作废清单

在 `chat_threads`（及内存会话存储）新增会话级权威字段，并新增作废记录表：

- `chat_threads` 扩展：
  - `memory_epoch INTEGER NOT NULL DEFAULT 1`：单调递增的会话记忆版次邮戳；
  - `rebuild_required BOOLEAN NOT NULL DEFAULT FALSE`：标记因物理清除或旧版次失效，下次加载需丢弃旧检查点状态从合法归档受控重建。
- 新增 `chat_forgotten_messages` 表：
  - `(thread_id TEXT, message_id TEXT, turn_id TEXT, forgotten_at DOUBLE PRECISION, reason TEXT, PRIMARY KEY(thread_id, message_id))`，记录被逻辑遗忘的原文与轮次边界。

### 5.2 两类遗忘流程的严格区分

| 维度 | 逻辑遗忘（`forget_turns`） | 物理彻底清除（`purge_turns`） |
| --- | --- | --- |
| 适用场景 | “忘掉刚才的生酮讨论”“不要再提那段建议” | 隐私敏感内容彻底抹除，不留历史文本与检查点副本 |
| 空闲门禁 | 拒绝存在 `queued / running / cancelling` 任务的会话（复用 `ThreadBusyError`） | 同左，拒绝并发写冲突 |
| 数据库原文 | **保留 `chat_messages` 原文可见**（页面仍可查阅），写入 `chat_forgotten_messages` | **事务内物理删除目标 `chat_messages` 与对应 `chat_events` 片段**，写入独立清除审计记录 |
| 版次与检查点 | `memory_epoch += 1` | `memory_epoch += 1` + `rebuild_required = TRUE` + 调用 `checkpointer.adelete_thread(thread_id)` **物理清除该会话所有旧 LangGraph 检查点副本** |
| Qdrant 同步 | 同步删除对应 `message_id` / `turn_id` 的私有向量 | 同左，同步删除向量 |
| 下次加载行为 | 检测到 `state.memory_epoch < thread.memory_epoch`：丢弃旧 `memory_summary` 与已作废 `messages`，按“作废清单之外”的合法归档重置有界状态（必要时重新生成摘要） | 检测到 `rebuild_required=TRUE` 或无检查点：从剩余合法 `chat_messages` **受控重建**状态（`rebuild_required` 置回 `FALSE`）；**绝不从摘要恢复未确认写工具或批准状态** |

### 5.3 防倒灌与回收站联动

1. **写入围栏与摘要门禁**：`memory_load`、摘要提交与归档提交均校验当前执行的 `memory_epoch` 是否等于数据库权威 `chat_threads.memory_epoch`；若落后则拒绝写入旧摘要或旧状态。
2. **回收站恢复（`restore_thread`）校验**：恢复被软删的会话时，若其检查点记录的 `memory_epoch` 落后于权威值、或存在历史未核验安全画像版本变化，标记 `rebuild_required = TRUE`，确保恢复后不会把已失效偏好或已遗忘对话重新带入模型上下文。
3. **7 天到期清理延续**：整会话到期物理清理仍删除全部原文、`chat_forgotten_messages`、`checkpointer` 检查点及对应 Qdrant 私有向量。

---

## 6. PG + Qdrant 混合历史召回（路线 2）

### 6.1 集合隔离与存储分工

- **独立私有集合**：在 Qdrant 新建 `chat_memory_{embedding_provider}`（如生产/Docker 环境使用 `chat_memory_bge_m3` 1024 维；`demo`/测试兼容 `chat_memory_hashing` 256 维），与公共菜谱集合 `meal_search_bge_m3` **严格分离**，严禁私有聊天向量进入公共集合。
- **最小化 Payload（不把 Qdrant 当正文主库）**：每个 point 以稳定 `UUID5(message_id)` 为 point ID，payload 仅包含定位与隔离过滤元数据：
  - `user_id: int`、`thread_id: str`、`turn_id: str`、`message_id: str`、`role: "user" | "assistant"`、`created_at_ts: float`、`meal_ids: list[int]`（提取自 `displayed_meals`）。
- **入库过滤条件**：仅在消息正式提交进 `chat_messages` 后触发向量化；明确**跳过** `unverified_partial=True`（中途取消未核对草稿）、`role="system"` 内部确认决策事件，以及已在 `chat_forgotten_messages` 或回收站中的记录。

### 6.2 异步向量化与 CPU 保护

- 为避免 `BAAI/bge-m3` 在 CPU 下拖慢聊天首字（TTFT）与收尾响应：
  - 消息归档事务提交后，在非阻塞异步任务（或 Worker 轻量后置队列，复用既有预算/超时保护）中对本轮用户+助手有效消息生成向量并 `upsert` 到 Qdrant；
  - 文本截断上限控制（如单条消息前 1,000 字符，避免超长文本拖垮 CPU）；向量化失败记录 `memory.vector_index_failed` Trace 但**不阻断用户聊天响应**。

### 6.3 结构化意图 + 双路融合 + 回 PG 强校验

1. **意图扩展（`HistoryQuery`）**：
   - 将 [`agent/state.py`](../src/nutripilot/agent/state.py) 与 [`intent.py`](../src/nutripilot/agent/agents/intent.py) 中的 `history_query` 从单一字符串升级为结构化模型（保留纯文本兼容）：
     - `keywords: list[str]`（允许意图模型补充 1–4 个同义/近义词）
     - `date_from: date | None`、`date_to: date | None`（自然语言时间如“上周”“上个月”由意图模型结合 `current_date` 解析）
     - `meal_name: str | None`
     - `scope: Literal["current_thread", "all_threads"]`（由语义自然决定，不再硬编码必须说出“其他会话”才跨会话）
     - `semantic_query: str | None`
2. **双路并行召回与 RRF 融合**：
   - **PG 结构化检索路**：基于 `chat_messages` / `chat_threads`（补充 `created_at_ts` 与 `displayed_meals` 辅助索引），按 `user_id`、非回收站、非 `chat_forgotten_messages`、日期范围、菜名匹配及多关键词 `OR` 打分召回候选轮次；
   - **Qdrant 语义检索路**：当 `semantic_query` 存在且 Qdrant 可用时，调用 `QdrantChatMemoryIndex.search`，**强制附带 `Filter(must=[FieldCondition(key="user_id", match=MatchValue(value=user_id)), ...])`**（按 `scope` 可选 `thread_id`、按 `created_at_ts` 范围过滤），取 Top-K（如 `limit=8`）候选 `turn_id / message_id`。
   - **RRF 融合与回 PG 强校验（必经安全闸门）**：
     - 合并两路候选后，**全部回 PostgreSQL 重新查询验证**：`user_id` 归属正确、所属会话不在 `chat_thread_trash`、消息不在 `chat_forgotten_messages`、非 `unverified_partial`、非当前正在进行的本轮消息；
     - 仅通过 PG 校验的轮次才按 `turn_messages` 水合完整对话片段，沿用现有 `diet_memory_content` 投影（历史饮食业务轮只给引用说明不还原旧数值）与 **6,000 字符上限**注入 `context_snapshot["history_recall"]`。
3. **容错降级与索引重建**：
   - Qdrant 超时（如 1.5s）或不可用时自动降级为纯 PG 结构化检索并记录 `memory.qdrant_degraded` Trace，确保聊天零中断；
   - 提供 CLI / 管理方法用于从 PostgreSQL 合法消息**全量或按用户重建** `chat_memory` 向量（覆盖离线备份恢复及删除日志重放后的一键对齐）。

---

## 7. HTTP API、隐私导出清除与前端信息架构

### 7.1 HTTP API（共享现有鉴权、`no-store`、256KiB 限额与本人隔离）

- **画像与反馈**（挂载 `/api/v1`）：
  - `GET /api/v1/profile`：返回完整 `UserProfile`（含 `profile_version`、`safety_version`、`field_metadata`）及 `ETag` 响应头；
  - `PUT /api/v1/profile`：支持全量字段或 `operations` 增量提交，校验 `If-Match` / `expected_version`（营养目标仍返回 `202` 走独立目标预览）；
  - `GET /api/v1/feedback`：返回用户菜品反馈列表（含菜名、反馈类型、评分、原因、是否已撤销）；
  - `POST /api/v1/feedback/{feedback_id}/revoke`：幂等撤销屏蔽/差评状态。
- **长期记忆（方案 B）**：
  - `GET /api/v1/memories`：按 `category` / `status` / `query` 分页读取本人长期记忆条目；
  - `POST /api/v1/memories`、`PATCH /api/v1/memories/{memory_id}`、`DELETE /api/v1/memories/{memory_id}`（软删）及 `POST /api/v1/memories/{memory_id}/restore`：执行与工具同等的品类边界及 `RiskGuard` 校验。
- **会话记忆与选择性遗忘**：
  - `GET /api/v1/chat/threads/{thread_id}/memory`：查看当前会话 `memory_epoch`、滚动摘要条目（含 `source_message_ids`）、生效与已遗忘轮次摘要；
  - `POST /api/v1/chat/threads/{thread_id}/memory/forget`：对指定 `turn_ids / message_ids` 执行逻辑遗忘（递增 `memory_epoch` + 删向量）；
  - `POST /api/v1/chat/threads/{thread_id}/memory/purge-turns`：对指定 `turn_ids` 执行物理彻底清除（空闲门禁 + 删原文/检查点/向量 + 标记受控重建）。

### 7.2 隐私导出、永久清除与备份恢复联动

1. **ZIP 导出扩展**：[`DietPrivacyService`](../src/nutripilot/application/diet_privacy.py) 导出包新增 `profile_metadata.json`、`user_memories.json` 与 `feedback.json`，完整保留来源与版本。
2. **永久清除扩展**：`PurgeRequest` 增加 `memory_ids: list[UUID]`；永久清除长期记忆或物理清除聊天轮次时写入 `diet_deletions` / 审计日志，并同步清理对应 Qdrant 私有向量。
3. **离线备份恢复对齐**：在 [`diet_backup.py`](../src/nutripilot/infrastructure/diet_backup.py) 恢复与删除日志重放完成后，标记并支持重建/清理 `chat_memory` Qdrant 集合，确保已永久清除的记忆与聊天不会在向量检索中复活。

### 7.3 前端信息架构（复用现有导航与组件体系）

不新增一级导航，重点升级以下三处：

1. **「饮食偏好与记忆」（`#profile`，[`ProfileView.tsx`](../web/src/features/profile/ProfileView.tsx)）**：
   - 分区 1 **日常偏好与限制**：每个字段下方/旁侧展示来源徽标（如 `手动编辑` / `对话确认 · 查看来源`）与更新时间；保存时携带 `If-Match`，遇并发冲突给出直观刷新对比提示；
   - 分区 2 **长期记忆条目（方案 B）**：按分类展示 `user_memories`，支持手动新增、编辑、替代、软删与恢复，明确提示“过敏原与营养目标请使用上方档案与目标时间线”；
   - 分区 3 **已屏蔽 / 反馈菜品**：列出曾点过“不喜欢 / 换掉 / 低分”的菜品，支持一键“恢复推荐”。
2. **「对话」（`#chat`，[`ChatView.tsx`](../web/src/features/chat/ChatView.tsx)）**：
   - 画像更新与长期记忆确认卡片清晰展示 `+ 新增 / - 移除 / 清空 / 记住条目` 的精确变更对比；
   - 会话操作栏新增轻量「记忆与摘要」抽屉：展示当前会话摘要内容、`memory_epoch` 与按轮次「忘掉这段（逻辑遗忘）」/「彻底擦除（物理清除）」按钮。
3. **「数据管理」（`#diet`，[`DataManagement.tsx`](../web/src/features/diet/DataManagement.tsx)）**：
   - 导出说明与永久清除选择器同步纳入已删除长期记忆条目。

---

## 8. 实施工作包（M01–M05）与验收矩阵（L01–L12）

### 8.1 实施工作包（按依赖顺序推进）

| 工作包 | 范围与核心交付 | 依赖 |
| --- | --- | --- |
| **M01 长期画像治理与迁移底座** | Alembic `0009_profile_memory_management`、`UserProfile` 字段溯源与双版本号、`set/add/remove/clear` 增量操作与乐观锁、`OutputGuardNode` 发布前 `safety_version` 校验、`user_feedback` 查询与撤销 | 无 |
| **M02 受控长期记忆表（方案 B）** | `user_memories` PG/内存双仓储、确定性品类越界拦截与 `RiskGuard` 门禁、`prepare_user_memory_change` 确认工具、上下文有界注入及 `#profile`/隐私导出清除对齐 | M01 |
| **M03 记忆版次与选择性遗忘** | `chat_threads.memory_epoch`、`chat_forgotten_messages`、逻辑遗忘与物理彻底清除（含空闲门禁、检查点清理与受控重建）、回收站恢复校验及写入围栏检查 | M01 |
| **M04 PG+Qdrant 混合历史召回** | `HistoryQuery` 结构化意图、PG 日期/菜品/多词检索、Qdrant 私有集合 `QdrantChatMemoryIndex` 异步向量化（跳过残段/已忘/回收站）、双路 RRF 与回 PG 强校验、降级与离线恢复向量重建，以及长对话摘要阈值参数实测调优 | M02, M03 |
| **M05 前端升级与整体验收** | `#profile`（偏好溯源 + 记忆管理 + 反馈屏蔽恢复）、`#chat` 记忆抽屉与增量确认卡、`#diet` 隐私同步；Ruff/mypy/契约校验/全量 pytest（含 PG/Redis/Qdrant 与备份恢复）、Playwright 桌面/手机回归、真实 `qwen-plus` + `BAAI/bge-m3` 专项人工核对 | M01–M04 |

### 8.2 验收标准（L01–L12 全部通过才称完整交付）

| 验收项 | 必须证明 |
| --- | --- |
| **L01 画像增量与并发锁** | `update_user_profile` 支持 `add/remove/clear/set` 不误删既有项；确认卡片展示精确 diff；双端并发修改触发 `409` 版本冲突拦截，字段来源与时间准确留痕 |
| **L02 发布前安全校验** | 生成推荐过程中外部更新 `allergens` / `dietary_tags` / `dislikes`，`OutputGuardNode` 拦截旧推荐不发出并安全重核或提示；修改非安全字段（如昵称）不误拦 |
| **L03 反馈屏蔽管理** | 点过 `dislike` / `replace` / 低分的菜品可在列表查看并一键撤销，撤销后 `get_user_feedback` 不再排除该菜品 |
| **L04 长期记忆安全与隔离** | `user_memories` 严格按 `user_id` 隔离；尝试写入过敏原、疾病或热量目标及注入文本全部在写入前被硬拦截；聊天写入确认前零落库，跨会话有效注入 |
| **L05 逻辑遗忘与版次** | 标记某轮逻辑遗忘后，`memory_epoch` 递增、旧摘要在新一轮被丢弃重建、后续问答与召回均不可见被遗忘内容，原聊天页面记录仍保留且旧版次任务无法倒灌 |
| **L06 物理清除与受控重建** | 空闲门禁正常拦截运行中会话；物理清除后原文、`checkpointer` 历史检查点与 Qdrant 向量同步清理，重启后从合法原文受控重建，且不从摘要恢复未确认写调用 |
| **L07 回收站恢复校验** | 会话从回收站恢复后核对 `memory_epoch` 与画像版本，失效检查点自动重建，不复活已遗忘内容 |
| **L08 混合召回与跨会话** | 带日期（如“上周”）、带菜品名、以及完全换词的跨会话模糊追问在真实 `BAAI/bge-m3` + Qdrant 下均能准确召回完整轮次，且助手历史不越权升级为营养/配方事实 |
| **L09 Qdrant 安全边界与降级** | 私有集合与公共 `meal_search` 完全分离；跨用户过滤失效模拟时回 PG 校验仍拦截越权/回收站/遗忘/`unverified_partial`；Qdrant 断连时无感降级纯 PG 检索 |
| **L10 隐私导出与备份重放** | ZIP 导出包含画像元数据、长期记忆与反馈；永久清除长期记忆或聊天轮次后，离线备份恢复与删除日志重放并对齐向量索引后已清除内容不复活 |
| **L11 前端交互与响应式** | 桌面 `1440×900` 与手机 `390×844` 通过偏好来源查看、版本冲突提示、长期记忆增删改恢复、反馈解禁、会话记忆抽屉逻辑遗忘/物理清除及隐私导出清除，0 页面错误与横向溢出 |
| **L12 工程与真实模型核对** | Ruff、mypy、契约检查、全量 `pytest`（含真实 PG/Redis/Qdrant 与联合备份恢复）、前端 `typecheck/build` 全部通过；真实 `qwen-plus` + `BAAI/bge-m3` 多轮长期记忆、跨会话召回、遗忘不复活场景逐项人工复核通过 |

---

## 9. 风险控制与未决运维边界

1. **CPU 环境下 `BAAI/bge-m3` 延迟与资源控制**：本地默认 `EMBEDDING_DEVICE=cpu`，必须在非阻塞异步路径计算聊天向量、限制单条向量化输入长度与并发数，并保证向量失败/超时仅降级 PG 检索不影响流式回答主链路。
2. **检查点与增量表存储观测**：`M03`/`M04` 实施前后需在真实 PostgreSQL 下实测检查点表体积变化及逻辑/物理遗忘后磁盘记录释放情况，并在需要时补充长对话摘要阈值实测数据。
3. **不越界修改既有生产范围**：新迁移 `0009` 与所有验证在独立测试库/隔离环境推进；既有 `0003` / `0007` 库升级切换、`8006`/`5178` 重启、公开注册登录与 30 天自动物理销毁运维调度继续保留为上线前独立事项。
