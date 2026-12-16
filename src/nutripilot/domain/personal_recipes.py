"""Personal recipes: version-frozen ingredients, deterministic totals, and compliance gates."""

from __future__ import annotations

from collections.abc import Iterable
from datetime import datetime
from decimal import ROUND_CEILING, ROUND_FLOOR, Decimal, localcontext
from typing import Annotated, Literal, Self
from uuid import UUID

from pydantic import AwareDatetime, Field, StringConstraints, model_validator

from nutripilot.domain.diet import (
    CALCULATION_VERSION,
    DECIMAL_STEP,
    NUTRIENTS,
    TRASH_LIFETIME,
    AllergenFact,
    ClientKey,
    DietError,
    DietModel,
    FoodEvidenceSnapshot,
    Grams,
    IngredientFood,
    MassQuantity,
    MassRangeQuantity,
    MealType,
    Note,
    Nutrient,
    NutrientRange,
    NutrientSnapshot,
    NutritionSnapshot,
    PersonalFoodRef,
    PositiveDecimal,
    ServingsQuantity,
    ShortText,
    UnknownFood,
    UnknownQuantity,
    Version,
    VersionedDietResource,
    calculate_nutrition,
)
from nutripilot.safety.dietary import has_dietary_conflict, merge_dietary_terms
from nutripilot.safety.guards import RiskGuard

RECIPE_CALCULATION_NOTE = (
    "按私人食谱可食用投料与冻结原料资料汇总，未校正烹调损耗、吸水、蒸发与油盐残留；"
    "投料重量不等于成菜重量。"
)

RecipeIngredientFood = Annotated[
    IngredientFood | PersonalFoodRef | UnknownFood,
    Field(discriminator="kind"),
]
RecipeIngredientQuantity = Annotated[
    UnknownQuantity | MassQuantity | MassRangeQuantity | ServingsQuantity,
    Field(discriminator="kind"),
]
MealRole = Literal["complete_meal", "dish", "staple", "soup", "snack"]
RecipeNutritionMode = Literal["ingredient_calculated", "user_reported"]
StepText = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=1000)]


class PersonalRecipeIngredient(DietModel):
    client_item_key: ClientKey
    position: Annotated[int, Field(strict=True, ge=0)]
    name_snapshot: ShortText
    quantity_text: ShortText
    food_ref: RecipeIngredientFood
    quantity: RecipeIngredientQuantity
    consumed: bool = True
    exclusion_reason: Note | None = None
    optional: bool = False
    evidence_snapshot: FoodEvidenceSnapshot | None = None
    nutrition_snapshot: NutritionSnapshot
    calculation_version: str = CALCULATION_VERSION

    @model_validator(mode="after")
    def validate_ingredient(self) -> Self:
        if self.calculation_version != CALCULATION_VERSION:
            raise ValueError("Unsupported nutrition calculation version.")
        if not self.consumed and (
            self.exclusion_reason is None or not self.exclusion_reason.strip()
        ):
            raise ValueError("Non-consumed ingredients require an exclusion reason.")
        expected = calculate_recipe_ingredient_nutrition(
            self.quantity, self.evidence_snapshot, self.food_ref
        )
        if self.nutrition_snapshot != expected:
            raise ValueError("Ingredient nutrition must match its quantity and frozen evidence.")
        return self


def calculate_recipe_ingredient_nutrition(
    quantity: RecipeIngredientQuantity,
    evidence: FoodEvidenceSnapshot | None,
    food_ref: RecipeIngredientFood,
) -> NutritionSnapshot:
    """Compute ingredient nutrition; catalog raw/unspecified inputs scale as recipe inputs."""
    if (
        isinstance(food_ref, IngredientFood)
        and evidence is not None
        and evidence.source_kind == "catalog"
        and evidence.basis_quantity == "per_100g"
        and evidence.food_state == "unknown"
        and isinstance(quantity, (MassQuantity, MassRangeQuantity))
        and quantity.food_state in ("raw", "as_sold", "unknown")
    ):
        low = quantity.grams if isinstance(quantity, MassQuantity) else quantity.grams_lower
        high = quantity.grams if isinstance(quantity, MassQuantity) else quantity.grams_upper
        with localcontext() as context:
            context.prec = 60
            scale = (low / 100, high / 100)
            values = {}
            for name in NUTRIENTS:
                nutrient = evidence.nutrients.nutrient(name)
                values[name] = (
                    nutrient
                    if nutrient.value is None
                    else NutrientSnapshot(
                        value=nutrient.value.scaled(*scale),
                        basis=nutrient.basis,
                        evidence_ids=list(nutrient.evidence_ids),
                    )
                )
            return NutritionSnapshot(**values)
    return calculate_nutrition(quantity, evidence)


