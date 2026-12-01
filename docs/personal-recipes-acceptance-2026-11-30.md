# 私人食谱完整功能交付与整体验收报告（PR01–PR05）

日期：2026-11-30  
依据：[私人食谱设计基线](personal-recipes-design-2026-11-30.md)、[工具 Schema](specs/diet-management.schema.json)  
**结论：PR01–PR05 全部工作包实现完毕，R01–R12 本地验收矩阵全部通过（隔离演示与测试环境下）。**

---

## 1. 工作包交付清单（PR01–PR05）

| 工作包 | 核心交付与代表文件 | 状态 |
| --- | --- | --- |
| **PR01 契约、计算与持久化** | [domain/personal_recipes.py](../src/nutripilot/domain/personal_recipes.py)、[domain/diet.py](../src/nutripilot/domain/diet.py)、[domain/diet_records.py](../src/nutripilot/domain/diet_records.py)、[0008_personal_recipes.py](../migrations/versions/0008_personal_recipes.py)、[diet_schema.py](../src/nutripilot/infrastructure/diet_schema.py)、[diet_store.py](../src/nutripilot/infrastructure/diet_store.py)、[diet_foods.py](../src/nutripilot/infrastructure/diet_foods.py) | 已完成并验证 |
| **PR02 服务、API 与隐私导出清除** | [personal_recipe_service.py](../src/nutripilot/application/personal_recipe_service.py)、[diet_queries.py](../src/nutripilot/application/diet_queries.py)、[diet_privacy.py](../src/nutripilot/application/diet_privacy.py)、[diet_export.py](../src/nutripilot/infrastructure/diet_export.py)、[diet_backup.py](../src/nutripilot/infrastructure/diet_backup.py)、[api/diet.py](../src/nutripilot/api/diet.py) | 已完成并验证 |
| **PR03 本地工具、Agent 编排与安全守卫** | [tools/local/diet.py](../src/nutripilot/tools/local/diet.py)、[diet_models.py](../src/nutripilot/tools/local/diet_models.py)、[intent.py](../src/nutripilot/agent/agents/intent.py)、[planner.py](../src/nutripilot/agent/agents/planner.py)、[diet_tools.py](../src/nutripilot/agent/nodes/diet_tools.py)、[personal_meals.py](../src/nutripilot/agent/personal_meals.py)、[grounding.py](../src/nutripilot/agent/grounding.py)、[output.py](../src/nutripilot/agent/nodes/output.py)、[guards.py](../src/nutripilot/safety/guards.py) | 已完成并验证 |
| **PR04 前端 `#recipes` 与全链路联动** | [App.tsx](../web/src/App.tsx)、[PersonalRecipesView.tsx](../web/src/features/diet/PersonalRecipesView.tsx)、[PersonalRecipeDetail.tsx](../web/src/features/diet/PersonalRecipeDetail.tsx)、[PersonalRecipeEditor.tsx](../web/src/features/diet/PersonalRecipeEditor.tsx)、[CatalogAdaptDialog.tsx](../web/src/features/diet/CatalogAdaptDialog.tsx)、[IntakeEditor.tsx](../web/src/features/diet/IntakeEditor.tsx)、[DietPreview.tsx](../web/src/features/diet/DietPreview.tsx)、[ChatDietPreview.tsx](../web/src/features/diet/ChatDietPreview.tsx)、[DataManagement.tsx](../web/src/features/diet/DataManagement.tsx)、[PersonalMealOptions.tsx](../web/src/features/diet/PersonalMealOptions.tsx)、[ChatView.tsx](../web/src/features/chat/ChatView.tsx) | 已完成并验证 |
| **PR05 工程、安全与真实模型整体验收** | [verify_personal_recipes_web.py](../scripts/verify_personal_recipes_web.py)、[verify_personal_recipes_real.py](../scripts/verify_personal_recipes_real.py)、[test_personal_recipes.py](../tests/unit/test_personal_recipes.py)、[test_personal_recipes_api.py](../tests/integration/test_personal_recipes_api.py)、[test_personal_recipes_agent.py](../tests/integration/test_personal_recipes_agent.py) | 已完成并验证 |

---

## 2. R01–R12 验收矩阵核对

