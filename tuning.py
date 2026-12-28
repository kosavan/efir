"""Short analogue loss-of-sync overlays for mpv, timed by the player loop."""
import random
import tempfile
from pathlib import Path

WIDTH, HEIGHT = 640, 400
STRIDE = WIDTH * 4
FRAME_BYTES = HEIGHT * STRIDE
OVERLAY = 41

# The rolling blanking interval, opacity and gain of each field. Lower the
# gain before the test card, then let the new picture show through the grain.
LOSS = ((32, 99, 185), (92, 178, 205), (168, 231, 210),
        (251, 244, 191), (339, 248, 154), (423, 248, 99))
LOCK = ((21, 174, 178), (142, 116, 190), (262, 62, 177), (377, 23, 154))


def _ramp(lo, hi):
    """A byte translation table, shared by every pixel of a scanline."""
    return bytes(lo + (hi-lo)*v//255 for v in range(256))


def _field(rng, band, alpha, gain):
    frame = bytearray(FRAME_BYTES)
    dark = _ramp(0, 20)
    grain = (_ramp(4, gain), _ramp(3, gain*3//4))
    streak = _ramp(32, 225)
    # mpv takes premultiplied BGRA, not straight alpha. A little cool green
    # in the shadows evokes the colour of the station's test pattern.
    rgb = [_ramp(b*alpha//255, w*alpha//255)
           for b,w in ((6, 250), (7, 255), (0, 246))]
    opacity = bytes([alpha])*WIDTH
    for y in range(HEIGHT):
        distance = y - band
        line = bytearray(rng.randbytes(WIDTH))
        tone = grain[y % 2]
        if -13 <= distance < 8:
            tone = dark
        elif distance in (-15, 8, 10) or rng.randrange(105) == 0:
            tone = streak
        # A horizontal tear smears the snow and separates the colour edges
        # on just a few lines. All scanline operations run on byte slices.
        shift = 0
        if abs(distance) < 27 or rng.randrange(38) == 0:
            shift = rng.randrange(1, 5)
            line[1::2] = line[::2]
            start = rng.randrange(WIDTH - 120)
            size = rng.randrange(12, 118)
            line[start:start+size] = bytes([rng.choice((6, 243))])*size
        gray = line.translate(tone)
        i = y * STRIDE
        frame[i:i+STRIDE:4] = (gray[shift:] + gray[:shift]).translate(rgb[0])
        frame[i+1:i+STRIDE:4] = gray.translate(rgb[1])
        frame[i+2:i+STRIDE:4] = (gray[-shift:] + gray[:-shift]).translate(rgb[2])
        frame[i+3:i+STRIDE:4] = opacity
    return frame


class Tuner:
    def __init__(self, send):
        self.send = send
        self.size = (1280, 800)
        self.active = False
        self._storage = None
        try:
            self._storage = tempfile.TemporaryDirectory(prefix='efir-')
            self._path = Path(self._storage.name) / 'fields.bgra'
            rng = random.Random()
            with self._path.open('wb') as out:
                for spec in LOSS + LOCK:
                    out.write(_field(rng, *spec))
        except OSError:
            # A missing/full temporary filesystem must not interrupt TV.
            self.close()

    def resize(self, w, h):
        if w > 0 and h > 0:
            self.size = (int(w), int(h))

    def start(self, t, entering=False):
        if self._storage is None:
            return
        self._first = len(LOSS) if entering else 0
        self._count = len(LOCK) if entering else len(LOSS)
        self._duration = 0.180 if entering else 0.250
        self._start = t
        self._shown = None
        self.active = True
        self.tick(t)

    def tick(self, t):
        if not self.active:
            return
        if t >= self._start + self._duration:
            self.stop()
            return
        # Drop stale fields instead of replaying them after a slow decode.
        index = int(max(0, t-self._start) * self._count / self._duration)
        offset = (self._first + min(index, self._count-1)) * FRAME_BYTES
        if self._shown != (offset, self.size):
            self.send('overlay-add', OVERLAY, 0, 0, str(self._path), offset,
                      'bgra', WIDTH, HEIGHT, STRIDE, *self.size)
            self._shown = (offset, self.size)

    def stop(self):
        if self.active:
            self.active = False
            self.send('overlay-remove', OVERLAY)

    def close(self):
        self.stop()
        if self._storage is not None:
            self._storage.cleanup()
            self._storage = None
