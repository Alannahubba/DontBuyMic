"""Windows WASAPI endpoint selection and silent session verification."""
import ctypes as c
import os
import uuid
from contextlib import contextmanager

import devices

P, I = c.c_void_p, c.c_int


def guid(value):
    return (c.c_char * 16).from_buffer_copy(uuid.UUID(value).bytes_le)


def call(ptr, slot, *args):
    if not ptr.value:
        raise OSError("Missing audio interface")
    address = c.cast(ptr, c.POINTER(c.POINTER(P)))[0][slot]
    fn = c.WINFUNCTYPE(I, P, *map(type, args))(address)
    result = fn(ptr, *args)
    if result < 0:
        raise OSError(f"Core Audio HRESULT {result & 0xffffffff:#x}")


def number(ptr, slot):
    value = I()
    call(ptr, slot, c.pointer(value))
    return value.value


@contextmanager
def interface(ptr, slot, *args):
    obj = P()
    call(ptr, slot, *args, c.pointer(obj))
    try:
        yield obj
    finally:
        if obj.value:
            call(obj, 2)


def endpoint_id(ptr):
    name = c.c_wchar_p()
    call(ptr, 5, c.pointer(name))
    try:
        if not name.value:
            raise OSError("Empty endpoint ID")
        return name.value
    finally:
        c.windll.ole32.CoTaskMemFree(name)


def audio_state(check_sessions=True):
    """Return active render endpoint IDs and those playing this process."""
    ole = c.windll.ole32
    init = ole.CoInitializeEx(None, 2)
    if init < 0 and init != -2147417850:
        raise OSError("COM initialization failed")
    enum = P()
    present, playing = set(), set()
    try:
        if ole.CoCreateInstance(guid("bcde0395-e52f-467c-8e3d-c4579291692e"), None, 1,
                                guid("a95664d2-9614-4f35-a746-de8db63617e6"), c.byref(enum)) < 0:
            raise OSError("Audio enumeration failed")
        with interface(enum, 3, I(0), I(1)) as endpoints:
            for i in range(number(endpoints, 3)):
                with interface(endpoints, 4, I(i)) as dev:
                    key = endpoint_id(dev)
                    present.add(key)
                    if check_sessions and active_here(dev):
                        playing.add(key)
        return present, playing
    finally:
        if enum.value:
            call(enum, 2)
        if init >= 0:
            ole.CoUninitialize()


def active_here(dev):
    manager = guid("77aa99a0-1bd6-484f-8bc7-2c654c9a9b6f")
    control = guid("bfb7ff88-7239-4fc9-8fa2-07c950be9c6d")
    with interface(dev, 3, manager, I(23), P()) as mgr, interface(mgr, 5) as sessions:
        for i in range(number(sessions, 3)):
            with interface(sessions, 4, I(i)) as session:
                if number(session, 3) == 1:
                    with interface(session, 0, control) as detail:
                        if number(detail, 14) == os.getpid():
                            return True
    return False


def outputs(sd, raw, hosts):
    result = []
    lib = c.CDLL(sd._libname)
    for pos, item in devices.output_devices(raw):
        if hosts[item["hostapi"]]["name"] != "Windows WASAPI":
            continue
        ptr = P()
        # PortAudio owns this IMMDevice until termination.
        if lib.PaWasapi_GetIMMDevice(item["portaudio_index"], c.byref(ptr)) or not ptr.value:
            continue
        item["endpoint"] = endpoint_id(ptr)
        result.append((len(result), item))
    return result


def allowed(device, mode):
    if mode == devices.MODE_PC_MIC:
        return devices.is_cable_input(device) and "vb-audio" in device["name"].lower()
    return mode == devices.MODE_SPEAKER and not devices.is_virtual_cable(device)


def select(pool, mode, saved, default):
    choices = [(i, d) for i, d in pool if allowed(d, mode)]
    if saved:
        return next((i for i, d in choices if d["endpoint"] == saved), None)
    for i, d in choices:
        if d["portaudio_index"] == default:
            return i
    return choices[0][0] if choices else None

class Monitor:
    def __init__(self):
        self.enabled = False
        self.expected = None
        self.present = None
        self.next_check = 0.
        self.retry = 0.

    def start(self, device, mode):
        self.enabled = False
        self.expected = None
        if not allowed(device, mode) or not device.get("endpoint"):
            raise OSError("출력 장치 종류를 확인할 수 없습니다.")
        self.expected = device["endpoint"]

    def verify(self):
        present, playing = audio_state()
        self.present = present
        if not self.expected or playing != {self.expected}:
            self.enabled = False
            raise OSError("선택한 장치와 실제 출력 경로가 다릅니다.")