| 验收项 | 验证方式与核心证据 | 结论 |
| --- | --- | --- |
| **R01 跨用户隔离** | `test_personal_recipes_api.py` + `test_personal_recipes_agent.py::test_personal_recipe_local_tools_user_isolation`：用户 B 对用户 A 的私人食谱、`recipe_image` 附件、预览与导出均不可见或被拒绝，公共 MCP 无私人数据写入 | 通过 |
| **R02 确定性计算与口径** | `test_personal_recipes.py` + `test_personal_recipes_api.py`：6 位 `Decimal` 向外取整、部分原料未知不补 0、`cooked_mass`/`recipe_fraction`/`servings`/`unknown` 换算、禁止私人食谱使用直接 `mass` 口径 | 通过 |
| **R03 三档合规拦截** | `test_personal_recipes.py` + `test_personal_recipes_api.py` + `verify_personal_recipes_web.py`：第一档 Atwater 能量矛盾、过敏原与原料矛盾、`RiskGuard` 注入/医疗/极端节食在 `prepare` 拦截拒存；不完整配方可保存、自动推荐保守跳过、点名附复核提醒 | 通过 |
| **R04 版本冻结与漂移** | `test_personal_recipes_api.py` + `test_diet_persistence.py`：修改/删除私人食谱或引用的 `PersonalFood` 后历史 `diet_logs`/`planned_meals` 快照不变，详情接口与界面检测原料漂移并引导新版本预览同步 | 通过 |
| **R05 公共菜谱改编** | `test_personal_recipes_api.py` + `verify_personal_recipes_web.py`：`POST /api/v1/diet/personal-recipes/from-catalog/{id}` 保留 `source_recipe_id`/`source_uri`/`license` 并作为私人食谱独立保存 | 通过 |
| **R06 隐私生命周期** | `test_personal_recipes_api.py` + `test_diet_persistence.py::test_real_personal_recipe_persistence_purge_and_replay` + `test_diet_backup_cli.py`：7 天软删恢复、超期清理、永久清除写 `diet_deletions`/`diet_purge_tombstones`、ZIP 含 `recipe_image` 导出及离线备份恢复重放后不复活 | 通过 |
| **R07 聊天起草与确认** | `test_personal_recipes_agent.py` + `verify_personal_recipes_real.py`（S1/S2）：确认前零正式写入，支持卡片按钮与“确认保存 / 确认删除 / 确认恢复”自然语言双确认，检查点与 Trace 不缓存私有步骤正文 | 通过 |
| **R08 做法与推荐融合** | `test_personal_recipes_agent.py` + `verify_personal_recipes_real.py`（S3/S4/S6）：私人做法问答返回本人步骤并附 CDC 鸡肉 74°C 提醒与 `personal_recipe` 引用；下一餐配餐混排合格私人食谱并打通调份量与周餐单 | 通过 |
| **R09 间接注入防护** | `test_personal_recipes_agent.py::test_personal_recipe_allergen_gating_prompt_injection_and_output_guard`：步骤/备注中的注入指令在保存门禁拦截且选菜 LLM 不接收步骤/备注原文，输出受 `OutputGuard` 校验 | 通过 |
| **R10 前端交互与响应** | `verify_personal_recipes_web.py`（`1440×900` 与 `390×844`）、`verify_diet_web.py`（双尺寸）、`verify_web.py`（17 项检查）全部通过，0 `page_errors`，0 横向溢出；人工审阅 6 张关键截图 | 通过 |
| **R11 工程回归与契约** | Ruff、`mypy`（140 文件）、`check_diet_contract.py`（38 accepted / 23 rejected；14 tools / 17 actions）、前端 `typecheck/build`、全量 `pytest` 及独立备份/负载专项全部通过 | 通过 |
| **R12 真实模型核对** | 在隔离 `demo` 模式与真实 `qwen-plus` 下运行 `verify_personal_recipes_real.py`（S1–S7），全部通过并逐条人工复核 | 通过（有限样本） |

---

## 3. 最终实测命令与结果摘要（2026-11-30）

### 3.1 代码质量、类型与契约检查（`nutripilot-e2e:test` 容器）

- `ruff check .`：通过（0 错误）。
- `MYPYPATH=/workspace/src mypy --explicit-package-bases src/nutripilot apps scripts/verify_personal_recipes_web.py scripts/verify_personal_recipes_real.py`：**`Success: no issues found in 140 source files`**。
- `python docs/specs/check_diet_contract.py`：**`Schema checks passed: 38 accepted, 23 rejected; 14 tools, 17 actions.`**（另有 8 项语义样例由测试覆盖）。

