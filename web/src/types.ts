import type { PersonalMealOption } from "./features/diet/types";

export type ViewKey = "chat" | "diet" | "recipes" | "profile" | "plans" | "settings" | "traces" | "evaluations";

export type SettingsTab = "general" | "extensions" | "data" | "developer";

export type ConnectionState = "checking" | "online" | "offline";
export type ActivityStatus = "waiting" | "running" | "success" | "error";

export interface RuntimeStatus {
  status: string;
  appMode: string;
  modelProvider: string;
  modelName: string;
  embeddingProvider: string;
  embeddingModel: string;
  rerankProvider: string;
  rerankModel: string;
  storage: string;
  mcpTransport: string;
  authRequired: boolean;
  webResearchEnabled?: boolean;
  webResearchProvider?: string;
}

export type CitationTrustLevel =
  | "authoritative"
  | "user_unverified"
  | "web_unverified"
  | "external_mcp_unverified";

export interface Citation {
  id?: string | number;
  title: string;
  source?: string;
  sourceType?: string;
  trustLevel?: CitationTrustLevel;
  excerpt?: string;
  score?: number;
  url?: string;
}

export type WebResearchMode = "off" | "search" | "deep_research";

export interface RunOptions {
  webResearchMode: WebResearchMode;
  enabledMcpTools: string[];
  enabledSubagents: string[];
}

export interface ExtensionsCapabilities {
  webResearchEnabled: boolean;
  webResearchProvider: string;
  maxMcpServers: number;
  maxCustomSubagents: number;
  mcpServerCount: number;
  customSubagentCount: number;
}

export interface DiscoveredMCPTool {
  name: string;
  description: string;
  inputSchema: Record<string, unknown>;
  annotations: Record<string, unknown>;
  readOnlyAllowed: boolean;
  blockedReason?: string;
}

export interface CustomMCPServer {
  id: string;
  userId: number;
  name: string;
  displayName: string;
  endpoint: string;
  authHeaderName?: string;
  hasAuthSecret: boolean;
  authTokenMasked?: string;
  accessMode: "read_only";
  timeoutSeconds: number;
  enabled: boolean;
  discoveredTools: DiscoveredMCPTool[];
  enabledToolNames: string[];
  lastTestedAt?: string;
  lastTestStatus?: string;
  lastTestError?: string;
  version: number;
  createdAt: string;
  updatedAt: string;
  deletedAt?: string;
}

export interface MCPConnectionTestResult {
  status: string;
  message: string;
  discoveredTools: DiscoveredMCPTool[];
  allowedCount: number;
  blockedCount: number;
  testedAt: string;
}

export interface EffectiveSubagent {
  id?: string;
  name: string;
  displayName: string;
  description: string;
  systemPrompt: string;
  allowedTools: string[];
  staleTools: string[];
  maxSteps: number;
  enabled: boolean;
  builtin: boolean;
  version: number;
  deletedAt?: string;
}

export interface GroupedExtensionTools {
  webResearch: {
    enabled: boolean;
    provider: string;
    modes: WebResearchMode[];
    tools: Array<{ name: string; label: string; description: string }>;
  };
  externalMcp: Array<{
    serverId: string;
    name: string;
    displayName: string;
    tools: Array<{ fullName: string; name: string; description: string }>;
  }>;
  subagents: EffectiveSubagent[];
  selectableSubagentTools: {
    builtin: Array<{ name: string; label: string; group: string }>;
    externalMcp: Array<{
      fullName: string;
      serverName: string;
      serverDisplayName: string;
      name: string;
      description: string;
    }>;
  };
}

export interface MealRecommendation {
  mealId?: string | number;
  name: string;
  calories?: number;
  protein?: number;
  carbs?: number;
  fat?: number;
  nutrientRanges?: Record<string, { minimum: number; maximum: number }>;
  tags?: string[];
}

export interface ChatMessage {
  id: string;
  role: "user" | "assistant" | "system";
  content: string;
  createdAt: string;
  isStreaming?: boolean;
  recommendations?: MealRecommendation[];
  personalMealOptions?: PersonalMealOption[];
  citations?: Citation[];
  warnings?: string[];
  suggestedActions?: string[];
  traceId?: string;
}

export interface ToolActivity {
  id: string;
  name: string;
  label: string;
  status: ActivityStatus;
  detail?: string;
  durationMs?: number;
  kind: "agent" | "tool" | "guard" | "system";
}

export interface PendingConfirmation {
  id?: string;
  title: string;
  description: string;
  operation?: string;
  payload?: Record<string, unknown>;
  mealPreview?: MealPlanItem[];
  idempotencyKey: string;
}

