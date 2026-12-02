// SPDX-License-Identifier: GPL-3.0-only
// Copyright (C) 2026 Wael Abdalla — Midi Master
//
// "Edit sound": the player's changes to one part (channel), whatever instrument plays it.
//  • Tone holds the values in the units the screen shows (volume, pan, octave, fine tune, brightness, resonance,
//    bass, treble, attack, decay, release, vibrato depth / speed / delay, reverb, chorus, touch, bend range).
//  • PartFx is the chain applied to the channel's mixed voices: a resonant low-pass ("brightness"), a bass shelf and
//    a treble shelf, then volume and pan. Every change glides over a few milliseconds, so turning a control while a
//    chord rings does not click. Bypassed stages cost nothing.
//  • Chorus is the shared stereo chorus on its own send (as the reverb).
// The envelope, octave, tune, vibrato, touch and bend changes are applied by the arranger and the instruments.
// Real-time safe: no allocation after prepare().
#pragma once
#include <cmath>
#include <vector>

#include "dsp.h"

namespace mm {

enum ToneParam : int {
    kToneVolume,     // 0..1.5, linear
    kTonePan,        // −1 (left) .. 1 (right)
    kToneOctave,     // −2..2
    kToneTune,       // cents, −100..100
    kToneCutoff,     // 0..1, 1 = open (the sound as it was made)
    kToneResonance,  // 0..1
    kToneBass,       // dB, −12..12
    kToneTreble,     // dB, −12..12
    kToneAttack,     // −1 (faster) .. 1 (slow swell)
    kToneDecay,      // −1..1
    kToneRelease,    // −1 (short) .. 1 (long)
    kToneVibDepth,   // cents, 0..100
    kToneVibRate,    // Hz, 1..10
    kToneVibDelay,   // seconds, 0..2
    kToneReverb,     // 0..1
    kToneChorus,     // 0..1
    kToneTouch,      // 0 normal, 1 soft (light keys play loud), 2 hard, 3 fixed
    kToneBendRange,  // semitones, 1..12
    kToneCount
};

struct Tone {
    float v[kToneCount];
    Tone() { reset(0.1f); }
    void reset(float reverb) {
        static const float kDefault[kToneCount] = {1, 0, 0, 0, 1, 0, 0, 0, 0, 0, 0, 0, 5.5f, 0.3f, 0.1f, 0, 0, 2};
        for (int i = 0; i < kToneCount; ++i) v[i] = kDefault[i];
        v[kToneReverb] = reverb;
    }
    static float clampParam(int p, float x) {
        static const float kLo[kToneCount] = {0, -1, -2, -100, 0, 0, -12, -12, -1, -1, -1, 0, 1, 0, 0, 0, 0, 1};
        static const float kHi[kToneCount] = {1.5f, 1, 2, 100, 1, 1, 12, 12, 1, 1, 1, 100, 10, 2, 1, 1, 3, 12};
        if (p < 0 || p >= kToneCount || !std::isfinite(x)) return 0;
        return x < kLo[p] ? kLo[p] : x > kHi[p] ? kHi[p] : x;
    }
    // Envelope factors for ChannelState.
    float attackMul() const { return v[kToneAttack] < 0 ? std::exp2(v[kToneAttack] * 4.f) : 1.f; }
    float attackAdd() const { return v[kToneAttack] > 0 ? v[kToneAttack] * v[kToneAttack] * 2.f : 0.f; }
    float decayMul() const { return std::exp2(v[kToneDecay] * 3.f); }
    float releaseMul() const { return std::exp2(v[kToneRelease] * 3.f); }
    // Velocity after the touch curve.
    int touch(int vel) const {
        if (vel <= 0) return vel;
        const int mode = static_cast<int>(v[kToneTouch] + 0.5f);
        if (mode == 3) return 100;
        if (mode == 0) return vel;
        const float x = static_cast<float>(vel > 127 ? 127 : vel) / 127.f;
        const float y = std::pow(x, mode == 1 ? 0.55f : 1.7f);
        const int out = static_cast<int>(y * 127.f + 0.5f);
        return out < 1 ? 1 : out > 127 ? 127 : out;
    }
};

class PartFx {
public:
    void prepare(float sampleRate) {
        sr_ = sampleRate > 0 ? sampleRate : 48000.f;
        cutoff_ = 1.f;
        q_ = 0.f;
        bass_ = treble_ = 0.f;
        lpOn_ = loOn_ = hiOn_ = false;
        for (Biquad* b : {&lpL_, &lpR_, &loL_, &loR_, &hiL_, &hiR_}) b->reset();
        gl_ = gr_ = targetL_ = targetR_ = 1.f;
        dirty_ = true;
    }
    void set(const Tone& t) {
        tCutoff_ = t.v[kToneCutoff];
        tQ_ = t.v[kToneResonance];
        tBass_ = t.v[kToneBass];
        tTreble_ = t.v[kToneTreble];
        const float vol = t.v[kToneVolume], pan = t.v[kTonePan];
        const float th = (pan + 1.f) * 0.25f * kPi;  // equal power, centre = 1 on both sides
        targetL_ = vol * std::fmin(1.f, std::cos(th) * 1.41421356f);
        targetR_ = vol * std::fmin(1.f, std::sin(th) * 1.41421356f);
        dirty_ = true;
    }
    bool neutral() const { return !lpOn_ && !loOn_ && !hiOn_ && gl_ == 1.f && gr_ == 1.f && !dirty_; }

