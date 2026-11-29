#!/usr/bin/env bash
# Starts Linux Reflector. Run install.sh once first. Extra arguments are passed on
# (for example ./run.sh --local, see the README).
APPDIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
PY="${XDG_DATA_HOME:-$HOME/.local/share}/linux-reflector/venv/bin/python"
if [[ ! -x "$PY" ]]; then
  echo "Linux Reflector is not installed yet. Run ./install.sh first." >&2
  exit 1
fi
cd "$APPDIR" && exec "$PY" -m linux_reflector "$@"
