"""Stage 1 smoke test: the advanced settings live in their own window.

sounddevice, the tray icon and the network probes are stubbed like in
test_output_mode.py, so no sound card, phone, tray icon or socket is touched.
The windows stay withdrawn except inside the ``mapped`` helper, which maps them
only long enough to measure real geometry and then withdraws them again.

Every check is about the Stage 1 promises: the advanced panel lives in one
non-modal window that is hidden (never destroyed) by its X button and destroyed
when the app exits, it is sized on its own inside the monitor work area with its
own vertical scroll bar, and the primary window is never resized, moved, or
interrupted by opening or closing it.

Stage 3A/3B adds the four Korean tabs inside that window: every control is built
on its own tab, switching a tab only re-measures the scroll region (never resizes
the window), and the tab-change handler is guarded against recursion.
"""
import os
import sys
import tempfile
import tkinter as tk
import unittest
from tkinter import ttk
from contextlib import contextmanager
from types import SimpleNamespace
from unittest.mock import patch

if sys.platform != "win32":
    raise SystemExit("these tests need Windows")

import dontbuymic


def device(name, outputs=2, inputs=0, hostapi=0):
    return {"name": name, "max_output_channels": outputs,
            "max_input_channels": inputs, "hostapi": hostapi}


CABLE = device("CABLE Input (VB-Audio Virtual Cable)")
SPEAKERS = device("Speakers (Realtek(R) Audio)")
APIS = [{"name": "Windows DirectSound"}]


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


class SettingsDialogTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        patcher = patch.dict(os.environ, {"LOCALAPPDATA": self.tmp.name})
        patcher.start()
        self.addCleanup(patcher.stop)

        self.pool = [SPEAKERS, CABLE]
        for name in ("_terminate", "_initialize", "query_devices", "query_hostapis"):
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
        # No test may open a real adb process through App.close().
        adb = patch.object(dontbuymic, "terminate_adb")
        adb.start()
        self.addCleanup(adb.stop)

        self.root = tk.Tk()
        self.root.withdraw()
        self.addCleanup(self._dispose, self.root)
        self.app = dontbuymic.App(self.root)
        self.root.update_idletasks()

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
        """Drop the tick / auto-start timers so mapping a window cannot start
        a receiver inside a test.

        The ids the app keeps for itself have to be released through the app as
        well.  Cancelling the scripts behind its back leaves a stale pending id
        in ``_refit_pending`` (and in ``_cable_watch_timer``), and
        ``_schedule_refit()`` then believes a re-fit is still queued, so the next
        layout change is never measured and never applied."""
        try:
            for timer in self.root.tk.call("after", "info"):
                self.root.tk.call("after", "cancel", timer)
        except tk.TclError:
            pass
        self.app._cancel_refit()
        self.assertIsNone(self.app._refit_pending, "stale pending refit id")
        self.app._cable_watch_timer = None

    @contextmanager
    def mapped(self):
        """Map the primary window - and the settings window only while the app
        itself considers it open - so the real geometry, canvas and scroll-bar
        sizes are measurable.

        The open/closed state is preserved: nothing here touches
        ``advanced_open``/``manual_open``, a window the app holds closed is not
        mapped, and on exit every window is withdrawn again with no pending id
        left behind, so the next test starts from the state the app reports."""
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
            # The helper is a measurement window only: it must not change what
            # the app believes is open or closed, so the visibility is restored
            # from the app's own state instead of being blanket-withdrawn, and
            # every pending id the helper cancelled is released properly.
            if not root_open:
                self.root.withdraw()
            if dialog is not None and not self.app.advanced_open:
                dialog.withdraw()
            self.root.update_idletasks()
            self.cancel_timers()

    def toplevels(self):
        return [widget for widget in self.root.winfo_children()
                if isinstance(widget, tk.Toplevel)]

    def exists(self, widget):
        """Tk's own answer for a window path, so a destroyed window is reported
        as destroyed instead of raising."""
        try:
            return bool(self.root.tk.call("winfo", "exists", str(widget)))
        except tk.TclError:
            return False

    def scrollregion(self, canvas):
        """The canvas scrollregion option is a Tcl *list*, so read it with
        splitlist and convert each part to a number.  Indexing the returned
        string would give a single character, not the height."""
        parts = self.root.tk.splitlist(canvas.cget("scrollregion"))
        self.assertEqual(len(parts), 4, canvas.cget("scrollregion"))
        return [int(float(part)) for part in parts]

    def bound_widget(self, variable):
        """Resolve a variable to the widget that actually displays it.  A
        StringVar is not a widget, so winfo_exists() cannot be called on it."""
        name = str(variable)
        stack = list(self.app.settings_dialog.winfo_children())
        while stack:
            widget = stack.pop()
            try:
                if widget.cget("textvariable") == name:
                    return widget
            except tk.TclError:
                pass            # ttk containers have no textvariable option
            stack.extend(widget.winfo_children())
        return None

    # ── 1. hidden at startup, one window, holds the advanced panel ───────────

    def test_settings_window_exists_hidden_and_holds_the_advanced_panel(self):
        dialog = self.app.settings_dialog
        self.assertIsInstance(dialog, tk.Toplevel)
        self.assertTrue(self.exists(dialog))
        self.assertFalse(self.app.advanced_open)
        self.assertFalse(dialog.winfo_viewable())
        self.assertEqual(self.app.advanced_toggle.cget("text"), "고급 설정 보기")
        # The advanced panel lives in the settings window, not in the main window.
        self.assertEqual(str(self.app.advanced.winfo_toplevel()), str(dialog))
        self.assertNotEqual(str(self.app.advanced.winfo_toplevel()), str(self.root))
        # Non-modal: only owned by the primary window, no grab, no transient-only
        # lifetime; the primary window stays usable while it is open.
        self.assertEqual(str(self.root.tk.call("wm", "transient", str(dialog))), str(self.root))
        self.assertEqual(self.root.tk.call("grab", "current"), "")

    def test_opening_and_closing_reuses_one_single_window(self):
        first = self.app.settings_dialog
        for _ in range(4):
            self.app.toggle_advanced()
            self.root.update_idletasks()
        self.assertIs(self.app.settings_dialog, first)
        self.assertEqual(len(self.toplevels()), 1)
        self.assertEqual(self.app.advanced_toggle.cget("text"), "고급 설정 보기")
        self.assertFalse(self.app.advanced_open)

    # ── 2. the primary window is never resized, moved or interrupted ─────────

    def test_main_window_size_and_position_untouched_by_settings(self):
        self.app.toggle_advanced()
        with self.mapped():
            self.root.update()
            # Baselines have to be taken on the settled, mapped window: a withdrawn
            # window reports winfo_width() == 1, so the labels are wrapped at the
            # fallback width and its requested height is not comparable with the
            # measurement taken while it is mapped.
            size = (self.root.winfo_width(), self.root.winfo_height(),
                    self.root.winfo_x(), self.root.winfo_y())
            req_height = self.app.outer.winfo_reqheight()
            self.assertTrue(self.app.advanced_open)
            self.assertEqual(self.app.advanced_toggle.cget("text"), "고급 설정 숨기기")
            self.app.toggle_advanced()          # hide
            self.root.update()
            self.assertEqual((self.root.winfo_width(), self.root.winfo_height(),
                              self.root.winfo_x(), self.root.winfo_y()), size)
            self.assertEqual(self.app.outer.winfo_reqheight(), req_height)
            self.assertFalse(self.app.advanced_open)
            self.app.toggle_advanced()          # show again
            self.root.update()
            self.assertEqual((self.root.winfo_width(), self.root.winfo_height(),
                              self.root.winfo_x(), self.root.winfo_y()), size)
            self.assertEqual(self.app.outer.winfo_reqheight(), req_height)
            # Nothing of the reception is torn down by showing the window.
            self.assertFalse(self.app._closed)
            self.assertIsNone(self.app.receiver)

    def test_advanced_toggle_button_stays_in_the_primary_window(self):
        self.assertEqual(str(self.app.advanced_toggle.winfo_toplevel()), str(self.root))
        self.assertEqual(str(self.app.start_button.winfo_toplevel()), str(self.root))
        # Every control that moved into the dialog is alive and inside it.
        self.app.toggle_advanced()
        self.root.update_idletasks()
        for name in ("startup_button", "usb_button", "tether_button",
                     "devices", "manual", "help_label"):
            widget = getattr(self.app, name)
            self.assertTrue(widget.winfo_exists(), name)
            self.assertEqual(str(widget.winfo_toplevel()),
                             str(self.app.settings_dialog), name)
        # startup_status is a StringVar, not a widget: the label actually bound to
        # it is what has to be alive and inside the dialog.
        label = self.bound_widget(self.app.startup_status)
        self.assertIsNotNone(label, "no widget displays startup_status")
        self.assertTrue(label.winfo_exists())
        self.assertEqual(str(label.winfo_toplevel()), str(self.app.settings_dialog))
        self.assertTrue(self.app.startup_status.get())

    # ── 3. the dialog is sized on its own, inside the work area ──────────────

    def test_settings_window_is_sized_inside_the_monitor_work_area(self):
        self.app.toggle_advanced()
        with self.mapped():
            self.root.update()
            dialog = self.app.settings_dialog
            width, height = dialog.winfo_width(), dialog.winfo_height()
            x, y = dialog.winfo_x(), dialog.winfo_y()
            work_x, work_y, work_w, work_h = dontbuymic.work_area(dialog)
            self.assertGreaterEqual(width, int(340 * self.app.scale))
            self.assertLessEqual(width, work_w - 24)
            self.assertLessEqual(height, work_h - 24)
            self.assertGreaterEqual(x, work_x)
            self.assertGreaterEqual(y, work_y)
            self.assertLessEqual(x + width, work_x + work_w)
            self.assertLessEqual(y + height, work_y + work_h)

    def test_manual_tab_is_immediate_and_does_not_resize_main(self):
        self.app.toggle_advanced()
        with self.mapped():
            self.root.update()
            before = self.root.geometry()
            dialog_before = self.app.settings_dialog.geometry()
            self.app.show_tab("manual")
            self.root.update()
            self.assertEqual(self.app.manual.winfo_manager(), "pack")
            self.assertTrue(self.app.manual.winfo_viewable())
            self.assertFalse(hasattr(self.app, "manual_toggle"))
            self.assertEqual(self.root.geometry(), before)
            self.assertEqual(self.app.settings_dialog.geometry(), dialog_before)

    # ── 4. vertical scrolling inside the dialog ──────────────────────────────

    def test_dialog_scrolls_vertically_when_content_is_taller(self):
        self.app.toggle_advanced()
        with self.mapped():
            self.app.settings_dialog.geometry("380x180+80+80")
            self.root.update()
            self.app._sync_dialog_scroll_region()
            self.root.update()
            canvas_height = self.app.dialog_canvas.winfo_height()
            region_height = self.scrollregion(self.app.dialog_canvas)[3]
            self.assertGreater(region_height, canvas_height)
            first, last = self.app.dialog_canvas.yview()
            self.assertLess(float(last) - float(first), 0.999)
            self.assertEqual(self.app.dialog_scrollbar.winfo_manager(), "pack")

            self.app._on_dialog_mouse_wheel(SimpleNamespace(delta=-120, num=0))
            self.root.update()
            self.assertGreater(float(self.app.dialog_canvas.yview()[0]), 0.0)
            self.app._on_dialog_mouse_wheel(SimpleNamespace(delta=120, num=0))
            self.root.update()
            self.assertAlmostEqual(float(self.app.dialog_canvas.yview()[0]), 0.0, places=3)

    def test_scrollbar_is_hidden_while_the_content_fits(self):
        self.app.toggle_advanced()
        with self.mapped():
            self.root.update()
            self.app._sync_dialog_scroll_region()
            self.root.update()
            canvas_height = self.app.dialog_canvas.winfo_height()
            region_height = self.scrollregion(self.app.dialog_canvas)[3]
            self.assertLessEqual(region_height, canvas_height)
            self.assertNotEqual(self.app.dialog_scrollbar.winfo_manager(), "pack")

    # ── 5. X hides it, reception keeps pumping, exit destroys it ─────────────

    def test_close_button_hides_the_window_and_reception_keeps_pumping(self):
        main_geometry = self.root.geometry()
        main_req_height = self.app.outer.winfo_reqheight()
        self.app.toggle_advanced()
        self.root.update_idletasks()
        # Run exactly the script the window manager fires for the X button.
        handler = self.root.tk.call("wm", "protocol", str(self.app.settings_dialog),
                                    "WM_DELETE_WINDOW")
        self.assertTrue(handler)
        self.root.tk.eval(handler)
        self.root.update_idletasks()
        self.assertFalse(self.app.advanced_open)
        self.assertEqual(self.app.advanced_toggle.cget("text"), "고급 설정 보기")
        self.assertTrue(self.exists(self.app.settings_dialog))
        self.assertFalse(self.app.settings_dialog.winfo_viewable())
        self.assertEqual(self.root.geometry(), main_geometry)
        self.assertEqual(self.app.outer.winfo_reqheight(), main_req_height)
        self.assertFalse(self.app._closed)
        # The event pump still delivers reception updates while it is hidden.
        self.app.events.put(("addresses", "10.0.0.5"))
        self.app.tick()
        self.assertEqual(self.app.address.get(), "10.0.0.5")
        self.app.toggle_advanced()
        self.root.update_idletasks()
        self.assertTrue(self.app.manual.winfo_exists())
        self.assertEqual(self.app.address.get(), "10.0.0.5")

    def test_tray_hide_hides_the_dialog_and_show_restores_it(self):
        # The tray stub reports "no tray", so mark it available: the tray path is
        # exercised without ever reaching the blocking message box.
        self.app.tray.available = True
        self.app.toggle_advanced()
        self.root.update_idletasks()
        self.app.hide_to_tray()
        self.root.update_idletasks()
        self.assertFalse(self.app.settings_dialog.winfo_viewable())
        self.assertTrue(self.app.advanced_open)
        self.assertTrue(self.exists(self.app.settings_dialog))
        self.app.show_window()
        self.root.update_idletasks()
        self.assertTrue(self.app.advanced_open)
        self.assertTrue(self.exists(self.app.settings_dialog))
        with self.mapped():
            self.root.update()
            self.assertTrue(self.app.settings_dialog.winfo_viewable())
            self.assertTrue(self.app.settings_dialog.winfo_width() > 1)
        self.assertFalse(self.app._closed)

    def test_exiting_the_app_destroys_the_settings_window(self):
        self.app.toggle_advanced()
        self.root.update_idletasks()
        dialog_path = str(self.app.settings_dialog)
        # The primary window's own destruction is suppressed, so the settings
        # window can only be gone if App.close() destroyed it itself.
        with patch.object(tk.Tk, "destroy", lambda self: None):
            self.app.close()
        self.assertTrue(self.app._closed)
        self.assertFalse(self.exists(self.app.settings_dialog))
        self.assertEqual(self.root.tk.call("winfo", "exists", dialog_path), 0)
        self.assertEqual(self.root.tk.call("winfo", "exists", str(self.root)), 1)


    # ── 6. Stage 3A/3B: the four tabs, their membership and stable geometry ────

    def parent_of(self, widget):
        """Tk's own answer for a parent path; winfo_parent() already returns a path string."""
        return self.root.tk.call("winfo", "parent", str(widget))

    def tab_of(self, widget):
        """The tab frame a widget was created on, resolved through its card frame.

        Cards are children of their tab and a Tk widget is never reparented after
        creation, so walking up from a control reaches the tab it belongs to.
        """
        paths = {str(tab) for tab in self.app.settings_tabs.values()}
        stops = {str(self.root), str(self.app.settings_dialog)}
        node = str(widget)
        for _ in range(12):
            if node in paths:
                return node
            if node in stops:
                return None
            node = self.root.tk.call("winfo", "parent", node)
        return None

    def test_settings_notebook_has_the_four_korean_tabs_in_display_order(self):
        notebook = self.app.settings_notebook
        self.assertIsInstance(notebook, ttk.Notebook)
        self.assertEqual(list(self.app.settings_tabs),
                         [key for key, _ in dontbuymic.SETTINGS_TABS])
        for key, title in dontbuymic.SETTINGS_TABS:
            tab = self.app.settings_tabs[key]
            self.assertEqual(str(tab.winfo_parent()), str(notebook), key)
            self.assertEqual(str(tab.winfo_toplevel()), str(self.app.settings_dialog), key)
            self.assertEqual(notebook.tab(notebook.index(tab), "text"), title, key)

    def test_every_control_is_created_inside_its_own_tab(self):
        self.app.toggle_advanced()
        self.root.update_idletasks()
        for name, key in (("startup_button", "general"), ("help_label", "general"),
                          ("usb_button", "usb"), ("tether_button", "usb"),
                          ("devices", "output"),
                          ("manual", "manual")):
            widget = getattr(self.app, name)
            self.assertTrue(widget.winfo_exists(), name)
            self.assertEqual(str(self.tab_of(widget)),
                             str(self.app.settings_tabs[key]), name)
            # Stage 1 promise still holds: the control is inside the settings window.
            self.assertEqual(str(widget.winfo_toplevel()),
                             str(self.app.settings_dialog), name)
        # startup_status is a StringVar: the label that displays it is the widget.
        label = self.bound_widget(self.app.startup_status)
        self.assertIsNotNone(label, "no widget displays startup_status")
        self.assertEqual(str(self.tab_of(label)), str(self.app.settings_tabs["general"]))
        # The cards themselves are direct children of their own tab, and the panel
        # holds nothing but the notebook now.
        self.assertEqual(self.parent_of(self.parent_of(self.app.usb_button)),
                         str(self.app.settings_tabs["usb"]))
        self.assertEqual(self.parent_of(self.parent_of(self.app.devices)),
                         str(self.app.settings_tabs["output"]))
        self.assertEqual(self.parent_of(self.app.manual),
                         str(self.app.settings_tabs["manual"]))
        self.assertEqual([str(child) for child in self.app.advanced.winfo_children()],
                         [str(self.app.settings_notebook)])

    def test_switching_tabs_never_resizes_the_settings_dialog(self):
        self.app.toggle_advanced()
        with self.mapped():
            dialog, canvas = self.app.settings_dialog, self.app.dialog_canvas
            self.root.update()
            self.assertTrue(dialog.winfo_viewable())
            main_geometry = self.root.geometry()
            minsize = tuple(int(float(part)) for part in
                             self.root.tk.splitlist(self.root.tk.call("wm", "minsize", str(dialog))))
            size_before = (dialog.winfo_width(), dialog.winfo_height(),
                           dialog.winfo_x(), dialog.winfo_y())
            request_before = self.app.advanced.winfo_reqheight()
            for key, _ in dontbuymic.SETTINGS_TABS:
                tab = self.app.show_tab(key)
                # Re-measuring only: a tab change must not queue deferred geometry
                # work, which is also what keeps the handler from looping.
                self.assertEqual(tuple(self.root.tk.splitlist(
                    self.root.tk.call("after", "info"))), (), key)
                self.root.update()
                self.assertEqual(str(self.app.settings_notebook.select()), str(tab), key)
                self.assertEqual((dialog.winfo_width(), dialog.winfo_height(),
                                  dialog.winfo_x(), dialog.winfo_y()), size_before, key)
                self.assertEqual(self.app.advanced.winfo_reqheight(), request_before, key)
                self.assertEqual(self.scrollregion(canvas)[3], request_before, key)
            self.assertEqual(self.root.geometry(), main_geometry)
            self.assertEqual(tuple(int(float(part)) for part in
                             self.root.tk.splitlist(self.root.tk.call("wm", "minsize", str(dialog)))),
                             minsize)
            self.assertTrue(self.app.advanced_open)
            self.assertFalse(self.app._closed)

    def test_tab_change_only_resyncs_the_scroll_region_and_cannot_recurse(self):
        self.app.toggle_advanced()
        self.root.update_idletasks()
        canvas = self.app.dialog_canvas
        geometry_before = (self.app.settings_dialog.winfo_width(),
                           self.app.settings_dialog.winfo_height())
        self.cancel_timers()
        # The handler is the real event binding for the tab strip.
        self.assertTrue(self.app.settings_notebook.bind("<<NotebookTabChanged>>"),
                        "the notebook has no tab-change binding")
        # Sentinel region: while the re-entrancy guard is held the handler must
        # return without re-measuring, so the sentinel survives and the guard is
        # still held afterwards - the handler never entered its own body.
        canvas.configure(scrollregion=(0, 0, 7, 11))
        self.app._dialog_syncing = True
        self.app._on_tab_changed()
        self.assertEqual(self.scrollregion(canvas), [0, 0, 7, 11],
                         "the re-entrancy guard was bypassed")
        self.assertTrue(getattr(self.app, "_dialog_syncing", False),
                        "the handler ran its body while the guard was held")
        # Released: a real tab selection re-measures through the same handler.
        self.app._dialog_syncing = False
        self.app.show_tab("usb")
        self.root.update()
        self.assertNotEqual(self.scrollregion(canvas), [0, 0, 7, 11],
                            "the tab selection did not re-measure the region")
        self.assertFalse(getattr(self.app, "_dialog_syncing", False))
        self.assertEqual((self.app.settings_dialog.winfo_width(),
                          self.app.settings_dialog.winfo_height()), geometry_before,
                         "a tab change resized the settings window")

    def test_notebook_layout_is_compact_and_stays_scrollable_when_capped(self):
        self.app.toggle_advanced()
        with self.mapped():
            notebook, canvas = self.app.settings_notebook, self.app.dialog_canvas
            self.root.update()
            pages = [self.app.settings_tabs[key] for key, _ in dontbuymic.SETTINGS_TABS]
            tallest = max(page.winfo_reqheight() for page in pages)
            total = sum(page.winfo_reqheight() for page in pages)
            # Compact: the notebook reserves the tallest page only, plus the strip.
            self.assertGreaterEqual(notebook.winfo_reqheight(), tallest)
            self.assertLess(notebook.winfo_reqheight(), total)
            self.assertLess(notebook.winfo_reqheight() - tallest, self.app.px(60))
            self.assertTrue(all(page.winfo_reqheight() > 1 for page in pages))

            # Capped to a small window, the content is still reachable by scrolling.
            self.app.settings_dialog.geometry("380x180+80+80")
            self.root.update()
            self.app._sync_dialog_scroll_region()
            self.root.update()
            region_height = self.scrollregion(canvas)[3]
            self.assertGreater(region_height, canvas.winfo_height())
            first, last = canvas.yview()
            self.assertLess(float(last) - float(first), 0.999)
            self.assertEqual(self.app.dialog_scrollbar.winfo_manager(), "pack")

    def test_manual_card_membership_and_expand_stay_inside_the_manual_tab(self):
        self.app.toggle_advanced()
        with self.mapped():
            dialog, canvas, notebook = (self.app.settings_dialog, self.app.dialog_canvas,
                                        self.app.settings_notebook)
            self.root.update()
            manual_tab = self.app.settings_tabs["manual"]
            self.assertEqual(str(self.app.manual.winfo_parent()), str(manual_tab))
            self.assertFalse(hasattr(self.app, "manual_toggle"))
            self.assertEqual(self.app.manual.winfo_manager(), "pack")
            for name in ("address", "token"):
                widget = self.bound_widget(getattr(self.app, name))
                self.assertIsNotNone(widget, f"no widget displays {name}")
                self.assertEqual(str(self.tab_of(widget)), str(manual_tab), name)

            main_geometry = self.root.geometry()
            main_req_height = self.app.outer.winfo_reqheight()
            other_pages = [self.app.settings_tabs[key] for key, _ in dontbuymic.SETTINGS_TABS
                           if key != "manual"]
            other_before = [page.winfo_reqheight() for page in other_pages]

            self.app.show_tab("manual")
            self.root.update()
            self.assertTrue(self.app.manual_open)
            self.assertEqual(self.app.manual.winfo_manager(), "pack")
            self.assertEqual(str(self.app.manual.winfo_parent()), str(manual_tab))
            self.assertGreater(self.app.manual.winfo_reqheight(), 1)
            # Only the manual page changes; the other tabs keep their request.
            self.assertEqual([page.winfo_reqheight() for page in other_pages], other_before)

            # Expanding must not move or resize the primary window, and switching
            # tabs afterwards keeps the settings window at the size it was fitted to.
            self.assertEqual(self.root.geometry(), main_geometry)
            self.assertEqual(self.app.outer.winfo_reqheight(), main_req_height)
            size_before = (dialog.winfo_width(), dialog.winfo_height(),
                           dialog.winfo_x(), dialog.winfo_y())
            for key, _ in dontbuymic.SETTINGS_TABS:
                self.app.show_tab(key)
                self.root.update()
                self.assertEqual((dialog.winfo_width(), dialog.winfo_height(),
                                  dialog.winfo_x(), dialog.winfo_y()), size_before, key)

            # Returning to the manual tab preserves the card and window.
            self.app.show_tab("manual")
            self.root.update()
            self.assertTrue(self.app.manual_open)
            self.assertEqual(self.app.manual.winfo_manager(), "pack")
            self.assertEqual(str(self.app.manual.winfo_parent()), str(manual_tab))
            self.assertEqual(self.root.geometry(), main_geometry)
            self.assertTrue(self.app.advanced_open)

if __name__ == "__main__":
    unittest.main()

