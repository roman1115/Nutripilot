"""Pluggable read-only web search and deep research adapters."""

from nutripilot.tools.web_research.fake import FakeWebResearchProvider
from nutripilot.tools.web_research.provider import WebResearchProvider, build_web_research_provider
from nutripilot.tools.web_research.tavily import TavilyWebResearchProvider
from nutripilot.tools.web_research.tools import build_web_research_tools

__all__ = [
    "FakeWebResearchProvider",
    "TavilyWebResearchProvider",
    "WebResearchProvider",
    "build_web_research_provider",
    "build_web_research_tools",
]
