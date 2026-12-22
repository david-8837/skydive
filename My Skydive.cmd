@echo off
title My Skydive
cd /d "%~dp0"
if exist ".venv\Scripts\pythonw.exe" (
    start "" ".venv\Scripts\pythonw.exe" -m freefall.my_skydive
) else (
    .venv\Scripts\python.exe -m freefall.my_skydive
)
