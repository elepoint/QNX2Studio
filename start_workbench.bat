@echo off
rem Start the QNX2Studio API (port 8000) and the web UI (port 5173).
setlocal
cd /d "%~dp0"
if not exist ".venv\Scripts\python.exe" (
  echo Create the virtual environment first. See README.md, "Quick start".
  exit /b 1
)
if not exist "host\frontend\node_modules" (
  pushd host\frontend
  call npm.cmd ci
  popd
)
start "QNX2Studio API" cmd /k ".venv\Scripts\python.exe -m uvicorn app.main:app --app-dir host/backend --host 127.0.0.1 --port 8000"
start "QNX2Studio UI" cmd /k "cd /d host\frontend && npm.cmd run dev"
echo Open http://127.0.0.1:5173
