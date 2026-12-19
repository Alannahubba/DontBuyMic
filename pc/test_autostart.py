"""Regression tests for automatic receiver startup on launch.

Behaviours under test:

  * TCP and UDP listeners come up by themselves when the application starts,
    in both output modes, without pressing '수신 시작'.
  * An audio failure does not take the listeners down.
  * A second start request never builds a second Receiver.
  * Manual stop and manual start keep working after the automatic start.
  * The PortAudio device index fix still applies to the auto-started stream.
  * Wi-Fi discovery, USB/ADB and the connection code are untouched by the
    auto-start path.

sounddevice, the tray icon and the network probes are stubbed, so no sound
card, phone or tray icon is needed.  The window is withdrawn.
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
from connect import QUERY
from core import Receiver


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


def pump(root, seconds=0.6):
    """Run the Tk event loop long enough for the auto-start timer to fire."""
    deadline = time.monotonic() + seconds
    while time.monotonic() < deadline:
        root.update()
        time.sleep(0.01)


class AutoStartTests(unittest.TestCase):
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
        # No modal dialog may appear while the window is starting up.
        errors = patch.object(dontbuymic.messagebox, "showerror")
        errors.start()
        self.addCleanup(errors.stop)
        self.showerror = dontbuymic.messagebox.showerror

        # The audio stream is stubbed by default; individual tests override it.
        streams = patch.object(dontbuymic.sd, "RawOutputStream", return_value=FakeStream())
        streams.start()
        self.addCleanup(streams.stop)

    def make_app(self):
        """Build the real App and let the launch auto-start run on its own."""
        root = tk.Tk()
        root.withdraw()
        self.addCleanup(self._dispose, root)
        app = dontbuymic.App(root)
        self.addCleanup(app.close)
        return root, app

    @staticmethod
    def _dispose(root):
        """Cancel the pending tick/auto-start timers before destroying the window,
        so the interpreter does not report scripts that never got to run."""
        try:
            for timer in root.tk.call("after", "info"):
                root.tk.call("after", "cancel", timer)
        except tk.TclError:
            pass
        try:
            root.destroy()
        except tk.TclError:
            pass

    def drain(self, app):
        out = []
        while not app.events.empty():
            out.append(app.events.get())
        return out

    def wait_for(self, condition, timeout=2.0):
        deadline = time.monotonic() + timeout
        while not condition() and time.monotonic() < deadline:
            time.sleep(0.01)
        self.assertTrue(condition())

    def start_enabled(self, app):
        """ModernButton is a canvas, so its state lives in _enabled."""
        return app.start_button._enabled

    # ── Listeners start by themselves ────────────────────────────────────────

    def test_listeners_start_on_launch_in_pc_mic_mode(self):
        root, app = self.make_app()
        self.assertEqual(app.mode, settings.MODE_PC_MIC)
        self.assertIsNone(app.receiver)
        pump(root)
        self.assertIsNotNone(app.receiver)
        self.assertIsNotNone(app.discovery)
        self.assertTrue(app.receiving)
        self.assertFalse(app.starting)
        # The cable was available, so the audio stream came up too.
        self.assertIsNotNone(app.stream)
        self.assertFalse(self.start_enabled(app))
        self.assertEqual(str(app.devices.cget("state")), "disabled")

    def test_listeners_start_on_launch_in_speaker_mode(self):
        """The saved mode no longer decides whether the ports are opened."""
        settings.save(settings.MODE_SPEAKER, SPEAKERS["name"])
        root, app = self.make_app()
        self.assertEqual(app.mode, settings.MODE_SPEAKER)
        pump(root)
        self.assertIsNotNone(app.receiver)
        self.assertIsNotNone(app.discovery)
        self.assertTrue(app.receiving)
        self.assertEqual(app.output_devices[app.device_position][1]["name"], SPEAKERS["name"])
        self.assertIsNotNone(app.stream)

    def test_tcp_accepts_without_any_button_press(self):
        root, app = self.make_app()
        pump(root)
        self.assertIsNotNone(app.receiver)
        with socket.create_connection(("127.0.0.1", app.receiver.port), timeout=2) as client:
            client.sendall(b"SM01" + app.token.get().encode("ascii"))
            self.assertEqual(client.recv(2), b"OK")
            self.wait_for(lambda: app.receiver.client is not None)

    def test_udp_discovery_answers_without_any_button_press(self):
        root, app = self.make_app()
        pump(root)
        self.assertIsNotNone(app.discovery)
        probe = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        probe.settimeout(2)
        try:
            probe.sendto(QUERY + b"0" * 32, ("127.0.0.1", app.discovery.port))
            data, _ = probe.recvfrom(512)
            self.assertIn(b"DontBuyMic", data)
            self.assertIn(app.token.get().encode("ascii"), data)
        finally:
            probe.close()

    def test_auto_start_survives_audio_failure(self):
        """Audio cannot open: the listeners stay up and the failure is reported."""
        root, app = self.make_app()
        dontbuymic.sd.RawOutputStream.side_effect = RuntimeError("device is gone")
        app.auto_start()
        self.assertIsNotNone(app.receiver)
        self.assertIsNotNone(app.discovery)
        self.assertTrue(app.receiving)
        self.assertIsNone(app.stream)
        statuses = [text for kind, text in self.drain(app) if kind == "status"]
        self.assertTrue(any("오디오 출력 시작 실패" in text for text in statuses))
        # No modal dialog during startup, and the manual controls stay usable.
        self.assertFalse(self.showerror.called)
        self.assertFalse(self.start_enabled(app))
        self.assertTrue(app.stop_button._enabled)

    def test_auto_start_survives_a_stream_that_fails_to_start(self):
        root, app = self.make_app()
        dontbuymic.sd.RawOutputStream.return_value = FakeStream(fail_on_start=True)
        app.auto_start()
        self.assertIsNotNone(app.receiver)
        self.assertTrue(app.receiving)
        self.assertIsNone(app.stream)

    def test_auto_start_without_an_output_device(self):
        """No usable output at all: the ports are opened anyway."""
        dontbuymic.sd.query_devices.return_value = [MIC]
        root, app = self.make_app()
        pump(root)
        self.assertIsNone(app.device_position)
        self.assertIsNotNone(app.receiver)
        self.assertIsNotNone(app.discovery)
        self.assertTrue(app.receiving)
        self.assertIsNone(app.stream)

    # ── No duplicate receivers ───────────────────────────────────────────────

    def test_manual_start_after_auto_start_is_a_no_op(self):
        root, app = self.make_app()
        pump(root)
        first = app.receiver
        first_port = first.port
        app.start()
        app.auto_start()
        self.assertIs(app.receiver, first)
        self.assertEqual(app.receiver.port, first_port)

    def test_start_is_blocked_while_a_start_is_in_progress(self):
        """The guard covers the window where the Receiver exists but has not
        finished binding its sockets yet."""
        root, app = self.make_app()
        real_start = Receiver.start
        bound = []

        def reentrant_start(self, *args, **kwargs):
            """While this Receiver is still binding, two more start requests
            arrive - the situation an auto-start and a button press can create."""
            bound.append(self)
            app.start()
            app.auto_start()
            return real_start(self, *args, **kwargs)

        with patch.object(Receiver, "start", reentrant_start):
            app.start()
        # Only the first Receiver was ever built or bound.
        self.assertEqual(len(bound), 1)
        self.assertIs(app.receiver, bound[0])
        self.assertFalse(app.starting)
        self.assertIsNotNone(app.receiver.listener)
        app.stop()

    def test_start_guard_blocks_while_starting_is_marked(self):
        """A start in progress blocks both entry points."""
        root, app = self.make_app()
        app.starting = True
        app.start()
        app.auto_start()
        self.assertIsNone(app.receiver)
        self.assertIsNone(app.discovery)
        self.assertFalse(app.receiving)
        app.starting = False

    def test_discovery_port_in_use_does_not_stop_the_receiver(self):
        """A busy Wi-Fi search port is reported, but TCP keeps listening."""
        blocker = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        blocker.bind(("127.0.0.1", 0))
        from functools import partial
        from connect import DiscoveryServer
        server = partial(DiscoveryServer, host="127.0.0.1", port=blocker.getsockname()[1])
        factory = patch.object(dontbuymic, "DiscoveryServer", server)
        factory.start()
        self.addCleanup(factory.stop)
        try:
            root, app = self.make_app()
            pump(root)
            self.assertIsNotNone(app.receiver)
            self.assertIsNone(app.discovery)
            self.assertTrue(app.receiving)
            self.assertIn("자동 검색 포트가 사용 중", app.status.get())
            with socket.create_connection(("127.0.0.1", app.receiver.port), timeout=2) as client:
                client.sendall(b"SM01" + app.token.get().encode("ascii"))
                self.assertEqual(client.recv(2), b"OK")
        finally:
            blocker.close()
            app.stop()

    def test_auto_start_reports_a_socket_failure_without_a_dialog(self):
        """If the TCP port cannot be bound at startup, the app stays usable."""
        root, app = self.make_app()
        with patch.object(Receiver, "start", side_effect=OSError(10048, "port in use")):
            app.auto_start()
        self.assertIsNone(app.receiver)
        self.assertIsNone(app.discovery)
        self.assertFalse(app.receiving)
        self.assertFalse(app.starting)
        self.assertFalse(self.showerror.called)
        self.assertIn("TCP 수신기 시작 실패", app.status.get())
        # The manual start button is left available so the user can retry.
        self.assertTrue(self.start_enabled(app))

    def test_manual_start_after_a_failed_auto_start_shows_a_dialog(self):
        """The manual path keeps its error dialog; only startup stays silent."""
        root, app = self.make_app()
        with patch.object(Receiver, "start", side_effect=OSError(10048, "port in use")):
            app.start()
        self.assertTrue(self.showerror.called)
        self.assertIsNone(app.receiver)
        self.assertTrue(self.start_enabled(app))

    def test_auto_start_does_not_run_after_close(self):
        root, app = self.make_app()
        pump(root)
        app.close()
        app.auto_start()
        app.start()
        self.assertIsNone(app.receiver)
        self.assertFalse(app.receiving)

    # ── Manual controls still work ───────────────────────────────────────────

    def test_manual_stop_then_restart_after_auto_start(self):
        root, app = self.make_app()
        pump(root)
        first_port = app.receiver.port
        app.stop()
        self.assertIsNone(app.receiver)
        self.assertIsNone(app.discovery)
        self.assertFalse(app.receiving)
        self.assertTrue(self.start_enabled(app))
        self.assertEqual(app.status.get(), "수신 중지됨")

        app.start()
        self.assertIsNotNone(app.receiver)
        self.assertIsNotNone(app.discovery)
        self.assertTrue(app.receiving)
        self.assertFalse(self.start_enabled(app))
        with socket.create_connection(("127.0.0.1", app.receiver.port), timeout=2) as client:
            client.sendall(b"SM01" + app.token.get().encode("ascii"))
            self.assertEqual(client.recv(2), b"OK")
        self.assertEqual(app.receiver.port, first_port)
        app.stop()

    def test_start_button_restarts_after_auto_start(self):
        """The transport control itself, not just the method."""
        root, app = self.make_app()
        pump(root)
        app.stop_button.invoke()
        self.assertIsNone(app.receiver)
        app.start_button.invoke()
        try:
            self.assertIsNotNone(app.receiver)
            self.assertTrue(app.receiving)
        finally:
            app.stop()

    def test_switching_mode_moves_the_stream_to_the_new_device(self):
        """The auto-started listeners survive the switch; only the stream moves."""
        root, app = self.make_app()
        pump(root)
        receiver, discovery = app.receiver, app.discovery
        app.set_mode(settings.MODE_SPEAKER)
        self.assertIs(app.receiver, receiver)
        self.assertIs(app.discovery, discovery)
        self.assertTrue(app.receiving)
        self.assertEqual(app.output_devices[app.device_position][1]["name"], SPEAKERS["name"])
        self.assertIsNotNone(app.stream)
        app.stop()

    def test_usb_and_tethering_still_start_the_receiver(self):
        """Both connection paths rely on the receiver being up; auto-start does
        not remove their own start-if-needed guard."""
        root, app = self.make_app()
        pump(root)
        with patch("dontbuymic.connect_usb", return_value="USB 연결 준비 완료") as usb:
            app.usb_connect()
            pump(root, 1.0)
            usb.assert_called_once()
            self.assertFalse(app.usb_busy)
        with patch("tethering.find_tethering_adapter", return_value=("USB RNDIS", "192.168.131.1")):
            app.tether_detect()
            pump(root, 1.0)
            self.assertFalse(app.usb_busy)
        self.assertIn("192.168.131.1", app.tether_status.cget("text"))
        self.assertIsNotNone(app.receiver)

    def test_usb_connect_starts_the_receiver_when_it_is_stopped(self):
        """USB still brings the listeners up on its own after a manual stop."""
        root, app = self.make_app()
        pump(root)
        app.stop()
        with patch("dontbuymic.connect_usb", return_value="USB 연결 준비 완료") as usb:
            app.usb_connect()
            pump(root, 1.0)
            usb.assert_called_once()
        try:
            self.assertIsNotNone(app.receiver)
            self.assertTrue(app.receiving)
        finally:
            app.stop()

    # ── Preserved PortAudio index fix ────────────────────────────────────────

    def test_auto_started_stream_uses_the_portaudio_index(self):
        """The auto-started stream must not use the filtered-list position."""
        captured = {}

        def open_stream(**kwargs):
            captured.update(kwargs)
            return FakeStream()

        dontbuymic.sd.RawOutputStream.side_effect = open_stream
        root, app = self.make_app()
        pump(root)
        # Raw order [MIC, SPEAKERS, CABLE]: the cable is combobox position 1 but
        # PortAudio index 2.
        self.assertEqual(app.device_position, 1)
        self.assertEqual(captured["device"], 2)
        self.assertEqual(captured["channels"], 2)
        self.assertEqual(captured["samplerate"], 48000)
        self.assertEqual(captured["blocksize"], 960)
        self.assertEqual(captured["dtype"], "int16")

    def test_auto_started_speaker_stream_uses_the_portaudio_index(self):
        captured = {}

        def open_stream(**kwargs):
            captured.update(kwargs)
            return FakeStream()

        settings.save(settings.MODE_SPEAKER, SPEAKERS["name"])
        dontbuymic.sd.RawOutputStream.side_effect = open_stream
        root, app = self.make_app()
        pump(root)
        self.assertEqual(captured["device"], 1)


if __name__ == "__main__":
    unittest.main()
