import { FormEvent, KeyboardEvent, useEffect, useRef } from "react";
import {
  Camera,
  CheckCircle2,
  ChevronDown,
  Globe,
  Plug,
  RotateCcw,
  Send,
  Sparkles,
  Square,
  X,
} from "lucide-react";
import { ErrorNotice } from "../../components/Common";
import type { ConnectionState, GroupedExtensionTools, RunOptions } from "../../types";

interface ChatComposerProps {
  draft: string;
  onDraftChange: (next: string) => void;
  onSubmit: (event: FormEvent) => void;
  onComposerKey: (event: KeyboardEvent<HTMLTextAreaElement>) => void;
  onStop: () => void;
  onRetry: () => void;
  onOpenQuickIntake: () => void;
  isSending: boolean;
  canRetry: boolean;
  currentRunActive: boolean;
  connection: ConnectionState;
  restoring: boolean;
  confirmationBusy: boolean;
  quickIntakeBusy: boolean;
  quickIntakeNotice: string | null;
  onDismissQuickIntakeNotice: () => void;
  error: string | null;
  extensionTools: GroupedExtensionTools | null;
  extensionsMenuOpen: boolean;
  onToggleExtensionsMenu: () => void;
  onCloseExtensionsMenu: () => void;
  runOptions: RunOptions;
  onRunOptionsChange: (updater: (prev: RunOptions) => RunOptions) => void;
  onOpenExtensionsSettings?: () => void;
}

