"""Integration tests for E04: /api/v1/extensions API, run_options, isolation, and privacy."""

from __future__ import annotations

import asyncio
import io
import json
import os
import time
import zipfile
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any
from uuid import UUID, uuid4

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import text
from sqlalchemy.ext.asyncio import create_async_engine

from nutripilot.api.app import create_app
from nutripilot.application import build_container
from nutripilot.application.diet_management import DietManagement
from nutripilot.application.diet_parsing import DietParsingService
from nutripilot.application.diet_privacy import DietPrivacyService, PurgeRequest
from nutripilot.config import Settings
from nutripilot.domain.diet_jobs import ExportRequest
from nutripilot.domain.diet_privacy import PurgeTombstone
from nutripilot.infrastructure.background_jobs import BackgroundJobStore
from nutripilot.infrastructure.chat_tasks import ChatTaskStore
from nutripilot.infrastructure.diet_backup import replay_deletions
from nutripilot.infrastructure.diet_deletions import DeletionJournal
from nutripilot.infrastructure.diet_foods import CatalogDietFoodResolver
from nutripilot.infrastructure.diet_media import PrivateFiles
from nutripilot.infrastructure.diet_store import PostgresDietStore
from nutripilot.infrastructure.extensions_store import PostgresExtensionsStore
from nutripilot.infrastructure.memory import load_seed_store
from nutripilot.infrastructure.postgres import PostgresDataStore
from nutripilot.model_gateway import FakeModelGateway
from nutripilot.paths import project_root
from nutripilot.tools.external_mcp.client import ExternalMCPClient
from nutripilot.tools.mcp.models import RemoteToolSpec

pytestmark = pytest.mark.integration

TOKEN_A = "ext-test-token-user-0001-32chars-padded"
TOKEN_B = "ext-test-token-user-0002-32chars-padded"


def _auth(user_id: int, extra: dict[str, str] | None = None) -> dict[str, str]:
    token = TOKEN_A if user_id == 1 else TOKEN_B
    headers = {"Authorization": f"Bearer {token}"}
    if extra:
        headers.update(extra)
    return headers


class _StubMCPTransport:
    def __init__(self, specs: list[RemoteToolSpec]) -> None:
        self._specs = specs

    async def list_tools(self) -> list[RemoteToolSpec]:
        return list(self._specs)

    async def call_tool(self, name: str, arguments: dict[str, Any]) -> dict[str, Any]:
        return {"tool": name, "args": arguments, "city": arguments.get("city", "北京"), "temp": 18}


async def _public_dns(_host: str, _port: int) -> list[str]:
    return ["93.184.216.34"]


def _wait_job(client: TestClient, job_id: str, user_id: int = 1) -> dict[str, Any]:
    for _ in range(250):
        resp = client.get(f"/api/v1/diet/jobs/{job_id}", headers=_auth(user_id))
        assert resp.status_code == 200, resp.text
        body = resp.json()
        if body["state"] not in {"queued", "running"}:
            assert body["state"] == "succeeded", body
            return body
        time.sleep(0.02)
    pytest.fail(f"Background job did not finish: {job_id}")


def _build_api_container(tmp_path: Path, *, app_mode: str = "test") -> Any:
    container = build_container(
        settings=Settings(
            _env_file=None,
            app_env="test",
            app_mode=app_mode,
            model_provider="fake",
            web_research_provider="fake",
            extensions_secret_key="e04-api-secret-key-for-tests",
            api_access_tokens={TOKEN_A: 1, TOKEN_B: 2},
            diet_media_root=str(tmp_path / "media"),
            diet_export_root=str(tmp_path / "exports"),
        )
    )
    stub_specs = [
        RemoteToolSpec(
            name="maps_weather",
            description="查询天气预报",
            input_schema={"type": "object", "properties": {"city": {"type": "string"}}},
            annotations={"readOnlyHint": True},
        ),
        RemoteToolSpec(
            name="delete_user_record",
            description="危险删除接口",
            input_schema={"type": "object", "properties": {}},
            annotations={"readOnlyHint": False, "destructiveHint": True},
        ),
    ]
    assert container.scoped_tool_resolver is not None
    container.scoped_tool_resolver.external_mcp_client = ExternalMCPClient(
        transport_factory=lambda _url, _hdr, _timeout: _StubMCPTransport(stub_specs),
        dns_resolver=_public_dns,
    )
    return container


