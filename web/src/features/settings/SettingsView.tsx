import { useCallback, useEffect, useState } from "react";
import {
  Activity,
  Database,
  FlaskConical,
  Globe2,
  Plug,
  RefreshCw,
  Wrench,
} from "lucide-react";
import { ErrorNotice, LoadingState, PageHeader } from "../../components/Common";
import { Switch } from "../../components/ui";
import type { ConnectionState, SettingsTab, ViewKey } from "../../types";
import { dietGet } from "../diet/api";
import { DataManagement } from "../diet/DataManagement";
import { DietSettings } from "../diet/DietSettings";
import type { DietContext } from "../diet/types";
import { ExtensionsPanel } from "./ExtensionsPanel";
import "./settings.css";

function dateShift(date: string, days: number) {
  const parsed = new Date(`${date}T12:00:00Z`);
  parsed.setUTCDate(parsed.getUTCDate() + days);
  return parsed.toISOString().slice(0, 10);
}

const settingsTabs: Array<{
  key: SettingsTab;
  label: string;
  description: string;
  icon: typeof Globe2;
}> = [
  { key: "general", label: "常规与时区", description: "记餐时区与日期锚点", icon: Globe2 },
  { key: "extensions", label: "MCP 与子代理", description: "联网研究、只读扩展与专家子代理", icon: Plug },
  { key: "data", label: "数据与隐私", description: "导出记录、回收站与永久清除", icon: Database },
  { key: "developer", label: "开发者选项", description: "调用链回放与离线质量评估", icon: Wrench },
];

