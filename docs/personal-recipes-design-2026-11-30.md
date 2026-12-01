# 私人食谱（Personal Recipes）设计基线

设计日期：2026-11-30。  
状态：**设计基线已保存，待授权开工实施**；本文件获认可后，实施前再按工作包同步扩展工具 Schema、测试夹具与数据库迁移，**不提前修改已冻结的运行契约** [饮食管理实施基线](diet-management-implementation-spec-2026-11-11.md) 与 [工具Schema](specs/diet-management.schema.json)。

---

## 1. 定位与交付目标

### 1.1 产品定位

私人食谱是“公共总食谱之外、由本人维护的个人专属食谱库”。在**查做法、普通推荐、下一餐按已吃配餐、排周餐单、记录实际饮食和日周营养分析**这些核心日常决策场景中，私人食谱起到的产品作用与公共菜谱一致，但遵守三条不可突破的隔离边界：

1. **按用户严格隔离**：每条私人食谱强绑定 `user_id`，绝不串给他人，也不提供公开分享或社区广场，不进入公共 MCP、公共 `meals` 表或公共 Qdrant 向量库。
2. **可追溯且不伪造精度**：不把投料重量当成成菜熟重，不把原料汇总或个人手填营养标成“已验证（verified）”，不因未标注过敏原就推定“不含”。
3. **三档合规分流**：硬不合规内容在保存预览阶段直接拦截；合法但不完整或含未核验项的食谱允许保存自用、在自动推荐中保守跳过、在用户主动点名使用时明确提醒复核；合法完整且通过门禁的食谱正常参与自动推荐与个人份量搭配。

### 1.2 与现有食品对象的边界划分

| 维度 | 公共菜谱 (`recipe`) | 个人食物 (`personal_food`) | 私人食谱 (`personal_recipe`) |
| --- | --- | --- | --- |
| 归属与隔离 | 全局只读（HowToCook + USDA） | 严格单用户 `user_id` 隔离 | **严格单用户 `user_id` 隔离**，不进公共 MCP / Qdrant |
| 内容形态 | 固定配方、步骤、目录食材 | 单品或包装营养表（无步骤） | **完整食谱**：结构化原料、有序步骤、产出份数、可选成品图、来源/改编标注 |
| 营养口径 | `recipe_batch`（计算估算） | `per_100g` / `per_serving` | **`recipe_batch`**（原料确定性汇总 `calculated_estimate`，或显式手填整批 `user_reported`） |
| 写入安全 | 代码库静态维护与审查 | 预览确认 + 版本 + 审计 | **全量复用**预览确认、幂等回执、版本审计、7天软删与永久清除 |
| Agent 调用 | 公共无状态只读 MCP 工具 | 本地用户态工具 `search_foods` | 本地用户态工具（`search/get/prepare_personal_recipe*`），受本人事务与门禁保护 |

---

## 2. 已核对的实现与必须触达的边界

基于只读核对当前代码库，私人食谱复用既有饮食管理架构、LangGraph 单 Supervisor 图及 React 前端，不新增独立服务或第三方依赖：

