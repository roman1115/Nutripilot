"""Tavily search and deep-research adapter built on httpx."""

from __future__ import annotations

import asyncio
from datetime import UTC, datetime
from typing import Any, Literal
from urllib.parse import urlsplit

import httpx

from nutripilot.domain.extensions import (
    WebResearchBatch,
    WebResearchHit,
    sanitise_untrusted_text,
)
from nutripilot.tools.errors import ToolRuntimeError

_TAVILY_SEARCH_URL = "https://api.tavily.com/search"


class TavilyWebResearchProvider:
    """Read-only Tavily Search API adapter with strict untrusted text sanitization."""

    provider_id = "tavily"

    def __init__(
        self,
        *,
        api_key: str,
        max_snippet_chars: int = 800,
        endpoint_url: str = _TAVILY_SEARCH_URL,
        transport: httpx.AsyncBaseTransport | None = None,
    ) -> None:
        cleaned_key = api_key.strip()
        if not cleaned_key:
            raise ValueError("Tavily API key cannot be empty")
        self._api_key = cleaned_key
        self._max_snippet_chars = max_snippet_chars
        self._endpoint_url = endpoint_url
        self._transport = transport

    async def search(
        self,
        query: str,
        *,
        max_results: int = 5,
        timeout_seconds: float = 15.0,
    ) -> WebResearchBatch:
        hits = await self._execute_query(
            query,
            search_depth="basic",
            max_results=max_results,
            timeout_seconds=timeout_seconds,
            chunks_per_source=1,
        )
        return WebResearchBatch(
            provider=self.provider_id,
            mode="search",
            query=query,
            summary_note="未核验网络检索结果，请勿将其视为已验证营养成分或过敏原依据。",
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
        search_depth = "advanced"
        chunks = 3 if depth == "deep" else 2
        queries = [query.strip()]
        for item in (sub_queries or [])[:3]:
            cleaned = item.strip()
            if cleaned and cleaned not in queries:
                queries.append(cleaned)

        per_query_limit = max(2, min(max_results, 6))
        tasks = [
            self._execute_query(
                sub_query,
                search_depth=search_depth,
                max_results=per_query_limit,
                timeout_seconds=timeout_seconds,
                chunks_per_source=chunks,
            )
            for sub_query in queries
        ]
        batches = await asyncio.gather(*tasks, return_exceptions=True)

        merged: list[WebResearchHit] = []
        seen_urls: set[str] = set()
        first_error: Exception | None = None
        for batch in batches:
            if isinstance(batch, BaseException):
                if isinstance(batch, Exception) and first_error is None:
                    first_error = batch
                continue
            for hit in batch:
                key = hit.url.casefold()
                if key in seen_urls:
                    continue
                seen_urls.add(key)
                merged.append(hit)
                if len(merged) >= max_results:
                    break
            if len(merged) >= max_results:
                break

        if not merged and first_error is not None:
            if isinstance(first_error, ToolRuntimeError):
                raise first_error
            raise ToolRuntimeError(
                "WEB_RESEARCH_UNAVAILABLE",
                "External web research service is temporarily unavailable.",
                retryable=True,
            ) from first_error

        return WebResearchBatch(
            provider=self.provider_id,
            mode="deep_research",
            query=query,
            summary_note="未核验多源深度检索参考，营养与配料安全仍需以权威数据或实物标签为准。",
            hits=merged[:max_results],
            retrieved_at=datetime.now(UTC),
        )

    async def _execute_query(
        self,
        query: str,
        *,
        search_depth: str,
        max_results: int,
        timeout_seconds: float,
        chunks_per_source: int,
    ) -> list[WebResearchHit]:
        payload: dict[str, Any] = {
            "query": query,
            "search_depth": search_depth,
            "max_results": max(1, min(max_results, 10)),
            "include_answer": False,
            "include_raw_content": False,
        }
        if search_depth == "advanced":
            payload["chunks_per_source"] = chunks_per_source

        timeout = httpx.Timeout(timeout_seconds, connect=min(5.0, timeout_seconds))
        headers = {
            "Authorization": f"Bearer {self._api_key}",
            "Content-Type": "application/json",
            "Accept": "application/json",
        }
        try:
            async with httpx.AsyncClient(
                timeout=timeout,
                follow_redirects=False,
                transport=self._transport,
            ) as client:
                response = await client.post(self._endpoint_url, json=payload, headers=headers)
        except httpx.TimeoutException as exc:
            raise ToolRuntimeError(
                "WEB_RESEARCH_TIMEOUT",
                "Web research request timed out.",
                retryable=True,
            ) from exc
        except httpx.HTTPError as exc:
            raise ToolRuntimeError(
                "WEB_RESEARCH_UNAVAILABLE",
                "Web research service is temporarily unavailable.",
                retryable=True,
            ) from exc

        if response.status_code in {401, 403}:
            raise ToolRuntimeError(
                "WEB_RESEARCH_AUTH_FAILED",
                "Web research provider credentials were rejected.",
                retryable=False,
            )
        if response.status_code == 429 or response.status_code >= 500:
            raise ToolRuntimeError(
                "WEB_RESEARCH_UNAVAILABLE",
                "Web research service is temporarily rate-limited or unavailable.",
                retryable=True,
            )
        if response.status_code != 200:
            raise ToolRuntimeError(
                "WEB_RESEARCH_UNAVAILABLE",
                f"Web research request failed with status {response.status_code}.",
                retryable=False,
            )

        try:
            data = response.json()
        except ValueError as exc:
            raise ToolRuntimeError(
                "WEB_RESEARCH_INVALID_RESPONSE",
                "Web research provider returned malformed JSON.",
                retryable=False,
            ) from exc

        raw_results = data.get("results") if isinstance(data, dict) else None
        if not isinstance(raw_results, list):
            return []

        hits: list[WebResearchHit] = []
        for item in raw_results:
            if not isinstance(item, dict):
                continue
            raw_url = str(item.get("url") or "").strip()
            parts = urlsplit(raw_url)
            if parts.scheme not in {"http", "https"} or not parts.netloc:
                continue
            title = sanitise_untrusted_text(str(item.get("title") or parts.netloc), max_chars=240)
            if not title:
                title = parts.netloc
            excerpt = sanitise_untrusted_text(
                str(item.get("content") or item.get("snippet") or ""),
                max_chars=self._max_snippet_chars,
            )
            published_at = item.get("published_date") or item.get("published_at")
            hits.append(
                WebResearchHit(
                    title=title,
                    url=raw_url,
                    domain=parts.netloc.casefold(),
                    excerpt=excerpt,
                    published_at=str(published_at)[:64] if published_at else None,
                    source_kind="web_unverified",
                )
            )
        return hits
