@echo off
rem One-time setup: Python environment, vision model, dashboard build, Desktop shortcut.
rem Needs: uv (https://docs.astral.sh/uv), Node.js, FFmpeg and Ollama on PATH.
rem
rem The runtime lives in %USERPROFILE%\.local-video-intelligence, not in AppData and not in this folder:
rem   - this folder is synced by OneDrive (a 3 GB environment does not belong there)
rem   - sandboxed apps (the Claude desktop app, for example) silently redirect anything they write under
rem     AppData into their own private storage, where a normal double-click cannot find it.
setlocal
set "RT=%USERPROFILE%\.local-video-intelligence"
set "VENV=%RT%\venv"
set "UV_PYTHON_INSTALL_DIR=%RT%\python"

echo [1/5] Python 3.12 environment in %RT%
uv python install 3.12
set "PY="
for /d %%d in ("%RT%\python\cpython-3.12.*") do if exist "%%d\python.exe" set "PY=%%d\python.exe"
if not defined PY goto :fail
if not exist "%VENV%\Scripts\python.exe" uv venv "%VENV%" --python "%PY%" || goto :fail

echo [2/5] Python packages
uv pip install --python "%VENV%\Scripts\python.exe" --link-mode copy -r "%~dp0backend\requirements.txt" || goto :fail

echo [3/5] Vision model (about 6 GB, skipped if already installed)
ollama pull qwen2.5vl:7b || echo Could not pull the model now. The app downloads it on the first analysis.

echo [4/5] Dashboard
cd /d "%~dp0frontend"
call npm install || goto :fail
call npm run build || goto :fail

echo [5/5] Desktop shortcut
powershell -NoProfile -ExecutionPolicy Bypass -File "%~dp0create-shortcut.ps1" || goto :fail

echo.
echo Setup finished. Open "Local Video Intelligence AI" from the Desktop, or run start.bat.
pause
exit /b 0

:fail
echo.
echo Setup failed. See the message above.
pause
exit /b 1
