param([string]$Compiler = "$env:LOCALAPPDATA\Programs\Inno Setup 6\ISCC.exe")
$ErrorActionPreference = 'Stop'
Push-Location (Split-Path $PSScriptRoot)
try {
    $pack = 'build/vb46/VBCABLE_Driver_Pack46.zip'
    if ((Get-FileHash $pack).Hash -ne 'BC44E8974191A5A2427D6C979E2DAB08DBB09925F3F435DFA2F0BA3E45B6EB90') {
        throw 'Unexpected VB-CABLE archive. Check the official package version.'
    }
    foreach ($name in 'adb.exe','AdbWinApi.dll','AdbWinUsbApi.dll','NOTICE.txt') {
        if (!(Test-Path "tools/adb/$name")) { throw "Missing tools/adb/$name" }
    }
    if (!(Test-Path $Compiler)) { throw 'Specify ISCC.exe with -Compiler.' }
    $stage = 'build/vb46/driver'
    if (Test-Path $stage) {
        $old = "driver-backup-$(Get-Date -Format yyyyMMddHHmmssfff)"
        Rename-Item -LiteralPath $stage -NewName $old
    }
    Expand-Archive -LiteralPath $pack -DestinationPath $stage
    if ((Get-AuthenticodeSignature "$stage/VBCABLE_Setup_x64.exe").Status -ne 'Valid') { throw 'Invalid vendor signature' }
    python -m unittest test_adb_ownership test_transport test_tethering test_instance test_route_guard -v
    if ($LASTEXITCODE) { throw 'Regression test failed' }
    python -m PyInstaller --noconfirm --onefile --windowed --name DontBuyMic --icon "$pwd\assets\DontBuyMic.ico" --distpath build/release-025 --workpath build/windows --specpath build --paths pc --add-data "$pwd\tools\adb;tools/adb" --add-data "$pwd\assets;assets" pc/dontbuymic.py
    if ($LASTEXITCODE) { throw 'PyInstaller failed' }
    & $Compiler installer/DontBuyMic.iss
    if ($LASTEXITCODE) { throw 'Inno Setup failed' }
} finally {
    Pop-Location
}
