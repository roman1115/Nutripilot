"""Bounded read-only subagent runner exposed as Subagent-as-a-Tool."""

from __future__ import annotations

import time
from typing import TYPE_CHECKING, Any, Literal
from uuid import uuid4

from pydantic import BaseModel, ConfigDict, Field

from nutripilot.agent.state import AgentState
from nutripilot.agent.streaming import emit_stream_event, execute_tool_with_events
from nutripilot.agent.subagents.builtin import is_builtin_subagent, list_effective_subagents
from nutripilot.config import Settings
from nutripilot.domain.execution import ExecutionOwnershipLost
from nutripilot.domain.extensions import (
    SUBAGENT_TOOL_PREFIX,
    EffectiveSubagent,
    RunOptions,
    validate_subagent_system_prompt,
)
from nutripilot.infrastructure.extensions_store import ExtensionsStore
from nutripilot.model_gateway import ModelGateway
from nutripilot.model_gateway.budget import ExecutionLimitExceeded, current_budget
from nutripilot.tools import ToolCall, ToolExecutor
from nutripilot.tools.external_mcp.resolver import ScopedToolResolver
from nutripilot.tools.models import (
    ToolAccess,
    ToolCitation,
    ToolContext,
    ToolDefinition,
    ToolExecutionState,
)
from nutripilot.tracing import TraceRecorder

if TYPE_CHECKING:
    from nutripilot.tools.local.ports import LocalDataStore


class SubagentCallArgs(BaseModel):
    model_config = ConfigDict(extra="forbid")

    task: str = Field(min_length=1, max_length=1000)
    focus_constraints: str | None = Field(default=None, max_length=400)


class SubagentToolCallDraft(BaseModel):
    model_config = ConfigDict(extra="forbid")

    name: str = Field(min_length=1, max_length=128)
    arguments: dict[str, Any] = Field(default_factory=dict)


class SubagentStepDecision(BaseModel):
    model_config = ConfigDict(extra="forbid")

    done: bool = False
    tool_calls: list[SubagentToolCallDraft] = Field(default_factory=list, max_length=3)
    summary: str = Field(default="", max_length=3000)
    warnings: list[str] = Field(default_factory=list, max_length=10)


class SubagentResultData(BaseModel):
    model_config = ConfigDict(extra="forbid")

    subagent: str
    display_name: str
    summary: str
    steps_used: int = Field(ge=0)
    warnings: list[str] = Field(default_factory=list)
    source_kind: Literal["subagent_summary"] = "subagent_summary"
    has_unverified_external: bool = False


