@echo off
setlocal
where codex >nul 2>nul
if errorlevel 1 goto missing
set OPENAI_API_KEY=
set CODEX_API_KEY=
call codex login
if errorlevel 1 goto failed
call codex login status
pause
exit /b 0
:missing
echo Codex CLI was not found. Run INSTALL_CODEX.bat first, then reopen this window.
pause
exit /b 1
:failed
echo Codex login failed. Complete the official ChatGPT sign-in flow and try again.
pause
exit /b 1
