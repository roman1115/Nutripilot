import {
  Activity,
  ChevronDown,
  ChevronRight,
  ExternalLink,
  LoaderCircle,
  Quote,
  Salad,
  ShieldCheck,
  UserRound,
  Utensils,
} from "lucide-react";
import { MarkdownContent } from "../../components/MarkdownContent";
import { nutrientLabel } from "../../lib/format";
import type { ChatMessage } from "../../types";
import { PersonalMealOptions } from "../diet/PersonalMealOptions";
import { meals } from "../diet/types";

interface ChatMessageItemProps {
  message: ChatMessage;
  isLast: boolean;
  threadId: string;
  activePhase: string;
  developerMode: boolean;
  interactionsDisabled: boolean;
  quickSendDisabled: boolean;
  onQuickSend: (prompt: string) => void;
  onFillDraft: (prompt: string) => void;
  onOpenTrace: (traceId: string) => void;
}

export function ChatMessageItem({
  message,
  isLast,
  threadId,
  activePhase,
  developerMode,
  interactionsDisabled,
  quickSendDisabled,
  onQuickSend,
  onFillDraft,
  onOpenTrace,
}: ChatMessageItemProps) {
  if (message.role === "system") {
    return (
      <article className="message message-system">
        <div className="system-pill" role="status">
          <ShieldCheck size={14} aria-hidden="true" />
          <span>{message.content}</span>
        </div>
      </article>
    );
  }

  if (message.role === "user") {
    return (
      <article className="message message-user">
        <div className="user-bubble-wrap">
          <div className="user-bubble">
            <div className="message-content">{message.content}</div>
          </div>
          <div className="message-avatar" aria-hidden="true">
            <UserRound size={16} />
          </div>
        </div>
      </article>
    );
  }

  return (
    <article className="message message-assistant">
      <div className="message-avatar" aria-hidden="true">
        <Salad size={18} />
      </div>
      <div className="message-body">
        <div className="message-meta">
          <strong>NutriPilot</strong>
          {message.isStreaming ? (
            <span className="message-streaming-pill">
              <LoaderCircle className="spin" size={12} />
              {activePhase || "正在思考…"}
            </span>
          ) : null}
        </div>

        <div className="message-content message-content-prose">
          {message.content ? (
            <MarkdownContent content={message.content} streaming={Boolean(message.isStreaming)} />
          ) : (
            <span className="stream-placeholder">{activePhase || "正在理解你的需求…"}</span>
          )}
        </div>

        {message.personalMealOptions?.length ? (
          <PersonalMealOptions
            options={message.personalMealOptions}
            threadId={threadId}
            disabled={interactionsDisabled}
            onReplace={
              isLast
                ? (option) =>
                    onQuickSend(
                      `${option.local_date} ${option.meal_type ? meals[option.meal_type] : "下一餐"}，换一组个人份量建议`,
                    )
                : undefined
            }
          />
        ) : null}

        {message.recommendations?.length ? (
          <div className="recommendation-list">
            {message.recommendations.map((meal, index) => (
              <div className="meal-result" key={String(meal.mealId ?? `${meal.name}-${index}`)}>
                <div className="meal-result-heading">
                  <div className="meal-result-icon">
                    <Utensils size={17} />
                  </div>
                  <div>
                    <span>推荐 {index + 1}</span>
                    <strong>{meal.name}</strong>
                  </div>
                  {meal.calories !== undefined ? (
                    <b title="整道菜的估算热量">{nutrientLabel(meal, "calories_kcal", meal.calories)} kcal</b>
                  ) : null}
                </div>
                <span className="meal-result-basis">整道菜 · 营养估算</span>
                {meal.protein !== undefined || meal.carbs !== undefined || meal.fat !== undefined ? (
                  <div className="nutrition-row">
                    {meal.protein !== undefined ? (
                      <span>蛋白质 {nutrientLabel(meal, "protein_g", meal.protein)}g</span>
                    ) : null}
                    {meal.carbs !== undefined ? (
                      <span>碳水 {nutrientLabel(meal, "carbohydrates_g", meal.carbs)}g</span>
                    ) : null}
                    {meal.fat !== undefined ? <span>脂肪 {nutrientLabel(meal, "fat_g", meal.fat)}g</span> : null}
                  </div>
                ) : null}
              </div>
            ))}
          </div>
        ) : null}

        {message.citations?.length ? (
          <details className="citation-list">
            <summary className="section-inline-label">
              <Quote size={14} />
              回答依据
              <span>{message.citations.length} 条来源</span>
              <ChevronDown size={14} />
            </summary>
            {message.citations.map((citation, index) => (
              <div className="citation-item" key={`${citation.id ?? citation.title}-${index}`}>
                <div>
                  <div className="citation-heading-row">
                    <strong>{citation.title}</strong>
                    {citation.trustLevel === "web_unverified" ? (
                      <span className="citation-trust-badge is-unverified">网络参考（未核验）</span>
                    ) : citation.trustLevel === "external_mcp_unverified" ? (
                      <span className="citation-trust-badge is-unverified">外部工具（未核验）</span>
                    ) : citation.trustLevel === "user_unverified" ? (
                      <span className="citation-trust-badge is-unverified">用户自定义（未核验）</span>
                    ) : null}
                  </div>
                  {citation.source ? <span>{citation.source}</span> : null}
                  {citation.excerpt ? <p>{citation.excerpt}</p> : null}
                </div>
                <div className="citation-aside">
                  {citation.score !== undefined ? (
                    <span title="融合召回与重排序后的排序分，不代表概率">
                      检索分 {citation.score.toFixed(2)}
                    </span>
                  ) : null}
                  {citation.url ? (
                    <a
                      href={citation.url}
                      target="_blank"
                      rel="noopener noreferrer"
                      aria-label={`打开 ${citation.title}`}
                    >
                      <ExternalLink size={15} />
                    </a>
                  ) : null}
                </div>
              </div>
            ))}
          </details>
        ) : null}

        {message.warnings?.length ? (
          <div className="response-warnings">
            {message.warnings.map((warning) => (
              <p key={warning}>
                <ShieldCheck size={15} />
                {warning}
              </p>
            ))}
          </div>
        ) : null}

        {message.suggestedActions?.length ? (
          <div className="suggested-actions" aria-label="建议的后续操作">
            {message.suggestedActions.map((action) => (
              <button
                key={action}
                type="button"
                onClick={() => {
                  if (quickSendDisabled) {
                    onFillDraft(action);
                  } else {
                    onQuickSend(action);
                  }
                }}
              >
                <ChevronRight size={13} />
                {action}
              </button>
            ))}
          </div>
        ) : null}

        {developerMode && message.traceId ? (
          <button className="trace-link" type="button" onClick={() => onOpenTrace(message.traceId!)}>
            <Activity size={14} />
            查看执行记录
          </button>
        ) : null}
      </div>
    </article>
  );
}
