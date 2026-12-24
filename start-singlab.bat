@echo off
cd /d "%~dp0"
if not exist .venv (py -3.11 -m venv .venv || python -m venv .venv)
call .venv\Scripts\activate.bat
python -m pip install -q -r backend\requirements.txt
start "SingLab Backend" cmd /k "cd /d %~dp0 && call .venv\Scripts\activate.bat && set "WATCHFILES_FORCE_POLLING=true" && python -m uvicorn backend.main:app --reload --reload-dir backend\app --host 127.0.0.1 --port 8001"
start "SingLab Frontend" cmd /k "cd /d %~dp0\frontend && npm install && npm run dev"
timeout /t 6 >nul
start http://localhost:5173
