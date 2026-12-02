// SPDX-License-Identifier: GPL-3.0-only
package io.github.wael9912.midimaster

import androidx.compose.foundation.background
import androidx.compose.foundation.border
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.ColumnScope
import androidx.compose.foundation.layout.ExperimentalLayoutApi
import androidx.compose.foundation.layout.FlowRow
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.safeDrawingPadding
import androidx.compose.foundation.layout.width
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.foundation.verticalScroll
import androidx.compose.material3.Slider
import androidx.compose.material3.SliderDefaults
import androidx.compose.material3.Text
import androidx.compose.runtime.Composable
import androidx.compose.runtime.CompositionLocalProvider
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.clip
import androidx.compose.ui.platform.LocalLayoutDirection
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.text.style.TextOverflow
import androidx.compose.ui.unit.LayoutDirection
import androidx.compose.ui.unit.dp
import androidx.compose.ui.unit.sp
import androidx.compose.ui.window.Dialog
import androidx.compose.ui.window.DialogProperties
import io.github.wael9912.midimaster.NativeEngine.Tone
import kotlin.math.abs
import kotlin.math.roundToInt

/**
 * "Edit sound" for one part: ready-made characters, then level, pitch, tone (brightness, resonance, bass, treble),
 * envelope, vibrato, effects and, for the player's hands, touch and bend range. Every control is heard at once,
 * also on a chord that is already ringing. The changes belong to the part and are saved with the setups.
 */
@OptIn(ExperimentalLayoutApi::class)
@Composable
fun ToneSheet(app: AppState, ch: Int, onClose: () -> Unit) {
    val v = app.toneOf(ch)
    val keys = ch <= 1
    val drums = ch == AppState.DRUMS || ch == AppState.PERC
    val title = "${app.t("editSound")} · " + when (ch) {
        AppState.UPPER -> app.t("voice")
        AppState.LOWER -> app.t("lower")
        else -> app.t(trackLabelKey(ch))
    }
    fun set(p: Int, x: Float) = app.setTone(ch, p, x)
    Dialog(onDismissRequest = onClose, properties = DialogProperties(usePlatformDefaultWidth = false)) {
        CompositionLocalProvider(LocalLayoutDirection provides if (app.lang == "ar") LayoutDirection.Rtl else LayoutDirection.Ltr) {
            Column(Modifier.fillMaxSize().background(Pal.bg).safeDrawingPadding()) {
                Row(Modifier.fillMaxWidth().background(Pal.panel).padding(horizontal = 10.dp, vertical = 8.dp), verticalAlignment = Alignment.CenterVertically,
                    horizontalArrangement = Arrangement.spacedBy(8.dp)) {
                    Column(Modifier.weight(1f)) {
                        Text(title, color = Pal.text, fontSize = 17.sp, fontWeight = FontWeight.Bold, maxLines = 1, overflow = TextOverflow.Ellipsis)
                        Text(app.programLabel(ch), color = Pal.muted, fontSize = 12.sp, maxLines = 1, overflow = TextOverflow.Ellipsis)
                    }
                    Chip("♪ ${app.t("listen")}") { app.previewPart(ch) }
                    Chip("✕ ${app.t("close")}", onClick = onClose)
                }
                Column(Modifier.weight(1f).verticalScroll(rememberScrollState()).padding(12.dp), verticalArrangement = Arrangement.spacedBy(12.dp)) {
                    Group(app.t("character")) {
                        FlowRow(horizontalArrangement = Arrangement.spacedBy(6.dp), verticalArrangement = Arrangement.spacedBy(6.dp)) {
                            for (c in AppState.CHARACTERS) {
                                if (drums && c.id == "vibrato") continue
                                Chip(if (app.lang == "ar") c.ar else c.en) { app.applyCharacter(ch, c) }
                            }
                        }
                    }
                    Group(app.t("level")) {
                        Knob(app.t("volume"), v[Tone.VOLUME], 0f..1.5f, "${(v[Tone.VOLUME] * 100).roundToInt()} %") { set(Tone.VOLUME, it) }
                        Knob(app.t("pan"), v[Tone.PAN], -1f..1f, panLabel(app, v[Tone.PAN]), centre = 0f) { set(Tone.PAN, it) }
                    }
                    if (!drums) Group(app.t("pitch")) {
                        Row(verticalAlignment = Alignment.CenterVertically) {
                            Text(app.t("octave"), color = Pal.text, fontSize = 14.sp, modifier = Modifier.weight(1f))
                            val o = v[Tone.OCTAVE].roundToInt()
                            Stepper(if (o > 0) "+$o" else "$o", { set(Tone.OCTAVE, (o - 1).coerceAtLeast(-2).toFloat()) },
                                { set(Tone.OCTAVE, (o + 1).coerceAtMost(2).toFloat()) })
                        }
                        Knob(app.t("fineTune"), v[Tone.TUNE], -100f..100f, "${signed(v[Tone.TUNE].roundToInt())} ${app.t("cents")}", centre = 0f, step = 1f) {
                            set(Tone.TUNE, it)
                        }
                        if (keys) Knob(app.t("bendRange"), v[Tone.BEND_RANGE], 1f..12f, "± ${v[Tone.BEND_RANGE].roundToInt()}", step = 1f) { set(Tone.BEND_RANGE, it) }
                    }
                    Group(app.t("toneGroup")) {
                        Knob(app.t("brightness"), v[Tone.CUTOFF], 0f..1f, "${(v[Tone.CUTOFF] * 100).roundToInt()}") { set(Tone.CUTOFF, it) }
                        Knob(app.t("resonance"), v[Tone.RESONANCE], 0f..1f, "${(v[Tone.RESONANCE] * 100).roundToInt()}") { set(Tone.RESONANCE, it) }
                        Knob(app.t("bassEq"), v[Tone.BASS], -12f..12f, "${signed(v[Tone.BASS].roundToInt())} dB", centre = 0f, step = 1f) { set(Tone.BASS, it) }
                        Knob(app.t("trebleEq"), v[Tone.TREBLE], -12f..12f, "${signed(v[Tone.TREBLE].roundToInt())} dB", centre = 0f, step = 1f) { set(Tone.TREBLE, it) }
                    }
                    Group(app.t("envelope")) {
                        Knob(app.t("attack"), v[Tone.ATTACK], -1f..1f, attackLabel(v[Tone.ATTACK]), centre = 0f) { set(Tone.ATTACK, it) }
                        if (!drums) Knob(app.t("decay"), v[Tone.DECAY], -1f..1f, envLabel(v[Tone.DECAY]), centre = 0f) { set(Tone.DECAY, it) }
                        Knob(app.t("release"), v[Tone.RELEASE], -1f..1f, envLabel(v[Tone.RELEASE]), centre = 0f) { set(Tone.RELEASE, it) }
                        Muted(app.t("envelopeHelp"))
                    }
                    if (!drums) Group(app.t("vibrato")) {
                        Knob(app.t("vibDepth"), v[Tone.VIB_DEPTH], 0f..100f, "${v[Tone.VIB_DEPTH].roundToInt()} ${app.t("cents")}", step = 1f) { set(Tone.VIB_DEPTH, it) }
                        Knob(app.t("vibRate"), v[Tone.VIB_RATE], 1f..10f, "%.1f Hz".format(v[Tone.VIB_RATE])) { set(Tone.VIB_RATE, it) }
                        Knob(app.t("vibDelay"), v[Tone.VIB_DELAY], 0f..2f, "%.2f s".format(v[Tone.VIB_DELAY])) { set(Tone.VIB_DELAY, it) }
                        if (keys) Muted(app.t("modWheelHelp"))
                    }
                    Group(app.t("effects")) {
                        Knob(app.t("reverb"), v[Tone.REVERB], 0f..1f, "${(v[Tone.REVERB] * 100).roundToInt()}") { set(Tone.REVERB, it) }
                        Knob(app.t("chorus"), v[Tone.CHORUS], 0f..1f, "${(v[Tone.CHORUS] * 100).roundToInt()}") { set(Tone.CHORUS, it) }
                    }
                    if (keys) Group(app.t("touch")) {
                        val t = v[Tone.TOUCH].roundToInt()
                        Row(horizontalArrangement = Arrangement.spacedBy(6.dp)) {
                            for ((i, key) in listOf("touchNormal", "touchSoft", "touchHard", "touchFixed").withIndex())
                                Btn(app.t(key), Modifier.weight(1f), on = t == i, small = true) { set(Tone.TOUCH, i.toFloat()) }
                        }
                        Muted(app.t("touchHelp"))
                    }
                    Btn(app.t("resetSound"), Modifier.fillMaxWidth(), small = true) { app.resetTone(ch) }
                }
            }
        }
    }
}

