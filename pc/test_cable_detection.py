"""Focused regression tests for VB-CABLE detection, installation guidance
and automatic audio-device recovery (Stage 8).

These tests exercise the App's cable-watch logic, the download-page button
and the periodic re-enumeration without a sound card or PortAudio.
"""
import os
import sys
import tempfile
import tkinter as tk
import unittest
from pathlib import Path
from unittest.mock import patch, MagicMock

import devices as device_select
import settings

if sys.platform != "win32":
    raise SystemExit("these tests need Windows")

import dontbuymic


def device(name, outputs=2, inputs=0, hostapi=0):
    return {"name": name, "max_output_channels": outputs,
            "max_input_channels": inputs, "hostapi": hostapi}


CABLE = device("CABLE Input (VB-Audio Virtual Cable)")
SPEAKERS = device("Speakers (Realtek(R) Audio)")
HEADPHONES = device("Headphones (2- High Definition Audio Device)")
MIC = device("Microphone (Blue Yeti)", outputs=0, inputs=1)
CABLE_OUTPUT = device("CABLE Output (VB-Audio Virtual Cable)", outputs=0, inputs=2)
APIS = [{"name": "Windows DirectSound"}]


class StubTray:
    def __init__(self, icon, events):
        self.events = events
        self.available = False
        self.error = "stub"

    def start(self):
        pass

    def stop(self):
        pass


class FakeStream:
    def __init__(self, fail_on_start=False, kwargs=None):
        self.started = False
        self.stopped = False
        self.closed = False
        self.kwargs = dict(kwargs or {})
        self._fail_on_start = fail_on_start

    def start(self):
        if self._fail_on_start:
            raise RuntimeError("PortAudio could not open the output stream")
        self.started = True

    def stop(self):
        self.stopped = True

    def close(self):
        self.closed = True


