import { Check, LoaderCircle, RotateCcw, ShieldCheck, X } from "lucide-react";
import { asArray, asRecord, firstNumber, normalizeNutrientRanges, nutrientLabel } from "../../lib/format";
import type { PendingConfirmation } from "../../types";
import { ChatDietPreview } from "../diet/ChatDietPreview";
import {
  memoryActionLabels,
  memoryCategoryLabels,
  profileFieldLabels,
  profileOpLabels,
} from "./chatUtils";

interface InlineConfirmationCardProps {
  pendingConfirmation: PendingConfirmation;
  confirmationBusy: boolean;
  isSending: boolean;
  verifiedDietPreview: string | null;
  onVerifiedDietPreview: (hash: string | null) => void;
  onConfirm: (approved: boolean) => void;
  onReplacePlan: () => void;
}

export function InlineConfirmationCard({
  pendingConfirmation,
  confirmationBusy,
  isSending,
  verifiedDietPreview,
  onVerifiedDietPreview,
  onConfirm,
  onReplacePlan,
}: InlineConfirmationCardProps) {
  const confirmDisabled =
    confirmationBusy ||
    (pendingConfirmation.operation === "diet_preview" &&
      verifiedDietPreview !== String(pendingConfirmation.payload?.content_hash));

  return (
    <div className="inline-confirmation-wrap">
      <section className="confirmation-panel" aria-label="待确认操作">
        <div className="confirmation-title">
          <div className="confirmation-icon" aria-hidden="true">
            <ShieldCheck size={17} />
          </div>
          <div>
            <span>需要你的确认</span>
            <strong>{pendingConfirmation.title}</strong>
          </div>
        </div>

        <p>{pendingConfirmation.description}</p>

        {pendingConfirmation.operation === "diet_preview" ? (
          <ChatDietPreview
            id={String(pendingConfirmation.payload?.preview_id)}
            version={Number(pendingConfirmation.payload?.preview_version)}
            hash={String(pendingConfirmation.payload?.content_hash)}
            onVerified={onVerifiedDietPreview}
            onReplace={onReplacePlan}
            busy={confirmationBusy || isSending}
          />
        ) : pendingConfirmation.mealPreview?.length ? (
          <div className="confirmation-meals">
            <p>所选整菜营养合计，不代表个人摄入量，不评定每日营养目标。</p>
            {asArray(asRecord(pendingConfirmation.payload?.quality).daily_totals).map((value) => {
              const day = asRecord(value);
              const totals = { nutrientRanges: normalizeNutrientRanges(day.nutrient_ranges) };
              return (
                <p key={String(day.date)}>
                  {String(day.date)} 整菜合计：{" "}
                  {nutrientLabel(totals, "calories_kcal", firstNumber(day.calories_kcal))} kcal ·{" "}
                  {nutrientLabel(totals, "protein_g", firstNumber(day.protein_g))} g 蛋白质
                </p>
              );
            })}
            <details className="plan-preview">
              <summary>餐单明细（{pendingConfirmation.mealPreview.length} 餐）</summary>
              <ol>
                {pendingConfirmation.mealPreview.map((meal, index) => (
                  <li key={`${meal.date}-${meal.mealType}-${index}`}>
                    <span>
                      {meal.date} ·{" "}
                      {({ breakfast: "早餐", lunch: "午餐", dinner: "晚餐", snack: "加餐" } as Record<
                        string,
                        string
                      >)[meal.mealType || ""] || "餐食"}
                    </span>
                    <strong>{meal.mealName}</strong>
                    <span>
                      {meal.servingSize || "整道菜"} ·{" "}
                      {nutrientLabel(meal, "calories_kcal", meal.calories)} kcal · 蛋白质{" "}
                      {nutrientLabel(meal, "protein_g", meal.protein)} g
                    </span>
                    {meal.sourceUri ? (
                      <a href={meal.sourceUri} target="_blank" rel="noreferrer">
                        菜谱来源
                      </a>
                    ) : null}
                  </li>
                ))}
              </ol>
            </details>
          </div>
        ) : pendingConfirmation.operation === "update_user_profile" ? (
          <div className="confirmation-diff-list">
            {asArray(pendingConfirmation.payload?.operations).length ? (
              asArray(pendingConfirmation.payload?.operations).map((rawOp, idx) => {
                const op = asRecord(rawOp);
                const fieldKey = String(op.field || "");
                const opType = String(op.op || "set");
                const rawVals = op.values;
                const valueText = Array.isArray(rawVals)
                  ? rawVals.map(String).join("、")
                  : rawVals !== undefined && rawVals !== null
                    ? String(rawVals)
                    : "（清空）";
                return (
                  <div className="confirmation-diff-item" key={`${fieldKey}-${idx}`}>
                    <span className="status-badge status-neutral">
                      {profileOpLabels[opType] || opType}
                    </span>
                    <strong>{profileFieldLabels[fieldKey] || fieldKey}</strong>
                    <span>{valueText}</span>
                  </div>
                );
              })
            ) : (
              Object.entries(pendingConfirmation.payload || {})
                .filter(([key]) => key !== "expected_version")
                .map(([key, value]) => (
                  <div className="confirmation-diff-item" key={key}>
                    <strong>{profileFieldLabels[key] || key}</strong>
                    <span>{Array.isArray(value) ? value.join("、") : String(value)}</span>
                  </div>
                ))
            )}
          </div>
        ) : pendingConfirmation.operation === "manage_user_memory" ? (
          <div className="confirmation-diff-list">
            <div className="confirmation-diff-item">
              <span className="status-badge status-running">
                {memoryActionLabels[String(pendingConfirmation.payload?.action || "add")] ||
                  String(pendingConfirmation.payload?.action || "add")}
              </span>
              {pendingConfirmation.payload?.category ? (
                <span className="status-badge status-neutral">
                  {memoryCategoryLabels[String(pendingConfirmation.payload.category)] ||
                    String(pendingConfirmation.payload.category)}
                </span>
              ) : null}
            </div>
            {pendingConfirmation.payload?.content ? (
              <p className="memory-preview-content">{String(pendingConfirmation.payload.content)}</p>
            ) : null}
          </div>
        ) : pendingConfirmation.payload && Object.keys(pendingConfirmation.payload).length ? (
          <dl className="confirmation-payload">
            {Object.entries(pendingConfirmation.payload)
              .slice(0, 6)
              .map(([key, value]) => (
                <div key={key}>
                  <dt>{key}</dt>
                  <dd>{typeof value === "string" ? value : JSON.stringify(value)}</dd>
                </div>
              ))}
          </dl>
        ) : null}

        <div className="confirmation-actions">
          <button
            className="button button-primary"
            type="button"
            onClick={() => onConfirm(true)}
            disabled={confirmDisabled}
          >
            {confirmationBusy ? <LoaderCircle className="spin" size={15} /> : <Check size={15} />}
            确认执行
          </button>
          {pendingConfirmation.operation === "create_meal_plan" ? (
            <button
              className="button button-secondary"
              type="button"
              onClick={onReplacePlan}
              disabled={confirmationBusy || isSending}
            >
              <RotateCcw size={15} />
              换一批菜品
            </button>
          ) : null}
          <button
            className="button button-secondary"
            type="button"
            onClick={() => onConfirm(false)}
            disabled={confirmationBusy}
          >
            <X size={15} />
            拒绝
          </button>
        </div>
      </section>
    </div>
  );
}
