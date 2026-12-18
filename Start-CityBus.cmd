@echo off
setlocal
cd /d "%~dp0"
title CityBus Tracker
if not exist ".venv\Scripts\python.exe" (
    echo Python environment missing. Follow the setup in README.md.
    pause
    exit /b 1
)
".venv\Scripts\python.exe" -m tools.start_citybus %*
if errorlevel 1 (
    echo CityBus could not start. See the error above.
    pause
    exit /b 1
)
