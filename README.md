# DontBuyMic

Android 휴대폰을 Windows PC의 마이크로 사용합니다. Wi-Fi 또는 USB 테더링으로 48 kHz 모노 음성을 보내고, PC에서 가상 마이크나 스피커로 출력합니다.

## 노래방 모드

PC에서 스피커 모드를 선택한 뒤 노래방 모드를 켜세요. 낮은 음량에서 시작하고 휴대폰은 스피커에서 멀리 두세요. 에코 강도와 반복 간격을 조절할 수 있습니다. 자동 하울링 억제는 일부 지속음을 잘못 감지할 수 있습니다.

저지연 출력은 가능한 경우 같은 장치의 WASAPI 출력을 사용합니다. Wi-Fi에서 10ms 전송 패턴을 감지하면 짧은 수신 공백을 직전 음성으로 최대 20ms까지 보정합니다. 재생 속도를 바꾸거나 추가로 음성을 모아 두지 않습니다. 늦게 몰려온 음성은 오래된 블록부터 버립니다. 끊김이 잦으면 USB 테더링을 사용하거나 저지연 출력을 해제하세요.

## 설치

[Windows PC 설치파일 받기](https://github.com/Alannahubba/DontBuyMic/releases/latest/download/DontBuyMic_Setup.exe) · [Android APK 받기](https://github.com/Alannahubba/DontBuyMic/releases/latest/download/DontBuyMic.apk)

휴대폰 앱 상단의 **Windows용 PC 프로그램 받기**에서 최신 릴리스 주소를 복사하거나 브라우저로 열 수 있습니다.

[릴리스 목록](https://github.com/Alannahubba/DontBuyMic/releases)에서 Windows용 `DontBuyMic_Setup.exe`와 Android용 `DontBuyMic.apk`를 각각 받습니다.

1. Windows 10/11 x64에서 설치 프로그램을 실행합니다. 기존 버전이 실행 중이면 트레이 메뉴에서 종료하세요.
2. PC 마이크 모드는 VB-CABLE을 사용합니다. 이미 설치된 드라이버는 유지합니다. 새 드라이버를 설치할 때는 관리자 승인이 필요하며, 설치 후 PC를 다시 시작하세요. 스피커만 사용한다면 드라이버 선택을 해제할 수 있습니다.
3. Android 8.0 이상에서 APK를 설치하고 마이크 권한을 허용합니다. 기존 사용자는 앱을 삭제하지 않고 업데이트할 수 있습니다.
4. PC에서 수신이 시작됐는지 확인하세요. 휴대폰에서 **Wi-Fi PC 찾기**를 누르거나 PC 고급 설정에 표시된 주소와 6자리 코드를 입력합니다.

## 연결할 PC 선택

- 앱을 열면 마지막으로 저장한 PC와 설치 식별자가 일치하는 경우에만 자동 연결합니다. IP 주소가 변경돼도 같은 PC를 찾을 수 있습니다.
- 처음 연결하거나 저장된 PC가 없으면 검색 결과가 한 대여도 직접 선택합니다. **Wi-Fi PC 찾기** 또는 **테더링 PC 찾기**를 누르면 저장한 PC를 포함해 검색된 목록을 표시합니다.
- 전송 중 연결이 끊기면 같은 식별자의 PC만 다시 찾습니다. 수동 주소나 ADB처럼 식별자가 없는 연결은 직접 다시 연결하세요.

## 연결과 출력

- **Wi-Fi** — 두 기기에서 같은 Wi-Fi 이름을 확인하세요. 다른 공유기에서도 동일한 사설 IP 대역을 사용할 수 있습니다. IP가 바뀌면 다시 검색합니다.
- **USB 테더링** — 데이터 케이블을 연결하고 휴대폰에서 USB 테더링을 켠 뒤 테더링 PC 찾기를 누릅니다. USB 디버깅은 필요 없습니다.
- **ADB** — 고급 설정에서 사용할 수 있습니다. 신뢰하는 PC에만 디버깅을 허용하세요.
- **PC 마이크 모드** — PC 앱이 CABLE Input으로 출력합니다. 음성 채팅이나 녹음 프로그램에서는 CABLE Output을 마이크로 선택합니다.
- **스피커 모드** — 스피커나 이어폰으로 들을 수 있습니다. 하울링 방지를 위해 이어폰을 권장합니다.

## 개인 정보와 네트워크

자동 검색은 UDP 48766, 음성 전송은 TCP 48765를 사용합니다. 검색 응답에 연결 코드가 포함되며, 코드와 음성은 암호화되지 않습니다. 신뢰하는 로컬 네트워크에서만 사용하고 인터넷으로 포트를 공개하지 마세요. 사용을 마치면 전송과 수신을 중지하세요.

Windows 앱은 사용자별로 설치됩니다. 창 위치와 장치 설정은 %LOCALAPPDATA%\DontBuyMic에 유지됩니다. 제거해도 설정과 다른 앱이 사용할 수 있는 VB-CABLE은 보존됩니다.

## 빌드와 구성 요소

[빌드 안내](BUILD.md) · [검증 기록](VALIDATION.md) · [구성 요소 안내](installer/notice.txt)

VB-CABLE은 [VB-Audio](https://www.vb-cable.com/)의 도네이션웨어입니다. [후원 및 라이선스](https://vb-audio.com/Services/licensing.htm)를 확인해 주세요. ADB 관련 고지문은 설치 폴더의 ADB-NOTICE.txt에 있습니다.

## 라이선스 및 개인정보

DontBuyMic의 자체 Android 앱, Windows 프로그램, 테스트와 설치 스크립트는 [GNU GPL 버전 3만](LICENSE) 적용합니다 (SPDX-License-Identifier: GPL-3.0-only). 직접 만든 앱 아이콘과 스크린샷도 같은 조건으로 재배포할 수 있습니다. 별도 프로그램인 VB-CABLE, Android Platform Tools, Gradle Wrapper 및 기타 외부 구성 요소에는 각각의 라이선스가 적용됩니다.

The original DontBuyMic Android and Windows code, tests, installer scripts, project icons and screenshots are licensed under GPL-3.0-only. Third-party components retain their own licenses.

[개인정보 안내 / Privacy](PRIVACY.md) · [Android 빌드 안내 / Building](BUILD.md)
