$ErrorActionPreference = 'Stop'
$ProgressPreference = 'SilentlyContinue'

$Root = Split-Path -Parent $MyInvocation.MyCommand.Path
$Venv = Join-Path $Root '.buildvenv'
$Py = Join-Path $Venv 'Scripts\python.exe'

Write-Host ''
Write-Host '===================================================' -ForegroundColor Cyan
Write-Host '   Building Windows Release (FamilyHealthHub.exe)   ' -ForegroundColor Cyan
Write-Host '===================================================' -ForegroundColor Cyan
Write-Host ''

function Resolve-Python {
    $candidates = @(
        (Join-Path $env:LOCALAPPDATA 'Programs\Python\Python314\python.exe'),
        (Join-Path $env:LOCALAPPDATA 'Programs\Python\Python313\python.exe'),
        (Join-Path $env:LOCALAPPDATA 'Programs\Python\Python312\python.exe'),
        'C:\Program Files\Python314\python.exe',
        'C:\Program Files\Python313\python.exe',
        'C:\Program Files\Python312\python.exe'
    )
    foreach ($p in $candidates) { if (Test-Path $p) { return $p } }

    $py = Get-Command py.exe -ErrorAction SilentlyContinue
    if ($py) {
        foreach ($v in @('3.14', '3.13', '3.12')) {
            try {
                $resolved = & $py.Source "-$v" -c "import sys; print(sys.executable)" 2>$null
                if ($LASTEXITCODE -eq 0 -and $resolved -and (Test-Path $resolved.Trim())) { return $resolved.Trim() }
            } catch {}
        }
    }

    $python = Get-Command python.exe -ErrorAction SilentlyContinue
    if ($python) {
        try {
            $ok = & $python.Source -c "import sys; print(int(sys.version_info >= (3,10)))" 2>$null
            if ($ok -eq '1') { return $python.Source }
        } catch {}
    }

    return $null
}

if (-not (Test-Path $Py)) {
    $PythonExe = Resolve-Python
    if (-not $PythonExe) {
        throw 'Python was not found. Please install Python 3.12+ from python.org or WinGet.'
    }
    Write-Host "Creating build virtual environment with $PythonExe..." -ForegroundColor Yellow
    & $PythonExe -m venv $Venv
    if ($LASTEXITCODE -ne 0 -or -not (Test-Path $Py)) {
        throw 'Failed to create build virtual environment.'
    }
}

Write-Host 'Ensuring build dependencies (PyInstaller, etc.)...' -ForegroundColor Yellow
& $Py -m pip install --disable-pip-version-check --upgrade pip
& $Py -m pip install --disable-pip-version-check -r (Join-Path $Root 'requirements-dev.txt')

Push-Location $Root
try {
    Write-Host 'Running PyInstaller bundle...' -ForegroundColor Yellow
    $icoPath = Join-Path $Root 'FamilyHealthHub.ico'
    $iconArg = if (Test-Path $icoPath) { @('--icon', 'FamilyHealthHub.ico') } else { @() }
    
    & $Py -m PyInstaller --noconfirm --clean --windowed --name FamilyHealthHub @iconArg --add-data 'static;static' desktop.py
    if ($LASTEXITCODE -ne 0) {
        throw "PyInstaller build failed with exit code $LASTEXITCODE"
    }
} finally {
    Pop-Location
}

$ExePath = Join-Path $Root 'dist\FamilyHealthHub\FamilyHealthHub.exe'
if (Test-Path $ExePath) {
    Write-Host ''
    Write-Host '===================================================' -ForegroundColor Green
    Write-Host ' Windows Release Build Succeeded!' -ForegroundColor Green
    Write-Host " Executable: $ExePath" -ForegroundColor Green
    Write-Host '===================================================' -ForegroundColor Green
} else {
    throw "Build completed but target executable was not found at $ExePath"
}
