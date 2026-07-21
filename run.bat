@echo off
chcp 65001 >nul
"%~dp0.venv\Scripts\python.exe" "%~dp0run.py" --ai %*
echo.
echo Done. Reload Obsidian (Ctrl+R) if the panel did not refresh.
