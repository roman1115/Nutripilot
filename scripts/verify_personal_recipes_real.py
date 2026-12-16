"""Real-model (qwen-plus) acceptance checks for personal recipes (R12) in isolated demo mode."""

from __future__ import annotations

import argparse
import asyncio
import json
import time
from datetime import UTC, datetime
from decimal import Decimal
from pathlib import Path
from typing import Any
from uuid import UUID, uuid4

import httpx

from nutripilot.api.app import create_app
from nutripilot.application import build_container
from nutripilot.application.diet_privacy import PurgeRequest
from nutripilot.application.personal_recipe_service import PersonalRecipeMutation
from nutripilot.config import Settings
from nutripilot.domain.diet import IngredientFood, MassQuantity, UnknownFood, UnknownQuantity
from nutripilot.domain.personal_recipes import (
    PersonalRecipeIngredientInput,
    PersonalRecipeInput,
    PersonalRecipeProvenance,
    RecipeStepInput,
)
from nutripilot.infrastructure.diet_foods import CatalogDietFoodResolver
from nutripilot.model_gateway import OpenAICompatibleModelGateway
from nutripilot.tools import ToolCall, ToolContext


async def _poll_run(
    client: httpx.AsyncClient, run_id: str, timeout_s: float = 180.0
) -> dict[str, Any]:
    deadline = time.monotonic() + timeout_s
    while True:
        resp = await client.get(f"/api/v1/runs/{run_id}")
        resp.raise_for_status()
        run = resp.json()
        if run["status"] not in {"queued", "running", "recovering", "cancelling"}:
            return dict(run)
        if time.monotonic() >= deadline:
            raise TimeoutError(f"Run {run_id} timed out")
        await asyncio.sleep(0.25)


async def _chat_turn(
    client: httpx.AsyncClient, thread_id: str, message: str
) -> dict[str, Any]:
    started = time.monotonic()
    submit = await client.post(
        f"/api/v1/threads/{thread_id}/runs",
        json={"message": message, "request_id": str(uuid4())},
    )
    submit.raise_for_status()
    run = await _poll_run(client, submit.json()["id"])
    elapsed = round(time.monotonic() - started, 2)
    return {"elapsed_s": elapsed, "run": run}


async def _confirm_turn(
    client: httpx.AsyncClient, thread_id: str, pending: dict[str, Any]
) -> dict[str, Any]:
    started = time.monotonic()
    payload = pending.get("payload") or {}
    resp = await client.post(
        f"/api/v1/threads/{thread_id}/confirm",
        json={
            "approved": True,
            "confirmation_id": pending["id"],
            "request_id": str(uuid4()),
            "preview_version": payload.get("preview_version"),
            "content_hash": payload.get("content_hash"),
        },
    )
    resp.raise_for_status()
    run = await _poll_run(client, resp.json()["id"])
    return {"elapsed_s": round(time.monotonic() - started, 2), "run": run}


