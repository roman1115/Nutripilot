import type {
  ChatStreamEvent,
  ConversationSummary,
  CustomMCPServer,
  DiscoveredMCPTool,
  EffectiveSubagent,
  EvaluationRun,
  ExtensionsCapabilities,
  FeedbackType,
  FieldProvenance,
  GroupedExtensionTools,
  MCPConnectionTestResult,
  MealFeedback,
  MealPlan,
  MealPlanItem,
  MemoryCategory,
  MemoryStatus,
  ProfileSourceKind,
  RunOptions,
  RuntimeStatus,
  ThreadMemoryState,
  TraceEvent,
  TraceRun,
  UserMemory,
  UserProfile,
  WebResearchMode,
} from "../types";
import { asArray, asRecord, firstNumber, firstString, normalizeNutrientRanges } from "./format";

const configuredBaseUrl = import.meta.env.VITE_API_BASE_URL?.trim();
export const API_BASE_URL = (configuredBaseUrl || "http://localhost:8000").replace(/\/$/, "");
export const DEMO_USER_ID = import.meta.env.VITE_DEMO_USER_ID?.trim() || "1";

function activeUserId(): number {
  return Number(sessionStorage.getItem("nutripilot.userId") || DEMO_USER_ID);
}

export async function authenticateAccessToken(token: string): Promise<void> {
  const response = await fetch(endpoint("/api/v1/profile"), {
    headers: { Authorization: `Bearer ${token}` },
    signal: AbortSignal.timeout(5000),
  });
  if (!response.ok) throw await readError(response);
  const profile = asRecord(await response.json());
  const userId = String(profile.user_id);
  if (sessionStorage.getItem("nutripilot.userId") !== userId) {
    localStorage.removeItem("nutripilot.threadId");
    localStorage.removeItem("nutripilot.traceIds");
    sessionStorage.removeItem("nutripilot.threadId");
    const url = new URL(window.location.href);
    url.searchParams.delete("thread");
    window.history.replaceState({}, "", url);
  }
  sessionStorage.setItem("nutripilot.accessToken", token);
  sessionStorage.setItem("nutripilot.userId", userId);
}

export class ApiError extends Error {
  readonly status?: number;
  readonly details?: unknown;

  constructor(message: string, status?: number, details?: unknown) {
    super(message);
    this.name = "ApiError";
    this.status = status;
    this.details = details;
  }
}

function endpoint(path: string): string {
  return `${API_BASE_URL}${path.startsWith("/") ? path : `/${path}`}`;
}

function baseHeaders(): HeadersInit {
  const token = sessionStorage.getItem("nutripilot.accessToken");
  return {
    Accept: "application/json",
    "Content-Type": "application/json",
    "X-User-ID": String(activeUserId()),
    ...(token ? { Authorization: `Bearer ${token}` } : {}),
  };
}

export async function privateResponse(path: string, init: RequestInit = {}): Promise<Response> {
  const headers = new Headers(baseHeaders());
  if (init.body instanceof FormData) headers.delete("Content-Type");
  new Headers(init.headers).forEach((value, key) => headers.set(key, value));
  const response = await fetch(endpoint(path), { ...init, headers });
  if (!response.ok) throw await readError(response);
  return response;
}

async function readError(response: Response): Promise<ApiError> {
  let details: unknown;
  try {
    details = await response.json();
  } catch {
    details = await response.text().catch(() => undefined);
  }
  const record = asRecord(details);
  const structuredDetail = asRecord(record.detail);
  const message =
    firstString(record.detail, structuredDetail.message, record.message, record.error) ||
    `请求失败（HTTP ${response.status}）`;
  return new ApiError(message, response.status, details);
}

function unwrap(value: unknown): unknown {
  const record = asRecord(value);
  if (Object.prototype.hasOwnProperty.call(record, "data")) return record.data;
  return value;
}

export async function apiRequest<T>(path: string, init: RequestInit = {}): Promise<T> {
  let response: Response;
  try {
    response = await fetch(endpoint(path), {
      ...init,
      headers: { ...baseHeaders(), ...init.headers },
    });
  } catch (error) {
    throw new ApiError(
      error instanceof Error
        ? `无法连接 Agent 服务：${error.message}`
        : "无法连接 Agent 服务",
    );
  }
  if (!response.ok) throw await readError(response);
  if (response.status === 204) return undefined as T;
  return unwrap(await response.json()) as T;
}

export async function checkHealth(signal?: AbortSignal): Promise<RuntimeStatus | null> {
  try {
    const response = await fetch(endpoint("/health/ready"), {
      headers: { Accept: "application/json" },
      signal,
    });
    if (!response.ok) return null;
    const source = asRecord(await response.json());
    return {
      status: firstString(source.status) || "ready",
      appMode: firstString(source.app_mode) || "unknown",
      modelProvider: firstString(source.model_provider) || "unknown",
      modelName: firstString(source.model_name) || "unknown",
      embeddingProvider: firstString(source.embedding_provider) || "unknown",
      embeddingModel: firstString(source.embedding_model) || "unknown",
      rerankProvider: firstString(source.rerank_provider) || "unknown",
      rerankModel: firstString(source.rerank_model) || "unknown",
      storage: firstString(source.storage) || "unknown",
      mcpTransport: firstString(source.mcp_transport) || "unknown",
      authRequired: source.auth_required === true,
      webResearchEnabled: source.web_research_enabled === true,
      webResearchProvider: firstString(source.web_research_provider),
    };
  } catch {
    return null;
  }
}

export async function cancelChat(threadId: string): Promise<void> {
  await apiRequest(`/api/v1/chat/${encodeURIComponent(threadId)}/cancel`, {
    method: "POST",
    signal: AbortSignal.timeout(5000),
  });
}

