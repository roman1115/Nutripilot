import { ChevronDown, Target as TargetIcon } from "lucide-react";
import { CalorieRingGauge, MacroProgressBar } from "./NutritionGauge";
import { goalKeys, nutrientKeys, nutrients, rangeText } from "./types";
import type { DayAnalysis, Nutrient, Target, WeekAnalysis } from "./types";

const macroKeys = ["protein_g", "fat_g", "carbohydrates_g"] as const;

export function NutritionOverview({ analysis, activeTarget, onEditTarget }: {
  analysis: DayAnalysis | WeekAnalysis;
  activeTarget?: Target | null;
  onEditTarget: () => void;
}) {
  const day = "actual" in analysis ? analysis : null;
  const week = "days" in analysis ? analysis : null;
  const incomplete = day && nutrientKeys.some((key) => !day.actual.nutrients[key].complete);

  const metricValues = (key: Nutrient) => {
    const total = day?.actual.nutrients[key];
    const partial = Boolean(total && !total.complete && total.known_item_count > 0);
    const value = total
      ? total.total || (partial ? total.known_subtotal : null)
      : week!.recorded_days ? week!.nutrients[key].known_subtotal : null;
    const statusLabel = partial
      ? `已知小计 · ${total!.known_item_count}/${total!.total_item_count} 项有依据`
      : week
        ? "本周已知小计"
        : total?.complete
          ? "已记录总量"
          : "营养资料不足";
    return { total, partial, value, statusLabel };
  };

  const extraMetric = (key: "fiber_g" | "sodium_mg") => {
    const { value, statusLabel } = metricValues(key);
    return (
      <div className={`diet-nutrient nutrient-${key} diet-extra-card`} key={key}>
        <span><i aria-hidden="true" />{nutrients[key].name}</span>
        <strong>{rangeText(value, key)}</strong>
        <small>{statusLabel}</small>
      </div>
    );
  };

  const calories = metricValues("calories_kcal");

  return (
    <aside className="diet-nutrition" aria-label="营养汇总">
      <div className="diet-panel-heading">
        <h2>{week ? "本周营养" : "当日营养"}</h2>
        <button className="icon-button" title="营养目标" aria-label="营养目标" onClick={onEditTarget}>
          <TargetIcon size={17} />
        </button>
      </div>
      {incomplete && <p className="diet-summary-note">部分营养未知，当前仅计入有依据的数据。</p>}
      <div className="diet-summary">
        <CalorieRingGauge
          value={calories.value}
          target={day ? activeTarget?.goals.calories_kcal ?? null : null}
          complete={Boolean(calories.total?.complete)}
          partial={calories.partial}
          knownCount={calories.total?.known_item_count}
          totalCount={calories.total?.total_item_count}
          comparisonStatus={day?.target_comparison.calories_kcal?.status}
          dayStatus={day?.actual.day_status}
          mode={week ? "week" : "day"}
        />
        <div className="diet-macro-list">
          {macroKeys.map((key) => {
            const { value, statusLabel, partial } = metricValues(key);
            return (
              <MacroProgressBar
                key={key}
                nutrientKey={key}
                value={value}
                target={day ? activeTarget?.goals[key] ?? null : null}
                statusLabel={statusLabel}
                partial={partial}
                mode={week ? "week" : "day"}
              />
            );
          })}
        </div>
      </div>
      <details className="diet-disclosure diet-nutrition-details">
        <summary>更多营养与计划对比<ChevronDown size={16} aria-hidden="true" /></summary>
        <div className="diet-extra-nutrients">{extraMetric("fiber_g")}{extraMetric("sodium_mg")}</div>
        {day && <dl className="diet-comparison">
          {nutrientKeys.map((key) => {
            const comparison = goalKeys.includes(key as typeof goalKeys[number])
              ? day.target_comparison[key as typeof goalKeys[number]]
              : null;
            const status = comparison?.reason === "target_unknown" ? "未设置目标"
              : day.actual.day_status === "open" ? "尚未声明记录完整"
              : comparison?.status === "not_comparable" ? "数据不足，不能比较"
              : ({ within: "在目标区间内", below: "低于目标区间", above: "高于目标区间", overlap: "与目标区间交叉" } as Record<string, string>)[comparison?.status || ""] || "不设目标";
            return <div key={key}><dt>{nutrients[key].name}</dt><dd>计划 {rangeText(day.planned.nutrients[key].total, key)}<small>{status}</small></dd></div>;
          })}
        </dl>}
      </details>
      {week && <div className="diet-week-details">
        <div className="diet-week-coverage"><span>已记录 <strong>{week.recorded_days}/{week.covered_days}</strong> 天</span><span>完整声明 <strong>{week.complete_days}/{week.covered_days}</strong> 天</span></div>
        <dl>
          <div><dt>已记录日均：</dt><dd>{rangeText(week.nutrients.calories_kcal.recorded_day_average, "calories_kcal")}</dd></div>
          <div><dt>完整日均：</dt><dd>{rangeText(week.nutrients.calories_kcal.complete_day_average, "calories_kcal")}</dd></div>
          <div><dt>自然周日均：</dt><dd>{rangeText(week.nutrients.calories_kcal.seven_day_average, "calories_kcal")}</dd></div>
        </dl>
      </div>}
    </aside>
  );
}
