import { useCallback, useEffect, useState } from "react";
import {
  ArchiveRestore,
  BookCopy,
  BookOpen,
  CalendarPlus,
  ChefHat,
  Clock,
  Edit3,
  Layers,
  Plus,
  RefreshCw,
  Search,
  Soup,
  Trash2,
  Utensils,
} from "lucide-react";
import { ErrorNotice, LoadingState, PageHeader } from "../../components/Common";
import type { ConnectionState } from "../../types";
import { CatalogAdaptDialog } from "./CatalogAdaptDialog";
import { DietPreview } from "./DietPreview";
import { IntakeEditor } from "./IntakeEditor";
import { PersonalFoodsView } from "./PersonalFoodsView";
import { PersonalRecipeDetail } from "./PersonalRecipeDetail";
import { PersonalRecipeEditor } from "./PersonalRecipeEditor";
import { PrivateImages } from "./PrivateImages";
import {
  dietGet,
  dietWrite,
  loadPersonalRecipeDetail,
  loadPersonalRecipes,
  loadPlanLibrary,
} from "./api";
import { mealRoles, meals, rangeText, scaledRange } from "./types";
import type {
  DietContext,
  DietPlan,
  Draft,
  MealRole,
  MealType,
  PersonalRecipe,
  PersonalRecipeInput,
  PersonalRecipeSummary,
  PlanParent,
  PresetRecipeSelection,
  Preview,
} from "./types";
import "./diet.css";

function dateShift(date: string, days: number) {
  const parsed = new Date(`${date}T12:00:00Z`);
  parsed.setUTCDate(parsed.getUTCDate() + days);
  return parsed.toISOString().slice(0, 10);
}

function mondayOf(date: string) {
  const weekday = new Date(`${date}T12:00:00Z`).getUTCDay();
  return dateShift(date, -((weekday + 6) % 7));
}

const roleIcons: Record<MealRole, typeof Utensils> = {
  complete_meal: Utensils,
  dish: ChefHat,
  staple: Layers,
  soup: Soup,
  snack: BookOpen,
};

