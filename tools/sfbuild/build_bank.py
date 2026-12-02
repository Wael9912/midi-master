#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 Wael Abdalla — Midi Master
"""
Builds a SoundFont 2 bank from multisampled recordings (WAV / FLAC / OGG / MP3 — anything ffmpeg decodes).

    python3 -I tools/sfbuild/build_bank.py tools/sfbuild/bank.json <samples dir> <out.sf2>

The spec (JSON) lists presets; each preset is one instrument made of zones (a recording + the keys and velocities
it covers). For every recording the tool:
  • decodes it to mono 16-bit at its own rate (or `rate` when given), with ffmpeg;
  • cuts the leading silence (the first frame above −50 dB, minus 1 ms) and, when `maxSeconds` is set, the tail,
    with a fade-out;
  • with `speakDb` (preset or zone), starts the recording where it speaks: the first frame at that level of the peak
    of its first second, minus 2 ms, with a 1.5 ms fade-in. A slow lead-in (bellows, bow, finger noise) is otherwise
    heard as delay when the key is played. Explicit loop points move with the cut;
  • measures its pitch (autocorrelation over the steady part) when `root` is "auto" or to fine-tune a given root
    (`tune: "auto"` → the SF2 pitch correction in cents);
  • finds a seamless loop for sustained instruments (`loop: "auto"`): two matching zero crossings in the steady part,
    then a 40 ms crossfade before the loop end;
  • levels it: every zone of a velocity layer gets the same loudness (RMS over its first 250 ms), then the layer's
    `gainDb`.
Envelope, filter, reverb / chorus sends go into the instrument's global zone. Keys between zones are filled by
stretching the zones' ranges to meet halfway when `lo` / `hi` are omitted.

Only the Python standard library, numpy and the ffmpeg binary are used.
"""
import json
import math
import os
import struct
import subprocess
import sys

import numpy as np

NOTE = {"c": 0, "d": 2, "e": 4, "f": 5, "g": 7, "a": 9, "b": 11}


def note_number(s):
    """'A4' → 69, 'C#3' / 'Db3' → 49, 60 → 60."""
    if isinstance(s, (int, float)):
        return int(s)
    s = s.strip().lower()
    n = NOTE[s[0]]
    i = 1
    while i < len(s) and s[i] in "#sb":
        n += 1 if s[i] in "#s" else -1
        i += 1
    return n + 12 * (int(s[i:]) + 1)


def decode(path, rate=None):
    cmd = ["ffmpeg", "-v", "error", "-i", path, "-ac", "1", "-f", "s16le", "-acodec", "pcm_s16le"]
    if rate:
        cmd += ["-ar", str(rate)]
    cmd += ["-"]
    raw = subprocess.run(cmd, check=True, capture_output=True).stdout
    if rate is None:
        probe = subprocess.run(["ffprobe", "-v", "error", "-select_streams", "a:0", "-show_entries", "stream=sample_rate",
                                "-of", "default=nw=1:nk=1", path], check=True, capture_output=True, text=True).stdout
        rate = int(probe.strip().splitlines()[0])
    return np.frombuffer(raw, dtype="<i2").astype(np.float64) / 32768.0, rate


def lead_trim(x, rate, db=-50.0):
    thr = 10 ** (db / 20) * max(1e-9, np.max(np.abs(x)))
    idx = np.nonzero(np.abs(x) > thr)[0]
    if len(idx) == 0:
        return x
    start = max(0, idx[0] - int(0.001 * rate))
    return x[start:]


def speak_trim(x, rate, db, keep_ms=2.0, fade_ms=1.5):
    """(recording from where it speaks, frames cut): see `speakDb`."""
    head = np.abs(x[:rate])
    if len(head) == 0:
        return x, 0
    thr = 10 ** (db / 20) * max(1e-9, float(np.max(head)))
    idx = np.nonzero(head >= thr)[0]
    if len(idx) == 0:
        return x, 0
    cut = max(0, int(idx[0]) - int(keep_ms / 1000 * rate))
    y = x[cut:].copy()
    n = min(len(y), max(1, int(fade_ms / 1000 * rate)))
    y[:n] *= np.linspace(0.0, 1.0, n, endpoint=False)
    return y, cut


