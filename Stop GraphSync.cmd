@echo off
start "" "%~dp0backend\.venv\Scripts\pythonw.exe" -B "%~dp0scripts\desktop.py" --stop
