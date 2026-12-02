#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 Wael Abdalla — Midi Master
"""
mm-events-1 (readable: one JSON array per event) → mm-events-1c (what the app loads: a part's events in one string,
"track t note vel dur;…"), so the engine's small JSON reader never holds hundreds of thousands of values.

    python3 -I tools/mma2style/compact.py build/mma_styles_full.json app/src/main/assets/mma_styles.json
"""
import json
import sys


def num(x):
    s = f"{x:.3f}".rstrip("0").rstrip(".")
    return s if s not in ("", "-0") else "0"


def main(src, dst):
    pack = json.load(open(src))
    out = {"format": "mm-events-1c", "source": pack.get("source", ""), "styles": []}
    for st in pack["styles"]:
        s = {k: v for k, v in st.items() if k not in ("parts", "sections", "file")}
        s["parts"] = {}
        for name, part in st["parts"].items():
            ev = ";".join(" ".join([str(int(e[0])), num(e[1]), str(int(e[2])), str(int(e[3])), num(e[4])]) for e in part["events"])
            s["parts"][name] = {"bars": part["bars"], "ev": ev}
        out["styles"].append(s)
    with open(dst, "w") as f:
        json.dump(out, f, ensure_ascii=False, separators=(",", ":"))
    print(f"{dst}: {len(out['styles'])} styles")


if __name__ == "__main__":
    main(sys.argv[1], sys.argv[2])
