"""装备制作路线的夹具驱动测试（2026-11-17 模拟器真机帧）。

口径与其余路线一致：用**完整截图**按真实顺序驱动状态机，断言动作名与坐标，
而不是拿局部模板互相打。夹具全部来自当日实机，见
``tests/fixtures/epic7_craft_equipment/``。
"""

from __future__ import annotations

import unittest
from dataclasses import replace
from pathlib import Path
from unittest.mock import patch

import cv2
import numpy as np

from auto_game_unified.core.frame_geometry import render_view, to_render_point
from auto_game_unified.core.matcher import (
    configure_overseas_text, matching_backend, overseas_text_scope,
)
from auto_game_unified.games.epic7.craft_equipment import (
    CraftEquipmentStateMachine,
    CraftPage,
    CraftPlan,
    build_craft_equipment_templates,
)
from auto_game_unified.games.epic7.unknown_screen import UnrecognizedScreen

ROOT = Path(__file__).resolve().parents[1]
TEMPLATES = ROOT / "games" / "epic7" / "templates"
FIXTURES = ROOT / "tests" / "fixtures" / "epic7_craft_equipment"


def frame(name: str) -> np.ndarray:
    image = cv2.imread(str(FIXTURES / f"{name}.png"))
    if image is None:
        raise AssertionError(f"夹具缺失：{name}.png")
    return image


