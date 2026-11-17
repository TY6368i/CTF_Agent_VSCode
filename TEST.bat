@echo off
setlocal
cd /d "%~dp0"
if not exist ".venv\Scripts\python.exe" goto missing
".venv\Scripts\python.exe" -m unittest discover -s tests -v
if errorlevel 1 goto failed
".venv\Scripts\python.exe" -m compileall -q app.py desktop_agent
if errorlevel 1 goto failed
echo Tests passed. These tests do not exercise a real Windows desktop or model account.
pause
exit /b 0
:missing
echo Run START.bat once to prepare the Python environment.
pause
exit /b 1
:failed
echo Tests failed. See the output above.
pause
exit /b 1
