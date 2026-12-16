import { apiRequest, privateResponse } from "../../lib/api";
import type {
  DietLog,
  DietPlan,
  Draft,
  Page,
  PersonalFood,
  PersonalRecipeCalculationPreview,
  PersonalRecipeDetail,
  PersonalRecipeInput,
  PersonalRecipeSummary,
  PlanMealView,
  Preview,
} from "./types";

export function dietGet<T>(path: string): Promise<T> { return apiRequest<T>(`/api/v1/diet${path}`); }
export function dietWrite<T>(path: string, body: unknown, version?: number, method = "POST", key: string = crypto.randomUUID()): Promise<T> {
  return apiRequest<T>(`/api/v1/diet${path}`, { method, headers: { "Idempotency-Key": key, ...(version !== undefined ? { "If-Match": `"${version}"` } : {}) }, body: JSON.stringify(body) });
}
export function confirmDiet(value: Draft | Preview, approved: boolean): Promise<unknown> {
  return dietWrite(`/previews/${value.id}/confirm`, { approved, preview_version: value.version, content_hash: "preview_hash" in value ? value.preview_hash : value.content_hash }, value.version, "POST", `confirm:${value.id}:${value.version}:${approved}`);
}
async function loadPage<T extends { id: string }>(path: string, detail: string): Promise<Page<T>> {
  const page = await dietGet<Page<T | { ref: { id: string } }>>(path);
  const items = await Promise.all(page.items.map((item) => "ref" in item ? dietGet<T>(`${detail}/${encodeURIComponent(item.ref.id)}`) : item));
  return { ...page, items };
}
export function loadLogs(path: string) { return loadPage<DietLog>(path, "/logs"); }
export function loadDrafts(path: string) { return loadPage<Draft>(path, "/drafts"); }
export function loadPersonalFoods(path: string) { return loadPage<PersonalFood>(path, "/foods"); }
export async function loadPersonalRecipes(path: string): Promise<Page<PersonalRecipeSummary>> {
  const page = await dietGet<Page<PersonalRecipeSummary | { ref: { id: string } }>>(path);
  const items = await Promise.all(page.items.map(async (item) => {
    if (!("ref" in item)) return item;
    const detail = await dietGet<PersonalRecipeDetail>(`/personal-recipes/${encodeURIComponent(item.ref.id)}`);
    return {
      id: detail.recipe.id,
      version: detail.recipe.version,
      name: detail.recipe.name,
      meal_types: detail.recipe.meal_types,
      meal_role: detail.recipe.meal_role,
      nutrition_mode: detail.recipe.nutrition_mode,
      yield_servings: detail.recipe.yield_servings,
      serving_label: detail.recipe.serving_label,
      yield_cooked_grams: detail.recipe.yield_cooked_grams,
      prep_minutes: detail.recipe.prep_minutes,
      evidence: detail.recipe.evidence,
      allergens: detail.recipe.allergens,
      media_ids: detail.recipe.media_ids,
      compliance: detail.compliance,
      created_at: detail.recipe.created_at,
      updated_at: detail.recipe.updated_at,
      deleted_at: detail.recipe.deleted_at,
    };
  }));
  return { ...page, items };
}
export function loadPersonalRecipeDetail(id: string) {
  return dietGet<PersonalRecipeDetail>(`/personal-recipes/${encodeURIComponent(id)}`);
}
export function calculatePersonalRecipePreview(data: PersonalRecipeInput) {
  return apiRequest<PersonalRecipeCalculationPreview>("/api/v1/diet/personal-recipes/calculate-preview", {
    method: "POST",
    body: JSON.stringify(data),
  });
}
export function adaptCatalogRecipe(catalogRecipeId: number) {
  return apiRequest<PersonalRecipeInput>(`/api/v1/diet/personal-recipes/from-catalog/${catalogRecipeId}`, {
    method: "POST",
  });
}
export async function uploadRecipeImages(files: File[], key: string = crypto.randomUUID()): Promise<string[]> {
  const body = new FormData();
  body.set("kind", "recipe_image");
  files.forEach((file) => body.append("files", file));
  const response = await privateResponse("/api/v1/diet/media", {
    method: "POST",
    headers: { "Idempotency-Key": key },
    body,
  });
  const result = await response.json() as { items: { id: string }[] };
  return result.items.map((item) => item.id);
}
export function loadPlanLibrary(path: string) { return loadPage<DietPlan>(path, "/plans"); }
export async function loadPlanMeals(path: string): Promise<Page<PlanMealView>> {
  const page = await dietGet<Page<PlanMealView | { ref: { id: string } }>>(path);
  const items = await Promise.all(page.items.map((item) => "ref" in item ? dietGet<PlanMealView>(`/planned-meals/${item.ref.id}`) : item));
  return { ...page, items };
}
