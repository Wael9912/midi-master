// SPDX-License-Identifier: GPL-3.0-only
// Copyright (C) 2026 Wael Abdalla — Midi Master
#include "arranger.h"

#include <cmath>
#include <cstring>

namespace mm {

Arranger::Arranger() {
    for (auto& h : held) h.store(0);
    for (int ch = 0; ch < 16; ++ch) {
        programs_[ch].kind = (ch == 9 || ch == 10) ? Program::Kit : Program::Builtin;
        programs_[ch].index = 0;
        chan_[ch].keyPart = ch <= 1;
        tone_[ch].reset(defaultReverb(ch));
        chan_[ch].reverb = tone_[ch].v[kToneReverb];
        buses_[ch] = MixBus{chL_[ch], chR_[ch], chS_[ch], kBlock};
    }
    applyGains();
}

void Arranger::prepare(float sampleRate) {
    sr_ = sampleRate > 0 ? sampleRate : 48000.f;
    builtin_.prepare(sr_, chan_);
    sf2_.prepare(sr_, chan_);
    orgSampler_.prepare(sr_, chan_);
    orgSampler_.setSet(org_);
    seq_.setSampleRate(sr_);
    seq_.stop();
    reverb_.prepare(sr_);
    chorus_.prepare(sr_);
    for (int ch = 0; ch < 16; ++ch) {
        fx_[ch].prepare(sr_);
        applyTone(ch);
        vibPhase_[ch] = 0.f;
        vibAge_[ch] = 0;
    }
    nOffs_ = 0;
    parser_.reset();
    std::memset(heldMask_, 0, sizeof heldMask_);
    std::memset(chordZone_, 0, sizeof chordZone_);
    publish();
}

void Arranger::applyGains() {
    for (int ch = 0; ch < 16; ++ch) chan_[ch].gain = bus_[busOf(ch)] * (ch <= 1 ? expression_ : 1.f);
}

void Arranger::applyTone(int ch) {
    const mm::Tone& t = tone_[ch];
    ChannelState& cs = chan_[ch];
    cs.reverb = t.v[kToneReverb];
    cs.attackMul = t.attackMul();
    cs.attackAdd = t.attackAdd();
    cs.decayMul = t.decayMul();
    cs.releaseMul = t.releaseMul();
    fx_[ch].set(t);
}

// Once per block: bend wheel (the player's hands), fine tune and vibrato as one pitch factor per channel.
void Arranger::updatePitch(int n) {
    for (int ch = 0; ch < 16; ++ch) {
        const mm::Tone& t = tone_[ch];
        float cents = t.v[kToneTune];
        if (ch <= 1) cents += bendNorm_ * t.v[kToneBendRange] * 100.f;
        float depth = 0.f;
        if (t.v[kToneVibDepth] > 0.f) {
            const float since = static_cast<float>(vibAge_[ch]) / sr_ - t.v[kToneVibDelay];
            const float ramp = since <= 0.f ? 0.f : since >= 0.3f ? 1.f : since / 0.3f;
            depth = t.v[kToneVibDepth] * ramp;
        }
        if (ch <= 1) depth += modWheel_ * 50.f;
        if (depth > 0.f) {
            cents += depth * sineFast(vibPhase_[ch]);
            vibPhase_[ch] += t.v[kToneVibRate] * static_cast<float>(n) / sr_;
            if (vibPhase_[ch] >= 1.f) vibPhase_[ch] -= std::floor(vibPhase_[ch]);
        }
        vibAge_[ch] += n;
        chan_[ch].bend = cents == 0.f ? 1.f : std::exp2(cents * (1.f / 1200.f));
    }
}

void Arranger::retire(Retired::Kind k, void* p) {
    if (!p) return;
    // The queue holds 64; the UI drains it every 250 ms. A full queue leaks rather than frees on this thread.
    retired_.push(Retired{k, p});
}

void Arranger::resolveProgram(int ch) {
    if (ch < 0) {  // the fallback kit
        Program& f = fallbackKit_;
        f.preset = -1;
        if (f.kind == Program::Sf2 && f.index >= 0 && f.index < kBanks && banks_[f.index]) f.preset = static_cast<int16_t>(banks_[f.index]->findPreset(f.bank, f.program));
        return;
    }
    Program& p = programs_[ch];
    p.preset = -1;
    if (p.kind == Program::Sf2 && p.index >= 0 && p.index < kBanks && banks_[p.index])
        p.preset = static_cast<int16_t>(banks_[p.index]->findPreset(p.bank, p.program));
}

// ───────────────────────── commands ─────────────────────────

void Arranger::command(const Command& c) {
    switch (c.kind) {
        case Command::KeyOn: keyOn(c.a, c.b); break;
        case Command::KeyOff: keyOff(c.a); break;
        case Command::Sustain:
            kbSustain_ = c.a != 0;
            sustain(0, kbSustain_);
            sustain(1, kbSustain_);
            break;
        case Command::Bend:  // f = −1..1, scaled by the part's bend range
            bendNorm_ = c.f < -1.f ? -1.f : c.f > 1.f ? 1.f : c.f;
            break;
        case Command::Panic:
            allOff(-1, true);
            nOffs_ = 0;
            std::memset(heldMask_, 0, sizeof heldMask_);
            std::memset(chordZone_, 0, sizeof chordZone_);
            kbSustain_ = false;
            for (auto& cs : chan_) cs.sustain = false;
            break;
        case Command::SetProgram: {
            if (c.a < 0 || c.a > 15) break;
            Program& p = programs_[c.a];
            p.kind = static_cast<uint8_t>(c.b);
            p.index = static_cast<int16_t>(c.c);
            p.bank = static_cast<int16_t>((c.d >> 8) & 0xFFFF);
            p.program = static_cast<int16_t>(c.d & 0xFF);
            resolveProgram(c.a);
            break;
        }
        case Command::Preview:
            if (!seq_.playing() && c.a >= 0 && c.a < 16) {
                for (int n = 0; n < 128; ++n)
                    if (heldMask_[n]) return;  // the player is playing: no preview
                seqNote(c.a, c.b, 96, static_cast<double>(now_), 0.6 * sr_);
            }
            break;
        case Command::AddBank:
            if (c.a < 0 || c.a >= kBanks) { retire(Retired::Bank, c.p); break; }
            if (banks_[c.a]) {
                sf2_.killBank(banks_[c.a]);
                retire(Retired::Bank, banks_[c.a]);
            }
            banks_[c.a] = static_cast<Sf2Bank*>(c.p);
            for (int ch = -1; ch < 16; ++ch) resolveProgram(ch);
            break;
        case Command::RemoveBank:
            if (c.a < 0 || c.a >= kBanks || !banks_[c.a]) break;
            sf2_.killBank(banks_[c.a]);
            retire(Retired::Bank, banks_[c.a]);
            banks_[c.a] = nullptr;
            for (int ch = -1; ch < 16; ++ch) resolveProgram(ch);
            break;
        case Command::SetOrg:
            if (org_ != c.p) {
                orgSampler_.setSet(static_cast<const OrgSet*>(c.p));
                retire(Retired::Org, const_cast<OrgSet*>(org_));
                org_ = static_cast<const OrgSet*>(c.p);
            }
            break;
        case Command::SetStyle: {
            const Style* old = style_;
            const bool was = seq_.playing();
            if (was) { allOff(-2, false); nOffs_ = 0; }
            style_ = static_cast<const Style*>(c.p);
            seq_.setStyle(style_, now_);
            if (old != style_) retire(Retired::Style, const_cast<Style*>(old));
            break;
        }
        case Command::Start:
            if (!seq_.playing()) seq_.start(c.a != 0, now_);
            break;
        case Command::Stop:
            if (seq_.playing()) {
                seq_.stop();
                for (int i = 0; i < nOffs_; ++i) engineOff(offs_[i].ch, offs_[i].note);
                nOffs_ = 0;
                allOff(-2, false);
            }
            break;
        case Command::Fill: seq_.fill(c.a); break;
        case Command::Variation: seq_.setVariation(c.a); break;
        case Command::Ending: seq_.ending(); break;
        case Command::Sync: seq_.armSync(c.a != 0); break;
        case Command::Tempo: seq_.setTempo(c.a, now_); break;
        case Command::Split: split_ = c.a; break;
        case Command::Transpose: transpose_ = c.a; break;
        case Command::ChordMode: oneFinger_ = c.a != 0; break;
        case Command::LowerOn: lowerOn_ = c.a != 0; break;
        case Command::Layer: layer_ = c.a != 0; break;
        case Command::MuteMask:
            seq_.setMuteMask(static_cast<uint32_t>(c.a) | (static_cast<uint64_t>(static_cast<uint32_t>(c.b)) << 32));
            break;
        case Command::Bus:
            if (c.a >= 0 && c.a < 4) bus_[c.a] = c.f < 0 ? 0 : c.f > 1.5f ? 1.5f : c.f;
            applyGains();
            break;
        case Command::Output: output_ = c.f < 0 ? 0 : c.f > 2 ? 2 : c.f; break;
        case Command::ReverbLevel: reverbLevel_ = c.f < 0 ? 0 : c.f > 1 ? 1 : c.f; break;
        case Command::ChorusLevel: chorusLevel_ = c.f < 0 ? 0 : c.f > 1 ? 1 : c.f; break;
        case Command::Tone:
            if (c.a < 0 || c.a > 15 || c.b < 0 || c.b >= kToneCount) break;
            tone_[c.a].v[c.b] = mm::Tone::clampParam(c.b, c.f);
            applyTone(c.a);
            break;
        case Command::ToneReset:
            if (c.a < 0 || c.a > 15) break;
            tone_[c.a].reset(defaultReverb(c.a));
            applyTone(c.a);
            break;
        case Command::KeyMode:
            if (whole_ != (c.a != 0)) {
                // Keys held across the change would end on the wrong part: let them go first.
                for (int n = 0; n < 128; ++n)
                    if (heldMask_[n]) keyOff(n);
                whole_ = c.a != 0;
            }
            break;
        case Command::Chords:
            chords_ = c.a != 0;
            seq_.setRhythmOnly(!chords_);
            break;
        case Command::LearnSplit: learnSplit_ = c.a != 0; break;
        case Command::FallbackKit:
            fallbackKit_.kind = c.a >= 0 ? Program::Sf2 : Program::Builtin;
            fallbackKit_.index = static_cast<int16_t>(c.a);
            fallbackKit_.bank = static_cast<int16_t>((c.d >> 8) & 0xFFFF);
            fallbackKit_.program = static_cast<int16_t>(c.d & 0xFF);
            resolveProgram(-1);
            break;
        case Command::ScaleTune:
            if (c.a < 0) { for (float& x : scale_) x = 0.f; break; }
            if (c.a < 12) scale_[c.a] = c.f < -100.f ? -100.f : c.f > 100.f ? 100.f : c.f;
            break;
    }
}

void Arranger::handleMidi(const MidiMessage& m) {
    switch (m.type()) {
        case 0x90: if (m.data2 > 0) keyOn(m.data1, m.data2); else keyOff(m.data1); break;
        case 0x80: keyOff(m.data1); break;
        case 0xB0:
            if (m.data1 == 64) { kbSustain_ = m.data2 >= 64; sustain(0, kbSustain_); sustain(1, kbSustain_); }
            else if (m.data1 == 1) modWheel_ = static_cast<float>(m.data2) / 127.f;
            else if (m.data1 == 11) { expression_ = static_cast<float>(m.data2) / 127.f; expression_ *= expression_; applyGains(); }
            else if (m.data1 == 121) { modWheel_ = 0.f; expression_ = 1.f; bendNorm_ = 0.f; applyGains(); }
            else if (m.data1 == 120 || m.data1 == 123) { Command c; c.kind = Command::Panic; command(c); }
            break;
        case 0xE0: {
            const int v = (m.data2 << 7) | m.data1;
            bendNorm_ = (static_cast<float>(v) - 8192.f) / 8192.f;
            break;
        }
        default: break;  // program changes from the keyboard's own panel are ignored
    }
}

// ───────────────────────── the player's keys ─────────────────────────

// Whole keyboard: every key plays the right-hand sound (and the layer); with chords on, the rhythm follows chords
// played anywhere (detectFullKeyboard). Split: the keys below the split point are the chord zone; they sound with the
// left-hand sound when "left hand also sounds" is on, and always when chords are off (then they are just a second
// sound). The keys from the split point up play the right-hand sound (and the layer).
void Arranger::keyOn(int note, int vel) {
    if (note < 0 || note > 127) return;
    if (vel <= 0) { keyOff(note); return; }
    if (learnSplit_) {  // this key becomes the split point; it does not sound
        learnSplit_ = false;
        split_ = note < 24 ? 24 : note > 108 ? 108 : note;
        return;
    }
    if (heldMask_[note]) keyOff(note);
    uint8_t mask = 0;
    heldMask_[note] = 4;  // bit 2: the key is down (even when it sounds nothing)
    if (whole_) {
        mask |= 1;
        if (layer_) mask |= 2;
        if (chords_) detectFromKeys();
        if (seq_.syncArmed() && !seq_.playing()) seq_.start(false, now_);
    } else if (note < split_) {
        if (chords_) {
            chordZone_[note] = true;
            int notes[128], n = 0;
            for (int k = 0; k < 128; ++k)
                if (chordZone_[k]) notes[n++] = k;
            const Chord chord = detectChord(notes, n, oneFinger_);
            if (chord.valid()) seq_.setChord(chord);
        }
        if (seq_.syncArmed() && !seq_.playing()) seq_.start(false, now_);
        if (lowerOn_ || !chords_) mask |= 2;
    } else {
        mask |= 1;
        if (layer_) mask |= 2;
        if (!chords_ && seq_.syncArmed() && !seq_.playing()) seq_.start(false, now_);
    }
    heldMask_[note] = static_cast<uint8_t>(mask | 4);
    for (int ch = 0; ch < 2; ++ch) {
        if (!(mask & (1 << ch))) continue;
        int sound = note + transpose_ + 12 * static_cast<int>(std::lround(tone_[ch].v[kToneOctave]));
        sound = sound < 0 ? 0 : sound > 127 ? 127 : sound;
        heldNote_[ch][note] = static_cast<int8_t>(sound);
        engineOn(ch, sound, tone_[ch].touch(vel), scale_[note % 12]);
    }
}

void Arranger::keyOff(int note) {
    if (note < 0 || note > 127) return;
    chordZone_[note] = false;
    const uint8_t mask = heldMask_[note];
    if (mask & 1) engineOff(0, heldNote_[0][note]);
    if (mask & 2) engineOff(1, heldNote_[1][note]);
    heldMask_[note] = 0;
}

void Arranger::detectFromKeys() {
    int notes[128], n = 0;
    for (int k = 0; k < 128; ++k)
        if (heldMask_[k] & 4) notes[n++] = k;
    const Chord chord = detectFullKeyboard(notes, n);
    if (chord.valid()) seq_.setChord(chord);
}

// ───────────────────────── routing to the instruments ─────────────────────────

void Arranger::engineOn(int ch, int note, int vel, float cents) {
    if (note < 0 || note > 127) return;
    vibAge_[ch] = 0;
    const Program& p = programs_[ch];
    switch (p.kind) {
        case Program::Sf2:
            if (p.preset >= 0 && banks_[p.index]) {
                const int started = sf2_.noteOn(ch, note, vel, banks_[p.index], p.preset, cents);
                // A kit without this stroke (the Arabic kit has no kick or hi-hat): the standard kit plays it.
                const Program& f = fallbackKit_;
                if (started == 0 && isDrum(ch) && f.preset >= 0 && banks_[f.index] && !(f.index == p.index && f.preset == p.preset))
                    sf2_.noteOn(ch, note, vel, banks_[f.index], f.preset);
                return;
            }
            break;
        case Program::Org:
            if (org_ && p.index >= 0 && p.index < static_cast<int>(org_->instruments.size())) {
                orgSampler_.noteOn(ch, note, vel, p.index, cents);
                return;
            }
            break;
        case Program::Kit: builtin_.noteOn(ch, note, vel, -1); return;
        default: builtin_.noteOn(ch, note, vel, p.index, cents); return;
    }
    // A bank or set that is gone: the built-in lead / kit.
    builtin_.noteOn(ch, note, vel, (ch == 9 || ch == 10) ? -1 : 0, cents);
}

void Arranger::engineOff(int ch, int note) {
    builtin_.noteOff(ch, note);
    sf2_.noteOff(ch, note);
    orgSampler_.noteOff(ch, note);
}

void Arranger::sustain(int ch, bool down) {
    chan_[ch].sustain = down;
    if (down) return;
    builtin_.sustainUp(ch);
    sf2_.sustainUp(ch);
    orgSampler_.sustainUp(ch);
}

// ch = -1: every channel; -2: the style channels (everything but the player's 0–1).
void Arranger::allOff(int ch, bool fast) {
    if (ch == -2) {
        for (int c = 2; c < 16; ++c) allOff(c, fast);
        return;
    }
    builtin_.allOff(ch, fast);
    sf2_.allOff(ch, fast);
    orgSampler_.allOff(ch, fast);
}

void Arranger::scheduleOff(int ch, int note, int64_t at) {
    if (nOffs_ >= kMaxOffs) {  // full: end the oldest now
        engineOff(offs_[0].ch, offs_[0].note);
        offs_[0] = offs_[--nOffs_];
    }
    offs_[nOffs_++] = Off{at, static_cast<uint8_t>(ch), static_cast<uint8_t>(note)};
}

bool Arranger::flushOff(int ch, int note) {
    for (int i = 0; i < nOffs_; ++i)
        if (offs_[i].ch == ch && offs_[i].note == note) {
            engineOff(ch, note);
            offs_[i] = offs_[--nOffs_];
            return true;
        }
    return false;
}

void Arranger::seqNote(int channel, int note, int velocity, double at, double durFrames) {
    if (channel < 0 || channel > 15) return;
    if (!isDrum(channel)) note += 12 * static_cast<int>(std::lround(tone_[channel].v[kToneOctave]));
    if (note < 0 || note > 127) return;
    flushOff(channel, note);  // the same note again: end the previous one first, its off must not cut this one
    engineOn(channel, note, velocity);
    int64_t off = static_cast<int64_t>(std::llround(at + durFrames));
    if (off <= now_) off = now_ + 1;
    scheduleOff(channel, note, off);
}

// ───────────────────────── render ─────────────────────────

void Arranger::render(float* stereo, int frames) {
    int done = 0;
    while (done < frames) {
        const int n = frames - done < kBlock ? frames - done : kBlock;
        const int64_t end = now_ + n;
        for (int i = 0; i < nOffs_;) {
            if (offs_[i].at < end) {
                engineOff(offs_[i].ch, offs_[i].note);
                offs_[i] = offs_[--nOffs_];
            } else {
                ++i;
            }
        }
        seq_.process(now_, n, *this);
        updatePitch(n);
        for (int ch = 0; ch < 16; ++ch) {
            buses_[ch].frames = n;
            for (int f = 0; f < n; ++f) chL_[ch][f] = chR_[ch][f] = chS_[ch][f] = 0.f;
        }
        builtin_.render(buses_);
        sf2_.render(buses_);
        orgSampler_.render(buses_);
        for (int f = 0; f < n; ++f) mixL_[f] = mixR_[f] = mixRev_[f] = mixCho_[f] = 0.f;
        bool chorusIn = false;
        for (int ch = 0; ch < 16; ++ch) {
            float* l = chL_[ch];
            float* r = chR_[ch];
            const float* s = chS_[ch];
            fx_[ch].process(l, r, n);
            const float rv = tone_[ch].v[kToneReverb] * 0.5f, co = tone_[ch].v[kToneChorus] * 0.5f;
            const float vol = tone_[ch].v[kToneVolume];
            for (int f = 0; f < n; ++f) {
                mixL_[f] += l[f];
                mixR_[f] += r[f];
                mixRev_[f] += (l[f] + r[f]) * rv + s[f] * vol;
            }
            if (co > 0.f) {
                chorusIn = true;
                for (int f = 0; f < n; ++f) mixCho_[f] += (l[f] + r[f]) * co;
            }
        }
        if (chorusIn || chorusTail_ > 0) {
            chorusTail_ = chorusIn ? static_cast<int>(0.05f * sr_) : chorusTail_ - n;
            if (chorusLevel_ > 0.f) chorus_.process(mixCho_, mixL_, mixR_, n, chorusLevel_);
        }
        if (reverbLevel_ > 0.f) reverb_.process(mixRev_, mixL_, mixR_, n, reverbLevel_);
        const float master = bus_[3];
        float* out = stereo + 2 * done;
        // The app's own volume. Up to 1 it comes after the soft clip, so turning down never changes the sound, only its
        // level. Above 1 (up to +6 dB, to hold Midi Master's level when the phone's volume is turned down) it drives
        // the soft clip, which keeps the peaks under full scale with no look-ahead. It glides (≈ 10 ms) so a slider
        // or a side button never clicks.
        const float glide = 1.f - std::exp(-1.f / (0.01f * sr_));
        float g = outputNow_;
        const float target = output_;
        for (int f = 0; f < n; ++f) {
            g += (target - g) * glide;
            const float drive = master * (g > 1.f ? g : 1.f), post = g < 1.f ? g : 1.f;
            out[2 * f] = softClip(mixL_[f] * drive) * post;
            out[2 * f + 1] = softClip(mixR_[f] * drive) * post;
        }
        outputNow_ = std::fabs(g - target) < 1e-5f ? target : g;
        now_ = end;
        done += n;
    }
    publish();
}

void Arranger::publish() {
    uint32_t bits[4] = {0, 0, 0, 0};
    for (int n = 0; n < 128; ++n)
        if (heldMask_[n]) bits[n >> 5] |= 1u << (n & 31);
    for (int i = 0; i < 4; ++i) held[i].store(bits[i], std::memory_order_relaxed);
    const Chord& c = seq_.chord();
    chordState.store(c.valid() ? (c.root + 1) | (static_cast<int>(c.type) << 8) : 0, std::memory_order_relaxed);
    const int ts = (seq_.playing() ? 1 : 0) | (seq_.part() << 1) | (seq_.pending() << 4) | ((seq_.pendingVariation() + 1) << 6) |
                   (seq_.variation() << 8) | (seq_.syncArmed() ? 1 << 9 : 0);
    transportState.store(ts, std::memory_order_relaxed);
    beats.store(static_cast<float>(seq_.beatsAt(now_)), std::memory_order_relaxed);
    tempoState.store(seq_.tempo(), std::memory_order_relaxed);
    splitState.store(split_, std::memory_order_relaxed);
    learnState.store(learnSplit_ ? 1 : 0, std::memory_order_relaxed);
    voicesState.store(builtin_.activeVoices() + sf2_.activeVoices() + orgSampler_.activeVoices(), std::memory_order_relaxed);
}

}  // namespace mm
