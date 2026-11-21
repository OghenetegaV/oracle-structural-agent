"""An original background bed for the demos: calm product-tech ambient, 96 BPM, D major.

Warm detuned pads on Dmaj7 - Bm9 - Gmaj7 - Asus2 (two bars each), a soft pluck arpeggio in eighths, a
sine sub bass on the roots, a shared reverb, and a fade in and out. No drums, so it sits under narration.
Written from scratch (numpy), so there is nothing to license.

    python demo/tools/make_music.py [seconds] [out.wav]
"""

from __future__ import annotations

import sys
import wave
from pathlib import Path

import numpy as np
from scipy.signal import butter, fftconvolve, sosfilt

SR = 48000
BPM = 96
BEAT = 60 / BPM
BAR = 4 * BEAT
RNG = np.random.default_rng(7)

# MIDI notes: (pad voicing, arpeggio notes, bass root)
CHORDS = [
    ([50, 57, 61, 64, 66], [62, 66, 69, 73, 76, 73, 69, 66], 38),   # Dmaj7(9)
    ([47, 54, 57, 61, 62], [59, 62, 66, 69, 73, 69, 66, 62], 35),   # Bm9
    ([43, 50, 54, 59, 62], [55, 59, 62, 66, 71, 66, 62, 59], 31),   # Gmaj7
    ([45, 52, 57, 59, 64], [57, 59, 64, 69, 71, 69, 64, 59], 33),   # Asus2
]


def hz(m: float) -> float:
    return 440.0 * 2 ** ((m - 69) / 12)


def env(n: int, a: float, r: float) -> np.ndarray:
    t = np.arange(n) / SR
    e = np.minimum(1.0, t / a) if a > 0 else np.ones(n)
    tail = np.clip((n / SR - t) / r, 0, 1)
    return e * tail


def pad(note: int, dur: float) -> np.ndarray:
    n = int(dur * SR)
    t = np.arange(n) / SR
    out = np.zeros(n)
    for det in (-0.09, 0.0, 0.08):            # three detuned voices, a few partials each (soft saw)
        f = hz(note + det)
        ph = RNG.uniform(0, 2 * np.pi)
        for k in range(1, 7):
            out += np.sin(2 * np.pi * f * k * t + ph * k) / (k ** 1.4)
    vib = 1 + 0.15 * np.sin(2 * np.pi * 0.23 * t + RNG.uniform(0, 6))
    return out * vib * env(n, 1.4, 1.6) / 9


def pluck(note: int, dur: float) -> np.ndarray:
    n = int(dur * SR)
    t = np.arange(n) / SR
    f = hz(note)
    tone = np.sin(2 * np.pi * f * t) + 0.35 * np.sin(2 * np.pi * 2 * f * t) * np.exp(-t * 9) + 0.12 * np.sin(2 * np.pi * 3 * f * t) * np.exp(-t * 14)
    return tone * np.exp(-t * 4.2) * np.minimum(1, t / 0.004)


def bass(note: int, dur: float) -> np.ndarray:
    n = int(dur * SR)
    t = np.arange(n) / SR
    f = hz(note)
    return (np.sin(2 * np.pi * f * t) + 0.18 * np.sin(2 * np.pi * 2 * f * t)) * env(n, 0.08, 0.5)


def add(buf: np.ndarray, sig: np.ndarray, at: float, gain: float, pan: float = 0.0) -> None:
    i = int(at * SR)
    j = min(len(buf), i + len(sig))
    if j <= i:
        return
    left, right = np.cos((pan + 1) * np.pi / 4), np.sin((pan + 1) * np.pi / 4)
    buf[i:j, 0] += sig[: j - i] * gain * left
    buf[i:j, 1] += sig[: j - i] * gain * right


def reverb(x: np.ndarray, secs: float = 3.2) -> np.ndarray:
    n = int(secs * SR)
    t = np.arange(n) / SR
    ir = RNG.standard_normal((n, 2)) * np.exp(-t * 6.5 / secs)[:, None]
    ir = sosfilt(butter(2, 5200, "low", fs=SR, output="sos"), ir, axis=0)
    ir /= np.sqrt((ir ** 2).sum(axis=0))
    return np.stack([fftconvolve(x[:, c], ir[:, c])[: len(x)] for c in range(2)], axis=1)


def render(seconds: float) -> np.ndarray:
    bars = int(np.ceil(seconds / BAR)) + 1
    buf = np.zeros((int((bars * BAR + 4) * SR), 2))
    for b in range(0, bars, 2):
        voicing, arp, root = CHORDS[(b // 2) % len(CHORDS)]
        at = b * BAR
        for k, m in enumerate(voicing):
            add(buf, pad(m, 2 * BAR + 0.8), at, 0.16, pan=(k - 2) * 0.28)
        add(buf, bass(root, 2 * BAR), at, 0.30)
        if b >= 2:                              # the arpeggio comes in after the first chord
            for s in range(16):
                vel = 0.55 + 0.25 * (s % 4 == 0) + RNG.uniform(-0.06, 0.06)
                add(buf, pluck(arp[s % 8], 1.2), at + s * BEAT / 2, 0.075 * vel, pan=0.35 * np.sin(s * 0.9))
    buf = sosfilt(butter(2, 30, "high", fs=SR, output="sos"), buf, axis=0)
    wet = reverb(buf)
    mix = 0.72 * buf + 0.55 * wet
    mix = mix[: int(seconds * SR)]
    n = len(mix)
    fade = np.ones(n)
    fi, fo = int(2.5 * SR), int(4.0 * SR)
    fade[:fi] = np.linspace(0, 1, fi) ** 2
    fade[-fo:] = np.linspace(1, 0, fo) ** 1.5
    mix *= fade[:, None]
    mix = np.tanh(mix * 1.1)                    # gentle glue
    return mix / np.max(np.abs(mix)) * 0.84     # about -1.5 dBFS peak


def click() -> np.ndarray:
    """A soft, short UI click for the cursor: a filtered tick with a little body."""
    n = int(0.06 * SR)
    t = np.arange(n) / SR
    tick = sosfilt(butter(2, [1800, 6000], "band", fs=SR, output="sos"), RNG.standard_normal(n)) * np.exp(-t * 260)
    body = np.sin(2 * np.pi * 1150 * t) * np.exp(-t * 90) * 0.5
    x = tick + body
    x = x / np.max(np.abs(x)) * 0.6
    return np.stack([x, x], axis=1)


def write(path: Path, audio: np.ndarray) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with wave.open(str(path), "wb") as w:
        w.setnchannels(2)
        w.setsampwidth(2)
        w.setframerate(SR)
        w.writeframes((audio * 32767).astype("<i2").tobytes())


def main() -> None:
    seconds = float(sys.argv[1]) if len(sys.argv) > 1 else 60
    out = Path(sys.argv[2]) if len(sys.argv) > 2 else Path(__file__).resolve().parents[1] / "public" / "music.wav"
    write(out, render(seconds))
    write(out.with_name("click.wav"), click())
    print(f"Wrote {out} ({seconds:.0f} s) and click.wav.")


if __name__ == "__main__":
    main()
