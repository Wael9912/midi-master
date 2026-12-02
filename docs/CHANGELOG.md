# Changelog

## 0.8.1 — 2026-12-02 · Midi Master's own volume, held apart from the side buttons
- **Volume slider under the top bar** (owner: "I use the phone to play the MIDI and play back music; sometimes I want one over the other, and it plays from the other tab, so the app's volume must be isolated from the side buttons"). The slider is Midi Master's own volume. It is saved, and it is the same for all 8 setups.
- **Hold (🔒, on by default):** while Midi Master is open, the side buttons turn the phone's media volume up or down, which changes the other music (for example YouTube). Midi Master changes its own gain the other way at the same moment, so it keeps its volume. A change from the volume panel's slider is caught too (the VOLUME_CHANGED broadcast, plus a check once a second).
  - The slider is measured at the phone's full volume. On the first start it is set so that Midi Master sounds exactly as before, at the volume the phone is set to.
  - Midi Master can go up to +6 dB above its old full level (141 % on the slider). If the phone is turned down further than that, it can no longer stay as loud. The slider then turns red, and a message asks to raise the phone a little.
  - Tap 🔒 (or Settings › Midi Master volume) to switch the hold off. The side buttons then change Midi Master and the other music together, as before, and the slider works as an ordinary volume.
- **Why not a separate Android volume:** this was tried on the phone and dropped. Playing as an alarm-type sound gives Midi Master its own system volume, but Android then takes it off the fast path: shared mixer, burst 192, no MMAP, and the mixer reports 21 ms. The media path is exclusive MMAP with about 8 ms. Midi Master stays on the fast path.
- Engine: `Command::Output` (gain 0–2) is the last stage, and it glides over about 10 ms so nothing clicks. Up to 1 it comes after the soft clip, so turning down never changes the sound. Above 1 it drives the soft clip, which keeps every sample under full scale with no look-ahead. 9 new checks: half level, silence at 0, the glide has no step, 1 is unchanged, the boost is louder, and a 12-note chord at full boost stays under 1.
- Checked on the phone (Nothing Phone (3a)): the stream is still 48 kHz, burst 96, exclusive MMAP, about 8 ms. The media volume is read from Android's own speaker curve (index 11 of 16 = −12 dB). The side buttons with a backing track playing are left to the owner's ear: test key presses from adb went to the notification shade, not the app.

## 0.8.0 — 2026-11-11 · real instruments, a human-made rhythm library, Edit sound, whole keyboard or split
- **Real instruments** (owner: "add real instruments from online like oud and premium instruments"). Two banks are bundled. Both are stored uncompressed in the APK and read in place (`Sf2Bank::openFd`), so nothing is unpacked or copied.
  - **Midi Master Sounds** (`MidiMasterSounds.sf2`, 20 MB), built by the new `tools/sfbuild/build_bank.py` from CC0 recordings. The builder decodes, trims silence, starts each recording where it speaks (`speakDb`: no bellows, bow or finger-noise lead-in), measures pitch, finds seamless loops and evens out levels. The bank holds:
    - **Oud**: 17 real notes, G#2–F4.
    - **Tambour (lyre)**: a 10-string metal lyre, finger plucks for soft playing and nail plucks for hard.
    - **Accordion**: a Hohner, looped.
    - **Arabic-style violin**: arco with vibrato, looped. The loud recordings play at every touch: the soft ones swell for up to a second, too slow to play.
    - **Arabic percussion kit** (128:64): darbuka dum 63, tak 60, ka 61, slap 62, snap 65; frame drum (daf / bendir) 64, 41, 43, 45, 66; riq 54 (two dynamics), shakes 69, 70, 82, roll 58; sagat 80, 81.
    - Every note of every preset is clearly heard (−20 dB of its peak) within 3.5 ms on the hands and 6 ms in a rhythm. CI checks each one.
  - **GeneralUser GS 2.0.3** (287 sounds, 32 MB) is now the main GM bank. FluidR3Mono stays as the fallback.
  - Moving onto the new sounds:
    - Once, the parts that were playing FluidR3 sounds move to the same GeneralUser sound.
    - Rhythm parts asking for an accordion or violin get the real ones.
    - The synthesised oud, accordion and tambour become the real ones.
    - The 8 saved setups are left as they were.
  - Sound lists show the real instruments first, with Arabic names.
