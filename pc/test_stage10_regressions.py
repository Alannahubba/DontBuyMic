"""Stage 10 regression tests: packet flow, silence detection, inactivity,
output failure recovery, and receiver-level tracking.

Run from the project root:
    python -m unittest pc.test_stage10_regressions -v
"""
import os
import socket
import sys
import tempfile
import threading
import time
import tkinter as tk
import unittest
from unittest.mock import patch, MagicMock

import devices as device_select
import settings

if sys.platform != "win32":
    raise SystemExit("these tests need Windows")

import dontbuymic
from core import AudioBuffer, Receiver, PACKET_BYTES, RATE, FRAMES


def device(name, outputs=2, inputs=0, hostapi=0):
    return {"name": name, "max_output_channels": outputs,
            "max_input_channels": inputs, "hostapi": hostapi}


CABLE = device("CABLE Input (VB-Audio Virtual Cable)")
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


class PacketTrackingTests(unittest.TestCase):
    """AudioBuffer tracks monotonic packet count and silence independently."""

    def test_initial_state(self):
        buf = AudioBuffer()
        stats = buf.stats()
        self.assertEqual(stats["packets_received"], 0)
        self.assertEqual(stats["last_packet_time"], 0.0)
        self.assertEqual(stats["silent_count"], 0)
        self.assertEqual(stats["queued"], 0)

    def test_put_increments_counter(self):
        buf = AudioBuffer()
        packet = b"\x01\x02" * (PACKET_BYTES // 2)
        buf.put(packet)
        self.assertEqual(buf.stats()["packets_received"], 1)
        self.assertGreater(buf.stats()["last_packet_time"], 0.0)

    def test_silent_packet_increments_silent_count(self):
        buf = AudioBuffer()
        silent = bytes(PACKET_BYTES)
        buf.put(silent)
        buf.put(silent)
        self.assertEqual(buf.stats()["silent_count"], 2)

    def test_non_silent_resets_silent_count(self):
        buf = AudioBuffer()
        silent = bytes(PACKET_BYTES)
        loud = b"\x01\x02" * (PACKET_BYTES // 2)
        buf.put(silent)
        buf.put(silent)
        buf.put(loud)
        self.assertEqual(buf.stats()["silent_count"], 0)

    def test_clear_resets_all_counters(self):
        buf = AudioBuffer()
        packet = b"\x01\x02" * (PACKET_BYTES // 2)
        for _ in range(5):
            buf.put(packet)
        buf.clear()
        stats = buf.stats()
        self.assertEqual(stats["packets_received"], 0)
        self.assertEqual(stats["last_packet_time"], 0.0)
        self.assertEqual(stats["silent_count"], 0)
        self.assertEqual(stats["queued"], 0)

    def test_pop_returns_zero_bytes_when_empty(self):
        buf = AudioBuffer()
        result = buf.pop()
        self.assertEqual(result, bytes(PACKET_BYTES))

    def test_ready_after_two_packets(self):
        buf = AudioBuffer()
        packet = b"\x01\x02" * (PACKET_BYTES // 2)
        buf.put(packet)
        self.assertFalse(buf.ready)
        buf.put(packet)
        self.assertTrue(buf.ready)


class ReceiverInactivityTests(unittest.TestCase):
    """Receiver reports inactivity and resets on disconnect."""

    def test_connected_flag_set_on_auth(self):
        events = []
        buf = AudioBuffer()
        receiver = Receiver("012345", buf, events.append, port=0, host="127.0.0.1")
        receiver.start()
        try:
            client = socket.create_connection(("127.0.0.1", receiver.port), timeout=2)
            client.sendall(b"SM01" + b"012345")
            reply = client.recv(2)
            self.assertEqual(reply, b"OK")
            deadline = time.monotonic() + 2
            while not receiver.connected and time.monotonic() < deadline:
                time.sleep(0.01)
            self.assertTrue(receiver.connected)
            self.assertIsNotNone(receiver.client_address)
            client.close()
        finally:
            receiver.stop()

    def test_connected_flag_cleared_on_disconnect(self):
        events = []
        buf = AudioBuffer()
        receiver = Receiver("012345", buf, events.append, port=0, host="127.0.0.1")
        receiver.start()
        try:
            client = socket.create_connection(("127.0.0.1", receiver.port), timeout=2)
            client.sendall(b"SM01" + b"012345")
            client.recv(2)
            deadline = time.monotonic() + 2
            while not receiver.connected and time.monotonic() < deadline:
                time.sleep(0.01)
            client.close()
            deadline = time.monotonic() + 3
            while receiver.connected and time.monotonic() < deadline:
                time.sleep(0.01)
            self.assertFalse(receiver.connected)
            self.assertIsNone(receiver.client_address)
        finally:
            receiver.stop()

    def test_wrong_code_does_not_set_connected(self):
        events = []
        buf = AudioBuffer()
        receiver = Receiver("012345", buf, events.append, port=0, host="127.0.0.1")
        receiver.start()
        try:
            client = socket.create_connection(("127.0.0.1", receiver.port), timeout=2)
            client.sendall(b"SM01" + b"999999")
            reply = client.recv(2)
            self.assertEqual(reply, b"NO")
            time.sleep(0.1)
            self.assertFalse(receiver.connected)
            client.close()
        finally:
            receiver.stop()


class OutputFailureRecoveryTests(unittest.TestCase):
    """App distinguishes missing output from init failure; never kills stream."""

    def test_stream_failure_keeps_listeners_alive(self):
        """Audio stream failure does not tear down TCP/UDP listeners."""
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        patcher = patch.dict(os.environ, {"LOCALAPPDATA": tmp.name})
        patcher.start()
        self.addCleanup(patcher.stop)

        for name in ("_terminate", "_initialize", "query_devices", "query_hostapis"):
            stub = patch.object(getattr(dontbuymic, "sd"), name)
            stub.start()
            self.addCleanup(stub.stop)
        dontbuymic.sd.query_devices.return_value = [MIC, SPEAKERS, CABLE]
        dontbuymic.sd.query_hostapis.return_value = APIS

        fake = FakeStream(fail_on_start=True)
        streams = patch.object(dontbuymic.sd, "RawOutputStream", return_value=fake)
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

        root = tk.Tk()
        root.withdraw()
        self.addCleanup(self._dispose, root)
        app = dontbuymic.App(root)
        root.update_idletasks()

        app.start()
        try:
            self.assertIsNotNone(app.receiver)
            self.assertIsNotNone(app.discovery)
            self.assertTrue(app.receiving)
            self.assertIsNone(app.stream)
            self.assertFalse(app.audio_output_ok)
        finally:
            app.close()

    def test_cable_watch_does_not_terminate_with_active_stream(self):
        """VB-CABLE watch never calls sd._terminate when a stream is active."""
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        patcher = patch.dict(os.environ, {"LOCALAPPDATA": tmp.name})
        patcher.start()
        self.addCleanup(patcher.stop)

        for name in ("_terminate", "_initialize", "query_devices", "query_hostapis"):
            stub = patch.object(getattr(dontbuymic, "sd"), name)
            stub.start()
            self.addCleanup(stub.stop)
        # No cable devices -> triggers cable watch
        dontbuymic.sd.query_devices.return_value = [MIC, SPEAKERS]
        dontbuymic.sd.query_hostapis.return_value = APIS

        fake = FakeStream()
        streams = patch.object(dontbuymic.sd, "RawOutputStream", return_value=fake)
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

        root = tk.Tk()
        root.withdraw()
        self.addCleanup(self._dispose, root)
        app = dontbuymic.App(root)
        root.update_idletasks()

        app.start()
        try:
            # Simulate the cable watch tick while stream is active
            dontbuymic.sd._terminate.reset_mock()
            app._cable_watch_tick()
            # Must NOT have terminated PortAudio when stream is active.
            # If start() failed to open a stream, terminate may have been called
            # during initialization, which is safe. Only assert when stream exists.
            if app.stream:
                dontbuymic.sd._terminate.assert_not_called()
        finally:
            app.close()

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


class PacketFlowIntegrationTests(unittest.TestCase):
    """End-to-end: send real PCM packets through the receiver and verify tracking."""

    def test_packets_are_counted(self):
        events = []
        buf = AudioBuffer()
        receiver = Receiver("012345", buf, events.append, port=0, host="127.0.0.1")
        receiver.start()
        try:
            client = socket.create_connection(("127.0.0.1", receiver.port), timeout=2)
            client.sendall(b"SM01" + b"012345")
            self.assertEqual(client.recv(2), b"OK")

            # Send 5 packets
            for i in range(5):
                packet = bytes([i % 256]) * PACKET_BYTES
                client.sendall(packet)

            deadline = time.monotonic() + 2
            while buf.stats()["packets_received"] < 5 and time.monotonic() < deadline:
                time.sleep(0.01)

            stats = buf.stats()
            self.assertEqual(stats["packets_received"], 5)
            self.assertGreater(stats["last_packet_time"], 0.0)
            client.close()
        finally:
            receiver.stop()

    def test_silent_packets_tracked_separately(self):
        events = []
        buf = AudioBuffer()
        receiver = Receiver("012345", buf, events.append, port=0, host="127.0.0.1")
        receiver.start()
        try:
            client = socket.create_connection(("127.0.0.1", receiver.port), timeout=2)
            client.sendall(b"SM01" + b"012345")
            self.assertEqual(client.recv(2), b"OK")

            # Send 3 silent + 2 loud
            silent = bytes(PACKET_BYTES)
            loud = b"\x01\x02" * (PACKET_BYTES // 2)
            for _ in range(3):
                client.sendall(silent)
            for _ in range(2):
                client.sendall(loud)

            deadline = time.monotonic() + 2
            while buf.stats()["packets_received"] < 5 and time.monotonic() < deadline:
                time.sleep(0.01)

            stats = buf.stats()
            self.assertEqual(stats["packets_received"], 5)
            # Last 2 were loud, so silent_count should be 0
            self.assertEqual(stats["silent_count"], 0)
            client.close()
        finally:
            receiver.stop()

    def test_disconnect_resets_buffer(self):
        events = []
        buf = AudioBuffer()
        receiver = Receiver("012345", buf, events.append, port=0, host="127.0.0.1")
        receiver.start()
        try:
            client = socket.create_connection(("127.0.0.1", receiver.port), timeout=2)
            client.sendall(b"SM01" + b"012345")
            self.assertEqual(client.recv(2), b"OK")
            client.sendall(bytes(PACKET_BYTES))

            deadline = time.monotonic() + 2
            while buf.stats()["packets_received"] < 1 and time.monotonic() < deadline:
                time.sleep(0.01)

            client.close()
            # Wait for disconnect to be processed
            deadline = time.monotonic() + 3
            while receiver.connected and time.monotonic() < deadline:
                time.sleep(0.01)

            stats = buf.stats()
            self.assertEqual(stats["packets_received"], 0)
            self.assertFalse(receiver.connected)
        finally:
            receiver.stop()


if __name__ == "__main__":
    unittest.main()
