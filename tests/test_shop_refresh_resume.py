"""刷书签开局不从未确认位置的商店货架直接接力。"""

from pathlib import Path
from unittest.mock import Mock

import pytest

from auto_game_unified import main
from auto_game_unified.core import frame_geometry
from auto_game_unified.core.matcher import matching_backend
from auto_game_unified.core.runtime import ManualStop
from auto_game_unified.games.epic7.evidence.shop_refresh import build_shop_refresh_observer
from auto_game_unified.games.epic7.modes import RESUME_EXEMPT, get_mode
from auto_game_unified.games.epic7.shop_refresh import ShopPage, ShopPhase
from auto_game_unified.games.epic7.template_paths import resolve_template_dir
from auto_game_unified.tests.fixture_images import read_rgb_fixture

ROOT = Path(__file__).resolve().parents[1]
TEMPLATES = ROOT / "games" / "epic7" / "templates"
FIXTURES = ROOT / "tests" / "fixtures"


def _screen(group, name):
    return frame_geometry.render_view(read_rgb_fixture(FIXTURES / group / f"{name}.png"))


@pytest.mark.parametrize("backend", ["pc", "emulator"])
@pytest.mark.parametrize("fixture", [
    "shop_top_live", "shop_scroll_peak_live_20260914_a", "shop_scroll_bottom_live_20260914_c",
    "purchase_confirm_other_live", "refresh_confirm_live", "lobby_shop_entry",
    "shop_frame_blackout_pc_live_20261126",
])
def test_shop_always_uses_public_home_then_navigates(backend, fixture):
    spec = get_mode("shop_refresh")
    screen = _screen("epic7_shop_refresh", fixture)
    lobby = _screen("epic7_navigation", "lobby")

    def public_return(*, stop_probe=None):
        if stop_probe is not None and stop_probe(screen):
            return screen
        return lobby

    home_return = Mock(side_effect=public_return)
    navigator = Mock()
    runtime = Mock()
    with matching_backend(backend):
        root = resolve_template_dir(TEMPLATES, backend)
        machine = spec.build_content_machine(root, spec.default_state)
        main._enter_mode(spec, machine, navigator, runtime, home_return)
    home_return.assert_called_once_with()
    navigator.navigate.assert_called_once_with("shop_refresh", lobby_screen=lobby)
    assert spec.resume_probe is None
    assert "shop_refresh" in RESUME_EXEMPT
    assert machine.phase is ShopPhase.SCAN_TOP
    assert machine.stats.completed_refreshes == 0
    assert machine.pending_purchase is machine.pending_refresh is None
    runtime.click.assert_not_called()
    runtime.swipe.assert_not_called()


@pytest.mark.parametrize("error", [RuntimeError("返回大厅失败"), ManualStop("用户停止")])
def test_shop_return_failure_never_enters_or_spends(error):
    spec = get_mode("shop_refresh")
    machine = spec.build_machine(TEMPLATES, spec.default_state)
    home_return = Mock(side_effect=error)
    navigator = Mock()
    runtime = Mock()
    with pytest.raises(type(error), match=str(error)):
        main._enter_mode(spec, machine, navigator, runtime, home_return)
    home_return.assert_called_once_with()
    navigator.navigate.assert_not_called()
    runtime.click.assert_not_called()
    runtime.swipe.assert_not_called()
    assert machine.phase is ShopPhase.SCAN_TOP
    assert machine.completed_cycles == 0
    assert machine.pending_purchase is machine.pending_refresh is None


def test_other_routes_pages_are_not_shop_pages():
    observer = build_shop_refresh_observer(TEMPLATES)
    others = (
        ("epic7_navigation", "lobby"),
        ("epic7_navigation", "lobby_fodder"),
        ("epic7_arena", "normal_battle_ready_live_20260826"),
        ("epic7_arena", "failed_first_opponent"),
        ("epic7_story", "team_live_20260809"),
        ("epic7_expedition", "home"),
        ("epic7_repeat", "replay"),
        ("epic7_hero", "list_reddot"),
        ("epic7_survivor", "result"),
        ("epic7_global", "network_reconnect"),
        ("epic7_story", "battle_auto_on_live_20260809"),
    )
    for group, name in others:
        assert observer.observe(read_rgb_fixture(FIXTURES / group / f"{name}.png")).page is not ShopPage.SHOP


def test_shop_page_judgement_is_the_same_three_anchors_as_navigation():
    observer = build_shop_refresh_observer(TEMPLATES)
    screen = read_rgb_fixture(FIXTURES / "epic7_shop_refresh" / "shop_top_live.png")
    assert observer.observe(screen).page is ShopPage.SHOP
    for atom, box in (
        ("shop_title", (0, 52, 500, 130)),
        ("refresh_button_3", (0, 930, 650, 202)),
        ("buy_button", (1500, 140, 420, 992)),
    ):
        x, y, width, height = box
        broken = screen.copy()
        broken[y : y + height, x : x + width] = 0
        assert observer.observe(broken).page is not ShopPage.SHOP, atom
