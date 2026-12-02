// SPDX-License-Identifier: GPL-3.0-only
package io.github.wael9912.midimaster

import android.content.BroadcastReceiver
import android.content.Context
import android.content.Intent
import android.content.IntentFilter
import android.media.AudioAttributes
import android.media.AudioDeviceInfo
import android.media.AudioManager
import android.os.Build
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableFloatStateOf
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.setValue
import kotlin.math.abs
import kotlin.math.log10
import kotlin.math.min
import kotlin.math.pow
import kotlin.math.roundToInt
import kotlin.math.sqrt

/**
 * Midi Master's own volume, held apart from the phone's side buttons (owner, 2 Dec 2026: "I play back music from
 * another app with the keyboard; sometimes I want one over the other, so the app's volume must be isolated from the
 * side buttons").
 *
 * The side buttons move the media volume, which every music app shares, Midi Master included. A separate Android
 * volume (an alarm-type stream) was tried on the phone and dropped: Android then takes Midi Master off its fast path
 * (shared mixer, 21 ms more instead of the ≈ 8 ms MMAP path). So Midi Master stays a media sound and *holds* its level:
 *
 *  • [level] (the slider) is how loud Midi Master is, measured at the phone's full volume: 1 = its normal full level.
 *  • With [hold] on, the engine's gain is level² ÷ (the media volume now), so when the side buttons turn the phone
 *    down (the other music gets quieter), Midi Master turns itself up by the same amount, and the other way round.
 *    The gain can go to 2 (+6 dB, through the soft clip, Command::Output); below that the phone is too low to hold
 *    the level ([capped]) and Midi Master gets quieter with it.
 *  • While Midi Master is in front the activity takes the side buttons ([sideButton]): it moves the media volume itself
 *    and sends the matching gain at the same moment, so Midi Master does not dip or jump. A volume changed elsewhere
 *    (the volume panel's slider) is caught by the VOLUME_CHANGED broadcast and [refresh].
 *  • With [hold] off, the gain is level² and the side buttons change Midi Master and the other music together.
 *
 * The media volume in dB comes from Android's own volume curve for the device that is playing
 * (AudioManager.getStreamVolumeDb), so the hold matches what the ear hears.
 */
class OwnVolume(private val ctx: Context, private val onCapped: () -> Unit) {
    private val am = ctx.getSystemService(AudioManager::class.java)
    private val prefs = ctx.getSharedPreferences("volume", Context.MODE_PRIVATE)

    var hold by mutableStateOf(prefs.getBoolean("hold", true)); private set
    /** The slider, 0..[MAX]: 1 = Midi Master's normal full level (at the phone's full volume), above = up to +6 dB. */
    var level by mutableFloatStateOf(-1f); private set
    /** The phone's volume is too low to hold [level]: Midi Master is as loud as it can be and still quieter. */
    var capped by mutableStateOf(false); private set
    val percent get() = (level * 100).roundToInt()

    private var mediaIndex = -1
    private var mediaGain = 1f  // the media volume now, as a gain against the phone's full volume
    private var sent = -1f

    init {
        readMedia()
        val saved = prefs.getFloat("level", -1f)
        // First run: start exactly as loud as Midi Master sounded before, at the media volume set now.
        level = if (saved in 0f..MAX) saved else if (hold) sqrt(mediaGain).coerceIn(0.3f, 1f) else 1f
        if (saved !in 0f..MAX) prefs.edit().putFloat("level", level).apply()  // the hold starts from here, not again next time
    }

    private val receiver = object : BroadcastReceiver() {
        override fun onReceive(c: Context?, i: Intent?) {
            if (i?.getIntExtra("android.media.EXTRA_VOLUME_STREAM_TYPE", -1) == AudioManager.STREAM_MUSIC) refresh()
        }
    }
    private var listening = false

    /** Activity.onStart. */
    fun onStart() {
        if (!listening) {
            val f = IntentFilter("android.media.VOLUME_CHANGED_ACTION")
            if (Build.VERSION.SDK_INT >= 33) ctx.registerReceiver(receiver, f, Context.RECEIVER_EXPORTED) else ctx.registerReceiver(receiver, f)
            listening = true
        }
        readMedia()
        sent = -1f
        send()
        android.util.Log.i("MidiMaster", "volume: hold %b, level %d %%, media %d/%d = %.1f dB (%s), gain %.2f".format(
            hold, percent, mediaIndex, am.getStreamMaxVolume(AudioManager.STREAM_MUSIC), 20 * log10(mediaGain.coerceAtLeast(1e-5f)),
            outputType(), gain()))
    }

