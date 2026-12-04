# Run the security regression suite with the same interpreter as run.ps1.
$ErrorActionPreference = "Stop"
$root = Split-Path -Parent (Split-Path -Parent $MyInvocation.MyCommand.Path)
$python = Join-Path $root ".venv\Scripts\python.exe"
$parentPython = Join-Path (Split-Path -Parent $root) ".venv\Scripts\python.exe"
if (-not (Test-Path $python)) {
    if (Test-Path $parentPython) { $python = $parentPython }
    else { throw "Python venv not found. Run run.ps1 first." }
}
$env:PYTHONPATH = Join-Path $root "backend"
& $python -m pytest (Join-Path $root "backend\tests") -q
exit $LASTEXITCODE
