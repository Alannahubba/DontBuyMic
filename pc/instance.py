"""Single-instance detection and window restore for the PC app.

A named kernel mutex tells a new launch whether the app is already running.
CreateMutexW reports ERROR_ALREADY_EXISTS (183) in that case - not 80 - and the
handle must stay open for the whole lifetime of the process: closing it early
would let a second copy start and fight over the audio device and the TCP ports.

The running instance is asked to show its window with WM_COPYDATA on the tray
message window, which is the same event a tray click produces.  A window hidden
in the notification area is therefore restored by the app's own code path, and
nothing here touches the transport, so a relaunch never interrupts microphone
streaming.
"""
from __future__ import annotations

import atexit
import ctypes
from ctypes import wintypes as w
import sys

# WinError 183: "Cannot create a file when that file already exists."
ERROR_ALREADY_EXISTS = 183
SW_SHOW = 5
SW_RESTORE = 9
WM_COPYDATA = 0x004A
SMTO_ABORTIFHUNG = 0x0002
SMTO_NORMAL = 0x0000

# Local\ keeps the mutex inside the current logon session, which is the scope a
# desktop application needs and avoids the admin-only Global namespace.
MUTEX_NAME = "Local\\DontBuyMic.SingleInstance.Mutex"
TRAY_WINDOW_TITLE = "DontBuyMic Tray"
APP_WINDOW_TITLE = "DontBuyMic · 휴대폰 마이크"
OPEN_COMMAND = b"DBM_OPEN"
COPYDATA_MAGIC = 0x44424D31  # "DBM1"

# WPARAM and LPARAM are pointer sized on 64-bit Windows, while wintypes.WPARAM
# and wintypes.LPARAM are only 32 bits and would truncate a pointer.
SIZE_T = ctypes.c_size_t
SSIZE_T = ctypes.c_ssize_t


class CopyDataStruct(ctypes.Structure):
    _fields_ = [("dwData", SIZE_T), ("cbData", w.DWORD), ("lpData", ctypes.c_void_p)]


if sys.platform == "win32":
    _kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    _user32 = ctypes.WinDLL("user32", use_last_error=True)

    _kernel32.CreateMutexW.restype = w.HANDLE
    _kernel32.CreateMutexW.argtypes = [w.LPVOID, w.BOOL, w.LPCWSTR]
    _kernel32.CloseHandle.restype = w.BOOL
    _kernel32.CloseHandle.argtypes = [w.HANDLE]

    _user32.FindWindowW.restype = w.HWND
    _user32.FindWindowW.argtypes = [w.LPCWSTR, w.LPCWSTR]
    _user32.IsWindow.restype = w.BOOL
    _user32.IsWindow.argtypes = [w.HWND]
    _user32.IsIconic.restype = w.BOOL
    _user32.IsIconic.argtypes = [w.HWND]
    _user32.ShowWindow.restype = w.BOOL
    _user32.ShowWindow.argtypes = [w.HWND, ctypes.c_int]
    _user32.BringWindowToTop.restype = w.BOOL
    _user32.BringWindowToTop.argtypes = [w.HWND]
    _user32.SetForegroundWindow.restype = w.BOOL
    _user32.SetForegroundWindow.argtypes = [w.HWND]
    _user32.SendMessageTimeoutW.restype = SSIZE_T
    _user32.SendMessageTimeoutW.argtypes = [w.HWND, w.UINT, SIZE_T, SSIZE_T,
                                           w.UINT, w.UINT, ctypes.POINTER(w.DWORD)]
else:  # The app is Windows-only; keep the module importable elsewhere.
    _kernel32 = _user32 = None


class SingleInstanceLock:
    """Named mutex that is held for the whole run of the application."""

    def __init__(self, name=MUTEX_NAME):
        self.name = name
        self.handle = None
        self.acquired = False

    def acquire(self):
        """True when this process may run, False when another instance owns it."""
        if self.acquired:
            return True
        if _kernel32 is None:
            self.acquired = True
            return True
        handle = _kernel32.CreateMutexW(None, False, self.name)
        # GetLastError has to be read immediately after the call, and only this
        # call's value tells us whether the mutex already existed.
        error = ctypes.get_last_error()
        if not handle:
            if error == ERROR_ALREADY_EXISTS:
                return False
            raise OSError(error, f"CreateMutexW 실패 (WinError {error})")
        if error == ERROR_ALREADY_EXISTS:
            # Close our own handle at once.  The running instance keeps its own
            # handle open, so its lock is not affected by us.
            _kernel32.CloseHandle(handle)
            return False
        self.handle = handle
        self.acquired = True
        atexit.register(self.release)
        return True

    def release(self):
        """Release the handle once; safe to call from shutdown and from atexit."""
        handle, self.handle = self.handle, None
        self.acquired = False
        if handle:
            _kernel32.CloseHandle(handle)


def restore_window(title=APP_WINDOW_TITLE):
    """Fallback used when the tray message window is not available."""
    hwnd = _user32.FindWindowW(None, title)
    if not hwnd or not _user32.IsWindow(hwnd):
        return False
    _user32.ShowWindow(hwnd, SW_RESTORE if _user32.IsIconic(hwnd) else SW_SHOW)
    _user32.BringWindowToTop(hwnd)
    _user32.SetForegroundWindow(hwnd)
    return True


def request_window_open(tray_title=TRAY_WINDOW_TITLE, window_title=APP_WINDOW_TITLE):
    """Ask the running instance to bring its window to the front.

    WM_COPYDATA reaches the tray message thread, which pushes the same
    "tray_open" event a tray click uses, so a window hidden in the notification
    area is restored by the app itself while audio keeps streaming.
    """
    if _user32 is None:
        return False
    payload = CopyDataStruct()
    buffer = ctypes.create_string_buffer(OPEN_COMMAND)
    payload.dwData = COPYDATA_MAGIC
    payload.cbData = len(OPEN_COMMAND)
    payload.lpData = ctypes.cast(buffer, ctypes.c_void_p)
    hwnd = _user32.FindWindowW(None, tray_title)
    if hwnd and _user32.IsWindow(hwnd):
        answered = _user32.SendMessageTimeoutW(
            hwnd, WM_COPYDATA, 0, SSIZE_T(ctypes.addressof(payload)),
            SMTO_ABORTIFHUNG | SMTO_NORMAL, 1000, None)
        if answered:
            return True
    return restore_window(window_title)
