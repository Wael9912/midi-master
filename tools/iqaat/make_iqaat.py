#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 Wael Abdalla — Midi Master
"""
The Arabic iqa'at as percussion styles (format mm-events-1c, group "arabic"):

    python3 -I tools/iqaat/make_iqaat.py app/src/main/assets/iqaat_styles.json

Each rhythm is its standard dum / tak cycle as published (no invented patterns):
  • rythm.organology.net/rhythms ("Iqa'at — an Arabic rhythm trainer"), cross-checked with
  • Wikipedia "Maqsoum", "Baladi", "Dumbek rhythms" (Ayyoub), Maqam World (maqamworld.com/en/iqaa), and
    David Buley, "Drum grooves 1: Middle East" (Laurentian University).
The cycle is played by the darbuka (dum / tak / ka). Main B adds the riq on the pulse and light "ka" strokes in the
rests, the way a darbuka player keeps the time going; the fill is a tak-ka roll into the next dum; the ending is the
cycle's first half and a final dum. The other parts of an arranger style (bass, chords) are left out on purpose: these
rhythms are for playing the melody over them (whole keyboard + oud, qanun, ney…).
"""
import json
import sys

# Notes of the Midi Master Arabic percussion kit (and close General MIDI fallbacks in other banks).
DUM, TAK, KA, RIQ, DAF = 63, 60, 61, 54, 64

# name, Arabic name, meter (num, den), default tempo, pattern (one token per subdivision), subdivisions per beat.
# Tokens: D dum · T tak · k ka (light tak) · - rest. "|" only separates half-cycles for reading.
RHYTHMS = [
    ("Maqsum", "مقسوم", (4, 4), 104, "D T - T D - T -", 2),
    ("Baladi", "بلدي", (4, 4), 100, "D D - T D - T -", 2),
    ("Saidi", "صعيدي", (4, 4), 112, "D T - D D - T -", 2),
    ("Masmudi Saghir", "مصمودي صغير", (4, 4), 96, "D - D - T k T - | D - - - T - - -", 4),
    ("Masmudi Kabir", "مصمودي كبير", (8, 4), 84, "D - D - T k T k | D - T k T - - -", 2),
    ("Wahda", "وحدة", (4, 4), 92, "D - - T - - T -", 2),
    ("Wahda Kabira", "وحدة كبيرة", (8, 4), 84, "D - - T - - T - | D - - - T - - -", 2),
    ("Malfuf", "ملفوف", (2, 4), 132, "D - - T - - T -", 4),
    ("Ayyub", "أيوب", (2, 4), 126, "D - D T", 2),
    ("Karachi", "كراتشي", (2, 4), 118, "T - T D", 2),
    ("Ciftetelli", "شفتتلي", (8, 4), 88, "D - T T - T T - D - D - T - - -", 2),
    ("Zaffa", "زفة", (4, 4), 100, "D - T k T - T - | D - T - T - - -", 4),
    ("Haja'", "هجع", (4, 4), 96, "D - T T T - T T", 2),
]

VEL = {"D": 112, "T": 96, "k": 62}


def tokens(p):
    return [t for t in p.replace("|", " ").split() if t]


def humanise(v, i):
    # A fixed, small variation so repeats are not machine-identical (deterministic: same file every build).
    return max(1, min(127, v + ((i * 37) % 9) - 4))


def cycle_events(toks, sub, beats_offset, track, light_fills=False):
    ev = []
    step = 1.0 / sub
    for i, t in enumerate(toks):
        at = beats_offset + i * step
        if t in VEL:
            note = {"D": DUM, "T": TAK, "k": KA}[t]
            ev.append([track, at, note, humanise(VEL[t], i), step * 0.9])
        elif light_fills and t == "-":
            # Keep the time moving: a light ka on rests that follow a stroke.
            ev.append([track, at, KA, humanise(48, i), step * 0.9])
    return ev


