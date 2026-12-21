# DontBuyMic

Turn an Android phone into a Windows PC microphone, or send PC audio to the phone. The Windows receiver also includes speaker output and karaoke effects.

## Latest release

- **Windows receiver and installer: v0.2.6**
- **Android app: v0.2.7 (Bluetooth megaphone and simplified controls)**

Downloads:
- [Windows installer](https://github.com/Alannahubba/DontBuyMic/releases/latest/download/DontBuyMic_Setup.exe)
- [Android APK](https://github.com/Alannahubba/DontBuyMic/releases/download/v0.2.7-android/DontBuyMic.apk)
- [All releases](https://github.com/Alannahubba/DontBuyMic/releases)

## Connection

- **Wi-Fi:** connect both devices to the same trusted local network and use PC discovery in the phone app.
- **USB tethering (recommended wired route):** connect a data-capable USB cable, enable USB tethering on Android, then use the tethering connection option in the PC app.
- **ADB (fallback):** available as an alternative route when needed. It requires USB debugging and explicit authorization of the PC.

The PC app supports separate PC-microphone and speaker output modes. In PC-microphone mode, select the VB-CABLE input route; voice-chat and recording applications should use **CABLE Output** as their microphone. The installer can install the bundled VB-CABLE driver when it is not already present.

## Karaoke and audio safety

Karaoke mode adds echo to speaker output. Start at low volume and use headphones where possible. Playing a microphone through nearby speakers can create an acoustic feedback loop; software suppression cannot guarantee that feedback will never occur.

## v0.2.5 Windows changes

- Save independent WASAPI endpoint IDs for PC-microphone and speaker modes.
- Validate the active output route against the selected mode and block mismatched routes.
- Recover when the selected output endpoint disappears or changes.
- Show the application version in Advanced Settings > General.
- Improve the startup window height so the primary controls are visible on normal-height displays.

## Network and privacy

Automatic PC discovery uses UDP 48766 and audio transport uses TCP 48765. Audio is not encrypted. Use DontBuyMic only on trusted local networks and do not expose these ports to the public internet. The app does not save microphone recordings.

## Build

See [BUILD.md](BUILD.md) for Windows and Android build requirements and commands. The regression tests can be run with:

```powershell
python -m unittest discover -s pc -p 'test_*.py' -v
```

## License

DontBuyMic's own code is licensed under GPL-3.0-only. Third-party components retain their respective licenses; see [LICENSE](LICENSE), [PRIVACY.md](PRIVACY.md), and the installer notices.

## Windows 0.2.6
- Optional hidden tray startup when Windows auto-start is enabled.
- Manual launch restores the existing window.
- Includes current PC audio and regression fixes; Android remains 0.2.5 (versionCode 7).
- All 259 PC regression tests passed on ALANCOM. EXE and installer compiled successfully; hidden launch and manual window restoration verified. Actual Windows sign-in and installed upgrade have not been retested.
