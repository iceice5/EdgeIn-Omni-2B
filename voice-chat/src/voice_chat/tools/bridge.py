"""Tool Bridge: a small registry for function-calling tools.

A tool is a ToolSpec with:
  - OpenAI function schema (name/description/parameters)
  - async handler(arguments, context) -> result
  - optional planner(text, context) -> arguments | None  (intent -> tool call)
  - optional formatter(result, lang) -> human-readable summary
  - optional prompt_builder(user_text, result, lang) -> prompt for final answer

Register new tools with @bridge.tool(...) or bridge.register(...).
"""
from __future__ import annotations

import json
from dataclasses import dataclass, field
from typing import Any, Awaitable, Callable, Iterable

Handler = Callable[[dict[str, Any], "ToolContext"], Awaitable[Any]]
Planner = Callable[[str, "ToolContext"], dict[str, Any] | None]
Formatter = Callable[[Any, str], str]
PromptBuilder = Callable[[str, Any, str], str]


@dataclass
class ToolContext:
    """Per-request / per-voice-session state shared between tool calls."""
    language: str = "zh"
    last_city: str = "北京"
    data: dict[str, Any] = field(default_factory=dict)


@dataclass
class ToolCall:
    name: str
    arguments: dict[str, Any]


@dataclass
class ToolResult:
    ok: bool
    name: str
    arguments: dict[str, Any]
    result: Any = None
    error: str | None = None


@dataclass
class ToolSpec:
    name: str
    description: str
    parameters: dict[str, Any]
    handler: Handler
    planner: Planner | None = None
    formatter: Formatter | None = None
    prompt_builder: PromptBuilder | None = None


class ToolBridge:
    def __init__(self) -> None:
        self._tools: dict[str, ToolSpec] = {}

    # -- registration ------------------------------------------------------
    def register(self, spec: ToolSpec) -> ToolSpec:
        if not spec.name:
            raise ValueError("tool name is required")
        if spec.name in self._tools:
            raise ValueError(f"tool already registered: {spec.name}")
        self._tools[spec.name] = spec
        return spec

    def tool(
        self,
        *,
        name: str,
        description: str,
        parameters: dict[str, Any],
        planner: Planner | None = None,
        formatter: Formatter | None = None,
        prompt_builder: PromptBuilder | None = None,
    ) -> Callable[[Handler], Handler]:
        """Decorator form: @bridge.tool(name=..., description=..., parameters=...)"""
        def deco(fn: Handler) -> Handler:
            self.register(ToolSpec(
                name=name,
                description=description,
                parameters=parameters,
                handler=fn,
                planner=planner,
                formatter=formatter,
                prompt_builder=prompt_builder,
            ))
            return fn
        return deco

    # -- lookup / schemas --------------------------------------------------
    def get(self, name: str) -> ToolSpec | None:
        return self._tools.get(name)

    def names(self) -> list[str]:
        return list(self._tools.keys())

    def schemas(self, allowed: Iterable[str] | None = None) -> list[dict[str, Any]]:
        allowed_set = set(allowed) if allowed is not None else None
        out: list[dict[str, Any]] = []
        for spec in self._tools.values():
            if allowed_set is not None and spec.name not in allowed_set:
                continue
            out.append({
                "type": "function",
                "function": {
                    "name": spec.name,
                    "description": spec.description,
                    "parameters": spec.parameters,
                },
            })
        return out

    # -- planning / execution ---------------------------------------------
    def plan(
        self,
        text: str,
        allowed: Iterable[str] | None = None,
        context: ToolContext | None = None,
    ) -> list[ToolCall]:
        """Run each tool's planner and return the tool calls needed for this utterance."""
        ctx = context or ToolContext()
        allowed_set = set(allowed) if allowed is not None else None
        calls: list[ToolCall] = []
        for spec in self._tools.values():
            if allowed_set is not None and spec.name not in allowed_set:
                continue
            if spec.planner is None:
                continue
            try:
                args = spec.planner(text, ctx)
            except Exception:
                args = None
            if args is not None:
                calls.append(ToolCall(name=spec.name, arguments=dict(args)))
        return calls

    async def execute(self, call: ToolCall, context: ToolContext | None = None) -> ToolResult:
        ctx = context or ToolContext()
        spec = self._tools.get(call.name)
        if spec is None:
            return ToolResult(False, call.name, call.arguments, error=f"unknown tool: {call.name}")
        missing = [k for k in (spec.parameters.get("required") or []) if k not in call.arguments]
        if missing:
            return ToolResult(False, call.name, call.arguments, error=f"missing required arguments: {', '.join(missing)}")
        try:
            result = await spec.handler(dict(call.arguments), ctx)
            return ToolResult(True, call.name, call.arguments, result=result)
        except Exception as e:
            return ToolResult(False, call.name, call.arguments, error=str(e) or type(e).__name__)

    # -- formatting / prompt helpers --------------------------------------
    def format_result(self, name: str, result: Any, lang: str = "zh") -> str:
        spec = self._tools.get(name)
        if spec and spec.formatter:
            try:
                return spec.formatter(result, lang)
            except Exception:
                pass
        if isinstance(result, str):
            return result
        return json.dumps(result, ensure_ascii=False)

    def build_prompt(self, name: str, user_text: str, result: Any, lang: str = "zh") -> str:
        spec = self._tools.get(name)
        if spec and spec.prompt_builder:
            try:
                return spec.prompt_builder(user_text, result, lang)
            except Exception:
                pass
        summary = self.format_result(name, result, lang)
        if lang == "zh":
            return (
                f"你是语音助手。用户问：“{user_text}”。函数 {name} 返回：{summary}。"
                "请用中文用1到2句话自然简洁地回答，不要提函数或工具。"
            )
        return (
            f'You are a voice assistant. The user asked: "{user_text}". '
            f"The function {name} returned: {summary}. "
            "Answer naturally in English in 1-2 short spoken sentences. Do not mention functions or tools."
        )

    def build_error_prompt(self, name: str, user_text: str, error: str, lang: str = "zh") -> str:
        if lang == "zh":
            return (
                f"用户问：“{user_text}”。函数 {name} 调用失败：{error}。"
                "请用中文简短道歉并说明暂时无法完成查询。"
            )
        return (
            f'The user asked: "{user_text}". The {name} function failed: {error}. '
            "Apologize briefly in English and say you could not complete the request."
        )
