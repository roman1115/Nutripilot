"""Deterministic offline web research provider for tests, CI, and demo mode."""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Literal

from nutripilot.domain.extensions import (
    WebResearchBatch,
    WebResearchHit,
    sanitise_untrusted_text,
)
from nutripilot.tools.errors import ToolRuntimeError


class FakeWebResearchProvider:
    """Offline fixture provider simulating web_search and deep_research."""

    provider_id = "fake"

    def __init__(self, *, max_snippet_chars: int = 800) -> None:
        self._max_snippet_chars = max_snippet_chars

    async def search(
        self,
        query: str,
        *,
        max_results: int = 5,
        timeout_seconds: float = 15.0,
    ) -> WebResearchBatch:
        del timeout_seconds
        if "__timeout__" in query:
            raise ToolRuntimeError("WEB_RESEARCH_TIMEOUT", "Simulated timeout.", retryable=True)
        hits = self._fixture_hits(query, deep=False)[:max_results]
        return WebResearchBatch(
            provider=self.provider_id,
            mode="search",
            query=query,
            summary_note="离线模拟未核验网络检索结果，仅供测试链路验证。",
            hits=hits,
            retrieved_at=datetime.now(UTC),
        )

    async def research(
        self,
        query: str,
        *,
        depth: Literal["standard", "deep"] = "standard",
        sub_queries: list[str] | None = None,
        max_results: int = 6,
        timeout_seconds: float = 15.0,
    ) -> WebResearchBatch:
        del depth, sub_queries, timeout_seconds
        if "__timeout__" in query:
            raise ToolRuntimeError("WEB_RESEARCH_TIMEOUT", "Simulated timeout.", retryable=True)
        hits = self._fixture_hits(query, deep=True)[:max_results]
        return WebResearchBatch(
            provider=self.provider_id,
            mode="deep_research",
            query=query,
            summary_note="离线模拟多源未核验深度研究结果，仅供测试链路验证。",
            hits=hits,
            retrieved_at=datetime.now(UTC),
        )

    def _fixture_hits(self, query: str, *, deep: bool) -> list[WebResearchHit]:
        if "__empty__" in query:
            return []
        lowered = query.casefold()
        if "酸奶" in query or "yogurt" in lowered:
            raw_hits = [
                (
                    "无糖酸奶与希腊酸奶配料表选购参考",
                    "https://example.org/nutrition/yogurt-labels",
                    "选择无额外添加蔗糖、果葡糖浆的纯发酵乳；希腊酸奶通常经乳清过滤，蛋白密度更高但需留意实际脂肪含量。",
                ),
                (
                    "乳制品配料与常见过敏原标示说明",
                    "https://example.org/food-safety/dairy-allergens",
                    "乳制品属于常见过敏原，部分风味酸奶可能含坚果碎或麦芽提取物，购买前需逐项核对包装配料表。",
                ),
            ]
        elif "空气炸锅" in query or "鸡胸" in query:
            raw_hits = [
                (
                    "空气炸锅低油烤鸡胸肉控水技巧整理",
                    "https://example.org/cooking/airfryer-chicken",
                    "提前盐水或酸奶腌制、表面薄刷油并分批不叠放有助于保留肉汁；实际食用前仍需用温度计确认中心熟透。",
                ),
            ]
        else:
            raw_hits = [
                (
                    f"{query[:40]} · 公开饮食资料参考",
                    "https://example.org/diet/reference",
                    f"关于「{query[:60]}」的公开参考摘要，内容未经权威营养数据库逐项核验，实际配料与份量以实物或标签为准。",
                ),
            ]
        if deep and len(raw_hits) == 1:
            raw_hits.append(
                (
                    f"{query[:40]} · 延伸对比与食用提醒",
                    "https://example.org/diet/deep-notes",
                    "多源对比提示：不同品牌或地方做法的用油、用盐及过敏原风险差异较大，不可直接套用单一经验值。",
                )
            )
        return [
            WebResearchHit(
                title=sanitise_untrusted_text(title, max_chars=240),
                url=url,
                domain="example.org",
                excerpt=sanitise_untrusted_text(excerpt, max_chars=self._max_snippet_chars),
                source_kind="web_unverified",
            )
            for title, url, excerpt in raw_hits
        ]
