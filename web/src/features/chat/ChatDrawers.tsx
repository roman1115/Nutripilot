import {
  BrainCircuit,
  Check,
  CheckCircle2,
  Circle,
  CircleAlert,
  EyeOff,
  LoaderCircle,
  RefreshCw,
  RotateCcw,
  ShieldCheck,
  Trash2,
  Wrench,
  X,
} from "lucide-react";
import { ErrorNotice } from "../../components/Common";
import { formatDuration } from "../../lib/format";
import type { ConnectionState, ThreadMemoryState, ToolActivity } from "../../types";
import { summaryKindLabels } from "./chatUtils";

function activityIcon(activity: ToolActivity) {
  if (activity.status === "running") return <LoaderCircle className="spin" size={16} />;
  if (activity.status === "success") return <CheckCircle2 size={16} />;
  if (activity.status === "error") return <CircleAlert size={16} />;
  return <Circle size={16} />;
}

interface ChatActivityDrawerProps {
  open: boolean;
  isSending: boolean;
  activePhase: string;
  planWarnings: string[];
  activities: ToolActivity[];
  onClose: () => void;
}

export function ChatActivityDrawer({
  open,
  isSending,
  activePhase,
  planWarnings,
  activities,
  onClose,
}: ChatActivityDrawerProps) {
  return (
    <>
      {open ? (
        <button
          className="activity-scrim"
          type="button"
          aria-label="收起执行过程"
          onClick={onClose}
        />
      ) : null}
      <aside
        id="chat-activity"
        className="activity-panel"
        aria-label="Agent 执行状态"
        hidden={!open}
      >
        {planWarnings.length ? (
          <div className="plan-quality-warnings" role="status">
            {planWarnings.map((warning) => (
              <p key={warning}>{warning}</p>
            ))}
          </div>
        ) : null}
        <div className="activity-panel-heading">
          <div>
            <h2>执行过程</h2>
          </div>
          <span className={`run-state${isSending ? " is-running" : ""}`}>
            {isSending ? <LoaderCircle className="spin" size={13} /> : <Check size={13} />}
            {activePhase}
          </span>
          <button
            className="icon-button"
            type="button"
            title="关闭执行过程"
            aria-label="关闭执行过程"
            onClick={onClose}
          >
            <X size={18} />
          </button>
        </div>

        {activities.length ? (
          <ol className="activity-list">
            {activities.map((activity, index) => (
              <li className={`activity-item activity-${activity.status}`} key={`${activity.id}-${index}`}>
                <div className="activity-line" aria-hidden="true" />
                <div className="activity-status-icon">{activityIcon(activity)}</div>
                <div className="activity-copy">
                  <span>
                    {activity.kind === "agent"
                      ? "分析"
                      : activity.kind === "tool"
                        ? "工具"
                        : activity.kind === "guard"
                          ? "核查"
                          : "流程"}
                  </span>
                  <strong>{activity.label}</strong>
                  {activity.detail ? <p>{activity.detail}</p> : null}
                </div>
                {activity.durationMs !== undefined ? <time>{formatDuration(activity.durationMs)}</time> : null}
              </li>
            ))}
          </ol>
        ) : (
          <div className="activity-empty">
            <BrainCircuit size={24} />
            <strong>尚未开始执行</strong>
            <p>发送提问后，这里会展示每一步饮食分析与安全核查过程</p>
          </div>
        )}

        <div className="activity-legend">
          <span>
            <BrainCircuit size={14} />
            需求分析
          </span>
          <span>
            <Wrench size={14} />
            营养查询
          </span>
          <span>
            <ShieldCheck size={14} />
            安全核查
          </span>
        </div>
      </aside>
    </>
  );
}

interface ChatMemoryDrawerProps {
  open: boolean;
  connection: ConnectionState;
  threadMemory: ThreadMemoryState | null;
  memoryLoading: boolean;
  memoryBusy: boolean;
  memoryError: string | null;
  isSending: boolean;
  confirmationBusy: boolean;
  confirmPurgeTurnId: string | null;
  onSetConfirmPurgeTurnId: (turnId: string | null) => void;
  onRefresh: () => void;
  onForgetTurns: (input: { turnIds?: string[]; resetSummary?: boolean }) => void;
  onPurgeTurn: (turnId: string) => void;
  onClose: () => void;
}

