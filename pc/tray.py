"""Windows notification area icon with a dedicated native message thread."""
import ctypes as c
from ctypes import wintypes as w
import threading
import uuid
from pathlib import Path

from instance import COPYDATA_MAGIC, CopyDataStruct, WM_COPYDATA

WM_TRAY = 0x8001
WM_CLOSE = 0x0010
WM_DESTROY = 0x0002
WM_LBUTTONUP = 0x0202
WM_RBUTTONUP = 0x0205

LRESULT = c.c_ssize_t
# WPARAM and LPARAM are pointer sized on 64-bit Windows.  wintypes.WPARAM and
# wintypes.LPARAM are only 32 bits, which truncates the COPYDATASTRUCT pointer.
WPARAM = c.c_size_t
LPARAM = c.c_ssize_t
WNDPROC = c.WINFUNCTYPE(LRESULT, w.HWND, w.UINT, WPARAM, LPARAM)


class WNDCLASS(c.Structure):
    _fields_ = [("style", w.UINT), ("lpfnWndProc", WNDPROC),
                ("cbClsExtra", c.c_int), ("cbWndExtra", c.c_int),
                ("hInstance", w.HINSTANCE), ("hIcon", w.HICON),
                ("hCursor", w.HANDLE), ("hbrBackground", w.HBRUSH),
                ("lpszMenuName", w.LPCWSTR), ("lpszClassName", w.LPCWSTR)]


class NOTIFYICONDATA(c.Structure):
    _fields_ = [("cbSize", w.DWORD), ("hWnd", w.HWND), ("uID", w.UINT),
                ("uFlags", w.UINT), ("uCallbackMessage", w.UINT),
                ("hIcon", w.HICON), ("szTip", w.WCHAR * 128),
                ("dwState", w.DWORD), ("dwStateMask", w.DWORD),
                ("szInfo", w.WCHAR * 256), ("uTimeoutOrVersion", w.UINT),
                ("szInfoTitle", w.WCHAR * 64), ("dwInfoFlags", w.DWORD),
                ("guidItem", c.c_byte * 16), ("hBalloonIcon", w.HICON)]


