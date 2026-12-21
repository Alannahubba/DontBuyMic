"""DontBuyMic PC receiver.

UI layer redesigned for a modern, consistent look. Audio transport,
discovery, USB connection, startup registration and tray behaviour are
unchanged and live in core.py / connect.py / startup.py / tray.py.

Output has two modes:

  PC 마이크 모드 (기본)  the phone's microphone is written to VB-CABLE Input,
                        so Discord, games and OBS read it from CABLE Output.
                        Requires VB-CABLE; never falls back to a speaker.

  스피커 모드            the phone's microphone is played back on a real output
                        device for monitoring and karaoke.

The chosen mode and device are saved in settings.py and restored on the next
run.  Manual device selection and the device refresh live in the collapsible
advanced settings so the main window stays short on small screens.

Switching between the two modes while receiving restarts only the audio output
stream.  The TCP receiver, the UDP discovery responder, the accepted client and
the connection code keep running, so the phone never has to reconnect, and the
PortAudio indices are preserved because PortAudio is never re-initialised.
"""
import array
import ipaddress
import queue
import secrets
import socket
import subprocess
import sys
import tkinter as tk
import tkinter.font as tkfont
import threading
import ctypes
import webbrowser
from pathlib import Path
import time
from tkinter import ttk, messagebox

import sounddevice as sd
import route_guard
from karaoke import Karaoke

VERSION = "0.2.8"
from plc import Concealer
from core import AudioBuffer, Receiver, RATE, FRAMES, PORT
from connect import DiscoveryServer, connect_usb, terminate_adb, release_reverse
import devices as device_select
import settings
import startup
import tethering
from instance import SingleInstanceLock, request_window_open
from tray import TrayIcon


# ─── Design tokens ───────────────────────────────────────────────────────────
BG = "#F2F5FA"
CARD = "#FFFFFF"
CARD_BORDER = "#E3E6EB"
TEXT = "#14243B"
TEXT_SECONDARY = "#5A6472"
TEXT_MUTED = "#53657D"
ACCENT = "#245EE8"
ACCENT_HOVER = "#1D4ED8"
SUCCESS = "#15803D"
SUCCESS_HOVER = "#166534"
SUCCESS_LIGHT = "#ECFDF5"
WARNING = "#B45309"
WARNING_LIGHT = "#FFFBEB"
DANGER = "#B91C39"
DANGER_HOVER = "#92142C"
DANGER_LIGHT = "#FEF2F2"
IDLE = "#9CA3AF"
SECONDARY_BG = "#F1F3F6"
SECONDARY_HOVER = "#E4E7EC"
SECONDARY_TEXT = "#374151"
DISABLED = "#D8DCE2"
SLIDER_TRACK = "#D6DAE1"
METER_BG = "#E8EBEF"
METER_FILL = "#2563EB"
METER_HOT = "#DC2626"

UI_FONT = "맑은 고딕"
KOREAN_FONT = "맑은 고딕"
MONO_FONT = "Consolas"

# The four tabs of the advanced settings window, in display order (Stage 3A).
SETTINGS_TABS = (("general", "일반"), ("usb", "연결 설정"),
                 ("output", "출력 장치"), ("manual", "수동 연결"))


def font(size, weight="normal"):
    """Use a consistent typeface for Korean and Latin labels."""
    return (UI_FONT, size, weight)


def mono(size, weight="normal"):
    return (MONO_FONT, size, weight)


def ui_scale(root):
    """Pixel multiplier for the current Windows display scale.

    Tk reports its DPI as scaling = DPI / 72, so 1.3333 is the plain 96 DPI
    (100 %) reference. Tk already scales point fonts by that factor, and every
    pixel padding, control height and window size here uses the same factor so
    the layout keeps its proportions at 125 %, 150 % or 200 %.
    """
    try:
        return max(1.0, float(root.tk.call("tk", "scaling")) / 1.3333)
    except tk.TclError:
        return 1.0


def declare_dpi_awareness():

    """Ask Windows for real pixel sizes before the first window exists.

    Without this Windows stretches the whole window as a bitmap on scaled
    displays, which blurs text and icons.
    """
    if sys.platform != "win32":
        return
    try:
        import ctypes
        # PROCESS_PER_MONITOR_DPI_AWARE_V2 = -6 (Windows 10 1703+)
        ctypes.windll.user32.SetProcessDpiAwarenessContext(ctypes.c_void_p(-6))
    except (AttributeError, OSError):
        try:
            import ctypes
            ctypes.windll.shcore.SetProcessDpiAwareness(2)
        except (AttributeError, OSError):
            pass


def local_addresses():
    """Include USB tethering adapters, even if they aren't the default route."""
    addresses = set()
    try:
        if sys.platform == "win32":
            result = subprocess.run(
                ["powershell.exe", "-NoProfile", "-Command",
                 "Get-NetIPAddress -AddressFamily IPv4 | ForEach-Object { $_.IPAddress }"],
                capture_output=True, text=True, timeout=10,
                creationflags=subprocess.CREATE_NO_WINDOW)
            candidates = result.stdout.splitlines()
        else:
            candidates = socket.gethostbyname_ex(socket.gethostname())[2]
        for value in candidates:
            try:
                ip = ipaddress.ip_address(value.strip())
                if ip.version == 4 and not ip.is_loopback and not ip.is_link_local:
                    addresses.add(str(ip))
            except ValueError:
                pass
    except (OSError, subprocess.TimeoutExpired):
        pass
    return sorted(addresses)


def work_area(root):
    """(x, y, width, height) of the monitor work area in physical pixels.

    GetMonitorInfo already excludes the taskbar, and because the process is
    per-monitor DPI aware the values are real pixels, matching what Tk reports
    for winfo_screenwidth/height. Falls back to the full screen when the
    Windows call is unavailable.
    """
    if sys.platform == "win32":
        try:
            from ctypes import wintypes

            class MONITORINFO(ctypes.Structure):
                _fields_ = [("cbSize", wintypes.DWORD),
                            ("rcMonitor", wintypes.RECT),
                            ("rcWork", wintypes.RECT),
                            ("dwFlags", wintypes.DWORD)]

            user32 = ctypes.windll.user32
            user32.MonitorFromWindow.restype = wintypes.HMONITOR
            user32.MonitorFromWindow.argtypes = [wintypes.HWND, wintypes.DWORD]
            user32.GetMonitorInfoW.restype = wintypes.BOOL
            user32.GetMonitorInfoW.argtypes = [wintypes.HMONITOR,
                                               ctypes.POINTER(MONITORINFO)]
            monitor = user32.MonitorFromWindow(wintypes.HWND(root.winfo_id()),
                                               2)  # MONITOR_DEFAULTTONEAREST
            info = MONITORINFO()
            info.cbSize = ctypes.sizeof(MONITORINFO)
            if monitor and user32.GetMonitorInfoW(monitor, ctypes.byref(info)):
                # A ctypes structure is not iterable, so unpacking the RECT raised
                # TypeError here and the whole call fell through to the full-screen
                # fallback: the taskbar was never excluded and the work area was
                # reported as the monitor's full size.  Reading the four fields by
                # name keeps the taskbar-free area the callers clamp against.
                rect = info.rcWork
                left, top = int(rect.left), int(rect.top)
                right, bottom = int(rect.right), int(rect.bottom)
                return (left, top, right - left, bottom - top)
        except Exception:
            pass
    return (0, 0, root.winfo_screenwidth(), root.winfo_screenheight())


def clamp_to_work_area(origin, extent, size, value):
    """Keep *value* inside one axis of the work area that starts at *origin*.

    A monitor placed to the left of or above the primary one has a negative
    origin, so the clamp has to be measured from that origin.  Clamping against
    0 instead pulled the window (or a tooltip) onto the primary monitor.  When
    the item is larger than the work area it is pinned to the origin rather than
    pushed past it, which a plain min()/max() pair did.
    """
    origin = int(origin)
    size = int(size)
    high = origin + max(0, int(extent) - size)
    return max(origin, min(int(value), high))


# ─── Custom widgets ──────────────────────────────────────────────────────────

class StatusDot(tk.Canvas):
    """Small circle that carries the connection state."""

    def __init__(self, parent, background, size=12):
        super().__init__(parent, width=size, height=size, bg=background,
                         highlightthickness=0)
        self._size = size
        self._color = IDLE
        self._pulse = 0
        self._draw()

    def set_color(self, color):
        if color != self._color:
            self._color = color
            self._draw()

    def pulse(self):
        """Soft breathing for the waiting state, without repainting every tick."""
        self._pulse = (self._pulse + 1) % 2
        self._draw()

    def _draw(self):
        self.delete("all")
        s = self._size
        inset = 2 if self._pulse else 1
        self.create_oval(inset, inset, s - inset, s - inset,
                         fill=self._color, outline="")


class LevelMeter(tk.Canvas):
    """Audio level bar with interpolated motion and a decaying peak marker."""

    def __init__(self, parent, height=26):
        super().__init__(parent, height=height, bg=METER_BG, highlightthickness=0)
        self._height = height
        self._level = 0.0
        self._target = 0.0
        self._peak = 0.0
        self._peak_shown = 0.0

    def set_level(self, value):
        self._target = min(1.0, abs(value) / 32768.0)

    def animate(self):
        """Called from the UI tick; smooths the bar so it never flickers."""
        if self._target > self._peak:
            self._peak = self._target
        else:
            self._peak = max(self._target, self._peak * 0.94)
        self._level += (self._target - self._level) * 0.4
        self._peak_shown += (self._peak - self._peak_shown) * 0.18
        if self._target < 0.004 and self._level < 0.004 and self._peak_shown < 0.004:
            self._level = self._peak_shown = 0.0
        self._draw()

    def reset(self):
        self._level = self._target = self._peak = self._peak_shown = 0.0
        self._draw()

    def _draw(self):
        self.delete("all")
        width = self.winfo_width()
        if width < 4:
            return
        height = self._height
        pad = 3
        inner = width - pad * 2
        bar = int(inner * self._level)
        if bar > 0:
            color = METER_HOT if self._level > 0.85 else METER_FILL
            self.create_rectangle(pad, pad, pad + bar, height - pad,
                                  fill=color, outline="")
        peak = int(inner * self._peak_shown)
        if peak > 1:
            x = min(width - pad, pad + peak)
            self.create_line(x, 1, x, height - 1, fill=DANGER, width=2)


class VolumeSlider(tk.Canvas):
    """Horizontal volume slider with a blue track and exact tick marks.

    The 0 %, 100 % and 200 % ticks are drawn by the slider itself, exactly on
    the left end, the midpoint and the right end of the track, so they can
    never drift away from the slider travel the way a separate label row does.
    """

    EDGE_PAD = 12
    TRACK_Y = 12
    TRACK_HEIGHT = 6
    HANDLE_RADIUS = 8
    LABEL_Y = 36

    def __init__(self, parent, from_=0.0, to=200.0, variable=None, command=None,
                 background=CARD, **kwargs):
        super().__init__(parent, width=220, height=46, bg=background,
                         highlightthickness=0, bd=0, takefocus=1, **kwargs)
        self._from = float(from_)
        self._to = float(to)
        self._variable = variable
        self._command = command
        self.bind("<Configure>", lambda _event: self._draw())
        self.bind("<Button-1>", self._on_press)
        self.bind("<B1-Motion>", self._on_press)
        self.bind("<Key>", self._on_key)
        if variable is not None:
            variable.trace_add("write", lambda *_args: self._draw())
        self._draw()

    # ttk.Scale-compatible accessors; the app and the tests read these.
    def cget(self, option):
        if option == "from":
            return self._from
        if option == "to":
            return self._to
        return tk.Canvas.cget(self, option)

    def get(self):
        if self._variable is None:
            return self._from
        try:
            return float(self._variable.get())
        except (tk.TclError, ValueError):
            return self._from

    def set(self, value):
        if self._variable is not None:
            self._variable.set(float(value))

    def _ends(self):
        width = max(self.winfo_width(), 2 * self.EDGE_PAD + 1)
        return self.EDGE_PAD, width - self.EDGE_PAD

    def _value_to_x(self, value, x0, x1):
        span = max(self._to - self._from, 1e-9)
        return x0 + (value - self._from) / span * (x1 - x0)

    def _x_to_value(self, x):
        x0, x1 = self._ends()
        span = max(self._to - self._from, 1e-9)
        frac = min(1.0, max(0.0, (x - x0) / (x1 - x0)))
        return self._from + frac * span

    def _commit(self, value):
        if self._variable is not None:
            self._variable.set(value)
        if self._command is not None:
            self._command(str(value))

    def _on_press(self, event):
        self.focus_set()
        self._commit(round(self._x_to_value(event.x), 1))

    def _on_key(self, event):
        steps = {"Left": -5, "Down": -5, "Right": 5, "Up": 5,
                 "Prior": -25, "Next": 25}
        if event.keysym == "Home":
            value = self._from
        elif event.keysym == "End":
            value = self._to
        elif event.keysym in steps:
            value = min(self._to, max(self._from, self.get() + steps[event.keysym]))
        else:
            return
        self._commit(value)

    def _draw(self):
        self.delete("all")
        width, height = self.winfo_width(), self.winfo_height()
        if width < 4 or height < 4:
            return
        x0, x1 = self._ends()
        mid = (x0 + x1) / 2.0
        bottom = self.TRACK_Y + self.TRACK_HEIGHT / 2.0
        self.create_line(x0, self.TRACK_Y, x1, self.TRACK_Y, fill=SLIDER_TRACK,
                         width=self.TRACK_HEIGHT, capstyle="round")
        handle_x = self._value_to_x(self.get(), x0, x1)
        if handle_x > x0 + 1:
            self.create_line(x0, self.TRACK_Y, handle_x, self.TRACK_Y, fill=ACCENT,
                             width=self.TRACK_HEIGHT, capstyle="round")
        # Tick marks exactly on the two ends and the midpoint of the track.
        for tick_x in (x0, mid, x1):
            self.create_line(tick_x, bottom + 4, tick_x, bottom + 9,
                             fill=TEXT_MUTED, width=2)
        self.create_oval(handle_x - self.HANDLE_RADIUS,
                         self.TRACK_Y - self.HANDLE_RADIUS,
                         handle_x + self.HANDLE_RADIUS,
                         self.TRACK_Y + self.HANDLE_RADIUS,
                         fill="#FFFFFF", outline=ACCENT, width=2)
        label_font = font(9, "bold")
        self.create_text(x0, self.LABEL_Y, text="0%", anchor="w",
                         fill=TEXT_MUTED, font=label_font)
        self.create_text(mid, self.LABEL_Y, text="100%", anchor="center",
                         fill=TEXT_MUTED, font=label_font)
        self.create_text(x1, self.LABEL_Y, text="200%", anchor="e",
                         fill=TEXT_MUTED, font=label_font)


