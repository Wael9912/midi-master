#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 Wael Abdalla — Midi Master
"""
Where an MMA groove has no fill of its own (mma2style marks the fill it made itself as "generated"), the drums of
that fill become a one-bar fill played by a real drummer of the matching genre, from the Groove MIDI Dataset
(tools/gmd/gmd_fills.py, CC BY 4.0). The bass / chord parts of the bar stay. Only 4/4 styles (the dataset's fills are
4/4). The choice is fixed per style (a hash of its id), so every build gives the same library.

    python3 -I tools/mma2style/add_human_fills.py build/mma_styles_full.json build/gmd_fills.json build/mma_styles_human.json
"""
import json
import statistics
import sys
import zlib

GENRES = {
    "Rock & Pop": ["rock", "pop", "punk"],
    "Ballad": ["soul", "pop", "gospel"],
    "Jazz & Swing": ["jazz", "neworleans"],
    "Latin": ["latin", "afrocuban"],
    "Blues & Soul": ["soul", "funk", "gospel"],
    "Country & Folk": ["country", "rock"],
    "Dance": ["funk", "hiphop"],
    "World": ["afrocuban", "reggae", "latin"],
    "Other": ["rock", "funk"],
}
SOFT = {"Ballad": 0.8}


def main(src, fills_path, dst):
    pack = json.load(open(src))
    fills = json.load(open(fills_path))["fills"]
    changed = 0
    for st in pack["styles"]:
        if list(st.get("meter", [4, 4])) != [4, 4]:
            continue
        genres = [g for g in GENRES.get(st.get("category", "Other"), ["rock"]) if fills.get(g)]
        if not genres:
            continue
        drum_tracks = {i for i, t in enumerate(st["tracks"]) if t["role"] in ("drums", "perc")}
        main_v = [e[3] for e in st["parts"]["mainA"]["events"] if e[0] in drum_tracks]
        level = statistics.median(main_v) if main_v else 90
        for part in ("fillA", "fillB"):
            if "generated" not in str(st.get("sections", {}).get(part, "")):
                continue
            h = zlib.crc32((st["id"] + part).encode())
            genre = genres[h % len(genres)]
            pick = fills[genre][(h // 7) % len(fills[genre])]
            gmd_v = statistics.median(e[2] for e in pick)
            scale = level / gmd_v * SOFT.get(st.get("category"), 1.0)
            if "Drummer" not in [t["name"] for t in st["tracks"]]:
                st["tracks"].append({"name": "Drummer", "role": "drums", "channel": 9, "transpose": "none"})
            dt = [t["name"] for t in st["tracks"]].index("Drummer")
            p = st["parts"][part]
            bar = 4.0
            keep = [e for e in p["events"] if e[0] not in drum_tracks]
            human = [[dt, round(e[0], 3), e[1], max(1, min(127, int(round(e[2] * scale)))), min(e[3], bar - e[0])] for e in pick if e[0] < bar]
            # One bar of fill: when the generated fill was longer, its earlier bars keep the groove's drums.
            bars = p["bars"]
            if bars > 1:
                start = (bars - 1) * bar
                keep = [e for e in p["events"] if e[0] not in drum_tracks or e[1] < start]
                human = [[e[0], e[1] + start, e[2], e[3], e[4]] for e in human]
            p["events"] = sorted(keep + human, key=lambda e: e[1])
            st["sections"][part] = f"gmd:{genre}"
            changed += 1
    json.dump(pack, open(dst, "w"), separators=(",", ":"))
    print(f"{dst}: {changed} fills now played by a drummer from the Groove MIDI Dataset")


if __name__ == "__main__":
    main(sys.argv[1], sys.argv[2], sys.argv[3])
