"""竞技场对手积分读数与无名单条件下的积分排序回归。

判据分两层，用例也按两层写：

1. **读数层**（``games/epic7/arena_points.py``）：两张真帧上六个数字必须全对，
   空白帧必须三行全是 ``None`` —— 读不出时**不许拿 0 顶替**。
2. **决策层**（``ArenaStateMachine.rank_opponents``）：偏好只排序、不否决；
   全部读不出则采用注入的选择器（默认随机），动作依据应记录积分读数缺失。

⚠️ 读数依赖可选依赖 ``rapidocr-onnxruntime``：没装就整组跳过，与支线倒计时同一步调。
"""

import importlib.util
import unittest
from pathlib import Path
from unittest.mock import patch

import cv2
import numpy as np

import pytest
from auto_game_unified.games.epic7.arena import ArenaStateMachine, build_templates


ROOT = Path(__file__).resolve().parents[1]
FIXTURES = ROOT / "tests" / "fixtures" / "epic7_arena"
TEMPLATES = ROOT / "games" / "epic7" / "templates"
REFERENCE = (1920, 1080)

HAS_OCR = importlib.util.find_spec("rapidocr_onnxruntime") is not None
NEEDS_OCR = unittest.skipUnless(
    HAS_OCR, "没装可选的 OCR 依赖（rapidocr-onnxruntime）"
)


def load_frame(name: str) -> np.ndarray:
    image = cv2.imread(str(FIXTURES / f"{name}.png"))
    assert image.shape == (1080, 1920, 3)
    return cv2.cvtColor(image, cv2.COLOR_BGR2RGB)


def build_machine(**kwargs) -> ArenaStateMachine:
    return ArenaStateMachine(build_templates(TEMPLATES), **kwargs)


@NEEDS_OCR
class PointsReadingTests(unittest.TestCase):
    """读数层：真帧上必须读对，空白帧必须说「不知道」。"""

    @classmethod
    def setUpClass(cls):
        from auto_game_unified.games.epic7 import arena_points

        cls.enterClassContext(patch.object(arena_points, "_OCR_ENGINE", None))

    def test_points_detector_does_not_upscale_the_short_edge(self):
        from auto_game_unified.games.epic7 import arena_points

        with (
            patch.object(arena_points, "_OCR_ENGINE", None),
            patch("rapidocr_onnxruntime.RapidOCR") as constructor,
        ):
            self.assertIs(arena_points._ocr_engine(), constructor.return_value)
        constructor.assert_called_once_with(det_limit_type="max", det_model_path=None)

    def test_ocr_session_uses_one_compute_thread(self):
        from auto_game_unified.games.epic7 import arena_points

        engine = arena_points._ocr_engine()
        options = engine.text_recognizer.session.session.get_session_options()
        self.assertEqual(1, options.intra_op_num_threads)
        self.assertEqual(1, options.inter_op_num_threads)

    def test_reads_the_three_rows_on_a_recorded_list(self):
        from auto_game_unified.games.epic7.arena_points import read_opponent_points

        # 原图实测值：积分5 / 积分5 / 积分5
        self.assertEqual((5, 5, 5), read_opponent_points(load_frame("weekly_reward_claimed_live_20261117")))

    def test_reads_three_digit_points_on_another_frame(self):
        from auto_game_unified.games.epic7.arena_points import read_opponent_points

        # 原图另一种取值：积分4 / 积分4 / 积分4615（多位数也要读全）
        self.assertEqual((4, 4, 4615), read_opponent_points(load_frame("failed_first_opponent")))

    def test_blank_screen_reports_all_unknown_instead_of_zero(self):
        from auto_game_unified.games.epic7.arena_points import read_opponent_points

        # ⚠️ 三态的意义就在这条：读不出时不许返回 (0, 0, 0) —— 那会让「积分最低」
        # 的偏好挑中一行根本不知道分数的对手。
        frame = np.zeros((REFERENCE[1], REFERENCE[0], 3), dtype=np.uint8)
        self.assertEqual((None, None, None), read_opponent_points(frame))

    def test_nickname_containing_the_word_is_ignored(self):
        """证伪：昵称里带「积分」字样不许被当成读数。"""
        from auto_game_unified.games.epic7 import arena_points

        frame = load_frame("weekly_reward_claimed_live_20261117").copy()
        # 抹掉三行真正的积分数值，只留两行昵称文字所在的横向位置
        for y in arena_points._CONTENT_ROW_BASELINES:
            frame[y - 14 : y + 30, 560:820] = 0
        self.assertEqual((None, None, None), arena_points.read_opponent_points(frame))


