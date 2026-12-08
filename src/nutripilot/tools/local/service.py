from __future__ import annotations

from typing import TYPE_CHECKING

from pydantic import BaseModel

from nutripilot.domain.user_memory import ManageUserMemoryArgs, UserMemory
from nutripilot.tools.errors import ToolRuntimeError
from nutripilot.tools.local.models import (
    CreateMealPlanArgs,
    FeedbackHistory,
    FeedbackRecord,
    GetUserFeedbackArgs,
    GetUserProfileArgs,
    GetWeatherContextArgs,
    MealPlan,
    RecordFeedbackArgs,
    UpdateUserProfileArgs,
    UserProfile,
    WeatherContext,
)
from nutripilot.tools.local.ports import LocalDataStore, WeatherProvider
from nutripilot.tools.models import ToolAccess, ToolContext, ToolDefinition
from nutripilot.tools.registry import ToolRegistry

if TYPE_CHECKING:
    from nutripilot.application.diet_management import DietManagement


def build_local_tool_definitions(
    store: LocalDataStore,
    weather_provider: WeatherProvider,
    diet: DietManagement | None = None,
) -> list[ToolDefinition]:
    async def get_user_profile(_arguments: BaseModel, context: ToolContext) -> UserProfile:
        from nutripilot.application.diet_compatibility import DietCompatibility

        owner = _require_user(context)
        profile = await store.get_user_profile(owner)
        return await DietCompatibility(diet).profile(owner, profile) if diet else profile

    async def get_weather_context(arguments: BaseModel, _context: ToolContext) -> WeatherContext:
        request = GetWeatherContextArgs.model_validate(arguments)
        return await weather_provider.get_weather(request.location)

    async def get_user_feedback(_arguments: BaseModel, context: ToolContext) -> FeedbackHistory:
        records = await store.list_feedback(_require_user(context))
        excluded_meal_ids = sorted(
            {
                record.meal_id
                for record in records
                if record.revoked_at is None
                and (
                    record.feedback_type in {"dislike", "replace"}
                    or (record.feedback_type == "rating" and (record.rating or 0) <= 2)
                )
            }
        )
        return FeedbackHistory(records=records, excluded_meal_ids=excluded_meal_ids)

    async def create_meal_plan(arguments: BaseModel, context: ToolContext) -> MealPlan:
        if diet is not None:
            raise ToolRuntimeError(
                "DIET_PREVIEW_REQUIRED", "请重新生成餐单预览后确认，旧批准不能直接写入。"
            )
        request = CreateMealPlanArgs.model_validate(arguments)
        return await store.create_meal_plan(
            _require_user(context), request, _require_idempotency(context)
        )

    async def record_feedback(arguments: BaseModel, context: ToolContext) -> FeedbackRecord:
        request = RecordFeedbackArgs.model_validate(arguments)
        return await store.record_feedback(
            _require_user(context), request, _require_idempotency(context)
        )

    async def update_user_profile(arguments: BaseModel, context: ToolContext) -> UserProfile:
        from nutripilot.application.diet_compatibility import GOAL_FIELDS

        request = UpdateUserProfileArgs.model_validate(arguments)
        if diet is not None and GOAL_FIELDS & request.model_fields_set:
            raise ToolRuntimeError(
                "TARGET_PREVIEW_REQUIRED", "营养目标需要独立预览，请使用目标设置入口。"
            )
        if not request.model_fields_set - {"expected_version"}:
            raise ToolRuntimeError(
                "EMPTY_PROFILE_UPDATE", "At least one profile field must be provided."
            )
        return await store.update_user_profile(
            _require_user(context),
            request,
            source_kind="chat_confirmed",
            source_thread_id=context.thread_id,
            source_message_id=f"{context.turn_id}:user" if context.turn_id else None,
        )

    async def manage_user_memory(arguments: BaseModel, context: ToolContext) -> UserMemory:
        owner = _require_user(context)
        _require_idempotency(context)
        request = ManageUserMemoryArgs.model_validate(arguments)
        source_message_id = f"{context.turn_id}:user" if context.turn_id else None
        if request.action == "create":
            assert request.category is not None and request.content is not None
            return await store.create_user_memory(
                owner,
                category=request.category,
                content=request.content,
                source_kind="chat_confirmed",
                source_thread_id=context.thread_id,
                source_message_id=source_message_id,
            )
        assert request.memory_id is not None
        if request.action == "supersede":
            assert request.category is not None and request.content is not None
            return await store.create_user_memory(
                owner,
                category=request.category,
                content=request.content,
                source_kind="chat_confirmed",
                source_thread_id=context.thread_id,
                source_message_id=source_message_id,
                supersedes_id=request.memory_id,
            )
        if request.action == "update":
            return await store.update_user_memory(
                owner,
                request.memory_id,
                category=request.category,
                content=request.content,
                expected_version=request.expected_version,
            )
        return await store.delete_user_memory(
            owner,
            request.memory_id,
            expected_version=request.expected_version,
        )

    return [
        ToolDefinition(
            name="get_user_profile",
            description="Read the verified user's preferences, dislikes, allergens and goals.",
            arguments_model=GetUserProfileArgs,
            result_model=UserProfile,
            handler=get_user_profile,
            access=ToolAccess.READ,
            required_permission="profile:read",
        ),
        ToolDefinition(
            name="get_weather_context",
            description="Get normalised weather context for meal recommendations.",
            arguments_model=GetWeatherContextArgs,
            result_model=WeatherContext,
            handler=get_weather_context,
            access=ToolAccess.READ,
            timeout_seconds=3.0,
            max_retries=1,
        ),
        ToolDefinition(
            name="get_user_feedback",
            description=(
                "Read explicit meal feedback. Disliked, replaced, or low-rated meals must be "
                "excluded from subsequent retrieval."
            ),
            arguments_model=GetUserFeedbackArgs,
            result_model=FeedbackHistory,
            handler=get_user_feedback,
            access=ToolAccess.READ,
            required_permission="profile:read",
        ),
        ToolDefinition(
            name="create_meal_plan",
            description="Create a persistent meal plan after explicit user confirmation.",
            arguments_model=CreateMealPlanArgs,
            result_model=MealPlan,
            handler=create_meal_plan,
            access=ToolAccess.WRITE,
            required_permission="meal_plan:write",
            requires_confirmation=True,
        ),
        ToolDefinition(
            name="record_feedback",
            description="Persist explicit feedback about a meal recommendation.",
            arguments_model=RecordFeedbackArgs,
            result_model=FeedbackRecord,
            handler=record_feedback,
            access=ToolAccess.WRITE,
            required_permission="feedback:write",
            requires_confirmation=False,
        ),
        ToolDefinition(
            name="update_user_profile",
            description=(
                "Update persistent preferences, dislikes, allergens or health goals. "
                "Prefer incremental operations (add/remove/clear/set) over full list replacement."
            ),
            arguments_model=UpdateUserProfileArgs,
            result_model=UserProfile,
            handler=update_user_profile,
            access=ToolAccess.WRITE,
            required_permission="profile:write",
            requires_confirmation=True,
        ),
        ToolDefinition(
            name="manage_user_memory",
            description=(
                "Create, update, supersede, or delete a controlled long-term user memory "
                "(cooking_habit, kitchen_equipment, household, routine, taste_note) "
                "after user confirmation. Never store allergens, medical conditions, "
                "or calorie targets."
            ),
            arguments_model=ManageUserMemoryArgs,
            result_model=UserMemory,
            handler=manage_user_memory,
            access=ToolAccess.WRITE,
            required_permission="memory:write",
            requires_confirmation=True,
        ),
    ]


def register_local_tools(
    registry: ToolRegistry,
    store: LocalDataStore,
    weather_provider: WeatherProvider,
    *,
    replace: bool = False,
    diet: DietManagement | None = None,
) -> ToolRegistry:
    registry.register_many(
        build_local_tool_definitions(store, weather_provider, diet), replace=replace
    )
    return registry


def _require_user(context: ToolContext) -> int:
    if context.user_id is None:
        raise ToolRuntimeError("USER_ID_REQUIRED", "A verified user is required.")
    return context.user_id


def _require_idempotency(context: ToolContext) -> str:
    if not context.idempotency_key:
        raise ToolRuntimeError("IDEMPOTENCY_KEY_REQUIRED", "An idempotency key is required.")
    return context.idempotency_key