def style(name, ar, meter, tempo, pattern, sub):
    toks = tokens(pattern)
    num, den = meter
    beats_per_bar = num * 4 / den
    cycle_beats = len(toks) / sub
    cycles_per_bar = max(1, round(beats_per_bar / cycle_beats))
    bar_beats = cycle_beats * cycles_per_bar  # a cycle longer than a bar (8/4 written as 2 bars of 4/4) stays one bar
    if abs(bar_beats - beats_per_bar) > 1e-6:
        beats_per_bar = bar_beats
    tracks = [
        {"name": "Darbuka", "role": "drums", "channel": 9, "transpose": "none"},
        {"name": "Riq", "role": "perc", "channel": 10, "transpose": "none"},
    ]

    def bars_of(n, fills=False, riq=False):
        ev = []
        for b in range(n):
            for c in range(cycles_per_bar):
                off = b * bar_beats + c * cycle_beats
                ev += cycle_events(toks, sub, off, 0, light_fills=fills)
            if riq:
                steps = int(round(bar_beats * 2))
                for s in range(steps):
                    at = b * bar_beats + s * 0.5
                    on_dum = any(abs(e[1] - at) < 1e-6 and e[2] == DUM for e in ev)
                    # The riq's strong stroke on the dums (its loud sample layer), light jingles between.
                    ev.append([1, at, RIQ, humanise(110 if on_dum else 84 if s % 2 == 0 else 60, s), 0.45])
        return ev

    main_bars = 2 if bar_beats <= 2 else 1
    main_a = bars_of(main_bars)
    main_b = bars_of(main_bars, fills=True, riq=True)
    # Fill: the first half of the cycle, then a tak-ka roll in 16ths with rising strength.
    fill = []
    half = bar_beats / 2
    fill += [e for e in bars_of(1) if e[1] < half]
    n = int(round(half * 4))
    for i in range(n):
        fill.append([0, half + i * 0.25, TAK if i % 2 == 0 else KA, min(120, 60 + i * 60 // max(1, n - 1)), 0.22])
    # Intro: one bar of the plain cycle with the riq; ending: half a cycle, then a long dum and a riq shake.
    intro = bars_of(1, riq=True)
    ending = [e for e in bars_of(1) if e[1] < half] + [[0, half, DUM, 118, 1.0], [1, half, RIQ, 118, 1.0], [1, half + 0.25, 58, 90, 1.0]]

    def part(ev, bars):
        ev.sort(key=lambda e: e[1])
        return {"bars": bars, "events": ev}

    meter_out = [num, den] if abs(num * 4 / den - bar_beats) < 1e-6 else [int(round(bar_beats)), 4]
    return {
        "id": "iqa:" + name.lower().replace(" ", "-").replace("'", ""),
        "name": name, "nameAr": ar, "group": "arabic", "category": "Iqa'at",
        "tempo": tempo, "meter": meter_out, "tracks": tracks,
        "parts": {"intro": part(intro, 1), "mainA": part(main_a, main_bars), "mainB": part(main_b, main_bars),
                  "fillA": part(fill, 1), "fillB": part([e[:] for e in fill], 1), "ending": part(ending, 1)},
    }


def compact(st):
    def num(x):
        s = f"{x:.3f}".rstrip("0").rstrip(".")
        return s if s not in ("", "-0") else "0"
    out = {k: v for k, v in st.items() if k != "parts"}
    out["parts"] = {k: {"bars": p["bars"], "ev": ";".join(f"{e[0]} {num(e[1])} {e[2]} {e[3]} {num(e[4])}" for e in p["events"])}
                    for k, p in st["parts"].items()}
    return out


def main(dst):
    styles = [compact(style(*r)) for r in RHYTHMS]
    with open(dst, "w") as f:
        json.dump({"format": "mm-events-1c", "source": "Standard iqa'at cycles (see tools/iqaat/make_iqaat.py)", "styles": styles},
                  f, ensure_ascii=False, separators=(",", ":"))
    print(f"{dst}: {len(styles)} iqa'at")


if __name__ == "__main__":
    main(sys.argv[1])
