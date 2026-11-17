@echo off
setlocal
cd /d "%~dp0"
if exist ".venv\Scripts\python.exe" goto ready
py -3.12 -m venv .venv
if not errorlevel 1 goto ready
py -3.11 -m venv .venv
if errorlevel 1 goto failed
:ready
".venv\Scripts\python.exe" bootstrap.py
if errorlevel 1 goto failed
".venv\Scripts\python.exe" app.py
if errorlevel 1 goto failed
exit /b 0
:failed
echo Setup or launch failed. Use Python 3.11 or 3.12. See README.md and the error above.
pause
exit /b 1