def tail_trim(x, rate, db=-60.0):
    thr = 10 ** (db / 20) * max(1e-9, np.max(np.abs(x)))
    idx = np.nonzero(np.abs(x) > thr)[0]
    if len(idx) == 0:
        return x
    end = min(len(x), idx[-1] + int(0.02 * rate))
    return x[:end]


def fade_out(x, rate, seconds):
    n = min(len(x), int(seconds * rate))
    if n > 1:
        x = x.copy()
        x[-n:] *= np.cos(np.linspace(0, math.pi / 2, n)) ** 2
    return x


def estimate_f0(x, rate, lo_hz=40.0, hi_hz=2000.0):
    """Pitch of the steady part, by normalised autocorrelation with parabolic refinement. None when unsure."""
    n = len(x)
    if n < rate * 0.1:
        return None
    seg = x[int(n * 0.15):int(n * 0.15) + int(min(0.5, n / rate * 0.5) * rate)]
    if len(seg) < 2048:
        seg = x[:min(n, 8192)]
    seg = seg - np.mean(seg)
    if np.max(np.abs(seg)) < 1e-4:
        return None
    size = 1
    while size < 2 * len(seg):
        size *= 2
    spec = np.fft.rfft(seg * np.hanning(len(seg)), size)
    ac = np.fft.irfft(np.abs(spec) ** 2, size)[:len(seg)]
    ac /= ac[0] + 1e-12
    lag_lo, lag_hi = int(rate / hi_hz), min(len(ac) - 2, int(rate / lo_hz))
    if lag_hi <= lag_lo + 2:
        return None
    win = ac[lag_lo:lag_hi]
    best = int(np.argmax(win)) + lag_lo
    # Prefer the first strong peak (avoids octave-down errors).
    peak = ac[best]
    for lag in range(lag_lo + 1, best):
        if ac[lag] > 0.9 * peak and ac[lag] >= ac[lag - 1] and ac[lag] >= ac[lag + 1]:
            best = lag
            break
    if ac[best] < 0.3:
        return None
    a, b, c = ac[best - 1], ac[best], ac[best + 1]
    d = (a - c) / (2 * (a - 2 * b + c)) if (a - 2 * b + c) != 0 else 0
    return rate / (best + d)


