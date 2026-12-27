"""秘密商店开局接力：使用公共货架版面选择现有扫描阶段。"""

from pathlib import Path
from unittest.mock import Mock

import cv2
import numpy as np
import pytest

from auto_game_unified import main
from auto_game_unified.core import frame_geometry
from auto_game_unified.core.matcher import matching_backend
from auto_game_unified.core.runtime import ManualStop
from auto_game_unified.games.epic7.template_paths import resolve_template_dir

from auto_game_unified.games.epic7.evidence.shop_refresh import (
    build_shop_refresh_observer,
)
from auto_game_unified.games.epic7.modes import get_mode
from auto_game_unified.games.epic7.shop_refresh import (
    ShopPhase,
    ShopRefreshStateMachine,
    detect_resume_point,
)


ROOT = Path(__file__).resolve().parents[1]
TEMPLATES = ROOT / "games" / "epic7" / "templates"
FIXTURES = ROOT / "tests" / "fixtures"


def _screen(group: str, name: str) -> np.ndarray:
    bgr = cv2.imread(str(FIXTURES / group / f"{name}.png"), cv2.IMREAD_COLOR)
    assert bgr is not None
    return cv2.cvtColor(bgr, cv2.COLOR_BGR2RGB)


def _machine() -> ShopRefreshStateMachine:
    return ShopRefreshStateMachine(
        1,
        observer=build_shop_refresh_observer(TEMPLATES),
    )


def _probe(machine: ShopRefreshStateMachine, group: str, name: str):
    return detect_resume_point(machine, _screen(group, name))


@pytest.mark.parametrize("group,name,phase", [
    ("epic7_shop_refresh", "shop_top_live", ShopPhase.SCAN_TOP),
    ("epic7_shop_refresh", "shop_scroll_bottom_live_20260914_a", ShopPhase.SCAN_BOTTOM),
    ("epic7_shop_refresh", "mystic_row_live_20260831", ShopPhase.SCAN_BOTTOM),
    ("epic7_shop_refresh", "covenant_purchased_row_live_20260831", ShopPhase.SCAN_TOP),
])
def test_shop_page_is_a_resume_point(group, name, phase):
    machine = _machine()
    found = _probe(machine, group, name)
    assert found is not None and found.page == "秘密商店"
    assert found.state is phase
    assert found.entry is None
    assert machine.phase is ShopPhase.SCAN_TOP  # 探针只判断，工厂负责拨阶段。


def test_lobby_entry_and_popups_are_not_resume_points():
    """大厅入口按钮、刷新弹窗、购买弹窗都不算接力点。

    弹窗故意不接力：`return_home` 的那一下 Back 会先关掉它，下一帧扫到商店页
    就地接管，没必要为弹窗单独建判据。
    """

    machine = _machine()

    for name in (
        "lobby_shop_entry",
        "lobby_shop_entry_low_score_20260831",
        "refresh_confirm_live",
        "purchase_confirm_other_live",
        "mystic_purchase_confirm_live_20260831",
    ):
        found = _probe(machine, "epic7_shop_refresh", name)

        assert found is None, f"{name} 不该被当成秘密商店页"


def test_other_routes_pages_are_not_shop_resume_points():
    """别条路线的页面不能被商店判据吃掉（跨路线负例的代表帧）。"""

    machine = ShopRefreshStateMachine(1, observer=build_shop_refresh_observer(TEMPLATES), content_pixels=True)
    others = (
        ("epic7_navigation", "lobby"),
        ("epic7_navigation", "lobby_fodder"),
        ("epic7_arena", "normal_battle_ready_live_20260826"),
        ("epic7_arena", "failed_first_opponent"),
        ("epic7_story", "team_live_20260809"),
        ("epic7_expedition", "home"),
        ("epic7_repeat", "replay"),
        ("epic7_hero", "list_reddot"),
        ("epic7_world_boss", "battle_result"),
        ("epic7_global", "network_reconnect"),
        ("epic7_story", "battle_auto_on_live_20260809"),
    )

    for group, name in others:
        screen = _screen(group, name)
        raw = screen if screen.shape == (1080, 1920, 3) else frame_geometry.render_view(screen)
        found = detect_resume_point(machine, raw)

        assert found is None, f"{group}/{name} 被误判成秘密商店页"


def test_shop_page_judgement_is_the_same_three_anchors_as_navigation():
    """判据与导航器同源：三个锚点缺一个就不是商店页。"""

    machine = _machine()
    screen = _screen("epic7_shop_refresh", "shop_top_live")
    assert detect_resume_point(machine, screen) is not None

    for atom, box in (
        ("shop_title", (0, 52, 500, 130)),
        ("refresh_button_3", (0, 930, 650, 202)),
        ("buy_button", (1500, 140, 420, 992)),
    ):
        x, y, width, height = box
        broken = screen.copy()
        broken[y : y + height, x : x + width] = 0

        assert detect_resume_point(machine, broken) is None, (
            f"抹掉 {atom} 后仍被判成商店页，说明判据不是三锚点合取"
        )


