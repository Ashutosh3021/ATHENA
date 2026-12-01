"""
Document reader tool for ATHENA (json / csv / txt / md and siblings).
"""

from pathlib import Path
from typing import Optional

from backend.tools.base import (
    BaseTool, ToolRegistry, ToolParam, ToolResult
)
from backend.ingest import read_document, DOC_EXTENSIONS


@ToolRegistry.register
class DocumentTool(BaseTool):
    name = "documents"
    description = "Read local documents (txt, md, json, csv) and return their contents"
    params = [
        ToolParam("path", "string", "Path to the document to read", required=True),
        ToolParam("max_chars", "integer", "Maximum characters to return", required=False),
    ]

    def __init__(self, allowed_paths: Optional[list] = None, max_chars: int = 6000, **kwargs):
        self.allowed_paths = [Path(p) for p in (allowed_paths or ["."])]
        self.default_max_chars = int(max_chars)

    async def execute(self, path: str, max_chars: int = 0, **kwargs) -> ToolResult:
        limit = int(max_chars) if max_chars else self.default_max_chars
        content, error = read_document(path, self.allowed_paths, max_chars=limit)
        if error:
            return ToolResult(success=False, content="", error=error)
        return ToolResult(success=True, content=content or "")
