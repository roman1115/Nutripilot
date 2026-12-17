import { FormEvent, KeyboardEvent, useEffect, useRef, useState } from "react";
import { Activity, BookmarkCheck, History, Plus } from "lucide-react";
import {
  ApiError,
  cancelRun,
  deleteConversation,
  getChatSnapshot,
  getConversations,
  getExtensionTools,
  getThread,
  getThreadMemory,
  getTrace,
  normalizePlanItem,
  purgeThreadTurns,
  restoreConversation,
  forgetThreadTurns,
  streamChat,
  submitConfirmation,
  subscribeRun,
} from "../../lib/api";
import { asArray, asRecord, firstNumber, firstString } from "../../lib/format";
import type {
  ChatMessage,
  ChatStreamEvent,
  ConnectionState,
  ConversationSummary,
  GroupedExtensionTools,
  PendingConfirmation,
  RunOptions,
  SettingsTab,
  ThreadMemoryState,
  ToolActivity,
} from "../../types";
import { dietGet } from "../diet/api";
import { DietPreview } from "../diet/DietPreview";
import { IntakeEditor } from "../diet/IntakeEditor";
import { ParseIntake } from "../diet/ParseIntake";
import { FoodEditor } from "../diet/PersonalFoodsView";
import type { DietContext, Draft, LabelProposal, PersonalMealOption, Preview } from "../diet/types";
import { ChatComposer } from "./ChatComposer";
import { ChatActivityDrawer, ChatMemoryDrawer } from "./ChatDrawers";
import { ChatHistorySidebar } from "./ChatHistorySidebar";
import { ChatMessageItem } from "./ChatMessageItem";
import { ChatWelcome } from "./ChatWelcome";
import { InlineConfirmationCard } from "./InlineConfirmationCard";
import {
  activitiesFromTrace,
  activityKind,
  eventPayload,
  extractResponseContent,
  getInitialThreadId,
  makeId,
  normalizeCitations,
  normalizeName,
  normalizeRecommendations,
  normalizeStringList,
} from "./chatUtils";
import "./chat.css";

interface ChatViewProps {
  active: boolean;
  connection: ConnectionState;
  developerMode?: boolean;
  onTraceDiscovered: (traceId: string) => void;
  onOpenTrace: (traceId: string) => void;
  onOpenSettings?: (tab?: SettingsTab) => void;
}

export function ChatView({
  active,
  connection,
  developerMode = false,
  onTraceDiscovered,
  onOpenTrace,
  onOpenSettings,
}: ChatViewProps) {
  const [threadId, setThreadId] = useState(getInitialThreadId);
  const [freshThreadId, setFreshThreadId] = useState<string | null>(null);
  useEffect(() => {
    const url = new URL(window.location.href);
    url.searchParams.set("thread", threadId);
    window.history.replaceState({}, "", url);
    sessionStorage.setItem("nutripilot.threadId", threadId);
  }, [threadId]);

  const select = (id: string, options?: { fresh?: boolean }) => {
    const url = new URL(window.location.href);
    url.searchParams.set("thread", id);
    window.history.pushState({}, "", url);
    sessionStorage.setItem("nutripilot.threadId", id);
    setFreshThreadId(options?.fresh ? id : null);
    setThreadId(id);
  };

  useEffect(() => {
    const navigate = () => {
      setFreshThreadId(null);
      setThreadId(getInitialThreadId());
    };
    window.addEventListener("popstate", navigate);
    return () => window.removeEventListener("popstate", navigate);
  }, []);

  return (
    <ChatSession
      key={threadId}
      threadId={threadId}
      skipInitialRestore={freshThreadId === threadId}
      select={select}
      active={active}
      connection={connection}
      developerMode={developerMode}
      onTraceDiscovered={onTraceDiscovered}
      onOpenTrace={onOpenTrace}
      onOpenSettings={onOpenSettings}
    />
  );
}

