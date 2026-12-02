# mma2style — MMA groove library → Midi Master event styles

`mma2style.py` renders the groove library of **MMA 25.05.0** (Musical MIDI Accompaniment, Bob van der Poel and
contributors, GPL-2.0-or-later) into the event-style JSON `mm-events-1` that the arranger loads.

```
python3 -I tools/mma2style/mma2style.py <mma root> build/mma_styles_full.json [--report report.md] [--quiet]
python3 -I tools/mma2style/mma2style.py <mma root> --check-docs          # compare with MMA's own groove pages
  --only bossanova,swing   some files only        --dump BossaNova   print one groove's notes (MMA beats)
  --lib stdlib,kara,pflib,alexis   (default stdlib; casio/, zoom/ and yamaha/ are refused)
```

Python 3 standard library only. The run takes about a second and the output is byte-for-byte reproducible.

**No MMA code is run.** `mma2style.py` is its own interpreter for the part of the MMA language the library uses. The
`.mma` files are read as text; MMA's Python sources were read as documentation only, and the comments name the MMA
function each part reproduces (`patChord.trackBar`, `pat.adjustVolume`, `midi.addPairToTrack`, …). The GM drum and
voice name tables are pulled out of `MMA/miditables.py` as text with a regular expression.

Input: `lib/stdlib/*.mma` and `includes/stdpats*.mma`. Left out: the Casio-derived `dsoul`, `mellowjazz`,
`jazzcombo`, `broadway`, and `metronome*`, `click`, `none`. Result of this run: **170 styles from 112 files,
79,249 events, 2.2 MB** (readable layout: one track or event per line).

## Output

```
{"format":"mm-events-1","source":"MMA 25.05.0 stdlib (…)","styles":[{
  "id":"mma:bossanova","name":"Bossa Nova","group":"mma","category":"Latin","file":"bossanova.mma",
  "tempo":128,"meter":[4,4],"beatsPerBar":4,"description":"Standard bossanova beat.",
  "tracks":[{"name":"Drum","role":"drums","channel":9,"transpose":"none"}, …,
            {"name":"Bass","role":"bass","channel":2,"transpose":"chord","program":26}, …],
  "parts":{"intro":{"bars":4,"events":[[track,t,n,v,d], …]}, "mainA":…, "mainB":…, "fillA":…, "fillB":…, "ending":…},
  "sections":{"intro":"BossaNovaIntro","mainA":"BossaNova","mainB":"BossaNovaPlus",
              "fillA":"BossaNovaFill","fillB":"BossaNovaFill","ending":"BossaNovaEnd"}}, …]}
```

- **Event** `[trackIndex, t, n, v, d]`: `t` and `d` in quarter-note beats from the part start, rounded to 1/1000;
  `n` MIDI note (drums: the GM note of the track's Tone; C4 = 60); `v` 1..127. Events are sorted by `t`, every `t`
  is in `[0, bars × beatsPerBar)`. `d` may run past the part end (a note rings into the next loop), but never into
  the same pitch of the same track at the loop start. Drum hits (1 MIDI tick in MMA) get `d = 0.125`.
- **Beats and meter.** `beatsPerBar = meterNum × 4 / meterDen`, the rule of `engine/core/styledsl.cpp`: 4/4 → 4,
  3/4 → 3, 5/4 → 5, **6/8 → 3** (six eighths of 0.5 beat). `tempo` is quarter notes per minute, as the app counts.
  MMA's beat is always a quarter note and a bar has `Time` of them; 6/8 grooves use `Time` 2, 3, 4 or 6, so their
  MMA beats are scaled by `beatsPerBar / Time`: 68march (Time 2) ×1.5, afro-cuban (Time 3) ×1, ballad68 (Time 4)
  ×0.75, 68swing / arpeggio68 / blues68 (Time 6) ×0.5. The meter comes from `TimeSig` when it says x/8, else from
  `Time` (vienesewaltz says `TimeSig 4 4` but `Time 3` → `[3,4]`). The 12/8-feel files that MMA writes in 4/4
  (ballad128, blues128, rock-128) stay 4/4 with triplets; their tempo is the dotted-quarter pulse.
- **Pitch.** Every groove is played over a plain **C major** chord (C E G, C major scale) at the octave MMA uses.
  The app maps the notes to the held chord with `transposeNote` (chord rule) in `engine/core/chord.cpp`.
- **Velocity** as `pat.adjustVolume`: pattern volume × (0.6 × track Volume + 0.4 × master Volume) with MMA's
  dynamics table (pppp 5 % … mf 110 % … ffff 200 %), then `Accent` (+/- % on the exact tick), clamped 1..127.
  For example `Volume mp` (0.70) makes a pattern 90 → 90 × (0.42 + 0.40) = 73.
- **tempo / category / name.** MMA grooves have no tempo. `FILE_META` in the script gives one per file: the number
  the file's doc text names where it names one (bebop 120–150, charleston 200–300, dixie ~200, doowop ~180, bwmarch
  248 → 240, nitejazz 56, ragtime ~200, spiritual 120–180), otherwise a common tempo for the genre, kept in
  40..240. Names come from the groove name (`BossaNova` → *Bossa Nova*, `Blues68Walk` → *Blues 6/8 Walk*) with a
  few overrides. `description` is the DefGroove text of mainA.

### Tracks, roles, channels

Every MMA track that sounds in any of the six parts becomes one app track (no style needed merging: at most 9
melodic tracks; the limit is 10, extras would join the first track on their channel).

| MMA track | role | channel |
|---|---|---|
| `Drum`, `Drum-*` | drums, transpose none | 9 |
| `Bass`, `Walk`, `Walk-*`; a `Bass-*` with a bass voice (GM 32–39, 43, 58, 70) or a low single-note line | bass | 2 |
| `Chord` (the main one) | chord | 3 |
| `Chord-*` / `Bass-*` named `Sus`, with `Unify On`, or with notes ≥ ¾ bar | pad | 4 |
| `Arpeggio`, `Scale`, `Plectrum`: the first one | phrase | 5 |
| other `Chord-*` (and polyphonic `Bass-*`) | chord | 6 |
| other phrase tracks (and single-note `Bass-*`) | phrase | 7 |

When a style has no `Chord` track, the first other chord track becomes channel 3, else a `Plectrum` (it strums
full chords: jazzguitar, easyswing). When it has no bass line, the lowest single-note `Bass-*` becomes the bass
(frenchwaltz's accordion `Bass-L`). Melodic tracks are ordered by the first part they play in (mainA, mainB, fills,
intro, ending), so the main parts' tracks get channels 5 and 3 first. `program` is the GM program of the track's
first Voice in the first part it plays; when a channel already has a program from an earlier track, that one wins
(29 styles, listed by the run, e.g. *basicrock: Chord-Dist DistortionGuitar → CleanGuitar on ch 6*).

