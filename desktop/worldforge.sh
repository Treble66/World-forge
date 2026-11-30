#!/usr/bin/env bash
# WorldForge Desktop (Linux / SteamOS). Usage: ./worldforge.sh ["/path/to/A Township Tale"]
cd "$(dirname "$0")"
PY=$(command -v python3 || command -v python)
[ -z "$PY" ] && { echo "Python 3 is needed."; exit 1; }
if [ ! -f cache/terrain.bin ]; then
  echo "First run: reading your game files into the cache. This takes a while."
  "$PY" -c "import UnityPy" 2>/dev/null || "$PY" -m pip install --user UnityPy
  "$PY" build_cache.py "$@"
fi
exec "$PY" serve.py
