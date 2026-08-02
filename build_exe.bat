@echo off
cd /d "%~dp0"

python -m pip show pyinstaller >nul 2>&1
if errorlevel 1 (
    echo Installing PyInstaller...
    python -m pip install pyinstaller || goto :error
)

echo Building PocketViewer.exe...
python -m PyInstaller --onefile --windowed --name PocketViewer --icon app_icon.ico --add-data "app_icon.ico;." --add-data "VERSION;." pocket_viewer.py || goto :error

echo.
echo Done. Exe is at dist\PocketViewer.exe
echo API keys are entered via the app's Settings dialog on first run and
echo stored per-user in %%APPDATA%%\PocketViewer\ - nothing to copy manually.
pause
exit /b 0

:error
echo Build failed.
pause
exit /b 1
