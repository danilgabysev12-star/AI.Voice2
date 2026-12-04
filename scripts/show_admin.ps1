# Show the local SUPER_ADMIN login for a presentation.
$ErrorActionPreference = "Stop"
$root = Split-Path -Parent (Split-Path -Parent $MyInvocation.MyCommand.Path)
$python = Join-Path $root ".venv\Scripts\python.exe"
$parentPython = Join-Path (Split-Path -Parent $root) ".venv\Scripts\python.exe"
if (-not (Test-Path $python)) {
    if (Test-Path $parentPython) { $python = $parentPython }
    else { throw "Python venv not found. Run run.ps1 first." }
}
& $python (Join-Path $root "scripts\show_admin.py")
