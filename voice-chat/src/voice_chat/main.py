"""EdgeIn voice-chat app.

Public surface:
  - WS  /v1/realtime           OpenAI Realtime API compatible endpoint (external clients)
  - WS  /ws/chat               Minimal UI WebSocket for the bundled frontend
  - GET /                      Bundled frontend (does not see tools/function-call details)
  - GET /health, GET /v1/models

The bundled frontend is intentionally thin: the Python backend runs a
RealtimeClient against /v1/realtime and executes function calls server-side.
"""
from __future__ import annotations

import asyncio
import json
import os
from pathlib import Path
from typing import Any

import uvicorn
from fastapi import FastAPI, WebSocket
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles

from .edgein import EDGEIN_MODEL, EDGEIN_WS_URL
from .realtime import run_realtime_session
from .realtime_client import RealtimeClient

STATIC_DIR = Path(__file__).parent / "static"
APP_HOST = os.environ.get("VOICE_CHAT_HOST", "127.0.0.1")
APP_PORT = int(os.environ.get("VOICE_CHAT_PORT", "8770"))
REALTIME_SELF_URL = os.environ.get(
    "REALTIME_WS_URL",
    f"ws://127.0.0.1:{APP_PORT}/v1/realtime?model={EDGEIN_MODEL}",
)

app = FastAPI(title="EdgeIn Voice Chat", version="0.3.0")
app.mount("/static", StaticFiles(directory=str(STATIC_DIR)), name="static")


@app.middleware("http")
async def no_cache_headers(request, call_next):
    response = await call_next(request)
    response.headers["Cache-Control"] = "no-store, no-cache, must-revalidate, max-age=0"
    response.headers["Pragma"] = "no-cache"
    return response


@app.get("/")
async def index() -> FileResponse:
    return FileResponse(STATIC_DIR / "index.html")


@app.get("/health")
async def health() -> dict[str, Any]:
    return {"status": "ok", "model": EDGEIN_MODEL, "edgein_ws": EDGEIN_WS_URL}


@app.get("/v1/models")
async def list_models() -> dict[str, Any]:
    return {
        "object": "list",
        "data": [
            {"id": EDGEIN_MODEL, "object": "model", "created": 0, "owned_by": "local"},
            {"id": "voice-chat-weather", "object": "model", "created": 0, "owned_by": "local"},
        ],
    }


@app.get("/v1/models/{model_id}")
async def get_model(model_id: str) -> dict[str, Any]:
    return {"id": model_id, "object": "model", "created": 0, "owned_by": "local"}


@app.websocket("/v1/realtime")
async def openai_realtime(websocket: WebSocket) -> None:
    await run_realtime_session(websocket)


@app.websocket("/ws/chat")
async def ws_chat(browser: WebSocket) -> None:
    """Thin browser WebSocket: raw PCM audio + minimal JSON events only."""
    await browser.accept()

    async def on_event(ev: dict[str, Any]) -> None:
        try:
            if ev.get("type") == "audio":
                await browser.send_bytes(ev["pcm"])
            else:
                await browser.send_json(ev)
        except Exception:
            pass

    client = RealtimeClient(REALTIME_SELF_URL, on_event)
    try:
        await client.connect()
    except Exception as e:
        try:
            await browser.send_json({"type": "error", "message": f"Realtime 后端连接失败: {e}"})
        finally:
            await browser.close()
        return

    async def browser_to_realtime() -> None:
        while True:
            msg = await browser.receive()
            if msg["type"] == "websocket.disconnect":
                break
            if msg.get("bytes") is not None:
                await client.send_audio(msg["bytes"])
                continue
            raw = msg.get("text")
            if not raw:
                continue
            try:
                data = json.loads(raw)
            except Exception:
                continue
            t = data.get("type")
            if t == "text":
                text = str(data.get("text") or "").strip()
                if text:
                    await client.send_text(text)
            elif t == "instructions":
                text = str(data.get("text") or data.get("instructions") or "")
                await client.set_instructions(text)
            elif t == "cancel":
                await client.cancel()

    try:
        t1 = asyncio.create_task(client.run())
        t2 = asyncio.create_task(browser_to_realtime())
        done, pending = await asyncio.wait({t1, t2}, return_when=asyncio.FIRST_COMPLETED)
        for p in pending:
            p.cancel()
        await asyncio.gather(*pending, return_exceptions=True)
    finally:
        await client.close()
        try:
            await browser.close()
        except Exception:
            pass


def run() -> None:
    uvicorn.run("voice_chat.main:app", host=APP_HOST, port=APP_PORT, log_level="info")
