"""Speaker-only processing. Each callback contains 10 or 20 ms of mono PCM."""
import numpy as np


class Karaoke:
    def __init__(self, frames):
        self.factor = 960 // frames
        # 40 ms analysis window, independent of playback block size.
        self.short = np.hanning(frames)
        self.window = np.hanning(1920)
        self.recent = np.zeros(1920)
        self.history = np.zeros((16 * self.factor, frames))
        self.reset()

    def reset(self):
        self.recent.fill(0)
        self.history.fill(0)
        self.pos = self.count = self.hold = self.last = 0
        self.gain = 1.0

    def process(self, samples, mix, delay):
        x = np.frombuffer(samples, dtype=np.int16).astype(float)
        n = len(x)
        self.recent[:-n] = self.recent[n:]
        self.recent[-n:] = x
        power = abs(np.fft.rfft(x * self.short)) ** 2
        k = int(power.argmax())
        peak = abs(x).max()
        tone = (k >= 6 // self.factor and peak > 3000 and
                power[k-1:k+2].sum() > .78 * power.sum())
        self.count = (self.count + 1 if abs(k-self.last) <= 1 else 1) if tone else 0
        self.last = k
        if self.count >= 3 * self.factor and not self._voiced():
            self.hold = 50 * self.factor
            self.history.fill(0)
        previous = self.gain
        if self.hold:
            self.gain = .08
            self.hold -= 1
        else:
            self.gain = min(1., self.gain + .01 / self.factor)
        echo = self.history[(self.pos-delay * self.factor) % len(self.history)]
        y = x + mix * echo
        self.history[self.pos] = 0 if self.hold or not mix else x + .32 * echo
        self.pos = (self.pos + 1) % len(self.history)
        y *= np.linspace(previous, self.gain, len(x))
        np.frombuffer(samples, dtype=np.int16)[:] = 26000 * np.tanh(y / 26000)

    def _voiced(self):
        # 25 Hz bins. Also check for a weaker fundamental below a loud harmonic.
        power = abs(np.fft.rfft(self.recent * self.window)) ** 2
        k = int(power.argmax())
        if k < 8:
            return False
        main = power[k-2:k+3].sum()
        for center in (k * 2, k * 3, round(k / 2), round(k / 3)):
            if center >= len(power) or abs(center - k) <= 5:
                continue
            if power[max(0,center-2):center+3].sum() > .001 * main:
                return True
        return False
