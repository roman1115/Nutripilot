import { useCallback, useEffect, useState } from "react";
import {
  ArchiveRestore,
  ArrowLeft,
  CalendarPlus,
  Edit3,
  ExternalLink,
  RefreshCw,
  Trash2,
  Utensils,
} from "lucide-react";
import { ErrorNotice, LoadingState } from "../../components/Common";
import { PrivateImages } from "./PrivateImages";
import { dietGet, dietWrite, loadPersonalRecipeDetail } from "./api";
import {
  foodKindLabel,
  mealRoles,
  meals,
  nutrientKeys,
  nutrients,
  rangeText,
  scaledRange,
} from "./types";
import type {
  PersonalFood,
  PersonalRecipe,
  PersonalRecipeDetail as PersonalRecipeDetailData,
  PersonalRecipeInput,
  PresetRecipeSelection,
  Preview,
  RecipeIngredientQuantity,
} from "./types";

function isSafeHttpUrl(url: string | null | undefined): url is string {
  if (!url) return false;
  try {
    const parsed = new URL(url);
    return parsed.protocol === "http:" || parsed.protocol === "https:";
  } catch {
    return false;
  }
}

function formatScaledNumber(raw: string, multiplier: number): string {
  const num = Number(raw);
  if (!Number.isFinite(num)) return raw;
  const scaled = Math.round(num * multiplier * 100) / 100;
  return Number.isInteger(scaled) ? String(scaled) : String(scaled);
}

function scaledQuantityLabel(quantity: RecipeIngredientQuantity, multiplier: number): string {
  switch (quantity.kind) {
    case "unknown":
      return `份量未知：${quantity.description}`;
    case "mass":
      return `${formatScaledNumber(quantity.grams, multiplier)} g（${
        ({ raw: "生", cooked: "熟", as_sold: "销售状态", unknown: "生熟未知" } as Record<string, string>)[
          quantity.food_state
        ] || quantity.food_state
      }）`;
    case "mass_range":
      return `${formatScaledNumber(quantity.grams_lower, multiplier)}–${formatScaledNumber(
        quantity.grams_upper,
        multiplier,
      )} g`;
    case "servings":
      return `${formatScaledNumber(quantity.count, multiplier)} 份`;
  }
}

function recipeToInput(recipe: PersonalRecipe, updatedVersions?: Map<string, number>): PersonalRecipeInput {
  const payload: PersonalRecipeInput = {
    name: recipe.name,
    aliases: recipe.aliases,
    description: recipe.description,
    meal_types: recipe.meal_types,
    meal_role: recipe.meal_role,
    cuisines: recipe.cuisines,
    tags: recipe.tags,
    nutrition_mode: recipe.nutrition_mode,
    ingredients: recipe.ingredients.map((item) => {
      const nextFood =
        item.food_ref.kind === "personal_food" && updatedVersions?.has(item.food_ref.id)
          ? {
              kind: "personal_food" as const,
              id: item.food_ref.id,
              version: updatedVersions.get(item.food_ref.id)!,
            }
          : item.food_ref;
      return {
        client_item_key: item.client_item_key,
        name: item.name_snapshot,
        quantity_text: item.quantity_text,
        food: nextFood,
        quantity: item.quantity,
        consumed: item.consumed,
        ...(item.exclusion_reason ? { exclusion_reason: item.exclusion_reason } : {}),
        optional: item.optional,
      };
    }),
    steps: recipe.steps.map((step) => ({
      instruction: step.instruction,
      ...(step.duration_minutes !== null ? { duration_minutes: step.duration_minutes } : {}),
      ...(step.note ? { note: step.note } : {}),
    })),
    allergens: recipe.allergens,
    provenance: {
      origin: recipe.provenance.origin,
      source_note: recipe.provenance.source_note,
      ...(recipe.provenance.source_recipe_id
        ? { source_recipe_id: recipe.provenance.source_recipe_id }
        : {}),
      ...(recipe.provenance.source_uri ? { source_uri: recipe.provenance.source_uri } : {}),
      ...(recipe.provenance.license ? { license: recipe.provenance.license } : {}),
    },
    media_ids: recipe.media_ids,
  };
  if (recipe.prep_minutes !== null) payload.prep_minutes = recipe.prep_minutes;
  if (recipe.yield_servings !== null) payload.yield_servings = recipe.yield_servings;
  if (recipe.serving_label !== null) payload.serving_label = recipe.serving_label;
  if (recipe.yield_cooked_grams !== null) payload.yield_cooked_grams = recipe.yield_cooked_grams;
  if (recipe.nutrition_mode === "user_reported") {
    payload.reported_nutrients = Object.fromEntries(
      nutrientKeys.map((key) => [key, recipe.evidence.nutrients[key].value]),
    ) as PersonalRecipeInput["reported_nutrients"];
  }
  return payload;
}