private fun signed(i: Int) = if (i > 0) "+$i" else "$i"
private fun envLabel(x: Float) = if (abs(x) < 0.02f) "0" else "×%.2g".format(Math.pow(2.0, x * 3.0))
private fun attackLabel(x: Float) = when {
    abs(x) < 0.02f -> "0"
    x < 0 -> "×%.2g".format(Math.pow(2.0, x * 4.0))
    else -> "+%.2f s".format(x * x * 2f)
}
private fun panLabel(app: AppState, x: Float) = when {
    x < -0.02f -> "${app.t("left")} ${(-x * 100).roundToInt()}"
    x > 0.02f -> "${app.t("right")} ${(x * 100).roundToInt()}"
    else -> app.t("centre")
}

@Composable
private fun Group(title: String, content: @Composable ColumnScope.() -> Unit) {
    Column(Modifier.fillMaxWidth().clip(RoundedCornerShape(12.dp)).background(Pal.panel).border(1.dp, Pal.line, RoundedCornerShape(12.dp)).padding(12.dp),
        verticalArrangement = Arrangement.spacedBy(6.dp)) {
        Text(title, color = Pal.accent, fontWeight = FontWeight.Bold, fontSize = 15.sp)
        content()
    }
}

@Composable
private fun Muted(s: String) = Text(s, color = Pal.muted, fontSize = 12.sp)

/** A labelled slider. A double tap is not needed to centre it: the value snaps to [centre] near the middle. */
@Composable
private fun Knob(label: String, value: Float, range: ClosedFloatingPointRange<Float>, shown: String, centre: Float? = null, step: Float = 0f,
                 onChange: (Float) -> Unit) {
    Row(verticalAlignment = Alignment.CenterVertically) {
        Text(label, color = Pal.text, fontSize = 14.sp, modifier = Modifier.width(104.dp), maxLines = 2)
        Slider(value = value.coerceIn(range.start, range.endInclusive), onValueChange = { x ->
            var y = if (step > 0f) (x / step).roundToInt() * step else x
            if (centre != null && abs(y - centre) < (range.endInclusive - range.start) * 0.02f) y = centre
            onChange(y)
        }, valueRange = range, modifier = Modifier.weight(1f),
            colors = SliderDefaults.colors(thumbColor = Pal.accent, activeTrackColor = Pal.accent, inactiveTrackColor = Pal.line))
        Text(shown, color = Pal.muted, fontSize = 12.sp, modifier = Modifier.width(72.dp), maxLines = 1)
    }
}
