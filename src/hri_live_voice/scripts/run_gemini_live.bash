#!/usr/bin/env bash
set -e
script_dir="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)"
venv="$HOME/.local/share/hri-xiangqi/gemini-live-venv"
legacy_venv="$HOME/.local/share/hri-caro/gemini-live-venv"
if [[ ! -x "$venv/bin/python" && -x "$legacy_venv/bin/python" ]]; then
    venv="$legacy_venv"
elif [[ ! -x "$venv/bin/python" ]]; then
    /usr/bin/python3 -m venv "$venv"
fi
unset GIO_MODULE_DIR GOOGLE_GENAI_USE_VERTEXAI GOOGLE_GEMINI_BASE_URL GOOGLE_VERTEX_BASE_URL
unset HRI_CHAT_API_KEY HRI_9ROUTER_API_KEY PYTHONPATH
if ! "$venv/bin/python" -c 'from google import genai' 2>/dev/null; then
    "$venv/bin/python" -m pip install 'google-genai==2.33.0' >&2
fi
exec "$venv/bin/python" "$script_dir/gemini_live_worker.py" "$@"
