import { useEffect, useRef, useState } from "react";
import {
  ArrowDown,
  ArrowUp,
  Calculator,
  Eye,
  ImagePlus,
  LoaderCircle,
  Plus,
  Search,
  Trash2,
  X,
} from "lucide-react";
import { ErrorNotice } from "../../components/Common";
import { PrivateImages } from "./PrivateImages";
import {
  calculatePersonalRecipePreview,
  dietGet,
  dietWrite,
  uploadRecipeImages,
} from "./api";
import {
  foodKindLabel,
  mealRoles,
  meals,
  nutrientKeys,
  nutrients,
  rangeText,
} from "./types";
import type {
  AllergenFact,
  FoodHit,
  MealRole,
  MealType,
  Nutrient,
  Page,
  PersonalRecipe,
  PersonalRecipeCalculationPreview,
  PersonalRecipeIngredientInput,
  PersonalRecipeInput,
  PersonalRecipeProvenance,
  Preview,
  RecipeIngredientFood,
  RecipeIngredientQuantity,
  RecipeNutritionMode,
  RecipeStepInput,
} from "./types";

interface EditableIngredient {
  client_item_key: string;
  name: string;
  quantity_text: string;
  food: RecipeIngredientFood;
  quantity: RecipeIngredientQuantity;
  consumed: boolean;
  exclusion_reason: string;
  optional: boolean;
  servingEvidence?: string;
}

interface EditableStep {
  key: string;
  instruction: string;
  duration_minutes: string;
  note: string;
}

function makeKey(prefix: string): string {
  return `${prefix}${crypto.randomUUID().replaceAll("-", "").slice(0, 14)}`;
}

function emptyIngredient(): EditableIngredient {
  return {
    client_item_key: makeKey("ing_"),
    name: "",
    quantity_text: "",
    food: { kind: "unknown", name: "" },
    quantity: { kind: "unknown", description: "适量" },
    consumed: true,
    exclusion_reason: "",
    optional: false,
  };
}

function emptyStep(): EditableStep {
  return { key: makeKey("step_"), instruction: "", duration_minutes: "", note: "" };
}

function splitTags(raw: string, limit: number): string[] {
  return raw
    .split(/[,，、;；]/)
    .map((item) => item.trim())
    .filter(Boolean)
    .slice(0, limit);
}

function initialIngredientsFrom(
  recipe?: PersonalRecipe,
  initialInput?: PersonalRecipeInput,
): EditableIngredient[] {
  if (recipe) {
    return recipe.ingredients.map((item) => ({
      client_item_key: item.client_item_key,
      name: item.name_snapshot,
      quantity_text: item.quantity_text,
      food: item.food_ref,
      quantity: item.quantity,
      consumed: item.consumed,
      exclusion_reason: item.exclusion_reason || "",
      optional: item.optional,
      servingEvidence:
        item.quantity.kind === "servings" ? item.quantity.serving_evidence_id : undefined,
    }));
  }
  if (initialInput) {
    return initialInput.ingredients.map((item) => ({
      client_item_key: item.client_item_key,
      name: item.name || (item.food.kind === "unknown" ? item.food.name : ""),
      quantity_text: item.quantity_text,
      food: item.food,
      quantity: item.quantity,
      consumed: item.consumed,
      exclusion_reason: item.exclusion_reason || "",
      optional: item.optional,
      servingEvidence:
        item.quantity.kind === "servings" ? item.quantity.serving_evidence_id : undefined,
    }));
  }
  return [emptyIngredient()];
}

function initialStepsFrom(
  recipe?: PersonalRecipe,
  initialInput?: PersonalRecipeInput,
): EditableStep[] {
  if (recipe) {
    return recipe.steps.map((step) => ({
      key: makeKey("step_"),
      instruction: step.instruction,
      duration_minutes: step.duration_minutes !== null ? String(step.duration_minutes) : "",
      note: step.note || "",
    }));
  }
  if (initialInput) {
    return initialInput.steps.map((step) => ({
      key: makeKey("step_"),
      instruction: step.instruction,
      duration_minutes: step.duration_minutes !== undefined ? String(step.duration_minutes) : "",
      note: step.note || "",
    }));
  }
  return [emptyStep()];
}

