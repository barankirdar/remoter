@echo off
cd /d "%~dp0"
powershell.exe -NoProfile -File "%~dp0Start-Remoter.ps1" -Project . -Config .\.remoter-local
echo.
echo Remoter stopped. Press any key to close this window.
pause >nul