export function ChatMemoryDrawer({
  open,
  connection,
  threadMemory,
  memoryLoading,
  memoryBusy,
  memoryError,
  isSending,
  confirmationBusy,
  confirmPurgeTurnId,
  onSetConfirmPurgeTurnId,
  onRefresh,
  onForgetTurns,
  onPurgeTurn,
  onClose,
}: ChatMemoryDrawerProps) {
  return (
    <>
      {open ? (
        <button
          className="activity-scrim"
          type="button"
          aria-label="收起会话记忆"
          onClick={onClose}
        />
      ) : null}
      <aside
        id="chat-memory"
        className="activity-panel memory-drawer"
        aria-label="会话记忆面板"
        hidden={!open}
      >
        <div className="activity-panel-heading">
          <div>
            <h2>会话记忆</h2>
          </div>
          <span className="run-state">记忆版次 v{threadMemory?.memoryEpoch ?? 1}</span>
          <button
            className="icon-button"
            type="button"
            title="刷新会话记忆"
            aria-label="刷新会话记忆"
            disabled={memoryLoading || memoryBusy || connection !== "online"}
            onClick={onRefresh}
          >
            <RefreshCw size={15} className={memoryLoading ? "spin" : ""} />
          </button>
          <button
            className="icon-button"
            type="button"
            title="关闭会话记忆"
            aria-label="关闭会话记忆"
            onClick={onClose}
          >
            <X size={18} />
          </button>
        </div>

        <div className="memory-drawer-body">
          {memoryError ? <ErrorNotice message={memoryError} /> : null}
          {threadMemory?.rebuildRequired ? (
            <div className="notice notice-warning" role="status">
              <ShieldCheck size={16} />
              <div>
                <p>该会话已标记为“下轮对话受控重建”，旧摘要不会再次注入模型。</p>
              </div>
            </div>
          ) : null}

          <section className="memory-drawer-section">
            <div className="memory-drawer-subheading">
              <strong>滚动摘要</strong>
              {threadMemory?.summary.entries.length ? (
                <button
                  className="button button-secondary button-compact"
                  type="button"
                  disabled={memoryBusy || isSending || confirmationBusy}
                  onClick={() => onForgetTurns({ resetSummary: true })}
                >
                  <RotateCcw size={13} />
                  重置摘要
                </button>
              ) : null}
            </div>
            {threadMemory?.summary.entries.length ? (
              <ul className="memory-summary-list">
                {threadMemory.summary.entries.map((entry, idx) => (
                  <li key={`${entry.kind}-${idx}`}>
                    <span className="status-badge status-neutral">
                      {summaryKindLabels[entry.kind] || entry.kind}
                    </span>
                    <p>{entry.text}</p>
                  </li>
                ))}
              </ul>
            ) : (
              <p className="muted">当前暂无压缩摘要，模型直接使用最近原始对话。</p>
            )}
          </section>

          <section className="memory-drawer-section">
            <div className="memory-drawer-subheading">
              <strong>轮次记忆控制（{threadMemory?.turns.length ?? 0} 轮）</strong>
            </div>
            <p className="muted">
              「忘掉这段」仅从模型记忆与召回中移除并保留原文；「彻底擦除」将物理删除原文、检查点与向量。
            </p>
            {memoryLoading && !threadMemory ? (
              <p className="muted">正在读取会话轮次…</p>
            ) : threadMemory && threadMemory.turns.length > 0 ? (
              <ul className="memory-turns-list">
                {threadMemory.turns.map((turn, index) => (
                  <li
                    key={turn.turnId}
                    className={`memory-turn-card${turn.forgotten ? " is-forgotten" : ""}`}
                  >
                    <div className="memory-turn-header">
                      <strong>第 {index + 1} 轮</strong>
                      {turn.forgotten ? (
                        <span className="status-badge status-running">已逻辑遗忘</span>
                      ) : (
                        <span className="status-badge status-success">记忆中</span>
                      )}
                    </div>
                    <p className="memory-turn-excerpt">问：{turn.userExcerpt || "（系统/确认）"}</p>
                    {turn.assistantExcerpt ? (
                      <p className="memory-turn-excerpt">答：{turn.assistantExcerpt}</p>
                    ) : null}
                    <div className="memory-card-actions">
                      {!turn.forgotten ? (
                        <button
                          className="button button-secondary button-compact"
                          type="button"
                          disabled={memoryBusy || isSending || confirmationBusy}
                          onClick={() => onForgetTurns({ turnIds: [turn.turnId] })}
                        >
                          <EyeOff size={13} />
                          忘掉这段
                        </button>
                      ) : null}
                      {confirmPurgeTurnId === turn.turnId ? (
                        <>
                          <button
                            className="button button-primary button-compact"
                            type="button"
                            disabled={memoryBusy || isSending || confirmationBusy}
                            onClick={() => onPurgeTurn(turn.turnId)}
                          >
                            <Check size={13} />
                            确认擦除
                          </button>
                          <button
                            className="button button-secondary button-compact"
                            type="button"
                            disabled={memoryBusy}
                            onClick={() => onSetConfirmPurgeTurnId(null)}
                          >
                            取消
                          </button>
                        </>
                      ) : (
                        <button
                          className="button button-secondary button-compact"
                          type="button"
                          disabled={memoryBusy || isSending || confirmationBusy}
                          onClick={() => onSetConfirmPurgeTurnId(turn.turnId)}
                        >
                          <Trash2 size={13} />
                          彻底擦除
                        </button>
                      )}
                    </div>
                  </li>
                ))}
              </ul>
            ) : (
              <p className="muted">当前会话尚无持久化轮次。</p>
            )}
          </section>
        </div>
      </aside>
    </>
  );
}