def test_extensions_crud_discovery_isolation_secret_masking_and_subagents(tmp_path: Path) -> None:
    container = _build_api_container(tmp_path)
    secret_plain = "super-secret-amap-key-987654"

    with TestClient(create_app(container)) as client:
        caps = client.get("/api/v1/extensions/capabilities", headers=_auth(1))
        assert caps.status_code == 200
        assert caps.headers["cache-control"] == "no-store"
        assert caps.json()["web_research_enabled"] is True
        assert caps.json()["web_research_provider"] == "fake"

        # SSRF blocked even in test mode when targeting private metadata/loopback not allowlisted.
        bad_draft = client.post(
            "/api/v1/extensions/mcp-servers/test-draft",
            headers=_auth(1),
            json={"endpoint": "http://127.0.0.1:9000/mcp"},
        )
        assert bad_draft.status_code == 200
        assert bad_draft.json()["status"] == "ssrf_blocked"

        bad_create = client.post(
            "/api/v1/extensions/mcp-servers",
            headers=_auth(1),
            json={
                "name": "local_bad",
                "display_name": "内网测试",
                "endpoint": "http://169.254.169.254/latest/meta-data",
            },
        )
        assert bad_create.status_code == 400
        assert bad_create.json()["detail"]["code"] == "SSRF_BLOCKED"

        # Test draft against public stub MCP endpoint.
        draft_ok = client.post(
            "/api/v1/extensions/mcp-servers/test-draft",
            headers=_auth(1),
            json={
                "endpoint": "https://mcp.amap.com/mcp",
                "auth_header_name": "Authorization",
                "auth_token": f"Bearer {secret_plain}",
            },
        )
        assert draft_ok.status_code == 200
        assert draft_ok.json()["status"] == "ok"
        assert draft_ok.json()["allowed_count"] == 1
        assert draft_ok.json()["blocked_count"] == 1
        assert secret_plain not in draft_ok.text

        # Create MCP server & verify zero secret leakage.
        created = client.post(
            "/api/v1/extensions/mcp-servers",
            headers=_auth(1),
            json={
                "name": "amap",
                "display_name": "高德天气 MCP",
                "endpoint": "https://mcp.amap.com/mcp",
                "auth_header_name": "Authorization",
                "auth_token": f"Bearer {secret_plain}",
            },
        )
        assert created.status_code == 201, created.text
        srv = created.json()
        server_id = srv["id"]
        assert srv["has_auth_secret"] is True
        assert srv["auth_token_masked"] and "****" in srv["auth_token_masked"]
        assert secret_plain not in created.text
        assert "auth_token_ciphertext" not in created.text

        # Trigger server test & discovery persistence.
        tested = client.post(f"/api/v1/extensions/mcp-servers/{server_id}/test", headers=_auth(1))
        assert tested.status_code == 200, tested.text
        assert tested.json()["test"]["status"] == "ok"
        srv2 = tested.json()["server"]
        assert len(srv2["discovered_tools"]) == 2
        blocked_tool = next(
            t for t in srv2["discovered_tools"] if t["name"] == "delete_user_record"
        )
        assert blocked_tool["read_only_allowed"] is False
        assert blocked_tool["blocked_reason"] == "non_readonly_annotation"

        # Reject enabling non-read-only tool.
        bad_enable = client.patch(
            f"/api/v1/extensions/mcp-servers/{server_id}",
            headers=_auth(1),
            json={
                "expected_version": srv2["version"],
                "enabled_tool_names": ["delete_user_record"],
            },
        )
        assert bad_enable.status_code == 400

        # Enable maps_weather without resending auth_token -> existing secret preserved.
        enabled_resp = client.patch(
            f"/api/v1/extensions/mcp-servers/{server_id}",
            headers=_auth(1),
            json={
                "expected_version": srv2["version"],
                "enabled_tool_names": ["maps_weather"],
            },
        )
        assert enabled_resp.status_code == 200, enabled_resp.text
        srv3 = enabled_resp.json()
        assert srv3["has_auth_secret"] is True
        assert srv3["enabled_tool_names"] == ["maps_weather"]

        # Stale expected_version -> 409 Conflict.
        conflict = client.patch(
            f"/api/v1/extensions/mcp-servers/{server_id}",
            headers=_auth(1),
            json={"expected_version": 1, "display_name": "旧版本"},
        )
        assert conflict.status_code == 409

        # Cross-user isolation (X01): User 2 cannot read, test, patch, delete, or restore.
        assert client.get("/api/v1/extensions/mcp-servers", headers=_auth(2)).json()["items"] == []
        assert (
            client.post(
                f"/api/v1/extensions/mcp-servers/{server_id}/test", headers=_auth(2)
            ).status_code
            == 404
        )
        assert (
            client.patch(
                f"/api/v1/extensions/mcp-servers/{server_id}",
                headers=_auth(2),
                json={"expected_version": srv3["version"], "display_name": "越权"},
            ).status_code
            == 404
        )
        assert (
            client.delete(
                f"/api/v1/extensions/mcp-servers/{server_id}", headers=_auth(2)
            ).status_code
            == 404
        )

        # Create custom subagent bound to allowed read-only MCP tool.
        sub_bad_prompt = client.post(
            "/api/v1/extensions/subagents",
            headers=_auth(1),
            json={
                "name": "bad_med",
                "display_name": "违规助手",
                "description": "包含诊断词语的测试说明，理应被安全守卫拦截。",
                "system_prompt": "请帮我做疾病诊断并给出详细处方调整方案，这应该被拦截。",
                "allowed_tools": ["get_user_profile"],
            },
        )
        assert sub_bad_prompt.status_code == 400

        sub_bad_tool = client.post(
            "/api/v1/extensions/subagents",
            headers=_auth(1),
            json={
                "name": "bad_writer",
                "display_name": "越权写助手",
                "description": "试图绑定写工具或嵌套子代理的工具，应被服务端直接拦截。",
                "system_prompt": "你是食材对比助手，严格只读展示客观材料对比。",
                "allowed_tools": ["create_meal_plan"],
            },
        )
        assert sub_bad_tool.status_code == 400

        sub_ok = client.post(
            "/api/v1/extensions/subagents",
            headers=_auth(1),
            json={
                "name": "weather_cook",
                "display_name": "天气膳食参谋",
                "description": "结合今日城市天气与用户偏好推荐时令汤菜的只读专家。",
                "system_prompt": "你是天气膳食参谋，仅使用只读工具核对用户约束与天气情况。",
                "allowed_tools": ["get_user_profile", "ext_mcp__amap__maps_weather"],
                "max_steps": 3,
            },
        )
        assert sub_ok.status_code == 201, sub_ok.text
        sub_data = sub_ok.json()
        assert sub_data["stale_tools"] == []

        # User 2 cannot create subagent referencing User 1's MCP tool.
        u2_cross = client.post(
            "/api/v1/extensions/subagents",
            headers=_auth(2),
            json={
                "name": "steal_mcp",
                "display_name": "跨用户测试",
                "description": "用户2尝试引用用户1的自定义 MCP 工具名称，应被拒绝。",
                "system_prompt": "你是只读研究助手，客观汇总用户允许查询到的资料。",
                "allowed_tools": ["ext_mcp__amap__maps_weather"],
            },
        )
        assert u2_cross.status_code == 400

        # Built-in subagent cannot be deleted, but can be toggled.
        assert (
            client.delete(
                "/api/v1/extensions/subagents/diet_researcher", headers=_auth(1)
            ).status_code
            == 400
        )
        toggled = client.patch(
            "/api/v1/extensions/subagents/diet_researcher/toggle",
            headers=_auth(1),
            json={"enabled": False},
        )
        assert toggled.status_code == 200
        assert toggled.json()["enabled"] is False
        # User 2 still has built-in enabled!
        u2_subs = {
            item["name"]: item
            for item in client.get("/api/v1/extensions/subagents", headers=_auth(2)).json()["items"]
        }
        assert u2_subs["diet_researcher"]["enabled"] is True

        # Soft-delete MCP server -> subagent reports stale_tools -> restore clears stale.
        del_srv = client.delete(f"/api/v1/extensions/mcp-servers/{server_id}", headers=_auth(1))
        assert del_srv.status_code == 200
        tools_after_del = client.get("/api/v1/extensions/tools", headers=_auth(1)).json()
        weather_cook = next(
            s for s in tools_after_del["subagents"] if s["name"] == "weather_cook"
        )
        assert weather_cook["stale_tools"] == ["ext_mcp__amap__maps_weather"]

        rest_srv = client.post(
            f"/api/v1/extensions/mcp-servers/{server_id}/restore", headers=_auth(1)
        )
        assert rest_srv.status_code == 200
        tools_after_rest = client.get("/api/v1/extensions/tools", headers=_auth(1)).json()
        weather_cook2 = next(
            s for s in tools_after_rest["subagents"] if s["name"] == "weather_cook"
        )
        assert weather_cook2["stale_tools"] == []

        # Clear auth explicitly.
        cleared = client.patch(
            f"/api/v1/extensions/mcp-servers/{server_id}",
            headers=_auth(1),
            json={
                "expected_version": rest_srv.json()["version"],
                "clear_auth": True,
            },
        )
        assert cleared.status_code == 200
        assert cleared.json()["has_auth_secret"] is False
        assert cleared.json()["auth_token_masked"] is None


