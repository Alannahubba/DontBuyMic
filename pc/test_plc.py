import unittest
import numpy as np
from core import AudioBuffer
from plc import Concealer


class PlayoutTests(unittest.TestCase):
    def setUp(self):
        self.fx = Concealer()
        self.b = AudioBuffer()
        self.b.set_fast(True)
        self.tone = (18000*np.sin(2*np.pi*440*np.arange(480)/48000)).astype("<i2").tobytes()

    def test_no_lookahead_and_bounded_concealment(self):
        self.assertEqual(self.fx.render(None), bytes(960))
        self.assertEqual(self.fx.render(self.tone), self.tone)
        levels = []
        for _ in range(4):
            block = self.fx.render(None)
            self.assertEqual(len(block), 960)
            levels.append(np.linalg.norm(np.frombuffer(block,"<i2").astype(float)))
        self.assertGreater(levels[0], levels[1])
        self.assertGreater(levels[1], 0)
        self.assertEqual(levels[2:], [0,0])

    def test_silence_and_reset_do_not_repeat_audio(self):
        for clear in (self.fx.reset, lambda: self.fx.render(bytes(960))):
            self.fx.render(self.tone)
            clear()
            self.assertEqual(self.fx.render(None), bytes(960))

    def test_late_burst_does_not_shift_beat(self):
        b = self.b
        for _ in range(3):
            b.feed_pcm(self.tone)
            self.assertEqual(b.pop_half(True), self.tone)
        self.assertTrue(b.wifi_stream)
        for _ in range(2):
            self.assertIsNone(b.pop_half(True))
        b.feed_pcm(b"a"*960+b"b"*960+b"c"*960)
        self.assertEqual(b.pop_half(True), b"c"*960)
        self.assertEqual(b.discarded, 2)
        self.assertEqual(len(b.data), 0)

    def test_usb_no_extra_wait(self):
        for _ in range(5):
            self.b.feed_pcm(self.tone*2)
            for _ in range(2):
                self.assertEqual(self.b.pop_half(),self.tone)
        self.assertFalse(self.b.wifi_stream)
        self.assertEqual(self.b.pop_half(),bytes(960))

    def test_reset_clears_debt(self):
        self.b.feed_pcm(self.tone)
        self.b.pop_half(True)
        self.b.pop_half(True)
        old = self.b.generation
        self.b.clear()
        self.assertNotEqual(self.b.generation,old)
        self.assertEqual(self.b.debt,0)
        self.assertEqual(self.b.pop_half(True),bytes(960))
