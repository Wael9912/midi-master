#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 Wael Abdalla — Midi Master
"""
One-bar drum fills played by real drummers, from the Groove MIDI Dataset (Magenta, Google LLC, CC BY 4.0;
Gillick, Roberts, Engel, Ilievski, Bamman, "Learning to Groove with Inverse Sequence Transformations", ICML 2019,
https://magenta.tensorflow.org/datasets/groove).

    python3 -I tools/gmd/gmd_fills.py <groove dir (with info.csv)> build/gmd_fills.json

Keeps the 4/4 fills that start on the downbeat and end inside the bar; maps the Roland TD-11 notes the dataset uses
to General MIDI (the table on the dataset page); keeps the drummer's own timing and dynamics. Output:
{"source": …, "fills": {"rock": [[[t, note, vel, dur], …], …], "funk": …}} with t / dur in beats.
"""
import csv
import json
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import smf  # noqa: E402

# TD-11 pitches → the GM drum notes Magenta maps them to.
REMAP = {22: 42, 26: 46, 58: 43, 40: 38, 50: 48, 52: 49, 55: 49, 59: 51, 37: 37}


def main(root, dst):
    out = {}
    kept = dropped = 0
    for r in csv.DictReader(open(os.path.join(root, "info.csv"))):
        if r["beat_type"] != "fill" or r["time_signature"] != "4-4":
            continue
        ppq, notes, _ = smf.read(os.path.join(root, r["midi_filename"]))
        if not notes:
            continue
        ev = [[round(t / ppq, 4), REMAP.get(n, n), v, round(max(0.05, d / ppq), 4)] for t, ch, n, v, d in notes]
        first, last = ev[0][0], ev[-1][0]
        if first > 0.1 or last >= 3.98 or len(ev) < 4:
            dropped += 1
            continue
        # A note a hair before the downbeat belongs to it.
        for e in ev:
            e[0] = max(0.0, e[0])
        genre = r["style"].split("/")[0]
        out.setdefault(genre, []).append(ev)
        kept += 1
    json.dump({"source": "Groove MIDI Dataset v1.0.0 (Google LLC), CC BY 4.0, fills only, TD-11 notes mapped to GM", "fills": out},
              open(dst, "w"), separators=(",", ":"))
    print(f"{dst}: {kept} fills kept ({dropped} dropped):", {k: len(v) for k, v in sorted(out.items())})


if __name__ == "__main__":
    main(sys.argv[1], sys.argv[2])
