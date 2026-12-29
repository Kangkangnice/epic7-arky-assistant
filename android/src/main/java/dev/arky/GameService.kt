package dev.arky

import android.os.Build
import android.os.SystemClock
import android.view.InputDevice
import android.view.InputEvent
import android.view.MotionEvent
import kotlin.system.exitProcess

const val GAME = "com.zlongame.cn.epicseven"

class Guard(private val display: Int, private val window: String, private val captured: Long) {
    fun dispatch(id: Int, focus: String, now: Long, active: () -> Boolean, send: () -> Unit): Boolean {
        if (id <= 0 || id != display || window.isEmpty() || focus != window ||
            now - captured !in 0L..1800L || !active()) return false
        send()
        return true
    }
}

// Shizuku user service. Never forward a touch with an unspecified display.
class GameService : IGame.Stub() {
    override fun destroy() = exitProcess(0)

    override fun focus(display: Int): String {
        if (display <= 0) return ""
        val proc = ProcessBuilder("/system/bin/dumpsys", "-t", "2", "window", "displays").start()
        val dump = proc.inputStream.bufferedReader().use { it.readText() }
        if (proc.waitFor() != 0) return ""
        val section = dump.split(Regex("Display: mDisplayId=")).drop(1)
            .singleOrNull { it.substringBefore(' ').trim() == display.toString() } ?: return ""
        val line = section.lineSequence().map { it.trim() }.singleOrNull {
            it.startsWith("mCurrentFocus=Window{") && it.contains(" u0 $GAME/")
        } ?: return ""
        return line
    }

    override fun tap(display: Int, window: String, x: Int, y: Int, captured: Long,
                     consent: IConsent): Boolean {
        if (x !in 0..1919 || y !in 0..1079 || display <= 0) return false
        val manager = Class.forName("android.hardware.input." +
            if (Build.VERSION.SDK_INT >= 34) "InputManagerGlobal" else "InputManager")
        val instance = manager.getMethod("getInstance").invoke(null)
        val inject = manager.getMethod("injectInputEvent", InputEvent::class.java, Integer.TYPE)
        val setId = InputEvent::class.java.getMethod("setDisplayId", Integer.TYPE)
        val getId = InputEvent::class.java.getMethod("getDisplayId")
        val current = focus(display)
        val time = SystemClock.uptimeMillis()
        fun event(action: Int) {
            val e = MotionEvent.obtain(time, SystemClock.uptimeMillis(), action, x.toFloat(), y.toFloat(), 0)
            try {
                e.source = InputDevice.SOURCE_TOUCHSCREEN
                setId.invoke(e, display)
                check(getId.invoke(e) == display)
                check(inject.invoke(instance, e, 2) == true)
            } finally {
                e.recycle()
            }
        }
        return Guard(display, window, captured).dispatch(display, current, SystemClock.elapsedRealtime(),
            { consent.active() }) {
            event(MotionEvent.ACTION_DOWN)
            event(MotionEvent.ACTION_UP)
        }
    }
}
