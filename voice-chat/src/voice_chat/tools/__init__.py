"""Tool Bridge registry with built-in tools registered."""
from __future__ import annotations

from .bridge import ToolBridge, ToolCall, ToolContext, ToolResult, ToolSpec
from .time_tool import get_time, register_time_tool
from .weather import get_weather, register_weather_tool

bridge = ToolBridge()
register_weather_tool(bridge)
register_time_tool(bridge)

__all__ = [
    "ToolBridge",
    "ToolCall",
    "ToolContext",
    "ToolResult",
    "ToolSpec",
    "bridge",
    "get_time",
    "get_weather",
]
