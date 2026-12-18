"""Regression tests for seamless switching between PC mic mode and speaker mode.

The requirement these tests lock in:

  * Switching modes while receiving keeps the TCP receiver, the UDP discovery
    responder, the accepted client and the connection code running, so the phone
    never has to reconnect.
  * Only the audio output stream is restarted: the stream of the previous device
    is closed and a new one is opened on the device of the new mode.
  * PortAudio is never re-initialised by a mode change, so the raw PortAudio
    indices carried on the devices stay valid and the stream is opened on the
    device that is shown in the combobox.
  * An output-initialisation failure during a switch keeps the client connected.
  * The manual stop control and the connection code (authentication) keep working.

sounddevice, the tray icon and the network probes are stubbed, so no sound card,
phone or tray icon is needed.  The window is withdrawn.
"""
import os
import socket
import sys
import tempfile
import time
import tkinter as tk
import unittest
from unittest.mock import patch

import devices as device_select
import settings

if sys.platform != "win32":
    raise SystemExit("these tests need Windows")

import dontbuymic
from core import PACKET_BYTES, RATE, FRAMES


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
        self.hwnd = None
        self.added = False

    def start(self):
        pass

    def stop(self):
        pass


class FakeStream:
    """RawOutputStream stand-in; records how it was opened and closed."""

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


class Opener:
    """Stands in for sd.RawOutputStream and records every stream it builds."""

    def __init__(self, fail_on_start=False, fail_on_build=False):
        self.streams = []
        self.fail_on_start = fail_on_start
        self.fail_on_build = fail_on_build

    def __call__(self, **kwargs):
        if self.fail_on_build:
            raise RuntimeError("device is gone")
        stream = FakeStream(fail_on_start=self.fail_on_start, kwargs=kwargs)
        self.streams.append(stream)
        return stream


