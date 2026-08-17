$ErrorActionPreference = 'Stop'
$Root = Split-Path -Parent $MyInvocation.MyCommand.Path
$Venv = Join-Path $Root '.buildvenv'
$Py = Join-Path $Venv 'Scripts\python.exe'
if (-not (Test-Path $Py)) {
    $python = Get-Command py.exe -ErrorAction SilentlyContinue
    if ($python) { & $python.Source -3.12 -m venv $Venv }
    else { python -m venv $Venv }
}
& $Py -m pip install --upgrade pip
& $Py -m pip install -r (Join-Path $Root 'requirements-dev.txt')
Push-Location $Root
try {
    & $Py -m PyInstaller --noconfirm --clean --windowed --name FamilyHealthHub --icon FamilyHealthHub.ico --add-data 'static;static' desktop.py
} finally { Pop-Location }
Write-Host ''
Write-Host 'Build complete: dist\FamilyHealthHub\FamilyHealthHub.exe' -ForegroundColor Green
Write-Host 'Use the normal installer for day-to-day use unless you specifically want to package a standalone release.'
