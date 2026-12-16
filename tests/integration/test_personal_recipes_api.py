from __future__ import annotations

import io
import json
import zipfile
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from uuid import UUID

from fastapi.testclient import TestClient
from tests.unit.test_diet_media import image_bytes

from nutripilot.api.app import create_app
from nutripilot.application import build_container
from nutripilot.application.diet_privacy import DietPrivacyService
from nutripilot.config import Settings

NOW = datetime(2026, 11, 30, 6, 0, tzinfo=UTC)
TOKEN_A = "a" * 32
TOKEN_B = "b" * 32


def _confirm(client: TestClient, preview: dict, headers: dict[str, str]) -> dict:
    body = {
        "approved": True,
        "preview_version": preview["version"],
        "content_hash": preview.get("content_hash") or preview["preview_hash"],
    }
    resp = client.post(
        f"/api/v1/diet/previews/{preview['id']}/confirm",
        json=body,
        headers={
            **headers,
            "If-Match": f'"{preview["version"]}"',
            "Idempotency-Key": f"confirm-{preview['id']}-{preview['version']}",
        },
    )
    assert resp.status_code == 200, resp.text
    return resp.json()


def test_personal_recipe_api_isolation_adaptation_drift_intake_and_purge(tmp_path) -> None:
    clock_now = [NOW]
    container = build_container(
        settings=Settings(
            app_mode="test",
            api_access_tokens={TOKEN_A: 1, TOKEN_B: 2},
            user_timezone="Asia/Shanghai",
            diet_media_root=str(tmp_path / "media"),
            diet_export_root=str(tmp_path / "exports"),
        )
    )
    for target in (
        container.diet,
        container.diet.intake,
        container.diet.records,
        container.diet.plans,
        container.diet.personal_foods,
        container.diet.personal_recipes,
        container.diet.queries,
    ):
        target.clock = lambda: clock_now[0]

    owner_headers = {"Authorization": f"Bearer {TOKEN_A}"}
    other_headers = {"Authorization": f"Bearer {TOKEN_B}"}

    with TestClient(create_app(container)) as client:
        # 1. Upload recipe_image for owner (User 1); User 2 cannot access it.
        upload = client.post(
            "/api/v1/diet/media",
            files={"files": ("dish.png", image_bytes(), "image/png")},
            data={"kind": "recipe_image"},
            headers={**owner_headers, "Idempotency-Key": "upload-1"},
        )
        assert upload.status_code == 201, upload.text
        media_id = upload.json()["items"][0]["id"]
        assert (
            client.get(f"/api/v1/diet/media/{media_id}/content", headers=other_headers).status_code
            == 404
        )

        # 2. Create a PersonalFood ingredient for User 1.
        pf_preview = client.post(
            "/api/v1/diet/previews",
            json={
                "operation": "personal_food_create",
                "arguments": {
                    "action": "create",
                    "data": {
                        "name": "自制鸡肉丸",
                        "food_state": "raw",
                        "basis": "per_100g",
                        "nutrients": {
                            "calories_kcal": {"lower": "160", "upper": "160"},
                            "protein_g": {"lower": "20", "upper": "20"},
                            "fat_g": {"lower": "6", "upper": "6"},
                            "carbohydrates_g": {"lower": "5", "upper": "5"},
                            "fiber_g": {"lower": "0", "upper": "0"},
                            "sodium_mg": {"lower": "200", "upper": "200"},
                        },
                        "source": "user_report",
                        "source_note": "自制鸡胸丸配比",
                        "allergens": [],
                    },
                },
            },
            headers={**owner_headers, "Idempotency-Key": "pf-create"},
        )
        assert pf_preview.status_code == 201, pf_preview.text
        pf_receipt = _confirm(client, pf_preview.json(), owner_headers)
        pf_id = pf_receipt["result_refs"][0]["id"]

        # 3. Adapt a catalog recipe -> prefill preserves provenance and license.
        catalog_recipe = next(
            item
            for item in container.diet.foods.catalog.recipes  # type: ignore[attr-defined]
            if item.status == "calculation_ready"
        )
        adapted = client.post(
            f"/api/v1/diet/personal-recipes/from-catalog/{catalog_recipe.id}",
            headers=owner_headers,
        )
        assert adapted.status_code == 200, adapted.text
        adapted_data = adapted.json()
        assert adapted_data["provenance"]["origin"] == "adapted_catalog"
        assert adapted_data["provenance"]["source_recipe_id"] == catalog_recipe.id
        assert adapted_data["provenance"]["license"]

        # 4. Calculate preview & create PersonalRecipe combining personal_food + media_id.
        recipe_input = {
            "name": "鸡肉丸青菜汤",
            "aliases": ["鸡丸汤"],
            "description": "清淡晚餐汤品。",
            "meal_types": ["dinner"],
            "meal_role": "soup",
            "yield_servings": "2",
            "serving_label": "1锅（2碗）",
            "nutrition_mode": "ingredient_calculated",
            "ingredients": [
                {
                    "client_item_key": "meatball",
                    "name": "自制鸡肉丸",
                    "quantity_text": "200g",
                    "food": {"kind": "personal_food", "id": pf_id, "version": 1},
                    "quantity": {"kind": "mass", "grams": "200", "food_state": "raw"},
                }
            ],
            "steps": [{"instruction": "水开下鸡肉丸煮8分钟。"}],
            "allergens": [],
            "provenance": {"origin": "original", "source_note": "自创家常汤"},
            "media_ids": [media_id],
        }
        calc = client.post(
            "/api/v1/diet/personal-recipes/calculate-preview",
            json=recipe_input,
            headers=owner_headers,
        )
        assert calc.status_code == 200, calc.text
        assert calc.json()["evidence"]["nutrients"]["calories_kcal"]["value"] == {
            "lower": "320",
            "upper": "320",
        }

        rec_preview = client.post(
            "/api/v1/diet/previews",
            json={
                "operation": "personal_recipe_create",
                "arguments": {"action": "create", "data": recipe_input},
            },
            headers={**owner_headers, "Idempotency-Key": "rec-create"},
        )
        assert rec_preview.status_code == 201, rec_preview.text
        rec_receipt = _confirm(client, rec_preview.json(), owner_headers)
        recipe_id = rec_receipt["result_refs"][0]["id"]

        # Cross-user isolation: User 2 cannot read or search User 1's personal recipe.
        listed = client.get("/api/v1/diet/personal-recipes", headers=owner_headers)
        assert listed.status_code == 200, listed.text
        assert [row["id"] for row in listed.json()["items"]] == [recipe_id]
        assert (
            client.get("/api/v1/diet/personal-recipes", headers=other_headers).json()["items"]
            == []
        )
        assert (
            client.get(
                f"/api/v1/diet/personal-recipes/{recipe_id}", headers=other_headers
            ).status_code
            == 404
        )
        assert (
            client.get(
                "/api/v1/diet/foods?query=鸡肉丸青菜汤&food_kind=personal_recipe",
                headers=other_headers,
            ).json()["items"]
            == []
        )
        hits = client.get(
            "/api/v1/diet/foods?query=鸡肉丸青菜汤&food_kind=personal_recipe",
            headers=owner_headers,
        ).json()["items"]
        assert len(hits) == 1
        assert hits[0]["food_ref"]["kind"] == "personal_recipe"
        serving_ev_id = hits[0]["serving_evidence_id"]
        assert serving_ev_id == f"personal_recipe_serving:{recipe_id}:1"

        # 4b. Export ZIP includes personal_recipes.csv, sources.json entry, and recipe_image.
        export_resp = client.post(
            "/api/v1/diet/exports",
            json={
                "start_date": "2026-11-30",
                "end_date": "2026-11-30",
                "include_media": True,
            },
            headers={**owner_headers, "Idempotency-Key": "export-recipes"},
        )
        assert export_resp.status_code == 202, export_resp.text
        job_id = export_resp.json()["id"]
        assert container.diet_parsing is not None
        job = container.diet_parsing.jobs.get(UUID(job_id), 1)
        privacy_svc = DietPrivacyService(container.diet_parsing)
        import asyncio

        exported = asyncio.run(privacy_svc.execute_export(job))
        assert exported.bytes > 0
        raw_zip = privacy_svc.files.open_read(exported.storage_key)
        try:
            archive_bytes = raw_zip.read()
        finally:
            raw_zip.close()
        with zipfile.ZipFile(io.BytesIO(archive_bytes)) as zf:
            names = set(zf.namelist())
            assert "personal_recipes.csv" in names
            assert "sources.json" in names
            assert f"media/{media_id}.png" in names
            sources_payload = json.loads(zf.read("sources.json").decode("utf-8"))
            assert any(row["id"] == recipe_id for row in sources_payload["personal_recipes"])

        # 5. Log actual intake using 1 serving of this personal_recipe (160 kcal).
        draft = client.post(
            "/api/v1/diet/drafts",
            json={
                "mode": "structured",
                "channel": "manual",
                "entry": {
                    "actuality": "actual",
                    "subject": "self",
                    "temporal": {"local_date": "2026-11-30", "meal_type": "dinner"},
                    "items": [
                        {
                            "client_item_key": "r1",
                            "food": {"kind": "personal_recipe", "id": recipe_id, "version": 1},
                            "quantity": {
                                "kind": "servings",
                                "count": "1",
                                "serving_evidence_id": serving_ev_id,
                            },
                        }
                    ],
                },
                "evidence": [
                    {
                        "field": "food",
                        "source_kind": "user_form",
                        "source_ref": "form",
                        "original_text": "鸡肉丸青菜汤 1碗",
                        "operation": "set",
                        "status": "explicit",
                    }
                ],
            },
            headers={**owner_headers, "Idempotency-Key": "log-recipe"},
        )
        assert draft.status_code == 201, draft.text
        log_receipt = _confirm(client, draft.json(), owner_headers)
        log_id = log_receipt["result_refs"][0]["id"]
        log_data = client.get(f"/api/v1/diet/logs/{log_id}", headers=owner_headers).json()
        cal_val = log_data["items"][0]["nutrition_snapshot"]["calories_kcal"]["value"]["lower"]
        assert Decimal(cal_val) == Decimal("160")

        # 6. Update PersonalFood ingredient -> drift on recipe, frozen historical log unchanged.
        pf_update_preview = client.post(
            "/api/v1/diet/previews",
            json={
                "operation": "personal_food_update",
                "arguments": {
                    "action": "update",
                    "food_id": pf_id,
                    "base_version": 1,
                    "data": {
                        "name": "自制鸡肉丸",
                        "food_state": "raw",
                        "basis": "per_100g",
                        "nutrients": {
                            "calories_kcal": {"lower": "200", "upper": "200"},
                            "protein_g": {"lower": "20", "upper": "20"},
                            "fat_g": {"lower": "10", "upper": "10"},
                            "carbohydrates_g": {"lower": "5", "upper": "5"},
                            "fiber_g": {"lower": "0", "upper": "0"},
                            "sodium_mg": {"lower": "200", "upper": "200"},
                        },
                        "source": "user_report",
                        "source_note": "调整配方热量",
                        "allergens": [],
                    },
                },
            },
            headers={**owner_headers, "Idempotency-Key": "pf-upd", "If-Match": '"1"'},
        )
        _confirm(client, pf_update_preview.json(), owner_headers)

        detail = client.get(
            f"/api/v1/diet/personal-recipes/{recipe_id}", headers=owner_headers
        ).json()
        assert len(detail["compliance"]["stale_ingredients"]) == 1
        assert detail["compliance"]["stale_ingredients"][0]["reason"] == "updated"
        assert not detail["compliance"]["eligible_for_auto_recommendation"]
        # Frozen historical log retains 160 kcal.
        log_after = client.get(f"/api/v1/diet/logs/{log_id}", headers=owner_headers).json()
        cal_after = log_after["items"][0]["nutrition_snapshot"]["calories_kcal"]["value"]["lower"]
        assert Decimal(cal_after) == Decimal("160")

        # 7. Delete -> Restore -> Delete -> Purge PersonalRecipe.
        del_prev = client.post(
            "/api/v1/diet/previews",
            json={
                "operation": "personal_recipe_delete",
                "arguments": {"action": "delete", "recipe_id": recipe_id, "base_version": 1},
            },
            headers={**owner_headers, "Idempotency-Key": "rec-del", "If-Match": '"1"'},
        )
        _confirm(client, del_prev.json(), owner_headers)

        restore_prev = client.post(
            "/api/v1/diet/previews",
            json={
                "operation": "personal_recipe_restore",
                "arguments": {"action": "restore", "recipe_id": recipe_id, "base_version": 2},
            },
            headers={**owner_headers, "Idempotency-Key": "rec-res", "If-Match": '"2"'},
        )
        _confirm(client, restore_prev.json(), owner_headers)

        # Delete again for permanent purge test.
        del_prev2 = client.post(
            "/api/v1/diet/previews",
            json={
                "operation": "personal_recipe_delete",
                "arguments": {"action": "delete", "recipe_id": recipe_id, "base_version": 3},
            },
            headers={**owner_headers, "Idempotency-Key": "rec-del2", "If-Match": '"3"'},
        )
        _confirm(client, del_prev2.json(), owner_headers)

        purge_prev = client.post(
            "/api/v1/diet/purge/previews",
            json={"recipe_ids": [recipe_id]},
            headers={**owner_headers, "Idempotency-Key": "rec-purge-prev"},
        )
        assert purge_prev.status_code == 201, purge_prev.text
        purge_body = purge_prev.json()
        purge_confirm = client.post(
            f"/api/v1/diet/purge/previews/{purge_body['id']}/confirm",
            json={
                "approved": True,
                "preview_version": purge_body["version"],
                "content_hash": purge_body["content_hash"],
            },
            headers={
                **owner_headers,
                "Idempotency-Key": "rec-purge-conf",
                "If-Match": f'"{purge_body["version"]}"',
            },
        )
        assert purge_confirm.status_code == 202, purge_confirm.text
        assert (
            client.get(
                f"/api/v1/diet/personal-recipes/{recipe_id}", headers=owner_headers
            ).status_code
            == 410
        )
        # Historical diet log referencing the purged personal recipe still retains snapshot.
        log_final = client.get(f"/api/v1/diet/logs/{log_id}", headers=owner_headers)
        assert log_final.status_code == 200
        assert UUID(log_final.json()["items"][0]["food_ref"]["id"]) == UUID(recipe_id)
        # Media remains accessible because historical diet log evidence_snapshot still holds it.
        assert clock_now[0] == NOW
        clock_now[0] = NOW + timedelta(days=1)
        assert (
            client.get(f"/api/v1/diet/media/{media_id}/content", headers=owner_headers).status_code
            == 200
        )
