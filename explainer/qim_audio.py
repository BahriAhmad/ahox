"""Soundtrack lembut untuk qim_pipeline (95 detik): pad + arpeggio + bunyi halus (tanpa noise/whoosh).
Jalankan: ../.venv/bin/python qim_audio.py -> qim_pipeline_audio.m4a"""
import subprocess
import wave

import numpy as np

SR, DUR = 44100, 95.0
N = int(SR * DUR)
mix = np.zeros(N)


def note(m):
    return 440.0 * 2 ** ((m - 69) / 12)


def add(sig, at, g):
    i = int(at * SR)
    j = min(N, i + len(sig))
    mix[i:j] += g * sig[: j - i]


def tone(f, dur, d=0.2, a=0.01):
    t = np.arange(int(dur * SR)) / SR
    return np.sin(2 * np.pi * f * t) * np.minimum(t / a, 1) * np.exp(-t / d)


def bell(m, dur=1.2):  # nada lonceng lembut: dasar + oktaf tipis
    return tone(note(m), dur, d=0.45, a=0.02) + 0.3 * tone(note(m + 12), dur, d=0.3, a=0.02)


def swell(m=76):  # pengganti whoosh: dua nada, attack pelan
    t = np.arange(int(1.4 * SR)) / SR
    e = np.minimum(t / 0.3, 1) * np.exp(-t / 0.6)
    return (np.sin(2 * np.pi * note(m) * t) + 0.6 * np.sin(2 * np.pi * note(m + 7) * t)) * e * 0.5


def chime(ms=(84, 91)):
    out = np.zeros(int((1.25 + 0.12 * len(ms)) * SR))
    for k, m in enumerate(ms):
        s = bell(m, 1.2)
        i = int(k * 0.12 * SR)
        out[i:i + len(s)] += s
    return out


def tick(f=1800):
    return tone(f, 0.06, d=0.015, a=0.002)


# musik: Am, C, G, F, C (sesuai 5 adegan)
starts = [0, 15, 32, 50, 70, 95]
chords = [[57, 60, 64], [60, 64, 67], [55, 59, 62], [53, 57, 60], [60, 64, 67]]
for k, ch in enumerate(chords):
    a, b = starts[k], starts[k + 1]
    n = int((b - a + 1.5) * SR)
    t = np.arange(n) / SR
    fade = np.clip(np.minimum(t / 1.5, (b - a + 1.5 - t) / 1.5), 0, 1)
    pad = sum(np.sin(2 * np.pi * note(m - 12) * t) + 0.25 * np.sin(2 * np.pi * note(m) * t * 1.003) for m in ch)
    add(pad * fade * (0.85 + 0.15 * np.sin(2 * np.pi * 0.12 * t)), max(0, a - 0.75), 0.05)
    for j, at in enumerate(np.arange(a, b, 0.36)):
        add(tone(note(ch[j % 3] + 12 + (12 if (j // 3) % 2 else 0)), 0.4, d=0.12), at, 0.03)

EV = [
    # adegan 1
    (0.8, swell(), .35), *[(2.5 + k * .1, tick(1500 + 60 * k), .12) for k in range(12)], (6.0, chime((79, 86)), .25),
    (8.5, swell(72), .3), (10.0, bell(84), .35),
    # adegan 2 (15)
    (15.0, swell(), .3), (15.8, tick(), .3), (18.5, tick(), .3), (21.5, tick(), .3), (24.5, chime(), .35),
    (25.5, bell(72), .3),
    # adegan 3 (32)
    (32.0, swell(), .3), (32.5, bell(76), .25), (33.5, tick(), .3), (36.5, tick(), .3), (39.5, tick(), .3),
    (42.5, chime(), .35), (43.5, bell(79), .3), (45.5, tick(2200), .25),
    # adegan 4 (50)
    (50.0, swell(), .3), *[(53.0 + k * .25, tick(1400 + 50 * k), .1) for k in range(16)], (57.5, swell(79), .3),
    (59.0, chime((76, 83)), .25), (64.0, tick(2400), .4), (66.0, chime(), .3),
    # adegan 5 (70)
    (70.0, swell(), .3), (70.8, swell(72), .3), (73.0, swell(79), .3), (75.0, bell(81), .25), (77.0, tick(), .3),
    (78.5, tick(), .3), (80.5, chime(), .35), *[(83.2 + k * .12, tick(1600 + 40 * k), .1) for k in range(12)],
    (84.5, tick(), .3), *[(87.0 + k * .18, tick(2000), .15) for k in range(19)], (90.8, chime((72, 76, 79, 84)), .45),
]
for at, s, g in EV:
    add(np.asarray(s, float), at, g)

t_all = np.arange(N) / SR
mix *= np.minimum(1, (DUR - t_all) / 2.5)
mix /= np.abs(mix).max() / 0.89
with wave.open("qim_pipeline_audio.wav", "wb") as w:
    w.setnchannels(1)
    w.setsampwidth(2)
    w.setframerate(SR)
    w.writeframes((mix * 32767).astype(np.int16).tobytes())
subprocess.run(["ffmpeg", "-y", "-loglevel", "error", "-i", "qim_pipeline_audio.wav", "-c:a", "aac", "-b:a", "128k",
                "qim_pipeline_audio.m4a"], check=True)
print("ok")