class CableDetectionTests(unittest.TestCase):
    """Tests for VB-CABLE detection and installation guidance."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        patcher = patch.dict(os.environ, {"LOCALAPPDATA": self.tmp.name})
        patcher.start()
        self.addCleanup(patcher.stop)

        self.pool_with_cable = [MIC, SPEAKERS, CABLE, HEADPHONES]
        self.pool_without_cable = [MIC, SPEAKERS, HEADPHONES]
        self.pool_cable_output_only = [MIC, SPEAKERS, CABLE_OUTPUT]

        for name in ("_terminate", "_initialize", "query_devices", "query_hostapis"):
            stub = patch.object(getattr(dontbuymic, "sd"), name)
            stub.start()
            self.addCleanup(stub.stop)
        dontbuymic.sd.query_devices.return_value = self.pool_with_cable
        dontbuymic.sd.query_hostapis.return_value = APIS

        streams = patch.object(dontbuymic.sd, "RawOutputStream",
                               lambda **kwargs: FakeStream(kwargs=kwargs))
        streams.start()
        self.addCleanup(streams.stop)

        tray = patch.object(dontbuymic, "TrayIcon", StubTray)
        tray.start()
        self.addCleanup(tray.stop)
        addresses = patch.object(dontbuymic, "local_addresses", return_value=["192.168.1.10"])
        addresses.start()
        self.addCleanup(addresses.stop)
        tether = patch("tethering.find_tethering_adapter", return_value=(None, None))
        tether.start()
        self.addCleanup(tether.stop)

        self.root = tk.Tk()
        self.root.withdraw()
        self.addCleanup(self._dispose, self.root)
        self.app = dontbuymic.App(self.root)
        self.root.update_idletasks()

    @staticmethod
    def _dispose(root):
        try:
            for timer in root.tk.call("after", "info"):
                root.tk.call("after", "cancel", timer)
        except tk.TclError:
            pass
        try:
            root.destroy()
        except tk.TclError:
            pass

    def _drain_events(self):
        drained = []
        while not self.app.events.empty():
            drained.append(self.app.events.get())
        return drained

    # -- VB-CABLE already installed ------------------------------------------

    def test_cable_detected_no_warning_shown(self):
        self.assertFalse(self.app.mode_warning_shown)
        self.assertIsNotNone(self.app.device_position)

    def test_cable_detected_device_name_matches(self):
        name = self.app.output_devices[self.app.device_position][1]["name"]
        self.assertEqual(name, CABLE["name"])

    def test_cable_detected_download_button_not_packed(self):
        manager = self.app.cable_download_button.winfo_manager()
        self.assertEqual(manager, "", "Download button should be hidden")

    # -- VB-CABLE unavailable -------------------------------------------------

    def test_no_cable_shows_warning(self):
        dontbuymic.sd.query_devices.return_value = self.pool_without_cable
        self.app.refresh_devices()
        self.assertTrue(self.app.mode_warning_shown)
        self.assertIn("VB-CABLE", self.app.mode_warning_text.get())

    def test_no_cable_shows_download_button(self):
        dontbuymic.sd.query_devices.return_value = self.pool_without_cable
        self.app.refresh_devices()
        manager = self.app.cable_download_button.winfo_manager()
        self.assertEqual(manager, "pack", "Download button should be visible")

    def test_cable_output_only_shows_download_button(self):
        """When only CABLE Output exists (no Input), download button is hidden
        because has_virtual_cable() returns True for any cable component."""
        dontbuymic.sd.query_devices.return_value = self.pool_cable_output_only
        self.app.refresh_devices()
        self.assertTrue(self.app.mode_warning_shown)
        # has_virtual_cable matches "cable output", so download button is hidden
        manager = self.app.cable_download_button.winfo_manager()
        self.assertEqual(manager, "pack", "Download button should be visible")

    def test_no_cable_keeps_listeners_running(self):
        dontbuymic.sd.query_devices.return_value = self.pool_without_cable
        self.app.refresh_devices()
        with patch.object(dontbuymic.messagebox, "showerror") as error:
            self.app.start()
        try:
            self.assertIsNotNone(self.app.receiver)
            self.assertIsNotNone(self.app.discovery)
            self.assertTrue(self.app.receiving)
            self.assertIsNone(self.app.stream)
            self.assertFalse(error.called)
            guidance = [text for kind, text in self._drain_events()
                        if kind == "status" and "VB-CABLE" in text]
            self.assertTrue(guidance)
        finally:
            self.app.stop()

    # -- VB-CABLE becomes available after startup ----------------------------

    def test_cable_watch_starts_when_missing(self):
        dontbuymic.sd.query_devices.return_value = self.pool_without_cable
        self.app.refresh_devices()
        self.assertTrue(self.app._cable_watch_active)

    def test_cable_watch_stops_when_cable_present(self):
        self.assertFalse(self.app._cable_watch_active)

    def test_cable_watch_tick_detects_new_cable(self):
        dontbuymic.sd.query_devices.return_value = self.pool_without_cable
        self.app.refresh_devices()
        self.assertTrue(self.app._cable_watch_active)
        dontbuymic.sd.query_devices.return_value = self.pool_with_cable
        self.app._cable_watch_tick()
        self.assertFalse(self.app._cable_watch_active)
        self.assertIsNotNone(self.app.device_position)
        name = self.app.output_devices[self.app.device_position][1]["name"]
        self.assertEqual(name, CABLE["name"])

    def test_cable_watch_tick_reschedules_when_still_missing(self):
        dontbuymic.sd.query_devices.return_value = self.pool_without_cable
        self.app.refresh_devices()
        self.app._cable_watch_tick()
        self.assertTrue(self.app._cable_watch_active)
        self.assertIsNotNone(self.app._cable_watch_timer)

    def test_stop_cable_watch_cancels_timer(self):
        dontbuymic.sd.query_devices.return_value = self.pool_without_cable
        self.app.refresh_devices()
        self.assertTrue(self.app._cable_watch_active)
        self.app._stop_cable_watch()
        self.assertFalse(self.app._cable_watch_active)
        self.assertIsNone(self.app._cable_watch_timer)

    def test_start_cable_watch_idempotent(self):
        dontbuymic.sd.query_devices.return_value = self.pool_without_cable
        self.app.refresh_devices()
        first_timer = self.app._cable_watch_timer
        self.app._start_cable_watch()
        self.assertEqual(self.app._cable_watch_timer, first_timer)

    # -- Application shutdown during detection -------------------------------

    def test_close_stops_cable_watch(self):
        dontbuymic.sd.query_devices.return_value = self.pool_without_cable
        self.app.refresh_devices()
        self.assertTrue(self.app._cable_watch_active)
        self.app.close()
        self.assertFalse(self.app._cable_watch_active)
        self.assertIsNone(self.app._cable_watch_timer)

    # -- Manual device refresh ------------------------------------------------

    def test_manual_refresh_updates_device_list(self):
        dontbuymic.sd.query_devices.return_value = self.pool_without_cable
        self.app.refresh_devices()
        self.assertIsNone(self.app.device_position)
        dontbuymic.sd.query_devices.return_value = self.pool_with_cable
        self.app.refresh_devices()
        self.assertIsNotNone(self.app.device_position)
        name = self.app.output_devices[self.app.device_position][1]["name"]
        self.assertEqual(name, CABLE["name"])

    def test_manual_refresh_blocked_during_reception(self):
        """refresh_devices() shows a message and returns when receiver is active."""
        self.app.receiver = MagicMock()
        with patch.object(dontbuymic.messagebox, "showinfo") as info:
            self.app.refresh_devices()
        self.assertTrue(info.called)

    # -- Mode switching preserves behavior ------------------------------------

    def test_switch_to_speaker_mode_stops_cable_watch(self):
        dontbuymic.sd.query_devices.return_value = self.pool_without_cable
        self.app.refresh_devices()
        self.assertTrue(self.app._cable_watch_active)
        self.app.set_mode(dontbuymic.settings.MODE_SPEAKER)
        self.assertFalse(self.app._cable_watch_active)

    def test_switch_back_to_pc_mic_restarts_cable_watch(self):
        dontbuymic.sd.query_devices.return_value = self.pool_without_cable
        self.app.refresh_devices()
        self.app.set_mode(dontbuymic.settings.MODE_SPEAKER)
        self.assertFalse(self.app._cable_watch_active)
        self.app.set_mode(dontbuymic.settings.MODE_PC_MIC)
        self.assertTrue(self.app._cable_watch_active)

    # -- Network connection preservation during audio recovery ---------------

    def test_live_receiver_opens_new_cable_without_restarting(self):
        dontbuymic.sd.query_devices.return_value = self.pool_without_cable
        self.app.refresh_devices()
        self.addCleanup(self.app.stop)
        self.app.start()
        receiver = self.app.receiver
        self.assertIsNotNone(receiver)
        self.assertIsNone(self.app.stream)
        dontbuymic.sd.query_devices.return_value = self.pool_with_cable
        self.app._cable_watch_tick()
        self.assertIs(self.app.receiver, receiver)
        self.assertIsNotNone(self.app.stream)
        self.assertTrue(self.app.audio_output_ok)
        self.assertFalse(self.app._cable_watch_active)

    def test_cable_recovery_does_not_touch_network(self):
        """The cable watch tick never modifies receiver or discovery."""
        # Set up state manually to avoid refresh_devices' receiver guard.
        self.app.receiver = MagicMock()
        self.app.discovery = MagicMock()
        self.app.receiving = True
        receiver = self.app.receiver
        discovery = self.app.discovery

        # Manually populate device list (no cable) and start the watch.
        dontbuymic.sd.query_devices.return_value = self.pool_without_cable
        self.app.output_devices = device_select.output_devices(
            dontbuymic.sd.query_devices())
        self.app._start_cable_watch()
        self.assertTrue(self.app._cable_watch_active)

        # Simulate cable appearing and run one tick.
        dontbuymic.sd.query_devices.return_value = self.pool_with_cable
        self.app._cable_watch_tick()

        self.assertFalse(self.app._cable_watch_active)
        self.assertIs(self.app.receiver, receiver)
        self.assertIs(self.app.discovery, discovery)
        self.assertTrue(self.app.receiving)

