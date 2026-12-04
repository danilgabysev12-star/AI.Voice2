# AI.Voice — one-click local start (Windows)
# Starts the server on http://127.0.0.1:8000 and opens the browser.
$ErrorActionPreference = "Stop"
$root = Split-Path -Parent $MyInvocation.MyCommand.Path
$url = "http://127.0.0.1:8000"
$python = Join-Path $root ".venv\Scripts\python.exe"
$parentPython = Join-Path (Split-Path -Parent $root) ".venv\Scripts\python.exe"
$requirements = Join-Path $root "requirements.txt"

Write-Host ""
Write-Host "  AI.Voice by AI.Voice" -ForegroundColor Magenta
Write-Host "  $url" -ForegroundColor Cyan
Write-Host "  Stop: Ctrl+C" -ForegroundColor DarkGray
Write-Host ""

# Already running? Just open the app.
try {
    $health = Invoke-WebRequest -Uri "$url/api/health" -UseBasicParsing -TimeoutSec 2
    if ($health.StatusCode -eq 200) {
        Write-Host "  Сервер уже запущен — открываю браузер." -ForegroundColor Green
        Start-Process $url
        Start-Sleep -Seconds 1
        exit 0
    }
} catch { }

if (-not (Test-Path $python)) {
    if (Test-Path $parentPython) {
        $python = $parentPython
    } else {
        Write-Host "Creating $root\.venv ..." -ForegroundColor Cyan
        python -m venv (Join-Path $root ".venv")
        $python = Join-Path $root ".venv\Scripts\python.exe"
        & $python -m pip install --index-url https://pypi.org/simple --upgrade pip
        & $python -m pip install --index-url https://pypi.org/simple -r $requirements
    }
}

# Open the browser once uvicorn answers (max ~40 s), without blocking the server.
Start-Job -ScriptBlock {
    param($target)
    for ($i = 0; $i -lt 40; $i++) {
        Start-Sleep -Milliseconds 700
        try {
            $r = Invoke-WebRequest -Uri "$target/api/health" -UseBasicParsing -TimeoutSec 2
            if ($r.StatusCode -eq 200) { Start-Process $target; break }
        } catch { }
    }
} -ArgumentList $url | Out-Null

$env:PYTHONPATH = Join-Path $root "backend"
Set-Location $root
& $python -m uvicorn app.main:app --app-dir (Join-Path $root "backend") --host 127.0.0.1 --port 8000
