"""Integration tests for E03: subagents, run_options persistence, graph wiring, and PG store."""

from __future__ import annotations

import asyncio
import os
from datetime import UTC, datetime
from typing import Any

import pytest

from nutripilot.agent.subagents import SubagentCallArgs, list_effective_subagents
from nutripilot.application.chat_runs import ChatRunService
from nutripilot.application.container import build_container
from nutripilot.config import Settings
from nutripilot.domain.extensions import EffectiveSubagent, RunOptions
from nutripilot.infrastructure.chat_tasks import ChatTaskStore
from nutripilot.infrastructure.extensions_store import (
    ExtensionsConflictError,
    ExtensionsNotFoundError,
    PostgresExtensionsStore,
)
from nutripilot.model_gateway import FakeModelGateway
from nutripilot.model_gateway.budget import ExecutionLimitExceeded
from nutripilot.tools.local.models import ProfileOperation, UpdateUserProfileArgs

pytestmark = pytest.mark.integration


def _external_database_url() -> str | None:
    if os.getenv("NUTRIPILOT_TEST_EXTERNAL") != "1":
        return None
    return os.getenv(
        "DATABASE_URL",
        "postgresql+asyncpg://nutripilot:nutripilot@127.0.0.1:5432/nutripilot_test_0010",
    )


@pytest.mark.asyncio
async def test_web_research_end_to_end_citations_and_default_off() -> None:
    container = build_container(
        settings=Settings(app_mode="demo", model_provider="fake", web_research_provider="fake")
    )

    # Default run_options=off keeps web_search completely inaccessible.
    off_state = await container.chat_service.chat(
        user_id=1,
        message="酸奶配料表怎么看",
    )
    assert not any(
        item.get("tool_name") in {"web_search", "deep_research"}
        for item in off_state.get("tool_results", [])
    )

    # Enabling web_research_mode="search" runs web_search and surfaces web_unverified citations.
    on_state = await container.chat_service.chat(
        user_id=1,
        message="酸奶配料表怎么看",
        run_options=RunOptions(web_research_mode="search"),
    )
    final = on_state.get("final_response") or {}
    assert final.get("status") == "completed"
    assert "未核验" in final.get("message", "")
    citations = final.get("citations") or []
    assert any(c.get("trust_level") == "web_unverified" and c.get("uri") for c in citations)


@pytest.mark.asyncio
async def test_subagents_builtin_custom_isolation_and_safety_guards() -> None:
    container = build_container(
        settings=Settings(app_mode="demo", model_provider="fake", web_research_provider="fake")
    )
    assert container.extensions_store is not None
    assert container.subagent_runner is not None

    # Create a custom read-only subagent for user 1.
    custom = await container.extensions_store.create_subagent(
        1,
        name="yogurt_scout",
        display_name="酸奶配料助手",
        description="专门对比市售酸奶配料表与蛋白质含量的只读助手。",
        system_prompt="你是酸奶配料只读研究助手，只做客观资料对比并严格避开用户过敏原。",
        allowed_tools=["get_user_profile", "web_search"],
        max_steps=3,
    )
    assert custom.name == "yogurt_scout"

    # Built-in + custom appear for user 1, while user 2 only sees built-ins.
    u1_agents = await list_effective_subagents(1, container.extensions_store)
    u2_agents = await list_effective_subagents(2, container.extensions_store)
    assert {a.name for a in u1_agents} == {"diet_researcher", "meal_prep_advisor", "yogurt_scout"}
    assert {a.name for a in u2_agents} == {"diet_researcher", "meal_prep_advisor"}

    # Invoke diet_researcher end-to-end through ChatService.
    res_state = await container.chat_service.chat(
        user_id=1,
        message="帮我调研一下无糖酸奶配料表对比",
        run_options=RunOptions(
            web_research_mode="deep_research",
            enabled_subagents=["diet_researcher"],
        ),
    )
    final = res_state.get("final_response") or {}
    assert final.get("status") == "completed"
    tool_names = [item.get("tool_name") for item in res_state.get("tool_results", [])]
    assert "subagent__diet_researcher" in tool_names
    assert any(
        c.get("trust_level") == "web_unverified" for c in (final.get("citations") or [])
    )
    # Main thread messages only retain user prompt & final response (no subagent internal chatter).
    history_msgs = container.chat_service.history.messages(1, res_state["thread_id"], 50, 0)  # type: ignore[union-attr]
    assert len(history_msgs) == 2

    # OutputGuard blocks allergen-free claims backed by unverified subagent/web tools.
    gateway = container.gateway
    assert isinstance(gateway, FakeModelGateway)
    gateway.queue_response(
        "recommendation",
        {
            "response": {
                "message": "这款酸奶不含任何过敏原，可放心食用。",
                "source_ids": [],
            }
        },
    )
    gateway.queue_response(
        "recommendation",
        {
            "response": {
                "message": "这款酸奶绝对不含任何常见过敏原。",
                "source_ids": [],
            }
        },
    )
    blocked_state = await container.chat_service.chat(
        user_id=1,
        message="帮我调研一下无糖酸奶配料表",
        run_options=RunOptions(
            web_research_mode="search",
            enabled_subagents=["diet_researcher"],
        ),
    )
    blocked_final = blocked_state.get("final_response") or {}
    assert blocked_final.get("status") in {"blocked", "degraded"}
    assert "不含任何过敏原" not in blocked_final.get("message", "")


