@echo off
rem cafepick: auth server (8071), partner A2A agents (8072/8073), API (8070), UI (8571)
cd /d "%~dp0"
set PYTHONUTF8=1
if not exist .venv\Scripts\python.exe (
  echo [setup] creating .venv ...
  py -3.15 -m venv .venv || exit /b 1
  .venv\Scripts\python -m pip install -r requirements.txt || exit /b 1
)
.venv\Scripts\python -c "import psycopg" >nul 2>nul
if errorlevel 1 (
  echo [setup] updating dependencies ...
  .venv\Scripts\python -m pip install -r requirements.txt || exit /b 1
)
if not exist eval\report.json .venv\Scripts\python -m eval.run_eval
start "cafepick AUTH" cmd /k ".venv\Scripts\python -m uvicorn app.security.aserver:app --port 8071"
start "cafepick BANK" cmd /k ".venv\Scripts\python -m uvicorn app.a2a.partners:bank_app --port 8072"
start "cafepick FRANCHISE" cmd /k ".venv\Scripts\python -m uvicorn app.a2a.partners:franchise_app --port 8073"
timeout /t 3 >nul
start "cafepick API" cmd /k ".venv\Scripts\python -m uvicorn app.main:app --port 8070"
timeout /t 5 >nul
start "cafepick UI" cmd /k ".venv\Scripts\python -m streamlit run ui\app.py --server.port 8571"
timeout /t 4 >nul
start http://localhost:8571
