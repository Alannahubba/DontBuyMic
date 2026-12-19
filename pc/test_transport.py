import socket
import threading
import time
import unittest
from core import AudioBuffer, Receiver, PACKET_BYTES, read_exact


class TransportTests(unittest.TestCase):
    def setUp(self):
        self.buffer = AudioBuffer()
        self.events = []
        self.receiver = Receiver("012345", self.buffer, self.events.append, port=0, host="127.0.0.1")
        self.receiver.start()

    def tearDown(self):
        self.receiver.stop()
        self.assertFalse(self.receiver.thread.is_alive())

    def connect(self, code=b"012345"):
        client = socket.create_connection(("127.0.0.1", self.receiver.port), timeout=2)
        client.sendall(b"SM01" + code)
        return client

    def wait_for(self, condition):
        deadline = time.monotonic() + 2
        while not condition() and time.monotonic() < deadline:
            time.sleep(.01)
        self.assertTrue(condition())

    def test_reject_wrong_code_and_reconnect(self):
        with self.connect(b"999999") as client:
            self.assertEqual(read_exact(client, 2), b"NO")
        with self.connect() as client:
            self.assertEqual(read_exact(client, 2), b"OK")
            self.wait_for(lambda: any("연결됨" in event for event in self.events))

    def test_fragmented_pcm_and_disconnect_clears_audio(self):
        packet = b"\x34\x12" * (PACKET_BYTES // 2)
        with self.connect() as client:
            self.assertEqual(read_exact(client, 2), b"OK")
            client.sendall(packet[:123])
            client.sendall(packet[123:] + packet)
            self.wait_for(lambda: self.buffer.ready)
            self.assertEqual(self.buffer.pop(), packet)
        self.wait_for(lambda: not self.buffer.data)
        self.assertEqual(self.buffer.pop(), bytes(PACKET_BYTES))

    def test_stop_interrupts_incomplete_handshake(self):
        with socket.create_connection(("127.0.0.1", self.receiver.port), timeout=2) as client:
            client.sendall(b"S")
            self.wait_for(lambda: self.receiver.client is not None)
            self.receiver.stop()
            self.assertFalse(self.receiver.thread.is_alive())

    def test_bounded_buffer_keeps_recent_audio(self):
        for i in range(100):
            self.buffer.put(bytes([i]) * PACKET_BYTES)
        self.assertEqual(len(self.buffer.data), 6)
        self.assertEqual(self.buffer.pop(), bytes([94]) * PACKET_BYTES)

    def test_underflow_rebuffers_without_partial_frames(self):
        packet = b"\x01\x02" * (PACKET_BYTES // 2)
        self.buffer.put(packet)
        self.assertEqual(self.buffer.pop(), bytes(PACKET_BYTES))
        self.buffer.put(packet)
        self.assertEqual(self.buffer.pop(), packet)
        self.assertEqual(self.buffer.pop(), packet)
        self.assertEqual(self.buffer.pop(), bytes(PACKET_BYTES))
        with self.assertRaises(ValueError):
            self.buffer.put(b"invalid")


    def test_first_wifi_block_without_second_write(self):
        self.buffer.set_fast(True)
        block = b"ab" * 480
        with self.connect() as client:
            self.assertEqual(read_exact(client, 2), b"OK")
            client.sendall(block[:123])
            client.sendall(block[123:])
            self.wait_for(lambda: self.buffer.ready)
            self.assertEqual(self.buffer.pop_half(), block)
            client.sendall(block + b"cd" * 480)
            self.wait_for(lambda: len(self.buffer.data) == 2)
            self.assertEqual(self.buffer.pop_half(), block)
            self.assertEqual(self.buffer.pop_half(), b"cd" * 480)

    def test_normal_receiver_reassembles_wifi(self):
        self.buffer.feed_pcm(b"x" * 960)
        self.assertFalse(self.buffer.ready)
        self.buffer.feed_pcm(b"y" * 960 + b"z" * 1920)
        self.assertEqual(self.buffer.pop(), b"x" * 960 + b"y" * 960)
        self.assertEqual(self.buffer.pop(), b"z" * 1920)


if __name__ == "__main__":
    unittest.main()
