"""Pluggable web research provider protocol and factory."""

from __future__ import annotations

from typing import TYPE_CHECKING, Literal, Protocol

from nutripilot.domain.extensions import WebResearchBatch

if TYPE_CHECKING:
    from nutripilot.config import Settings


class WebResearchProvider(Protocol):
    """Protocol for pluggable read-only web search and deep research backends."""

    provider_id: str

    async def search(
        self,
        query: str,
        *,
        max_results: int = 5,
        timeout_seconds: float = 15.0,
    ) -> WebResearchBatch: ...

    async def research(
        self,
        query: str,
        *,
        depth: Literal["standard", "deep"] = "standard",
        sub_queries: list[str] | None = None,
        max_results: int = 6,
        timeout_seconds: float = 15.0,
    ) -> WebResearchBatch: ...


def build_web_research_provider(settings: Settings) -> WebResearchProvider | None:
    """Instantiate the configured web research provider, or None when disabled."""

    if settings.web_research_provider == "off":
        return None
    if settings.web_research_provider == "fake":
        from nutripilot.tools.web_research.fake import FakeWebResearchProvider

        return FakeWebResearchProvider(max_snippet_chars=settings.web_research_max_snippet_chars)
    if settings.web_research_provider == "tavily":
        from nutripilot.tools.web_research.tavily import TavilyWebResearchProvider

        if not settings.tavily_api_key:
            raise ValueError("TAVILY_API_KEY is required when WEB_RESEARCH_PROVIDER=tavily")
        return TavilyWebResearchProvider(
            api_key=settings.tavily_api_key,
            max_snippet_chars=settings.web_research_max_snippet_chars,
        )
    raise ValueError(f"Unsupported web research provider: {settings.web_research_provider}")
