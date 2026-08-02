@echo off
setlocal
cd /d "%~dp0"

set MAKEAPPX="C:\Program Files (x86)\Windows Kits\10\bin\10.0.26100.0\x64\makeappx.exe"
set SIGNTOOL="C:\Program Files (x86)\Windows Kits\10\bin\10.0.26100.0\x64\signtool.exe"

echo Building onedir PyInstaller output...
cd ..
python -m pip show pyinstaller >nul 2>&1
if errorlevel 1 python -m pip install pyinstaller
python -m PyInstaller --onedir --windowed --name PocketViewer --icon app_icon.ico --add-data "app_icon.ico;." --add-data "VERSION;." pocket_viewer.py || goto :error
cd msix

echo Assembling PackageFiles...
if exist PackageFiles rmdir /s /q PackageFiles
mkdir PackageFiles
xcopy /e /i /y "..\dist\PocketViewer\*" PackageFiles\ >nul || goto :error
copy /y AppxManifest.xml PackageFiles\AppxManifest.xml >nul || goto :error

echo Generating Store tile assets...
python generate_store_assets.py || goto :error

echo Packaging MSIX...
if exist PocketViewer.msix del PocketViewer.msix
%MAKEAPPX% pack /d PackageFiles /p PocketViewer.msix /o || goto :error

if exist PocketViewerDev.pfx (
    echo Signing with local dev cert...
    %SIGNTOOL% sign /fd SHA256 /a /f PocketViewerDev.pfx /p "PocketViewerTest123!" PocketViewer.msix || goto :error
    echo.
    echo Done: PocketViewer.msix ^(signed with local dev cert, for sideload testing only^)
) else (
    echo.
    echo Done: PocketViewer.msix ^(UNSIGNED - no PocketViewerDev.pfx found^)
    echo Sign with your real cert, or via Partner Center on submission.
)

pause
exit /b 0

:error
echo Build failed.
pause
exit /b 1
