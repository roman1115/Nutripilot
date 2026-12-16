"""Final grounding and medical-boundary check."""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

from nutripilot.agent.answers import answer_candidate_ids, apply_approved_answer, guard_answer_facts
from nutripilot.agent.grounding import ground_recommendation_facts
from nutripilot.agent.personal_meals import dish_search_slots
from nutripilot.agent.state import AgentState
from nutripilot.domain.enums import Intent, Phase
from nutripilot.domain.models import FinalResponse
from nutripilot.safety import OutputGuard, merge_dietary_terms
from nutripilot.tracing import TraceRecorder

if TYPE_CHECKING:
    from nutripilot.tools.local.ports import LocalDataStore


class OutputGuardNode:
    def __init__(
        self,
        guard: OutputGuard,
        recorder: TraceRecorder,
        data_store: LocalDataStore | None = None,
    ) -> None:
        self.guard = guard
        self.recorder = recorder
        self.data_store = data_store

    async def run(self, state: AgentState) -> dict[str, Any]:
        frozen_safety = state.get("frozen_safety_version")
        intent = state.get("intent")
        if (
            self.data_store is not None
            and frozen_safety is not None
            and intent
            not in {
                Intent.CONVERSATION.value,
                Intent.PROFILE_UPDATE.value,
                Intent.OTHER.value,
                Intent.HEALTH_RISK.value,
            }
        ):
            latest_profile = await self.data_store.get_user_profile(state["user_id"])
            if latest_profile.safety_version != frozen_safety:
                self.recorder.record(
                    trace_id=state["trace_id"],
                    thread_id=state["thread_id"],
                    turn_id=state["turn_id"],
                    user_id=state["user_id"],
                    event_type="safety.profile_stale_blocked",
                    component="OutputGuard",
                    phase_before=state.get("phase"),
                    phase_after=Phase.COMPLETED.value,
                    payload={
                        "frozen_safety_version": frozen_safety,
                        "current_safety_version": latest_profile.safety_version,
                    },
                )
                stale_response = FinalResponse(
                    status="stale_profile_blocked",
                    message=(
                        "你在本次生成期间更新了过敏原、忌口或饮食限制。"
                        "为确保安全，已拦截本次按旧条件生成的推荐，请重新提问以按最新设置生成。"
                    ),
                    warnings=["安全偏好（过敏原/饮食限制/忌口）刚刚更新，当前结果已拦截。"],
                )
                return {
                    "phase": Phase.COMPLETED.value,
                    "risk_flags": list(
                        dict.fromkeys([*state.get("risk_flags", []), "PROFILE_SAFETY_STALE"])
                    ),
                    "final_response": stale_response.model_dump(mode="json"),
                }
        raw = state.get("final_response") or {
            "status": "degraded",
            "message": "系统未生成有效回复。",
        }
        response = FinalResponse.model_validate(raw)
        personal = (
            response.diet_context and response.diet_context.state == "personal_recommendation"
        )
        if not personal and state.get("intent") in {
            Intent.MEAL_RECOMMENDATION.value, Intent.MEAL_ADJUSTMENT.value,
            Intent.MEAL_PLAN.value,
        }:
            response = ground_recommendation_facts(
                response, state.get("tool_results", []), state.get("slots", {}),
                user_message=state.get("user_message", ""), require_meal_evidence=True,
                auto_select=False,
            )
            response.warnings = list(dict.fromkeys([
                *response.warnings, *(state.get("plan_quality") or {}).get("warnings", []),
            ]))
        guard_state: AgentState = (
            {**state, "slots": dish_search_slots(state)} if personal else state
        )
        guarded, flags, forbidden_meal_ids = guard_answer_facts(response, guard_state, self.guard)
        if personal:
            allowed = answer_candidate_ids(state) - forbidden_meal_ids
            guarded.personal_meal_options = [
                option for option in guarded.personal_meal_options
                if guarded.status != "blocked"
                and all(item.meal_id is None or item.meal_id in allowed for item in option.items)
            ]
        # Prose is reusable only while its checked facts survive the final safety filter.
        prose_applied = False
        if guarded.status != "blocked":
            approved = apply_approved_answer(guarded, state.get("approved_answer"))
            prose_applied = approved is not guarded
            guarded = approved
            has_unverified_sources = any(
                c.source_type == "personal_recipe"
                or c.trust_level in {"web_unverified", "external_mcp_unverified"}
                for c in guarded.citations
            ) or any(
                (
                    result.get("tool_name") in {"get_personal_recipe", "search_personal_recipes"}
                    or result.get("tool_name") in {"web_search", "deep_research"}
                    or str(result.get("tool_name", "")).startswith(("ext_mcp__", "subagent__"))
                )
                and result.get("status") == "success"
                for result in state.get("tool_results", [])
            )
            guarded, prose_flags = self.guard.validate(
                guarded, allowed_meal_ids={item.meal_id for item in guarded.recommendations},
                forbidden_meal_ids=forbidden_meal_ids,
                dietary_exclusions=merge_dietary_terms(
                    state.get("dietary_constraints", {}).get("allergens"),
                    state.get("dietary_constraints", {}).get("excluded_ingredients"),
                ) if prose_applied else [],
                forbid_allergen_free_claim=has_unverified_sources,
            )
            flags = list(dict.fromkeys([*flags, *prose_flags]))
        phase = Phase.BLOCKED if guarded.status == "blocked" else Phase.COMPLETED
        self.recorder.record(
            trace_id=state["trace_id"],
            thread_id=state["thread_id"],
            turn_id=state["turn_id"],
            user_id=state["user_id"],
            event_type="safety.output_checked",
            component="OutputGuard",
            phase_before=state.get("phase"),
            phase_after=phase.value,
            payload={
                "flags": flags, "removed_meal_ids": sorted(forbidden_meal_ids),
                "approved_prose_applied": prose_applied and guarded.status != "blocked",
            },
        )
        return {
            "phase": phase.value,
            "risk_flags": list(dict.fromkeys([*state.get("risk_flags", []), *flags])),
            "final_response": guarded.model_dump(mode="json"),
        }
