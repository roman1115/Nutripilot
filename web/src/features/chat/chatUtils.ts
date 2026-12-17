import { asArray, asRecord, firstNumber, firstString, normalizeNutrientRanges } from "../../lib/format";
import type {
  ChatStreamEvent,
  Citation,
  CitationTrustLevel,
  MealRecommendation,
  ToolActivity,
  TraceRun,
} from "../../types";

export const promptSuggestions = [
  {
    title: "今天吃点清爽的",
    detail: "清淡晚餐",
    prompt: "晚餐推荐一道清淡的菜",
    image: "/images/fresh-bowl.jpg",
    alt: "新鲜蔬菜与谷物组成的餐碗",
  },
  {
    title: "安排明天的菜",
    detail: "一日菜品安排",
    prompt: "帮我制定明天的一日三餐菜品餐单",
    image: "/images/daily-table.jpg",
    alt: "桌面上摆放的谷物、水果和蔬菜",
  },
  {
    title: "午餐也好好吃",
    detail: "高蛋白午餐",
    prompt: "推荐一份高蛋白的午餐",
    image: "/images/simple-meal.jpg",
    alt: "一份搭配蔬菜的日常餐碗",
  },
];

export const componentLabels: Record<string, string> = {
  supervisor: "正在理解你的需求",
  memory_load: "读取对话记忆",
  context_prepare: "整理上下文",
  summarize: "整理滚动摘要",
  context_freeze: "锁定对话上下文",
  history_recall: "检索历史记录",
  memory_finalize: "保存会话记录",
  intent: "分析饮食需求",
  intent_agent: "分析饮食需求",
  intentagent: "分析饮食需求",
  clarify: "补全必要信息",
  clarify_node: "补全必要信息",
  planner: "规划搭配方案",
  planner_agent: "规划搭配方案",
  planneragent: "规划搭配方案",
  recommendation: "生成饮食建议",
  recommendation_agent: "生成饮食建议",
  recommendationagent: "生成饮食建议",
  risk: "饮食安全核查",
  risk_guard: "饮食安全核查",
  output_guard: "核对营养依据",
  tool: "查询营养工具",
  tool_executor: "查询营养工具",
  diet_tools: "处理饮食数据",
  diet_commit: "确认饮食写入",
  search_meals: "检索候选餐食",
  search_foods: "检索食物资料",
  get_nutrition: "查询营养数据",
  get_recipe: "查询菜谱做法",
  get_user_profile: "读取饮食偏好",
  get_user_feedback: "读取历史反馈",
  get_weather_context: "读取天气场景",
  get_recommendation_context: "查看近期饮食与目标",
  get_diet_logs: "查询饮食记录",
  get_meal_plans: "读取周餐单",
  get_nutrition_targets: "读取营养目标",
  search_personal_recipes: "检索私人食谱",
  get_personal_recipe: "读取私人食谱详情",
  prepare_intake_draft: "准备饮食草稿",
  prepare_diet_log_change: "准备记录修改",
  prepare_meal_plan_change: "准备餐单调整",
  prepare_target_change: "准备目标调整",
  prepare_personal_recipe_change: "准备私人食谱变更",
  create_meal_plan: "写入饮食计划",
  record_feedback: "记录用户反馈",
  update_user_profile: "更新饮食偏好",
  manage_user_memory: "管理长期记忆",
  query_dietary_guidelines: "查询饮食指南",
  web_search: "联网搜索参考",
  deep_research: "深度饮食研究",
};

export const profileFieldLabels: Record<string, string> = {
  display_name: "姓名",
  location: "所在城市",
  health_goals: "健康目标",
  preferences: "口味偏好",
  cuisines: "菜系偏好",
  dislikes: "不喜欢的食物",
  allergens: "过敏原",
  dietary_tags: "饮食限制",
};

export const profileOpLabels: Record<string, string> = {
  add: "+ 新增",
  remove: "- 移除",
  clear: "清空",
  set: "设为",
};

export const memoryCategoryLabels: Record<string, string> = {
  cooking_habit: "烹饪习惯",
  kitchen_equipment: "厨房设备",
  household: "家庭用餐",
  routine: "日常作息",
  taste_note: "口味备注",
};

export const memoryActionLabels: Record<string, string> = {
  create: "新增长期记忆",
  add: "新增长期记忆",
  update: "更新长期记忆",
  supersede: "替代长期记忆",
  delete: "删除长期记忆",
  restore: "恢复长期记忆",
};

export const summaryKindLabels: Record<string, string> = {
  user: "用户",
  assistant: "助手",
  decision: "决定",
  correction: "更正",
  pending: "待定",
};

export function makeId(prefix: string): string {
  return `${prefix}-${crypto.randomUUID()}`;
}

export function getInitialThreadId(): string {
  const stored =
    new URL(window.location.href).searchParams.get("thread") ||
    sessionStorage.getItem("nutripilot.threadId") ||
    localStorage.getItem("nutripilot.threadId");
  if (stored) return stored;
  const created = crypto.randomUUID();
  localStorage.setItem("nutripilot.threadId", created);
  return created;
}

