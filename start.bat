@echo off
setlocal
cd /d "%~dp0"

where py >nul 2>&1 && (
  py -3 -m venv .venv
) || (
  python -m venv .venv
)
if errorlevel 1 (
  echo Python 3.11 or newer is required. Install it from https://www.python.org/downloads/windows/ and check "Add python.exe to PATH".
  exit /b 1
)

call .venv\Scripts\activate
python -m pip install -r requirements.txt
if errorlevel 1 exit /b 1
python run.py %*
