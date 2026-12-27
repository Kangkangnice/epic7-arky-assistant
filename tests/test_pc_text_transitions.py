"""PC text-anchor action transitions on captured regression frames."""

from pathlib import Path

import cv2
import pytest

from auto_game_unified.core import frame_geometry
from auto_game_unified.core.matcher import matching_backend
from auto_game_unified.core.visual_evidence import VisualKind
from auto_game_unified.games.epic7.arena import ArenaState, ArenaStateMachine, build_templates
from auto_game_unified.games.epic7.craft_equipment import (
    CraftEquipmentStateMachine,
    CraftPage,
    CraftPlan,
)
from auto_game_unified.games.epic7.expedition import ExpeditionState, ExpeditionStateMachine
from auto_game_unified.games.epic7.shared_text import (
    button_highlight_visible, find_foreground_white_text, foreground_text_is_bright,
)
from auto_game_unified.games.epic7.template_paths import resolve_template_dir
from auto_game_unified.games.epic7.unknown_screen import UnrecognizedScreen
from auto_game_unified.games.epic7.world_boss import WorldBossState, WorldBossStateMachine

ROOT = Path(__file__).resolve().parents[1]
TEMPLATES = resolve_template_dir(ROOT / "games" / "epic7" / "templates", "pc")


def frame(route, name):
    image = cv2.imread(str(ROOT / "tests" / "fixtures" / route / f"{name}.png"))
    assert image is not None
    image = cv2.cvtColor(image, cv2.COLOR_BGR2RGB)
    frame_geometry.require_render_frame(image)
    return image


def test_expedition_confirms_the_opened_nonempty_list_and_offers_a_single_card():
    machine = ExpeditionStateMachine(TEMPLATES / "expedition")
    assert machine.templates.evidence.atom("poster_embark").visual_kind is VisualKind.TEXT
    with matching_backend("pc"):
        home = frame("epic7_expedition", "home_pc_live_20261204")
        opened = frame("epic7_expedition", "posters_nonempty_pc_live_20261205")
        action = machine.next_action(home)
        assert action.name == "open-my-posters"
        assert machine.is_in_state(opened, ExpeditionState.POSTERS)
        machine.state = ExpeditionState.POSTERS
        action = machine.next_action(opened)
        assert action.name == "select-first-poster"
        assert 420 < action.point[0] < 620 and 658 < action.point[1] < 733
        first_point = action.point
        assert foreground_text_is_bright(opened, first_point, (1920, 1080))
        dimmed = opened.copy()
        dimmed[648:755, 410:625] //= 4
        assert not foreground_text_is_bright(dimmed, first_point, (1920, 1080))
        assert machine.is_in_state(dimmed, ExpeditionState.POSTERS)
        assert machine.next_action(dimmed) is None
        multiple = opened.copy()
        multiple[648:755, 760:975] = opened[648:755, 410:625]
        first = machine.next_action(multiple)
        assert first.name == "select-first-poster" and first.point == first_point
        difficulty = frame("epic7_expedition", "difficulty_3_selected")
        overlay = cv2.addWeighted(difficulty, 0.5, opened, 0.5, 0)
        assert machine.is_in_state(overlay, ExpeditionState.DIFFICULTY)
        assert not machine.is_in_state(overlay, ExpeditionState.POSTERS)
        assert machine.next_action(overlay) is None
        opened[648:748, 410:625] = 0
        assert not foreground_text_is_bright(opened, first_point, (1920, 1080))
        assert machine.is_in_state(opened, ExpeditionState.POSTERS)
        assert machine.next_action(opened) is None


def test_craft_retries_confirm_while_dialog_remains_and_counts_only_after_result():
    machine = CraftEquipmentStateMachine(TEMPLATES, plan=CraftPlan(cycles=2))
    with matching_backend("pc"):
        confirmation = frame("epic7_craft_equipment", "confirm_from_result")
        result = frame("epic7_craft_equipment", "result_pc_live_20261205")
        assert machine.observe_page(confirmation) is CraftPage.CONFIRM
        assert machine.next_action(frame("epic7_craft_equipment", "qty_10")).name == "open-confirm"
        action = machine.next_action(confirmation)
        assert action.name == "confirm-craft"
        # 确认框还挂着 = 这一下没生效，按公共口径同名补点。
        assert machine.next_action(confirmation).name == "confirm-craft"
        with pytest.raises(UnrecognizedScreen, match="没有本次运行的制作回执"):
            machine.next_action(frame("epic7_craft_equipment", "tidy"))
        assert machine.completed_cycles == 0
        assert machine.observe_page(result) is CraftPage.RESULT
        assert machine.next_action(result).name == "again"
        assert machine.total_items == 10
        assert machine.next_action(result).name == "again"
        assert machine.total_items == 10


def test_world_boss_changes_from_opening_chests_to_confirming_opened_rewards():
    machine = WorldBossStateMachine(TEMPLATES / "world_boss")
    with matching_backend("pc"):
        before = frame("epic7_world_boss", "level_reward_pc_live_20261203")
        opened = frame("epic7_world_boss", "level_reward_opened_pc_live_20261205")
        disabled = before.copy()
        button = disabled[889:1006, 800:1120]
        button[:] = cv2.cvtColor(cv2.cvtColor(button, cv2.COLOR_RGB2GRAY), cv2.COLOR_GRAY2RGB)
        assert button_highlight_visible(before, (960, 942), (1920, 1080))
        assert not button_highlight_visible(disabled, (960, 942), (1920, 1080))
        assert machine.next_action(disabled) is None
        open_action = machine.next_action(before)
        assert open_action.name == "open-all-chests" and open_action.point == (960, 942)
        assert machine.next_action(frame("epic7_world_boss", "battle_result")) is None
        assert machine.observe_page(opened) is WorldBossState.LEVEL_REWARD
        action = machine.next_action(opened)
        assert action.name == "confirm-level-reward"
        assert action.point == (959, 942)
        opened[888:998, 755:1158] = 0
        assert machine.next_action(opened) is None


def test_same_foreground_confirmation_evidence_transfers_to_arena_with_its_own_guards():
    machine = ArenaStateMachine(build_templates(TEMPLATES), initial_state=ArenaState.LIST)
    screen = frame("epic7_arena", "free_refresh_confirm_pc_live_20261107")
    region = (1110, 708, 240, 85)
    with matching_backend("pc"):
        text = find_foreground_white_text(screen, region, "确认", (1920, 1080))
        assert text is not None
        button = machine.free_refresh_confirm(screen)
        assert button is not None
        assert abs(text.center[0] - button.center[0]) < 20
        assert abs(text.center[1] - button.center[1]) < 20

        screen[714:778, 970:1105] = 0  # Remove the free offer, keep the label.
        assert find_foreground_white_text(screen, region, "确认", (1920, 1080)) is not None
        assert machine.free_refresh_confirm(screen) is None


def test_gold_refresh_uses_the_same_shared_evidence_on_pc():
    machine = ArenaStateMachine(build_templates(TEMPLATES), initial_state=ArenaState.LIST)
    screen = frame("epic7_arena", "gold_refresh_confirm_pc_live_20261206")
    with matching_backend("pc"):
        confirm = machine.paid_refresh_confirm(screen)
        assert confirm is not None
        assert 1180 <= confirm.center[0] <= 1280
        assert 718 <= confirm.center[1] <= 778
        assert machine.free_refresh_confirm(screen) is None
