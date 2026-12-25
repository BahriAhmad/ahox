"""Sintesis soundtrack explainer AHOX (120 detik): pad ambient + arpeggio + efek suara sinkron adegan.
Jalankan: ../.venv/bin/python make_audio.py  -> ahox_audio.wav + ahox_audio.m4a"""
import subprocess
import wave

import numpy as np

SR = 44100
DUR = 120.0
N = int(SR * DUR)
rng = np.random.default_rng(3)
mix = np.zeros(N)
t_all = np.arange(N) / SR


def note(midi):
    return 440.0 * 2 ** ((midi - 69) / 12)


def add(sig, at, gain=1.0):
    i = int(at * SR)
    j = min(N, i + len(sig))
    mix[i:j] += gain * sig[: j - i]


def env(n, a=0.005, d=None):
    e = np.ones(n)
    k = max(1, int(a * SR))
    e[:k] = np.linspace(0, 1, k)
    if d:
        e *= np.exp(-np.arange(n) / (d * SR))
    return e


def tone(f, dur, d=0.2, a=0.005):
    t = np.arange(int(dur * SR)) / SR
    return np.sin(2 * np.pi * f * t) * env(len(t), a, d)


def lowpass(x, alpha):
    y = np.empty_like(x)
    acc = 0.0
    for i, v in enumerate(x):  # IIR 1 kutub, cukup cepat untuk potongan pendek
        acc += alpha * (v - acc)
        y[i] = acc
    return y


# ---------------- musik: pad akor per adegan + arpeggio pluck
scenes = [0, 15, 30, 45, 65, 85, 105, 120]
chords = [[57, 60, 64], [60, 64, 67], [52, 55, 59], [53, 57, 60], [55, 59, 62], [50, 53, 57], [48, 52, 55]]  # Am C Em F G Dm C
for k, ch in enumerate(chords):
    a, b = scenes[k], scenes[k + 1]
    n = int((b - a + 1.5) * SR)
    t = np.arange(n) / SR
    fade = np.minimum(1, np.minimum(t / 1.5, (b - a + 1.5 - t) / 1.5)).clip(0)
    lfo = 0.8 + 0.2 * np.sin(2 * np.pi * 0.15 * t)
    pad = sum(np.sin(2 * np.pi * note(m - 12) * t) + 0.3 * np.sin(2 * np.pi * note(m) * t * 1.003) for m in ch)
    add(pad * fade * lfo, max(0, a - 0.75), 0.05)
    step = 0.3  # seperdelapan pada 100 bpm
    for j, at in enumerate(np.arange(a, b, step)):
        m = ch[j % 3] + (12 if (j // 3) % 2 else 0)
        add(tone(note(m + 12), 0.35, d=0.12), at, 0.035)

# ---------------- efek suara
def whoosh(dur=0.9, up=True):
    """Transisi halus (bukan noise): dua nada sinus lembut, attack pelan lalu memudar."""
    n = int(max(dur, 1.2) * SR)
    t = np.arange(n) / SR
    e = np.minimum(t / 0.25, 1) * np.exp(-t / 0.6)
    f1, f2 = (note(76), note(83)) if up else (note(72), note(67))
    return (np.sin(2 * np.pi * f1 * t) + 0.6 * np.sin(2 * np.pi * f2 * t)) * e * 0.5


def blip(f=880):
    return tone(f, 0.12, d=0.04)


def chime():
    gap = int(0.12 * SR)
    return np.pad(tone(note(84), 0.8, d=0.25), (0, gap)) + np.pad(tone(note(91), 0.8, d=0.3), (gap, 0))


def error():
    t = np.arange(int(0.4 * SR)) / SR
    return np.sign(np.sin(2 * np.pi * 160 * t)) * 0.5 * (np.sin(2 * np.pi * 168 * t) > -0.2) * env(len(t), 0.005, 0.15)


def glitch(dur=0.3):
    n = int(dur * SR)
    hold = np.repeat(rng.uniform(-1, 1, n // 300 + 1), 300)[:n]
    return hold * env(n, 0.002, 0.12) * 0.6


def snip():
    c = rng.standard_normal(int(0.03 * SR)) * env(int(0.03 * SR), 0.001, 0.008)
    return np.concatenate([c, np.zeros(int(0.07 * SR)), c])


def thud():
    out = tone(90, 0.35, d=0.1, a=0.002) * 1.4
    b = blip(1600) * 0.3
    out[:len(b)] += b
    return out


def sparkle():
    out = np.zeros(int(0.9 * SR))
    for k in range(6):
        s = tone(rng.uniform(2000, 4000), 0.25, d=0.06)
        i = int(k * 0.11 * SR)
        out[i:i + len(s)] += s
    return out


def bigchime():
    out = np.zeros(int(2.6 * SR))
    for k, m in enumerate([72, 76, 79, 84]):
        s = tone(note(m), 2.2, d=0.7)
        i = int(k * 0.09 * SR)
        out[i:i + len(s)] += s
    return out


SFX = [
    # adegan 1
    (2.4, snip(), .5), (4.8, glitch(), .35), (5.6, blip(660), .3), (6.2, blip(740), .3), (6.8, blip(830), .3),
    (8.4, whoosh(2.2), .35), (10.2, glitch(.4), .45), (11.8, tone(note(57), 1.2, d=.5), .25),
    # adegan 2
    (15.0, whoosh(), .3), (16.2, sparkle(), .25), (21.2, blip(), .3), (22.6, blip(988), .3), (24.0, blip(1047), .3),
    (26.0, chime(), .4),
    # adegan 3
    (30.0, whoosh(), .3), (32.1, blip(1200), .3), (34.4, whoosh(1.8), .35), (37.4, error(), .35),
    (38.2, whoosh(1.8), .3), (41.0, chime(), .4),
    # adegan 4
    (45.0, whoosh(), .3), (47.6, blip(523), .3), (49.6, blip(392), .35), (52.3, blip(523), .25), (54.5, blip(659), .35),
    (57.4, sparkle(), .2),
    # adegan 5
    (65.0, whoosh(), .3), (67.4, whoosh(1.6, up=False), .4), (71.0, sparkle(), .25),
    *[(77.0 + k * .35, blip(700 + 80 * k), .3) for k in range(5)],
    # adegan 6
    (85.0, whoosh(), .3), (89.0, thud(), .5), (96.5, chime(), .4), (99.5, error(), .35),
    # adegan 7
    (105.0, whoosh(), .3), (106.2, whoosh(1.2), .2), (108.6, whoosh(1.2), .2), (110.0, error(), .2),
    (111.8, whoosh(1.2), .2), (115.4, bigchime(), .45),
]
for at, sig, g in SFX:
    add(np.asarray(sig, float), at, g)

mix *= np.minimum(1, (DUR - t_all) / 2.5)  # fade out 2,5 detik terakhir
mix /= np.abs(mix).max() / 0.89
pcm = (mix * 32767).astype(np.int16)
with wave.open("ahox_audio.wav", "wb") as w:
    w.setnchannels(1)
    w.setsampwidth(2)
    w.setframerate(SR)
    w.writeframes(pcm.tobytes())
subprocess.run(["ffmpeg", "-y", "-loglevel", "error", "-i", "ahox_audio.wav", "-c:a", "aac", "-b:a", "128k",
                "ahox_audio.m4a"], check=True)
print("ok", len(pcm) / SR, "detik")
