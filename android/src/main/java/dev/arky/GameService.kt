package dev.arky

import android.content.ComponentName
import android.content.Context
import android.hardware.display.DisplayManager
import android.hardware.display.VirtualDisplay
import android.os.Binder
import android.os.Build
import android.os.SystemClock
import android.view.InputDevice
import android.view.InputEvent
import android.view.MotionEvent
import android.view.Surface
import kotlin.system.exitProcess

const val GAME = "com.zlongame.cn.epicseven"

// Shared by the Binder service and the service-level timing tests.
class InputSession {
    private var next = 0L
    private var uncertain = false
    private var current = 0L
    private var lastFrame = 0L
    private var owner = ""
    private var consent: () -> Boolean = { false }

    @Synchronized fun resetAfterRelease() { uncertain = false }

    @Synchronized fun begin(authorized: () -> Boolean): Long {
        check(!uncertain && current == 0L && authorized())
        consent = authorized
        owner = ""
        lastFrame = 0L
        current = ++next
        return current
    }

    @Synchronized fun end(task: Long) {
        if (task == current) {
            current = 0L
            consent = { false }
        }
    }

    @Synchronized fun bind(task: Long, window: String): String {
        check(task != 0L && task == current && consent() && window.isNotBlank())
        if (owner.isEmpty()) owner = window
        check(window == owner)
        return owner
    }

    @Synchronized fun dispatch(task: Long, frame: Long, window: String, captured: Long,
                               now: () -> Long, target: () -> String, send: (Int) -> Boolean): Boolean {
        if (task == 0L || task != current || frame <= lastFrame || window.isEmpty() || window != owner)
            return false
        lastFrame = frame
        fun valid() = target() == owner && now() - captured in 0L..1800L &&
            consent() && current == task
        var pressed = false
        var done = false
        try {
            if (!valid()) return false
            pressed = true
            val started = now()
            if (!send(MotionEvent.ACTION_DOWN) || !valid() || now() - started !in 0L..250L) return false
            done = send(MotionEvent.ACTION_UP)
            return done
        } finally {
            if (!done) {
                end(task)
                if (pressed) {
                    uncertain = true
                    check(send(MotionEvent.ACTION_CANCEL)) { "取消输入未确认" }
                    uncertain = false
                }
            }
        }
    }
}

// Reject incomplete dumps, non-focusable overlays and multiple windows even within the game UID.
fun gameWindow(dump: String, display: Int, uid: Int): String {
    if (display <= 0 || uid < 10000) return ""
    val focus = dump.split(Regex("Display: mDisplayId=")).drop(1)
        .singleOrNull { it.takeWhile(Char::isDigit) == display.toString() }
        ?.lineSequence()?.map { it.trim() }?.singleOrNull { it.startsWith("mCurrentFocus=") }
        ?.substringAfter('=') ?: return ""
    if (!focus.startsWith("Window{") || !focus.contains(" u0 $GAME/")) return ""
    val windows = dump.split(Regex("(?m)^\\s*Window #\\d+ Window\\{")).drop(1)
    val visible = windows.filter {
        Regex("mDisplayId=$display\\b").containsMatchIn(it) && !it.contains("mHasSurface=false")
    }.singleOrNull() ?: return ""
    if (!visible.startsWith(focus.removePrefix("Window{")) ||
        !Regex("mOwnerUid=$uid\\b").containsMatchIn(visible) ||
        !visible.contains("mHasSurface=true")) return ""
    return focus
}

class GameService(private val context: Context) : IGame.Stub() {
    private val gate = InputSession()
    private var screen: VirtualDisplay? = null
    private var targetUid = -1
    private var task = 0L
    private val clientUid by lazy { context.packageManager.getPackageUid("dev.arky.phase1", 0) }

    private fun <T> shell(block: () -> T): T {
        val caller = Binder.getCallingUid()
        val token = Binder.clearCallingIdentity()
        try {
            check(android.os.Process.myUid() == 2000 && caller == clientUid)
            return block()
        } finally {
            Binder.restoreCallingIdentity(token)
        }
    }