export function normalizeName(value: string): string {
  const trimmed = value.trim();
  if (trimmed.startsWith("ext_mcp__")) {
    const rest = trimmed.slice("ext_mcp__".length);
    return `外部工具 · ${rest.replace(/__/g, " / ")}`;
  }
  if (trimmed.startsWith("subagent__")) {
    const rest = trimmed.slice("subagent__".length);
    return `专题顾问 · ${rest}`;
  }
  const key = trimmed.toLowerCase().replace(/[\s-]+/g, "_");
  return componentLabels[key] || trimmed.replace(/_/g, " ");
}

export function safeExternalUrl(value?: string): string | undefined {
  if (!value) return undefined;
  try {
    const parsed = new URL(value);
    if (parsed.protocol === "http:" || parsed.protocol === "https:") {
      return parsed.toString();
    }
  } catch {
    return undefined;
  }
  return undefined;
}

export function activityKind(name: string): ToolActivity["kind"] {
  const lower = name.toLowerCase();
  if (lower.includes("guard") || lower.includes("risk")) return "guard";
  if (lower.includes("agent") || lower.includes("planner") || lower.includes("intent")) return "agent";
  if (lower.includes("tool") || lower.includes("search") || lower.includes("get_") || lower.includes("query_")) {
    return "tool";
  }
  return "system";
}

export function normalizeRecommendations(value: unknown): MealRecommendation[] {
  const recommendations: MealRecommendation[] = [];
  for (const item of asArray(value)) {
    const source = asRecord(item);
    const nutrition = asRecord(source.nutrition);
    const name = firstString(source.name, source.title, source.meal_name);
    if (!name) continue;
    recommendations.push({
      mealId: (source.meal_id as string | number | undefined) ?? (source.id as string | number | undefined),
      name,
      calories: firstNumber(source.calories, source.calories_kcal, nutrition.calories, nutrition.calories_kcal),
      protein: firstNumber(source.protein, source.protein_g, nutrition.protein, nutrition.protein_g),
      carbs: firstNumber(
        source.carbs,
        source.carbohydrates,
        source.carbohydrates_g,
        source.carbs_g,
        nutrition.carbs,
        nutrition.carbohydrates_g,
      ),
      fat: firstNumber(source.fat, source.fat_g, nutrition.fat, nutrition.fat_g),
      nutrientRanges: normalizeNutrientRanges(source.nutrient_ranges ?? nutrition.nutrient_ranges),
      tags: asArray(source.tags).filter((tag): tag is string => typeof tag === "string"),
    });
  }
  return recommendations;
}

export function normalizeCitations(value: unknown): Citation[] {
  const citations: Citation[] = [];
  for (const item of asArray(value)) {
    const source = asRecord(item);
    const meta = asRecord(source.metadata);
    const title = firstString(source.title, source.name, source.source_title, source.source);
    if (!title) continue;
    const rawTrust = firstString(source.trust_level, meta.trust_level);
    const sourceType = firstString(source.source_type);
    const trustLevel: CitationTrustLevel | undefined =
      rawTrust === "web_unverified" ||
      rawTrust === "external_mcp_unverified" ||
      rawTrust === "user_unverified" ||
      rawTrust === "authoritative"
        ? rawTrust
        : sourceType === "personal_recipe"
          ? "user_unverified"
          : undefined;
    citations.push({
      id: (source.id as string | number | undefined) ?? (source.source_id as string | number | undefined),
      title,
      source:
        firstString(source.source, source.publisher, meta.domain) ??
        ({
          recipe: "来源菜谱",
          meal: "菜品记录",
          ingredient: "食材营养数据",
          personal_recipe: "私人食谱",
          web_search: "网络搜索参考",
          deep_research: "深度研究参考",
          external_mcp: "外部只读 MCP",
        } as Record<string, string>)[String(sourceType)],
      sourceType,
      trustLevel,
      excerpt: firstString(source.excerpt, source.content, source.text),
      score: firstNumber(source.score, source.relevance_score),
      url: safeExternalUrl(firstString(source.url, source.uri)),
    });
  }
  return citations;
}

export function normalizeStringList(value: unknown): string[] {
  return asArray(value).filter((item): item is string => typeof item === "string" && Boolean(item.trim()));
}

export function activitiesFromTrace(trace: TraceRun): ToolActivity[] {
  return trace.events.slice(-16).map((event) => ({
    id: event.id,
    name: event.component,
    label: normalizeName(event.component),
    status:
      event.status.toLowerCase().includes("fail") || event.status.toLowerCase().includes("error")
        ? "error"
        : "success",
    detail: event.error || event.type.replace(/_/g, " "),
    durationMs: event.durationMs,
    kind: activityKind(event.component),
  }));
}

export function eventPayload(event: ChatStreamEvent): Record<string, unknown> {
  const outer = event.data;
  const nested = asRecord(outer.data ?? outer.payload);
  return Object.keys(nested).length ? { ...outer, ...nested } : outer;
}

export function extractResponseContent(source: Record<string, unknown>): string | undefined {
  const finalResponse = asRecord(source.final_response);
  const response = asRecord(source.response);
  return firstString(
    source.delta,
    source.token,
    source.content,
    source.answer,
    typeof source.message === "string" ? source.message : undefined,
    finalResponse.content,
    finalResponse.answer,
    finalResponse.message,
    response.content,
    response.answer,
    response.message,
  );
}
