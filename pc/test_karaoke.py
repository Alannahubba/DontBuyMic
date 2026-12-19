import unittest
import numpy as np
from karaoke import Karaoke


class EffectsTest(unittest.TestCase):
    def test_echo_and_reset(self):
        fx = Karaoke(960)
        def block(value):
            x = np.zeros(960, dtype=np.int16)
            x[0] = value
            fx.process(x, .25, 9)
            return x[0]
        self.assertGreater(block(10000), 9000)
        for _ in range(8):
            self.assertEqual(block(0), 0)
        self.assertTrue(2400 < block(0) < 2500)
        fx.reset()
        for _ in range(16):
            self.assertEqual(block(0), 0)

    def test_sustained_tone(self):
        fx = Karaoke(960)
        for _ in range(4):
            x = (20000 * np.sin(np.arange(960)*np.pi/12)).astype(np.int16)
            fx.process(x, .6, 4)
        self.assertLess(abs(x).max(), 1700)


class OutputTests(unittest.TestCase):
    def setUp(self):
        from types import SimpleNamespace
        from dontbuymic import App
        import settings
        self.app = App.__new__(App)
        a = self.app
        a.receiver = SimpleNamespace(client=True)
        a.buffer = SimpleNamespace(ready=True, pop=lambda: self.raw)
        a.fx = Karaoke(960)
        a.mode = settings.MODE_SPEAKER
        a.echo_params = (.25, 9)
        a.muted = False
        a.gain = 1.
        a.channels = 2

    def send(self, value=0):
        self.raw = np.full(960, value, dtype=np.int16).tobytes()
        output = bytearray(960 * 2 * self.app.channels)
        self.app.callback(output, 960, None, None)
        return np.frombuffer(output, dtype=np.int16)

    def test_stereo_delay(self):
        self.send(10000)
        for _ in range(8):
            self.assertFalse(self.send().any())
        self.assertTrue(np.all(self.send() > 2400))

    def test_silence_clears_tail(self):
        for obj, key, off in ((self.app, "muted", True), (self.app, "gain", 0),
                              (self.app.receiver, "client", None)):
            self.send(10000)
            old = getattr(obj, key)
            setattr(obj, key, off)
            self.assertFalse(self.send(10000).any())
            setattr(obj, key, old)
            for _ in range(16):
                self.assertFalse(self.send().any())

    def test_mic_bypass(self):
        import settings
        self.app.channels = 1
        self.app.mode = settings.MODE_PC_MIC
        self.assertTrue(np.all(self.send(21000) == 21000))
        for _ in range(12):
            self.assertFalse(self.send().any())


class LowLatencyTests(unittest.TestCase):
    def test_buffer(self):
        from core import AudioBuffer, PACKET_BYTES
        b = AudioBuffer()
        b.fast = True
        def packet(n):
            return bytes([n]) * PACKET_BYTES
        b.put(packet(1))
        self.assertEqual(b.pop(), packet(1))
        for i in range(2, 6):
            b.put(packet(i))
        self.assertEqual(b.pop(), packet(4))
        self.assertEqual(b.pop(), packet(5))
        b.clear()
        b.fast = False
        b.put(packet(1))
        self.assertEqual(b.pop(), packet(0))

    def test_wasapi_and_fallback(self):
        import dontbuymic as d
        from unittest.mock import Mock, patch
        app = d.App.__new__(d.App)
        app.hostapis = [dict(name="MME"), dict(name="Windows WASAPI", default_output_device=1)]
        mapper = dict(name="Microsoft Sound Mapper - Output", hostapi=0, max_output_channels=2)
        app._raw_devices = [mapper, dict(name="Speakers", hostapi=1, max_output_channels=2)]
        app.output_devices = [(0, mapper)]
        app.device_position = 0
        app.mode = d.settings.MODE_SPEAKER
        app.fx = Karaoke(960)
        app.fast_monitor = Mock()
        app.buffer = d.AudioBuffer()
        app.stream = None
        app.events = Mock()
        with patch.object(d.sd, "RawOutputStream", side_effect=[OSError(), Mock()]) as stream:
            self.assertTrue(app._open_output())
            self.assertEqual([c.kwargs["device"] for c in stream.call_args_list], [1, 0])
        self.assertIsNone(app._wasapi_match(dict(name="Headset")))

    def test_half_packets_clear_and_underrun(self):
        from core import AudioBuffer
        b = AudioBuffer()
        b.fast = True
        self.assertEqual(b.pop_half(), bytes(960))
        b.put(b'a'*960 + b'b'*960)
        self.assertEqual(b.pop_half(), b'a'*960)
        self.assertEqual(b.pop_half(), b'b'*960)
        b.put(b'c'*1920)
        b.pop_half()
        b.clear()
        self.assertEqual(b.pop_half(), bytes(960))

    def test_ten_ms_echo_and_guard(self):
        import dontbuymic as d
        from types import SimpleNamespace
        a = d.App.__new__(d.App)
        a.buffer = d.AudioBuffer()
        a.buffer.fast = True
        a.receiver = SimpleNamespace(client=True)
        a.mode = d.settings.MODE_SPEAKER
        a.channels, a.muted, a.gain = 2, False, 1
        a.fx = Karaoke(480)
        a.echo_params = (.25, 9)
        x = np.zeros(960, dtype=np.int16)
        x[0] = 10000
        a.buffer.put(x.tobytes())
        for i in range(19):
            out = bytearray(1920)
            a.callback(out, 480, None, None)
            y = np.frombuffer(out,dtype=np.int16)
            if i == 0:
                self.assertGreater(y[0],9000)
            elif i == 18:
                self.assertTrue(2400 < y[0] < 2500)
            else:
                self.assertFalse(y.any())
        a.fx.reset()
        for i in range(6):
            tone = (20000*np.sin(np.arange(480)*np.pi/12)).astype(np.int16)
            a.fx.process(tone, .25, 9)
            self.assertEqual(a.fx.gain < 1, i == 5)


class SingingTests(unittest.TestCase):
    def test_held_vowels(self):
        for frames in (480, 960):
            for hz in (330, 440, 523, 880):
                for second in (.10, .30, 3.0):
                    fx = Karaoke(frames)
                    phase = 2*np.pi*hz*np.arange(96000)/48000
                    signal = (9000*(np.sin(phase)+second*np.sin(2*phase)+
                                    .15*np.sin(3*phase))/max(1,second)).astype(np.int16)
                    for block in signal.reshape(-1,frames):
                        fx.process(block,.25,9)
                        self.assertEqual(fx.gain,1.,(frames,hz,second))

    def test_feedback_between_bins(self):
        for frames in (480,960):
            for hz in (440, 1163, 2790):
                fx = Karaoke(frames)
                signal = (16000*np.sin(2*np.pi*hz*np.arange(4800)/48000)).astype(np.int16)
                for block in signal.reshape(-1,frames):
                    fx.process(block,.25,9)
                self.assertLess(fx.gain,.1)

    def test_loud_and_soft_harmonics(self):
        for frames in (480,960):
            for amp, ratio in [(30000,.22),(12000,.05)]:
                for hz in (330,440,523):
                    fx = Karaoke(frames)
                    t = np.arange(48000)*2*np.pi*hz/48000
                    x = np.clip(amp*(np.sin(t)+ratio*np.sin(2*t)),-32768,32767).astype(np.int16)
                    for block in x.reshape(-1,frames):
                        fx.process(block,.25,9)
                        self.assertEqual(fx.gain,1.)
