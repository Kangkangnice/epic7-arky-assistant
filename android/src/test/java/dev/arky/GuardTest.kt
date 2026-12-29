package dev.arky

import org.junit.Assert.*
import org.junit.Test

class GuardTest {
    @Test fun rejectPendingInput() {
        val guard = Guard(4, "game", 1000)
        var sent = 0
        fun attempt(id: Int = 4, focus: String = "game", now: Long = 1010,
                    stopped: Boolean = false, permission: Boolean = true, valid: Boolean = true) {
            guard.dispatch(id, focus, now, { !stopped && permission && valid }) { sent++ }
        }
        attempt(stopped = true)
        attempt(permission = false)
        attempt(valid = false)
        attempt(id = 0)
        attempt(id = 5)
        attempt(focus = "overlay")
        attempt(now = 5000)
        attempt(now = 999)
        assertEquals(0, sent)
        attempt()
        assertEquals(1, sent)
    }
}
