@echo off
cd /d "%~dp0"
py -3 bot.py
if errorlevel 1 pause