export function PersonalRecipesView({ connection }: { connection: ConnectionState }) {
  const [libraryTab, setLibraryTab] = useState<"recipes" | "foods">(() =>
    new URLSearchParams(location.search).get("recipes_tab") === "foods" ? "foods" : "recipes",
  );
  const [recipes, setRecipes] = useState<PersonalRecipeSummary[]>([]);
  const [cursor, setCursor] = useState<string | null>(null);
  const [queryInput, setQueryInput] = useState("");
  const [activeQuery, setActiveQuery] = useState("");
  const [mealType, setMealType] = useState<MealType | "">("");
  const [mealRole, setMealRole] = useState<MealRole | "">("");
  const [includeDeleted, setIncludeDeleted] = useState(false);
  const [loading, setLoading] = useState(true);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [success, setSuccess] = useState<string | null>(null);
  const [revision, setRevision] = useState(0);

  const [selectedId, setSelectedId] = useState<string | null>(null);
  const [adaptOpen, setAdaptOpen] = useState(false);
  const [editorState, setEditorState] = useState<{
    recipe?: PersonalRecipe;
    initialInput?: PersonalRecipeInput;
    staleNotice?: string;
  } | null>(null);
  const [preview, setPreview] = useState<Draft | Preview | null>(null);
  const [intakeDialog, setIntakeDialog] = useState<{
    date: string;
    preset: PresetRecipeSelection;
    plan?: { parent: PlanParent };
  } | null>(null);

  const online = connection === "online";

  const buildListPath = useCallback(
    (nextCursor?: string | null) => {
      const params = new URLSearchParams();
      params.set("include_deleted", String(includeDeleted));
      if (activeQuery) params.set("query", activeQuery);
      if (mealType) params.set("meal_type", mealType);
      if (mealRole) params.set("meal_role", mealRole);
      if (nextCursor) params.set("cursor", nextCursor);
      return `/personal-recipes?${params.toString()}`;
    },
    [activeQuery, includeDeleted, mealRole, mealType],
  );

  const refresh = useCallback(async () => {
    setLoading(true);
    setError(null);
    try {
      const page = await loadPersonalRecipes(buildListPath());
      setRecipes(page.items);
      setCursor(page.next_cursor);
    } catch (caught) {
      setError(caught instanceof Error ? caught.message : "读取私人食谱失败");
    } finally {
      setLoading(false);
    }
  }, [buildListPath]);

  useEffect(() => {
    const url = new URL(location.href);
    url.searchParams.set("recipes_tab", libraryTab);
    history.replaceState({}, "", url);
  }, [libraryTab]);

  useEffect(() => {
    if (connection !== "checking" && libraryTab === "recipes") void refresh();
  }, [connection, libraryTab, refresh, revision]);

  useEffect(() => {
    const previewId = new URLSearchParams(location.search).get("recipe_preview");
    if (!previewId || !online) return;
    let active = true;
    dietGet<Preview>(`/previews/${encodeURIComponent(previewId)}`)
      .then((value) => {
        if (!active) return;
        if (value.state === "ready") setPreview(value);
        else setSuccess(value.state === "committed" ? "食谱变更已保存。" : "该食谱预览已失效或放弃。");
      })
      .catch((caught) => {
        if (active) setError(caught instanceof Error ? caught.message : "预览读取失败");
      });
    return () => {
      active = false;
    };
  }, [online]);

  const showPreview = (value: Draft | Preview) => {
    setEditorState(null);
    setIntakeDialog(null);
    setPreview(value);
    const url = new URL(location.href);
    url.searchParams.set("recipe_preview", value.id);
    history.replaceState({}, "", url);
  };

  const closePreview = () => {
    setPreview(null);
    const url = new URL(location.href);
    url.searchParams.delete("recipe_preview");
    history.replaceState({}, "", url);
    setRevision((value) => value + 1);
  };

  const loadMore = async () => {
    if (!cursor) return;
    setBusy(true);
    setError(null);
    try {
      const page = await loadPersonalRecipes(buildListPath(cursor));
      setRecipes((current) => [...current, ...page.items]);
      setCursor(page.next_cursor);
    } catch (caught) {
      setError(caught instanceof Error ? caught.message : "翻页失败");
    } finally {
      setBusy(false);
    }
  };

  const openEditById = async (id: string) => {
    setBusy(true);
    setError(null);
    try {
      const detail = await loadPersonalRecipeDetail(id);
      setEditorState({ recipe: detail.recipe });
    } catch (caught) {
      setError(caught instanceof Error ? caught.message : "读取食谱失败");
    } finally {
      setBusy(false);
    }
  };

  const lifecycleChange = async (recipe: PersonalRecipeSummary, action: "delete" | "restore") => {
    setBusy(true);
    setError(null);
    try {
      showPreview(
        await dietWrite<Preview>(
          "/previews",
          {
            operation: `personal_recipe_${action}`,
            arguments: { action, recipe_id: recipe.id, base_version: recipe.version },
          },
          recipe.version,
        ),
      );
    } catch (caught) {
      setError(caught instanceof Error ? caught.message : "操作失败");
    } finally {
      setBusy(false);
    }
  };

  const openQuickAction = async (preset: PresetRecipeSelection, asPlan: boolean) => {
    setBusy(true);
    setError(null);
    try {
      const ctx = await dietGet<DietContext>("/context");
      const today = ctx.anchor.anchor_local_date;
      if (!asPlan) {
        setIntakeDialog({ date: today, preset });
        return;
      }
      const weekStart = mondayOf(today);
      const weekEnd = dateShift(weekStart, 6);
      const library = await loadPlanLibrary(
        `/plan-library?start_date=${weekStart}&end_date=${weekEnd}&include_deleted=false`,
      );
      const existing: DietPlan | undefined = library.items[0];
      const parent: PlanParent = existing
        ? { kind: "existing", plan_id: existing.id, base_version: existing.version }
        : { kind: "new", title: `${weekStart} 周餐单`, start_date: weekStart };
      setIntakeDialog({ date: today, preset, plan: { parent } });
    } catch (caught) {
      setError(caught instanceof Error ? caught.message : "读取当前饮食上下文失败");
    } finally {
      setBusy(false);
    }
  };

  const toPreset = (summary: PersonalRecipeSummary): PresetRecipeSelection => ({
    id: summary.id,
    version: summary.version,
    name: summary.name,
    yield_servings: summary.yield_servings,
    serving_evidence_id: summary.evidence.serving_evidence_id,
  });

  return (
    <div className="page-container diet-view">
      <PageHeader
        title="私人食谱"
        description="统一管理个人专属食谱做法与个人食材库，可安全参与饮食记录、周餐单与日常推荐。"
        eyebrow=""
        action={
          <div className="page-action-group">
            <button
              type="button"
              className="icon-button diet-refresh"
              title="刷新"
              aria-label="刷新"
              disabled={loading}
              onClick={() => {
                if (libraryTab === "foods") setRevision((value) => value + 1);
                else void refresh();
              }}
            >
              <RefreshCw size={17} />
            </button>
            {libraryTab === "recipes" ? (
              <>
                <button
                  type="button"
                  className="button button-secondary"
                  disabled={!online || busy}
                  onClick={() => setAdaptOpen(true)}
                >
                  <BookCopy size={16} />
                  从公共菜谱改编
                </button>
                <button
                  type="button"
                  className="button button-primary"
                  disabled={!online || busy}
                  onClick={() => setEditorState({})}
                >
                  <Plus size={16} />
                  新建食谱
                </button>
              </>
            ) : null}
          </div>
        }
      />

      <nav className="diet-section-tabs" aria-label="食谱与食材分区">
        <button
          type="button"
          aria-pressed={libraryTab === "recipes"}
          onClick={() => setLibraryTab("recipes")}
        >
          <BookOpen size={17} aria-hidden="true" />
          全部食谱
        </button>
        <button
          type="button"
          aria-pressed={libraryTab === "foods"}
          onClick={() => {
            setSelectedId(null);
            setLibraryTab("foods");
          }}
        >
          <Utensils size={17} aria-hidden="true" />
          个人食物
        </button>
      </nav>

      {error && <ErrorNotice message={error} />}
      {success && (
        <p className="notice notice-success" role="status">
          {success}
        </p>
      )}

      {libraryTab === "foods" ? (
        <PersonalFoodsView revision={revision} online={online} onPreview={showPreview} />
      ) : selectedId ? (
        <PersonalRecipeDetail
          recipeId={selectedId}
          online={online}
          revision={revision}
          onBack={() => setSelectedId(null)}
          onEdit={(recipe, staleNotice) => setEditorState({ recipe, staleNotice })}
          onLogIntake={(preset) => void openQuickAction(preset, false)}
          onAddToPlan={(preset) => void openQuickAction(preset, true)}
          onPreview={showPreview}
        />
      ) : (
        <>
          <form
            className="diet-toolbar diet-recipe-toolbar"
            onSubmit={(event) => {
              event.preventDefault();
              setActiveQuery(queryInput.trim());
            }}
          >
            <div className="diet-recipe-search">
              <label>
                <span className="sr-only">搜索私人食谱</span>
                <input
                  value={queryInput}
                  maxLength={120}
                  placeholder="搜索名称、别名、原料或标签"
                  onChange={(event) => setQueryInput(event.target.value)}
                />
              </label>
              <button type="submit" className="button button-secondary">
                <Search size={16} />
                搜索
              </button>
            </div>
            <label className="field">
              <span className="sr-only">按餐次筛选</span>
              <select
                aria-label="按餐次筛选"
                value={mealType}
                onChange={(event) => setMealType(event.target.value as MealType | "")}
              >
                <option value="">全部餐次</option>
                {(Object.keys(meals) as MealType[]).map((key) => (
                  <option key={key} value={key}>
                    {meals[key]}
                  </option>
                ))}
              </select>
            </label>
            <label className="field">
              <span className="sr-only">按角色筛选</span>
              <select
                aria-label="按角色筛选"
                value={mealRole}
                onChange={(event) => setMealRole(event.target.value as MealRole | "")}
              >
                <option value="">全部角色</option>
                {(Object.keys(mealRoles) as MealRole[]).map((role) => (
                  <option key={role} value={role}>
                    {mealRoles[role]}
                  </option>
                ))}
              </select>
            </label>
            <label className="diet-recipe-deleted-toggle">
              <input
                type="checkbox"
                checked={includeDeleted}
                onChange={(event) => setIncludeDeleted(event.target.checked)}
              />
              显示已删除
            </label>
          </form>

          {loading ? (
            <LoadingState label="正在读取私人食谱" />
          ) : recipes.length === 0 ? (
            <div className="diet-empty">
              <BookOpen size={30} />
              <h3>暂无私人食谱</h3>
              <p>你可以新建个人专属配方，或从公共菜谱复制改编一份。</p>
              <div className="diet-recipe-empty-actions">
                <button
                  type="button"
                  className="button button-secondary"
                  disabled={!online}
                  onClick={() => setAdaptOpen(true)}
                >
                  <BookCopy size={16} />
                  从公共菜谱改编
                </button>
                <button
                  type="button"
                  className="button button-primary"
                  disabled={!online}
                  onClick={() => setEditorState({})}
                >
                  <Plus size={16} />
                  新建食谱
                </button>
              </div>
            </div>
          ) : (
            <>
              <div className="diet-recipe-count-bar">
                <small className="muted">
                  已加载 {recipes.length} 道私人食谱{cursor ? "，可继续加载" : ""}
                </small>
              </div>
              <div className="diet-recipe-grid">
                {recipes.map((recipe) => {
                  const servingsNum =
                    recipe.yield_servings && Number(recipe.yield_servings) > 0
                      ? Number(recipe.yield_servings)
                      : null;
                  const presentAllergens = recipe.allergens
                    .filter((fact) => fact.state === "known_present")
                    .map((fact) => fact.name);
                  const RoleIcon = roleIcons[recipe.meal_role];
                  return (
                    <article
                      className={`diet-recipe-card${recipe.deleted_at ? " is-deleted" : ""}`}
                      key={recipe.id}
                    >
                      {recipe.media_ids.length > 0 ? (
                        <div className="diet-recipe-card-media">
                          <PrivateImages ids={[recipe.media_ids[0]]} />
                        </div>
                      ) : (
                        <div className={`diet-recipe-card-banner role-${recipe.meal_role}`}>
                          <span className="diet-recipe-banner-role">
                            <RoleIcon size={16} aria-hidden="true" />
                            {mealRoles[recipe.meal_role]}
                          </span>
                          <div className="diet-recipe-banner-meta">
                            {recipe.prep_minutes !== null && (
                              <span>
                                <Clock size={12} aria-hidden="true" />
                                {recipe.prep_minutes} 分钟
                              </span>
                            )}
                            {recipe.yield_servings && <span>{recipe.yield_servings} 份</span>}
                          </div>
                        </div>
                      )}
                      <div className="diet-recipe-card-body">
                        <div className="diet-recipe-card-head">
                          <h3>
                            <button
                              type="button"
                              className="diet-recipe-title-link"
                              onClick={() => setSelectedId(recipe.id)}
                            >
                              {recipe.name}
                            </button>
                          </h3>
                          <span className="diet-recipe-version">v{recipe.version}</span>
                        </div>
                        <p className="diet-recipe-subtitle muted">
                          {mealRoles[recipe.meal_role]} ·{" "}
                          {recipe.meal_types.map((m) => meals[m]).join(" / ")}
                          {recipe.yield_servings ? ` · ${recipe.yield_servings} 份` : ""}
                          {recipe.prep_minutes !== null ? ` · ${recipe.prep_minutes} 分钟` : ""}
                        </p>
                        <div className="diet-recipe-nutrients">
                          <span className="diet-recipe-nutrient-chip">
                            整批热量：{rangeText(recipe.evidence.nutrients.calories_kcal.value, "calories_kcal")}
                          </span>
                          <span className="diet-recipe-nutrient-chip">
                            蛋白：{rangeText(recipe.evidence.nutrients.protein_g.value, "protein_g")}
                          </span>
                          {servingsNum !== null && (
                            <small className="diet-recipe-nutrient-chip is-muted">
                              单份参考：
                              {rangeText(
                                scaledRange(recipe.evidence.nutrients.calories_kcal.value, 1 / servingsNum),
                                "calories_kcal",
                              )}
                            </small>
                          )}
                        </div>
                        <div className="diet-recipe-badges">
                          <span className="diet-recipe-badge">
                            {recipe.nutrition_mode === "ingredient_calculated"
                              ? "原料汇总估算"
                              : "本人手填"}
                          </span>
                          {recipe.compliance.has_unverified_allergens ? (
                            <span className="diet-recipe-badge is-warning">过敏原未核验</span>
                          ) : presentAllergens.length ? (
                            <span className="diet-recipe-badge">
                              含 {presentAllergens.join("、")}
                            </span>
                          ) : (
                            <span className="diet-recipe-badge">过敏原已标注</span>
                          )}
                          {recipe.compliance.stale_ingredients.length > 0 && (
                            <span className="diet-recipe-badge is-warning">原料已变更</span>
                          )}
                          {!recipe.compliance.eligible_for_auto_recommendation && (
                            <span className="diet-recipe-badge is-warning">仅自用/需复核</span>
                          )}
                          {recipe.deleted_at && (
                            <span className="diet-recipe-badge is-danger">已删除</span>
                          )}
                        </div>
                        <div className="diet-recipe-card-actions">
                          <button
                            type="button"
                            className="button button-soft"
                            onClick={() => setSelectedId(recipe.id)}
                          >
                            查看做法
                          </button>
                          {!recipe.deleted_at ? (
                            <>
                              <button
                                type="button"
                                className="button button-secondary"
                                disabled={!online || busy}
                                onClick={() => void openQuickAction(toPreset(recipe), false)}
                              >
                                <Utensils size={14} />
                                记入饮食
                              </button>
                              <button
                                type="button"
                                className="button button-secondary"
                                disabled={!online || busy}
                                onClick={() => void openQuickAction(toPreset(recipe), true)}
                              >
                                <CalendarPlus size={14} />
                                加入餐单
                              </button>
                              <div className="diet-recipe-card-icons">
                                <button
                                  type="button"
                                  className="icon-button"
                                  title="编辑食谱"
                                  aria-label={`编辑 ${recipe.name}`}
                                  disabled={!online || busy}
                                  onClick={() => void openEditById(recipe.id)}
                                >
                                  <Edit3 size={16} />
                                </button>
                                <button
                                  type="button"
                                  className="icon-button"
                                  title="删除食谱"
                                  aria-label={`删除 ${recipe.name}`}
                                  disabled={!online || busy}
                                  onClick={() => void lifecycleChange(recipe, "delete")}
                                >
                                  <Trash2 size={16} />
                                </button>
                              </div>
                            </>
                          ) : (
                            <button
                              type="button"
                              className="button button-secondary"
                              disabled={!online || busy}
                              onClick={() => void lifecycleChange(recipe, "restore")}
                            >
                              <ArchiveRestore size={15} />
                              恢复
                            </button>
                          )}
                        </div>
                      </div>
                    </article>
                  );
                })}
              </div>
            </>
          )}
          {cursor && (
            <button
              type="button"
              className="button button-secondary diet-load-more"
              disabled={busy}
              onClick={() => void loadMore()}
            >
              加载更多食谱
            </button>
          )}
        </>
      )}

      {adaptOpen && (
        <CatalogAdaptDialog
          onClose={() => setAdaptOpen(false)}
          onAdapted={(input) => {
            setAdaptOpen(false);
            setEditorState({ initialInput: input });
          }}
        />
      )}

      {editorState && (
        <PersonalRecipeEditor
          recipe={editorState.recipe}
          initialInput={editorState.initialInput}
          staleNotice={editorState.staleNotice}
          onClose={() => setEditorState(null)}
          onPreview={showPreview}
        />
      )}

      {intakeDialog && (
        <IntakeEditor
          date={intakeDialog.date}
          presetRecipe={intakeDialog.preset}
          plan={intakeDialog.plan}
          onClose={() => setIntakeDialog(null)}
          onPreview={showPreview}
        />
      )}

      {preview && (
        <DietPreview
          value={preview}
          onClose={closePreview}
          onSaved={() => {
            setSuccess("已保存。");
            closePreview();
          }}
        />
      )}
    </div>
  );
}
