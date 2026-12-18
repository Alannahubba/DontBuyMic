"""Focused tests for the two output modes in the real App window.

sounddevice, the tray icon and the network probes are replaced with stubs, so
these tests exercise the app's own selection and persistence code paths without
a sound card, a phone or a tray icon.  The window is withdrawn, so nothing
appears on screen.
"""
import os
import sys
import tempfile
import tkinter as tk
import unittest
from pathlib import Path
from unittest.mock import patch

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


class FakeStream:
    """RawOutputStream stand-in that records how it was opened and closed."""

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


class ModeTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        patcher = patch.dict(os.environ, {"LOCALAPPDATA": self.tmp.name})
        patcher.start()
        self.addCleanup(patcher.stop)

        self.pool = [MIC, SPEAKERS, CABLE, HEADPHONES]
        for name in ("_terminate", "_initialize", "query_devices", "query_hostapis"):
            stub = patch.object(getattr(dontbuymic, "sd"), name)
            stub.start()
            self.addCleanup(stub.stop)
        dontbuymic.sd.query_devices.return_value = self.pool
        dontbuymic.sd.query_hostapis.return_value = APIS
        # No test in this module may open a real PortAudio stream.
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
        # App.close() destroys the window itself, so the cleanup must tolerate
        # an already-destroyed interpreter.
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

    def saved(self):
        return settings.load()

    def _drain_events(self):
        """Pop every pending (kind, text) event the app queued."""
        drained = []
        while not self.app.events.empty():
            drained.append(self.app.events.get())
        return drained

    def restart(self):
        """Close this app's window and build a fresh App on a fresh root,
        which is what a real restart does."""
        self.app.close()
        root = tk.Tk()
        root.withdraw()
        self.addCleanup(self._dispose, root)
        restarted = dontbuymic.App(root)
        root.update_idletasks()
        self.addCleanup(restarted.close)
        return restarted

    # ── PC microphone mode ───────────────────────────────────────────────────

    def test_default_mode_is_pc_mic(self):
        self.assertEqual(self.app.mode, settings.MODE_PC_MIC)
        self.assertEqual(self.saved()["mode"], settings.MODE_PC_MIC)

    def test_pc_mic_mode_picks_the_cable(self):
        self.assertTrue(device_select.is_cable_input(self.app.output_devices[self.app.device_position][1]))
        self.assertEqual(self.app.device_name.get(), CABLE["name"])

    def test_pc_mic_mode_never_selects_a_speaker(self):
        """With no cable in the list nothing is selected, and the guidance shows."""
        dontbuymic.sd.query_devices.return_value = [MIC, SPEAKERS, HEADPHONES]
        self.app.refresh_devices()
        self.assertIsNone(self.app.device_position)
        self.assertEqual(self.app.device_name.get(), "없음")
        self.assertIn("VB-CABLE", self.app.mode_warning_text.get())
        self.assertTrue(self.app.mode_warning_shown)

    def test_start_without_a_cable_keeps_listeners_and_reports_guidance(self):
        """No cable in PC mic mode: TCP/UDP listeners still start, no audio stream."""
        dontbuymic.sd.query_devices.return_value = [MIC, SPEAKERS, HEADPHONES]
        self.app.refresh_devices()
        with patch.object(dontbuymic.messagebox, "showerror") as error:
            self.app.start()
        try:
            # Network listeners stay active even though audio could not start.
            self.assertIsNotNone(self.app.receiver)
            self.assertIsNotNone(self.app.discovery)
            self.assertTrue(self.app.receiving)
            # No audio stream was opened, and no error dialog was raised.
            self.assertIsNone(self.app.stream)
            self.assertFalse(error.called)
            # The cable guidance is delivered through the event queue.
            guidance = [text for kind, text in self._drain_events()
                        if kind == "status" and "VB-CABLE" in text]
            self.assertTrue(guidance)
        finally:
            self.app.stop()

    def test_manual_pick_of_a_speaker_is_rejected_in_pc_mic_mode(self):
        speaker_position = next(p for p, (_, d) in enumerate(self.app.output_devices)
                                if d["name"] == SPEAKERS["name"])
        self.app.devices.current(speaker_position)
        self.app._device_chosen()
        self.assertTrue(device_select.is_cable_input(
            self.app.output_devices[self.app.device_position][1]))
        self.assertEqual(self.saved()["device_name"], CABLE["name"])

    # ── Speaker mode ─────────────────────────────────────────────────────────

    def test_speaker_mode_selects_a_real_output(self):
        self.app.set_mode(settings.MODE_SPEAKER)
        chosen = self.app.output_devices[self.app.device_position][1]
        self.assertEqual(chosen["name"], SPEAKERS["name"])
        self.assertTrue(self.app.speaker_warning_shown)
        self.assertIn("하울링", self.app.speaker_warning_text.get())

    def test_speaker_mode_can_pick_headphones(self):
        self.app.set_mode(settings.MODE_SPEAKER)
        wanted = next(p for p, (_, d) in enumerate(self.app.output_devices)
                      if d["name"] == HEADPHONES["name"])
        self.app.devices.current(wanted)
        self.app._device_chosen()
        self.assertEqual(self.app.device_full_name, HEADPHONES["name"])
        self.assertEqual(self.app.device_name.get(),
                         dontbuymic.truncate_device_name(HEADPHONES["name"]))
        self.assertEqual(self.saved()["device_name"], HEADPHONES["name"])

    def test_feedback_warning_is_hidden_in_pc_mic_mode(self):
        self.app.set_mode(settings.MODE_SPEAKER)
        self.assertTrue(self.app.speaker_warning_shown)
        self.app.set_mode(settings.MODE_PC_MIC)
        self.assertFalse(self.app.speaker_warning_shown)

    def test_switching_mode_keeps_the_listeners_and_restarts_only_the_stream(self):
        """A mode change must not tear the transport down, and the stream of the
        device that is being left must not stay open."""
        self.app.start()
        self.addCleanup(self.app.stop)
        receiver, discovery = self.app.receiver, self.app.discovery
        old_stream = self.app.stream
        self.assertIsNotNone(old_stream)

        self.app.set_mode(settings.MODE_SPEAKER)

        self.assertIs(self.app.receiver, receiver)
        self.assertIs(self.app.discovery, discovery)
        self.assertTrue(self.app.receiving)
        self.assertIsNotNone(self.app.receiver)
        self.assertTrue(old_stream.stopped and old_stream.closed)
        self.assertIsNotNone(self.app.stream)
        self.assertIsNot(self.app.stream, old_stream)
        self.assertEqual(self.app.output_devices[self.app.device_position][1]["name"],
                         SPEAKERS["name"])

    # ── Persistence across a restart ─────────────────────────────────────────

    def test_mode_and_device_survive_a_restart(self):
        self.app.set_mode(settings.MODE_SPEAKER)
        wanted = next(p for p, (_, d) in enumerate(self.app.output_devices)
                      if d["name"] == HEADPHONES["name"])
        self.app.devices.current(wanted)
        self.app._device_chosen()

        restarted = self.restart()
        self.assertEqual(restarted.mode, settings.MODE_SPEAKER)
        self.assertEqual(restarted.device_full_name, HEADPHONES["name"])
        self.assertEqual(restarted.device_name.get(),
                         dontbuymic.truncate_device_name(HEADPHONES["name"]))
        self.assertEqual(restarted.devices.current(), wanted)
        self.assertEqual(restarted.mode_toggle.get(), settings.MODE_SPEAKER)

    def test_pc_mic_mode_restarts_on_the_cable(self):
        restarted = self.restart()
        self.assertTrue(device_select.is_cable_input(
            restarted.output_devices[restarted.device_position][1]))

    def test_remembered_device_that_is_gone_falls_back_without_crashing(self):
        self.app.set_mode(settings.MODE_SPEAKER)
        self.app.saved_device_name = "Headphones (removed)"
        self.app._save_settings()

        restarted = self.restart()
        self.assertEqual(restarted.mode, settings.MODE_SPEAKER)
        self.assertIsNotNone(restarted.device_position)
        self.assertEqual(restarted.device_name.get(), SPEAKERS["name"])

    # ── Advanced settings ────────────────────────────────────────────────────

    def test_advanced_settings_start_collapsed(self):
        self.assertFalse(self.app.advanced_open)
        self.app.toggle_advanced()
        self.assertTrue(self.app.advanced_open)
        self.assertEqual(self.app.advanced_toggle.cget("text"), "고급 설정 숨기기")
        self.app.toggle_advanced()
        self.assertFalse(self.app.advanced_open)

    def test_manual_connection_details_live_inside_advanced_settings(self):
        self.assertEqual(self.app.manual.winfo_manager(), "pack")
        self.app.toggle_advanced()
        self.app.show_tab("manual")
        self.assertTrue(self.app.manual.winfo_manager() == "pack")
        self.assertEqual(str(self.app.advanced.winfo_toplevel()), str(self.app.settings_dialog))
        self.assertEqual(str(self.app.settings_notebook.select()), str(self.app.settings_tabs["manual"]))

    # ── Preserved controls ───────────────────────────────────────────────────

    def test_volume_and_level_controls_are_untouched(self):
        self.assertEqual(self.app.volume_scale.cget("from"), 0)
        self.assertEqual(self.app.volume_scale.cget("to"), 200)
        self.app.volume.set(150)
        self.root.update_idletasks()
        self.assertEqual(self.app.gain, 1.5)
        self.assertEqual(self.app.volume_value.get(), "150%")
        self.assertTrue(self.app.meter.winfo_manager() == "pack")
        self.assertTrue(self.app.meter.winfo_exists())
        self.assertEqual(self.app.level_value.get(), "—")

    def test_usb_and_tethering_buttons_are_still_there(self):
        for name in ("usb_button", "tether_button"):
            self.assertTrue(getattr(self.app, name).winfo_exists(), name)
            self.assertTrue(getattr(self.app, name).winfo_manager() == "pack", name)
        # The tethering detail line is lazy by design (UI_REDESIGN.md: hide
        # inactive USB detail): the widget always exists but is only packed
        # while a tethering address is actually live.
        self.assertTrue(self.app.tether_status.winfo_exists())
        self.assertNotEqual(self.app.tether_status.winfo_manager(), "pack")
        self.app.events.put(("tether_status", "USB 테더링: 192.168.131.1 (휴대폰에 이 주소 입력)"))
        self.app.tick()
        self.assertEqual(self.app.tether_status.winfo_manager(), "pack")
        self.app.events.put(("tether_status", "USB 테더링: 어댑터 미감지 (모바일 테더링을 켜면 주소를 표시합니다)"))
        self.app.tick()
        self.assertNotEqual(self.app.tether_status.winfo_manager(), "pack")


if __name__ == "__main__":
    unittest.main()
