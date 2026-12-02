// SPDX-License-Identifier: GPL-3.0-only
// Copyright (C) 2026 Wael Abdalla — Midi Master
//
// The arranger: everything that happens between a key press and the speaker, on the audio thread.
//  • the player's keys (USB keyboard via AMidi, or the screen) → whole keyboard or split, chord zone (or chords from
//    every key), layer, transpose, octave, touch (the logic of legacy-web/js/app.js noteOn / noteOff, extended);
//  • the chord detector feeding the style sequencer, which runs in the same callback with no look-ahead;
//  • 16 channels, each playing a program from one of three instruments (built-in, SF2 bank, ORG set);
//  • each channel mixes into its own block, then gets the player's "Edit sound" changes (part_fx.h: filter, bass,
//    treble, volume, pan; pitch, vibrato and envelope through ChannelState), then the buses (keys 0–1, style 2–8,
//    drums 9–10), the reverb and chorus sends, master gain and the soft clip.
// The UI talks to it only through Command (an SPSC queue in AudioEngine) and reads its state from atomics. Resources
// (banks, sets, styles) arrive as pointers built on a worker thread; replaced ones are handed back through retired()
// so they are freed off the audio thread.
#pragma once
#include <atomic>
#include <cstdint>

#include "builtin.h"
#include "chord.h"
#include "midi_parser.h"
#include "org_sampler.h"
#include "part_fx.h"
#include "reverb.h"
#include "sequencer.h"
#include "sf2_synth.h"
#include "spsc_queue.h"
#include "style.h"

namespace mm {

struct Program {
    enum Kind : uint8_t { Builtin = 0, Kit = 1, Sf2 = 2, Org = 3 };
    uint8_t kind = Builtin;
    int16_t index = 0;   // built-in preset / ORG instrument / SF2 bank slot
    int16_t bank = 0;    // SF2 bank number (128 = kits)
    int16_t program = 0;
    int16_t preset = -1;  // resolved SF2 preset index (audio thread)
};

struct Command {
    enum Kind : uint8_t {
        KeyOn, KeyOff,    // a = note, b = velocity: the player's keys
        Sustain,          // a = down
        Bend,             // f = semitones
        Panic,            // every note off, held keys forgotten
        SetProgram,       // a = channel, b = kind, c = index, d = (bank << 8) | program
        Preview,          // a = channel, b = note: a short note when nothing else sounds
        AddBank,          // a = slot, p = Sf2Bank*
        RemoveBank,       // a = slot
        SetOrg,           // p = OrgSet* (nullptr removes)
        SetStyle,         // p = Style*
        Start,            // a = intro
        Stop, Fill,       // Fill: a = target variation (-1 = stay)
        Variation,        // a = 0 (A) / 1 (B)
        Ending,
        Sync,             // a = armed
        Tempo,            // a = bpm
        Split, Transpose, ChordMode, LowerOn, Layer,  // a
        MuteMask,         // a = low 32 bits, b = high 32 bits
        Bus,              // a = 0 keys / 1 style / 2 drums / 3 master, f = gain
        ReverbLevel,      // f = 0..1
        Tone,             // a = channel, b = ToneParam, f = value ("Edit sound")
        ToneReset,        // a = channel
        KeyMode,          // a = 0 split / 1 whole keyboard (every key plays the right-hand sound)
        Chords,           // a = 1: the rhythm follows the chords (left hand, or every key in whole mode); 0 = rhythm only
        LearnSplit,       // a = 1: the next key pressed becomes the split point (it does not sound)
        ChorusLevel,      // f = 0..1
        ScaleTune,        // a = pitch class 0..11 (−1 = all back to 0), f = cents: the Arabic scale (quarter tones)
        FallbackKit,      // a = SF2 bank slot (−1 = none), d = (bank << 8) | program: plays the drum notes the channel's kit lacks
        Output,           // f = 0..2: Midi Master's own volume (glides): up to 1 after the soft clip, above 1 drives into it
    };
    uint8_t kind = KeyOn;
    int32_t a = 0, b = 0, c = 0, d = 0;
    float f = 0.f;
    void* p = nullptr;
};

struct Retired {
    enum Kind : uint8_t { Bank, Org, Style } kind;
    void* p;
};

class Arranger final : public SequencerSink {
public:
    static constexpr int kBanks = 16;

    Arranger();
    void prepare(float sampleRate);  // not on the audio thread; keeps programs, styles and settings
    void command(const Command& c);
    void handleMidi(const MidiMessage& m);
    void handleMidiBytes(const uint8_t* b, size_t n) {
        parser_.feed(b, n, [this](const MidiMessage& m) { handleMidi(m); });
    }
    void render(float* stereo, int frames);  // interleaved stereo, overwrites
    bool retired(Retired& out) { return retired_.pop(out); }