export async function cancelRun(runId: string): Promise<void> {
  await apiRequest(`/api/v1/runs/${encodeURIComponent(runId)}/cancel`, {
    method: "POST", signal: AbortSignal.timeout(5000),
  });
}

function parseSseBlock(block: string): ChatStreamEvent | null {
  let eventName = "message";
  let id: number | undefined;
  const dataLines: string[] = [];
  for (const line of block.split(/\r?\n/)) {
    if (line.startsWith("event:")) eventName = line.slice(6).trim();
    if (line.startsWith("id:")) id = Number(line.slice(3).trim());
    if (line.startsWith("data:")) dataLines.push(line.slice(5).trimStart());
  }
  if (!dataLines.length) return null;
  const raw = dataLines.join("\n");
  if (raw === "[DONE]") return { type: "done", data: {}, rawEvent: eventName };
  let parsed: unknown = raw;
  try {
    parsed = JSON.parse(raw);
  } catch {
    // Token streams may intentionally send plain text.
  }
  const record = asRecord(parsed);
  const payloadType = firstString(record.type, record.event);
  return {
    id,
    type: (eventName !== "message" ? eventName : payloadType) || "message",
    data: Object.keys(record).length ? record : { content: String(parsed) },
    rawEvent: eventName,
  };
}

async function consumeSse(
  response: Response,
  onEvent: (event: ChatStreamEvent) => void,
): Promise<void> {
  if (!response.body) throw new ApiError("浏览器未收到流式响应体");
  const reader = response.body.getReader();
  const decoder = new TextDecoder();
  let buffer = "";
  while (true) {
    const { done, value } = await reader.read();
    buffer += decoder.decode(value, { stream: !done }).replace(/\r\n/g, "\n");
    let boundary = buffer.indexOf("\n\n");
    while (boundary >= 0) {
      const block = buffer.slice(0, boundary).trim();
      buffer = buffer.slice(boundary + 2);
      if (block) {
        const parsed = parseSseBlock(block);
        if (parsed) onEvent(parsed);
      }
      boundary = buffer.indexOf("\n\n");
    }
    if (done) break;
  }
  if (buffer.trim()) {
    const parsed = parseSseBlock(buffer.trim());
    if (parsed) onEvent(parsed);
  }
}

export interface ChatRequest {
  threadId: string;
  message: string;
  requestId?: string;
  runOptions?: RunOptions;
}

export async function submitChat(
  request: ChatRequest,
): Promise<Record<string, unknown>> {
  return apiRequest(`/api/v1/threads/${encodeURIComponent(request.threadId)}/runs`, {
    method: "POST",
    body: JSON.stringify({
      message: request.message,
      request_id: request.requestId || crypto.randomUUID(),
      ...(request.runOptions
        ? {
            run_options: {
              web_research_mode: request.runOptions.webResearchMode,
              enabled_mcp_tools: request.runOptions.enabledMcpTools,
              enabled_subagents: request.runOptions.enabledSubagents,
            },
          }
        : {}),
    }),
  });
}

export async function submitConfirmation(
  threadId: string, approved: boolean, confirmationId: string, requestId: string,
  preview?: Record<string, unknown>,
): Promise<Record<string, unknown>> {
  return apiRequest(`/api/v1/threads/${encodeURIComponent(threadId)}/confirm`, {
    method: "POST",
    body: JSON.stringify({
      approved, confirmation_id: confirmationId, request_id: requestId,
      ...(confirmationId.startsWith("diet:") ? {
        preview_version: preview?.preview_version, content_hash: preview?.content_hash,
      } : {}),
    }),
  });
}

export async function subscribeRun(
  runId: string, onEvent: (event: ChatStreamEvent) => void, signal: AbortSignal,
): Promise<void> {
  let cursor = 0;
  let retry = 0;
  while (!signal.aborted) {
    try {
      const response = await fetch(endpoint(
        `/api/v1/runs/${encodeURIComponent(runId)}/events?after=${cursor}`,
      ), {
        headers: {
          ...baseHeaders(),
          ...(cursor > 0 ? { "Last-Event-ID": String(cursor) } : {}),
        },
        signal,
      });
      if (!response.ok) throw await readError(response);
      let finished = false;
      await consumeSse(response, (event) => {
        if (signal.aborted || (event.id !== undefined && event.id <= cursor)) return;
        if (event.id !== undefined) cursor = event.id;
        retry = 0;
        finished ||= event.type === "completed";
        onEvent(event);
      });
      if (finished) return;
      const run = await apiRequest<Record<string, unknown>>(
        `/api/v1/runs/${encodeURIComponent(runId)}`, { signal },
      );
      if (["completed", "awaiting_confirmation", "cancelled", "failed"].includes(String(run.status))) {
        onEvent({ type: "completed", data: { ...asRecord(run.result), run_status: run.status } });
        return;
      }
    } catch (error) {
      if (signal.aborted) throw new DOMException("Aborted", "AbortError");
      if (error instanceof ApiError && error.status && error.status < 500 && error.status !== 429) throw error;
      onEvent({ type: "connection", data: { phase: "RECONNECTING" } });
    }
    await new Promise<void>((resolve, reject) => {
      const abort = () => {
        window.clearTimeout(timer);
        reject(new DOMException("Aborted", "AbortError"));
      };
      const timer = window.setTimeout(() => {
        signal.removeEventListener("abort", abort);
        resolve();
      }, Math.min(5000, 500 * 2 ** Math.min(retry++, 4)));
      signal.addEventListener("abort", abort, { once: true });
      if (signal.aborted) abort();
    });
  }
}

export async function streamChat(
  request: ChatRequest,
  onEvent: (event: ChatStreamEvent) => void,
  signal?: AbortSignal,
): Promise<void> {
  const run = await submitChat(request);
  onEvent({ type: "accepted", data: run });
  return subscribeRun(String(run.id), onEvent, signal || new AbortController().signal);
}

