import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import {
  Activity,
  BookOpen,
  CalendarDays,
  ChevronDown,
  FlaskConical,
  LockKeyhole,
  MessageSquareText,
  RefreshCw,
  Salad,
  Settings,
  UserRound,
  Wifi,
  WifiOff,
} from "lucide-react";
import { ChatView } from "./features/chat/ChatView";
import { DietView } from "./features/diet/DietView";
import { PersonalRecipesView } from "./features/diet/PersonalRecipesView";
import { EvaluationView } from "./features/evaluations/EvaluationView";
import { MealPlansView } from "./features/plans/MealPlansView";
import { ProfileView } from "./features/profile/ProfileView";
import { SettingsView } from "./features/settings/SettingsView";
import { TraceView } from "./features/traces/TraceView";
import { API_BASE_URL, authenticateAccessToken, checkHealth } from "./lib/api";
import { getDeveloperMode, setDeveloperMode as persistDeveloperMode } from "./lib/preferences";
import type { ConnectionState, RuntimeStatus, SettingsTab, ViewKey } from "./types";

const primaryNavigation = [
  { key: "chat" as const, label: "对话", mobileLabel: "对话", icon: MessageSquareText },
  { key: "diet" as const, label: "饮食记录", mobileLabel: "记录", icon: Salad },
  { key: "plans" as const, label: "周餐单", mobileLabel: "餐单", icon: CalendarDays },
  { key: "recipes" as const, label: "私人食谱", mobileLabel: "食谱", icon: BookOpen },
  { key: "profile" as const, label: "饮食偏好", mobileLabel: "偏好", icon: UserRound },
];

const developerNavigation = [
  { key: "traces" as const, label: "执行记录", icon: Activity },
  { key: "evaluations" as const, label: "质量评估", icon: FlaskConical },
];

const allNavigationKeys: ReadonlySet<ViewKey> = new Set([
  ...primaryNavigation.map((item) => item.key),
  "settings",
  ...developerNavigation.map((item) => item.key),
]);

const viewTitles: Record<ViewKey, string> = {
  chat: "饮食对话",
  diet: "饮食记录",
  plans: "周餐单",
  recipes: "私人食谱",
  profile: "饮食偏好",
  settings: "设置",
  traces: "调用链回放",
  evaluations: "离线评估",
};

const validSettingsTabs = new Set<SettingsTab>(["general", "extensions", "data", "developer"]);

function getSettingsTabFromLocation(): SettingsTab {
  const candidate = new URLSearchParams(window.location.search).get("settings_tab") as SettingsTab | null;
  return candidate && validSettingsTabs.has(candidate) ? candidate : "general";
}

function getViewFromHash(): ViewKey {
  const candidate = window.location.hash.replace("#", "") as ViewKey;
  return allNavigationKeys.has(candidate) ? candidate : "chat";
}

function getStoredTraceIds(): string[] {
  try {
    const value = JSON.parse(localStorage.getItem("nutripilot.traceIds") || "[]") as unknown;
    return Array.isArray(value) ? value.filter((item): item is string => typeof item === "string") : [];
  } catch {
    return [];
  }
}

