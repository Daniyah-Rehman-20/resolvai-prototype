#!/usr/bin/env bash
# Run with bash from this repository. Only the local model and API are changed.
set -euo pipefail
cd "$(dirname "$0")/.."
compose=(sudo docker compose -f docker-compose.yml -f compose.local-ai.yml)

"${compose[@]}" up -d --wait ollama
"${compose[@]}" exec -T ollama ollama pull qwen2.5:0.5b
# The optional telephony worker must not make paid provider calls in demo mode.
"${compose[@]}" --profile telephony stop telephony-worker
"${compose[@]}" up -d --build --wait api
"${compose[@]}" exec -T api python -m scripts.check_ai
