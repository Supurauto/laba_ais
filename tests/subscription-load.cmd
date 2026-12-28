@echo off
powershell -NoProfile -ExecutionPolicy Bypass -File "%~dp0subscription-load.ps1" %*
exit /b %errorlevel%