class PreferenceDecisionTests(unittest.TestCase):
    """决策层：排序、不否决、读不出就退回、每页只读一次。"""

    def test_highest_points_picks_the_top_row(self):
        machine = build_machine(choose_opponent=lambda safe: safe[0])
        machine.opponent_preference = "highest"
        with patch(
            "auto_game_unified.games.epic7.arena.read_opponent_points",
            return_value=(10, 900, 300),
        ):
            action = machine.next_action(load_frame("weekly_reward_claimed_live_20261117"))
        self.assertEqual("select-opponent", action.name)
        self.assertEqual(1, machine._selected_opponent)
        self.assertIn("积分最高", action.reason)
        self.assertIn("第2行 900", action.reason)

    def test_lowest_points_picks_the_bottom_row(self):
        machine = build_machine(choose_opponent=lambda safe: safe[0])
        machine.opponent_preference = "lowest"
        with patch(
            "auto_game_unified.games.epic7.arena.read_opponent_points",
            return_value=(10, 900, 300),
        ):
            action = machine.next_action(load_frame("weekly_reward_claimed_live_20261117"))
        self.assertEqual(0, machine._selected_opponent)
        self.assertIn("积分最低", action.reason)

    def test_preference_off_never_reads_the_screen(self):
        machine = build_machine(choose_opponent=lambda safe: safe[-1])
        with patch(
            "auto_game_unified.games.epic7.arena.read_opponent_points"
        ) as reader:
            action = machine.next_action(load_frame("weekly_reward_claimed_live_20261117"))
        reader.assert_not_called()
        self.assertEqual(2, machine._selected_opponent)
        self.assertIn("未指定对手偏好", action.reason)

    def test_unreadable_points_fall_back_to_the_old_pick_and_say_so(self):
        """三行都读不出时调用注入选择器，原因记录积分偏好未生效。"""
        machine = build_machine(choose_opponent=lambda safe: max(safe))
        machine.opponent_preference = "highest"
        with patch(
            "auto_game_unified.games.epic7.arena.read_opponent_points",
            return_value=(None, None, None),
        ):
            action = machine.next_action(load_frame("weekly_reward_claimed_live_20261117"))
        self.assertEqual(2, machine._selected_opponent)
        self.assertIn("对手偏好未生效", action.reason)
        self.assertIn("第1/2/3行积分读不出", action.reason)
        self.assertIn("按当前选敌策略挑选", action.reason)
        self.assertIn("选中第3行", action.reason)
        self.assertNotIn("按原顺序", action.reason)

    def test_partially_readable_rows_still_rank_among_the_known(self):
        machine = build_machine(choose_opponent=lambda safe: safe[0])
        machine.opponent_preference = "lowest"
        with patch(
            "auto_game_unified.games.epic7.arena.read_opponent_points",
            return_value=(None, 900, 300),
        ):
            action = machine.next_action(load_frame("weekly_reward_claimed_live_20261117"))
        # 第 1 行读不出 ⇒ 不参与；第 3 行 300 比第 2 行 900 低 ⇒ 选第 3 行。
        self.assertEqual(2, machine._selected_opponent)
        self.assertIn("未参与", action.reason)
        self.assertNotIn("按当前选敌策略挑选", action.reason)

    def test_one_read_per_page_even_under_preview(self):
        """空跑 + 正式各调一次 ``next_action``，只许 OCR 一次。"""
        machine = build_machine(choose_opponent=lambda safe: safe[0])
        machine.opponent_preference = "highest"
        frame = load_frame("weekly_reward_claimed_live_20261117")
        with patch(
            "auto_game_unified.games.epic7.arena.read_opponent_points",
            return_value=(10, 900, 300),
        ) as reader:
            machine.preview(frame)
            machine.next_action(frame)
        self.assertEqual(1, reader.call_count)

    def test_cache_is_dropped_when_the_list_is_refreshed(self):
        machine = build_machine(choose_opponent=lambda safe: safe[0])
        machine.opponent_preference = "highest"
        machine._points = (1, 2, 3)
        machine._points_attempts = 1
        machine._reset_points()
        self.assertIsNone(machine._points)
        self.assertEqual(0, machine._points_attempts)


