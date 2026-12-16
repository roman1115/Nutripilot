"""ToolDefinition builders for web_search and deep_research."""

from __future__ import annotations

from pydantic import BaseModel

from nutripilot.domain.extensions import (
    DeepResearchArgs,
    WebResearchBatch,
    WebSearchArgs,
)
from nutripilot.tools.models import ToolAccess, ToolCitation, ToolContext, ToolDefinition
from nutripilot.tools.web_research.provider import WebResearchProvider


def _batch_citations(batch: WebResearchBatch) -> list[ToolCitation]:
    retrieved = batch.retrieved_at.isoformat()
    citations: list[ToolCitation] = []
    for idx, hit in enumerate(batch.hits, start=1):
        citations.append(
            ToolCitation(
                source_id=f"web:{batch.provider}:{idx}:{hit.domain}",
                title=hit.title,
                uri=hit.url,
                excerpt=hit.excerpt[:400],
                metadata={
                    "trust_level": "web_unverified",
                    "source_kind": "web_unverified",
                    "domain": hit.domain,
                    "provider": batch.provider,
                    "retrieved_at": retrieved,
                },
            )
        )
    return citations


def build_web_research_tools(
    provider: WebResearchProvider,
    *,
    default_max_results: int = 5,
    timeout_seconds: float = 15.0,
) -> dict[str, ToolDefinition]:
    """Build read-only web_search and deep_research ToolDefinitions for a turn."""

    async def handle_web_search(
        arguments: BaseModel, context: ToolContext
    ) -> tuple[dict[str, object], list[ToolCitation]]:
        args = WebSearchArgs.model_validate(arguments.model_dump())
        remaining = context.remaining_seconds()
        effective_timeout = (
            min(timeout_seconds, remaining) if remaining is not None else timeout_seconds
        )
        batch = await provider.search(
            args.query,
            max_results=min(args.max_results, default_max_results),
            timeout_seconds=max(0.5, effective_timeout),
        )
        return batch.model_dump(mode="json"), _batch_citations(batch)

    async def handle_deep_research(
        arguments: BaseModel, context: ToolContext
    ) -> tuple[dict[str, object], list[ToolCitation]]:
        args = DeepResearchArgs.model_validate(arguments.model_dump())
        remaining = context.remaining_seconds()
        effective_timeout = (
            min(timeout_seconds, remaining) if remaining is not None else timeout_seconds
        )
        batch = await provider.research(
            args.query,
            depth=args.depth,
            sub_queries=args.sub_queries,
            max_results=args.max_results,
            timeout_seconds=max(0.5, effective_timeout),
        )
        return batch.model_dump(mode="json"), _batch_citations(batch)

    return {
        "web_search": ToolDefinition(
            name="web_search",
            description=(
                "Search public web pages for out-of-catalog recipes, commercial food labels, "
                "or general cooking notes. Results are unverified web references."
            ),
            arguments_model=WebSearchArgs,
            result_model=WebResearchBatch,
            handler=handle_web_search,
            access=ToolAccess.READ,
            timeout_seconds=timeout_seconds,
            max_retries=1,
            source="web_research",
        ),
        "deep_research": ToolDefinition(
            name="deep_research",
            description=(
                "Run multi-angle public web research for comparative food, brand, or culinary "
                "questions. Results are unverified web references with URLs."
            ),
            arguments_model=DeepResearchArgs,
            result_model=WebResearchBatch,
            handler=handle_deep_research,
            access=ToolAccess.READ,
            timeout_seconds=timeout_seconds,
            max_retries=0,
            source="web_research",
        ),
    }
