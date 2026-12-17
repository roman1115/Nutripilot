import { nutrients, rangeText } from "./types";
import type { Range } from "./types";

const RING_RADIUS = 56;
const RING_CIRCUMFERENCE = 2 * Math.PI * RING_RADIUS;

export function rangeMidpoint(range: Range): number | null {
  const low = Number(range.lower);
  const high = Number(range.upper);
  if (!Number.isFinite(low) || !Number.isFinite(high)) return null;
  return (low + high) / 2;
}

export function computeProgressRatio(value: Range | null, target: Range | null): number | null {
  if (!value || !target) return null;
  const actualMid = rangeMidpoint(value);
  const targetMid = rangeMidpoint(target);
  if (actualMid === null || targetMid === null || targetMid <= 0) return null;
  return Math.min(Math.max(actualMid / targetMid, 0), 1);
}

const comparisonText: Record<string, string> = {
  within: "在目标内",
  below: "低于目标",
  above: "高于目标",
  overlap: "与目标交叉",
  not_comparable: "暂不可比",
};

export function CalorieRingGauge({
  value,
  target,
  complete,
  partial,
  knownCount = 0,
  totalCount = 0,
  comparisonStatus,
  dayStatus,
  mode,
}: {
  value: Range | null;
  target: Range | null;
  complete: boolean;
  partial: boolean;
  knownCount?: number;
  totalCount?: number;
  comparisonStatus?: string;
  dayStatus?: string;
  mode: "day" | "week";
}) {
  const ratio = mode === "day" ? computeProgressRatio(value, target) : null;
  const isRangeEstimated = Boolean(value && value.lower !== value.upper);
  const statusText = partial
    ? `已知小计 · ${knownCount}/${totalCount} 项有依据`
    : mode === "week"
      ? "本周已知小计"
      : complete
        ? "已记录总量"
        : "营养资料不足";

  const strokeColor =
    comparisonStatus === "above"
      ? "var(--red)"
      : comparisonStatus === "overlap" || partial
        ? "var(--accent)"
        : "var(--green)";

  const dashOffset = ratio !== null ? RING_CIRCUMFERENCE * (1 - ratio) : RING_CIRCUMFERENCE;
  const badgeText =
    dayStatus === "open"
      ? "未声明完整"
      : comparisonStatus
        ? comparisonText[comparisonStatus] || "已设目标"
        : null;

  return (
    <div className="diet-nutrient nutrient-calories_kcal diet-calorie-hero">
      <div className="diet-ring-wrap">
        <svg className="diet-ring-svg" viewBox="0 0 140 140" aria-hidden="true">
          <circle
            className={ratio === null ? "diet-ring-track is-dashed" : "diet-ring-track"}
            cx="70"
            cy="70"
            r={RING_RADIUS}
            fill="none"
            stroke="#ece7dd"
            strokeWidth="10"
            strokeDasharray={ratio === null ? "4 6" : undefined}
          />
          {ratio !== null && (
            <circle
              className={`diet-ring-progress${partial || isRangeEstimated ? " is-estimated" : ""}`}
              cx="70"
              cy="70"
              r={RING_RADIUS}
              fill="none"
              stroke={strokeColor}
              strokeWidth="10"
              strokeLinecap="round"
              strokeDasharray={RING_CIRCUMFERENCE}
              strokeDashoffset={dashOffset}
              transform="rotate(-90 70 70)"
            />
          )}
        </svg>
        <div className="diet-ring-center">
          <span>
            <i aria-hidden="true" />
            热量
          </span>
          <strong>{rangeText(value, "calories_kcal")}</strong>
        </div>
      </div>

      <small className="diet-calorie-status">{statusText}</small>

      {mode === "day" && (
        <div className="diet-calorie-target">
          {target ? (
            <>
              <span>目标 {rangeText(target, "calories_kcal")}</span>
              {badgeText && (
                <span
                  className={`diet-calorie-badge${
                    comparisonStatus === "above"
                      ? " is-danger"
                      : comparisonStatus === "overlap" || dayStatus === "open"
                        ? " is-warning"
                        : comparisonStatus === "within"
                          ? " is-success"
                          : ""
                  }`}
                >
                  {badgeText}
                </span>
              )}
            </>
          ) : (
            <span className="diet-calorie-target-empty">未设置热量目标</span>
          )}
        </div>
      )}
    </div>
  );
}

export function MacroProgressBar({
  nutrientKey,
  value,
  target,
  statusLabel,
  partial,
  mode,
}: {
  nutrientKey: "protein_g" | "fat_g" | "carbohydrates_g";
  value: Range | null;
  target: Range | null;
  statusLabel: string;
  partial: boolean;
  mode: "day" | "week";
}) {
  const ratio = mode === "day" ? computeProgressRatio(value, target) : null;
  const isRangeEstimated = Boolean(value && value.lower !== value.upper);

  return (
    <div className={`diet-nutrient nutrient-${nutrientKey} diet-macro-card`}>
      <div className="diet-macro-head">
        <span>
          <i aria-hidden="true" />
          {nutrients[nutrientKey].name}
        </span>
        <strong>{rangeText(value, nutrientKey)}</strong>
      </div>
      <div className="diet-macro-track" aria-hidden="true">
        {ratio !== null ? (
          <div
            className={`diet-macro-fill${partial || isRangeEstimated ? " is-estimated" : ""}`}
            style={{ width: `${Math.round(ratio * 100)}%` }}
          />
        ) : (
          <div className="diet-macro-fill is-indeterminate" />
        )}
      </div>
      <div className="diet-macro-meta">
        <small>{statusLabel}</small>
        {target && mode === "day" && <span>目标 {rangeText(target, nutrientKey)}</span>}
      </div>
    </div>
  );
}