class CraftEquipmentMachineTest(unittest.TestCase):
    def machine(self, **kwargs) -> CraftEquipmentStateMachine:
        plan = CraftPlan(**kwargs)
        return CraftEquipmentStateMachine(
            build_craft_equipment_templates(TEMPLATES), plan=plan
        )

    def test_page_recognition_covers_every_stable_page(self) -> None:
        cases = {
            "home": CraftPage.HOME,
            "qty_1": CraftPage.SELECTED,
            "qty_10": CraftPage.SELECTED,
            "confirm": CraftPage.CONFIRM,
            "confirm_from_result": CraftPage.CONFIRM,
            "confirm_from_tidy": CraftPage.CONFIRM,
            "result": CraftPage.RESULT,
            "tidy": CraftPage.TIDY,
            "quick_selected": CraftPage.TIDY,
            "after_sell": CraftPage.TIDY,
            "sell_confirm": CraftPage.SELL_CONFIRM,
            "extract_confirm": CraftPage.EXTRACT_CONFIRM,
        }
        machine = self.machine()
        for name, expected in cases.items():
            with self.subTest(fixture=name):
                self.assertIs(machine.observe_page(frame(name)), expected)

    def test_original_observation_keeps_receipt_and_modal_precedence(self) -> None:
        cases = {
            "home": CraftPage.HOME,
            "qty_1": CraftPage.SELECTED,
            "qty_10": CraftPage.SELECTED,
            "confirm": CraftPage.CONFIRM,
            "confirm_from_result": CraftPage.CONFIRM,
            "confirm_from_tidy": CraftPage.CONFIRM,
            "result": CraftPage.RESULT,
            "tidy": CraftPage.TIDY,
            "quick_selected": CraftPage.TIDY,
            "after_sell": CraftPage.TIDY,
            "sell_confirm": CraftPage.SELL_CONFIRM,
            "extract_confirm": CraftPage.EXTRACT_CONFIRM,
        }
        machine = self.machine()
        for name, page in cases.items():
            with self.subTest(fixture=name):
                old = frame(name)
                actual = machine.observe_original(render_view(old).copy())
                self.assertEqual(actual, machine.observation(old))
                self.assertIs(actual.page, page)
                self.assertIs(actual.quantity_is_ten, name == "qty_10")
        for name in ("craft_menu_pc_live_20261204", "result_pc_live_20261205"):
            with self.subTest(fixture=name):
                old = frame(name)
                self.assertEqual(machine.observe_original(render_view(old).copy()), machine.observation(old))
        self.assertEqual(machine.completed_cycles, 0)
        self.assertIs(machine.state, CraftPage.HOME)

    def test_short_selection_anchor_keeps_tidy_boundary_and_modal_precedence(self) -> None:
        machine = self.machine()
        anchor = machine.templates.evidence.atom("quick_select_button")
        self.assertEqual(anchor.threshold, 0.90)
        self.assertEqual(anchor.region, (100, 1000, 250, 100))
        self.assertEqual(machine.templates.quick_select_button.shape[:2], (58, 62))
        tidy_pages = {"tidy", "quick_selected", "after_sell"}
        modal_pages = {
            "confirm_from_tidy": CraftPage.CONFIRM,
            "sell_confirm": CraftPage.SELL_CONFIRM,
            "extract_confirm": CraftPage.EXTRACT_CONFIRM,
        }
        for backend, overseas in (("pc", False), ("emulator", False), ("emulator", True)):
            with matching_backend(backend), overseas_text_scope():
                configure_overseas_text(overseas)
                for path in sorted(FIXTURES.glob("*.png")):
                    with self.subTest(backend=backend, overseas=overseas, fixture=path.stem):
                        legacy = frame(path.stem)
                        original = render_view(legacy).copy()
                        page = machine.observation(legacy).page
                        self.assertIs(machine.observe_original(original).page, page)
                        if path.stem in tidy_pages:
                            self.assertIs(page, CraftPage.TIDY)
                            match = machine._locate(legacy, "quick_select_button")
                            native = machine._locate(original, "quick_select_button", content_pixels=True)
                            self.assertIsNotNone(match)
                            self.assertEqual(native, replace(match, center=to_render_point(match.center)))
                            # The cropped text lies within the original selection button.
                            self.assertTrue(139 <= match.center[0] < 263)
                            self.assertTrue(1026 <= match.center[1] < 1084)
                        elif path.stem in modal_pages:
                            self.assertIs(page, modal_pages[path.stem])
                        else:
                            self.assertIsNot(page, CraftPage.TIDY)
                            self.assertIsNone(machine._locate(legacy, "quick_select_button"))

    def test_short_confirmation_atom_distinguishes_recorded_pages(self) -> None:
        machine = self.machine()
        confirmed = {"confirm", "confirm_from_result", "confirm_from_tidy"}
        anchor = machine.templates.evidence.atom("confirm_hint")
        self.assertEqual(anchor.threshold, 0.90)
        self.assertEqual(anchor.region, (690, 420, 130, 60))
        self.assertEqual(machine.templates.confirm_hint.shape[:2], (35, 61))
        for backend, overseas in (("pc", False), ("emulator", False), ("emulator", True)):
            with matching_backend(backend), overseas_text_scope():
                configure_overseas_text(overseas)
                for path in sorted(FIXTURES.glob("*.png")):
                    with self.subTest(backend=backend, overseas=overseas, fixture=path.stem):
                        original = render_view(frame(path.stem)).copy()
                        body = machine._locate(original, "confirm_hint", content_pixels=True)
                        button = machine._locate(original, "confirm_craft_button", content_pixels=True)
                        self.assertEqual(body is not None, path.stem in confirmed)
                        self.assertEqual(body is not None and button is not None, path.stem in confirmed)

    def test_original_anchor_keeps_craft_and_tidy_physical_points(self) -> None:
        samples = {
            "confirm": "confirm_craft_button",
            "result": "tidy_button",
            "sell_confirm": "popup_confirm_button",
            "extract_confirm": "extract_confirm_button",
        }
        machine = self.machine()
        for name, anchor in samples.items():
            with self.subTest(fixture=name, anchor=anchor):
                old = frame(name)
                expected = machine._locate(old, anchor)
                actual = machine._locate(render_view(old).copy(), anchor, content_pixels=True)
                self.assertIsNotNone(expected)
                self.assertEqual(actual, replace(expected, center=to_render_point(expected.center)))

    def test_original_hunt_identifies_each_target_from_each_recorded_tab(self) -> None:
        points = {
            "dragon": (295, 162),
            "golem": (452, 162),
            "banshee": (601, 162),
            "azimanak": (750, 162),
            "caides": (897, 162),
        }
        for active in points:
            raw = render_view(frame(f"hunt_{active}"))[:, :, ::-1].copy()
            for target, point in points.items():
                with self.subTest(active=active, target=target):
                    self.assertEqual(
                        self.machine(hunt=target).locate_original_hunt(raw),
                        (point, target == active),
                    )

    def test_original_hunt_uses_the_same_evidence_on_archived_pc_pages(self) -> None:
        for name in ("craft_menu_pc_live_20261204", "craft_menu_timeout_pc_live_20261204"):
            raw = render_view(frame(name))[:, :, ::-1].copy()
            with self.subTest(fixture=name):
                self.assertEqual(self.machine(hunt="dragon").locate_original_hunt(raw), ((295, 162), True))
                self.assertEqual(self.machine(hunt="banshee").locate_original_hunt(raw), ((601, 162), False))

    def test_original_hunt_follows_shifted_row_and_rejects_uncertain_selection(self) -> None:
        raw = render_view(frame("hunt_golem"))[:, :, ::-1].copy()
        shift = raw.copy()
        row = raw[112:210, 220:970].copy()
        shift[112:221, 220:987] = 0
        shift[123:221, 237:987] = row
        machine = self.machine(hunt="caides")
        self.assertEqual(machine.locate_original_hunt(shift), ((914, 173), False))
        duplicate_glow = raw.copy()
        duplicate_glow[178:193, 869:925] = duplicate_glow[178:193, 424:480]
        self.assertIsNone(machine.locate_original_hunt(duplicate_glow))
        missing = raw.copy()
        missing[112:210, 850:940] = 0
        self.assertIsNone(machine.locate_original_hunt(missing))
        with self.subTest("blocked by modal"):
            covered = render_view(frame("confirm"))[:, :, ::-1].copy()
            covered[112:210, 220:970] = row
            self.assertIsNone(machine.locate_original_hunt(covered))

    def test_original_slots_use_the_same_layout_for_all_five_hunts(self) -> None:
        targets = {
            "weapon": (758, 327), "helmet": (529, 462), "armor": (529, 719),
            "necklace": (989, 461), "ring": (989, 719), "boots": (758, 854),
        }
        with matching_backend("emulator"):
            for hunt in ("dragon", "golem", "banshee", "azimanak", "caides"):
                raw = render_view(frame(f"hunt_{hunt}"))[:, :, ::-1].copy()
                for slot, point in targets.items():
                    with self.subTest(hunt=hunt, slot=slot):
                        machine = self.machine(hunt=hunt, slot=slot)
                        self.assertEqual(machine.locate_original_slot(raw), (point, False))
                        self.assertEqual(machine.completed_cycles, 0)
                        self.assertIs(machine.state, CraftPage.HOME)

    def test_original_slot_selection_matches_archived_card_highlight(self) -> None:
        cases = (
            ("emulator", "qty_1", "weapon"),
            ("emulator", "slot_helmet", "helmet"),
            ("emulator", "slot_armor", "armor"),
            ("emulator", "slot_necklace", "necklace"),
            ("emulator", "slot_ring", "ring"),
            ("emulator", "slot_boots", "boots"),
            ("pc", "craft_menu_pc_live_20261204", "weapon"),
            ("pc", "craft_menu_timeout_pc_live_20261204", "weapon"),
        )
        for backend, name, selected in cases:
            raw = render_view(frame(name))[:, :, ::-1].copy()
            with self.subTest(fixture=name), matching_backend(backend):
                target = self.machine(slot=selected).locate_original_slot(raw)
                self.assertIsNotNone(target)
                self.assertTrue(target[1])
                other = self.machine(slot="armor" if selected == "weapon" else "weapon")
                target = other.locate_original_slot(raw)
                self.assertIsNotNone(target)
                self.assertFalse(target[1])

    def test_original_slot_layout_follows_panel_shift_and_rejects_ambiguous_pixels(self) -> None:
        raw = render_view(frame("hunt_dragon"))[:, :, ::-1].copy()
        machine = self.machine(slot="ring")
        shifted = raw.copy()
        panel = raw[243:936, 452:1070].copy()
        shifted[243:949, 452:1090] = 0
        shifted[256:949, 472:1090] = panel
        self.assertEqual(machine.locate_original_slot(shifted), ((1009, 732), False))

        missing = raw.copy()
        missing[660:692, 930:974] = 0
        self.assertIsNone(machine.locate_original_slot(missing))

        duplicate = raw.copy()
        duplicate[535:558, 655:686] = raw[272:295, 707:738]
        self.assertIsNone(machine.locate_original_slot(duplicate))

        two_selected = render_view(frame("slot_armor"))[:, :, ::-1].copy()
        selected_ring = render_view(frame("slot_ring"))[:, :, ::-1]
        two_selected[643:781, 916:1060] = selected_ring[643:781, 916:1060]
        self.assertIsNone(machine.locate_original_slot(two_selected))

    def test_original_slot_blocks_wrong_hunt_and_non_craft_pages(self) -> None:
        raw = render_view(frame("hunt_dragon"))[:, :, ::-1].copy()
        self.assertIsNone(self.machine(hunt="banshee").locate_original_slot(raw))
        for name in ("confirm", "result", "tidy", "sell_confirm", "extract_confirm"):
            with self.subTest(fixture=name):
                other = render_view(frame(name))[:, :, ::-1].copy()
                self.assertIsNone(self.machine().locate_original_slot(other))

    def test_original_craft_does_not_inherit_old_hunt_or_confirm_dialog(self) -> None:
        def raw(name: str) -> np.ndarray:
            return render_view(frame(name))[:, :, ::-1].copy()

        machine = CraftEquipmentStateMachine(
            build_craft_equipment_templates(TEMPLATES),
            plan=CraftPlan(hunt="banshee"),
            content_pixels=True,
        )
        fresh = machine.next_action(raw("qty_10"))
        self.assertTrue(fresh.content_pixels)
        self.assertEqual((fresh.name, fresh.point), ("select-hunt", (601, 162)))
        next_action = machine.next_action(raw("hunt_banshee"))
        self.assertEqual(next_action.name, "select-slot")

        machine.plan = CraftPlan()
        with self.assertRaisesRegex(UnrecognizedScreen, "没有本轮"):
            machine.next_action(raw("confirm"))
        action, _ = machine.preview(raw("qty_10"))
        self.assertEqual(action.name, "open-confirm")
        with self.assertRaisesRegex(UnrecognizedScreen, "没有本轮"):
            machine.next_action(raw("confirm"))
        self.assertEqual(machine.next_action(raw("qty_10")).name, "open-confirm")
        self.assertEqual(machine.next_action(raw("confirm")).name, "confirm-craft")

    def test_original_craft_refuses_contradictory_quantity_highlights(self) -> None:
        one = render_view(frame("qty_1"))[:, :, ::-1]
        contradictory = render_view(frame("qty_10"))[:, :, ::-1].copy()
        contradictory[717:773, 1743:1818] = one[717:773, 1743:1818]
        machine = CraftEquipmentStateMachine(
            build_craft_equipment_templates(TEMPLATES), content_pixels=True,
        )
        with self.assertRaisesRegex(UnrecognizedScreen, "档位存在冲突"):
            machine.next_action(contradictory)

    def test_original_craft_rejects_historical_tidy_and_result(self) -> None:
        for name in ("result", "tidy", "sell_confirm", "extract_confirm"):
            with self.subTest(fixture=name):
                machine = CraftEquipmentStateMachine(
                    build_craft_equipment_templates(TEMPLATES), content_pixels=True,
                )
                original = render_view(frame(name))[:, :, ::-1].copy()
                with self.assertRaises(UnrecognizedScreen):
                    machine.next_action(original)
                self.assertEqual(machine.completed_cycles, 0)

    def test_original_quantity_target_follows_the_inactive_ten(self) -> None:
        machine = self.machine()
        original = render_view(frame("qty_1")).copy()
        target = machine.locate_original_quantity_change(original)
        self.assertEqual(target, (1859, 746))

        # Translate only the selector; the rest of the original archived page is untouched.
        moved = original.copy()
        panel = original[714:782, 1737:1906].copy()
        moved[714:782, 1737:1906] = 0
        moved[723:791, 1719:1888] = panel
        self.assertEqual(machine.locate_original_quantity_change(moved), (1841, 755))
        self.assertEqual(machine.completed_cycles, 0)

    def test_original_quantity_without_positive_evidence_has_no_target(self) -> None:
        machine = self.machine()
        for name in ("qty_10", "confirm", "result", "sell_confirm"):
            with self.subTest(fixture=name):
                self.assertIsNone(machine.locate_original_quantity_change(render_view(frame(name)).copy()))
        original = render_view(frame("qty_1")).copy()
        for lo, hi in ((1743, 1818), (1839, 1879)):
            with self.subTest(missing_slice=(lo, hi)):
                missing = original.copy()
                missing[717:773, lo:hi] = 0
                self.assertIsNone(machine.locate_original_quantity_change(missing))

    def test_original_quantity_rejects_a_second_ten_or_wrong_alignment(self) -> None:
        machine = self.machine()
        original = render_view(frame("qty_1")).copy()
        glyph = original[730:762, 1839:1879].copy()
        duplicated = original.copy()
        duplicated[730:762, 1685:1725] = glyph
        self.assertIsNone(machine.locate_original_quantity_change(duplicated))
        displaced = original.copy()
        displaced[730:762, 1839:1879] = 0
        displaced[701:733, 1839:1879] = glyph
        self.assertIsNone(machine.locate_original_quantity_change(displaced))

    def test_dark_frame_is_not_a_click(self) -> None:
        machine = self.machine()
        with self.assertRaises(UnrecognizedScreen):
            machine.next_action(np.zeros((1132, 1982, 3), dtype=np.uint8))

    def test_pc_live_craft_menu_is_recognized(self) -> None:
        """2026-12-04 PC 现场帧（制作次数 1/10）：曾判「装备制作画面未识别」。"""
        machine = self.machine()
        screen = frame("craft_menu_pc_live_20261204")
        self.assertIs(machine.observe_page(screen), CraftPage.SELECTED)
        self.assertEqual(machine.next_action(screen).name, "select-slot")

    def test_pc_live_timeout_frame_is_recognized(self) -> None:
        machine = self.machine()
        screen = frame("craft_menu_timeout_pc_live_20261204")
        self.assertIs(machine.observe_page(screen), CraftPage.SELECTED)
        self.assertEqual(machine.next_action(screen).name, "select-slot")

    def test_two_rounds_without_tidy(self) -> None:
        machine = self.machine(cycles=2, tidy="none")

        first = machine.next_action(frame("home"))
        self.assertEqual(first.name, "select-hunt")
        self.assertEqual(first.point, (297, 215))

        second = machine.next_action(frame("home"))
        self.assertEqual(second.name, "select-slot")
        self.assertEqual(second.point, (762, 379))

        # 档位是 1：必须先点「10」，不许直接制作。
        quantity = machine.next_action(frame("qty_1"))
        self.assertEqual(quantity.name, "set-quantity-10")

        confirm = machine.next_action(frame("qty_10"))
        self.assertEqual(confirm.name, "open-confirm")

        craft = machine.next_action(frame("confirm"))
        self.assertEqual(craft.name, "confirm-craft")
        self.assertEqual(machine.completed_cycles, 0)

        # 结果页出现才算一炉做成。
        again = machine.next_action(frame("result"))
        self.assertEqual(again.name, "again")
        self.assertEqual(machine.completed_cycles, 1)

        machine.next_action(frame("confirm_from_result"))
        done = machine.next_action(frame("result"))
        self.assertIsNone(done)
        self.assertEqual(machine.completed_cycles, 2)

    def test_sell_path_needs_quick_select_before_selling(self) -> None:
        machine = self.machine(cycles=3, tidy="sell")
        machine.next_action(frame("home"))
        machine.next_action(frame("home"))
        machine.next_action(frame("qty_10"))
        machine.next_action(frame("confirm"))
        self.assertEqual(machine.next_action(frame("result")).name, "open-tidy")

        tidy = machine.next_action(frame("tidy"))
        self.assertEqual(tidy.name, "quick-select")

        sell = machine.next_action(frame("quick_selected"))
        self.assertEqual(sell.name, "sell")

        confirm = machine.next_action(frame("sell_confirm"))
        self.assertEqual(confirm.name, "confirm-sell")

        again = machine.next_action(frame("after_sell"))
        self.assertEqual(again.name, "again-from-tidy")

    def test_extract_path_recognises_its_own_popup(self) -> None:
        machine = self.machine(cycles=3, tidy="extract")
        machine.next_action(frame("home"))
        machine.next_action(frame("home"))
        machine.next_action(frame("qty_10"))
        machine.next_action(frame("confirm"))
        machine.next_action(frame("result"))
        machine.next_action(frame("tidy"))
        self.assertEqual(machine.next_action(frame("quick_selected")).name, "extract")
        self.assertEqual(
            machine.next_action(frame("extract_confirm")).name, "confirm-extract"
        )

    def test_final_cycle_requires_selected_tidy_and_does_not_craft_again(self) -> None:
        for mode, popup in (("sell", "sell_confirm"), ("extract", "extract_confirm")):
            for cycles in (1, 2):
                with self.subTest(mode=mode, cycles=cycles):
                    machine = self.machine(cycles=cycles, tidy=mode)
                    for cycle in range(cycles):
                        self.assertEqual(machine.next_action(frame("confirm")).name, "confirm-craft")
                        self.assertEqual(machine.next_action(frame("result")).name, "open-tidy")
                        self.assertEqual(machine.next_action(frame("tidy")).name, "quick-select")
                        self.assertEqual(machine.next_action(frame("quick_selected")).name, mode)
                        if cycle + 1 == cycles:
                            self.assertEqual(machine.completed_cycles, cycle)
                            self.assertIsNone(machine.next_action(frame("tidy")))
                            self.assertEqual(machine.completed_cycles, cycle)
                        self.assertEqual(machine.next_action(frame(popup)).name, f"confirm-{mode}")
                        if cycle + 1 == cycles:
                            self.assertIsNone(machine.next_action(frame(popup)))
                            self.assertEqual(machine.completed_cycles, cycle)
                            self.assertIsNone(machine.next_action(frame("after_sell")))
                            self.assertEqual(machine.completed_cycles, cycles)
                            self.assertEqual(machine.finish_reason, "finish")
                            self.assertIsNone(machine.next_action(frame("confirm")))
                        else:
                            self.assertEqual(machine.next_action(frame("after_sell")).name, "again-from-tidy")

    def test_final_tidy_missing_action_anchor_is_not_completion(self) -> None:
        machine = self.machine(cycles=1, tidy="sell")
        machine.next_action(frame("confirm"))
        self.assertEqual(machine.next_action(frame("result")).name, "open-tidy")
        self.assertEqual(machine.next_action(frame("tidy")).name, "quick-select")
        locate = machine._locate

        def without_sell_anchor(screen, name):
            return None if name == "sell_button" else locate(screen, name)

        with patch.object(machine, "_locate", side_effect=without_sell_anchor), self.assertRaises(UnrecognizedScreen):
            machine.next_action(frame("tidy"))
        self.assertEqual(machine.completed_cycles, 0)
        self.assertEqual(machine.finish_reason, "")
        self.assertEqual(machine.next_action(frame("quick_selected")).name, "sell")

    def test_export_names_follow_the_game(self) -> None:
        plan = CraftPlan(hunt="banshee", slot="ring", tidy="none", cycles=1)
        self.assertEqual(plan.hunt_title, "报丧妖")
        self.assertEqual(plan.slot_title, "戒指")
        self.assertEqual(plan.total_items, 10)


