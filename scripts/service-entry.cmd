@echo off
rem Entry point for the scheduled task running as xenarch-svc. Not for interactive use.
set "XENARCH_HOME=%ProgramData%\Xenarch"
cd /d "%~dp0.."
"%~dp0..\.venv\Scripts\python.exe" -m xenarch.cli serve >> "%ProgramData%\Xenarch\logs\service.log" 2>&1
