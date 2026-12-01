"""Bounded owner-scoped projections with epoch-bound signed keyset cursors."""

from __future__ import annotations

import base64
import hashlib
import hmac
import json
import re
from collections.abc import Callable
from datetime import UTC, date, datetime
from typing import Annotated, Any, Literal, TypeVar

from pydantic import AwareDatetime, BaseModel, Field, ValidationError, model_validator

from nutripilot.application.personal_recipe_service import inspect_personal_recipe
from nutripilot.domain.diet import (
    GOAL_NUTRIENTS,
    NUTRIENTS,
    AllergenFact,
    DayStatus,
    DietError,
    DietModel,
    DifferenceRange,
    MealType,
    NutritionSnapshot,
    PositiveDecimal,
    ShortText,
    SubmissionAnchor,
    summarize_nutrition,
)
from nutripilot.domain.diet_analysis import (
    DailyAnalysis,
    DailyDeviation,
    WeeklyAnalysis,
    daily_analysis,
    diet_deviation,
    weekly_analysis,
)
from nutripilot.domain.diet_records import (
    DietDayDeclaration,
    DietLog,
    DietPlan,
    FoodHit,
    IntakeDraft,
    NutritionTarget,
    PersonalFood,
    PlannedMeal,
    ResourceRef,
    TargetPeriod,
    target_on,
    target_periods,
)
from nutripilot.domain.personal_recipes import (
    MealRole,
    PersonalRecipe,
    PersonalRecipeSummary,
    RecipeComplianceReport,
    RecipeNutritionMode,
    StaleIngredientNotice,
    check_recipe_allergen_gate,
    summarize_recipe,
)
from nutripilot.safety import merge_dietary_terms
from nutripilot.safety.dietary import has_dietary_conflict, match_ingredient
from nutripilot.tools.local.diet_models import (
    GetDietDeviation,
    GetDietLogs,
    GetMealPlans,
    GetNutritionSummary,
    GetNutritionTargets,
    GetPersonalRecipe,
    GetRecommendationContext,
    IDScope,
    RangeScope,
    SearchFoods,
    SearchPersonalRecipes,
)
from nutripilot.tools.local.ports import DietFoodSearch, DietStore, DietTransaction

T = TypeVar("T", bound=BaseModel)


async def recommendation_records(
    tx: DietTransaction, day: date, meal_type: MealType | None, *, future: bool, now: datetime,
) -> tuple[list[DietLog], DietDayDeclaration | None, NutritionTarget | None,
           list[tuple[PlannedMeal, int]], str]:
    logs = [] if future else [
        log for log in await tx.list_logs(day, day)
        if not log.deleted_at and (log.occurred_at is None or log.occurred_at <= now)
    ]
    declarations = [] if future else await tx.list_day_status(day, day)
    declaration = declarations[0] if declarations else None
    target = target_on(await tx.list_targets(), day)
    plans = [
        (meal, sum(log.deleted_at is None for log in await tx.list_source_logs(meal.id)))
        for meal in await tx.planned_meals_in_range(day, day)
        if not meal_type or meal.meal_type == meal_type
    ]
    versions = [
        sorted((str(log.id), log.version) for log in logs),
        (declaration.version, declaration.status) if declaration else None,
        (str(target.id), target.version) if target else None,
        sorted((str(meal.id), meal.version, count) for meal, count in plans),
    ]
    fingerprint = hashlib.sha256(json.dumps(versions).encode()).hexdigest()
    return logs, declaration, target, plans, fingerprint


class CollectionScope(DietModel):
    kind: Literal["collection"] = "collection"
    resource: Literal["drafts", "personal_foods", "personal_recipes"]


class CollectionQuery(DietModel):
    scope: CollectionScope
    cursor: Annotated[str, Field(min_length=1, max_length=2048)] | None = None
    limit: Annotated[int, Field(strict=True, ge=1, le=50)] = 20
    include_deleted: bool = False


class PlanLibraryQuery(DietModel):
    scope: RangeScope
    cursor: Annotated[str, Field(min_length=1, max_length=2048)] | None = None
    limit: Annotated[int, Field(strict=True, ge=1, le=50)] = 20
    include_deleted: bool = False

    @model_validator(mode="after")
    def bounded(self) -> PlanLibraryQuery:
        self.scope.check_limit(31)
        return self


