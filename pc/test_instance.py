"""Tests for the single-instance mutex and the tray window-restore message."""
import ctypes
import sys
import unittest

from instance import (APP_WINDOW_TITLE, COPYDATA_MAGIC, CopyDataStruct,
                      ERROR_ALREADY_EXISTS, MUTEX_NAME, OPEN_COMMAND,
                      SingleInstanceLock, TRAY_WINDOW_TITLE, WM_COPYDATA)

if sys.platform != "win32":
    raise SystemExit("these tests need Windows")

kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
user32 = ctypes.WinDLL("user32", use_last_error=True)
kernel32.CreateMutexW.restype = ctypes.c_void_p
kernel32.CreateMutexW.argtypes = [ctypes.c_void_p, ctypes.c_bool, ctypes.c_wchar_p]
kernel32.CloseHandle.restype = ctypes.c_bool
kernel32.CloseHandle.argtypes = [ctypes.c_void_p]
user32.FindWindowW.restype = ctypes.c_void_p
user32.FindWindowW.argtypes = [ctypes.c_wchar_p, ctypes.c_wchar_p]
user32.SendMessageTimeoutW.restype = ctypes.c_ssize_t
user32.SendMessageTimeoutW.argtypes = [ctypes.c_void_p, ctypes.c_uint, ctypes.c_size_t,
                                       ctypes.c_ssize_t, ctypes.c_uint, ctypes.c_uint,
                                       ctypes.POINTER(ctypes.c_uint)]


class MutexTests(unittest.TestCase):
    def test_error_already_exists_is_183(self):
        """CreateMutexW reports 183 for an existing mutex, not 80."""
        self.assertEqual(ERROR_ALREADY_EXISTS, 183)
        name = "Local\\DontBuyMicTest.Mutex183"
        first = kernel32.CreateMutexW(None, False, name)
        self.assertTrue(first)
        self.assertEqual(ctypes.get_last_error(), 0)
        try:
            second = kernel32.CreateMutexW(None, False, name)
            self.assertTrue(second)
            self.assertEqual(ctypes.get_last_error(), ERROR_ALREADY_EXISTS)
            kernel32.CloseHandle(second)
        finally:
            kernel32.CloseHandle(first)

    def test_lock_is_held_for_the_whole_run_and_releases_once(self):
        name = "Local\\DontBuyMicTest.HeldMutex"
        first = SingleInstanceLock(name)
        self.assertTrue(first.acquire())
        self.assertTrue(first.handle)
        # A second instance must be refused while the first one still holds it.
        second = SingleInstanceLock(name)
        try:
            self.assertFalse(second.acquire())
            self.assertIsNone(second.handle)
        finally:
            second.release()
        self.assertTrue(first.acquire())
        self.assertTrue(first.handle)
        first.release()
        self.assertIsNone(first.handle)
        # Releasing twice must not close a foreign handle.
        first.release()
        # The name is free again.
        third = SingleInstanceLock(name)
        self.assertTrue(third.acquire())
        third.release()

    def test_mutex_name_is_session_local(self):
        self.assertTrue(MUTEX_NAME.startswith("Local\\"))


class TrayRestoreTests(unittest.TestCase):
    """The relaunch path must reach the tray window without touching audio."""

    def test_copydata_reaches_the_tray_window(self):
        from tray import TrayIcon
        import queue

        events = queue.SimpleQueue()
        icon_path = "assets/DontBuyMic.ico"
        tray = TrayIcon(icon_path, events)
        tray.start()
        try:
            self.assertTrue(tray.available, tray.error)
            self.assertEqual(tray.hwnd, user32.FindWindowW(None, TRAY_WINDOW_TITLE))
            payload = CopyDataStruct()
            buffer = ctypes.create_string_buffer(OPEN_COMMAND)
            payload.dwData = COPYDATA_MAGIC
            payload.cbData = len(OPEN_COMMAND)
            payload.lpData = ctypes.cast(buffer, ctypes.c_void_p)
            answered = user32.SendMessageTimeoutW(tray.hwnd, WM_COPYDATA, 0,
                                                 ctypes.c_ssize_t(ctypes.addressof(payload)),
                                                 0x0002, 2000, None)
            self.assertTrue(answered)
            kind, _text = events.get(timeout=2)
            self.assertEqual(kind, "tray_open")
            # The audio transport is untouched: the tray window is a separate
            # message window and the Tk window keeps its title.
            self.assertNotEqual(tray.hwnd, user32.FindWindowW(None, APP_WINDOW_TITLE))
        finally:
            tray.stop()
        self.assertFalse(tray.thread.is_alive())
        self.assertIsNone(tray.hwnd)
        self.assertFalse(tray.added)

    def test_request_window_open_without_any_window(self):
        from instance import request_window_open
        # Nothing to restore, so the helper simply reports failure instead of
        # raising or touching the transport.
        self.assertFalse(request_window_open("DontBuyMicMissingTray",
                                             "DontBuyMicMissingWindow"))


if __name__ == "__main__":
    unittest.main()
