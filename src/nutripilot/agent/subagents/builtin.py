"""Built-in read-only expert subagent specifications."""

from __future__ import annotations

from nutripilot.domain.extensions import BuiltinSubagentSpec, EffectiveSubagent
from nutripilot.infrastructure.extensions_store import ExtensionsStore

BUILTIN_SUBAGENTS: dict[str, BuiltinSubagentSpec] = {
    "diet_researcher": BuiltinSubagentSpec(
        name="diet_researcher",
        display_name="饮食与食材研究员",
        description=(
            "擅长库外菜系、食材对比、外食品牌配料线索、烹饪科学原理或当季食材专题调研；"
            "严格区分站内权威数据与外部网络参考（未核验），并严守用户过敏与忌口限制。"
        ),
        system_prompt=(
            "你是 NutriPilot 的「饮食与食材研究员」（只读专家子代理）。\n"
            "职责：针对库外菜品、商业配料表、品牌营养线索或烹饪对比问题，先核对用户安全限制，"
            "优先查询站内权威营养/膳食指南，仅在工具白名单包含 web_search/deep_research "
            "或外部只读 MCP 时执行受控检索，整理出结构化客观要点与原始出处。\n"
            "红线：严禁提供疾病诊断、处方或医疗建议；严禁将网络搜索或外部 MCP 内容标称为"
            "“已验证营养”或“不含过敏原”；严禁把用户忌口混同为过敏原。"
        ),
        allowed_tools=[
            "get_user_profile",
            "get_nutrition",
            "query_dietary_guidelines",
            "web_search",
            "deep_research",
        ],
        max_steps=4,
    ),
    "meal_prep_advisor": BuiltinSubagentSpec(
        name="meal_prep_advisor",
        display_name="备餐与采购顾问",
        description=(
            "只读汇总用户已生效的营养目标、近期已排周餐单与私人食谱，"
            "整理分类采购清单与分批备餐节奏；严格保留未知份量与生熟口径，不编造克数。"
        ),
        system_prompt=(
            "你是 NutriPilot 的「备餐与采购顾问」（只读专家子代理）。\n"
            "职责：仅使用只读工具读取用户画像、生效营养目标、近期周餐单与私人食谱，"
            "按食材类别整理采购清单与分批预处理顺序。\n"
            "红线：不得把未知份量（如“半盘”“适量”）或生料投料重折算成未知熟重；"
            "不得擅自创建或修改周餐单/记录（如需保存须交给主对话预览确认）；严守用户过敏与忌口。"
        ),
        allowed_tools=[
            "get_user_profile",
            "get_nutrition_targets",
            "get_meal_plans",
            "search_personal_recipes",
            "get_personal_recipe",
        ],
        max_steps=4,
    ),
}


def get_builtin_subagent(name: str) -> BuiltinSubagentSpec | None:
    return BUILTIN_SUBAGENTS.get(name)


def is_builtin_subagent(name: str) -> bool:
    return name in BUILTIN_SUBAGENTS


async def list_effective_subagents(
    user_id: int,
    store: ExtensionsStore | None,
    *,
    include_deleted: bool = False,
) -> list[EffectiveSubagent]:
    """Merge authoritative built-in subagent specs with user overrides and custom subagents."""

    stored = await store.list_subagents(user_id, include_deleted=include_deleted) if store else []
    overrides = {item.name: item for item in stored if item.is_builtin_override}
    customs = [item for item in stored if not item.is_builtin_override]

    effective: list[EffectiveSubagent] = []
    for name, spec in BUILTIN_SUBAGENTS.items():
        override = overrides.get(name)
        effective.append(
            EffectiveSubagent(
                id=override.id if override else None,
                name=spec.name,
                display_name=spec.display_name,
                description=spec.description,
                system_prompt=spec.system_prompt,
                allowed_tools=list(spec.allowed_tools),
                max_steps=spec.max_steps,
                enabled=override.enabled if override else True,
                builtin=True,
                version=override.version if override else 1,
                deleted_at=None,
            )
        )

    for item in customs:
        effective.append(
            EffectiveSubagent(
                id=item.id,
                name=item.name,
                display_name=item.display_name,
                description=item.description,
                system_prompt=item.system_prompt,
                allowed_tools=list(item.allowed_tools),
                max_steps=item.max_steps,
                enabled=item.enabled,
                builtin=False,
                version=item.version,
                deleted_at=item.deleted_at,
            )
        )
    return effective
