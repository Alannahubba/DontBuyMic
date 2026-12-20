# DontBuyMic v0.2.5 final package

## Windows
- Windows application and installer remain v0.2.5, unchanged from the already published Windows release.
- WASAPI endpoint IDs are stored independently for PC microphone and speaker modes.
- Output route validation, recovery, version display, startup window sizing, and single-instance/socket lifecycle fixes are included.

## Android 0.2.5 (versionCode 7)
- Wi-Fi discovery now enumerates available Wi-Fi client and SoftAP IPv4 interfaces rather than relying only on ConnectivityManager's first Wi-Fi network.
- Opens an independently bound UDP discovery socket per usable Wi-Fi/SoftAP interface.
- Sends discovery to each interface's calculated broadcast address and validates replies against that interface subnet.
- Keeps USB/RNDIS tethering discovery on its separate existing path.
- Galaxy S23+ hotspot to Galaxy Book discovery and connection were confirmed successful by the user.

## Validation
- Android Gradle `:app:assembleDebug` and `:app:testDebugUnitTest`: BUILD SUCCESSFUL.
- Android `:app:lintDebug`: BUILD SUCCESSFUL. No unit test sources were present; lint completed without build failure.
- Debug APK installed as an in-place upgrade using the existing Android debug signing certificate.
- APK SHA-256: `4fce8ff4471987cf689d77833961a96d1e033a224f167876735787d2b9a07d95`.
- Windows installer reused unchanged; no Windows source changes in this Android hotspot update.
- Normal Wi-Fi and USB tethering regression checks are deferred because those paths were previously working and were not re-tested in this session.

Existing Android app data is preserved by the in-place upgrade. The APK is a debug-signed build, not a Play Store release artifact.
## Windows 0.2.6
- Optional hidden tray startup when Windows auto-start is enabled.
- Manual launch restores the existing window.
- Includes current PC audio and regression fixes; Android remains 0.2.5 (versionCode 7).
- All 259 PC regression tests passed on ALANCOM. EXE and installer compiled successfully; hidden launch and manual window restoration verified. Actual Windows sign-in and installed upgrade have not been retested.