    // In place on one channel's block (n ≤ kBlock).
    void process(float* l, float* r, int n) {
        if (dirty_) glide(n);
        if (lpOn_)
            for (int f = 0; f < n; ++f) { l[f] = lpL_.process(l[f]) * lpGain_; r[f] = lpR_.process(r[f]) * lpGain_; }
        if (loOn_)
            for (int f = 0; f < n; ++f) { l[f] = loL_.process(l[f]); r[f] = loR_.process(r[f]); }
        if (hiOn_)
            for (int f = 0; f < n; ++f) { l[f] = hiL_.process(l[f]); r[f] = hiR_.process(r[f]); }
        if (gl_ != targetL_ || gr_ != targetR_) {
            const float dl = (targetL_ - gl_) / static_cast<float>(n), dr = (targetR_ - gr_) / static_cast<float>(n);
            for (int f = 0; f < n; ++f) { gl_ += dl; gr_ += dr; l[f] *= gl_; r[f] *= gr_; }
            gl_ = targetL_;
            gr_ = targetR_;
        } else if (gl_ != 1.f || gr_ != 1.f) {
            for (int f = 0; f < n; ++f) { l[f] *= gl_; r[f] *= gr_; }
        }
        // A filter ringing out on silence must not crawl into denormals.
        for (Biquad* b : {&lpL_, &lpR_, &loL_, &loR_, &hiL_, &hiR_}) {
            if (std::fabs(b->z1) < 1e-15f) b->z1 = 0.f;
            if (std::fabs(b->z2) < 1e-15f) b->z2 = 0.f;
        }
    }

private:
    static float approach(float cur, float target, float step) {
        return std::fabs(target - cur) <= step ? target : cur + (target > cur ? step : -step);
    }
    void glide(int n) {
        // ~25 ms from one end of a control to the other.
        const float step = static_cast<float>(n) / (0.025f * sr_);
        cutoff_ = approach(cutoff_, tCutoff_, step);
        q_ = approach(q_, tQ_, step);
        bass_ = approach(bass_, tBass_, step * 24.f);
        treble_ = approach(treble_, tTreble_, step * 24.f);
        dirty_ = cutoff_ != tCutoff_ || q_ != tQ_ || bass_ != tBass_ || treble_ != tTreble_;
        const bool lp = cutoff_ < 0.999f;
        if (lp) {
            const float fc = 80.f * std::exp2(cutoff_ * 7.966f);  // 80 Hz .. 20 kHz
            const float q = 0.7071f * std::exp2(q_ * 3.5f);
            lpL_.lowpassLinearQ(fc, q, sr_);
            lpR_.lowpassLinearQ(fc, q, sr_);
            lpGain_ = 1.f / (1.f + 0.25f * (q - 0.7071f));
        } else if (lpOn_) {
            lpL_.reset();
            lpR_.reset();
        }
        lpOn_ = lp;
        const bool lo = std::fabs(bass_) > 0.05f;
        if (lo) { loL_.lowShelf(220.f, bass_, sr_); loR_.lowShelf(220.f, bass_, sr_); }
        else if (loOn_) { loL_.reset(); loR_.reset(); }
        loOn_ = lo;
        const bool hi = std::fabs(treble_) > 0.05f;
        if (hi) { hiL_.highShelf(3500.f, treble_, sr_); hiR_.highShelf(3500.f, treble_, sr_); }
        else if (hiOn_) { hiL_.reset(); hiR_.reset(); }
        hiOn_ = hi;
    }

    float sr_ = 48000.f;
    float tCutoff_ = 1.f, tQ_ = 0.f, tBass_ = 0.f, tTreble_ = 0.f;
    float cutoff_ = 1.f, q_ = 0.f, bass_ = 0.f, treble_ = 0.f, lpGain_ = 1.f;
    bool lpOn_ = false, loOn_ = false, hiOn_ = false, dirty_ = false;
    Biquad lpL_, lpR_, loL_, loR_, hiL_, hiR_;
    float gl_ = 1.f, gr_ = 1.f, targetL_ = 1.f, targetR_ = 1.f;
};

// Stereo chorus on a send: two delay taps (12–22 ms) swept by slow sine LFOs, one per side.
class Chorus {
public:
    void prepare(float sampleRate) {
        sr_ = sampleRate > 0 ? sampleRate : 48000.f;
        size_t len = 1;
        while (len < static_cast<size_t>(0.05f * sr_)) len <<= 1;
        buf_.assign(len, 0.f);
        mask_ = len - 1;
        pos_ = 0;
        p1_ = 0.f;
        p2_ = 0.37f;
    }
    // Adds the wet signal of `in` (mono send) to left / right.
    void process(const float* in, float* left, float* right, int frames, float wet) {
        if (buf_.empty()) return;
        const float inc1 = 0.53f / sr_, inc2 = 0.71f / sr_;
        const float base = 0.017f * sr_, depth = 0.0045f * sr_;
        for (int f = 0; f < frames; ++f) {
            buf_[pos_] = in[f];
            const float d1 = base + depth * sineFast(p1_);
            const float d2 = base + depth * sineFast(p2_);
            left[f] += tap(d1) * wet;
            right[f] += tap(d2) * wet;
            pos_ = (pos_ + 1) & mask_;
            p1_ += inc1; if (p1_ >= 1.f) p1_ -= 1.f;
            p2_ += inc2; if (p2_ >= 1.f) p2_ -= 1.f;
        }
    }

private:
    float tap(float delay) const {
        const float rp = static_cast<float>(pos_) - delay;
        const float fl = std::floor(rp);
        const float fr = rp - fl;
        const size_t i0 = static_cast<size_t>(static_cast<long>(fl)) & mask_;
        const size_t i1 = (i0 + 1) & mask_;
        return buf_[i0] + (buf_[i1] - buf_[i0]) * fr;
    }
    float sr_ = 48000.f;
    std::vector<float> buf_;
    size_t mask_ = 0, pos_ = 0;
    float p1_ = 0.f, p2_ = 0.f;
};

}  // namespace mm
