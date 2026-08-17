$ErrorActionPreference = 'Stop'
$ProgressPreference = 'SilentlyContinue'

$LlamaRuntimeRoot = Join-Path $env:LOCALAPPDATA 'FamilyHealthHub\llama.cpp'
$LlamaZipUrl = 'https://github.com/ggml-org/llama.cpp/releases/download/b10369/llama-b10369-bin-win-vulkan-x64.zip'
$LlamaCpuZipUrl = 'https://github.com/ggml-org/llama.cpp/releases/download/b10369/llama-b10369-bin-win-cpu-x64.zip'
# WinGet publishes the Vulkan build; the CPU x64 build is also a valid
# official fallback for machines where the Vulkan asset cannot be fetched.
$LlamaZipSha256 = @(
    '862d0c017b6fcc3d8541bad0da051f535550b16fba162a5d94dadd754c5a07b7', # Vulkan x64
    'c18ad6aa9cef9d119e957472d71e34eb5183848eb9c57f51647fd18692a456c7', # CPU x64
    '1fef77a8b7742485c3f9f0acd16b68330ca9d5f447b73eb80d32862e4b2c7cfa'  # Vulkan x64 refreshed asset
)

Write-Host ''
Write-Host 'Family Health Hub - Compact Local AI Setup' -ForegroundColor Cyan
Write-Host 'Models are downloaded once, then normal AI use is local/offline.'
Write-Host ''

function Find-LlamaServer {
    foreach ($name in @('llama-server.exe','llama-server','llama.exe','llama')) {
        $cmd = Get-Command $name -ErrorAction SilentlyContinue
        if ($cmd) { return @{ Path=$cmd.Source; Unified=($name -match '^llama(\.exe)?$') } }
    }

    # Also find a portable runtime installed under the user's app data.
    if (Test-Path $LlamaRuntimeRoot) {
        foreach ($name in @('llama-server.exe','llama.exe')) {
            $local = Get-ChildItem -LiteralPath $LlamaRuntimeRoot -Filter $name -File -Recurse -ErrorAction SilentlyContinue | Select-Object -First 1
            if ($local) { return @{ Path=$local.FullName; Unified=($name -eq 'llama.exe') } }
        }
    }
    return $null
}

function Add-UserPath([string]$Directory) {
    $userPath = [Environment]::GetEnvironmentVariable('Path', 'User')
    $entries = @($userPath -split ';' | Where-Object { $_ })
    if ($entries -notcontains $Directory) {
        [Environment]::SetEnvironmentVariable('Path', (($entries + $Directory) -join ';'), 'User')
    }
    if (($env:PATH -split ';') -notcontains $Directory) { $env:PATH = "$Directory;$env:PATH" }
}

