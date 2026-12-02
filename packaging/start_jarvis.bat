@echo off
REM Runs JARVIS from source on Windows (needs Python 3.10+ from python.org, "Add to PATH" ticked).
cd /d "%~dp0.."
where py >nul 2>nul && (set PY=py) || (set PY=python)
if not exist .venv (%PY% -m venv .venv || goto :err)
call .venv\Scripts\activate.bat
pip install -q -r requirements.txt || goto :err
set JARVIS_OPEN_BROWSER=1
python -m jarvis_core
pause
exit /b 0
:err
echo Setup failed. Is Python 3.10+ installed and on PATH?
pause
