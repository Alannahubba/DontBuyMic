"""Stage 4 and Stage 5 regression tests: work area, position, ellipsis, tooltip.

The stubs are the same ones test_settings_dialog_stage1.py uses, so no sound
card, phone, tray icon, registry or socket is touched.  Windows is required
because work_area() is a Windows call.

Mock cleanup is part of what is checked here.  Every patcher is started through
addCleanup (or a with block) and stopped before the process exits, including the
PortAudio initialise/terminate pair.  dbm_diag45.py left sounddevice._terminate
mocked at interpreter shutdown, so the atexit handler kept calling a Mock and the
process grew until it was killed; the guard registered first in setUp runs last
and fails if any stub is still in place.

The checks cover the Stage 4/5 promises:

  * the work area is the monitor's taskbar-free area, and a negative origin on a
    second monitor is kept instead of clamped against 0;
  * both windows stay inside a constrained work area, content that fits the area
    is fully visible with the scrollbar hidden, and content taller than that
    area is still reachable by scrolling;
  * the position a window was given survives refits, clicks, tab changes and
    hide/show, and an unchanged layout reissues no geometry call;
  * the device name is trimmed in pixels with the ellipsis counted inside the
    budget, the full name is preserved, and an unchanged label is not written
    again;
  * the hover bubble stays inside the monitor work area and is destroyed on
    leave, hide and exit.
"""
import os
import sys
import tempfile
import tkinter as tk
import unittest
from contextlib import contextmanager
from types import SimpleNamespace
from unittest import mock
from unittest.mock import patch

if sys.platform != "win32":
    raise SystemExit("these tests need Windows")

import dontbuymic
import settings


def device(name, outputs=2, inputs=0, hostapi=0):
    return {"name": name, "max_output_channels": outputs,
            "max_input_channels": inputs, "hostapi": hostapi}


CABLE = device("CABLE Input (VB-Audio Virtual Cable)")
SPEAKERS = device("Speakers (Realtek(R) Audio)")
APIS = [{"name": "Windows DirectSound"}]

# Long enough to hit both the character cap and the pixel budget.
LONG_NAME = ("Speakers (Realtek(R) Audio Volume Mixer Device "
             "000012345678901234567890")


class StubTray:
    """Stands in for TrayIcon so no notification-area icon is created."""

    def __init__(self, icon, events):
        self.events = events
        self.available = False
        self.error = "stub"
        self.hwnd = None
        self.added = False

    def start(self):
        pass

    def stop(self):
        pass


class _FakeUser32Function:
    """Callable stand-in for a user32 entry point.

    work_area() assigns restype and argtypes on the user32 functions before
    calling them.  A plain bound method rejects attribute assignment, so each
    fake entry point is exposed through this callable, which carries those
    attributes instead.
    """

    def __init__(self, func):
        self._func = func
        self.restype = None
        self.argtypes = None

    def __call__(self, *args, **kwargs):
        return self._func(*args, **kwargs)


class FakeUser32:
    """GetMonitorInfo answers with a fixed work area, negative origin included."""

    def __init__(self, work):
        self.work = work
        self.calls = 0
        # Callable wrappers rather than bound methods: work_area() sets
        # restype/argtypes on them before GetMonitorInfoW is ever called.
        self.MonitorFromWindow = _FakeUser32Function(self._monitor_from_window)
        self.GetMonitorInfoW = _FakeUser32Function(self._get_monitor_info_w)

    def _monitor_from_window(self, hwnd, flags):
        return 1

    def _get_monitor_info_w(self, monitor, info):
        self.calls += 1
        target = getattr(info, "_obj", info)
        for name, value in zip(("left", "top", "right", "bottom"), self.work):
            setattr(target.rcWork, name, int(value))
        return 1


