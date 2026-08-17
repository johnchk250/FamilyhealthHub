$ErrorActionPreference = 'Stop'
$ProgressPreference = 'SilentlyContinue'

Write-Host ''
Write-Host 'Family Health Hub 2.3 - Local Desktop Install' -ForegroundColor Cyan
Write-Host 'This installs the app for the current Windows user. Your health data is stored separately under LocalAppData.'
Write-Host ''

$Source = Split-Path -Parent $MyInvocation.MyCommand.Path
$InstallRoot = Join-Path $env:LOCALAPPDATA 'Programs\FamilyHealthHub'
$DataRoot = Join-Path $env:LOCALAPPDATA 'FamilyHealthHub'

function Resolve-Python {
    $candidates = @(
        (Join-Path $env:LOCALAPPDATA 'Programs\Python\Python312\python.exe'),
        (Join-Path $env:LOCALAPPDATA 'Programs\Python\Python313\python.exe')
    )
    foreach ($p in $candidates) { if (Test-Path $p) { return $p } }

    $py = Get-Command py.exe -ErrorAction SilentlyContinue
    if ($py) {
        foreach ($v in @('3.12','3.13')) {
            try {
                $resolved = & $py.Source "-$v" -c "import sys; print(sys.executable)" 2>$null
                if ($LASTEXITCODE -eq 0 -and $resolved -and (Test-Path $resolved.Trim())) { return $resolved.Trim() }
            } catch {}
        }
    }

    $python = Get-Command python.exe -ErrorAction SilentlyContinue
    if ($python) {
        try {
            $ok = & $python.Source -c "import sys; print(int(sys.version_info >= (3,12)))" 2>$null
            if ($ok -eq '1') { return $python.Source }
        } catch {}
    }

    return $null
}

$Python = Resolve-Python
if (-not $Python) {
    $winget = Get-Command winget.exe -ErrorAction SilentlyContinue
    if (-not $winget) { throw 'Python 3.12+ was not found, and WinGet is unavailable. Install Python 3.12 from python.org, then run this installer again.' }
    Write-Host 'Installing Python 3.12 for this user...' -ForegroundColor Yellow
    & $winget.Source install --id Python.Python.3.12 -e --scope user --accept-package-agreements --accept-source-agreements
    if ($LASTEXITCODE -ne 0) { throw 'Python installation did not complete successfully.' }
    $Python = Resolve-Python
    if (-not $Python) { throw 'Python was installed but could not yet be located. Close this window, reopen it, and run INSTALL.cmd again.' }
}

Write-Host "Python: $Python"

New-Item -ItemType Directory -Force -Path $InstallRoot | Out-Null
New-Item -ItemType Directory -Force -Path $DataRoot | Out-Null

# Replace only application code. User data lives outside this directory and is untouched.
$sourceResolved = [System.IO.Path]::GetFullPath($Source).TrimEnd('\')
$installResolved = [System.IO.Path]::GetFullPath($InstallRoot).TrimEnd('\')
if ($sourceResolved -ne $installResolved) {
    Get-ChildItem -LiteralPath $InstallRoot -Force -ErrorAction SilentlyContinue | Where-Object { $_.Name -ne '.venv' } | Remove-Item -Recurse -Force -ErrorAction SilentlyContinue
    $items = Get-ChildItem -LiteralPath $Source -Force | Where-Object {
        $_.Name -notin @('.venv','.buildvenv','build','dist','__pycache__','user_data')
    }
    foreach ($item in $items) {
        Copy-Item -LiteralPath $item.FullName -Destination $InstallRoot -Recurse -Force
    }
} else {
    Write-Host 'Installer is already running from the installed application folder; keeping application files in place.'
}

$Venv = Join-Path $InstallRoot '.venv'
$VenvPython = Join-Path $Venv 'Scripts\python.exe'
$VenvPythonw = Join-Path $Venv 'Scripts\pythonw.exe'
if (-not (Test-Path $VenvPython)) {
    Write-Host 'Creating private application environment...'
    & $Python -m venv $Venv
}

Write-Host 'Installing desktop dependencies...'
& $VenvPython -m pip install --disable-pip-version-check --upgrade pip
& $VenvPython -m pip install --disable-pip-version-check -r (Join-Path $InstallRoot 'requirements.txt')
if ($LASTEXITCODE -ne 0) { throw 'Python dependency installation failed.' }

Write-Host 'Initializing / upgrading the local vault...'
Push-Location $InstallRoot
try { & $VenvPython (Join-Path $InstallRoot 'init_db.py') } finally { Pop-Location }

# Desktop and Start Menu shortcuts launch pythonw, so no command prompt appears during normal use.
$Shell = New-Object -ComObject WScript.Shell
$Desktop = [Environment]::GetFolderPath('Desktop')
$StartMenu = Join-Path $env:APPDATA 'Microsoft\Windows\Start Menu\Programs'
$Icon = Join-Path $InstallRoot 'FamilyHealthHub.ico'
foreach ($ShortcutPath in @((Join-Path $Desktop 'Family Health Hub.lnk'), (Join-Path $StartMenu 'Family Health Hub.lnk'))) {
    $s = $Shell.CreateShortcut($ShortcutPath)
    $s.TargetPath = $VenvPythonw
    $s.Arguments = '"' + (Join-Path $InstallRoot 'desktop.py') + '"'
    $s.WorkingDirectory = $InstallRoot
    $s.Description = 'Private local-first family health intelligence workspace'
    if (Test-Path $Icon) { $s.IconLocation = $Icon + ',0' }
    $s.Save()
}

Write-Host ''
Write-Host 'Installed successfully.' -ForegroundColor Green
Write-Host "Application: $InstallRoot"
Write-Host "Private vault: $DataRoot"
Write-Host ''
Write-Host 'AI is optional. Run SETUP_AI_COMPACT.cmd once if you want local AI document extraction and Ask Health Hub.' -ForegroundColor Cyan
Write-Host ''

$answer = Read-Host 'Launch Family Health Hub now? (Y/n)'
if ([string]::IsNullOrWhiteSpace($answer) -or $answer -match '^[Yy]') {
    Start-Process -FilePath $VenvPythonw -ArgumentList ('"' + (Join-Path $InstallRoot 'desktop.py') + '"') -WorkingDirectory $InstallRoot
}
