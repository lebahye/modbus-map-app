@echo off
setlocal
cd /d "%~dp0"

if exist .venv\Scripts\python.exe (
  set PY=.venv\Scripts\python.exe
) else (
  set PY=python
)

"%PY%" -m modbus_map.update_apply --apply
if errorlevel 1 exit /b %errorlevel%
"%PY%" run.py
