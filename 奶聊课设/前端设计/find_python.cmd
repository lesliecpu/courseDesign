@echo off
rem Prefer the nearest project environment; allow an explicit UI interpreter.
set "CHAT_PYTHON="
if defined SMARTCHAT_PYTHON (
    set "CHAT_PYTHON=%SMARTCHAT_PYTHON%"
    goto validate
)
set "CHAT_SEARCH=%~dp0"
:search
if exist "%CHAT_SEARCH%\.venv\Scripts\python.exe" (
    "%CHAT_SEARCH%\.venv\Scripts\python.exe" -c "from PySide6 import QtCore, QtWebSockets, QtWebEngineWidgets" >nul 2>&1
    if not errorlevel 1 (
        set "CHAT_PYTHON=%CHAT_SEARCH%\.venv\Scripts\python.exe"
        goto validate
    )
)
for %%I in ("%CHAT_SEARCH%\..") do set "CHAT_PARENT=%%~fI"
if /I "%CHAT_PARENT%"=="%CHAT_SEARCH%" goto fallback
set "CHAT_SEARCH=%CHAT_PARENT%"
goto search
:fallback
set "CHAT_PYTHON=python"
:validate
"%CHAT_PYTHON%" -c "from PySide6 import QtCore, QtWebSockets, QtWebEngineWidgets" >nul 2>&1
if errorlevel 1 (
    echo [ERROR] Python is missing or cannot load PySide6:
    echo "%CHAT_PYTHON%"
    echo Set SMARTCHAT_PYTHON to a Python executable with PySide6 installed.
    exit /b 1
)
echo Using Python: "%CHAT_PYTHON%"
exit /b 0