class RecipeStep(DietModel):
    position: Annotated[int, Field(strict=True, ge=0)]
    instruction: StepText
    duration_minutes: Annotated[int, Field(strict=True, ge=0, le=1440)] | None = None
    note: Note | None = None


class PersonalRecipeIngredientInput(DietModel):
    nonnullable_optional_fields = frozenset({"name", "exclusion_reason"})
    client_item_key: ClientKey
    name: ShortText | None = None
    quantity_text: ShortText
    food: RecipeIngredientFood
    quantity: RecipeIngredientQuantity
    consumed: bool = True
    exclusion_reason: Note | None = None
    optional: bool = False

    @model_validator(mode="after")
    def require_exclusion_reason(self) -> Self:
        if not self.consumed and (
            self.exclusion_reason is None or not self.exclusion_reason.strip()
        ):
            raise ValueError("Non-consumed ingredients require an exclusion reason.")
        return self


class RecipeStepInput(DietModel):
    nonnullable_optional_fields = frozenset({"duration_minutes", "note"})
    instruction: StepText
    duration_minutes: Annotated[int, Field(strict=True, ge=0, le=1440)] | None = None
    note: Note | None = None


class PersonalRecipeProvenance(DietModel):
    nonnullable_optional_fields = frozenset({"source_recipe_id", "source_uri", "license"})
    origin: Literal["original", "adapted_catalog", "personal_note"]
    source_recipe_id: Annotated[int, Field(strict=True, ge=1000)] | None = None
    source_uri: Annotated[str, StringConstraints(max_length=500)] | None = None
    license: Annotated[str, StringConstraints(max_length=200)] | None = None
    source_note: Note = ""

    @model_validator(mode="after")
    def adapted_requires_source(self) -> Self:
        if self.origin == "adapted_catalog" and (
            self.source_recipe_id is None
            or not (self.source_uri and self.source_uri.strip())
            or not (self.license and self.license.strip())
        ):
            raise ValueError("Adapted catalog recipes must retain source ID, URI and license.")
        return self


class PersonalRecipeInput(DietModel):
    nonnullable_optional_fields = frozenset(
        {"prep_minutes", "yield_servings", "serving_label", "yield_cooked_grams"}
    )
    name: ShortText
    aliases: Annotated[list[ShortText], Field(max_length=10)] = Field(default_factory=list)
    description: Note = ""
    meal_types: Annotated[list[MealType], Field(min_length=1, max_length=4)]
    meal_role: MealRole = "dish"
    cuisines: Annotated[list[ShortText], Field(max_length=10)] = Field(default_factory=list)
    tags: Annotated[list[ShortText], Field(max_length=20)] = Field(default_factory=list)
    prep_minutes: Annotated[int, Field(strict=True, ge=0, le=1440)] | None = None
    yield_servings: Annotated[PositiveDecimal, Field(le=100)] | None = None
    serving_label: ShortText | None = None
    yield_cooked_grams: Grams | None = None
    nutrition_mode: RecipeNutritionMode = "ingredient_calculated"
    ingredients: Annotated[list[PersonalRecipeIngredientInput], Field(min_length=1, max_length=50)]
    steps: Annotated[list[RecipeStepInput], Field(min_length=1, max_length=50)]
    reported_nutrients: dict[Nutrient, NutrientRange | None] | None = None
    allergens: Annotated[list[AllergenFact], Field(max_length=50)] = Field(default_factory=list)
    provenance: PersonalRecipeProvenance
    media_ids: Annotated[list[UUID], Field(max_length=4)] = Field(default_factory=list)

    @model_validator(mode="after")
    def validate_input(self) -> Self:
        if len(set(self.meal_types)) != len(self.meal_types):
            raise ValueError("meal_types must not contain duplicates.")
        keys = [item.client_item_key for item in self.ingredients]
        if len(set(keys)) != len(keys):
            raise ValueError("Ingredient client_item_key must be unique.")
        if len({fact.name.casefold() for fact in self.allergens}) != len(self.allergens):
            raise ValueError("Do not duplicate allergen facts.")
        if len(set(self.media_ids)) != len(self.media_ids):
            raise ValueError("Do not duplicate media references.")
        if self.nutrition_mode == "user_reported":
            if (
                self.reported_nutrients is None
                or set(self.reported_nutrients) != set(NUTRIENTS)
            ):
                raise ValueError("User-reported mode requires all six nutrients explicitly.")
            if not self.provenance.source_note.strip():
                raise ValueError("User-reported nutrition requires a source description.")
        elif self.reported_nutrients is not None:
            raise ValueError("reported_nutrients is only valid in user_reported mode.")
        return self


