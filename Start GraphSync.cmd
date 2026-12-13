@echo off
if exist "%~dp0release.json" (
    if not exist "%~dp0runtime\python\pythonw.exe" (
        echo Extract the complete GraphSync ZIP to a writable folder.
        pause
        exit /b 1
    )
    start "" "%~dp0runtime\python\pythonw.exe" -I -B "%~dp0scripts\desktop.py"
    exit /b 0
)
if not exist "%~dp0backend\.venv\Scripts\pythonw.exe" (
    echo Install GraphSync dependencies first. See README.md.
    pause
    exit /b 1
)
start "" "%~dp0backend\.venv\Scripts\pythonw.exe" -B "%~dp0scripts\desktop.py"