export default function App() {
  const [view, setView] = useState<ViewKey>(getViewFromHash);
  const [settingsTab, setSettingsTab] = useState<SettingsTab>(getSettingsTabFromLocation);
  const [developerMode, setDeveloperModeState] = useState<boolean>(getDeveloperMode);
  const connectionPopoverRef = useRef<HTMLDivElement>(null);
  const [connection, setConnection] = useState<ConnectionState>("checking");
  const [runtime, setRuntime] = useState<RuntimeStatus | null>(null);
  const [traceIds, setTraceIds] = useState<string[]>(getStoredTraceIds);
  const [authorized, setAuthorized] = useState(false);
  const [accessToken, setAccessToken] = useState("");
  const [accessError, setAccessError] = useState("");
  const [accessBusy, setAccessBusy] = useState(false);

  const updateDeveloperMode = useCallback((enabled: boolean) => {
    setDeveloperModeState(enabled);
    persistDeveloperMode(enabled);
  }, []);

  const refreshHealth = useCallback(async () => {
    setConnection("checking");
    const controller = new AbortController();
    const timer = window.setTimeout(() => controller.abort(), 4_000);
    const status = await checkHealth(controller.signal);
    window.clearTimeout(timer);
    setRuntime(status);
    if (status?.authRequired) {
      const token = sessionStorage.getItem("nutripilot.accessToken");
      if (token) {
        try {
          await authenticateAccessToken(token);
          setAuthorized(true);
        } catch {
          setAuthorized(false);
        }
      } else {
        setAuthorized(false);
      }
    }
    setConnection(status ? "online" : "offline");
  }, []);

  useEffect(() => {
    void refreshHealth();
    const interval = window.setInterval(() => void refreshHealth(), 30_000);
    return () => window.clearInterval(interval);
  }, [refreshHealth]);

  useEffect(() => {
    if (window.location.hash !== `#${view}`) {
      window.location.hash = view;
    }
  }, [view]);

  useEffect(() => {
    const syncHash = () => {
      const next = getViewFromHash();
      setView(next);
    };
    window.addEventListener("hashchange", syncHash);
    return () => window.removeEventListener("hashchange", syncHash);
  }, []);

  const addTraceId = useCallback((traceId: string) => {
    if (!traceId) return;
    setTraceIds((current) => {
      const next = [traceId, ...current.filter((item) => item !== traceId)].slice(0, 12);
      localStorage.setItem("nutripilot.traceIds", JSON.stringify(next));
      return next;
    });
  }, []);

  const navigate = useCallback((next: ViewKey) => {
    setView(next);
    connectionPopoverRef.current?.hidePopover?.();
  }, []);

  const updateSettingsTab = useCallback((tab: SettingsTab) => {
    setSettingsTab(tab);
    const url = new URL(window.location.href);
    url.searchParams.set("settings_tab", tab);
    url.hash = "settings";
    window.history.replaceState({}, "", url);
  }, []);

  const openSettings = useCallback(
    (tab?: SettingsTab) => {
      const targetTab = tab ?? settingsTab;
      setSettingsTab(targetTab);
      setView("settings");
      connectionPopoverRef.current?.hidePopover?.();
      const url = new URL(window.location.href);
      url.searchParams.set("settings_tab", targetTab);
      url.hash = "settings";
      window.history.replaceState({}, "", url);
    },
    [settingsTab],
  );

  const currentView = useMemo(() => {
    switch (view) {
      case "diet":
        return <DietView connection={connection} onOpenSettings={openSettings} />;
      case "recipes":
        return <PersonalRecipesView connection={connection} />;
      case "profile":
        return <ProfileView connection={connection} />;
      case "settings":
        return (
          <SettingsView
            connection={connection}
            activeTab={settingsTab}
            onTabChange={updateSettingsTab}
            developerMode={developerMode}
            onDeveloperModeChange={updateDeveloperMode}
            onNavigate={navigate}
          />
        );
      case "plans":
        return <MealPlansView connection={connection} onNavigateChat={() => navigate("chat")} />;
      case "traces":
        return <TraceView connection={connection} recentTraceIds={traceIds} />;
      case "evaluations":
        return <EvaluationView connection={connection} runtime={runtime} />;
      case "chat":
      default:
        return null;
    }
  }, [
    connection,
    developerMode,
    navigate,
    openSettings,
    runtime,
    settingsTab,
    traceIds,
    updateDeveloperMode,
    updateSettingsTab,
    view,
  ]);

  const isDevView = view === "traces" || view === "evaluations";

  return (
    <div className="app-shell">
      <div className="workspace">
        <header className="topbar">
          <button
            className="app-brand"
            type="button"
            onClick={() => navigate("chat")}
            aria-label="NutriPilot 对话首页"
          >
            <span className="app-brand-mark" aria-hidden="true">
              <Salad size={20} strokeWidth={1.85} />
            </span>
            <strong>NutriPilot</strong>
          </button>

          {view !== "chat" ? <span className="topbar-view-title">{viewTitles[view]}</span> : null}

          <nav className="top-nav" aria-label="主导航">
            {primaryNavigation.map((item) => {
              const Icon = item.icon;
              return (
                <button
                  key={item.key}
                  type="button"
                  className={`top-nav-item${view === item.key ? " is-active" : ""}`}
                  onClick={() => navigate(item.key)}
                  aria-current={view === item.key ? "page" : undefined}
                >
                  <Icon size={16} aria-hidden="true" />
                  <span>{item.label}</span>
                </button>
              );
            })}
            {developerMode ? (
              <>
                <span className="top-nav-divider" aria-hidden="true" />
                {developerNavigation.map((item) => {
                  const Icon = item.icon;
                  return (
                    <button
                      key={item.key}
                      type="button"
                      className={`top-nav-item is-dev${view === item.key ? " is-active" : ""}`}
                      onClick={() => navigate(item.key)}
                      aria-current={view === item.key ? "page" : undefined}
                    >
                      <Icon size={16} aria-hidden="true" />
                      <span>{item.label}</span>
                    </button>
                  );
                })}
              </>
            ) : null}
          </nav>

          <div className="topbar-utilities">
            <time className="topbar-date" dateTime={new Date().toLocaleDateString("en-CA")}>
              <CalendarDays size={14} aria-hidden="true" />
              {new Intl.DateTimeFormat("zh-CN", {
                month: "long",
                day: "numeric",
                weekday: "long",
              }).format(new Date())}
            </time>

            <button
              type="button"
              className={`topbar-settings-trigger${view === "settings" ? " is-active" : ""}`}
              aria-label="设置"
              aria-current={view === "settings" ? "page" : undefined}
              title="设置（时区、MCP 与子代理、数据管理与开发者选项）"
              onClick={() => openSettings()}
            >
              <Settings size={16} aria-hidden="true" />
              <span className="topbar-settings-label">设置</span>
            </button>

            <button
              className={`connection-trigger compact-${connection}`}
              type="button"
              popoverTarget="app-connection"
              aria-label="连接状态"
              aria-controls="app-connection"
              title={
                runtime
                  ? `${runtime.modelName} · ${runtime.embeddingProvider}/${runtime.rerankProvider}`
                  : `API: ${API_BASE_URL}`
              }
            >
              <span className="connection-dot" aria-hidden="true" />
              <span>
                {connection === "online"
                  ? runtime?.status === "worker_unavailable"
                    ? "等待执行器"
                    : runtime?.modelProvider === "fake"
                      ? "演示模式"
                      : "已连接"
                  : connection === "checking"
                    ? "检查中"
                    : "离线"}
              </span>
              <ChevronDown size={13} aria-hidden="true" />
            </button>

            <div
              id="app-connection"
              className="connection-popover"
              popover="auto"
              ref={connectionPopoverRef}
            >
              <div className="connection-card">
                <div className={`connection-icon connection-${connection}`}>
                  {connection === "offline" ? <WifiOff size={17} /> : <Wifi size={17} />}
                </div>
                <div>
                  <strong>
                    {connection === "checking"
                      ? "正在检查"
                      : connection === "online"
                        ? runtime?.status === "worker_unavailable"
                          ? "等待任务执行器"
                          : "服务已就绪"
                        : "服务未连接"}
                  </strong>
                  <span>{runtime?.modelProvider === "fake" ? "演示模式" : "日常饮食助手"}</span>
                </div>
                <button
                  className="icon-button"
                  type="button"
                  onClick={() => void refreshHealth()}
                  title="重新检查服务"
                  aria-label="重新检查服务"
                >
                  <RefreshCw size={15} className={connection === "checking" ? "spin" : ""} />
                </button>
              </div>
              <details className="environment-note">
                <summary>连接信息</summary>
                <p>{API_BASE_URL}</p>
                <p>
                  {runtime
                    ? `${runtime.modelName} · ${runtime.storage} · ${runtime.mcpTransport}`
                    : "运行环境未识别"}
                </p>
              </details>
            </div>
          </div>
        </header>

        <main className={`main-content view-${view}`}>
          {isDevView && !developerMode ? (
            <div className="dev-mode-banner" role="status">
              <span>当前处于普通用户视图，开发调试入口默认不在顶栏显示。</span>
              <div className="dev-mode-banner-actions">
                <button
                  type="button"
                  className="button button-secondary button-compact"
                  onClick={() => updateDeveloperMode(true)}
                >
                  开启开发者模式
                </button>
                <button
                  type="button"
                  className="button button-ghost button-compact"
                  onClick={() => openSettings("developer")}
                >
                  前往设置
                </button>
              </div>
            </div>
          ) : null}

          {runtime?.authRequired && !authorized ? (
            <section className="access-panel" aria-labelledby="access-title">
              <LockKeyhole size={24} aria-hidden="true" />
              <h1 id="access-title">连接 NutriPilot</h1>
              <form
                onSubmit={(event) => {
                  event.preventDefault();
                  setAccessBusy(true);
                  setAccessError("");
                  void authenticateAccessToken(accessToken.trim())
                    .then(() => {
                      setAuthorized(true);
                      setAccessToken("");
                      setTraceIds(getStoredTraceIds());
                    })
                    .catch((caught) =>
                      setAccessError(caught instanceof Error ? caught.message : "连接失败"),
                    )
                    .finally(() => setAccessBusy(false));
                }}
              >
                <label className="field">
                  <span>访问令牌</span>
                  <input
                    type="password"
                    autoComplete="current-password"
                    required
                    value={accessToken}
                    onChange={(event) => setAccessToken(event.target.value)}
                  />
                </label>
                {accessError ? <p role="alert">{accessError}</p> : null}
                <button className="button button-primary" type="submit" disabled={accessBusy}>
                  <LockKeyhole size={16} />
                  {accessBusy ? "连接中" : "连接"}
                </button>
              </form>
            </section>
          ) : runtime ? (
            <>
              <ChatView
                active={view === "chat"}
                connection={connection}
                developerMode={developerMode}
                onTraceDiscovered={addTraceId}
                onOpenTrace={(traceId) => {
                  addTraceId(traceId);
                  navigate("traces");
                }}
                onOpenSettings={openSettings}
              />
              {currentView}
            </>
          ) : null}
        </main>

        <nav className="mobile-bottom-nav" aria-label="底部导航">
          {primaryNavigation.map((item) => {
            const Icon = item.icon;
            return (
              <button
                key={item.key}
                type="button"
                className={`mobile-nav-item${view === item.key ? " is-active" : ""}`}
                onClick={() => navigate(item.key)}
                aria-label={item.label}
                aria-current={view === item.key ? "page" : undefined}
              >
                <Icon size={19} aria-hidden="true" />
                <span>{item.mobileLabel}</span>
              </button>
            );
          })}
        </nav>
      </div>
    </div>
  );
}
