@echo off
rem Opens Local Video Intelligence AI in its own desktop window (same as the Desktop shortcut).
setlocal
set "VENV=%USERPROFILE%\.local-video-intelligence\venv"
if not exist "%VENV%\Scripts\pythonw.exe" (
    echo The Python environment is missing. Run setup.bat first.
    pause
    exit /b 1
)
if not exist "%~dp0frontend\dist\index.html" (
    echo The dashboard has not been built. Run setup.bat first.
    pause
    exit /b 1
)
cd /d "%~dp0backend"
start "" "%VENV%\Scripts\pythonw.exe" -m app.desktop
