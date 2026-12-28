import unittest

import numpy as np

from auto_game_unified.core.supervisor import (
    SourceRetryGate,
    StableObservation,
    Watchdog,
    left_page,
    meaningful_change,
    meaningful_change_content,
    page_or_picture_changed,
    screens_are_identical,
)


class SupervisorTests(unittest.TestCase):
    def test_requires_two_consecutive_equal_observations(self):
        stable = StableObservation(required=2)

        self.assertFalse(stable.update("loading"))
        self.assertFalse(stable.update("stage"))
        self.assertTrue(stable.update("stage"))
        self.assertTrue(stable.update("stage"))
        self.assertFalse(stable.update("team"))

    def test_source_retry_requires_stability_interval_and_budget(self):
        now = [0.0]
        retry = SourceRetryGate(retry_seconds=2, now=lambda: now[0])
        self.assertFalse(retry.observe(True))
        self.assertTrue(retry.observe(True))
        self.assertFalse(retry.can_retry)
        for expected in (2, 3, 4):
            now[0] += 2
            retry.observe(True)
            retry.observe(True)
            self.assertTrue(retry.can_retry)
            retry.record_retry()
            self.assertEqual(expected, retry.attempts)
            self.assertFalse(retry.can_retry)
        now[0] += 2
        retry.observe(True)
        retry.observe(True)
        self.assertFalse(retry.can_retry)

    def test_untimed_retry_does_not_read_clock(self):
        def unexpected_clock_read():
            self.fail("untimed retry must not read the clock")

        retry = SourceRetryGate(now=unexpected_clock_read)
        for attempt in (2, 3, 4):
            retry.observe(True)
            retry.observe(True)
            self.assertTrue(retry.can_retry)
            retry.record_retry()
            self.assertEqual(attempt, retry.attempts)
        retry.observe(True)
        retry.observe(True)
        self.assertFalse(retry.can_retry)

    def test_unknown_resets_observation_and_known_exit_blocks_old_input(self):
        retry = SourceRetryGate()
        retry.observe(True)
        self.assertFalse(retry.observe(None))
        self.assertFalse(retry.observe(True))
        self.assertTrue(retry.observe(True))
        self.assertTrue(retry.can_retry)
        retry.observe(False)
        retry.observe(True)
        retry.observe(True)
        self.assertTrue(retry.source_left)
        self.assertFalse(retry.can_retry)

    def test_watchdog_tracks_progress_and_absolute_deadline(self):
        now = [0.0]
        watchdog = Watchdog(no_progress_seconds=45, absolute_seconds=180, now=lambda: now[0])
        now[0] = 40
        self.assertIsNone(watchdog.expired_reason())
        watchdog.progress()
        now[0] = 84
        self.assertIsNone(watchdog.expired_reason())
        now[0] = 86
        self.assertEqual("no_progress", watchdog.expired_reason())
        now[0] = 181
        self.assertEqual("absolute", watchdog.expired_reason())

    def test_meaningful_change_ignores_static_frame(self):
        before = np.zeros((720, 1280, 3), dtype=np.uint8)
        after = before.copy()
        after[150:500, 250:1000] = 20

        self.assertFalse(meaningful_change(before, before))
        self.assertTrue(meaningful_change(before, after))

    def test_screens_are_identical_is_zero_threshold_while_meaningful_change_is_not(self):
        """「画面冻住」与「画面有明显变化」是**两个量级的判据**，不许互相顶替。

        实测（``.workbuddy/_trans_frames/``，286 帧真机录帧）：月塔楼层列表**待机**
        两帧之间有 112 万个像素在变，但幅度只有 ±1~2 级 ⇒ 区域平均差只有 0.095~0.862，
        **全部低于** ``meaningful_change`` 的阈值 2.0；而**转场加载**那 50 对的区域
        平均差精确为 0.000（逐字节相同）。
        ⇒ 拿 ``meaningful_change`` 判冻住，会把待机整个判成「冻住」（判据恒真）。
        """
        frame = np.zeros((720, 1280, 3), dtype=np.uint8)
        frame[150:500, 250:1000] = 20

        self.assertTrue(screens_are_identical(frame, frame.copy()))
        self.assertFalse(screens_are_identical(None, frame))

        # 只差一个像素就不算「冻住」——真机待机的抖动正是这个量级。
        ticking = frame.copy()
        ticking[0, 0, 0] = 1
        self.assertFalse(screens_are_identical(frame, ticking))
        # ⚠️ 成对反证：同样这一对帧上，``meaningful_change`` 判「没动」
        # （单个像素被全屏平均摊薄到看不见）。两条判据的语义就在这里分岔。
        self.assertFalse(meaningful_change(frame, ticking))

    def test_screens_are_identical_rejects_a_shape_mismatch(self):
        """画幅变了（换向 / 换分辨率）不是「冻住」，别把两张不同尺度的图当成两帧。"""
        frame = np.zeros((720, 1280, 3), dtype=np.uint8)

        self.assertFalse(screens_are_identical(frame, frame[:719]))
        self.assertFalse(screens_are_identical(frame, np.zeros((720, 640, 3), dtype=np.uint8)))

    def test_left_page_only_accepts_a_real_page_change(self):
        """点击验收用**严格**判据：画面在动但没换页，不算这一下生效。

        实测（``runtime_logs/_probe_click_verify.py``）：同一页面的不同帧平均差
        11.10 / 12.95 / 45.03，而真实转场的相邻帧可以低到 **0.00** —— 两个区间完全
        重叠，画面差区分不了「原地在动」和「换页」。所以这条判据绝不能拿
        ``meaningful_change`` 兜底，否则大厅那种自带待机动画的页面上每一次点击
        都会被判成「生效」。
        """
        self.assertTrue(left_page("lobby", "arena_mode"))
        self.assertFalse(left_page("lobby", "lobby"))

    def test_page_or_picture_changed_accepts_animation_on_the_same_page(self):
        """返回验收用**宽松**判据：同一页但画面明显变化，也算生效。"""
        before = np.zeros((720, 1280, 3), dtype=np.uint8)
        animated = before.copy()
        animated[150:500, 250:1000] = 20

        self.assertTrue(page_or_picture_changed("lobby", before, "arena_mode", before))
        self.assertTrue(page_or_picture_changed("lobby", before, "lobby", animated))
        self.assertFalse(page_or_picture_changed("lobby", before, "lobby", before))


