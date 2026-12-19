# DontBuyMic privacy / 개인정보 안내

The Android app streams microphone audio to a selected PC. The foreground service can keep recording while the screen is locked. Tap Stop to end capture. Mute replaces outgoing samples with silence while recording continues.

PC discovery uses local UDP packets. The PC name, instance identifier, connection code, addresses and audio travel without encryption. Use a trusted network. The last authenticated PC and its code are stored in local app preferences for reconnection. Clear app storage to remove these preferences. No account, analytics SDK, or cloud audio service is required.

The Windows download button opens a dialog. Opening GitHub sends a web request through your browser under GitHub’s privacy policy. Copying the public URL uses the system clipboard. No installer is automatically downloaded.

## 한국어

마이크 음성을 선택한 PC로 전송하고 화면이 잠겨도 녹음이 계속될 수 있습니다. 전송 중지를 누르면 녹음이 끝납니다. 음소거는 녹음을 유지하면서 무음 데이터를 보냅니다.

자동 검색 시 PC 이름과 식별자, 주소와 연결 코드 등이 암호화 없이 로컬 네트워크에 전달됩니다. 음성도 암호화되지 않으므로 신뢰하는 네트워크에서만 사용하세요. 재연결을 위해 마지막으로 인증한 PC 정보와 코드를 앱의 로컬 설정에 저장합니다. 앱 저장공간 초기화 시 해당 설정이 삭제됩니다. 계정이나 별도의 음성 클라우드 서비스가 필요하지 않습니다.

PC 다운로드 안내에서 GitHub 열기를 선택하면 브라우저를 통해 GitHub에 접속합니다. 주소 복사는 공개 URL만 클립보드에 넣습니다. 설치파일을 자동으로 다운로드하지 않습니다.

## Windows karaoke diagnostics

The PC stores timestamps, buffer and output counters, and silence and feedback flags in %LOCALAPPDATA%\DontBuyMic\karaoke-events.log. The file rotates at about 500 KiB with one backup. These logs contain no audio and stay on the PC.

PC 노래방 진단 로그에는 시각, 버퍼와 출력 상태, 무음 및 하울링 억제 여부만 기록합니다. 음성은 저장하지 않으며 약 500KiB마다 이전 로그 한 개를 남깁니다.
