// SPDX-License-Identifier: GPL-3.0-only
// Copyright (C) 2026 Wael Abdalla — Midi Master
#include "eventpack.h"

#include <algorithm>
#include <cstdlib>

#include "json.h"

namespace mm {
namespace {

bool fail(std::string* e, const std::string& m) {
    if (e) *e = m;
    return false;
}

// "track t note vel dur;…" (spaces or commas inside an event, ';' between events).
bool parseEvents(const std::string& s, size_t nTracks, double partBeats, std::vector<Event>& out, std::string* error) {
    const char* p = s.c_str();
    const char* end = p + s.size();
    while (p < end) {
        while (p < end && (*p == ' ' || *p == ';' || *p == '\n')) ++p;
        if (p >= end) break;
        double f[5];
        for (int i = 0; i < 5; ++i) {
            while (p < end && (*p == ' ' || *p == ',')) ++p;
            char* q = nullptr;
            f[i] = std::strtod(p, &q);
            if (q == p) return fail(error, "bad event list");
            p = q;
        }
        const int track = static_cast<int>(f[0]);
        if (track < 0 || static_cast<size_t>(track) >= nTracks) return fail(error, "event on a track that does not exist");
        if (f[1] < 0 || f[1] >= partBeats + 1e-6 || f[4] <= 0) continue;  // outside the part: dropped
        Event ev;
        ev.track = static_cast<uint8_t>(track);
        ev.t = f[1];
        ev.n = static_cast<int16_t>(f[2]);
        ev.v = static_cast<uint8_t>(f[3] < 1 ? 1 : f[3] > 127 ? 127 : f[3]);
        ev.d = f[4];
        out.push_back(ev);
    }
    return true;
}

bool loadStyle(const json::Value& src, Style& st, std::string* error) {
    st = Style{};
    st.id = src["id"].str();
    if (st.id.empty()) return fail(error, "a style without an id");
    st.name = src["name"].str();
    st.nameAr = src["nameAr"].truthy() ? src["nameAr"].str() : st.name;
    st.group = src["group"].truthy() ? src["group"].str() : "west";
    st.category = src["category"].str();
    st.tempo = src["tempo"].integer(120);
    const json::Value& meter = src["meter"];
    st.meterNum = meter[0].integer(4);
    st.meterDen = meter[1].integer(4);
    if (st.meterNum <= 0 || st.meterDen <= 0) return fail(error, st.id + ": bad meter");
    st.steps = st.meterDen == 8 ? st.meterNum * 2 : st.meterNum * 4;
    st.beatsPerBar = static_cast<double>(st.meterNum * 4) / st.meterDen;
    const json::Value& tracks = src["tracks"];
    if (!tracks.isArray() || tracks.size() == 0 || tracks.size() > 64) return fail(error, st.id + ": tracks");
    for (const auto& tv : tracks.array) {
        Track t;
        t.name = tv["name"].str();
        if (!roleFromName(tv["role"].str(), t.role)) return fail(error, st.id + "/" + t.name + ": bad role");
        t.channel = tv["channel"].integer(-1);
        if (t.channel < 0 || t.channel > 15) return fail(error, st.id + "/" + t.name + ": bad channel");
        const std::string& tr = tv["transpose"].str();
        t.transpose = tr == "chord" ? Transpose::Chord : tr == "root" ? Transpose::Root : Transpose::None;
        const int program = tv["program"].integer(-1);
        if (program >= 0 && program < 128 && st.gmPrograms[t.channel] < 0 && t.channel != 9 && t.channel != 10)
            st.gmPrograms[t.channel] = program;
        st.tracks.push_back(std::move(t));
    }
    const json::Value& parts = src["parts"];
    for (int p = 0; p < kPartCount; ++p) {
        const json::Value* part = parts.find(partName(p));
        if (!part || !part->isObject()) return fail(error, st.id + ": missing part " + partName(p));
        PartData& pd = st.parts[p];
        pd.bars = (*part)["bars"].integer(1);
        if (pd.bars <= 0 || pd.bars > 64) pd.bars = 1;
        pd.beats = pd.bars * st.beatsPerBar;
        if (!parseEvents((*part)["ev"].str(), st.tracks.size(), pd.beats, pd.events, error)) {
            if (error) *error = st.id + "/" + partName(p) + ": " + *error;
            return false;
        }
        std::stable_sort(pd.events.begin(), pd.events.end(), [](const Event& a, const Event& b) { return a.t < b.t; });
    }
    return true;
}

}  // namespace

bool loadEventPack(std::string_view text, std::vector<Style>& out, std::string* error) {
    json::Value root;
    if (!json::parse(text, root, error)) return false;
    if (root["format"].str() != "mm-events-1c") return fail(error, "not an mm-events-1c pack");
    const json::Value& styles = root["styles"];
    if (!styles.isArray()) return fail(error, "no styles");
    std::string errs;
    for (const auto& src : styles.array) {
        Style st;
        std::string e;
        if (loadStyle(src, st, &e)) out.push_back(std::move(st));
        else errs += (errs.empty() ? "" : "; ") + e;
    }
    if (error) *error = errs;
    return !out.empty();
}

}  // namespace mm
