#!/usr/bin/env bash
# WorldForge Desktop (Linux / SteamOS)
#   ./worldforge.sh                                  finds the game in the usual Steam places
#   ./worldforge.sh "/path/to/A Township Tale"       or tell it where the game is
cd "$(dirname "$0")" || exit 1
PY=$(command -v python3 || command -v python)
[ -z "$PY" ] && { echo "Python 3 is needed."; exit 1; }
#   ./worldforge.sh --find "player|avatar"           search all the game's files for models by name (see find_models.py)
#   ./worldforge.sh --bundle 3dd7343791f18bee35cd73b053204f0d   every mesh and texture inside one game file
#   ./worldforge.sh --dump "mould|mold"             everything with that name: models, textures, sprites and script settings (see dump_assets.py)
#   ./worldforge.sh --meshpack "Greater Gotera"     a prefab's meshes, skinning and materials as cache/meshpack/<name>.meshpack (see export_meshpack.py)
FIND=""; TOOL=find_models.py
if [ "$1" = "--find" ]; then FIND="--find=$2"; shift 2; elif [ "$1" = "--bundle" ]; then FIND="--bundle=$2"; shift 2; elif [ "$1" = "--dump" ]; then FIND="--find=$2"; TOOL=dump_assets.py; shift 2; elif [ "$1" = "--meshpack" ]; then FIND="--root=$2"; TOOL=export_meshpack.py; shift 2; fi

# where's the game? (the folder that contains "A Township Tale_Data")
GAME="$1"
if [ -z "$GAME" ]; then
  for d in "../A Township Tale" \
           "$HOME/.steam/steam/steamapps/common/A Township Tale" \
           "$HOME/.local/share/Steam/steamapps/common/A Township Tale" \
           "$HOME/.var/app/com.valvesoftware.Steam/.local/share/Steam/steamapps/common/A Township Tale" \
           /run/media/*/steamapps/common/"A Township Tale" /run/media/*/*/steamapps/common/"A Township Tale" \
           "$HOME/Downloads/att pc to questt/A Township Tale" "$HOME/Downloads/A Township Tale" "$HOME/A Township Tale"; do
    if [ -d "$d/A Township Tale_Data" ]; then GAME="$d"; break; fi
  done
fi

if [ -n "$FIND" ]; then
  [ -d "$GAME/A Township Tale_Data" ] || { echo "I couldn't find A Township Tale; add the game folder after the search words."; exit 1; }
  [ -x .venv/bin/python ] && PY="$(pwd)/.venv/bin/python"
  "$PY" -c "import UnityPy" 2>/dev/null || { echo "UnityPy isn't set up yet: run ./worldforge.sh once first."; exit 1; }
  "$PY" "$TOOL" "$FIND" "$GAME"
  if [ "$TOOL" = export_meshpack.py ]; then echo; echo "Results are in cache/meshpack"; elif [ "$TOOL" = dump_assets.py ]; then echo; echo "Results are in cache/dump, zipped as:"; ls -1 cache/dump_*.zip 2>/dev/null; else echo; echo "Results are in cache/found"; fi; exit 0
fi

if [ ! -f cache/terrain.bin ]; then
  if [ -z "$GAME" ] || [ ! -d "$GAME/A Township Tale_Data" ]; then
    echo "I couldn't find A Township Tale. Run it again with the game folder, e.g.:"
    echo "  ./worldforge.sh \"/home/deck/Games/A Township Tale\""
    echo "(the folder that has \"A Township Tale_Data\" inside it)"
    exit 1
  fi
  echo "Game: $GAME"
  # UnityPy goes into a private Python environment here, so the system Python is left alone (SteamOS doesn't allow installs into it)
  if ! "$PY" -c "import UnityPy" 2>/dev/null; then
    if [ ! -x .venv/bin/python ]; then
      echo "Setting up Python packages (one time)..."
      "$PY" -m venv .venv || { echo "Couldn't create a Python environment (python -m venv)."; exit 1; }
    fi
    PY="$(pwd)/.venv/bin/python"
    "$PY" -c "import UnityPy" 2>/dev/null || "$PY" -m pip install --upgrade pip UnityPy || { echo "Installing UnityPy failed (see above)."; exit 1; }
  fi
  echo "First run: reading your game files into the cache. This takes a while."
  "$PY" build_cache.py "$GAME"
  if [ ! -f cache/terrain.bin ]; then
    echo; echo "The cache wasn't built. The end of cache/log.txt:"; tail -n 25 cache/log.txt 2>/dev/null
    exit 1
  fi
fi
[ -x .venv/bin/python ] && PY="$(pwd)/.venv/bin/python"
if [ ! -f cache/prefabs/index.json ] && [ -n "$GAME" ]; then
  echo "Adding full-detail models of the placeable things to the cache (one time)..."
  "$PY" build_cache.py --prefabs-only "$GAME"
fi
if [ ! -f cache/ground/index.json ] && [ -n "$GAME" ]; then
  echo "Adding the ground's paint layers to the cache (one time)..."
  "$PY" build_cache.py --ground-only "$GAME"
fi
"$PY" -c "import numpy" 2>/dev/null || "$PY" -m pip install --user numpy
exec "$PY" serve.py
