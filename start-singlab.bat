@echo off
cd /d "%~dp0"
if not exist .venv (py -3.11 -m venv .venv)
call .venv\Scripts\activate.bat
python -m pip install -r backend\requirements.txt
start "SingLab Backend" cmd /k "cd /d %~dp0 && call .venv\Scripts\activate.bat && python -m uvicorn backend.main:app --reload --host 0.0.0.0 --port 8001"
start "SingLab Frontend" cmd /k "cd /d %~dp0\frontend && npm install && npm run dev"
