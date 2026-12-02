@echo off
setlocal
cd /d "%~dp0"
echo Open the local URL printed below in your browser.
call "%~dp0find_python.cmd"
if errorlevel 1 (
    pause
    exit /b 1
)
"%CHAT_PYTHON%" "%~dp0app.py" --local-backend --serve %*
pause