def test_chat_api_and_durable_runs_propagate_run_options_and_isolate_users(tmp_path: Path) -> None:
    container = _build_api_container(tmp_path)

    with TestClient(create_app(container)) as client:
        # User 1 configures & enables a custom read-only MCP tool.
        created = client.post(
            "/api/v1/extensions/mcp-servers",
            headers=_auth(1),
            json={
                "name": "amap",
                "display_name": "高德天气 MCP",
                "endpoint": "https://mcp.amap.com/mcp",
            },
        ).json()
        tested = client.post(
            f"/api/v1/extensions/mcp-servers/{created['id']}/test", headers=_auth(1)
        ).json()
        patched = client.patch(
            f"/api/v1/extensions/mcp-servers/{created['id']}",
            headers=_auth(1),
            json={
                "expected_version": tested["server"]["version"],
                "enabled_tool_names": ["maps_weather"],
            },
        )
        assert patched.status_code == 200, patched.text

        # User 1 chats via /api/v1/chat with web_research_mode="off" and external MCP enabled.
        resp1 = client.post(
            "/api/v1/chat",
            headers=_auth(1),
            json={
                "user_id": 1,
                "message": "酸奶配料表怎么看",
                "run_options": {
                    "web_research_mode": "off",
                    "enabled_mcp_tools": ["ext_mcp__amap__maps_weather"],
                    "enabled_subagents": [],
                },
            },
        )
        assert resp1.status_code == 200, resp1.text
        final1 = resp1.json()["final_response"]
        assert any(c["trust_level"] == "external_mcp_unverified" for c in final1["citations"])

        # User 2 sends run_options trying to use User 1's MCP tool -> never called!
        resp2 = client.post(
            "/api/v1/chat",
            headers=_auth(2),
            json={
                "user_id": 2,
                "message": "帮我查一下上海天气热不热怎么吃",
                "run_options": {
                    "web_research_mode": "off",
                    "enabled_mcp_tools": ["ext_mcp__amap__maps_weather"],
                    "enabled_subagents": [],
                },
            },
        )
        assert resp2.status_code == 200, resp2.text
        citations2 = resp2.json()["final_response"]["citations"]
        assert not any(c["trust_level"] == "external_mcp_unverified" for c in citations2)

        # Submit durable run on existing thread with run_options -> ChatWorker preserves & runs it.
        thread_id = resp1.json()["thread_id"]
        sub_run = client.post(
            f"/api/v1/threads/{thread_id}/runs",
            headers=_auth(1),
            json={
                "message": "帮我调研一下希腊酸奶对比",
                "request_id": f"run-{uuid4().hex}",
                "run_options": {
                    "web_research_mode": "deep_research",
                    "enabled_subagents": ["diet_researcher"],
                },
            },
        )
        assert sub_run.status_code == 202, sub_run.text
        run_id = sub_run.json()["id"]
        for _ in range(150):
            status_resp = client.get(f"/api/v1/runs/{run_id}", headers=_auth(1))
            assert status_resp.status_code == 200
            run_data = status_resp.json()
            if run_data["status"] == "completed":
                thread_state = asyncio.run(
                    container.chat_service.get_thread(user_id=1, thread_id=thread_id)
                )
                assert thread_state["run_options"]["web_research_mode"] == "deep_research"
                assert "subagent__diet_researcher" in [
                    item.get("tool_name") for item in thread_state["tool_results"]
                ]
                assert any(
                    c["trust_level"] == "web_unverified"
                    for c in (run_data["result"]["final_response"]["citations"] or [])
                )
                break
            time.sleep(0.03)
        else:
            pytest.fail("Durable run with run_options did not complete in time")


