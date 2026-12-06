@echo off
setlocal EnableExtensions
cd /d "%~dp0"
set "ROOT=%~dp0.."
set "PY="
if exist "%ROOT%\.venv\Scripts\python.exe" set "PY=%ROOT%\.venv\Scripts\python.exe"
if not defined PY if exist "%ROOT%\..\.venv\Scripts\python.exe" set "PY=%ROOT%\..\.venv\Scripts\python.exe"
if not defined PY (
  echo [AI.Voice] Python venv not found. Run d_voice_app\start.bat first.
  exit /b 1
)

"%PY%" -m pip install --index-url https://pypi.org/simple --upgrade pip
"%PY%" -m pip install --index-url https://pypi.org/simple -r "%ROOT%\requirements.txt" pyinstaller
if errorlevel 1 exit /b 1

echo [AI.Voice] Building AI.Voice.exe ...
"%PY%" -m PyInstaller --noconfirm --clean --onefile --windowed ^
  --name "AI.Voice" ^
  --icon "%ROOT%\desktop_win\app_icon.ico" ^
  --paths "%ROOT%\backend" ^
  --add-data "%ROOT%\backend\app;backend\app" ^
  --add-data "%ROOT%\backend\sip_config.json;backend" ^
  --add-data "%ROOT%\client\web;client\web" ^
  --collect-all uvicorn --collect-all fastapi --collect-all starlette ^
  --collect-all pydantic --collect-all passlib --collect-all bcrypt ^
  --collect-all aiosqlite --collect-all edge_tts ^
  --hidden-import app.main --hidden-import app.routers.verification ^
  desktop_app.py
if errorlevel 1 exit /b 1

if not exist "%ROOT%\downloads" mkdir "%ROOT%\downloads"
copy /Y "dist\AI.Voice.exe" "%ROOT%\downloads\AI.Voice.exe" >nul
copy /Y "dist\AI.Voice.exe" "%USERPROFILE%\Desktop\AI.Voice.exe" >nul
copy /Y "dist\AI.Voice.exe" "D:\AI.Voice.exe" >nul
echo.
echo [AI.Voice] Done:
echo   %ROOT%\downloads\AI.Voice.exe
echo   %USERPROFILE%\Desktop\AI.Voice.exe
echo   D:\AI.Voice.exe
echo Cloud build: set VOICEAI_APP_URL=https://your-api.onrender.com before building.
echo Local build: launchable from USB, no internet needed.
endlocal
