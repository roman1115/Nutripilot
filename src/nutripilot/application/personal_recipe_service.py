"""Owner-scoped personal recipes with frozen previews, compliance checks, and drift detection."""

from __future__ import annotations

import hmac
from collections.abc import Callable
from datetime import UTC, datetime
from decimal import Decimal
from typing import Literal, Self
from uuid import UUID, uuid4

from pydantic import model_validator

from nutripilot.domain.diet import (
    CALCULATION_VERSION,
    DRAFT_LIFETIME,
    NUTRIENTS,
    TRASH_LIFETIME,
    AllergenFact,
    DietError,
    DietModel,
    FoodEvidenceSnapshot,
    IngredientFood,
    MassQuantity,
    MassRangeQuantity,
    NutrientSnapshot,
    NutritionSnapshot,
    PersonalFoodRef,
    UnknownFood,
    UnknownQuantity,
    Version,
    content_hash,
)
from nutripilot.domain.diet_records import (
    DietChangePreview,
    OperationReceipt,
    PersonalRecipeChangeContent,
    ResourceRef,
)
from nutripilot.domain.personal_recipes import (
    PersonalRecipe,
    PersonalRecipeDetail,
    PersonalRecipeIngredient,
    PersonalRecipeIngredientInput,
    PersonalRecipeProvenance,
    RecipeComplianceReport,
    RecipeIngredientFood,
    RecipeIngredientQuantity,
    RecipeNutritionMode,
    RecipeStep,
    RecipeStepInput,
    StaleIngredientNotice,
    calculate_recipe_ingredient_nutrition,
    evaluate_recipe_compliance,
    summarize_recipe_ingredients,
    validate_recipe_hard_compliance,
)
from nutripilot.domain.personal_recipes import (
    PersonalRecipeInput as PersonalRecipeInput,
)
from nutripilot.safety.dietary import has_dietary_conflict, merge_dietary_terms
from nutripilot.tools.local.ports import DietFoodSearch, DietStore, DietTransaction


class PersonalRecipeMutation(DietModel):
    action: Literal["create", "update", "delete", "restore"]
    recipe_id: UUID | None = None
    base_version: Version | None = None
    data: PersonalRecipeInput | None = None

    @model_validator(mode="after")
    def action_fields(self) -> Self:
        if self.action == "create":
            if self.recipe_id is not None or self.base_version is not None or self.data is None:
                raise ValueError("Create needs recipe data and no existing resource reference.")
        elif self.recipe_id is None or self.base_version is None:
            raise ValueError("Existing recipe changes require ID and base version.")
        if (self.action in ("create", "update")) != (self.data is not None):
            raise ValueError("Only create and update accept recipe data.")
        return self


