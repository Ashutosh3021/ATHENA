"""
Web search tool for ATHENA.

Delegates to the shared ``backend.ingest.web_search`` implementation (Bing HTML
with a DuckDuckGo fallback) so the tool and the auto-enrichment path can never
drift apart.
"""

from backend.tools.base import (
    BaseTool, ToolRegistry, ToolParam, ToolResult
)
from backend.ingest import web_search as _web_search


@ToolRegistry.register
class WebSearchTool(BaseTool):
    name = "web_search"
    description = "Search the web for information"
    params = [
        ToolParam("query", "string", "The search query", required=True),
        ToolParam("num_results", "integer", "Number of results (max 10)", required=False)
    ]

    async def execute(self, query: str, num_results: int = 3, **kwargs) -> ToolResult:
        try:
            limit = max(1, min(int(num_results or 3), 10))
            content = await _web_search(query, limit)
            if not content:
                return ToolResult(
                    success=True,
                    content=f"No direct results found for '{query}'",
                )
            return ToolResult(success=True, content=content)
        except Exception as e:
            return ToolResult(
                success=False,
                content="",
                error=f"Search failed: {str(e)}"
            )