class StaleIngredientNotice(DietModel):
    client_item_key: ClientKey
    name_snapshot: ShortText
    food_id: UUID
    frozen_version: Version
    current_version: Version | None = None
    reason: Literal["updated", "deleted", "purged"]


class RecipeComplianceReport(DietModel):
    eligible_for_auto_recommendation: bool
    has_unknown_nutrition: bool
    has_unverified_allergens: bool
    missing_nutrients: list[Nutrient]
    known_ingredient_counts: dict[Nutrient, int]
    total_consumed_ingredients: Annotated[int, Field(ge=0)]
    known_subtotals: dict[Nutrient, NutrientRange]
    review_warnings: list[str] = Field(default_factory=list)
    stale_ingredients: list[StaleIngredientNotice] = Field(default_factory=list)


class PersonalRecipe(VersionedDietResource):
    name: ShortText
    aliases: Annotated[list[ShortText], Field(max_length=10)] = Field(default_factory=list)
    description: Note = ""
    meal_types: Annotated[list[MealType], Field(min_length=1, max_length=4)]
    meal_role: MealRole = "dish"
    cuisines: Annotated[list[ShortText], Field(max_length=10)] = Field(default_factory=list)
    tags: Annotated[list[ShortText], Field(max_length=20)] = Field(default_factory=list)
    prep_minutes: Annotated[int, Field(strict=True, ge=0, le=1440)] | None = None
    yield_servings: Annotated[PositiveDecimal, Field(le=100)] | None = None
    serving_label: ShortText | None = None
    yield_cooked_grams: Grams | None = None
    nutrition_mode: RecipeNutritionMode = "ingredient_calculated"
    ingredients: Annotated[list[PersonalRecipeIngredient], Field(min_length=1, max_length=50)]
    steps: Annotated[list[RecipeStep], Field(min_length=1, max_length=50)]
    evidence: FoodEvidenceSnapshot
    allergens: Annotated[list[AllergenFact], Field(max_length=50)] = Field(default_factory=list)
    provenance: PersonalRecipeProvenance
    media_ids: Annotated[list[UUID], Field(max_length=4)] = Field(default_factory=list)
    deleted_at: AwareDatetime | None = None

    @model_validator(mode="after")
    def validate_recipe(self) -> Self:
        if len(set(self.meal_types)) != len(self.meal_types):
            raise ValueError("meal_types must not contain duplicates.")
        keys = [item.client_item_key for item in self.ingredients]
        positions = [item.position for item in self.ingredients]
        if len(set(keys)) != len(keys) or len(set(positions)) != len(positions):
            raise ValueError("Recipe ingredient keys and positions must be unique.")
        step_positions = [step.position for step in self.steps]
        if len(set(step_positions)) != len(step_positions):
            raise ValueError("Recipe step positions must be unique.")
        if len({fact.name.casefold() for fact in self.allergens}) != len(self.allergens):
            raise ValueError("Do not duplicate allergen facts.")
        if len(set(self.media_ids)) != len(self.media_ids):
            raise ValueError("Do not duplicate recipe media references.")
        if self.evidence.basis_quantity != "recipe_batch":
            raise ValueError("Personal recipes must use recipe_batch basis.")
        if self.evidence.source_version != str(self.version):
            raise ValueError("Recipe evidence must match its resource version.")
        expected_source_kind = (
            "personal_recipe" if self.nutrition_mode == "ingredient_calculated" else "user_report"
        )
        if self.evidence.source_kind != expected_source_kind:
            raise ValueError("Recipe evidence source_kind must match nutrition_mode.")
        if self.yield_servings is not None:
            if self.evidence.yield_servings != self.yield_servings:
                raise ValueError("Recipe evidence yield_servings must match recipe yield_servings.")
            expected_serving_id = f"personal_recipe_serving:{self.id}:{self.version}"
            if self.evidence.serving_evidence_id != expected_serving_id:
                raise ValueError("Recipe serving_evidence_id must match recipe version.")
        elif self.evidence.yield_servings is not None:
            raise ValueError("Recipe evidence cannot define yield_servings when recipe omits it.")
        return self

    def with_lifecycle_version(
        self,
        *,
        now: AwareDatetime,
        deleted_at: AwareDatetime | None,
    ) -> PersonalRecipe:
        next_version = self.version + 1
        serving_id = (
            f"personal_recipe_serving:{self.id}:{next_version}"
            if self.yield_servings is not None
            else self.evidence.serving_evidence_id
        )
        evidence = self.evidence.model_copy(
            update={
                "source_version": str(next_version),
                "serving_evidence_id": serving_id,
            }
        )
        return PersonalRecipe.model_validate(
            {
                **self.model_dump(),
                "version": next_version,
                "updated_at": now,
                "deleted_at": deleted_at,
                "evidence": evidence,
            }
        )

    def soft_deleted(self, now: AwareDatetime) -> PersonalRecipe:
        if self.deleted_at is not None:
            raise DietError("NO_CHANGE", "Personal recipe is already deleted.")
        return self.with_lifecycle_version(now=now, deleted_at=now)

    def restored(self, now: AwareDatetime) -> PersonalRecipe:
        if self.deleted_at is None:
            raise DietError("NO_CHANGE", "Personal recipe is not deleted.")
        if now >= self.deleted_at + TRASH_LIFETIME:
            raise DietError("RESOURCE_EXPIRED", "Personal recipe restore window has expired.")
        return self.with_lifecycle_version(now=now, deleted_at=None)


