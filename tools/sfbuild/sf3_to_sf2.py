#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 Wael Abdalla — Midi Master
"""
SF3 → SF2 on the desktop (the app does the same with Android's MediaCodec, Sf3Converter.kt): each Ogg Vorbis sample
is decoded with ffmpeg, the sample headers are rewritten, everything else is copied. For the engine tests:

    python3 -I tools/sfbuild/sf3_to_sf2.py app/src/main/assets/FluidR3Mono_GM.sf3 build/FluidR3Mono_GM.sf2
    MM_TEST_SF2=build/FluidR3Mono_GM.sf2 build/engine/mm_tests
"""
import struct
import subprocess
import sys
from concurrent.futures import ThreadPoolExecutor


def chunks(b, off, end):
    out = []
    while off + 8 <= end:
        cid = b[off:off + 4].decode("latin-1")
        size = struct.unpack_from("<I", b, off + 4)[0]
        out.append((cid, off + 8, size))
        off += 8 + size + (size & 1)
    return out


def decode(ogg):
    r = subprocess.run(["ffmpeg", "-v", "error", "-f", "ogg", "-i", "-", "-ac", "1", "-f", "s16le", "-acodec", "pcm_s16le", "-"],
                       input=ogg, capture_output=True, check=True)
    return r.stdout


def main(src, dst):
    b = open(src, "rb").read()
    assert b[:4] == b"RIFF" and b[8:12] == b"sfbk"
    lists = {}
    for cid, off, size in chunks(b, 12, len(b)):
        if cid == "LIST":
            lists[b[off:off + 4].decode()] = chunks(b, off + 4, off + size)
    smpl = next((o, s) for c, o, s in lists["sdta"] if c == "smpl")
    info = [(c, b[o:o + s]) for c, o, s in lists["INFO"]]
    pdta = [(c, bytearray(b[o:o + s])) for c, o, s in lists["pdta"]]
    shdr = next(d for c, d in pdta if c == "shdr")
    n = len(shdr) // 46 - 1
    data = b[smpl[0]:smpl[0] + smpl[1]]

    def one(i):
        o = i * 46
        start, end, ls, le = struct.unpack_from("<IIII", shdr, o + 20)
        typ = struct.unpack_from("<H", shdr, o + 44)[0]
        if typ & 0x10:
            return decode(data[start:end]), ls, le
        return data[start * 2:end * 2], ls - start, le - start

    with ThreadPoolExecutor(8) as ex:
        res = list(ex.map(one, range(n)))
    out = bytearray()
    for i, (pcm, ls, le) in enumerate(res):
        o = i * 46
        f = len(pcm) // 2
        pos = len(out) // 2
        struct.pack_into("<IIII", shdr, o + 20, pos, pos + f, pos + max(0, min(f, ls)), pos + max(0, min(f, le)))
        typ = struct.unpack_from("<H", shdr, o + 44)[0] & ~0x10
        struct.pack_into("<H", shdr, o + 44, typ)
        out += pcm + b"\0" * 92

    def ch(cid, body):
        return cid.encode() + struct.pack("<I", len(body)) + bytes(body) + (b"\0" if len(body) & 1 else b"")

    info_b = b"INFO" + b"".join(ch(c, struct.pack("<HH", 2, 1) if c == "ifil" else d) for c, d in info)
    sdta_b = b"sdta" + ch("smpl", out)
    pdta_b = b"pdta" + b"".join(ch(c, d) for c, d in pdta)
    body = b"sfbk" + ch("LIST", info_b) + ch("LIST", sdta_b) + ch("LIST", pdta_b)
    open(dst, "wb").write(ch("RIFF", body))
    print(f"{dst}: {n} samples, {len(out) / 1e6:.1f} MB")


if __name__ == "__main__":
    main(sys.argv[1], sys.argv[2])
