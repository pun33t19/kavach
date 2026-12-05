"""Call noise and a phone line, in plain Python (no numpy).

Audio here is mono float samples in [-1, 1] at 8 kHz, the phone-line rate, until `PhoneLine`
upsamples to the 16 kHz PCM16 that the voice gateway takes. All noise is generated here: shaped
random noise, tones, and our own synthetic voices. No recordings are downloaded.
"""

import math
import random
from array import array

RATE = 8000  # Hz: narrowband telephony
FRAME = 800  # samples per 100 ms frame at 8 kHz


# --- conversions --------------------------------------------------------------------------------


def from_pcm16(data: bytes) -> array:
    pcm = array("h")
    pcm.frombytes(data)
    return array("f", (s / 32768 for s in pcm))


def to_pcm16(samples) -> bytes:
    return array("h", (int(max(-1.0, min(1.0, x)) * 32767) for x in samples)).tobytes()


def rms(samples) -> float:
    return math.sqrt(sum(x * x for x in samples) / len(samples)) if len(samples) else 0.0


def speech_rms(samples) -> float:
    """RMS over the 20 ms frames that hold speech (within 30 dB of the loudest), not the pauses."""
    size = RATE // 50
    frames = [samples[i : i + size] for i in range(0, len(samples) - size + 1, size)]
    levels = [rms(f) for f in frames]
    if not levels:
        return 0.0
    floor = max(levels) * 10 ** (-30 / 20)
    active = [lv for lv in levels if lv >= floor]
    return math.sqrt(sum(lv * lv for lv in active) / len(active))


def noise_gain(speech_level: float, noise_level: float, snr_db: float) -> float:
    """Scale for the noise so that 20*log10(speech / noise) equals snr_db."""
    if noise_level == 0:
        return 0.0
    return speech_level / (noise_level * 10 ** (snr_db / 20))


def normalize(samples, peak: float = 0.5) -> array:
    top = max((abs(x) for x in samples), default=0.0) or 1.0
    return array("f", (x * peak / top for x in samples))


# --- filters and the phone line -----------------------------------------------------------------


class Biquad:
    """Second-order filter (RBJ audio-EQ cookbook), keeping its state between calls."""

    def __init__(self, kind: str, freq: float, q: float = 0.7071, rate: int = RATE):
        w = 2 * math.pi * freq / rate
        alpha, cos = math.sin(w) / (2 * q), math.cos(w)
        if kind == "lowpass":
            b = ((1 - cos) / 2, 1 - cos, (1 - cos) / 2)
        elif kind == "highpass":
            b = ((1 + cos) / 2, -(1 + cos), (1 + cos) / 2)
        else:
            raise ValueError(kind)
        a0 = 1 + alpha
        self.b = tuple(x / a0 for x in b)
        self.a = (-2 * cos / a0, (1 - alpha) / a0)
        self.z1 = self.z2 = 0.0

    def process(self, xs) -> list[float]:
        (b0, b1, b2), (a1, a2) = self.b, self.a
        z1, z2, out = self.z1, self.z2, []
        for x in xs:
            y = b0 * x + z1
            z1 = b1 * x - a1 * y + z2
            z2 = b2 * x - a2 * y
            out.append(y)
        self.z1, self.z2 = z1, z2
        return out


def mulaw(x: float) -> float:
    """G.711 mu-law round trip: 8-bit companding, as on a digital phone network."""
    x = max(-1.0, min(1.0, x))
    y = math.copysign(math.log1p(255 * abs(x)) / math.log1p(255), x)
    q = round(y * 127) / 127
    return math.copysign((256 ** abs(q) - 1) / 255, q)


class PhoneLine:
    """300-3400 Hz band (two 2nd-order high-passes and low-passes), mu-law, then 8 -> 16 kHz."""

    def __init__(self):
        self.filters = [
            Biquad("highpass", 300),
            Biquad("highpass", 300),
            Biquad("lowpass", 3400),
            Biquad("lowpass", 3400),
        ]
        self.last = 0.0

    def process(self, frame) -> bytes:
        xs = list(frame)
        for f in self.filters:
            xs = f.process(xs)
        out = []
        for x in (mulaw(v) for v in xs):
            out.append((self.last + x) / 2)  # linear interpolation for the in-between sample
            out.append(x)
            self.last = x
        return to_pcm16(out)


