# DontBuyMic v0.2.5

## Windows release
- WASAPI endpoint IDs are stored independently for PC microphone and speaker modes.
- Output routes are validated against the selected mode. Mismatched or unavailable endpoints are blocked rather than silently substituted.
- The receiver recovers when the selected output endpoint disappears or changes.
- The application version is displayed in Advanced Settings > General.
- The main window startup height is expanded so the primary controls, including Advanced Settings, are visible on normal-height displays.
- Startup/shutdown handling was checked for stale TCP 48765 and UDP 48766 listeners. The single-instance mutex prevents duplicate app sessions.
- The Windows installer includes the VB-CABLE driver package and skips driver installation when the driver is already detected.

## Android
Android remains at version 0.2.4 (versionCode 6). No Android source or APK update is included in this Windows-only release.

## Validation
- Python syntax compilation passed during the release build.
- Focused Windows regression suite: 41 tests passed across ADB ownership, transport, USB tethering detection, single-instance/tray restoration, and WASAPI route guard.
- Clean PyInstaller build completed.
- Inno Setup installer compilation completed.
- Installed app launched and bound TCP 48765 / UDP 48766 successfully after a clean restart.
- SHA-256 checksums for the Windows executable and installer are recorded in the release build's `SHA256SUMS.txt`.

Existing user settings are preserved by the installer.
