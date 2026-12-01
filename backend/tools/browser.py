"""
Browser tool for ATHENA — fetch a URL and return readable text.
"""

from backend.tools.base import (
    BaseTool, ToolRegistry, ToolParam, ToolResult
)
from backend.ingest import fetch_url


@ToolRegistry.register
class BrowserTool(BaseTool):
    name = "browser"
    description = "Open a web page by URL and return its readable text content"
    params = [
        ToolParam("url", "string", "The http(s) URL to open", required=True),
        ToolParam("max_chars", "integer", "Maximum characters to return", required=False),
    ]

    def __init__(self, max_chars: int = 6000, **kwargs):
        self.default_max_chars = int(max_chars)

    async def execute(self, url: str, max_chars: int = 0, **kwargs) -> ToolResult:
        try:
            limit = int(max_chars) if max_chars else self.default_max_chars
            content = await fetch_url(url, max_chars=limit)
            if not content:
                return ToolResult(success=False, content="", error="Page returned no readable text")
            return ToolResult(success=True, content=content)
        except Exception as exc:  # noqa: BLE001
            return ToolResult(success=False, content="", error=f"Browse failed: {exc}")