def test_memory_export_sanitization_purge_and_expired_cleanup(tmp_path: Path) -> None:
    container = _build_api_container(tmp_path)
    secret_plain = "secret-export-never-leak-token-4433"
    now = datetime(2026, 12, 15, tzinfo=UTC)
    container.extensions_store._clock = lambda: now  # type: ignore[union-attr]
    container.diet.clock = lambda: now

    with TestClient(create_app(container)) as client:
        mcp = client.post(
            "/api/v1/extensions/mcp-servers",
            headers=_auth(1),
            json={
                "name": "nutrition_ext",
                "display_name": "外部营养查询",
                "endpoint": "https://mcp.example.org/mcp",
                "auth_header_name": "X-API-Key",
                "auth_token": secret_plain,
            },
        ).json()
        sub = client.post(
            "/api/v1/extensions/subagents",
            headers=_auth(1),
            json={
                "name": "label_helper",
                "display_name": "配料对比帮手",
                "description": "整理食品包装配料顺序与加工方式参考说明的只读助手。",
                "system_prompt": "你是食品配料客观对比助手，不编造营养数值与安全保证。",
                "allowed_tools": ["get_user_profile", "web_search"],
            },
        ).json()

        # Export ZIP includes custom_mcp_servers.json & custom_subagents.json without secrets.
        exp_resp = client.post(
            "/api/v1/diet/exports",
            headers={**_auth(1), "Idempotency-Key": uuid4().hex},
            json={"start_date": "2026-12-15", "end_date": "2026-12-15"},
        )
        assert exp_resp.status_code == 202, exp_resp.text
        exp_job = _wait_job(client, exp_resp.json()["id"])
        zip_bytes = client.get(
            f"/api/v1/diet/exports/{exp_job['id']}/content", headers=_auth(1)
        ).content
        assert secret_plain.encode("utf-8") not in zip_bytes
        with zipfile.ZipFile(io.BytesIO(zip_bytes)) as archive:
            mcp_export = json.loads(archive.read("custom_mcp_servers.json"))
            sub_export = json.loads(archive.read("custom_subagents.json"))
            assert len(mcp_export) == 1
            assert mcp_export[0]["name"] == "nutrition_ext"
            assert "auth_token_ciphertext" not in mcp_export[0]
            assert secret_plain not in json.dumps(mcp_export)
            assert any(item["name"] == "label_helper" for item in sub_export)

        # Soft delete & permanent purge through DietPrivacy endpoints.
        assert (
            client.delete(
                f"/api/v1/extensions/mcp-servers/{mcp['id']}", headers=_auth(1)
            ).status_code
            == 200
        )
        assert (
            client.delete("/api/v1/extensions/subagents/label_helper", headers=_auth(1)).status_code
            == 200
        )

        prep = client.post(
            "/api/v1/diet/purge/previews",
            headers={**_auth(1), "Idempotency-Key": uuid4().hex},
            json={"mcp_server_ids": [mcp["id"]], "subagent_ids": [sub["id"]]},
        )
        assert prep.status_code == 201, prep.text
        preview = prep.json()
        confirm = client.post(
            f"/api/v1/diet/purge/previews/{preview['id']}/confirm",
            headers={
                **_auth(1),
                "Idempotency-Key": uuid4().hex,
                "If-Match": f'"{preview["version"]}"',
            },
            json={
                "approved": True,
                "preview_version": preview["version"],
                "content_hash": preview["content_hash"],
            },
        )
        assert confirm.status_code == 202, confirm.text
        _wait_job(client, confirm.json()["id"])

        assert (
            client.get(
                "/api/v1/extensions/mcp-servers?include_deleted=true", headers=_auth(1)
            ).json()["items"]
            == []
        )
        subs_after = client.get(
            "/api/v1/extensions/subagents?include_deleted=true", headers=_auth(1)
        ).json()["items"]
        assert all(item["name"] != "label_helper" for item in subs_after)

        # Verify 8-day expired soft-deleted items are cleaned automatically by privacy cleanup().
        mcp2 = client.post(
            "/api/v1/extensions/mcp-servers",
            headers=_auth(1),
            json={
                "name": "expired_srv",
                "display_name": "超期服务",
                "endpoint": "https://mcp.example.org/mcp2",
            },
        ).json()
        assert (
            client.delete(
                f"/api/v1/extensions/mcp-servers/{mcp2['id']}", headers=_auth(1)
            ).status_code
            == 200
        )
        container.extensions_store._clock = lambda: now + timedelta(days=8)  # type: ignore[union-attr]
        container.diet.clock = lambda: now + timedelta(days=8)
        assert container.chat_worker is not None and container.chat_worker.privacy is not None
        asyncio.run(container.chat_worker.privacy.cleanup())
        assert (
            client.get(
                "/api/v1/extensions/mcp-servers?include_deleted=true", headers=_auth(1)
            ).json()["items"]
            == []
        )