### 3.2 前端类型检查与构建（`nutripilot-web-build:test` 容器）

- `npm run typecheck`（`tsc -b --pretty false`）：0 错误。
- `npm run build`（`tsc -b && vite build`）：`1814 modules transformed`，生成 `dist/assets/index-Dtmf22nB.css`（70.66 kB / gzip 13.54 kB）与 `dist/assets/index-C3GIJsmN.js`（451.66 kB / gzip 129.26 kB）。

### 3.3 后端测试矩阵（`FakeModelGateway` + 真实 PG 16 / Redis 7 / Qdrant v1.14.1）

所有 PostgreSQL 集成测试均使用隔离临时数据库 `nutripilot_test_0008`（Alembic `0001`–`0008_personal_recipes`），未触碰原有 `nutripilot` 库（`0007_diet_resource_purge`）：

1. 私人食谱 Agent 专项 `pytest tests/integration/test_personal_recipes_agent.py -vv`：**`4 passed in 8.92s`**。
2. 全量回归 `pytest -rs -o faulthandler_timeout=60`（`APP_ENV=test APP_MODE=demo MODEL_PROVIDER=fake NUTRIPILOT_TEST_EXTERNAL=1`）：
   - **`1029 passed, 3 skipped, 4 warnings in 332.12s (0:05:32)`**（0 失败；3 项按环境变量门控跳过：`NUTRIPILOT_TEST_BACKUP` 2 项、`NUTRIPILOT_TEST_DIET_LOAD` 1 项）。
3. 联合备份与删除日志重放专项（`nutripilot-e2e-docker:test` 挂载 `/var/run/docker.sock`，`NUTRIPILOT_TEST_EXTERNAL=1 NUTRIPILOT_TEST_BACKUP=1`）：
   - `pytest tests/integration/test_diet_backup_cli.py tests/integration/test_diet_persistence.py -k "offline_backup_command or dump_and_restore" -vv -rs`：**`2 passed, 12 deselected in 8.92s`**。
4. A13 并发负载测试（`NUTRIPILOT_TEST_EXTERNAL=1 NUTRIPILOT_TEST_DIET_LOAD=1`）：
   - 随全量 pytest 同批跑在 WSL2 共享容器 CPU 下曾因末尾资源争抢使 `day_list`（p95 `1053.94 ms`）与 `day_summary`（p95 `1082.94 ms`）微超 1000 ms（`error_rate: 0.0`）；
   - 独立无争抢复跑 `pytest tests/integration/test_diet_load.py -vv -rs`：**`1 passed, 1 warning in 30.43s`**（20 并发用户 × 10,000 条/人、共 1,000 次请求总耗时 `10.74s`，`error_rate: 0.0`，全部 10 项操作 `p50: 80.61–306.49 ms`、`p95: 141.19–482.18 ms <= 1000 ms`，指标落盘 `.runtime/diet-acceptance-20261112/load.json`）。

### 3.4 Playwright 桌面/手机浏览器回归（`FakeModelGateway`，隔离 API `18025` + Web `15195`）

- **问题发现与修复**：
  1. 首次运行 `verify_personal_recipes_web.py` 在 `390×844` 详情页捕获 `.diet-event-actions` 按钮行未换行导致的横向溢出（`469px > 390px`），已在 [diet.css](../web/src/features/diet/diet.css) 补充 `.diet-recipe-detail .diet-event-actions { flex-wrap:wrap; max-width:100%; }` 并重编验证通过。
  2. 首次运行 `verify_diet_web.py` 捕获 [DietPreview.tsx](../web/src/features/diet/DietPreview.tsx) 误将 `personal_food_*` 标题和删除按钮文案改写为偏离既有契约，已恢复个人食物回退 `"确认变更"` / `"确认保存"`，仅对 `log_delete` 与 `personal_recipe_delete` 显示 `"确认删除"` 并补充专用私人食谱标题，重编复跑通过。
- **最终三套脚本结果**：
  - `verify_personal_recipes_web.py`：`1440×900` 与 `390×844` 共 22 项检查全部通过（`page_errors: []`，0 横向溢出）。
  - `verify_diet_web.py`：`1440×900` 与 `390×844` 全流程通过（`0 page_errors`）。
  - `verify_web.py`：17 项通用对话/推荐/周餐单/流式 Markdown/响应式检查通过（`page_errors: []`）。
