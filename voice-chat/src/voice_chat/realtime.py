"""OpenAI Realtime API (WebSocket) compatible endpoint backed by llama-voice EdgeIn.

Implements the subset of the OpenAI Realtime protocol needed for full-duplex voice
chat with function calling:
  client -> server: session.update, input_audio_buffer.append/commit/clear,
                    conversation.item.create, response.create, response.cancel
  server -> client: session.created/updated, input_audio_buffer.*,
                    conversation.item.*, response.created/output_item.*,
                    response.audio.delta, response.audio_transcript.*,
                    response.function_call_arguments.*, response.done, error
"""
from __future__ import annotations

import asyncio
import base64
import json
import struct
import uuid
from typing import Any

import websockets
from fastapi import WebSocket

from .defaults import DEFAULT_INSTRUCTIONS
from .edgein import EDGEIN_MODEL, EDGEIN_WS_URL
from .tools import ToolCall, ToolContext, bridge
from .tools.weather import is_chinese

def _eid(prefix: str) -> str:
    return f"{prefix}_{uuid.uuid4().hex[:24]}"


class Downsampler:
    """Streaming linear resampler int16 -> int16 (e.g. 24 kHz OpenAI PCM -> 16 kHz EdgeIn)."""

    def __init__(self, in_rate: int = 24000, out_rate: int = 16000) -> None:
        self.step = float(in_rate) / float(out_rate)
        self.t = 0.0
        self.prev = 0

    def process(self, samples: list[int]) -> list[int]:
        if not samples:
            return []
        out: list[int] = []
        n = len(samples)
        while self.t < n:
            i = int(self.t)
            f = self.t - i
            a = self.prev if i == 0 else samples[i - 1]
            b = samples[i]
            v = int(round(a + (b - a) * f))
            out.append(max(-32768, min(32767, v)))
            self.t += self.step
        self.t -= n
        self.prev = samples[-1]
        return out


