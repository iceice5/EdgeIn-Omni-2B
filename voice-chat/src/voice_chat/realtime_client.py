"""Python-side OpenAI Realtime API client.

The browser talks to the Python backend over a minimal WebSocket (/ws/chat);
the backend connects to the OpenAI Realtime API endpoint (/v1/realtime) as a
normal Realtime client and executes function calls server-side via ToolBridge.
"""
from __future__ import annotations

import asyncio
import base64
import json
from typing import Any, Awaitable, Callable

import websockets

from .defaults import DEFAULT_INSTRUCTIONS
from .tools import ToolCall, ToolContext, bridge

EventHandler = Callable[[dict[str, Any]], Awaitable[None]]

def _flat_tools() -> list[dict[str, Any]]:
    out: list[dict[str, Any]] = []
    for schema in bridge.schemas():
        fn = schema.get("function") or {}
        out.append({
            "type": "function",
            "name": fn.get("name", ""),
            "description": fn.get("description", ""),
            "parameters": fn.get("parameters") or {"type": "object", "properties": {}},
        })
    return out


class RealtimeClient:
    def __init__(self, ws_url: str, on_event: EventHandler) -> None:
        self.ws_url = ws_url
        self.on_event = on_event
        self.ws: Any = None
        self.instructions = DEFAULT_INSTRUCTIONS
        self.tool_ctx = ToolContext()
        self._send_lock = asyncio.Lock()

    async def connect(self) -> None:
        self.ws = await websockets.connect(self.ws_url, max_size=None, open_timeout=8)

    async def close(self) -> None:
        if self.ws is not None:
            try:
                await self.ws.close()
            except Exception:
                pass

    async def _send(self, event: dict[str, Any]) -> None:
        if self.ws is None:
            return
        async with self._send_lock:
            await self.ws.send(json.dumps(event, ensure_ascii=False))

    async def _send_session_update(self) -> None:
        await self._send({
            "type": "session.update",
            "session": {
                "modalities": ["audio", "text"],
                "instructions": self.instructions,
                "voice": "alloy",
                "input_audio_format": "pcm16",
                "output_audio_format": "pcm16",
                "turn_detection": {"type": "server_vad"},
                "tools": _flat_tools(),
            },
        })

    async def set_instructions(self, text: str) -> None:
        cleaned = (text or "").strip()[:4000]
        self.instructions = cleaned or DEFAULT_INSTRUCTIONS
        if self.ws is not None:
            await self._send_session_update()

    async def send_audio(self, pcm: bytes) -> None:
        """Send raw PCM16 24 kHz audio from the browser (chunked into 100 ms packets)."""
        if not pcm:
            return
        if len(pcm) % 2:
            pcm = pcm[:-1]
        for off in range(0, len(pcm), 4800):
            chunk = pcm[off:off + 4800]
            if not chunk:
                continue
            await self._send({
                "type": "input_audio_buffer.append",
                "audio": base64.b64encode(chunk).decode("ascii"),
            })

    async def send_text(self, text: str) -> None:
        await self._send({
            "type": "conversation.item.create",
            "item": {
                "type": "message",
                "role": "user",
                "content": [{"type": "input_text", "text": text}],
            },
        })
        await self._send({"type": "response.create"})

    async def cancel(self) -> None:
        await self._send({"type": "response.cancel"})

    async def run(self) -> None:
        assert self.ws is not None
        try:
            async for raw in self.ws:
                try:
                    ev = json.loads(raw)
                except Exception:
                    continue
                await self._handle(ev)
        except websockets.ConnectionClosed:
            pass

    async def _handle(self, ev: dict[str, Any]) -> None:
        t = ev.get("type")
        if t == "session.created":
            await self._send_session_update()
        elif t == "session.updated":
            await self.on_event({"type": "status", "state": "ready"})
        elif t == "input_audio_buffer.speech_started":
            await self.on_event({"type": "status", "state": "listening"})
        elif t == "input_audio_buffer.speech_stopped":
            await self.on_event({"type": "status", "state": "thinking"})
        elif t == "conversation.item.input_audio_transcription.completed":
            text = str(ev.get("transcript") or "").strip()
            if text:
                await self.on_event({"type": "user", "text": text})
        elif t == "conversation.item.created":
            item = ev.get("item") or {}
            if item.get("type") == "message" and item.get("role") == "user":
                for part in (item.get("content") or []):
                    if isinstance(part, dict) and part.get("type") == "input_text" and part.get("text"):
                        await self.on_event({"type": "user", "text": str(part["text"])})
                        break
        elif t == "response.audio.delta":
            try:
                pcm = base64.b64decode(ev.get("delta") or "")
            except Exception:
                pcm = b""
            if pcm:
                await self.on_event({"type": "audio", "pcm": pcm})
        elif t == "response.audio_transcript.done":
            text = str(ev.get("transcript") or "").strip()
            if text:
                await self.on_event({"type": "assistant", "text": text})
        elif t == "response.done":
            resp = ev.get("response") or {}
            metrics = resp.get("metrics")
            if isinstance(metrics, dict):
                await self.on_event({"type": "metrics", **metrics})
            if resp.get("status") == "cancelled":
                await self.on_event({"type": "audio.stop"})
                return
            outputs = [o for o in (resp.get("output") or []) if o and o.get("type") == "function_call"]
            if outputs:
                await self.on_event({"type": "status", "state": "processing"})
                for item in outputs:
                    await self._execute_function_call(item)
                await self._send({"type": "response.create"})
                await self.on_event({"type": "status", "state": "thinking"})
        elif t == "output_audio_buffer.cleared":
            await self.on_event({"type": "audio.stop"})
        elif t == "duplex.state":
            await self.on_event({
                "type": "duplex_state",
                "state": ev.get("state"),
                "probs": ev.get("probs") or [],
                "rms": ev.get("rms"),
                "playing": ev.get("playing"),
                "tick_ms": ev.get("tick_ms"),
            })
        elif t == "duplex.decision":
            await self.on_event({
                "type": "duplex_decision",
                "action": ev.get("action"),
                "reason": ev.get("reason"),
            })
        elif t == "error":
            err = ev.get("error") or {}
            await self.on_event({"type": "error", "message": str(err.get("message") or "Realtime error")})

    async def _execute_function_call(self, item: dict[str, Any]) -> None:
        name = str(item.get("name") or "")
        call_id = str(item.get("call_id") or "")
        try:
            args = json.loads(item.get("arguments") or "{}")
            if not isinstance(args, dict):
                args = {}
        except Exception:
            args = {}
        print(f"[tool] {name}({json.dumps(args, ensure_ascii=False)})", flush=True)
        await self.on_event({
            "type": "tool_call",
            "call_id": call_id,
            "name": name,
            "arguments": args,
        })
        res = await bridge.execute(ToolCall(name=name, arguments=args), self.tool_ctx)
        if res.ok:
            print(f"[tool] {name} ok", flush=True)
            output = json.dumps(res.result, ensure_ascii=False)
            await self.on_event({
                "type": "tool_result",
                "call_id": call_id,
                "name": name,
                "ok": True,
                "result": res.result,
            })
        else:
            print(f"[tool] {name} error: {res.error}", flush=True)
            output = json.dumps({"error": res.error or "tool failed"}, ensure_ascii=False)
            await self.on_event({
                "type": "tool_result",
                "call_id": call_id,
                "name": name,
                "ok": False,
                "error": res.error or "tool failed",
            })
        await self._send({
            "type": "conversation.item.create",
            "item": {"type": "function_call_output", "call_id": call_id, "output": output},
        })
