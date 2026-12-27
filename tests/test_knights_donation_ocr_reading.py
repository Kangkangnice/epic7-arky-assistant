"""骑士团捐赠「点前读数统一 OCR」的业务规则回归测试（2026-12-07 拍板）。

守三件事：
1. 上限区读「已用 N/200」：N>170 才收工，N=170 仍可支援，读不出则不点支援转每周任务；
2. 持有/需求两侧统一走 OCR（模拟器与 PC 同一套），只有明确读出「持有≥需求」才点；
3. 读数失败不得静默 fail-open —— 上限读不出不点支援、某一行读不出跳过该行。
"""

from __future__ import annotations

import unittest
from pathlib import Path
from unittest.mock import patch

import cv2
from auto_game_unified.core.image_io import imread
import numpy as np

from auto_game_unified.games.epic7.knights_donation import (
    KnightsDonationStateMachine,
    build_knights_donation_templates,
)
from auto_game_unified.games.epic7.knights_support_digits import (
    RowNumbers,
    read_row_numbers_ocr,
)

ROOT = Path(__file__).resolve().parents[1]
TEMPLATES = ROOT / "games" / "epic7" / "templates" / "knights_donation"
FIXTURES = ROOT / "tests" / "fixtures" / "epic7_knights_donation"
PC_FIXTURES = FIXTURES.with_name("epic7_knights_donation_pc")


def screen(name: str, pc: bool = False) -> np.ndarray:
    directory = PC_FIXTURES if pc else FIXTURES
    bgr = imread(str(directory / f"{name}.png"), cv2.IMREAD_COLOR)
    assert bgr is not None, f"读不到夹具 {name}"
    return cv2.cvtColor(bgr, cv2.COLOR_BGR2RGB)


def machine() -> KnightsDonationStateMachine:
    return KnightsDonationStateMachine(build_knights_donation_templates(TEMPLATES))


class LimitReadingTests(unittest.TestCase):
    """规则 1：从上限区读「已用 N/200」，N>170 才收工。"""

    def test_reads_used_points_from_real_frames(self):
        from auto_game_unified.games.epic7.knights_donation import read_support_limit_used

        expected = {
            "support_limit_full": 200,
            "support_page": 30,
            "support_page_short_material": 90,
            "support_page_two_buttons": 30,
        }
        for name, used in expected.items():
            with self.subTest(frame=name):
                self.assertEqual(used, read_support_limit_used(screen(name)))

    def test_reads_used_points_from_pc_frames(self):
        from auto_game_unified.games.epic7.knights_donation import read_support_limit_used

        expected = {
            "resource_support_pc_live_20261205_zero_holding": 30,
            "resource_support_pc_live_20261102": 40,
            "request_receipt_pc_live_20261203": 0,
        }
        for name, used in expected.items():
            with self.subTest(frame=name):
                self.assertEqual(used, read_support_limit_used(screen(name, pc=True)))

    def test_used_180_closes_support_but_used_170_does_not(self):
        subject = machine()
        subject.request_done = True
        frame = screen("support_page_two_buttons")

        with patch(
            "auto_game_unified.games.epic7.knights_donation.read_support_limit_used",
            return_value=180,
        ):
            action = subject.next_action(frame)
        self.assertEqual("open-weekly-tab", action.name)
        self.assertIn("180/200", action.reason)

        subject = machine()
        subject.request_done = True
        with patch(
            "auto_game_unified.games.epic7.knights_donation.read_support_limit_used",
            return_value=170,
        ):
            action = subject.next_action(frame)
        self.assertEqual("support-one", action.name, "已用 170 时还能再支援一次（+30 正好到 200）")

    def test_unreadable_limit_skips_support_instead_of_clicking(self):
        subject = machine()
        subject.request_done = True
        frame = screen("support_page_two_buttons")

        with patch(
            "auto_game_unified.games.epic7.knights_donation.read_support_limit_used",
            return_value=None,
        ):
            action = subject.next_action(frame)

        self.assertEqual("open-weekly-tab", action.name)
        self.assertNotIn("得分", action.reason)
        self.assertIn("读不出", action.reason)


class RowReadingTests(unittest.TestCase):
    """规则 2：模拟器与 PC 同一套 OCR 读数。"""

    def test_simulator_rows_read_through_ocr(self):
        expected = {
            ("support_page_short_material", (1681, 517)): RowNumbers(1, 2),
            ("support_page_short_material", (1681, 712)): RowNumbers(225, 4),
            ("support_page_two_buttons", (1681, 517)): RowNumbers(0, 1),
            ("support_page_two_buttons", (1681, 712)): RowNumbers(5133, 1),
            ("support_page", (1681, 517)): RowNumbers(5133, 1),
        }
        for (name, center), numbers in expected.items():
            with self.subTest(row=f"{name}@{center[1]}"):
                self.assertEqual(numbers, read_row_numbers_ocr(screen(name), center))

    def test_pc_rows_read_through_the_same_ocr(self):
        frame = screen("resource_support_pc_live_20261205_zero_holding", pc=True)
        self.assertEqual(RowNumbers(0, 1), read_row_numbers_ocr(frame, (1681, 517)))

        frame = screen("resource_support_pc_live_20261102", pc=True)
        self.assertEqual(RowNumbers(2, 2), read_row_numbers_ocr(frame, (1681, 517)))

    def test_a_row_without_text_is_unreadable(self):
        frame = screen("guild_home_no_dot")
        self.assertEqual(RowNumbers(None, None), read_row_numbers_ocr(frame, (1681, 517)))


class NoFailOpenTests(unittest.TestCase):
    """规则 3：读数失败不点支援。"""

    def test_an_unreadable_row_is_skipped_not_clicked(self):
        subject = machine()
        subject.request_done = True
        frame = screen("support_page_short_material")

        with patch.object(
            subject, "_row_numbers", return_value=RowNumbers(None, None)
        ):
            action = subject.next_action(frame)

        self.assertNotEqual("support-one", action.name)
        self.assertIn(action.name, ("scroll-support", "open-weekly-tab"))

    def test_equal_holdings_and_required_is_clickable(self):
        subject = machine()
        subject.request_done = True
        frame = screen("support_page_two_buttons")

        with patch.object(
            subject, "_row_numbers", return_value=RowNumbers(2, 2)
        ):
            action = subject.next_action(frame)

        self.assertEqual("support-one", action.name)


if __name__ == "__main__":
    unittest.main()