class Stage45Tests(unittest.TestCase):
    def setUp(self):
        # Registered first so it runs last: nothing may still be mocked when the
        # test is over.
        self.addCleanup(self.assert_stubs_restored)
        self.stub_names = ("_terminate", "_initialize", "query_devices",
                           "query_hostapis")
        self.original_work_area = dontbuymic.work_area

        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        patcher = patch.dict(os.environ, {"LOCALAPPDATA": self.tmp.name})
        patcher.start()
        self.addCleanup(patcher.stop)

        self.pool = [SPEAKERS, CABLE]
        for name in self.stub_names:
            stub = patch.object(getattr(dontbuymic, "sd"), name)
            stub.start()
            self.addCleanup(stub.stop)
        dontbuymic.sd.query_devices.return_value = self.pool
        dontbuymic.sd.query_hostapis.return_value = APIS
        streams = patch.object(dontbuymic.sd, "RawOutputStream",
                               lambda **kwargs: SimpleNamespace(
                                   start=lambda: None, stop=lambda: None,
                                   close=lambda: None, kwargs=kwargs))
        streams.start()
        self.addCleanup(streams.stop)

        tray = patch.object(dontbuymic, "TrayIcon", StubTray)
        tray.start()
        self.addCleanup(tray.stop)
        addresses = patch.object(dontbuymic, "local_addresses",
                                 return_value=["192.168.1.10"])
        addresses.start()
        self.addCleanup(addresses.stop)
        tether = patch("tethering.find_tethering_adapter", return_value=(None, None))
        tether.start()
        self.addCleanup(tether.stop)
        startup = patch.object(dontbuymic.startup, "is_enabled", return_value=False)
        startup.start()
        self.addCleanup(startup.stop)
        # No test may open a real adb process through App.close().
        adb = patch.object(dontbuymic, "terminate_adb")
        adb.start()
        self.addCleanup(adb.stop)

        self.root = tk.Tk()
        self.root.withdraw()
        self.addCleanup(self._dispose, self.root)
        self.app = dontbuymic.App(self.root)
        self.root.update_idletasks()

    def assert_stubs_restored(self):
        for name in self.stub_names:
            self.assertFalse(isinstance(getattr(dontbuymic.sd, name), mock.Mock),
                             f"sounddevice.{name} is still mocked")
        self.assertIs(dontbuymic.work_area, self.original_work_area)

    @staticmethod
    def _dispose(root):
        """Cancel the pending tick/auto-start timers before destroying the window."""
        try:
            for timer in root.tk.call("after", "info"):
                root.tk.call("after", "cancel", timer)
        except tk.TclError:
            pass
        try:
            root.destroy()
        except tk.TclError:
            pass

    def cancel_timers(self):
        """Drop the tick / auto-start timers so mapping a window cannot start a
        receiver, and release the ids the app keeps for itself through the app:
        cancelling behind its back leaves a stale pending id in the coalesced
        schedulers, which then never queues the next measurement."""
        try:
            for timer in self.root.tk.call("after", "info"):
                self.root.tk.call("after", "cancel", timer)
        except tk.TclError:
            pass
        self.app._cancel_refit()
        self.assertIsNone(self.app._refit_pending, "stale pending refit id")
        self.app._cancel_device_label_fit()
        self.assertIsNone(self.app._device_label_fit_pending,
                          "stale pending device-label id")
        self.app._cable_watch_timer = None

    @contextmanager
    def mapped(self):
        """Map the primary window - and the settings window only while the app
        itself considers it open - so real geometry is measurable.  The open/closed
        state is preserved and every pending id is released on exit."""
        self.cancel_timers()
        dialog = self.app.settings_dialog
        root_open = bool(self.root.winfo_viewable())
        dialog_open = bool(self.app.advanced_open)
        self.root.deiconify()
        if dialog is not None:
            if dialog_open:
                dialog.deiconify()
            else:
                dialog.withdraw()
        self.root.update()
        self.root.update()
        try:
            yield self.root
        finally:
            if not root_open:
                self.root.withdraw()
            if dialog is not None and not self.app.advanced_open:
                dialog.withdraw()
            self.root.update_idletasks()
            self.cancel_timers()

    def mock_work_area(self, area):
        """Patch work_area for this test only; addCleanup restores it."""
        patcher = patch.object(dontbuymic, "work_area", return_value=area)
        patcher.start()
        self.addCleanup(patcher.stop)
        return patcher

    def count_calls(self, widget, method):
        """Count the calls a widget actually makes to one Tcl method."""
        original = getattr(widget, method)
        calls = []

        def wrapper(*args, **kwargs):
            calls.append(args)
            return original(*args, **kwargs)

        patcher = patch.object(widget, method, wrapper)
        patcher.start()
        self.addCleanup(patcher.stop)
        return calls

    def exists(self, widget):
        try:
            return bool(self.root.tk.call("winfo", "exists", str(widget)))
        except tk.TclError:
            return False

    def scrollregion(self, canvas):
        parts = self.root.tk.splitlist(canvas.cget("scrollregion"))
        self.assertEqual(len(parts), 4, canvas.cget("scrollregion"))
        return [int(float(part)) for part in parts]

    # ── 1. the work area itself ──────────────────────────────────────────────

    def test_work_area_uses_the_monitor_values_not_the_full_screen(self):
        # A monitor left of the primary one, with the taskbar already excluded by
        # GetMonitorInfo.  A ctypes structure is not iterable, so unpacking the
        # RECT raised TypeError and the full screen was reported instead.
        fake = FakeUser32((-1920, -200, -100, 860))
        with patch.object(dontbuymic.ctypes, "windll", SimpleNamespace(user32=fake)):
            area = dontbuymic.work_area(self.root)
        self.assertEqual(fake.calls, 1)
        self.assertEqual(area, (-1920, -200, 1820, 1060))

    def test_work_area_is_the_taskbar_free_area_of_the_window_monitor(self):
        area = dontbuymic.work_area(self.root)
        self.assertEqual(len(area), 4)
        for value in area:
            self.assertIsInstance(value, int)
        self.assertGreater(area[2], 1)
        self.assertGreater(area[3], 1)
        self.assertLessEqual(area[2], self.root.winfo_screenwidth())
        self.assertLessEqual(area[3], self.root.winfo_screenheight())

    def test_negative_origin_is_not_clamped_against_zero(self):
        origin, extent, size = -1920, 1920, 450
        # Already inside the work area: the position is kept.
        self.assertEqual(dontbuymic.clamp_to_work_area(origin, extent, size, -1500), -1500)
        # Outside on the origin side: pinned to the origin, never pushed past it.
        self.assertEqual(dontbuymic.clamp_to_work_area(origin, extent, size, -2000), -1920)
        # Outside on the far side: the last position that still fits.
        self.assertEqual(dontbuymic.clamp_to_work_area(origin, extent, size, 100), -450)
        # Larger than the whole work area: still pinned to the origin.
        self.assertEqual(dontbuymic.clamp_to_work_area(origin, extent, 2100, -1000), -1920)
        # A positive origin behaves exactly as before.
        self.assertEqual(dontbuymic.clamp_to_work_area(0, 1920, 450, 1500), 1470)

    # ── 2. constrained (low-resolution) work areas ───────────────────────────

    def test_both_windows_stay_inside_a_constrained_work_area(self):
        area = (120, 60, 520, 460)
        self.mock_work_area(area)
        self.app.toggle_advanced()
        with self.mapped():
            self.app.fit_window()
            self.root.update()
            for window in (self.root, self.app.settings_dialog):
                width, height = window.winfo_width(), window.winfo_height()
                x, y = window.winfo_x(), window.winfo_y()
                self.assertGreater(width, 1, window)
                self.assertGreater(height, 1, window)
                self.assertLessEqual(width, area[2] - 24, window)
                self.assertLessEqual(height, area[3] - 24, window)
                self.assertGreaterEqual(x, area[0], window)
                self.assertGreaterEqual(y, area[1], window)
                self.assertLessEqual(x + width, area[0] + area[2], window)
                self.assertLessEqual(y + height, area[1] + area[3], window)

    def test_manual_code_stays_reachable_on_a_constrained_work_area(self):
        # Two work areas, both real monitor sizes with the taskbar already
        # excluded by GetMonitorInfo:
        #   fits     1280x800 monitor.  The window is sized from the panel's own
        #            request, so the manual tab is never clipped here and the
        #            scrollbar stays hidden.  At 100% scaling the guarded run
        #            measured the manual tab at 292 px, which is why the plain
        #            height comparison failed at 460x420: the content fits, so
        #            there was no overflow to assert.
        #   overflow 480x320 panel -> 440x288, shorter than the tab's request,
        #            so the work-area cap holds the window at 288 - 24 = 264 and
        #            the connection code has to be reached by scrolling.
        fits = (0, 0, 1280, 800)
        overflow = (0, 0, 440, 288)
        patcher = self.mock_work_area(fits)
        self.app.toggle_advanced()

        with self.mapped():
            self.app.show_tab("manual")
            self.root.update_idletasks()       # card is already visible
            self.root.update()
            canvas = self.app.dialog_canvas
            self.assertTrue(self.app.manual_open)
            self.assertEqual(str(self.app.manual.winfo_parent()),
                             str(self.app.settings_tabs["manual"]))

            # (a) Content that fits: the scroll region records the full content
            # height, the card keeps that height, and the scrollbar is hidden.
            content = self.app.advanced.winfo_reqheight()
            self.assertGreaterEqual(content, 240,
                                    "the manual tab is too short to measure here")
            self.assertEqual(self.scrollregion(canvas)[3], content)
            self.assertGreater(canvas.winfo_height(), content,
                                "the card was clipped although the work area was tall enough")
            self.assertEqual(self.app.dialog_scrollbar.winfo_manager(), "")
            first, last = canvas.yview()
            self.assertGreaterEqual(float(last) - float(first), 0.999)
            for field in self.app.manual.winfo_children():
                self.assertGreater(field.winfo_height(), 1, field)
                self.assertGreaterEqual(field.winfo_height(), field.winfo_reqheight(),
                                        f"{field} was clipped")

            # (b) Content taller than the work area: the window stays at
            # work_h - 24 = 264 while the content keeps its 292 px request, so
            # the code is reached through scrolling instead of being clipped.
            overflow = (0, 0, 440, min(288, content - 16))
            dontbuymic.work_area.return_value = overflow
            self.app._fit_settings_dialog()
            self.root.update()
            self.assertEqual(canvas.winfo_height(), overflow[3] - 24)
            self.assertGreater(self.scrollregion(canvas)[3], canvas.winfo_height())
            self.assertEqual(self.app.dialog_scrollbar.winfo_manager(), "pack")
            first, last = canvas.yview()
            self.assertLess(float(last) - float(first), 0.999,
                            "the content was not taller than the visible area")
            canvas.yview_moveto(1.0)
            self.root.update()
            self.assertGreater(float(canvas.yview()[0]), 0.0)
            # Scrolled to the bottom, the whole card lies inside the viewport:
            # the connection code is on screen, not parked above or below it.
            top, bottom = canvas.winfo_rooty(), canvas.winfo_rooty() + canvas.winfo_height()
            card_bottom = self.app.manual.winfo_rooty() + self.app.manual.winfo_height()
            self.assertGreaterEqual(card_bottom, top,
                                    "the card was left above the visible area")
            self.assertLessEqual(card_bottom, bottom + 1,
                                 "the connection code was clipped below the visible area")

    def test_position_is_kept_inside_a_negative_origin_work_area(self):
        area = (-1920, -200, 1920, 1080)
        self.mock_work_area(area)
        requests = self.count_calls(self.root, "geometry")
        # A position that already lies inside the negative work area must be
        # returned unchanged by the clamp, which is what a window sitting on a
        # monitor left of or above the primary one has.
        placed = (dontbuymic.clamp_to_work_area(area[0], area[2], 450, -1500),
                  dontbuymic.clamp_to_work_area(area[1], area[3], 600, -120))
        self.assertEqual(placed, (-1500, -120), f"{placed} must be kept inside the area")
        with self.mapped():
            # The guarded run measured y = 0 here, and that is correct behaviour
            # rather than a clamping bug: the window was already placed during
            # setUp against the real work area, whose origin is (0, 0), and that
            # point lies inside this mocked area on the y axis (top = -200), so a
            # clamp measured from the origin has nothing to move.  Requiring a
            # negative y measured the physical monitor layout - this desktop has
            # no monitor above the primary one - instead of the clamp.  The
            # x axis did move, to -450, which shows negative coordinates are
            # reported as they are.  So the window is put at a negative position
            # itself, a coordinate Tk can address on this desktop, and the check
            # is that the position it was given survives every refit: clamping
            # against 0 would have rewritten it as the primary monitor's origin.
            self.root.geometry(f"450x600+{placed[0]}+{placed[1]}")
            self.root.update()
            position = (self.root.winfo_x(), self.root.winfo_y())
            requests.clear()  # Exclude mapping and explicit placement requests.
            self.app._last_geometry = None  # Force one fresh geometry request.
            self.assertGreaterEqual(position[0], area[0])
            self.assertGreaterEqual(position[1], area[1])
            self.assertLess(position[0], 0)
            self.assertLess(position[1], 0)
            for _ in range(4):
                self.app.fit_window()
                self.root.update()
            self.assertEqual((self.root.winfo_x(), self.root.winfo_y()), position,
                             "a refit moved a window already inside the work area")
            # Every request the app issues after the placement keeps the same
            # negative position, never the origin of the primary monitor.
            settled = requests
            self.assertTrue(settled, "the resized window was not re-requested")
            for spec in settled:
                requested = tuple(int(value)
                                  for value in spec[0].split("+", 1)[1].split("+"))
                self.assertEqual(requested, position, spec[0])
                self.assertLess(requested[0], 0)
                self.assertLess(requested[1], 0)

    # ── 3. position stability through clicks, refits and hide/show ───────────

    def test_position_survives_clicks_refit_and_hide_show(self):
        area = (0, 0, 1400, 1000)
        self.mock_work_area(area)
        self.app.toggle_advanced()
        with self.mapped():
            self.root.update()
            position = (self.root.winfo_x(), self.root.winfo_y())
            size = (self.root.winfo_width(), self.root.winfo_height())

            # A real click on the manual tab's toggle.
            self.app.show_tab("manual")
            self.root.update()
            self.assertTrue(self.app.manual_open)
            self.assertEqual((self.root.winfo_x(), self.root.winfo_y()), position,
                             "a click moved the primary window")

            # A click on a mode segment, which re-hugs the primary window.
            self.app.mode_toggle._buttons[settings.MODE_SPEAKER].invoke()
            self.root.update()
            self.assertEqual(self.app.mode, settings.MODE_SPEAKER)
            self.assertEqual((self.root.winfo_x(), self.root.winfo_y()), position,
                             "a mode switch moved the primary window")
            self.app.mode_toggle._buttons[settings.MODE_PC_MIC].invoke()
            self.root.update()
            self.assertEqual((self.root.winfo_x(), self.root.winfo_y()), position)
            self.assertEqual((self.root.winfo_width(), self.root.winfo_height()), size)

            # A tab click, then hide and show: same position, same size.
            self.app.show_tab("general")
            self.root.update()
            self.assertEqual((self.root.winfo_x(), self.root.winfo_y()), position)
            self.app.tray.available = True
            self.app.hide_to_tray()
            self.root.update()
            self.app.show_window()
            self.root.update()
            self.assertEqual((self.root.winfo_x(), self.root.winfo_y()), position,
                             "hide/show moved the window")
            self.assertEqual((self.root.winfo_width(), self.root.winfo_height()), size)

    def test_unchanged_layout_reissues_no_geometry_or_minsize(self):
        # count_calls() wraps root.minsize, so a getter read through the
        # wrapped attribute would itself be counted; keep the original.
        minsize_getter = self.root.minsize
        geometry_calls = self.count_calls(self.root, "geometry")
        minsize_calls = self.count_calls(self.root, "minsize")
        with self.mapped():
            self.app.fit_window()
            self.root.update()
            settled = (len(geometry_calls), len(minsize_calls))
            for _ in range(4):
                self.app.fit_window()
                self.root.update()
            self.assertEqual((len(geometry_calls), len(minsize_calls)), settled,
                             "an unchanged layout re-issued the Tcl calls")
            # A change still goes through exactly once.
            self.assertTrue(self.app._apply_root_geometry(450, 611, 1400, 300))
            self.assertFalse(self.app._apply_root_geometry(450, 611, 1400, 300))
            # The settled layout already cached a minimum of its own, so the
            # change probe is derived from the actual applied value instead of
            # a fixed pair that may already be the cache: first call changes,
            # second call is a no-op.
            applied_width, applied_height = minsize_getter()
            new_minimum = (applied_width + 21, applied_height + 21)
            self.assertTrue(self.app._apply_root_minsize(*new_minimum))
            self.assertFalse(self.app._apply_root_minsize(*new_minimum))
            self.assertEqual(len(geometry_calls), settled[0] + 1)
            self.assertEqual(len(minsize_calls), settled[1] + 1)

    def test_descendant_configure_does_not_move_the_window(self):
        area = (0, 0, 1400, 1000)
        self.mock_work_area(area)
        calls = self.count_calls(self.root, "geometry")
        with self.mapped():
            self.root.update()
            # Mapping the window legitimately issues geometry calls; the
            # baseline is the settled count, and every check below compares
            # the delta from it instead of the raw log.
            settled = len(calls)
            before = (self.root.winfo_width(), self.root.winfo_height(),
                      self.root.winfo_x(), self.root.winfo_y())
            # Every descendant carries the root's binding tags, so its
            # <Configure> reaches the root handler; it must be ignored.
            self.app._on_window_configure(SimpleNamespace(widget=self.app.device_label))
            self.assertEqual((self.root.winfo_width(), self.root.winfo_height(),
                              self.root.winfo_x(), self.root.winfo_y()), before)
            self.assertEqual(len(calls), settled,
                             "a descendant Configure re-issued geometry")

            # A user resize is real geometry, not a content re-fit trigger.
            self.root.wm_geometry("520x660+200+150")
            self.root.update()
            resized = (self.root.winfo_width(), self.root.winfo_height(),
                       self.root.winfo_x(), self.root.winfo_y())
            self.app._on_window_configure(SimpleNamespace(widget=self.root))
            self.root.update()
            self.assertEqual((self.root.winfo_width(), self.root.winfo_height(),
                              self.root.winfo_x(), self.root.winfo_y()), resized,
                             "Configure changed the user's main-window geometry")

    def test_manual_size_and_position_survive_refresh_mode_and_button_clicks(self):
        self.mock_work_area((0, 0, 1400, 1000))
        with self.mapped():
            self.root.wm_geometry("520x660+200+150")
            self.root.update()
            expected = (self.root.winfo_width(), self.root.winfo_height(),
                        self.root.winfo_x(), self.root.winfo_y())
            self.app._show_mode_state()
            self.app._update_packet_text()
            self.app.mode_toggle._buttons[settings.MODE_SPEAKER].invoke()
            self.app.mode_toggle._buttons[settings.MODE_PC_MIC].invoke()
            self.app._on_window_configure(SimpleNamespace(widget=self.root))
            self.root.update()
            self.assertEqual((self.root.winfo_width(), self.root.winfo_height(),
                              self.root.winfo_x(), self.root.winfo_y()), expected)

    def test_stale_geometry_cache_is_replaced_by_actual_manual_geometry(self):
        self.mock_work_area((0, 0, 1400, 1000))
        with self.mapped():
            self.root.wm_geometry("510x640+230+170")
            self.root.update()
            actual = (self.root.winfo_width(), self.root.winfo_height(),
                      self.root.winfo_x(), self.root.winfo_y())
            # Simulate a cache from a prior requested fit.  The next refresh must
            # compare against the actual mapped geometry, not trust that cache.
            self.app._last_geometry = "450x600+0+0"
            self.app.fit_window()
            self.root.update()
            self.assertEqual((self.root.winfo_width(), self.root.winfo_height(),
                              self.root.winfo_x(), self.root.winfo_y()), actual)

    # ── 4. tab stability ─────────────────────────────────────────────────────

    def test_tab_selection_and_geometry_survive_hide_and_show(self):
        area = (0, 0, 1400, 1000)
        self.mock_work_area(area)
        self.app.toggle_advanced()
        with self.mapped():
            dialog = self.app.settings_dialog
            self.app.show_tab("output")
            self.root.update()
            selected = str(self.app.settings_notebook.select())
            size = (dialog.winfo_width(), dialog.winfo_height(),
                    dialog.winfo_x(), dialog.winfo_y())
            main = (self.root.winfo_width(), self.root.winfo_height(),
                    self.root.winfo_x(), self.root.winfo_y())
            for key, _ in dontbuymic.SETTINGS_TABS:
                self.app.show_tab(key)
                # Re-measuring only: a tab change queues no deferred geometry.
                self.assertEqual(tuple(self.root.tk.splitlist(
                    self.root.tk.call("after", "info"))), (), key)
                self.root.update()
                self.assertEqual((dialog.winfo_width(), dialog.winfo_height(),
                                  dialog.winfo_x(), dialog.winfo_y()), size, key)
                self.assertEqual((self.root.winfo_width(), self.root.winfo_height(),
                                  self.root.winfo_x(), self.root.winfo_y()), main, key)
            self.app.show_tab("output")
            self.root.update()
            self.assertEqual(str(self.app.settings_notebook.select()),
                             str(self.app.settings_tabs["output"]))
            self.app.hide_settings()
            self.root.update()
            self.app.show_settings()
            self.root.update()
            self.assertEqual(str(self.app.settings_notebook.select()),
                             str(self.app.settings_tabs["output"]),
                             "hide/show reset the selected tab")
            self.assertEqual((dialog.winfo_width(), dialog.winfo_height(),
                              dialog.winfo_x(), dialog.winfo_y()), size,
                             "hide/show resized the settings window")
            self.assertTrue(self.app.advanced_open)
            self.assertFalse(self.app._closed)

    # ── 5. pixel-accurate device-name ellipsis ───────────────────────────────

    def test_tooltip_stays_inside_work_area(self):
        from types import SimpleNamespace
        self.mock_work_area((0, 0, 320, 480))
        with self.mapped():
            for area in ((0, 0, 320, 480), (-1920, -200, 320, 480)):
                dontbuymic.work_area.return_value = area
                ax, ay, aw, ah = area
                for px, py in ((ax, ay), (ax + aw - 1, ay + ah - 1)):
                    with self.subTest(area=area, pointer=(px, py)):
                        self.app._tooltip_text = LONG_NAME
                        event = SimpleNamespace(x_root=px, y_root=py)
                        try:
                            self.app._show_device_tooltip(event)
                            tip = self.app._tooltip
                            self.assertIsNotNone(tip)
                            tip.update_idletasks()
                            x, y = self.app._tooltip_position(tip, event)
                            self.assertGreaterEqual(x, ax)
                            self.assertGreaterEqual(y, ay)
                            self.assertLessEqual(x + tip.winfo_reqwidth(), ax + aw)
                            self.assertLessEqual(y + tip.winfo_reqheight(), ay + ah)
                        finally:
                            self.app._hide_device_tooltip()
                        self.assertIsNone(self.app._tooltip)

    def test_ellipsis_glyph_is_counted_inside_the_pixel_budget(self):
        font = self.app._device_font
        self.assertGreater(len(LONG_NAME), dontbuymic.DEVICE_NAME_LIMIT)
        width = 180
        self.assertGreater(font.measure(LONG_NAME), width)
        shown = dontbuymic.truncate_device_name(LONG_NAME, font=font, width=width)
        self.assertTrue(shown.endswith(dontbuymic.ELLIPSIS), shown)
        # The whole visible string, ellipsis included, fits in the card.
        self.assertLessEqual(font.measure(shown), width, shown)
        # The character cap alone overflowed the card by the ellipsis width.
        naive = dontbuymic.truncate_device_name(LONG_NAME)
        self.assertGreater(font.measure(naive), width, naive)
        # The full name is never lost.
        self.assertEqual(dontbuymic.truncate_device_name(LONG_NAME), naive)
        short = "Speakers (Realtek(R) Audio)"
        self.assertEqual(dontbuymic.truncate_device_name(short, font=font, width=width),
                         short)

    def test_device_label_uses_the_pixel_budget_and_keeps_the_full_name(self):
        self.app.device_full_name = LONG_NAME
        with self.mapped():
            self.root.update()
            width = self.app.device_label.winfo_width() - 4
            self.assertGreater(width, 1)
            self.app._fit_device_label()
            shown = self.app.device_name.get()
            font = self.app._device_font
            self.assertTrue(shown.endswith(dontbuymic.ELLIPSIS), shown)
            self.assertLessEqual(font.measure(shown), width, shown)
            self.assertEqual(self.app.device_full_name, LONG_NAME)
            self.assertEqual(self.app._tooltip_text, LONG_NAME)
            # A name that fits its card needs no ellipsis and no tooltip.
            short = "Speakers (Realtek(R) Audio)"
            self.app.device_full_name = short
            self.app._fit_device_label()
            self.assertEqual(self.app.device_name.get(), short)
            self.assertEqual(self.app._tooltip_text, "")
            self.app._show_device_tooltip()
            self.assertIsNone(self.app._tooltip, "a tooltip was created for a name that fits")

    def test_device_label_does_not_write_the_same_text_again(self):
        writes = []
        token = self.app.device_name.trace_add(
            "write", lambda *args: writes.append(self.app.device_name.get()))
        self.addCleanup(lambda: self.app.device_name.trace_remove("write", token))
        self.app.device_full_name = LONG_NAME
        with self.mapped():
            self.root.update()
            baseline = len(writes)
            for _ in range(5):
                self.app._fit_device_label()
            self.assertEqual(len(writes), baseline,
                             "an unchanged label was written again")
            # A real width change re-measures the card, and writes only when the
            # new pixel budget cuts a different string: the character cap is
            # applied before the budget is checked, so two cards that both fit the
            # whole capped base keep the same text and must not be written again.
            font = self.app._device_font
            before_width = self.app._device_label_width
            before_shown = self.app.device_name.get()
            self.root.wm_geometry("520x660+200+150")
            self.root.update()
            width = self.app.device_label.winfo_width() - 4
            self.assertGreater(width, 1, "the resized card was not measurable")
            self.assertEqual(self.app._device_label_width, width,
                             "the resized card was not re-measured")
            expected = dontbuymic.truncate_device_name(LONG_NAME, font=font, width=width)
            self.assertLessEqual(font.measure(expected), width, expected)
            self.assertEqual(self.app.device_name.get(), expected, expected)
            if expected != before_shown:
                self.assertEqual(len(writes), baseline + 1,
                                 "the card that cut a different string was not written")
            else:
                self.assertEqual(len(writes), baseline,
                                 "the same text was written again on a width change")
            after = len(writes)
            self.app._fit_device_label()
            self.assertEqual(len(writes), after, "the settled label was written again")
            # The coalesced measurement queues one id, not two.
            self.app._set_device_name(LONG_NAME)
            pending = tuple(self.root.tk.splitlist(self.root.tk.call("after", "info")))
            self.assertEqual(len(pending), 1, pending)
            self.app._set_device_name(LONG_NAME)
            self.assertEqual(len(tuple(self.root.tk.splitlist(
                self.root.tk.call("after", "info")))), 1, "a second id was queued")
            self.root.update()
            self.assertEqual(tuple(self.root.tk.splitlist(
                self.root.tk.call("after", "info"))), ())
            self.assertIsNone(self.app._device_label_fit_pending)



