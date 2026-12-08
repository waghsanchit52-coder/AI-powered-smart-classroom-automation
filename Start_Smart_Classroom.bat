@echo off
setlocal
cd /d "%~dp0"

set "PY_EXE=python"
if exist "..\.venv\Scripts\python.exe" (
    set "PY_EXE=..\.venv\Scripts\python.exe"
) else if exist ".venv\Scripts\python.exe" (
    set "PY_EXE=.venv\Scripts\python.exe"
)

echo Starting Smart Classroom 2.0 (Production Server)...
echo Opening http://127.0.0.1:5000 in 3 seconds...
start "" cmd /c "timeout /t 3 /nobreak >nul && start http://127.0.0.1:5000"
"%PY_EXE%" wsgi.py
endlocal