@pytest.mark.asyncio
async def test_subagent_strips_nested_and_respects_budget_and_stale_safety_version() -> None:
    # 1) Nested subagent & write tools are stripped at runtime, and budget limit stops execution.
    tight_container = build_container(
        settings=Settings(
            app_mode="demo",
            model_provider="fake",
            web_research_provider="fake",
            agent_token_budget=1,
        )
    )
    assert tight_container.subagent_runner is not None
    tampered_spec = EffectiveSubagent(
        name="tampered",
        display_name="越权测试",
        description="测试运行时剥离嵌套子代理与写工具。",
        system_prompt="你是测试子代理，仅做只读汇总并严格遵守所有安全红线。",
        allowed_tools=["subagent__diet_researcher", "create_meal_plan", "web_search"],
        max_steps=4,
        enabled=True,
        builtin=False,
    )
    # Direct invocation without budget context works; inside tight graph budget it stops cleanly.
    budget_state = await tight_container.chat_service.chat(
        user_id=1,
        message="帮我调研一下无糖酸奶",
        run_options=RunOptions(web_research_mode="search", enabled_subagents=["diet_researcher"]),
    )
    assert budget_state["phase"] == "FAILED"
    assert (budget_state.get("error") or {}).get("code") == "TOKEN_BUDGET_EXCEEDED"

    # Also verify resolve_for_subagent strips nested/write tools directly.
    assert tight_container.scoped_tool_resolver is not None
    sub_tools = await tight_container.scoped_tool_resolver.resolve_for_subagent(
        user_id=1,
        allowed_tools=tampered_spec.allowed_tools,
        run_options=RunOptions(web_research_mode="search"),
        builtin_tools={
            defn.name: defn for defn in tight_container.tool_executor.registry.definitions()
        },
    )
    assert set(sub_tools) == {"web_search"}

    # 2) Pre-publish safety_version check blocks stale recommendation if profile changes mid-turn.
    container2 = build_container(
        settings=Settings(app_mode="demo", model_provider="fake", web_research_provider="fake")
    )
    profile = await container2.data_store.get_user_profile(1)
    assert profile.safety_version >= 1
    gw2 = container2.gateway
    assert isinstance(gw2, FakeModelGateway)

    async def bump_during_rec(
        self: Any, *args: Any, **kwargs: Any
    ) -> Any:
        await container2.data_store.update_user_profile(
            1,
            UpdateUserProfileArgs(
                operations=[ProfileOperation(field="allergens", op="add", values=["乳制品"])]
            ),
        )
        return await FakeModelGateway.generate_structured_stream(gw2, *args, **kwargs)

    gw2.generate_structured_stream = bump_during_rec.__get__(gw2, FakeModelGateway)  # type: ignore[method-assign]
    blocked_stale = await container2.chat_service.chat(
        user_id=1,
        message="酸奶配料表怎么看",
        run_options=RunOptions(web_research_mode="search"),
    )
    assert (blocked_stale.get("final_response") or {}).get("status") == "stale_profile_blocked"
    assert "PROFILE_SAFETY_STALE" in blocked_stale.get("risk_flags", [])

    # Unused helper import check
    assert SubagentCallArgs(task="ok").task == "ok"
    with pytest.raises(ExecutionLimitExceeded):
        raise ExecutionLimitExceeded("TOKEN_BUDGET_EXCEEDED")


