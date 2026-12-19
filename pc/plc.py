"""Short, decaying PCM continuation for missing 10 ms playout slots."""
import numpy as np


class Concealer:
    def __init__(self):
        self.fade = np.linspace(1., 0., 960)
        self.reset()

    def reset(self):
        self.previous = self.fill = None
        self.gaps = 0

    def render(self, raw):
        if raw is None:
            if self.previous is None or self.gaps >= 2:
                return bytes(960)
            if not self.gaps:
                x = np.frombuffer(self.previous, dtype="<i2").astype(float)
                # Match the last 2 ms to an earlier cycle, then continue it.
                scores = np.correlate(x[:-24], x[-96:], "valid")
                energy = np.cumsum(np.r_[0., x[:-24] ** 2])
                start = int(np.argmax(2 * scores - (energy[96:] - energy[:-96])))
                cycle = x[start + 96:]
                self.fill = (np.resize(cycle, 960) * self.fade).astype("<i2")
            self.gaps += 1
            return self.fill[(self.gaps-1)*480:self.gaps*480].tobytes()
        if not any(raw):
            self.reset()
            return raw
        out = raw
        if self.gaps:
            x = np.frombuffer(raw, dtype="<i2").copy()
            last = float(self.fill[self.gaps * 480 - 1])
            x[:48] = last + (x[:48].astype(float) - last) * np.linspace(0., 1., 48)
            out = x.tobytes()
        self.previous = raw
        self.gaps = 0
        return out