class PersonalRecipeSummary(DietModel):
    id: UUID
    version: Version
    name: ShortText
    meal_types: list[MealType]
    meal_role: MealRole
    nutrition_mode: RecipeNutritionMode
    yield_servings: PositiveDecimal | None = None
    serving_label: ShortText | None = None
    yield_cooked_grams: Grams | None = None
    prep_minutes: int | None = None
    evidence: FoodEvidenceSnapshot
    allergens: list[AllergenFact] = Field(default_factory=list)
    media_ids: list[UUID] = Field(default_factory=list)
    compliance: RecipeComplianceReport
    created_at: AwareDatetime
    updated_at: AwareDatetime
    deleted_at: AwareDatetime | None = None


class PersonalRecipeDetail(DietModel):
    recipe: PersonalRecipe
    compliance: RecipeComplianceReport


def summarize_recipe_ingredients(
    *,
    recipe_id: UUID,
    version: int,
    retrieved_at: datetime,
    ingredients: Iterable[PersonalRecipeIngredient],
    yield_servings: Decimal | None,
    media_ids: list[UUID],
    provenance: PersonalRecipeProvenance,
) -> tuple[FoodEvidenceSnapshot, dict[Nutrient, int], dict[Nutrient, NutrientRange]]:
    consumed = [item for item in ingredients if item.consumed]
    evidence_id = f"personal_recipe:{recipe_id}:{version}"
    known_counts: dict[Nutrient, int] = {}
    known_subtotals: dict[Nutrient, NutrientRange] = {}
    snapshots: dict[str, NutrientSnapshot] = {}
    with localcontext() as context:
        context.prec = 60
        for name in NUTRIENTS:
            values = [item.nutrition_snapshot.nutrient(name) for item in consumed]
            known = [snap.value for snap in values if snap.value is not None]
            known_counts[name] = len(known)
            known_subtotals[name] = NutrientRange(
                lower=sum((item.lower for item in known), Decimal(0)).quantize(
                    DECIMAL_STEP, rounding=ROUND_FLOOR
                ),
                upper=sum((item.upper for item in known), Decimal(0)).quantize(
                    DECIMAL_STEP, rounding=ROUND_CEILING
                ),
            )
            if consumed and len(known) == len(consumed):
                snapshots[name] = NutrientSnapshot(
                    value=known_subtotals[name],
                    basis="calculated_estimate",
                    evidence_ids=[evidence_id],
                )
            else:
                reasons = sorted(
                    {reason for snap in values for reason in snap.missing_reasons}
                    or ({"no_consumed_ingredients"} if not consumed else {"ingredient_missing"})
                )
                snapshots[name] = NutrientSnapshot(missing_reasons=reasons)
    evidence = FoodEvidenceSnapshot(
        evidence_id=evidence_id,
        source_kind="personal_recipe",
        source_ref=f"personal-recipe:{recipe_id}",
        source_version=str(version),
        retrieved_at=retrieved_at,
        food_state="unknown",
        basis_quantity="recipe_batch",
        nutrients=NutritionSnapshot(**snapshots),
        original_excerpt=provenance.source_note[:2000],
        calculation_note=RECIPE_CALCULATION_NOTE,
        serving_evidence_id=(
            f"personal_recipe_serving:{recipe_id}:{version}"
            if yield_servings is not None
            else None
        ),
        yield_servings=yield_servings,
        media_id=media_ids[0] if media_ids else None,
        media_ids=list(media_ids),
        source_uri=provenance.source_uri,
        license=provenance.license,
    )
    return evidence, known_counts, known_subtotals


