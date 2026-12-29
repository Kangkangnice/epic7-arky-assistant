package dev.arky

import org.junit.Assert.*
import org.junit.Test

class GuardTest {
    private val focus = "Window{abc u0 $GAME/.Main}"
    private val header = "Display: mDisplayId=4 (organized)\n mCurrentFocus=$focus\n"
    private fun window(id: Int, token: String) =
        "  Window #$id $token:\n mDisplayId=4 mOwnerUid=10001 mHasSurface=true\n"

    @Test fun rejectOverlayAndRecreation() {
        val valid = header + window(0, focus)
        assertEquals(focus, gameWindow(valid, 4, 10001))
        for (bad in listOf(valid + window(1, "Window{overlay}"),
                valid + window(1, "Window{other u0 $GAME/.Dialog}"),
                header + window(0, "Window{new u0 $GAME/.Main}"), header,
                valid.replace("10001", "10002"), valid.replace("true", "false")))
            assertEquals("", gameWindow(bad, 4, 10001))
        for (id in listOf(0, 5)) assertEquals("", gameWindow(valid, id, 10001))
    }

    @Test fun cancelFailureLocksScreen() {
        val gate = InputSession()
        val task = gate.begin { true }
        gate.bind(task, focus)
        assertThrows(IllegalStateException::class.java) {
            gate.dispatch(task, 1, focus, 0, { 1 }, { focus }) { false }
        }
        assertThrows(IllegalStateException::class.java) { gate.begin { true } }
        gate.resetAfterRelease()
        assertNotEquals(task, gate.begin { true })
    }

    @Test fun dispatchAndCancel() {
        for (scenario in listOf("control", "stop", "revoke", "switch", "stale", "future",
                "afterDown", "upFails", "serviceDeath", "switchAfterDown", "downFails")) {
            val gate = InputSession()
            var active = true
            var target = focus
            val task = gate.begin { active }
            gate.bind(task, focus)
            val events = mutableListOf<Int>()
            fun send() = gate.dispatch(task, 9, focus, 1000, {
                when (scenario) { "stale" -> 3000L; "future" -> 900L; else -> 1010L }
            }, {
                if (scenario in listOf("stop","revoke")) active = false
                if (scenario == "switch") target = "other"
                target
            }) {
                events.add(it)
                if (it == 0) {
                    if (scenario == "afterDown") active = false
                    if (scenario == "switchAfterDown") target = "other"
                    if (scenario == "serviceDeath") error("disconnect")
                }
                !(scenario == "upFails" && it == 1 || scenario == "downFails" && it == 0)
            }
            val success = runCatching { send() }.getOrDefault(false)
            assertEquals(scenario, scenario == "control", success)
            assertFalse(send())
            gate.end(task)
            active = true
            val next = gate.begin { true }
            gate.bind(next, focus)
            assertFalse(send())
            val expected = when (scenario) {
                "control" -> listOf(0,1)
                "afterDown", "serviceDeath", "switchAfterDown", "downFails" -> listOf(0,3)
                "upFails" -> listOf(0,1,3)
                else -> emptyList()
            }
            assertEquals(scenario, expected, events)
        }
    }
}