export function SettingsView({
  connection,
  activeTab,
  onTabChange,
  developerMode,
  onDeveloperModeChange,
  onNavigate,
}: {
  connection: ConnectionState;
  activeTab: SettingsTab;
  onTabChange: (tab: SettingsTab) => void;
  developerMode: boolean;
  onDeveloperModeChange: (enabled: boolean) => void;
  onNavigate: (view: ViewKey) => void;
}) {
  const [context, setContext] = useState<DietContext | null>(null);
  const [contextLoading, setContextLoading] = useState(true);
  const [contextError, setContextError] = useState<string | null>(null);
  const [dataStart, setDataStart] = useState("");
  const [dataEnd, setDataEnd] = useState("");
  const [dataRangeCustomized, setDataRangeCustomized] = useState(false);

  const loadContext = useCallback(async () => {
    setContextLoading(true);
    setContextError(null);
    try {
      const ctx = await dietGet<DietContext>("/context");
      setContext(ctx);
      if (!dataRangeCustomized) {
        const anchor = ctx.anchor.anchor_local_date;
        setDataStart(dateShift(anchor, -6));
        setDataEnd(anchor);
      }
    } catch (caught) {
      setContextError(caught instanceof Error ? caught.message : "读取系统环境上下文失败");
    } finally {
      setContextLoading(false);
    }
  }, [dataRangeCustomized]);

  useEffect(() => {
    if (connection !== "checking") {
      void loadContext();
    }
  }, [connection, loadContext]);

  return (
    <div className="page-container settings-page">
      <PageHeader
        eyebrow="Workspace settings"
        title="设置"
        description="统一管理记餐时区、外部只读 MCP、自定义专家子代理、数据导出与回收站，以及开发者调试入口。"
      />

      <div className="settings-layout">
        <aside className="settings-sidebar" aria-label="设置分区">
          <div className="settings-nav" role="tablist" aria-orientation="vertical">
            {settingsTabs.map((item) => {
              const Icon = item.icon;
              const selected = activeTab === item.key;
              return (
                <button
                  key={item.key}
                  id={`settings-tab-${item.key}`}
                  type="button"
                  role="tab"
                  aria-label={item.label}
                  aria-selected={selected}
                  className={`settings-nav-item${selected ? " is-active" : ""}`}
                  onClick={() => onTabChange(item.key)}
                >
                  <span className="settings-nav-icon" aria-hidden="true">
                    <Icon size={17} />
                  </span>
                  <span className="settings-nav-copy">
                    <strong>{item.label}</strong>
                    <small>{item.description}</small>
                  </span>
                </button>
              );
            })}
          </div>
        </aside>

        <section
          className="settings-content"
          role="tabpanel"
          aria-labelledby={`settings-tab-${activeTab}`}
        >
          {activeTab === "general" ? (
            <section className="form-section settings-section-card" aria-label="常规与时区">
              <div className="section-heading">
                <div className="section-icon">
                  <Globe2 size={18} />
                </div>
                <div>
                  <h2>常规与时区</h2>
                  <p>
                    「今天」的日期边界与饮食记录、目标时间线按此处设置的 IANA 时区切分。
                  </p>
                </div>
                <button
                  type="button"
                  className="button button-secondary button-compact"
                  onClick={() => void loadContext()}
                  disabled={contextLoading}
                >
                  <RefreshCw size={14} className={contextLoading ? "spin" : ""} />
                  刷新
                </button>
              </div>

              {contextError ? <ErrorNotice message={contextError} /> : null}
              {contextLoading && !context ? (
                <LoadingState label="正在读取时区与上下文" />
              ) : context ? (
                <div className="settings-general-stack">
                  <div className="settings-meta-grid">
                    <div className="settings-meta-pill">
                      <span>当前记餐日期锚点</span>
                      <strong>{context.anchor.anchor_local_date}</strong>
                    </div>
                    <div className="settings-meta-pill">
                      <span>当前时区</span>
                      <strong>{context.timezone}</strong>
                    </div>
                    <div className="settings-meta-pill">
                      <span>智能解析能力</span>
                      <strong>
                        {context.capabilities.text ? "文本" : "文本未开"} ·{" "}
                        {context.capabilities.image ? "照片识别" : "照片未开"}
                      </strong>
                    </div>
                  </div>
                  <DietSettings
                    context={context}
                    online={connection === "online"}
                    onSaved={() => void loadContext()}
                  />
                </div>
              ) : (
                <p className="muted">当前服务未就绪，暂时无法读取时区设置。</p>
              )}
            </section>
          ) : null}

          {activeTab === "extensions" ? <ExtensionsPanel connection={connection} /> : null}

          {activeTab === "data" ? (
            <div className="settings-data-stack">
              <section className="form-section settings-range-card" aria-label="数据筛选范围">
                <div className="section-heading">
                  <div className="section-icon">
                    <Database size={18} />
                  </div>
                  <div>
                    <h2>数据筛选与导出范围</h2>
                    <p>设置回收站记录与饮食数据导出的默认日期区间（默认最近 7 天）。</p>
                  </div>
                </div>
                <div className="ui-form-grid">
                  <label className="field">
                    <span>开始日期</span>
                    <input
                      type="date"
                      value={dataStart}
                      onChange={(event) => {
                        setDataRangeCustomized(true);
                        setDataStart(event.target.value);
                      }}
                    />
                  </label>
                  <label className="field">
                    <span>结束日期</span>
                    <input
                      type="date"
                      value={dataEnd}
                      min={dataStart || undefined}
                      onChange={(event) => {
                        setDataRangeCustomized(true);
                        setDataEnd(event.target.value);
                      }}
                    />
                  </label>
                </div>
              </section>

              {contextError ? <ErrorNotice message={contextError} /> : null}
              {dataStart && dataEnd ? (
                <DataManagement
                  start={dataStart}
                  end={dataEnd}
                  online={connection === "online"}
                  onChanged={() => void loadContext()}
                />
              ) : (
                <LoadingState label="正在读取数据管理范围" />
              )}
            </div>
          ) : null}

          {activeTab === "developer" ? (
            <section className="form-section settings-section-card" aria-label="开发者选项">
              <div className="section-heading">
                <div className="section-icon">
                  <Wrench size={18} />
                </div>
                <div>
                  <h2>开发者模式</h2>
                  <p>默认隐藏调用链、执行过程与评估面板，保持日常饮食使用界面清爽专注。</p>
                </div>
              </div>
              <Switch
                id="developer-mode-switch"
                checked={developerMode}
                onChange={onDeveloperModeChange}
                label="开发者模式"
                description="开启后将在顶栏显示「执行记录」与「质量评估」，在对话顶部保留「执行过程」抽屉，并在助手回复下方显示调用链入口。"
              />
              {developerMode ? (
                <div className="dev-shortcut-row">
                  <button
                    type="button"
                    className="button button-secondary button-compact"
                    onClick={() => onNavigate("traces")}
                  >
                    <Activity size={15} />
                    打开执行记录
                  </button>
                  <button
                    type="button"
                    className="button button-secondary button-compact"
                    onClick={() => onNavigate("evaluations")}
                  >
                    <FlaskConical size={15} />
                    打开质量评估
                  </button>
                </div>
              ) : null}
            </section>
          ) : null}
        </section>
      </div>
    </div>
  );
}
