@echo off
setlocal
cd /d "%~dp0"
title Samurai Server Manager - Windows build
where py >nul 2>nul
if errorlevel 1 (
  set "PY=python"
) else (
  set "PY=py -3"
)
%PY% --version
if errorlevel 1 goto failed
%PY% -m pip install pyinstaller
if errorlevel 1 goto failed
%PY% -m PyInstaller --noconfirm --clean --onefile --windowed --name SamuraiServerManager --icon Samurai.ico SamuraiServerManager.py
if errorlevel 1 goto failed
echo.
echo Standalone EXE built: dist\SamuraiServerManager.exe
pause
exit /b 0
:failed
echo.
echo Build failed. Install Python 3.10 or later, ensure pip is available, and retry.
pause
exit /b 1
