#!/bin/sh
set -eu
export PYTHONDONTWRITEBYTECODE=1
export PYTHONUTF8=1
SCRIPT_DIR=$(CDPATH= cd -- "$(dirname -- "$0")" && pwd)
if command -v python3 >/dev/null 2>&1; then PYTHON=python3; elif command -v python >/dev/null 2>&1; then PYTHON=python; else echo 'Python 3.10-3.13 is required.' >&2; exit 3; fi
exec "$PYTHON" -B "$SCRIPT_DIR/yandex_metrika.py" "$@"
