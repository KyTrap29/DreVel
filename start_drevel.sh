#!/usr/bin/env bash
# DreVel (Dream traVel) — One-Click Launcher for Linux & macOS
# Automatically creates a local .venv, installs dependencies on first run, and launches DreVel.
# Usage:
#   ./start_drevel.sh          -> starts Web UI and opens browser
#   ./start_drevel.sh tui      -> starts Terminal UI (TUI)
#   ./start_drevel.sh setup    -> runs interactive Setup Wizard
#   ./start_drevel.sh doctor   -> checks service health & masked keys

set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
cd "$SCRIPT_DIR"

VENV_DIR="$SCRIPT_DIR/.venv"
STAMP_FILE="$VENV_DIR/.drevel_installed"

echo "========================================="
echo "  DreVel (Dream traVel) — Local Launcher "
echo "========================================="

install_with_uv() {
  if [ ! -d "$VENV_DIR" ]; then
    echo "[1/2] Creating virtual environment with uv (Python 3.12+)..."
    uv venv -p 3.12 "$VENV_DIR" || uv venv "$VENV_DIR"
  fi
  echo "[2/2] Installing DreVel dependencies (web + Google Calendar)..."
  VIRTUAL_ENV="$VENV_DIR" uv pip install -e ".[web,gcal]"
  touch "$STAMP_FILE"
}

install_with_python() {
  local PY_BIN=""
  for cand in python3.13 python3.12 python3 python; do
    if command -v "$cand" >/dev/null 2>&1; then
      if "$cand" -c "import sys; raise SystemExit(0 if sys.version_info >= (3, 12) else 1)" 2>/dev/null; then
        PY_BIN="$cand"
        break
      fi
    fi
  done

  if [ -z "$PY_BIN" ]; then
    echo "ERROR: Python 3.12 or newer is required."
    echo "Install Python 3.12+ from https://www.python.org/downloads/ or install uv from https://docs.astral.sh/uv/"
    exit 1
  fi

  if [ ! -d "$VENV_DIR" ]; then
    echo "[1/2] Creating virtual environment with $PY_BIN..."
    "$PY_BIN" -m venv "$VENV_DIR"
  fi
  echo "[2/2] Installing DreVel dependencies..."
  "$VENV_DIR/bin/python" -m pip install --upgrade pip
  "$VENV_DIR/bin/python" -m pip install -e ".[web,gcal]"
  touch "$STAMP_FILE"
}

if [ ! -f "$STAMP_FILE" ] || [ ! -x "$VENV_DIR/bin/drevel" ]; then
  if command -v uv >/dev/null 2>&1; then
    install_with_uv
  else
    install_with_python
  fi
fi

if [ "$#" -eq 0 ]; then
  echo "Starting DreVel Web UI on http://127.0.0.1:8765 ..."
  echo "(Configure your API keys anytime in the Settings tab — stored locally in ~/.config/drevel/)"
  exec "$VENV_DIR/bin/drevel" web --open
else
  exec "$VENV_DIR/bin/drevel" "$@"
fi
