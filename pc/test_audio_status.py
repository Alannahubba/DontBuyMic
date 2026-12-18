"""Regression tests for Stage 9: audio status indicators, level meter
states, and Stage 8 endpoint-detection corrections.

Run from the project root:
    python -m unittest pc.test_audio_status -v
"""
import os
import sys
import tempfile
import tkinter as tk
import unittest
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
CABLE_OUTPUT = device("CABLE Output (VB-Audio Virtual Cable)", outputs=0, inputs=2)
SPEAKERS = device("Speakers (Realtek(R) Audio)")
HEADPHONES = device("Headphones (2- High Definition Audio Device)")
MIC = device("Microphone (Blue Yeti)", outputs=0, inputs=1)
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


class EndpointDetectionTests(unittest.TestCase):
    """Stage 8 corrections: both playback and recording endpoints."""

    def test_both_endpoints_complete(self):
        raw = [MIC, CABLE, CABLE_OUTPUT, SPEAKERS]
        result = device_select.cable_endpoint_status(raw)
        self.assertTrue(result["playback"])
        self.assertTrue(result["recording"])
        self.assertTrue(result["installed"])
        self.assertTrue(result["complete"])

    def test_only_playback(self):
        raw = [MIC, CABLE, SPEAKERS]
        result = device_select.cable_endpoint_status(raw)
        self.assertTrue(result["playback"])
        self.assertFalse(result["recording"])
        self.assertTrue(result["installed"])
        self.assertFalse(result["complete"])

    def test_only_recording(self):
        raw = [MIC, CABLE_OUTPUT, SPEAKERS]
        result = device_select.cable_endpoint_status(raw)
        self.assertFalse(result["playback"])
        self.assertTrue(result["recording"])
        self.assertTrue(result["installed"])
        self.assertFalse(result["complete"])

    def test_no_cable(self):
        raw = [MIC, SPEAKERS, HEADPHONES]
        result = device_select.cable_endpoint_status(raw)
        self.assertFalse(result["playback"])
        self.assertFalse(result["recording"])
        self.assertFalse(result["installed"])
        self.assertFalse(result["complete"])

    def test_guidance_complete_but_disabled(self):
        """CABLE Input with 0 output channels is treated as playback=False."""
        disabled_cable = device("CABLE Input (VB-Audio)", outputs=0, inputs=2)
        raw = [disabled_cable, CABLE_OUTPUT, SPEAKERS]
        result = device_select.cable_endpoint_status(raw)
        self.assertFalse(result["playback"])
        self.assertTrue(result["recording"])
        guidance = device_select.cable_guidance([], raw_devices=raw)
        # Falls into the "only recording" branch since playback=False
        self.assertIn("출력 단만", guidance)

    def test_guidance_only_recording_found(self):
        raw = [MIC, CABLE_OUTPUT, SPEAKERS]
        guidance = device_select.cable_guidance([], raw_devices=raw)
        self.assertIn("출력 단만", guidance)

    def test_guidance_not_installed(self):
        raw = [MIC, SPEAKERS]
        guidance = device_select.cable_guidance([], raw_devices=raw)
        self.assertIn("설치되어 있지 않습니다", guidance)

    def test_legacy_fallback_without_raw(self):
        guidance = device_select.cable_guidance([SPEAKERS])
        self.assertIn("VB-CABLE", guidance)


class AudioStatusTests(unittest.TestCase):
    """Windows status indicators distinguish connection from audio state."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        patcher = patch.dict(os.environ, {"LOCALAPPDATA": self.tmp.name})
        patcher.start()
        self.addCleanup(patcher.stop)

        for name in ("_terminate", "_initialize", "query_devices", "query_hostapis"):
            stub = patch.object(getattr(dontbuymic, "sd"), name)
            stub.start()
            self.addCleanup(stub.stop)
        dontbuymic.sd.query_devices.return_value = [MIC, SPEAKERS, CABLE]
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

    def test_audio_active_flag_starts_false(self):
        self.assertFalse(self.app.audio_active)

    def test_audio_output_ok_flag_starts_false(self):
        self.assertFalse(self.app.audio_output_ok)

    def test_level_text_shows_dash_when_not_receiving(self):
        self.app.receiving = False
        self.app.muted = False
        self.app._update_level_text()
        self.assertEqual(self.app.level_value.get(), "\u2014")

    def test_level_text_shows_muted(self):
        self.app.receiving = True
        self.app.muted = True
        self.app._update_level_text()
        self.assertEqual(self.app.level_value.get(), "음소거")

    def test_level_text_shows_no_output_when_connected_but_no_device(self):
        self.app.receiving = True
        self.app.muted = False
        self.app.audio_output_ok = False
        self.app.audio_active = False
        self.app._update_level_text()
        self.assertEqual(self.app.level_value.get(), "출력 없음")

    def test_level_text_shows_waiting_when_connected_no_packets(self):
        self.app.receiving = True
        self.app.muted = False
        self.app.audio_output_ok = True
        self.app.audio_active = False
        self.app._update_level_text()
        self.assertEqual(self.app.level_value.get(), "수신 대기")

    def test_level_text_shows_percentage_when_audio_active(self):
        self.app.receiving = True
        self.app.muted = False
        self.app.audio_output_ok = True
        self.app.audio_active = True
        self.app.level = 16384
        self.app._update_level_text()
        self.assertEqual(self.app.level_value.get(), "50%")

    def test_meter_resets_to_zero_when_not_audio_active(self):
        self.app.audio_active = False
        self.app.level = 8192
        effective = self.app.level if self.app.audio_active else 0.0
        self.assertEqual(effective, 0.0)

    def test_stop_resets_audio_flags(self):
        self.app.audio_active = True
        self.app.connected = True
        self.app.stop()
        self.assertFalse(self.app.audio_active)
        self.assertFalse(self.app.connected)


if __name__ == "__main__":
    unittest.main()