| 模块位置 | 现有基线行为 | 本次需扩展内容 |
| --- | --- | --- |
| [`domain/diet.py`](../src/nutripilot/domain/diet.py) | `FoodRef` 支持 `unknown / ingredient / recipe / personal_food`；`calculate_nutrition` 对 `recipe_batch` 仅开放给 `RecipeFood` | `FoodRef` 增加 `PersonalRecipeRef`；`ProposedItem.compatible_quantity` 与 `calculate_nutrition` 放行 `PersonalRecipeRef` 的 `recipe_fraction / cooked_mass / servings / unknown` |
| [`domain/diet_records.py`](../src/nutripilot/domain/diet_records.py) | `ResourceRef`、`ChangePayload` 覆盖记录/计划/个人食物/目标/日声明/清除 | `ResourceRef.kind` 增加 `"personal_recipe"`；新增 `PersonalRecipe`、`PersonalRecipeIngredient`、`RecipeStep`、`PersonalRecipeProvenance` 与 `PersonalRecipeChangeContent` 并接入 `ChangePayload` |
| [`infrastructure/diet_schema.py`](../src/nutripilot/infrastructure/diet_schema.py)、[`migrations/versions/`](../migrations/versions) | 0004–0007 建有 `personal_foods`、`media_assets`、`diet_change_previews`、`operation_receipts` 等表 | Alembic `0008_personal_recipes` 新增 `personal_recipes` 表，扩展 `media_assets.kind` 支持 `'recipe_image'`；复用现有预览、回执、修订和删除日志表 |
| [`infrastructure/diet_store.py`](../src/nutripilot/infrastructure/diet_store.py)、[`infrastructure/diet_foods.py`](../src/nutripilot/infrastructure/diet_foods.py) | `CatalogDietFoodResolver` 支持目录食材/菜谱与 `personal_food`；PG 与内存双仓储 | 仓储接口新增 `personal_recipe` 事务 CRUD、软删/恢复/永久清除与批次导出；`CatalogDietFoodResolver` 扩展 `resolve`、`assert_available`、`search` 支持 `personal_recipe` |
| [`application/personal_food_service.py`](../src/nutripilot/application/personal_food_service.py)、[`application/diet_management.py`](../src/nutripilot/application/diet_management.py) | `PersonalFoodService` 处理个人食物预览与原子确认 | 新增 `PersonalRecipeService`（参考 `PersonalFoodService` 模式）：提供校验、营养试算、公共菜谱改编预填、原料漂移检测、预览准备与确认 |
| [`application/diet_privacy.py`](../src/nutripilot/application/diet_privacy.py)、[`infrastructure/diet_export.py`](../src/nutripilot/infrastructure/diet_export.py)、[`infrastructure/diet_backup.py`](../src/nutripilot/infrastructure/diet_backup.py) | `PurgeRequest` 支持记录/食物/餐单/目标；ZIP 导出与离线恢复删除重放 | `PurgeRequest` 新增 `recipe_ids`；7天过期清理、`diet_deletions` 独立日志与 ZIP 导出纳入 `personal_recipes` 及 `recipe_image` |
| [`api/diet.py`](../src/nutripilot/api/diet.py) | `/api/v1/diet` 提供 `personal-foods`、`previews`、`confirm` 等端点与 256KiB/`no-store` 保护 | 新增 `/api/v1/diet/personal-recipes`、详情、无副作用试算 `calculate-preview`、公共菜谱改编预填 `from-catalog/{id}`；复用 `/previews` 与 `/confirm` |
| [`tools/local/diet_models.py`](../src/nutripilot/tools/local/diet_models.py)、[`tools/local/diet.py`](../src/nutripilot/tools/local/diet.py)、[`tools/registry.py`](../src/nutripilot/tools/registry.py) | `SearchFoods` 支持 `any/ingredient/recipe/personal_food`；6 查询 + 4 准备 + 1 推荐上下文工具 | `SearchFoods.food_kind` 增加 `personal_recipe`；新增 3 个用户态本地工具：`search_personal_recipes`、`get_personal_recipe`、`prepare_personal_recipe_change` |
| [`agent/agents/planner.py`](../src/nutripilot/agent/agents/planner.py)、[`agent/nodes/tool.py`](../src/nutripilot/agent/nodes/tool.py)、[`agent/nodes/diet_tools.py`](../src/nutripilot/agent/nodes/diet_tools.py)、[`agent/nodes/diet.py`](../src/nutripilot/agent/nodes/diet.py) | 按意图开放工具白名单；`DietToolsNode` + `DietCommitNode` 管预览确认 | 做法与推荐意图开放私人食谱只读检索；聊天建改删走 `DietToolsNode` 准备预览 → `DietCommitNode` 确认；检查点只存引用 |
| [`agent/personal_meals.py`](../src/nutripilot/agent/personal_meals.py)、[`agent/answers.py`](../src/nutripilot/agent/answers.py)、[`domain/models.py`](../src/nutripilot/domain/models.py)、[`safety/guards.py`](../src/nutripilot/safety/guards.py) | `PersonalMealItem` 支持 `RecipeFood / IngredientFood / PersonalFoodRef`；`OutputGuard` 拦截无依据断言与泄露 | 私人食谱通过安全门禁后默认参与推荐与下一餐配餐；扩展物理一致性与过敏原冲突硬规则；卡片/Citation 标注 `personal_recipe` 来源 |
| [`web/src/App.tsx`](../web/src/App.tsx)、[`web/src/features/diet/`](../web/src/features/diet) | 主导航含对话/饮食记录/饮食偏好；饮食管理含记录/目标/个人食物/数据管理 | 主导航「我的日常」新增独立一级入口 **`私人食谱`（`#recipes`）**；联动 `IntakeEditor`、`DietPreview`、`PlanWeekView`、`DataManagement`、`ChatView` |

---

## 3. 领域契约、版本冻结与确定性营养计算

### 3.1 `PersonalRecipe` 核心字段设计

`PersonalRecipe` 继承 `VersionedDietResource`（包含 `id: UUID`、`user_id: int`、`version: int >= 1`、`created_at`、`updated_at`）：

