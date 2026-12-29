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

        devices = "127.0.0.1:5555 device model:Test\nABC device model:Test\nDEF unauthorized"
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
        frames = [lobby, menu, page, menu, lobby]
        sent = []
        def click(point):
            sent.append(point)
            print("tap", point)
        run = phone.Session(lambda: frames[len(sent)], click, print, lambda: False)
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
        run.execute()
        self.assertEqual(len(sent), 4)


if __name__ == "__main__":
    unittest.main()
