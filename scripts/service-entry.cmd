@echo off
rem Entry point for the scheduled task running as xenarch-svc. Not for interactive use.
set "XENARCH_HOME=%ProgramData%\Xenarch"
rem service-env.cmd is written by install-service.ps1 (non-secret settings such as XENARCH_TOKEN_READERS).
if exist "%~dp0service-env.cmd" call "%~dp0service-env.cmd"
rem guest-env.cmd is written by build-golden-image.ps1 (agent VM address, known_hosts path).
if exist "%ProgramData%\Xenarch\guest-env.cmd" call "%ProgramData%\Xenarch\guest-env.cmd"
cd /d "%~dp0.."
"%~dp0..\.venv\Scripts\python.exe" -m xenarch.cli serve >> "%ProgramData%\Xenarch\logs\service.log" 2>&1