## Section mapping

For each file the grooves are split into **bases** and **variants**. A variant is a groove whose name contains
Intro or Fill (or Metronome), ends in End/Sus/Plus (+ digits), or becomes another groove of the file when one
number, `-number`, Sus, Plus or End is taken out of it (`Swing1`, `Swing1Walk` next to `SwingWalk`, `BigBand8`,
`Arpeggio68-16`, `QuickStepSusWalk`), or extends a numbered variation (`March1Slow`). Every base gives one style
(a "Swing" file gives Swing, SwingWalk and SwingTriple). Names that only *end* in digits are bases when no shorter
groove exists (`Rock128`, `Jazz54`, `Arpeggio4`, `50sRock`).

For a base X (P = the longest other base X starts with: SwingWalk → Swing; the chain continues up):

| part | groove |
|---|---|
| mainA | X |
| mainB | the first that exists of X1, X2, XPlus, XSus, X1Sus, X3, each also with the token inside the name (Swing**1**Walk); else X |
| intro | XIntro, XIntro1, X…Intro (`Jazz54DrumIntro`, `EEWaltzIntroWalk`); else P's (borrowed); else a file intro that belongs to no base (march: `MilIntro4`); else **generated** |
| ending | XEnd, X1End, X…End; else P's; else a loose ending; else **generated** |
| fillA | XFill (or X…Fill); else P's fill (borrowed); else **generated** |
| fillB | mainB + Fill when mainB is a real variation (`Bolero1Fill`, `CountryBlues1WalkFill`); else fillA's groove; else **generated** from mainB |

`sections` names the groove of every part (MMA spelling); a synthesised part says `"generated"`. Borrowed parts
name the borrowed groove (*8 Beat Walk* intro = `8BeatIntro`).

- **Bars.** A part is one MMA sequence cycle: the groove's `SeqSize` bars, at most 8. A fill groove is played for
  its SeqSize when that is 1 or 2, else for 1 bar (a fill that only inherited a 4-bar SeqSize, like BossaNovaFill).
- **Generated fill** (111 of 170 fillA, 111 fillB): the **last bar** of mainA (fillB: of mainB) with the drum
  hits of the second half of the bar replaced by a snare 8th roll, note 38, velocity rising 64 → 110 (4/4: beats
  3–4; 3/4 and 6/8: from beat 2½ / 1½; 5/4: from 3½). The roll goes on the style's `Drum-Snare` track when it has
  one, else on a new `Drum-Snare`. Drumless styles get the plain bar.
- **Generated intro** (7): the first 2 bars of mainA, drums only (all tracks when the style has no drums).
- **Generated ending** (6): the last bar of mainA cut to its downbeat: drum hits of the first 16th, a crash
  (note 49), and every melodic track's first chord held for the whole bar.

Parts generated per style are in the report table below.

## What is interpreted

