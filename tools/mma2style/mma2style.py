#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 Wael Abdalla — Midi Master
"""
mma2style: renders the groove library of MMA (Musical MIDI Accompaniment, Bob van der Poel and contributors,
GPL-2.0-or-later) into Midi Master's event-style JSON ("mm-events-1").

    python3 -I tools/mma2style/mma2style.py <mma root> <out.json> [--report <report.md>] [--quiet]
    python3 -I tools/mma2style/mma2style.py <mma root> --check-docs        # compare with MMA's own groove docs
  options: --only bossanova,swing (some files) · --dump GROOVE (print one groove's notes)
           --lib stdlib,kara,pflib,alexis (default stdlib; casio/, zoom/, yamaha/ are refused)

The MMA library files (lib/stdlib/*.mma and includes/stdpats*.mma) are read as DATA. No MMA code is imported or run:
this file is an independent interpreter for the subset of the MMA language the library uses. MMA's Python source was
read only as documentation of the semantics; the names in the comments below (patChord.trackBar, pat.adjustVolume, …)
point at the MMA functions whose behaviour each part reproduces, so the two can be compared. Tables of GM drum and
voice names are read out of MMA/miditables.py as text.

Every groove is rendered over a plain C major chord (C E G, scale C major) at the octave MMA would use. The app
transposes the notes live to the chord the player holds (engine/core/chord.cpp, transposeNote, "chord" rule).

Times in the output are in quarter-note beats from the part start. A bar lasts meterNum * 4 / meterDen beats, the
same rule as engine/core/styledsl.cpp, so a 6/8 bar is 3 beats. MMA's own beat is a quarter note of TIME beats per
bar; 6/8 grooves are written with TIME 2, 3, 4 or 6, so their MMA beats are rescaled to the 3-beat bar.

Only the Python standard library is used.
"""
import copy
import json
import math
import os
import random
import re
import sys
import zlib
from collections import Counter, OrderedDict, deque

BPQ = 192                      # MMA: midi ticks per quarter note (gbl.BperQ)
BPER128 = BPQ / 16             # gbl.Bper128
NONETONE = (127 << 16) + (127 < 8) + 127   # MMA's "None" voice value (sic: '<' is in the MMA source)

# Files of lib/stdlib that are never converted: Casio-derived grooves, and click / metronome / empty files.
EXCLUDED = {'dsoul.mma', 'mellowjazz.mma', 'jazzcombo.mma', 'broadway.mma', 'click.mma', 'none.mma'}

# The chord every groove is rendered over (MMA chords.py: ChordNotes('C'), chordtable 'M').
C_NOTES = (0, 4, 7)
C_SCALE = (0, 2, 4, 5, 7, 9, 11)

TRACK_TYPES = ('BASS', 'CHORD', 'ARPEGGIO', 'SCALE', 'DRUM', 'WALK', 'MELODY', 'SOLO', 'ARIA', 'PLECTRUM')
RENDERED_TYPES = ('BASS', 'CHORD', 'ARPEGGIO', 'SCALE', 'DRUM', 'WALK', 'PLECTRUM')

# MMA volume.py: named dynamics as fractions.
VOLS = {'OFF': 0.00, 'PPPP': 0.05, 'PPP': 0.10, 'PP': 0.25, 'P': 0.40, 'MP': 0.70, 'M': 1.00, 'MF': 1.10,
        'F': 1.30, 'FF': 1.60, 'FFF': 1.80, 'FFFF': 2.00}

# MMA tempo.py: TIME given as a time signature.
TIME_TABLE = {'2/2': 4, '2/4': 2, '6/4': 6, '6/8': 6, '3/2': 6, '3/4': 3, '3/8': 1.5, '9/8': 4.5, '4/4': 4,
              '12/8': 6, '5/4': 5, '5/8': 2.5, 'COMMON': 4, 'CUT': 4}

GM_BASS_PROGRAMS = set(range(32, 40)) | {43, 58, 70}   # basses, contrabass, tuba, bassoon


class MMAError(Exception):
    """An error MMA itself would report (bad pattern, unknown name, …). The command is skipped."""


# ---------------------------------------------------------------------------------------------------------------
# Tables read from MMA's source as data (MMA/miditables.py): GM drum and voice names.

def load_tables(mma_root):
    path = os.path.join(mma_root, 'MMA', 'miditables.py')
    with open(path, encoding='utf-8') as f:
        src = f.read()

    def grab(dict_name):
        m = re.search(r'^%s\s*=\s*\{(.*?)\}' % dict_name, src, re.M | re.S)
        if not m:
            raise SystemExit('cannot find %s in %s' % (dict_name, path))
        return {int(k): v for k, v in re.findall(r'(\d+)\s*:\s*\'([^\']*)\'', m.group(1))}

    drums = grab('drumNames')
    voices = grab('voiceNames')
    drum_inx = {v.upper(): k for k, v in drums.items()}
    voice_inx = {v.upper(): k for k, v in voices.items()}
    voice_inx['DISTORTONGUITAR'] = voice_inx['DISTORTIONGUITAR']   # same alias as miditables.py
    voice_inx['NONE'] = NONETONE
    voices[NONETONE] = 'None'
    return {'drums': drums, 'voices': voices, 'drum_inx': drum_inx, 'voice_inx': voice_inx}


# ---------------------------------------------------------------------------------------------------------------
# Small helpers, ports of MMA common.py / notelen.py / volume.py.

def stoi(s, what='value'):
    """common.stoi (int(s, 0)), tolerant of a trailing '.0'."""
    try:
        return int(s, 0)
    except (ValueError, TypeError):
        try:
            f = float(s)
            if f == int(f):
                return int(f)
        except (ValueError, TypeError):
            pass
    raise MMAError('expecting an integer for %s, not %r' % (what, s))


def stof(s, what='value'):
    try:
        return float(s)
    except (ValueError, TypeError):
        try:
            return int(s, 0)
        except (ValueError, TypeError):
            raise MMAError('expecting a value for %s, not %r' % (what, s))


def get_tf(s):
    s = s.upper()
    if s in ('TRUE', 'ON', '1'):
        return True
    if s in ('FALSE', 'OFF', '0'):
        return False
    raise MMAError('expecting On/Off, not %r' % s)


def pextract(s, open_, close, onlyone=False):
    """common.pextract: pull '{…}' groups out of a string."""
    subs = []
    magic = chr(1)
    while True:
        a = s.find(open_)
        b = s.find(close)
        if -1 < a < b:
            subs.append(s[a + len(open_):b].strip())
            s = s[:a] + magic + s[b + len(close):]
            if onlyone:
                break
        else:
            break
    return s.replace(magic, '').strip(), subs


def opt2pair(ln, toupper=False, notoptstop=False):
    """common.opt2pair: split 'OPT=VAL' pairs from plain words."""
    s = ' '.join(ln).replace('  ', ' ').replace('= ', '=').replace(' =', '=').replace(', ', ',').replace(' ,', ',')
    words = s.split()
    opts, rest = [], []
    for i, a in enumerate(words):
        if toupper:
            a = a.upper()
        if a == '--':
            rest.extend(words[i + 1:])
            break
        if '=' in a:
            o, v = a.split('=', 1)
            opts.append((o, v))
        else:
            rest.append(a)
            if notoptstop:
                rest.extend(words[i + 1:])
                break
    return rest, opts


_VOL_RE = re.compile(r'(?P<pre>[-+])?(?P<val>[\d.]+)(?P<post>%)?$|(?P<mn>[OFPM]+)$', re.I)


def calc_volume(new, old, table=VOLS):
    """volume.calcVolume: 'mf', '80', '+10%', '-20%', '90%' → a fraction."""
    m = _VOL_RE.match(new)
    if m is None:
        raise MMAError('unknown volume %r' % new)
    if m.group('mn'):
        mn = m.group('mn').upper()
        if mn not in table:
            raise MMAError('unknown volume mnemonic %r' % mn)
        return table[mn]
    v = stof(m.group('val')) / 100.0
    pre, post = m.group('pre'), m.group('post')
    if pre == '+':
        return old * (1 + v)
    if pre == '-':
        return old * (1 - v)
    if post == '%':
        return old * v
    return v


class Pg:
    """One event of a pattern (MMA pat.Pgroup). Offsets and durations are in MIDI ticks."""
    __slots__ = ('offset', 'duration', 'vol', 'noteoffset', 'addoctave', 'accidental', 'strum', 'pluckVol')

    def clone(self):
        n = Pg()
        for k in self.__slots__:
            if hasattr(self, k):
                v = getattr(self, k)
                setattr(n, k, list(v) if isinstance(v, list) else v)
        return n


class Voicing:
    """patChord.Voicing."""

    def __init__(self):
        self.mode = None
        self.range = 12
        self.center = 4
        self.random = 0
        self.percent = 0
        self.bcount = 0
        self.dir = 0