export async function confirmChat(
  threadId: string,
  approved: boolean,
  confirmationId: string | undefined,
  idempotencyKey: string,
): Promise<Record<string, unknown>> {
  return apiRequest<Record<string, unknown>>(`/api/v1/chat/${encodeURIComponent(threadId)}/confirm`, {
    method: "POST",
    body: JSON.stringify({
      approved,
      confirmation_id: confirmationId,
      idempotency_key: idempotencyKey,
      user_id: activeUserId(),
    }),
  });
}

export async function getThread(threadId: string): Promise<Record<string, unknown>> {
  return apiRequest<Record<string, unknown>>(
    `/api/v1/threads/${encodeURIComponent(threadId)}?user_id=${activeUserId()}`,
  );
}

export async function getChatSnapshot(threadId: string): Promise<Record<string, unknown>> {
  return apiRequest(`/api/v1/threads/${encodeURIComponent(threadId)}/snapshot`);
}

export async function getConversations(
  query: string, offset = 0, trashed = false,
): Promise<ConversationSummary[]> {
  const value = await apiRequest<{ items: Array<Record<string, unknown>> }>(
    `/api/v1/threads${trashed ? "/trash" : ""}?q=${encodeURIComponent(query)}&limit=30&offset=${offset}`,
  );
  return value.items.map((item) => ({
    threadId: String(item.thread_id),
    runStatus: firstString(item.run_status),
    title: String(item.title),
    updatedAt: String(item.updated_at),
    messageCount: Number(item.message_count),
    deletedAt: firstString(item.deleted_at),
    expiresAt: firstString(item.expires_at),
  }));
}

export async function deleteConversation(threadId: string): Promise<void> {
  await apiRequest(`/api/v1/threads/${encodeURIComponent(threadId)}`, { method: "DELETE" });
}

export async function restoreConversation(threadId: string): Promise<void> {
  await apiRequest(`/api/v1/threads/${encodeURIComponent(threadId)}/restore`, { method: "POST" });
}

export async function getConversationMessages(threadId: string): Promise<Array<Record<string, unknown>>> {
  const messages: Array<Record<string, unknown>> = [];
  for (let offset = 0; ; offset += 200) {
    const page = await apiRequest<{ items: Array<Record<string, unknown>> }>(
      `/api/v1/threads/${encodeURIComponent(threadId)}/messages?limit=200&offset=${offset}`,
    );
    messages.push(...page.items);
    if (page.items.length < 200) return messages;
  }
}

function stringList(...values: unknown[]): string[] {
  const found = values.find(Array.isArray);
  return asArray(found).filter((item): item is string => typeof item === "string");
}

export function normalizeProfile(value: unknown): UserProfile {
  const source = asRecord(unwrap(value));
  const rawMeta = asRecord(source.field_metadata);
  const fieldMetadata: Record<string, FieldProvenance> = {};
  for (const [key, entry] of Object.entries(rawMeta)) {
    const item = asRecord(entry);
    fieldMetadata[key] = {
      sourceKind: (firstString(item.source_kind) as ProfileSourceKind | undefined) ?? "legacy",
      sourceThreadId: firstString(item.source_thread_id),
      sourceMessageId: firstString(item.source_message_id),
      updatedAt: firstString(item.updated_at),
      fieldVersion: firstNumber(item.field_version) ?? 1,
    };
  }
  return {
    id: (source.id as string | number | undefined) ?? (source.user_id as string | number | undefined),
    displayName: firstString(source.display_name, source.name, source.nickname) || "",
    goals: stringList(source.goals, source.health_goals),
    tastes: stringList(source.tastes, source.preferences, source.taste_preferences),
    cuisines: stringList(source.cuisines, source.cuisine_preferences),
    avoidances: stringList(source.avoidances, source.dislikes),
    allergens: stringList(source.allergens, source.allergies),
    dietaryRestrictions: stringList(source.dietary_restrictions, source.restrictions),
    dailyCalorieTarget: firstNumber(source.daily_calorie_target, source.calorie_target),
    dailyProteinTarget: firstNumber(source.daily_protein_target_g),
    location: firstString(source.location, source.city) || "",
    profileVersion: firstNumber(source.profile_version),
    safetyVersion: firstNumber(source.safety_version),
    fieldMetadata,
    updatedAt: firstString(source.updated_at),
  };
}

export async function getProfile(): Promise<UserProfile> {
  return normalizeProfile(await apiRequest<unknown>("/api/v1/profile"));
}

export async function updateProfile(profile: UserProfile): Promise<UserProfile> {
  const value = await apiRequest<unknown>("/api/v1/profile", {
    method: "PUT",
    headers: {
      "Idempotency-Key": crypto.randomUUID(),
      ...(profile.profileVersion !== undefined ? { "If-Match": `"${profile.profileVersion}"` } : {}),
    },
    body: JSON.stringify({
      goals: profile.goals,
      tastes: profile.tastes,
      display_name: profile.displayName || undefined,
      cuisines: profile.cuisines,
      avoidances: profile.avoidances,
      allergens: profile.allergens,
      dietary_restrictions: profile.dietaryRestrictions,
      location: profile.location || undefined,
      ...(profile.profileVersion !== undefined ? { expected_version: profile.profileVersion } : {}),
    }),
  });
  return normalizeProfile(value);
}

