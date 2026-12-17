"""Consistent export snapshots and owner-scoped, content-free purge tombstones."""

from datetime import date
from typing import Literal

from pydantic import AwareDatetime, Field

from nutripilot.domain.diet import DietModel
from nutripilot.domain.diet_records import (
    DietLog,
    DietPlan,
    NutritionTarget,
    PersonalFood,
    PlannedMeal,
)
from nutripilot.domain.personal_recipes import PersonalRecipe


class DietExportSnapshot(DietModel):
    user_id: int
    diet_epoch: int
    start_date: date
    end_date: date
    logs: list[DietLog]
    plans: list[DietPlan]
    planned_meals: list[PlannedMeal]
    targets: list[NutritionTarget]
    personal_foods: list[PersonalFood]
    personal_recipes: list[PersonalRecipe] = Field(default_factory=list)


class PurgeTombstone(DietModel):
    user_id: int
    entity_type: Literal[
        "log",
        "draft",
        "preview",
        "plan",
        "planned_meal",
        "personal_food",
        "personal_recipe",
        "user_memory",
        "custom_mcp_server",
        "custom_subagent",
        "target",
    ]
    entity_id: str
    version: int
    purged_at: AwareDatetime