async def inspect_personal_recipe(
    tx: DietTransaction,
    foods: DietFoodSearch | object,
    recipe: PersonalRecipe,
    *,
    declared_allergens: tuple[str, ...] | list[str] = (),
) -> tuple[RecipeComplianceReport, list[str], dict[str, bool]]:
    """Evaluate recipe staleness, allergen coverage, and per-allergen absence proof."""
    stale: list[StaleIngredientNotice] = []
    ingredients_map = getattr(foods, "ingredients", {})
    known_allergens: list[str] = []
    unverified = False
    declared = merge_dietary_terms(declared_allergens)
    absent_flags: dict[str, bool] = {term: True for term in declared}

    for item in recipe.ingredients:
        if isinstance(item.food_ref, UnknownFood):
            unverified = True
            for term in declared:
                absent_flags[term] = False
        elif isinstance(item.food_ref, IngredientFood):
            ing = ingredients_map.get(item.food_ref.id)
            if ing is None or ing.allergens is None:
                unverified = True
                for term in declared:
                    absent_flags[term] = False
            else:
                known_allergens.extend(ing.allergens)
                for term in declared:
                    if has_dietary_conflict(
                        meal_allergens=ing.allergens,
                        meal_ingredients=[ing.name, item.name_snapshot],
                        declared_allergens=[term],
                        excluded_ingredients=(),
                    ):
                        absent_flags[term] = False
        elif isinstance(item.food_ref, PersonalFoodRef):
            owned = await tx.get_personal_food(item.food_ref.id)
            if owned is None:
                tomb = await tx.get_tombstone("personal_food", item.food_ref.id)
                stale.append(
                    StaleIngredientNotice(
                        client_item_key=item.client_item_key,
                        name_snapshot=item.name_snapshot,
                        food_id=item.food_ref.id,
                        frozen_version=item.food_ref.version,
                        reason="purged" if tomb else "deleted",
                    )
                )
                unverified = True
                for term in declared:
                    absent_flags[term] = False
            elif owned.deleted_at is not None:
                stale.append(
                    StaleIngredientNotice(
                        client_item_key=item.client_item_key,
                        name_snapshot=item.name_snapshot,
                        food_id=item.food_ref.id,
                        frozen_version=item.food_ref.version,
                        current_version=owned.version,
                        reason="deleted",
                    )
                )
                unverified = True
                for term in declared:
                    absent_flags[term] = False
            else:
                if owned.version != item.food_ref.version:
                    stale.append(
                        StaleIngredientNotice(
                            client_item_key=item.client_item_key,
                            name_snapshot=item.name_snapshot,
                            food_id=item.food_ref.id,
                            frozen_version=item.food_ref.version,
                            current_version=owned.version,
                            reason="updated",
                        )
                    )
                present = [
                    fact.name for fact in owned.allergens if fact.state == "known_present"
                ]
                known_allergens.extend(present)
                absent = set(
                    merge_dietary_terms(
                        fact.name for fact in owned.allergens if fact.state == "known_absent"
                    )
                )
                if not owned.allergens or any(fact.state == "unknown" for fact in owned.allergens):
                    unverified = True
                for term in declared:
                    if term not in absent:
                        absent_flags[term] = False
    report = evaluate_recipe_compliance(
        recipe,
        stale_ingredients=stale,
        unverified_allergen_ingredients=unverified,
    )
    return report, sorted(set(known_allergens)), absent_flags


class PersonalRecipeCalculationPreview(DietModel):
    nutrition_mode: RecipeNutritionMode
    ingredients: list[PersonalRecipeIngredient]
    evidence: FoodEvidenceSnapshot
    compliance: RecipeComplianceReport
    known_ingredient_allergens: list[str]