class CNotes:
    """chords.ChordNotes for the plain C major chord, with the in-place manipulations MMA applies."""

    def __init__(self):
        self.name = 'C'
        self.tonic = 'C'
        self.chordType = 'M'
        self.noteList = list(C_NOTES)
        self.bnoteList = tuple(C_NOTES)
        self.scaleList = tuple(C_SCALE)
        self.rootNote = 0
        self.barre = 0
        self.noteListLen = 3

    def invert(self, n):
        c = self.noteList[:]
        while n > 0:
            n -= 1
            c[c.index(min(c))] += 12
        while n < 0:
            n += 1
            c[c.index(max(c))] -= 12
        self.noteList = c

    def compress(self):
        mx = min(self.bnoteList) + 12
        self.noteList = [n - 12 if n > mx else n for n in self.noteList]

    def limit(self, v, mode, force):
        if mode and (v < self.noteListLen or force):
            try:
                self.noteList.remove(self.scaleList[mode - 1])
                self.noteListLen = len(self.noteList)
            except ValueError:
                pass
        if v < self.noteListLen:
            self.noteList = self.noteList[:v]
            self.noteListLen = len(self.noteList)

    def keycenter(self, key=0):
        notes = self.noteList
        nbelow = sum(1 for n in notes if n < key)
        nabove = sum(1 for n in notes if n > key)
        if nbelow > nabove:
            for a in range(nbelow - nabove - 1):
                notes[a] += 12
        elif nbelow < nabove:
            for a in range(1, nabove - nbelow):
                notes[-a] -= 12

    def key2center(self):
        orig = self.noteList[:]
        root = orig[0]
        saved = [n for n in orig if n >= root + 12]
        self.noteList = [n for n in orig if n < root + 12]
        self.keycenter()
        self.noteList.extend(saved)

    def rootkey(self, key=0):
        new = []
        for n in self.noteList:
            while n < 0:
                n += 12
            while n > 12:
                n -= 12
            new.append(n - 12 if n - 12 >= key else n)
        self.noteList = new

    def center1(self, last):
        if not last:
            return

        def dist(x):
            d = 99
            for j in last:
                if abs(x - j) < abs(d):
                    d = x - j
            return d

        def sign(x):
            return (x > 0) - (x < 0)

        ch = self.noteList
        for i in range(len(ch)):
            old = dist(ch[i])
            while abs(dist(ch[i] - sign(old) * 12)) < abs(old):
                ch[i] -= 12 * sign(old)
                old = dist(ch[i])

    def center2(self, center, rng):
        ch = self.noteList
        for i, v in enumerate(ch):
            d = v - center
            if d < -rng:
                ch[i] = v + 12 * (abs(d) // 12 + 1)
            if d > rng:
                ch[i] = v - 12 * (abs(d) // 12 + 1)

    def drop(self, idx):
        try:
            self.noteList[idx] -= 12
        except IndexError:
            pass


def harmonize(hmode, note, chord, rng):
    """harmony.harmonize: extra notes for a melodic note ('2', '3', 'OPEN', '8', … joined with '+')."""
    if not chord:
        return []
    chord = sorted(chord)
    out = []
    for tp in hmode.split('+'):
        if ',' in tp:
            tp = rng.choice(tp.split(','))
        if tp in ('2', '2BELOW'):
            out.append(gethnote(note, chord))
        elif tp == '2ABOVE':
            out.append(gethnote(note, chord) + 12)
        elif tp == '28ABOVE':
            out.append(gethnote(note, chord) + 24)
        elif tp in ('3', '3BELOW', '38BELOW'):
            a = gethnote(note, chord)
            b = gethnote(a, chord)
            if tp == '38BELOW':
                a -= 12
                b -= 12
            out.extend([a, b])
        elif tp in ('3ABOVE', '38ABOVE'):
            a = gethnote(note, chord)
            b = gethnote(a, chord)
            if tp == '38ABOVE':
                a += 24
                b += 24
            out.extend([a + 12, b + 12])
        elif tp in ('OPEN', 'OPENBELOW', 'OPEN8BELOW'):
            out.append(gethnote(gethnote(note, chord), chord))
        elif tp == 'OPENABOVE':
            out.append(gethnote(gethnote(note, chord), chord) + 12)
        elif tp == 'OPEN8ABOVE':
            out.append(gethnote(gethnote(note, chord), chord) + 24)
        elif tp in ('8', '8BELOW'):
            out.append(note - 12)
        elif tp == '8ABOVE':
            out.append(note + 12)
        elif tp in ('16', '16BELOW'):
            out.append(note - 24)
        elif tp == '16ABOVE':
            out.append(note + 24)
        elif tp in ('24', '24BELOW'):
            out.append(note - 36)
        elif tp == '24ABOVE':
            out.append(note + 36)
        elif tp == 'TOP':
            out.append(chord[-1])
        elif tp in ('TOPABOVE', 'TOP8ABOVE', 'TOP16ABOVE'):
            h = chord[-1]
            while h <= note:
                h += 12
            out.append(h + {'TOP8ABOVE': 12, 'TOP16ABOVE': 24}.get(tp, 0))
        elif tp in ('TOPBELOW', 'TOP8BELOW', 'TOP16BELOW'):
            h = chord[-1]
            while h >= note:
                h -= 12
            out.append(h - {'TOP8BELOW': 12, 'TOP16BELOW': 24}.get(tp, 0))
        elif tp == 'ROOT':
            out.append(note + chord[0])
        elif tp in ('ROOTABOVE', 'ROOT8ABOVE', 'ROOT16ABOVE'):
            h = chord[0]
            while h <= note:
                h += 12
            out.append(h + {'ROOT8ABOVE': 12, 'ROOT16ABOVE': 24}.get(tp, 0))
        elif tp in ('ROOTBELOW', 'ROOT8BELOW', 'ROOT16BELOW'):
            h = chord[0]
            while h >= note:
                h -= 12
            out.append(h - {'ROOT8BELOW': 12, 'ROOT16BELOW': 24}.get(tp, 0))
        elif tp == 'NONE':
            continue
        else:
            raise MMAError('unknown harmony %r' % tp)
    return sorted(set(out))


def gethnote(note, chord):
    """harmony.gethnote: the chord note just below `note`."""
    ch = chord[:]
    while ch[-1] > note:
        ch = [x - 12 for x in ch]
    while ch[-1] + 12 < note:
        ch = [x + 12 for x in ch]
    h = ch[0]
    for i in ch:
        if i >= note:
            break
        h = i
    return h


def slice_list(p, sl):
    """macro.sliceVariable: '$VAR[2]', '$VAR[1:3]', '$VAR[]' (the length)."""
    if sl == '':
        return [str(len(p))]
    parts = sl.split(':')
    try:
        idx = [int(x) if x.strip() else None for x in parts]
    except ValueError:
        raise MMAError('bad slice [%s]' % sl)
    try:
        if len(parts) == 1:
            return [p[idx[0]]]
        return list(p[slice(*idx)])
    except IndexError:
        raise MMAError('slice [%s] out of range' % sl)


def safe_eval(expr):
    """The arithmetic of MMA's $( … ) macros (numbers, + - * / // % and parentheses only)."""
    import ast
    node = ast.parse(expr, mode='eval')

    def ev(n):
        if isinstance(n, ast.Expression):
            return ev(n.body)
        if isinstance(n, ast.Constant) and isinstance(n.value, (int, float)):
            return n.value
        if isinstance(n, ast.UnaryOp) and isinstance(n.op, (ast.UAdd, ast.USub)):
            v = ev(n.operand)
            return v if isinstance(n.op, ast.UAdd) else -v
        if isinstance(n, ast.Call) and isinstance(n.func, ast.Name) and not n.keywords and \
                n.func.id in ('int', 'float', 'abs', 'round', 'min', 'max'):
            return {'int': int, 'float': float, 'abs': abs, 'round': round, 'min': min,
                    'max': max}[n.func.id](*[ev(a) for a in n.args])
        if isinstance(n, ast.BinOp):
            a, b = ev(n.left), ev(n.right)
            ops = {ast.Add: lambda: a + b, ast.Sub: lambda: a - b, ast.Mult: lambda: a * b,
                   ast.Div: lambda: a / b, ast.FloorDiv: lambda: a // b, ast.Mod: lambda: a % b}
            for k, f in ops.items():
                if isinstance(n.op, k):
                    return f()
        raise MMAError('unsupported expression %r' % expr)

    v = ev(node)
    return round(v, 6) if isinstance(v, float) else v


# ---------------------------------------------------------------------------------------------------------------
# Reading an .mma file (MMA file.ReadFile): blank lines and comments dropped, '\' continuations joined.

def read_mma_file(path):
    with open(path, encoding='utf-8', errors='replace') as f:
        raw = f.read().split('\n')
    out = []
    i = 0
    in_comment = False
    while i < len(raw):
        line = raw[i].strip()
        i += 1
        lineno = i
        if not line:
            continue
        while line and line[-1] == '\\':
            nxt = raw[i].strip() if i < len(raw) else ''
            i += 1
            line = line[:-1] + ' ' + nxt
        line = line.replace('\xa0', ' ')
        if in_comment:
            if '*/' in line:
                line = line.partition('*/')[2]
                in_comment = False
            else:
                continue
        line = line.split('//', 1)[0]
        while '/*' in line:
            if '*/' in line:
                a, _, b = line.partition('/*')
                line = a + b.partition('*/')[2]
            else:
                line = line.split('/*')[0]
                in_comment = True
        toks = line.split()
        if toks:
            out.append((toks, lineno))
    return out


# ---------------------------------------------------------------------------------------------------------------
# A track (MMA pat.PC and the patXxx subclasses): the settings that a groove saves, per bar of the sequence.

LIST_ATTRS = ('sequence', 'invert', 'artic', 'volume', 'voice', 'strum', 'strumAdd', 'octave', 'harmony',
              'harmonyOnly', 'harmonyVolume', 'direction', 'delay', 'scaleType', 'compress', 'chordRange',
              'dupRoot', 'unify', 'accent')


class Track:
    def __init__(self, it, name, vtype):
        self.it = it
        self.name = name
        self.vtype = vtype
        self.disable = False
        self.created_at = len(it.tracks)
        if vtype == 'PLECTRUM':
            self.tuning = []
            self.strumCenter = 0
            self.capo = 0
            self.shapes = {}
            self.set_tuning(['e-', 'a-', 'd', 'g', 'b', 'e+'])
        self.clear_sequence()

    # pat.clearSequence (+ the subclass versions)
    def clear_sequence(self):
        self.artic = [0] if self.vtype == 'PLECTRUM' else [90]
        self.sequence = [None]
        self.octave = [4 * 12]
        self.voice = [0]
        self.chordRange = [1]
        self.harmony = [None]
        self.harmonyOnly = [None]
        self.harmonyVolume = [.8]
        self.strum = [None]
        self.strumAdd = [0]
        self.volume = [VOLS['M']]
        self.compress = [0]
        self.dupRoot = [[]]
        self.chordLimit = [0, 0, False]
        self.invert = [[]]
        self.accent = [[]]
        self.unify = [0]
        self.spanStart = 0
        self.spanEnd = 127
        self.mallet = 0
        self.malletDecay = 0
        self.direction = ['UP'] if self.vtype == 'CHORD' else ['BOTH']
        self.delay = [0]
        self.scaleType = ['AUTO']
        if self.vtype == 'DRUM':
            self.toneList = [38]
        if self.vtype == 'CHORD':
            self.voicing = Voicing()
        if self.vtype == 'PLECTRUM':
            self.capo = 0
        self.set_seq_size()

    def set_seq_size(self):
        n = self.it.seqSize
        for a in LIST_ATTRS:
            setattr(self, a, seq_bump(getattr(self, a), n))
        if self.vtype == 'DRUM':
            self.toneList = seq_bump(self.toneList, n)

    # pat.saveGroove / restoreGroove. Like MMA, a restored CHORD track shares its Voicing object with the saved
    # groove (patChord.restoreGroove assigns it), so a later 'Voicing' command changes that groove too.
    def save(self):
        d = {a: list(getattr(self, a)) for a in LIST_ATTRS}
        d['chordLimit'] = list(self.chordLimit)
        d['span'] = (self.spanStart, self.spanEnd)
        d['mallet'] = (self.mallet, self.malletDecay)
        if self.vtype == 'DRUM':
            d['toneList'] = list(self.toneList)
        if self.vtype == 'CHORD':
            d['voicing'] = copy.deepcopy(self.voicing)
        if self.vtype == 'PLECTRUM':
            d['capo'] = self.capo
            d['tuning'] = list(self.tuning)
            d['strumCenter'] = self.strumCenter
        return d

    def restore(self, d):
        for a in LIST_ATTRS:
            setattr(self, a, list(d[a]))
        self.chordLimit = list(d['chordLimit'])
        self.spanStart, self.spanEnd = d['span']
        self.mallet, self.malletDecay = d['mallet']
        if self.vtype == 'DRUM':
            self.toneList = list(d['toneList'])
        if self.vtype == 'CHORD':
            self.voicing = d['voicing']
        if self.vtype == 'PLECTRUM':
            self.capo = d['capo']
            self.tuning = list(d['tuning'])
            self.strumCenter = d['strumCenter']
        if len(self.octave) != self.it.seqSize:
            self.set_seq_size()

    def set_tuning(self, names):
        tb = {'c': 0, 'c#': 1, 'd&': 1, 'd': 2, 'd#': 3, 'e&': 3, 'e': 4, 'f&': 4, 'e#': 5, 'f': 5, 'f#': 6,
              'g&': 6, 'g': 7, 'g#': 8, 'a&': 8, 'a': 9, 'a#': 10, 'b&': 10, 'b': 11, 'c&': 11, 'b#': 0}
        tuning = []
        for s in names:
            s = s.lower()
            adj = 0
            while s.endswith('-'):
                adj -= 12
                s = s[:-1]
            while s.endswith('+'):
                adj += 12
                s = s[:-1]
            if s not in tb:
                raise MMAError('unknown string name %r' % s)
            tuning.append(tb[s] + adj)
        self.tuning = tuning


def seq_bump(lst, n):
    """common.seqBump: repeat a per-bar list cyclically to the sequence size."""
    lst = list(lst)
    if not lst:
        lst = [None]
    while len(lst) < n:
        lst.extend(lst)
    return lst[:n]


# ---------------------------------------------------------------------------------------------------------------
# The interpreter: one instance per library file.

class Interp:
    def __init__(self, mma_root, tables, path, log):
        self.root = mma_root
        self.tb = tables
        self.path = path
        self.fname = os.path.basename(path)
        self.log = log                     # Counter of warnings (key: short message)
        self.seqSize = 1
        self.QperBar = 4
        self.barLen = 4 * BPQ
        self.timesig = None                # (num, den) once set
        self.tracks = OrderedDict()
        self.pats = {}
        self.grooves = {}                  # NAME -> snapshot
        self.groove_names = OrderedDict()  # NAME -> spelling of the first DefGroove
        self.groove_docs = {}
        self.aliases = {}
        self.vars = {}
        self.pushstack = []
        self.master_volume = VOLS['M']
        self.vTRatio = .6
        self.vMRatio = .4
        self.vol_table = dict(VOLS)
        self.swing = {'mode': 0, 'skew': '66', 'l81': int(66 * BPQ / 100), 'l82': BPQ - int(66 * BPQ / 100),
                      'accent1': 1.0, 'accent2': 1.0, 'delay1': 0, 'delay2': 0, 'notes': 8}
        self.begin = []
        self.begin_points = []
        self.src = None
        self.lineno = 0
        self.patrefs = {}                  # magic tokens returned by $_Track_Sequence
        self.ignored = Counter()            # commands that are read but have no effect on the rendering
        self.simple = self._simple_table()
        self.trackfuncs = self._track_table()

    # ---- warnings
    def warn(self, msg):
        self.log['%s: %s' % (self.fname, msg)] += 1

    # ---- file processing (parse.parse)
    def run_file(self, path):
        lines = read_mma_file(path)
        saved = self.src
        self.src = deque((t, n, path) for t, n in lines)
        while self.src:
            toks, self.lineno, _ = self.src.popleft()
            in_doc = bool(self.begin) and self.begin[0].upper() in ('DOC', 'DOCVAR')
            try:
                l = toks if in_doc else self.expand(toks)
            except MMAError as e:
                self.warn('line %d: %s' % (self.lineno, e))
                continue
            if not l:
                continue
            action = l[0].upper()
            if action == 'BEGIN':
                if len(l) > 1:
                    self.begin_points.append(len(self.begin))
                    self.begin.extend(l[1:])
                continue
            if action == 'END' and len(l) == 1:
                if self.begin:
                    self.begin = self.begin[:self.begin_points.pop()]
                else:
                    self.warn("'End' without 'Begin'")
                continue
            if self.begin:
                l = self.begin + l
            try:
                self.dispatch(l)
            except MMAError as e:
                self.warn('line %d: %s (%s)' % (self.lineno, e, ' '.join(l)[:60]))
        self.src = saved

    def read_raw(self):
        """inpath.read(): the next unprocessed line, or None at the end of the file."""
        if not self.src:
            return None
        toks, self.lineno, _ = self.src.popleft()
        return toks

    def push_lines(self, lines):
        for toks in reversed(lines):
            self.src.appendleft((toks, self.lineno, self.path))

    def dispatch(self, l):
        action = l[0].upper()
        if action in self.simple:
            self.simple[action](l[1:])
            return
        if action not in self.tracks:
            self.track_alloc(action, err=False, spelling=l[0])
        if action in self.tracks:
            if len(l) < 2:
                raise MMAError('expecting a command after %s' % action)
            cmd = l[1].upper()
            if cmd in self.trackfuncs:
                self.trackfuncs[cmd](action, l[2:])
                return
            self.warn('unknown track command %s' % cmd)
            return
        self.warn('unknown command %s' % action)

    # ---- macros (macro.expand)
    def expand(self, l):
        l = list(l)
        gotmath = False
        while True:
            sub = False
            for i, s in enumerate(l):
                if not s.startswith('$') or len(s) < 2:
                    continue
                name = s[1:].upper()
                if name[0] == '$':
                    continue
                if name[0] == '(':
                    gotmath = True
                    continue
                slice_ = None
                if name.endswith(']') and '[' in name:
                    x = name.rfind('[')
                    slice_, name = name[x + 1:-1], name[:x]
                if name[0] == '_':
                    ex = self.sysvar(name[1:])
                elif name in self.vars:
                    ex = self.vars[name]
                else:
                    raise MMAError('user variable %s is not defined' % name)
                if isinstance(ex, list):        # MSet: the other lines are pushed back
                    if slice_ is not None:
                        ex = slice_list(ex, slice_)
                    if ex:
                        self.push_lines(ex[1:])
                        ex = list(ex[0])
                else:
                    ex = ex.split()
                    if slice_ is not None:
                        ex = slice_list(ex, slice_)
                l = l[:i] + ex + l[i + 1:]
                sub = True
                break
            if not sub:
                break
        if gotmath:
            s = ' '.join(l)
            while '$(' in s:
                a = s.index('$(')
                b, nest = a + 2, 0
                while True:
                    if b >= len(s):
                        raise MMAError('unmatched $( in %r' % s)
                    if s[b] == '(':
                        nest += 1
                    elif s[b] == ')':
                        if not nest:
                            break
                        nest -= 1
                    b += 1
                s = s[:a] + str(safe_eval(s[a + 2:b].strip())) + s[b + 1:]
            l = s.split()
        return l

    def sysvar(self, s):
        """macro.sysvar: the $_XXX values the library uses."""
        if s == 'TIME':
            return fmt_num(self.QperBar)
        if s == 'SEQSIZE':
            return str(self.seqSize)
        if s == 'SWINGMODE':
            w = self.swing
            return '%s Accent=%s,%s Delay=%s,%s Skew=%s Notes=%s' % (
                'On' if w['mode'] else 'Off', int(w['accent1'] * 100), int(w['accent2'] * 100), w['delay1'],
                w['delay2'], w['skew'], w['notes'])
        if s == 'STACKVALUE':
            if not self.pushstack:
                raise MMAError('empty StackValue stack')
            return self.pushstack.pop()
        if s in ('DEBUG', 'LASTDEBUG'):
            return 'Debug=Off'
        if s == 'VOLUME':
            return str(int(self.master_volume * 100))
        if s == 'GROOVE':
            return getattr(self, 'current_groove', '')
        a = s.rfind('_')
        if a < 0:
            raise MMAError('unknown system variable $_%s' % s)
        tname, func = s[:a], s[a + 1:]
        t = self.tracks.get(tname)
        if t is None:
            raise MMAError('system variable $_%s refers to a missing track' % s)
        if func == 'VOICE':
            return ' '.join(self.voice_name(v) for v in t.voice)
        if func == 'OCTAVE':
            return ' '.join(str(o // 12) for o in t.octave)
        if func == 'VOLUME':
            return ' '.join(str(int(v * 100)) for v in t.volume)
        if func == 'ARTICULATE':
            return ' '.join(str(a) for a in t.artic)
        if func == 'ACCENT':
            r = []
            for bar in t.accent:
                r.append('{')
                for b, v in bar:
                    r.append('%g' % (b / float(BPQ) + 1))
                    r.append(str(int(v * 100)))
                r.append('}')
            return ' '.join(r)
        if func == 'HARMONY':
            return ' '.join(str(x) for x in t.harmony)
        if func == 'HARMONYONLY':
            return ' '.join(str(x) for x in t.harmonyOnly)
        if func == 'HARMONYVOLUME':
            return ' '.join(str(int(x * 100)) for x in t.harmonyVolume)
        if func == 'SPAN':
            return '%s %s' % (t.spanStart, t.spanEnd)
        if func == 'RANGE':
            return ' '.join(fmt_num(x) for x in t.chordRange)
        if func == 'DIRECTION':
            return ' '.join(t.direction)
        if func == 'UNIFY':
            return ' '.join('1' if x else '0' for x in t.unify)
        if func == 'STRUM':
            return ' '.join('0' if v is None else ('%s' % v[0] if v[0] == v[1] else '%s,%s' % v) for v in t.strum)
        if func == 'TONE':
            return ' '.join(self.tb['drums'].get(v, str(v)) for v in t.toneList)
        if func == 'VOICING':
            v = t.voicing
            return 'Mode=%s Range=%s Center=%s RMove=%s Move=%s Dir=%s' % (v.mode, v.range, v.center, v.random,
                                                                         v.bcount, v.dir)
        if func == 'SEQUENCE':
            toks = []
            for p in t.sequence:
                if not p:
                    toks.append('z')
                else:
                    key = '@@PAT%d' % len(self.patrefs)
                    self.patrefs[key] = p
                    toks.append(key)
            return ' '.join(toks)
        if func in ('RTIME', 'RVOLUME', 'RSKIP', 'RDURATION'):
            return ' '.join('0' for _ in range(self.seqSize))    # randomisation is not rendered
        if func == 'DUPROOT':
            return '  '.join(','.join(str(x // 12) for x in (l or [0])) for l in t.dupRoot)
        if func == 'INVERT':
            return ' '.join(str(x[0]) if x else '0' for x in t.invert)
        raise MMAError('unsupported system variable $_%s' % s)

    def voice_name(self, v):
        if v in self.tb['voices']:
            return self.tb['voices'][v]
        return str(v)

    # ---- tracks (alloc.trackAlloc)
    def track_alloc(self, name, err=True, spelling=None):
        if name in self.tracks:
            return self.tracks[name]
        base = name.split('-', 1)[0]
        if base not in TRACK_TYPES:
            if err:
                raise MMAError('no track class for %s' % name)
            return None
        t = Track(self, name, base)
        disp = spelling if spelling and spelling.upper() == name else name
        t.display = '-'.join(p.title() if p.isupper() or p.islower() else p[:1].upper() + p[1:]
                             for p in disp.split('-'))
        self.tracks[name] = t
        for g in self.grooves.values():            # a new track is silent in the grooves defined before it
            g['tracks'][name] = t.save()
        return t

    # ---- grooves (grooves.grooveDefineDo / grooveDo)
    def snapshot(self):
        return {'seqSize': self.seqSize, 'QperBar': self.QperBar, 'barLen': self.barLen, 'timesig': self.timesig,
                'swing': dict(self.swing), 'vratio': (self.vTRatio, self.vMRatio),
                'tracks': {n: t.save() for n, t in self.tracks.items()}}

    def apply_snapshot(self, g):
        old = self.seqSize
        self.seqSize = g['seqSize']
        self.QperBar = g['QperBar']
        self.barLen = g['barLen']
        self.timesig = g['timesig']
        self.swing = dict(g['swing'])
        self.vTRatio, self.vMRatio = g['vratio']
        for n, t in self.tracks.items():
            if n in g['tracks']:
                t.restore(g['tracks'][n])
        if old != self.seqSize:
            for t in self.tracks.values():
                t.set_seq_size()

    def groove_slot(self, name):
        slot = name.upper()
        if slot not in self.grooves and slot in self.aliases:
            slot = self.aliases[slot]
        if slot not in self.grooves:
            raise MMAError('groove %s is not defined' % name)
        return slot

    # ---------------------------------------------------------------------------------------------------------
    # Global commands

    def _simple_table(self):
        ignore = ('DOC', 'DOCVAR', 'AUTHOR', 'COMMENT', 'LABEL', 'PRINT', 'PRINTACTIVE', 'PRINTCHORD', 'DEBUG',
                  'TEMPO', 'KEYSIG', 'SEQRND', 'SEQRNDWEIGHT', 'CHORDADJUST', 'MIDI', 'MIDIDEF', 'MIDICOPYRIGHT',
                  'MIDICUE', 'MIDIFILE', 'MIDIINC', 'MIDIVOLUME', 'MIDICRESC', 'MIDIDECRESC', 'MIDIMARK',
                  'MIDISPLIT', 'MIDITEXT', 'MIDITNAME', 'CHANNELPREF', 'CHANNELINIT', 'CUT', 'FERMATA',
                  'BEATADJUST', 'TRUNCATE', 'TWEAKS', 'PLUGIN', 'SETSYNCTONE', 'SYNCHRONIZE', 'RNDSEED', 'LYRIC',
                  'SETINCPATH', 'SETLIBPATH', 'SETOUTPATH', 'SETPLUGPATH', 'SETMIDIPLAYER', 'VOICETR', 'TONETR',
                  'DRUMVOLTR', 'VOICEVOLTR', 'CRESC', 'DECRESC', 'SWELL', 'AUTOSOLOTRACKS', 'DEFCHORD', 'RESTART',
                  'SEQ', 'SHOWVARS', 'MMASTART', 'MMAEND', 'CMDLINE', 'AFTER', 'PATCH', 'DEFCALL', 'CALL',
                  'TRANSPOSE')
        quiet = ('DOC', 'DOCVAR', 'AUTHOR', 'COMMENT', 'LABEL', 'PRINT', 'DEBUG')

        def ignored(k):
            def f(ln):
                if k not in quiet:
                    self.ignored[k] += 1
            return f

        t = {k: ignored(k) for k in ignore}
        t.update({
            'SEQCLEAR': self.c_seqclear, 'SEQSIZE': self.c_seqsize, 'TIME': self.c_time, 'TIMESIG': self.c_timesig,
            'INCLUDE': self.c_include, 'USE': self.c_use, 'DEFGROOVE': self.c_defgroove, 'GROOVE': self.c_groove,
            'DEFALIAS': self.c_defalias, 'ALLTRACKS': self.c_alltracks, 'ALLGROOVES': self.c_allgrooves,
            'GROOVECLEAR': self.c_grooveclear, 'SET': self.c_set, 'NEWSET': self.c_newset, 'MSET': self.c_mset,
            'UNSET': self.c_unset, 'IF': self.c_if, 'ELSE': self.c_stray, 'ENDIF': self.c_stray,
            'IFEND': self.c_stray, 'STACKVALUE': self.c_stackvalue, 'INC': self.c_inc, 'DEC': self.c_dec,
            'VEXPAND': lambda ln: None, 'RNDSET': self.c_rndset, 'SWINGMODE': self.c_swingmode,
            'VOLUME': self.c_volume, 'ADJUSTVOLUME': self.c_adjustvolume, 'EOF': self.c_eof,
            'REPEAT': self.c_unsupported, 'GOTO': self.c_unsupported,
        })
        return t

    def c_unsupported(self, ln):
        raise MMAError('unsupported command')

    def c_stray(self, ln):
        raise MMAError('Else/EndIf without If')

    def c_eof(self, ln):
        self.src.clear()

    def c_seqclear(self, ln):
        for t in self.tracks.values():
            if t.vtype not in ('SOLO', 'ARIA'):
                t.clear_sequence()

    def c_seqsize(self, ln):
        if len(ln) != 1:
            raise MMAError('use: SeqSize N')
        n = stoi(ln[0])
        if n < 1:
            raise MMAError('bad SeqSize')
        if n != self.seqSize:
            self.seqSize = n
            for t in self.tracks.values():
                t.set_seq_size()

    def c_time(self, ln):
        ln, opts = opt2pair(ln, toupper=True)
        if len(ln) != 1:
            raise MMAError('use: Time N')
        n = ln[0].upper()
        if n in TIME_TABLE:
            if n not in ('COMMON', 'CUT'):
                a, b = n.split('/')
                self.timesig = (int(a), int(b))
            n = TIME_TABLE[n]
        else:
            n = stof(n)
            if n < 1 or n > 12:
                raise MMAError('Time must be 1..12')
        if n != self.QperBar:
            self.QperBar = n
            self.barLen = int(n * BPQ)
            for t in self.tracks.values():     # a TIME change zaps every sequence (tempo.setTime)
                t.clear_sequence()

    def c_timesig(self, ln):
        if len(ln) == 1:
            a = ln[0].upper()
            if a == 'COMMON':
                ln = ['4', '4']
            elif a == 'CUT':
                ln = ['2', '2']
            elif '/' in a:
                ln = a.split('/', 1)
        if len(ln) != 2:
            raise MMAError('use: TimeSig N D')
        self.timesig = (stoi(ln[0]), stoi(ln[1]))

    def c_include(self, ln):
        if len(ln) != 1:
            raise MMAError('use: Include FILE')
        if self.begin:
            raise MMAError('Include inside Begin/End')
        name = ln[0]
        for d in (os.path.join(self.root, 'includes'), os.path.dirname(self.path)):
            for cand in (name + '.mma', name):
                p = os.path.join(d, cand)
                if os.path.isfile(p):
                    self.run_file(p)
                    return
        raise MMAError('include file %s not found' % name)

    def c_use(self, ln):
        raise MMAError('Use of another library file is not supported')

    def c_defgroove(self, ln):
        if not ln:
            raise MMAError('use: DefGroove NAME')
        slot = ln[0].upper()
        if '/' in slot or ':' in slot:
            raise MMAError('bad groove name')
        self.grooves[slot] = self.snapshot()
        self.groove_names.setdefault(slot, ln[0])
        if len(ln) > 1:
            self.groove_docs[slot] = ' '.join(ln[1:])

    def c_groove(self, ln):
        if not ln:
            raise MMAError('use: Groove NAME')
        which = None
        if ln[0].isdigit():
            which = stoi(ln[0])
            ln = ln[1:]
        names = []
        for s in ln:
            if s == '/':
                if not names:
                    raise MMAError("'/' needs a groove before it")
                names.append(names[-1])
            else:
                names.append(self.groove_slot(s))
        if not names:
            raise MMAError('use: Groove NAME')
        slot = names[(which - 1) % len(names)] if which else names[0]
        if len(names) > 1 and not which:
            self.warn('groove lists are not rendered; using the first groove')
        self.apply_snapshot(self.grooves[slot])
        self.current_groove = slot

    def c_defalias(self, ln):
        if len(ln) != 2:
            raise MMAError('use: DefAlias GROOVE ALIAS')
        g = ln[0].upper()
        if g not in self.grooves:
            raise MMAError('DefAlias: groove %s is not defined' % ln[0])
        self.aliases[ln[1].upper()] = g

    def c_grooveclear(self, ln):
        self.grooves = {}
        self.aliases = {}

    def c_alltracks(self, ln):
        types1 = ('BASS', 'CHORD', 'ARPEGGIO', 'SCALE', 'DRUM', 'WALK', 'PLECTRUM')
        all_types = types1 + ('MELODY', 'SOLO', 'ARIA')
        ttypes, i = [], 0
        while i < len(ln) and ln[i].upper() in all_types:
            ttypes.append(ln[i].upper())
            i += 1
        if not ttypes:
            ttypes = types1
        if i >= len(ln):
            raise MMAError('AllTracks needs a command')
        cmd = ln[i].upper()
        if cmd not in self.trackfuncs:
            raise MMAError('AllTracks: unknown command %s' % cmd)
        for n, t in list(self.tracks.items()):
            if t.vtype in ttypes:
                self.trackfuncs[cmd](n, list(ln[i + 1:]))

    def c_allgrooves(self, ln):
        ln, opts = opt2pair(ln, toupper=True, notoptstop=True)
        if not ln:
            raise MMAError('AllGrooves needs a command')
        saved = self.snapshot()
        action = ln[0].upper()
        for g in list(self.grooves):
            self.apply_snapshot(self.grooves[g])
            if action in self.simple:
                self.simple[action](ln[1:])
            elif action in self.tracks and len(ln) > 1 and ln[1].upper() in self.trackfuncs:
                self.trackfuncs[ln[1].upper()](action, ln[2:])
            self.grooves[g] = self.snapshot()
        self.apply_snapshot(saved)

    # ---- variables (macro.py)
    def _vname(self, v):
        if v[0] in ('$', '_'):
            raise MMAError('bad variable name %r' % v)
        return v.upper()

    def c_set(self, ln):
        if not ln:
            raise MMAError('use: Set NAME VALUE')
        ln = list(ln)
        v = self._vname(ln.pop(0))
        t, add_space = '', False
        for a in ln:
            if a == '+':
                add_space = False
                continue
            if add_space:
                t += ' '
            t += a
            add_space = True
        self.vars[v] = t

    def c_newset(self, ln):
        if ln and self._vname(ln[0]) in self.vars:
            return
        self.c_set(ln)

    def c_rndset(self, ln):
        if len(ln) < 2:
            raise MMAError('use: RndSet NAME values')
        self.vars[self._vname(ln[0])] = ln[1]       # deterministic: the first choice

    def c_unset(self, ln):
        if len(ln) == 1:
            self.vars.pop(ln[0].upper(), None)

    def c_mset(self, ln):
        if len(ln) != 1:
            raise MMAError('use: MSet NAME')
        v = self._vname(ln[0])
        lines = []
        while True:
            l = self.read_raw()
            if l is None:
                raise MMAError('EOF looking for MSetEnd')
            if l[0].upper() in ('MSETEND', 'ENDMSET'):
                break
            lines.append(l)
        self.vars[v] = lines

    def c_stackvalue(self, ln):
        self.pushstack.append(' '.join(ln))

    def c_inc(self, ln, sign=1):
        if not ln:
            raise MMAError('use: Inc NAME')
        v = ln[0].upper()
        if v not in self.vars:
            raise MMAError('variable %s not defined' % v)
        inc = stof(ln[1]) if len(ln) > 1 else 1
        val = stof(self.vars[v]) + sign * inc
        self.vars[v] = str(int(val)) if val == int(val) else str(val)

    def c_dec(self, ln):
        self.c_inc(ln, -1)

    def c_if(self, ln):
        """macro.varIF: the block is read raw and pushed back when the test passes."""
        if len(ln) < 2:
            raise MMAError('use: If OP ...')
        action = ln[0].upper()

        def expand_v(x):
            x = x.upper()
            if x[:2] == '$$':
                x = self.vars.get(x[2:], '')
            try:
                return x.upper(), float(x)
            except ValueError:
                try:
                    return x.upper(), int(x, 0)
                except ValueError:
                    return x.upper(), None

        if action in ('DEF', 'NDEF'):
            ok = (ln[1].upper() in self.vars) == (action == 'DEF')
        elif action in ('ISEMPTY', 'ISNOTEMPTY'):
            v = self.vars.get(ln[1].upper(), '')
            ok = (v == '') == (action == 'ISEMPTY')
        elif action in ('EXISTS', 'ISDIR', 'ISFILE'):
            ok = False
        elif action in ('LT', '<', 'LE', '<=', 'EQ', '==', 'GE', '>=', 'GT', '>', 'NE', '!='):
            if len(ln) != 3:
                raise MMAError('use: If %s A B' % action)
            s1, v1 = expand_v(ln[1])
            s2, v2 = expand_v(ln[2])
            if v1 is None or v2 is None:
                v1, v2 = s1, s2
            ok = {'LT': v1 < v2, '<': v1 < v2, 'LE': v1 <= v2, '<=': v1 <= v2, 'EQ': v1 == v2, '==': v1 == v2,
                  'GE': v1 >= v2, '>=': v1 >= v2, 'GT': v1 > v2, '>': v1 > v2, 'NE': v1 != v2,
                  '!=': v1 != v2}[action]
        else:
            raise MMAError('unknown If condition %s' % action)

        def read_block():
            q, nesting = [], 0
            while True:
                l = self.read_raw()
                if l is None:
                    raise MMAError('EOF looking for EndIf')
                cmd = l[0].upper()
                if cmd == 'IF':
                    nesting += 1
                if cmd in ('IFEND', 'ENDIF', 'ELSE') and len(l) == 1:
                    if not nesting:
                        return cmd, q
                    if cmd != 'ELSE':
                        nesting -= 1
                q.append(l)

        cmd, q = read_block()
        if cmd == 'ELSE':
            _, q1 = read_block()
            if not ok:
                ok, q = True, q1
        if ok:
            self.push_lines(q)

    # ---- swing / master volume
    def c_swingmode(self, ln):
        ln, opts = opt2pair(ln, toupper=True)
        w = self.swing
        for v in ln:
            if v in ('ON', '1'):
                w['mode'] = 1
            elif v in ('OFF', '0'):
                w['mode'] = 0
            else:
                raise MMAError('SwingMode: bad option %s' % v)
        for k, o in opts:
            if k == 'SKEW':
                w['skew'] = o
                a = int(stoi(o) * BPQ / 100)
                w['l81'], w['l82'] = a, BPQ - a
            elif k == 'ACCENT':
                a1, a2 = o.split(',')
                w['accent1'], w['accent2'] = stoi(a1) / 100., stoi(a2) / 100.
            elif k == 'DELAY':
                a1, a2 = o.split(',')
                w['delay1'], w['delay2'] = stoi(a1), stoi(a2)
            elif k == 'NOTES':
                w['notes'] = stoi(o)
            else:
                raise MMAError('SwingMode: bad option %s' % k)

    def c_volume(self, ln):
        if len(ln) != 1:
            raise MMAError('use: Volume DYN')
        self.master_volume = calc_volume(ln[0], self.master_volume, self.vol_table)

    def c_adjustvolume(self, ln):
        rest, opts = opt2pair(ln, toupper=True)
        for v, r in opts:
            if v == 'RATIO':
                self.vTRatio = stof(r) / 100
                self.vMRatio = 1 - self.vTRatio
            elif v in self.vol_table:
                self.vol_table[v] = calc_volume(r, self.vol_table[v], self.vol_table)
            else:
                raise MMAError('AdjustVolume: unknown dynamic %s' % v)

    # ---------------------------------------------------------------------------------------------------------
    # Track commands

    def _track_table(self):
        ignore = ('RTIME', 'RVOLUME', 'RSKIP', 'RDURATION', 'SEQRND', 'SEQRNDWEIGHT', 'RPITCH', 'ORNAMENT',
                  'MIDIPAN', 'MIDIVOLUME', 'MIDIGLIS', 'MIDIWHEEL', 'MIDICLEAR', 'MIDISEQ', 'MIDIVOICE', 'MIDITEXT',
                  'MIDITNAME', 'MIDICUE', 'MIDIDEF', 'MIDICRESC', 'MIDIDECRESC', 'MIDINOTE', 'CHANNEL',
                  'FORCEOUT', 'RESTART', 'TRIGGER', 'FRETNOISE', 'STICKY', 'CUT', 'RIFF', 'DUPRIFF', 'CRESC',
                  'DECRESC', 'SWELL', 'ARPEGGIATE', 'STRETCH', 'DRUMTYPE', 'CHORDS')
        def ignored(k):
            def f(name, ln):
                self.ignored['<track> ' + k] += 1
            return f

        t = {k: ignored(k) for k in ignore}
        t.update({
            'DEFINE': self.t_define, 'SEQUENCE': self.t_sequence, 'VOLUME': self.t_volume, 'ACCENT': self.t_accent,
            'ARTICULATE': self.t_artic, 'OCTAVE': self.t_octave, 'MOCTAVE': self.t_moctave, 'VOICE': self.t_voice,
            'TONE': self.t_tone, 'RANGE': self.t_range, 'DIRECTION': self.t_direction, 'UNIFY': self.t_unify,
            'HARMONY': self.t_harmony, 'HARMONYONLY': self.t_harmonyonly, 'HARMONYVOLUME': self.t_harmonyvolume,
            'VOICING': self.t_voicing, 'STRUM': self.t_strum, 'STRUMADD': self.t_strumadd,
            'DUPROOT': self.t_duproot, 'INVERT': self.t_invert, 'COMPRESS': self.t_compress,
            'LIMIT': self.t_limit, 'NOTESPAN': self.t_span, 'DELAY': self.t_delay, 'SCALETYPE': self.t_scaletype,
            'COPY': self.t_copy, 'GROOVE': self.t_groove, 'SEQCLEAR': self.t_seqclear, 'ON': self.t_on,
            'OFF': self.t_off, 'TUNING': self.t_tuning, 'CAPO': self.t_capo, 'SHAPE': self.t_shape,
            'MALLET': self.t_mallet, 'CHSHARE': self.t_chshare,
        })
        return t

    def ln_expand(self, ln):
        """common.lnExpand: cut to the sequence size, '/' repeats the previous item."""
        ln = list(ln)[:self.seqSize]
        last = None
        for i, n in enumerate(ln):
            if n == '/':
                if last is None:
                    raise MMAError("'/' cannot be the first item")
                ln[i] = last
            else:
                last = n
        return ln

    def bar_offset(self, v):
        """pat.setBarOffset: '1', '2.5', '1+8', '4-16' → ticks into the bar."""
        m, p = v.find('-'), v.find('+')
        if m > -1 and p > -1:
            sp, sign = (p, 1) if m > p else (m, -1)
        elif m > -1:
            sp, sign = m, -1
        elif p > -1:
            sp, sign = p, 1
        else:
            sp, sign = None, 1
        notepart = 0
        if sp:
            notepart = self.note_len(v[sp + 1:]) * sign
            v = v[:sp]
        val = (stof(v) - 1) * BPQ + notepart
        if val < -BPQ:
            raise MMAError('bar offset before the bar')
        if val >= self.barLen:
            raise MMAError('bar offset %s past the bar end' % v)
        return int(val)

    def note_len(self, n):
        """notelen.getNoteLen: '4', '8.', '2+8', '16t', '3:8' → ticks."""
        if n.endswith(('T', 't')):
            k = stoi(n[:-1])
            return 1 if k == 0 else k
        table = {'0': 1, '1': BPQ * 4, '2': BPQ * 2, '23': BPQ * 4 // 3, '4': BPQ, '43': BPQ * 2 // 3,
                 '8': BPQ // 2, '81': self.swing['l81'], '82': self.swing['l82'], '16': BPQ // 4, '32': BPQ // 8,
                 '64': BPQ // 16, '6': BPQ // 6, '3': BPQ // 3, '5': BPQ // 5}
        n = n.replace('-', '+-').replace('++-', '+-')
        length = 0
        for a in n.split('+'):
            if a == '':
                continue
            dot = 2 if a.endswith('..') else 1 if a.endswith('.') else 0
            a = a[:len(a) - dot]
            mult = 1
            if a.startswith('-'):
                mult, a = -1, a[1:]
            if ':' in a:
                dd, nn = a.split(':')
                i = table[nn] // stoi(dd)
            elif a in table:
                i = table[a]
            else:
                raise MMAError('unknown note length %r' % n)
            i *= mult
            if dot == 2:
                i += i / 2 + i / 4
            elif dot == 1:
                i += i / 2
            length += i
        return int(length)

    # ---- patterns (pat.definePattern / defPatRiff and each class's getPgroup)
    def get_pgroup(self, trk, ev):
        a = Pg()
        vt = trk.vtype
        if vt == 'PLECTRUM':
            if len(ev) < 3:
                raise MMAError('plectrum pattern needs offset strum strings')
            a.offset = self.bar_offset(ev[0])
            a.strum = stoi(ev[1])
            a.pluckVol = self.decode_plectrum(trk, ev[2:])
            a.vol = a.pluckVol
            a.duration = 0
            return a
        a.offset = self.bar_offset(ev[0])
        if len(ev) < 2:
            raise MMAError('short pattern %r' % ev)
        a.duration = self.note_len(ev[1])
        if vt == 'CHORD':
            if len(ev) < 3:
                raise MMAError('chord pattern needs offset duration volume')
            vv = ev[2:]
            if len(vv) > 8:
                raise MMAError('more than 8 chord volumes')
            vols = [stoi(v, 'chord volume') for v in vv]
            a.vol = vols + [vols[-1]] * (8 - len(vols))
        elif vt == 'BASS':
            if len(ev) != 4:
                raise MMAError('bass pattern needs 4 fields, not %r' % ' '.join(ev))
            off = ev[2]
            while off[:1] in ('-', '+'):
                off = off[1:] + off[:1]
            point = 0
            while off[point:point + 1].isdigit():
                point += 1
            if point == 0:
                raise MMAError('bad bass note %r' % ev[2])
            n = int(off[:point])
            if n < 1:
                raise MMAError('bad bass note %r' % ev[2])
            a.addoctave = 0
            while n > 7:
                n -= 7
                a.addoctave += 12
            a.noteoffset = n - 1
            c = off[point:point + 1]
            if c in ('#', 'S'):
                a.accidental = 1
                point += 1
            elif c in ('B', '&'):
                a.accidental = -1
                point += 1
            else:
                a.accidental = 0
            for c in off[point:]:
                if c == '+':
                    a.addoctave += 12
                elif c == '-':
                    a.addoctave -= 12
                else:
                    raise MMAError('bad bass note %r' % ev[2])
            a.vol = stoi(ev[3], 'bass volume')
        else:                                   # DRUM, WALK, ARPEGGIO, SCALE
            if len(ev) != 3:
                raise MMAError('%s pattern needs 3 fields, not %r' % (vt.title(), ' '.join(ev)))
            a.vol = stoi(ev[2], 'volume')
        return a

    def decode_plectrum(self, trk, patterns):
        """patPlectrum.decodePlectrumPatterns: per-string volumes (-1 = string not touched)."""
        nstr = len(trk.tuning)
        if patterns[0].find(':') != -1 or len(patterns) == 1:
            pv = [-1] * nstr
            if len(patterns) == 1 and ':' not in patterns[0]:
                patterns = [':' + patterns[0]]
            for ps in patterns:
                if ':' not in ps:
                    raise MMAError('plectrum string spec without ":"')
                start, end = 0, nstr - 1
                a, b = ps.split(':', 1)
                if a:
                    if '-' in a:
                        s1, s2 = a.split('-')
                        if s1:
                            start = stoi(s1) - 1
                        if s2:
                            end = stoi(s2) - 1
                    else:
                        start = end = stoi(a) - 1
                if start > end:
                    start, end = end, start
                for n in range(start, end + 1):
                    s = nstr - n - 1
                    if s < 0 or s >= nstr:
                        raise MMAError('string %d does not exist' % (n + 1))
                    pv[s] = stoi(b)
            return pv
        if len(patterns) != nstr:
            raise MMAError('plectrum pattern needs %d strings' % nstr)
        return [-1 if v == '-' else stoi(v) for v in patterns]

    def define_pattern(self, trk, name, s):
        name = name.upper()
        s = s.rstrip('; ')
        self.pats[(trk.vtype, name)] = self.parse_pattern(trk, s)

    def parse_pattern(self, trk, s):
        plist = []
        for ev in [x.split() for x in s.upper().split(';')]:
            if not ev:
                continue
            more = []
            for i, e in enumerate(ev):
                if e in ('SHIFT', '*'):
                    if i == 0:
                        raise MMAError('pattern cannot start with SHIFT or *')
                    more, ev = ev[i:], ev[:i]
                    break
            if len(ev) == 1:
                key = (trk.vtype, ev[0])
                if key not in self.pats:
                    raise MMAError('%s is not a %s pattern' % (ev[0], trk.vtype.title()))
                pt = [p.clone() for p in self.pats[key]]
            else:
                pt = [self.get_pgroup(trk, ev)]
            while more:
                cmd = more.pop(0)
                if not more:
                    raise MMAError('%s needs a factor' % cmd)
                fact = more.pop(0)
                if cmd == 'SHIFT':
                    f = stof(fact)
                    new = [p.clone() for p in pt]
                    for p in new:
                        p.offset += f * BPQ
                        if p.offset < 0 or p.offset > self.barLen:
                            raise MMAError('shift %s puts a note outside the bar' % fact)
                    pt = new
                elif cmd == '*':
                    f = stoi(fact)
                    if f < 1 or f > 100:
                        raise MMAError('bad multiplier %s' % fact)
                    new, add, step = [], 0, self.barLen // f
                    for _ in range(f):
                        for p in pt:
                            z = p.clone()
                            z.offset = (z.offset // f) + add
                            z.duration //= f
                            if z.duration < 1:
                                z.duration = 1
                            new.append(z)
                        add += step
                    pt = new
                else:
                    raise MMAError('expecting SHIFT or *, not %s' % cmd)
            plist.extend(pt)
        plist.sort(key=lambda p: p.offset)
        if self.swing['mode']:
            self.swing_pattern(plist, trk.vtype)
        return plist

    def swing_pattern(self, plist, vtype):
        """swing.pattern: on-beat 8ths get the long length, off-beat 8ths move late and get the short one."""
        w = self.swing
        len8, len81, len82 = BPQ // 2, w['l81'], w['l82']
        rng, cnt = int(self.QperBar), BPQ
        if w['notes'] == 16:
            len8, len81, len82, rng, cnt = len8 / 2, len81 / 2, len82 / 2, rng * 2, cnt / 2
        on = [x * cnt for x in range(rng)]
        off = [x * cnt + len8 for x in range(rng)]
        for p in plist:
            if p.duration == len8 or (vtype == 'DRUM' and p.duration == 1):
                if p.offset in on:
                    if p.duration == len8:
                        p.duration = len81
                        p.vol = [x * w['accent1'] for x in p.vol] if isinstance(p.vol, list) else p.vol * w['accent1']
                        p.offset += w['delay1']
                elif p.offset in off:
                    if p.duration == len8:
                        p.duration = len82
                        p.vol = [x * w['accent2'] for x in p.vol] if isinstance(p.vol, list) else p.vol * w['accent2']
                    p.offset = on[off.index(p.offset)] + len81 + w['delay2']

    def t_define(self, name, ln):
        base = name.split('-')[0]
        trk = self.track_alloc(base)
        if not ln:
            raise MMAError('Define needs a name')
        pname = ln[0].upper()
        if pname in ('Z', '-') or pname.startswith('_'):
            raise MMAError('reserved pattern name %s' % pname)
        if len(ln) < 2:
            raise MMAError('Define %s has no pattern' % pname)
        self.define_pattern(trk, pname, ' '.join(ln[1:]))

    def t_sequence(self, name, ln):
        """sequence.trackSequence."""
        trk = self.tracks[name]
        if not ln:
            raise MMAError('Sequence needs patterns')
        s = ' '.join(ln)
        while s.count('{') != s.count('}'):
            nxt = self.read_raw()
            if nxt is None:
                raise MMAError('Sequence {} do not match')
            s += ' ' + ' '.join(self.expand(nxt))
        ids = 1
        while True:
            sp = s.find('{')
            if sp < 0:
                break
            s, sub = pextract(s, '{', '}', onlyone=True)
            if not sub:
                raise MMAError('no matching }')
            pn = '_%s' % ids
            ids += 1
            base = self.track_alloc(name.split('-')[0])
            saved_tuning = None
            if base.vtype == 'PLECTRUM' and base is not trk:      # inline plectrum patterns use this tuning
                saved_tuning, base.tuning = base.tuning, trk.tuning
            try:
                self.define_pattern(base, pn, sub[0])
            finally:
                if saved_tuning is not None:
                    base.tuning = saved_tuning
            s = s[:sp] + ' ' + pn + ' ' + s[sp:]
        toks = self.ln_expand(s.split())
        tmp = []
        for i, n in enumerate(toks):
            N = n.upper()
            if N in ('Z', '-'):
                tmp.append(None)
            elif N == '*':
                tmp.append(trk.sequence[i] if i < len(trk.sequence) else None)
            elif N in self.patrefs:
                tmp.append(self.patrefs[N])
            elif (trk.vtype, N) in self.pats:
                tmp.append(self.pats[(trk.vtype, N)])
            else:
                raise MMAError('track %s has no pattern %s' % (name, N))
        trk.sequence = seq_bump(tmp, self.seqSize)

    def _per_bar(self, ln):
        return seq_bump(self.ln_expand(ln), self.seqSize)

    def t_volume(self, name, ln):
        trk = self.tracks[name]
        ln = self._per_bar(ln)
        trk.volume = seq_bump([calc_volume(n, trk.volume[i], self.vol_table) for i, n in enumerate(ln)],
                              self.seqSize)

    def t_accent(self, name, ln):
        trk = self.tracks[name]
        s = ' '.join(ln)
        if not s.startswith('{'):
            s = '{' + s + '}'
        groups = []
        while s:
            if s[0] == '/':
                s = '{/}' + s[1:]
            if s[0] != '{':
                raise MMAError('Accent: missing {}')
            s, b = pextract(s, '{', '}', onlyone=True)
            groups.append('/' if b == ['/'] else b[0].split())
        out = []
        for g in self.ln_expand(groups):
            if len(g) % 2:
                raise MMAError('use: Accent beat percent ...')
            out.append([(self.bar_offset(b), stoi(v) / 100.) for b, v in zip(g[::2], g[1::2])])
        trk.accent = seq_bump(out, self.seqSize)

    @staticmethod
    def _incdec(v):
        if v.startswith('-'):
            return -1, v[1:]
        if v.startswith('+'):
            return 1, v[1:]
        return 0, v

    def t_artic(self, name, ln):
        trk = self.tracks[name]
        out = []
        for i, n in enumerate(self._per_bar(ln)):
            inc, n = self._incdec(n)
            a = stoi(n)
            a = trk.artic[i] + a * inc if inc else a
            out.append(a)
        trk.artic = seq_bump(out, self.seqSize)

    def t_octave(self, name, ln):
        trk = self.tracks[name]
        out = []
        for i, n in enumerate(self._per_bar(ln)):
            inc, n = self._incdec(n)
            o = stoi(n)
            o = trk.octave[i] // 12 + o * inc if inc else o
            if o < 0 or o > 10:
                raise MMAError('octave out of range')
            out.append(o * 12)
        trk.octave = seq_bump(out, self.seqSize)

    def t_moctave(self, name, ln):
        trk = self.tracks[name]
        trk.octave = seq_bump([(stoi(n) + 1) * 12 for n in self.ln_expand(ln)], self.seqSize)

    def decode_voice(self, n):
        v = self.tb['voice_inx'].get(n.upper())
        if v is not None:
            return v
        parts = n.split('.')
        if n[:1].isalpha() or len(parts) > 3:
            raise MMAError('voice %s is not defined' % n)
        voc = stoi(parts[0]) & 0x7f
        if len(parts) > 1:
            voc += stoi(parts[1]) << 8
        if len(parts) > 2:
            voc += stoi(parts[2]) << 16
        return voc

    def t_voice(self, name, ln):
        trk = self.tracks[name]
        ln = self.ln_expand(ln)
        if trk.vtype == 'DRUM':
            self.warn('drum kit voices are ignored')
            return
        trk.voice = seq_bump([self.decode_voice(n) for n in ln], self.seqSize)

    def t_tone(self, name, ln):
        trk = self.tracks[name]
        if trk.vtype != 'DRUM':
            raise MMAError('Tone is only for drum tracks')
        out = []
        for n in self.ln_expand(ln):
            try:
                v = int(n, 0)
                if not 0 <= v <= 127:
                    raise ValueError
            except ValueError:
                v = self.tb['drum_inx'].get(n.upper())
                if v is None:
                    raise MMAError('drum tone %s is not defined' % n)
            out.append(v)
        if not out:
            raise MMAError('Tone needs a value')
        trk.toneList = seq_bump(out, self.seqSize)

    def t_range(self, name, ln):
        trk = self.tracks[name]
        out = []
        for n in self.ln_expand(ln):
            v = stof(n)
            if v == 0:
                v = 1
            if v <= 0 or v >= 6:
                raise MMAError('Range out of range')
            out.append(v)
        trk.chordRange = seq_bump(out, self.seqSize)

    def t_direction(self, name, ln):
        trk = self.tracks[name]
        out = []
        for n in self.ln_expand(ln):
            n = n.upper()
            if n not in ('UP', 'DOWN', 'BOTH', 'RANDOM'):
                raise MMAError('unknown Direction %s' % n)
            out.append(n)
        trk.direction = seq_bump(out, self.seqSize)

    def t_unify(self, name, ln):
        trk = self.tracks[name]
        trk.unify = seq_bump([get_tf(n) for n in self.ln_expand(ln)], self.seqSize)

    def _harm(self, ln):
        out = []
        for n in self.ln_expand(ln):
            n = n.upper()
            out.append(None if n in ('-', '0', 'NONE') else n)
        return seq_bump(out, self.seqSize)

    def t_harmony(self, name, ln):
        self.tracks[name].harmony = self._harm(ln)

    def t_harmonyonly(self, name, ln):
        trk = self.tracks[name]
        trk.harmony = self._harm(ln)
        trk.harmonyOnly = self._harm(ln)

    def t_harmonyvolume(self, name, ln):
        trk = self.tracks[name]
        trk.harmonyVolume = seq_bump([stoi(n) / 100. for n in self.ln_expand(ln)], self.seqSize)

    def t_voicing(self, name, ln):
        trk = self.tracks[name]
        if trk.vtype != 'CHORD':
            raise MMAError('Voicing is only for chord tracks')
        notopt, opts = opt2pair(ln, toupper=True)
        if notopt:
            raise MMAError('Voicing takes OPT=VALUE pairs')
        v = trk.voicing                            # changed in place, as in patChord.setVoicing
        for mode, val in opts:
            if mode == 'MODE':
                valid = ('-', 'OPTIMAL', 'NONE', 'ROOT', 'COMPRESSED', 'INVERT', 'KEY', 'KEY2', 'ROOTKEY',
                         'DROP2', 'DROP2KEY', 'DROP3', 'DROP3KEY', 'DROP23', 'DROP23KEY')
                if val not in valid:
                    raise MMAError('unknown voicing mode %s' % val)
                v.mode = None if val in ('-', 'NONE', 'ROOT') else val
            elif mode == 'RANGE':
                v.range = stoi(val)
            elif mode == 'CENTER':
                v.center = stoi(val)
            elif mode == 'RMOVE':
                v.random = stoi(val)
                v.bcount = 0
            elif mode == 'MOVE':
                v.bcount = stoi(val)
                v.random = 0
            elif mode == 'DIR':
                v.dir = stoi(val)
            else:
                raise MMAError('unknown Voicing option %s' % mode)

    def t_strum(self, name, ln):
        trk = self.tracks[name]
        if trk.vtype == 'PLECTRUM':               # patPlectrum.setStrum: Start / Center / End
            if len(ln) != 1:
                raise MMAError('Plectrum Strum takes one option')
            o = ln[0].lower()
            if o not in ('start', 'center', 'end'):
                raise MMAError('Plectrum Strum: Start, Center or End')
            trk.strumCenter = {'start': 0, 'center': 1, 'end': 2}[o]
            return
        out = []
        for n in self.ln_expand(ln):
            if ',' in n:
                a, b = n.split(',', 1)
                a, b = stoi(a), stoi(b)
            else:
                a = b = stoi(n)
            if a > b:
                a, b = b, a
            out.append(None if a == 0 and b == 0 else (a, b))
        trk.strum = seq_bump(out, self.seqSize)

    def t_strumadd(self, name, ln):
        self.tracks[name].strumAdd = seq_bump([stoi(n) for n in self.ln_expand(ln)], self.seqSize)

    def t_duproot(self, name, ln):
        trk = self.tracks[name]
        if trk.vtype != 'CHORD':
            self.warn('DupRoot ignored in %s tracks' % trk.vtype)
            return
        out = []
        for n in self.ln_expand(ln):
            out.append([stoi(v) * 12 for v in n.split(',') if stoi(v)])
        trk.dupRoot = seq_bump(out, self.seqSize)

    def t_invert(self, name, ln):
        trk = self.tracks[name]
        out = []
        for n in self.ln_expand(ln):
            if ',' in n:
                a, b = (stoi(x) for x in n.split(',', 1))
            else:
                a = b = stoi(n)
            out.append([] if a == 0 and b == 0 else [min(a, b), max(a, b)])
        trk.invert = seq_bump(out, self.seqSize)

    def t_compress(self, name, ln):
        self.tracks[name].compress = seq_bump([1 if get_tf(n) else 0 for n in self.ln_expand(ln)], self.seqSize)

    def t_limit(self, name, ln):
        trk = self.tracks[name]
        rest, opts = opt2pair(ln, toupper=True)
        mode, force = 0, False
        for k, o in opts:
            if k == 'DROP':
                mode = stoi(o)
            elif k == 'FORCE':
                force = get_tf(o)
        if len(rest) != 1:
            raise MMAError('use: Limit N')
        n = 0 if rest[0] in ('OFF', 'FALSE') else stoi(rest[0])
        trk.chordLimit = [n, mode, force]

    def t_span(self, name, ln):
        if len(ln) != 2:
            raise MMAError('use: NoteSpan START END')
        a, b = stoi(ln[0]), stoi(ln[1])
        if not (0 <= a < b <= 127) or b - a < 11:
            raise MMAError('bad NoteSpan')
        self.tracks[name].spanStart, self.tracks[name].spanEnd = a, b

    def t_delay(self, name, ln):
        trk = self.tracks[name]
        out = []
        for n in self.ln_expand(ln):
            sign = -1 if n.startswith('-') else 1
            out.append(self.note_len(n.lstrip('+-')) * sign)
        trk.delay = seq_bump(out, self.seqSize)

    def t_scaletype(self, name, ln):
        trk = self.tracks[name]
        out = []
        for n in self.ln_expand(ln):
            n = n.upper()
            if n not in ('CHROMATIC', 'SCALE', 'AUTO', 'CHORD'):
                raise MMAError('bad ScaleType %s' % n)
            out.append(n)
        trk.scaleType = seq_bump(out, self.seqSize)

    def t_copy(self, name, ln):
        """grooves.trackCopy."""
        if ln and ln[0].upper() == 'TO':
            for dest in ln[1:]:
                self.track_alloc(dest.upper())
                self.t_copy(dest.upper(), [name])
            return
        if ln and ln[0].upper() == 'FROM':
            ln = ln[1:]
        if len(ln) != 1:
            raise MMAError('Copy needs one track')
        src = ln[0].upper()
        gname = None
        if '::' in src:
            gname, src = src.split('::', 1)
        if src not in self.tracks:
            raise MMAError('Copy: track %s not defined' % src)
        s, d = self.tracks[src], self.tracks[name]
        if s.vtype != d.vtype:
            raise MMAError('Copy: tracks must be of the same type')
        if gname:                                   # 'Copy Groove::Track': the track as that groove has it
            saved = self.snapshot()
            self.apply_snapshot(self.grooves[self.groove_slot(gname.split(':', 1)[0])])
            data = s.save()
            self.apply_snapshot(saved)
        else:
            data = s.save()
        d.restore(data)

    def t_groove(self, name, ln):
        if len(ln) != 1:
            raise MMAError('use: TRACK Groove NAME')
        slot = self.groove_slot(ln[0])
        self.tracks[name].restore(self.grooves[slot]['tracks'][name])

    def t_seqclear(self, name, ln):
        for n, t in self.tracks.items():
            if n.startswith(name):
                t.clear_sequence()

    def t_on(self, name, ln):
        self.tracks[name].disable = False

    def t_off(self, name, ln):
        self.tracks[name].disable = True

    def t_tuning(self, name, ln):
        trk = self.tracks[name]
        if trk.vtype != 'PLECTRUM':
            raise MMAError('Tuning is only for plectrum tracks')
        trk.set_tuning(ln)

    def t_capo(self, name, ln):
        trk = self.tracks[name]
        if trk.vtype != 'PLECTRUM' or len(ln) != 1:
            raise MMAError('use: PLECTRUM Capo N')
        trk.capo = stoi(ln[0])

    def t_shape(self, name, ln):
        trk = self.tracks[name]
        if trk.vtype != 'PLECTRUM':
            raise MMAError('Shape is only for plectrum tracks')
        if not ln:
            trk.shapes = {}
        elif len(ln) == 1:
            trk.shapes.pop(ln[0], None)
        else:
            trk.shapes[ln[0]] = [None if x in ('-', 'x', 'X', 'n') else stoi(x) for x in ln[1:]]

    def t_chshare(self, name, ln):
        """pat.setChShare: the first ChShare gives the track the other track's voice (and MIDI channel)."""
        trk = self.tracks[name]
        if len(ln) != 1 or getattr(trk, 'chshared', False):
            return
        src = self.track_alloc(ln[0].upper())
        if src is trk:
            raise MMAError('ChShare with itself')
        trk.voice = list(src.voice)
        trk.chshared = True

    def t_mallet(self, name, ln):
        trk = self.tracks[name]
        if trk.vtype == 'PLECTRUM':
            return
        for l in ln:
            if '=' not in l:
                raise MMAError('Mallet options are OPT=VALUE')
            mode, val = l.upper().split('=', 1)
            if mode == 'RATE':
                trk.mallet = 0 if val in ('0', 'NONE') else self.note_len(val)
            elif mode == 'DECAY':
                trk.malletDecay = stof(val) / 100.
            else:
                raise MMAError('unknown Mallet option %s' % mode)


def fmt_num(x):
    return str(int(x)) if float(x) == int(x) else str(x)


# ---------------------------------------------------------------------------------------------------------------
# Rendering one groove into notes (MMA pat.bar / trackBar / sendChord / sendNote), over the C major chord.

class Runtime:
    """Per-track state that MMA keeps across bars while a song plays. Reset at the start of every part."""

    def __init__(self, seed):
        self.rng = random.Random(seed)
        self.lastChord = []         # chord voicing (Optimal)
        self.sortDirection = 0      # chord strum direction (BOTH alternates)
        self.arpOffset = -1
        self.arpDirection = 1
        self.lastDirection = None
        self.lastRange = None
        self.walkChoice = 0
        self.scale = {'lastNote': -1, 'lastChord': None, 'lastStype': None, 'lastDirect': None,
                      'lastRange': None, 'sOffset': 0, 'notes': [], 'dirfact': 1}
        self.vib = None             # plectrum strings: [note, start tick, velocity] or None


class Renderer:
    """Plays a restored groove for N bars and collects (tick, duration, note, velocity, unify) per track."""

    def __init__(self, it, seed_key):
        self.it = it
        self.seed_key = seed_key
        self.stats = Counter()

    def render(self, nbars):
        it = self.it
        out = OrderedDict()
        rts = {}
        bar_len = it.barLen
        for b in range(nbars):
            sc = b % it.seqSize
            tick0 = b * bar_len
            for name, trk in it.tracks.items():
                if trk.vtype not in RENDERED_TYPES or trk.disable:
                    continue
                pattern = trk.sequence[sc]
                if not pattern:
                    continue
                rt = rts.get(name)
                if rt is None:
                    rt = rts[name] = Runtime(zlib.crc32(('%s|%s' % (self.seed_key, name)).encode()))
                notes = out.setdefault(name, [])
                getattr(self, 'bar_' + trk.vtype.lower())(trk, sc, pattern, tick0, notes, rt)
        # Plectrum strings still ringing stop at the end of the part.
        for name, rt in rts.items():
            trk = it.tracks[name]
            if trk.vtype == 'PLECTRUM' and rt.vib:
                for s in range(len(rt.vib)):
                    self.end_vibration(trk, (nbars - 1) % it.seqSize, s, bar_len, (nbars - 1) * bar_len,
                                       out[name], rt)
        return out

    # ---- shared helpers (pat.py)
    def adjust_volume(self, trk, sc, v, beat):
        """pat.adjustVolume without the random parts (RSkip, RVolume)."""
        if not v:
            return 0
        track_adj = trk.volume[sc]
        if not track_adj:
            return 0
        track_adj *= self.it.vTRatio
        full_adj = self.it.master_volume
        if not full_adj:
            return 0
        full_adj *= self.it.vMRatio
        v *= (track_adj + full_adj)
        for b, a in trk.accent[sc]:
            if b == beat:
                v += v * a
        if v > 127:
            v = 127
        elif v < 1:
            v = 1
        return int(v)

    def adjust_note(self, trk, sc, n):
        n += trk.octave[sc]
        while n < trk.spanStart:
            n += 12
        while n > trk.spanEnd:
            n -= 12
        return n

    @staticmethod
    def get_dur(trk, sc, d):
        d = (d * trk.artic[sc]) // 100
        if d <= 0:
            d = 1
        return int(d)

    @staticmethod
    def get_strum(trk, sc):
        s = trk.strum[sc]
        if not s:
            return 0
        a, b = s
        return a if a == b else (a + b) // 2      # MMA picks at random in a..b; we take the middle

    def send_note(self, trk, sc, offset, duration, note, vel, tick0, out):
        """pat.sendNote (with Mallet repeats and Delay)."""
        if not vel:
            return
        delay = trk.delay[sc]
        rptr = trk.mallet
        if rptr and duration > rptr:
            ll = self.get_dur(trk, sc, rptr)
            offs = 0
            for _ in range(int(duration // rptr)):
                out.append((tick0 + offset + offs + delay, ll, note, vel, False))
                offs += rptr
                if trk.malletDecay:
                    vel = max(1, min(127, int(vel + vel * trk.malletDecay)))
        else:
            out.append((tick0 + offset + delay, duration, note, vel, bool(trk.unify[sc])))

    def send_chord(self, trk, sc, chord, duration, offset, tick0, out):
        """pat.sendChord: strum spreads the notes; later notes are shortened so all end together."""
        strum = self.get_strum(trk, sc)
        strum_add = trk.strumAdd[sc]
        min_duration = duration // 3 if strum else 0
        strum_offset = 0
        duration = self.get_dur(trk, sc, duration)
        at = snap(offset)
        for n, vol in chord:
            self.send_note(trk, sc, int(at + strum_offset), duration, self.adjust_note(trk, sc, n),
                           self.adjust_volume(trk, sc, vol, offset), tick0, out)
            if strum:
                strum += strum_add
                strum_offset += strum
                duration -= strum
                if duration < min_duration:
                    duration = min_duration

    def harm_list(self, trk, sc, note, chord, vol, rng):
        if not trk.harmony[sc]:
            return []
        h = harmonize(trk.harmony[sc], note, chord, rng)
        return [(x, vol * trk.harmonyVolume[sc]) for x in h]

    # ---- DRUM (patDrum.trackBar)
    def bar_drum(self, trk, sc, pattern, tick0, out, rt):
        for p in pattern:
            self.send_note(trk, sc, snap(p.offset), self.get_dur(trk, sc, p.duration), trk.toneList[sc],
                           self.adjust_volume(trk, sc, p.vol, p.offset), tick0, out)

    # ---- CHORD (patChord.trackBar)
    def bar_chord(self, trk, sc, pattern, tick0, out, rt):
        for p in pattern:
            ch = CNotes()
            vmode = trk.voicing.mode
            vols = list(p.vol[0:ch.noteListLen])
            if trk.chordLimit[0]:
                ch.limit(*trk.chordLimit)
            if trk.compress[sc] and not vmode:
                ch.compress()
            if vmode:
                self.chord_voicing(trk, ch, rt)
            if trk.invert[sc]:
                ch.invert(trk.invert[sc][0])
            nl = ch.noteList
            for j in range(len(nl) - 1):            # soften a note a semitone from another
                r = nl[j]
                for i in range(j + 1, len(nl)):
                    if nl[i] in (r - 1, r + 1, r - 13, r + 13) and vols[i] >= vols[0]:
                        vols[j] = vols[i] // 2
                        break
            loo = list(zip(nl, vols))
            dup = trk.dupRoot[sc]
            if dup:
                v = [x for x in vols if x > 0]
                if v:
                    v = int((sum(v) // len(v)) * trk.harmonyVolume[sc])
                    for nn in dup:
                        loo.append((nn + ch.rootNote, v))
            sd = trk.direction[sc]
            if sd == 'BOTH':
                rt.sortDirection = 0 if rt.sortDirection else 1
            elif sd == 'DOWN':
                rt.sortDirection = 1
            elif sd == 'RANDOM':
                rt.sortDirection = rt.rng.randint(0, 1)
            else:
                rt.sortDirection = 0
            if self.get_strum(trk, sc):
                loo.sort()
                if rt.sortDirection:
                    loo.reverse()
            self.send_chord(trk, sc, loo, p.duration, p.offset, tick0, out)

    def chord_voicing(self, trk, ch, rt):
        """patChord.chordVoicing for the C chord (moving voicings stay put: they move only between chords)."""
        v = trk.voicing
        m = v.mode
        if m == 'OPTIMAL':
            ch.center1(rt.lastChord)
            if not (v.bcount or v.random):
                ch.center2(v.center, v.range // 2)
        elif m == 'KEY':
            ch.keycenter()
        elif m == 'KEY2':
            ch.key2center()
        elif m == 'ROOTKEY':
            ch.rootkey()
        elif m == 'COMPRESSED':
            ch.compress()
        elif m == 'INVERT':
            ch.compress()
        elif m in ('DROP2', 'DROP2KEY'):
            ch.drop(-2)
            if m.endswith('KEY'):
                ch.keycenter()
        elif m in ('DROP3', 'DROP3KEY'):
            ch.drop(-3)
            if m.endswith('KEY'):
                ch.keycenter()
        elif m in ('DROP23', 'DROP23KEY'):
            ch.drop(-2)
            ch.drop(-3)
            if m.endswith('KEY'):
                ch.keycenter()
        rt.lastChord = ch.noteList[:]

    # ---- BASS (patBass.trackBar)
    def bar_bass(self, trk, sc, pattern, tick0, out, rt):
        for p in pattern:
            note = C_SCALE[p.noteoffset] + p.addoctave + p.accidental
            nl = [] if trk.harmonyOnly[sc] else [(note, p.vol)]
            hl = self.harm_list(trk, sc, note, list(C_NOTES), p.vol, rt.rng)
            self.send_chord(trk, sc, nl + hl, p.duration, p.offset, tick0, out)

    # ---- WALK (patWalk.trackBar): C D E F G A (G F E D), the root on beat 1, MMA's moves from a seeded random
    def bar_walk(self, trk, sc, pattern, tick0, out, rt):
        d = trk.direction[sc]
        for p in pattern:
            notes = list(C_SCALE[0:6])
            if d not in ('UP', 'DOWN'):
                b = list(C_SCALE[1:5])
                b.reverse()
                notes += b
            if d == 'DOWN':
                notes.reverse()
            if rt.walkChoice >= len(notes) or rt.walkChoice < 0:
                rt.walkChoice = 0
            if p.offset == 0:                 # MMA: the root on beat 1 about half the time; here always
                rt.walkChoice = 0
            note = notes[rt.walkChoice]
            if d in ('UP', 'DOWN'):
                rt.walkChoice += 1
            elif d == 'RANDOM':
                rt.walkChoice += rt.rng.choice((0, 1, -1))
            else:
                rt.walkChoice += rt.rng.choice((-1, 0, 0, 2, 2, 1, 1, 1, 1, 1, 1, 1))
            nl = [] if trk.harmonyOnly[sc] else [(note, p.vol)]
            hl = self.harm_list(trk, sc, note, list(C_NOTES), p.vol, rt.rng)
            self.send_chord(trk, sc, nl + hl, p.duration, p.offset, tick0, out)

    # ---- ARPEGGIO (patArpeggio.trackBar)
    def bar_arpeggio(self, trk, sc, pattern, tick0, out, rt):
        direct = trk.direction[sc]
        if direct != rt.lastDirection:
            rt.arpOffset, rt.arpDirection, rt.lastDirection = -1, 1, direct
        crange = trk.chordRange[sc]
        if crange != rt.lastRange:
            rt.arpOffset, rt.arpDirection, rt.lastRange = -1, 1, crange
        for p in pattern:
            ch = CNotes()
            if direct == 'DOWN':
                rt.arpDirection = -1
            if trk.chordLimit[0]:
                ch.limit(*trk.chordLimit)
            if trk.compress[sc]:
                ch.compress()
            if trk.invert[sc]:
                ch.invert(trk.invert[sc][0])
            our, octave = [], 0
            for _ in range(int(crange)):
                our.extend(x + octave for x in ch.noteList)
                octave += 12
            fr = crange - int(crange)
            if fr:
                fr = max(2, int(ch.noteListLen * fr))
                our.extend(x + octave for x in ch.noteList[:fr])
            if direct == 'BOTH':
                if rt.arpOffset < 0:
                    rt.arpOffset, rt.arpDirection = 1, 1
                elif rt.arpOffset >= len(our):
                    rt.arpOffset, rt.arpDirection = len(our) - 2, -1
            elif direct == 'UP':
                if rt.arpOffset >= len(our) or rt.arpOffset < 0:
                    rt.arpOffset, rt.arpDirection = 0, 1
            elif direct == 'DOWN':
                if rt.arpOffset < 0 or rt.arpOffset >= len(our):
                    rt.arpOffset, rt.arpDirection = len(our) - 1, -1
            if direct == 'RANDOM':
                note = rt.rng.choice(our)
            else:
                note = our[max(0, min(len(our) - 1, rt.arpOffset))]
            rt.arpOffset += rt.arpDirection
            nl = [] if trk.harmonyOnly[sc] else [(note, p.vol)]
            hl = self.harm_list(trk, sc, note, our, p.vol, rt.rng)
            self.send_chord(trk, sc, nl + hl, p.duration, p.offset, tick0, out)

    # ---- SCALE (patScale.trackBar)
    def bar_scale(self, trk, sc, pattern, tick0, out, rt):
        st = rt.scale
        direct = trk.direction[sc]
        if trk.chordRange[sc] != st['lastRange']:
            st['lastRange'] = trk.chordRange[sc]
            st['lastChord'] = None
        if st['lastDirect'] != direct:
            st['lastDirect'] = direct
            st['lastChord'] = None
        for p in pattern:
            ch = CNotes()
            this_chord = ch.tonic + ch.chordType
            stype = trk.scaleType[sc]
            if this_chord != st['lastChord'] or stype != st['lastStype']:
                st['lastChord'], st['lastStype'] = this_chord, stype
                if stype == 'CHROMATIC':
                    nlist = [ch.rootNote + x for x in range(12)]
                elif stype == 'CHORD':
                    nlist = ch.noteList[:]
                else:
                    nlist = list(ch.scaleList)
                ln, o, notes = trk.chordRange[sc], 0, []
                while ln >= 1:
                    notes.extend(a + o for a in nlist)
                    o += 12
                    ln -= 1
                if 0 < ln < 1:
                    k = max(2, int(len(nlist) * ln))
                    notes.extend(a + o for a in nlist[:k])
                st['notes'] = notes
                if direct == 'DOWN':
                    st['dirfact'] = -1
                    if st['lastNote'] == -1:
                        st['sOffset'] = len(notes) - 1
                else:
                    st['sOffset'], st['dirfact'] = 0, 1
                if st['lastNote'] > -1:
                    if st['lastNote'] in notes:
                        st['sOffset'] = notes.index(st['lastNote'])
                    else:
                        st['sOffset'] = len(notes) - 1
                        for i, a in enumerate(notes):
                            if a > st['lastNote']:
                                st['sOffset'] = i
                                break
            notes = st['notes']
            if st['sOffset'] >= len(notes):
                if direct == 'BOTH':
                    st['dirfact'], st['sOffset'] = -1, len(notes) - 2
                else:
                    st['sOffset'] = 0
            elif st['sOffset'] < 0:
                if direct == 'BOTH':
                    st['dirfact'], st['sOffset'] = 1, 1
                else:
                    st['sOffset'] = len(notes) - 1
            if direct == 'RANDOM':
                note = rt.rng.choice(notes)
            else:
                note = notes[st['sOffset']]
                st['sOffset'] += st['dirfact']
            st['lastNote'] = note
            nl = [] if trk.harmonyOnly[sc] else [(note, p.vol)]
            hl = self.harm_list(trk, sc, note, list(C_NOTES), p.vol, rt.rng)
            self.send_chord(trk, sc, nl + hl, p.duration, p.offset, tick0, out)

    # ---- PLECTRUM (patPlectrum.trackBar): strings ring until the same string is plucked or damped again
    def fretboard_note(self, trk, sc, string_no, chord, start, prev):
        open_string = trk.tuning[string_no] + trk.capo
        frets = {}
        for n, note in enumerate(chord[start:]):
            fret_no = (note - open_string % 12) % 12
            frets[fret_no] = {'pitch': self.adjust_note(trk, sc, open_string + fret_no), 'fretNo': fret_no}
        if prev:
            f = prev['fretNo']
            for cand in (f, f - 1, f - 2):
                if cand in frets:
                    return frets[cand]
            if f + 1 in frets and f <= 3:
                return frets[f + 1]
        return frets[min(frets)]

    def fretboard_notes(self, trk, sc, chord):
        n = len(trk.tuning)
        notes = []
        if len(chord) >= 5 or n >= 8:
            prev = None
            for s in range(n):
                prev = self.fretboard_note(trk, sc, s, chord, 0, prev)
                notes.append(prev)
        else:
            prev = None
            for s in range(n):
                prev = self.fretboard_note(trk, sc, s, chord[:3], 0, prev)
                notes.append(prev)
        notes[0]['duplicate'] = False
        for s in range(1, n):
            notes[s]['duplicate'] = notes[s - 1]['pitch'] == notes[s]['pitch']
        return notes

    def end_vibration(self, trk, sc, s, offset, tick0, out, rt):
        v = rt.vib[s]
        if v is None:
            return
        o = offset - trk.artic[sc]
        while o + tick0 <= v[1]:
            o += 1
        out.append((v[1], tick0 + o - v[1], v[0], v[2], None))
        rt.vib[s] = None

    def bar_plectrum(self, trk, sc, pattern, tick0, out, rt):
        if rt.vib is None or len(rt.vib) != len(trk.tuning):
            rt.vib = [None] * len(trk.tuning)
        for p in pattern:
            if len(trk.tuning) != len(p.pluckVol):
                self.it.warn('plectrum pattern and tuning lengths differ')
                continue
            count = sum(1 for v in p.pluckVol if v != -1)
            if 'C' in trk.shapes:
                notes = []
                for s, fret in enumerate(trk.shapes['C']):
                    pitch = trk.tuning[s] if fret is None else self.adjust_note(trk, sc, trk.tuning[s] + fret)
                    notes.append({'pitch': pitch, 'fretNo': fret, 'duplicate': False})
            else:
                notes = self.fretboard_notes(trk, sc, list(C_NOTES))
            idx = 0
            at = snap(p.offset)
            for s, vol in enumerate(p.pluckVol):
                if p.strum:
                    if trk.strumCenter == 0:
                        so = at + p.strum * idx
                    elif trk.strumCenter == 1:
                        so = at + p.strum * (idx - count / 2.0)
                    else:
                        so = at + p.strum * (count - idx - 1)
                    if p.strum < 0:
                        so += -p.strum * count
                else:
                    so = at
                if vol == -1:
                    if rt.vib[s] is not None and notes[s]['pitch'] != rt.vib[s][0]:
                        self.end_vibration(trk, sc, s, so, tick0, out, rt)
                    continue
                idx += 1
                self.end_vibration(trk, sc, s, so, tick0, out, rt)
                if vol >= 1:
                    n = notes[s]
                    if n['duplicate'] or n['fretNo'] is None:
                        continue
                    ov = self.adjust_volume(trk, sc, vol, p.offset)
                    rt.vib[s] = [n['pitch'], tick0 + int(so), ov] if ov else None


# ---------------------------------------------------------------------------------------------------------------
# From MMA notes to app events

def settle_notes(notes, bar_len, part_len):
    """midi.addPairToTrack's same-pitch rules: a note still sounding when the same pitch starts again is cut there,
    or, with Unify, joined with the new one. Unify joins only inside a bar (the app does not re-voice a held note
    when the chord changes). Plectrum notes (unify None) are already final. Every note ends by the part end."""
    out = []
    last = {}
    for (on, dur, note, vel, unify) in notes:
        if unify is None:
            out.append([on, dur, note, vel])
            continue
        off = on + dur
        k = last.get(note)
        if k is not None:
            prev = out[k]
            poff = prev[0] + prev[1]
            if on <= poff <= off:
                same_bar = int(prev[0] // bar_len) == int(on // bar_len)
                if unify and same_bar:
                    prev[1] = off - prev[0]
                    continue
                prev[1] = on - prev[0]
        last[note] = len(out)
        out.append([on, dur, note, vel])
    res = []
    for on, dur, note, vel in out:
        if dur <= 0:
            continue
        on = on % part_len                    # a push before beat 1 belongs at the end of the loop
        res.append([on, dur, note, vel])
    # A note may ring past the part end (the loop goes on), but not into the same pitch at the loop start.
    starts = {}
    for on, dur, note, vel in res:
        starts.setdefault(note, []).append(on)
    for r in res:
        end = r[0] + r[1]
        if end > part_len:
            nxt = [t + part_len for t in starts[r[2]] if t + part_len < end and t + part_len > r[0]]
            if nxt:
                r[1] = min(nxt) - r[0]
    return [tuple(r) for r in res if r[1] > 0]


def snap(offset):
    """MMA authors write triplet positions as 1.33 / 1.66 (or 0.666 pushes), which land a tick or two before the
    third of the beat. The onset is moved onto the exact third; strum offsets are added after this."""
    k = round(offset / 64.0) * 64
    return k if 0 < abs(k - offset) <= 2.5 else offset


def rnd3(x):
    v = round(x + 0.0, 3)
    return int(v) if v == int(v) else v


# ---------------------------------------------------------------------------------------------------------------
# Library metadata: category and a default tempo per file (MMA grooves carry no tempo). Tempos are quarter-note BPM
# as the app counts them; where the MMA doc text names a tempo, that one is used (comments).

FILE_META = {
    '50srock': ('Rock & Pop', 130), '60srock': ('Rock & Pop', 126), '68march': ('March & Polka', 168),
    '68swing': ('Jazz & Swing', 150), '8beat': ('Rock & Pop', 120), 'afro-cuban': ('Latin', 150),
    'arpeggio44': ('Ballad', 72), 'arpeggio68': ('Ballad', 84), 'arpeggiowaltz': ('Waltz', 96),
    'ballad': ('Ballad', 72), 'ballad128': ('Ballad', 60), 'ballad68': ('Ballad', 90),
    'basicrock': ('Rock & Pop', 120), 'bebop': ('Jazz & Swing', 140),          # doc: 120 to 150
    'beguine': ('Latin', 124), 'bigband': ('Jazz & Swing', 140), 'bluefolk': ('Country & Folk', 100),
    'bluegrass': ('Country & Folk', 160), 'blues': ('Blues & Soul', 100), 'blues128': ('Blues & Soul', 76),
    'blues68': ('Blues & Soul', 78), 'boggiewoggie': ('Blues & Soul', 160), 'bolero': ('Latin', 100),
    'boneym': ('Dance', 124), 'bossanova': ('Latin', 128), 'broadwaywaltz': ('Waltz', 150),
    'bubblerock': ('Rock & Pop', 124), 'bvfunk': ('Blues & Soul', 120),
    'bwmarch': ('March & Polka', 240),                                          # doc: 248 (app max 240)
    'calypso': ('Latin', 170), 'chacha': ('Latin', 120), 'charleston': ('Jazz & Swing', 220),  # doc: 200-300
    'countryblues': ('Country & Folk', 110), 'countryswing': ('Country & Folk', 150),
    'countrywaltz': ('Waltz', 132), 'cubanguitar': ('Latin', 90), 'descendingjazz': ('Jazz & Swing', 120),
    'desert': ('World', 140), 'dixie': ('Jazz & Swing', 200),                   # doc: around 200
    'dixiemarch': ('March & Polka', 200), 'doowop': ('Rock & Pop', 180),       # doc: around 180
    'easyswing': ('Jazz & Swing', 120), 'eewaltz': ('Waltz', 132), 'evansish': ('Jazz & Swing', 100),
    'fastblues': ('Blues & Soul', 140), 'fastjazzwaltz': ('Waltz', 200), 'fastswing': ('Jazz & Swing', 200),
    'fastwaltz': ('Waltz', 200), 'folk': ('Country & Folk', 100), 'folkballad': ('Country & Folk', 72),
    'folkrock': ('Rock & Pop', 120), 'folkyjazz': ('Jazz & Swing', 110), 'foxtrot': ('Dance', 120),
    'frenchwaltz': ('Waltz', 160), 'guitarballad': ('Ballad', 96), 'gypsyjazz': ('Jazz & Swing', 180),
    'hillcountry': ('Country & Folk', 140), 'hymn': ('Other', 80), 'jazz-54': ('Jazz & Swing', 160),
    'jazzguitar': ('Jazz & Swing', 90), 'jazzrhumba': ('Latin', 110), 'jazzrock': ('Jazz & Swing', 130),
    'jazzwaltz': ('Waltz', 150), 'jive': ('Dance', 160), 'latinwaltz': ('Waltz', 140), 'lfusion': ('Latin', 120),
    'lighttango': ('Latin', 120), 'lullaby': ('Ballad', 80), 'mambo': ('Latin', 180),
    'march': ('March & Polka', 220), 'merengue': ('Latin', 220), 'modernjazz': ('Jazz & Swing', 130),
    'modernjazzwaltz': ('Waltz', 150), 'nitejazz': ('Jazz & Swing', 60),        # doc: 56 bpm Chelsea Bridge
    'pianoballad': ('Ballad', 72), 'polka': ('March & Polka', 220), 'popballad': ('Ballad', 76),
    'popspiritual': ('Blues & Soul', 70), 'quickstep': ('Dance', 200), 'ragtime': ('Jazz & Swing', 200),  # doc
    'rb-ballad': ('Blues & Soul', 70), 'rb': ('Blues & Soul', 110), 'rhumba': ('Latin', 120),
    'rock-128': ('Rock & Pop', 68), 'rockballad': ('Ballad', 80), 'rockwaltz': ('Waltz', 120),
    'salsa': ('Latin', 180), 'samba': ('Latin', 200), 'showtune': ('Other', 100),
    'shuffleboggie': ('Blues & Soul', 130), 'ska': ('World', 220), 'slowblues': ('Blues & Soul', 66),
    'slowbolero': ('Latin', 80), 'slowbroadway': ('Other', 100), 'slowcountry': ('Country & Folk', 76),
    'slowdesert': ('World', 80), 'slowjazz': ('Jazz & Swing', 80), 'slowspiritual': ('Blues & Soul', 66),
    'softrock': ('Rock & Pop', 130), 'softshoe': ('Dance', 120), 'son': ('Latin', 110),
    'spiritual': ('Blues & Soul', 140),                                         # doc: 120 to 180
    'stringballad': ('Ballad', 66), 'strut': ('Rock & Pop', 92), 'swing': ('Jazz & Swing', 130),
    'tango': ('Latin', 120), 'trance': ('Dance', 136), 'twist': ('Dance', 156), 'vienesewaltz': ('Waltz', 180),
    'waltz': ('Waltz', 120), 'westernswing': ('Country & Folk', 150), 'zydeco': ('Country & Folk', 130),
}

NAME_OVERRIDES = {
    '68MARCH': 'March 6/8', '68SWING': 'Swing 6/8', 'AFRO-CUBAN': 'Afro-Cuban', 'BALLAD128': 'Ballad 12/8',
    'BALLAD68': 'Ballad 6/8', 'BLUES128': 'Blues 12/8', 'BLUES68': 'Blues 6/8', 'ARPEGGIO68': 'Arpeggio 6/8',
    'ROCK128': 'Rock 12/8', 'ROCK128PLAIN': 'Rock 12/8 Plain', 'JAZZ54': 'Jazz 5/4', 'LFUSION': 'Latin Fusion',
    'EEWALTZ': 'Eastern European Waltz', 'EEWALTZWALK': 'Eastern European Waltz Walk', 'R&B': 'R&B',
    'R&B-BALLAD': 'R&B Ballad', 'BVFUNK': 'BV Funk', 'BWMARCH': 'Broadway March', 'BOGGIEWOGGIE': 'Boogie Woogie',
    'SHUFFLEBOGGIE': 'Shuffle Boogie', 'RAGTIME': 'Ragtime', 'SOFTSHOE': 'Soft Shoe', 'DOOWOP': 'Doo Wop',
    'ARPEGGIO4': 'Arpeggio Quarters', 'ARPEGGIO8': 'Arpeggio Eighths', 'ARPEGGIO48': 'Arpeggio Mixed',
    'VIENESEWALTZ': 'Viennese Waltz', 'FOLKYJAZZGUITAR': 'Folky Jazz Guitar', 'FOLKYJAZZPIANO': 'Folky Jazz Piano',
    'QUICKSTEP': 'Quickstep', 'FOXTROT': 'Foxtrot', 'BLUEGRASS': 'Bluegrass', 'CHACHA': 'Cha-Cha',
    'BONEYM': 'Boney M', 'BIGBAND': 'Big Band', 'BIGBAND8': 'Big Band 8',
}


def humanize(name):
    up = name.upper()
    if up in NAME_OVERRIDES:
        return NAME_OVERRIDES[up]
    for k in sorted(NAME_OVERRIDES, key=len, reverse=True):     # Blues68Walk → 'Blues 6/8' + ' Walk'
        if up.startswith(k) and len(up) > len(k):
            return NAME_OVERRIDES[k] + ' ' + humanize(name[len(k):])
    s = re.sub(r'(?<=[a-z])(?=[A-Z0-9])', ' ', name)
    s = re.sub(r'(?<=[A-Z])(?=[A-Z][a-z])', ' ', s)
    s = re.sub(r'(?<=[0-9])(?=[A-Z][a-z])', ' ', s)
    s = s.replace('-', ' ')
    return ' '.join(w[:1].upper() + w[1:] for w in s.split())


def slug(s):
    return re.sub(r'[^a-z0-9-]+', '', s.lower().replace('&', ''))


# ---------------------------------------------------------------------------------------------------------------
# Which grooves of a file make a style, and which groove plays each of the six parts.

VARIANT_TOKENS = ('INTRO', 'END', 'FILL', 'SUS', 'PLUS')


def is_variant(N, names):
    """A groove that only varies another: an intro / ending / fill / sustained / plus version, or a numbered
    variation of another groove (Swing1, Swing1Walk next to SwingWalk, Arpeggio68-16, BigBand8)."""
    if 'INTRO' in N or 'FILL' in N or 'METRONOME' in N or re.search(r'(END|SUS|PLUS)\d*$', N):
        return True
    # Remove one numbered piece or one SUS / PLUS / END word anywhere: is the rest another groove of the file?
    for m in re.finditer(r'-?\d+', N):
        a, b = m.span()
        for start in range(a, b):
            for stop in range(start + 1, b + 1):
                rest = N[:start] + N[stop:]
                if rest and rest in names:
                    return True
    for k in range(1, len(N)):                     # March1Slow: an extra word on the variation March1
        if N[k - 1].isdigit() and N[:k] in names and is_variant(N[:k], names - {N}):
            return True
    for tok in ('SUS', 'PLUS', 'END'):
        i = N.find(tok)
        while i > 0:
            rest = N[:i] + N[i + len(tok):]
            if rest in names:
                return True
            i = N.find(tok, i + 1)
    return False


def find_with_token(X, token, names):
    """The groove named X + token, else X with token inserted at any position (Swing+1+Walk for SwingWalk)."""
    if X + token in names:
        return X + token
    for N in names:
        if len(N) == len(X) + len(token):
            for i in range(1, len(X)):
                if N[:i] + N[i + len(token):] == X and N[i:i + len(token)] == token:
                    return N
    return None


def plan_arranger_sections(names_ordered):
    """Files named like an arranger's sections (pflib: XA XB XFA XFB XE; kara: XA XB XFillA XIntroA XEndingA,
    XMainA …): one style per prefix X that has both an A and a B main."""
    names = set(names_ordered)
    plans, used = [], set()
    cands = []
    for N in names_ordered:
        m = re.match(r'^(.*?)(MAIN)?A$', N)
        if m and m.group(1) and m.group(1) + (m.group(2) or '') + 'B' in names:
            cands.append((m.group(1), m.group(2) or ''))
    cands.sort(key=lambda c: len(c[0]))           # the shortest prefix first: kbossa before kbossaIntro
    for X, main in cands:
        if any(X.startswith(p['base']) for p in plans):
            continue

        def first(*c):
            return next((x for x in c if x in names), None)

        plan = {'base': X, 'mainA': X + main + 'A', 'mainB': X + main + 'B', 'how': {}}
        plan['fillA'] = first(X + 'FA', X + 'FILLA', X + 'FILLAA', X + 'FILLAB')
        plan['fillB'] = first(X + 'FB', X + 'FILLB', X + 'FILLBB', X + 'FILLBA') or plan['fillA']
        plan['intro'] = first(X + 'INTROA', X + 'INTRO', X + 'I', X + 'INTROB')
        plan['ending'] = first(X + 'ENDINGA', X + 'ENDING', X + 'E', X + 'END', X + 'ENDINGB')
        for p in PART_ORDER:
            plan['how'][p] = 'groove' if plan[p] else 'generated'
        plans.append(plan)
        used.update(n for n in names if n.startswith(X))
    return plans, used


def plan_sections(names_ordered):
    """For every base groove: the groove of each part (None = generated), and the bases skipped."""
    arr_plans, arr_used = plan_arranger_sections(names_ordered)
    if arr_plans:
        rest = [n for n in names_ordered if n not in arr_used]
        plans, skipped = plan_sections(rest) if rest else ([], [])
        return arr_plans + plans, skipped + [n for n in arr_used if not any(n in p.values() for p in arr_plans)]
    names = set(names_ordered)
    bases = [N for N in names_ordered if not is_variant(N, names)]
    roots = {}
    for X in bases:                 # the longest other base X starts with: SwingWalk → Swing
        cands = [B for B in bases if B != X and X.startswith(B)]
        roots[X] = max(cands, key=len) if cands else None
    plans = []
    for X in bases:
        P = roots[X]
        plan = {'base': X, 'mainA': X, 'how': {}}
        mainB = None
        for tok in ('1', '2', 'PLUS', 'SUS', '1SUS', '3'):
            mainB = find_with_token(X, tok, names)
            if mainB:
                break
        plan['mainB'] = mainB or X
        plan['how']['mainB'] = 'groove' if mainB else 'same as mainA'

        def first(*cands):
            for c in cands:
                if c and c in names:
                    return c
            return None

        chain = []                  # the bases this one is built on, nearest first: SwingWalk → Swing
        q = P
        while q and q not in chain:
            chain.append(q)
            q = roots.get(q)

        def own_or_borrowed(word, extra=()):
            g = first(X + word, *[X + e for e in extra], find_with_token(X, word, names))
            if not g:                   # Jazz54DrumIntro: X, other words, then the part's name
                g = next((N for N in names_ordered if N.startswith(X) and word in N[len(X):]
                          and not any(len(B) > len(X) and N.startswith(B) for B in bases)), None)
            if g:
                return g, 'groove'
            for B in chain:
                g = first(B + word, *[B + e for e in extra])
                if not g:
                    g = next((N for N in names_ordered if N.startswith(B) and word in N[len(B):]
                              and not any(len(C) > len(B) and N.startswith(C) for C in bases)), None)
                if g:
                    return g, 'borrowed'
            return None, 'generated'

        plan['intro'], plan['how']['intro'] = own_or_borrowed('INTRO', ('INTRO1',))
        if not plan['intro']:               # a file whose only intro has no base of its own (march: MilIntro4)
            loose = [N for N in names_ordered if 'INTRO' in N and not any(N.startswith(B) for B in bases)]
            if loose:
                plan['intro'], plan['how']['intro'] = loose[0], 'borrowed'
        plan['ending'], plan['how']['ending'] = own_or_borrowed('END', ('1END',))
        if not plan['ending']:
            loose = [N for N in names_ordered if re.search(r'END\d*$', N) and not any(N.startswith(B) for B in bases)]
            if loose:
                plan['ending'], plan['how']['ending'] = loose[0], 'borrowed'
        fillA, plan['how']['fillA'] = own_or_borrowed('FILL')
        plan['fillA'] = fillA
        fillB = first(plan['mainB'] + 'FILL') if mainB else None
        if fillB:
            plan['how']['fillB'] = 'groove'
        elif fillA:
            fillB = fillA
            plan['how']['fillB'] = plan['how']['fillA']
        else:
            fillB = None
            plan['how']['fillB'] = 'generated'
        plan['fillB'] = fillB
        plans.append(plan)
    skipped = [N for N in names_ordered if N not in set(bases)]
    return plans, skipped


# ---------------------------------------------------------------------------------------------------------------
# Building a style

PART_ORDER = ('intro', 'mainA', 'mainB', 'fillA', 'fillB', 'ending')
MAX_BARS = 8
MAX_MELODIC = 10


def style_meter(it, g):
    """Meter [num, den] of a style and the factor from MMA beats to app quarter-note beats."""
    q = g['QperBar']
    ts = g['timesig']
    if ts and ts[1] == 8:
        num, den = ts
    elif ts and ts[0] == q and ts[1] == 4:
        num, den = ts
    else:
        num, den = int(round(q)), 4
        if num != q:
            num, den = int(round(q * 2)), 8
    return [num, den]


def render_part(it, gname, nbars, seed_key):
    g = it.grooves[gname]
    it.apply_snapshot(g)
    r = Renderer(it, seed_key)
    notes = r.render(nbars)
    return notes, it.barLen, it.QperBar


def classify(trk, ev_stats, bpb):
    """Role of an MMA track in the app (before channel assignment)."""
    vt, name = trk.vtype, trk.name
    st = ev_stats
    longish = st['mean_dur'] >= 0.75 * bpb
    if vt == 'DRUM':
        return 'drums'
    if vt == 'WALK':
        return 'bass'
    if vt == 'BASS':
        if name == 'BASS':
            return 'bass'
        if 'SUS' in name or st['unify'] or longish:
            return 'pad'
        if st['program'] in GM_BASS_PROGRAMS or (st['median'] < 48 and st['poly'] < 1.2):
            return 'bass'
        return 'chord-x' if st['poly'] >= 1.5 else 'phrase-x'
    if vt == 'CHORD':
        if name == 'CHORD':
            return 'chord'
        if 'SUS' in name or st['unify'] or longish:
            return 'pad'
        return 'chord-x'
    if vt == 'PLECTRUM':
        return 'plectrum'
    return 'phrase'                    # ARPEGGIO, SCALE


def note_name(n):
    return ['C', 'C#', 'D', 'D#', 'E', 'F', 'F#', 'G', 'G#', 'A', 'A#', 'B'][n % 12] + str(n // 12 - 1)


class StyleBuilder:
    def __init__(self, it, plan, fname, report):
        self.it = it
        self.plan = plan
        self.fname = fname
        self.report = report

    def build(self):
        it, plan = self.it, self.plan
        meter = style_meter(it, it.grooves[plan['mainA']])
        bpb = meter[0] * 4.0 / meter[1]
        parts = {}                     # part -> {'bars', 'notes': {MMA track: [(t, d, n, v) in app beats]}}
        for part in PART_ORDER:
            gname = plan[part]
            if gname is None:
                continue
            g = it.grooves[gname]
            nb = min(g['seqSize'], MAX_BARS)
            if part in ('fillA', 'fillB') and g['seqSize'] > 2:
                nb = 1                                 # a fill groove that only inherited a long SeqSize
            notes, bar_len, q = render_part(it, gname, nb, '%s|%s|%s' % (self.fname, gname, part))
            scale = bpb / q                            # MMA beats → app quarter-note beats
            part_len = nb * bar_len
            conv = OrderedDict()
            for tname, nl in notes.items():
                settled = settle_notes(nl, bar_len, part_len)
                ev = []
                for on, dur, n, v in settled:
                    ev.append((on / BPQ * scale, dur / BPQ * scale, n, v))
                if ev:
                    conv[tname] = ev
            parts[part] = {'bars': nb, 'notes': conv}
        # Generated parts
        drums = [n for n, t in it.tracks.items() if t.vtype == 'DRUM']
        self.has_drums = any(n in parts['mainA']['notes'] for n in drums)
        if plan['intro'] is None:
            parts['intro'] = self.gen_intro(parts['mainA'], bpb)
        if plan['ending'] is None:
            parts['ending'] = self.gen_ending(parts['mainA'], bpb)
        if plan['fillA'] is None:
            parts['fillA'] = self.gen_fill(parts['mainA'], bpb)
        if plan['fillB'] is None:
            parts['fillB'] = self.gen_fill(parts['mainB'], bpb)
        return self.assemble(parts, meter, bpb)

    # ---- generated parts
    def is_drum(self, tname):
        t = self.it.tracks.get(tname)
        return t is not None and t.vtype == 'DRUM'

    def gen_intro(self, mainA, bpb):
        nb = min(2, mainA['bars'])
        lim = nb * bpb
        notes = OrderedDict()
        for tname, ev in mainA['notes'].items():
            if self.has_drums and not self.is_drum(tname):
                continue
            sel = [(t, min(d, lim - t), n, v) for t, d, n, v in ev if t < lim - 1e-9]
            if sel:
                notes[tname] = sel
        return {'bars': nb, 'notes': notes}

    def gen_ending(self, mainA, bpb):
        last = mainA['bars'] - 1
        b0, b1 = last * bpb, (last + 1) * bpb
        notes = OrderedDict()
        for tname, ev in mainA['notes'].items():
            in_bar = [(t - b0, d, n, v) for t, d, n, v in ev if b0 - 1e-9 <= t < b1 - 1e-9]
            if not in_bar:
                continue
            if self.is_drum(tname):
                sel = [(t, 0.25, n, v) for t, d, n, v in in_bar if t < 0.25]
            else:
                t0 = min(t for t, d, n, v in in_bar)
                sel = [(0.0, bpb, n, v) for t, d, n, v in in_bar if abs(t - t0) < 0.1]
            if sel:
                notes[tname] = sel
        if self.has_drums:                         # a crash on the final downbeat
            notes['DRUM-ENDCRASH'] = [(0.0, 0.5, 49, 100)]
        return {'bars': 1, 'notes': notes}

    def gen_fill(self, main, bpb):
        last = main['bars'] - 1
        b0, b1 = last * bpb, (last + 1) * bpb
        start = math.floor(bpb / 2 / 0.5) * 0.5
        notes = OrderedDict()
        for tname, ev in main['notes'].items():
            in_bar = [(t - b0, min(d, b1 - t), n, v) for t, d, n, v in ev if b0 - 1e-9 <= t < b1 - 1e-9]
            if self.is_drum(tname) and self.has_drums:
                in_bar = [e for e in in_bar if e[0] < start - 1e-9]
            if in_bar:
                notes[tname] = in_bar
        if self.has_drums:
            steps = int(round((bpb - start) / 0.5))
            roll = []
            for k in range(steps):
                v = int(round(64 + (110 - 64) * (k / max(1, steps - 1))))
                roll.append((start + 0.5 * k, 0.25, 38, v))
            notes['DRUM-FILLSNARE'] = roll
        return {'bars': 1, 'notes': notes}

    # ---- tracks, channels and the final JSON
    def assemble(self, parts, meter, bpb):
        it = self.it
        order = []
        for part in PART_ORDER:
            for tname in parts[part]['notes']:
                if tname not in order:
                    order.append(tname)

        def created(tn):
            t = it.tracks.get(tn)
            return t.created_at if t else 10 ** 6

        # Statistics per MMA track over all parts (for roles, programs and the report).
        stats = {}
        for tn in order:
            evs = [e for p in PART_ORDER for e in parts[p]['notes'].get(tn, [])]
            durs = sorted(e[1] for e in evs)
            pitches = sorted(e[2] for e in evs)
            onsets = Counter((p, round(e[0], 2)) for p in PART_ORDER for e in parts[p]['notes'].get(tn, []))
            t = it.tracks.get(tn)
            prog = None
            unify = False
            if t is not None and t.vtype != 'DRUM':
                for p in PART_ORDER:
                    gname = self.plan.get(p)
                    if gname and tn in it.grooves[gname]['tracks'] and tn in parts[p]['notes']:
                        snap = it.grooves[gname]['tracks'][tn]
                        if prog is None:
                            prog = snap['voice'][0]
                        unify = unify or any(snap['unify'])
            stats[tn] = {'mean_dur': sum(durs) / len(durs) if durs else 0,
                         'median': pitches[len(pitches) // 2] if pitches else 60,
                         'poly': (len(evs) / len(onsets)) if onsets else 1,
                         'program': prog, 'unify': unify, 'min': pitches[0] if pitches else 0,
                         'max': pitches[-1] if pitches else 0}

        synthetic = ('DRUM-FILLSNARE', 'DRUM-ENDCRASH')
        drums = [tn for tn in order if tn in synthetic or (tn in it.tracks and it.tracks[tn].vtype == 'DRUM')]
        drums.sort(key=created)
        melodic = [tn for tn in order if tn not in drums]
        prio = ('mainA', 'mainB', 'fillA', 'fillB', 'intro', 'ending')

        def first_part(tn):
            return next(i for i, p in enumerate(prio) if tn in parts[p]['notes'])

        melodic.sort(key=lambda tn: (first_part(tn), created(tn)))
        roles = {tn: classify(it.tracks[tn], stats[tn], bpb) for tn in melodic}
        # No bass line (frenchwaltz: accordion bass buttons in Bass-L/M/H): the lowest single-note bass track.
        if 'bass' not in roles.values():
            c = [tn for tn in melodic if it.tracks[tn].vtype in ('BASS', 'WALK') and roles[tn] != 'pad'
                 and stats[tn]['poly'] < 1.5]
            if c:
                roles[min(c, key=lambda tn: stats[tn]['median'])] = 'bass'
        # The main chord track: CHORD, else the first other chord track, else a plectrum.
        if 'chord' not in roles.values():
            for want in ('chord-x', 'plectrum'):
                c = [tn for tn in melodic if roles[tn] == want]
                if c:
                    roles[c[0]] = 'chord'
                    break
        for tn in melodic:
            if roles[tn] == 'plectrum':
                roles[tn] = 'phrase'
        channel_of = {'bass': 2, 'chord': 3, 'pad': 4, 'phrase': 5, 'chord-x': 6, 'phrase-x': 7}
        role_of = {'bass': 'bass', 'chord': 'chord', 'pad': 'pad', 'phrase': 'phrase', 'chord-x': 'chord',
                   'phrase-x': 'phrase'}
        phrase_seen = False
        assign = {}
        for tn in melodic:
            r = roles[tn]
            if r == 'phrase':
                if phrase_seen:
                    r = 'phrase-x'
                phrase_seen = True
            if r == 'chord' and any(v[0] == 3 for v in assign.values()):
                r = 'chord-x'
            assign[tn] = (channel_of[r], role_of[r])

        tracks, index = [], {}
        for tn in drums:
            disp = ('Drum-Snare' if tn == 'DRUM-FILLSNARE' else 'Drum-Crash' if tn == 'DRUM-ENDCRASH'
                    else it.tracks[tn].display)
            if disp in [t['name'] for t in tracks]:
                index[tn] = [t['name'] for t in tracks].index(disp)
                continue
            index[tn] = len(tracks)
            tracks.append({'name': disp, 'role': 'drums', 'channel': 9, 'transpose': 'none'})
        merged = []
        n_mel = 0
        channel_program = {}
        conflicts = []
        for tn in melodic:
            ch, role = assign[tn]
            prog = stats[tn]['program']
            prog = None if prog is None or prog == NONETONE else prog & 0x7f
            if n_mel >= MAX_MELODIC:
                tgt = next((i for i, t in enumerate(tracks) if t.get('channel') == ch and t['role'] != 'drums'),
                           None)
                if tgt is not None:
                    index[tn] = tgt
                    merged.append(tn)
                    continue
            if ch in channel_program and prog is not None and channel_program[ch] != prog:
                conflicts.append('%s ch%d %s→%s' % (tn.title(), ch, self.it.voice_name(prog),
                                                    self.it.voice_name(channel_program[ch])))
                prog = channel_program[ch]
            if prog is not None:
                channel_program.setdefault(ch, prog)
            index[tn] = len(tracks)
            t = {'name': it.tracks[tn].display, 'role': role, 'channel': ch, 'transpose': 'chord'}
            if channel_program.get(ch) is not None:
                t['program'] = channel_program[ch]
            tracks.append(t)
            n_mel += 1

        out_parts = {}
        quality = {'outside': 0, 'dropped': 0}
        for part in PART_ORDER:
            pd = parts[part]
            nb = pd['bars']
            plen = nb * bpb
            evs = []
            for tn, el in pd['notes'].items():
                ti = index[tn]
                for t, d, n, v in el:
                    if not 0 <= n <= 127:
                        quality['dropped'] += 1
                        continue
                    t = rnd3(t)
                    if t >= plen:                   # rounding up to the part end: the next loop's downbeat
                        t = rnd3(t - plen)
                        quality['outside'] += 1
                    if t < 0:
                        quality['outside'] += 1
                        continue
                    if tracks[ti]['role'] == 'drums':
                        d = max(d, 0.125)           # MMA drum hits are 1 tick long
                    d = rnd3(max(0.01, d))
                    evs.append([ti, t, int(n), max(1, min(127, int(v))), d])
            evs.sort(key=lambda e: (e[1], e[0], e[2]))
            out_parts[part] = {'bars': nb, 'events': evs}

        sections = {}
        for part in PART_ORDER:
            g = self.plan[part]
            sections[part] = self.it.groove_names.get(g, g) if g else 'generated'
        X = self.plan['base']
        file_key = self.fname[:-4]
        cat, tempo = FILE_META.get(file_key, ('Other', 120))
        disp = self.it.groove_names.get(X)
        if disp is None:                     # arranger-named file: the spelling of mainA without its 'A'
            disp = self.it.groove_names[self.plan['mainA']][:len(X)]
        style = OrderedDict([
            ('id', 'mma:' + slug(disp)), ('name', humanize(disp)),
            ('group', 'mma'), ('category', cat), ('file', self.fname), ('tempo', max(40, min(240, tempo))),
            ('meter', meter), ('beatsPerBar', rnd3(bpb)),
            ('description', self.it.groove_docs.get(self.plan['mainA'], '')),
            ('tracks', tracks), ('parts', out_parts), ('sections', sections)])
        info = {'stats': stats, 'assign': assign, 'merged': merged, 'conflicts': conflicts, 'quality': quality,
                'index': index, 'drums': drums}
        return style, info


# ---------------------------------------------------------------------------------------------------------------
# Quality checks and the report

RANGES = {'bass': (28, 55), 'chord': (48, 72), 'pad': (43, 84), 'phrase': (60, 84)}
RANGE_SLACK = {'bass': (5, 7), 'chord': (12, 12), 'pad': (12, 12), 'phrase': (12, 12)}


def check_style(style, info):
    """Per style: notes per bar per role, the pitch range of every melodic track, events outside a part, empty
    parts. Returns (summary line, list of problems)."""
    problems = []
    bpb = style['beatsPerBar']
    per_role = Counter()
    bars_total = 0
    for pname, p in style['parts'].items():
        plen = p['bars'] * bpb
        if not p['events']:
            problems.append('empty part %s' % pname)
        for e in p['events']:
            if not (0 <= e[1] < plen):
                problems.append('event outside %s: %r' % (pname, e))
        if pname in ('mainA', 'mainB'):
            bars_total += p['bars']
            for e in p['events']:
                per_role[style['tracks'][e[0]]['role']] += 1
    ranges = {}
    for i, t in enumerate(style['tracks']):
        if t['role'] == 'drums':
            continue
        ns = [e[2] for p in style['parts'].values() for e in p['events'] if e[0] == i]
        if not ns:
            continue
        lo, hi = min(ns), max(ns)
        ranges[t['name']] = (lo, hi)
        want = RANGES.get(t['role'])
        sl = RANGE_SLACK.get(t['role'], (0, 0))
        if want and t['channel'] in (2, 3, 5) and (lo < want[0] - sl[0] or hi > want[1] + sl[1]):
            problems.append('%s (%s) range %s-%s' % (t['name'], t['role'], note_name(lo), note_name(hi)))
    npb = {r: round(c / max(1, bars_total), 1) for r, c in sorted(per_role.items())}
    rng = ' '.join('%s %s-%s' % (k, note_name(a), note_name(b)) for k, (a, b) in ranges.items())
    line = '%-26s %-6s %3d bpm  notes/bar %s | %s' % (style['id'], '%d/%d' % tuple(style['meter']), style['tempo'],
                                                      ' '.join('%s=%s' % kv for kv in npb.items()), rng)
    if info['quality']['outside']:
        problems.append('%d events wrapped into the part' % info['quality']['outside'])
    if info['quality']['dropped']:
        problems.append('%d notes outside 0..127 dropped' % info['quality']['dropped'])
    return line, problems


ALLOWED_LIBS = ('stdlib', 'kara', 'pflib', 'alexis')     # never casio/, zoom/ or yamaha/ (vendor-derived)


def library_files(mma_root, libs=('stdlib',)):
    out = []
    for lib in libs:
        if lib not in ALLOWED_LIBS:
            raise SystemExit('library %r is not allowed (use %s)' % (lib, ', '.join(ALLOWED_LIBS)))
        d = os.path.join(mma_root, 'lib', lib)
        for f in sorted(os.listdir(d)):
            if not f.endswith('.mma') or f in EXCLUDED or f.startswith('metronome'):
                continue
            out.append(os.path.join(d, f))
    return out


def dump_groove(it, gname, nbars=None):
    """Debug aid: the notes of one groove as MMA beats (1-based), per track."""
    g = it.grooves[gname.upper()]
    nb = nbars or g['seqSize']
    notes, bar_len, q = render_part(it, gname.upper(), nb, 'dump')
    for tn, nl in notes.items():
        print('  %s' % tn)
        for on, dur, n, v, u in nl:
            print('    bar %d beat %-6g dur %-6g n %-4s v %d%s' % (on // bar_len + 1, (on % bar_len) / BPQ + 1,
                                                                  dur / BPQ, n, v, ' unify' if u else ''))


# ---------------------------------------------------------------------------------------------------------------
# --check-docs: MMA ships an HTML page per groove (docs/html/lib/stdlib/<file>_<groove>.html, written by MMA's own
# docs.htmlGraph). It lists every track's Voice/Tone, Articulate, Unify, Octave, Volume, Harmony, Strum and Voicing per
# bar, and draws each pattern hit (offset, length × articulation, volume). Comparing that with this interpreter's
# state after 'Groove X' checks the parsing of every groove against MMA itself.

def check_docs(mma_root, tables, libs, only=None):
    import html as htmllib
    docdir = os.path.join(mma_root, 'docs', 'html', 'lib')

    def parse_html(path):
        t = open(path, encoding='utf-8', errors='replace').read()
        out = {}
        m1 = re.search(r'SeqSize:\s*(\S+)', t)
        out['_seqsize'] = m1.group(1) if m1 else None
        secs = re.split(r'<p> <b>Track Name: ([^<]+)</b>', t)
        for i in range(1, len(secs), 2):
            body = secs[i + 1]
            d = {}
            for lab, val in re.findall(r'<td width=50%>\s*([^:<]+):\s*(.*?)\s*</td>', body, re.S):
                d[lab.strip()] = [htmllib.unescape(v).strip() for v in val.split('&nbsp;&nbsp;')]
            hits = re.findall(r'left:([\d.\-e]+)em; width:([\d.\-e]+)em; height:([\d.\-e]+)em"\s*src', body)
            d['hits'] = sorted((float(a), round(float(b), 3), float(c)) for a, b, c in hits)
            out[secs[i].strip().upper()] = d
        return out

    def mine(it, gname):
        it.apply_snapshot(it.grooves[gname])
        out = {'_seqsize': str(it.seqSize)}
        for tn in sorted(it.tracks):
            trk = it.tracks[tn]
            if trk.vtype not in RENDERED_TYPES or all(p is None for p in trk.sequence):
                continue
            d = {}
            if trk.vtype == 'DRUM':
                d['Voice/Tones'] = [tables['drums'].get(x, str(x)).upper() for x in trk.toneList]
            else:
                d['Voice/Tones'] = [tables['voices'].get(x, str(x)).upper() for x in trk.voice]
                d['Unify'] = ['1' if u else '0' for u in trk.unify]
                d['Octave'] = [str(o // 12) for o in trk.octave]
            d['Articulate'] = [str(a) for a in trk.artic]
            d['Volume'] = [str(int(x * 100)) for x in trk.volume]
            d['Harmony'] = [str(h) for h in trk.harmony]
            d['Strum'] = ['None' if z is None else ('%s' % abs(z[0]) if abs(z[0]) == abs(z[1]) else '%s,%s' % z)
                          for z in trk.strum]
            hits = []
            for a in range(it.seqSize):
                for p in trk.sequence[a] or ():
                    bw = max(.1, p.duration * 2.5 * (trk.artic[a] / 100.) / BPQ)
                    off = (p.offset * 2.5) // BPQ + a * 2.5 * it.QperBar
                    if trk.vtype in ('CHORD', 'PLECTRUM'):
                        if trk.vtype == 'PLECTRUM' and sum(p.vol) == 0:
                            continue
                        vol = sum(p.vol) // (len(p.vol) - p.vol.count(0))
                    else:
                        vol = p.vol
                    hits.append((float(off), round(float(bw), 3), float((vol * 5) // 127)))
            d['hits'] = sorted(hits)
            out[tn] = d
        return out

    def one(v):
        return [v[0]] if len(set(v)) == 1 else v

    stats = Counter()
    for path in library_files(mma_root, libs):
        fname = os.path.basename(path)
        if only and fname[:-4].lower() not in only:
            continue
        it = Interp(mma_root, tables, path, Counter())
        it.run_file(path)
        lib = os.path.basename(os.path.dirname(path))
        for g in it.groove_names:
            hp = os.path.join(docdir, lib, '%s_%s.html' % (fname[:-4], g.lower()))
            if not os.path.exists(hp):
                stats['no MMA doc page'] += 1
                continue
            ref, me = parse_html(hp), mine(it, g)
            stats['grooves compared'] += 1
            diffs = []
            if ref['_seqsize'] != me['_seqsize']:
                diffs.append('SeqSize doc %s, here %s' % (ref['_seqsize'], me['_seqsize']))
            rt = {k for k in ref if not k.startswith('_')}
            mt = {k for k in me if not k.startswith('_')}
            if rt != mt:
                diffs.append('tracks only in doc %s, only here %s' % (sorted(rt - mt), sorted(mt - rt)))
            for tn in sorted(rt & mt):
                r, q = ref[tn], me[tn]
                for lab in ('Voice/Tones', 'Articulate', 'Unify', 'Octave', 'Volume', 'Harmony', 'Strum'):
                    rv, qv = r.get(lab), q.get(lab)
                    if rv is None and qv is None:
                        continue
                    if lab == 'Unify' and rv:
                        rv = ['1' if x in ('1', 'True') else '0' for x in rv]
                    if lab == 'Voice/Tones' and rv:
                        rv = [x.upper() for x in rv]
                    if rv is None or qv is None or one(rv) != one(qv):
                        diffs.append('%s %s: doc %s, here %s' % (tn, lab, rv and ' '.join(rv),
                                                                 qv and ' '.join(one(qv))))
                if r['hits'] != q['hits']:
                    diffs.append('%s pattern hits differ (%d in doc, %d here)' % (tn, len(r['hits']), len(q['hits'])))
            if diffs:
                stats['grooves that differ'] += 1
                print('%s %s' % (fname, it.groove_names[g]))
                for d in diffs[:6]:
                    print('    ' + d)
            else:
                stats['grooves identical'] += 1
    print(', '.join('%s %d' % kv for kv in sorted(stats.items())))
    return 0



def main(argv):
    args = list(argv[1:])
    opts = {'report': None, 'only': None, 'dump': None, 'quiet': False, 'libs': ('stdlib',), 'check_docs': False}
    pos = []
    while args:
        a = args.pop(0)
        if a == '--report':
            opts['report'] = args.pop(0)
        elif a == '--only':
            opts['only'] = set(x.strip().lower() for x in args.pop(0).split(','))
        elif a == '--dump':
            opts['dump'] = args.pop(0)
        elif a == '--quiet':
            opts['quiet'] = True
        elif a == '--check-docs':
            opts['check_docs'] = True
        elif a == '--lib':
            opts['libs'] = tuple(x.strip() for x in args.pop(0).split(',') if x.strip())
        else:
            pos.append(a)
    if opts['check_docs'] and len(pos) == 1:
        return check_docs(pos[0], load_tables(pos[0]), opts['libs'], opts['only'])
    if len(pos) != 2:
        print(__doc__.strip().split('\n\n')[1], file=sys.stderr)
        return 2
    mma_root, out_path = pos
    tables = load_tables(mma_root)
    log = Counter()
    ignored = Counter()
    styles, file_reports = [], []
    all_problems = []
    used_ids = set()
    for path in library_files(mma_root, opts['libs']):
        fname = os.path.basename(path)
        if opts['only'] and fname[:-4].lower() not in opts['only']:
            continue
        it = Interp(mma_root, tables, path, log)
        it.run_file(path)
        ignored.update(it.ignored)
        if it.begin:
            it.warn('unterminated Begin block')
        if opts['dump']:
            if opts['dump'].upper() in it.grooves:
                print('== %s %s' % (fname, opts['dump']))
                dump_groove(it, opts['dump'])
            continue
        names = list(it.groove_names)
        plans, skipped = plan_sections(names)
        produced = []
        for plan in plans:
            sb = StyleBuilder(it, plan, fname, None)
            style, info = sb.build()
            sid = style['id']
            if sid in used_ids:
                sid = style['id'] = sid + '-' + slug(fname[:-4])
            used_ids.add(sid)
            line, problems = check_style(style, info)
            if not opts['quiet']:
                print(line)
                for p in problems:
                    print('    ! ' + p)
                if info['conflicts']:
                    print('    voice conflicts (first wins): ' + '; '.join(info['conflicts']))
                if info['merged']:
                    print('    merged (over %d melodic tracks): %s' % (MAX_MELODIC, ', '.join(info['merged'])))
            all_problems.extend('%s: %s' % (sid, p) for p in problems)
            styles.append(style)
            produced.append((style, info))
        file_reports.append({'file': fname, 'grooves': len(names), 'styles': produced, 'skipped': skipped,
                             'plans': plans, 'names': dict(it.groove_names)})
    if opts['dump']:
        return 0
    doc = OrderedDict([('format', 'mm-events-1'),
                       ('source', 'MMA 25.05.0 %s (Bob van der Poel and contributors, GPL-2.0-or-later)'
                        % ' + '.join(opts['libs'])),
                       ('styles', styles)])
    with open(out_path, 'w', encoding='utf-8') as f:
        write_readable(doc, f)
    cats = Counter(s['category'] for s in styles)
    nev = sum(len(p['events']) for s in styles for p in s['parts'].values())
    print('\n%d styles from %d files, %d events, %s' % (len(styles), len(file_reports), nev,
                                                       ', '.join('%s %d' % kv for kv in sorted(cats.items()))))
    print('problems: %d' % len(all_problems))
    print('commands read but not rendered: ' + ', '.join('%s %d' % kv for kv in sorted(ignored.items())))
    if log:
        print('warnings (%d kinds, %d total):' % (len(log), sum(log.values())))
        for k, v in sorted(log.items()):
            print('  %4d  %s' % (v, k))
    if opts['report']:
        write_report(opts['report'], file_reports, styles, log, all_problems, ignored)
    return 0


def write_readable(doc, f):
    """JSON that diffs and reads well: indented objects, one event (or track) per line."""
    def dump(v):
        return json.dumps(v, ensure_ascii=False, separators=(',', ':'))

    f.write('{"format":%s,\n "source":%s,\n "styles":[\n' % (dump(doc['format']), dump(doc['source'])))
    for si, st in enumerate(doc['styles']):
        f.write('  {\n')
        for k, v in st.items():
            if k == 'tracks':
                f.write('   "tracks":[\n%s],\n' % ',\n'.join('    ' + dump(t) for t in v))
            elif k == 'parts':
                f.write('   "parts":{\n')
                items = list(v.items())
                for pi, (pn, pd) in enumerate(items):
                    f.write('    %s:{"bars":%d,"events":[\n' % (dump(pn), pd['bars']))
                    f.write(',\n'.join('     ' + dump(e) for e in pd['events']))
                    f.write(']}%s\n' % (',' if pi < len(items) - 1 else ''))
                f.write('   },\n')
            elif k == 'sections':
                f.write('   "sections":%s\n' % dump(v))
            else:
                f.write('   %s:%s,\n' % (dump(k), dump(v)))
        f.write('  }%s\n' % (',' if si < len(doc['styles']) - 1 else ''))
    f.write(' ]}\n')


def write_report(path, file_reports, styles, log, problems, ignored):
    """The per-file summary pasted into README.md: the styles made, how each part was found, the grooves left out."""
    short = {'intro': 'I', 'mainA': 'A', 'mainB': 'B', 'fillA': 'FA', 'fillB': 'FB', 'ending': 'E'}
    lines = ['| File | Grooves | Styles: mainB · parts generated (g) / borrowed (b) '
             '| Grooves not used, all variants |',
             '|---|---|---|---|']
    for fr in file_reports:
        sty = []
        used = set()
        for (style, info), plan in zip(fr['styles'], fr['plans']):
            how = plan['how']
            flags = []
            for p in PART_ORDER:
                if style['sections'][p] == 'generated':
                    flags.append(short[p] + ' g')
                elif how.get(p) == 'borrowed':
                    flags.append(short[p] + ' b')
            if style['sections']['mainB'] == style['sections']['mainA']:
                flags.append('B = A')
            sty.append('%s: %s%s' % (style['name'], style['sections']['mainB'],
                                     (' · ' + ', '.join(flags)) if flags else ''))
            used.update(v.upper() for v in style['sections'].values() if v != 'generated')
        unused = [fr['names'].get(n, n) for n in fr['skipped'] if n not in used]
        lines.append('| %s | %d | %s | %s |' % (fr['file'], fr['grooves'], '<br>'.join(sty) if sty else '—',
                                                ', '.join(unused) if unused else '—'))
    with open(path, 'w', encoding='utf-8') as f:
        f.write('\n'.join(lines) + '\n')
        if problems:
            f.write('\nQuality notes:\n\n' + '\n'.join('- ' + p for p in problems) + '\n')
        f.write('\nCommands read but not rendered (counts over all files): %s\n'
                % ', '.join('%s %d' % kv for kv in sorted(ignored.items())))
        if log:
            f.write('\nInterpreter warnings:\n\n' + '\n'.join('- %d × %s' % (v, k) for k, v in sorted(log.items()))
                    + '\n')


if __name__ == '__main__':
    sys.exit(main(sys.argv))
