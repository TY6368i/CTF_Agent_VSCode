@echo off
setlocal
cd /d "%~dp0"
if exist ".venv\Scripts\python.exe" (
    ".venv\Scripts\python.exe" -X utf8 chat_cli.py
    goto done
)
py -3.12 -V >nul 2>nul
if errorlevel 1 goto python311
py -3.12 -X utf8 chat_cli.py
goto done
:python311
py -3.11 -X utf8 chat_cli.py
:done
if not errorlevel 1 exit /b 0
echo See the error above. The chat requires Python 3.11 or 3.12 and a signed-in Codex CLI.
pause
exit /b 1