class ModernButton(tk.Canvas):
    """Flat button with hover/press feedback and a rounded silhouette."""

    def __init__(self, parent, text, command=None, variant="primary",
                 background=BG, width=120, height=36):
        super().__init__(parent, width=width, height=height,
                         bg=background, highlightthickness=0)
        self._text = text
        self._command = command
        self._variant = variant
        self._enabled = True
        self._hover = False
        self._pressed = False
        self.bind("<Enter>", lambda _e: self._set_hover(True))
        self.bind("<Leave>", lambda _e: self._set_hover(False))
        self.bind("<Button-1>", self._press)
        self.bind("<ButtonRelease-1>", self._release)
        self.bind("<Configure>", lambda _e: self._draw())
        self._draw()

    def configure(self, **options):
        self._text = options.pop("text", self._text)
        self._command = options.pop("command", self._command)
        self._variant = options.pop("variant", self._variant)
        if "state" in options:
            self._enabled = options.pop("state") != "disabled"
            if not self._enabled:
                self._hover = self._pressed = False
        self._draw()

    def _palette(self):
        if not self._enabled:
            return DISABLED, TEXT_MUTED
        if self._variant == "primary":
            return (ACCENT_HOVER if self._hover else ACCENT), "#FFFFFF"
        if self._variant == "success":
            return (SUCCESS_HOVER if self._hover else SUCCESS), "#FFFFFF"
        if self._variant == "danger":
            return (DANGER_HOVER if self._hover else DANGER), "#FFFFFF"
        if self._variant == "warning":
            return WARNING, "#FFFFFF"
        return (SECONDARY_HOVER if self._hover else SECONDARY_BG), SECONDARY_TEXT

    def _draw(self):
        self.delete("all")
        width, height = self.winfo_width(), self.winfo_height()
        if width < 4 or height < 4:
            return
        fill, text_color = self._palette()
        r = min(12, height // 3, width // 3)
        w, h = width - 1, height - 1
        self.create_polygon(
            r, 1, w-r, 1, w-r, 1, w, 1, w, r, w, r,
            w, h-r, w, h-r, w, h, w-r, h, w-r, h,
            r, h, r, h, 1, h, 1, h-r, 1, h-r,
            1, r, 1, r, 1, 1, r, 1,
            smooth=True, fill=fill, outline="#CBD5E1" if self._variant == "secondary" and getattr(self, "_outlined", False) else "")
        self.create_text(width // 2, height // 2, text=self._text,
                         fill=text_color, font=font(10, "bold"))

    def _set_hover(self, value):
        if self._enabled and value != self._hover:
            self._hover = value
            self._draw()

    def _press(self, _event):
        if self._enabled:
            self._pressed = True
            self._hover = True
            self._draw()

    def _release(self, event):
        if not self._enabled:
            return
        self._pressed = False
        inside = 0 <= event.x <= self.winfo_width() and 0 <= event.y <= self.winfo_height()
        self._hover = inside
        self._draw()
        if inside and self._command:
            self._command()

    def invoke(self):
        """Run the button's command the way a real click would.

        The button is a canvas, so it has no Tk -state option to read back;
        tests and other callers use this instead of simulating mouse events.
        """
        if self._enabled and self._command:
            self._command()
        return self._enabled


class MicActionButton(ModernButton):
    """Prominent app action, with the same microphone/stop cues as Android."""

    def __init__(self, parent, text, command, *, stop=False, size=116):
        self.stop_symbol = stop
        super().__init__(parent, text, command=command,
                         variant="danger" if stop else "primary",
                         background=CARD, width=size, height=size)
        self.tk.call(self._w, "configure", "-takefocus", "1")
        self.bind("<FocusIn>", lambda event: self._draw())
        self.bind("<FocusOut>", lambda event: self._draw())
        self.bind("<space>", self._keyboard_invoke)
        self.bind("<Return>", self._keyboard_invoke)

    def _keyboard_invoke(self, _event):
        self.invoke()
        return "break"

    def _draw(self):
        self.delete("all")
        w, h = self.winfo_width(), self.winfo_height()
        if min(w, h) < 20:
            return
        fill, ink = self._palette()
        d = min(w, h)
        cx, cy = w / 2, h / 2
        if self._enabled and self.focus_get() == self:
            r = d * .489
            self.create_oval(cx-r, cy-r, cx+r, cy+r, outline=ACCENT, width=max(1, d*.016))
        r = d * .453
        self.create_oval(cx-r, cy-r, cx+r, cy+r, fill=fill, outline="")
        y = cy - d * .108
        line = max(2, round(d * .024))
        if self.stop_symbol:
            a = d * .086
            self.create_rectangle(cx-a, y-a, cx+a, y+a, fill=ink, outline="")
        else:
            a, b = d * .048, d * .102
            self.create_oval(cx-a, y-b, cx+a, y+b, outline=ink, width=line)
            arc = d * .100
            self.create_arc(cx-arc, y-d*.062, cx+arc, y+d*.175, start=180,
                            extent=180, style="arc", outline=ink, width=line)
            self.create_line(cx-arc, y+d*.014, cx-arc, y+d*.053, fill=ink, width=line, capstyle="round")
            self.create_line(cx+arc, y+d*.014, cx+arc, y+d*.053, fill=ink, width=line, capstyle="round")
            self.create_line(cx, y+d*.175, cx, y+d*.224, fill=ink, width=line, capstyle="round")
            self.create_line(cx-d*.047, y+d*.224, cx+d*.047, y+d*.224, fill=ink, width=line, capstyle="round")
        self.create_text(cx, cy+d*.229, text=self._text, fill=ink, font=font(10, "bold"))


class ModeToggle(tk.Frame):
    """Two-segment control that switches between the output modes.

    The selected segment is filled with the accent colour, the other stays
    neutral, so the current mode is readable at a glance without a checkbox or
    a dropdown.  Both segments are the same size, which keeps the card the same
    height in either mode.
    """

    def __init__(self, parent, options, command, background=BG,
                 width=150, height=34):
        super().__init__(parent, bg=background)
        self._command = command
        # Not self._options: tkinter.Frame uses that name internally for its
        # pack/grid options, and shadowing it breaks pack().
        self._choices = list(options)
        self._value = self._choices[0][0]
        self._buttons = {}
        for value, text in self._choices:
            button = ModernButton(self, text=text, command=lambda value=value: self._choose(value),
                                  variant="secondary", background=background,
                                  width=max(1, width // max(1, len(self._choices))), height=height)
            button.pack(side="left", fill="x", expand=True, padx=(4, 0) if self._buttons else (0, 4))
            self._buttons[value] = button

    def _choose(self, value):
        if value != self._value:
            self._value = value
            self._draw()
            if self._command:
                self._command(value)

    def set(self, value):
        """Set the mode without firing the callback."""
        if value in self._buttons:
            self._value = value
            self._draw()

    def get(self):
        return self._value

    def _draw(self):
        for value, button in self._buttons.items():
            button.configure(variant="primary" if value == self._value else "secondary")


# ─── Application ─────────────────────────────────────────────────────────────

DEVICE_NAME_LIMIT = 40
ELLIPSIS = "…"


def truncate_device_name(full_name, limit=DEVICE_NAME_LIMIT, font=None, width=None):
    """Shorten *full_name* with an ellipsis for the narrow device card.

    The caller keeps the full name (tooltip text and persistence), so the
    shortened label never loses information.

    With a *font* and a pixel *width* the trim is measured in pixels instead of
    characters, and the ellipsis glyph is counted inside the budget: cutting the
    text until the bare string fits and appending "…" afterwards let the label
    overflow its card by exactly the width of the ellipsis.  Without them the
    character cap is applied as before.
    """
    if font is None or width is None:
        if len(full_name) <= limit:
            return full_name
        return full_name[:limit - 1].rstrip() + ELLIPSIS
    if font.measure(full_name) <= int(width):
        return full_name
    base = full_name[:limit - 1]
    budget = int(width) - font.measure(ELLIPSIS)
    while len(base) > 1 and font.measure(base) > budget:
        base = base[:-1]
    base = base.rstrip()
    if not base or font.measure(base + ELLIPSIS) > int(width):
        return ELLIPSIS            # nothing but the ellipsis fits in the card
    return base + ELLIPSIS


class App:
    def __init__(self, root, *, monitor=None):
        self.monitor = monitor
        self.routes = settings.load_routes() if monitor else {}
        self.root = root
        self.buffer = AudioBuffer()
        self.receiver = self.stream = None
        self.discovery = None
        self.usb_busy = False
        self.events = queue.SimpleQueue()
        self.tray = None
        self.muted = False
        self.gain = 1.0
        self.fx = None
        self.guard_hits = self.output_gaps = 0
        self.last_diag = None
        self.echo_params = (.25, 9)
        self.level = 0
        self.channels = 2
        self.receiving = False
        self.connected = False
        # True when PCM audio packets are actively flowing through the callback.
        # Distinguishes "connected but silent" from "no data at all".
        self.audio_active = False
        # True when the output stream opened successfully.
        self.audio_output_ok = False
        # Cached raw device list for safe cable-watch during active streams.
        self._raw_devices = []
        # Guards against a second Receiver while the first one is still binding
        # its sockets, which is what an auto-start and a button press can cause
        # at the same moment.
        self.starting = False
        self.manual_open = True
        self.advanced_open = False
        # The advanced settings live in their own window, built once and kept
        # hidden until the "고급 설정 보기" button is pressed.
        self.settings_dialog = None
        self._settings_pos = None
        self.level_text = "—"
        self._packet_text = ""
        self._closed = False
        self._adjusting = False
        # Stage 2C-2: one pending re-fit callback instead of one after_idle per
        # layout change.  Stage 2C-3: the geometry and minimum size actually
        # applied last time, so an unchanged layout does not re-issue them.
        # _fitting is set here as well because the scheduler can run before the
        # first fit_window() call, during the initial layout.
        self._fitting = False
        self._refit_pending = None
        self._last_geometry = None
        self._last_minsize = None
        # Stage 4/5: the first placement is the work-area origin; after that the
        # window keeps the position it was given and is only moved when a refit
        # would put it outside the work area of the monitor it sits on.
        self._placed = False
        # Last measured card width and the text written for it: a redraw, a refit
        # or the label's own <Configure> must not write the same ellipsised name
        # again, and one coalesced idle measurement replaces the duplicate
        # after_idle plus timed calls the label used to post on every refresh.
        self._device_label_width = 1
        self._device_label_shown = None
        self._device_label_fit_pending = None
        self.scale = ui_scale(root)

        # VB-CABLE auto-recovery: periodically re-enumerate audio devices while
        # PC microphone mode is active and the required cable is unavailable.
        self._cable_watch_active = False
        self._cable_watch_timer = None

        # Output mode and the remembered device, restored from the last run.
        saved = settings.load()
        self.mode = saved["mode"]
        self.saved_device_name = saved["device_name"]
        self._saved_main_geometry = saved.get("main_geometry")
        self._saved_advanced_geometry = saved.get("advanced_geometry")
        self.output_devices = []
        self.hostapis = []
        self.device_position = None

        root.title("DontBuyMic · 휴대폰 마이크")
        icon = Path(getattr(sys, "_MEIPASS", Path(__file__).resolve().parent.parent)) / "assets" / "DontBuyMic.ico"
        if icon.is_file():
            root.iconbitmap(str(icon))

        root.configure(bg=BG)
        root.option_add("*Font", font(10))

        self._build_style()
        self._build_ui()
        self.fit_window()

        self.refresh_devices()
        self.refresh_addresses()
        self.refresh_tether_status()
        self.tray = TrayIcon(icon, self.events)
        self.tray.start()
        root.protocol("WM_DELETE_WINDOW", self.hide_to_tray)
        root.after(100, self.tick)
        # Auto-start on launch in every output mode.  The TCP and UDP listeners
        # come up first and stay up even when the audio output cannot be opened,
        # so the phone can connect as soon as the PC application is running.
        # The delay lets the window finish laying out first.
        root.after(300, self.auto_start)

    # ── Style ────────────────────────────────────────────────────────────────

    def _build_style(self):
        style = ttk.Style(self.root)
        style.theme_use("clam")
        style.configure(".", font=font(10), background=BG, foreground=TEXT)
        style.configure("TFrame", background=BG)
        style.configure("Surface.TFrame", background=CARD)
        # Stretch the center and edges, keeping each corner at its DPI-scaled size.
        r = max(6, self.px(12))
        side = 2 * r + 96
        tile = self._card_tile = tk.PhotoImage(master=self.root, width=side, height=side)
        tile.put(CARD, to=(0, 0, side, side))
        for y in range(r):
            corners = []
            for x in range(r):
                distance = ((x - r) ** 2 + (y - r) ** 2) ** 0.5
                blend = min(1, max(0, distance - r + 1))
                corners.append("#%02x%02x%02x" % tuple(
                    round(255 + (v - 255) * blend) for v in (242, 245, 250)))
            for line in (y, side - 1 - y):
                tile.put([corners], to=(0, line))
                tile.put([corners[::-1]], to=(side - r, line))
        style.element_create("Panel.surface", "image", tile, border=r, sticky="nsew")
        style.layout("Panel.TFrame", [("Panel.surface", {"sticky": "nsew"})])
        style.configure("Settings.TButton", background=BG, foreground=ACCENT,
                        borderwidth=0, padding=(10, 5), font=font(10, "bold"))
        style.configure("Card.TFrame", background=CARD, relief="flat", borderwidth=1,
                        bordercolor=CARD_BORDER, lightcolor=CARD_BORDER,
                        darkcolor=CARD_BORDER)
        style.configure("TLabel", background=BG, foreground=TEXT)
        style.configure("Card.TLabel", background=CARD, foreground=TEXT)
        style.configure("Title.TLabel", background=BG, foreground=TEXT, font=font(20, "bold"))
        style.configure("Subtitle.TLabel", background=BG, foreground=TEXT_SECONDARY, font=font(10))
        style.configure("Section.TLabel", background=CARD, foreground=TEXT, font=font(11, "bold"))
        style.configure("Hint.TLabel", background=BG, foreground=TEXT_MUTED, font=font(9))
        style.configure("CardHint.TLabel", background=CARD, foreground=TEXT_MUTED, font=font(9))
        style.configure("Status.TLabel", background=CARD, foreground=TEXT, font=font(10, "bold"))
        style.configure("Warn.TLabel", background=CARD, foreground=WARNING, font=font(9))
        style.configure("WarnCard.TFrame", background=WARNING_LIGHT, relief="flat",
                        borderwidth=1, bordercolor="#FDE68A", lightcolor="#FDE68A",
                        darkcolor="#FDE68A")
        style.configure("WarnCard.TLabel", background=WARNING_LIGHT, foreground=WARNING,
                        font=font(9))
        style.configure("Device.TLabel", background=CARD, foreground=TEXT, font=font(10, "bold"))
        self._device_font = tkfont.Font(font=font(10, "bold"))
        style.configure("TButton", font=font(10, "bold"), relief="flat", borderwidth=1,
                        padding=(12, 7), background=SECONDARY_BG, foreground=SECONDARY_TEXT,
                        bordercolor=CARD_BORDER, lightcolor=CARD_BORDER, darkcolor=CARD_BORDER)
        style.map("TButton",
                  background=[("disabled", DISABLED), ("active", SECONDARY_HOVER)],
                  foreground=[("disabled", TEXT_MUTED)],
                  bordercolor=[("active", SECONDARY_HOVER)])
        style.configure("TCombobox", font=font(10), fieldbackground=CARD, background=CARD,
                        foreground=TEXT, bordercolor=CARD_BORDER, lightcolor=CARD_BORDER,
                        darkcolor=CARD_BORDER, arrowsize=int(14 * self.scale), padding=6)
        style.map("TCombobox", fieldbackground=[("readonly", CARD)],
                  foreground=[("readonly", TEXT)])
        style.configure("TEntry", fieldbackground=CARD, bordercolor=CARD_BORDER,
                        lightcolor=CARD_BORDER, darkcolor=CARD_BORDER, padding=6)
        # The only slider lives inside a card, so its background matches the card.
        style.configure("TScale", background=CARD, troughcolor=SLIDER_TRACK,
                        borderwidth=0, relief="flat")
        # Stage 3A: the tab strip of the settings window uses the palette that is
        # already defined above; no new colour is introduced.  Stage 1: the
        # geometry is declared for both states, so the active tab keeps exactly
        # the box the inactive tabs get and only the colours change.
        style.configure("TNotebook", background=BG, borderwidth=0,
                        tabmargins=(0, 0, 0, 0))
        style.configure("TNotebook.Tab", padding=(self.px(12), self.px(7)),
                        font=font(10, "bold"), background=BG,
                        foreground=TEXT_SECONDARY, borderwidth=1,
                        expand=(0, 0, 0, 0))
        style.map("TNotebook.Tab",
                  background=[("selected", CARD)],
                  foreground=[("selected", ACCENT)])

    def px(self, value):
        return max(1, int(value * self.scale))

    def _apply_wraplength(self, width):
        """Set every wrapped label to *width*; return True when anything changed."""
        changed = False
        for label in self.wrapped_labels:
            # Warning labels are nested inside two padded cards.
            target = max(1, width - self.px(52))
            if label is self.status_label:
                target = max(self.px(100), width - self.px(190))
            if label in (getattr(self, "mode_warning_label", None),
                         getattr(self, "speaker_warning_label", None)):
                target = max(1, width - self.px(74))
            if int(label.cget("wraplength") or 0) != target:
                label.configure(wraplength=target)
                changed = True
        return changed

    def _wrap_text(self, event=None):
        """Wrap long status and guidance text to the current width so a narrow
        window or a large DPI scale never clips it."""
        width = max(self.px(240), (event.width if event else self.outer.winfo_width()) - self.px(6))
        if self._apply_wraplength(width) and not self._closed:
            # Wrapping changes the requested height; re-fit once the relayout
            # settled so the window hugs the content instead of keeping the
            # height measured before the first wrap.
            self._schedule_refit()

    def _schedule_refit(self):
        """Queue one re-fit for the whole batch of layout changes.

        Every content-height change used to post its own after_idle, so the
        packet line, the wrap handler and the resize handler could pile up
        dozens of identical re-fits while a stream is running.  Only one
        pending id is kept: a second change arriving before the idle slot runs
        is absorbed, and nothing is queued after close or from the synchronous
        layout inside fit_window(), because that fit already measures the same
        content."""
        if self._closed or getattr(self, "_fitting", False) or self._refit_pending is not None:
            return
        self._refit_pending = self.root.after_idle(self._refit_window)

    def _cancel_refit(self):
        """Drop the pending callback; called on close so it can never fire
        against a destroyed window."""
        if self._refit_pending is None:
            return
        pending, self._refit_pending = self._refit_pending, None
        try:
            self.root.tk.call("after", "cancel", pending)
        except tk.TclError:
            pass

    def _refit_window(self):
        # The pending id is released before fitting so a genuine content-height
        # change discovered by this fit can still queue a follow-up.
        self._refit_pending = None
        if self._closed or self._adjusting or getattr(self, "_fitting", False):
            return
        self.fit_window()

    def fit_window(self):
        """Size the window from the layout's own request, capped to the
        monitor work area so the taskbar and the screen edge are never
        covered. When the content is taller than the work area the window
        stays at the work-area height and the scrollable frame takes over.
        Called once at startup and whenever a section expands or collapses."""
        if getattr(self, "_fitting", False):
            return
        self._fitting = True
        try:
            work_x, work_y, work_w, work_h = work_area(self.root)
            pad = self.outer.winfo_x() * 2
            max_w = max(1, work_w - 24)
            min_w = min(self.px(420), max_w)
            # Wrapping changes the requested width and the requested height
            # at the same time, so iterate to a fixed point instead of
            # trusting a single measurement (a stale measurement leaves a
            # blank band under the cards).
            # Keep the mapped window width on content-only refits. Wrapped
            # labels otherwise feed their requested width back into the next
            # fit, making mode changes widen the window progressively.
            saved_geometry = getattr(self, "_saved_main_geometry", None)
            if saved_geometry:
                # Preserve the saved width and position, but migrate older short
                # startup geometries.  The main window should show every primary
                # control, including the Advanced Settings button, without a
                # scrollbar on a normal-height display.
                width, _saved_height, x, y = saved_geometry
                height = max(self.outer.winfo_reqheight() + pad, self.px(560))
                height = min(height, max(1, work_h - 24))
                self._saved_main_geometry = None
            elif getattr(self, "_placed", False):
                if not self.root.winfo_viewable():
                    return
                # Stage 2: content refreshes never re-fit a user's actual size.
                # Read the mapped geometry instead of the last request; the window
                # manager may have applied a manual resize between callbacks.
                width = max(1, self.root.winfo_width())
                height = max(1, self.root.winfo_height())
            else:
                # Only the first fit is content-driven.  Low-resolution displays
                # still get the same work-area cap and the canvas supplies scroll.
                width = min(max(min_w, self.outer.winfo_reqwidth() + pad),
                            max(1, work_w - 24))
                height = max(self.outer.winfo_reqheight() + pad, self.px(560))
                height = min(height, max(1, work_h - 24))
            # Tk may briefly report its 200 px default before Windows maps
            # the requested geometry; it is never a usable saved width.
            width = max(min_w, min(width, max_w))
            height = min(height, max(1, work_h - 24))
            self._apply_wraplength(max(self.px(240), width - self.px(6)))
            self.root.update_idletasks()
            if getattr(self, "_placed", False):
                # Wrapping is measured for the existing viewport; it must not
                # feed a new requested height back into the main window.
                height = min(max(1, self.root.winfo_height()), max(1, work_h - 24))
            # Keep the position the user chose.  The work-area origin is used
            # only for the very first placement; afterwards the window is moved
            # only when the new size would push it outside the work area of the
            # monitor it sits on (work_area() follows the window across monitors).
            if getattr(self, "_placed", False):
                x, y = self.root.winfo_x(), self.root.winfo_y()
            if not getattr(self, "_placed", False):
                if not saved_geometry:
                    x, y = work_x, work_y
                self._placed = True
            x = clamp_to_work_area(work_x, work_w, width, x)
            y = clamp_to_work_area(work_y, work_h, height, y)
            # The idle re-fit measures the same layout over and over, so the two
            # Tcl calls are skipped when the values we applied last time are
            # identical.  The cache records what fit_window requested, not what
            # the window manager reports now, so a manual resize is still brought
            # back to the fitted size by the next call; the first placement, the
            # chosen position, the work-area clamp and the DPI scale are unchanged.
            self._apply_root_minsize(min_w, min(self.px(460), height))
            self._apply_root_geometry(width, height, x, y)
            self._update_scrollbar()
        finally:
            self._fitting = False

    def _apply_root_minsize(self, min_w, min_h):
        """Issue minsize() only when the minimum actually changed."""
        minimum = (min_w, min_h)
        if minimum == getattr(self, "_last_minsize", None):
            return False
        self.root.minsize(min_w, min_h)
        self._last_minsize = minimum
        return True

    def _apply_root_geometry(self, width, height, x, y):
        """Issue geometry() only when the size or the position actually changed."""
        spec = f"{width}x{height}+{x}+{y}"
        if spec == getattr(self, "_last_geometry", None):
            return False
        self.root.geometry(spec)
        self._last_geometry = spec
        return True

    # ── Layout ───────────────────────────────────────────────────────────────

    def _build_ui(self):
        pad = self.px(22)
        # Scrollable shell: the content frame lives inside a canvas so the
        # window can stay within the work area while the content scrolls.
        self.canvas = tk.Canvas(self.root, bg=BG, highlightthickness=0,
                                bd=0, takefocus=0)
        self.canvas.pack(side="left", fill="both", expand=True)
        self.scrollbar = ttk.Scrollbar(self.root, orient="vertical",
                                       command=self.canvas.yview)
        self.canvas.configure(yscrollcommand=self._scrollbar_changed)
        self._scroll_window = self.canvas.create_window((0, 0), anchor="nw")
        outer = self.outer = ttk.Frame(self.canvas, padding=(self.px(12), self.px(9)))
        self.canvas.itemconfigure(self._scroll_window, window=outer)
        self.canvas.bind("<Configure>", self._on_canvas_configure)
        self.canvas.bind("<MouseWheel>", self._on_mouse_wheel)
        self.root.bind("<MouseWheel>", self._on_mouse_wheel)
        self.root.bind("<Button-4>", self._on_mouse_wheel)
        self.root.bind("<Button-5>", self._on_mouse_wheel)
        self.root.bind("<Configure>", self._on_window_configure)

        # Match the phone app: one prominent action; configuration stays secondary.
        header = ttk.Frame(outer)
        header.pack(fill="x", pady=(0, self.px(10)))
        title_stack = ttk.Frame(header)
        title_stack.pack(side="left", fill="x", expand=True)
        ttk.Label(title_stack, text="DontBuyMic", style="Title.TLabel").pack(anchor="w")
        ttk.Label(title_stack, text="휴대폰을 PC 마이크로", style="Hint.TLabel").pack(anchor="w")
        self.advanced_toggle = ttk.Button(header, text="고급 설정 보기", style="Settings.TButton",
                                          command=self.toggle_advanced)
        self.advanced_toggle.pack(side="right", anchor="n", padx=(self.px(6), 0))

        # Advanced panel: a single non-modal window of its own, created hidden,
        # so opening it never resizes or moves the primary window.  Autostart and
        # the long help text are moved there so the primary window stays compact.
        self._build_settings_dialog()

        # Sign-in startup row (moved into the advanced panel, General tab).
        startup_row = ttk.Frame(self.tab_general)
        startup_row.pack(fill="x", pady=(0, 4))
        self.startup_status = tk.StringVar()
        ttk.Label(startup_row, textvariable=self.startup_status,
                  style="Hint.TLabel").pack(side="left")
        self.startup_button = ttk.Button(startup_row, command=self.toggle_startup)
        self.startup_button.pack(side="right")
        self.startup_tray_var = tk.BooleanVar(value=False)
        self.startup_tray_check = ttk.Checkbutton(self.tab_general, text="\ud2b8\ub808\uc774\uc5d0 \uc228\uaca8\uc9c4 \uc0c1\ud0dc\ub85c \uc2dc\uc791", variable=self.startup_tray_var, command=self.toggle_startup_tray)
        self.startup_tray_check.pack(anchor="w", padx=12, pady=(0, 4))
        self.refresh_startup()
        version_row = ttk.Frame(self.tab_general)
        version_row.pack(fill="x", pady=(6, 0))
        self.version_label = ttk.Label(version_row, text=f"\ubc84\uc804 v{VERSION}",
                                       style="Hint.TLabel", anchor="e")
        self.version_label.pack(side="right")

        # One compact live card with the primary action and actual connection data.
        hero = ttk.Frame(outer, style="Panel.TFrame", padding=(self.px(14), self.px(12)))
        hero.pack(fill="x", pady=(0, self.px(10)))
        live_row = ttk.Frame(hero, style="Surface.TFrame")
        live_row.pack(fill="x")
        controls = ttk.Frame(live_row, style="Surface.TFrame")
        controls.pack(side="left", anchor="n", padx=(0, self.px(12)))
        self.start_button = MicActionButton(controls, "수신 시작", self.start, size=self.px(112))
        self.stop_button = MicActionButton(controls, "수신 중지", self.stop, stop=True, size=self.px(112))

        metrics = self.hero_metrics = ttk.Frame(live_row, style="Surface.TFrame")
        metrics.pack(side="left", fill="both", expand=True, pady=(self.px(2), 0))
        ttk.Label(metrics, text="PC 수신", style="Section.TLabel").pack(anchor="w")
        status_row = ttk.Frame(metrics, style="Surface.TFrame")
        status_row.pack(fill="x", pady=(self.px(4), self.px(9)))
        self.status_dot = StatusDot(status_row, CARD, size=self.px(10))
        self.status_dot.pack(side="left", padx=(0, self.px(7)))
        self.status = tk.StringVar(value="자동 수신 시작 중…")
        self.status_label = ttk.Label(status_row, textvariable=self.status, style="Status.TLabel")
        self.status_label.pack(side="left", fill="x", expand=True)
        self.wrapped_labels = [self.status_label]

        level_row = ttk.Frame(metrics, style="Surface.TFrame")
        level_row.pack(fill="x")
        ttk.Label(level_row, text="입력 레벨", style="CardHint.TLabel").pack(side="left")
        self.level_value = tk.StringVar(value="—")
        ttk.Label(level_row, textvariable=self.level_value, style="CardHint.TLabel",
                  font=mono(9)).pack(side="right")
        self.meter = LevelMeter(metrics, height=self.px(11))
        self.meter.pack(fill="x", pady=(self.px(3), self.px(2)))

        self.mute_button = ModernButton(metrics, text="음소거", command=self.toggle_mute,
                                        variant="secondary", background=CARD,
                                        width=self.px(92), height=self.px(30))
        self.packet_status = ttk.Label(hero, text="", style="CardHint.TLabel")
        self.tether_status = ttk.Label(hero, text="", style="CardHint.TLabel")
        self._tether_shown = False
        self.wrapped_labels.extend((self.packet_status, self.tether_status))
        self._update_transport()

        # Output mode card
        mode_card = ttk.Frame(outer, style="Panel.TFrame", padding=(self.px(14), self.px(11)))
        mode_card.pack(fill="x", pady=(0, self.px(10)))
        mode_heading = ttk.Frame(mode_card, style="Surface.TFrame")
        mode_heading.pack(fill="x")
        ttk.Label(mode_heading, text="PC 출력 방식", style="Section.TLabel").pack(side="left")
        self.mode_toggle = ModeToggle(
            mode_card,
            options=[(settings.MODE_PC_MIC, "PC 마이크 모드"),
                     (settings.MODE_SPEAKER, "스피커 모드")],
            command=self.set_mode, background=CARD,
            width=self.px(300), height=self.px(34))
        self.mode_toggle.set(self.mode)
        self.mode_toggle.pack(fill="x", pady=(self.px(5), self.px(3)))
        self.mode_description = ttk.Label(mode_card, text="", style="CardHint.TLabel",
                                          justify="left")
        self.mode_description.pack(anchor="w")
        self.wrapped_labels.append(self.mode_description)

        # Selected device, shown read-only here.  Changing it is in advanced
        # settings, so the main card stays short.
        device_row = ttk.Frame(mode_card, style="Surface.TFrame")
        device_row.pack(fill="x", pady=(self.px(4), 0))
        ttk.Label(device_row, text="출력 장치", style="CardHint.TLabel").pack(side="left")
        self.device_name = tk.StringVar(value="확인 중…")
        self.device_label = ttk.Label(device_row, textvariable=self.device_name,
                                      style="Device.TLabel", width=1)
        self.device_label.pack(side="right", fill="x", expand=True, anchor="e", padx=(self.px(10), 0))
        self._tooltip_text = ""
        self._tooltip = None
        self.device_label.bind("<Enter>", self._show_device_tooltip)
        self.device_label.bind("<Leave>", self._hide_device_tooltip)
        self.device_label.bind("<Configure>", self._fit_device_label)
        self.device_label.bind("<Map>", self._fit_device_label)

        # Guidance that replaces the device line when the mode has no usable
        # device.  Only one of the two is packed at a time.
        self.mode_warning_shown = False
        self.mode_warning = ttk.Frame(mode_card, style="WarnCard.TFrame", padding=self.px(10))
        self.mode_warning_text = tk.StringVar()
        self.mode_warning_label = ttk.Label(self.mode_warning, textvariable=self.mode_warning_text,
                                            style="WarnCard.TLabel", justify="left")
        self.mode_warning_label.pack(anchor="w")
        self.wrapped_labels.append(self.mode_warning_label)

        # "Open download page" button inside the warning card, shown only when
        # VB-CABLE is not installed and PC microphone mode is active.
        self.cable_download_button = ttk.Button(
            self.mode_warning, text="VB-CABLE 다운로드 페이지 열기",
            command=self._open_cable_download)
        # Not packed initially; _show_mode_state packs it when needed.

        # Acoustic feedback notice, shown only in speaker mode.
        self.speaker_warning_shown = False
        self.speaker_warning = ttk.Frame(mode_card, style="WarnCard.TFrame", padding=self.px(10))
        self.speaker_warning_text = tk.StringVar()
        self.speaker_warning_label = ttk.Label(self.speaker_warning,
                                               textvariable=self.speaker_warning_text,
                                               style="WarnCard.TLabel", justify="left")
        self.speaker_warning_label.pack(anchor="w")
        self.wrapped_labels.append(self.speaker_warning_label)
        panel = ttk.Frame(self.speaker_warning, style="WarnCard.TFrame")
        # Keep the feedback warning visible; effects need only one optional disclosure.
        def toggle_effects():
            if panel.winfo_manager():
                panel.pack_forget()
                effects_toggle.configure(text="노래방 설정 보기")
            else:
                panel.pack(fill="x", pady=(self.px(5), 0))
                effects_toggle.configure(text="노래방 설정 접기")
            self._sync_scroll_region()
            self._schedule_refit()
        effects_toggle = ttk.Button(self.speaker_warning, text="노래방 설정 보기", command=toggle_effects)
        effects_toggle.pack(anchor="w", pady=(self.px(4), 0))
        self.sing = tk.BooleanVar(value=False)
        strength = tk.DoubleVar(value=25)
        delay = tk.DoubleVar(value=180)
        def update(*_):
            amount = round(strength.get())
            blocks = round(delay.get() / 20)
            self.echo_params = (amount / 100, blocks)
            mix_label.configure(text=f"에코 {amount}%")
            time_label.configure(text=f"간격 {blocks*20} ms")
        self.fast_monitor = tk.BooleanVar(value=True)
        def refresh_monitor():
            if self.stream is not None and not self._restart_output():
                self._report_output_unavailable()

        def toggle():
            self.fx = Karaoke(FRAMES) if self.sing.get() else None
            for scale in scales:
                scale.configure(state="normal" if self.fx else "disabled")
            fast_button.configure(state="normal" if self.fx else "disabled")
            refresh_monitor()
        fast_button = self.fast_button = ttk.Checkbutton(
            panel, text="저지연 출력 (끊기면 해제)", variable=self.fast_monitor,
            state="disabled", command=refresh_monitor)
        fast_button.grid(row=3, columnspan=2, sticky="w")
        ttk.Checkbutton(panel, text="노래방 모드 · 하울링 자동 억제",
                        variable=self.sing, command=toggle).grid(row=0, columnspan=2, sticky="w")
        panel.columnconfigure(1, weight=1)
        self.echo_scales = scales = []
        for row, (var, low, high) in enumerate(((strength, 0, 60), (delay, 80, 300)), 1):
            label = ttk.Label(panel, width=14, style="CardHint.TLabel")
            label.grid(row=row, column=0, sticky="w")
            if row == 1:
                mix_label = label
            else:
                time_label = label
            scale = ttk.Scale(panel, from_=low, to=high, variable=var, state="disabled")
            scale.grid(row=row, column=1, sticky="ew")
            scales.append(scale)
            var.trace_add("write", update)
        update()

        # Volume and level card
        audio_card = ttk.Frame(outer, style="Panel.TFrame", padding=(self.px(14), self.px(11)))
        audio_card.pack(fill="x", pady=(0, self.px(4)))
        volume_row = ttk.Frame(audio_card, style="Surface.TFrame")
        volume_row.pack(fill="x")
        ttk.Label(volume_row, text="마이크 음량", style="Section.TLabel").pack(side="left")
        self.volume = tk.DoubleVar(value=100)
        self.volume_value = tk.StringVar(value="100%")
        ttk.Label(volume_row, textvariable=self.volume_value,
                  style="CardHint.TLabel", font=font(11, "bold")).pack(side="right")
        self.volume.trace_add("write", self._volume_changed)
        self.volume_scale = VolumeSlider(audio_card, from_=0, to=200, variable=self.volume,
                                         command=lambda value: setattr(self, "gain", float(value) / 100))
        self.volume_scale.pack(fill="x", pady=(6, 4))
        # The 0 % / 100 % / 200 % ticks are drawn by the slider itself so they
        # sit exactly on the track ends and its midpoint.

        # Guidance (moved into the advanced panel to keep the main window short):
        # it belongs to the General tab, and is created with that tab as parent.
        self.help_label = ttk.Label(self.tab_general, text="자동 수신 중 · 휴대폰에서 PC 자동 찾기 또는 USB 테더링 연결\n"
                              "X 버튼: 트레이로 숨기기 · 종료: 트레이 아이콘 우클릭",
                  style="Hint.TLabel", justify="left")
        self.help_label.pack(anchor="w", pady=(0, 14))
        outer.bind("<Configure>", self._wrap_text)
        self._sync_scroll_region()

        usb_card = ttk.Frame(self.tab_usb, style="Card.TFrame", padding=self.px(12))
        usb_card.pack(fill="x", pady=(4, 6))
        ttk.Label(usb_card, text="USB 테더링 · 권장", style="Section.TLabel").pack(anchor="w")
        ttk.Label(usb_card, text="폰 설정에서 USB 테더링 켜기\nUSB 디버깅 불필요", style="CardHint.TLabel", justify="left").pack(anchor="w", pady=(3, 5))
        self.tether_button = ModernButton(usb_card, text="테더링 주소 확인", command=self.tether_detect, variant="primary", background=CARD, width=self.px(220), height=self.px(38))
        self.tether_button.pack(fill="x")
        adb_card = ttk.Frame(self.tab_usb, style="Card.TFrame", padding=self.px(12))
        adb_card.pack(fill="x", pady=(0, 4))
        ttk.Label(adb_card, text="ADB 연결 · 대체 연결 방식", style="Section.TLabel").pack(anchor="w")
        ttk.Label(adb_card, text="테더링 및 Wi-Fi 연결이 어려울 때 사용\nUSB 디버깅 필요", style="CardHint.TLabel", justify="left").pack(anchor="w", pady=(3, 5))
        self.usb_button = ModernButton(adb_card, text="ADB 연결", command=self.usb_connect, variant="secondary", background=CARD, width=self.px(220), height=self.px(38))
        self.usb_button.pack(fill="x")

        device_card = ttk.Frame(self.tab_output, style="Card.TFrame", padding=self.px(14))
        device_card.pack(fill="x", pady=(0, 10))
        ttk.Label(device_card, text="출력 장치 직접 선택", style="Section.TLabel").pack(anchor="w")
        ttk.Label(device_card, text="PC 마이크 모드는 가상 케이블 입력만 선택할 수 있습니다.",
                  style="CardHint.TLabel").pack(anchor="w", pady=(2, 8))
        self.devices = ttk.Combobox(device_card, state="readonly")
        self.devices.pack(fill="x")
        self.devices.bind("<<ComboboxSelected>>", self._device_chosen)
        ttk.Button(device_card, text="오디오 장치 새로고침",
                   command=self.refresh_devices).pack(anchor="w", pady=(8, 0))

        # Manual connection details are always visible on this tab.
        self.manual = ttk.Frame(self.tab_manual, style="Card.TFrame", padding=self.px(14))
        self.address = tk.StringVar(value="주소 확인 중…")
        self.token = tk.StringVar(value=f"{secrets.randbelow(1000000):06d}")
        ttk.Label(self.manual, text="PC 주소", style="CardHint.TLabel").pack(anchor="w")
        ttk.Entry(self.manual, textvariable=self.address, state="readonly",
                  font=mono(10)).pack(fill="x", pady=(3, 10))
        ttk.Label(self.manual, text="연결 코드", style="CardHint.TLabel").pack(anchor="w")
        ttk.Label(self.manual, textvariable=self.token, font=mono(16, "bold"),
                  foreground=ACCENT, background=CARD).pack(anchor="w", pady=(3, 10))
        ttk.Button(self.manual, text="주소 새로고침",
                   command=self.refresh_addresses).pack(anchor="w")

        self.manual.pack(fill="x")
        self._show_mode_state()

    # ── Output mode ──────────────────────────────────────────────────────────

    def set_mode(self, mode):
        """Switch the output mode without breaking the connection.

        Only the audio output stream is restarted.  The TCP receiver, the UDP
        discovery responder, the accepted client and the connection code are all
        left exactly as they are, so switching from PC microphone mode to speaker
        mode (or back) while the phone is streaming does not force a reconnect,
        and PortAudio is never re-initialised, which keeps every device index
        valid.
        """
        if mode not in settings.MODES:
            return
        if mode == self.mode:
            return
        if getattr(self, "monitor", None):
            self.monitor.enabled = False
        if getattr(self, "fx", None) is not None:
            self.fx = None
            self.sing.set(False)
            self.fast_button.configure(state="disabled")
            for scale in self.echo_scales:
                scale.configure(state="disabled")
        self.mode = mode
        self._apply_device_selection()
        self._show_mode_state()
        self._save_settings()
        if self._closed:
            return
        # While the listeners are still coming up, start() opens the stream from
        # self.mode and self.device_position, so it picks up the new device on
        # its own; opening one here would build a second stream on that device.
        if self.receiver and not self.starting:
            if not self._restart_output():
                self._report_output_unavailable()
            else:
                self.status.set(f"{self._mode_label(mode)} 모드로 전환 · 연결은 그대로 유지됨")
        self.fit_window()
        self._sync_scroll_region()

    @staticmethod
    def _mode_label(mode):
        """Korean name of an output mode, for the status line."""
        return "PC 마이크" if mode == settings.MODE_PC_MIC else "스피커"

    def _apply_device_selection(self):
        """Choose the device for the current mode and reflect it in the UI."""
        if not self.output_devices:
            self.device_position = None
            self.devices["values"] = []
            self._clear_combobox()
            return
        pool = [device for _, device in self.output_devices]
        if getattr(self, "monitor", None):
            default = next((h["default_output_device"] for h in self.hostapis
                            if h["name"] == "Windows WASAPI"), -1)
            position = route_guard.select(self.output_devices, self.mode, self.routes.get(self.mode), default)
        else:
            position = device_select.pick_position(pool, self.mode, self.saved_device_name)
        if position is None:
            # PC microphone mode without a virtual cable: nothing is selected,
            # so nothing can start on a speaker by accident.
            self.device_position = None
            self._clear_combobox()
            return
        self.device_position = position
        self.devices.current(position)
        self.saved_device_name = self.output_devices[position][1]["name"]

    def _show_mode_state(self):
        """Refresh the mode description, the device line and the warning box."""
        has_device = self.device_position is not None
        if self.mode == settings.MODE_PC_MIC:
            description = "디스코드·OBS에서 마이크를 CABLE Output으로 선택하세요."
        else:
            description = "휴대폰 마이크 소리를 이 PC의 스피커·이어폰으로 재생합니다."
        self.mode_description.configure(text=description)

        if has_device:
            self._set_device_name(self.output_devices[self.device_position][1]["name"])
            self.mode_warning.pack_forget()
            self.cable_download_button.pack_forget()
            self.mode_warning_shown = False
            self._stop_cable_watch()
        else:
            self._set_device_name("없음")
            if self.mode == settings.MODE_PC_MIC:
                self.mode_warning_text.set(
                    device_select.cable_guidance(
                        [d for _, d in self.output_devices],
                        raw_devices=self._raw_devices or None))
                # Show the download button when CABLE Input (playback) is missing.
                cable_status = device_select.cable_endpoint_status(
                    self._raw_devices) if self._raw_devices else {"playback": False}
                if not cable_status.get("playback", False):
                    self.cable_download_button.pack(anchor="w", pady=(6, 0))
                else:
                    self.cable_download_button.pack_forget()
            else:
                self.mode_warning_text.set("사용할 수 있는 출력 장치가 없습니다.")
                self.cable_download_button.pack_forget()
            if getattr(self, "monitor", None) and self.routes.get(self.mode):
                self.mode_warning_text.set("저장한 장치를 찾을 수 없습니다. 고급 설정에서 장치를 다시 선택하세요.")
            if not self.mode_warning_shown:
                self.mode_warning.pack(fill="x", pady=(10, 0))
                self.mode_warning_shown = True
            # Start periodic re-enumeration when cable is missing in PC mic mode.
            if self.mode == settings.MODE_PC_MIC:
                self._start_cable_watch()
            else:
                self._stop_cable_watch()

        # Speaker mode always carries the feedback warning: the microphone is
        # audible in the room, so a nearby mic can start a howl.
        if self.mode == settings.MODE_SPEAKER:
            self.speaker_warning_text.set(
                "하울링을 방지하려면 이어폰을 사용하거나 "
                "휴대폰과 스피커를 멀리 두세요.")
            if not self.speaker_warning_shown:
                self.speaker_warning.pack(fill="x", pady=(8, 0))
                self.speaker_warning_shown = True
        elif self.speaker_warning_shown:
            self.speaker_warning.pack_forget()
            self.speaker_warning_shown = False
        elif self.speaker_warning_shown:
            self.speaker_warning.pack_forget()
            self.speaker_warning_shown = False
        # The warning card and the device line change the content height, so
        # re-hug the window once the relayout settles; without this a height
        # measured while the warning was visible leaves a blank band.
        self._schedule_refit()

    @property
    def device_full_name(self):
        return getattr(self, "_device_full_name", "")

    @device_full_name.setter
    def device_full_name(self, value):
        self._device_full_name = value

    def _set_device_name(self, full_name):
        """Store the full device name and show an ellipsised label for it.

        The card is narrow, so long names are truncated with an ellipsis; the
        full name stays available for the hover tooltip and in
        ``self.device_full_name``.
        """
        self.device_full_name = full_name
        self._fit_device_label()
        # Setting the text alone does not fire the label's <Configure> (its
        # allocated width is unchanged), so the label is measured once more after
        # the relayout settles.  One coalesced idle id replaces the old
        # after_idle + after(200) pair, which measured the same label twice for
        # every refresh.
        self._schedule_device_label_fit()

    def _schedule_device_label_fit(self):
        """Queue one measurement for the whole batch of label changes."""
        if self._closed or getattr(self, "_fitting", False):
            return
        if self._device_label_fit_pending is not None:
            return
        self._device_label_fit_pending = self.root.after_idle(
            self._device_label_fit_tick)

    def _cancel_device_label_fit(self):
        """Drop the pending measurement; called on close so it can never fire
        against a destroyed window."""
        if self._device_label_fit_pending is None:
            return
        pending, self._device_label_fit_pending = self._device_label_fit_pending, None
        try:
            self.root.tk.call("after", "cancel", pending)
        except tk.TclError:
            pass

    def _device_label_fit_tick(self):
        self._device_label_fit_pending = None
        if self._closed:
            return
        self._fit_device_label()

    def _fit_device_label(self, _event=None):
        """Ellipise the device name so it never clips inside the card.

        A static character cap is not enough because the card width depends
        on the window width and the DPI scale, so the visible name is also
        trimmed to the label's allocated width; the full name stays available
        in the hover tooltip and in ``device_full_name``.  The ellipsis glyph
        is part of that budget, so the trimmed label still fits.

        Nothing is written when neither the allocated width nor the visible text
        changed: the redraw loop, the coalesced refit and the label's own
        <Configure> otherwise wrote the same string over and over.
        """
        full = getattr(self, "device_full_name", "") or ""
        # Only trim to the visible width once the window is actually mapped;
        # withdrawn test windows report a meaningless 1px width.
        root_width = self.root.winfo_width() if self.root.winfo_viewable() else 1
        width = self.device_label.winfo_width() - 4 if root_width > 1 else 1
        shown = truncate_device_name(full, font=self._device_font,
                                     width=width if width > 1 else None)
        self._device_label_width = width
        self._device_label_root_width = root_width
        self._device_label_full_name = full
        self._device_label_shown = shown
        if self.device_name.get() != shown:
            self.device_name.set(shown)
        self._tooltip_text = full if shown != full else ""

    def _show_device_tooltip(self, event=None):
        text = getattr(self, "_tooltip_text", "")
        if not text or self._tooltip is not None:
            return
        self._tooltip = tk.Toplevel(self.root)
        self._tooltip.overrideredirect(True)
        self._tooltip.attributes("-topmost", True)
        frame = ttk.Frame(self._tooltip, style="Card.TFrame", padding=(8, 4))
        frame.pack()
        _, _, work_w, _ = work_area(self.root)
        ttk.Label(frame, text=text, style="Card.TLabel",
                  wraplength=max(1, min(self.px(480), work_w - 24)),
                  justify="left").pack()
        self._tooltip.update_idletasks()
        x, y = self._tooltip_position(self._tooltip, event)
        self._tooltip.wm_geometry(f"+{x}+{y}")

    def _tooltip_position(self, tooltip, event):
        """Put the bubble inside the work area of the monitor it belongs to.

        The fixed offset put it below-right of the pointer, so a hover close to
        the corner hung off screen (observed at 1924,1088 on a 1920x1080 work
        area).  The bubble is measured first, then flipped to the other side of
        the pointer when it would leave the work area, and finally clamped so it
        cannot cross the origin - which is negative on a monitor left of the
        primary one.

        The monitor is resolved through the app's own window: an
        overrideredirect window is not mapped yet, so GetMonitorInfo would answer
        with the primary monitor instead of the one the pointer sits on.
        """
        work_x, work_y, work_w, work_h = work_area(self.root)
        width = max(1, tooltip.winfo_reqwidth())
        height = max(1, tooltip.winfo_reqheight())
        if event is not None:
            anchor_x, anchor_y = int(event.x_root), int(event.y_root)
        else:
            anchor_x, anchor_y = (self.device_label.winfo_rootx(),
                                  self.device_label.winfo_rooty())
        offset_x, offset_y = self.px(14), self.px(18)
        x, y = anchor_x + offset_x, anchor_y + offset_y
        if x + width > work_x + work_w:
            x = anchor_x - width - offset_x
        if y + height > work_y + work_h:
            y = anchor_y - height - offset_y
        return (clamp_to_work_area(work_x, work_w, width, x),
                clamp_to_work_area(work_y, work_h, height, y))

    def _hide_device_tooltip(self, _event=None):
        if self._tooltip is None:
            return
        tooltip, self._tooltip = self._tooltip, None
        try:
            tooltip.destroy()
        except tk.TclError:
            pass

    def _device_chosen(self, _event=None):
        """A manual pick from advanced settings."""
        current = self.devices.current()
        if current < 0 or current >= len(self.output_devices):
            return
        if getattr(self, "monitor", None):
            choice = self.output_devices[current][1]
            if not route_guard.allowed(choice, self.mode):
                self._apply_device_selection()
                self.status.set("현재 모드에 맞는 출력 장치를 선택하세요.")
                return
            self.routes[self.mode] = choice["endpoint"]
        if self.mode == settings.MODE_PC_MIC and not device_select.is_cable_input(
                self.output_devices[current][1]):
            # Manual selection cannot override the mode's device rule.
            self.devices.current(self.device_position if self.device_position is not None
                                 else self._fallback_position())
            self.status.set("PC 마이크 모드에서는 가상 케이블 입력만 선택할 수 있습니다.")
            return
        self.device_position = current
        self.saved_device_name = self.output_devices[current][1]["name"]
        self._show_mode_state()
        self._save_settings()
        if self.monitor and self.receiver and not self._restart_output():
            self._report_output_unavailable()

    def _clear_combobox(self):
        """Leave the combobox with no selection.

        ttk.Combobox.current(-1) raises "Index -1 out of range", so the empty
        selection is made by clearing the text instead.  current() then reports
        -1 on its own, which is what the rest of the code checks for.
        """
        self.devices.set("")

    def _fallback_position(self):
        pool = [device for _, device in self.output_devices]
        return device_select.pick_position(pool, self.mode, self.saved_device_name) or 0

    def _window_geometry(self, window):
        if window is None:
            return None
        try:
            return (int(window.winfo_width()), int(window.winfo_height()),
                    int(window.winfo_x()), int(window.winfo_y()))
        except tk.TclError:
            return None

    def _save_settings(self):
        try:
            settings.save(self.mode, self.saved_device_name,
                          self._window_geometry(self.root),
                          self._window_geometry(self.settings_dialog),
                          **({"routes": self.routes} if getattr(self, "monitor", None) else {}))
        except OSError as error:
            self.status.set(f"설정 저장 실패: {error}")

    # ── VB-CABLE auto-recovery ────────────────────────────────────────────────

    def _open_cable_download(self):
        """Open the official VB-CABLE download page in the default browser."""
        webbrowser.open(device_select.CABLE_DOWNLOAD_URL)

    def _start_cable_watch(self):
        if getattr(self, "monitor", None):
            return  # The verified route monitor handles hot-plug and recovery.
        """Begin periodic audio-device re-enumeration while cable is missing.

        The watch runs on a Tk ``after`` timer so it stays on the main thread
        and never touches PortAudio from a worker.  It is idempotent: calling
        it while already watching does nothing.
        """
        if self._closed or self._cable_watch_active:
            return
        self._cable_watch_active = True
        self._schedule_cable_watch()

    def _stop_cable_watch(self):
        """Cancel the periodic re-enumeration timer."""
        self._cable_watch_active = False
        if self._cable_watch_timer is not None:
            try:
                self.root.after_cancel(self._cable_watch_timer)
            except (tk.TclError, ValueError):
                pass
            self._cable_watch_timer = None

    def _schedule_cable_watch(self):
        """Queue the next re-enumeration in 5 seconds."""
        if not self._cable_watch_active or self._closed:
            return
        self._cable_watch_timer = self.root.after(5000, self._cable_watch_tick)

    def _cable_watch_tick(self):
        """Re-enumerate audio devices and check whether VB-CABLE appeared.

        When the cable becomes available the device list is refreshed, the
        correct endpoint is selected automatically, and background detection
        stops.  Network connections are never touched during this process.
        """
        self._cable_watch_timer = None
        if self._closed or not self._cable_watch_active:
            return
        try:
            has_stream = bool(self.stream)
            if has_stream:
                # Safe enumeration without terminating PortAudio.
                raw = list(sd.query_devices())
            else:
                sd._terminate()
                try:
                    sd._initialize()
                except Exception:
                    self._schedule_cable_watch()
                    return
                raw = list(sd.query_devices())
            self._raw_devices = raw
            self.hostapis = sd.query_hostapis()
            new_devices = self._outputs(raw)
            cable_position = device_select.find_cable_input(
                [d for _, d in new_devices])
            if cable_position is not None:
                # VB-CABLE appeared: update the device list and select it.
                self.output_devices = new_devices
                self.devices["values"] = [
                    device_select.label(position, device, self.hostapis)
                    for position, device in self.output_devices]
                if not has_stream:
                    self._apply_device_selection()
                self._show_mode_state()
                self._save_settings()
                self._sync_scroll_region()
                if self.receiver and not has_stream and self.mode == settings.MODE_PC_MIC:
                    # The receiver can be active before a driver is installed.
                    # Only start audio here, preserving the authenticated socket.
                    self._restart_output()
                if not self.connected and (not self.receiver or self.audio_output_ok):
                    self.status.set("VB-CABLE을 감지해 출력 장치로 선택했습니다.")
                # Detection is no longer needed; stop watching.
                self._stop_cable_watch()
                return
            # Still missing: refresh the list anyway (devices may have changed)
            if not has_stream:
                self.output_devices = new_devices
        except Exception:
            pass
        self._schedule_cable_watch()

    # ── Scrolling ─────────────────────────────────────────────────────────────

    def _sync_scroll_region(self):
        """Keep the canvas scroll region and the embedded content frame in
        sync with the content's real size.  Re-entrancy guarded: the idle
        sync below can deliver further Configure events, and letting them
        nest recursed until the stack died."""
        if getattr(self, "_syncing", False):
            return
        self._syncing = True
        try:
            self.root.update_idletasks()
            width = self.canvas.winfo_width()
            if width > 1:
                self.canvas.itemconfigure(self._scroll_window, width=width)
            height = self.outer.winfo_reqheight()
            self.canvas.configure(scrollregion=(0, 0, width, height))
            self._update_scrollbar()
        finally:
            self._syncing = False

    def _update_scrollbar(self):
        """Show the scrollbar only while the content is taller than the
        visible area."""
        self.root.update_idletasks()
        first, last = self.canvas.yview()
        if float(last) - float(first) >= 0.999:
            self.scrollbar.pack_forget()
        else:
            self.scrollbar.pack(side="right", fill="y")

    def _scrollbar_changed(self, first, last):
        self.scrollbar.set(first, last)

    def _on_canvas_configure(self, _event=None):
        self._sync_scroll_region()

    def _on_mouse_wheel(self, event):
        first, last = self.canvas.yview()
        if float(last) - float(first) >= 0.999:
            return
        if getattr(event, "num", 0) == 4:
            self.canvas.yview_scroll(-1, "units")
        elif getattr(event, "num", 0) == 5:
            self.canvas.yview_scroll(1, "units")
        else:
            steps = int(event.delta / 120)
            self.canvas.yview_scroll(-steps or (-1 if event.delta > 0 else 1), "units")

    def _on_window_configure(self, event=None):
        """Re-sync the scroll region when the window is resized or the DPI
        scale changes, and keep the content inside the work area.

        Every descendant widget carries the primary window's path in its
        binding tags, so a child's <Configure> reaches this handler too; only a
        change of the root window itself means the window was resized, so the
        descendants are ignored here."""
        if self._closed:
            return
        widget = getattr(event, "widget", None)
        if widget is not None and str(widget) != str(self.root):
            return
        if self._adjusting or getattr(self, "_fitting", False):
            return
        self._adjusting = True
        try:
            self._sync_scroll_region()
            work_x, work_y, work_w, work_h = work_area(self.root)
            usable = max(1, work_w - 24)
            minimum = min(self.px(420), usable)
            width = max(minimum, min(self.root.winfo_width(), usable))
            height = min(self.root.winfo_height(), work_h - 24)
            x = clamp_to_work_area(work_x, work_w, width, self.root.winfo_x())
            y = clamp_to_work_area(work_y, work_h, height, self.root.winfo_y())
            if (width != self.root.winfo_width() or height != self.root.winfo_height()
                    or x != self.root.winfo_x() or y != self.root.winfo_y()):
                self._apply_root_geometry(width, height, x, y)
        finally:
            self._adjusting = False
        # The window manager settles resizes asynchronously and the wrapped
        # status labels reflow with the window width, so re-hug the content
        # height once per settle; otherwise a stale height leaves a blank
        # band under the cards.  Coalesced and deferred to idle so a burst of
        # Configure events queues one re-fit, never one per event.
        self._schedule_refit()

    def _volume_changed(self, *_):
        value = int(round(self.volume.get()))
        self.volume_value.set(f"{value}%")
        self.gain = value / 100

    # ── Startup registration ─────────────────────────────────────────────────

    def refresh_startup(self):
        try:
            self.startup_enabled = startup.is_enabled()
            self.startup_tray_var.set(startup.is_minimized())
            self.startup_tray_check.configure(state="normal" if self.startup_enabled else "disabled")
            self.startup_status.set("Windows 시작 시 자동 실행: 켜짐" if self.startup_enabled
                                    else "Windows 시작 시 자동 실행: 꺼짐")
            self.startup_button.configure(
                text="자동 실행 해제" if self.startup_enabled else "자동 실행 등록",
                state="normal")
        except OSError:
            self.startup_enabled = None
            self.startup_tray_check.configure(state="disabled")
            self.startup_status.set("자동 실행 설정을 확인할 수 없습니다.")
            self.startup_button.configure(text="자동 실행 설정", state="disabled")

    def toggle_startup_tray(self):
        try:
            if startup.is_enabled():
                startup.set_enabled(True, self.startup_tray_var.get())
        except OSError as error:
            messagebox.showerror("DontBuyMic", str(error))
        finally:
            self.refresh_startup()

    def toggle_startup(self):
        try:
            # Read the current registry value in case another instance changed it.
            startup.set_enabled(not startup.is_enabled())
            self.refresh_startup()
        except OSError as error:
            messagebox.showerror("자동 실행 설정 실패",
                                 f"Windows 자동 실행 설정을 변경하지 못했습니다.\n{error}")

    # ── Advanced settings window ─────────────────────────────────────────────
    # The advanced panel lives in one non-modal window of its own, built once and
    # reused: showing it never resizes or moves the primary window, so the audio
    # reception is never interrupted.  Its X button only hides it.

    def _build_settings_dialog(self):
        """Create the advanced settings window once, withdrawn, with the existing
        advanced frame inside its own scrolling canvas."""
        if self.settings_dialog is not None:
            return
        dialog = self.settings_dialog = tk.Toplevel(self.root)
        dialog.withdraw()
        dialog.title("고급 설정")
        dialog.configure(bg=BG)
        dialog.option_add("*Font", font(10))
        dialog.protocol("WM_DELETE_WINDOW", self.hide_settings)
        # Owned by the primary window: it stays with the app and hides with it.
        dialog.transient(self.root)
        dialog.bind("<Configure>", self._on_dialog_configure)
        self.dialog_canvas = tk.Canvas(dialog, bg=BG, highlightthickness=0,
                                       bd=0, takefocus=0)
        self.dialog_canvas.pack(side="left", fill="both", expand=True)
        self.dialog_scrollbar = ttk.Scrollbar(dialog, orient="vertical",
                                              command=self.dialog_canvas.yview)
        self.dialog_canvas.configure(yscrollcommand=self._dialog_scrollbar_changed)
        self._dialog_scroll_window = self.dialog_canvas.create_window((0, 0), anchor="nw")
        self.advanced = ttk.Frame(self.dialog_canvas)
        self.dialog_canvas.itemconfigure(self._dialog_scroll_window, window=self.advanced)
        self.dialog_canvas.bind("<Configure>", self._dialog_on_canvas_configure)
        self.dialog_canvas.bind("<MouseWheel>", self._on_dialog_mouse_wheel)
        self.dialog_canvas.bind("<Button-4>", self._on_dialog_mouse_wheel)
        self.dialog_canvas.bind("<Button-5>", self._on_dialog_mouse_wheel)

        # Stage 3A: the panel is split into four Korean tabs.  Every widget is
        # created with its own tab as parent - a Tk widget is never reparented
        # afterwards - so the tab frames are the real parents the tests measure.
        self.settings_notebook = ttk.Notebook(self.advanced)
        self.settings_notebook.pack(fill="both", expand=True)
        self.settings_tabs = {}
        for key, title in SETTINGS_TABS:
            tab = ttk.Frame(self.settings_notebook, padding=(self.px(12), self.px(10)))
            self.settings_tabs[key] = tab
            setattr(self, f"tab_{key}", tab)
            self.settings_notebook.add(tab, text=title)
        # Re-measuring only: the window is never resized here, the notebook always
        # requests the tallest tab, so the size stays the same while switching.
        self.settings_notebook.bind("<<NotebookTabChanged>>", self._on_tab_changed)
        self.settings_notebook.bind("<ButtonRelease-1>", lambda event: self.settings_notebook.after_idle(self.advanced.focus_set), add="+")

    def _on_tab_changed(self, _event=None):
        """Keep the scroll region in sync with the tab that is now visible.

        No geometry request and no after_idle here: a tab switch must not resize
        the settings window, and the sync itself is re-entrancy guarded.
        """
        if self._closed:
            return
        self._sync_dialog_scroll_region()

    def show_tab(self, key):
        """Select one of the four tabs by key (general / usb / output / manual)."""
        tab = self.settings_tabs[key]
        self.settings_notebook.select(tab)
        return tab

    def toggle_advanced(self):
        """Show / hide the advanced settings window; the primary window keeps its
        size and position in both directions."""
        if self.advanced_open:
            self.hide_settings()
        else:
            self.show_settings()

    def show_settings(self):
        if self._closed:
            return
        self._build_settings_dialog()
        self.settings_dialog.deiconify()
        self.advanced_open = True
        self.advanced_toggle.configure(text="고급 설정 숨기기")
        if self.manual_open:
            self.refresh_addresses()
        self._fit_settings_dialog()
        if self.settings_dialog.winfo_viewable():
            # Lift only: focus_force blocks on Windows when the window cannot
            # take the focus, and the settings window must never block the app.
            self.settings_dialog.lift()

    def hide_settings(self):
        """The X button hides the window; nothing is destroyed, the reception
        keeps running and the primary window is untouched."""
        if self._closed:
            return
        self._build_settings_dialog()
        self._save_settings()
        self.settings_dialog.withdraw()
        self.advanced_open = False
        self.advanced_toggle.configure(text="고급 설정 보기")

    def _fit_settings_dialog(self):
        """Size the advanced settings window from the panel's own request, capped
        to the work area of the monitor it sits on.  When the content is taller
        than that the window stays at the work-area height and its own scrollbar
        takes over.  The primary window is never touched here."""
        if self._closed:
            return
        self._build_settings_dialog()
        dialog = self.settings_dialog
        dialog.update_idletasks()
        work_x, work_y, work_w, work_h = work_area(dialog)
        pad = self.px(28)
        min_w = int(340 * self.scale)
        if dialog.winfo_viewable():
            width = dialog.winfo_width()
        elif self._saved_advanced_geometry:
            width = self._saved_advanced_geometry[0]
        else:
            width = min(max(min_w, self.advanced.winfo_reqwidth() + pad), work_w - 24)
        # The guidance label wraps at a width, so wrap it at this window's width
        # (the primary window's fit_window uses the same rule for its own labels)
        # and measure the height after the relayout.
        self.help_label.configure(wraplength=max(self.px(240), width - self.px(6)))
        dialog.update_idletasks()
        if dialog.winfo_viewable():
            width, height = dialog.winfo_width(), dialog.winfo_height()
            x, y = dialog.winfo_x(), dialog.winfo_y()
        elif self._saved_advanced_geometry:
            width, height, x, y = self._saved_advanced_geometry
            self._saved_advanced_geometry = None
        elif self._settings_pos is not None:
            height = dialog.winfo_height()
            x, y = self._settings_pos
            height = max(1, height)
        else:
            height = min(self.advanced.winfo_reqheight() + self.px(8), work_h - 24)
            x, y = self.root.winfo_x() + self.px(40), self.root.winfo_y() + self.px(40)
        width = min(max(1, width), max(1, work_w - 24))
        height = min(max(1, height), max(1, work_h - 24))
        x = clamp_to_work_area(work_x, work_w, width, x)
        y = clamp_to_work_area(work_y, work_h, height, y)
        dialog.minsize(min(int(300 * self.scale), width),
                       min(int(200 * self.scale), height))
        dialog.geometry(f"{width}x{height}+{x}+{y}")
        self._settings_pos = (x, y)
        self._sync_dialog_scroll_region()

    # ── Advanced settings scrolling ──────────────────────────────────────────

    def _sync_dialog_scroll_region(self):
        """Keep the settings window's canvas scroll region and the embedded panel
        in sync with the content's real size.  Re-entrancy guarded, like the
        primary window's own sync."""
        if self._closed:
            return
        if getattr(self, "_dialog_syncing", False):
            return
        dialog = self.settings_dialog
        if dialog is None:
            return
        self._dialog_syncing = True
        try:
            dialog.update_idletasks()
            width = self.dialog_canvas.winfo_width()
            if width > 1:
                self.dialog_canvas.itemconfigure(self._dialog_scroll_window, width=width)
            height = self.advanced.winfo_reqheight()
            self.dialog_canvas.configure(scrollregion=(0, 0, width, height))
            self._update_dialog_scrollbar()
        finally:
            self._dialog_syncing = False

    def _update_dialog_scrollbar(self):
        """Show the settings window's scrollbar only while its content is taller
        than the visible area."""
        dialog = self.settings_dialog
        if dialog is None:
            return
        dialog.update_idletasks()
        first, last = self.dialog_canvas.yview()
        if float(last) - float(first) >= 0.999:
            self.dialog_scrollbar.pack_forget()
        else:
            self.dialog_scrollbar.pack(side="right", fill="y")

    def _dialog_scrollbar_changed(self, first, last):
        self.dialog_scrollbar.set(first, last)

    def _dialog_on_canvas_configure(self, _event=None):
        self._sync_dialog_scroll_region()

    def _on_dialog_mouse_wheel(self, event):
        first, last = self.dialog_canvas.yview()
        if float(last) - float(first) >= 0.999:
            return
        if getattr(event, "num", 0) == 4:
            self.dialog_canvas.yview_scroll(-1, "units")
        elif getattr(event, "num", 0) == 5:
            self.dialog_canvas.yview_scroll(1, "units")
        else:
            steps = int(event.delta / 120)
            self.dialog_canvas.yview_scroll(-steps or (-1 if event.delta > 0 else 1), "units")

    def _on_dialog_configure(self, _event=None):
        """Keep the settings window inside the current monitor's work area while
        the user resizes it, and keep its scroll region in sync."""
        if self._closed:
            return
        dialog = self.settings_dialog
        if dialog is None or getattr(self, "_dialog_fitting", False):
            return
        self._dialog_fitting = True
        try:
            self._sync_dialog_scroll_region()
            if not dialog.winfo_viewable():
                return
            work_x, work_y, work_w, work_h = work_area(dialog)
            width = min(dialog.winfo_width(), work_w - 24)
            height = min(dialog.winfo_height(), work_h - 24)
            x = clamp_to_work_area(work_x, work_w, width, dialog.winfo_x())
            y = clamp_to_work_area(work_y, work_h, height, dialog.winfo_y())
            if (width != dialog.winfo_width() or height != dialog.winfo_height()
                    or x != dialog.winfo_x() or y != dialog.winfo_y()):
                dialog.geometry(f"{width}x{height}+{x}+{y}")
            self._settings_pos = (x, y)
        finally:
            self._dialog_fitting = False

    def toggle_manual(self):
        """Compatibility entry point: open the manual tab directly."""
        self.show_settings()
        self.show_tab("manual")
        self.refresh_addresses()

    # ── Connection paths ─────────────────────────────────────────────────────

    def usb_connect(self):
        if self.usb_busy:
            return
        if not self.receiver:
            self.start()
        if not self.receiver:
            return
        self.usb_busy = True
        self.usb_button.configure(state="disabled")
        self.status.set("ADB 연결 중…")
        self.status_dot.set_color(WARNING)
        token = self.token.get()

        def work():
            try:
                text = connect_usb(token)
                if self._closed or not self.receiver:
                    release_reverse()
                    return
            except (OSError, RuntimeError, subprocess.TimeoutExpired) as error:
                text = f"ADB 연결: {error}"
            self.events.put(("usb", text))

        threading.Thread(target=work, daemon=True).start()

    def tether_detect(self):
        """Detect the USB tethering network and show the PC's own address.

        The audio always flows phone -> PC, so this never dials the phone.  It
        only reports the PC's IPv4 on the tethering link (and makes sure the
        receiver is listening) so the user can type that address into the phone
        app, or let the phone discover it.
        """
        if self.usb_busy:
            return
        if not self.receiver:
            self.start()
        if not self.receiver:
            return  # start() already reported the problem; nothing was disabled.
        self.usb_busy = True
        self.tether_button.configure(state="disabled")
        self.tether_status.configure(text="USB 테더링 인터페이스 감지 중…")
        token = self.token.get()

        def work():
            try:
                name, local = tethering.find_tethering_adapter()
                if name is None:
                    self.events.put(("tether_status",
                                     "USB 테더링 어댑터를 찾지 못했습니다. "
                                     "휴대폰을 데이터 케이블로 연결하고 설정 → 모바일 테더링을 켜세요."))
                elif local is None:
                    self.events.put(("tether_status",
                                     f"{name} 감지됨 · IPv4 주소를 기다리는 중입니다. 잠시 후 다시 시도하세요."))
                else:
                    self.events.put(("tether_status",
                                     f"USB 테더링 준비됨 · 휴대폰에서 {local} · 코드 {token} 입력"))
            except Exception as error:
                self.events.put(("tether_status", f"테더링 감지: {error}"))
            finally:
                self.events.put(("tether_done", ""))

        threading.Thread(target=work, daemon=True).start()

    def refresh_tether_status(self):
        """Lightweight startup probe: update the tether label without forcing
        the receiver to start."""
        def work():
            try:
                name, local = tethering.find_tethering_adapter()
                if name is None:
                    text = "USB 테더링: 어댑터 미감지 (모바일 테더링을 켜면 주소를 표시합니다)"
                elif local is None:
                    text = "USB 테더링: IPv4 주소 대기 중…"
                else:
                    text = f"USB 테더링: {local} (휴대폰에 이 주소 입력)"
            except Exception:
                text = "USB 테더링: 감지 실패"
            self.events.put(("tether_status", text))

        threading.Thread(target=work, daemon=True).start()

    def refresh_addresses(self):
        def work():
            self.events.put(("addresses", "  /  ".join(local_addresses())
                             or "네트워크 연결을 확인하세요"))

        threading.Thread(target=work, daemon=True).start()

    def _outputs(self, raw):
        if getattr(self, "monitor", None):
            return route_guard.outputs(sd, raw, self.hostapis)
        return device_select.output_devices(raw)

    def refresh_devices(self):
        if getattr(self, "monitor", None) and self.receiver:
            self._recover_route()
            return
        if self.receiver and self.stream:
            # Active audio stream: safe enumeration without terminating PortAudio.
            try:
                self._raw_devices = list(sd.query_devices())
                self.hostapis = sd.query_hostapis()
                new_output = device_select.output_devices(self._raw_devices)
                self.devices["values"] = [device_select.label(position, device, self.hostapis)
                                          for position, device in new_output]
                self._show_mode_state()
            except Exception as error:
                self.status.set(f"오디오 장치 오류: {error}")
            return
        if self.receiver:
            messagebox.showinfo("DontBuyMic", "수신을 중지한 뒤 장치를 새로고침하세요.")
            return
        try:
            # Reinitialize PortAudio so drivers installed after launch are visible.
            # terminate() and initialize() stay paired so the library is never
            # left terminated without being started again.
            sd._terminate()
            try:
                sd._initialize()
            except Exception as error:
                raise RuntimeError(f"오디오 장치를 다시 초기화하지 못했습니다: {error}") from error
            self._raw_devices = list(sd.query_devices())
            self.hostapis = sd.query_hostapis()
            self.output_devices = self._outputs(self._raw_devices)
            self.devices["values"] = [device_select.label(position, device, self.hostapis)
                                      for position, device in self.output_devices]
            self._apply_device_selection()
            self._show_mode_state()
            self._save_settings()
        except Exception as error:
            self.status.set(f"오디오 장치 오류: {error}")

    # ── Audio ────────────────────────────────────────────────────────────────

    def _wasapi_match(self, device):
        # Follow the system default only for the Windows sound mapper.
        name = device.get("name", "")
        mapper = name.casefold().startswith(("microsoft 사운드 매퍼", "microsoft sound mapper"))
        for host, api in enumerate(self.hostapis):
            if api.get("name") != "Windows WASAPI":
                continue
            matches = []
            for idx, item in enumerate(self._raw_devices or []):
                if item.get("hostapi") != host or not item.get("max_output_channels"):
                    continue
                if mapper and idx == api.get("default_output_device"):
                    return idx, item
                if not mapper and name and item.get("name") == name:
                    matches.append((idx, item))
            if len(matches) == 1:
                return matches[0]
        return None

    def _open_output(self):
        """Open the output stream for the device selected in the current mode.

        The combobox offset is a position in the filtered output list, not a
        PortAudio index.  Opening the stream with the offset would write the
        microphone into whichever device happens to carry that raw index, so the
        stream is opened with the index carried on the device itself.

        Only the stream is touched.  The listeners, the accepted client and the
        connection code keep running, and a failure is reported through the event
        queue instead of tearing anything down, so a missing or unusable output
        device never disconnects the phone.  True when the stream is live.
        """
        if self.device_position is None or self.device_position >= len(self.output_devices):
            return False
        position, device = self.output_devices[self.device_position]
        index = device_select.portaudio_index(device)
        if index is None:
            index = position
        try:
            fast = (self.mode == settings.MODE_SPEAKER and
                    getattr(self, "fx", None) is not None and self.fast_monitor.get())
            self.buffer.set_fast(fast)
            block = FRAMES // 2 if fast else FRAMES
            if getattr(self, "fx", None) is not None:
                self.fx = Karaoke(block)
            guard = getattr(self, "monitor", None)
            if guard:
                guard.start(device, self.mode)
            candidates = [(index, device)]
            if fast and not guard:
                preferred = self._wasapi_match(device)
                if preferred is not None and preferred[0] != index:
                    candidates.insert(0, preferred)
            for output_index, output in candidates:
                self.channels = min(2, output["max_output_channels"])
                try:
                    self.stream = sd.RawOutputStream(samplerate=RATE, blocksize=block,
                        device=output_index, channels=self.channels, dtype="int16",
                        latency="low", callback=self.callback)
                    self.stream.start()
                    if guard:
                        for attempt in range(4):
                            try:
                                guard.verify()
                                break
                            except OSError:
                                if attempt == 3:
                                    raise
                                time.sleep(.025)
                        self.buffer.clear()
                        self.routes[self.mode] = guard.expected
                        self._save_settings()
                        guard.enabled = True
                    break
                except Exception:
                    if self.stream is not None:
                        self.stream.close()
                        self.stream = None
                    if output_index == index:
                        raise
            self.audio_output_ok = True
            return True
        except Exception as error:
            self.stream = None
            self.audio_output_ok = False
            self.events.put(("status", f"오디오 출력 시작 실패: {error}"))
            return False

    def _recover_route(self):
        guard = self.monitor
        guard.enabled = False
        guard.retry = time.monotonic() + 5
        try:
            self._close_output()
            self.buffer.clear()
            sd._terminate()
            sd._initialize()
            self._raw_devices = list(sd.query_devices())
            self.hostapis = sd.query_hostapis()
            self.output_devices = self._outputs(self._raw_devices)
            self.devices["values"] = [device_select.label(i, d, self.hostapis)
                                      for i, d in self.output_devices]
            self._apply_device_selection()
            self._show_mode_state()
            if self._open_output():
                self.status.set("출력 경로 확인 완료")
                return
        except Exception as error:
            self.events.put(("status", f"출력 장치 재검색 실패: {error}"))
        self.status.set("출력 차단 · 고급 설정에서 장치를 다시 선택하세요.")

    def _check_route(self):
        guard = getattr(self, "monitor", None)
        now = time.monotonic()
        if not guard or not self.receiver or self.starting or now < guard.next_check:
            return
        guard.next_check = now + 1
        if self.stream:
            try:
                if guard.enabled and self.stream.active:
                    previous = guard.present
                    guard.verify()
                    if previous == guard.present:
                        return
            except Exception:
                pass
            guard.enabled = False
        if now >= guard.retry:
            if not self.stream and self.device_position is None:
                try:
                    present, _ = route_guard.audio_state(False)
                    if present == guard.present:
                        return
                    guard.present = present
                except OSError:
                    pass
            self._recover_route()

    def _close_output(self):
        """Release the output stream on its own, so a failing close() cannot
        leave PortAudio running on the device of the previous mode."""
        if getattr(self, "monitor", None):
            self.monitor.enabled = False
        if self.stream:
            try:
                self.stream.stop()
            finally:
                self.stream.close()
                self.stream = None
        self.audio_output_ok = False
        self.level = 0

    def _restart_output(self):
        """Move the audio from the device of the previous mode to the new one.

        The queued packets belong to the device that is being left, so the
        buffer is emptied and the level reset; the phone keeps sending into the
        same receiver thread the whole time.
        """
        self._close_output()
        self.buffer.clear()
        self.level = 0
        return self._open_output()

    def _report_output_unavailable(self):
        if getattr(self, "monitor", None) and self.routes.get(self.mode):
            self.events.put(("status", "출력 차단 · 고급 설정에서 장치를 확인하세요."))
            return
        """Tell the user why nothing is audible, without touching the network."""
        if self.mode == settings.MODE_PC_MIC:
            self.events.put(("status", device_select.cable_guidance(
                [device for _, device in self.output_devices],
                raw_devices=self._raw_devices or None)))
        else:
            self.events.put(("status", "출력 장치를 찾을 수 없습니다."))

    def callback(self, outdata, frames, time_info, status):
        guard = getattr(self, "monitor", None)
        if guard and not guard.enabled:
            outdata[:] = bytes(len(outdata))
            return
        if frames == FRAMES // 2:
            use_plc = (self.buffer.wifi_stream and self.fx is not None and
                       not self.muted and self.gain and self.receiver and self.receiver.client)
            generation = self.buffer.generation
            if getattr(self, "_plc_generation", None) != generation:
                self._plc = Concealer()
                self._plc_generation = generation
            raw = self.buffer.pop_half(conceal=bool(use_plc))
            if use_plc:
                raw = self._plc.render(raw)
            else:
                self._plc.reset()
        else:
            raw = self.buffer.pop()
        # Detect whether real PCM data arrived: AudioBuffer.pop() returns
        # zero-bytes when no packet is queued.  A non-zero sample means the
        # phone sent audio; all-zeros could be silence or no-data, but we
        # also check for an active client connection to disambiguate.
        has_client = bool(self.receiver and self.receiver.client)
        self.audio_active = has_client and (any(raw) or self.buffer.ready)
        samples = array.array("h", raw)
        peak = 0
        for i, value in enumerate(samples):
            value = 0 if self.muted else max(-32768, min(32767, int(value * self.gain)))
            samples[i] = value
            peak = max(peak, abs(value))
        fx = getattr(self, "fx", None)
        if fx is not None and self.mode == settings.MODE_SPEAKER:
            if self.muted or not has_client or not self.gain:
                fx.reset()
                samples = array.array("h", [0]) * len(samples)
            else:
                was_held = fx.hold
                fx.process(samples, *self.echo_params)
                if fx.hold and not was_held:
                    self.guard_hits = getattr(self, "guard_hits", 0) + 1
                if getattr(status, "output_underflow", False):
                    self.output_gaps = getattr(self, "output_gaps", 0) + 1
            peak = max(map(abs, samples))
        self.level = peak
        if self.channels == 2:
            stereo = array.array("h", [0]) * (len(samples) * 2)
            stereo[::2] = samples
            stereo[1::2] = samples
            outdata[:] = stereo.tobytes()
        else:
            outdata[:] = samples.tobytes()

    def auto_start(self):
        """Start the receiver on launch, whatever the saved output mode is.

        A startup failure is reported in the status line instead of a modal
        dialog, because a dialog would block the window while it is still
        opening.  The manual controls stay available, so the user can retry
        with '수신 시작'.
        """
        if self._closed or self.receiver or self.starting:
            return
        # The connection code is read once here and passed down, so the receiver
        # never touches a Tk variable from a worker thread.
        self.start(token=self.token.get(), dialog=False)

    def start(self, token=None, dialog=True):
        # A Receiver that exists or is still being built means one is already
        # running; a second one would fight over the same TCP and UDP ports.
        # After close() nothing may be opened again.
        if self._closed or self.receiver or self.starting:
            return
        self.starting = True
        if token is None:
            token = self.token.get()
        # 1. Start network listeners first, independently of audio.
        self.receiver = Receiver(token, self.buffer,
                                 lambda text: self.events.put(("status", text)))
        try:
            self.receiver.start()
        except Exception as error:
            self.receiver = None
            self.starting = False
            if self._closed:
                return
            message = f"TCP 수신기 시작 실패: {error}"
            if dialog:
                messagebox.showerror("수신 시작 실패", message)
            else:
                # Startup path: report it in the window and leave '수신 시작'
                # available so the user can retry.
                self.events.put(("status", message))
                self.status.set(message)
            return
        try:
            self.discovery = DiscoveryServer(token)
            self.discovery.start()
        except OSError:
            # The audio receiver is independent of discovery, so a busy
            # Wi-Fi search port does not stop TCP from listening.
            self.discovery = None
            self.events.put(("status", "Wi-Fi 자동 검색 포트가 사용 중입니다. USB 또는 수동 연결을 사용하세요."))
        self.receiving = True
        self.starting = False
        self.devices.configure(state="readonly" if self.monitor else "disabled")
        self.start_button.configure(state="disabled")
        self._update_transport()
        # 2. Try audio output; keep network running even if it fails.
        if not self._open_output():
            self._report_output_unavailable()
        self.status.set("연결 대기 중 · 휴대폰에서 자동 연결됩니다.")
        self.status_dot.set_color(WARNING)

    def stop(self):
        # Every resource is released on its own, so one failure cannot leave the
        # sockets, the audio stream or a thread behind.
        self.starting = False
        if self.discovery:
            try:
                self.discovery.stop()
            finally:
                self.discovery = None
        if self.receiver:
            try:
                self.receiver.stop()
            finally:
                self.receiver = None
        self._close_output()
        self.buffer.clear()
        while not self.events.empty():
            self.events.get()
        self.level = 0
        self.receiving = False
        self.connected = False
        self.audio_active = False
        self.devices.configure(state="readonly")
        self.start_button.configure(state="normal")
        self._update_transport()
        if not self._closed:
            threading.Thread(target=release_reverse, daemon=True).start()
        self.status.set("수신 중지됨")
        self.status_dot.set_color(IDLE)
        self.meter.reset()
        self.level_text = "—"
        self.level_value.set("—")

    def toggle_mute(self):
        self.muted = not self.muted
        self.mute_button.configure(text="음소거 해제" if self.muted else "음소거",
                                   variant="warning" if self.muted else "secondary")

    def _update_transport(self):
        """Toggle the same primary slot between Start and Stop."""
        focused = self.root.focus_get()
        self.start_button.pack_forget()
        self.stop_button.pack_forget()
        self.mute_button.pack_forget()
        target = self.stop_button if self.receiving else self.start_button
        target.pack(anchor="center")
        if self.receiving:
            self.mute_button.pack(anchor="w", pady=(self.px(3), 0))
        if focused in (self.start_button, self.stop_button, self.mute_button):
            target.focus_set()

    # ── Event pump ───────────────────────────────────────────────────────────

    def _audio_diagnostics(self):
        fx = getattr(self, "fx", None)
        if fx is None or not self.receiver or not self.receiver.client:
            self.last_diag = None
            return
        counters = (self.guard_hits, self.buffer.missing, self.buffer.discarded,
                    self.output_gaps, fx.hold > 0, self.buffer.silent_count >= 5)
        if counters == self.last_diag:
            return
        self.last_diag = counters
        try:
            path = settings.settings_dir() / "karaoke-events.log"
            if path.exists() and path.stat().st_size > 512000:
                path.replace(path.with_suffix(".old"))
            with path.open("a", encoding="utf8") as log:
                print(time.strftime("%Y-%m-%d %H:%M:%S"),
                      "guard=%d missing=%d dropped=%d output_gap=%d held=%d silent=%d" % counters,
                      file=log)
        except OSError:
            pass

    def tick(self):
        self._check_route()
        self._audio_diagnostics()
        while not self.events.empty():
            kind, text = self.events.get()
            if kind == "addresses":
                self.address.set(text)
            elif kind == "usb":
                self.usb_busy = False
                self.usb_button.configure(state="normal")
                # Preserve an already received audio connection status.
                if not self.receiver or not self.receiver.client:
                    self.status.set(text)
            elif kind == "tether_status":
                self.tether_status.configure(text=text)
                # Reveal the USB tethering detail only while an address is live.
                active = "이 주소 입력" in text
                if active and not self._tether_shown:
                    self.tether_status.pack(anchor="w", pady=(8, 0))
                    self._tether_shown = True
                elif not active and self._tether_shown:
                    self.tether_status.pack_forget()
                    self._tether_shown = False
            elif kind == "tether_done":
                self.usb_busy = False
                self.tether_button.configure(state="normal")
            elif kind == "tray_open":
                self.show_window()
            elif kind == "tray_quit":
                self.close()
                return
            elif kind == "tray_error":
                self.show_window()
                self.status.set(f"트레이 사용 불가: {text}")
            else:
                self.status.set(text)
                if text.startswith("연결됨"):
                    self.connected = True
                    self.status_dot.set_color(SUCCESS)
                elif "자동 재연결" in text or "거절" in text:
                    self.connected = False
                    self.status_dot.set_color(WARNING if self.receiving else IDLE)

        # Update status dot based on combined connection + audio state.
        if self.receiving and not self.connected:
            self.status_dot.pulse()
        elif self.connected and self.audio_active:
            self.status_dot.set_color(SUCCESS)
        elif self.connected and not self.audio_output_ok:
            self.status_dot.set_color(WARNING)
        self.meter.set_level(self.level if self.audio_active else 0.0)
        self.meter.animate()
        self._update_level_text()
        self._update_packet_text()
        self.root.after(100, self.tick)

    def _update_level_text(self):
        """Refresh the numeric readout only when it actually changes, so the
        label never redraws on a steady signal.  Distinguishes muted, waiting
        for packets, no output device, and active audio."""
        if self.muted:
            text = "음소거"
        elif not self.receiving:
            text = "—"
        elif not self.audio_output_ok:
            text = "출력 없음"
        elif not self.audio_active:
            text = "수신 대기"
        else:
            percent = int(round(abs(self.level) / 32768.0 * 100))
            text = f"{percent}%"
        if text != self.level_text:
            self.level_text = text
            self.level_value.set(text)

    def _update_packet_text(self):
        """Show packet-level receive tracking while a client is connected, so
        the user can tell 'connected but no audio yet' from live audio.
        Redraws only when the text actually changes."""
        text = ""
        if self.receiving and self.receiver is not None and self.receiver.connected:
            stats = self.buffer.stats()
            received = stats["packets_received"]
            if received == 0:
                text = "오디오 패킷 대기 중…"
            elif stats["silent_count"] > 0 and not self.audio_active:
                text = f"수신 {received:,}패킷 · 무음"
            else:
                text = f"수신 {received:,}패킷"
        if text != self._packet_text:
            self._packet_text = text
            self.packet_status.configure(text=text)
            if text:
                self.packet_status.pack(anchor="w", pady=(8, 0), before=self.tether_status) if self._tether_shown else self.packet_status.pack(anchor="w", pady=(8, 0))
            else:
                self.packet_status.pack_forget()
            # The packet line wraps and changes the content height; re-hug.
            # Coalesced: a fast stream redraws often, but one idle re-fit is
            # queued for the whole burst.
            self._schedule_refit()

    # ── Window and tray ──────────────────────────────────────────────────────

    def hide_to_tray(self):
        if self.tray and self.tray.available:
            # A bubble left on screen would outlive the window it belongs to, so
            # it is destroyed before the app hides.
            self._hide_device_tooltip()
            self.root.withdraw()
            if self.advanced_open and self.settings_dialog is not None:
                # The settings window hides together with the app; it is not
                # destroyed, the reception keeps running.
                self.settings_dialog.withdraw()
        else:
            if messagebox.askyesno("트레이 사용 불가",
                                   "트레이 아이콘을 사용할 수 없어 창을 숨길 수 없습니다.\n프로그램을 종료할까요?"):
                self.close()

    def show_window(self):
        self.root.deiconify()
        self.root.state("normal")
        self.root.lift()
        self.root.focus_force()
        self.refresh_startup()
        self._sync_scroll_region()
        if self.advanced_open and self.settings_dialog is not None:
            # The advanced settings window comes back with the app.
            self.settings_dialog.deiconify()
            self._fit_settings_dialog()
            if self.settings_dialog.winfo_viewable():
                self.settings_dialog.lift()

    def close(self):
        """Release sockets, the audio stream, helper processes, threads and the tray."""
        if self._closed:
            return
        self._save_settings()
        self._closed = True
        try:
            self.stop()
        finally:
            self._stop_cable_watch()
            terminate_adb()
            if self.tray:
                self.tray.stop()
            try:
                # Cancel the animation and startup timers first.  Destroying the
                # window with them still pending makes Tcl report the deleted
                # commands as errors.  The coalesced re-fit id is released here
                # as well, so it can never fire against a destroyed window.
                self._cancel_refit()
                self._cancel_device_label_fit()
                for timer in self.root.tk.call("after", "info"):
                    self.root.tk.call("after", "cancel", timer)
            except tk.TclError:
                pass
            try:
                # The hover bubble belongs to the primary window as well: exiting
                # the app must not leave it on the desktop.
                self._hide_device_tooltip()
            except tk.TclError:
                pass
            try:
                # The settings window belongs to the primary window: exiting the
                # app destroys it as well, it is not merely hidden.
                if self.settings_dialog is not None:
                    self.settings_dialog.destroy()
            except tk.TclError:
                pass
            try:
                self.root.destroy()
            except tk.TclError:
                pass


if __name__ == "__main__":
    # The mutex stays open for the whole run; closing it early would let a
    # second copy start and fight over the audio device and the TCP ports.
    instance_lock = SingleInstanceLock()
    try:
        if not instance_lock.acquire():
            # Another instance owns the ports and the microphone stream, so ask
            # it to restore its window (also when hidden in the tray) and leave
            # its streaming untouched.
            if startup.TRAY_ARG not in sys.argv[1:]:
                request_window_open()
            sys.exit(0)
    except OSError as error:
        messagebox.showerror("DontBuyMic", f"중복 실행 확인에 실패했습니다.\n{error}")
        sys.exit(1)
    declare_dpi_awareness()
    root = tk.Tk()
    hidden_start = startup.TRAY_ARG in sys.argv[1:]
    if hidden_start:
        root.withdraw()
    app = App(root, monitor=route_guard.Monitor())
    if hidden_start and not app.tray.available:
        root.deiconify()
    try:
        root.mainloop()
    finally:
        # Covers the window manager killing the process as well as tray quit.
        app.close()
    instance_lock.release()
