@echo off
cd /d "%~dp0"
where py >nul 2>nul
if errorlevel 1 (python SamuraiServerManager.py) else (py -3 SamuraiServerManager.py)
if errorlevel 1 pause
