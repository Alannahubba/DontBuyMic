# Windows에서 빌드하기

Python 3.12, JDK 17, Android SDK 36, Build Tools 36.0.0, Inno Setup 6.7.4를 사용했습니다. Gradle 9.5.0은 저장소의 Wrapper로 실행합니다. 모든 예시는 프로젝트 루트에서 PowerShell로 실행합니다.

## Windows

1. 가상환경을 준비하고 `python -m pip install -r pc/requirements.txt`를 실행합니다. 검증 환경의 PyInstaller는 6.22.3입니다.
2. [Android Platform Tools](https://developer.android.com/tools/releases/platform-tools)의 Windows 패키지에서 adb.exe, AdbWinApi.dll, AdbWinUsbApi.dll, NOTICE.txt를 tools/adb에 둡니다. 배포 전 각 구성 요소에 해당하는 [라이선스 조건](https://developer.android.com/studio/terms)을 확인합니다.
3. [VB-CABLE 기본 패키지](https://vb-audio.com/Cable/) VBCABLE_Driver_Pack46.zip을 build/vb46에 둡니다. 설치 스크립트가 파일을 변경하지 않도록 원본을 사용합니다.
4. 트레이에서 실행 중인 앱을 종료하고 `./installer/build-windows.ps1`을 실행합니다. 234개 Windows 테스트가 실제 수신 포트를 사용합니다. 출력은 build/release-021/DontBuyMic_Setup.exe입니다.

VB-CABLE은 도네이션웨어입니다. 패키지의 readme와 [공식 배포 조건](https://vb-audio.com/Services/licensing.htm)을 검토하세요. 기업·기관 등 최종 사용자가 제품을 인지하거나 후원할 수 없는 배포 환경에는 별도 라이선스가 필요할 수 있습니다. 제공된 설치 스크립트는 기본 패키지만 대상으로 합니다.

## Android

JAVA_HOME과 ANDROID_HOME을 설정합니다.

~~~powershell
Push-Location android
./gradlew.bat --no-daemon --max-workers=1 assembleRelease
Pop-Location
~~~

결과는 android/app/build/outputs/apk/release/app-release-unsigned.apk입니다. 별도 보관한 키로 Android SDK의 apksigner를 사용해 서명하고 verify --verbose --print-certs로 확인합니다. 비밀번호와 키 파일은 저장소에 넣지 않습니다. 기존 설치를 업데이트하려면 동일한 서명 인증서가 필요합니다.

## 릴리스

Android 0.2.2 태그는 v0.2.2입니다. Windows 설치파일은 0.2.1에서 변경되지 않았습니다. Releases에는 설치파일과 서명된 APK, SHA256SUMS.txt를 첨부합니다. 개발용 단독 EXE, 디버그 APK, 설정 및 로그는 포함하지 않습니다.

## Android package for F-Droid

Use OpenJDK 17, Android SDK 36 and the Gradle version pinned in android/gradle/wrapper/gradle-wrapper.properties. The Gradle root is android and the application module is android/app. From the repository root run `cd android && sh gradlew --no-daemon :app:assembleRelease`. This target needs no Windows receiver, ADB distribution, VB-CABLE installer, credentials or signing keys. The unsigned APK is in app/build/outputs/apk/release. For upstream signature verification compare the rebuild to the APK attached to the corresponding release.

Application ID: net.dontbuymic.app
Signing certificate SHA-256: 6e98d333e7def6139cb0d73aa809259f696dc632a8eb3fe3b7468ef423a2e34c