@pytest.mark.parametrize("name,phase", [
    ("shop_top_live", ShopPhase.SCAN_TOP),
    ("shop_scroll_bottom_live_20260914_a", ShopPhase.SCAN_BOTTOM),
])
def test_mode_probe_skips_navigation_and_selects_existing_phase(name, phase):
    machine = _machine()

    point = get_mode("shop_refresh").resume_probe(
        machine,
        _screen("epic7_shop_refresh", name),
        None,
    )

    assert point is not None
    assert point.page == "秘密商店"
    assert point.state == phase.value
    assert point.entry is None
    assert machine.phase is phase
    assert machine.stats.completed_refreshes == 0
    assert machine.stats.total_gold == 0


def test_mode_probe_misses_on_a_foreign_page():
    machine = _machine()

    point = get_mode("shop_refresh").resume_probe(
        machine,
        _screen("epic7_navigation", "lobby"),
        None,
    )

    assert point is None
    assert machine.phase is ShopPhase.SCAN_TOP


def test_shop_refresh_exposes_a_resume_probe():
    """刷书签从「一律回大厅」改成「先看是不是已经停在商店页」。

    探针 2026-09-27 起由工厂 ``modes._resume_probe`` 在注册处现造 ⇒ 改断言
    「注册的那个是用**本路线的判据**造的」。
    """

    assert get_mode("shop_refresh").resume_probe.__wrapped__ is detect_resume_point
    assert get_mode("repeat").resume_probe is None
    assert get_mode("hero_synthesis").resume_probe is None


def test_probe_without_an_observer_fails_closed():
    """没有观察器就认不出来 —— 失败关闭，退回「回大厅 → 重新导航」。"""

    machine = ShopRefreshStateMachine(1)

    assert machine.observer is None
    assert (
        detect_resume_point(machine, _screen("epic7_shop_refresh", "shop_top_live"))
        is None
    )


def test_shop_identity_without_known_layout_does_not_resume(monkeypatch):
    from auto_game_unified.games.epic7.evidence.shop_refresh import ShopObservation, ShopPage

    machine = _machine()
    monkeypatch.setattr(machine.observer, "observe", lambda _screen: ShopObservation(
        page=ShopPage.SHOP, layout=None, shelf_readability_verified=True,
    ))
    assert get_mode("shop_refresh").resume_probe(
        machine, np.zeros((1132, 1982, 3), dtype=np.uint8), None,
    ) is None
    assert machine.phase is ShopPhase.SCAN_TOP


@pytest.mark.parametrize("backend", ["pc", "emulator"])
@pytest.mark.parametrize("fixture", [
    "purchase_confirm_other_live", "refresh_confirm_live", "lobby_shop_entry",
    "shop_frame_blackout_pc_live_20261126",
])
def test_unknown_shop_entry_uses_public_home_then_navigates(backend, fixture):
    spec = get_mode("shop_refresh")
    screen = frame_geometry.render_view(_screen("epic7_shop_refresh", fixture))
    lobby = frame_geometry.render_view(_screen("epic7_navigation", "lobby"))

    def public_return(*, stop_probe=None):
        assert stop_probe is not None
        assert not stop_probe(screen)
        assert not stop_probe(lobby)
        return lobby

    home_return, navigator, runtime = Mock(side_effect=public_return), Mock(), Mock()
    with matching_backend(backend):
        root = resolve_template_dir(TEMPLATES, backend)
        machine = spec.build_content_machine(root, spec.default_state)
        main._enter_mode(spec, machine, navigator, runtime, home_return)
    navigator.navigate.assert_called_once_with("shop_refresh", lobby_screen=lobby)
    assert machine.phase is ShopPhase.SCAN_TOP
    assert machine.stats.completed_refreshes == 0
    assert machine.pending_purchase is machine.pending_refresh is None
    runtime.click.assert_not_called()
    runtime.swipe.assert_not_called()


@pytest.mark.parametrize("error", [RuntimeError("返回大厅失败"), ManualStop("用户停止")])
def test_shop_return_failure_never_enters_or_spends(error):
    spec = get_mode("shop_refresh")
    machine = spec.build_machine(TEMPLATES, spec.default_state)
    home_return, navigator, runtime = Mock(side_effect=error), Mock(), Mock()
    with pytest.raises(type(error), match=str(error)):
        main._enter_mode(spec, machine, navigator, runtime, home_return)
    assert home_return.call_count == 1
    navigator.navigate.assert_not_called()
    runtime.click.assert_not_called()
    runtime.swipe.assert_not_called()
    assert machine.phase is ShopPhase.SCAN_TOP
    assert machine.completed_cycles == 0
    assert machine.pending_purchase is machine.pending_refresh is None
