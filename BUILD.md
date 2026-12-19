# Building DontBuyMic

## Windows receiver and installer

Requirements:
- Windows 10/11 x64
- Python 3.12+
- PyInstaller 6.22.1 (installed from `pc/requirements.txt`)
- Inno Setup 6
- Android Platform Tools binaries in `tools/adb`
- The verified VB-CABLE Driver Pack 46 archive at `build/vb46/VBCABLE_Driver_Pack46.zip`

From the repository root, run:

```powershell
python -m pip install -r pc/requirements.txt
python -m unittest test_adb_ownership test_transport test_tethering test_instance test_route_guard -v
./installer/build-windows.ps1
```

The installer script verifies the VB-CABLE archive hash and vendor signature, runs the Windows regression tests, builds the one-file receiver, and compiles `DontBuyMic_Setup.exe` into `build/release-025`.

## Android

Requirements: JDK 17, Android SDK 36, and the Gradle wrapper included in `android/`.

```powershell
Push-Location android
./gradlew.bat --no-daemon assembleDebug lintDebug
Pop-Location
```

For the F-Droid source build, use the Gradle release target documented in the Android metadata. Do not commit local SDK paths, signing keys, or local signing configuration.

## Third-party components

VB-CABLE is donationware. Review the vendor's current licensing terms before redistribution. Android Platform Tools and Gradle components retain their own licenses; see the included notices.
