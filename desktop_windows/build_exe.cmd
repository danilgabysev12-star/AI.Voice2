@echo off
setlocal EnableExtensions
cd /d "%~dp0"
set "ROOT=%~dp0.."
set "PY="

rem --- pick the project interpreter (same one the backend uses) -------------
if exist "%ROOT%\.venv\Scripts\python.exe" set "PY=%ROOT%\.venv\Scripts\python.exe"
if not defined PY if exist "%ROOT%\..\.venv\Scripts\python.exe" set "PY=%ROOT%\..\.venv\Scripts\python.exe"
if not defined PY where py >nul 2>nul && for /f "delims=" %%I in ('py -3 -c "import sys;print(sys.executable)" 2^>nul') do set "PY=%%I"
if not defined PY (
  echo [AI.Voice] Python not found. Create the venv first: d_voice_app\start.bat
  exit /b 1
)
echo [AI.Voice] Python: %PY%

rem --- dependencies: persistent WebView profile needs pywebview + pythonnet --
"%PY%" -m pip install --no-cache-dir --index-url https://pypi.org/simple --upgrade pip
"%PY%" -m pip install --no-cache-dir --index-url https://pypi.org/simple pywebview pyinstaller pythonnet
if errorlevel 1 exit /b 1

rem --- one-file windowed shell: loads the official HTTPS app -----------------
echo [AI.Voice] Building AI.Voice.exe ...
"%PY%" -m PyInstaller --noconfirm --clean --onefile --windowed ^
  --name "AI.Voice" ^
  --icon "%ROOT%\client\src-tauri\icons\icon.ico" ^
  --collect-all webview --collect-all pythonnet --collect-all clr_loader ^
  --hidden-import clr ^
  main.py
if errorlevel 1 exit /b 1

if not exist "dist\AI.Voice.exe" (
  echo [AI.Voice] Build failed: dist\AI.Voice.exe is missing.
  exit /b 1
)

rem --- ship it to the desktop (replace the old build) -----------------------
copy /Y "dist\AI.Voice.exe" "%USERPROFILE%\Desktop\AI.Voice.exe" >nul
echo.
echo [AI.Voice] Done: %USERPROFILE%\Desktop\AI.Voice.exe
echo Profile (login must survive a restart): %%USERPROFILE%%\.aivoice_profile
endlocal
