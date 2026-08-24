$ErrorActionPreference = 'Stop'
$ProgressPreference = 'SilentlyContinue'

$Root = Split-Path -Parent $MyInvocation.MyCommand.Path

Write-Host ''
Write-Host '===================================================' -ForegroundColor Cyan
Write-Host '   Building Android APK Release                   ' -ForegroundColor Cyan
Write-Host '===================================================' -ForegroundColor Cyan
Write-Host ''

# 1. Locate Android SDK
$SdkCandidates = @(
    $env:ANDROID_HOME,
    $env:ANDROID_SDK_ROOT,
    (Join-Path $env:LOCALAPPDATA 'Android\Sdk'),
    'C:\Android\Sdk'
) | Where-Object { $_ -and (Test-Path $_) }

$AndroidSdk = if ($SdkCandidates.Count -gt 0) { $SdkCandidates[0] } else { $null }
if ($AndroidSdk) {
    $env:ANDROID_HOME = $AndroidSdk
    $env:ANDROID_SDK_ROOT = $AndroidSdk
    Write-Host "[OK] Android SDK detected at: $AndroidSdk" -ForegroundColor Green
} else {
    Write-Host "[WARN] Android SDK not detected in standard paths." -ForegroundColor Yellow
}

# 2. Locate Java / JDK
$JavaCandidates = @(
    $env:JAVA_HOME,
    'C:\Program Files\Android\Android Studio\jbr',
    'C:\Program Files\Java\jdk*',
    (Join-Path $env:LOCALAPPDATA 'Programs\Eclipse Adoptium\jdk*')
)

$JavaHome = $null
foreach ($cand in $JavaCandidates) {
    if ($cand -and (Test-Path $cand)) {
        $resolved = Get-Item $cand | Select-Object -First 1
        if ($resolved -and (Test-Path (Join-Path $resolved.FullName 'bin\java.exe'))) {
            $JavaHome = $resolved.FullName
            break
        }
    }
}

if ($JavaHome) {
    $env:JAVA_HOME = $JavaHome
    $env:PATH = "$JavaHome\bin;" + $env:PATH
    Write-Host "[OK] Java JDK detected at: $JavaHome" -ForegroundColor Green
} else {
    $javaCmd = Get-Command java.exe -ErrorAction SilentlyContinue
    if ($javaCmd) {
        Write-Host "[OK] java.exe found in PATH: $($javaCmd.Source)" -ForegroundColor Green
    } else {
        Write-Host "[WARN] Java JDK not found. Required for building Android APKs." -ForegroundColor Yellow
    }
}

# 3. Check for Android Build System
$AndroidDir = Join-Path $Root 'android'
$GradlewBat = Join-Path $AndroidDir 'gradlew.bat'
$BuildozerSpec = Join-Path $Root 'buildozer.spec'

if (Test-Path $GradlewBat) {
    Write-Host ''
    Write-Host "Building APK via Gradle in $AndroidDir..." -ForegroundColor Yellow
    Push-Location $AndroidDir
    try {
        & .\gradlew.bat assembleRelease
        if ($LASTEXITCODE -ne 0) {
            throw "Gradle assembleRelease failed with code $LASTEXITCODE"
        }
    } finally {
        Pop-Location
    }

    $ApkFiles = Get-ChildItem -Path (Join-Path $AndroidDir 'app\build\outputs\apk\release') -Filter '*.apk' -Recurse -ErrorAction SilentlyContinue
    if ($ApkFiles) {
        Write-Host ''
        Write-Host '===================================================' -ForegroundColor Green
        Write-Host ' Android APK Release Build Succeeded!' -ForegroundColor Green
        foreach ($apk in $ApkFiles) {
            Write-Host " APK: $($apk.FullName)" -ForegroundColor Green
        }
        Write-Host '===================================================' -ForegroundColor Green
    }
} elseif (Test-Path $BuildozerSpec) {
    Write-Host ''
    Write-Host 'Building APK via Buildozer...' -ForegroundColor Yellow
    $buildozerCmd = Get-Command buildozer -ErrorAction SilentlyContinue
    if ($buildozerCmd) {
        & buildozer android release
    } else {
        $wslCmd = Get-Command wsl.exe -ErrorAction SilentlyContinue
        if ($wslCmd) {
            & wsl buildozer android release
        } else {
            throw "Buildozer is not installed on Windows or in WSL. Run 'pip install buildozer' inside WSL or Linux environment."
        }
    }
} else {
    Write-Host ''
    Write-Host '---------------------------------------------------' -ForegroundColor Yellow
    Write-Host ' No Android project / buildozer configuration found.' -ForegroundColor Yellow
    Write-Host '---------------------------------------------------' -ForegroundColor Yellow
    Write-Host ' To build an Android APK for Family Health Hub:'
    Write-Host '  1) Briefcase (BeeWare):'
    Write-Host '     pip install briefcase'
    Write-Host '     briefcase create android'
    Write-Host '     briefcase build android'
    Write-Host '     briefcase package android --adhoc-sign'
    Write-Host ''
    Write-Host '  2) Gradle / Android Web Wrapper:'
    Write-Host '     Place your Android Studio wrapper project in the .\android folder'
    Write-Host '     with gradlew.bat, and this script will automatically build the release APK.'
    Write-Host ''
    Write-Host '  3) Buildozer (WSL/Linux):'
    Write-Host '     Create buildozer.spec and run under WSL.'
    Write-Host '---------------------------------------------------'
}