if __name__ == "__main__":
    unittest.main()


# ---- 2026-12-04 现场：PC 钢铁工坊「未选部位」页（原仓库诊断帧，未入库）----
PC_DIAGNOSTICS = Path(
    r"D:/AI/codex/auto_game/auto_game_unified/runtime_diagnostics/epic7_craft_equipment"
)
_UNSELECTED_LIVE = PC_DIAGNOSTICS / "20261204_091735_296533_unknown_animated_page.png"


class PcHomePageTests(unittest.TestCase):
    """09:17 实跑：导航认得出钢铁工坊，本路线状态机却返回 None。

    底部「请选择要制作的装备。」原样 0.4661，公共限区文字能读到；
    页面身份与后续选项都由这行字守。
    """

    def setUp(self) -> None:
        if not _UNSELECTED_LIVE.is_file():
            self.skipTest("本机没有 2026-12-04 的未选部位帧")
        raw = cv2.imread(str(_UNSELECTED_LIVE), cv2.IMREAD_COLOR)
        assert raw is not None
        self.frame = cv2.cvtColor(raw, cv2.COLOR_BGR2RGB)[:1132, :1982]
        self.machine = CraftEquipmentStateMachine(
            build_craft_equipment_templates(TEMPLATES), plan=CraftPlan()
        )

    def test_unselected_page_is_home_and_offers_the_first_choice(self) -> None:
        self.assertIs(CraftPage.HOME, self.machine.observe_page(self.frame))

        action = self.machine.next_action(self.frame)

        self.assertEqual("select-hunt", action.name)
        # 落点在左侧分类列里，不是右上角的制作按钮。
        self.assertTrue(150 <= action.point[0] <= 460, action.point)
        self.assertTrue(120 <= action.point[1] <= 320, action.point)

    def test_page_without_the_hint_is_not_read_as_home(self) -> None:
        self.frame[980:1070, 600:1000] = 0

        self.assertIsNone(self.machine.observe_page(self.frame))
        with self.assertRaises(UnrecognizedScreen):
            self.machine.next_action(self.frame)
