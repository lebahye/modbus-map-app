#!/bin/sh
cd "$(dirname "$0")" || exit 1

if command -v python3 >/dev/null 2>&1; then
  PY=python3
elif command -v python >/dev/null 2>&1; then
  PY=python
else
  echo "Python 3.11 or newer is required."
  echo "macOS: install it from https://www.python.org/downloads/macos/ or with Homebrew (brew install python)."
  exit 1
fi

"$PY" -m venv .venv || exit 1
# shellcheck disable=SC1091
. .venv/bin/activate
python -m pip install -r requirements.txt || exit 1
exec python run.py "$@"