def auto_loop(x, rate, f0=None):
    """(start, end) of a seamless loop in the steady part, with a crossfade written into x. None when it fails."""
    n = len(x)
    if n < rate * 0.6:
        return None
    lo, hi = int(n * 0.35), int(n * 0.9)
    period = int(round(rate / f0)) if f0 else 0
    win = int(0.004 * rate)
    zc = np.nonzero((x[lo:hi - 1] <= 0) & (x[lo + 1:hi] > 0))[0] + lo
    if len(zc) < 4:
        return None
    min_len = max(int(0.25 * rate), 8 * period if period else 0)
    best, best_err = None, 1e9
    ends = zc[zc > lo + min_len]
    rng = np.random.default_rng(1)
    if len(ends) > 120:
        ends = np.sort(rng.choice(ends, 120, replace=False))
    for e in ends:
        cands = zc[(zc < e - min_len)]
        if len(cands) > 60:
            cands = cands[-60:] if period == 0 else cands[np.argsort(np.abs((e - cands) % period - period / 2))[-60:]]
        for s in cands:
            if e + win >= n or s + win >= n or s - win < 0:
                continue
            a = x[s - win:s + win]
            b = x[e - win:e + win]
            err = np.sum((a - b) ** 2) / (np.sum(a * a) + np.sum(b * b) + 1e-12)
            if err < best_err:
                best_err, best = err, (int(s), int(e))
    if not best:
        return None
    s, e = best
    # Crossfade the end of the loop into the material just before its start.
    xf = min(int(0.04 * rate), s, (e - s) // 3)
    if xf > 8:
        t = np.linspace(0, 1, xf)
        x[e - xf:e] = x[e - xf:e] * np.cos(t * math.pi / 2) ** 2 + x[s - xf:s] * np.sin(t * math.pi / 2) ** 2
    return s, e


def rms(x, rate, seconds=0.25):
    seg = x[:max(1, int(seconds * rate))]
    return math.sqrt(float(np.mean(seg * seg)) + 1e-20)


# ───────────────────────────── SF2 writing ─────────────────────────────

GEN = {"startAddrsOffset": 0, "endAddrsOffset": 1, "startloopAddrsOffset": 2, "endloopAddrsOffset": 3,
       "initialFilterFc": 8, "initialFilterQ": 9, "chorusEffectsSend": 15, "reverbEffectsSend": 16, "pan": 17,
       "delayVibLFO": 23, "freqVibLFO": 24, "vibLfoToPitch": 6, "attackVolEnv": 34, "holdVolEnv": 35,
       "decayVolEnv": 36, "sustainVolEnv": 37, "releaseVolEnv": 38, "keyRange": 43, "velRange": 44,
       "initialAttenuation": 48, "coarseTune": 51, "fineTune": 52, "sampleID": 53, "sampleModes": 54,
       "exclusiveClass": 57, "overridingRootKey": 58, "instrument": 41}


def timecents(seconds):
    return -32768 if seconds <= 0 else int(round(1200 * math.log2(seconds)))


def chunk(cid, body):
    out = cid.encode() + struct.pack("<I", len(body)) + body
    return out + (b"\0" if len(body) & 1 else b"")


def lst(kind, body):
    return chunk("LIST", kind.encode() + body)


def zstr(s, n):
    b = s.encode("ascii", "replace")[:n - 1]
    return b + b"\0" * (n - len(b))


def gen_amount(op, v):
    if op in (GEN["keyRange"], GEN["velRange"]):
        return struct.pack("<HBB", op, v[0], v[1])
    return struct.pack("<Hh", op, int(max(-32768, min(32767, v))))


def global_gens(p):
    g = []
    env = p.get("env", {})
    if "attack" in env: g.append((GEN["attackVolEnv"], timecents(env["attack"])))
    if "hold" in env: g.append((GEN["holdVolEnv"], timecents(env["hold"])))
    if "decay" in env: g.append((GEN["decayVolEnv"], timecents(env["decay"])))
    if "sustainDb" in env: g.append((GEN["sustainVolEnv"], int(round(env["sustainDb"] * 10))))
    if "release" in env: g.append((GEN["releaseVolEnv"], timecents(env["release"])))
    if "filterHz" in p: g.append((GEN["initialFilterFc"], int(round(1200 * math.log2(p["filterHz"] / 8.176)))))
    if "reverb" in p: g.append((GEN["reverbEffectsSend"], int(p["reverb"] * 1000)))
    if "chorus" in p: g.append((GEN["chorusEffectsSend"], int(p["chorus"] * 1000)))
    if "vibrato" in p:
        v = p["vibrato"]
        g.append((GEN["vibLfoToPitch"], int(v.get("cents", 10))))
        g.append((GEN["freqVibLFO"], int(round(1200 * math.log2(v.get("hz", 5.5) / 8.176)))))
        g.append((GEN["delayVibLFO"], timecents(v.get("delay", 0.3))))
    if "attenuationDb" in p: g.append((GEN["initialAttenuation"], int(round(p["attenuationDb"] * 10 / 0.4))))
    return g


def write_sf2(path, name, copyright_, comment, presets, samples):
    """presets: [{name, bank, program, gens, zones: [{keyRange, velRange, gens, sample}]}]; samples: [{name, data, rate, root, corr, loop}]"""
    smpl = bytearray()
    shdr = bytearray()
    for s in samples:
        start = len(smpl) // 2
        d = np.clip(np.round(s["data"] * 32767), -32768, 32767).astype("<i2")
        smpl += d.tobytes() + b"\0" * (46 * 2)
        end = start + len(d)
        ls, le = (start + s["loop"][0], start + s["loop"][1]) if s.get("loop") else (start, end - 1)
        shdr += zstr(s["name"], 20) + struct.pack("<IIIIIBbHH", start, end, ls, le, s["rate"], s["root"], s["corr"], 0, 1)
    shdr += zstr("EOS", 20) + struct.pack("<IIIIIBbHH", 0, 0, 0, 0, 0, 0, 0, 0, 0)

    inst = bytearray(); ibag = bytearray(); igen = bytearray()
    phdr = bytearray(); pbag = bytearray(); pgen = bytearray()
    ngen = nbag = 0
    for i, p in enumerate(presets):
        inst += zstr(p["name"], 20) + struct.pack("<H", nbag)
        zones = [{"gens": p["gens"], "global": True}] + p["zones"] if p["gens"] else p["zones"]
        for z in zones:
            ibag += struct.pack("<HH", ngen, 0)
            nbag += 1
            gens = []
            if not z.get("global"):
                gens.append((GEN["keyRange"], z["keyRange"]))
                gens.append((GEN["velRange"], z["velRange"]))
                gens += z["gens"]
                gens.append((GEN["sampleID"], z["sample"]))
            else:
                gens += z["gens"]
            for op, v in gens:
                igen += gen_amount(op, v)
                ngen += 1
    inst += zstr("EOI", 20) + struct.pack("<H", nbag)
    ibag += struct.pack("<HH", ngen, 0)
    igen += struct.pack("<HH", 0, 0)

    order = sorted(range(len(presets)), key=lambda k: (presets[k]["bank"], presets[k]["program"]))
    pg = 0
    for k, i in enumerate(order):
        p = presets[i]
        phdr += zstr(p["name"], 20) + struct.pack("<HHHIII", p["program"], p["bank"], k, 0, 0, 0)
        pbag += struct.pack("<HH", pg, 0)
        pgen += gen_amount(GEN["instrument"], i)
        pg += 1
    phdr += zstr("EOP", 20) + struct.pack("<HHHIII", 0, 0, len(order), 0, 0, 0)
    pbag += struct.pack("<HH", pg, 0)
    pgen += struct.pack("<HH", 0, 0)
    mod = b"\0" * 10

    info = chunk("ifil", struct.pack("<HH", 2, 1)) + chunk("isng", b"EMU8000\0") + chunk("INAM", zstr(name, 64)) + \
        chunk("ICOP", zstr(copyright_, 256)) + chunk("ICMT", zstr(comment, 1024)) + chunk("ISFT", zstr("Midi Master build_bank.py", 64))
    pdta = chunk("phdr", bytes(phdr)) + chunk("pbag", bytes(pbag)) + chunk("pmod", mod) + chunk("pgen", bytes(pgen)) + \
        chunk("inst", bytes(inst)) + chunk("ibag", bytes(ibag)) + chunk("imod", mod) + chunk("igen", bytes(igen)) + chunk("shdr", bytes(shdr))
    body = b"sfbk" + lst("INFO", info) + lst("sdta", chunk("smpl", bytes(smpl))) + lst("pdta", pdta)
    with open(path, "wb") as f:
        f.write(chunk("RIFF", body))


# ───────────────────────────── the build ─────────────────────────────

def build(spec_path, sample_dir, out_path):
    spec = json.load(open(spec_path))
    samples, presets, report = [], [], []
    dedupe = {}
    for p in spec["presets"]:
        zones_in = p["zones"]
        prepared = []
        for z in zones_in:
            path = os.path.join(sample_dir, z["file"])
            x, rate = decode(path, z.get("rate") or p.get("rate"))
            explicit = isinstance(z.get("loop"), list)  # loop points in the file's own frames: no trimming
            if z.get("offset") and not explicit:
                x = x[int(z["offset"] * rate):]
            if not explicit:
                x = lead_trim(x, rate)
                x = tail_trim(x, rate)
            cut = 0
            speak = z.get("speakDb", p.get("speakDb"))
            if speak is not None:
                x, cut = speak_trim(x, rate, float(speak))
            max_s = z.get("maxSeconds", p.get("maxSeconds"))
            looping = z.get("loop", p.get("loop")) == "auto"
            if explicit:
                l0, l1 = int(z["loop"][0]) - cut, int(z["loop"][1]) - cut
                if l0 < int(0.05 * rate):
                    raise SystemExit(f"{z['file']}: speakDb cuts into the loop")
                x = x[:l1 + 64]
                max_s = None
            if max_s and len(x) > max_s * rate:
                x = x[:int(max_s * rate)]
                if not looping:
                    x = fade_out(x, rate, min(0.3, max_s * 0.2))
            elif not looping and not explicit:
                x = fade_out(x, rate, 0.01)
            f0 = estimate_f0(x, rate) if not p.get("unpitched") else None
            root = z.get("root", "auto")
            corr = 0
            if p.get("unpitched"):
                root = note_number(root) if root != "auto" else 60
            elif root == "auto":
                if not f0:
                    raise SystemExit(f"{z['file']}: no pitch found, give a root")
                exact = 69 + 12 * math.log2(f0 / 440.0)
                root = int(round(exact))
                corr = int(round((root - exact) * 100))
            else:
                root = note_number(root)
                if f0 and z.get("tune", p.get("tune", "auto")) == "auto":
                    exact = 69 + 12 * math.log2(f0 / 440.0)
                    k = round((exact - root) / 12)  # the measured pitch may be an octave off: keep the given octave
                    dev = (exact - 12 * k) - root
                    if abs(dev) < 0.6:
                        corr = int(round(-dev * 100))
            if isinstance(z.get("tune"), (int, float)):
                corr = int(z["tune"])
            loop = (l0, l1) if explicit else auto_loop(x, rate, f0) if looping else None
            if looping and not loop:
                print(f"  warning: {z['file']}: no loop found, plays one-shot", file=sys.stderr)
            prepared.append(dict(z=z, x=x, rate=rate, root=root, corr=corr, loop=loop, f0=f0))
        # Level: the same loudness for every zone of a layer.
        layers = {}
        for q in prepared:
            layers.setdefault(q["z"].get("layer", 0), []).append(q)
        for lay, qs in layers.items():
            target = float(np.median([rms(q["x"], q["rate"]) for q in qs]))
            for q in qs:
                g = target / max(1e-9, rms(q["x"], q["rate"])) if not p.get("keepLevels") else 1.0
                g *= 10 ** (q["z"].get("gainDb", 0) / 20)
                q["x"] = q["x"] * g
        peak = max(float(np.max(np.abs(q["x"]))) for q in prepared)
        norm = 10 ** (p.get("peakDb", -1.0) / 20) / max(1e-9, peak)
        # Key ranges: zones without lo / hi meet halfway between roots (per layer).
        for lay, qs in layers.items():
            qs.sort(key=lambda q: q["root"])
            for i, q in enumerate(qs):
                z = q["z"]
                lo = note_number(z["lo"]) if "lo" in z else (0 if i == 0 else (qs[i - 1]["root"] + q["root"]) // 2 + 1)
                hi = note_number(z["hi"]) if "hi" in z else (127 if i == len(qs) - 1 else (q["root"] + qs[i + 1]["root"]) // 2)
                q["keys"] = (max(0, lo), min(127, hi))
        zones = []
        for q in prepared:
            z = q["z"]
            key = (p["name"], z["file"], z.get("maxSeconds"), z.get("gainDb", 0), q["root"])
            if key in dedupe:
                idx = dedupe[key]
            else:
                idx = len(samples)
                dedupe[key] = idx
                nm = (p["name"][:6] + "_" + os.path.splitext(os.path.basename(z["file"]))[0])[-19:]
                samples.append(dict(name=nm, data=q["x"] * norm, rate=q["rate"], root=q["root"], corr=q["corr"], loop=q["loop"]))
            gens = []
            if q["loop"]:
                gens.append((GEN["sampleModes"], 1))
            if "exclusive" in z:
                gens.append((GEN["exclusiveClass"], z["exclusive"]))
            if "pan" in z:
                gens.append((GEN["pan"], int(z["pan"] * 500)))
            if p.get("unpitched"):  # drums: every key of the zone plays the sample as recorded
                gens.append((GEN["overridingRootKey"], q["keys"][0]))
            vel = (z.get("vlo", 0), z.get("vhi", 127))
            zones.append(dict(keyRange=q["keys"], velRange=vel, gens=gens, sample=idx))
            report.append(f"{p['name']:<22} {os.path.basename(z['file']):<34} root {q['root']:>3} {q['corr']:+4d}c "
                          f"keys {q['keys'][0]:>3}-{q['keys'][1]:<3} vel {vel[0]}-{vel[1]} {len(q['x']) / q['rate']:.2f}s "
                          f"{'loop' if q['loop'] else ''}")
        presets.append(dict(name=p["name"], bank=p["bank"], program=p["program"], gens=global_gens(p), zones=zones))
    write_sf2(out_path, spec["name"], spec.get("copyright", ""), spec.get("comment", ""), presets, samples)
    total = sum(len(s["data"]) for s in samples) * 2
    print("\n".join(report))
    print(f"{out_path}: {len(presets)} presets, {len(samples)} samples, {total / 1e6:.1f} MB of PCM")


if __name__ == "__main__":
    if len(sys.argv) != 4:
        raise SystemExit(__doc__)
    build(sys.argv[1], sys.argv[2], sys.argv[3])