- **基础元数据**：
  - `name: ShortText`（1–120 字）
  - `aliases: list[ShortText]`（最多 10 项，供个人检索匹配）
  - `description: Note`（最多 500 字）
  - `meal_types: list[MealType]`（1–4 项：`breakfast | lunch | dinner | snack`）
  - `meal_role: Literal["complete_meal", "dish", "staple", "soup", "snack"]`（默认 `"dish"`）
  - `cuisines: list[ShortText]`、`tags: list[ShortText]`、`prep_minutes: int | None`（0–1440）
- **产出与份数口径**：
  - `yield_servings: PositiveDecimal | None`（例如 `2` 份；**只有显式填写 `yield_servings` 时才生成标准份数依据**）
  - `serving_label: ShortText | None`（如 `1盘`、`2人份`）
  - `yield_cooked_grams: Grams | None`（可选参考成菜熟重，仅作提示；实际以 `cooked_mass` 录入时仍需明确当次整批与本人熟重）
- **结构化原料（`ingredients: list[PersonalRecipeIngredient]`，1–50 项）**：
  - `client_item_key: ClientKey`、`position: int >= 0`、`name_snapshot: ShortText`
  - `quantity_text: ShortText`（保留用户原始描述，如“半勺”“1 盒”）
  - `food_ref: IngredientFood | PersonalFoodRef | UnknownFood`（**首期明确禁止嵌套 `PersonalRecipeRef`**，避免循环引用与版本级联爆炸）
  - `quantity: MassQuantity | MassRangeQuantity | ServingsQuantity | UnknownQuantity`
  - `consumed: bool = True`、`exclusion_reason: Note | None = None`（`consumed=False` 时必填，如“焯水弃汤”“腌料汁”）
  - `optional: bool = False`（标注可选配料，供做法展示与提示）
  - `evidence_snapshot: FoodEvidenceSnapshot | None`（**保存食谱版本时冻结**，不因后续公共目录或 `PersonalFood` 变更而静默改写历史版本）
  - `nutrition_snapshot: NutritionSnapshot`（由 `calculate_nutrition(quantity, evidence_snapshot)` 确定性计算）
- **制作步骤（`steps: list[RecipeStep]`，1–50 步）**：
  - `position: int >= 0`、`instruction: str`（1–1000 字）、`duration_minutes: int | None`、`note: Note | None`
- **营养依据与来源**：
  - `nutrition_mode: Literal["ingredient_calculated", "user_reported"]`
  - `evidence: FoodEvidenceSnapshot`：固定 `basis_quantity="recipe_batch"`、`source_version=str(version)`，当 `yield_servings` 存在时写入 `serving_evidence_id=f"personal_recipe_serving:{id}:{version}"`
  - `allergens: list[AllergenFact]`
  - `provenance: PersonalRecipeProvenance`：
    - `origin: Literal["original", "adapted_catalog", "personal_note"]`
    - `source_recipe_id: int | None`、`source_uri: str | None`、`license: str | None`（从公共菜谱改编时强制保留来源与授权）
    - `source_note: Note`
  - `media_ids: list[UUID]`（最多 4 张，对应 `media_assets` 中 `kind="recipe_image"` 的私有清洗图片）
  - `deleted_at: AwareDatetime | None = None`

### 3.2 两种营养核算模式与未知传播