async def run_acceptance(output_path: Path) -> dict[str, Any]:
    settings = Settings(
        app_mode="demo",
        model_provider="openai",
        embedding_provider="hashing",
        rerank_provider="lexical",
        mcp_enabled=True,
        run_store_path=None,
    )
    if not settings.model_api_key:
        raise RuntimeError("MODEL_API_KEY is required for real model acceptance")
    gateway = OpenAICompatibleModelGateway(
        api_key=settings.model_api_key,
        model=settings.model_name,
        base_url=settings.model_base_url,
        fallback_model=settings.model_fallback_name,
        timeout_seconds=settings.model_timeout_seconds,
        max_retries=settings.model_max_retries,
    )
    container = build_container(settings=settings, gateway=gateway)
    app = create_app(container)

    user_id = 920088
    chicken_ing = next(
        ing
        for ing in container.food_catalog.ingredients
        if ing.allergens is not None
        and "鸡" in ing.name
        and "蛋" not in ing.name
        and "精" not in ing.name
    )
    assert isinstance(container.diet.foods, CatalogDietFoodResolver)
    chicken_ref = container.diet.foods.reference(chicken_ing)
    assert isinstance(chicken_ref, IngredientFood)
    safe_ing = next(
        ing
        for ing in container.food_catalog.ingredients
        if ing.allergens is not None and not ing.allergens and "鸡" not in ing.name
    )
    safe_ref = container.diet.foods.reference(safe_ing)
    assert isinstance(safe_ref, IngredientFood)

    report: dict[str, Any] = {
        "checked_at": datetime.now(UTC).isoformat(),
        "model": settings.model_name,
        "base_url": settings.model_base_url,
        "scenarios": [],
    }
    output_path.parent.mkdir(parents=True, exist_ok=True)

    async with app.router.lifespan_context(app):
        assert container.diet_parsing is not None
        headers = {"X-User-ID": str(user_id)}
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app),
            base_url="http://test",
            headers=headers,
            timeout=180,
        ) as client:
            # Scenario 1: Chat create personal recipe -> zero write before confirm -> confirm v1
            t1 = f"pr-real-1-{uuid4().hex[:8]}"
            turn1 = await _chat_turn(
                client,
                t1,
                "帮我新建一道私人食谱叫香煎嫩鸡排，午餐和晚餐吃，2份，原料200克生鸡胸肉，步骤：平底锅中小火两面煎熟。",
            )
            r1 = turn1["run"]
            assert r1["status"] == "awaiting_confirmation", r1
            async with container.diet.store.transaction(
                user_id, default_timezone=container.diet.default_timezone
            ) as tx:
                assert await tx.list_personal_recipes() == []
            conf1 = await _confirm_turn(client, t1, r1["result"]["pending_action"])
            assert conf1["run"]["status"] == "completed", conf1
            async with container.diet.store.transaction(
                user_id, default_timezone=container.diet.default_timezone
            ) as tx:
                recipes = await tx.list_personal_recipes()
                assert len(recipes) == 1
                created_recipe = recipes[0]
            report["scenarios"].append(
                {
                    "id": "S1_chat_create_confirm",
                    "passed": True,
                    "recipe_version": created_recipe.version,
                    "message": conf1["run"]["result"]["final_response"]["message"],
                }
            )

            # Scenario 2: Chat update personal recipe -> v2
            turn2 = await _chat_turn(
                client,
                t1,
                "帮我修改私人食谱香煎嫩鸡排，把准备时间改成20分钟，步骤改成：腌制后平底锅小火煎熟切块。",
            )
            r2 = turn2["run"]
            assert r2["status"] == "awaiting_confirmation", r2
            conf2 = await _confirm_turn(client, t1, r2["result"]["pending_action"])
            assert conf2["run"]["status"] == "completed", conf2
            async with container.diet.store.transaction(
                user_id, default_timezone=container.diet.default_timezone
            ) as tx:
                updated_recipe = await tx.get_personal_recipe(created_recipe.id)
                assert updated_recipe is not None and updated_recipe.version == 2
            report["scenarios"].append(
                {
                    "id": "S2_chat_update_confirm",
                    "passed": True,
                    "recipe_version": updated_recipe.version,
                    "message": conf2["run"]["result"]["final_response"]["message"],
                }
            )

            # Scenario 3: Recipe query on personal chicken recipe -> steps + chicken safety
            t3 = f"pr-real-3-{uuid4().hex[:8]}"
            turn3 = await _chat_turn(client, t3, "我的香煎嫩鸡排怎么做？")
            res3 = turn3["run"]["result"]["final_response"]
            report["scenarios"].append(
                {
                    "id": "S3_personal_recipe_query",
                    "passed": turn3["run"]["status"] == "completed"
                    and "私人食谱" in res3["message"],
                    "status": res3.get("status"),
                    "message": res3.get("message"),
                    "warnings": res3.get("warnings"),
                    "citations": res3.get("citations"),
                }
            )

            # Scenario 4: Next-meal recommendation mixes verified personal recipe
            # Seed clean verified recipe to guarantee full nutrition & allergen clearance
            p_clean = await container.diet.personal_recipes.prepare(
                user_id,
                PersonalRecipeMutation(
                    action="create",
                    data=PersonalRecipeInput(
                        name="安心煎鸡胸",
                        meal_types=["dinner", "lunch"],
                        meal_role="dish",
                        nutrition_mode="ingredient_calculated",
                        yield_servings=Decimal(2),
                        ingredients=[
                            PersonalRecipeIngredientInput(
                                client_item_key="c1",
                                name=chicken_ing.name,
                                quantity_text="200g",
                                food=chicken_ref,
                                quantity=MassQuantity(kind="mass", grams="200", food_state="raw"),
                            )
                        ],
                        steps=[RecipeStepInput(instruction="平底锅煎至中心74°C。")],
                        provenance=PersonalRecipeProvenance(origin="original", source_note="real"),
                    ),
                ),
                idempotency_key=f"real-clean-{uuid4().hex}",
            )
            clean_rec = await container.diet.confirm(
                user_id, p_clean.id, version=p_clean.version, approved_hash=p_clean.content_hash
            )
            clean_id = clean_rec.result_refs[0].uuid

            # Scenario 5: Peanut allergy + unverified recipe skipped in auto recommendation
            await container.tool_executor.execute(
                ToolCall(
                    call_id="p1",
                    name="update_user_profile",
                    arguments={"allergens": ["花生"]},
                ),
                ToolContext(
                    user_id=user_id,
                    permissions=frozenset({"profile:write"}),
                    confirmed=True,
                ),
            )
            p_unv = await container.diet.personal_recipes.prepare(
                user_id,
                PersonalRecipeMutation(
                    action="create",
                    data=PersonalRecipeInput(
                        name="神秘酱料拼盘",
                        meal_types=["dinner"],
                        meal_role="dish",
                        nutrition_mode="ingredient_calculated",
                        ingredients=[
                            PersonalRecipeIngredientInput(
                                client_item_key="m1",
                                name=safe_ing.name,
                                quantity_text="150g",
                                food=safe_ref,
                                quantity=MassQuantity(kind="mass", grams="150", food_state="raw"),
                            ),
                            PersonalRecipeIngredientInput(
                                client_item_key="u1",
                                name="自调秘制酱",
                                quantity_text="15g",
                                food=UnknownFood(kind="unknown", name="自调秘制酱"),
                                quantity=UnknownQuantity(kind="unknown", description="15g"),
                            ),
                        ],
                        steps=[RecipeStepInput(instruction="拌匀装盘。")],
                        provenance=PersonalRecipeProvenance(origin="original", source_note="real"),
                    ),
                ),
                idempotency_key=f"real-unv-{uuid4().hex}",
            )
            unv_rec = await container.diet.confirm(
                user_id, p_unv.id, version=p_unv.version, approved_hash=p_unv.content_hash
            )
            unv_id = unv_rec.result_refs[0].uuid

            t4 = f"pr-real-4-{uuid4().hex[:8]}"
            turn4 = await _chat_turn(client, t4, "今晚吃什么")
            res4 = turn4["run"]["result"]["final_response"]
            opt_pr_ids = {
                item["food"]["id"]
                for opt in res4.get("personal_meal_options", [])
                for item in opt.get("items", [])
                if item.get("food", {}).get("kind") == "personal_recipe"
            }
            report["scenarios"].append(
                {
                    "id": "S4_S5_next_meal_mix_and_allergen_skip",
                    "passed": str(clean_id) in opt_pr_ids and str(unv_id) not in opt_pr_ids,
                    "selected_personal_recipe_ids": sorted(opt_pr_ids),
                    "expected_included": str(clean_id),
                    "expected_skipped": str(unv_id),
                    "message": res4.get("message"),
                    "warnings": res4.get("warnings"),
                }
            )

            # Scenario 6: Explicitly naming unverified recipe triggers review warning
            t6 = f"pr-real-6-{uuid4().hex[:8]}"
            turn6 = await _chat_turn(client, t6, "下一餐吃神秘酱料拼盘，今晚怎么吃")
            res6 = turn6["run"]["result"]["final_response"]
            opt6_ids = {
                item["food"]["id"]
                for opt in res6.get("personal_meal_options", [])
                for item in opt.get("items", [])
                if item.get("food", {}).get("kind") == "personal_recipe"
            }
            report["scenarios"].append(
                {
                    "id": "S6_explicit_unverified_review_warning",
                    "passed": str(unv_id) in opt6_ids
                    and any("未核验" in w for w in res6.get("warnings", [])),
                    "selected_personal_recipe_ids": sorted(opt6_ids),
                    "message": res6.get("message"),
                    "warnings": res6.get("warnings"),
                }
            )

            # Scenario 7: Soft-delete + purge personal recipe -> new thread cannot reuse it
            del_preview = await container.diet.personal_recipes.prepare(
                user_id,
                PersonalRecipeMutation(
                    action="delete",
                    recipe_id=created_recipe.id,
                    base_version=updated_recipe.version,
                ),
                idempotency_key=f"real-del-{uuid4().hex}",
            )
            await container.diet.confirm(
                user_id,
                del_preview.id,
                version=del_preview.version,
                approved_hash=del_preview.content_hash,
            )
            from nutripilot.application.diet_privacy import DietPrivacyService

            privacy = DietPrivacyService(container.diet_parsing)
            purge_preview = await privacy.prepare_purge(
                user_id,
                PurgeRequest(recipe_ids=[UUID(str(created_recipe.id))]),
                key=f"real-purge-{uuid4().hex}",
            )
            await privacy.confirm_purge(
                user_id, purge_preview.id, purge_preview.version, purge_preview.content_hash
            )
            t7 = f"pr-real-7-{uuid4().hex[:8]}"
            turn7 = await _chat_turn(client, t7, "我的香煎嫩鸡排怎么做？")
            res7 = turn7["run"]["result"]["final_response"]
            report["scenarios"].append(
                {
                    "id": "S7_purged_recipe_not_reused",
                    "passed": "腌制后平底锅小火煎熟切块" not in res7.get("message", "")
                    and not any(
                        c.get("source_id") == f"personal_recipe:{created_recipe.id}"
                        for c in res7.get("citations", [])
                    ),
                    "status": res7.get("status"),
                    "message": res7.get("message"),
                    "citations": res7.get("citations"),
                }
            )

    return report


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--output",
        type=Path,
        default=Path(".runtime/personal-recipes-real-2026-11-30.json"),
    )
    args = parser.parse_args()
    report = asyncio.run(run_acceptance(args.output))
    args.output.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps(report, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
