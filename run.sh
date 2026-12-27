#!/usr/bin/env bash
set -euo pipefail
cd "$(dirname "$0")"
exec ./llama-voice.cpp/build/llama-voice-server \
  --edgein-dir ./models/EdgeIn-Omni-2B \
  --http-port 10208 \
  --idle-sleep-s 300
