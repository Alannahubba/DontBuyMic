"""Output-device selection for the two output modes.

Everything here is a plain function over plain data so it can be tested without
a sound card, without PortAudio and without a display.  The UI passes in the
device list it got from sounddevice and gets back an index into that list.

Modes
-----
pc_mic   The phone's microphone is written to the virtual cable, and other
         programs (Discord, games, OBS) read it from CABLE Output.  Only a
         virtual-cable input qualifies.  A real speaker is never chosen here,
         because that would put the phone's microphone into the room and start
         a feedback loop.

speaker  The phone's microphone is played back on a real output device, for
         monitoring and karaoke.  The user picks the device.
"""
from __future__ import annotations

MODE_PC_MIC = "pc_mic"
MODE_SPEAKER = "speaker"
MODES = (MODE_PC_MIC, MODE_SPEAKER)

# Names that mark the input side of a virtual audio cable.  VB-CABLE installs
# "CABLE Input" / "CABLE Output"; VB-Audio's other products and the open-source
# alternatives use the same wording, so matching on "cable input" covers them.
CABLE_INPUT_MARKERS = ("cable input", "cable-in", "vb-cable input")

# Wording that marks a virtual cable at all, used for the install guidance.
CABLE_ANY_MARKERS = ("cable input", "cable output", "vb-audio", "vb-cable")

# Official VB-CABLE download page, opened by the install-guidance button.
CABLE_DOWNLOAD_URL = "https://vb-audio.com/Cable/"


def output_devices(devices):
    """Devices that can actually play audio, as (position, device) pairs.

    The position is the index into this filtered list, not the PortAudio index,
    so it is exactly what the combobox reports as its current selection.  The UI
    keeps the same pairs and maps the position back to the PortAudio index when
    it opens the audio stream.

    The raw PortAudio index is carried on the device itself as ``portaudio_index``
    so that opening a stream can never use the filtered-list position as if it
    were a PortAudio index.  Skipping microphones and the CABLE Output side
    shifts the filtered positions, and a shifted index opens the stream on a
    different device than the one that was selected.
    """
    available = []
    for index, device in enumerate(devices):
        if device.get("max_output_channels", 0) > 0:
            entry = dict(device)
            # A device that already carries its raw index was produced from a
            # real sd.query_devices() list; re-filtering it must not replace
            # that index with its position in the already-filtered list.
            if not isinstance(entry.get("portaudio_index"), int):
                entry["portaudio_index"] = index
            available.append((len(available), entry))
    return available


def is_cable_input(device):
    name = str(device.get("name", "")).lower()
    return any(marker in name for marker in CABLE_INPUT_MARKERS)


def is_virtual_cable(device):
    name = str(device.get("name", "")).lower()
    return any(marker in name for marker in CABLE_ANY_MARKERS)


def find_cable_input(devices):
    """Position of the virtual-cable input, or None when it is not installed."""
    for position, device in output_devices(devices):
        if is_cable_input(device):
            return position
    return None


def has_virtual_cable(devices):
    """True when some part of a virtual cable is present at all."""
    return any(is_virtual_cable(device) for device in devices)


def cable_endpoint_status(raw_devices):
    """Check both playback and recording endpoints for VB-CABLE presence.

    Returns a dict with keys:
      "playback"  - True when a CABLE Input (output-capable) device exists
      "recording" - True when a CABLE Output (input-capable) device exists
      "installed" - True when either endpoint is found
      "complete"  - True when both endpoints are found

    *raw_devices* should be the full unfiltered list from sd.query_devices(),
    because output_devices() filters out devices with 0 output channels and
    would hide CABLE Output (which is a recording-only device).
    """
    playback = False
    recording = False
    for device in raw_devices:
        name = str(device.get("name", "")).lower()
        if not any(marker in name for marker in CABLE_ANY_MARKERS):
            continue
        if is_cable_input(device) and device.get("max_output_channels", 0) > 0:
            playback = True
        if device.get("max_input_channels", 0) > 0:
            recording = True
    return {
        "playback": playback,
        "recording": recording,
        "installed": playback or recording,
        "complete": playback and recording,
    }


def find_by_name(devices, name):
    """Position of the remembered device, matched on its name."""
    if not name:
        return None
    wanted = name.strip().lower()
    for position, device in output_devices(devices):
        if str(device.get("name", "")).strip().lower() == wanted:
            return position
    # A driver may append or change a suffix; a unique substring is still the
    # same physical device and is worth keeping.
    matches = [position for position, device in output_devices(devices)
               if wanted in str(device.get("name", "")).lower()]
    if len(matches) == 1:
        return matches[0]
    return None