# --- noise beds ---------------------------------------------------------------------------------


def _pink(n: int, rng: random.Random) -> list[float]:
    """Pink-ish noise (Paul Kellet's economy filter on white noise): a hiss with more low end."""
    b0 = b1 = b2 = 0.0
    out = []
    for _ in range(n):
        w = rng.uniform(-1, 1)
        b0 = 0.99765 * b0 + w * 0.0990460
        b1 = 0.96300 * b1 + w * 0.2965164
        b2 = 0.57000 * b2 + w * 1.0526913
        out.append(b0 + b1 + b2 + w * 0.1848)
    return out


def _brown(n: int, rng: random.Random) -> list[float]:
    """Brown noise (leaky integrated white noise): traffic rumble."""
    y, out = 0.0, []
    for _ in range(n):
        y = 0.998 * y + rng.uniform(-1, 1) * 0.05
        out.append(y)
    return out


def _tone(freqs, seconds: float, level: float) -> list[float]:
    n = int(seconds * RATE)
    attack = max(1, int(0.02 * RATE))
    out = []
    for i in range(n):
        env = min(1.0, i / attack, (n - i) / attack)
        out.append(level * env * sum(math.sin(2 * math.pi * f * i / RATE) for f in freqs))
    return out


def _add(bed: list[float], clip, at: int, gain: float = 1.0) -> None:
    for i, x in enumerate(clip):
        j = at + i
        if j >= len(bed):
            break
        bed[j] += gain * x


def street(seconds: float, rng: random.Random) -> array:
    """Traffic rumble with passing vehicles, a hiss, and a horn every 6-15 s."""
    n = int(seconds * RATE)
    rumble, hiss = normalize(_brown(n, rng), 1.0), normalize(_pink(n, rng), 1.0)
    bed = []
    phase = rng.uniform(0, 6.3)
    for i in range(n):
        passing = 0.65 + 0.35 * math.sin(phase + 2 * math.pi * i / (RATE * 7.0))
        bed.append(0.8 * passing * rumble[i] + 0.25 * hiss[i])
    at = int(rng.uniform(2, 6) * RATE)
    while at < n:
        horn = _tone(
            (rng.choice((392, 415, 440)), rng.choice((494, 523, 554))), rng.uniform(0.3, 0.7), 0.5
        )
        _add(bed, horn, at)
        at += int(rng.uniform(6, 15) * RATE)
    return normalize(bed)


def _speech_stream(n: int, clips: list, rng: random.Random) -> list[float]:
    """One voice talking on and on: random clips with short gaps, until n samples."""
    out: list[float] = []
    while len(out) < n:
        out.extend(rng.choice(clips))
        out.extend([0.0] * int(rng.uniform(0.2, 0.8) * RATE))
    return out[:n]


def babble(seconds: float, clips: list, rng: random.Random, voices: int = 5) -> array:
    """A busy branch: several synthetic voices talking at once, a little apart."""
    n = int(seconds * RATE)
    bed = [0.0] * n
    for _ in range(voices):
        stream = _speech_stream(n, clips, rng)
        gain = rng.uniform(0.5, 1.0)
        for i in range(n):
            bed[i] += gain * stream[i]
    return normalize(bed)


def tv(seconds: float, clips: list, rng: random.Random) -> array:
    """A TV in the room: one presenter's voice over a simple music bed (chords and a beat)."""
    n = int(seconds * RATE)
    voice = normalize(_speech_stream(n, clips, rng), 1.0)
    scale = (220.0, 246.9, 277.2, 293.7, 329.6, 370.0, 415.3, 440.0)
    music = [0.0] * n
    step = 2 * RATE
    for start in range(0, n, step):
        root = rng.randrange(0, 4)
        chord = (scale[root], scale[root + 2], scale[root + 4])
        _add(music, _tone(chord, 2.0, 0.15), start)
    beat = [
        0.6 * math.exp(-i / (0.05 * RATE)) * math.sin(2 * math.pi * 90 * i / RATE)
        for i in range(int(0.15 * RATE))
    ]
    for start in range(0, n, RATE // 2):
        _add(music, beat, start)
    music = normalize(music, 1.0)
    return normalize([voice[i] + 0.45 * music[i] for i in range(n)])