class ModeSwitchTests(unittest.TestCase):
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

        tray = patch.object(dontbuymic, "TrayIcon", StubTray)
        tray.start()
        self.addCleanup(tray.stop)
        addresses = patch.object(dontbuymic, "local_addresses", return_value=["192.168.1.10"])
        addresses.start()
        self.addCleanup(addresses.stop)
        tether = patch("tethering.find_tethering_adapter", return_value=(None, None))
        tether.start()
        self.addCleanup(tether.stop)
        # No modal dialog may appear while the window is running.
        errors = patch.object(dontbuymic.messagebox, "showerror")
        errors.start()
        self.addCleanup(errors.stop)

        # The audio stream is stubbed by default; tests replace it when they
        # need to watch the device= argument.
        self.opener = Opener()
        streams = patch.object(dontbuymic.sd, "RawOutputStream", self.opener)
        streams.start()
        self.addCleanup(streams.stop)

        self.root = tk.Tk()
        self.root.withdraw()
        self.addCleanup(self._dispose, self.root)
        self.app = dontbuymic.App(self.root)
        self.root.update_idletasks()
        self.addCleanup(self.app.close)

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
            self.root.update()
            time.sleep(0.01)
        self.assertTrue(condition())

    def connect_phone(self):
        """Complete the authenticated handshake on the running receiver."""
        client = socket.create_connection(("127.0.0.1", self.app.receiver.port), timeout=2)
        self.addCleanup(client.close)
        client.sendall(b"SM01" + self.app.token.get().encode("ascii"))
        self.assertEqual(client.recv(2), b"OK")
        self.wait_for(lambda: self.app.receiver.client is not None)
        return client

    def start_receiver(self):
        """Bring the listeners up and drain the startup status events."""
        self.app.start()
        self.drain()

    def send_audio(self, client, packets=3):
        for _ in range(packets):
            client.sendall(bytes(range(256)) * (PACKET_BYTES // 256))
        self.wait_for(lambda: len(self.app.buffer.data) > 0)

    # ── The connection survives the switch ───────────────────────────────────

    def test_listeners_survive_a_mode_switch_while_streaming(self):
        """PC mic -> speaker with a phone streaming: sockets are never touched."""
        self.start_receiver()
        receiver, discovery = self.app.receiver, self.app.discovery
        token = self.app.token.get()
        client = self.connect_phone()
        self.send_audio(client)

        self.app.set_mode(settings.MODE_SPEAKER)

        self.assertIs(self.app.receiver, receiver)
        self.assertIs(self.app.discovery, discovery)
        self.assertEqual(self.app.token.get(), token)
        self.assertTrue(self.app.receiving)
        self.assertIsNotNone(self.app.receiver.client)
        self.assertFalse(self.app.starting)
        # The same authenticated socket is still carrying audio.
        self.send_audio(client)

    def test_speaker_to_pc_mic_switch_keeps_the_client_connected(self):
        """The reverse direction behaves the same way."""
        self.app.set_mode(settings.MODE_SPEAKER)
        self.start_receiver()
        receiver, discovery = self.app.receiver, self.app.discovery
        client = self.connect_phone()
        self.send_audio(client)

        self.app.set_mode(settings.MODE_PC_MIC)

        self.assertIs(self.app.receiver, receiver)
        self.assertIs(self.app.discovery, discovery)
        self.assertTrue(self.app.receiving)
        self.assertIsNotNone(self.app.receiver.client)
        self.send_audio(client)

    def test_connection_code_still_authenticates_after_a_switch(self):
        """The code a phone must present is enforced and unchanged by a switch."""
        self.start_receiver()
        token = self.app.token.get()
        wrong_token = "000000" if token != "000000" else "000001"
        # A wrong code is refused before the switch, as always.
        with socket.create_connection(("127.0.0.1", self.app.receiver.port), timeout=2) as wrong:
            wrong.sendall(b"SM01" + wrong_token.encode("ascii"))
            self.assertEqual(wrong.recv(2), b"NO")
        self.wait_for(lambda: self.app.receiver.client is None)

        self.app.set_mode(settings.MODE_SPEAKER)

        with socket.create_connection(("127.0.0.1", self.app.receiver.port), timeout=2) as client:
            client.sendall(b"SM01" + token.encode("ascii"))
            self.assertEqual(client.recv(2), b"OK")
        self.assertEqual(self.app.token.get(), token)
        self.app.stop()

    def test_mode_switch_does_not_reinitialise_portaudio(self):
        """Re-initing PortAudio would reshuffle every device index."""
        self.start_receiver()
        dontbuymic.sd._terminate.reset_mock()
        dontbuymic.sd._initialize.reset_mock()
        self.app.set_mode(settings.MODE_SPEAKER)
        self.app.set_mode(settings.MODE_PC_MIC)
        self.assertEqual(dontbuymic.sd._terminate.call_count, 0)
        self.assertEqual(dontbuymic.sd._initialize.call_count, 0)
        self.app.stop()

    # ── Only the output stream is restarted ──────────────────────────────────

    def test_switch_closes_the_old_stream_and_opens_the_new_device(self):
        self.start_receiver()
        old_stream = self.app.stream
        self.assertTrue(old_stream.started)
        self.assertEqual(old_stream.kwargs["device"], 2)  # CABLE's raw PortAudio index

        self.app.set_mode(settings.MODE_SPEAKER)

        self.assertTrue(old_stream.stopped)
        self.assertTrue(old_stream.closed)
        new_stream = self.app.stream
        self.assertIsNot(new_stream, old_stream)
        self.assertTrue(new_stream.started)
        self.assertEqual(new_stream.kwargs["device"], 1)  # Speakers' raw index
        self.assertEqual(new_stream.kwargs["samplerate"], RATE)
        self.assertEqual(new_stream.kwargs["blocksize"], FRAMES)
        self.assertEqual(new_stream.kwargs["dtype"], "int16")
        self.app.stop()

    def test_switch_uses_the_raw_portaudio_index_of_the_new_device(self):
        """The combobox position must never be passed as a PortAudio index."""
        self.start_receiver()
        self.app.set_mode(settings.MODE_SPEAKER)
        position = self.app.device_position
        chosen = self.app.output_devices[position][1]
        self.assertEqual(self.app.stream.kwargs["device"],
                         device_select.portaudio_index(chosen))
        self.assertNotEqual(self.app.stream.kwargs["device"], position)
        self.app.stop()

    def test_switch_back_to_pc_mic_returns_to_the_cable(self):
        self.start_receiver()
        self.app.set_mode(settings.MODE_SPEAKER)
        self.app.set_mode(settings.MODE_PC_MIC)
        self.assertTrue(device_select.is_cable_input(
            self.app.output_devices[self.app.device_position][1]))
        self.assertEqual(self.app.stream.kwargs["device"], 2)
        self.app.stop()

    def test_switch_drains_the_buffer_of_the_previous_device(self):
        """Packets queued for the old device must not play on the new one."""
        self.start_receiver()
        client = self.connect_phone()
        self.send_audio(client)
        self.assertTrue(len(self.app.buffer.data) > 0)
        self.app.set_mode(settings.MODE_SPEAKER)
        self.assertEqual(len(self.app.buffer.data), 0)
        self.send_audio(client)
        self.app.stop()

    # ── Output initialisation failure keeps the clients connected ────────────

    def test_output_failure_during_a_switch_keeps_the_client_connected(self):
        self.start_receiver()
        client = self.connect_phone()
        receiver, discovery = self.app.receiver, self.app.discovery

        self.opener.fail_on_start = True
        self.app.set_mode(settings.MODE_SPEAKER)
        self.opener.fail_on_start = False

        self.assertIsNone(self.app.stream)
        self.assertIs(self.app.receiver, receiver)
        self.assertIs(self.app.discovery, discovery)
        self.assertTrue(self.app.receiving)
        self.assertIsNotNone(self.app.receiver.client)
        statuses = [t for kind, t in self.drain() if kind == "status"]
        self.assertTrue(any("오디오 출력 시작 실패" in s for s in statuses))
        # The phone keeps streaming on the same socket.
        self.send_audio(client)

    def test_output_build_failure_during_a_switch_keeps_the_client_connected(self):
        self.start_receiver()
        client = self.connect_phone()

        self.opener.fail_on_build = True
        self.app.set_mode(settings.MODE_SPEAKER)
        self.opener.fail_on_build = False

        self.assertIsNone(self.app.stream)
        self.assertIsNotNone(self.app.receiver.client)
        self.assertTrue(self.app.receiving)
        self.send_audio(client)

    def test_switch_to_a_mode_without_a_device_keeps_listeners_running(self):
        """PC mic mode without a cable: no stream, listeners and client alive.

        The cable disappearing is modelled on the app's own device list, which is
        exactly what '오디오 장치 새로고침' rebuilds; a refresh is refused while
        receiving, so the list is updated the way the refresh code updates it.
        """
        self.app.set_mode(settings.MODE_SPEAKER)
        self.start_receiver()
        client = self.connect_phone()

        self.app.output_devices = device_select.output_devices([MIC, SPEAKERS, HEADPHONES])
        self.app.devices["values"] = [device_select.label(position, device, self.app.hostapis)
                                      for position, device in self.app.output_devices]
        self.app.set_mode(settings.MODE_PC_MIC)

        self.assertIsNone(self.app.device_position)
        self.assertIsNone(self.app.stream)
        self.assertIsNotNone(self.app.receiver)
        self.assertIsNotNone(self.app.discovery)
        self.assertTrue(self.app.receiving)
        self.assertIsNotNone(self.app.receiver.client)
        statuses = [t for kind, t in self.drain() if kind == "status"]
        self.assertTrue(any("VB-CABLE" in s for s in statuses))
        self.send_audio(client)

    def test_failed_switch_can_be_recovered_by_choosing_another_device(self):
        """A working device picked after a failure restores audible output."""
        self.start_receiver()
        self.opener.fail_on_start = True
        self.app.set_mode(settings.MODE_SPEAKER)
        self.opener.fail_on_start = False
        self.assertIsNone(self.app.stream)

        wanted = next(p for p, (_, d) in enumerate(self.app.output_devices)
                      if d["name"] == HEADPHONES["name"])
        self.app.devices.current(wanted)
        self.app._device_chosen()
        self.app._restart_output()
        self.assertIsNotNone(self.app.stream)
        self.assertEqual(self.app.stream.kwargs["device"],
                         device_select.portaudio_index(self.app.output_devices[wanted][1]))
        self.app.stop()

    # ── Manual stop controls and authentication are preserved ────────────────

    def test_manual_stop_after_a_switch_stops_everything(self):
        self.start_receiver()
        self.app.set_mode(settings.MODE_SPEAKER)
        self.app.stop_button.invoke()
        self.assertIsNone(self.app.receiver)
        self.assertIsNone(self.app.discovery)
        self.assertIsNone(self.app.stream)
        self.assertFalse(self.app.receiving)
        self.assertEqual(self.app.status.get(), "수신 중지됨")
        self.assertTrue(self.app.start_button._enabled)

    def test_manual_start_after_a_switch_reopens_the_listeners(self):
        self.start_receiver()
        self.app.set_mode(settings.MODE_SPEAKER)
        self.app.stop()
        self.app.start_button.invoke()
        try:
            self.assertIsNotNone(self.app.receiver)
            self.assertIsNotNone(self.app.discovery)
            self.assertTrue(self.app.receiving)
            self.assertEqual(self.app.output_devices[self.app.device_position][1]["name"],
                             SPEAKERS["name"])
            self.assertIsNotNone(self.app.stream)
        finally:
            self.app.stop()

    def test_mute_and_gain_still_apply_after_a_switch(self):
        self.start_receiver()
        self.app.set_mode(settings.MODE_SPEAKER)
        self.app.mute_button.invoke()
        self.assertTrue(self.app.muted)
        self.app.volume.set(150)
        self.app._volume_changed()
        self.assertEqual(self.app.gain, 1.5)
        out = bytearray(PACKET_BYTES)
        # The buffer only starts playback once two packets are queued.
        self.app.buffer.put(b"\x40\x00" * (PACKET_BYTES // 2))
        self.app.buffer.put(b"\x40\x00" * (PACKET_BYTES // 2))
        self.app.callback(out, FRAMES, None, None)
        self.assertEqual(bytes(out[:PACKET_BYTES]), bytes(PACKET_BYTES))
        self.app.mute_button.invoke()
        self.app.callback(out, FRAMES, None, None)
        self.assertEqual(list(out[:2]), [96, 0])
        self.assertEqual(list(out[2:4]), [96, 0])
        self.app.stop()

    def test_mode_switch_still_saves_the_mode_and_device(self):
        self.start_receiver()
        self.app.set_mode(settings.MODE_SPEAKER)
        saved = settings.load()
        self.assertEqual(saved["mode"], settings.MODE_SPEAKER)
        self.assertEqual(saved["device_name"], SPEAKERS["name"])
        self.app.stop()

    def test_switching_to_the_same_mode_changes_nothing(self):
        self.start_receiver()
        stream = self.app.stream
        self.app.set_mode(settings.MODE_PC_MIC)
        self.assertIs(self.app.stream, stream)
        self.assertFalse(stream.closed)
        self.app.stop()

    def test_switching_while_starting_does_not_build_a_second_stream(self):
        """start() opens the stream itself, so set_mode must stay out of it."""
        self.app.starting = True
        self.app.set_mode(settings.MODE_SPEAKER)
        self.app.starting = False
        self.assertEqual(len(self.opener.streams), 0)
        self.assertIsNone(self.app.stream)


if __name__ == "__main__":
    unittest.main()
