@echo off
REM Builds dist\JARVIS.exe (single file) on Windows.
cd /d "%~dp0.."
where py >nul 2>nul && (set PY=py) || (set PY=python)
if not exist .venv (%PY% -m venv .venv || goto :err)
call .venv\Scripts\activate.bat
pip install -q -r requirements.txt pyinstaller || goto :err
pyinstaller --noconfirm --onefile --name JARVIS --collect-all webview --collect-all pystray --collect-all pythonnet --collect-all clr_loader --icon packaging\jarvis.ico --collect-submodules uvicorn --collect-submodules pypdf --collect-data docx --collect-submodules docx --add-data "jarvis_core\static;jarvis_core\static" --add-data "docs\requirements.json;docs" run_jarvis.py || goto :err
echo Done: dist\JARVIS.exe
pause
exit /b 0
:err
echo Build failed.
pause