export function normalizePlanItem(value: unknown): MealPlanItem {
  const source = asRecord(value);
  const meal = asRecord(source.meal);
  const nutrition = asRecord(source.nutrition ?? meal.nutrition);
  return {
    id: (source.id as string | number | undefined) ?? (meal.id as string | number | undefined),
    mealId:
      (source.meal_id as string | number | undefined) ??
      (meal.id as string | number | undefined),
    date: firstString(source.date, source.meal_date, source.plan_date),
    mealType: firstString(source.meal_type, source.mealType, source.slot),
    mealName: firstString(source.meal_name, source.name, meal.name, meal.title) || "未命名餐食",
    calories: firstNumber(source.calories, source.calories_kcal, nutrition.calories_kcal),
    protein: firstNumber(source.protein_g, nutrition.protein_g),
    nutrientRanges: normalizeNutrientRanges(nutrition.nutrient_ranges),
    servingSize: firstString(nutrition.serving_size),
    sourceUri: firstString(nutrition.source_uri),
    archived: source.is_active === false,
    status: firstString(source.status),
  };
}

function normalizePlan(value: unknown, index: number): MealPlan {
  const source = asRecord(value);
  return {
    id: String(source.id ?? source.plan_id ?? `plan-${index}`),
    title: firstString(source.title, source.name) || "饮食计划",
    status: firstString(source.status) || "active",
    startDate: firstString(source.start_date, source.startDate),
    endDate: firstString(source.end_date, source.endDate),
    createdAt: firstString(source.created_at, source.createdAt),
    totalCalories: firstNumber(source.total_calories, source.totalCalories),
    qualityWarnings: stringList(asRecord(source.quality).warnings),
    nutritionBasis: firstString(asRecord(source.quality).nutrition_basis),
    items: asArray(source.items ?? source.meals).map(normalizePlanItem),
  };
}

export async function getMealPlans(): Promise<MealPlan[]> {
  const value = await apiRequest<unknown>("/api/v1/meal-plans");
  const source = asRecord(value);
  return asArray(Array.isArray(value) ? value : source.items ?? source.plans).map(normalizePlan);
}

function normalizeTraceEvent(value: unknown, index: number): TraceEvent {
  const source = asRecord(value);
  const payload = asRecord(source.payload);
  return {
    id: String(source.id ?? source.event_id ?? `event-${index}`),
    order: firstNumber(source.step_order, source.order, source.sequence) ?? index + 1,
    type: firstString(source.event_type, source.type, source.name) || "event",
    component: firstString(source.component, source.agent, source.tool_name) || "system",
    status: firstString(source.status) || "completed",
    timestamp: firstString(source.timestamp, source.started_at, source.created_at),
    durationMs: firstNumber(source.duration_ms, source.latency_ms),
    model: firstString(source.model, source.model_name, payload.model),
    inputTokens: firstNumber(source.input_tokens),
    outputTokens: firstNumber(source.output_tokens),
    input: source.input_summary ?? source.input ?? payload.input,
    output: source.output_summary ?? source.output ?? payload.output ?? (Object.keys(payload).length ? payload : undefined),
    error: firstString(source.error, source.error_message),
    fromPhase: firstString(source.from_phase, source.phase_before),
    toPhase: firstString(source.to_phase, source.phase_after),
  };
}

export function normalizeTrace(value: unknown, fallbackId: string): TraceRun {
  const source = asRecord(unwrap(value));
  const events = asArray(source.events ?? source.spans)
    .map(normalizeTraceEvent)
    .sort((left, right) => left.order - right.order);
  const inferredTokens = events.reduce(
    (total, event) => total + (event.inputTokens ?? 0) + (event.outputTokens ?? 0),
    0,
  );
  const inferredDuration = events.reduce((total, event) => total + (event.durationMs ?? 0), 0);
  return {
    traceId: String(source.trace_id ?? source.id ?? fallbackId),
    threadId: firstString(source.thread_id),
    status: firstString(source.status) || (events.length ? "completed" : "unknown"),
    startedAt: firstString(source.started_at, source.created_at, asRecord(events[0]).timestamp),
    durationMs: firstNumber(source.duration_ms, source.latency_ms) ?? inferredDuration,
    totalTokens: firstNumber(source.total_tokens, source.token_count) ?? inferredTokens,
    totalCost: firstNumber(source.total_cost, source.cost),
    events,
  };
}

export async function getTrace(traceId: string): Promise<TraceRun> {
  return normalizeTrace(
    await apiRequest<unknown>(`/api/v1/traces/${encodeURIComponent(traceId)}`),
    traceId,
  );
}

function normalizeEvaluation(value: unknown, fallbackId = ""): EvaluationRun {
  const source = asRecord(unwrap(value));
  const metricsSource = asRecord(source.metrics ?? source.summary);
  const metrics: Record<string, number | string> = {};
  for (const [key, metric] of Object.entries(metricsSource)) {
    if (typeof metric === "number" || typeof metric === "string") metrics[key] = metric;
  }
  const failures = asArray(source.failures ?? source.failed_cases).map((failure, index) => {
    const item = asRecord(failure);
    return {
      caseId: String(item.case_id ?? item.id ?? `case-${index + 1}`),
      input: firstString(item.input, item.user_message),
      reason: firstString(item.reason, item.error, item.failure_reason) || "未提供失败原因",
      expected: item.expected,
      actual: item.actual,
    };
  });
  return {
    runId: String(source.run_id ?? source.id ?? fallbackId),
    status: firstString(source.status) || "unknown",
    datasetVersion: firstString(source.dataset_version, source.dataset),
    promptVersion: firstString(source.prompt_version),
    promptVersions: Object.fromEntries(
      Object.entries(asRecord(source.prompt_versions)).filter(
        (entry): entry is [string, string] => typeof entry[1] === "string",
      ),
    ),
    startedAt: firstString(source.started_at, source.created_at),
    completedAt: firstString(source.completed_at, source.finished_at),
    totalCases: firstNumber(source.total_cases, source.case_count),
    passedCases: firstNumber(source.passed_cases, source.passed),
    failedCases: firstNumber(source.failed_cases_count, source.failed),
    metrics,
    failures,
  };
}

