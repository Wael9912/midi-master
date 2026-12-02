# Credits and licenses

| File | Source | License |
| --- | --- | --- |
| Native engine (`engine/`), app (`app/`) | Written for this project | GPL-3.0-only |
| [Oboe](https://github.com/google/oboe) 1.9.3 (linked from Maven, `com.google.oboe:oboe`) | Google | Apache-2.0 |
| AndroidX, Jetpack Compose, Kotlin stdlib (linked from Maven) | Google, JetBrains | Apache-2.0 |
| Gradle wrapper (`gradlew`, `gradle/wrapper/`) | Gradle Inc. | Apache-2.0 |
| Reference web app (`legacy-web/`), built-in sounds (`legacy-web/js/synth.js`, ported to `engine/core/builtin.cpp`) | Synthesised in code, no samples | GPL-3.0-only (code) |
| `app/src/main/assets/FluidR3Mono_GM.sf3` (v2.312, 14.5 MB; from MuseScore 2.3.2 `share/sound/`) | Frank Wen (FluidR3 GM), mono version by Michael Cowgill; Temple Blocks by Ethan Winer; Drumline Percussion by Michael Schorsch | MIT (text in `app/src/main/assets/licenses/NOTICES.txt`) |
| Built-in styles (`legacy-web/js/styles.js`, exported to `app/src/main/assets/styles.json`) | Written for this project from published descriptions of each rhythm (sources listed in `docs/CONTENT.md`); no pattern was copied from a commercial style file | CC BY-SA 4.0 |
| `legacy-web/icons/*.png`, app icon | Drawn for this project | CC BY-SA 4.0 |
| `app/src/main/assets/GeneralUser-GS.sf2` (v2.0.3, 32 MB; github.com/mrbumpy409/GeneralUser-GS) | S. Christian Collins | GeneralUser GS License v2.0: free use, modification and redistribution, also in software (text in `NOTICES.txt`) |
| `app/src/main/assets/MidiMasterSounds.sf2` (20 MB), built by `tools/sfbuild/build_bank.py` from `tools/sfbuild/midimaster_sounds.json` | the samples below; bank programming written for this project | samples CC0 1.0; the bank GPL-3.0-only |
| · Oud (17 notes, G#2–F4) | Freesound #160461 "Oud.wav" (uploader account since deleted), taken from the site's high-quality preview; notes cut and pitch-measured by `tools/sfbuild/split_notes.py` | CC0 1.0 |
| · Tambour (lyre): 10 strings, finger and nail plucks | "Cithara barbarica" (github.com/sfzinstruments/cithara-barbarica) | CC0 1.0 |
| · Accordion (17 notes, looped) | FreePats "Button Accordion HN" 2024-03-29: a Hohner accordion recorded by Jeff Stauffer, bank by michael02022 (freepats.zenvoid.org) | CC0 1.0 |
| · Violin, arco with vibrato, f (15 samples) | VSCO-2 Community Edition, Solo Violin "Arco Vib" (Versilian Studios, github.com/sgossner/VSCO-2-CE) | CC0 1.0 |
| · Arabic percussion kit: darbuka (dum, tak, ka, slap, snap), frame drum (daf / bendir), tambourine (riq), finger cymbals (sagat) | VCSL, the Versilian Community Sample Library (github.com/sgossner/VCSL) | CC0 1.0 |
| `app/src/main/assets/iqaat_styles.json`, made by `tools/iqaat/make_iqaat.py` | The traditional dum / tak cycles of 13 iqa'at as published by rythm.organology.net, Wikipedia ("Maqsoum", "Baladi", "Dumbek rhythms"), Maqam World and D. Buley (Laurentian University); written out for this project | CC BY-SA 4.0 (the cycles themselves are traditional) |
| `app/src/main/assets/mma_styles.json`, rendered by `tools/mma2style/mma2style.py` | The groove library of MMA, Musical MIDI Accompaniment 25.05.0 (`lib/stdlib`), by Bob van der Poel and contributors (mellowood.ca/mma). The Casio-, Zoom- and Yamaha-derived files of MMA are left out. | GPL-2.0-or-later (distributed here under GPL-3.0) |
| Human drum fills inside `mma_styles.json` (where a groove has no fill of its own), via `tools/gmd/gmd_fills.py` | Groove MIDI Dataset v1.0.0, Google LLC (Gillick, Roberts, Engel, Ilievski, Bamman, ICML 2019; magenta.tensorflow.org/datasets/groove); TD-11 notes mapped to General MIDI, modified (placed into the styles) | CC BY 4.0 |

Every sample added to a bundled bank needs a row here with its origin and license (own recording, CC0, CC-BY, …).

The app shows `app/src/main/assets/licenses/NOTICES.txt` under Settings → About → Licences. It holds the credits above, the FluidR3Mono MIT notice, the GeneralUser GS licence, the CC BY 4.0 attribution of the Groove MIDI Dataset, the Apache-2.0 licence (Oboe, AndroidX, Compose, Kotlin) and the GPL-3.0 text.

Not included, on purpose (licence unclear or not free): the "Arabic / Persian / Middle East / Oriental" SF2 banks on Musical-Artifacts (they come from keyboard sound sets), the Freesound "Arabic Oud" pack 30959 (a Yamaha Motif sound), QanunDrOz.sf2 (no licence stated), Pianobook packs, Timbres of Heaven, Arachno, SGM, and Yamaha's own style packs. Players may import such files for their own use; the app never ships them.

The SoundFont player (`engine/core/sf2*.cpp`) is written for this project from the SoundFont 2.04 specification; no FluidSynth code is used. Its attenuation scaling (×0.4) follows FluidSynth's documented behaviour, the player the bank was voiced for.