def pick_position(devices, mode, saved_name=None):
    """Which device to select for this mode, or None when nothing fits.

    pc_mic: the remembered cable if it is still a cable, otherwise any cable.
            Never a speaker.
    speaker: the remembered device if it is still there and is a real output.
            A virtual cable is skipped even if it was remembered, because
            playing the microphone into a cable is not monitoring.  Otherwise
            the first real output, falling back to any output at all.
    """
    available = output_devices(devices)
    if not available:
        return None
    if mode == MODE_PC_MIC:
        remembered = find_by_name(devices, saved_name)
        if remembered is not None and is_cable_input(available[remembered][1]):
            return remembered
        return find_cable_input(devices)
    remembered = find_by_name(devices, saved_name)
    if remembered is not None and not is_virtual_cable(available[remembered][1]):
        return remembered
    real = next((position for position, device in available
                 if not is_virtual_cable(device)), None)
    return real if real is not None else 0


def portaudio_index(device):
    """The index ``sounddevice`` needs for this device.

    Falls back to the filtered-list position only for callers that built the
    device list themselves without going through :func:`output_devices`.
    """
    index = device.get("portaudio_index")
    return index if isinstance(index, int) else None


def label(position, device, hostapis=None):
    """Display text for a device, with its host API in brackets."""
    name = str(device.get("name", f"장치 {position}"))
    if hostapis:
        host = device.get("hostapi")
        if isinstance(host, int) and 0 <= host < len(hostapis):
            return f"{name} [{hostapis[host]['name']}]"
    return name


def cable_guidance(devices, raw_devices=None):
    """What to tell the user when PC microphone mode has no cable to use.

    If *raw_devices* (the full unfiltered sd.query_devices() list) is given,
    both playback and recording endpoints are inspected so that a partially
    installed or disabled VB-CABLE is distinguished from a missing one.
    """
    if raw_devices is not None:
        status = cable_endpoint_status(raw_devices)
        if status["complete"]:
            # Both endpoints exist but the output-side was filtered out,
            # meaning CABLE Input has 0 output channels (disabled).
            return ("가상 케이블이 설치되어 있지만 입력 장치를 사용할 수 없습니다. "
                    "Windows 소리 설정에서 CABLE Input이 사용 중으로 설정되어 있는지 확인하세요.")
        if status["installed"] and not status["playback"]:
            # Only CABLE Output (recording) found; CABLE Input missing or disabled.
            return ("VB-CABLE의 출력 단만 감지되었습니다. CABLE Input이 설치되어 있지 않거나 "
                    "비활성화되어 있을 수 있습니다. Windows 소리 설정을 확인하거나 "
                    "VB-CABLE을 재설치하세요.")
        if not status["installed"]:
            return ("VB-CABLE이 설치되어 있지 않습니다.\n"
                    "아래 버튼을 눌러 공식 다운로드 페이지를 열고 설치하세요.\n"
                    "설치 시 관리자 권한이 필요할 수 있으며, Windows 재부팅이 요구될 수 있습니다.\n"
                    "설치 완료 후 '오디오 장치 새로고침'을 누르거나 잠시 기다리면 자동으로 인식됩니다.")
    # Fallback: legacy behaviour using only filtered output devices.
    if has_virtual_cable(devices):
        return ("가상 케이블은 보이지만 입력 장치를 찾을 수 없습니다. "
                "Windows 소리 설정에서 CABLE Input이 사용 중으로 설정되어 있는지 확인하세요.")
    return ("VB-CABLE이 설치되어 있지 않습니다.\n"
            "아래 버튼을 눌러 공식 다운로드 페이지를 열고 설치하세요.\n"
            "설치 시 관리자 권한이 필요할 수 있으며, Windows 재부팅이 요구될 수 있습니다.\n"
            "설치 완료 후 '오디오 장치 새로고침'을 누르거나 잠시 기다리면 자동으로 인식됩니다.")


def cable_install_instructions():
    """Concise Korean installation instructions for VB-CABLE."""
    return ("VB-CABLE 설치 안내\n"
            "1. 아래 버튼을 눌러 공식 페이지(vb-audio.com/Cable)를 엽니다.\n"
            "2. 'Download' 링크를 클릭하여 ZIP 파일을 다운로드합니다.\n"
            "3. ZIP을 압축 풀고, 관리자로 실행한 명령 프롬프트에서\n"
            "   VCCIOInstN.exe 또는 VBCABLE_Install.exe를 실행합니다.\n"
            "4. 설치 마법사의 지시에 따라 진행합니다.\n"
            "5. 설치 후 Windows를 재부팅하세요 (필요한 경우).\n"
            "6. 재부팅 후 DontBuyMic에서 '오디오 장치 새로고침'을 누르세요.")
