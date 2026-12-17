"""Public API request and response models."""

from __future__ import annotations

from typing import Any

from pydantic import BaseModel, Field, model_validator

from nutripilot.agent.planning import candidate_meals_from_results
from nutripilot.agent.state import AgentState
from nutripilot.domain.extensions import RunOptions
from nutripilot.domain.models import FinalResponse
from nutripilot.evaluation.models import EvalCase, EvalReport
from nutripilot.tools.local.models import ProfileOperation, UpdateUserProfileArgs


class ChatRequest(BaseModel):
    message: str = Field(min_length=1, max_length=4_000)
    user_id: int = Field(default=1, gt=0)
    thread_id: str | None = None
    request_id: str | None = Field(default=None, min_length=1, max_length=100)
    run_options: RunOptions | None = None


class RunRequest(BaseModel):
    message: str = Field(min_length=1, max_length=4_000, pattern=r"\S")
    request_id: str = Field(min_length=1, max_length=100)
    run_options: RunOptions | None = None


class RunConfirmationRequest(BaseModel):
    approved: bool
    confirmation_id: str = Field(min_length=1, max_length=200)
    request_id: str = Field(min_length=1, max_length=100)
    preview_version: int | None = Field(default=None, ge=1)
    content_hash: str | None = Field(default=None, pattern=r"^[a-f0-9]{64}$")


class ConfirmationRequest(BaseModel):
    user_id: int = Field(default=1, gt=0)
    approved: bool
    confirmation_id: str | None = None
    idempotency_key: str | None = None
    preview_version: int | None = Field(default=None, ge=1)
    content_hash: str | None = Field(default=None, pattern=r"^[a-f0-9]{64}$")


class PendingAction(BaseModel):
    id: str
    title: str
    description: str
    operation: str
    payload: dict[str, Any] = Field(default_factory=dict)
    idempotency_key: str
    meal_preview: list[dict[str, Any]] = Field(default_factory=list)


class ChatResponse(BaseModel):
    run: dict[str, Any] | None = None
    thread_id: str
    turn_id: str
    trace_id: str
    phase: str
    intent: str | None = None
    slots: dict[str, Any] = Field(default_factory=dict)
    missing_slots: list[str] = Field(default_factory=list)
    requires_confirmation: bool = False
    pending_action: PendingAction | None = None
    final_response: FinalResponse | None = None
    plan_quality: dict[str, Any] | None = None

    @classmethod
    def from_state(cls, state: AgentState) -> ChatResponse:
        raw = state.get("final_response")
        pending_calls = state.get("pending_tool_calls", [])
        pending_action = None
        diet_ref = state.get("pending_diet_preview_ref")
        if state.get("requires_confirmation") and diet_ref:
            from nutripilot.agent.nodes.diet import confirmation_id

            pending_action = PendingAction(
                id=confirmation_id(diet_ref),
                title="确认饮食变更",
                description="请核对当前预览，确认后才保存正式数据。",
                operation="diet_preview",
                idempotency_key=confirmation_id(diet_ref),
                payload={
                    "preview_id": diet_ref["id"],
                    "preview_version": diet_ref["version"],
                    "content_hash": diet_ref["hash"],
                },
            )
        if state.get("requires_confirmation") and pending_calls:
            call = pending_calls[0]
            call_id = str(call.get("call_id", ""))
            operation = str(call.get("name", "write_operation"))
            arguments = dict(call.get("arguments") or {})
            meals = {
                meal.get("meal_id") or meal.get("id"): meal
                for meal in candidate_meals_from_results(state.get("tool_results", []))
            }
            preview = []
            if operation == "create_meal_plan":
                for item in arguments.get("items", []):
                    meal = meals.get(item.get("meal_id"), {})
                    nutrition = meal.get("nutrition") or {}
                    preview.append(
                        {
                            **item,
                            "meal_name": meal.get("name", f"餐食 {item.get('meal_id')}"),
                            "calories": nutrition.get("calories_kcal"),
                            "protein_g": nutrition.get("protein_g"),
                            "nutrition": nutrition,
                            "recipe_id": meal.get("recipe_id"),
                            "meal_role": meal.get("meal_role"),
                        }
                    )
            if operation == "create_meal_plan":
                title = "确认菜品安排"
                description = (
                    "请核对日期、餐次与菜品，确认后保存。营养为整道菜估算，不代表个人摄入。"
                )
            elif operation == "update_user_profile":
                title = "确认更新饮食偏好"
                description = "请核对即将新增、移除或清空的偏好字段，确认后才保存到个人档案。"
            elif operation == "manage_user_memory":
                title = "确认长期记忆变更"
                description = "请核对要记录或更新的长期偏好习惯，确认后才保存到长期记忆。"
            else:
                title = "确认数据写入"
                description = "请核对以下内容，确认后保存。"
            pending_action = PendingAction(
                id=call_id,
                title=title,
                description=description,
                operation=operation,
                payload=arguments,
                idempotency_key=call_id,
                meal_preview=preview,
            )
        return cls(
            thread_id=state["thread_id"],
            turn_id=state["turn_id"],
            trace_id=state["trace_id"],
            phase=state["phase"],
            intent=state.get("intent"),
            slots=state.get("slots", {}),
            missing_slots=state.get("missing_slots", []),
            requires_confirmation=state.get("requires_confirmation", False),
            pending_action=pending_action,
            final_response=FinalResponse.model_validate(raw) if raw else None,
            plan_quality=state.get("plan_quality"),
        )


class EvaluationRequest(BaseModel):
    dataset_version: str | None = None
    prompt_version: str | None = None
    cases: list[EvalCase] | None = Field(default=None, max_length=200)


class EvaluationResponse(BaseModel):
    report: EvalReport


class ProfileUpdateRequest(BaseModel):
    display_name: str | None = None
    goals: list[str] = Field(default_factory=list)
    tastes: list[str] = Field(default_factory=list)
    cuisines: list[str] = Field(default_factory=list)
    avoidances: list[str] = Field(default_factory=list)
    allergens: list[str] = Field(default_factory=list)
    dietary_restrictions: list[str] = Field(default_factory=list)
    daily_calorie_target: float | None = Field(default=None, gt=0)
    daily_protein_target_g: float | None = Field(default=None, ge=0, le=1_000)
    location: str | None = None
    operations: list[ProfileOperation] | None = Field(default=None, min_length=1, max_length=20)
    expected_version: int | None = Field(default=None, ge=1)

    def to_domain(self) -> UpdateUserProfileArgs:
        mapping = {
            "tastes": "preferences",
            "avoidances": "dislikes",
            "goals": "health_goals",
            "dietary_restrictions": "dietary_tags",
        }
        return UpdateUserProfileArgs.model_validate(
            {
                mapping.get(field, field): value
                for field, value in self.model_dump(exclude_unset=True).items()
            }
        )


class ThreadMemoryForgetRequest(BaseModel):
    turn_ids: list[str] = Field(default_factory=list, max_length=50)
    message_ids: list[str] = Field(default_factory=list, max_length=100)
    reset_summary: bool = False
    reason: str | None = Field(default=None, max_length=200)

    @model_validator(mode="after")
    def require_target(self) -> ThreadMemoryForgetRequest:
        if not self.turn_ids and not self.message_ids and not self.reset_summary:
            raise ValueError("请至少指定要遗忘的轮次、消息，或选择重置摘要。")
        return self


class ThreadMemoryPurgeTurnsRequest(BaseModel):
    turn_ids: list[str] = Field(min_length=1, max_length=50)
    reason: str | None = Field(default=None, max_length=200)

