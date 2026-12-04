@echo off
rem Xenarch launcher (double-click). Runs start.ps1 as the current, non-elevated user.
powershell.exe -NoLogo -NoProfile -ExecutionPolicy Bypass -File "%~dp0start.ps1" %*
if errorlevel 1 pause