    /** Activity.onStop. */
    fun onStop() {
        if (listening) { runCatching { ctx.unregisterReceiver(receiver) }; listening = false }
    }

    fun set(l: Float) {
        level = l.coerceIn(0f, MAX)
        send()
        prefs.edit().putFloat("level", level).apply()
    }

    /** Hold on / off without a jump: Midi Master sounds the same right after the switch. */
    fun useHold(b: Boolean) {
        if (b == hold) return
        val g = gain()
        hold = b
        prefs.edit().putBoolean("hold", b).apply()
        set(sqrt(if (b) g * mediaGain else g))
    }

    /**
     * A side button while Midi Master is in front. With [hold] on, the media volume moves (the other music changes),
     * and Midi Master's gain moves the other way at the same moment. Returns false to leave the key to the system.
     */
    fun sideButton(up: Boolean): Boolean {
        if (!hold) return false
        am.adjustStreamVolume(AudioManager.STREAM_MUSIC, if (up) AudioManager.ADJUST_RAISE else AudioManager.ADJUST_LOWER, AudioManager.FLAG_SHOW_UI)
        refresh()
        android.util.Log.i("MidiMaster", "volume: side %s, media %d = %.1f dB, Midi Master gain %.2f (%.1f dB)%s".format(if (up) "up" else "down",
            mediaIndex, 20 * log10(mediaGain.coerceAtLeast(1e-5f)), gain(), 20 * log10(gain().coerceAtLeast(1e-5f)), if (capped) ", phone too low" else ""))
        return true
    }

    /** Re-reads the media volume (broadcast, and once a second from the screen's loop for a changed output). */
    fun refresh() {
        readMedia()
        send()
    }

    fun gain(): Float {
        val t = level * level
        return if (hold) min(MAX_GAIN, t / mediaGain) else t
    }

    /** Sends Midi Master's gain when it changed (also after the stream reopened: [sent] is reset by [onStart]). */
    fun send(force: Boolean = false) {
        val g = gain()
        val wasCapped = capped
        capped = hold && level > 0f && level * level / mediaGain > MAX_GAIN * 1.01f
        if (capped && !wasCapped) onCapped()
        if (force || abs(g - sent) > 1e-4f) { NativeEngine.cmd(NativeEngine.Cmd.OUTPUT, f = g); sent = g }
    }

    private fun readMedia() {
        val s = AudioManager.STREAM_MUSIC
        val idx = am.getStreamVolume(s)
        mediaIndex = idx
        if (idx <= 0) { mediaGain = 1e-5f; return }
        val type = outputType()
        val g = runCatching {
            val db = am.getStreamVolumeDb(s, idx, type) - am.getStreamVolumeDb(s, am.getStreamMaxVolume(s), type)
            10f.pow(db / 20f)
        }.getOrNull()
        // No usable curve (absolute-volume Bluetooth gives 0 dB everywhere): fall back to steps of the slider.
        mediaGain = if (g == null || g.isNaN() || g <= 0f || g > 1f) (idx.toFloat() / am.getStreamMaxVolume(s)).pow(2) else g
    }

    /** Where media plays now (the volume curve differs per device): the phone speaker unless Android says otherwise. */
    private fun outputType(): Int {
        if (Build.VERSION.SDK_INT >= 33) {
            val attrs = AudioAttributes.Builder().setUsage(AudioAttributes.USAGE_GAME).setContentType(AudioAttributes.CONTENT_TYPE_MUSIC).build()
            am.getAudioDevicesForAttributes(attrs).firstOrNull()?.let { return it.type }
        }
        return AudioDeviceInfo.TYPE_BUILTIN_SPEAKER
    }

    companion object {
        const val MAX_GAIN = 2f                 // +6 dB through the soft clip
        val MAX = sqrt(MAX_GAIN)                // the slider's top: 141 %
        const val STEPS = 15
    }
}