class PlanIDScope(DietModel):
    kind: Literal["plan"] = "plan"
    id: Annotated[str, Field(min_length=1, max_length=120)]


class PlanMealsQuery(DietModel):
    scope: PlanIDScope
    cursor: Annotated[str, Field(min_length=1, max_length=2048)] | None = None
    limit: Annotated[int, Field(strict=True, ge=1, le=50)] = 20


class QueryWarning(DietModel):
    code: str
    field: str | None = None
    message: str


class PlanMealView(DietModel):
    plan: DietPlan
    meal: PlannedMeal
    actual_refs: list[ResourceRef]


class PersonalRecipeSearchHit(DietModel):
    """Sanitized personal recipe projection for recommendation/search (omits step prose)."""

    recipe_ref: ResourceRef
    name: ShortText
    aliases: list[ShortText] = Field(default_factory=list)
    meal_types: list[MealType] = Field(default_factory=list)
    meal_role: MealRole
    yield_servings: PositiveDecimal | None = None
    serving_label: ShortText | None = None
    prep_minutes: int | None = None
    nutrition_mode: RecipeNutritionMode
    nutrients: NutritionSnapshot
    allergens: list[AllergenFact] = Field(default_factory=list)
    ingredient_names: list[str] = Field(default_factory=list)
    recommendation_eligible: bool
    explicit_match: bool = False
    has_unknown_nutrition: bool = False
    has_unverified_allergens: bool = False
    stale_ingredients: list[StaleIngredientNotice] = Field(default_factory=list)
    warnings: list[str] = Field(default_factory=list)


class PersonalRecipeSearchPage(DietModel):
    kind: Literal["personal_recipes"] = "personal_recipes"
    scope: SearchPersonalRecipes
    as_of: AwareDatetime
    diet_epoch: int
    items: list[PersonalRecipeSearchHit] = Field(default_factory=list)
    next_cursor: None = None
    truncated: bool = False
    warnings: list[QueryWarning] = Field(default_factory=list)


class PersonalRecipeToolDetail(DietModel):
    kind: Literal["personal_recipe"] = "personal_recipe"
    scope: ResourceRef
    as_of: AwareDatetime
    diet_epoch: int
    recipe: PersonalRecipe
    compliance: RecipeComplianceReport
    raw_ingredients: str
    citation: dict[str, Any]
    warnings: list[str] = Field(default_factory=list)


_PERSONAL_QUERY_PREFIX_RE = re.compile(
    r"^(?:我(?:的|存的|自己做的)?|私人(?:的)?|个人(?:的)?|私房(?:的)?|自制(?:的)?)\s*"
)


def _clean_recipe_query(text: str | None) -> str:
    if not text:
        return ""
    cleaned = _PERSONAL_QUERY_PREFIX_RE.sub("", text.strip())
    for suffix in ("私人食谱", "个人食谱", "食谱", "菜谱", "的做法", "怎么做"):
        cleaned = cleaned.replace(suffix, "")
    return cleaned.strip()


class ReferenceOnly(DietModel):
    ref: ResourceRef
    reason: Literal["object_too_large"] = "object_too_large"


class QueryPage[T: BaseModel](DietModel):
    kind: Literal[
        "food_hits",
        "plans",
        "logs",
        "summary",
        "targets",
        "deviation",
        "drafts",
        "personal_foods",
        "personal_recipes",
        "plan_library",
    ]
    scope: RangeScope | IDScope | SearchFoods | CollectionScope | PlanIDScope
    as_of: AwareDatetime
    diet_epoch: int
    items: list[T | ReferenceOnly]
    next_cursor: str | None = None
    truncated: bool = False
    warnings: list[QueryWarning] = Field(default_factory=list)
    preview: None = None
    job: None = None


class _Cursor(DietModel):
    owner: Annotated[int, Field(strict=True, gt=0)]
    query_hash: str
    diet_epoch: Annotated[int, Field(strict=True, ge=0)]
    last_key: str


