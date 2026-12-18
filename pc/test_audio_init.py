"""Regression tests for audio-device and audio-stream initialization failures.

These exercise the real App window with sounddevice, the tray icon and the
network probes stubbed, so no sound card, phone or tray icon is required.  The
window is withdrawn, so nothing appears on screen.

Covered behaviours (the recent network/audio-initialisation change):
  * TCP and UDP listeners start independently of audio and stay active after
    an audio failure.
  * A failed audio stream is cleaned up and never left half-open.
  * Missing audio devices (empty pool) do not stop the listeners.
  * Audio buffering stays bounded.
  * Shutdown releases sockets, the stream and the helper threads.
"""
import os
import socket
import sys
import tempfile
import time
import tkinter as tk
import unittest
from unittest.mock import patch

import settings

if sys.platform != "win32":
    raise SystemExit("these tests need Windows")

import dontbuymic
from connect import DISCOVERY_PORT, QUERY
from core import PACKET_BYTES


def device(name, outputs=2, inputs=0, hostapi=0):
    return {"name": name, "max_output_channels": outputs,
            "max_input_channels": inputs, "hostapi": hostapi}


CABLE = device("CABLE Input (VB-Audio Virtual Cable)")
SPEAKERS = device("Speakers (Realtek(R) Audio)")
MIC = device("Microphone (Blue Yeti)", outputs=0, inputs=1)
APIS = [{"name": "Windows DirectSound"}]


class StubTray:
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
    """A RawOutputStream stand-in that can fail on construction or on start()."""

    def __init__(self, fail_on_start=False):
        self.started = False
        self.stopped = False
        self.closed = False
        self._fail_on_start = fail_on_start

    def start(self):
        if self._fail_on_start:
            raise RuntimeError("PortAudio could not open the output stream")
        self.started = True

    def stop(self):
        self.stopped = True

    def close(self):
        self.closed = True


class AudioFailureTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        patcher = patch.dict(os.environ, {"LOCALAPPDATA": self.tmp.name})
        patcher.start()
        self.addCleanup(patcher.stop)

        self.pool = [MIC, SPEAKERS, CABLE]
        for name in ("_terminate", "_initialize", "query_devices", "query_hostapis"):
            stub = patch.object(getattr(dontbuymic, "sd"), name)
            stub.start()
            self.addCleanup(stub.stop)
        dontbuymic.sd.query_devices.return_value = self.pool
        dontbuymic.sd.query_hostapis.return_value = APIS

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

    def drain(self):
        out = []
        while not self.app.events.empty():
            out.append(self.app.events.get())
        return out

    def wait_for(self, condition, timeout=2.0):
        deadline = time.monotonic() + timeout
        while not condition() and time.monotonic() < deadline:
            time.sleep(0.01)
        self.assertTrue(condition())

    # ── Audio stream initialization failure ──────────────────────────────────

    def test_stream_start_failure_keeps_listeners_and_clears_stream(self):
        """RawOutputStream.start() raising must not tear down the network."""
        fake = FakeStream(fail_on_start=True)
        with patch.object(dontbuymic.sd, "RawOutputStream", return_value=fake):
            self.app.start()
        try:
            self.assertIsNotNone(self.app.receiver)
            self.assertIsNotNone(self.app.discovery)
            self.assertTrue(self.app.receiving)
            # The half-open stream is dropped, never kept on the app.
            self.assertIsNone(self.app.stream)
            self.assertFalse(fake.started)
            # A status event reports the failure (not a blocking dialog).
            statuses = [t for k, t in self.drain() if k == "status"]
            self.assertTrue(any("오디오 출력 시작 실패" in s for s in statuses))
        finally:
            self.app.stop()

    def test_tcp_listener_accepts_after_audio_failure(self):
        """TCP receiver stays reachable even when the audio stream failed."""
        fake = FakeStream(fail_on_start=True)
        with patch.object(dontbuymic.sd, "RawOutputStream", return_value=fake):
            self.app.start()
        try:
            self.assertIsNotNone(self.app.receiver)
            port = self.app.receiver.port
            with socket.create_connection(("127.0.0.1", port), timeout=2) as client:
                client.sendall(b"SM01" + self.app.token.get().encode("ascii"))
                reply = client.recv(2)
                self.assertEqual(reply, b"OK")
        finally:
            self.app.stop()

    def test_udp_discovery_responds_after_audio_failure(self):
        """UDP discovery stays live even when the audio stream failed."""
        fake = FakeStream(fail_on_start=True)
        with patch.object(dontbuymic.sd, "RawOutputStream", return_value=fake):
            self.app.start()
        try:
            self.assertIsNotNone(self.app.discovery)
            probe = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
            probe.settimeout(2)
            try:
                probe.sendto(QUERY + b"0" * 32, ("127.0.0.1", self.app.discovery.port))
                data, _ = probe.recvfrom(512)
                self.assertIn(b"DontBuyMic", data)
            finally:
                probe.close()
        finally:
            self.app.stop()

    def test_stream_constructor_failure_is_cleaned_up(self):
        """If RawOutputStream itself raises, no stream object is retained."""
        def boom(*a, **k):
            raise RuntimeError("device is gone")
        with patch.object(dontbuymic.sd, "RawOutputStream", side_effect=boom):
            self.app.start()
        try:
            self.assertIsNone(self.app.stream)
            self.assertIsNotNone(self.app.receiver)
            self.assertTrue(self.app.receiving)
        finally:
            self.app.stop()

    # ── Which device the stream is opened on ─────────────────────────────────

    def test_stream_opens_on_the_selected_device(self):
        """The device= passed to sounddevice must be the raw PortAudio index.

        The combobox offset is a position in the filtered output list.  Using it
        as a PortAudio index opens the stream on a different device than the one
        that was selected, so the microphone never reaches the cable.
        """
        captured = {}

        def open_stream(**kwargs):
            captured.update(kwargs)
            return FakeStream()

        with patch.object(dontbuymic.sd, "RawOutputStream", side_effect=open_stream):
            self.app.start()
        try:
            # Raw order is [MIC, SPEAKERS, CABLE]; only SPEAKERS and CABLE can
            # play, so the cable sits at combobox position 1 but PortAudio
            # numbers it 2.
            self.assertEqual(self.app.device_position, 1)
            self.assertEqual(self.app.output_devices[1][1]["name"], CABLE["name"])
            self.assertEqual(captured["device"], 2)
            self.assertEqual(captured["channels"], 2)
            self.assertEqual(captured["samplerate"], 48000)
            self.assertEqual(captured["blocksize"], 960)
            self.assertEqual(captured["dtype"], "int16")
        finally:
            self.app.stop()

    def test_speaker_mode_stream_opens_on_the_selected_speaker(self):
        captured = {}

        def open_stream(**kwargs):
            captured.update(kwargs)
            return FakeStream()

        self.app.set_mode(settings.MODE_SPEAKER)
        with patch.object(dontbuymic.sd, "RawOutputStream", side_effect=open_stream):
            self.app.start()
        try:
            self.assertEqual(self.app.output_devices[self.app.device_position][1]["name"],
                             SPEAKERS["name"])
            self.assertEqual(captured["device"], 1)
        finally:
            self.app.stop()

    # ── Missing audio devices ────────────────────────────────────────────────

    def test_empty_device_pool_keeps_listeners(self):
        """No output devices at all: listeners still start, no stream opened."""
        dontbuymic.sd.query_devices.return_value = [MIC]
        self.app.refresh_devices()
        self.assertIsNone(self.app.device_position)
        self.app.start()
        try:
            self.assertIsNotNone(self.app.receiver)
            self.assertIsNotNone(self.app.discovery)
            self.assertTrue(self.app.receiving)
            self.assertIsNone(self.app.stream)
        finally:
            self.app.stop()

    def test_refresh_devices_survives_initialize_failure(self):
        """A PortAudio re-init failure is reported, not raised out of the UI."""
        dontbuymic.sd._initialize.side_effect = RuntimeError("driver gone")
        self.app.refresh_devices()
        self.assertIn("오디오 장치 오류", self.app.status.get())

    # ── Bounded buffering ────────────────────────────────────────────────────

    def test_audio_buffer_is_bounded(self):
        for i in range(100):
            self.app.buffer.put(bytes([i]) * PACKET_BYTES)
        self.assertLessEqual(len(self.app.buffer.data), 6)

    # ── Clean shutdown ───────────────────────────────────────────────────────

    def test_close_releases_everything_after_audio_failure(self):
        fake = FakeStream(fail_on_start=True)
        with patch.object(dontbuymic.sd, "RawOutputStream", return_value=fake):
            self.app.start()
        self.assertTrue(self.app.receiving)
        self.app.close()
        self.assertTrue(self.app._closed)
        self.assertIsNone(self.app.receiver)
        self.assertIsNone(self.app.discovery)
        self.assertIsNone(self.app.stream)
        self.assertFalse(self.app.receiving)
        self.assertEqual(len(self.app.buffer.data), 0)


if __name__ == "__main__":
    unittest.main()
