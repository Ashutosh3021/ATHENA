"""
Tools module for ATHENA.
"""

# Import tools here to register them
import backend.tools.web_search
import backend.tools.browser
import backend.tools.documents

from backend.tools.base import (
    BaseTool, ToolParam, ToolResult, ToolRegistry, ToolManager
)

__all__ = [
    "BaseTool",
    "ToolParam",
    "ToolResult",
    "ToolRegistry",
    "ToolManager"
]
