@echo off
title AI.Voice — http://127.0.0.1:8000
chcp 65001 >nul
rem AI.Voice — Windows launcher: starts the server and opens the browser.
powershell -NoProfile -ExecutionPolicy Bypass -File "%~dp0run.ps1"
if errorlevel 1 (
  echo.
  echo AI.Voice не запустился. Проверьте Python и .venv.
  pause
)