class TrayIcon:
    def __init__(self, icon_path, events):
        icon = Path(icon_path)
        if not icon.is_absolute():
            # Tests and source launches use the workspace as cwd, while a frozen
            # build resolves assets from its bundled root.  LoadImageW does not
            # search relative to this module, so make the source asset explicit.
            source_root = Path(__file__).resolve().parent.parent
            candidate = source_root / icon
            if candidate.is_file():
                icon = candidate
        self.icon_path = str(icon)
        self.events = events
        self.hwnd = None
        self.icon = None
        self.added = False
        self.user = None
        self.shell = None
        self.kernel = None
        self.ready = threading.Event()
        self.error = None
        self.thread = threading.Thread(target=self.run, daemon=True, name="DontBuyMic-tray")

    @property
    def available(self):
        return self.added and self.thread.is_alive()

    def start(self):
        self.thread.start()
        self.ready.wait(2)

    def run(self):
        self.user = c.WinDLL("user32", use_last_error=True)
        self.shell = c.WinDLL("shell32", use_last_error=True)
        self.kernel = c.WinDLL("kernel32", use_last_error=True)
        user = self.user
        user.DefWindowProcW.argtypes = [w.HWND, w.UINT, WPARAM, LPARAM]
        user.DefWindowProcW.restype = LRESULT
        user.RegisterClassW.argtypes = [c.POINTER(WNDCLASS)]
        user.RegisterClassW.restype = w.ATOM
        user.UnregisterClassW.argtypes = [w.LPCWSTR, w.HINSTANCE]
        user.CreateWindowExW.argtypes = [w.DWORD, w.LPCWSTR, w.LPCWSTR, w.DWORD,
                                       c.c_int, c.c_int, c.c_int, c.c_int,
                                       w.HWND, w.HMENU, w.HINSTANCE, w.LPVOID]
        user.CreateWindowExW.restype = w.HWND
        user.DestroyWindow.argtypes = [w.HWND]
        user.LoadImageW.argtypes = [w.HINSTANCE, w.LPCWSTR, w.UINT, c.c_int, c.c_int, w.UINT]
        user.LoadImageW.restype = w.HANDLE
        user.DestroyIcon.argtypes = [w.HICON]
        user.RegisterWindowMessageW.argtypes = [w.LPCWSTR]
        user.RegisterWindowMessageW.restype = w.UINT
        user.GetMessageW.argtypes = [c.POINTER(w.MSG), w.HWND, w.UINT, w.UINT]
        user.GetMessageW.restype = c.c_int
        user.TranslateMessage.argtypes = [c.POINTER(w.MSG)]
        user.DispatchMessageW.argtypes = [c.POINTER(w.MSG)]
        user.DispatchMessageW.restype = LRESULT
        user.PostMessageW.argtypes = [w.HWND, w.UINT, WPARAM, LPARAM]
        user.CreatePopupMenu.restype = w.HMENU
        user.AppendMenuW.argtypes = [w.HMENU, w.UINT, c.c_size_t, w.LPCWSTR]
        user.TrackPopupMenu.argtypes = [w.HMENU, w.UINT, c.c_int, c.c_int, c.c_int, w.HWND, c.c_void_p]
        user.TrackPopupMenu.restype = w.UINT
        user.DestroyMenu.argtypes = [w.HMENU]
        user.GetCursorPos.argtypes = [c.POINTER(w.POINT)]
        user.SetForegroundWindow.argtypes = [w.HWND]
        self.shell.Shell_NotifyIconW.argtypes = [w.DWORD, c.POINTER(NOTIFYICONDATA)]
        self.shell.Shell_NotifyIconW.restype = w.BOOL
        self.kernel.GetModuleHandleW.argtypes = [w.LPCWSTR]
        self.kernel.GetModuleHandleW.restype = w.HMODULE
        instance = self.kernel.GetModuleHandleW(None)
        name = "DontBuyMicTray_" + uuid.uuid4().hex
        registered = False
        self.data = NOTIFYICONDATA()
        self.callback = WNDPROC(self.window_proc)
        self.taskbar_created = user.RegisterWindowMessageW("TaskbarCreated")
        try:
            cls = WNDCLASS()
            cls.lpfnWndProc = self.callback
            cls.hInstance = instance
            cls.lpszClassName = name
            if not user.RegisterClassW(c.byref(cls)):
                raise c.WinError(c.get_last_error())
            registered = True
            self.hwnd = user.CreateWindowExW(0, name, "DontBuyMic Tray", 0, 0, 0, 0, 0, None, None, instance, None)
            if not self.hwnd:
                raise c.WinError(c.get_last_error())
            self.icon = user.LoadImageW(None, self.icon_path, 1, 32, 32, 0x0010)
            if not self.icon:
                raise c.WinError(c.get_last_error())
            self.data.cbSize = c.sizeof(NOTIFYICONDATA)
            self.data.hWnd = self.hwnd
            self.data.uID = 1
            self.data.uFlags = 1 | 2 | 4  # NIF_MESSAGE | NIF_ICON | NIF_TIP
            self.data.uCallbackMessage = WM_TRAY
            self.data.hIcon = self.icon
            self.data.szTip = "DontBuyMic · 클릭하여 열기 / 우클릭하여 종료"
            self.add_icon()
            self.ready.set()
            message = w.MSG()
            while user.GetMessageW(c.byref(message), None, 0, 0) > 0:
                user.TranslateMessage(c.byref(message))
                user.DispatchMessageW(c.byref(message))
        except Exception as error:
            self.error = str(error)
            self.events.put(("tray_error", self.error))
        finally:
            self.added = False
            if self.data.hWnd:
                self.shell.Shell_NotifyIconW(2, c.byref(self.data))  # NIM_DELETE
            if self.hwnd:
                user.DestroyWindow(self.hwnd)
                self.hwnd = None
            if self.icon:
                user.DestroyIcon(self.icon)
            if registered:
                user.UnregisterClassW(name, instance)
            self.ready.set()

    def add_icon(self):
        self.added = bool(self.shell.Shell_NotifyIconW(0, c.byref(self.data)))
        if not self.added:
            raise RuntimeError("Windows 트레이 아이콘을 등록하지 못했습니다.")

    def window_proc(self, hwnd, message, wparam, lparam):
        try:
            if message == WM_TRAY:
                if lparam == WM_LBUTTONUP:
                    self.events.put(("tray_open", ""))
                elif lparam == WM_RBUTTONUP:
                    self.show_menu(hwnd)
                return 0
            if message == WM_COPYDATA:
                # A second launch asks this instance to show its window.  The
                # audio transport is left completely alone.
                data = c.cast(lparam, c.POINTER(CopyDataStruct))
                if data.contents.dwData == COPYDATA_MAGIC:
                    self.events.put(("tray_open", ""))
                return 0
            if message == self.taskbar_created:
                self.add_icon()
                return 0
            if message == WM_CLOSE:
                self.user.DestroyWindow(hwnd)
                return 0
            if message == WM_DESTROY:
                self.hwnd = None
                self.user.PostQuitMessage(0)
                return 0
        except Exception as error:
            self.events.put(("tray_error", str(error)))
        return self.user.DefWindowProcW(hwnd, message, wparam, lparam)

    def show_menu(self, hwnd):
        menu = self.user.CreatePopupMenu()
        if not menu:
            return
        try:
            self.user.AppendMenuW(menu, 0, 1, "DontBuyMic 열기")
            self.user.AppendMenuW(menu, 0x0800, 0, None)
            self.user.AppendMenuW(menu, 0, 2, "종료")
            point = w.POINT()
            self.user.GetCursorPos(c.byref(point))
            self.user.SetForegroundWindow(hwnd)
            command = self.user.TrackPopupMenu(menu, 0x0100 | 0x0002, point.x, point.y, 0, hwnd, None)
            self.user.PostMessageW(hwnd, 0, 0, 0)
            if command:
                self.events.put(("tray_open" if command == 1 else "tray_quit", ""))
        finally:
            self.user.DestroyMenu(menu)

    def stop(self):
        """Close the message window and wait for the native thread to finish."""
        if self.hwnd and self.user:
            self.user.PostMessageW(self.hwnd, WM_CLOSE, 0, 0)
        if self.thread.is_alive():
            self.thread.join(timeout=3)