class RealtimeSession:
    def __init__(self, client: WebSocket) -> None:
        self.client = client
        self.edge: Any = None
        self.session_id = _eid("sess")
        self.model = EDGEIN_MODEL
        self.instructions = DEFAULT_INSTRUCTIONS
        self.voice = "edgein"
        self.input_audio_format = "pcm16"
        self.output_audio_format = "pcm16"
        self.turn_detection: dict[str, Any] | None = {"type": "server_vad"}
        self.allowed_tools: list[str] = []
        self.tool_schemas: list[dict[str, Any]] = []
        self.tool_ctx = ToolContext()
        self.downsampler = Downsampler(24000, 16000)
        self.edge_ready = False

        self.expected_prompt_echo = ""
        self.cancelled_gen_id = 0
        self.suppress_audio = False
        self.pending_response: dict[str, str] | None = None
        self.responses: dict[int, dict[str, Any]] = {}
        self.cancelled_gids: set[int] = set()
        self.pending_user_text = ""
        self.pending_user_item_id = ""
        self.last_user_text = ""
        self.pending_tool_outputs: list[dict[str, Any]] = []
        self.tool_calls_by_id: dict[str, dict[str, Any]] = {}
        self.speech_started = False
        self.send_lock = asyncio.Lock()

    # -- event helpers -----------------------------------------------------
    async def send(self, event: dict[str, Any]) -> None:
        event.setdefault("event_id", _eid("evt"))
        async with self.send_lock:
            await self.client.send_text(json.dumps(event, ensure_ascii=False))

    async def send_error(self, message: str, err_type: str = "server_error", code: str | None = None) -> None:
        await self.send({
            "type": "error",
            "error": {"type": err_type, "message": message, "code": code, "param": None},
        })

    def _session_object(self) -> dict[str, Any]:
        return {
            "id": self.session_id,
            "object": "realtime.session",
            "model": self.model,
            "modalities": ["audio", "text"],
            "instructions": self.instructions,
            "voice": self.voice,
            "input_audio_format": self.input_audio_format,
            "output_audio_format": self.output_audio_format,
            "input_audio_transcription": {"model": "edgein-asr"},
            "turn_detection": self.turn_detection,
            "tools": self.tool_schemas,
            "tool_choice": "auto",
            "temperature": 0.8,
        }

    def _response_object(self, response_id: str, status: str, output: list[dict[str, Any]] | None = None,
                         status_details: dict[str, Any] | None = None) -> dict[str, Any]:
        obj: dict[str, Any] = {
            "id": response_id,
            "object": "realtime.response",
            "status": status,
            "status_details": status_details or {},
            "output": output or [],
            "usage": {"total_tokens": 0, "input_tokens": 0, "output_tokens": 0},
        }
        return obj

    # -- response lifecycle ------------------------------------------------
    async def _emit_response_created(self, response_id: str, item_id: str | None = None) -> None:
        await self.send({
            "type": "response.created",
            "response": self._response_object(response_id, "in_progress"),
        })
        if item_id:
            item = {
                "id": item_id,
                "object": "realtime.item",
                "type": "message",
                "role": "assistant",
                "status": "in_progress",
                "content": [],
            }
            await self.send({
                "type": "response.output_item.added",
                "response_id": response_id,
                "output_index": 0,
                "item": item,
            })
            await self.send({
                "type": "response.content_part.added",
                "response_id": response_id,
                "item_id": item_id,
                "output_index": 0,
                "content_index": 0,
                "part": {"type": "audio", "transcript": ""},
            })

    async def _ensure_response(self, gid: int) -> dict[str, Any]:
        rec = self.responses.get(gid)
        if rec is not None:
            return rec
        if self.pending_response is not None:
            rec = {
                "response_id": self.pending_response["response_id"],
                "item_id": self.pending_response["item_id"],
                "text": "",
                "created": True,
            }
            self.pending_response = None
            self.responses[gid] = rec
            await self._emit_response_created(rec["response_id"], rec["item_id"])
            return rec
        rec = {
            "response_id": _eid("resp"),
            "item_id": _eid("msg"),
            "text": "",
            "created": True,
        }
        self.responses[gid] = rec
        await self._emit_response_created(rec["response_id"], rec["item_id"])
        return rec

    async def _finish_response(self, gid: int, text: str, metrics: dict[str, Any] | None = None) -> None:
        rec = self.responses.pop(gid, None)
        if rec is None:
            return
        response_id = rec["response_id"]
        item_id = rec["item_id"]
        if text:
            await self.send({
                "type": "response.audio_transcript.delta",
                "response_id": response_id,
                "item_id": item_id,
                "output_index": 0,
                "content_index": 0,
                "delta": text,
            })
        await self.send({
            "type": "response.audio_transcript.done",
            "response_id": response_id,
            "item_id": item_id,
            "output_index": 0,
            "content_index": 0,
            "transcript": text,
        })
        await self.send({
            "type": "response.content_part.done",
            "response_id": response_id,
            "item_id": item_id,
            "output_index": 0,
            "content_index": 0,
            "part": {"type": "audio", "transcript": text},
        })
        item = {
            "id": item_id,
            "object": "realtime.item",
            "type": "message",
            "role": "assistant",
            "status": "completed",
            "content": [
                {"type": "audio", "transcript": text},
                {"type": "text", "text": text},
            ],
        }
        await self.send({
            "type": "response.output_item.done",
            "response_id": response_id,
            "output_index": 0,
            "item": item,
        })
        resp_obj = self._response_object(response_id, "completed", [item])
        if metrics:
            tokens = int(metrics.get("tokens") or 0)
            resp_obj["usage"] = {
                "total_tokens": tokens,
                "input_tokens": 0,
                "output_tokens": tokens,
            }
            resp_obj["metrics"] = metrics
        await self.send({
            "type": "response.done",
            "response": resp_obj,
        })

    async def _cancel_responses(self, reason: str = "cancelled") -> int:
        count = 0
        for gid, rec in list(self.responses.items()):
            self.cancelled_gids.add(gid)
            self.responses.pop(gid, None)
            count += 1
            await self.send({
                "type": "response.done",
                "response": self._response_object(
                    rec["response_id"], "cancelled", [],
                    {"type": "cancelled", "reason": reason},
                ),
            })
        self.pending_response = None
        return count

    async def _emit_function_call_response(
        self,
        calls: list[ToolCall],
        user_text: str,
    ) -> None:
        response_id = _eid("resp")
        await self.send({
            "type": "response.created",
            "response": self._response_object(response_id, "in_progress"),
        })
        output_items: list[dict[str, Any]] = []
        for idx, call in enumerate(calls):
            item_id = _eid("fc")
            call_id = _eid("call")
            args_json = json.dumps(call.arguments, ensure_ascii=False)
            added_item = {
                "id": item_id,
                "object": "realtime.item",
                "type": "function_call",
                "status": "in_progress",
                "call_id": call_id,
                "name": call.name,
                "arguments": "",
            }
            await self.send({
                "type": "response.output_item.added",
                "response_id": response_id,
                "output_index": idx,
                "item": added_item,
            })
            await self.send({
                "type": "response.function_call_arguments.delta",
                "response_id": response_id,
                "item_id": item_id,
                "output_index": idx,
                "delta": args_json,
            })
            await self.send({
                "type": "response.function_call_arguments.done",
                "response_id": response_id,
                "item_id": item_id,
                "output_index": idx,
                "arguments": args_json,
            })
            done_item = dict(added_item)
            done_item["status"] = "completed"
            done_item["arguments"] = args_json
            await self.send({
                "type": "response.output_item.done",
                "response_id": response_id,
                "output_index": idx,
                "item": done_item,
            })
            output_items.append(done_item)
            self.tool_calls_by_id[call_id] = {
                "name": call.name,
                "arguments": call.arguments,
                "user_text": user_text,
            }
        await self.send({
            "type": "response.done",
            "response": self._response_object(response_id, "completed", output_items),
        })

    # -- client -> server events ------------------------------------------
    async def handle_client_event(self, raw: str) -> None:
        try:
            ev = json.loads(raw)
        except Exception:
            await self.send_error("invalid JSON event", "invalid_request_error")
            return
        t = ev.get("type")
        if t == "session.update":
            await self._on_session_update(ev)
        elif t == "input_audio_buffer.append":
            await self._on_audio_append(ev)
        elif t == "input_audio_buffer.commit":
            if self.edge is not None:
                await self.edge.send(b"\x00" * (2 * 16000 // 2))  # ~0.5 s silence to flush VAD
            await self.send({"type": "input_audio_buffer.committed", "previous_item_id": None,
                             "item_id": self.pending_user_item_id or _eid("item")})
        elif t == "input_audio_buffer.clear":
            self.downsampler = Downsampler(24000, 16000)
            await self.send({"type": "input_audio_buffer.cleared"})
        elif t == "conversation.item.create":
            await self._on_item_create(ev)
        elif t == "response.create":
            await self._on_response_create(ev)
        elif t == "response.cancel":
            if self.edge is not None:
                await self.edge.send(json.dumps({"type": "turn.cancel"}))
            n = await self._cancel_responses("client_cancel")
            if n == 0:
                await self.send({"type": "output_audio_buffer.cleared"})
        else:
            await self.send_error(f"unsupported event type: {t}", "invalid_request_error")

    async def _on_session_update(self, ev: dict[str, Any]) -> None:
        session = ev.get("session") or {}
        if "instructions" in session and session["instructions"] is not None:
            self.instructions = str(session["instructions"])
        if "voice" in session and session["voice"]:
            self.voice = str(session["voice"])
        if "input_audio_format" in session and session["input_audio_format"]:
            self.input_audio_format = str(session["input_audio_format"])
        if "output_audio_format" in session and session["output_audio_format"]:
            self.output_audio_format = str(session["output_audio_format"])
        if "turn_detection" in session:
            self.turn_detection = session["turn_detection"]
        if "tools" in session and session["tools"] is not None:
            raw_tools = list(session["tools"] or [])
            names: list[str] = []
            normalized: list[dict[str, Any]] = []
            for tool in raw_tools:
                if not isinstance(tool, dict):
                    continue
                fn = tool.get("function") if isinstance(tool.get("function"), dict) else tool
                name = str(fn.get("name") or "")
                if not name or bridge.get(name) is None:
                    continue
                names.append(name)
                normalized.append({
                    "type": "function",
                    "name": name,
                    "description": str(fn.get("description") or ""),
                    "parameters": fn.get("parameters") or {"type": "object", "properties": {}},
                })
            self.allowed_tools = names
            self.tool_schemas = normalized
        # Push instructions/voice config to EdgeIn when ready.
        if self.edge is not None:
            try:
                await self.edge.send(json.dumps({
                    "type": "session.config",
                    "voice": "edgein",
                    "brain": "edgein",
                    "echo_guard": False,
                    "system_prompt": self.instructions,
                }, ensure_ascii=False))
            except Exception:
                pass
        await self.send({"type": "session.updated", "session": self._session_object()})

    async def _on_audio_append(self, ev: dict[str, Any]) -> None:
        b64 = ev.get("audio")
        if not b64:
            return
        try:
            pcm = base64.b64decode(b64)
        except Exception:
            await self.send_error("invalid base64 audio", "invalid_request_error")
            return
        if len(pcm) % 2:
            pcm = pcm[:-1]
        if not pcm:
            return
        samples = list(struct.unpack("<%dh" % (len(pcm) // 2), pcm))
        down = self.downsampler.process(samples)
        if self.edge is not None and down:
            out = struct.pack("<%dh" % len(down), *down)
            try:
                await self.edge.send(out)
            except Exception:
                pass

    async def _on_item_create(self, ev: dict[str, Any]) -> None:
        item = ev.get("item") or {}
        itype = item.get("type")
        if itype == "function_call_output":
            call_id = str(item.get("call_id") or "")
            output = item.get("output")
            if not isinstance(output, str):
                output = json.dumps(output, ensure_ascii=False)
            item_id = _eid("item")
            self.pending_tool_outputs.append({
                "call_id": call_id, "output": output, "item_id": item_id,
            })
            await self.send({
                "type": "conversation.item.created",
                "previous_item_id": None,
                "item": {
                    "id": item_id,
                    "object": "realtime.item",
                    "type": "function_call_output",
                    "status": "completed",
                    "call_id": call_id,
                    "output": output,
                },
            })
            return
        if itype == "message":
            role = str(item.get("role") or "user")
            texts: list[str] = []
            for part in (item.get("content") or []):
                if isinstance(part, dict):
                    if part.get("text") is not None:
                        texts.append(str(part.get("text")))
                    elif part.get("transcript") is not None:
                        texts.append(str(part.get("transcript")))
            text = " ".join([x for x in texts if x]).strip()
            item_id = _eid("item")
            self.pending_user_item_id = item_id
            if role == "user" and text:
                self.pending_user_text = text
                self.last_user_text = text
            created = {
                "id": item_id,
                "object": "realtime.item",
                "type": "message",
                "role": role,
                "status": "completed",
                "content": [{"type": "input_text" if role == "user" else "text", "text": text}],
            }
            await self.send({
                "type": "conversation.item.created",
                "previous_item_id": None,
                "item": created,
            })
            return
        await self.send({
            "type": "conversation.item.created",
            "previous_item_id": None,
            "item": item,
        })

    async def _on_response_create(self, ev: dict[str, Any]) -> None:
        if self.edge is None:
            await self.send_error("voice backend not connected")
            return
        # 1) Respond to function_call_output(s)
        if self.pending_tool_outputs:
            outputs = self.pending_tool_outputs
            self.pending_tool_outputs = []
            first = outputs[-1]
            meta = self.tool_calls_by_id.get(first["call_id"], {})
            tool_name = str(meta.get("name") or "tool")
            user_text = str(meta.get("user_text") or self.last_user_text or "")
            lang = "zh" if is_chinese(user_text) else "en"
            raw_output = first["output"]
            try:
                parsed: Any = json.loads(raw_output)
            except Exception:
                parsed = raw_output
            if isinstance(parsed, dict) and "error" in parsed:
                prompt = bridge.build_error_prompt(tool_name, user_text, str(parsed["error"]), lang)
            else:
                prompt = bridge.build_prompt(tool_name, user_text, parsed, lang)
            await self._start_edgein_text_response(prompt)
            return

        # 2) Respond to text user message
        if self.pending_user_text:
            text = self.pending_user_text
            self.pending_user_text = ""
            ctx = self.tool_ctx
            ctx.language = "zh" if is_chinese(text) else "en"
            calls = bridge.plan(text, allowed=self.allowed_tools, context=ctx) if self.allowed_tools else []
            if calls:
                await self.edge.send(json.dumps({"type": "turn.cancel"}))
                await self._emit_function_call_response(calls, text)
                return
            await self._start_edgein_text_response(text)
            return

        await self.send_error("no pending input for response.create", "invalid_request_error")

    async def _start_edgein_text_response(self, prompt: str) -> None:
        self.expected_prompt_echo = prompt
        self.pending_response = {"response_id": _eid("resp"), "item_id": _eid("msg")}
        await self.edge.send(json.dumps({"type": "turn.text", "text": prompt}, ensure_ascii=False))

    # -- EdgeIn -> client events ------------------------------------------
    async def handle_edgein_message(self, msg: Any) -> None:
        if isinstance(msg, (bytes, bytearray)):
            await self._on_edgein_audio(bytes(msg))
            return
        try:
            ev = json.loads(msg)
        except Exception:
            return
        t = ev.get("type")
        if t == "session.ready":
            self.edge_ready = True
            try:
                await self.edge.send(json.dumps({
                    "type": "session.config",
                    "voice": "edgein",
                    "brain": "edgein",
                    "echo_guard": False,
                    "system_prompt": self.instructions,
                }, ensure_ascii=False))
            except Exception:
                pass
        elif t == "turn.user":
            await self._on_edgein_user_turn(str(ev.get("text") or ""), int(ev.get("gen_id") or 0))
        elif t == "turn.assistant.done":
            gid = int(ev.get("gen_id") or 0)
            text = str(ev.get("text") or "")
            if gid == self.cancelled_gen_id:
                return
            metrics = {
                "tokens": int(ev.get("tokens") or 0),
                "decode_ms": float(ev.get("decode_ms") or 0.0),
                "tok_s": float(ev.get("tok_s") or 0.0),
                "ttfa_ms": float(ev.get("ttfa_ms") or 0.0),
                "total_ms": float(ev.get("total_ms") or 0.0),
            }
            await self._finish_response(gid, text, metrics)
        elif t == "audio.stop":
            # EdgeIn sends audio.stop with next_id = old_gid + 1, so cancel all active responses.
            reason = str(ev.get("reason") or "cancelled")
            gid = int(ev.get("gen_id") or 0)
            if gid > 0:
                self.cancelled_gids.add(gid - 1)
            n = await self._cancel_responses(reason)
            if n == 0:
                # Response already completed on server side, but browser may still be playing queued audio.
                await self.send({"type": "output_audio_buffer.cleared"})
        elif t == "duplex.state":
            state = str(ev.get("state") or "")
            if state == "speaking" and not self.speech_started:
                self.speech_started = True
                await self.send({
                    "type": "input_audio_buffer.speech_started",
                    "audio_start_ms": 0,
                    "item_id": self.pending_user_item_id or _eid("item"),
                })
            elif state in ("silence", "end_of_turn") and self.speech_started:
                self.speech_started = False
                await self.send({
                    "type": "input_audio_buffer.speech_stopped",
                    "audio_end_ms": 0,
                    "item_id": self.pending_user_item_id or _eid("item"),
                })
            await self.send({
                "type": "duplex.state",
                "state": state,
                "probs": ev.get("probs") or [],
                "rms": ev.get("rms"),
                "playing": ev.get("playing"),
                "speech_s": ev.get("speech_s"),
                "tick_ms": ev.get("tick_ms"),
            })
        elif t == "duplex.decision":
            await self.send({
                "type": "duplex.decision",
                "action": ev.get("action"),
                "reason": ev.get("reason"),
                "probs": ev.get("probs"),
                "head_ms": ev.get("head_ms"),
            })
        elif t == "error":
            await self.send_error(str(ev.get("message") or "EdgeIn error"))

    async def _on_edgein_audio(self, pkt: bytes) -> None:
        if len(pkt) < 10:
            return
        sr, gid = struct.unpack_from("<II", pkt, 0)
        if gid == self.cancelled_gen_id or gid in self.cancelled_gids or self.suppress_audio:
            return
        rec = await self._ensure_response(gid)
        audio = pkt[8:]
        await self.send({
            "type": "response.audio.delta",
            "response_id": rec["response_id"],
            "item_id": rec["item_id"],
            "output_index": 0,
            "content_index": 0,
            "delta": base64.b64encode(audio).decode("ascii"),
        })

    async def _on_edgein_user_turn(self, text: str, gid: int) -> None:
        if self.expected_prompt_echo and text == self.expected_prompt_echo:
            self.expected_prompt_echo = ""
            if self.pending_response is not None:
                rec = {
                    "response_id": self.pending_response["response_id"],
                    "item_id": self.pending_response["item_id"],
                    "text": "",
                    "created": True,
                }
                self.pending_response = None
                self.responses[gid] = rec
                await self._emit_response_created(rec["response_id"], rec["item_id"])
            return

        item_id = _eid("item")
        self.pending_user_item_id = item_id
        self.last_user_text = text
        await self.send({"type": "input_audio_buffer.committed", "previous_item_id": None, "item_id": item_id})
        await self.send({
            "type": "conversation.item.created",
            "previous_item_id": None,
            "item": {
                "id": item_id,
                "object": "realtime.item",
                "type": "message",
                "role": "user",
                "status": "completed",
                "content": [{"type": "input_audio", "transcript": text}],
            },
        })
        await self.send({
            "type": "conversation.item.input_audio_transcription.completed",
            "item_id": item_id,
            "content_index": 0,
            "transcript": text,
        })

        ctx = self.tool_ctx
        ctx.language = "zh" if is_chinese(text) else "en"
        calls = bridge.plan(text, allowed=self.allowed_tools, context=ctx) if self.allowed_tools else []
        if calls:
            self.cancelled_gen_id = gid
            self.suppress_audio = True
            try:
                await self.edge.send(json.dumps({"type": "turn.cancel"}))
            except Exception:
                pass
            await self._emit_function_call_response(calls, text)
            self.suppress_audio = False
            return

        # Native EdgeIn reply: create the response record now; audio follows.
        rec = {
            "response_id": _eid("resp"),
            "item_id": _eid("msg"),
            "text": "",
            "created": True,
        }
        self.responses[gid] = rec
        await self._emit_response_created(rec["response_id"], rec["item_id"])


async def run_realtime_session(client: WebSocket) -> None:
    await client.accept()
    sess = RealtimeSession(client)
    await sess.send({"type": "session.created", "session": sess._session_object()})
    try:
        sess.edge = await websockets.connect(EDGEIN_WS_URL, max_size=None, open_timeout=8)
    except Exception as e:
        await sess.send_error(f"无法连接 llama-voice: {e}")
        await client.close()
        return

    async def client_to_edge() -> None:
        while True:
            msg = await client.receive()
            if msg["type"] == "websocket.disconnect":
                break
            if msg.get("text") is not None:
                await sess.handle_client_event(msg["text"])
            # audio comes via input_audio_buffer.append events, not raw binary

    async def edge_to_client() -> None:
        while True:
            try:
                msg = await sess.edge.recv()
            except websockets.ConnectionClosed:
                break
            await sess.handle_edgein_message(msg)

    try:
        t1 = asyncio.create_task(client_to_edge())
        t2 = asyncio.create_task(edge_to_client())
        done, pending = await asyncio.wait({t1, t2}, return_when=asyncio.FIRST_COMPLETED)
        for p in pending:
            p.cancel()
        await asyncio.gather(*pending, return_exceptions=True)
    finally:
        try:
            await sess.edge.close()
        except Exception:
            pass
        try:
            await client.close()
        except Exception:
            pass
