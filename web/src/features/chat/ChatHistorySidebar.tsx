import { History, LoaderCircle, Plus, RotateCcw, Search, Trash2, X } from "lucide-react";
import { ErrorNotice } from "../../components/Common";
import type { ConversationSummary } from "../../types";

interface ChatHistorySidebarProps {
  open: boolean;
  threadId: string;
  historyMode: "history" | "trash";
  historyQuery: string;
  conversations: ConversationSummary[];
  historyLoading: boolean;
  historyError: string | null;
  historyMore: boolean;
  deletingThreadId: string | null;
  onClose: () => void;
  onChangeMode: (mode: "history" | "trash") => void;
  onQueryChange: (query: string) => void;
  onNewThread: () => void;
  onSelectThread: (threadId: string) => void;
  onDeleteThread: (item: ConversationSummary) => void;
  onRestoreThread: (item: ConversationSummary) => void;
  onLoadMore: () => void;
}

export function ChatHistorySidebar({
  open,
  threadId,
  historyMode,
  historyQuery,
  conversations,
  historyLoading,
  historyError,
  historyMore,
  deletingThreadId,
  onClose,
  onChangeMode,
  onQueryChange,
  onNewThread,
  onSelectThread,
  onDeleteThread,
  onRestoreThread,
  onLoadMore,
}: ChatHistorySidebarProps) {
  if (!open) return null;

  return (
    <>
      <button
        className="history-scrim"
        type="button"
        aria-label="收起历史会话"
        onClick={onClose}
      />
      <section className="conversation-history" aria-label="历史会话列表">
        <div className="history-heading">
          <h2>
            <History size={16} />
            历史会话
          </h2>
          <button
            className="icon-button"
            type="button"
            title="关闭历史会话"
            aria-label="关闭历史会话"
            onClick={onClose}
          >
            <X size={18} />
          </button>
        </div>

        <div
          className="history-tabs"
          role="tablist"
          aria-label="会话分类"
          onKeyDown={(event) => {
            if (!["ArrowLeft", "ArrowRight", "Home", "End"].includes(event.key)) return;
            event.preventDefault();
            const mode =
              event.key === "Home"
                ? "history"
                : event.key === "End"
                  ? "trash"
                  : historyMode === "history"
                    ? "trash"
                    : "history";
            const button = event.currentTarget.querySelector<HTMLButtonElement>(`#history-tab-${mode}`);
            button?.click();
            button?.focus();
          }}
        >
          {(["history", "trash"] as const).map((mode) => (
            <button
              key={mode}
              type="button"
              role="tab"
              id={`history-tab-${mode}`}
              aria-selected={historyMode === mode}
              aria-controls="conversation-list"
              tabIndex={historyMode === mode ? 0 : -1}
              disabled={Boolean(deletingThreadId)}
              onClick={() => onChangeMode(mode)}
            >
              {mode === "history" ? <History size={14} /> : <Trash2 size={14} />}
              {mode === "history" ? "历史" : "回收站"}
            </button>
          ))}
        </div>

        <button
          type="button"
          className="button button-primary history-new-chat"
          onClick={onNewThread}
        >
          <Plus size={16} aria-hidden="true" />
          新对话
        </button>

        <label className="history-search">
          <Search size={15} aria-hidden="true" />
          <input
            value={historyQuery}
            onChange={(event) => onQueryChange(event.target.value)}
            type="search"
            maxLength={200}
            aria-label="搜索会话"
            placeholder="搜索对话…"
          />
        </label>

        {historyError ? <ErrorNotice message={historyError} /> : null}

        <div
          className="conversation-items"
          id="conversation-list"
          role="tabpanel"
          aria-labelledby={`history-tab-${historyMode}`}
        >
          {conversations.map((item) => {
            const summary = (
              <>
                <strong>{item.title}</strong>
                <span>
                  {new Date(item.updatedAt).toLocaleDateString("zh-CN", {
                    month: "long",
                    day: "numeric",
                  })}{" "}
                  · {item.messageCount} 条消息
                  {historyMode === "trash"
                    ? ""
                    : item.runStatus === "queued"
                      ? " · 排队中"
                      : item.runStatus === "running"
                        ? " · 生成中"
                        : item.runStatus === "cancelling"
                          ? " · 正在停止"
                          : item.runStatus === "awaiting_confirmation"
                            ? " · 待确认"
                            : ""}
                </span>
                {historyMode === "trash" && item.expiresAt ? (
                  <span>
                    {new Date(item.expiresAt).toLocaleString("zh-CN", {
                      month: "long",
                      day: "numeric",
                      hour: "2-digit",
                      minute: "2-digit",
                    })}{" "}
                    到期删除
                  </span>
                ) : null}
              </>
            );
            return (
              <div
                key={item.threadId}
                className={`conversation-row${item.threadId === threadId ? " is-current" : ""}`}
              >
                {historyMode === "trash" ? (
                  <div className="conversation-item">{summary}</div>
                ) : (
                  <button
                    type="button"
                    className="conversation-item"
                    aria-current={item.threadId === threadId ? "true" : undefined}
                    onClick={() => onSelectThread(item.threadId)}
                  >
                    {summary}
                  </button>
                )}
                <button
                  className={`icon-button ${historyMode === "trash" ? "conversation-restore" : "conversation-delete"}`}
                  type="button"
                  title={historyMode === "trash" ? "恢复会话" : "移入回收站"}
                  aria-label={`${historyMode === "trash" ? "恢复会话" : "删除会话"}：${item.title}`}
                  disabled={
                    Boolean(deletingThreadId) ||
                    ["queued", "running", "cancelling"].includes(item.runStatus || "")
                  }
                  onClick={() => (historyMode === "trash" ? onRestoreThread(item) : onDeleteThread(item))}
                >
                  {deletingThreadId === item.threadId ? (
                    <LoaderCircle className="spin" size={16} />
                  ) : historyMode === "trash" ? (
                    <RotateCcw size={16} />
                  ) : (
                    <Trash2 size={16} />
                  )}
                </button>
              </div>
            );
          })}

          {!conversations.length && !historyLoading ? (
            <div className="history-empty">
              <History size={24} strokeWidth={1.5} aria-hidden="true" />
              <p>{historyQuery ? "没有找到相关对话" : historyMode === "trash" ? "回收站为空" : "还没有历史会话"}</p>
            </div>
          ) : null}

          {historyLoading ? <p role="status">正在读取历史会话…</p> : null}

          {historyMore ? (
            <button
              type="button"
              className="button button-secondary"
              onClick={onLoadMore}
              disabled={historyLoading}
            >
              加载更多
            </button>
          ) : null}
        </div>
      </section>
    </>
  );
}
