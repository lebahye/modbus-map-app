#!/bin/sh
# Update a source checkout, then start the app again. Surveys stay in the
# per-user data folder. If the new code does not import, the previous commit
# is restored.
cd "$(dirname "$0")" || exit 1

if [ -x .venv/bin/python ]; then
  PY=.venv/bin/python
elif [ -x .venv/Scripts/python.exe ]; then
  PY=.venv/Scripts/python.exe
elif command -v python3 >/dev/null 2>&1; then
  PY=python3
else
  PY=python
fi

"$PY" -m modbus_map.update_apply --apply
status=$?
if [ "$status" -ne 0 ]; then
  exit "$status"
fi
exec "$PY" run.py
