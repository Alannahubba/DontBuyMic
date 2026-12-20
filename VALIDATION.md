# DontBuyMic v0.2.5 validation

## Focused Windows regression tests

Executed on ALANCOM with Python 3.12:

- ADB ownership and reverse mapping: 4 passed.
- Audio transport, buffering, reconnect and disconnect handling: 7 passed.
- USB tethering adapter and subnet detection: 19 passed.
- Single-instance mutex and tray window restoration: 5 passed.
- WASAPI endpoint mode restrictions, saved route persistence and silent-before-verification behavior: 6 passed.

**Total: 41 passed, 0 failed.**

## Release build evidence

- Python syntax compilation passed during the release build.
- PyInstaller one-file Windows executable build completed.
- Inno Setup installer compilation completed.
- The installed receiver launched and bound TCP 48765 and UDP 48766 after a clean restart.
- Windows executable SHA-256: `A4959362628A7900FE9C3A420B915CE0B8424DA14708B56CAAB678F1EBCF1AB9`.
- Windows installer SHA-256: `5E698538BBC47B1655E3C8FC6F1ACC5FD9CCFC932E9918F2E9D895181116BBFB`.

## Android
- Version 0.2.5 (versionCode 7).
- Gradle assembleDebug and testDebugUnitTest completed successfully.
- lintDebug completed successfully.
- Hotspot discovery from Galaxy S23+ to Galaxy Book was confirmed by the user.
- Existing debug signing certificate retained; in-place APK upgrade succeeded.
- General Wi-Fi and USB tethering regression checks were not repeated in this update.
## Scope note

The focused regression suite above passed. The broader legacy test discovery was not used as a release gate because an older Tk/network lifecycle test (`test_audio_init.AudioFailureTests.test_close_releases_everything_after_audio_failure`) stalled in this environment. No source changes were made to that test or its lifecycle path as part of this release.

## Windows 0.2.6
- Optional hidden tray startup when Windows auto-start is enabled.
- Manual launch restores the existing window.
- Includes current PC audio and regression fixes; Android remains 0.2.5 (versionCode 7).
- All 259 PC regression tests passed on ALANCOM. EXE and installer compiled successfully; hidden launch and manual window restoration verified. Actual Windows sign-in and installed upgrade have not been retested.
