$ErrorActionPreference = 'Stop'
Write-Host ''
Write-Host 'Family Health Hub - Import v1 Vault' -ForegroundColor Cyan
Write-Host 'This copies the old database and medical_files into the v2 vault. The old folder is not modified.'
Write-Host ''
$Old = Read-Host 'Paste the full path to your old Family Health Hub v1 folder'
$Old = $Old.Trim('"')
$OldDb = Join-Path $Old 'data\health.db'
$OldFiles = Join-Path $Old 'medical_files'
if (-not (Test-Path $OldDb)) { throw "Could not find $OldDb" }

$DataRoot = Join-Path $env:LOCALAPPDATA 'FamilyHealthHub'
$NewDb = Join-Path $DataRoot 'health.db'
$NewFiles = Join-Path $DataRoot 'medical_files'
New-Item -ItemType Directory -Force -Path $DataRoot,$NewFiles | Out-Null

if (Test-Path $NewDb) {
    $stamp = Get-Date -Format 'yyyyMMdd_HHmmss'
    $backup = Join-Path $DataRoot "health_before_v1_import_$stamp.db"
    Copy-Item $NewDb $backup -Force
    Write-Host "Backed up current v2 database to $backup" -ForegroundColor Yellow
}
Remove-Item ($NewDb + '-wal'), ($NewDb + '-shm') -Force -ErrorAction SilentlyContinue
Copy-Item $OldDb $NewDb -Force
if (Test-Path $OldFiles) { Copy-Item (Join-Path $OldFiles '*') $NewFiles -Recurse -Force -ErrorAction SilentlyContinue }

$InstallRoot = Join-Path $env:LOCALAPPDATA 'Programs\FamilyHealthHub'
$Py = Join-Path $InstallRoot '.venv\Scripts\python.exe'
if (-not (Test-Path $Py)) { throw 'Family Health Hub v2 must be installed first. Run INSTALL.cmd, then rerun this importer.' }
Push-Location $InstallRoot
try { & $Py (Join-Path $InstallRoot 'init_db.py') } finally { Pop-Location }
Write-Host ''
Write-Host 'v1 import and schema upgrade complete.' -ForegroundColor Green
Write-Host 'Open Family Health Hub and verify the people/documents before deleting or archiving the old folder.'
Read-Host 'Press Enter to close'