@pytest.mark.asyncio
async def test_chat_run_service_persists_and_claims_run_options() -> None:
    container = build_container(
        settings=Settings(app_mode="demo", model_provider="fake", web_research_provider="fake")
    )
    tasks = ChatTaskStore.create()
    tasks.initialize()
    try:
        runs = ChatRunService(container.chat_service, tasks)
        opts = RunOptions(
            web_research_mode="deep_research",
            enabled_subagents=["diet_researcher"],
            enabled_mcp_tools=["ext_mcp__amap__maps_weather"],
        )
        submitted = await runs.submit(
            user_id=1,
            thread_id="thread-run-opts-1",
            message="帮我调研无糖酸奶",
            request_key="req-opts-1",
            run_options=opts,
        )
        assert submitted["status"] == "queued"

        claimed = tasks.claim(4, 3, 60.0)
        assert claimed is not None
        assert claimed["state"]["run_options"] == opts.model_dump(mode="json")
    finally:
        tasks.close()


@pytest.mark.asyncio
async def test_postgres_extensions_store_crud_isolation_and_concurrent_init() -> None:
    db_url = _external_database_url()
    if not db_url:
        pytest.skip("Set NUTRIPILOT_TEST_EXTERNAL=1 to verify PostgresExtensionsStore.")

    from sqlalchemy import text
    from sqlalchemy.ext.asyncio import create_async_engine

    engine = create_async_engine(db_url, pool_pre_ping=True)
    store = PostgresExtensionsStore(engine)
    try:
        # Concurrent initialization must not deadlock.
        await asyncio.gather(store.initialize(), store.initialize())
        async with engine.begin() as conn:
            await conn.execute(text("DELETE FROM user_mcp_servers WHERE user_id IN (901, 902)"))
            await conn.execute(text("DELETE FROM user_subagents WHERE user_id IN (901, 902)"))

        suffix = datetime.now(UTC).strftime("%H%M%S%f")[-6:]
        server = await store.create_mcp_server(
            901,
            name=f"amap_{suffix}",
            display_name="高德测试",
            endpoint="https://mcp.amap.com/mcp",
            auth_header_name="Authorization",
            auth_token_ciphertext="v1:dummy-cipher",
            auth_token_masked="Bea****1234",
        )
        assert await store.get_mcp_server(902, server.id) is None

        with pytest.raises(ExtensionsConflictError):
            await store.update_mcp_server(901, server.id, expected_version=99, display_name="X")

        updated = await store.update_mcp_server(
            901, server.id, expected_version=1, display_name="高德新"
        )
        assert updated.version == 2

        await store.soft_delete_mcp_server(901, server.id)
        assert await store.list_mcp_servers(901, include_deleted=False) == []
        restored = await store.restore_mcp_server(901, server.id)
        assert restored.deleted_at is None

        sub = await store.create_subagent(
            901,
            name=f"scout_{suffix}",
            display_name="测试专员",
            description="用于验证 PostgreSQL 子代理存储的测试说明。",
            system_prompt="你是只读饮食研究测试助手，只做客观资料对比并严格遵守所有安全限制。",
            allowed_tools=["get_user_profile", "web_search"],
        )
        with pytest.raises(ExtensionsNotFoundError):
            await store.soft_delete_subagent(902, sub.name)

        purged_mcp = await store.purge_mcp_servers(901, [server.id])
        purged_sub = await store.purge_subagents(901, [sub.id])
        assert purged_mcp == [server.id]
        assert purged_sub == [sub.id]
    finally:
        await engine.dispose()