class PersonalRecipeService:
    def __init__(
        self,
        store: DietStore,
        foods: DietFoodSearch,
        *,
        default_timezone: str,
        clock: Callable[[], datetime] | None = None,
    ) -> None:
        self.store, self.foods, self.default_timezone = store, foods, default_timezone
        self.clock = clock or (lambda: datetime.now(UTC))

    async def calculate_preview(
        self,
        user_id: int,
        data: PersonalRecipeInput,
    ) -> PersonalRecipeCalculationPreview:
        now = self.clock()
        async with self.store.transaction(user_id, default_timezone=self.default_timezone) as tx:
            recipe, compliance, known_allergens = await self._build_recipe(
                tx=tx,
                user_id=user_id,
                recipe_id=uuid4(),
                version=1,
                created_at=now,
                now=now,
                data=data,
            )
            return PersonalRecipeCalculationPreview(
                nutrition_mode=recipe.nutrition_mode,
                ingredients=recipe.ingredients,
                evidence=recipe.evidence,
                compliance=compliance,
                known_ingredient_allergens=known_allergens,
            )

    def from_catalog_recipe(self, catalog_recipe_id: int) -> PersonalRecipeInput:
        recipes = getattr(self.foods, "recipes", {})
        ingredients_map = getattr(self.foods, "ingredients", {})
        sources_map = getattr(self.foods, "sources", {})
        catalog_recipe = recipes.get(catalog_recipe_id)
        if catalog_recipe is None:
            raise DietError("NOT_FOUND", "Catalog recipe not found.")
        source = sources_map.get(catalog_recipe.source_id)
        if source is None:
            raise DietError("SOURCE_CHANGED", "Catalog recipe source metadata is unavailable.")
        reference_fn = getattr(self.foods, "reference", None)
        mapped_ingredients: list[PersonalRecipeIngredientInput] = []
        for index, part in enumerate(catalog_recipe.ingredients[:50]):
            ingredient = (
                ingredients_map.get(part.ingredient_id) if part.ingredient_id else None
            )
            food: RecipeIngredientFood
            if ingredient is not None and callable(reference_fn):
                ref = reference_fn(ingredient)
                assert isinstance(ref, IngredientFood)
                food = ref
            else:
                fallback_name = (
                    part.quantity_text.split()[0] if part.quantity_text else "未命名原料"
                )
                food = UnknownFood(kind="unknown", name=fallback_name[:120])
            quantity: RecipeIngredientQuantity
            if part.grams is not None:
                quantity = MassQuantity(
                    kind="mass",
                    grams=Decimal(str(part.grams)),
                    food_state="raw",
                )
            elif part.grams_range is not None:
                quantity = MassRangeQuantity(
                    kind="mass_range",
                    grams_lower=Decimal(str(part.grams_range.minimum)),
                    grams_upper=Decimal(str(part.grams_range.maximum)),
                    food_state="raw",
                )
            else:
                quantity = UnknownQuantity(kind="unknown", description=part.quantity_text[:200])
            ingredient_payload: dict[str, object] = {
                "client_item_key": f"ing_{index}",
                "name": (ingredient.name if ingredient is not None else part.quantity_text)[:120],
                "quantity_text": part.quantity_text[:120],
                "food": food,
                "quantity": quantity,
                "consumed": part.consumed,
                "optional": False,
            }
            if not part.consumed:
                ingredient_payload["exclusion_reason"] = (
                    part.note or "原配方未计入可食用部分"
                )[:500]
            mapped_ingredients.append(
                PersonalRecipeIngredientInput.model_validate(ingredient_payload)
            )
        lines = [line.strip() for line in catalog_recipe.instructions.splitlines() if line.strip()]
        if not lines:
            lines = [catalog_recipe.instructions.strip() or "按个人习惯烹饪。"]
        steps = [
            RecipeStepInput(instruction=line[:1000])
            for line in lines[:50]
        ]
        meal_types = [
            value
            for value in catalog_recipe.meal_types
            if value in ("breakfast", "lunch", "dinner", "snack")
        ] or ["lunch", "dinner"]
        allergens: list[AllergenFact] = []
        seen_allergens: set[str] = set()
        for part in catalog_recipe.ingredients:
            ingredient = (
                ingredients_map.get(part.ingredient_id) if part.ingredient_id else None
            )
            if ingredient is None or not ingredient.allergens:
                continue
            for term in ingredient.allergens:
                folded = term.strip().casefold()
                if folded and folded not in seen_allergens:
                    seen_allergens.add(folded)
                    allergens.append(
                        AllergenFact(
                            name=term,
                            state="known_present",
                            evidence_ref=f"catalog:{ingredient.id}",
                            explanation=f"源自目录食材《{ingredient.name}》标注。",
                        )
                    )
        recipe_payload: dict[str, object] = {
            "name": f"{catalog_recipe.name}（私人版）"[:120],
            "aliases": [catalog_recipe.name[:120]],
            "description": (
                catalog_recipe.preparation_note or f"改编自公共菜谱《{catalog_recipe.name}》。"
            )[:500],
            "meal_types": meal_types[:4],
            "meal_role": catalog_recipe.meal_role,
            "cuisines": [c[:120] for c in catalog_recipe.cuisines[:10]],
            "tags": [],
            "serving_label": (catalog_recipe.serving_label or "1份")[:120],
            "nutrition_mode": "ingredient_calculated",
            "ingredients": mapped_ingredients,
            "steps": steps,
            "allergens": allergens,
            "provenance": PersonalRecipeProvenance(
                origin="adapted_catalog",
                source_recipe_id=catalog_recipe.id,
                source_uri=str(catalog_recipe.source_uri),
                license=source.license,
                source_note=f"改编自公共菜谱《{catalog_recipe.name}》",
            ),
        }
        if catalog_recipe.servings is not None:
            recipe_payload["yield_servings"] = Decimal(str(catalog_recipe.servings))
        return PersonalRecipeInput.model_validate(recipe_payload)

    async def detail(self, user_id: int, recipe_id: UUID) -> PersonalRecipeDetail:
        async with self.store.transaction(user_id, default_timezone=self.default_timezone) as tx:
            recipe = await tx.get_personal_recipe(recipe_id)
            if recipe is None:
                if await tx.get_tombstone("personal_recipe", recipe_id):
                    raise DietError("RESOURCE_PURGED", "Personal recipe was permanently removed.")
                raise DietError("NOT_FOUND", "Personal recipe not found.")
            compliance, _ = await self.inspect_recipe(tx, recipe)
            return PersonalRecipeDetail(recipe=recipe, compliance=compliance)

    async def inspect_recipe(
        self,
        tx: DietTransaction,
        recipe: PersonalRecipe,
    ) -> tuple[RecipeComplianceReport, list[str]]:
        report, known, _ = await inspect_personal_recipe(tx, self.foods, recipe)
        return report, known

    async def inspect_for_recommendation(
        self,
        tx: DietTransaction,
        recipe: PersonalRecipe,
        *,
        declared_allergens: tuple[str, ...] | list[str] = (),
    ) -> tuple[RecipeComplianceReport, list[str], dict[str, bool]]:
        return await inspect_personal_recipe(
            tx, self.foods, recipe, declared_allergens=declared_allergens
        )

    async def detect_stale_ingredients(
        self,
        tx: DietTransaction,
        recipe: PersonalRecipe,
    ) -> list[StaleIngredientNotice]:
        report, _, _ = await inspect_personal_recipe(tx, self.foods, recipe)
        return report.stale_ingredients

    async def prepare(
        self,
        user_id: int,
        request: PersonalRecipeMutation,
        *,
        idempotency_key: str,
        thread_id: str | None = None,
        source_turn_id: str | None = None,
    ) -> DietChangePreview:
        async with self.store.transaction(user_id, default_timezone=self.default_timezone) as tx:
            request_hash = content_hash(request)
            previous = await tx.get_receipt("prepare_personal_recipe", idempotency_key)
            if previous:
                if previous.request_hash != request_hash:
                    raise DietError("IDEMPOTENCY_CONFLICT", "Request key has different content.")
                preview = await tx.get_preview(previous.result_refs[0].uuid)
                if preview is None:
                    raise DietError("RESOURCE_PURGED", "Recipe preview is no longer available.")
                return preview
            before = await tx.get_personal_recipe(request.recipe_id) if request.recipe_id else None
            if request.action != "create":
                if before is None:
                    raise DietError("NOT_FOUND", "Personal recipe not found.")
                if before.version != request.base_version:
                    raise DietError("VERSION_CONFLICT", "Personal recipe has changed.")
            now = self.clock()
            recipe_id = before.id if before else uuid4()
            version = before.version + 1 if before else 1
            if request.data is not None:
                if before is not None and before.deleted_at is not None:
                    raise DietError(
                        "INVALID_RECORD_STATE", "Restore this recipe before editing it."
                    )
                data = request.data
                for media_id in data.media_ids:
                    asset = await tx.get_media(media_id)
                    if asset is None or asset.kind != "recipe_image" or asset.state != "ready":
                        raise DietError("NOT_FOUND", "Recipe image not found.")
                    if (
                        asset.expires_at is not None
                        and asset.expires_at <= now
                        and not (await tx.media_referenced(asset.id))
                    ):
                        raise DietError("RESOURCE_EXPIRED", "Recipe image expired.")
                if before is not None and data == self.input_from_recipe(before):
                    raise DietError("NO_CHANGE", "The recipe has no changes.")
                after, _, _ = await self._build_recipe(
                    tx=tx,
                    user_id=user_id,
                    recipe_id=recipe_id,
                    version=version,
                    created_at=before.created_at if before else now,
                    now=now,
                    data=data,
                )
            else:
                assert before is not None
                if request.action == "delete":
                    after = before.soft_deleted(now)
                else:
                    after = before.restored(now)
            content = PersonalRecipeChangeContent(
                operation={
                    "create": "personal_recipe_create",
                    "update": "personal_recipe_update",
                    "delete": "personal_recipe_delete",
                    "restore": "personal_recipe_restore",
                }[request.action],
                before=before,
                after=after,
                base_refs=(
                    [ResourceRef(kind="personal_recipe", id=before.id, version=before.version)]
                    if before
                    else []
                ),
            )
            preview = DietChangePreview(
                id=uuid4(),
                user_id=user_id,
                thread_id=thread_id,
                source_turn_id=source_turn_id,
                created_at=now,
                updated_at=now,
                content=content,
                content_hash=content_hash(content),
                expires_at=now + DRAFT_LIFETIME,
            )
            await tx.save_preview(preview)
            await tx.save_receipt(
                OperationReceipt(
                    id=uuid4(),
                    user_id=user_id,
                    operation="prepare_personal_recipe",
                    idempotency_key=idempotency_key,
                    request_hash=request_hash,
                    result_refs=[
                        ResourceRef(kind="preview", id=preview.id, version=preview.version)
                    ],
                    result_status="prepared",
                    created_at=now,
                )
            )
            return preview

    async def confirm(
        self,
        user_id: int,
        preview_id: UUID,
        *,
        version: int,
        approved_hash: str,
    ) -> OperationReceipt:
        async with self.store.transaction(user_id, default_timezone=self.default_timezone) as tx:
            preview = await tx.get_preview(preview_id)
            if preview is None:
                raise DietError("NOT_FOUND", "Preview not found.")
            if not isinstance(preview.content, PersonalRecipeChangeContent):
                raise DietError("INVALID_PREVIEW_STATE", "Expected personal-recipe preview.")
            content = preview.content
            operation, key = f"confirm:{content.operation}", f"{preview_id}:{version}"
            previous = await tx.get_receipt(operation, key)
            if previous:
                if not hmac.compare_digest(previous.request_hash, approved_hash):
                    raise DietError("IDEMPOTENCY_CONFLICT", "Approved content is different.")
                current = await tx.get_personal_recipe(content.after.id)
                return previous.model_copy(
                    update={
                        "result_status": "purged"
                        if current is None
                        else (
                            "deleted" if current.deleted_at is not None else previous.result_status
                        ),
                    }
                )
            if preview.version != version or not hmac.compare_digest(
                preview.content_hash, approved_hash
            ):
                raise DietError("VERSION_CONFLICT", "Preview has changed.")
            now = self.clock()
            if now >= preview.expires_at:
                raise DietError("PREVIEW_EXPIRED", "Preview has expired.")
            if preview.state != "ready":
                raise DietError("INVALID_PREVIEW_STATE", "Preview is not ready.")
            if content.operation in ("personal_recipe_create", "personal_recipe_update"):
                for media_id in content.after.media_ids:
                    asset = await tx.get_media(media_id)
                    if asset is None or asset.state != "ready" or asset.kind != "recipe_image":
                        raise DietError("SOURCE_CHANGED", "Recipe image is no longer available.")
                for ingredient in content.after.ingredients:
                    await self.foods.assert_available(
                        ingredient.food_ref, user_id=user_id, tx=tx
                    )
                    if isinstance(ingredient.food_ref, PersonalFoodRef):
                        owned = await tx.get_personal_food(ingredient.food_ref.id)
                        if (
                            owned is None
                            or owned.deleted_at is not None
                            or owned.version != ingredient.food_ref.version
                        ):
                            raise DietError(
                                "SOURCE_CHANGED",
                                f"原料《{ingredient.name_snapshot}》已变更，请重新生成预览。",
                            )
            if content.before:
                current = await tx.get_personal_recipe(content.before.id)
                if current is None:
                    raise DietError("NOT_FOUND", "Personal recipe not found.")
                if current.version != content.before.version:
                    raise DietError("VERSION_CONFLICT", "Personal recipe has changed.")
                if content.operation == "personal_recipe_restore" and now >= (
                    (current.deleted_at or now) + TRASH_LIFETIME
                ):
                    raise DietError(
                        "RESOURCE_EXPIRED", "Personal recipe restore window has expired."
                    )
            receipt = OperationReceipt(
                id=uuid4(),
                user_id=user_id,
                operation=operation,
                idempotency_key=key,
                request_hash=approved_hash,
                preview_id=preview.id,
                preview_version=version,
                result_refs=[
                    ResourceRef(
                        kind="personal_recipe",
                        id=content.after.id,
                        version=content.after.version,
                    )
                ],
                result_status="committed",
                created_at=now,
            )
            await tx.save_personal_recipe(content.after)
            await tx.add_revision(content.before, content.after, receipt)
            await tx.save_receipt(receipt)
            await tx.save_preview(
                DietChangePreview.model_validate(
                    {
                        **preview.model_dump(),
                        "state": "committed",
                        "updated_at": now,
                        "receipt_id": receipt.id,
                    }
                )
            )
            await tx.advance_epoch()
            return receipt

    async def _build_recipe(
        self,
        *,
        tx: DietTransaction,
        user_id: int,
        recipe_id: UUID,
        version: int,
        created_at: datetime,
        now: datetime,
        data: PersonalRecipeInput,
    ) -> tuple[PersonalRecipe, RecipeComplianceReport, list[str]]:
        ingredients_map = getattr(self.foods, "ingredients", {})
        resolved_ingredients: list[PersonalRecipeIngredient] = []
        known_allergens: list[str] = []
        unverified_allergens = False
        for position, item in enumerate(data.ingredients):
            await self.foods.assert_available(item.food, user_id=user_id, tx=tx)
            resolved = await self.foods.resolve(item.food, user_id=user_id, now=now, tx=tx)
            if isinstance(item.food, UnknownFood):
                unverified_allergens = True
            elif isinstance(item.food, IngredientFood):
                catalog_ing = ingredients_map.get(item.food.id)
                if catalog_ing is None or catalog_ing.allergens is None:
                    unverified_allergens = True
                else:
                    known_allergens.extend(catalog_ing.allergens)
            elif isinstance(item.food, PersonalFoodRef):
                owned = await tx.get_personal_food(item.food.id)
                if owned is None or owned.deleted_at is not None:
                    raise DietError("SOURCE_CHANGED", "Personal food is unavailable.")
                known_allergens.extend(
                    fact.name for fact in owned.allergens if fact.state == "known_present"
                )
                if not owned.allergens or any(
                    fact.state == "unknown" for fact in owned.allergens
                ):
                    unverified_allergens = True
            nutrition = calculate_recipe_ingredient_nutrition(
                item.quantity, resolved.evidence, item.food
            )
            resolved_ingredients.append(
                PersonalRecipeIngredient(
                    client_item_key=item.client_item_key,
                    position=position,
                    name_snapshot=(item.name or resolved.name).strip()[:120],
                    quantity_text=item.quantity_text,
                    food_ref=item.food,
                    quantity=item.quantity,
                    consumed=item.consumed,
                    exclusion_reason=item.exclusion_reason,
                    optional=item.optional,
                    evidence_snapshot=resolved.evidence,
                    nutrition_snapshot=nutrition,
                    calculation_version=CALCULATION_VERSION,
                )
            )
        steps = [
            RecipeStep(
                position=index,
                instruction=step.instruction,
                duration_minutes=step.duration_minutes,
                note=step.note,
            )
            for index, step in enumerate(data.steps)
        ]
        if data.nutrition_mode == "ingredient_calculated":
            evidence, known_counts, known_subtotals = summarize_recipe_ingredients(
                recipe_id=recipe_id,
                version=version,
                retrieved_at=now,
                ingredients=resolved_ingredients,
                yield_servings=data.yield_servings,
                media_ids=data.media_ids,
                provenance=data.provenance,
            )
        else:
            assert data.reported_nutrients is not None
            evidence_id = f"personal_recipe:{recipe_id}:{version}"
            evidence = FoodEvidenceSnapshot(
                evidence_id=evidence_id,
                source_kind="user_report",
                source_ref=f"personal-recipe:{recipe_id}",
                source_version=str(version),
                retrieved_at=now,
                food_state="unknown",
                basis_quantity="recipe_batch",
                nutrients=NutritionSnapshot(
                    **{
                        name: NutrientSnapshot(
                            value=data.reported_nutrients[name],
                            basis="user_reported",
                            evidence_ids=[evidence_id],
                        )
                        if data.reported_nutrients[name] is not None
                        else NutrientSnapshot(missing_reasons=["not_reported"])
                        for name in NUTRIENTS
                    }
                ),
                original_excerpt=data.provenance.source_note[:2000],
                calculation_note=(
                    "用户手填私人食谱整批营养资料；未按原料汇总计算或独立检测验证。"
                ),
                serving_evidence_id=(
                    f"personal_recipe_serving:{recipe_id}:{version}"
                    if data.yield_servings is not None
                    else None
                ),
                yield_servings=data.yield_servings,
                media_id=data.media_ids[0] if data.media_ids else None,
                media_ids=list(data.media_ids),
                source_uri=data.provenance.source_uri,
                license=data.provenance.license,
            )
            known_counts = None
            known_subtotals = None

        validate_recipe_hard_compliance(
            name=data.name,
            aliases=data.aliases,
            description=data.description,
            serving_label=data.serving_label,
            provenance=data.provenance,
            ingredients=resolved_ingredients,
            steps=steps,
            allergens=data.allergens,
            nutrition_mode=data.nutrition_mode,
            evidence=evidence,
            known_ingredient_allergens=known_allergens,
        )
        recipe = PersonalRecipe(
            id=recipe_id,
            user_id=user_id,
            version=version,
            name=data.name,
            aliases=data.aliases,
            description=data.description,
            meal_types=data.meal_types,
            meal_role=data.meal_role,
            cuisines=data.cuisines,
            tags=data.tags,
            prep_minutes=data.prep_minutes,
            yield_servings=data.yield_servings,
            serving_label=data.serving_label,
            yield_cooked_grams=data.yield_cooked_grams,
            nutrition_mode=data.nutrition_mode,
            ingredients=resolved_ingredients,
            steps=steps,
            evidence=evidence,
            allergens=data.allergens,
            provenance=data.provenance,
            media_ids=data.media_ids,
            created_at=created_at,
            updated_at=now,
        )
        compliance = evaluate_recipe_compliance(
            recipe,
            known_counts=known_counts,
            known_subtotals=known_subtotals,
            unverified_allergen_ingredients=unverified_allergens,
        )
        return recipe, compliance, sorted(set(known_allergens))

    @staticmethod
    def input_from_recipe(recipe: PersonalRecipe) -> PersonalRecipeInput:
        payload: dict[str, object] = {
            "name": recipe.name,
            "aliases": recipe.aliases,
            "description": recipe.description,
            "meal_types": recipe.meal_types,
            "meal_role": recipe.meal_role,
            "cuisines": recipe.cuisines,
            "tags": recipe.tags,
            "nutrition_mode": recipe.nutrition_mode,
            "ingredients": [
                {
                    "client_item_key": item.client_item_key,
                    "name": item.name_snapshot,
                    "quantity_text": item.quantity_text,
                    "food": item.food_ref,
                    "quantity": item.quantity,
                    "consumed": item.consumed,
                    "optional": item.optional,
                    **(
                        {"exclusion_reason": item.exclusion_reason}
                        if item.exclusion_reason is not None
                        else {}
                    ),
                }
                for item in recipe.ingredients
            ],
            "steps": [
                {
                    "instruction": step.instruction,
                    **(
                        {"duration_minutes": step.duration_minutes}
                        if step.duration_minutes is not None
                        else {}
                    ),
                    **({"note": step.note} if step.note is not None else {}),
                }
                for step in recipe.steps
            ],
            "allergens": recipe.allergens,
            "provenance": recipe.provenance,
            "media_ids": recipe.media_ids,
        }
        if recipe.prep_minutes is not None:
            payload["prep_minutes"] = recipe.prep_minutes
        if recipe.yield_servings is not None:
            payload["yield_servings"] = recipe.yield_servings
        if recipe.serving_label is not None:
            payload["serving_label"] = recipe.serving_label
        if recipe.yield_cooked_grams is not None:
            payload["yield_cooked_grams"] = recipe.yield_cooked_grams
        if recipe.nutrition_mode == "user_reported":
            payload["reported_nutrients"] = {
                name: recipe.evidence.nutrients.nutrient(name).value for name in NUTRIENTS
            }
        return PersonalRecipeInput.model_validate(payload)