export async function startEvaluation(options: {
  datasetVersion?: string;
  promptVersion?: string;
}): Promise<EvaluationRun> {
  const value = await apiRequest<unknown>("/api/v1/evaluations/run", {
    method: "POST",
    headers: { "Idempotency-Key": crypto.randomUUID() },
    body: JSON.stringify({
      dataset_version: options.datasetVersion || undefined,
      prompt_version: options.promptVersion || undefined,
    }),
  });
  return normalizeEvaluation(value);
}

export async function getEvaluation(runId: string): Promise<EvaluationRun> {
  return normalizeEvaluation(
    await apiRequest<unknown>(`/api/v1/evaluations/${encodeURIComponent(runId)}`),
    runId,
  );
}

function normalizeFeedback(value: unknown, mealId: number, feedbackType: FeedbackType): MealFeedback {
  const source = asRecord(unwrap(value));
  return {
    id: String(source.id ?? crypto.randomUUID()),
    mealId: firstNumber(source.meal_id) ?? mealId,
    mealName: firstString(source.meal_name),
    feedbackType: (firstString(source.feedback_type) as FeedbackType | undefined) ?? feedbackType,
    rating: firstNumber(source.rating),
    reason: firstString(source.reason),
    createdAt: firstString(source.created_at),
    revokedAt: firstString(source.revoked_at),
    revokedReason: firstString(source.revoked_reason),
  };
}

export async function getFeedbackList(): Promise<MealFeedback[]> {
  const items = await apiRequest<Array<Record<string, unknown>>>("/api/v1/feedback");
  return asArray(items).map((item) => {
    const rec = asRecord(item);
    return normalizeFeedback(
      rec,
      firstNumber(rec.meal_id) ?? 0,
      (firstString(rec.feedback_type) as FeedbackType | undefined) ?? "dislike",
    );
  });
}

export async function revokeFeedback(feedbackId: string, reason?: string): Promise<MealFeedback> {
  const query = reason?.trim() ? `?reason=${encodeURIComponent(reason.trim())}` : "";
  const value = await apiRequest<Record<string, unknown>>(
    `/api/v1/feedback/${encodeURIComponent(feedbackId)}/revoke${query}`,
    { method: "POST" },
  );
  return normalizeFeedback(value, firstNumber(value.meal_id) ?? 0, "dislike");
}

function normalizeMemory(value: unknown): UserMemory {
  const source = asRecord(unwrap(value));
  return {
    id: String(source.id),
    userId: firstNumber(source.user_id) ?? activeUserId(),
    category: (firstString(source.category) as MemoryCategory | undefined) ?? "cooking_habit",
    content: firstString(source.content) || "",
    status: (firstString(source.status) as MemoryStatus | undefined) ?? "active",
    supersedesId: firstString(source.supersedes_id),
    sourceKind: source.source_kind === "chat_confirmed" ? "chat_confirmed" : "ui_manual",
    sourceThreadId: firstString(source.source_thread_id),
    sourceMessageId: firstString(source.source_message_id),
    version: firstNumber(source.version) ?? 1,
    createdAt: firstString(source.created_at) || "",
    updatedAt: firstString(source.updated_at) || "",
    deletedAt: firstString(source.deleted_at),
  };
}

export async function getUserMemories(options?: {
  category?: MemoryCategory;
  includeSuperseded?: boolean;
  includeDeleted?: boolean;
  query?: string;
}): Promise<UserMemory[]> {
  const params = new URLSearchParams();
  if (options?.category) params.set("category", options.category);
  if (options?.includeSuperseded) params.set("include_superseded", "true");
  if (options?.includeDeleted) params.set("include_deleted", "true");
  if (options?.query?.trim()) params.set("query", options.query.trim());
  const suffix = params.toString() ? `?${params.toString()}` : "";
  const items = await apiRequest<Array<Record<string, unknown>>>(`/api/v1/memories${suffix}`);
  return asArray(items).map(normalizeMemory);
}

export async function createUserMemory(input: {
  category: MemoryCategory;
  content: string;
  supersedesId?: string;
}): Promise<UserMemory> {
  const value = await apiRequest<unknown>("/api/v1/memories", {
    method: "POST",
    body: JSON.stringify({
      category: input.category,
      content: input.content,
      ...(input.supersedesId ? { supersedes_id: input.supersedesId } : {}),
    }),
  });
  return normalizeMemory(value);
}

export async function updateUserMemory(
  memoryId: string,
  input: { category?: MemoryCategory; content?: string; expectedVersion?: number },
): Promise<UserMemory> {
  const value = await apiRequest<unknown>(`/api/v1/memories/${encodeURIComponent(memoryId)}`, {
    method: "PATCH",
    headers: input.expectedVersion !== undefined ? { "If-Match": `"${input.expectedVersion}"` } : {},
    body: JSON.stringify({
      ...(input.category ? { category: input.category } : {}),
      ...(input.content !== undefined ? { content: input.content } : {}),
      ...(input.expectedVersion !== undefined ? { expected_version: input.expectedVersion } : {}),
    }),
  });
  return normalizeMemory(value);
}

export async function deleteUserMemory(memoryId: string, expectedVersion?: number): Promise<UserMemory> {
  const value = await apiRequest<unknown>(`/api/v1/memories/${encodeURIComponent(memoryId)}`, {
    method: "DELETE",
    headers: expectedVersion !== undefined ? { "If-Match": `"${expectedVersion}"` } : {},
  });
  return normalizeMemory(value);
}

export async function restoreUserMemory(memoryId: string): Promise<UserMemory> {
  const value = await apiRequest<unknown>(
    `/api/v1/memories/${encodeURIComponent(memoryId)}/restore`,
    { method: "POST" },
  );
  return normalizeMemory(value);
}