function ChatSession({
  threadId,
  skipInitialRestore = false,
  select,
  active,
  connection,
  developerMode = false,
  onTraceDiscovered,
  onOpenTrace,
  onOpenSettings,
}: ChatViewProps & {
  threadId: string;
  skipInitialRestore?: boolean;
  select: (id: string, options?: { fresh?: boolean }) => void;
}) {
  const userId = sessionStorage.getItem("nutripilot.userId") || "1";
  const draftKey = `nutripilot.draft.${userId}.${threadId}`;
  const optionsKey = `nutripilot.runOptions.${userId}`;

  const [messages, setMessages] = useState<ChatMessage[]>([]);
  const [activities, setActivities] = useState<ToolActivity[]>([]);
  const [draft, setDraft] = useState(() => sessionStorage.getItem(draftKey) || "");
  const [extensionTools, setExtensionTools] = useState<GroupedExtensionTools | null>(null);
  const [extensionsMenuOpen, setExtensionsMenuOpen] = useState(false);
  const [runOptions, setRunOptions] = useState<RunOptions>(() => {
    try {
      const raw = localStorage.getItem(optionsKey);
      if (raw) {
        const parsed = asRecord(JSON.parse(raw));
        const mode = firstString(parsed.webResearchMode);
        return {
          webResearchMode: mode === "search" || mode === "deep_research" ? mode : "off",
          enabledMcpTools: asArray(parsed.enabledMcpTools).filter(
            (item): item is string => typeof item === "string",
          ),
          enabledSubagents: asArray(parsed.enabledSubagents).filter(
            (item): item is string => typeof item === "string",
          ),
        };
      }
    } catch {
      // Ignore malformed local state and start with safe defaults.
    }
    return { webResearchMode: "off", enabledMcpTools: [], enabledSubagents: [] };
  });

  const [isSending, setIsSending] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [pendingConfirmation, setPendingConfirmation] = useState<PendingConfirmation | null>(null);
  const [confirmationBusy, setConfirmationBusy] = useState(false);
  const [verifiedDietPreview, setVerifiedDietPreview] = useState<string | null>(null);

  const [historyOpen, setHistoryOpen] = useState(() => window.matchMedia("(min-width: 1100px)").matches);
  const [activityOpen, setActivityOpen] = useState(false);
  const [memoryOpen, setMemoryOpen] = useState(false);
  const [threadMemory, setThreadMemory] = useState<ThreadMemoryState | null>(null);
  const [memoryLoading, setMemoryLoading] = useState(false);
  const [memoryBusy, setMemoryBusy] = useState(false);
  const [memoryError, setMemoryError] = useState<string | null>(null);
  const [confirmPurgeTurnId, setConfirmPurgeTurnId] = useState<string | null>(null);

  const [historyQuery, setHistoryQuery] = useState("");
  const [historyMode, setHistoryMode] = useState<"history" | "trash">("history");
  const [historyVersion, setHistoryVersion] = useState(0);
  const historyRequestRef = useRef(0);
  const [conversations, setConversations] = useState<ConversationSummary[]>([]);
  const [historyLoading, setHistoryLoading] = useState(false);
  const [historyError, setHistoryError] = useState<string | null>(null);
  const [historyOffset, setHistoryOffset] = useState(0);
  const [historyMore, setHistoryMore] = useState(false);
  const [deletingThreadId, setDeletingThreadId] = useState<string | null>(null);

  const [restoring, setRestoring] = useState(false);
  const [planWarnings, setPlanWarnings] = useState<string[]>([]);
  const restoredThreadRef = useRef<string | null>(skipInitialRestore ? threadId : null);
  const [activePhase, setActivePhase] = useState("等待请求");
  const abortRef = useRef<AbortController | null>(null);
  const currentRunRef = useRef<string | null>(null);
  const observedRunRef = useRef("");
  const [restoreVersion, setRestoreVersion] = useState(0);
  const mountedRef = useRef(true);
  const requestRef = useRef<{ content: string; id: string } | null>(null);
  const confirmationRequestRef = useRef<string | null>(null);
  const streamStateRef = useRef<{ generationId: string | null; offset: number }>({
    generationId: null,
    offset: 0,
  });
  const messagesContainerRef = useRef<HTMLDivElement | null>(null);
  const stickToBottomRef = useRef(true);
  const messagesEndRef = useRef<HTMLDivElement | null>(null);

  // Lazy quick intake state inside chat
  const [quickIntakeBusy, setQuickIntakeBusy] = useState(false);
  const [quickContext, setQuickContext] = useState<DietContext | null>(null);
  const [quickParserOpen, setQuickParserOpen] = useState(false);
  const [quickDraftEditor, setQuickDraftEditor] = useState<Draft | null>(null);
  const [quickLabelProposal, setQuickLabelProposal] = useState<LabelProposal | null>(null);
  const [quickPreview, setQuickPreview] = useState<Draft | Preview | null>(null);
  const [quickIntakeNotice, setQuickIntakeNotice] = useState<string | null>(null);

  useEffect(() => {
    if (draft) sessionStorage.setItem(draftKey, draft);
    else sessionStorage.removeItem(draftKey);
  }, [draft, draftKey]);

  useEffect(() => {
    try {
      localStorage.setItem(optionsKey, JSON.stringify(runOptions));
    } catch {
      // Ignore storage quota errors in restricted contexts.
    }
  }, [optionsKey, runOptions]);

  useEffect(() => {
    if (!active || connection !== "online") return;
    let cancelled = false;
    void getExtensionTools()
      .then((tools) => {
        if (cancelled) return;
        setExtensionTools(tools);
        const validMcp = new Set(
          tools.externalMcp.flatMap((group) => group.tools.map((tool) => tool.fullName)),
        );
        const validSubagents = new Set(
          tools.subagents
            .filter((agent) => agent.enabled && !agent.deletedAt)
            .map((agent) => agent.name),
        );
        setRunOptions((prev) => ({
          webResearchMode: tools.webResearch.enabled ? prev.webResearchMode : "off",
          enabledMcpTools: prev.enabledMcpTools.filter((name) => validMcp.has(name)),
          enabledSubagents: prev.enabledSubagents.filter((name) => validSubagents.has(name)),
        }));
      })
      .catch(() => {
        // Keep chat usable if extensions discovery fails temporarily.
      });
    return () => {
      cancelled = true;
    };
  }, [active, connection]);

  useEffect(() => {
    const desktop = window.matchMedia("(min-width: 1100px)");
    const updateHistory = (event: MediaQueryListEvent) => setHistoryOpen(event.matches);
    desktop.addEventListener("change", updateHistory);
    return () => desktop.removeEventListener("change", updateHistory);
  }, []);

  useEffect(() => {
    if (pendingConfirmation) {
      setMemoryOpen(false);
      if (stickToBottomRef.current) {
        messagesEndRef.current?.scrollIntoView({ behavior: "smooth", block: "end" });
      }
    }
  }, [pendingConfirmation]);

  useEffect(() => {
    if (!developerMode) {
      setActivityOpen(false);
    }
  }, [developerMode]);

  useEffect(() => {
    if (!active || (!activityOpen && !memoryOpen)) return;
    const close = (event: globalThis.KeyboardEvent) => {
      if (event.key === "Escape") {
        setActivityOpen(false);
        setMemoryOpen(false);
      }
    };
    window.addEventListener("keydown", close);
    return () => window.removeEventListener("keydown", close);
  }, [active, activityOpen, memoryOpen]);

  const loadThreadMemoryState = async () => {
    if (connection !== "online") return;
    setMemoryLoading(true);
    setMemoryError(null);
    try {
      setThreadMemory(await getThreadMemory(threadId));
    } catch (caught) {
      if (caught instanceof ApiError && caught.status === 404) {
        setThreadMemory({
          threadId,
          memoryEpoch: 1,
          rebuildRequired: false,
          summary: { entries: [] },
          forgottenTurnIds: [],
          forgottenMessageIds: [],
          turns: [],
        });
      } else {
        setMemoryError(caught instanceof Error ? caught.message : "无法读取会话记忆");
      }
    } finally {
      setMemoryLoading(false);
    }
  };

  useEffect(() => {
    if (active && memoryOpen && connection === "online") {
      void loadThreadMemoryState();
    }
  }, [active, memoryOpen, connection, threadId, isSending]);

  const handleForgetTurns = async (input: { turnIds?: string[]; resetSummary?: boolean }) => {
    if (memoryBusy || isSending || confirmationBusy) return;
    setMemoryBusy(true);
    setMemoryError(null);
    try {
      const updated = await forgetThreadTurns(threadId, input);
      setThreadMemory(updated);
    } catch (caught) {
      setMemoryError(caught instanceof Error ? caught.message : "逻辑遗忘失败");
    } finally {
      setMemoryBusy(false);
    }
  };

  const handlePurgeTurn = async (turnId: string) => {
    if (memoryBusy || isSending || confirmationBusy) return;
    setMemoryBusy(true);
    setMemoryError(null);
    try {
      const updated = await purgeThreadTurns(threadId, {
        turnIds: [turnId],
        reason: "用户在会话记忆面板手动彻底擦除",
      });
      setThreadMemory(updated);
      setConfirmPurgeTurnId(null);
      restoredThreadRef.current = null;
      setRestoreVersion((current) => current + 1);
    } catch (caught) {
      setMemoryError(caught instanceof Error ? caught.message : "彻底擦除失败");
    } finally {
      setMemoryBusy(false);
    }
  };

  useEffect(() => {
    if (active && stickToBottomRef.current) {
      messagesEndRef.current?.scrollIntoView({
        behavior: isSending ? "auto" : "smooth",
        block: "end",
      });
    }
  }, [active, isSending, messages]);

  const handleMessagesScroll = () => {
    const container = messagesContainerRef.current;
    if (!container) return;
    stickToBottomRef.current =
      container.scrollHeight - container.scrollTop - container.clientHeight < 80;
  };

  useEffect(() => {
    mountedRef.current = true;
    return () => {
      mountedRef.current = false;
      abortRef.current?.abort();
    };
  }, []);

  useEffect(() => {
    if (!active || connection !== "online" || isSending || restoredThreadRef.current === threadId) {
      return;
    }
    let cancelled = false;
    let finished = false;
    restoredThreadRef.current = threadId;
    setRestoring(true);
    void getChatSnapshot(threadId)
      .then(async (result) => {
        if (cancelled) return;
        const history = asArray(result.messages).map(asRecord);
        setError(null);
        const finalResponse = asRecord(result.final_response);
        const pendingAction = asRecord(result.pending_action);
        const traceId = firstString(result.trace_id);
        const content = extractResponseContent(result);
        const restored: ChatMessage[] = [];
        for (const item of history) {
          const response = asRecord(item.response);
          const role = item.role === "user" || item.role === "system" ? item.role : "assistant";
          restored.push({
            id: String(item.id),
            role,
            content: String(item.content),
            createdAt: String(item.created_at),
            traceId: firstString(item.trace_id),
            recommendations: normalizeRecommendations(response.recommendations),
            personalMealOptions: asArray(response.personal_meal_options) as PersonalMealOption[],
            citations: normalizeCitations(response.citations),
            warnings: normalizeStringList(response.warnings),
            suggestedActions: normalizeStringList(response.suggested_actions),
          });
        }
        if (!history.length && (content || result.requires_confirmation === true)) {
          restored.push({
            id: makeId("restored"),
            role: "assistant",
            content: content || "已恢复上次会话中等待确认的操作，请在下方确认卡片中核对后继续。",
            createdAt: new Date().toISOString(),
            recommendations: normalizeRecommendations(finalResponse.recommendations),
            personalMealOptions: asArray(finalResponse.personal_meal_options) as PersonalMealOption[],
            citations: normalizeCitations(finalResponse.citations),
            warnings: normalizeStringList(finalResponse.warnings),
            suggestedActions:
              result.requires_confirmation === true
                ? []
                : normalizeStringList(finalResponse.suggested_actions),
            traceId,
          });
        }
        const run = asRecord(result.run);
        observedRunRef.current = `${String(run.id || "")}:${String(run.status || "")}`;
        const running = ["queued", "running", "cancelling"].includes(String(run.status));
        const assistantId = `${String(run.turn_id)}:${run.kind === "confirmation" ? "confirmation" : "response"}`;
        if (running && !restored.some((item) => item.id === assistantId)) {
          restored.push({
            id: assistantId,
            role: "assistant",
            content: "",
            isStreaming: true,
            createdAt: new Date().toISOString(),
          });
        }
        setMessages(restored);
        if (running) {
          currentRunRef.current = String(run.id);
          setPendingConfirmation(null);
          setIsSending(true);
          setActivePhase(run.status === "queued" ? "排队中" : "正在恢复回答");
          const controller = new AbortController();
          abortRef.current = controller;
          void followRun(String(run.id), assistantId, controller);
        }
        setPlanWarnings(normalizeStringList(asRecord(result.plan_quality).warnings));
        if (!running && result.requires_confirmation === true && Object.keys(pendingAction).length) {
          setPendingConfirmation({
            id: firstString(pendingAction.id),
            title: firstString(pendingAction.title) || "确认数据写入",
            description:
              firstString(pendingAction.description) ||
              "准备执行一项会修改数据的操作，请核对后确认。",
            operation: firstString(pendingAction.operation),
            payload: asRecord(pendingAction.payload),
            mealPreview: asArray(pendingAction.meal_preview).map(normalizePlanItem),
            idempotencyKey:
              firstString(pendingAction.idempotency_key, pendingAction.id) || crypto.randomUUID(),
          });
          setActivePhase("等待你的确认");
        } else if (!running && restored.length) {
          setActivePhase("已恢复上次会话");
        }
        if (traceId) {
          onTraceDiscovered(traceId);
          try {
            const trace = await getTrace(traceId);
            if (!cancelled) setActivities(activitiesFromTrace(trace));
          } catch {
            // Restored business state remains usable when Trace storage is unavailable.
          }
        }
      })
      .catch((caught) => {
        if (!(caught instanceof ApiError && caught.status === 404) && !cancelled) {
          restoredThreadRef.current = null;
          setError(caught instanceof Error ? caught.message : "无法恢复上次会话");
        }
      })
      .finally(() => {
        finished = true;
        if (!cancelled) setRestoring(false);
      });
    return () => {
      cancelled = true;
      if (!finished) restoredThreadRef.current = null;
    };
  }, [active, connection, onTraceDiscovered, threadId, restoreVersion]);

  useEffect(() => {
    if (!active || connection !== "online" || isSending || confirmationBusy) return;
    let cancelled = false;
    const refresh = async () => {
      try {
        const result = await getThread(threadId);
        if (cancelled || abortRef.current) return;
        const run = asRecord(result.run);
        const version = `${String(run.id || "")}:${String(run.status || "")}`;
        if (version !== observedRunRef.current) {
          observedRunRef.current = version;
          restoredThreadRef.current = null;
          setRestoreVersion((current) => current + 1);
        }
      } catch {
        // Polling resumes after reconnect; the existing conversation remains visible.
      }
    };
    const timer = window.setInterval(() => void refresh(), 5000);
    window.addEventListener("focus", refresh);
    return () => {
      cancelled = true;
      window.clearInterval(timer);
      window.removeEventListener("focus", refresh);
    };
  }, [active, connection, isSending, confirmationBusy, threadId]);

  useEffect(() => {
    if (!active || !historyOpen || connection !== "online") return;
    historyRequestRef.current += 1;
    let cancelled = false;
    setHistoryLoading(true);
    setHistoryError(null);
    const load = () => {
      void getConversations(historyQuery.trim(), 0, historyMode === "trash")
        .then((items) => {
          if (cancelled) return;
          setConversations(items);
          setHistoryOffset(items.length);
          setHistoryMore(items.length === 30);
        })
        .catch((caught) => {
          if (!cancelled) setHistoryError(caught instanceof Error ? caught.message : "历史会话读取失败");
        })
        .finally(() => {
          if (!cancelled) setHistoryLoading(false);
        });
    };
    const timer = window.setTimeout(load, 250);
    const polling = window.setInterval(load, 5000);
    return () => {
      cancelled = true;
      historyRequestRef.current += 1;
      window.clearTimeout(timer);
      window.clearInterval(polling);
    };
  }, [active, connection, historyOpen, historyQuery, historyMode, historyVersion, isSending]);

  const loadMoreHistory = async () => {
    const version = historyRequestRef.current;
    setHistoryLoading(true);
    try {
      const items = await getConversations(historyQuery.trim(), historyOffset, historyMode === "trash");
      if (version !== historyRequestRef.current) return;
      setConversations((current) => [...current, ...items]);
      setHistoryOffset((current) => current + items.length);
      setHistoryMore(items.length === 30);
    } catch (caught) {
      if (version === historyRequestRef.current) {
        setHistoryError(caught instanceof Error ? caught.message : "历史会话读取失败");
      }
    } finally {
      if (version === historyRequestRef.current) setHistoryLoading(false);
    }
  };

  const updateAssistant = (assistantId: string, update: (message: ChatMessage) => ChatMessage) => {
    setMessages((current) =>
      current.map((message) => (message.id === assistantId ? update(message) : message)),
    );
  };

  const upsertActivity = (next: ToolActivity) => {
    setActivities((current) => {
      const existingIndex = current.findIndex(
        (item) => item.id === next.id || (item.name === next.name && item.status === "running"),
      );
      if (existingIndex < 0) return [...current, next].slice(-16);
      const copy = [...current];
      copy[existingIndex] = { ...copy[existingIndex], ...next };
      return copy;
    });
  };

  const ingestEvent = (event: ChatStreamEvent, assistantId: string) => {
    if (!mountedRef.current) return;
    const source = eventPayload(event);
    const type = event.type.toLowerCase().replace(/[\s-]+/g, "_");
    const metadata = asRecord(source.metadata ?? source.meta);
    if (type === "accepted") {
      currentRunRef.current = String(source.id);
      observedRunRef.current = `${String(source.id)}:${String(source.status)}`;
      streamStateRef.current = { generationId: null, offset: 0 };
      setActivePhase(source.status === "queued" ? "排队中" : "正在思考");
    }
    const traceId = firstString(source.trace_id, metadata.trace_id);
    if (traceId) {
      onTraceDiscovered(traceId);
      updateAssistant(assistantId, (message) => ({ ...message, traceId }));
    }
    const returnedThreadId = firstString(source.thread_id, metadata.thread_id);
    if (returnedThreadId && returnedThreadId !== threadId) return;
    if (type === "connection") setActivePhase("连接中断，正在重连");
    if (source.phase === "QUEUED") setActivePhase("排队中");

    if (type === "stream_reset") {
      const generationId = firstString(source.generation_id) ?? null;
      streamStateRef.current = { generationId, offset: 0 };
      const reason = firstString(source.reason);
      setActivePhase(
        reason === "revision"
          ? "正在核对并优化回答"
          : reason === "recovery"
            ? "正在恢复回答"
            : "正在重新整理回答",
      );
      updateAssistant(assistantId, (message) => ({
        ...message,
        content: "",
        isStreaming: true,
      }));
      return;
    }

    const isFinal =
      ["final", "response", "completed", "complete", "done", "final_response"].includes(type) ||
      Boolean(source.final_response);
    const isDelta =
      !isFinal &&
      (type === "delta" || type === "token" || type.includes("delta") || type.includes("token"));
    if (isDelta) {
      const rawDelta =
        typeof source.delta === "string"
          ? source.delta
          : typeof source.token === "string"
            ? source.token
            : "";
      if (!rawDelta) return;
      const generationId = firstString(source.generation_id) ?? null;
      const eventOffset =
        typeof source.offset === "number" && Number.isFinite(source.offset) ? source.offset : null;
      let resetRequired = false;
      if (
        generationId &&
        streamStateRef.current.generationId &&
        generationId !== streamStateRef.current.generationId
      ) {
        streamStateRef.current = { generationId, offset: 0 };
        resetRequired = true;
      } else if (generationId && !streamStateRef.current.generationId) {
        streamStateRef.current.generationId = generationId;
      }
      let appendText = rawDelta;
      if (eventOffset !== null) {
        const currentOffset = streamStateRef.current.offset;
        if (eventOffset + rawDelta.length <= currentOffset) {
          return;
        }
        if (eventOffset < currentOffset) {
          appendText = rawDelta.slice(currentOffset - eventOffset);
        }
        streamStateRef.current.offset = eventOffset + rawDelta.length;
      } else {
        streamStateRef.current.offset += rawDelta.length;
      }
      if (!appendText && !resetRequired) return;
      setActivePhase("正在回复");
      updateAssistant(assistantId, (message) => ({
        ...message,
        content: resetRequired ? appendText : `${message.content}${appendText}`,
        isStreaming: true,
      }));
      return;
    }

    const component = firstString(
      source.tool_name,
      source.subagent,
      source.agent,
      source.node,
      source.component,
      source.phase,
      source.name,
    );
    const isEnd =
      type.includes("end") ||
      type.includes("result") ||
      type.includes("complete") ||
      type.includes("finish") ||
      source.status === "completed" ||
      source.status === "success";
    const isStart =
      (type.includes("start") || type.includes("running") || type === "progress") && !isEnd;
    const isFailure =
      type.includes("error") ||
      type.includes("fail") ||
      source.status === "error" ||
      source.status === "failed";
    const isActivity =
      Boolean(component) &&
      (type.includes("tool") ||
        type.includes("agent") ||
        type.includes("node") ||
        type.includes("guard") ||
        type === "progress");

    if (type === "status" && component) {
      setActivePhase(normalizeName(component));
      upsertActivity({
        id: `status-${component}`,
        name: component,
        label: normalizeName(component),
        status: "running",
        kind: "system",
      });
    }

    if (isActivity && component) {
      const name = component;
      const status: ToolActivity["status"] = isFailure
        ? "error"
        : isEnd
          ? "success"
          : isStart
            ? "running"
            : "waiting";
      const label = normalizeName(name);
      setActivePhase(status === "running" ? label : status === "error" ? `${label}异常` : label);
      upsertActivity({
        id: firstString(source.event_id, source.call_id, source.tool_call_id) || `${name}-${status}`,
        name,
        label,
        status,
        detail: firstString(source.detail, source.message, source.error_message),
        durationMs: firstNumber(source.duration_ms, source.latency_ms),
        kind: activityKind(name),
      });
    }

    const content = extractResponseContent(source);
    if ((isFinal || type === "message") && (content !== undefined || isFinal)) {
      updateAssistant(assistantId, (message) => ({
        ...message,
        content: content !== undefined ? content : message.content,
        isStreaming: !isFinal,
      }));
    }

    const finalResponse = asRecord(source.final_response);
    if (source.plan_quality) {
      setPlanWarnings(normalizeStringList(asRecord(source.plan_quality).warnings));
    }
    const recommendations = normalizeRecommendations(
      source.recommendations ?? source.meals ?? finalResponse.recommendations ?? finalResponse.meals,
    );
    const citations = normalizeCitations(
      source.citations ?? source.sources ?? finalResponse.citations ?? finalResponse.sources,
    );
    const warnings = normalizeStringList(source.warnings ?? finalResponse.warnings);
    const personalMealOptions = asArray(
      source.personal_meal_options ?? finalResponse.personal_meal_options,
    ) as PersonalMealOption[];
    const suggestedActions =
      source.requires_confirmation === true
        ? []
        : normalizeStringList(source.suggested_actions ?? finalResponse.suggested_actions);
    if (
      recommendations.length ||
      personalMealOptions.length ||
      citations.length ||
      warnings.length ||
      suggestedActions.length
    ) {
      updateAssistant(assistantId, (message) => ({
        ...message,
        recommendations: recommendations.length ? recommendations : message.recommendations,
        personalMealOptions: personalMealOptions.length
          ? personalMealOptions
          : message.personalMealOptions,
        citations: citations.length ? citations : message.citations,
        warnings: warnings.length ? warnings : message.warnings,
        suggestedActions: suggestedActions.length ? suggestedActions : message.suggestedActions,
      }));
    }

    if (
      type.includes("confirmation") ||
      type === "interrupt" ||
      source.requires_confirmation === true
    ) {
      const confirmation = asRecord(source.confirmation ?? source.pending_action ?? source.action);
      setPendingConfirmation({
        id: firstString(source.confirmation_id, confirmation.id),
        title: firstString(confirmation.title, source.title) || "确认写入操作",
        description:
          firstString(confirmation.description, source.description, source.message) ||
          "准备执行一项会修改数据的操作，请核对后确认。",
        operation: firstString(confirmation.operation, source.operation, source.tool_name),
        payload: asRecord(confirmation.payload ?? source.arguments ?? source.payload),
        mealPreview: asArray(confirmation.meal_preview).map(normalizePlanItem),
        idempotencyKey:
          firstString(source.idempotency_key, confirmation.idempotency_key) || crypto.randomUUID(),
      });
      setActivePhase("等待你的确认");
    }

    if (isFailure && !isActivity) {
      setError(
        firstString(source.message, source.detail, source.error, source.error_message) || "处理失败，请重试",
      );
    }
    if (isFinal || type === "done") {
      if (source.run_status && currentRunRef.current) {
        observedRunRef.current = `${currentRunRef.current}:${String(source.run_status)}`;
      }
      setActivePhase(
        source.requires_confirmation === true
          ? "等待你的确认"
          : source.run_status === "cancelled"
            ? "已停止"
            : source.run_status === "failed"
              ? "执行失败"
              : "本轮已完成",
      );
    }
  };

  const followRun = async (runId: string, assistantId: string, controller: AbortController) => {
    streamStateRef.current = { generationId: null, offset: 0 };
    try {
      await subscribeRun(runId, (event) => ingestEvent(event, assistantId), controller.signal);
      if (!mountedRef.current) return;
      updateAssistant(assistantId, (message) => ({ ...message, isStreaming: false }));
    } catch (caught) {
      if (!controller.signal.aborted && mountedRef.current) {
        setError(caught instanceof Error ? caught.message : "无法恢复任务连接");
      }
    } finally {
      if (mountedRef.current && abortRef.current === controller) {
        setIsSending(false);
        abortRef.current = null;
      }
    }
  };

  const sendMessage = async (content: string) => {
    const trimmed = content.trim();
    if (!trimmed || isSending || restoring || confirmationBusy) return;
    restoredThreadRef.current = threadId;
    if (!requestRef.current || requestRef.current.content !== trimmed) {
      requestRef.current = { content: trimmed, id: crypto.randomUUID() };
    }
    const userMessage: ChatMessage = {
      id: makeId("user"),
      role: "user",
      content: trimmed,
      createdAt: new Date().toISOString(),
    };
    const assistantId = makeId("assistant");
    const assistantMessage: ChatMessage = {
      id: assistantId,
      role: "assistant",
      content: "",
      createdAt: new Date().toISOString(),
      isStreaming: true,
    };
    setMessages((current) => [...current, userMessage, assistantMessage]);
    setDraft("");
    setActivities([]);
    setError(null);
    setPendingConfirmation(null);
    setPlanWarnings([]);
    setIsSending(true);
    currentRunRef.current = null;
    streamStateRef.current = { generationId: null, offset: 0 };
    stickToBottomRef.current = true;
    setActivePhase("正在理解你的需求");
    abortRef.current = new AbortController();
    let confirmationRequested = false;
    let completedTraceId: string | undefined;

    try {
      setExtensionsMenuOpen(false);
      await streamChat(
        { threadId, message: trimmed, requestId: requestRef.current.id, runOptions },
        (event) => {
          if (!mountedRef.current) return;
          const type = event.type.toLowerCase();
          const payload = eventPayload(event);
          const metadata = asRecord(payload.metadata ?? payload.meta);
          completedTraceId = firstString(payload.trace_id, metadata.trace_id) || completedTraceId;
          if (type.includes("confirmation") || type === "interrupt" || payload.requires_confirmation === true) {
            confirmationRequested = true;
          }
          ingestEvent(event, assistantId);
        },
        abortRef.current.signal,
      );
      if (!mountedRef.current) return;
      requestRef.current = null;
      updateAssistant(assistantId, (message) => ({
        ...message,
        content:
          message.content ||
          (confirmationRequested
            ? "我已经准备好待执行的操作，请在下方确认卡片中核对并确认。"
            : "请求已经结束，但服务没有返回可展示的文本。"),
        isStreaming: false,
      }));
      if (completedTraceId) {
        try {
          const trace = await getTrace(completedTraceId);
          const tracedActivities = activitiesFromTrace(trace);
          if (tracedActivities.length) setActivities(tracedActivities);
        } catch {
          // The conversation result remains usable when observability storage is unavailable.
        }
      }
      setActivePhase((phase) =>
        confirmationRequested || phase === "等待你的确认"
          ? "等待你的确认"
          : ["已停止", "执行失败"].includes(phase)
            ? phase
            : "本轮已完成",
      );
    } catch (caught) {
      if (!mountedRef.current) return;
      if (caught instanceof DOMException && caught.name === "AbortError") {
        updateAssistant(assistantId, (message) => ({
          ...message,
          content: message.content || "已停止本轮请求。",
          isStreaming: false,
        }));
        setActivePhase("已停止");
      } else {
        const message =
          caught instanceof ApiError || caught instanceof Error ? caught.message : "对话请求失败";
        setError(message);
        updateAssistant(assistantId, (current) => ({
          ...current,
          content: current.content || "本轮未能获得结果，请检查服务后重试。",
          isStreaming: false,
        }));
        setActivePhase("请求失败");
        restoredThreadRef.current = null;
        setRestoreVersion((current) => current + 1);
      }
    } finally {
      if (mountedRef.current) {
        setIsSending(false);
        abortRef.current = null;
      }
    }
  };

  const handleSubmit = (event: FormEvent) => {
    event.preventDefault();
    void sendMessage(draft);
  };

  const handleComposerKey = (event: KeyboardEvent<HTMLTextAreaElement>) => {
    if (event.key === "Enter" && !event.shiftKey) {
      event.preventDefault();
      void sendMessage(draft);
    }
  };

  const handleConfirmation = async (approved: boolean) => {
    if (!pendingConfirmation?.id || isSending || confirmationBusy) return;
    setConfirmationBusy(true);
    setError(null);
    try {
      confirmationRequestRef.current ||= crypto.randomUUID();
      const run = await submitConfirmation(
        threadId,
        approved,
        pendingConfirmation.id,
        confirmationRequestRef.current,
        pendingConfirmation.payload,
      );
      if (!mountedRef.current) return;
      confirmationRequestRef.current = null;
      currentRunRef.current = String(run.id);
      observedRunRef.current = `${String(run.id)}:${String(run.status)}`;
      setMessages((current) => [
        ...current,
        {
          id: makeId("system"),
          role: "system",
          content: approved ? "已确认操作，正在继续执行。" : "已取消本次写入操作。",
          createdAt: new Date().toISOString(),
        },
      ]);
      const assistantId = `${String(run.turn_id)}:confirmation`;
      setMessages((current) => [
        ...current,
        {
          id: assistantId,
          role: "assistant",
          content: "",
          isStreaming: true,
          createdAt: new Date().toISOString(),
        },
      ]);
      setPendingConfirmation(null);
      setIsSending(true);
      const controller = new AbortController();
      abortRef.current = controller;
      await followRun(String(run.id), assistantId, controller);
      if (mountedRef.current) setActivityOpen(false);
    } catch (caught) {
      setError(caught instanceof Error ? caught.message : "确认请求失败");
    } finally {
      setConfirmationBusy(false);
    }
  };

  const stopGeneration = async () => {
    try {
      if (!currentRunRef.current) return;
      await cancelRun(currentRunRef.current);
      setActivePhase("正在停止");
    } catch (caught) {
      setError(caught instanceof Error ? caught.message : "无法停止服务端请求，请重试");
    }
  };

  const startNewThread = () => {
    select(crypto.randomUUID(), { fresh: true });
    if (!window.matchMedia("(min-width: 1100px)").matches) setHistoryOpen(false);
  };

  const selectThread = (id: string) => {
    select(id);
    if (!window.matchMedia("(min-width: 1100px)").matches) setHistoryOpen(false);
  };

  const deleteThread = async (item: ConversationSummary) => {
    if (deletingThreadId || ["queued", "running", "cancelling"].includes(item.runStatus || "")) return;
    setDeletingThreadId(item.threadId);
    setHistoryError(null);
    try {
      await deleteConversation(item.threadId);
      if (!mountedRef.current) return;
      setConversations((current) =>
        current.filter((conversation) => conversation.threadId !== item.threadId),
      );
      setHistoryVersion((current) => current + 1);
      if (item.threadId === threadId) startNewThread();
    } catch (caught) {
      setHistoryError(caught instanceof Error ? caught.message : "删除会话失败");
    } finally {
      setDeletingThreadId(null);
    }
  };

  const restoreThread = async (item: ConversationSummary) => {
    if (deletingThreadId) return;
    setDeletingThreadId(item.threadId);
    setHistoryError(null);
    try {
      await restoreConversation(item.threadId);
      if (!mountedRef.current) return;
      setConversations([]);
      setHistoryQuery("");
      setHistoryMode("history");
      setHistoryVersion((current) => current + 1);
      if (item.threadId === threadId) {
        restoredThreadRef.current = null;
        setRestoreVersion((current) => current + 1);
      } else {
        selectThread(item.threadId);
      }
    } catch (caught) {
      setHistoryError(caught instanceof Error ? caught.message : "恢复会话失败");
    } finally {
      setDeletingThreadId(null);
    }
  };

  const retryLast = () => {
    const lastUserMessage = [...messages].reverse().find((message) => message.role === "user");
    if (lastUserMessage) void sendMessage(lastUserMessage.content);
  };

  const openQuickIntake = async () => {
    if (connection !== "online" || quickIntakeBusy) return;
    setQuickIntakeBusy(true);
    setError(null);
    try {
      const ctx = quickContext || (await dietGet<DietContext>("/context"));
      if (!mountedRef.current) return;
      setQuickContext(ctx);
      setQuickParserOpen(true);
    } catch (caught) {
      setError(caught instanceof Error ? caught.message : "无法读取饮食记录上下文");
    } finally {
      if (mountedRef.current) setQuickIntakeBusy(false);
    }
  };

  const quickSendDisabled =
    connection !== "online" || isSending || restoring || confirmationBusy;

  return (
    <div
      className={`chat-layout${historyOpen ? " has-history" : ""}`}
      data-thread-id={threadId}
      hidden={!active}
    >
      <ChatHistorySidebar
        open={historyOpen}
        threadId={threadId}
        historyMode={historyMode}
        historyQuery={historyQuery}
        conversations={conversations}
        historyLoading={historyLoading}
        historyError={historyError}
        historyMore={historyMore}
        deletingThreadId={deletingThreadId}
        onClose={() => setHistoryOpen(false)}
        onChangeMode={(mode) => {
          setConversations([]);
          setHistoryMore(false);
          setHistoryQuery("");
          setHistoryMode(mode);
        }}
        onQueryChange={setHistoryQuery}
        onNewThread={startNewThread}
        onSelectThread={selectThread}
        onDeleteThread={(item) => void deleteThread(item)}
        onRestoreThread={(item) => void restoreThread(item)}
        onLoadMore={() => void loadMoreHistory()}
      />

      <section className="chat-surface" aria-label="饮食对话">
        <div className="chat-toolbar">
          <div className="chat-toolbar-title">
            <button
              className="icon-button"
              type="button"
              title="历史会话"
              aria-label="历史会话"
              aria-expanded={historyOpen}
              onClick={() => setHistoryOpen((open) => !open)}
            >
              <History size={18} />
            </button>
            <strong title={threadId}>
              {messages.find((message) => message.role === "user")?.content || "新的饮食对话"}
            </strong>
          </div>
          <div className="chat-toolbar-actions">
            <button
              className={`toolbar-pill-button${memoryOpen ? " is-selected" : ""}`}
              type="button"
              title="会话记忆"
              aria-label="会话记忆"
              aria-expanded={memoryOpen}
              aria-controls="chat-memory"
              onClick={() => {
                setActivityOpen(false);
                setMemoryOpen((open) => !open);
              }}
            >
              <BookmarkCheck size={16} aria-hidden="true" />
              <span className="toolbar-btn-label">会话记忆</span>
            </button>
            {developerMode ? (
              <button
                className={`toolbar-pill-button${activityOpen ? " is-selected" : ""}`}
                type="button"
                title="执行过程"
                aria-label="执行过程"
                aria-expanded={activityOpen}
                aria-controls="chat-activity"
                onClick={() => {
                  setMemoryOpen(false);
                  setActivityOpen((open) => !open);
                }}
              >
                <Activity size={16} aria-hidden="true" />
                <span className="toolbar-btn-label">执行过程</span>
                {pendingConfirmation ? <span className="pending-dot" /> : null}
              </button>
            ) : null}
            {!historyOpen ? (
              <button
                className="button button-secondary button-compact"
                type="button"
                onClick={startNewThread}
              >
                <Plus size={16} />
                新对话
              </button>
            ) : null}
          </div>
        </div>

        <div
          className="messages"
          aria-live="polite"
          ref={messagesContainerRef}
          onScroll={handleMessagesScroll}
        >
          {restoring ? (
            <p className="history-loading" role="status">
              正在恢复会话…
            </p>
          ) : null}

          {messages.length === 0 ? (
            <ChatWelcome
              disabled={quickSendDisabled}
              onSendPrompt={(prompt) => void sendMessage(prompt)}
              onFillPrompt={setDraft}
            />
          ) : (
            messages.map((message, index) => (
              <ChatMessageItem
                key={message.id}
                message={message}
                isLast={index === messages.length - 1}
                threadId={threadId}
                activePhase={activePhase}
                developerMode={developerMode}
                interactionsDisabled={quickSendDisabled}
                quickSendDisabled={quickSendDisabled}
                onQuickSend={(prompt) => void sendMessage(prompt)}
                onFillDraft={setDraft}
                onOpenTrace={onOpenTrace}
              />
            ))
          )}
          <div ref={messagesEndRef} />
        </div>

        <div className="chat-dock">
          {pendingConfirmation ? (
            <InlineConfirmationCard
              pendingConfirmation={pendingConfirmation}
              confirmationBusy={confirmationBusy}
              isSending={isSending}
              verifiedDietPreview={verifiedDietPreview}
              onVerifiedDietPreview={setVerifiedDietPreview}
              onConfirm={(approved) => void handleConfirmation(approved)}
              onReplacePlan={() => void sendMessage("换一批菜品，重新制定餐单")}
            />
          ) : null}

          <ChatComposer
            draft={draft}
            onDraftChange={setDraft}
            onSubmit={handleSubmit}
            onComposerKey={handleComposerKey}
            onStop={() => void stopGeneration()}
            onRetry={retryLast}
            onOpenQuickIntake={() => void openQuickIntake()}
            isSending={isSending}
            canRetry={messages.some((message) => message.role === "user")}
            currentRunActive={Boolean(currentRunRef.current)}
            connection={connection}
            restoring={restoring}
            confirmationBusy={confirmationBusy}
            quickIntakeBusy={quickIntakeBusy}
            quickIntakeNotice={quickIntakeNotice}
            onDismissQuickIntakeNotice={() => setQuickIntakeNotice(null)}
            error={error}
            extensionTools={extensionTools}
            extensionsMenuOpen={extensionsMenuOpen}
            onToggleExtensionsMenu={() => setExtensionsMenuOpen((open) => !open)}
            onCloseExtensionsMenu={() => setExtensionsMenuOpen(false)}
            runOptions={runOptions}
            onRunOptionsChange={setRunOptions}
            onOpenExtensionsSettings={() => onOpenSettings?.("extensions")}
          />
        </div>
      </section>

      {developerMode ? (
        <ChatActivityDrawer
          open={activityOpen}
          isSending={isSending}
          activePhase={activePhase}
          planWarnings={planWarnings}
          activities={activities}
          onClose={() => setActivityOpen(false)}
        />
      ) : null}

      <ChatMemoryDrawer
        open={memoryOpen}
        connection={connection}
        threadMemory={threadMemory}
        memoryLoading={memoryLoading}
        memoryBusy={memoryBusy}
        memoryError={memoryError}
        isSending={isSending}
        confirmationBusy={confirmationBusy}
        confirmPurgeTurnId={confirmPurgeTurnId}
        onSetConfirmPurgeTurnId={setConfirmPurgeTurnId}
        onRefresh={() => void loadThreadMemoryState()}
        onForgetTurns={(input) => void handleForgetTurns(input)}
        onPurgeTurn={(turnId) => void handlePurgeTurn(turnId)}
        onClose={() => setMemoryOpen(false)}
      />

      {quickParserOpen && quickContext ? (
        <ParseIntake
          imageEnabled={Boolean(quickContext.capabilities.image)}
          onClose={() => setQuickParserOpen(false)}
          onDraft={(parsedDraft) => {
            setQuickParserOpen(false);
            setQuickDraftEditor(parsedDraft);
          }}
        />
      ) : null}

      {quickDraftEditor && quickContext ? (
        <IntakeEditor
          date={quickContext.anchor.anchor_local_date}
          initial={quickDraftEditor}
          onClose={() => setQuickDraftEditor(null)}
          onPreview={(preview) => {
            setQuickDraftEditor(null);
            setQuickPreview(preview);
          }}
          onLabel={(draftItem) => {
            void dietGet<LabelProposal>(`/drafts/${draftItem.id}/label`)
              .then((label) => {
                setQuickDraftEditor(null);
                setQuickLabelProposal(label);
              })
              .catch((caught) => setError(String(caught)));
          }}
          onSplit={() => {
            setQuickDraftEditor(null);
            setQuickIntakeNotice("已拆分到饮食草稿箱，请前往核对每餐。");
          }}
        />
      ) : null}

      {quickLabelProposal ? (
        <FoodEditor
          label={quickLabelProposal}
          onClose={() => setQuickLabelProposal(null)}
          onPreview={(preview) => {
            setQuickLabelProposal(null);
            setQuickPreview(preview);
          }}
        />
      ) : null}

      {quickPreview ? (
        <DietPreview
          value={quickPreview}
          onClose={() => setQuickPreview(null)}
          onSaved={() => {
            setQuickPreview(null);
            setQuickIntakeNotice("饮食记录已保存。");
          }}
        />
      ) : null}
    </div>
  );
}