if __name__ == "__main__":
    unittest.main()


@NEEDS_OCR
def test_production_points_use_an_interior_content_view(monkeypatch):
    from auto_game_unified.games.epic7 import arena_points

    original = load_frame("failed_first_opponent")
    real_ocr = arena_points.run_ocr
    calls = []

    def observe_ocr(engine, crop):
        calls.append(crop.shape)
        assert np.array_equal(crop, cv2.resize(original[344:784, 560:820], (520, 880),
                                              interpolation=cv2.INTER_CUBIC))
        return real_ocr(engine, crop)

    monkeypatch.setattr(arena_points, "run_ocr", observe_ocr)
    assert arena_points.read_opponent_points(original) == (4, 4, 4615)
    assert calls == [(880, 520, 3)]


@NEEDS_OCR
def test_opponent_content_geometry_does_not_mistake_npc_rows_or_rescale_archives():
    from auto_game_unified.games.epic7 import arena_points

    npc = load_frame("npc_list")
    reduced = cv2.resize(load_frame("failed_first_opponent"), (1519, 853), interpolation=cv2.INTER_AREA)
    assert arena_points.read_opponent_points(npc) == (None, None, None)
    with pytest.raises(ValueError):
        arena_points.read_opponent_points(reduced)


def test_points_parser_accepts_zero_and_multidigit_values_but_ignores_nicknames(monkeypatch):
    from auto_game_unified.games.epic7 import arena_points

    # 合成的 OCR 返回值，仅验证解析及行位置语义，不冒充实机截图。
    def word(text, absolute_y):
        top = (absolute_y - 344) * 2
        return ([[0, top], [100, top], [100, top + 40], [0, top + 40]], text, 0.99)

    engine = object()
    monkeypatch.setattr(arena_points, "_ocr_engine", lambda: engine)
    frame = load_frame("failed_first_opponent")
    for values in ((0, 102, 154), (50, 75, 998)):
        items = [word(f"积分{value}", y) for value, y in zip(values, (367, 559, 751), strict=True)]
        items.extend((word("昵称积分999", 367), word("积分666", 440)))
        monkeypatch.setattr(arena_points, "run_ocr", lambda engine, crop, items=items: (items, None))
        assert arena_points.read_opponent_points(frame) == values

@NEEDS_OCR
def test_independent_window_roi_preserves_real_zero_and_multi_digit_ocr(monkeypatch):
    """Actual OCR on a historical local strip; never a valid complete game frame."""
    from auto_game_unified.games.epic7 import arena_points

    source = ROOT / "tests/fixtures/epic7_arena_points/opponent_points_window_roi.png"
    raw = cv2.imread(str(source), cv2.IMREAD_COLOR)
    assert raw is not None and raw.shape == (440, 260, 3)
    # Exact continuous historical pixels (560,396,260,440), no resize on disk.
    # The existing production OCR scaling is applied only for this local reader test.
    pixels = cv2.cvtColor(raw, cv2.COLOR_BGR2RGB)
    enlarged = cv2.resize(pixels, (520, 880), interpolation=cv2.INTER_CUBIC)
    engine = arena_points._ocr_engine()
    assert engine is not None
    captured = arena_points.run_ocr(engine, enlarged)
    assert captured[0], "real OCR must produce the historical local digit lines"

    # Feed actual local OCR output into the production row parser explicitly as a
    # controlled substitute. The original-frame geometry and ROI extraction are
    # independently tested on the two real full-size current screenshots.
    monkeypatch.setattr(arena_points, "run_ocr", lambda _engine, _crop: captured)
    assert arena_points.read_opponent_points(load_frame("failed_first_opponent")) == (0, 102, 154)