export function PersonalRecipeEditor({
  recipe,
  initialInput,
  staleNotice,
  onClose,
  onPreview,
}: {
  recipe?: PersonalRecipe;
  initialInput?: PersonalRecipeInput;
  staleNotice?: string;
  onClose: () => void;
  onPreview: (preview: Preview) => void;
}) {
  const dialog = useRef<HTMLDialogElement>(null);
  const submitKey = useRef(crypto.randomUUID());

  const [name, setName] = useState(recipe?.name || initialInput?.name || "");
  const [aliasesText, setAliasesText] = useState(
    (recipe?.aliases || initialInput?.aliases || []).join("、"),
  );
  const [description, setDescription] = useState(
    recipe?.description || initialInput?.description || "",
  );
  const [mealTypes, setMealTypes] = useState<MealType[]>(
    recipe?.meal_types || initialInput?.meal_types || ["lunch"],
  );
  const [mealRole, setMealRole] = useState<MealRole>(
    recipe?.meal_role || initialInput?.meal_role || "dish",
  );
  const [cuisinesText, setCuisinesText] = useState(
    (recipe?.cuisines || initialInput?.cuisines || []).join("、"),
  );
  const [tagsText, setTagsText] = useState((recipe?.tags || initialInput?.tags || []).join("、"));
  const [prepMinutes, setPrepMinutes] = useState(
    recipe?.prep_minutes !== null && recipe?.prep_minutes !== undefined
      ? String(recipe.prep_minutes)
      : initialInput?.prep_minutes !== undefined
        ? String(initialInput.prep_minutes)
        : "",
  );
  const [yieldServings, setYieldServings] = useState(
    recipe?.yield_servings || initialInput?.yield_servings || "",
  );
  const [servingLabel, setServingLabel] = useState(
    recipe?.serving_label || initialInput?.serving_label || "",
  );
  const [yieldCookedGrams, setYieldCookedGrams] = useState(
    recipe?.yield_cooked_grams || initialInput?.yield_cooked_grams || "",
  );
  const [nutritionMode, setNutritionMode] = useState<RecipeNutritionMode>(
    recipe?.nutrition_mode || initialInput?.nutrition_mode || "ingredient_calculated",
  );
  const [ingredients, setIngredients] = useState<EditableIngredient[]>(() =>
    initialIngredientsFrom(recipe, initialInput),
  );
  const [steps, setSteps] = useState<EditableStep[]>(() => initialStepsFrom(recipe, initialInput));
  const [reported, setReported] = useState<
    Record<Nutrient, { known: boolean; lower: string; upper: string }>
  >(() =>
    Object.fromEntries(
      nutrientKeys.map((key) => {
        const val =
          recipe?.nutrition_mode === "user_reported"
            ? recipe.evidence.nutrients[key].value
            : initialInput?.reported_nutrients?.[key] || null;
        return [key, { known: !!val, lower: val?.lower || "", upper: val?.upper || "" }];
      }),
    ) as Record<Nutrient, { known: boolean; lower: string; upper: string }>,
  );
  const [allergens, setAllergens] = useState<AllergenFact[]>(
    recipe?.allergens || initialInput?.allergens || [],
  );
  const [provenance, setProvenance] = useState<PersonalRecipeProvenance>(
    recipe?.provenance ||
      initialInput?.provenance || {
        origin: "original",
        source_note: "",
      },
  );
  const [mediaIds, setMediaIds] = useState<string[]>(
    recipe?.media_ids || initialInput?.media_ids || [],
  );
  const [matches, setMatches] = useState<{ key: string; foods: FoodHit[] } | null>(null);
  const [calcPreview, setCalcPreview] = useState<PersonalRecipeCalculationPreview | null>(null);
  const [calcBusy, setCalcBusy] = useState(false);
  const [uploadBusy, setUploadBusy] = useState(false);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    const element = dialog.current;
    element?.showModal();
    return () => element?.close();
  }, []);

  const invalidate = () => {
    submitKey.current = crypto.randomUUID();
    setError(null);
  };

  const buildPayload = (): PersonalRecipeInput => {
    if (!mealTypes.length) {
      throw new Error("请至少选择一个适用餐次。");
    }
    const mappedIngredients: PersonalRecipeIngredientInput[] = ingredients.map((item) => {
      const trimmedName = item.name.trim();
      const food: RecipeIngredientFood =
        item.food.kind === "unknown"
          ? { kind: "unknown", name: trimmedName || "未命名原料" }
          : item.food;
      const qtyText =
        item.quantity_text.trim() ||
        (item.quantity.kind === "mass"
          ? `${item.quantity.grams} g`
          : item.quantity.kind === "mass_range"
            ? `${item.quantity.grams_lower}-${item.quantity.grams_upper} g`
            : item.quantity.kind === "servings"
              ? `${item.quantity.count} 份`
              : item.quantity.description.trim() || "适量");
      const entry: PersonalRecipeIngredientInput = {
        client_item_key: item.client_item_key,
        quantity_text: qtyText,
        food,
        quantity: item.quantity,
        consumed: item.consumed,
        optional: item.optional,
      };
      if (trimmedName) entry.name = trimmedName;
      if (!item.consumed) {
        if (!item.exclusion_reason.trim()) {
          throw new Error(`不计入食用的原料“${trimmedName || qtyText}”请填写原因。`);
        }
        entry.exclusion_reason = item.exclusion_reason.trim();
      }
      return entry;
    });

    const mappedSteps: RecipeStepInput[] = steps.map((step) => {
      const instruction = step.instruction.trim();
      if (!instruction) {
        throw new Error("制作步骤说明不能为空。");
      }
      const next: RecipeStepInput = { instruction };
      if (step.duration_minutes.trim()) {
        next.duration_minutes = Number(step.duration_minutes.trim());
      }
      if (step.note.trim()) {
        next.note = step.note.trim();
      }
      return next;
    });

    const cleanProvenance: PersonalRecipeProvenance = {
      origin: provenance.origin,
      source_note: provenance.source_note.trim(),
    };
    if (provenance.origin === "adapted_catalog") {
      if (provenance.source_recipe_id) cleanProvenance.source_recipe_id = provenance.source_recipe_id;
      if (provenance.source_uri?.trim()) cleanProvenance.source_uri = provenance.source_uri.trim();
      if (provenance.license?.trim()) cleanProvenance.license = provenance.license.trim();
    }

    const payload: PersonalRecipeInput = {
      name: name.trim(),
      aliases: splitTags(aliasesText, 10),
      description: description.trim(),
      meal_types: mealTypes,
      meal_role: mealRole,
      cuisines: splitTags(cuisinesText, 10),
      tags: splitTags(tagsText, 20),
      nutrition_mode: nutritionMode,
      ingredients: mappedIngredients,
      steps: mappedSteps,
      allergens: allergens.map((fact) => ({
        name: fact.name.trim(),
        state: fact.state,
        evidence_ref: fact.evidence_ref?.trim() || null,
        explanation: fact.explanation.trim(),
      })),
      provenance: cleanProvenance,
      media_ids: mediaIds,
    };

    if (prepMinutes.trim()) payload.prep_minutes = Number(prepMinutes.trim());
    if (yieldServings.trim()) payload.yield_servings = yieldServings.trim();
    if (servingLabel.trim()) payload.serving_label = servingLabel.trim();
    if (yieldCookedGrams.trim()) payload.yield_cooked_grams = yieldCookedGrams.trim();

    if (nutritionMode === "user_reported") {
      if (!cleanProvenance.source_note) {
        throw new Error("手填整批营养模式必须填写来源说明。");
      }
      payload.reported_nutrients = Object.fromEntries(
        nutrientKeys.map((key) => {
          const item = reported[key];
          return [
            key,
            item.known
              ? { lower: item.lower.trim(), upper: (item.upper || item.lower).trim() }
              : null,
          ];
        }),
      ) as Record<Nutrient, { lower: string; upper: string } | null>;
    }
    return payload;
  };

  const runCalculate = async () => {
    setCalcBusy(true);
    setError(null);
    try {
      const payload = buildPayload();
      const result = await calculatePersonalRecipePreview(payload);
      setCalcPreview(result);
    } catch (caught) {
      setCalcPreview(null);
      setError(caught instanceof Error ? caught.message : "实时试算失败");
    } finally {
      setCalcBusy(false);
    }
  };

  const submit = async () => {
    setBusy(true);
    setError(null);
    try {
      const payload = buildPayload();
      const preview = await dietWrite<Preview>(
        "/previews",
        {
          operation: recipe ? "personal_recipe_update" : "personal_recipe_create",
          arguments: {
            action: recipe ? "update" : "create",
            ...(recipe ? { recipe_id: recipe.id, base_version: recipe.version } : {}),
            data: payload,
          },
        },
        recipe?.version,
        "POST",
        submitKey.current,
      );
      onPreview(preview);
    } catch (caught) {
      setError(caught instanceof Error ? caught.message : "准备食谱预览失败");
    } finally {
      setBusy(false);
    }
  };

  const searchFood = async (item: EditableIngredient) => {
    const query = item.name.trim();
    if (!query) return;
    setError(null);
    try {
      const page = await dietGet<Page<FoodHit>>(
        `/foods?query=${encodeURIComponent(query)}&food_kind=any&limit=15`,
      );
      const allowed = page.items.filter(
        (hit) => hit.food_ref.kind === "ingredient" || hit.food_ref.kind === "personal_food",
      );
      setMatches({ key: item.client_item_key, foods: allowed });
    } catch (caught) {
      setError(caught instanceof Error ? caught.message : "原料检索失败");
    }
  };

  const updateIngredient = (key: string, changes: Partial<EditableIngredient>) => {
    setIngredients((current) =>
      current.map((item) => (item.client_item_key === key ? { ...item, ...changes } : item)),
    );
    invalidate();
  };

  const moveIngredient = (index: number, delta: -1 | 1) => {
    const target = index + delta;
    if (target < 0 || target >= ingredients.length) return;
    setIngredients((current) => {
      const next = [...current];
      [next[index], next[target]] = [next[target], next[index]];
      return next;
    });
    invalidate();
  };

  const updateStep = (key: string, changes: Partial<EditableStep>) => {
    setSteps((current) => current.map((step) => (step.key === key ? { ...step, ...changes } : step)));
    invalidate();
  };

  const moveStep = (index: number, delta: -1 | 1) => {
    const target = index + delta;
    if (target < 0 || target >= steps.length) return;
    setSteps((current) => {
      const next = [...current];
      [next[index], next[target]] = [next[target], next[index]];
      return next;
    });
    invalidate();
  };

  const handleUpload = async (fileList: FileList | null) => {
    const files = Array.from(fileList || []);
    if (!files.length) return;
    if (mediaIds.length + files.length > 4) {
      setError("成品图最多上传 4 张。");
      return;
    }
    setUploadBusy(true);
    setError(null);
    try {
      const uploaded = await uploadRecipeImages(files);
      setMediaIds((current) => [...current, ...uploaded].slice(0, 4));
      invalidate();
    } catch (caught) {
      setError(caught instanceof Error ? caught.message : "成品图上传失败");
    } finally {
      setUploadBusy(false);
    }
  };

  const syncIngredientAllergens = () => {
    if (!calcPreview?.known_ingredient_allergens.length) return;
    setAllergens((current) => {
      const existing = new Set(current.map((item) => item.name.trim().toLowerCase()));
      const added: AllergenFact[] = calcPreview.known_ingredient_allergens
        .filter((term) => !existing.has(term.trim().toLowerCase()))
        .map((term) => ({
          name: term,
          state: "known_present",
          evidence_ref: "ingredient_derived",
          explanation: "由已匹配原料过敏原资料自动汇总。",
        }));
      return [...current, ...added];
    });
    invalidate();
  };

  return (
    <dialog
      ref={dialog}
      className="diet-dialog diet-recipe-editor"
      aria-labelledby="personal-recipe-editor-title"
      onCancel={(event) => {
        if (busy) event.preventDefault();
        else onClose();
      }}
    >
      <div className="diet-dialog-heading">
        <h2 id="personal-recipe-editor-title">
          {recipe ? `编辑私人食谱 · ${recipe.name}` : initialInput ? "改编并保存为私人食谱" : "新建私人食谱"}
        </h2>
        <button
          type="button"
          className="icon-button"
          title="关闭食谱编辑"
          aria-label="关闭食谱编辑"
          disabled={busy}
          onClick={onClose}
        >
          <X size={18} />
        </button>
      </div>
      {staleNotice && <p className="diet-warning">{staleNotice}</p>}
      {error && <ErrorNotice message={error} />}
      <form
        onSubmit={(event) => {
          event.preventDefault();
          void submit();
        }}
      >
        <div className="diet-form-grid">
          <label className="field">
            <span>食谱名称</span>
            <input
              required
              maxLength={120}
              value={name}
              onChange={(event) => {
                setName(event.target.value);
                invalidate();
              }}
            />
          </label>
          <label className="field">
            <span>餐食角色</span>
            <select
              value={mealRole}
              onChange={(event) => {
                setMealRole(event.target.value as MealRole);
                invalidate();
              }}
            >
              {(Object.keys(mealRoles) as MealRole[]).map((role) => (
                <option key={role} value={role}>
                  {mealRoles[role]}
                </option>
              ))}
            </select>
          </label>
          <label className="field">
            <span>别名（顿号/逗号分隔）</span>
            <input
              value={aliasesText}
              placeholder="例如：私房煎鸡胸"
              onChange={(event) => {
                setAliasesText(event.target.value);
                invalidate();
              }}
            />
          </label>
          <label className="field">
            <span>准备耗时（分钟，可选）</span>
            <input
              type="number"
              min={0}
              max={1440}
              step={1}
              value={prepMinutes}
              onChange={(event) => {
                setPrepMinutes(event.target.value);
                invalidate();
              }}
            />
          </label>
          <label className="field">
            <span>整批产出份数（可选，如 2）</span>
            <input
              inputMode="decimal"
              pattern="(0|[1-9][0-9]*)(\.[0-9]{1,6})?"
              placeholder="填写后可用于按份数记餐"
              value={yieldServings}
              onChange={(event) => {
                setYieldServings(event.target.value);
                invalidate();
              }}
            />
          </label>
          <label className="field">
            <span>份量标签（可选，如 1盘）</span>
            <input
              maxLength={120}
              value={servingLabel}
              onChange={(event) => {
                setServingLabel(event.target.value);
                invalidate();
              }}
            />
          </label>
          <label className="field">
            <span>参考成菜熟重 g（可选）</span>
            <input
              inputMode="decimal"
              pattern="(0|[1-9][0-9]*)(\.[0-9]{1,6})?"
              value={yieldCookedGrams}
              onChange={(event) => {
                setYieldCookedGrams(event.target.value);
                invalidate();
              }}
            />
          </label>
          <label className="field">
            <span>菜系 / 标签（顿号分隔）</span>
            <input
              value={cuisinesText}
              placeholder="菜系，如：家常菜"
              onChange={(event) => {
                setCuisinesText(event.target.value);
                invalidate();
              }}
            />
          </label>
        </div>

        <fieldset className="diet-item-fields">
          <legend>适用餐次（至少选一项）</legend>
          <div className="diet-recipe-checkboxes">
            {(Object.keys(meals) as MealType[]).map((type) => (
              <label key={type}>
                <input
                  type="checkbox"
                  checked={mealTypes.includes(type)}
                  onChange={(event) => {
                    setMealTypes((current) =>
                      event.target.checked
                        ? [...current, type]
                        : current.filter((item) => item !== type),
                    );
                    invalidate();
                  }}
                />
                {meals[type]}
              </label>
            ))}
          </div>
        </fieldset>

        <div className="diet-form-grid">
          <label className="field">
            <span>描述</span>
            <textarea
              maxLength={500}
              value={description}
              onChange={(event) => {
                setDescription(event.target.value);
                invalidate();
              }}
            />
          </label>
          <label className="field">
            <span>个人标签（顿号分隔）</span>
            <input
              value={tagsText}
              placeholder="例如：高蛋白、快手"
              onChange={(event) => {
                setTagsText(event.target.value);
                invalidate();
              }}
            />
          </label>
        </div>

        <div className="diet-section-heading">
          <h3>结构化原料（{ingredients.length}/50）</h3>
          <button
            type="button"
            className="button button-secondary"
            disabled={ingredients.length >= 50}
            onClick={() => {
              setIngredients((current) => [...current, emptyIngredient()]);
              invalidate();
            }}
          >
            <Plus size={16} />
            添加原料
          </button>
        </div>
        {ingredients.map((item, index) => (
          <fieldset className="diet-item-fields" key={item.client_item_key}>
            <legend>原料 {index + 1}</legend>
            <div className="diet-food-row">
              <label className="field">
                <span>原料名称</span>
                <input
                  required
                  maxLength={120}
                  value={item.name}
                  onChange={(event) =>
                    updateIngredient(item.client_item_key, {
                      name: event.target.value,
                      food: { kind: "unknown", name: event.target.value },
                      servingEvidence: undefined,
                    })
                  }
                />
              </label>
              <button
                type="button"
                className="icon-button"
                title="匹配原料"
                aria-label={`匹配原料${index + 1}`}
                disabled={!item.name.trim()}
                onClick={() => void searchFood(item)}
              >
                <Search size={17} />
              </button>
              <button
                type="button"
                className="icon-button"
                title="删除原料"
                aria-label={`删除原料${index + 1}`}
                disabled={ingredients.length === 1}
                onClick={() => {
                  setIngredients((current) =>
                    current.filter((entry) => entry.client_item_key !== item.client_item_key),
                  );
                  invalidate();
                }}
              >
                <Trash2 size={17} />
              </button>
            </div>
            <div className="diet-recipe-inline-actions">
              <small className="muted">
                来源：{foodKindLabel[item.food.kind]}
                {item.food.kind === "personal_food" ? ` v${item.food.version}` : ""}
              </small>
              <button
                type="button"
                className="button button-ghost"
                disabled={index === 0}
                onClick={() => moveIngredient(index, -1)}
              >
                <ArrowUp size={14} />
                上移
              </button>
              <button
                type="button"
                className="button button-ghost"
                disabled={index === ingredients.length - 1}
                onClick={() => moveIngredient(index, 1)}
              >
                <ArrowDown size={14} />
                下移
              </button>
            </div>
            {matches?.key === item.client_item_key && (
              <div className="diet-food-results">
                {matches.foods.length ? (
                  matches.foods.map((hit) => (
                    <button
                      type="button"
                      key={JSON.stringify(hit.food_ref)}
                      onClick={() => {
                        if (
                          hit.food_ref.kind !== "ingredient" &&
                          hit.food_ref.kind !== "personal_food"
                        ) {
                          return;
                        }
                        updateIngredient(item.client_item_key, {
                          name: hit.name,
                          food: hit.food_ref,
                          servingEvidence: hit.serving_evidence_id || undefined,
                          quantity:
                            hit.serving_evidence_id && item.quantity.kind === "unknown"
                              ? {
                                  kind: "servings",
                                  count: "1",
                                  serving_evidence_id: hit.serving_evidence_id,
                                }
                              : item.quantity,
                        });
                        setMatches(null);
                      }}
                    >
                      <strong>
                        {hit.name}（{foodKindLabel[hit.food_ref.kind]}）
                      </strong>
                      <small>
                        {hit.food_state === "unknown" ? "生熟未知" : hit.food_state} ·{" "}
                        {hit.basis === "per_100g" ? "每100克" : "每份"}
                      </small>
                    </button>
                  ))
                ) : (
                  <p>未找到目录食材或个人食物匹配，可保持未匹配保存（对应营养保留未知）。</p>
                )}
              </div>
            )}
            <div className="diet-form-grid">
              <label className="field">
                <span>原文用量描述</span>
                <input
                  required
                  maxLength={120}
                  placeholder="例如：200g、半勺、1盒"
                  value={item.quantity_text}
                  onChange={(event) =>
                    updateIngredient(item.client_item_key, { quantity_text: event.target.value })
                  }
                />
              </label>
              <label className="field">
                <span>计量口径</span>
                <select
                  aria-label={`原料${index + 1}计量口径`}
                  value={item.quantity.kind}
                  onChange={(event) => {
                    const nextKind = event.target.value;
                    if (nextKind === "mass") {
                      updateIngredient(item.client_item_key, {
                        quantity: { kind: "mass", grams: "100", food_state: "raw" },
                      });
                    } else if (nextKind === "mass_range") {
                      updateIngredient(item.client_item_key, {
                        quantity: {
                          kind: "mass_range",
                          grams_lower: "80",
                          grams_upper: "120",
                          food_state: "raw",
                        },
                      });
                    } else if (nextKind === "servings" && item.servingEvidence) {
                      updateIngredient(item.client_item_key, {
                        quantity: {
                          kind: "servings",
                          count: "1",
                          serving_evidence_id: item.servingEvidence,
                        },
                      });
                    } else {
                      updateIngredient(item.client_item_key, {
                        quantity: {
                          kind: "unknown",
                          description: item.quantity_text || "未称重",
                        },
                      });
                    }
                  }}
                >
                  <option value="unknown">未知克重</option>
                  <option value="mass">精确克重</option>
                  <option value="mass_range">克重区间</option>
                  {(item.quantity.kind === "servings" || item.servingEvidence) && (
                    <option value="servings">有依据的份数</option>
                  )}
                </select>
              </label>
            </div>
            {item.quantity.kind === "unknown" && (
              <label className="field">
                <span>未知用量说明</span>
                <input
                  required
                  maxLength={200}
                  value={item.quantity.description}
                  onChange={(event) =>
                    updateIngredient(item.client_item_key, {
                      quantity: { kind: "unknown", description: event.target.value },
                    })
                  }
                />
              </label>
            )}
            {(item.quantity.kind === "mass" || item.quantity.kind === "mass_range") && (
              <div className="diet-form-grid">
                <label className="field">
                  <span>生熟状态</span>
                  <select
                    value={item.quantity.food_state}
                    onChange={(event) => {
                      if (item.quantity.kind === "mass" || item.quantity.kind === "mass_range") {
                        updateIngredient(item.client_item_key, {
                          quantity: { ...item.quantity, food_state: event.target.value },
                        });
                      }
                    }}
                  >
                    <option value="raw">生</option>
                    <option value="as_sold">销售状态</option>
                    <option value="cooked">熟</option>
                    <option value="unknown">未知</option>
                  </select>
                </label>
                {item.quantity.kind === "mass" ? (
                  <label className="field">
                    <span>克重 (g)</span>
                    <input
                      required
                      inputMode="decimal"
                      pattern="(0|[1-9][0-9]*)(\.[0-9]{1,6})?"
                      value={item.quantity.grams}
                      onChange={(event) => {
                        if (item.quantity.kind === "mass") {
                          updateIngredient(item.client_item_key, {
                            quantity: { ...item.quantity, grams: event.target.value },
                          });
                        }
                      }}
                    />
                  </label>
                ) : (
                  <>
                    <label className="field">
                      <span>下限 (g)</span>
                      <input
                        required
                        inputMode="decimal"
                        pattern="(0|[1-9][0-9]*)(\.[0-9]{1,6})?"
                        value={item.quantity.grams_lower}
                        onChange={(event) => {
                          if (item.quantity.kind === "mass_range") {
                            updateIngredient(item.client_item_key, {
                              quantity: { ...item.quantity, grams_lower: event.target.value },
                            });
                          }
                        }}
                      />
                    </label>
                    <label className="field">
                      <span>上限 (g)</span>
                      <input
                        required
                        inputMode="decimal"
                        pattern="(0|[1-9][0-9]*)(\.[0-9]{1,6})?"
                        value={item.quantity.grams_upper}
                        onChange={(event) => {
                          if (item.quantity.kind === "mass_range") {
                            updateIngredient(item.client_item_key, {
                              quantity: { ...item.quantity, grams_upper: event.target.value },
                            });
                          }
                        }}
                      />
                    </label>
                  </>
                )}
              </div>
            )}
            {item.quantity.kind === "servings" && (
              <label className="field">
                <span>份数</span>
                <input
                  required
                  inputMode="decimal"
                  pattern="(0|[1-9][0-9]*)(\.[0-9]{1,6})?"
                  value={item.quantity.count}
                  onChange={(event) => {
                    if (item.quantity.kind === "servings") {
                      updateIngredient(item.client_item_key, {
                        quantity: { ...item.quantity, count: event.target.value },
                      });
                    }
                  }}
                />
              </label>
            )}
            <div className="diet-recipe-checkboxes">
              <label>
                <input
                  type="checkbox"
                  checked={item.consumed}
                  onChange={(event) =>
                    updateIngredient(item.client_item_key, { consumed: event.target.checked })
                  }
                />
                计入实际食用投料
              </label>
              <label>
                <input
                  type="checkbox"
                  checked={item.optional}
                  onChange={(event) =>
                    updateIngredient(item.client_item_key, { optional: event.target.checked })
                  }
                />
                可选配料
              </label>
            </div>
            {!item.consumed && (
              <label className="field">
                <span>不计入食用原因（必填）</span>
                <input
                  required
                  maxLength={500}
                  placeholder="例如：焯水弃汤、腌料汁"
                  value={item.exclusion_reason}
                  onChange={(event) =>
                    updateIngredient(item.client_item_key, { exclusion_reason: event.target.value })
                  }
                />
              </label>
            )}
          </fieldset>
        ))}

        <div className="diet-section-heading">
          <h3>制作步骤（{steps.length}/50）</h3>
          <button
            type="button"
            className="button button-secondary"
            disabled={steps.length >= 50}
            onClick={() => {
              setSteps((current) => [...current, emptyStep()]);
              invalidate();
            }}
          >
            <Plus size={16} />
            添加步骤
          </button>
        </div>
        {steps.map((step, index) => (
          <fieldset className="diet-item-fields" key={step.key}>
            <legend>步骤 {index + 1}</legend>
            <label className="field">
              <span>操作说明</span>
              <textarea
                required
                maxLength={1000}
                value={step.instruction}
                onChange={(event) => updateStep(step.key, { instruction: event.target.value })}
              />
            </label>
            <div className="diet-form-grid">
              <label className="field">
                <span>耗时（分钟，可选）</span>
                <input
                  type="number"
                  min={0}
                  max={1440}
                  step={1}
                  value={step.duration_minutes}
                  onChange={(event) =>
                    updateStep(step.key, { duration_minutes: event.target.value })
                  }
                />
              </label>
              <label className="field">
                <span>步骤备注（可选）</span>
                <input
                  maxLength={500}
                  value={step.note}
                  onChange={(event) => updateStep(step.key, { note: event.target.value })}
                />
              </label>
            </div>
            <div className="diet-recipe-inline-actions">
              <button
                type="button"
                className="button button-ghost"
                disabled={index === 0}
                onClick={() => moveStep(index, -1)}
              >
                <ArrowUp size={14} />
                上移
              </button>
              <button
                type="button"
                className="button button-ghost"
                disabled={index === steps.length - 1}
                onClick={() => moveStep(index, 1)}
              >
                <ArrowDown size={14} />
                下移
              </button>
              <button
                type="button"
                className="button button-ghost"
                disabled={steps.length === 1}
                onClick={() => {
                  setSteps((current) => current.filter((item) => item.key !== step.key));
                  invalidate();
                }}
              >
                <Trash2 size={14} />
                移除步骤
              </button>
            </div>
          </fieldset>
        ))}

        <div className="diet-section-heading">
          <h3>营养核算模式与试算</h3>
          <button
            type="button"
            className="button button-secondary"
            disabled={calcBusy || busy}
            onClick={() => void runCalculate()}
          >
            {calcBusy ? <LoaderCircle size={16} className="spin" /> : <Calculator size={16} />}
            试算营养与合规
          </button>
        </div>
        <div className="diet-segment" aria-label="营养核算模式">
          <button
            type="button"
            aria-pressed={nutritionMode === "ingredient_calculated"}
            onClick={() => {
              setNutritionMode("ingredient_calculated");
              invalidate();
            }}
          >
            按原料汇总估算
          </button>
          <button
            type="button"
            aria-pressed={nutritionMode === "user_reported"}
            onClick={() => {
              setNutritionMode("user_reported");
              invalidate();
            }}
          >
            本人手填整批
          </button>
        </div>
        {nutritionMode === "user_reported" && (
          <div className="diet-goal-fields">
            {nutrientKeys.map((field) => (
              <fieldset key={field}>
                <legend>
                  <label>
                    <input
                      type="checkbox"
                      checked={reported[field].known}
                      onChange={(event) => {
                        setReported((current) => ({
                          ...current,
                          [field]: { ...current[field], known: event.target.checked },
                        }));
                        invalidate();
                      }}
                    />
                    {nutrients[field].name} ({nutrients[field].unit})
                  </label>
                </legend>
                <div className="diet-form-grid">
                  {(["lower", "upper"] as const).map((edge) => (
                    <label className="field" key={edge}>
                      <span>{edge === "lower" ? "下限或固定值" : "上限"}</span>
                      <input
                        inputMode="decimal"
                        pattern="(0|[1-9][0-9]*)(\.[0-9]{1,6})?"
                        disabled={!reported[field].known}
                        required={reported[field].known && edge === "lower"}
                        value={reported[field][edge]}
                        onChange={(event) => {
                          setReported((current) => ({
                            ...current,
                            [field]: { ...current[field], [edge]: event.target.value },
                          }));
                          invalidate();
                        }}
                      />
                    </label>
                  ))}
                </div>
              </fieldset>
            ))}
          </div>
        )}
        {calcPreview && (
          <section className="diet-recipe-calc" aria-label="实时试算结果">
            <h4>实时营养与合规预检（未落库）</h4>
            <dl className="diet-target-details">
              {nutrientKeys.map((field) => (
                <div key={field}>
                  <dt>{nutrients[field].name}</dt>
                  <dd>
                    {rangeText(calcPreview.evidence.nutrients[field].value, field)}
                    {calcPreview.evidence.nutrients[field].value === null && (
                      <small className="muted">
                        {" "}
                        · 已核算 {calcPreview.compliance.known_ingredient_counts[field]}/
                        {calcPreview.compliance.total_consumed_ingredients} 项小计{" "}
                        {rangeText(calcPreview.compliance.known_subtotals[field], field)}
                      </small>
                    )}
                  </dd>
                </div>
              ))}
            </dl>
            <p className="muted">{calcPreview.evidence.calculation_note}</p>
            <p>
              自动推荐资格：
              <strong>
                {calcPreview.compliance.eligible_for_auto_recommendation ? "符合参与条件" : "仅自用/需复核"}
              </strong>
              {calcPreview.known_ingredient_allergens.length > 0 &&
                ` · 原料已知过敏原：${calcPreview.known_ingredient_allergens.join("、")}`}
            </p>
            {calcPreview.compliance.review_warnings.map((warning) => (
              <p className="diet-warning" key={warning}>
                {warning}
              </p>
            ))}
          </section>
        )}

        <div className="diet-section-heading">
          <h3>过敏原事实</h3>
          <div className="diet-event-actions">
            {!!calcPreview?.known_ingredient_allergens.length && (
              <button
                type="button"
                className="button button-secondary"
                onClick={syncIngredientAllergens}
              >
                同步原料已知过敏原
              </button>
            )}
            <button
              type="button"
              className="button button-secondary"
              onClick={() => {
                setAllergens((current) => [
                  ...current,
                  { name: "", state: "unknown", evidence_ref: null, explanation: "" },
                ]);
                invalidate();
              }}
            >
              <Plus size={16} />
              添加过敏原
            </button>
          </div>
        </div>
        {allergens.map((fact, index) => (
          <fieldset className="diet-item-fields" key={index}>
            <legend>过敏原 {index + 1}</legend>
            <div className="diet-form-grid">
              <label className="field">
                <span>过敏原名称</span>
                <input
                  required
                  maxLength={120}
                  value={fact.name}
                  onChange={(event) => {
                    setAllergens((current) =>
                      current.map((row, offset) =>
                        offset === index ? { ...row, name: event.target.value } : row,
                      ),
                    );
                    invalidate();
                  }}
                />
              </label>
              <label className="field">
                <span>状态</span>
                <select
                  value={fact.state}
                  onChange={(event) => {
                    setAllergens((current) =>
                      current.map((row, offset) =>
                        offset === index
                          ? { ...row, state: event.target.value as AllergenFact["state"] }
                          : row,
                      ),
                    );
                    invalidate();
                  }}
                >
                  <option value="unknown">未知</option>
                  <option value="known_present">含有</option>
                  <option value="known_absent">明确不含</option>
                </select>
              </label>
              <label className="field">
                <span>依据引用</span>
                <input
                  required={fact.state !== "unknown"}
                  maxLength={120}
                  value={fact.evidence_ref || ""}
                  onChange={(event) => {
                    setAllergens((current) =>
                      current.map((row, offset) =>
                        offset === index
                          ? { ...row, evidence_ref: event.target.value || null }
                          : row,
                      ),
                    );
                    invalidate();
                  }}
                />
              </label>
              <label className="field">
                <span>依据说明</span>
                <input
                  maxLength={500}
                  value={fact.explanation}
                  onChange={(event) => {
                    setAllergens((current) =>
                      current.map((row, offset) =>
                        offset === index ? { ...row, explanation: event.target.value } : row,
                      ),
                    );
                    invalidate();
                  }}
                />
              </label>
            </div>
            <button
              type="button"
              className="button button-ghost"
              onClick={() => {
                setAllergens((current) => current.filter((_, offset) => offset !== index));
                invalidate();
              }}
            >
              <Trash2 size={14} />
              移除此过敏原
            </button>
          </fieldset>
        ))}

        <div className="diet-section-heading">
          <h3>成品图（最多 4 张，私有存储）</h3>
          <label className="button button-secondary">
            <ImagePlus size={16} />
            {uploadBusy ? "上传中..." : "上传成品图"}
            <input
              type="file"
              accept="image/jpeg,image/png,image/webp"
              multiple
              hidden
              disabled={uploadBusy || mediaIds.length >= 4}
              onChange={(event) => {
                void handleUpload(event.target.files);
                event.target.value = "";
              }}
            />
          </label>
        </div>
        {mediaIds.length > 0 && (
          <div>
            <PrivateImages ids={mediaIds} />
            <div className="diet-recipe-inline-actions">
              {mediaIds.map((id, index) => (
                <button
                  type="button"
                  key={id}
                  className="button button-ghost"
                  onClick={() => {
                    setMediaIds((current) => current.filter((item) => item !== id));
                    invalidate();
                  }}
                >
                  <Trash2 size={14} />
                  移除图片 {index + 1}
                </button>
              ))}
            </div>
          </div>
        )}

        <fieldset className="diet-item-fields">
          <legend>来源与授权说明</legend>
          <div className="diet-form-grid">
            <label className="field">
              <span>来源类型</span>
              <select
                value={provenance.origin}
                disabled={provenance.origin === "adapted_catalog"}
                onChange={(event) => {
                  setProvenance((current) => ({
                    ...current,
                    origin: event.target.value as PersonalRecipeProvenance["origin"],
                  }));
                  invalidate();
                }}
              >
                <option value="original">本人原创</option>
                <option value="personal_note">个人笔记整理</option>
                {provenance.origin === "adapted_catalog" && (
                  <option value="adapted_catalog">改编自公共菜谱</option>
                )}
              </select>
            </label>
            {provenance.origin === "adapted_catalog" && (
              <label className="field">
                <span>原菜谱授权</span>
                <input readOnly value={provenance.license || "未提供"} />
              </label>
            )}
          </div>
          {provenance.origin === "adapted_catalog" && provenance.source_uri && (
            <p className="muted">原菜谱引用：{provenance.source_uri}</p>
          )}
          <label className="field">
            <span>来源备注（手填营养模式必填）</span>
            <input
              maxLength={500}
              required={nutritionMode === "user_reported"}
              placeholder="例如：家里手写做法 / 参考包装营养表"
              value={provenance.source_note}
              onChange={(event) => {
                setProvenance((current) => ({ ...current, source_note: event.target.value }));
                invalidate();
              }}
            />
          </label>
        </fieldset>

        <div className="modal-actions">
          <button type="button" className="button button-secondary" disabled={busy} onClick={onClose}>
            取消
          </button>
          <button type="submit" className="button button-primary" disabled={busy || uploadBusy}>
            {busy ? <LoaderCircle size={16} className="spin" /> : <Eye size={16} />}
            查看食谱预览
          </button>
        </div>
      </form>
    </dialog>
  );
}