1. **原料确定性汇总（`ingredient_calculated`，默认）**：
   - 仅汇总 `consumed=True` 的原料；复用 [diet.py](../src/nutripilot/domain/diet.py#L179-L215) 的 6 位 `Decimal` 区间向外取整（下界 `ROUND_FLOOR`，上界 `ROUND_CEILING`）。
   - **逐营养素严格未知传播**：对 6 项营养素（`calories_kcal / protein_g / fat_g / carbohydrates_g / fiber_g / sodium_mg`）分别校验——只有当所有 `consumed=True` 原料在该营养素上均为已知值时，整道食谱该营养素才输出区间（`basis="calculated_estimate"`）；任一可食用原料缺少该项（包括 `UnknownFood`、`UnknownQuantity`、生熟状态不匹配或原料成分表缺失）时，整道菜该营养素置为 `unknown` 并聚合 `missing_reasons`。
   - 界面可附带展示“已核算原料小计（n/m 项）”，但严禁把部分已知小计当成整菜总量。
   - `calculation_note` 固定附注：“按私人食谱可食用投料与冻结原料资料汇总，未校正烹调损耗、吸水、蒸发与油盐残留；投料重量不等于成菜重量。”
2. **本人手填整批营养（`user_reported`，可选兜底）**：
   - 适用于已有整体营养信息或不愿逐一精确称量全部配料的场景。
   - 必须提供 `source_note` 说明来源依据；逐项显式填写已知区间或保持未知，证据永久标记为 `source_kind="user_report"`、`basis="user_reported"`，绝不伪装成原料自动计算值或已验证值。

### 3.3 食用份量口径复用

在记餐、周餐单与下一餐配餐中选择 `PersonalRecipeRef` 时，沿用 `recipe_batch` 既有口径：

- `recipe_fraction`：按烹饪批量倍数 `batch_multiplier` × 本人占比 `share`（0–1）缩放；
- `cooked_mass`：按 `batch_multiplier * consumed_grams / batch_cooked_grams` 缩放（严格以实际成菜熟重分摊，防止将生料投料重与成菜熟重混算）；
- `servings`：**仅当食谱定义了 `yield_servings` 时允许使用**，服务端绑定 `serving_evidence_id=f"personal_recipe_serving:{id}:{version}"` 并按 `count / yield_servings` 换算为整批比例；
- `unknown`：保留原始描述，营养保持未知；
- **禁止**直接对 `PersonalRecipeRef` 传入 `MassQuantity` 或 `MassRangeQuantity`。

### 3.4 原料版本冻结与漂移检测

- 保存或更新 `PersonalRecipe` 时，当前 `version` 冻结全部原料的 `evidence_snapshot`。
- 若食谱引用的某个 `PersonalFood` 之后被用户修改（版本号递增）或删除，旧版本食谱本身不被静默篡改；但在查询详情或打开编辑页时，服务端返回 `stale_ingredients` 提示（标明哪项原料已更新或已删除）。
- 用户点击“同步最新原料”后生成预览，经确认后发布为 `version + 1` 的新版本食谱。

---

## 4. 个人录入合规校验与三档安全分流

因为私人食谱由用户自由填写且会进入 Agent 对话与推荐上下文，必须以**确定性规则（不依赖额外大模型在线复审）**实施三档分流。服务端确定性计算 `compliance_status` 与 `recommendation_eligibility`（用户不可手动覆盖）：

### 第一档：硬不合规 → 保存预览时直接拒绝，禁止入库

满足以下任一条件时，`prepare` 阶段直接返回明确错误码与定位字段，拒绝生成可确认变更：
1. **结构与数值越界**：缺失必填名/步骤/原料、`yield_servings <= 0`、区间下界大于上界、`consumed=False` 未填 `exclusion_reason`、`user_reported` 模式未填 `source_note`、非法或越权图片（复用 Pillow 清洗、`<=10MiB`、像素上限校验）。
2. **物理能量一致性硬检（`NUTRITION_INCONSISTENT`）**：当 `user_reported` 模式下同时提供了热量与三大宏量营养素时，按 Atwater 能量下限校验：
   $$\text{min\_kcal} = 4 \times P_{\text{lower}} + 9 \times F_{\text{lower}} + 4 \times C_{\text{lower}}$$
   若 `min_kcal` 超过所填热量上界 `25%` 且绝对差额 `> 50 kcal`（预留标签舍入与可溶性纤维误差宽容度），直接拦截并提示核对是否误将 `kJ` 填作 `kcal` 或把单份当成整批。
3. **过敏原自相矛盾硬检（`ALLERGEN_CONTRADICTION`）**：遍历全部原料（**包含 `consumed=False` 的腌料/焯水料**），汇总目录食材已知 `allergens`、个人食物中 `state="known_present"` 的过敏原以及原料名称/别名关键词；若原料事实已包含某过敏原 X，而用户在食谱级 `allergens` 中将 X 标为 `known_absent`，直接拒绝保存。
4. **安全红线与注入拦截（复用 [`RiskGuard`](../src/nutripilot/safety/guards.py)）**：名称、描述、步骤、原料说明、备注中命中 Prompt 注入词（`PROMPT_INJECTION`）、医疗诊断/处方/停药宣称（`MEDICAL_BOUNDARY`）或极端节食指令（`EXTREME_DIETING`），预览直接拒绝，不存入正式食谱库。

### 第二档：合法但不完整 / 含未核验项 → 允许保存自用，自动推荐保守跳过，点名使用提醒复核

符合以下任一情况但未触发第一档硬红线时，**允许保存**（不阻断日常随手记）：
- 原料含 `UnknownFood` 或 `UnknownQuantity` 导致部分或全部营养为 `unknown`；
- 含未标注过敏原的个人食物或未知食物（`has_unverified_allergens = True`）；
- 所引用的 `PersonalFood` 已被更新至更高版本或已被删除（`has_stale_ingredients = True`）。

**使用规则**：
- 用户可在私人食谱列表、详情、手动记餐与手动排餐中正常使用；
- **自动推荐默认保守跳过**：只要用户当前画像或本轮对话声明了任何过敏原，所有 `has_unverified_allergens = True` 且未对声明过敏原给出有效 `known_absent` 依据的私人食谱，在自动推荐（普通推荐与下一餐配餐）中**一律跳过**；存在严重营养缺失且本轮有对应硬性数值约束（如高蛋白最低克数、热量上限）时同样保守跳过；
- **点名使用提醒复核**：当用户主动点名查看做法、点名推荐或将该食谱排入计划/记餐时，Agent 允许返回该食谱，但必须附带明确复核提醒（列明缺失营养项、未核验过敏原原料或已过期原料，建议核对后再食用）。

### 第三档：合法完整且通过门禁 → 正常参与自动推荐，保留标准说明

- 当私人食谱营养依据明确（或无相关数值约束阻断）且通过用户当前过敏原/忌口门禁时，与公共菜谱同台参与推荐与下一餐份量计算；
- 回答与卡片必须标明“来自你的私人食谱 vN”、营养来源口径（原料汇总估算 / 本人手填）与“不涵盖制作过程交叉接触”；若步骤或原料涉及鸡肉等高危食材，回答做法时仍执行 [`CHICKEN_SAFETY_REFERENCE`](../src/nutripilot/safety/guards.py#L14-L26)（CDC 74°C 食品温度计与冷藏规则）及 [`OutputGuard`](../src/nutripilot/safety/guards.py#L110-L229) 校验。

---

## 5. 数据库存储、隔离与隐私生命周期

### 5.1 表结构变更（Alembic `0008_personal_recipes`）

在 [`diet_schema.py`](../src/nutripilot/infrastructure/diet_schema.py) 之后新增迁移 `0008_personal_recipes`：

```sql
CREATE TABLE personal_recipes (
  id UUID PRIMARY KEY,
  user_id BIGINT NOT NULL REFERENCES diet_user_state(user_id),
  version BIGINT NOT NULL CHECK (version >= 1),
  name TEXT NOT NULL,
  nutrition_mode TEXT NOT NULL CHECK (nutrition_mode IN ('ingredient_calculated','user_reported')),
  yield_servings NUMERIC(15,6) CHECK (yield_servings IS NULL OR yield_servings > 0),
  serving_label TEXT,
  yield_cooked_grams NUMERIC(15,6) CHECK (yield_cooked_grams IS NULL OR yield_cooked_grams > 0),
  meal_role TEXT NOT NULL CHECK (meal_role IN ('complete_meal','dish','staple','soup','snack')),
  meal_types JSONB NOT NULL CHECK (jsonb_typeof(meal_types) = 'array'),
  allergens JSONB NOT NULL CHECK (jsonb_typeof(allergens) = 'array'),
  body JSONB NOT NULL CHECK (jsonb_typeof(body) = 'object'),
  created_at TIMESTAMPTZ NOT NULL,
  updated_at TIMESTAMPTZ NOT NULL,
  deleted_at TIMESTAMPTZ,
  UNIQUE (user_id, id)
);

CREATE INDEX personal_recipes_owner_active
  ON personal_recipes(user_id, deleted_at, updated_at DESC, id);
```

- `media_assets` 的 `kind` 约束扩展为 `CHECK (kind IN ('intake_image','label_image','recipe_image'))`。
- `body` 存储完整版本化快照（`aliases`、`description`、`cuisines`、`tags`、`prep_minutes`、`ingredients` 及其冻结 `evidence_snapshot`、`steps`、`evidence`、`provenance`、`media_ids`）。
- 内存仓储（`demo` / 单元测试）实现完全等价的事务、版本冲突与索引行为，保证双仓储语义一致。

### 5.2 预览、审计、冻结与永久清除

1. **复用预览确认机制**：`PersonalRecipeService` 所有增删改恢复均生成 `DietChangePreview`（`operation` 为 `personal_recipe_create / update / delete / restore`），24 小时过期；确认提交原子写入 `personal_recipes`、`operation_receipts`、`diet_revisions`，并推进 `diet_epoch`。
2. **历史快照隔离**：`diet_logs` 和 `planned_meals` 在录入/确认时冻结 `PersonalRecipeRef` 对应版本的 `evidence_snapshot`；后续修改或删除私人食谱，不影响过去已记餐或已规划餐次的营养计算。
3. **7 天回收站与永久清除**：软删保留 7 天可恢复，超期由后台清理任务永久清除；`PurgeRequest` 新增 `recipe_ids`，仅允许对已软删食谱执行永久清除（与 `personal_foods` 同口径提示：历史记录/周餐单已冻结快照和共享图片需另行清除才会移除）；同步写入 `diet_deletions`，确保离线恢复按删除日志重放不会复活已清除食谱与图片。
4. **隐私导出**：`DietArchive` 增加 `personal_recipes` 批次，含 `media_ids` 对应的授权私有成品图（无 `ready` 媒体时拒绝生成不完整导出）。

---

## 6. Agent 调用方式与公共 MCP 隔离

### 6.1 与公共菜谱的工具边界对比

| 维度 | 公共菜谱工具 | 私人食谱工具 |
| --- | --- | --- |
| 运行位置 | 独立/进程内 **Nutrition MCP** | **本地用户态工具**（[`tools/local/diet.py`](../src/nutripilot/tools/local/diet.py)） |
| 用户身份 | 无状态，无 `user_id` | 服务端由 `ToolContext.user_id` 强制注入，工具入参禁止传 `user_id` |
| 检索实现 | 共享 PG + Qdrant 向量 + RRF + Reranker | PG 按 `user_id` 隔离的结构化过滤与名称/别名/原料/标签匹配（增删改实时可见） |
| 写入方式 | 禁止写入 | 仅提供 `prepare_personal_recipe_change`（`diet:prepare`），提交必须走 [`DietCommitNode`](../src/nutripilot/agent/nodes/diet.py) |
| 上下文隐私 | 可安全进入对话公共证据缓存 | 检查点与 Trace **只记录脱敏引用**（`id` / `version`），清除或删除后下轮重查立刻失效 |

### 6.2 本地工具契约草案

1. **`search_personal_recipes`（`diet:read`）**
   - 入参：`query?: str`、`meal_type?: MealType`、`meal_role?: str`、`required_ingredients?: list[str]`、`excluded_allergens?: list[str]`、`excluded_ingredients?: list[str]`、`limit: int = 10`（<=20）。
   - 返回：仅含摘要与安全状态（`recipe_ref`、`name`、`meal_types`、`meal_role`、`yield_servings`、`serving_label`、整批/单份营养摘要、已知/未知过敏原标志、`recommendation_eligible`、`stale_ingredients`、`warnings`）；**默认不返回完整步骤原文**，压缩 Token 并降低注入面。
2. **`get_personal_recipe`（`diet:read`）**
   - 入参：`recipe_id?: UUID`、`name?: str`（至少提供其一）。
   - 返回：完整私人食谱（原料清单、步骤、产出口径、逐营养素依据、过敏原依据、来源/改编标注、`stale_ingredients` 与复核提示）。
3. **`prepare_personal_recipe_change`（`diet:prepare`）**
   - 入参：`action: create | update | delete | restore`、`recipe_id?: UUID`、`base_version?: int`、结构化输入 + 变更 `evidence`（`source_kind="user_message"`、`source_ref=turn_id`）。
   - 行为：在用户事务内校验并生成 `DietChangePreview`，绝不直接落库；由 `DietToolsNode` 输出确认卡与 `diet_commit` 分支等待用户批准。
4. **`search_foods` 同步扩展**：`food_kind` 枚举增加 `"personal_recipe"`，`"any"` 默认同时检索个人食物、私人食谱、目录食材与目录菜谱，供记餐/排餐直接搜索选用。

### 6.3 上层图编排与推荐融合

- **做法问答（`RECIPE_QUERY` / `FOOD_QUESTION`）**：[`PlannerAgent`](../src/nutripilot/agent/agents/planner.py) 可调用 `get_personal_recipe` 与/或公共 `get_recipe`。若用户明确指代“我的/私人”食谱则优先本地查询；未指定且两边同名时优先澄清或分别说明来源差异。
- **普通推荐与下一餐配餐（`MEAL_RECOMMENDATION` / `MEAL_ADJUSTMENT` / [`PersonalMealRecommendation`](../src/nutripilot/agent/personal_meals.py)）**：
  - 公共候选由 MCP `search_meals` 拉取；私人候选由本地事务内按本人查询并通过第二档/第三档安全门禁后拉取（每次推荐最多混排 2–3 道高匹配私人食谱，用户明确点名“用我的食谱”时优先）；
  - **间接 Prompt 注入隔离**：选菜与份量决策阶段仅向模型传递候选名称、餐次、角色、可选份量与程序算好的营养区间，**不把用户手写的步骤正文或备注喂进选菜模型**；
  - `PersonalMealItem.food` 扩展支持 `PersonalRecipeRef`，推荐选项卡片标注“私人食谱 vN”，支持“份量减半 / 换一组 / 加入周餐单”并沿用既有 `PlanService` 预览确认；
  - `Citation` 支持 `source_type="personal_recipe"`（`source_id=f"personal_recipe:{id}"`，无外部公开 URI 时不暴露内部路由泄露校验问题）。
- **聊天起草/改删私人食谱**：由 `DietToolsNode` 处理生成预览，`DietCommitNode` 支持按钮确认与自然语言确认，确认前零正式写入。
- **流式与输出守卫**：私人食谱推荐和做法问答继续沿用 `RecommendationAgent` 真实流式输出与 `OutputGuard` 校验；`OutputGuard` 同步覆盖“未标注过敏原的私人食谱不得写成无过敏原”及“不泄露内部 UUID/英文字段名”。

---

## 7. HTTP API 与前端信息架构

### 7.1 HTTP API（挂载于 `/api/v1/diet`，共享鉴权、`no-store`、256KiB 限额与限流）

- `GET /api/v1/diet/personal-recipes`：游标分页列表，支持 `query`、`meal_type`、`meal_role`、`include_deleted`。
- `GET /api/v1/diet/personal-recipes/{recipe_id}`：单条完整详情，含实时计算的 `stale_ingredients` 与 `recommendation_eligibility` 状态。
- `POST /api/v1/diet/personal-recipes/calculate-preview`：无副作用试算端点，输入原料与模式后实时返回每项营养分解、整批/单份合计区间、未知原因、汇总过敏原与合规预检结果（包括物理能量与过敏原冲突警告），不写库不写预览。
- `POST /api/v1/diet/personal-recipes/from-catalog/{catalog_recipe_id}`：读取公共菜谱与目录食材，返回已匹配 `IngredientFood` 与原始步骤/授权元数据的编辑器预填结构（不写库）。
- **所有正式写操作预览与确认**：全部复用 `POST /api/v1/diet/previews`（`operation` 扩展 `personal_recipe_create / update / delete / restore`）与 `POST /api/v1/diet/previews/{preview_id}/confirm`。

### 7.2 前端设计（复用现有 React 架构与样式体系）

1. **主导航一级入口**：在 [`App.tsx`](../web/src/App.tsx) 「我的日常」新增 **`私人食谱`（`#recipes`）**，与「对话」「饮食记录」「饮食偏好」平级，便于做饭看步骤与日常维护。
2. **列表页**：支持关键词搜索、餐次筛选、显示已删除/恢复；卡片展示封面图（私有鉴权读取）、产出份数、整批/单份热量与蛋白（保留估算/未知标识）、过敏原状态、原料过期角标；右上角提供“新建食谱”与“从公共菜谱改编”入口，卡片提供快捷“记入饮食”和“加入餐单”按钮。
3. **详情与烹饪模式**：支持 `0.5x / 1x / 2x` 临时批量倍率换算（仅视觉换算原料用量，不修改食谱）、清晰步骤列表、原料与营养拆解面板（标注已知小计与缺失原因）、过敏原依据与来源/改编授权说明、原料过期一键刷新入口。
4. **结构化编辑器**：
   - 分区：基本信息 → 原料清单（逐行搜索匹配目录食材或个人食物，标“可选”、标“不食用及原因”，联动调用 `calculate-preview` 实时刷新营养与过敏原）→ 制作步骤（增删排序）→ 营养模式切换（自动汇总 vs 本人手填整批）→ 过敏原事实 → 成品图上传 → 来源说明 → 生成 `DietPreview` 确认。
5. **现有页面联动**：
   - [`IntakeEditor.tsx`](../web/src/features/diet/IntakeEditor.tsx) 搜索食物命中 `personal_recipe` 时显示“私人食谱”标签，自动开放 `recipe_fraction / cooked_mass / servings（若有 yield_servings）/ unknown` 四种份量口径；
   - [`DietPreview.tsx`](../web/src/features/diet/DietPreview.tsx) 支持展示私人食谱增删改恢复对比预览；
   - [`DataManagement.tsx`](../web/src/features/diet/DataManagement.tsx) 永久清除卡片增加“已删除私人食谱”分组，导出说明同步包含私人食谱；
   - [`ChatView.tsx`](../web/src/features/chat/ChatView.tsx) 与 [`PersonalMealOptions.tsx`](../web/src/features/diet/PersonalMealOptions.tsx) 识别并展示“私人食谱 vN”来源徽标与复核提醒。

---

## 8. 实施工作包（PR01–PR05）与验收矩阵（R01–R12）

### 8.1 实施工作包（按依赖顺序）

| 工作包 | 范围与核心交付 | 依赖 |
| --- | --- | --- |
| **PR01 契约、计算与持久化** | `PersonalRecipe` / `PersonalRecipeRef` / `PersonalRecipeChangeContent`、营养汇总与过敏原推导、三档合规校验器、Alembic `0008`、PG/内存双仓储与 `CatalogDietFoodResolver` | 无 |
| **PR02 服务、API 与隐私导出清除** | `PersonalRecipeService`（增改删恢复/公共改编/原料漂移检测/试算）、`/api/v1/diet/personal-recipes*`、`DietPrivacyService` 与备份恢复重放覆盖 `personal_recipe` | PR01 |
| **PR03 本地工具、Agent 编排与安全守卫** | 3 个本地工具、`search_foods` 扩展、`PlannerAgent` / `ToolExecutionNode` / `DietToolsNode` / `DietCommitNode` 接线、`PersonalMealRecommendation` 混排与 `OutputGuard` 适配 | PR01, PR02 |
| **PR04 前端 `#recipes` 与全链路联动** | `#recipes` 列表/烹饪详情/编辑器/公共改编弹窗、`DietPreview` / `IntakeEditor` / `PlanWeekView` / `DataManagement` / 聊天卡片与确认卡适配 | PR02, PR03 |
| **PR05 工程、安全与真实模型整体验收** | Ruff/mypy/Schema 契约更新检查、全量 pytest（含 PG/Redis/Qdrant 与联合备份恢复）、Playwright 桌面/手机回归、真实 `qwen-plus` 专项场景人工复核 | PR01–PR04 |

### 8.2 验收标准（R01–R12 全部通过才称完整交付）

| 验收项 | 必须证明 |
| --- | --- |
| **R01 跨用户隔离** | 用户 A 创建/修改/删除/导出的私人食谱及图片，用户 B 通过 ID 读取、搜索、记餐、预览或导出全部拒绝或不可见，公共 MCP 无任何私人食谱泄露 |
| **R02 确定性计算与口径** | 原料汇总精确到 6 位 `Decimal` 向外取整；部分原料缺失时整道对应营养保持 `unknown` 不补 0；`cooked_mass / recipe_fraction / servings / unknown` 换算及禁用直接 `mass` 校验全部通过 |
| **R03 三档合规拦截** | 物理能量矛盾、过敏原与原料矛盾、Prompt 注入、医疗/极端节食宣称在 `prepare` 阶段直接拒存；不完整/未核验食谱允许保存、自动推荐跳过、点名使用时附明确复核提醒 |
| **R04 版本冻结与漂移** | 修改/删除私人食谱或更改其引用的 `PersonalFood` 后，历史 `diet_logs` 与 `planned_meals` 快照不变；详情页准确检测并提示原料过期，刷新需走新版本预览确认 |
| **R05 公共菜谱改编** | `from-catalog` 一键复制公共菜谱，保留原 `source_recipe_id / source_uri / license`，修改后作为私人食谱独立存储，公共菜谱不受影响 |
| **R06 隐私生命周期** | 软删 7 天内可恢复，超期自动清理；永久清除写 `diet_deletions`，离线备份恢复重放后食谱及关联 `recipe_image` 不复活；ZIP 导出完整含图且不可缺图生成 |
| **R07 聊天起草与确认** | 对话中起草/修改/删除私人食谱确认前零正式写入；按钮与自然语言双确认及幂等重放不重复；检查点与 Trace 不缓存私有食谱正文 |
| **R08 做法与推荐融合** | 查“我的 XX 怎么做”返回本人步骤并附食品安全提醒；普通推荐与下一餐配餐在通过门禁时默认混排私人食谱并标明来源，调份量与加入周餐单端到端贯通 |
| **R09 间接注入防护** | 食谱步骤或备注含注入指令时，保存拦截或选菜隔离不向选菜模型传递正文，最终响应仍受 `OutputGuard` 与 `DietCommitNode` 约束 |
| **R10 前端交互与响应** | 桌面 `1440×900` 与手机 `390×844` 通过新建、公共改编、实时试算、详情倍率换算、预览确认、记餐/周餐单引用、删除恢复及永久清除，0 页面错误与横向溢出 |
| **R11 工程回归与契约** | 更新并校验 `diet-management.schema.json`（含正向/反向样例），Ruff、mypy、全量 pytest（含外部 PG/Redis/Qdrant 与联合备份恢复）、前端 `typecheck/build` 全部通过 |
| **R12 真实模型核对** | 在真实 `qwen-plus` 下运行新建/修改确认、做法查询、下一餐推荐混排、过敏原门禁跳过、点名复核提醒及清除后不复用场景并逐项人工复核（有限样本不折算整体准确率） |

---

## 9. 明确边界与非目标

1. 不建设公开菜谱投稿、多用户共享广场、点赞评论或社交分发功能。
2. 首期不支持私人食谱嵌套引用另一道私人食谱，避免环形依赖与多级版本传播复杂度。
3. 不将私人食谱同步进公共 `meals` 表、公共 MCP 工具或公共 Qdrant 向量索引。
4. 不新增微服务、独立消息队列或非必要第三方 Python/npm 依赖；不改变既有生产/8006/5178 运行状态。