- **人工审图确认**：已通过图像读取逐张核对 `.runtime/personal-recipes-web/` 下的 `1440-recipes-list.png`、`390-recipes-list.png`、`1440-recipe-detail-2x.png`、`390-recipe-detail-2x.png`、`1440-recipe-create-preview.png`、`390-data-purge.png`，排版清晰、按钮与营养数值无重叠/截断/乱码。

### 3.5 真实 `qwen-plus` 7 场景专项人工复核（R12，`.runtime/personal-recipes-real-2026-11-30.json`）

- **链路定位与最小修复**：
  - 在 [diet_tools.py](../src/nutripilot/agent/nodes/diet_tools.py) 为 `diet_operation == "recipe_change"` 拆分精简 `RECIPE_PLANNER_PROMPT`、`get_personal_recipe` 反馈字段瘦身 `_compact_recipe_tool_result` 以及仅限内部规划器的 `_PlannerPreparePersonalRecipeChange`（不动外部冻结的 `PreparePersonalRecipeChange` 工具契约与 Schema），并在 `DietToolsNode.run` 由服务端确定性合成 `evidence`，消除真实模型手填 `evidence[*].field` 与 `get_personal_recipe` 传空/字符串 `"null"` UUID 引起的校验重试与 Token 预算耗尽。
  - 在 [personal_meals.py](../src/nutripilot/agent/personal_meals.py) 仅当存在合资格私人食谱候选（`key <= -1000`）时动态向 `PORTION_PROMPT` 追加混排提示，确保自动推荐会混排通过过敏原与营养门禁的私人食谱。
- **7 场景逐项人工核对结论**（模型：`qwen-plus` via `https://dashscope.aliyuncs.com/compatible-mode/v1`，隔离 `demo` 模式）：
  - `S1_chat_create_confirm`：通过，对话新建“香煎嫩鸡排”先进入 `awaiting_confirmation` 且库内 0 写入，确认后生成 `v1`（`已保存，本次确认不会重复写入。`）。
  - `S2_chat_update_confirm`：通过，对话更新准备时间与步骤后确认升至 `v2`。
  - `S3_personal_recipe_query`：通过，查询“我的香煎嫩鸡排怎么做？”返回“私人食谱 v2”食材/步骤、完整 CDC 鸡肉 74°C 温度计安全提醒，以及 `personal_recipe:{id}` 与 `guideline:cdc-chicken-safety` 双引用。
  - `S4_S5_next_meal_mix_and_allergen_skip`：通过，在花生过敏画像下询问“今晚吃什么”，推荐选项正确混排已核验的 `安心煎鸡胸`，同时保守跳过含未核验自调酱料的 `神秘酱料拼盘`。
  - `S6_explicit_unverified_review_warning`：通过，显式点名“下一餐吃神秘酱料拼盘，今晚怎么吃”时允许按要求构造备选，但 `warnings` 明确包含“包含未知食材或未完整标注过敏原的个人食物，过敏原覆盖未核验”及交叉接触、未知营养提醒。
  - `S7_purged_recipe_not_reused`：通过，将“香煎嫩鸡排”软删并永久清除后，新会话询问“我的香煎嫩鸡排怎么做？”返回澄清提示，无旧配方内容与旧引用泄露。

> [!NOTE]
> 以上 `qwen-plus` 测试属于有限功能场景验证，不折算整体模型准确率，也不替代大规模离线评测或生产灰度监控。

---

## 4. 明确边界与未覆盖运维项

1. **未改动既有本地数据库与运行服务**：测试迁移与验证全部在临时库 `nutripilot_test_0008` 与临时容器中完成（验收结束已清理）；原有业务/验收库 `nutripilot` 仍保持 `0007_diet_resource_purge`，既有服务端口 `8006` / `5178` 未停止或重启。
2. **产品边界保持冻结**：私人食谱仅限当前登录用户私有存储与检索，不设公开广场、不写入公共 `meals` 表 / 公共 MCP / Qdrant 索引；首期不支持私人食谱嵌套引用另一道私人食谱；不提供疾病诊断、治疗或处方。
3. **上线前运维条件仍独立保留**：真实生产账户登录体系、原有业务数据升迁到 `0008`、异机备份/静态加密与留存期满调度清理不属于本次本地交付范围。