function normalizeThreadMemory(value: unknown): ThreadMemoryState {
  const source = asRecord(unwrap(value));
  const summary = asRecord(source.summary);
  const entries = asArray(summary.entries).map((entry) => {
    const rec = asRecord(entry);
    return {
      kind: (firstString(rec.kind) as ThreadMemoryState["summary"]["entries"][number]["kind"] | undefined) ?? "user",
      text: firstString(rec.text) || "",
      sourceMessageIds: stringList(rec.source_message_ids),
    };
  });
  const turns = asArray(source.turns).map((turn) => {
    const rec = asRecord(turn);
    return {
      turnId: String(rec.turn_id),
      userExcerpt: firstString(rec.user_excerpt) || "",
      assistantExcerpt: firstString(rec.assistant_excerpt) || "",
      createdAt: firstString(rec.created_at) || "",
      forgotten: rec.forgotten === true,
      messageIds: stringList(rec.message_ids),
    };
  });
  return {
    threadId: firstString(source.thread_id) || "",
    memoryEpoch: firstNumber(source.memory_epoch) ?? 1,
    rebuildRequired: source.rebuild_required === true,
    summary: {
      version: firstNumber(summary.version),
      entries,
      stale: summary.stale === true,
    },
    forgottenTurnIds: stringList(source.forgotten_turn_ids),
    forgottenMessageIds: stringList(source.forgotten_message_ids),
    turns,
  };
}

export async function getThreadMemory(threadId: string): Promise<ThreadMemoryState> {
  return normalizeThreadMemory(
    await apiRequest<unknown>(`/api/v1/chat/threads/${encodeURIComponent(threadId)}/memory`),
  );
}

export async function forgetThreadTurns(
  threadId: string,
  input: { turnIds?: string[]; messageIds?: string[]; resetSummary?: boolean; reason?: string },
): Promise<ThreadMemoryState> {
  return normalizeThreadMemory(
    await apiRequest<unknown>(`/api/v1/chat/threads/${encodeURIComponent(threadId)}/memory/forget`, {
      method: "POST",
      body: JSON.stringify({
        turn_ids: input.turnIds || [],
        message_ids: input.messageIds || [],
        reset_summary: input.resetSummary === true,
        ...(input.reason ? { reason: input.reason } : {}),
      }),
    }),
  );
}

export async function purgeThreadTurns(
  threadId: string,
  input: { turnIds: string[]; reason?: string },
): Promise<ThreadMemoryState> {
  return normalizeThreadMemory(
    await apiRequest<unknown>(`/api/v1/chat/threads/${encodeURIComponent(threadId)}/memory/purge-turns`, {
      method: "POST",
      body: JSON.stringify({
        turn_ids: input.turnIds,
        ...(input.reason ? { reason: input.reason } : {}),
      }),
    }),
  );
}

export async function submitMealFeedback(input: {
  mealId: number;
  feedbackType: FeedbackType;
  rating?: number;
  reason?: string;
}): Promise<MealFeedback> {
  const value = await apiRequest<unknown>("/api/v1/feedback", {
    method: "POST",
    headers: { "Idempotency-Key": crypto.randomUUID() },
    body: JSON.stringify({
      meal_id: input.mealId,
      feedback_type: input.feedbackType,
      rating: input.rating,
      reason: input.reason?.trim() || undefined,
    }),
  });
  return normalizeFeedback(value, input.mealId, input.feedbackType);
}

function normalizeDiscoveredTool(value: unknown): DiscoveredMCPTool {
  const rec = asRecord(value);
  return {
    name: firstString(rec.name) || "",
    description: firstString(rec.description) || "",
    inputSchema: asRecord(rec.input_schema),
    annotations: asRecord(rec.annotations),
    readOnlyAllowed: rec.read_only_allowed === true,
    blockedReason: firstString(rec.blocked_reason),
  };
}

function normalizeMCPServer(value: unknown): CustomMCPServer {
  const rec = asRecord(unwrap(value));
  return {
    id: String(rec.id),
    userId: firstNumber(rec.user_id) ?? 1,
    name: firstString(rec.name) || "",
    displayName: firstString(rec.display_name) || firstString(rec.name) || "",
    endpoint: firstString(rec.endpoint) || "",
    authHeaderName: firstString(rec.auth_header_name),
    hasAuthSecret: rec.has_auth_secret === true,
    authTokenMasked: firstString(rec.auth_token_masked),
    accessMode: "read_only",
    timeoutSeconds: firstNumber(rec.timeout_seconds) ?? 8,
    enabled: rec.enabled !== false,
    discoveredTools: asArray(rec.discovered_tools).map(normalizeDiscoveredTool),
    enabledToolNames: stringList(rec.enabled_tool_names),
    lastTestedAt: firstString(rec.last_tested_at),
    lastTestStatus: firstString(rec.last_test_status),
    lastTestError: firstString(rec.last_test_error),
    version: firstNumber(rec.version) ?? 1,
    createdAt: firstString(rec.created_at) || "",
    updatedAt: firstString(rec.updated_at) || "",
    deletedAt: firstString(rec.deleted_at),
  };
}

function normalizeMCPTestResult(value: unknown): MCPConnectionTestResult {
  const rec = asRecord(unwrap(value));
  return {
    status: firstString(rec.status) || "protocol_error",
    message: firstString(rec.message) || "",
    discoveredTools: asArray(rec.discovered_tools).map(normalizeDiscoveredTool),
    allowedCount: firstNumber(rec.allowed_count) ?? 0,
    blockedCount: firstNumber(rec.blocked_count) ?? 0,
    testedAt: firstString(rec.tested_at) || "",
  };
}

