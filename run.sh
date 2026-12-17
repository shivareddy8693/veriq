#!/bin/sh
set -eu
cd "$(dirname "$0")"
export STREAMLIT_BROWSER_GATHER_USAGE_STATS=false
python -m uvicorn backend.main:app --host 127.0.0.1 --port 8000 &
server=$!
trap 'kill "$server" 2>/dev/null || true' EXIT
python -m streamlit run frontend/streamlit_app.py --server.address 127.0.0.1 --server.headless true --theme.base light --theme.primaryColor '#126954'
