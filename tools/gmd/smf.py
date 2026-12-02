# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 Wael Abdalla — Midi Master
"""A small Standard MIDI File reader: (ppq, [(tick, channel, note, velocity, duration_ticks)], tempo_us)."""
import struct


def _vlq(b, i):
    v = 0
    while True:
        c = b[i]
        i += 1
        v = (v << 7) | (c & 0x7F)
        if not c & 0x80:
            return v, i


def read(path):
    b = open(path, "rb").read()
    assert b[:4] == b"MThd"
    fmt, ntrk, ppq = struct.unpack(">HHH", b[8:14])
    i = 8 + struct.unpack(">I", b[4:8])[0]
    notes, tempo = [], 500000
    for _ in range(ntrk):
        assert b[i:i + 4] == b"MTrk"
        end = i + 8 + struct.unpack(">I", b[i + 4:i + 8])[0]
        i += 8
        t, status, on = 0, 0, {}
        while i < end:
            d, i = _vlq(b, i)
            t += d
            c = b[i]
            if c & 0x80:
                status = c
                i += 1
            if status == 0xFF:
                typ = b[i]
                ln, i = _vlq(b, i + 1)
                if typ == 0x51:
                    tempo = (b[i] << 16) | (b[i + 1] << 8) | b[i + 2]
                i += ln
            elif status in (0xF0, 0xF7):
                ln, i = _vlq(b, i)
                i += ln
            else:
                hi = status & 0xF0
                ch = status & 0x0F
                n = 1 if hi in (0xC0, 0xD0) else 2
                data = b[i:i + n]
                i += n
                if hi == 0x90 and data[1] > 0:
                    on[(ch, data[0])] = (t, data[1])
                elif hi == 0x80 or (hi == 0x90 and data[1] == 0):
                    s = on.pop((ch, data[0]), None)
                    if s:
                        notes.append((s[0], ch, data[0], s[1], t - s[0]))
        for (ch, n), (st, v) in on.items():
            notes.append((st, ch, n, v, ppq // 4))
        i = end
    notes.sort()
    return ppq, notes, tempo