class DietQueryService:
    def __init__(
        self,
        store: DietStore,
        foods: DietFoodSearch,
        *,
        default_timezone: str,
        cursor_secret: bytes,
        clock: Callable[[], datetime] | None = None,
    ) -> None:
        if len(cursor_secret) < 32:
            raise ValueError("Diet cursors require at least 32 bytes of signing material.")
        self.store, self.foods = store, foods
        self.default_timezone, self.cursor_secret = default_timezone, cursor_secret
        self.clock = clock or (lambda: datetime.now(UTC))

    async def recommendation_context(
        self, user_id: int, request: GetRecommendationContext, anchor: SubmissionAnchor,
    ) -> dict[str, object]:
        day = request.local_date or anchor.anchor_local_date
        async with self.store.transaction(user_id, default_timezone=self.default_timezone) as tx:
            now = self.clock()
            future = day > anchor.anchor_local_date
            logs, declaration, target, relevant, fingerprint = await recommendation_records(
                tx, day, request.meal_type, future=future, now=now,
            )
            snapshots = [item.nutrition_snapshot for log in logs for item in log.items]
            status: DayStatus = declaration.status if declaration else "open"
            actual = summarize_nutrition(
                snapshots, record_count=len(logs),
                day_status="open" if logs and status == "no_intake" else status,
            )
            goals = target.goals if target else None
            differences = {}
            for name in GOAL_NUTRIENTS:
                goal = getattr(goals, name, None)
                total = actual.nutrients[name].total
                if goal is not None and total is not None and logs:
                    differences[name] = DifferenceRange(
                        lower=goal.lower - total.upper, upper=goal.upper - total.lower,
                    ).model_dump(mode="json")
            planned = []
            for meal, recorded_count in relevant[:8]:
                planned.append({
                    "plan_id": meal.plan_id,
                    "meal_ref": {"id": str(meal.id), "version": meal.version},
                    "meal_type": meal.meal_type,
                    "recorded_count": recorded_count,
                    "item_count": len(meal.items),
                    "items_truncated": len(meal.items) > 5,
                    "items": [{
                        "name": item.name_snapshot,
                        "quantity": item.quantity.model_dump(mode="json"),
                    } for item in meal.items[:5]],
                    "nutrition": summarize_nutrition(
                        (item.nutrition_snapshot for item in meal.items), record_count=1,
                    ).model_dump(mode="json"),
                })
            return {
                "local_date": day.isoformat(),
                "timezone": anchor.timezone,
                "as_of": now.isoformat(),
                "diet_epoch": tx.state.diet_epoch,
                "fingerprint": fingerprint,
                "future": future,
                "version": 1,
                "meal_type": request.meal_type,
                "actual": None if future else actual.model_dump(mode="json"),
                "actual_refs": [{"id": str(log.id), "version": log.version} for log in logs[:8]],
                "actual_refs_truncated": len(logs) > 8,
                "actual_basis": {
                    name: sorted({item.nutrient(name).basis for item in snapshots})
                    for name in NUTRIENTS
                },
                "untimed_records": sum(log.occurred_at is None for log in logs),
                "target": goals.model_dump(mode="json") if goals else None,
                "target_ref": {"id": str(target.id), "version": target.version} if target else None,
                "conditional_gap": differences,
                "planned_meals": planned,
                "plan_count": len(relevant),
                "plans_truncated": len(relevant) > len(planned),
            }

    async def drafts(self, user_id: int, request: CollectionQuery) -> QueryPage[IntakeDraft]:
        async with self.store.transaction(user_id, default_timezone=self.default_timezone) as tx:
            rows = [
                draft
                for draft in await tx.list_drafts()
                if draft.expires_at > self.clock() and draft.state in ("ready", "needs_input")
            ]
            return self._page(
                tx,
                request,
                "drafts",
                request.scope,
                rows,
                key=lambda row: f"{row.created_at.isoformat()}:{row.id}",
                ref=lambda row: ResourceRef(kind="draft", id=row.id, version=row.version),
            )

    async def personal_foods(
        self, user_id: int, request: CollectionQuery
    ) -> QueryPage[PersonalFood]:
        async with self.store.transaction(user_id, default_timezone=self.default_timezone) as tx:
            rows = await tx.list_personal_foods(include_deleted=request.include_deleted)
            return self._page(
                tx,
                request,
                "personal_foods",
                request.scope,
                rows,
                key=lambda row: f"{row.name.casefold()}:{row.id}",
                ref=lambda row: ResourceRef(kind="personal_food", id=row.id, version=row.version),
            )

    async def personal_recipes(
        self,
        user_id: int,
        request: CollectionQuery,
        *,
        search_query: str | None = None,
        meal_type: MealType | None = None,
        meal_role: MealRole | None = None,
    ) -> QueryPage[PersonalRecipeSummary]:
        async with self.store.transaction(user_id, default_timezone=self.default_timezone) as tx:
            recipes = await tx.list_personal_recipes(include_deleted=request.include_deleted)
            needle = search_query.strip().casefold() if search_query else ""
            filtered = [
                recipe
                for recipe in recipes
                if (
                    not needle
                    or needle
                    in " ".join(
                        [
                            recipe.name,
                            *recipe.aliases,
                            *recipe.tags,
                            *(item.name_snapshot for item in recipe.ingredients),
                        ]
                    ).casefold()
                )
                and (meal_type is None or meal_type in recipe.meal_types)
                and (meal_role is None or recipe.meal_role == meal_role)
            ]
            rows: list[PersonalRecipeSummary] = []
            for recipe in filtered:
                compliance, _, _ = await inspect_personal_recipe(tx, self.foods, recipe)
                rows.append(summarize_recipe(recipe, compliance))
            return self._page(
                tx,
                request,
                "personal_recipes",
                request.scope,
                rows,
                key=lambda row: f"{row.name.casefold()}:{row.id}",
                ref=lambda row: ResourceRef(
                    kind="personal_recipe", id=row.id, version=row.version
                ),
            )

    async def search_personal_recipes(
        self,
        user_id: int,
        request: SearchPersonalRecipes,
    ) -> PersonalRecipeSearchPage:
        async with self.store.transaction(user_id, default_timezone=self.default_timezone) as tx:
            recipes = await tx.list_personal_recipes(include_deleted=False)
            now = self.clock()
            cleaned_query = _clean_recipe_query(request.query).casefold()
            declared_allergens = merge_dietary_terms(request.excluded_allergens)
            excluded_ingredients = merge_dietary_terms(request.excluded_ingredients)
            required = [item.strip() for item in request.required_ingredients if item.strip()]
            scored: list[tuple[bool, bool, datetime, PersonalRecipeSearchHit]] = []
            for recipe in recipes:
                if request.meal_type is not None and request.meal_type not in recipe.meal_types:
                    continue
                if request.meal_role is not None and recipe.meal_role != request.meal_role:
                    continue
                ingredient_names = [item.name_snapshot for item in recipe.ingredients]
                if required and not all(
                    match_ingredient(term, ingredient_names) for term in required
                ):
                    continue
                haystack = " ".join(
                    [recipe.name, *recipe.aliases, *recipe.tags, *ingredient_names]
                ).casefold()
                if cleaned_query and cleaned_query not in haystack:
                    continue
                name_candidates = [recipe.name.casefold(), *(a.casefold() for a in recipe.aliases)]
                explicit_match = bool(
                    cleaned_query
                    and any(
                        cleaned_query == cand or cleaned_query in cand or cand in cleaned_query
                        for cand in name_candidates
                    )
                )
                compliance, known_allergens, absent_map = await inspect_personal_recipe(
                    tx, self.foods, recipe, declared_allergens=declared_allergens,
                )
                present_allergens = [
                    *(fact.name for fact in recipe.allergens if fact.state == "known_present"),
                    *known_allergens,
                ]
                if has_dietary_conflict(
                    meal_allergens=present_allergens,
                    meal_ingredients=[recipe.name, *recipe.aliases, *ingredient_names],
                    declared_allergens=declared_allergens,
                    excluded_ingredients=excluded_ingredients,
                ):
                    continue
                gate_ok, gate_warnings = check_recipe_allergen_gate(
                    recipe,
                    declared_allergens=declared_allergens,
                    excluded_ingredients=excluded_ingredients,
                    known_ingredient_allergens=known_allergens,
                    unverified_allergen_ingredients=compliance.has_unverified_allergens,
                    ingredient_allergen_absent=absent_map,
                )
                eligible = compliance.eligible_for_auto_recommendation and gate_ok
                warnings = list(dict.fromkeys([*compliance.review_warnings, *gate_warnings]))
                hit = PersonalRecipeSearchHit(
                    recipe_ref=ResourceRef(
                        kind="personal_recipe", id=recipe.id, version=recipe.version
                    ),
                    name=recipe.name,
                    aliases=recipe.aliases,
                    meal_types=recipe.meal_types,
                    meal_role=recipe.meal_role,
                    yield_servings=recipe.yield_servings,
                    serving_label=recipe.serving_label,
                    prep_minutes=recipe.prep_minutes,
                    nutrition_mode=recipe.nutrition_mode,
                    nutrients=recipe.evidence.nutrients,
                    allergens=recipe.allergens,
                    ingredient_names=ingredient_names,
                    recommendation_eligible=eligible,
                    explicit_match=explicit_match,
                    has_unknown_nutrition=compliance.has_unknown_nutrition,
                    has_unverified_allergens=compliance.has_unverified_allergens,
                    stale_ingredients=compliance.stale_ingredients,
                    warnings=warnings,
                )
                scored.append((explicit_match, eligible, recipe.updated_at, hit))
            scored.sort(key=lambda row: (row[0], row[1], row[2]), reverse=True)
            selected = [row[3] for row in scored[: request.limit]]
            return PersonalRecipeSearchPage(
                scope=request,
                as_of=now,
                diet_epoch=tx.state.diet_epoch,
                items=selected,
                truncated=len(scored) > len(selected),
            )

    async def get_personal_recipe(
        self,
        user_id: int,
        request: GetPersonalRecipe,
    ) -> PersonalRecipeToolDetail:
        async with self.store.transaction(user_id, default_timezone=self.default_timezone) as tx:
            now = self.clock()
            recipe: PersonalRecipe | None = None
            if request.recipe_id is not None:
                loaded = await tx.get_personal_recipe(request.recipe_id)
                if loaded is None:
                    if await tx.get_tombstone("personal_recipe", request.recipe_id):
                        raise DietError(
                            "RESOURCE_PURGED", "Personal recipe was permanently removed."
                        )
                    raise DietError("NOT_FOUND", "Personal recipe not found.")
                if loaded.deleted_at is not None:
                    raise DietError("NOT_FOUND", "Personal recipe not found.")
                recipe = loaded
            else:
                query = _clean_recipe_query(request.name).casefold()
                active = await tx.list_personal_recipes(include_deleted=False)
                exact = [
                    row
                    for row in active
                    if row.name.casefold() == query
                    or any(alias.casefold() == query for alias in row.aliases)
                ]
                matches = exact
                if not matches and query:
                    matches = [
                        row
                        for row in active
                        if query in row.name.casefold()
                        or any(query in alias.casefold() for alias in row.aliases)
                    ]
                if not matches:
                    raise DietError("NOT_FOUND", "Personal recipe not found.")
                if len(matches) > 1:
                    raise DietError(
                        "RECIPE_NAME_AMBIGUOUS",
                        "找到多道匹配的私人食谱，请确认你要查看哪一道："
                        + "、".join(row.name for row in matches[:5])
                        + "。",
                        details={
                            "candidates": [
                                {"recipe_id": str(row.id), "name": row.name}
                                for row in matches[:5]
                            ]
                        },
                    )
                recipe = matches[0]
            compliance, known_allergens, _ = await inspect_personal_recipe(tx, self.foods, recipe)
            raw_ingredients = "、".join(
                f"{item.name_snapshot} {item.quantity_text}".strip()
                + ("（不计入食用）" if not item.consumed else "")
                + ("（可选）" if item.optional else "")
                for item in recipe.ingredients
            )
            warnings = list(compliance.review_warnings)
            present_allergens = [
                *(fact.name for fact in recipe.allergens if fact.state == "known_present"),
                *known_allergens,
            ]
            if present_allergens:
                warnings.append(
                    f"私人食谱标注/原料含过敏原：{'、'.join(dict.fromkeys(present_allergens))}。"
                )
            return PersonalRecipeToolDetail(
                scope=ResourceRef(kind="personal_recipe", id=recipe.id, version=recipe.version),
                as_of=now,
                diet_epoch=tx.state.diet_epoch,
                recipe=recipe,
                compliance=compliance,
                raw_ingredients=raw_ingredients,
                citation={
                    "source_id": f"personal_recipe:{recipe.id}",
                    "title": f"{recipe.name}（私人食谱 v{recipe.version}）",
                    "source_type": "personal_recipe",
                },
                warnings=list(dict.fromkeys(warnings)),
            )

    async def plan_library(self, user_id: int, request: PlanLibraryQuery) -> QueryPage[DietPlan]:
        async with self.store.transaction(user_id, default_timezone=self.default_timezone) as tx:
            rows = await tx.list_plans(
                request.scope.start_date,
                request.scope.end_date,
                include_deleted=request.include_deleted,
            )
            return self._page(
                tx,
                request,
                "plan_library",
                request.scope,
                rows,
                key=lambda row: f"{row.start_date}:{row.id}",
                ref=lambda row: ResourceRef(kind="plan", id=row.id, version=row.version),
            )

    async def plan_meals(self, user_id: int, request: PlanMealsQuery) -> QueryPage[PlanMealView]:
        async with self.store.transaction(user_id, default_timezone=self.default_timezone) as tx:
            plan = await tx.get_plan(request.scope.id)
            if plan is None:
                raise DietError("NOT_FOUND", "Plan not found.")
            rows = []
            for meal in await tx.list_planned_meals(plan.id):
                actual = await tx.list_source_logs(meal.id)
                rows.append(
                    PlanMealView(
                        plan=plan,
                        meal=meal,
                        actual_refs=[
                            ResourceRef(kind="log", id=log.id, version=log.version)
                            for log in actual
                            if log.deleted_at is None
                        ],
                    )
                )
            return self._page(
                tx,
                request,
                "plans",
                request.scope,
                rows,
                key=lambda row: f"{row.meal.local_date}:{row.meal.meal_type}:{row.meal.id}",
                ref=lambda row: ResourceRef(
                    kind="planned_meal", id=row.meal.id, version=row.meal.version
                ),
            )

    async def logs(self, user_id: int, request: GetDietLogs) -> QueryPage[DietLog]:
        async with self.store.transaction(user_id, default_timezone=self.default_timezone) as tx:
            if isinstance(request.scope, IDScope):
                selected = await tx.get_log(request.scope.id)
                if selected is None or (selected.deleted_at and not request.include_deleted):
                    raise DietError("NOT_FOUND", "Record not found.")
                rows = [selected]
            else:
                rows = await tx.list_logs(
                    request.scope.start_date,
                    request.scope.end_date,
                    include_deleted=request.include_deleted,
                )
            rows = [
                row
                for row in rows
                if (request.meal_type is None or row.temporal.meal_type == request.meal_type)
                and (
                    not request.food_query
                    or any(
                        request.food_query.casefold() in item.name_snapshot.casefold()
                        for item in row.items
                    )
                )
            ]
            return self._page(
                tx,
                request,
                "logs",
                request.scope,
                rows,
                key=lambda row: f"{row.temporal.local_date}:{row.temporal.meal_type}:{row.id}",
                ref=lambda row: ResourceRef(kind="log", id=row.id, version=row.version),
            )

    async def plans(self, user_id: int, request: GetMealPlans) -> QueryPage[PlanMealView]:
        async with self.store.transaction(user_id, default_timezone=self.default_timezone) as tx:
            if isinstance(request.scope, IDScope):
                plan = await tx.get_plan(str(request.scope.id))
                if plan is None or plan.deleted_at:
                    raise DietError("NOT_FOUND", "Plan not found.")
                selected = [plan]
            else:
                selected = await tx.list_plans(request.scope.start_date, request.scope.end_date)
            rows = []
            for plan in selected:
                for meal in await tx.list_planned_meals(plan.id):
                    if request.meal_type and meal.meal_type != request.meal_type:
                        continue
                    if isinstance(request.scope, RangeScope) and not (
                        request.scope.start_date <= meal.local_date <= request.scope.end_date
                    ):
                        continue
                    actual = await tx.list_source_logs(meal.id)
                    rows.append(
                        PlanMealView(
                            plan=plan,
                            meal=meal,
                            actual_refs=[
                                ResourceRef(kind="log", id=log.id, version=log.version)
                                for log in actual
                                if log.deleted_at is None
                            ],
                        )
                    )
            return self._page(
                tx,
                request,
                "plans",
                request.scope,
                rows,
                key=lambda row: f"{row.meal.local_date}:{row.meal.meal_type}:{row.meal.id}",
                ref=lambda row: ResourceRef(
                    kind="planned_meal", id=row.meal.id, version=row.meal.version
                ),
            )

    async def summary(
        self,
        user_id: int,
        request: GetNutritionSummary,
    ) -> QueryPage[DailyAnalysis | WeeklyAnalysis]:
        async with self.store.transaction(user_id, default_timezone=self.default_timezone) as tx:
            scope = request.scope
            days = daily_analysis(
                scope.start_date,
                scope.end_date,
                await tx.list_logs(scope.start_date, scope.end_date),
                await tx.planned_meals_in_range(scope.start_date, scope.end_date),
                await tx.list_day_status(scope.start_date, scope.end_date),
                await tx.list_targets(),
            )
            if request.nutrients:
                days = (
                    [
                        day.model_copy(
                            update={
                                "actual": day.actual.model_copy(
                                    update={
                                        "nutrients": {
                                            name: day.actual.nutrients[name]
                                            for name in request.nutrients
                                        }
                                    }
                                ),
                                "planned": day.planned.model_copy(
                                    update={
                                        "nutrients": {
                                            name: day.planned.nutrients[name]
                                            for name in request.nutrients
                                        }
                                    }
                                ),
                                "target_comparison": {
                                    name: value
                                    for name, value in day.target_comparison.items()
                                    if name in request.nutrients
                                },
                            }
                        )
                        for day in days
                    ]
                    if request.granularity == "day"
                    else days
                )
            rows: list[DailyAnalysis | WeeklyAnalysis] = (
                list(days) if request.granularity == "day" else list(weekly_analysis(days))
            )
            if request.granularity == "week" and request.nutrients:
                rows = [
                    row.model_copy(
                        update={
                            "nutrients": {name: row.nutrients[name] for name in request.nutrients},
                        }
                    )
                    if isinstance(row, WeeklyAnalysis)
                    else row
                    for row in rows
                ]
            # Aggregate responses have no cursor parameter; never silently trim them.
            return QueryPage[DailyAnalysis | WeeklyAnalysis](
                kind="summary",
                scope=scope,
                as_of=self.clock(),
                diet_epoch=tx.state.diet_epoch,
                items=list(rows),
            )

    async def deviation(self, user_id: int, request: GetDietDeviation) -> QueryPage[DailyDeviation]:
        async with self.store.transaction(user_id, default_timezone=self.default_timezone) as tx:
            scope = request.scope
            plans = await tx.list_plans(scope.start_date, scope.end_date)
            if request.plan_id is not None:
                selected = await tx.get_plan(str(request.plan_id))
                if selected is None or selected.deleted_at:
                    raise DietError("NOT_FOUND", "Plan not found.")
                plans = [selected]
            meals = [
                meal
                for plan in plans
                for meal in await tx.list_planned_meals(plan.id)
                if scope.start_date <= meal.local_date <= scope.end_date
            ]
            logs = await tx.list_logs(scope.start_date, scope.end_date)
            linked = {log.id: log for log in logs}
            for meal in meals:
                for log in await tx.list_source_logs(meal.id):
                    linked[log.id] = log
            days = daily_analysis(
                scope.start_date,
                scope.end_date,
                logs,
                meals,
                await tx.list_day_status(scope.start_date, scope.end_date),
                await tx.list_targets(),
            )
            return QueryPage[DailyDeviation](
                kind="deviation",
                scope=scope,
                as_of=self.clock(),
                diet_epoch=tx.state.diet_epoch,
                items=diet_deviation(
                    days,
                    meals,
                    list(linked.values()),
                    {
                        plan.id: ResourceRef(kind="plan", id=plan.id, version=plan.version)
                        for plan in plans
                    },
                ),
            )

    async def targets(
        self,
        user_id: int,
        request: GetNutritionTargets,
    ) -> QueryPage[TargetPeriod]:
        async with self.store.transaction(user_id, default_timezone=self.default_timezone) as tx:
            periods = target_periods(await tx.list_targets())
            selected = [
                period
                for period in periods
                if period.target.effective_date <= request.scope.end_date
                and (
                    period.end_date_exclusive is None
                    or period.end_date_exclusive > request.scope.start_date
                )
            ]
            return QueryPage[TargetPeriod](
                kind="targets",
                scope=request.scope,
                as_of=self.clock(),
                diet_epoch=tx.state.diet_epoch,
                items=selected,
            )

    async def search(self, user_id: int, request: SearchFoods) -> QueryPage[FoodHit]:
        async with self.store.transaction(user_id, default_timezone=self.default_timezone) as tx:
            hits = await self.foods.search(
                request.query,
                food_kind=request.food_kind,
                food_state=request.food_state,
                limit=request.limit + 1,
                now=self.clock(),
                tx=tx,
            )
            return QueryPage[FoodHit](
                kind="food_hits",
                scope=request,
                as_of=self.clock(),
                diet_epoch=tx.state.diet_epoch,
                items=hits[: request.limit],
                truncated=len(hits) > request.limit,
            )

    def _page(
        self,
        tx: DietTransaction,
        request: GetMealPlans | GetDietLogs | CollectionQuery | PlanLibraryQuery | PlanMealsQuery,
        kind: Literal[
            "plans", "logs", "drafts", "personal_foods", "personal_recipes", "plan_library"
        ],
        scope: IDScope | RangeScope | CollectionScope | PlanIDScope,
        rows: list[T],
        *,
        key: Callable[[T], str],
        ref: Callable[[T], ResourceRef],
    ) -> QueryPage[T]:
        query_hash = hashlib.sha256(
            json.dumps(
                request.model_dump(mode="json", exclude={"cursor", "limit"}),
                sort_keys=True,
                separators=(",", ":"),
            ).encode()
        ).hexdigest()
        query_hash = hashlib.sha256(f"{kind}:{query_hash}".encode()).hexdigest()
        rows = sorted(rows, key=key)
        if request.cursor:
            cursor = self._decode(request.cursor)
            if cursor.owner != tx.state.user_id or cursor.query_hash != query_hash:
                raise DietError("INVALID_CURSOR", "Cursor does not belong to this query.")
            if cursor.diet_epoch != tx.state.diet_epoch:
                raise DietError("DATA_CHANGED", "Data changed; restart pagination.")
            rows = [row for row in rows if key(row) > cursor.last_key]
        page = QueryPage[T](
            kind=kind,
            scope=scope,
            as_of=self.clock(),
            diet_epoch=tx.state.diet_epoch,
            items=[],
        )
        last_key = None
        for row in rows[: request.limit]:
            item: T | ReferenceOnly = row
            if len(row.model_dump_json().encode()) > 12 * 1024:
                item = ReferenceOnly(ref=ref(row))
            candidate = page.model_copy(update={"items": [*page.items, item]})
            if len(candidate.model_dump_json().encode()) > 14 * 1024:
                break
            page = candidate
            last_key = key(row)
        truncated = len(rows) > len(page.items)
        cursor_value = (
            self._encode(
                _Cursor(
                    owner=tx.state.user_id,
                    query_hash=query_hash,
                    diet_epoch=tx.state.diet_epoch,
                    last_key=last_key,
                )
            )
            if truncated and last_key is not None
            else None
        )
        return page.model_copy(update={"truncated": truncated, "next_cursor": cursor_value})

    def _encode(self, cursor: _Cursor) -> str:
        body = base64.urlsafe_b64encode(cursor.model_dump_json().encode()).decode().rstrip("=")
        signature = hmac.new(self.cursor_secret, body.encode(), hashlib.sha256).hexdigest()
        return f"{body}.{signature}"

    def _decode(self, value: str) -> _Cursor:
        try:
            body, signature = value.rsplit(".", 1)
            expected = hmac.new(self.cursor_secret, body.encode(), hashlib.sha256).hexdigest()
            if not hmac.compare_digest(signature, expected):
                raise ValueError("Invalid signature.")
            return _Cursor.model_validate_json(
                base64.urlsafe_b64decode(body + "=" * (-len(body) % 4))
            )
        except (ValueError, ValidationError) as exc:
            raise DietError("INVALID_CURSOR", "Invalid pagination cursor.") from exc