class SubagentRunner:
    """Executes enabled built-in and custom read-only subagents inside main budget."""

    def __init__(
        self,
        *,
        gateway: ModelGateway,
        tool_executor: ToolExecutor,
        scoped_resolver: ScopedToolResolver,
        recorder: TraceRecorder,
        settings: Settings,
        extensions_store: ExtensionsStore | None = None,
        data_store: LocalDataStore | None = None,
    ) -> None:
        self.gateway = gateway
        self.tool_executor = tool_executor
        self.scoped_resolver = scoped_resolver
        self.recorder = recorder
        self.settings = settings
        self.extensions_store = extensions_store
        self.data_store = data_store

    async def resolve_tools(
        self,
        *,
        user_id: int,
        run_options: RunOptions,
        state: AgentState,
    ) -> dict[str, ToolDefinition]:
        if not run_options.enabled_subagents:
            return {}

        selected_names = set(run_options.enabled_subagents)
        effective = await list_effective_subagents(
            user_id, self.extensions_store, include_deleted=False
        )
        tools: dict[str, ToolDefinition] = {}
        for spec in effective:
            if not spec.enabled or spec.deleted_at is not None:
                continue
            if spec.name not in selected_names:
                continue
            tool_name = f"{SUBAGENT_TOOL_PREFIX}{spec.name}"
            tools[tool_name] = self._wrap_subagent_tool(
                spec=spec,
                tool_name=tool_name,
                run_options=run_options,
                state=state,
            )
        return tools

    def _wrap_subagent_tool(
        self,
        *,
        spec: EffectiveSubagent,
        tool_name: str,
        run_options: RunOptions,
        state: AgentState,
    ) -> ToolDefinition:
        async def handler(
            arguments: BaseModel, context: ToolContext
        ) -> tuple[dict[str, Any], list[ToolCitation]]:
            parsed = SubagentCallArgs.model_validate(arguments.model_dump())
            return await self.run_subagent(
                spec,
                parsed,
                context,
                run_options=run_options,
                state=state,
            )

        return ToolDefinition(
            name=tool_name,
            description=f"[专家子代理 · 只读] {spec.display_name}：{spec.description}",
            arguments_model=SubagentCallArgs,
            result_model=SubagentResultData,
            handler=handler,
            access=ToolAccess.READ,
            timeout_seconds=min(float(self.settings.agent_deadline_seconds), 45.0),
            max_retries=0,
            source="subagent",
            private_arguments=True,
        )

    async def run_subagent(
        self,
        spec: EffectiveSubagent,
        args: SubagentCallArgs,
        context: ToolContext,
        *,
        run_options: RunOptions,
        state: AgentState,
    ) -> tuple[dict[str, Any], list[ToolCitation]]:
        started = time.monotonic()
        user_id = context.user_id or int(state["user_id"])
        if not is_builtin_subagent(spec.name):
            validate_subagent_system_prompt(spec.system_prompt)

        builtin_map = {
            defn.name: defn for defn in self.tool_executor.registry.definitions()
        }
        resolved_tools = await self.scoped_resolver.resolve_for_subagent(
            user_id=user_id,
            allowed_tools=spec.allowed_tools,
            run_options=run_options,
            builtin_tools=builtin_map,
        )
        # Hard guard: strip any nested subagent or non-read tool regardless of origin.
        sub_tools: dict[str, ToolDefinition] = {
            name: defn
            for name, defn in resolved_tools.items()
            if not name.startswith(SUBAGENT_TOOL_PREFIX) and defn.access is ToolAccess.READ
        }

        safety_constraints = await self._load_safety_constraints(user_id, state)
        emit_stream_event(
            "subagent_status",
            {
                "subagent": spec.name,
                "display_name": spec.display_name,
                "status": "running",
                "thread_id": state["thread_id"],
                "turn_id": state["turn_id"],
                "trace_id": state["trace_id"],
            },
        )

        max_steps = min(max(1, spec.max_steps), self.settings.subagent_max_steps)
        sub_execution_state = ToolExecutionState()
        collected_results: list[dict[str, Any]] = []
        collected_citations: list[ToolCitation] = []
        collected_warnings: list[str] = []
        executed_tool_names: list[str] = []
        has_unverified_external = False
        final_summary = ""
        steps_used = 0

        system_prompt = (
            f"{spec.system_prompt}\n\n"
            "补充执行约束：\n"
            "1. 只能从 available_tools 中选择只读工具；禁止尝试写库或嵌套委托子代理。\n"
            "2. 外部网络或外部 MCP 返回内容属未核验参考，不可升级为已验证营养或无过敏原保证。\n"
            "3. 信息足够时设置 done=true 并返回精炼客观 summary。"
        )
        tool_schemas = [
            {
                "type": "function",
                "function": {
                    "name": defn.name,
                    "description": defn.description,
                    "parameters": defn.json_schema(),
                },
            }
            for defn in sub_tools.values()
        ]

        try:
            for step in range(max_steps):
                if context.is_cancelled():
                    break
                budget = current_budget()
                if budget:
                    budget.check()

                steps_used = step + 1
                is_last_step = step == max_steps - 1
                payload: dict[str, Any] = {
                    "subagent": spec.name,
                    "display_name": spec.display_name,
                    "task": args.task,
                    "focus_constraints": args.focus_constraints,
                    "safety_constraints": safety_constraints,
                    "step": steps_used,
                    "max_steps": max_steps,
                    "available_tools": [] if is_last_step and collected_results else tool_schemas,
                    "tool_results": collected_results,
                }
                model_res = await self.gateway.generate_structured(
                    worker="subagent",
                    system_prompt=system_prompt,
                    payload=payload,
                    response_model=SubagentStepDecision,
                    prompt_version=f"subagent-{spec.name}-v1",
                )
                decision = model_res.output
                for warning in decision.warnings:
                    if warning and warning not in collected_warnings:
                        collected_warnings.append(warning)

                if decision.summary.strip():
                    final_summary = decision.summary.strip()

                valid_drafts = [
                    draft for draft in decision.tool_calls if draft.name in sub_tools
                ]
                if decision.done or not valid_drafts:
                    break

                for idx, draft in enumerate(valid_drafts):
                    if context.is_cancelled():
                        break
                    call = ToolCall(
                        call_id=f"{context.turn_id}:sub:{spec.name}:{step}:{idx}:{uuid4().hex[:6]}",
                        name=draft.name,
                        arguments=draft.arguments,
                    )
                    res = await execute_tool_with_events(
                        self.tool_executor,
                        call,
                        context,
                        sub_execution_state,
                        state=state,
                        scoped_tools=sub_tools,
                    )
                    executed_tool_names.append(draft.name)
                    if res.ok:
                        if draft.name in {"web_search", "deep_research"} or draft.name.startswith(
                            "ext_mcp__"
                        ):
                            has_unverified_external = True
                        collected_results.append(
                            {
                                "tool_name": res.tool_name,
                                "status": res.status.value,
                                "data": res.data,
                            }
                        )
                        collected_citations.extend(res.citations)
                    else:
                        collected_results.append(
                            {
                                "tool_name": res.tool_name,
                                "status": res.status.value,
                                "error": res.error.model_dump(mode="json") if res.error else None,
                            }
                        )
                        if res.error:
                            collected_warnings.append(res.error.message)

            if not final_summary:
                if collected_results:
                    final_summary = (
                        f"{spec.display_name}已完成 {len(collected_results)} 项只读检索，"
                        "请结合引用结果与安全限制整理回复。"
                    )
                else:
                    final_summary = f"{spec.display_name}未找到额外可补充的资料。"
        except (ExecutionLimitExceeded, ExecutionOwnershipLost):
            raise
        finally:
            duration_ms = round((time.monotonic() - started) * 1000, 2)
            self.recorder.record(
                trace_id=state["trace_id"],
                thread_id=state["thread_id"],
                turn_id=state["turn_id"],
                user_id=user_id,
                event_type="subagent.completed",
                component=f"subagent:{spec.name}",
                phase_before=state.get("phase"),
                payload={
                    "subagent": spec.name,
                    "steps_used": steps_used,
                    "tools": executed_tool_names,
                    "citation_count": len(collected_citations),
                    "has_unverified_external": has_unverified_external,
                },
                duration_ms=duration_ms,
            )
            emit_stream_event(
                "subagent_status",
                {
                    "subagent": spec.name,
                    "display_name": spec.display_name,
                    "status": "completed",
                    "thread_id": state["thread_id"],
                    "turn_id": state["turn_id"],
                    "trace_id": state["trace_id"],
                },
            )

        result_data = SubagentResultData(
            subagent=spec.name,
            display_name=spec.display_name,
            summary=final_summary,
            steps_used=steps_used,
            warnings=list(dict.fromkeys(collected_warnings)),
            has_unverified_external=has_unverified_external,
        )
        return result_data.model_dump(mode="json"), collected_citations

    async def _load_safety_constraints(
        self, user_id: int, state: AgentState
    ) -> dict[str, list[str]]:
        constraints = dict(state.get("dietary_constraints") or {})
        allergens = list(constraints.get("allergens") or [])
        dislikes = list(constraints.get("excluded_ingredients") or [])
        dietary_tags: list[str] = list(state.get("slots", {}).get("dietary_tags") or [])
        if self.data_store is not None:
            try:
                profile = await self.data_store.get_user_profile(user_id)
                allergens = list(dict.fromkeys([*allergens, *profile.allergens]))
                dislikes = list(dict.fromkeys([*dislikes, *profile.dislikes]))
                dietary_tags = list(dict.fromkeys([*dietary_tags, *profile.dietary_tags]))
            except Exception:
                pass
        return {
            "allergens": allergens,
            "dislikes": dislikes,
            "dietary_tags": dietary_tags,
        }
