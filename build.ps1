param([switch]$SkipAndroid, [switch]$SkipWindows)
$ErrorActionPreference = 'Stop'
Push-Location $PSScriptRoot
try {
    New-Item -ItemType Directory -Force -Path 'release' | Out-Null
    if (-not $SkipWindows) {
        if (-not (Test-Path '.venv/Scripts/python.exe')) { python -m venv .venv }
        & .venv/Scripts/python.exe -m pip install -r pc/requirements.txt
        if ($LASTEXITCODE -ne 0) { throw 'Dependency installation failed' }
        & .venv/Scripts/python.exe -m unittest discover -s pc -p 'test_*.py' -v
        if ($LASTEXITCODE -ne 0) { throw 'Transport tests failed' }
        & .venv/Scripts/python.exe -m PyInstaller --noconfirm --clean --onefile --windowed --name DontBuyMic --icon "$(Join-Path $PSScriptRoot 'assets/DontBuyMic.ico')" --distpath release --workpath build/windows --specpath build --paths pc --add-data "$(Join-Path $PSScriptRoot 'tools/adb');tools/adb" --add-data "$(Join-Path $PSScriptRoot 'assets');assets" pc/dontbuymic.py
        if ($LASTEXITCODE -ne 0) { throw 'Windows build failed' }
    }
    if (-not $SkipAndroid) {
        if (-not $env:JAVA_HOME -and (Test-Path 'C:/Program Files/Android/Android Studio/jbr')) {
            $env:JAVA_HOME = 'C:/Program Files/Android/Android Studio/jbr'
        }
        Push-Location android
        try {
            & ./gradlew.bat --no-daemon assembleDebug lintDebug
            if ($LASTEXITCODE -ne 0) { throw 'Android build failed' }
        } finally { Pop-Location }
        Copy-Item 'android/app/build/outputs/apk/debug/app-debug.apk' 'release/DontBuyMic.apk' -Force
    }
    Copy-Item 'README.md' 'release/사용설명.md' -Force
    Copy-Item 'VALIDATION.md' 'release/검증결과.md' -Force
} finally { Pop-Location }