- **Quick start for your hands** (owner, playing it on the phone: "the app was fine last time with minimum delay, now delay big"). The phone's path had not changed (key → engine 1.2 ms, output 7.5–9 ms, as 0.7.0), but many of the new sounds swell in: their recordings start softly and some banks add slow attacks. The built-in sounds always capped the hands' attacks; the SoundFont player did not.
  - On channels 0–1 the SoundFont player now starts each note where its recording speaks (−20 dB of the peak of the next 300 ms, less 1 ms, searched from the sound's own start point) and caps the attack at 3 ms. A slow attack chosen in Edit sound still swells.
  - Key → clearly heard, before → now: nylon guitar 19 → 2 ms, steel guitar 14 → 1.4, strings 28 → 2.5, choir 55 → 2, trumpet 15 → 4.6, real accordion 40 → 1.6, real violin (soft touch) 75 → 1.4. FluidR3 in 0.7.0: 2–16 ms.
  - CI: every GM instrument (programs 0–87) of each bank is heard within 15 ms on the hands (GeneralUser: within 10). Pads and effects are slow by design and only reported.
- **Rhythms written by people** (owner: "the rhythms available are AI made, find libraries"). Research is in `docs/RESEARCH_2026-11.md`; the licences are in `CREDITS.md`.
  - **The MMA groove library**: Bob van der Poel and contributors, GPL-2.0-or-later. It is read as data by our own interpreter (`tools/mma2style/`, its README has the details) and rendered into **170 arranger styles from 112 groove files** (Latin, rock & pop, ballads, jazz & swing, blues & soul, country & folk, waltzes, marches, dance…). Each is mapped as Main A / B, Intro, Fill and Ending, from MMA's own sections. The Casio-, Zoom- and Yamaha-derived parts of MMA are left out. It appears in the rhythm list as *Rhythm library*, grouped by category.
  - Where a groove has no fill of its own, the fill's drums are a **real drummer's one-bar fill** from the **Groove MIDI Dataset** (Google, CC BY 4.0), matched by genre: 182 fills, taken from the dataset's 362 clean one-bar 4/4 fills (`tools/gmd/`, `tools/mma2style/add_human_fills.py`).
  - All 170 styles play from intro through fill to ending in the tests, with sane levels.
  - **13 Arabic iqa'at** (`tools/iqaat/`) on the real darbuka and riq: maqsum, baladi, saidi, masmudi saghir and kabir, wahda, wahda kabira, malfuf, ayyub, karachi, ciftetelli, zaffa, haja'. They are the standard published dum / tak cycles, cross-checked in two sources. Main B adds the riq and light ka strokes. They are percussion only, made for playing melody over them.
  - Changing the rhythm no longer changes the sound of your hands.
  - No free library of Sudanese or Arabic arranger styles exists. Yamaha's free "Oriental" pack (it has a 6/8 *Soudasi*) can be imported for your own use. The built-in Sudanese rhythms stay until the owner's own replace them.
- **Edit sound** (✎ next to every sound, also for the rhythm parts in Settings). Every control is heard at once, even on a chord that is already sounding, and is saved per part and with the setups.
  - Starting points: as made, warm, bright, soft attack, Arabic vibrato, wide & lush, dry, big hall.
  - Controls:
    - level: volume, pan;
    - pitch: octave, fine tune, bend range;
    - tone: brightness and resonance (a resonant low-pass), bass, treble;
    - shape: attack, decay, release;
    - vibrato: depth, speed, delay;
    - effects: reverb, a new stereo chorus;
    - touch: normal, light, heavy, fixed.
  - The keyboard's modulation wheel adds vibrato; CC 11 is expression.
  - Engine: each channel now mixes into its own block, then the part's chain runs. Pitch, vibrato and fine tune form one factor per block, and the envelope changes are read at note-on by all three instruments. With default edits the key parts still speak within 1 ms.
- **The keyboard** (owner: "all 61 keys the same sound, or split options").
  - *Whole keyboard · one sound*: every key plays the right-hand sound (plus the layer), and the rhythm follows chords of three or more notes played anywhere. Melody notes on top are left out of the chord.
  - *Split · two hands* works as before. The split point now sits on the main screen with ‹ › and *Set by key* (the next key you press).
  - *Chords* off plays the drums only; in split mode the left hand then plays its own sound.
- **Arabic scale (quarter tones)**, a first cut of milestone M6:
  - maqam presets Rast (C, G, F), Bayati (D, A, G), Saba, Sikah and Huzam, or tap any of the 12 notes;
  - the chosen keys sound a quarter tone lower in both hands;
  - it follows your fingers when you transpose, and is saved with the setups.
- Tests:
  - the edits (pitch, octave, tune, pan, volume, filter, shelves, slow attack, vibrato, touch, bend range, quarter tones);
  - whole keyboard, chords off, learning the split;
  - full-keyboard chord detection;
  - the event-pack loader, and every bundled iqa'at / library style played through to its ending;
  - no allocation with every edit on during a style.
  CI also plays both bundled banks and checks the iqa'at pack against its generator. 2,550+ desktop checks pass.
- Not measured on the phone yet: it was not reachable over Wi-Fi adb during this session. The NDK test binary is built (`build/engine-arm64`) for the on-phone performance run.

## 0.7.0 — 2026-11-11 · the whole arranger (milestones M2, M3, M4)
- **A complete, playable app.** Rhythm and right-hand-sound pickers with ‹ › and full-screen searchable lists (the rhythm list has its own START). INTRO · A · B · FILL · END, START with the beat lights, tempo (♩. for 6/8), *start with first chord*, full chords / one finger, chord display, transpose. Under *More*: left-hand sound, left hand also sounds, layer, split point, the 8 setups (tap = load, hold = save), all notes off, show / hide keys. The keys (C3–C5, several fingers, glissando) stay pinned to the bottom and light up for the USB keyboard too. Arabic (RTL) and English, switched from the top bar.
- **Settings:** SF2 / SF3 banks (files or a whole folder, each removable), Yamaha rhythm files (files or folders, grouped by folder, own files first), an ORG 24 set, *show built-in rhythms*, the sound of each rhythm part, track mutes, the mixer (keys, style, drums, reverb, master), keep the screen on, the *Audio path* card, About with every licence.
- **The arranger runs in C++, inside the audio callback** (`engine/core/arranger.cpp`): split, layer, left hand, transpose, sustain and bend from the keyboard; the chord detector; the sequencer with no look-ahead, so a chord change applies to the very next note; note-offs scheduled per note. The web app's 200 ms look-ahead is gone.
- **Ported and checked against the web engine** with fixtures dumped by `legacy-web/tools/dump_fixtures.mjs`:
  - chord detection (3,000+ cases) and transposition (every note, rule and chord);
  - the style DSL (all 12 built-in styles, event for event);
  - the sequencer (27 scripted runs with fills, variations, mutes, chord changes and endings, note for note) and the 10,000-bar drift test;
  - Yamaha `.sty` (SFF1, SFF2, C/D, source-root shifts, NTT bypass);
  - ORG 24 `.Set` (the synthetic set and, locally, the owner's `Motaso.Set`: 27 instruments, 37 MB of PCM, identical to the web reader).
- **Sounds:**
  - **FluidR3Mono GM (v2.312, MIT) is bundled.** It is unpacked once from SF3 on the first start, with the phone's own Vorbis decoder on four threads, in about 47 s.
  - A new SoundFont player (`engine/core/sf2*.cpp`), written from the SF2 spec: zones, envelopes, mod envelope, two LFOs, resonant filter, loops, exclusive classes, the velocity curve and cubic interpolation. Samples load per preset on a worker thread, so a 124 MB bank costs only the sounds in use. All 195 presets play, and the piano speaks within 1 ms. FluidSynth itself could not be built in this session's environment, so this player replaces it.
  - The built-in voices and the Sudanese / GM drum kit, ported from `synth.js`. Key-part attacks are capped at 10 ms; every preset and drum is heard within 1 ms (tested at 44.1 / 48 / 96 kHz). The M1 FM piano is now the "Electric piano" preset.
  - The ORG 24 sampler: nearest-root multisamples, loops, stereo samples, leading silence skipped.
  - Reverb (8-line FDN) on a send, soft clip on the master, no look-ahead anywhere.
- **Measured on the owner's phone with the YM-928** (adb, no owner task):
  - stream 48 kHz, burst 96, buffer 192, exclusive · low-latency · MMAP;
  - MIDI hand-off 1.1 ms on average (3.1 ms max), output latency 7.4–9.4 ms, 0 glitches;
  - the engine benchmark run on the phone: a full style with chords and melody takes 34–43 µs per 96-frame callback on average (83 µs max) of a 2,000 µs budget.
- No allocation on the audio path (tested with an allocation counter through whole style runs). Banks, sets and styles are swapped in with commands and freed off the audio thread.
- CI: the Android job installs CMake 3.31.6 and NDK 29 (the 0.6.0 run failed on the missing CMake).
- Not yet: maqam tuning and the instrument rack (M5, M6), a release APK on GitHub Releases.

## 0.6.0 — 2026-11-11 · native app, milestone M1 (first sound)
- **Midi Master is now a native Android app** (owner decisions, `docs/PLAN_MIDI_MASTER.md` §0). Kotlin + Jetpack Compose UI, C++17 engine on **Oboe** (LowLatency, Exclusive, float, native rate, LatencyTuner, ADPF hint) with **AMidi read inside the audio callback**, so a key press never passes through Java/Kotlin. minSdk 29, package `io.github.wael9912.midimaster`.
- M1 screen: the keyboard (auto-connects to the first USB MIDI device, reconnects on plug-in), an *Audio path* card (sample rate, burst, buffer, low-latency / exclusive / MMAP, output-latency estimate, MIDI hand-off avg/max, audio CPU peak, glitches, voices), volume, 8 test pads, all-notes-off. English + Arabic.
- Sound: a two-operator FM test electric piano with a 1 ms attack, 32 voices, sustain pedal (CC64), and a soft clip on the master in place of a look-ahead limiter.
- Engine core (`engine/core/`) builds and is tested on the desktop: first audible sample ≤ 1 ms after note-on at 44.1/48/96 kHz for every velocity and register, zero allocations on the audio path, release, sustain, voice stealing, sample bounds, MIDI parser (running status, real-time bytes, SysEx, split chunks), SPSC queue.
- The web app moved to `legacy-web/` as the frozen reference (its 453 tests still pass there). GitHub Pages was switched off and the repo renamed to `Wael9912/midi-master`. CI now runs the web tests, the engine tests and the APK build.
- Not yet tried on the phone with the YM-928. The owner will judge latency by ear once the app is complete; no OboeTester measurement.
- **Next chat: the whole app.** M2 (FluidSynth + FluidR3Mono, the ported built-in voices, SF2 / ORG import), M3 (the arranger in C++, tested against the JS fixtures), M4 (the main screen in Compose, Arabic + English, 8 setups).

## 0.5.1 — 2026-11-11
- **Renamed to Midi Master** (ميدي ماستر): title, home-screen name, start screen, install help, messages, one-file bundles (`dist/midi-master*.html`). Saved setups, banks and rhythm files carry over (the storage names did not change). The Sudanese rhythm *Daloka · Sayra* keeps its name.

## 0.5.0 — 2026-10-22
- **The screen rebuilt for a phone.** Two pickers at the top of the screen: *Rhythm* and *Right-hand sound*, each with ‹ › arrows to step and a tap on the name to open a full-screen list (`js/sheet.js`): search box, group headers, the current item marked, and a tap picks while the list stays open so several can be tried in a row; the rhythm list carries its own START/STOP. The keyboard is pinned to the bottom; the panels above it scroll if they must. Transport: INTRO · A · B · FILL · END on one row, START with the beat lights inside it, tempo beside it. Chord and transpose below; split point, left-hand sound, layer, setups under *More*. Two columns on a tablet, a short layout in landscape.
- **Your rhythm files come first.** Imported Yamaha styles head the rhythm list, grouped by folder (Settings → *Add a folder of rhythms* takes a whole folder; non-style files are skipped), then the ORG set, then the built-in Sudanese and Western sets, which can be hidden (*Show built-in rhythms*). Order and grouping in `js/catalog.js`.
- **Several SF2 banks at once.** Settings → *Add SF2 banks* / *Add a folder of banks*; each bank is listed with its sound count and a remove button, all are kept offline, and every bank's presets appear in the sound lists grouped by bank and GM family. Style voices take the first bank that has the GM program; drums take the first bank with a kit. A bank loaded by 0.4 is carried over. Program keys are now `sf2:<bank file>:<bank>:<program>`.
- **Rhythm-part sounds** (bass, chord, pad, phrase, drums, percussion) open the same list from Settings; picking a sound plays a short preview when nothing else is sounding.
- The built-in kit now covers the whole GM percussion map (toms, rides, timbales, agogo, cabasa, claves, triangle, guiro…), so an imported Yamaha or ORG rhythm played without a sound bank no longer turns every unknown stroke into a muffled tom.
- Fix: a held key in the chord zone did not light up (the zone colour painted over the key colour).

## 0.4.0 — 2026-10-20
- **ORG 24 / Music Studio `.Set` import** (`js/orgset.js` + `js/orgsampler.js`): the format was reverse-engineered from the owner's `Motaso.Set` (v1.2.8) and a Sofeh sample set (v1.4.6). Daloka reads the set's sampled instruments (16-bit PCM multisamples with root notes, loops and tuning) and plays them as voices and as the rhythm's tracks, and reads the rhythm (track records, patterns of 24-byte note rows per part, the part table) into a style: Intro 1 → intro, Variation 1/2 → A/B, Fill 1/2 → fills, Variation 3/4 as a second style. Settings → *ORG 24 set*; the set is kept in IndexedDB. `docs/CONTENT.md` has the byte layout.
- Unknown so far: the set's tempo (not found in the file; default ♩. 110, adjust by hand), the Wave (audio-loop) track, the rhythm's private percussion sounds (the Percussion track plays the best-fitting kit of the set), per-instrument envelopes.

## 0.3.1 — 2026-10-20
- The style picker accepts `.set` / `.mid` too and sniffs the real format: a Yamaha file under any name imports; an ORG 24 or Korg file is named as such in the error instead of a generic failure.

## 0.3.0 — 2026-10-20
- **Yamaha style import** (`js/sty.js`): any PSR / Tyros / Genos style file (.sty, .prs, .sst; SFF1 and SFF2) plays as a Daloka style — SMF0 sections by marker (Intro, Main A/B, Fill In AA/BB, Ending; Main C/D + Fill CC/DD become a second "(C/D)" style), CASM Ctab for the source chord and the transposition table, GM program changes on the part channels (chord 2 / phrase 2 on channels 6 / 7). Settings → *Import Yamaha styles*; files persist in IndexedDB; a "Yamaha styles" group on the main screen.
- ORG 24 (Sofeh) `.Set` files were examined and are a closed format (own binary, rhythms in a private block, no MIDI inside); they are not supported. Details in `docs/CONTENT.md`.
- Fix: the self-update reload from 0.2.1 also fired on a first visit; it now only reloads when an older worker was in control.

## 0.2.1 — 2026-10-20
- Updates reach the phone: a new build reloads the page once as soon as its service worker takes over, and the install fetch bypasses the HTTP cache; the version is shown on the start screen.

## 0.2.0 — 2026-10-20
- Sudanese set rebuilt from published descriptions (`docs/CONTENT.md` lists the sources): Tum Tum as the triple 6/8 with the «dum tak dum, two on the mambo» figure and claps in 3 against 2; Daloka · Sayra 4/4; Mardoum fast 6/8; Jarari slow 6/8; Karachi 2/4 starting on tak; Dalib with the tambour; Haqiba with the riq. Western: Pop, Rock, Ballad, Reggae, Slow 6/8.
- Drum map moved to GM numbers with the three bangaz (dum 63, tak 60, mambo 64), kashkoush 70, shatam 76, riq 54; a GM SoundFont now plays the right family of sound; the built-in kit synthesises the same numbers.
- Simpler screen: rhythms grouped Sudanese / Western, one big START, INTRO · A · B · FILL · END, tempo shown as ♩. for 6/8, right-hand sound and chord up front, everything else under "More"; a one-line hint under the keys; a first-run toast.
- Install: an **Install app** button in the top bar (uses the browser prompt, or shows the Chrome steps); manifest `id` / `display_override`.
- Screen stays on while the app is open (Wake Lock, toggle in Settings); audio, MIDI and wake lock re-arm on return to the app.
- Stability: the sequencer timer runs in a Worker (immune to tab-timer throttling), look-ahead 200 ms, 28-voice cap.
- Key feel: native sample rate (no resampler on Android), faster attacks on strings / sax / brass / accordion / flute, a gentler velocity curve, on-screen keys looked up from a map.

## 0.1.0 — 2026-10-20
- First build as a browser app (PWA): Web MIDI input, on-screen keys, built-in synth + Sudanese percussion kit, SF2 import, sequencer with intro / main A-B / fill A-B / ending / sync start, chord-following bass/chord/pad/phrase, 10 styles (Tum Tum, Daloka, Sayra, Haqiba, Mardoum, Pop, Rock, Ballad, Reggae, 6/8), 8 setups, Arabic/English, offline cache.
