@echo off
setlocal
where npm.cmd >nul 2>nul
if errorlevel 1 goto missing
call npm.cmd install -g @openai/codex
if errorlevel 1 goto failed
call codex --version
echo Next: run LOGIN_CODEX.bat and sign in with ChatGPT.
pause
exit /b 0
:missing
echo Node.js with npm is required for this installer.
echo Install Node.js LTS, reopen this folder, then run INSTALL_CODEX.bat again.
echo Or use the official Codex CLI installer: https://developers.openai.com/codex/cli
pause
exit /b 1
:failed
echo Codex installation failed. See the error above.
pause
exit /b 1
