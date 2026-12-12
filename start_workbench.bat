@echo off
rem Start the QNX2Studio API (port 8000) and web UI (port 5173) in one window.
setlocal
cd /d "%~dp0"
if not exist ".venv\Scripts\python.exe" (
  echo Create the virtual environment first. See README.md, "Quick start".
  exit /b 1
)
".venv\Scripts\python.exe" scripts\workbench.py %*
exit /b %errorlevel%
