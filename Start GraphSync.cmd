@echo off
if not exist "%~dp0backend\.venv\Scripts\pythonw.exe" (
    echo Install GraphSync dependencies first. See README.md.
    pause
    exit /b 1
)
start "" "%~dp0backend\.venv\Scripts\pythonw.exe" -B "%~dp0scripts\desktop.py"