function Install-PortableLlama([string]$ZipPath) {
    if (-not (Test-Path -LiteralPath $ZipPath -PathType Leaf)) {
        throw "llama.cpp ZIP was not found: $ZipPath"
    }

    $actualHash = (Get-FileHash -LiteralPath $ZipPath -Algorithm SHA256).Hash.ToLowerInvariant()
    if ($LlamaZipSha256 -notcontains $actualHash) {
        throw "The llama.cpp ZIP checksum does not match a supported official package. Expected Vulkan or CPU x64 build, got $actualHash."
    }

    Write-Host "Installing portable llama.cpp from $ZipPath..." -ForegroundColor Yellow
    $staging = Join-Path $env:TEMP ("FamilyHealthHub-llama-" + [guid]::NewGuid().ToString('N'))
    try {
        New-Item -ItemType Directory -Force -Path $staging | Out-Null
        Expand-Archive -LiteralPath $ZipPath -DestinationPath $staging -Force
        $stagedRuntime = Get-ChildItem -LiteralPath $staging -Filter 'llama-server.exe' -File -Recurse -ErrorAction SilentlyContinue | Select-Object -First 1
        if (-not $stagedRuntime) {
            $stagedRuntime = Get-ChildItem -LiteralPath $staging -Filter 'llama.exe' -File -Recurse -ErrorAction SilentlyContinue | Select-Object -First 1
        }
        if (-not $stagedRuntime) {
            throw "The ZIP does not contain llama-server.exe or llama.exe: $ZipPath"
        }

        # Replace the previous backend as one complete package, avoiding
        # stale CPU/Vulkan DLLs being mixed during an upgrade.
        $dataRoot = [IO.Path]::GetFullPath((Join-Path $env:LOCALAPPDATA 'FamilyHealthHub')).TrimEnd('\') + '\'
        $runtimeRoot = [IO.Path]::GetFullPath($LlamaRuntimeRoot)
        if (-not $runtimeRoot.StartsWith($dataRoot, [StringComparison]::OrdinalIgnoreCase)) {
            throw "Unsafe llama.cpp installation path: $runtimeRoot"
        }
        if (Test-Path -LiteralPath $LlamaRuntimeRoot) { Remove-Item -LiteralPath $LlamaRuntimeRoot -Recurse -Force }
        New-Item -ItemType Directory -Force -Path $LlamaRuntimeRoot | Out-Null
        Get-ChildItem -LiteralPath $staging -Force | Copy-Item -Destination $LlamaRuntimeRoot -Recurse -Force
    } finally {
        if (Test-Path -LiteralPath $staging) { Remove-Item -LiteralPath $staging -Recurse -Force -ErrorAction SilentlyContinue }
    }
    $runtime = Find-LlamaServer
    if (-not $runtime) {
        throw "The ZIP does not contain llama-server.exe or llama.exe: $ZipPath"
    }
    Add-UserPath (Split-Path -Parent $runtime.Path)
    Write-Host "Portable runtime installed: $($runtime.Path)" -ForegroundColor Green
}

function Find-LocalLlamaZip {
    $candidates = @()
    if ($env:LLAMA_CPP_ZIP) { $candidates += $env:LLAMA_CPP_ZIP }
    $candidates += (Join-Path $PSScriptRoot 'llama.cpp.zip')
    $candidates += (Join-Path $PSScriptRoot 'llama-b10369-bin-win-vulkan-x64.zip')
    foreach ($candidate in $candidates) {
        if ($candidate -and (Test-Path -LiteralPath $candidate -PathType Leaf)) { return (Resolve-Path -LiteralPath $candidate).Path }
    }
    return $null
}

$localZip = Find-LocalLlamaZip
if ($localZip) {
    # A local ZIP is an explicit install/upgrade request. This must run even
    # when an older CPU or Vulkan runtime is already on PATH.
    Install-PortableLlama $localZip
    $llama = Find-LlamaServer
} else {
    $llama = Find-LlamaServer
}

if (-not $llama) {
    $winget = Get-Command winget.exe -ErrorAction SilentlyContinue
    if (-not $winget) { throw 'WinGet is unavailable. Download the official llama.cpp ZIP, place it beside this script as llama.cpp.zip, and rerun this script.' }
    Write-Host 'Installing llama.cpp through WinGet...' -ForegroundColor Yellow
    & $winget.Source install --id ggml.llamacpp --exact --source winget --scope user --accept-package-agreements --accept-source-agreements
    if ($LASTEXITCODE -ne 0) {
        Write-Host ''
        Write-Host "WinGet could not download llama.cpp (exit code $LASTEXITCODE)." -ForegroundColor Red
        Write-Host 'Download either official ZIP, then enter its full path below:' -ForegroundColor Yellow
        Write-Host "Vulkan x64: $LlamaZipUrl" -ForegroundColor Cyan
        Write-Host "CPU x64:    $LlamaCpuZipUrl" -ForegroundColor Cyan
        $localZip = Read-Host 'ZIP path (press Enter to cancel)'
        if (-not [string]::IsNullOrWhiteSpace($localZip)) {
            Install-PortableLlama $localZip.Trim('"')
        } else {
            throw 'llama.cpp installation was cancelled. The official ZIP can be placed beside this script as llama.cpp.zip.'
        }
    }
    # WinGet command links normally live here and may not be reflected in the current process yet.
    $linkDir = Join-Path $env:LOCALAPPDATA 'Microsoft\WinGet\Links'
    if (Test-Path $linkDir) { $env:PATH = "$linkDir;$env:PATH" }
    $llama = Find-LlamaServer
}

if (-not $llama) { throw 'llama.cpp was installed but its command is not visible yet. Close this window, reopen SETUP_AI_COMPACT.cmd, and it should continue.' }
Write-Host "Runtime: $($llama.Path)"

function Wait-Health([int]$Port, [int]$Seconds=900) {
    $deadline = (Get-Date).AddSeconds($Seconds)
    while ((Get-Date) -lt $deadline) {
        try {
            $r = Invoke-WebRequest -UseBasicParsing -TimeoutSec 2 -Uri "http://127.0.0.1:$Port/health"
            if ($r.StatusCode -ge 200 -and $r.StatusCode -lt 500) { return $true }
        } catch {}
        Start-Sleep -Milliseconds 700
    }
    return $false
}

function Prefetch-Model([string]$Label, [string]$Ref, [int]$Port) {
    Write-Host ''
    Write-Host "Preparing $Label" -ForegroundColor Yellow
    Write-Host "Model: $Ref"
    Write-Host 'The first run may spend several minutes downloading. Progress from llama.cpp is normal.'
    $args = @()
    if ($llama.Unified) { $args += 'serve' }
    $args += @('-hf', $Ref, '--host', '127.0.0.1', '--port', "$Port", '-c', '8192', '--jinja')
    $p = Start-Process -FilePath $llama.Path -ArgumentList $args -PassThru -NoNewWindow
    try {
        if (-not (Wait-Health -Port $Port -Seconds 1200)) {
            if ($p.HasExited) { throw "$Label failed to start. Exit code $($p.ExitCode)." }
            throw "$Label did not become ready within the setup timeout."
        }
        Write-Host "$Label is ready." -ForegroundColor Green
    } finally {
        if (-not $p.HasExited) { Stop-Process -Id $p.Id -Force -ErrorAction SilentlyContinue }
        Start-Sleep -Milliseconds 500
    }
}

Prefetch-Model 'MiniCPM5-1B text organizer' 'openbmb/MiniCPM5-1B-GGUF:Q4_K_M' 11500
Prefetch-Model 'MiniCPM-V 4.6 vision reader' 'openbmb/MiniCPM-V-4.6-gguf:Q4_K_M' 11501

# Enable AI in the installed vault if the app is installed.
$InstallRoot = Join-Path $env:LOCALAPPDATA 'Programs\FamilyHealthHub'
$Py = Join-Path $InstallRoot '.venv\Scripts\python.exe'
if (Test-Path $Py) {
    $code = @'
import sqlite3
from storage import DB_PATH
c=sqlite3.connect(DB_PATH)
c.execute("UPDATE ai_settings SET enabled=1, profile='compact', text_backend='llamacpp', text_base_url='http://127.0.0.1:11500/v1', text_model='openbmb/MiniCPM5-1B-GGUF:Q4_K_M', text_managed_ref='openbmb/MiniCPM5-1B-GGUF:Q4_K_M', vision_backend='llamacpp', vision_base_url='http://127.0.0.1:11501/v1', vision_model='openbmb/MiniCPM-V-4.6-gguf:Q4_K_M', vision_managed_ref='openbmb/MiniCPM-V-4.6-gguf:Q4_K_M', context_tokens=8192, auto_start=1 WHERE id=1")
c.commit()
print(DB_PATH)
'@
    Push-Location $InstallRoot
    try { $code | & $Py - } finally { Pop-Location }
}

Write-Host ''
Write-Host 'Compact local AI setup is complete.' -ForegroundColor Green
Write-Host 'Open Family Health Hub > Settings > AI and use Test Runtime if you want to verify it.'
Write-Host 'The app starts only the model it needs, so both models do not need to stay in RAM together.'
Write-Host ''
Read-Host 'Press Enter to close'