File reading as `file.ReadFile` (`//` and `/* */` comments, `\` continuation, labels); `Begin`/`End` blocks with
nested prefixes (`Begin Walk` + `Begin Define`); `Doc`, `DocVar`, `Author` skipped; `Include` (from `includes/`);
`SeqClear`, `SeqSize`, `Time` (number or `6/8`-style; a change clears every sequence, like MMA), `TimeSig`;
`DefGroove`, `Groove` (file level; restores the whole state incl. SeqSize, Time and SwingMode), `TRACK Groove X`,
`DefAlias`, `AllTracks [types] CMD`, `AllGrooves`, `Copy` (also `Copy Groove::Track`), `TRACK SeqClear`,
`On`/`Off`; tracks created later are silent in older grooves (as `alloc.trackAlloc` saves them into every groove).

Patterns: `Define` for Drum, Chord, Bass, Walk, Arpeggio, Scale and Plectrum with each type's fields, built from
other patterns with `;`, `Shift n`, `* n` (MMA's integer tick arithmetic), offsets like `2.5`, `1+8`, `4-16`, note
lengths `4 8. 2+8 16t 3:8 81 82`, Bass notes `5`, `3b`, `1+`, `8-`. `Sequence` per bar with `/`, `z`/`-`, `*`
(keep), inline `{ … }`, multi-line `{ }`; `SwingMode On/Off/Skew/Accent/Delay/Notes` (8ths swung at definition time,
as `swing.pattern`).

Track settings, all per bar of the sequence with `/` repeats: `Volume` (names, `80`, `+10%`, `-20%`, `90%`),
`Accent` (one or per-bar `{…}` lists), `Articulate` (also `+n`/`-n`), `Octave` (also `+1`/`-1`), `MOctave`,
`Voice` (names, numbers, `prog.msb.lsb`), `Tone`, `Range`, `Direction` (`Up`, `Down`, `Both`, `Random`), `Unify`,
`Harmony` / `HarmonyOnly` / `HarmonyVolume` (2, 3, Open, 8, 16, 24, Top, Root with Above/Below, joined with `+`),
`Voicing Mode=…` (Optimal, Key, Key2, RootKey, Compressed, Invert, Drop2/3/23[Key]; Center, Range), `Strum`,
`StrumAdd`, `DupRoot`, `Invert`, `Compress`, `Limit`, `NoteSpan`, `Delay`, `ScaleType`, `Mallet` (repeats with
decay), `ChShare` (copies the voice), Plectrum `Tuning`, `Capo`, `Shape`, `Strum Start/Center/End`.

Variables: `Set`, `NewSet`, `MSet`…`EndMSet`, `Unset`, `Inc`, `Dec`, `RndSet` (takes the first value),
`If Def/NDef/IsEmpty/EQ/NE/LT/LE/GT/GE … Else … EndIf` (nested), `StackValue` with `$_StackValue`, `$( … )`
arithmetic (with `int()`), slices `$X[0]`, and the system values the library reads: `$_Time`, `$_SwingMode`,
`$_Debug`, `$_<Track>_Voice/Octave/Volume/Articulate/Accent/Harmony/Range/Direction/Unify/Strum/Tone/Voicing/
Span/Sequence/RTime/RVolume/…`.

Rendering per track type: **Chord** (voicing, invert, the semitone-clash softening, DupRoot, strum direction,
strum with all notes ending together); **Bass** (scale degree + accidental + octave marks, harmony); **Walk**
(MMA's note list C D E F G A G F E D and its step choices for Up/Down/Both/Random, from a seeded random, the root
on every beat 1); **Arpeggio** (stacked chord for Range incl. fractions, Up/Down/Both/Random, state kept across
bars); **Scale** (C major / chord / chromatic runs that continue from the last note); **Plectrum** (the fretboard
search of `patPlectrum`, standard tuning `e- a- d g b e+`, strings ring until plucked or damped again);
**Drum**. Same-pitch overlaps follow `addPairToTrack`: a note still sounding when its pitch starts again is cut
there, or joined to it with `Unify On`.

Unknown commands or settings are skipped with a counted warning (none in stdlib). Read but not rendered (counts over
the stdlib): RSkip 605, RTime 572, RVolume 663, SeqRnd 763, RDuration 6, Ornament 3, RPitch 1, MidiPan 3,
MidiNote 2, MidiVoice 1, MidiClear 1, MidiTName 1.

## Approximations

- **No randomisation.** RTime, RVolume, RSkip (every hit plays), RDuration, RPitch and SeqRnd (bars in order) are
  ignored. A `Strum a,b` range uses its middle, `Invert a,b` its first value, `Harmony a,b` choices, `Direction
  Random` and the walking bass use a random generator seeded with file + groove + part + track, so runs repeat.
- **Unify joins notes only inside a bar.** MMA would hold a pad across bars; the app does not re-voice a held note
  when the chord changes, so a sustained pad re-attacks on every bar line instead.
- **Triplet positions written `1.33` / `1.66` / `2.666`** land 1–2 ticks before the third of a beat in MMA (its
  integer ticks). Onsets within 2.5 ticks of a third are snapped onto it (strum offsets are added after), so 6/8 and
  shuffle eighths are exact (68march snare: 2.5, not 2.484). This also makes the default swing skew (66 %) an exact
  2:1.
- **Voicing that moves between chords** (`RMove`, `Move`) stays still: it only moves when the chord changes.
- Ornaments (3 grace-note settings), MIDI controllers (pan, pitch bend in gypsyjazz), channel sharing beyond the
  voice, and drum-kit `Voice` names are not rendered. Drum duration is at least 1/8 beat.
- Plectrum guitars sound an octave above a real guitar when the file says `Octave 5` (that is what MMA plays).
- The mainB rule picks only one variation; the other Sus / Plus / numbered grooves are listed as unused.

## Checks

**Against MMA itself** (`--check-docs`). MMA ships an HTML page per groove (`docs/html/lib/stdlib`, written by its
own `docs.htmlGraph`): for every track Voice/Tone, Articulate, Unify, Octave, Volume, Harmony and Strum per bar, and
a drawing of every pattern hit (offset, length × articulation, volume). After `Groove X` the interpreter's state is
compared with that page: **1,130 of 1,139 grooves identical**, 5 grooves have no page. The 9 differences are all
slowbolero's Chord `Strum 3`, a line newer than the pages (they were built in 2022).

**Printed per style by every run:** notes per bar per role (mainA + mainB), the pitch range of each melodic track,
events outside a part, empty parts, voice conflicts. This run: no event outside its part, no empty part. Ranges in
mainA/mainB: bass (ch 2) C1–G3, mostly C2–G2 (C1 = chacha's `1-` octave-down root; jazzguitar's fill walks at
`Octave -1`); main chord (ch 3) C2–G5, mostly C3–G4 (C2 = bvfunk's `DupRoot -1 -2`); first phrase track (ch 5)
C2–G6, mostly C3–C6. Flagged by the run (beyond bass E1–G3 by 5 semitones down / 7 up, beyond chord C3–C5 or
phrase C4–C6 by an octave; all as MMA writes them): the arpeggios with a low `Octave` and `Harmony …Below` in gypsyjazzguitar, jazzrhumba, lfusion,
nitejazz (Arpeggio-Piano C2–C5), rockballad, rockballadvoice and showtune.

### Spot checks: rendered bars against the .mma source

**bossanova.mma, mainA bar 1** (`BossaNova`). Source:

```
Begin Chord Define
	C1233'4'  C123; 3.5 8 90; 4. 8 90                     // 4. is beat 4.0 in MMA
Begin Bass Define   Basic   1 4. 1 100 ; 2.5 8 5 90 ; 3 4. 5 90 ; 4.5 8 1 90
Begin Drum-Kick     Sequence D12'34'   Volume mp   Tone KickDrum2      // D12'34' = D13; D13 Shift 1.5
Begin Bass          Sequence B13 Basic / /   Accent 1 20   Voice JazzGuitar   Octave 3   Articulate 70   Volume mf
Begin Chord         Sequence C1233'4' C1'2'34   Accent 1 20 3 10   Voicing Mode=Optimal   Voice JazzGuitar
                    Articulate 75   Strum 5   Octave 5   Volume mp
```

Rendered (track indices: 7 Drum-Kick, 12 Bass, 13 Chord):

```
[12,0,36,114,0.698]  [13,0,60,88,0.75] [13,0.026,64,88,0.724] [13,0.052,67,88,0.698]   [7,0,35,73,0.125]
[13,1,60,73,0.75] [13,1.026,64,73,0.724] [13,1.052,67,73,0.698]
[7,1.5,35,73,0.125]
[12,2,43,95,0.698]   [13,2,60,81,0.5] …   [7,2,35,73,0.125]
[13,2.5,60,73,0.375] …   [13,3,60,73,0.375] …   [7,3.5,35,73,0.125]
```

B13 is C2 on 1 and G2 on 3 (Octave 3 = C2 = 36); quarter × 70 % = 0.698; mf 90 → 95, ×1.2 accent on beat 1 → 114.
The chord is a close C triad on C4 (Optimal), strummed 5 ticks (0.026 beat) per note, later notes shorter so all
end together; mp 90 → 73, +20 % on 1 → 88, +10 % on 3 → 81. The quarter on 3 is cut to 0.5 by the same pitch
starting at 3.5. Kick: KickDrum2 (35) on 1, 3, 2½, 4½.

**68march.mma, mainA bar 1** (`68March`, `Time 2`, `Timesig 6 8` → bar of 3 beats, MMA beat × 1.5):

```
Drum-Snare  Volume p  Accent 1 40 2 20  Sequence {1 0 90; 2 0 90; 2.66 0 90}
Bass        Voice Tuba  Volume m  Articulate 70  Octave 3  Sequence {1 4. 1 90; 2 4 5 90} / / …
Chord       Voice Piano1  Volume m  Articulate 90  Octave 5  Sequence {1 4 90 0;2 4. 90}
```

```
[1,0,38,80,0.125]  [4,0,36,90,1.57]  [5,0,60,90,1.344]
[1,1.5,38,69,0.125]  [4,1.5,43,90,1.047]  [5,1.5,60,90,1.5] [5,1.5,64,90,2.023] [5,1.5,67,90,2.023]
[1,2.5,38,57,0.125]
```

The two MMA beats fall on 0 and 1.5 (the dotted quarters of 6/8); `2.66` → 2.5, the last eighth (snapped).
Snare p 90 → 57, +40 % on 1 → 80, +20 % on 2 → 69. Bass: tuba C2 a dotted quarter × 70 % (1.57), then G2. Chord:
beat 1 has volumes `90 0` (root only, so C4 alone), beat 2 the full triad for a dotted quarter × 90 % (2.023);
its C is cut at 3.0 where the next bar's C starts.

**jazzguitar.mma, mainA bar 1** (`JazzGuitar`, a Plectrum track that became channel 3):

```
Begin Plectrum  Voice JazzGuitar  Volume m  Articulate 5  Octave 5
    Sequence {1 3 90; 2 -3  5-6:0 1-4:80; 3 3 90; 4 -3  6:0 1-5:80}
```

```
[1,0,52,90,1.068] [1,0.016,60,90,1.036] [1,0.031,64,90,1.005] [1,0.047,67,90,0.974] [1,0.062,72,90,0.943]
[1,0.078,76,90,0.911]
[1,1.016,76,80,1.036] [1,1.031,72,80,1.005] [1,1.047,67,80,0.974] [1,1.062,64,80,0.943]
```

Beat 1: a down-strum of all six strings 3 ticks apart; the fretboard search gives E3 C4 E4 G4 C5 E5 (open C shape
an octave up, as Octave 5 puts it). Beat 2: strum −3 is an up-stroke of strings 1–4 at 80 (E5 first) while strings
5–6 (low E, A) are damped: the low E stops at beat 2 + 18 ticks − 5 ticks articulation (1.068 long).

## Licence

The output is rendered from MMA's library, GPL-2.0-or-later, which allows its use under GPL-3.0 in this
GPL-3.0-only project. `source` in the JSON says so; shipping it needs a row in `CREDITS.md` (MMA 25.05.0, Bob van der
Poel and contributors, GPL-2.0-or-later, https://www.mellowood.ca/mma/).

## Per-file report (stdlib, this run)

Generated by `--report`. *g* = generated part, *b* = borrowed from the base it builds on, *B = A*: no variation
found for mainB. The last column lists the grooves not used in any part; all of them are variants (Sus, Plus,
numbered, extra intros / endings / fills).

| File | Grooves | Styles: mainB · parts generated (g) / borrowed (b) | Grooves not used, all variants |
|---|---|---|---|
| 50srock.mma | 11 | 50s Rock: 50sRock1 · FA g, FB g | 50sRockSus, 50sRockPlus, 50sRockSusPlus, 50sRock1Sus, 50sRock1Plus, 50sRock1SusPlus, 50sRockIntro1 |
| 60srock.mma | 10 | 60s Rock: 60sRock1 · FA g, FB g | 60sRockSus, 60sRock1Sus, 60sRockPlus, 60sRock1Plus, 60sRockSusPlus, 60sRock1SusPlus |
| 68march.mma | 9 | March 6/8: 68MarchPlus | 68MarchSus, 68MarchSusPlus, 68MarchFill2, 68MarchMetronome |
| 68swing.mma | 14 | Swing 6/8: 68Swing1 · FA g, FB g | 68Swing2, 68SwingSus, 68Swing1Sus, 68Swing2Sus, 68SwingPlus, 68Swing1Plus, 68Swing2Plus, 68SwingSusPlus, 68Swing1SusPlus, 68Swing2SusPlus |
| 8beat.mma | 15 | 8 Beat: 8Beat1<br>8 Beat Walk: 8BeatWalkPlus · I b, FA b, FB b, E b | 8BeatSus, 8Beat1Sus, 8BeatWalkSus, 8BeatPlus, 8BeatSusPlus, 8Beat1Plus, 8Beat1SusPlus, 8BeatWalkSusPlus |
| afro-cuban.mma | 7 | Afro-Cuban: Afro-CubanPlus | Afro-CubanSus, Afro-CubanSusPlus |
| arpeggio44.mma | 8 | Arpeggio Quarters: Arpeggio4Sus · FA g, FB g, E g<br>Arpeggio Eighths: Arpeggio8Sus · I g, FA g, FB g, E g | Arpeggio48, Arpeggio48Sus, Arpeggio4SusIntro |
| arpeggio68.mma | 8 | Arpeggio 6/8: Arpeggio68Sus · FA g, FB g, E g | Arpeggio68-16, Arpeggio68-816, Arpeggio68Sus-16, Arpeggio68Sus-816, Arpeggio68SusIntro |
| arpeggiowaltz.mma | 8 | Arpeggio Waltz: ArpeggioWaltzSus · FA g, FB g, E g | ArpeggioWaltz8, ArpeggioWaltz48, Arpeggiowaltz8Sus, Arpeggiowaltz48Sus, ArpeggioWaltzSusIntro |
| ballad.mma | 14 | Ballad: Ballad1 | BalladSus, Ballad1Sus, BalladPlus, BalladSusPlus, Ballad1Plus, Ballad1SusPlus, BalladIntro1, BalladIntro2, Ballad1End |
| ballad128.mma | 7 | Ballad 12/8: Ballad128Plus · FA g, FB g | Ballad128Sus, Ballad128SusPlus, Ballad128Intro1 |
| ballad68.mma | 7 | Ballad 6/8: Ballad68Plus · FA g, FB g | Ballad68Sus, Ballad68SusPlus, Ballad68-44 |
| basicrock.mma | 7 | Basic Rock: BasicRockSus · FA g, FB g | BasicRock4, BasicRock4Sus, BasicRock4Intro |
| bebop.mma | 6 | Bebop: BebopPlus · FA g, FB g | BebopSus, BebopSusPlus |
| beguine.mma | 10 | Beguine: Beguine1 | BeguineSus, Beguine1Sus, BeguineIntro8, BeguineSusIntro, Beguine2End |
| bigband.mma | 19 | Big Band: BigBand1 | BigBandSus, BigBandPlus, BigBandSusPlus, BigBand1Sus, BigBand1Plus, BigBand1SusPlus, BigBand8, BigBand8Sus, BigBandIntro2, BigBandIntro8, BigBand1End, BigBand2End, BigBand4End |
| bluefolk.mma | 10 | Blue Folk: BlueFolk2 · FA g, FB g | BlueFolkPlus, BlueFolk2Plus, BlueFolkSus, BlueFolk2Sus, BlueFolkSusPlus, BlueFolk2SusPlus |
| bluegrass.mma | 8 | Bluegrass: BlueGrassSus · FA g, FB g<br>Bluegrass Clap: BlueGrassSusClap · I b, FA g, FB g, E b<br>Bluegrass Bottle: BlueGrassBottle · I b, FA g, FB g, E b, B = A<br>Bluegrass Bottle Clap: BlueGrassBottleClap · I b, FA g, FB g, E b, B = A | — |
| blues.mma | 12 | Blues: Blues1 · FA g, FB g<br>Blues Triple: BluesTripleSus · I b, FA g, FB g, E b<br>Blues Triple L: BluesTripleLSus · I b, FA g, FB g, E b<br>Blues Triple R: BluesTripleRSus · I b, FA g, FB g, E b | BluesSus, Blues1Sus |
| blues128.mma | 6 | Blues 12/8: Blues128Plus · FA g, FB g | Blues128Sus, Blues128SusPlus |
| blues68.mma | 6 | Blues 6/8: Blues68Plus · FA g, FB g<br>Blues 6/8 Walk: Blues68WalkPlus · I b, FA g, FB g, E b | — |
| boggiewoggie.mma | 10 | Boogie Woogie: BoggieWoggie1 · FA g, FB g | BoggieWoggie2, BoggieWoggie3, BoggieWoggieSus, BoggieWoggie1Sus, BoggieWoggie2Sus, BoggieWoggie3Sus |
| bolero.mma | 16 | Bolero: Bolero1<br>Bolero Alt: BoleroAltSus · I b, E b | BoleroSus, BoleroSusFill, Bolero1Sus, Bolero1SusFill, Bolero1Intro, Bolero1End |
| boneym.mma | 8 | Boney M: BoneyMPlus | BoneyMSus, BoneyMSusPlus, BoneyMIntro8 |
| bossanova.mma | 17 | Bossa Nova: BossaNovaPlus | BossaNovaSus, BossaNova1Sus, BossaNova2Sus, BossaNova3Sus, BossaNovaSusPlus, BossaNova1SusPlus, BossaNova2SusPlus, BossaNova3SusPlus, BossaNovaIntro1, BossaNovaIntro8, BossaNova1End, BossaNova2End |
| broadwaywaltz.mma | 9 | Broadway Waltz: BroadwayWaltz1 · FA g, FB g | BroadwayWaltzSus, BroadwayWaltz1Sus, BroadwayWaltz2, BroadwayWaltz2Sus, BroadwayWaltzIntro8 |
| bubblerock.mma | 7 | Bubble Rock: BubbleRockPlus | BubbleRockSus, BubbleRockSusPlus |
| bvfunk.mma | 6 | BV Funk: BVFunkSus · FA g, FB g<br>BV Funk Horns: BVFunkHorns · I b, FA g, FB g, E b, B = A | BVFunkIntro8 |
| bwmarch.mma | 10 | Broadway March: BWMarchPlus | BWMarchSus, BWMarchSusPlus, BWMarchPlus2, BWMarchSusPlus2, BWMarchIntro8 |
| calypso.mma | 11 | Calypso: Calypso1 · FA g, FB g | CalypsoSus, Calypso1Sus, CalypsoPlus, CalypsoSusPlus, Calypso1Plus, Calypso1SusPlus, Calypso8Intro |
| chacha.mma | 9 | Cha-Cha: ChaCha1 | ChaChaSus, ChaCha1Sus, ChaChaIntro8 |
| charleston.mma | 27 | Charleston: Charleston1 · FA g, FB g<br>Charleston Walk: Charleston1Walk · I b, FA g, FB g, E b | Charleston2, Charleston2Walk, CharlestonSus, Charleston1Sus, Charleston2Sus, CharlestonWalkSus, Charleston1WalkSus, Charleston2WalkSus, CharlestonPlus, Charleston1Plus, Charleston2Plus, CharlestonWalkPlus, Charleston1WalkPlus, Charleston2WalkPlus, CharlestonSusPlus, Charleston1SusPlus, Charleston2SusPlus, CharlestonWalkSusPlus, Charleston1WalkSusPlus, Charleston2WalkSusPlus, CharlestonIntro8 |
| countryblues.mma | 14 | Country Blues: CountryBlues1<br>Country Blues Walk: CountryBlues1Walk · I b, E b | CountryBluesSus, CountryBluesWalkSus, CountryBlues1Sus, CountryBlues1WalkSus |
| countryswing.mma | 8 | Country Swing: CountrySwing1 · FA g, FB g | CountrySwingSus, CountrySwing1Sus, CountrySwing2, CountrySwing2Sus |
| countrywaltz.mma | 15 | Country Waltz: CountryWaltz1 · FA g, FB g<br>Country Waltz Walk: CountryWaltz1Walk · I b, FA g, FB g, E b | CountryWaltzSus, CountryWaltz1Sus, CountryWaltz2, CountryWaltz2Sus, CountryWaltzWalkSus, Countrywaltz2Walk, CountryWaltz1SusWalk, CountryWaltz2SusWalk, CountryWaltzIntro8 |
| cubanguitar.mma | 8 | Cuban Guitar: CubanGuitarPlus · FA g, FB g | CubanGuitarSus, CubanGuitarSusPlus, CubanGuitarIntroSus, CubanGuitarEndSus |
| descendingjazz.mma | 9 | Descending Jazz: DescendingJazzPlus · FA g, FB g | DescendingJazzSus, DescendingJazzSusPlus, DescendingJazzIntro8, DescendingJazzPlusIntro, DescendingJazzPlusIntro8 |
| desert.mma | 4 | Desert: DesertSus · I g | — |
| dixie.mma | 16 | Dixie: Dixie1 · FA g, FB g<br>Dixie Strum: DixieStrumSus · I b, FA g, FB g, E b | Dixie2, Dixie3, Dixie4, Dixie4Strum, DixieSus, Dixie1Sus, Dixie2Sus, Dixie3Sus, Dixie4Sus, DixieIntro8 |
| dixiemarch.mma | 6 | Dixie March: DixieMarchPlus · FA g, FB g | DixieMarchSus, DixieMarchSusPlus |
| doowop.mma | 8 | Doo Wop: DooWopPlus | DooWopSus, DooWopSusPlus, DooWopIntroSus |
| easyswing.mma | 24 | Easy Swing: EasySwing1<br>Easy Swing Walk: EasySwingWalkSus · I b, E b | EasySwingSus, EasySwingSusFill, EasySwing1Sus, EasySwing2, EasySwing2Sus, EasySwing2Fill, EasySwing42, EasySwing42Sus, EasySwing42Fill, EasySwing42Walk, EasySwing42WalkSus, EasySwing42WalkFill, EasySwingIntro1, EasySwingIntro2, EasySwingIntro3 |
| eewaltz.mma | 9 | Eastern European Waltz: EEWaltzPlus · FA g, FB g<br>Eastern European Waltz Walk: EEWaltzWalkPlus · FA g, FB g, E b | EEWaltzSus, EEWaltzWalkSus |
| evansish.mma | 11 | Evansish: Evansish1 | EvansishPlus, EvansishSus, EvansishSusPlus, Evansish1Plus, Evansish1Sus, Evansish1SusPlus |
| fastblues.mma | 7 | Fast Blues: FastBlues1 · I g, FA g, FB g<br>Fast Blues Walk: FastBluesWalkSus · I g, FA g, FB g, E b | FastBluesSus, FastBlues1Sus |
| fastjazzwaltz.mma | 11 | Fast Jazz Waltz: FastJazzWaltz1 | FastJazzWaltzSus, FastJazzWaltz1Sus, FastJazzWaltz2, FastJazzWaltz2Sus, FastJazzWaltzIntro8, FastJazzWaltz1End |
| fastswing.mma | 7 | Fast Swing: FastSwingSus · FA g, FB g<br>Fast Swing Walk: FastSwingWalkSus · I b, FA g, FB g, E b | FastSwingIntro8 |
| fastwaltz.mma | 11 | Fast Waltz: FastWaltzPlus · FA g, FB g<br>Fast Waltz Walk: FastWaltzWalkPlus · I b, FA g, FB g, E b | FastWaltzSus, FastWaltzSusPlus, FastWaltzWalkSus, FastWaltzWalkSusPlus, FastWaltzIntro8 |
| folk.mma | 7 | Folk: FolkSus · FA g, FB g<br>Folk Walk: FolkWalk · I b, FA g, FB g, E b, B = A<br>Folk Articulated: FolkArticulatedSus · I b, FA g, FB g, E b | — |
| folkballad.mma | 10 | Folk Ballad: FolkBallad1 · FA g, FB g | FolkBalladPlus, FolkBallad1Plus, FolkBalladSus, FolkBalladSusPlus, FolkBallad1Sus, FolkBallad1SusPlus |
| folkrock.mma | 7 | Folk Rock: FolkRockPlus | FolkRockSus, FolkRockSusPlus |
| folkyjazz.mma | 12 | Folky Jazz Guitar: FolkyJazzGuitarPlus · FA g, FB g<br>Folky Jazz Piano: FolkyJazzPianoPlus · FA g, FB g | FolkyJazzGuitarSus, FolkyJazzGuitarSusPlus, FolkyJazzPianoSus, FolkyJazzPianoSusPlus |
| foxtrot.mma | 13 | Foxtrot: Foxtrot1 | FoxtrotSus, FoxTrotPlus, FoxTrotSusPlus, FoxTrot1Sus, FoxTrot1Plus, FoxTrot1SusPlus, FoxTrot1Intro, FoxTrot1End |
| frenchwaltz.mma | 17 | French Waltz: FrenchWaltz1 | FrenchWaltzSus, FrenchWaltz1Sus, FrenchWaltz1FillSus, FrenchWaltz2, FrenchWaltz2Fill, FrenchWaltz2Sus, FrenchWaltz2FillSus, FrenchWaltz3, FrenchWaltz3Fill, FrenchWaltz3Sus, FrenchWaltz3FillSus, FrenchWaltz1End |
| guitarballad.mma | 7 | Guitar Ballad: GuitarBallad1 · FA g, FB g | GuitarBalladSus, GuitarBallad1Sus, GuitarBalladSusIntro |
| gypsyjazz.mma | 8 | Gypsy Jazz: GypsyJazzSus · FA g, FB g<br>Gypsy Jazz Fiddle: GypsyJazzSusFiddle · I b, FA g, FB g, E b<br>Gypsy Jazz Guitar: GypsyJazzSusGuitar · I b, FA g, FB g, E b | — |
| hillcountry.mma | 7 | Hill Country: HillCountryPlus | HillCountrySus, HillCountrySusPlus |
| hymn.mma | 10 | Hymn: HymnPlus · FA g, FB g<br>Hymn Root: HymnRootPlus · I b, FA g, FB g, E b<br>Hymn Walk: HymnWalkPlus · I b, FA g, FB g, E b<br>Hymn Root Walk: HymnRootWalkPlus · I b, FA g, FB g, E b | — |
| jazz-54.mma | 5 | Jazz 5/4: Jazz54Sus · FA g, FB g, E g<br>Jazz 5/4 Walk: Jazz54WalkSus · I b, FA g, FB g, E g | — |
| jazzguitar.mma | 29 | Jazz Guitar: JazzGuitar1<br>Jazz Guitar Walk: JazzGuitar1Walk · I b, FA b, FB b, E b | JazzGuitar2, JazzGuitar2Walk, JazzGuitar3, JazzGuitar3Walk, JazzGuitarSus, JazzGuitar1Sus, JazzGuitar2Sus, JazzGuitar3Sus, JazzGuitarWalkSus, JazzGuitar1WalkSus, JazzGuitar2WalkSus, JazzGuitar3WalkSus, JazzGuitarPlus, JazzGuitarWalkPlus, JazzGuitar2Plus, JazzGuitar2WalkPlus, JazzGuitarSusPlus, JazzGuitarWalkSusPlus, JazzGuitar2WalkSusPlus, JazzGuitarFill1, JazzGuitar1Intro, JazzGuitarEnd1 |
| jazzrhumba.mma | 7 | Jazz Rhumba: JazzRhumbaPlus | JazzRhumbaSus, JazzRhumbaSusPlus |
| jazzrock.mma | 12 | Jazz Rock: JazzRockPlus<br>Jazz Rock Walk: JazzRockWalkPlus · I b, FA b, FB b, E b | JazzRockSus, JazzRockWalkSus, JazzRockSusPlus, JazzRockWalkSusPlus, JazzRockIntro8 |
| jazzwaltz.mma | 11 | Jazz Waltz: JazzWaltz1 | JazzWaltzSus, JazzWaltz1Sus, JazzWaltz2, JazzWaltz2Sus, JazzWaltzIntro8, JazzWaltz1End |
| jive.mma | 16 | Jive: Jive1 · FA g, FB g<br>Jive Clap: Jive1Clap · I b, FA g, FB g, E b | JiveSus, JiveClapSus, JivePlus, JiveSusPlus, Jive1Sus, Jive1ClapSus, Jive1Plus, Jive1SusPlus, JiveIntro2, JiveIntro8 |
| latinwaltz.mma | 8 | Latin Waltz: LatinWaltzPlus | LatinWaltzSus, LatinWaltzSusPlus, LatinWaltzIntro8 |
| lfusion.mma | 8 | Latin Fusion: LFusion1 · FA g, FB g | LFusionSus, LFusion1Sus, LFusionIntroSus, Lfusion1End |
| lighttango.mma | 9 | Light Tango: LightTango1 | LightTangoSus, LightTango1Sus, LightTangoIntro1, LightTango4End |
| lullaby.mma | 14 | Lullaby: Lullaby1 · FA g, FB g<br>Lullaby Walk: LullabyWalkPlus · I b, FA g, FB g, E b | LullabySus, Lullaby1Sus, LullabyWalkSus, LullabyPlus, Lullaby1Plus, LullabySusPlus, Lullaby1SusPlus, LullabyWalkSusPlus |
| mambo.mma | 10 | Mambo: Mambo1 · FA g, FB g | Mambo2, Mambo3, MamboSus, Mambo1Sus, Mambo2Sus, Mambo3Sus |
| march.mma | 9 | March: March1 · I b, FA g, FB g | MilIntro2, March1Slow, March2, March3, March4 |
| merengue.mma | 8 | Merengue: Merengue1 · FA g, FB g | Merengue2, MerengueSus, Merengue1Sus, Merengue2Sus |
| modernjazz.mma | 9 | Modern Jazz: ModernJazz1 | ModernJazzSus, ModernJazz1Sus, ModernJazz2, ModernJazz2Sus |
| modernjazzwaltz.mma | 9 | Modern Jazz Waltz: ModernJazzWaltz1 | ModernJazzWaltzSus, ModernJazzWaltz1Sus, ModernJazzWaltz2, ModernJazzWaltz2Sus |
| nitejazz.mma | 6 | Nite Jazz: NiteJazzPlus · FA g, FB g | NiteJazzSus, NiteJazzSusPlus |
| pianoballad.mma | 10 | Piano Ballad: PianoBallad1 | PianoBalladSus, PianoBallad1Sus, PianoBallad2, PianoBallad2Sus, PianoBalladIntro2 |
| polka.mma | 11 | Polka: Polka1 · FA g, FB g<br>Polka Arp: Polka1Arp · I b, FA g, FB g, E b | PolkaSus, PolkaSusArp, Polka1Sus, Polka1SusArp, PolkaIntro8 |
| popballad.mma | 12 | Pop Ballad: PopBallad1 · FA g, FB g | PopBallad2, PopBalladPlus, PopBallad1Plus, PopBallad2Plus, PopBalladSus, PopBallad2Sus, PopBalladSusPlus, PopBallad2SusPlus |
| popspiritual.mma | 6 | Pop Spiritual: PopSpiritualPlus · FA g, FB g | PopSpiritualSus, PopSpiritualSusPlus |
| quickstep.mma | 15 | Quickstep: QuickStepSus · FA g, FB g<br>Quickstep Hit: QuickStepHitSus · I b, FA g, FB g, E b<br>Quickstep Duh: QuickStepDuhSus · I b, FA g, FB g, E b<br>Quickstep Walk: QuickStepSusWalk · I b, FA g, FB g, E b<br>Quickstep Hit Walk: QuickStepHitSusWalk · I b, FA g, FB g, E b<br>Quickstep Duh Walk: QuickStepDuhSusWalk · I b, FA g, FB g, E b | QuickStepIntro8 |
| ragtime.mma | 6 | Ragtime: RagtimePlus · FA g, FB g | RagtimeSus, RagtimeSusPlus |
| rb-ballad.mma | 7 | R&B Ballad: R&B-BalladPlus | R&B-BalladSus, R&B-BalladSusPlus |
| rb.mma | 7 | R&B: R&BPlus | R&BSus, R&BSusPlus |
| rhumba.mma | 17 | Rhumba: Rhumba1 · FA g, FB g<br>Rhumba Triple: RhumbaTripleSus · I b, FA g, FB g, E b | RhumbaSus, RhumbaTriple12, RhumbaTriple12Sus, RhumbaTriple34, RhumbaTriple34Sus, Rhumba1Sus, Rhumba2, Rhumba2Sus, Rhumba3, Rhumba3Sus, RhumbaEnd1 |
| rock-128.mma | 11 | Rock 12/8: Rock128Plus · FA g, FB g<br>Rock 12/8 Plain: Rock128PlainPlus · I b, FA g, FB g, E b | Rock128Sus, Rock128PlainSus, Rock128SusPlus, Rock128PlainSusPlus, Rock128IntroSus |
| rockballad.mma | 10 | Rock Ballad: RockBallad1<br>Rock Ballad Voice: RockBallad1Voice · I b, FA b, FB b, E b | RockBalladSusIntro, RockBalladEnd1 |
| rockwaltz.mma | 13 | Rock Waltz: RockWaltz1 · FA g, FB g<br>Rock Waltz Walk: RockWaltz1Walk · I b, FA g, FB g, E b | RockWaltzSus, RockWaltz1Sus, RockWaltzWalkSus, RockWaltz1WalkSus, RockWaltz1Intro, RockWaltzIntro8, RockWaltz1intro8 |
| salsa.mma | 7 | Salsa: SalsaPlus | SalsaSus, SalsaSusPlus |
| samba.mma | 10 | Samba: SambaPlus | SambaSus, SambaSusFill, SambaSusPlus, SambaIntro1, SambaIntro8 |
| showtune.mma | 8 | Show Tune: ShowTune1 · FA g, FB g | ShowTune2, ShowTunePlus, ShowTune1Plus, ShowTune2Plus |
| shuffleboggie.mma | 7 | Shuffle Boogie: ShuffleBoggie1 | ShuffleBoggieSus, ShuffleBoggieIntro4 |
| ska.mma | 6 | Ska: Ska1 · I g, FA g, FB g<br>Ska Clap: SkaClap · I g, FA g, FB g, E b, B = A | SkaSus, Ska1Sus |
| slowblues.mma | 15 | Slow Blues: SlowBluesSus<br>Slow Blues Walk 4: SlowBluesWalk4Sus · I b, FA b, FB b, E b<br>Slow Blues Walk 8: SlowBluesWalk8Sus · I b, FA b, FB b, E b<br>Slow Blues 12 Triple: SlowBlues12Triple · I b, FA b, FB b, E b, B = A<br>Slow Blues 4 Triple: SlowBlues34Triple · I b, FA b, FB b, E b | SlowBluesFill1, SlowBluesFill2, SlowBluesFill3 |
| slowbolero.mma | 9 | Slow Bolero: SlowBolero1 · FA g, FB g | SlowBoleroSus, SlowBoleroPlus, SlowBoleroSusPlus, SlowBolero1Sus, SlowBoleroIntroSus |
| slowbroadway.mma | 6 | Slow Broadway: SlowBroadway1 · FA g, FB g | SlowBroadwaySus, SlowBroadway1Sus |
| slowcountry.mma | 14 | Slow Country: SlowCountryPlus<br>Slow Country Walk: SlowCountryWalkPlus · I b, E b | SlowCountrySus, SlowCountryWalkSus, SlowCountrySusPlus, SlowCountryWalkSusPlus, SlowCountryFillPlus, SlowCountryWalkFillPlus |
| slowdesert.mma | 7 | Slow Desert: SlowDesertPlus · I g | SlowDesertSus, SlowDesertSusPlus, SlowDesertFillSus |
| slowjazz.mma | 20 | Slow Jazz: SlowJazz1<br>Slow Jazz Walk: SlowJazz1Walk · I b, FA b, FB b, E b | SlowJazzSus, SlowJazzWalkSus, SlowJazzPlus, SlowJazzSusPlus, SlowJazz1Sus, SlowJazz1WalkSus, SlowJazz1Plus, SlowJazz1SusPlus, SlowJazz2, SlowJazz2Sus, SlowJazz1Intro, SlowJazz2Intro, SlowJazz2End |
| slowspiritual.mma | 6 | Slow Spiritual: SlowSpiritualPlus · FA g, FB g | SlowSpiritualSus, SlowSpiritualSusPlus |
| softrock.mma | 10 | Soft Rock: SoftRock1 | SoftRockSus, SoftRock1Sus, SoftRock2, SoftRock2Sus, SoftRockSusIntro |
| softshoe.mma | 7 | Soft Shoe: SoftShoePlus · FA g, FB g | SoftShoeSus, SoftShoeSusPlus, SoftShoeIntro8 |
| son.mma | 8 | Son: SonPlus | SonSus, SonSusPlus, SonFill2 |
| spiritual.mma | 7 | Spiritual: SpiritualPlus · FA g, FB g | SpiritualSus, SpiritualSusPlus, SpiritualSusIntro |
| stringballad.mma | 9 | String Ballad: StringBalladPlus · FA g, FB g<br>String Ballad Voice: StringBalladVoicePlus · I b, FA g, FB g, E b<br>String Ballad Strum: StringBalladStrumPlus · I b, FA g, FB g, E b<br>String Ballad Voice Strum: StringBalladVoiceStrum · I b, FA g, FB g, E b, B = A | — |
| strut.mma | 7 | Strut: Strut2 · FA g, FB g | StrutSus, Strut2Sus, StrutSusIntro |
| swing.mma | 29 | Swing: Swing1<br>Swing Walk: Swing1Walk · I b, FA b, FB b, E b<br>Swing Triple: Swing1Triple · I b, FA b, FB b, E b | SwingPlus, SwingWalkPlus, SwingSus, SwingPlusSus, SwingWalkSus, SwingWalkPlusSus, Swing1Sus, Swing1WalkSus, Swing1Plus, Swing1PlusSus, Swing1WalkPlus, Swing1WalkPlusSus, Swing2, Swing2Triple, Swing2Plus, Swing2Sus, Swing2PlusSus, SwingIntro2, Swing1End, Swing2End |
| tango.mma | 7 | Tango: Tango1 · FA g, FB g<br>Tango Clean: TangoCleanPlus · I b, FA g, FB g, E b | TangoCleanSus |
| trance.mma | 8 | Trance: Trance1 · FA g, FB g<br>Trance Bass 1: Trance1Bass1 · I b, FA g, FB g, E b | Trance2, Trance2Bass1 |
| twist.mma | 6 | Twist: TwistSus · FA g, FB g | Twist4, Twist4Sus |
| vienesewaltz.mma | 8 | Viennese Waltz: VieneseWaltz1 · FA g, FB g | VieneseWaltzSus, VieneseWaltz1Sus, VieneseWaltz2, VieneseWaltz2Sus |
| waltz.mma | 17 | Waltz: Waltz1 · FA g, FB g<br>Waltz Walk: Waltz1Walk · I b, FA g, FB g, E b | WaltzSus, Waltz1Sus, WaltzWalkSus, Waltz1WalkSus, WaltzSusIntro, Waltz1Intro, Waltz1SusIntro, WaltzIntro8, WaltzSusIntro8, Waltz1Intro8, Waltz1SusIntro8 |
| westernswing.mma | 6 | Western Swing: WesternSwingPlus · FA g, FB g | WesternSwingSus, WesternSwingSusPlus |
| zydeco.mma | 7 | Zydeco: ZydecoPlus · FA g, FB g | ZydecoSus, ZydecoSusPlus, ZydecoPlusEnd |


## The whole pipeline (what the APK carries)

```
# 1. MMA groove library → readable styles (no MMA code is run)
python3 -I tools/mma2style/mma2style.py <mma-bin-25.05.0> build/mma_styles_full.json
# 2. One-bar fills played by real drummers (Groove MIDI Dataset, CC BY 4.0; the MIDI-only zip unpacked)
python3 -I tools/gmd/gmd_fills.py <groove dir with info.csv> build/gmd_fills.json
# 3. The "generated" fills get a drummer's fill of the matching genre (4/4 styles; bass and chords stay)
python3 -I tools/mma2style/add_human_fills.py build/mma_styles_full.json build/gmd_fills.json build/mma_styles_human.json
# 4. The compact form the app loads (format mm-events-1c, engine/core/eventpack.cpp)
python3 -I tools/mma2style/compact.py build/mma_styles_human.json app/src/main/assets/mma_styles.json
```

Each step is deterministic: re-running it gives the same bytes (checked 2026-11-11). Sources: MMA 25.05.0
(https://www.mellowood.ca/mma/mma-bin-25.05.0.tar.gz, SHA1 1af05064384c5c7e7d24b163639a414227d3ef6f) and
https://storage.googleapis.com/magentadata/datasets/groove/groove-v1.0.0-midionly.zip. 182 of the 222 generated fills
became drummer fills (3/4, 6/8 and 5/4 styles keep the generated ones). `engine/tests` plays every 7th library style
through intro, fill and ending; `MM_ALL_STYLES=1 build/engine/mm_tests` plays all 170.
