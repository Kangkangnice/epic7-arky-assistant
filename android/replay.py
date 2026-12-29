import io
import sys
import tempfile
import zipfile
import unittest
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
sandbox = tempfile.TemporaryDirectory()
with zipfile.ZipFile(sys.argv.pop(1)) as apk:
    with zipfile.ZipFile(io.BytesIO(apk.read("assets/chaquopy/app.imy"))) as app:
        app.extractall(sandbox.name)
sys.path.insert(0, sandbox.name)
sys.path.append(str(ROOT / "android"))


class AndroidTests(unittest.TestCase):
    def test_device(self):
        from install import select

        devices = "127.0.0.1:5555 device model:Test\nABC device model:Test transport_id:2\nDEF unauthorized"
        select(devices, "ABC", "Test")
        for serial in ("", "XYZ", "127.0.0.1:5555", "DEF"):
            with self.assertRaises(ValueError):
                select(devices, serial, "Test")
        with self.assertRaises(ValueError):
            select(devices + "\nABC device model:Test", "ABC", "Test")
        with self.assertRaises(ValueError):
            select(devices, "ABC", "Unknown")

    def test_no_desktop(self):
        __import__("phone")
        for name in ("window", "emulator_adb"):
            self.assertNotIn("auto_game_unified.core." + name, set(sys.modules))

    def test_replay(self):
        import phone
        from auto_game_unified.core.runtime import ManualStop
        from auto_game_unified.core.matcher import load_template

        samples = ROOT / "tests/fixtures"
        lobby, menu, page, popup = [
            load_template(str(samples / (name + ".png"))) for name in (
                "epic7_pet_adoption/lobby", "epic7_pet_adoption/quick_menu",
                "epic7_achievement/page_sim_live_20261109",
                "epic7_achievement/reward_popup_sim_live_20261109",
            )
        ]
        # Independent fixture annotations. Never used by the production navigator.
        transitions = [
            (lobby, (1820, 12, 1900, 94), menu),
            (menu, (1380, 694, 1489, 803), page),
            (page, (1820, 12, 1900, 94), menu),
            (menu, (1635, 844, 1744, 944), lobby),
        ]
        sent = []

        class Device:
            current = lobby
            def frame(self):
                import cv2
                return cv2.cvtColor(self.current, cv2.COLOR_RGB2RGBA).tobytes()

            def tap(self, x, y):
                if len(sent) >= len(transitions):
                    raise AssertionError("extra input")
                source, (left, top, right, bottom), target = transitions[len(sent)]
                if self.current is not source or not (left <= x <= right and top <= y <= bottom):
                    raise AssertionError(f"wrong target {x} {y}")
                sent.append((x, y))
                print("tap", x, y)
                self.current = target

            def stopped(self):
                return False

            def event(self, message):
                print(message)

        device = Device()
        click = sent.append
        run = phone.Session(lambda: lobby, click, print, lambda: False)
        for bad in (popup, lobby[:800], np.zeros_like(page), np.flip(page, 0).copy(), page):
            with self.assertRaises(RuntimeError):
                run.check(bad)
        for bad in (popup, np.zeros_like(page), menu, np.flip(page, 0).copy()):
            blocked = phone.Session(lambda bad=bad: bad, click, print, lambda: False)
            with self.assertRaises(RuntimeError):
                blocked.click((0, 0), blocked.steps[0].label)
        stopped = phone.Session(lambda: lobby, click, print, lambda: True)
        with self.assertRaises(ManualStop):
            stopped.click((0, 0), stopped.steps[0].label)
        with self.assertRaises(RuntimeError):
            run.verify(popup, "achievement")
        self.assertFalse(sent)
        phone.run(device, True)
        self.assertIs(device.current, lobby)
        self.assertEqual(len(sent), 4)
        with self.assertRaises(AssertionError):
            device.tap(*sent[-1])
        sent.clear()
        with self.assertRaises(AssertionError):
            device.tap(1431, 758)
        for fault in ("drop", "early", "popup", "wrong"):
            sent.clear()
            device = Device()
            original = device.tap
            def faulty(x, y, fault=fault, device=device, original=original):
                source = device.current
                original(x, y)
                if fault == "drop":
                    device.current = source
                if fault == "early" and len(sent) == 3:
                    device.current = lobby
                if fault == "popup":
                    device.current = popup
                if fault == "wrong":
                    device.current = page

            device.tap = faulty
            from unittest.mock import patch
            from auto_game_unified.games.epic7.navigation import Epic7Navigator
            init = Epic7Navigator.__init__
            def fast(nav, *args, init=init, **kwargs):
                init(nav, *args, transition_frames=3, sleep=lambda _: None, **kwargs)
            with patch.object(Epic7Navigator, "__init__", fast), self.assertRaises(RuntimeError):
                phone.run(device, True)
            self.assertEqual(len(sent), 3 if fault == "early" else 1)


if __name__ == "__main__":
    unittest.main()