export function ChatComposer({
  draft,
  onDraftChange,
  onSubmit,
  onComposerKey,
  onStop,
  onRetry,
  onOpenQuickIntake,
  isSending,
  canRetry,
  currentRunActive,
  connection,
  restoring,
  confirmationBusy,
  quickIntakeBusy,
  quickIntakeNotice,
  onDismissQuickIntakeNotice,
  error,
  extensionTools,
  extensionsMenuOpen,
  onToggleExtensionsMenu,
  onCloseExtensionsMenu,
  runOptions,
  onRunOptionsChange,
  onOpenExtensionsSettings,
}: ChatComposerProps) {
  const textareaRef = useRef<HTMLTextAreaElement | null>(null);

  useEffect(() => {
    const el = textareaRef.current;
    if (!el) return;
    el.style.height = "auto";
    const nextHeight = Math.min(Math.max(el.scrollHeight, 40), 140);
    el.style.height = `${nextHeight}px`;
  }, [draft]);

  const extensionCount = runOptions.enabledMcpTools.length + runOptions.enabledSubagents.length;

  return (
    <div className="chat-bottom">
      {error ? (
        <ErrorNotice
          message={error}
          action={
            canRetry ? (
              <button
                className="button button-ghost button-compact"
                type="button"
                onClick={onRetry}
                disabled={isSending}
              >
                <RotateCcw size={15} />
                重试
              </button>
            ) : undefined
          }
        />
      ) : null}

      {quickIntakeNotice ? (
        <div className="notice notice-success chat-quick-notice" role="status">
          <CheckCircle2 size={18} aria-hidden="true" />
          <div>
            <p>
              {quickIntakeNotice}{" "}
              <a href="#diet" className="chat-quick-notice-link">
                前往饮食记录查看
              </a>
            </p>
          </div>
          <button
            type="button"
            className="icon-button"
            aria-label="关闭提示"
            onClick={onDismissQuickIntakeNotice}
          >
            <X size={15} />
          </button>
        </div>
      ) : null}

      {connection === "offline" ? (
        <div className="offline-strip">暂时无法连接服务，请稍后重试。</div>
      ) : null}

      <div className="composer-toolbar" aria-label="联网与扩展控制栏">
        <button
          type="button"
          className="mode-chip"
          disabled={connection !== "online" || quickIntakeBusy || restoring || confirmationBusy}
          aria-label="文字或照片记餐"
          title="快捷录入或拍照识别一餐饮食"
          onClick={onOpenQuickIntake}
        >
          <Camera size={14} />
          <span>记一餐</span>
        </button>

        <button
          type="button"
          className={`mode-chip${runOptions.webResearchMode === "search" ? " is-active" : ""}`}
          disabled={!extensionTools?.webResearch.enabled || connection !== "online"}
          title={
            extensionTools?.webResearch.enabled
              ? "按本轮开启/关闭联网搜索"
              : "服务端未配置联网检索"
          }
          onClick={() =>
            onRunOptionsChange((prev) => ({
              ...prev,
              webResearchMode: prev.webResearchMode === "search" ? "off" : "search",
            }))
          }
        >
          <Globe size={14} />
          <span>联网搜索</span>
        </button>

        <button
          type="button"
          className={`mode-chip${runOptions.webResearchMode === "deep_research" ? " is-active" : ""}`}
          disabled={!extensionTools?.webResearch.enabled || connection !== "online"}
          title={
            extensionTools?.webResearch.enabled
              ? "按本轮开启/关闭深度研究（多子查询综合对比）"
              : "服务端未配置联网检索"
          }
          onClick={() =>
            onRunOptionsChange((prev) => ({
              ...prev,
              webResearchMode: prev.webResearchMode === "deep_research" ? "off" : "deep_research",
            }))
          }
        >
          <Sparkles size={14} />
          <span>深度研究</span>
        </button>

        <div className="extension-capsule-wrap">
          <button
            type="button"
            className={`mode-chip extension-capsule${extensionCount > 0 ? " is-active" : ""}`}
            aria-expanded={extensionsMenuOpen}
            onClick={onToggleExtensionsMenu}
          >
            <Plug size={14} />
            <span>
              扩展与子代理
              {extensionCount > 0 ? ` · ${extensionCount}` : ""}
            </span>
            <ChevronDown size={13} />
          </button>

          {extensionsMenuOpen ? (
            <div className="extension-popover" role="dialog" aria-label="选择本轮扩展与子代理">
              <div className="extension-popover-head">
                <strong>本轮可用扩展与专家子代理</strong>
                <div className="memory-card-actions">
                  <a
                    href="#settings"
                    onClick={(event) => {
                      event.preventDefault();
                      onCloseExtensionsMenu();
                      if (onOpenExtensionsSettings) onOpenExtensionsSettings();
                      else window.location.hash = "settings";
                    }}
                  >
                    前往配置
                  </a>
                  <button
                    type="button"
                    className="icon-button"
                    aria-label="关闭扩展选择"
                    onClick={onCloseExtensionsMenu}
                  >
                    <X size={15} />
                  </button>
                </div>
              </div>

              <div className="extension-popover-section">
                <small>专家子代理</small>
                {extensionTools?.subagents.filter((agent) => agent.enabled && !agent.deletedAt).length ? (
                  extensionTools.subagents
                    .filter((agent) => agent.enabled && !agent.deletedAt)
                    .map((agent) => {
                      const checked = runOptions.enabledSubagents.includes(agent.name);
                      return (
                        <label className="extension-popover-option" key={agent.name}>
                          <input
                            type="checkbox"
                            checked={checked}
                            onChange={(event) => {
                              const next = event.target.checked
                                ? Array.from(new Set([...runOptions.enabledSubagents, agent.name]))
                                : runOptions.enabledSubagents.filter((item) => item !== agent.name);
                              onRunOptionsChange((prev) => ({ ...prev, enabledSubagents: next }));
                            }}
                          />
                          <div>
                            <strong>{agent.displayName}</strong>
                            <small>{agent.description}</small>
                          </div>
                        </label>
                      );
                    })
                ) : (
                  <p className="muted">暂无已启用的子代理。</p>
                )}
              </div>

              <div className="extension-popover-section">
                <small>外部只读 MCP 工具</small>
                {extensionTools?.externalMcp.length ? (
                  extensionTools.externalMcp.map((group) => (
                    <div className="extension-popover-group" key={group.serverId}>
                      <span>{group.displayName}</span>
                      {group.tools.map((tool) => {
                        const checked = runOptions.enabledMcpTools.includes(tool.fullName);
                        return (
                          <label className="extension-popover-option" key={tool.fullName}>
                            <input
                              type="checkbox"
                              checked={checked}
                              onChange={(event) => {
                                const next = event.target.checked
                                  ? Array.from(new Set([...runOptions.enabledMcpTools, tool.fullName]))
                                  : runOptions.enabledMcpTools.filter(
                                      (item) => item !== tool.fullName,
                                    );
                                onRunOptionsChange((prev) => ({ ...prev, enabledMcpTools: next }));
                              }}
                            />
                            <div>
                              <strong>{tool.name}</strong>
                              {tool.description ? <small>{tool.description}</small> : null}
                            </div>
                          </label>
                        );
                      })}
                    </div>
                  ))
                ) : (
                  <p className="muted">
                    暂无已放行的外部只读 MCP 工具，可在「设置 → MCP 与子代理」配置。
                  </p>
                )}
              </div>
            </div>
          ) : null}
        </div>
      </div>

      <form className="composer" onSubmit={onSubmit}>
        <textarea
          ref={textareaRef}
          value={draft}
          onChange={(event) => onDraftChange(event.target.value)}
          onKeyDown={onComposerKey}
          rows={1}
          placeholder="今天想吃什么？"
          aria-label="发送给 NutriPilot 的消息"
          disabled={connection === "offline" || restoring || confirmationBusy}
        />
        {isSending ? (
          <button
            className="composer-send is-stop"
            type="button"
            disabled={!currentRunActive}
            onClick={onStop}
            aria-label="停止生成"
          >
            <Square size={16} fill="currentColor" />
          </button>
        ) : (
          <button
            className="composer-send"
            type="submit"
            disabled={!draft.trim() || connection !== "online" || restoring || confirmationBusy}
            aria-label="发送消息"
          >
            <Send size={17} />
          </button>
        )}
      </form>
      <p className="composer-note">营养建议仅用于日常决策，不替代医疗诊断或治疗。</p>
    </div>
  );
}