def validate_recipe_hard_compliance(
    *,
    name: str,
    aliases: Iterable[str],
    description: str,
    serving_label: str | None,
    provenance: PersonalRecipeProvenance,
    ingredients: Iterable[PersonalRecipeIngredient],
    steps: Iterable[RecipeStep],
    allergens: Iterable[AllergenFact],
    nutrition_mode: RecipeNutritionMode,
    evidence: FoodEvidenceSnapshot,
    known_ingredient_allergens: Iterable[str] = (),
) -> None:
    guard = RiskGuard()
    text_chunks = [
        name,
        *aliases,
        description,
        serving_label or "",
        provenance.source_note,
        *(item.name_snapshot for item in ingredients),
        *(item.quantity_text for item in ingredients),
        *(item.exclusion_reason or "" for item in ingredients),
        *(step.instruction for step in steps),
        *(step.note or "" for step in steps),
        *(fact.name for fact in allergens),
        *(fact.evidence_ref or "" for fact in allergens),
        *(fact.explanation for fact in allergens),
    ]
    for chunk in text_chunks:
        if not chunk:
            continue
        assessment = guard.assess(chunk)
        if assessment.blocked:
            flag = assessment.flags[0] if assessment.flags else "RISK_BLOCKED"
            raise DietError(flag, assessment.safe_message or "内容不符合安全规则，无法保存。")

    if nutrition_mode == "user_reported":
        cal = evidence.nutrients.calories_kcal.value
        protein = evidence.nutrients.protein_g.value
        fat = evidence.nutrients.fat_g.value
        carbs = evidence.nutrients.carbohydrates_g.value
        if cal is not None and any(value is not None for value in (protein, fat, carbs)):
            min_kcal = (
                Decimal(4) * (protein.lower if protein else Decimal(0))
                + Decimal(9) * (fat.lower if fat else Decimal(0))
                + Decimal(4) * (carbs.lower if carbs else Decimal(0))
            )
            if min_kcal > cal.upper * Decimal("1.25") and (min_kcal - cal.upper) > Decimal(50):
                raise DietError(
                    "NUTRITION_INCONSISTENT",
                    "手填热量明显低于蛋白质、脂肪和碳水换算热量下限，请核对千卡/千焦或整批/单份单位。",
                )

    ingredient_terms = [
        *(item.name_snapshot for item in ingredients),
        *known_ingredient_allergens,
    ]
    present_facts = [fact.name for fact in allergens if fact.state == "known_present"]
    for fact in allergens:
        if fact.state != "known_absent":
            continue
        if has_dietary_conflict(
            meal_allergens=[*known_ingredient_allergens, *present_facts],
            meal_ingredients=ingredient_terms,
            declared_allergens=[fact.name],
            excluded_ingredients=(),
        ):
            raise DietError(
                "ALLERGEN_CONTRADICTION",
                f"原料或已标记信息包含“{fact.name}”，不能在食谱过敏原中标记为明确不含。",
            )


