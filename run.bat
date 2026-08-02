@echo off
cd /d "%~dp0"
python pocket_viewer.py
if errorlevel 1 pause
