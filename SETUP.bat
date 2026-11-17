@echo off
setlocal
cd /d "%~dp0"
set PYTHONUTF8=1
if exist ".venv\Scripts\python.exe" goto install
py -3.12 -m venv .venv
if not errorlevel 1 goto install
py -3.11 -m venv .venv
if errorlevel 1 goto failed
:install
".venv\Scripts\python.exe" bootstrap.py
if errorlevel 1 goto failed
echo Environment ready. Open CTF-Agent.code-workspace and press F5.
exit /b 0
:failed
echo Setup failed. Install Python 3.11 or 3.12 with the Windows py launcher.
exit /b 1