if __name__ == "__main__":
    unittest.main()


def test_content_motion_observes_calibrated_physical_hud_exclusion():
    before = np.zeros((1080, 1920, 3), dtype=np.uint8)
    after = before.copy()
    after[:, 1835:] = 255
    assert not meaningful_change(before, after)
    assert meaningful_change_content(before, after)
    assert not meaningful_change_content(after, after)
    assert not meaningful_change_content(None, after)
    # Independent direct pixel oracle ensures exact sample and intensity.
    x, y, w, h = 119, 129, 1744, 702
    contrast = np.abs(after[y:y+h, x:x+w].astype(np.int16) - before[y:y+h, x:x+w].astype(np.int16))
    assert meaningful_change_content(before, after) == (np.mean(contrast) >= 2.0)


def test_default_motion_uses_physical_proportional_roi_on_real_frames():
    from pathlib import Path
    from auto_game_unified.core import frame_geometry
    from auto_game_unified.tests.fixture_images import read_rgb_fixture

    root = Path(__file__).resolve().parents[1] / "tests" / "fixtures" / "epic7_navigation"
    a, b = (read_rgb_fixture(root / name) for name in (
        "lobby_animated_updated.png", "lobby_battle_event_badge_pc_live_20261203.png",
    ))
    frame_geometry.require_render_frame(a)
    frame_geometry.require_render_frame(b)
    width, height = 1920, 1080
    x1, x2 = round(width * 0.06), round(width * 0.94)
    y1, y2 = round(height * 0.16), round(height * 0.78)
    for after in (a, b):
        difference = np.abs(a[y1:y2, x1:x2].astype(np.int16) - after[y1:y2, x1:x2].astype(np.int16))
        assert meaningful_change(a, after) == (np.mean(difference) >= 2.0)


def test_historical_lobby_motion_pair_requires_authenticated_original():
    from pathlib import Path
    from auto_game_unified.core import frame_geometry
    from auto_game_unified.tests.fixture_images import read_rgb_fixture

    root = Path(__file__).resolve().parents[1] / "tests" / "fixtures" / "epic7_navigation"
    a, b = (read_rgb_fixture(root / name) for name in (
        "lobby.png", "lobby_battle_event_badge_pc_live_20261203.png",
    ))
    frame_geometry.require_render_frame(a)
    frame_geometry.require_render_frame(b)
    for after in (a, b):
        difference = np.abs(a[129:831, 119:1863].astype(np.int16) - after[129:831, 119:1863].astype(np.int16))
        assert meaningful_change_content(a, after) == (np.mean(difference) >= 2.0)


def test_freeze_gate_keeps_exact_equality_for_original_tower_frames():
    from pathlib import Path

    from auto_game_unified.core.supervisor import screens_are_identical_content
    from auto_game_unified.tests.fixture_images import read_rgb_fixture

    root = Path(__file__).resolve().parent / "fixtures" / "epic7_tower"
    before = read_rgb_fixture(root / "floor_list.png")
    after = read_rgb_fixture(root / "floor_list_2.png")
    assert screens_are_identical_content(before, before.copy())
    assert not screens_are_identical_content(before, after)
    assert not screens_are_identical_content(None, after)
    for y, x in ((0, 0), (1079, 1919)):
        changed = before.copy()
        changed[y, x, 0] ^= 1
        assert not screens_are_identical_content(before, changed)
