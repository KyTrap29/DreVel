#!/usr/bin/env bash
# DreVel (Dream traVel) — macOS Finder Double-Click Launcher
set -euo pipefail
SCRIPT_DIR="$(cd "$(dirname "$0")" && pwd)"
exec "$SCRIPT_DIR/start_drevel.sh" "$@"