function normalizeSubagent(value: unknown): EffectiveSubagent {
  const rec = asRecord(unwrap(value));
  return {
    id: firstString(rec.id),
    name: firstString(rec.name) || "",
    displayName: firstString(rec.display_name) || firstString(rec.name) || "",
    description: firstString(rec.description) || "",
    systemPrompt: firstString(rec.system_prompt) || "",
    allowedTools: stringList(rec.allowed_tools),
    staleTools: stringList(rec.stale_tools),
    maxSteps: firstNumber(rec.max_steps) ?? 4,
    enabled: rec.enabled !== false,
    builtin: rec.builtin === true,
    version: firstNumber(rec.version) ?? 1,
    deletedAt: firstString(rec.deleted_at),
  };
}

export async function getExtensionsCapabilities(): Promise<ExtensionsCapabilities> {
  const rec = asRecord(await apiRequest<unknown>("/api/v1/extensions/capabilities"));
  return {
    webResearchEnabled: rec.web_research_enabled === true,
    webResearchProvider: firstString(rec.web_research_provider) || "off",
    maxMcpServers: firstNumber(rec.max_mcp_servers) ?? 10,
    maxCustomSubagents: firstNumber(rec.max_custom_subagents) ?? 20,
    mcpServerCount: firstNumber(rec.mcp_server_count) ?? 0,
    customSubagentCount: firstNumber(rec.custom_subagent_count) ?? 0,
  };
}

export async function getExtensionTools(): Promise<GroupedExtensionTools> {
  const rec = asRecord(await apiRequest<unknown>("/api/v1/extensions/tools"));
  const web = asRecord(rec.web_research);
  const selectable = asRecord(rec.selectable_subagent_tools);
  return {
    webResearch: {
      enabled: web.enabled === true,
      provider: firstString(web.provider) || "off",
      modes: stringList(web.modes) as WebResearchMode[],
      tools: asArray(web.tools).map((item) => {
        const entry = asRecord(item);
        return {
          name: firstString(entry.name) || "",
          label: firstString(entry.label) || "",
          description: firstString(entry.description) || "",
        };
      }),
    },
    externalMcp: asArray(rec.external_mcp).map((group) => {
      const grp = asRecord(group);
      return {
        serverId: firstString(grp.server_id) || "",
        name: firstString(grp.name) || "",
        displayName: firstString(grp.display_name) || firstString(grp.name) || "",
        tools: asArray(grp.tools).map((tool) => {
          const item = asRecord(tool);
          return {
            fullName: firstString(item.full_name) || "",
            name: firstString(item.name) || "",
            description: firstString(item.description) || "",
          };
        }),
      };
    }),
    subagents: asArray(rec.subagents).map(normalizeSubagent),
    selectableSubagentTools: {
      builtin: asArray(selectable.builtin).map((item) => {
        const entry = asRecord(item);
        return {
          name: firstString(entry.name) || "",
          label: firstString(entry.label) || firstString(entry.name) || "",
          group: firstString(entry.group) || "只读工具",
        };
      }),
      externalMcp: asArray(selectable.external_mcp).map((item) => {
        const entry = asRecord(item);
        return {
          fullName: firstString(entry.full_name) || "",
          serverName: firstString(entry.server_name) || "",
          serverDisplayName: firstString(entry.server_display_name) || firstString(entry.server_name) || "",
          name: firstString(entry.name) || "",
          description: firstString(entry.description) || "",
        };
      }),
    },
  };
}

export async function listCustomMCPServers(options?: {
  includeDeleted?: boolean;
}): Promise<CustomMCPServer[]> {
  const qs = options?.includeDeleted ? "?include_deleted=true" : "";
  const data = asRecord(await apiRequest<unknown>(`/api/v1/extensions/mcp-servers${qs}`));
  return asArray(data.items).map(normalizeMCPServer);
}

export async function createCustomMCPServer(input: {
  name: string;
  displayName: string;
  endpoint: string;
  authHeaderName?: string;
  authToken?: string;
  timeoutSeconds?: number;
  enabled?: boolean;
}): Promise<CustomMCPServer> {
  const value = await apiRequest<unknown>("/api/v1/extensions/mcp-servers", {
    method: "POST",
    body: JSON.stringify({
      name: input.name.trim(),
      display_name: input.displayName.trim(),
      endpoint: input.endpoint.trim(),
      ...(input.authHeaderName?.trim() ? { auth_header_name: input.authHeaderName.trim() } : {}),
      ...(input.authToken?.trim() ? { auth_token: input.authToken.trim() } : {}),
      ...(input.timeoutSeconds !== undefined ? { timeout_seconds: input.timeoutSeconds } : {}),
      enabled: input.enabled ?? true,
    }),
  });
  return normalizeMCPServer(value);
}

export async function updateCustomMCPServer(
  serverId: string,
  input: {
    expectedVersion: number;
    displayName?: string;
    endpoint?: string;
    authHeaderName?: string;
    authToken?: string;
    clearAuth?: boolean;
    timeoutSeconds?: number;
    enabled?: boolean;
    enabledToolNames?: string[];
  },
): Promise<CustomMCPServer> {
  const value = await apiRequest<unknown>(
    `/api/v1/extensions/mcp-servers/${encodeURIComponent(serverId)}`,
    {
      method: "PATCH",
      body: JSON.stringify({
        expected_version: input.expectedVersion,
        ...(input.displayName !== undefined ? { display_name: input.displayName.trim() } : {}),
        ...(input.endpoint !== undefined ? { endpoint: input.endpoint.trim() } : {}),
        ...(input.authHeaderName !== undefined ? { auth_header_name: input.authHeaderName.trim() } : {}),
        ...(input.authToken !== undefined && input.authToken.trim()
          ? { auth_token: input.authToken.trim() }
          : {}),
        ...(input.clearAuth ? { clear_auth: true } : {}),
        ...(input.timeoutSeconds !== undefined ? { timeout_seconds: input.timeoutSeconds } : {}),
        ...(input.enabled !== undefined ? { enabled: input.enabled } : {}),
        ...(input.enabledToolNames !== undefined
          ? { enabled_tool_names: input.enabledToolNames }
          : {}),
      }),
    },
  );
  return normalizeMCPServer(value);
}

