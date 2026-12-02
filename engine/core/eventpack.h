// SPDX-License-Identifier: GPL-3.0-only
// Copyright (C) 2026 Wael Abdalla — Midi Master
//
// Styles that arrive already rendered to notes (format "mm-events-1c"): the MMA groove library converted by
// tools/mma2style/, and any later library made the same way. One JSON object:
//   {"format":"mm-events-1c","styles":[{"id","name","nameAr","group","category","tempo","meter":[n,d],
//     "tracks":[{"name","role","channel","transpose","program"}],
//     "parts":{"intro":{"bars":4,"ev":"track t note vel dur;…"}, "mainA":…, "mainB":…, "fillA":…, "fillB":…, "ending":…}}]}
// The events of a part are one string (t and dur in beats from the part start): a JSON array per event would cost
// hundreds of megabytes in the generic reader for a library of a few hundred styles.
#pragma once
#include <string>
#include <string_view>
#include <vector>

#include "style.h"

namespace mm {

// Styles that fail are skipped and reported in `error`; returns false only when nothing could be read.
bool loadEventPack(std::string_view jsonText, std::vector<Style>& out, std::string* error = nullptr);

}  // namespace mm
