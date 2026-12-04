@echo off
powershell.exe -NoLogo -NoProfile -ExecutionPolicy Bypass -File "%~dp0install.ps1" %*
set "YT_LOCAL_EXIT=%ERRORLEVEL%"
echo.
pause
exit /b %YT_LOCAL_EXIT%
