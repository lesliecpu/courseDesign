@echo off
setlocal
cd /d "%~dp0"
call "%~dp0find_python.cmd"
if errorlevel 1 (
    pause
    exit /b 1
)
"%CHAT_PYTHON%" "%~dp0app.py" --local-backend %*
if errorlevel 1 pause
