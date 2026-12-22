@echo off
cd /d "%~dp0"
py -3.12 -m auto_mix %*
if errorlevel 1 pause