    private fun command(vararg args: String): String {
        val process = ProcessBuilder(*args).redirectErrorStream(true).start()
        val result = process.inputStream.bufferedReader().use { it.readText() }
        check(process.waitFor() == 0)
        return result
    }

    override fun destroy() = exitProcess(0)

    @Synchronized override fun open(frames: Surface, component: String, client: IConsent): Int = shell {
        check(screen == null && client.active())
        val activity = ComponentName.unflattenFromString(component) ?: error("组件无效")
        check(activity.packageName == GAME)
        val shell = context.createPackageContext("com.android.shell", 0)
        val info = shell.packageManager.getActivityInfo(activity, 0)
        check(info.exported && info.applicationInfo.packageName == GAME)
        targetUid = info.applicationInfo.uid
        check(targetUid in 10000..99999)
        val manager = shell.getSystemService(DisplayManager::class.java)
        val flags = DisplayManager.VIRTUAL_DISPLAY_FLAG_PUBLIC or
            DisplayManager.VIRTUAL_DISPLAY_FLAG_OWN_CONTENT_ONLY or
            (1 shl 6) or (1 shl 8) or (1 shl 10) // touch, destroy on removal, trusted
        val vd = manager.createVirtualDisplay("Arky Dev", 1920, 1080, 280, frames, flags)
        try {
            val id = vd.display.displayId
            check(id > 0 && vd.display.isValid && client.active())
            val result = command("/system/bin/am", "start", "-W", "--user", "0", "--display",
                id.toString(), "-n", activity.flattenToString())
            check(result.contains("Status: ok") && client.active())
            screen = vd
            check(window().isNotEmpty())
            id
        } catch (e: Throwable) {
            screen = null
            vd.release()
            throw e
        }
    }

    @Synchronized override fun closeScreen() = shell {
        gate.end(task)
        screen?.release()
        gate.resetAfterRelease()
        screen = null
        task = 0L
    }

    private fun window(): String {
        val display = screen?.display ?: return ""
        if (!display.isValid) return ""
        val dump = command("/system/bin/dumpsys", "-t", "2", "window", "displays")
        val windows = command("/system/bin/dumpsys", "-t", "2", "window", "windows")
        return gameWindow(dump + "\n" + windows, display.displayId, targetUid)
    }

    @Synchronized override fun begin(display: Int, client: IConsent): Long = shell {
        val vd = checkNotNull(screen)
        check(display > 0 && display == vd.display.displayId)
        task = gate.begin { screen === vd && vd.display.isValid && client.active() }
        task
    }

    @Synchronized override fun focus(task: Long) = shell { gate.bind(task, window()) }
    @Synchronized override fun end(task: Long) = shell { gate.end(task) }

    @Synchronized override fun tap(task: Long, frame: Long, window: String, x: Int, y: Int,
                                   captured: Long): Boolean = shell {
        check(Build.VERSION.SDK_INT >= 33 && x in 0..1919 && y in 0..1079)
        val display = checkNotNull(screen).display.displayId
        check(display > 0 && task == this.task)
        val manager = Class.forName("android.hardware.input." +
            if (Build.VERSION.SDK_INT >= 34) "InputManagerGlobal" else "InputManager")
        val instance = manager.getMethod("getInstance").invoke(null)
        val inject = manager.getMethod("injectInputEvent", InputEvent::class.java, Integer.TYPE, Integer.TYPE)
        val setId = InputEvent::class.java.getMethod("setDisplayId", Integer.TYPE)
        val getId = InputEvent::class.java.getMethod("getDisplayId")
        val time = SystemClock.uptimeMillis()
        val event = MotionEvent.obtain(time, time, MotionEvent.ACTION_DOWN, x.toFloat(), y.toFloat(), 0)
        try {
            event.source = InputDevice.SOURCE_TOUCHSCREEN
            setId.invoke(event, display)
            check(getId.invoke(event) == display)
            gate.dispatch(task, frame, window, captured, SystemClock::elapsedRealtime, this::window) {
                event.action = it
                inject.invoke(instance, event, 2, targetUid) == true
            }
        } finally {
            event.recycle()
        }
    }
}