export function PersonalRecipeDetail({
  recipeId,
  online,
  revision,
  onBack,
  onEdit,
  onLogIntake,
  onAddToPlan,
  onPreview,
}: {
  recipeId: string;
  online: boolean;
  revision: number;
  onBack: () => void;
  onEdit: (recipe: PersonalRecipe, staleNotice?: string) => void;
  onLogIntake: (preset: PresetRecipeSelection) => void;
  onAddToPlan: (preset: PresetRecipeSelection) => void;
  onPreview: (preview: Preview) => void;
}) {
  const [detail, setDetail] = useState<PersonalRecipeDetailData | null>(null);
  const [loading, setLoading] = useState(true);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [multiplier, setMultiplier] = useState<0.5 | 1 | 2>(1);

  const load = useCallback(async () => {
    setLoading(true);
    setError(null);
    try {
      setDetail(await loadPersonalRecipeDetail(recipeId));
    } catch (caught) {
      setError(caught instanceof Error ? caught.message : "读取食谱详情失败");
    } finally {
      setLoading(false);
    }
  }, [recipeId]);

  useEffect(() => {
    void load();
  }, [load, revision]);

  const lifecycle = async (action: "delete" | "restore") => {
    if (!detail) return;
    setBusy(true);
    setError(null);
    try {
      onPreview(
        await dietWrite<Preview>(
          "/previews",
          {
            operation: `personal_recipe_${action}`,
            arguments: { action, recipe_id: detail.recipe.id, base_version: detail.recipe.version },
          },
          detail.recipe.version,
        ),
      );
    } catch (caught) {
      setError(caught instanceof Error ? caught.message : "操作失败");
    } finally {
      setBusy(false);
    }
  };

  const syncStale = async () => {
    if (!detail) return;
    const stale = detail.compliance.stale_ingredients;
    if (stale.some((item) => item.reason !== "updated")) {
      onEdit(
        detail.recipe,
        "存在已删除或永久清除的个人食物原料，请在下方替换后重新生成版本预览。",
      );
      return;
    }
    setBusy(true);
    setError(null);
    try {
      const updatedVersions = new Map<string, number>();
      for (const item of stale) {
        const latest = await dietGet<PersonalFood>(`/foods/${encodeURIComponent(item.food_id)}`);
        updatedVersions.set(item.food_id, latest.version);
      }
      const input = recipeToInput(detail.recipe, updatedVersions);
      onPreview(
        await dietWrite<Preview>(
          "/previews",
          {
            operation: "personal_recipe_update",
            arguments: {
              action: "update",
              recipe_id: detail.recipe.id,
              base_version: detail.recipe.version,
              data: input,
            },
          },
          detail.recipe.version,
        ),
      );
    } catch (caught) {
      setError(caught instanceof Error ? caught.message : "同步原料失败");
    } finally {
      setBusy(false);
    }
  };

  if (loading) return <LoadingState label="正在读取私人食谱" />;
  if (error && !detail) {
    return (
      <div className="diet-recipe-detail">
        <button type="button" className="button button-secondary" onClick={onBack}>
          <ArrowLeft size={16} />
          返回列表
        </button>
        <ErrorNotice message={error} />
      </div>
    );
  }
  if (!detail) return null;

  const { recipe, compliance } = detail;
  const preset: PresetRecipeSelection = {
    id: recipe.id,
    version: recipe.version,
    name: recipe.name,
    yield_servings: recipe.yield_servings,
    serving_evidence_id: recipe.evidence.serving_evidence_id,
  };
  const perServingFactor =
    recipe.yield_servings && Number(recipe.yield_servings) > 0
      ? 1 / Number(recipe.yield_servings)
      : null;

  return (
    <article className="diet-recipe-detail" aria-label={recipe.name}>
      <div className="diet-recipe-detail-topbar">
        <button type="button" className="button button-secondary" onClick={onBack}>
          <ArrowLeft size={16} />
          返回列表
        </button>
        <div className="diet-event-actions">
          <button
            type="button"
            className="button button-secondary"
            disabled={!online || busy || !!recipe.deleted_at}
            onClick={() => onLogIntake(preset)}
          >
            <Utensils size={16} />
            记入饮食
          </button>
          <button
            type="button"
            className="button button-secondary"
            disabled={!online || busy || !!recipe.deleted_at}
            onClick={() => onAddToPlan(preset)}
          >
            <CalendarPlus size={16} />
            加入餐单
          </button>
          {recipe.deleted_at ? (
            <button
              type="button"
              className="button button-primary"
              disabled={!online || busy}
              onClick={() => void lifecycle("restore")}
            >
              <ArchiveRestore size={16} />
              恢复食谱
            </button>
          ) : (
            <>
              <button
                type="button"
                className="button button-secondary"
                disabled={!online || busy}
                onClick={() => onEdit(recipe)}
              >
                <Edit3 size={16} />
                编辑食谱
              </button>
              <button
                type="button"
                className="button button-danger"
                disabled={!online || busy}
                onClick={() => void lifecycle("delete")}
              >
                <Trash2 size={16} />
                删除食谱
              </button>
            </>
          )}
        </div>
      </div>

      {error && <ErrorNotice message={error} />}

      <header className="diet-recipe-hero">
        <div className="diet-recipe-hero-copy">
          <div className="diet-recipe-hero-title">
            <h2>{recipe.name}</h2>
            <span className="diet-recipe-version">v{recipe.version}</span>
          </div>
          <div className="diet-recipe-hero-meta">
            <span>{mealRoles[recipe.meal_role]}</span>
            <span>{recipe.meal_types.map((m) => meals[m]).join(" / ")}</span>
            {recipe.prep_minutes !== null && <span>约 {recipe.prep_minutes} 分钟</span>}
            {recipe.yield_servings && (
              <span>
                整批 {recipe.yield_servings} 份
                {recipe.serving_label ? `（${recipe.serving_label}）` : ""}
              </span>
            )}
            {recipe.yield_cooked_grams && <span>参考成菜熟重 {recipe.yield_cooked_grams} g</span>}
          </div>
          {recipe.description && <p className="diet-recipe-description">{recipe.description}</p>}
          <div className="diet-recipe-badges">
            <span className="diet-recipe-badge">
              {recipe.nutrition_mode === "ingredient_calculated" ? "原料汇总估算" : "本人手填整批"}
            </span>
            <span className="diet-recipe-badge">
              {compliance.eligible_for_auto_recommendation ? "可参与自动推荐" : "仅自用/需复核"}
            </span>
            {compliance.has_unverified_allergens && (
              <span className="diet-recipe-badge is-warning">过敏原未核验</span>
            )}
            {recipe.deleted_at && <span className="diet-recipe-badge is-danger">已删除</span>}
          </div>
        </div>
        {recipe.media_ids.length > 0 && (
          <div className="diet-recipe-hero-media">
            <PrivateImages ids={recipe.media_ids} />
          </div>
        )}
      </header>

      {compliance.stale_ingredients.length > 0 && (
        <div className="diet-warning diet-recipe-stale" role="status">
          <strong>检测到引用原料版本漂移</strong>
          <ul>
            {compliance.stale_ingredients.map((item) => (
              <li key={item.client_item_key}>
                {item.name_snapshot}（冻结 v{item.frozen_version} ·{" "}
                {item.reason === "updated"
                  ? `个人食物已更新至 v${item.current_version}`
                  : item.reason === "deleted"
                    ? "引用的个人食物已被软删除"
                    : "引用的个人食物已被永久清除"}
                ）
              </li>
            ))}
          </ul>
          {!recipe.deleted_at && (
            <button
              type="button"
              className="button button-secondary"
              disabled={!online || busy}
              onClick={() => void syncStale()}
            >
              <RefreshCw size={15} />
              同步最新原料
            </button>
          )}
        </div>
      )}

      {compliance.review_warnings.map((warning) => (
        <p className="diet-warning" key={warning}>
          {warning}
        </p>
      ))}

      <div className="diet-recipe-body">
        <div className="diet-recipe-side">
          <section className="diet-recipe-section diet-recipe-card-panel">
            <div className="diet-section-heading">
              <h3>原料清单（烹饪换算）</h3>
              <div className="diet-segment diet-recipe-multiplier" aria-label="烹饪批量倍率">
                {([0.5, 1, 2] as const).map((factor) => (
                  <button
                    key={factor}
                    type="button"
                    aria-pressed={multiplier === factor}
                    onClick={() => setMultiplier(factor)}
                  >
                    {factor}x
                  </button>
                ))}
              </div>
            </div>
            <p className="muted">
              当前按 {multiplier}x 展示（仅作本次做饭参考换算，不修改已保存食谱）。
            </p>
            <ul className="diet-recipe-ingredient-list">
              {recipe.ingredients.map((item) => (
                <li key={item.client_item_key}>
                  <div>
                    <strong>
                      {item.name_snapshot}
                      {item.optional ? "（可选）" : ""}
                      {!item.consumed ? "（不计入食用）" : ""}
                    </strong>
                    <small className="muted">
                      原文：{item.quantity_text} · 换算：{scaledQuantityLabel(item.quantity, multiplier)} ·{" "}
                      {foodKindLabel[item.food_ref.kind]}
                      {!item.consumed && item.exclusion_reason ? ` · 原因：${item.exclusion_reason}` : ""}
                    </small>
                  </div>
                  <span className="diet-recipe-ingredient-kcal">
                    {rangeText(
                      scaledRange(item.nutrition_snapshot.calories_kcal.value, multiplier),
                      "calories_kcal",
                    )}
                  </span>
                </li>
              ))}
            </ul>
          </section>

          <section className="diet-recipe-section diet-recipe-card-panel">
            <h3>营养估算与依据</h3>
            <dl className="diet-recipe-nutrition-grid">
              {nutrientKeys.map((key) => {
                const batchVal = scaledRange(recipe.evidence.nutrients[key].value, multiplier);
                const perServingVal =
                  perServingFactor !== null
                    ? scaledRange(recipe.evidence.nutrients[key].value, perServingFactor)
                    : null;
                return (
                  <div className={`diet-nutrient nutrient-${key} diet-recipe-nutrition-cell`} key={key}>
                    <dt>
                      <span>
                        <i aria-hidden="true" />
                        {nutrients[key].name}
                      </span>
                    </dt>
                    <dd>
                      <strong>
                        整批（{multiplier}x）：{rangeText(batchVal, key)}
                      </strong>
                      {perServingFactor !== null && (
                        <small className="muted">单份（1x）：{rangeText(perServingVal, key)}</small>
                      )}
                      {recipe.evidence.nutrients[key].value === null && (
                        <small className="muted">
                          已核算 {compliance.known_ingredient_counts[key]}/
                          {compliance.total_consumed_ingredients} 项小计{" "}
                          {rangeText(
                            scaledRange(compliance.known_subtotals[key], multiplier),
                            key,
                          )}
                        </small>
                      )}
                    </dd>
                  </div>
                );
              })}
            </dl>
            <p className="muted diet-recipe-calc-note">{recipe.evidence.calculation_note}</p>
          </section>
        </div>

        <div className="diet-recipe-main">
          <section className="diet-recipe-section diet-recipe-card-panel">
            <h3>制作步骤</h3>
            <ol className="diet-recipe-steps">
              {recipe.steps.map((step, index) => (
                <li key={step.position}>
                  <span className="diet-recipe-step-num" aria-hidden="true">
                    {index + 1}
                  </span>
                  <div className="diet-recipe-step-body">
                    <p>{step.instruction}</p>
                    {(step.duration_minutes !== null || step.note) && (
                      <small className="muted">
                        {step.duration_minutes !== null ? `约 ${step.duration_minutes} 分钟` : ""}
                        {step.duration_minutes !== null && step.note ? " · " : ""}
                        {step.note || ""}
                      </small>
                    )}
                  </div>
                </li>
              ))}
            </ol>
          </section>

          <section className="diet-recipe-section diet-recipe-card-panel">
            <h3>过敏原与来源</h3>
            {recipe.allergens.length > 0 ? (
              <ul className="diet-recipe-allergen-list">
                {recipe.allergens.map((fact) => (
                  <li key={fact.name}>
                    <span
                      className={`diet-recipe-badge${
                        fact.state === "known_present"
                          ? " is-warning"
                          : fact.state === "unknown"
                            ? ""
                            : ""
                      }`}
                    >
                      {fact.name}：
                      {({ known_present: "含有", known_absent: "明确不含", unknown: "未知" })[
                        fact.state
                      ] || "未知"}
                    </span>
                    {fact.explanation && <small className="muted">{fact.explanation}</small>}
                  </li>
                ))}
              </ul>
            ) : (
              <p className="muted">未显式登记食谱级过敏原结论；不涵括制作过程交叉接触。</p>
            )}
            <div className="diet-recipe-provenance">
              <p className="muted">
                来源：
                {
                  ({
                    original: "本人原创",
                    adapted_catalog: "改编自公共菜谱",
                    personal_note: "个人笔记整理",
                  })[recipe.provenance.origin]
                }
                {recipe.provenance.source_note ? ` · ${recipe.provenance.source_note}` : ""}
                {recipe.provenance.license ? ` · 授权：${recipe.provenance.license}` : ""}
              </p>
              {isSafeHttpUrl(recipe.provenance.source_uri) && (
                <a href={recipe.provenance.source_uri} target="_blank" rel="noreferrer">
                  查看原公共菜谱出处 <ExternalLink size={14} />
                </a>
              )}
            </div>
          </section>
        </div>
      </div>
    </article>
  );
}