export async function deleteCustomMCPServer(
  serverId: string,
  expectedVersion?: number,
): Promise<CustomMCPServer> {
  const qs = expectedVersion !== undefined ? `?expected_version=${expectedVersion}` : "";
  const value = await apiRequest<unknown>(
    `/api/v1/extensions/mcp-servers/${encodeURIComponent(serverId)}${qs}`,
    { method: "DELETE" },
  );
  return normalizeMCPServer(value);
}

export async function restoreCustomMCPServer(serverId: string): Promise<CustomMCPServer> {
  const value = await apiRequest<unknown>(
    `/api/v1/extensions/mcp-servers/${encodeURIComponent(serverId)}/restore`,
    { method: "POST" },
  );
  return normalizeMCPServer(value);
}

export async function testCustomMCPServer(
  serverId: string,
): Promise<{ test: MCPConnectionTestResult; server: CustomMCPServer }> {
  const rec = asRecord(
    await apiRequest<unknown>(
      `/api/v1/extensions/mcp-servers/${encodeURIComponent(serverId)}/test`,
      { method: "POST" },
    ),
  );
  return {
    test: normalizeMCPTestResult(rec.test),
    server: normalizeMCPServer(rec.server),
  };
}

export async function testDraftCustomMCPServer(input: {
  endpoint: string;
  authHeaderName?: string;
  authToken?: string;
  timeoutSeconds?: number;
  serverId?: string;
}): Promise<MCPConnectionTestResult> {
  const value = await apiRequest<unknown>("/api/v1/extensions/mcp-servers/test-draft", {
    method: "POST",
    body: JSON.stringify({
      endpoint: input.endpoint.trim(),
      ...(input.authHeaderName?.trim() ? { auth_header_name: input.authHeaderName.trim() } : {}),
      ...(input.authToken?.trim() ? { auth_token: input.authToken.trim() } : {}),
      ...(input.timeoutSeconds !== undefined ? { timeout_seconds: input.timeoutSeconds } : {}),
      ...(input.serverId ? { server_id: input.serverId } : {}),
    }),
  });
  return normalizeMCPTestResult(value);
}

export async function listSubagents(options?: {
  includeDeleted?: boolean;
}): Promise<EffectiveSubagent[]> {
  const qs = options?.includeDeleted ? "?include_deleted=true" : "";
  const rec = asRecord(await apiRequest<unknown>(`/api/v1/extensions/subagents${qs}`));
  return asArray(rec.items).map(normalizeSubagent);
}

export async function createSubagent(input: {
  name: string;
  displayName: string;
  description: string;
  systemPrompt: string;
  allowedTools: string[];
  maxSteps?: number;
  enabled?: boolean;
}): Promise<EffectiveSubagent> {
  const value = await apiRequest<unknown>("/api/v1/extensions/subagents", {
    method: "POST",
    body: JSON.stringify({
      name: input.name.trim(),
      display_name: input.displayName.trim(),
      description: input.description.trim(),
      system_prompt: input.systemPrompt.trim(),
      allowed_tools: input.allowedTools,
      max_steps: input.maxSteps ?? 4,
      enabled: input.enabled ?? true,
    }),
  });
  return normalizeSubagent(value);
}

export async function updateSubagent(
  name: string,
  input: {
    expectedVersion: number;
    displayName?: string;
    description?: string;
    systemPrompt?: string;
    allowedTools?: string[];
    maxSteps?: number;
    enabled?: boolean;
  },
): Promise<EffectiveSubagent> {
  const value = await apiRequest<unknown>(
    `/api/v1/extensions/subagents/${encodeURIComponent(name)}`,
    {
      method: "PUT",
      body: JSON.stringify({
        expected_version: input.expectedVersion,
        ...(input.displayName !== undefined ? { display_name: input.displayName.trim() } : {}),
        ...(input.description !== undefined ? { description: input.description.trim() } : {}),
        ...(input.systemPrompt !== undefined ? { system_prompt: input.systemPrompt.trim() } : {}),
        ...(input.allowedTools !== undefined ? { allowed_tools: input.allowedTools } : {}),
        ...(input.maxSteps !== undefined ? { max_steps: input.maxSteps } : {}),
        ...(input.enabled !== undefined ? { enabled: input.enabled } : {}),
      }),
    },
  );
  return normalizeSubagent(value);
}

export async function toggleSubagent(name: string, enabled: boolean): Promise<EffectiveSubagent> {
  const value = await apiRequest<unknown>(
    `/api/v1/extensions/subagents/${encodeURIComponent(name)}/toggle`,
    {
      method: "PATCH",
      body: JSON.stringify({ enabled }),
    },
  );
  return normalizeSubagent(value);
}

export async function deleteSubagent(
  name: string,
  expectedVersion?: number,
): Promise<EffectiveSubagent> {
  const qs = expectedVersion !== undefined ? `?expected_version=${expectedVersion}` : "";
  const value = await apiRequest<unknown>(
    `/api/v1/extensions/subagents/${encodeURIComponent(name)}${qs}`,
    { method: "DELETE" },
  );
  return normalizeSubagent(value);
}

export async function restoreSubagent(name: string): Promise<EffectiveSubagent> {
  const value = await apiRequest<unknown>(
    `/api/v1/extensions/subagents/${encodeURIComponent(name)}/restore`,
    { method: "POST" },
  );
  return normalizeSubagent(value);
}
