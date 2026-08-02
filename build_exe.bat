@echo off
cd /d "%~dp0"

python -m pip show pyinstaller >nul 2>&1
if errorlevel 1 (
    echo Installing PyInstaller...
    python -m pip install pyinstaller || goto :error
)

echo Building DesktopViewerForPocket.exe...
python -m PyInstaller --onefile --windowed --name DesktopViewerForPocket --icon app_icon.ico --add-data "app_icon.ico;." --add-data "VERSION;." pocket_viewer.py || goto :error

echo.
echo Done. Exe is at dist\DesktopViewerForPocket.exe
echo API keys are entered via the app's Settings dialog on first run and
echo stored per-user in %%APPDATA%%\DesktopViewerForPocket\ - nothing to copy manually.
pause
exit /b 0

:error
echo Build failed.
pause
exit /b 1
