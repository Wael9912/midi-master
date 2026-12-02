#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 Wael Abdalla — Midi Master
"""
Cuts a recording of separate notes (one after another, with gaps) into one WAV per note and names each by its
measured pitch: <prefix>_<midi>_<cents>.wav. Prints a table.

    python3 -I tools/sfbuild/split_notes.py <in audio> <out dir> <prefix> [gap_db=-45] [min_gap_s=0.08]
"""
import math
import os
import sys
import wave

import numpy as np

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from build_bank import decode, estimate_f0  # noqa: E402


def write_wav(path, x, rate):
    d = np.clip(np.round(x * 32767), -32768, 32767).astype("<i2")
    with wave.open(path, "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(rate)
        w.writeframes(d.tobytes())


def main(src, out, prefix, gap_db=-45.0, min_gap=0.08):
    x, rate = decode(src)
    hop = int(0.005 * rate)
    n = len(x) // hop
    env = np.array([np.sqrt(np.mean(x[i * hop:(i + 1) * hop] ** 2)) for i in range(n)])
    peak = env.max()
    loud = env > peak * 10 ** (gap_db / 20)
    # Onsets: rises in the envelope after a quiet run, or strong jumps (notes that touch each other).
    segs = []
    i = 0
    while i < n:
        if loud[i]:
            j = i
            quiet = 0
            while j < n and quiet < int(min_gap / 0.005):
                quiet = quiet + 1 if not loud[j] else 0
                j += 1
            segs.append((i, j - quiet))
            i = j
        else:
            i += 1
    os.makedirs(out, exist_ok=True)
    rows = []
    for k, (a, b) in enumerate(segs):
        s = x[max(0, a * hop - hop):min(len(x), b * hop + hop)]
        if len(s) < 0.15 * rate:
            continue
        f0 = estimate_f0(s, rate)
        if not f0:
            print(f"  segment {k}: no pitch ({len(s) / rate:.2f}s)")
            continue
        exact = 69 + 12 * math.log2(f0 / 440)
        midi = int(round(exact))
        cents = int(round((exact - midi) * 100))
        name = f"{prefix}_{midi:03d}_{cents:+03d}.wav"
        write_wav(os.path.join(out, name), s, rate)
        rows.append((k, a * hop / rate, len(s) / rate, f0, midi, cents, name))
    for r in rows:
        print(f"{r[0]:3d} at {r[1]:6.2f}s len {r[2]:5.2f}s f0 {r[3]:7.2f} Hz  midi {r[4]} ({'C C# D D# E F F# G G# A A# B'.split()[r[4] % 12]}{r[4] // 12 - 1}) {r[5]:+d}c  {r[6]}")
    print(f"{len(rows)} notes")


if __name__ == "__main__":
    a = sys.argv[1:]
    main(a[0], a[1], a[2], float(a[3]) if len(a) > 3 else -45.0, float(a[4]) if len(a) > 4 else 0.08)
