@echo off
if exist "%~dp0release.json" (
    start "" "%~dp0runtime\python\pythonw.exe" -I -B "%~dp0scripts\desktop.py" --stop
    exit /b 0
)
start "" "%~dp0backend\.venv\Scripts\pythonw.exe" -B "%~dp0scripts\desktop.py" --stop