export interface ChatStreamEvent {
  id?: number;
  type: string;
  data: Record<string, unknown>;
  rawEvent?: string;
}

export type ProfileSourceKind = "ui_manual" | "chat_confirmed" | "seed" | "legacy";

export interface FieldProvenance {
  sourceKind: ProfileSourceKind;
  sourceThreadId?: string;
  sourceMessageId?: string;
  updatedAt?: string;
  fieldVersion: number;
}

export interface UserProfile {
  id?: string | number;
  displayName: string;
  goals: string[];
  tastes: string[];
  cuisines: string[];
  avoidances: string[];
  allergens: string[];
  dietaryRestrictions: string[];
  dailyCalorieTarget?: number;
  dailyProteinTarget?: number;
  location: string;
  profileVersion?: number;
  safetyVersion?: number;
  fieldMetadata?: Record<string, FieldProvenance>;
  updatedAt?: string;
}

export type MemoryCategory =
  | "cooking_habit"
  | "kitchen_equipment"
  | "household"
  | "routine"
  | "taste_note";

export type MemoryStatus = "active" | "superseded" | "deleted";

export interface UserMemory {
  id: string;
  userId: number;
  category: MemoryCategory;
  content: string;
  status: MemoryStatus;
  supersedesId?: string;
  sourceKind: "ui_manual" | "chat_confirmed";
  sourceThreadId?: string;
  sourceMessageId?: string;
  version: number;
  createdAt: string;
  updatedAt: string;
  deletedAt?: string;
}

export interface ThreadMemorySummaryEntry {
  kind: "user" | "assistant" | "decision" | "correction" | "pending";
  text: string;
  sourceMessageIds: string[];
}

export interface ThreadTurnOverview {
  turnId: string;
  userExcerpt: string;
  assistantExcerpt: string;
  createdAt: string;
  forgotten: boolean;
  messageIds: string[];
}

export interface ThreadMemoryState {
  threadId: string;
  memoryEpoch: number;
  rebuildRequired: boolean;
  summary: {
    version?: number;
    entries: ThreadMemorySummaryEntry[];
    stale?: boolean;
  };
  forgottenTurnIds: string[];
  forgottenMessageIds: string[];
  turns: ThreadTurnOverview[];
}

export interface MealPlanItem {
  id?: string | number;
  mealId?: string | number;
  date?: string;
  mealType?: string;
  mealName: string;
  calories?: number;
  protein?: number;
  nutrientRanges?: Record<string, { minimum: number; maximum: number }>;
  servingSize?: string;
  sourceUri?: string;
  archived?: boolean;
  status?: string;
}

export interface ConversationSummary {
  threadId: string;
  title: string;
  updatedAt: string;
  messageCount: number;
  runStatus?: string;
  deletedAt?: string;
  expiresAt?: string;
}

export interface MealPlan {
  id: string;
  title: string;
  status: string;
  startDate?: string;
  endDate?: string;
  createdAt?: string;
  totalCalories?: number;
  qualityWarnings: string[];
  nutritionBasis?: string;
  items: MealPlanItem[];
}

export interface TraceEvent {
  id: string;
  order: number;
  type: string;
  component: string;
  status: string;
  timestamp?: string;
  durationMs?: number;
  model?: string;
  inputTokens?: number;
  outputTokens?: number;
  input?: unknown;
  output?: unknown;
  error?: string;
  fromPhase?: string;
  toPhase?: string;
}

export type FeedbackType = "like" | "dislike" | "replace" | "rating";

export interface MealFeedback {
  id: string;
  mealId: number;
  mealName?: string;
  feedbackType: FeedbackType;
  rating?: number;
  reason?: string;
  createdAt?: string;
  revokedAt?: string;
  revokedReason?: string;
}

export interface TraceRun {
  traceId: string;
  threadId?: string;
  status: string;
  startedAt?: string;
  durationMs?: number;
  totalTokens?: number;
  totalCost?: number;
  events: TraceEvent[];
}

export interface EvaluationFailure {
  caseId: string;
  input?: string;
  reason: string;
  expected?: unknown;
  actual?: unknown;
}

export interface EvaluationRun {
  runId: string;
  status: string;
  datasetVersion?: string;
  promptVersion?: string;
  promptVersions: Record<string, string>;
  startedAt?: string;
  completedAt?: string;
  totalCases?: number;
  passedCases?: number;
  failedCases?: number;
  metrics: Record<string, number | string>;
  failures: EvaluationFailure[];
}