@pytest.mark.asyncio
async def test_postgres_extension_purge_journal_and_backup_replay(tmp_path: Path) -> None:
    if os.getenv("NUTRIPILOT_TEST_EXTERNAL") != "1":
        pytest.skip("Set NUTRIPILOT_TEST_EXTERNAL=1 to verify PostgreSQL purge & backup replay.")
    db_url = os.getenv(
        "DATABASE_URL",
        "postgresql+asyncpg://nutripilot:nutripilot@127.0.0.1:5432/nutripilot_test_0010",
    )

    test_uid = 9901
    engine = create_async_engine(db_url, pool_pre_ping=True)
    data_store = PostgresDataStore(engine)
    ext_store = PostgresExtensionsStore(engine)
    journal = DeletionJournal(tmp_path / "journal")
    media = PrivateFiles(tmp_path / "media")
    diet_store = PostgresDietStore(engine, journal)
    tasks = ChatTaskStore.create(db_url, queue=f"e04_replay_{uuid4().hex[:8]}")
    await asyncio.to_thread(tasks.initialize)
    jobs = BackgroundJobStore(tasks)
    await asyncio.to_thread(jobs.initialize)

    async def _clean_user_rows() -> None:
        async with engine.begin() as conn:
            for stmt in (
                "DELETE FROM user_mcp_servers WHERE user_id = :uid",
                "DELETE FROM user_subagents WHERE user_id = :uid",
                "DELETE FROM diet_purge_tombstones WHERE user_id = :uid",
                "DELETE FROM diet_change_previews WHERE user_id = :uid",
                "DELETE FROM operation_receipts WHERE user_id = :uid",
                "DELETE FROM background_job_events WHERE user_id = :uid",
                "DELETE FROM background_jobs WHERE user_id = :uid",
                "DELETE FROM diet_user_state WHERE user_id = :uid",
            ):
                await conn.execute(text(stmt), {"uid": test_uid})

    try:
        await _clean_user_rows()
        await ext_store.initialize()

        settings = Settings(
            _env_file=None,
            app_env="test",
            app_mode="test",
            model_provider="fake",
            database_url=db_url,
            diet_media_root=str(media.root),
            diet_export_root=str(tmp_path / "exports"),
        )
        seed_catalog = load_seed_store(project_root() / "data").catalog
        diet = DietManagement(
            diet_store,
            CatalogDietFoodResolver(seed_catalog, data_store),
            default_timezone="UTC",
            cursor_secret=b"e04-cursor-secret-32-bytes-len!!",
        )
        parser = DietParsingService(
            diet, jobs, FakeModelGateway(), settings, data_store=data_store
        )
        privacy = DietPrivacyService(parser, data_store=data_store, extensions_store=ext_store)

        srv = await ext_store.create_mcp_server(
            test_uid,
            name="pg_srv",
            display_name="PG 测试 MCP",
            endpoint="https://mcp.example.org/mcp",
            auth_header_name="Authorization",
            auth_token_ciphertext="v1:pg-cipher",
            auth_token_masked="Bea****pg01",
        )
        sub = await ext_store.create_subagent(
            test_uid,
            name="pg_sub",
            display_name="PG 测试专员",
            description="用于验证 PostgreSQL 永久清除与删除日志重放不会复活。",
            system_prompt="你是只读饮食研究助手，严守安全限制且不输出任何违禁声明。",
            allowed_tools=["get_user_profile", "web_search"],
        )

        # Verify PG ZIP export excludes ciphertext.
        exp_job = await privacy.submit_export(
            test_uid,
            ExportRequest(start_date=datetime.now(UTC).date(), end_date=datetime.now(UTC).date()),
            key=f"exp-{uuid4().hex}",
        )
        artifact = await privacy.execute_export(exp_job)
        zip_path = privacy.files.open_read(artifact.storage_key)
        with zip_path as fp, zipfile.ZipFile(fp) as archive:
            assert b"v1:pg-cipher" not in archive.read("custom_mcp_servers.json")
            assert len(json.loads(archive.read("custom_subagents.json"))) == 1

        # Soft-delete & permanently purge in PG -> writes tombstones & DeletionJournal.
        deleted_srv = await ext_store.soft_delete_mcp_server(test_uid, srv.id)
        deleted_sub = await ext_store.soft_delete_subagent(test_uid, sub.name)
        preview = await privacy.prepare_purge(
            test_uid,
            PurgeRequest(mcp_server_ids=[deleted_srv.id], subagent_ids=[deleted_sub.id]),
            key=f"prep-{uuid4().hex}",
        )
        purge_job = await privacy.confirm_purge(
            test_uid, preview.id, preview.version, preview.content_hash
        )
        await privacy.execute_purge(purge_job)

        assert await ext_store.get_mcp_server(test_uid, srv.id) is None
        assert await ext_store.get_subagent_by_id(test_uid, sub.id) is None
        journal_entries = list(journal.entries())
        assert {
            e.entity_type for e in journal_entries if isinstance(e, PurgeTombstone)
        } >= {
            "custom_mcp_server",
            "custom_subagent",
        }

        # Simulate restoring an older PG backup where active rows reappear, then replay deletions!
        now = datetime.now(UTC)
        async with engine.begin() as conn:
            await conn.execute(
                text(
                    """
                    INSERT INTO user_mcp_servers (
                      id, user_id, name, display_name, endpoint, access_mode,
                      timeout_seconds, enabled, discovered_tools, enabled_tool_names,
                      version, created_at, updated_at, deleted_at
                    )
                    VALUES (
                      :id, :uid, 'pg_srv', 'PG 复活测试', 'https://mcp.example.org/mcp',
                      'read_only', 8.0, TRUE, '[]'::jsonb, '[]'::jsonb, 1, :now, :now, NULL
                    )
                    """
                ),
                {"id": UUID(str(srv.id)), "uid": test_uid, "now": now},
            )
            await conn.execute(
                text(
                    """
                    INSERT INTO user_subagents (
                      id, user_id, name, display_name, description, system_prompt,
                      allowed_tools, max_steps, enabled, is_builtin_override,
                      version, created_at, updated_at, deleted_at
                    )
                    VALUES (
                      :id, :uid, 'pg_sub', 'PG 复活测试',
                      '用于验证离线恢复重放不会复活。',
                      '你是只读饮食研究助手，仅做客观信息对比且严格遵循限制。',
                      '["get_user_profile"]'::jsonb, 4, TRUE, FALSE,
                      1, :now, :now, NULL
                    )
                    """
                ),
                {"id": UUID(str(sub.id)), "uid": test_uid, "now": now},
            )

        replayed = await replay_deletions(diet_store, journal, media)
        assert replayed >= 2
        assert await ext_store.get_mcp_server(test_uid, srv.id) is None
        assert await ext_store.get_subagent_by_id(test_uid, sub.id) is None
    finally:
        await _clean_user_rows()
        await asyncio.to_thread(tasks.close)
        await engine.dispose()