def evaluate_recipe_compliance(
    recipe: PersonalRecipe,
    *,
    known_counts: dict[Nutrient, int] | None = None,
    known_subtotals: dict[Nutrient, NutrientRange] | None = None,
    stale_ingredients: list[StaleIngredientNotice] | None = None,
    unverified_allergen_ingredients: bool = False,
) -> RecipeComplianceReport:
    consumed = [item for item in recipe.ingredients if item.consumed]
    if known_counts is None or known_subtotals is None:
        if recipe.nutrition_mode == "ingredient_calculated":
            _, counts, subtotals = summarize_recipe_ingredients(
                recipe_id=recipe.id,
                version=recipe.version,
                retrieved_at=recipe.updated_at,
                ingredients=recipe.ingredients,
                yield_servings=recipe.yield_servings,
                media_ids=recipe.media_ids,
                provenance=recipe.provenance,
            )
        else:
            counts = {
                name: (
                    len(consumed)
                    if recipe.evidence.nutrients.nutrient(name).value is not None
                    else 0
                )
                for name in NUTRIENTS
            }
            subtotals = {
                name: value
                for name in NUTRIENTS
                if (value := recipe.evidence.nutrients.nutrient(name).value) is not None
            }
    else:
        counts, subtotals = known_counts, known_subtotals

    missing = [
        name for name in NUTRIENTS if recipe.evidence.nutrients.nutrient(name).value is None
    ]
    stale = list(stale_ingredients or [])
    has_unknown_nutrition = bool(missing)
    unverified_allergens = unverified_allergen_ingredients or any(
        isinstance(item.food_ref, UnknownFood) for item in recipe.ingredients
    )
    warnings: list[str] = []
    if not consumed:
        warnings.append("没有标记为可食用的原料，整道食谱营养未知。")
    elif missing:
        warnings.append("部分营养项缺少可靠原料或克重依据，已保持未知。")
    if unverified_allergens:
        warnings.append("包含未知食材或未完整标注过敏原的个人食物，过敏原覆盖未核验。")
    if stale:
        warnings.append("部分引用的个人食物已更新或删除，建议核对并刷新配方版本。")
    if recipe.nutrition_mode == "user_reported":
        warnings.append("营养数值为本人手填整批资料，未经原料计算或第三方检测。")
    core_missing = all(
        name in missing
        for name in ("calories_kcal", "protein_g", "fat_g", "carbohydrates_g")
    )
    eligible = bool(consumed) and not core_missing and not stale
    return RecipeComplianceReport(
        eligible_for_auto_recommendation=eligible,
        has_unknown_nutrition=has_unknown_nutrition,
        has_unverified_allergens=unverified_allergens,
        missing_nutrients=missing,
        known_ingredient_counts=counts,
        total_consumed_ingredients=len(consumed),
        known_subtotals=subtotals,
        review_warnings=warnings,
        stale_ingredients=stale,
    )


def check_recipe_allergen_gate(
    recipe: PersonalRecipe,
    *,
    declared_allergens: Iterable[str] | None,
    excluded_ingredients: Iterable[str] | None,
    known_ingredient_allergens: Iterable[str] = (),
    unverified_allergen_ingredients: bool = False,
    ingredient_allergen_absent: dict[str, bool] | None = None,
) -> tuple[bool, list[str]]:
    declared = merge_dietary_terms(declared_allergens)
    excluded = merge_dietary_terms(excluded_ingredients)
    present = [
        *(fact.name for fact in recipe.allergens if fact.state == "known_present"),
        *known_ingredient_allergens,
    ]
    ingredient_names = [
        recipe.name,
        *recipe.aliases,
        *(item.name_snapshot for item in recipe.ingredients),
    ]
    if has_dietary_conflict(
        meal_allergens=present,
        meal_ingredients=ingredient_names,
        declared_allergens=declared,
        excluded_ingredients=excluded,
    ):
        return False, ["私人食谱包含与你的过敏原或忌口冲突的原料。"]

    if declared:
        recipe_absent = set(
            merge_dietary_terms(
                fact.name for fact in recipe.allergens if fact.state == "known_absent"
            )
        )
        per_allergen = ingredient_allergen_absent or {}
        for allergen in declared:
            if allergen in recipe_absent:
                continue
            if ingredient_allergen_absent is not None and allergen in per_allergen:
                if per_allergen[allergen]:
                    continue
            elif not unverified_allergen_ingredients and per_allergen.get(allergen, False):
                continue
            return False, [
                f"私人食谱“{recipe.name}”含未核验“{allergen}”过敏原的原料，自动推荐已保守跳过；"
                "主动使用前请先核对全部配料与交叉接触风险。"
            ]
    return True, []


def summarize_recipe(
    recipe: PersonalRecipe,
    compliance: RecipeComplianceReport,
) -> PersonalRecipeSummary:
    return PersonalRecipeSummary(
        id=recipe.id,
        version=recipe.version,
        name=recipe.name,
        meal_types=recipe.meal_types,
        meal_role=recipe.meal_role,
        nutrition_mode=recipe.nutrition_mode,
        yield_servings=recipe.yield_servings,
        serving_label=recipe.serving_label,
        yield_cooked_grams=recipe.yield_cooked_grams,
        prep_minutes=recipe.prep_minutes,
        evidence=recipe.evidence,
        allergens=recipe.allergens,
        media_ids=recipe.media_ids,
        compliance=compliance,
        created_at=recipe.created_at,
        updated_at=recipe.updated_at,
        deleted_at=recipe.deleted_at,
    )