    // State for the UI (written by the audio thread).
    std::atomic<uint32_t> held[4];
    std::atomic<int> chordState{0};      // 0 = none, else (root + 1) | type << 8
    std::atomic<int> transportState{0};  // playing | part << 1 | pending << 4 | (pendingVariation + 1) << 6 | variation << 8 | sync << 9
    std::atomic<float> beats{0.f};       // beats since the current part started
    std::atomic<int> tempoState{120};
    std::atomic<int> voicesState{0};
    std::atomic<int> splitState{54};     // changes when the split was learned from a key
    std::atomic<int> learnState{0};      // 1 while waiting for the split key

    // SequencerSink
    void seqNote(int channel, int note, int velocity, double at, double durFrames) override;

    // For tests.
    const Sequencer& sequencer() const { return seq_; }
    int64_t now() const { return now_; }
    const Program& program(int ch) const { return programs_[ch]; }
    const mm::Tone& tone(int ch) const { return tone_[ch]; }
    int split() const { return split_; }
    const ChannelState& channel(int ch) const { return chan_[ch]; }

private:
    void keyOn(int note, int vel);
    void keyOff(int note);
    void engineOn(int ch, int note, int vel, float cents = 0.f);
    void engineOff(int ch, int note);
    void sustain(int ch, bool down);
    void allOff(int ch, bool fast);
    void scheduleOff(int ch, int note, int64_t at);
    bool flushOff(int ch, int note);
    void resolveProgram(int ch);
    void retire(Retired::Kind k, void* p);
    void publish();
    static int busOf(int ch) { return ch <= 1 ? 0 : (ch == 9 || ch == 10) ? 2 : 1; }
    static bool isDrum(int ch) { return ch == 9 || ch == 10; }
    static float defaultReverb(int ch) { return ch <= 1 ? 0.12f : isDrum(ch) ? 0.05f : 0.1f; }
    void applyGains();
    void applyTone(int ch);
    void updatePitch(int n);
    void detectFromKeys();

    float sr_ = 48000.f;
    int64_t now_ = 0;
    ChannelState chan_[16];
    Program programs_[16];
    Program fallbackKit_;  // kind Sf2 when set
    Sf2Bank* banks_[kBanks] = {};
    const OrgSet* org_ = nullptr;
    const Style* style_ = nullptr;
    BuiltinSynth builtin_;
    Sf2Synth sf2_;
    OrgSampler orgSampler_;
    Sequencer seq_;
    Reverb reverb_;
    MidiParser parser_;
    SpscQueue<Retired, 64> retired_;

    // keyboard
    int split_ = 54, transpose_ = 0;
    bool oneFinger_ = false, lowerOn_ = false, layer_ = false;
    bool whole_ = false;   // every key plays the right-hand sound
    bool chords_ = true;   // the rhythm follows the chords
    bool learnSplit_ = false;
    uint8_t heldMask_[128] = {};  // bit 0 upper, bit 1 lower / layer, bit 2 key down
    int8_t heldNote_[2][128] = {};  // the note that sounds on channel 0 / 1 (transpose and octave applied at key-on)
    bool chordZone_[128] = {};
    bool kbSustain_ = false;
    float bendNorm_ = 0.f;   // −1..1 from the wheel (or the screen), scaled by each part's bend range
    float modWheel_ = 0.f;   // 0..1: vibrato on the player's hands
    float expression_ = 1.f; // CC 11 on the player's hands
    float scale_[12] = {};   // cents per pitch class of the key pressed (before transpose), the player's hands only

    // "Edit sound"
    mm::Tone tone_[16];
    PartFx fx_[16];
    float vibPhase_[16] = {};
    int64_t vibAge_[16] = {};  // frames since the channel's last note-on (the vibrato delay)

    // pending note-offs of sequencer / preview notes
    struct Off {
        int64_t at;
        uint8_t ch, note;
    };
    static constexpr int kMaxOffs = 512;
    Off offs_[kMaxOffs];
    int nOffs_ = 0;

    float bus_[4] = {0.8f, 0.8f, 0.8f, 0.9f};
    float output_ = 1.f, outputNow_ = 1.f;  // the app's own volume (OwnVolume.kt): target and the gliding value
    float reverbLevel_ = 0.5f, chorusLevel_ = 0.6f;
    Chorus chorus_;
    int chorusTail_ = 0;  // frames the chorus keeps running after its send went quiet
    float mixL_[kBlock], mixR_[kBlock], mixRev_[kBlock], mixCho_[kBlock];
    float chL_[16][kBlock], chR_[16][kBlock], chS_[16][kBlock];
    MixBus buses_[16];
};

}  // namespace mm
