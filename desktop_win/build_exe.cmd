@echo off
setlocal EnableExtensions
cd /d "%~dp0"
set "ROOT=%~dp0.."
set "PY="
if exist "%ROOT%\.venv\Scripts\python.exe" set "PY=%ROOT%\.venv\Scripts\python.exe"
if not defined PY if exist "%ROOT%\..\.venv\Scripts\python.exe" set "PY=%ROOT%\..\.venv\Scripts\python.exe"
if not defined PY (
  echo [Voice.AI] Python venv not found. Run d_voice_app\start.bat first.
  exit /b 1
)

"%PY%" -m pip install --index-url https://pypi.org/simple --upgrade pip
"%PY%" -m pip install --index-url https://pypi.org/simple -r "%ROOT%\requirements.txt" pywebview pyinstaller
if errorlevel 1 exit /b 1

echo [Voice.AI] Building VoiceAI.exe ...
"%PY%" -m PyInstaller --noconfirm --clean --onefile --windowed ^
  --name VoiceAI ^
  --icon "%ROOT%\client\src-tauri\icons\icon.ico" ^
  --paths "%ROOT%\backend" ^
  --add-data "%ROOT%\backend\app;backend\app" ^
  --add-data "%ROOT%\backend\sip_config.json;backend" ^
  --add-data "%ROOT%\client\web;client\web" ^
  --collect-all uvicorn --collect-all fastapi --collect-all starlette ^
  --collect-all pydantic --collect-all passlib --collect-all bcrypt ^
  --collect-all aiosqlite --collect-all edge_tts --collect-all webview ^
  --hidden-import app.main --hidden-import app.routers.verification ^
  desktop_app.py
if errorlevel 1 exit /b 1

if not exist "%ROOT%\downloads" mkdir "%ROOT%\downloads"
copy /Y "dist\VoiceAI.exe" "%ROOT%\downloads\VoiceAI.exe" >nul
echo.
echo [Voice.AI] Done: %ROOT%\downloads\VoiceAI.exe
echo Cloud build: set VOICEAI_APP_URL=https://your-api.onrender.com before building.
endlocal
