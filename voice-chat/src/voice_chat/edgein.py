"""Configuration for the local llama-voice.cpp EdgeIn WebSocket endpoint."""
from __future__ import annotations

import os

EDGEIN_WS_URL = os.environ.get("EDGEIN_WS_URL", "ws://127.0.0.1:10208/v1/realtime/edgein")
EDGEIN_MODEL = os.environ.get("EDGEIN_MODEL", "edgein-omni-2b")
