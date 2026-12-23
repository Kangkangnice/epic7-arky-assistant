from dataclasses import replace
from pathlib import Path

import numpy as np
import pytest
from PIL import Image

from auto_game_unified.tools import legacy_frame_archive
from auto_game_unified.tools.lobby_battle_acceptance import make_lobby_battle_review
from auto_game_unified.games.epic7 import global_popups as popups_module
from auto_game_unified.games.epic7.global_popups import (
    Epic7GlobalPopupGuard,
    find_arena_rank_reward_close,
    find_battle_record_close,
    find_battle_start_confirm,
    find_weekly_rank_start_close,
    find_weekly_rank_select_action,
    find_friend_request_cancel,
    find_friendship_points_popup_close,
    find_gift_support_close,
    find_intimacy_level_up_dismiss,
    find_knights_growth_rank_close,
    find_knights_signin_close,
    find_knights_weekly_reward_close,
    find_equipment_bag_full_close,
    find_generic_click_close,
    find_network_retry,
    find_account_level_up_close,
    find_account_rank_up_close,
    find_pet_gift_badge,
    find_tutorial_skip_point,
    find_tutorial_unlock_skip,
    find_web_network_error_close,
    find_worldboss_support_reward_close,
    load_arena_rank_reward_templates,
    load_battle_record_templates,
    load_battle_start_confirm_templates,
    load_weekly_rank_start_templates,
    load_weekly_rank_select_templates,
    load_friend_request_templates,
    load_friendship_points_templates,
    load_gift_support_templates,
    load_intimacy_level_up_templates,
    load_knights_growth_rank_templates,
    load_knights_signin_templates,
    load_knights_weekly_reward_templates,
    load_equipment_bag_full_templates,
    load_network_reconnect_templates,
    load_account_level_up_templates,
    load_account_rank_up_templates,
    load_pet_gift_templates,
    load_tutorial_skip_templates,
    load_tutorial_unlock_templates,
    load_web_network_error_templates,
    load_worldboss_support_reward_templates,
)
from auto_game_unified.core.runtime import ManualStop, Runtime
from auto_game_unified.games.epic7.runner_base import ModeRunnerBase
from auto_game_unified.games.epic7.template_paths import (
    TemplateDir,
    resolve_template_dir,
)


ROOT = Path(__file__).resolve().parents[1]
FIXTURES = ROOT / "tests" / "fixtures" / "epic7_global"
STORY_FIXTURES = ROOT / "tests" / "fixtures" / "epic7_story"
WORLD_BOSS_FIXTURES = ROOT / "tests" / "fixtures" / "epic7_world_boss"
ARENA_FIXTURES = ROOT / "tests" / "fixtures" / "epic7_arena"
HERO_FIXTURES = ROOT / "tests" / "fixtures" / "epic7_hero"
TEMPLATES = ROOT / "games" / "epic7" / "templates" / "global"
STORY_TEMPLATES = ROOT / "games" / "epic7" / "templates" / "story"
NAVIGATION_TEMPLATES = ROOT / "games" / "epic7" / "templates" / "navigation"
KNIGHTS_PC_FIXTURES = ROOT / "tests" / "fixtures" / "epic7_knights_donation_pc"


def load_screen(name: str = "network_reconnect.png") -> np.ndarray:
    return np.asarray(Image.open(FIXTURES / name).convert("RGB"))


def _centre_of(screen: np.ndarray) -> tuple[int, int]:
    return (screen.shape[1] // 2, screen.shape[0] // 2)


@pytest.mark.parametrize(
    "fixture_name",
    [
        "network_reconnect.png",
        "network_reconnect_navigation.png",
        "network_disconnected.png",
        # 断网提示与按钮的交叉渲染正例。
        "network_disconnected_live_20261004.png",
    ],
)
def test_network_retry_points_at_the_screen_centre(fixture_name):
    """断网提示文字命中即可，点击屏幕中央；按钮组合不参与判页。"""
    screen = load_screen(fixture_name)
    templates = load_network_reconnect_templates(TEMPLATES)

    match = find_network_retry(screen, templates)

    assert match is not None
    assert match.center == _centre_of(screen)
    assert match.score >= 0.88










def test_account_rank_up_requires_both_anchors():
    screen = np.asarray(
        Image.open(FIXTURES / "account_rank_up_pc_live_20261102.png").convert("RGB")
    )
    templates = load_account_rank_up_templates(TemplateDir(TEMPLATES, "pc"))
    without_title = screen.copy()
    without_title[920:1040, 600:1400] = 0
    without_close = screen.copy()
    without_close[1000:1140, 760:1220] = 0

    assert find_account_rank_up_close(without_title, templates) is None
    assert find_account_rank_up_close(without_close, templates) is None


def test_account_level_up_is_dismissed_from_its_arrow():
    """账号升等需正文和关闭双锚；与 Rank 提升通知区分，正文排除可变数字。"""
    screen = np.asarray(
        Image.open(
            FIXTURES / "account_level_up_emulator_live_20261122.png"
        ).convert("RGB")
    )
    templates = load_account_level_up_templates(TemplateDir(TEMPLATES, "emulator"))

    match = find_account_level_up_close(screen, templates)

    assert match is not None
    assert match.score >= 0.85
    assert 900 <= match.center[0] <= 1030, match.center
    assert 730 <= match.center[1] <= 820, match.center


def test_account_level_up_requires_both_anchors():
    screen = np.asarray(
        Image.open(
            FIXTURES / "account_level_up_emulator_live_20261122.png"
        ).convert("RGB")
    )
    templates = load_account_level_up_templates(TemplateDir(TEMPLATES, "emulator"))
    without_title = screen.copy()
    without_title[430:550, 700:1300] = 0
    without_close = screen.copy()
    without_close[700:850, 860:1160] = 0

    assert find_account_level_up_close(without_title, templates) is None
    assert find_account_level_up_close(without_close, templates) is None
















def test_network_retry_only_needs_the_message_anchor():
    """断网判页只需要提示文字，按钮缺失不影响识别。"""
    screen = load_screen()
    templates = load_network_reconnect_templates(TEMPLATES)
    without_message = screen.copy()
    without_message[490:590, 730:1250] = 0
    without_retry = screen.copy()
    without_retry[660:815, 820:1110] = 0

    assert find_network_retry(without_message, templates) is None
    assert find_network_retry(without_retry, templates) is not None


def test_network_retry_catches_the_pairing_that_used_to_slip_through():
    """交叉变体回归：message_alt 得分约 0.999，按钮组合不作为判页门槛。"""
    screen = load_screen("network_disconnected_live_20261004.png")
    templates = load_network_reconnect_templates(TEMPLATES)

    match = find_network_retry(screen, templates)

    assert match is not None
    assert round(match.score, 3) == 0.999
    assert match.center == _centre_of(screen)


def test_network_retry_rejects_normal_game_frames():
    templates = load_network_reconnect_templates(TEMPLATES)
    normal_paths = [
        ROOT / "tests" / "fixtures" / "epic7_arena" / "battle.png",
        ROOT / "tests" / "fixtures" / "epic7_arena" / "result.png",
        ROOT / "tests" / "fixtures" / "epic7_arena" / "list.png",
    ]

    for path in normal_paths:
        screen = np.asarray(Image.open(path).convert("RGB"))[:1132, :1982]
        assert find_network_retry(screen, templates) is None


def test_shared_network_retry_prefers_the_visible_pc_retry_button():
    screen = load_screen("network_reconnect_pc_live_20261101.png")
    templates = load_network_reconnect_templates(resolve_template_dir(TEMPLATES, "pc"))

    match = find_network_retry(screen, templates)
    assert match is not None
    assert 900 <= match.center[0] <= 1030 and 685 <= match.center[1] <= 750

    screen_without_retry = screen.copy()
    screen_without_retry[650:790, 700:1220] = 0
    assert find_network_retry(screen_without_retry, templates) is None


def test_original_default_pc_network_observation_distinguishes_lobby():
    from auto_game_unified.core import frame_geometry

    templates = load_network_reconnect_templates(resolve_template_dir(TEMPLATES, "pc"))
    guard = Epic7GlobalPopupGuard(templates)
    disconnected = frame_geometry.render_view(load_screen("network_reconnect_pc_live_20261101.png"))
    observation = guard.inspect_original(disconnected)
    assert (observation.status, observation.name) == ("confirmed", "network")

    lobby_path = ROOT / "tests/fixtures/epic7_navigation/lobby_bright_illustration_live_20261215.png"
    lobby = frame_geometry.render_view(np.asarray(Image.open(lobby_path).convert("RGB")))
    observation = guard.inspect_original(lobby)
    assert (observation.status, observation.reason) == ("not_covered", "unverified-foreground")


def test_shared_relationship_unlock_requires_title_and_ok_on_pc():
    from auto_game_unified.games.epic7.global_popups_pc import (
        find_relationship_unlock_ok,
        load_relationship_unlock_templates,
    )

    screen = load_screen("relationship_unlock_pc_live_20261107.png")
    templates = load_relationship_unlock_templates(resolve_template_dir(TEMPLATES, "pc"))

    match = find_relationship_unlock_ok(screen, templates)
    assert match is not None
    assert 800 <= match.center[0] <= 1100 and 780 <= match.center[1] <= 870

    without_ok = screen.copy()
    without_ok[730:910, 760:1240] = 0
    assert find_relationship_unlock_ok(without_ok, templates) is None


def test_intimacy_level_up_clicks_body_relative_to_title():
    screen = load_screen("intimacy_level_up_live_20260815.png")
    templates = load_intimacy_level_up_templates(TEMPLATES)

    match = find_intimacy_level_up_dismiss(screen, templates)

    assert match is not None
    assert match.center == (1135, 475)


def test_intimacy_level_up_compact_layout_clicks_body_relative_to_title():
    screen = load_screen("intimacy_level_up_short_live_20261216.png")
    templates = load_intimacy_level_up_templates(TEMPLATES)

    match = find_intimacy_level_up_dismiss(screen, templates)

    assert match is not None
    assert match.center == (1135, 552)


@pytest.mark.parametrize(
    "fixture_name",
    [
        "intimacy_level_up_live_20260815.png",
        "intimacy_level_up_short_live_20261216.png",
    ],
)
def test_intimacy_level_up_rejects_missing_title(fixture_name):
    screen = load_screen(fixture_name)
    templates = load_intimacy_level_up_templates(TEMPLATES)
    without_title = screen.copy()
    without_title[150:460, 750:1550] = 0

    assert find_intimacy_level_up_dismiss(without_title, templates) is None


def test_intimacy_level_up_click_does_not_depend_on_dismiss_prompt():
    screen = load_screen("intimacy_level_up_live_20260815.png")
    templates = load_intimacy_level_up_templates(TEMPLATES)
    without_dismiss = screen.copy()
    without_dismiss[820:980, 900:1400] = 0

    match = find_intimacy_level_up_dismiss(without_dismiss, templates)

    assert match is not None
    assert match.center == (1135, 475)


def test_intimacy_level_up_rejects_normal_result_pages():
    templates = load_intimacy_level_up_templates(TEMPLATES)
    normal_paths = [
        ROOT / "tests" / "fixtures" / "epic7_story" / "results.png",
        ROOT / "tests" / "fixtures" / "epic7_repeat" / "results.png",
    ]

    for path in normal_paths:
        screen = np.asarray(Image.open(path).convert("RGB"))[:1132, :1982]
        assert find_intimacy_level_up_dismiss(screen, templates) is None


def test_friendship_points_popup_requires_title_and_close_anchor():
    popup = np.asarray(
        Image.open(STORY_FIXTURES / "friendship_points_popup.png").convert("RGB")
    )[:1132, :1982]
    templates = load_friendship_points_templates(TEMPLATES)
    without_title = popup.copy()
    without_title[150:330, 600:1400] = 0
    without_close = popup.copy()
    without_close[840:1030, 750:1200] = 0

    match = find_friendship_points_popup_close(
        popup, templates.title, templates.close
    )

    assert match is not None
    assert 750 <= match.center[0] <= 1200
    assert 840 <= match.center[1] <= 1030
    assert (
        find_friendship_points_popup_close(
            without_title, templates.title, templates.close
        )
        is None
    )
    assert (
        find_friendship_points_popup_close(
            without_close, templates.title, templates.close
        )
        is None
    )


def test_pc_friendship_points_popup_is_recognized_from_both_anchors():
    popup = load_screen("friendship_points_pc_20260830.png")
    templates = load_friendship_points_templates(TEMPLATES)

    match = find_friendship_points_popup_close(
        popup, templates.title, templates.close
    )

    assert match is not None
    assert 900 <= match.center[0] <= 1020
    assert 900 <= match.center[1] <= 1000


def test_friend_request_requires_title_and_cancel_anchor():
    popup = np.asarray(
        Image.open(STORY_FIXTURES / "friend_request.png").convert("RGB")
    )[:1132, :1982]
    templates = load_friend_request_templates(STORY_TEMPLATES)
    without_title = popup.copy()
    without_title[240:400, 650:1350] = 0
    without_cancel = popup.copy()
    without_cancel[720:950, 550:1050] = 0

    match = find_friend_request_cancel(popup, templates.title, templates.cancel)

    assert match is not None
    assert 650 <= match.center[0] <= 950
    assert 790 <= match.center[1] <= 900
    assert find_friend_request_cancel(without_title, templates.title, templates.cancel) is None
    assert find_friend_request_cancel(without_cancel, templates.title, templates.cancel) is None


@pytest.mark.parametrize("backend, name", [
    ("pc", "friend_request_pc_live_20261101.png"),
    ("emulator", "friend_request.png"),
])
def test_original_friend_request_blocks_without_legacy_canvas(backend, name, monkeypatch):
    from auto_game_unified.core import frame_geometry
    from auto_game_unified.core.matcher import matching_backend
    from auto_game_unified.tools.frame_geometry_pair import _foreground_reader

    screen = np.asarray(Image.open(STORY_FIXTURES / name).convert("RGB"))
    other_popup = load_screen("friendship_points_pc_20260830.png")
    guard = _foreground_reader(backend)
    with matching_backend(backend):
        original, legacy_name, *_ = guard._find_popup(screen)
        assert original is not None and legacy_name == "friend_request"
        render = frame_geometry.render_view(screen)

        def no_legacy_canvas(*args, **kwargs):
            pytest.fail("original foreground inspection reconstructed a legacy frame")

        monkeypatch.setattr(legacy_frame_archive, "embed_render_frame", no_legacy_canvas)
        assert guard.inspect_original(render) == popups_module.OriginalPopupEvidence(
            "confirmed", "friend_request",
        )
        title, cancel = popups_module._read_friend_request(
            render, guard.friend_request_templates.title, guard.friend_request_templates.cancel,
            content_render=render,
        )
        assert title is not None and cancel.center == original.center
        assert min(title.score, cancel.score) == pytest.approx(original.score, abs=1e-5)
        without_cancel = screen.copy()
        without_cancel[720:950, 550:1050] = 0
        assert guard.inspect_original(frame_geometry.render_view(without_cancel)) == (
            popups_module.OriginalPopupEvidence("unsafe", "friend_request", "close-not-confirmed")
        )
        without_title = screen.copy()
        without_title[240:400, 650:1350] = 0
        assert guard.inspect_original(frame_geometry.render_view(without_title)).name != "friend_request"
        assert guard.inspect_original(frame_geometry.render_view(other_popup)).name != "friend_request"


def test_global_guard_dismisses_friendship_and_friend_request_popups():
    friendship = np.asarray(
        Image.open(STORY_FIXTURES / "friendship_points_popup.png").convert("RGB")
    )[:1132, :1982]
    friend_request = np.asarray(
        Image.open(STORY_FIXTURES / "friend_request.png").convert("RGB")
    )[:1132, :1982]
    normal = np.asarray(
        Image.open(ROOT / "tests" / "fixtures" / "epic7_story" / "stage.png").convert("RGB")
    )[:1132, :1982]
    screens = iter([friendship, friendship, friend_request, friend_request, normal])
    clicks: list[tuple[int, int]] = []
    logs: list[str] = []
    clock = FakeClock()
    runtime = Runtime(
        lambda: next(screens),
        clicks.append,
        monotonic=clock.now,
        emit=logs.append,
    )
    runtime.set_capture_guard(
        Epic7GlobalPopupGuard(
            load_network_reconnect_templates(TEMPLATES),
            friendship_templates=load_friendship_points_templates(TEMPLATES),
            friend_request_templates=load_friend_request_templates(STORY_TEMPLATES),
            sleep=clock.sleep,
            now=clock.now,
        )
    )

    received = runtime.capture()

    assert np.array_equal(received, normal)
    assert len(clicks) == 2
    assert any("动作=close-friendship-points-popup" in line for line in logs)
    assert any("动作=cancel-friend-request" in line for line in logs)


def test_guard_records_network_popup_retry_count():
    """网络提示重试操作须记录实际次数。"""
    popup = load_screen("network_disconnected_live_20261004.png")
    normal = np.asarray(
        Image.open(ROOT / "tests" / "fixtures" / "epic7_story" / "stage.png").convert("RGB")
    )[:1132, :1982]
    # 每帧弹窗要连喂两次（守卫要 stable_frames>=2 才点击）。
    screens = iter([popup, popup, normal])
    runtime = Runtime(lambda: next(screens), lambda _: None, emit=lambda _: None)
    runtime.set_capture_guard(
        Epic7GlobalPopupGuard(
            load_network_reconnect_templates(TEMPLATES),
            now=lambda: 0.0,
            sleep=lambda _: None,
        )
    )

    assert runtime.network_popup_clicks == 0
    runtime.capture()
    assert runtime.network_popup_clicks == 1
    assert "本次处理网络异常提示 1 次" in runtime.network_popup_note()


class FakeClock:
    def __init__(self) -> None:
        self.value = 0.0

    def now(self) -> float:
        return self.value

    def sleep(self, seconds: float) -> None:
        self.value += seconds


# 横屏守卫必须放行竖屏社区画面；不同宽高比不得送入横屏模板定位。


def _portrait_screen(height: int = 1920, width: int = 1080) -> np.ndarray:
    return np.zeros((height, width, 3), np.uint8)


def test_portrait_frame_passes_straight_through_the_landscape_popup_guard():
    """竖屏帧**原样返回、不点任何东西、不报错**。"""
    portrait = _portrait_screen()
    clicks: list[tuple[int, int]] = []
    logs: list[str] = []
    runtime = Runtime(lambda: portrait, clicks.append, emit=logs.append)
    runtime.set_capture_guard(
        Epic7GlobalPopupGuard(
            load_network_reconnect_templates(TEMPLATES),
            friendship_templates=load_friendship_points_templates(TEMPLATES),
            friend_request_templates=load_friend_request_templates(STORY_TEMPLATES),
        )
    )

    received = runtime.capture()

    assert np.array_equal(received, portrait), "竖屏帧必须原样放行"
    assert clicks == [], "竖屏段不该点横屏弹窗的关闭按钮"
    assert not any("宽高比" in line for line in logs)


def test_landscape_frame_still_goes_through_the_guard():
    """⚠️ 反向守卫：横屏帧**仍然**要走判据（别把这条写成永远放行）。

    用「骑士团签到弹窗」那张真横屏夹具：守卫应当认出来并点掉。
    """
    popup = _world_boss_screen("knights_signin_popup.png")[:1132, :1982]
    assert popup.shape[:2] == (1132, 1982)
    normal = np.asarray(
        Image.open(ROOT / "tests" / "fixtures" / "epic7_story" / "stage.png").convert("RGB")
    )[:1132, :1982]
    screens = iter([popup, popup, normal])
    clicks: list[tuple[int, int]] = []
    logs: list[str] = []
    clock = FakeClock()
    runtime = Runtime(
        lambda: next(screens), clicks.append, monotonic=clock.now, emit=logs.append
    )
    runtime.set_capture_guard(
        Epic7GlobalPopupGuard(
            load_network_reconnect_templates(TEMPLATES),
            knights_signin_templates=load_knights_signin_templates(NAVIGATION_TEMPLATES),
            sleep=clock.sleep,
            now=clock.now,
        )
    )

    runtime.capture()

    assert clicks, "横屏帧仍该点掉骑士团签到弹窗（别把竖屏放行写成永远放行）"
    assert any("close-knights-signin" in line for line in logs), logs


def _world_boss_screen(name: str) -> np.ndarray:
    return np.asarray(Image.open(WORLD_BOSS_FIXTURES / name).convert("RGB"))




def test_knights_signin_popup_is_recognized_from_both_anchors():
    popup = _world_boss_screen("knights_signin_popup.png")
    templates = load_knights_signin_templates(NAVIGATION_TEMPLATES)

    match = find_knights_signin_close(
        popup, templates.title, templates.close
    )

    assert match is not None
    # 「点击关闭」实测中心 (961, 847)。
    assert 900 <= match.center[0] <= 1020
    assert 820 <= match.center[1] <= 875


def test_knights_signin_popup_requires_title_and_close_anchor():
    popup = _world_boss_screen("knights_signin_popup.png")
    templates = load_knights_signin_templates(NAVIGATION_TEMPLATES)
    without_title = popup.copy()
    without_title[260:350, 700:1300] = 0
    without_close = popup.copy()
    without_close[810:880, 860:1140] = 0

    assert find_knights_signin_close(
        without_title, templates.title, templates.close
    ) is None
    assert find_knights_signin_close(
        without_close, templates.title, templates.close
    ) is None


def test_knights_signin_popup_rejects_the_page_underneath_it():
    """点掉弹窗后的骑士团主页不能还被当成弹窗（否则会无限点下去）。"""
    templates = load_knights_signin_templates(NAVIGATION_TEMPLATES)

    assert find_knights_signin_close(
        _world_boss_screen("knights_home.png"), templates.title, templates.close
    ) is None
    assert find_knights_signin_close(
        _world_boss_screen("knights_home_after_popup.png"),
        templates.title,
        templates.close,
    ) is None
    assert find_knights_signin_close(
        _world_boss_screen("worldboss_home.png"), templates.title, templates.close
    ) is None


def test_knights_signin_popup_rejects_unrelated_global_popups():
    """别的全局弹窗不能被误判成骑士团签到，否则会在错的位置点「点击关闭」。"""
    templates = load_knights_signin_templates(NAVIGATION_TEMPLATES)
    others = [
        STORY_FIXTURES / "friendship_points_popup.png",
        STORY_FIXTURES / "friend_request.png",
        STORY_FIXTURES / "stamina_popup_live_20260809.png",
        FIXTURES / "network_disconnected.png",
        FIXTURES / "intimacy_level_up_live_20260815.png",
    ]

    for path in others:
        if not path.is_file():
            continue
        screen = np.asarray(Image.open(path).convert("RGB"))[:1132, :1982]
        assert find_knights_signin_close(
            screen, templates.title, templates.close
        ) is None, path.name


def test_global_guard_dismisses_knights_signin_popup():
    """守卫必须能消费掉签到弹窗，然后露出骑士团主页。"""
    popup = _world_boss_screen("knights_signin_popup.png")
    knights_home = _world_boss_screen("knights_home_after_popup.png")
    screens = iter([popup, popup, knights_home])
    clicks: list[tuple[int, int]] = []
    logs: list[str] = []
    clock = FakeClock()
    runtime = Runtime(
        lambda: next(screens),
        clicks.append,
        monotonic=clock.now,
        emit=logs.append,
    )
    runtime.set_capture_guard(
        Epic7GlobalPopupGuard(
            load_network_reconnect_templates(TEMPLATES),
            knights_signin_templates=load_knights_signin_templates(
                NAVIGATION_TEMPLATES
            ),
            sleep=clock.sleep,
            now=clock.now,
        )
    )

    received = runtime.capture()

    assert np.array_equal(received, knights_home)
    assert len(clicks) == 1
    assert clicks[0] == (961, 847)
    assert any("动作=close-knights-signin" in line for line in logs)


def test_gift_support_popup_is_recognized_from_both_anchors():
    popup = _world_boss_screen("gift_support_popup.png")
    templates = load_gift_support_templates(NAVIGATION_TEMPLATES)

    match = find_gift_support_close(popup, templates.title, templates.close)

    assert match is not None
    # 「点击关闭」实测中心约 (959, 855)。
    assert 900 <= match.center[0] <= 1020
    assert 830 <= match.center[1] <= 880


def test_gift_support_popup_requires_title_and_close_anchor():
    popup = _world_boss_screen("gift_support_popup.png")
    templates = load_gift_support_templates(NAVIGATION_TEMPLATES)
    without_title = popup.copy()
    without_title[260:350, 700:1300] = 0
    without_close = popup.copy()
    without_close[810:890, 860:1160] = 0

    assert find_gift_support_close(
        without_title, templates.title, templates.close
    ) is None
    assert find_gift_support_close(
        without_close, templates.title, templates.close
    ) is None


def test_gift_support_popup_rejects_the_page_underneath_it():
    """点掉弹窗后的骑士团主页不能还被当成弹窗（否则会无限点下去）。"""
    templates = load_gift_support_templates(NAVIGATION_TEMPLATES)

    for name in ("knights_home.png", "knights_home_after_popup.png", "worldboss_home.png"):
        assert find_gift_support_close(
            _world_boss_screen(name), templates.title, templates.close
        ) is None, name


def test_gift_support_popup_rejects_the_signin_popup():
    """两个弹窗标题共用同一块 ROI，必须靠标题文字互相区分开。"""
    templates = load_gift_support_templates(NAVIGATION_TEMPLATES)

    assert find_gift_support_close(
        _world_boss_screen("knights_signin_popup.png"),
        templates.title,
        templates.close,
    ) is None


def test_gift_support_popup_rejects_unrelated_global_popups():
    """别的全局弹窗不能被误判成领取支援弹窗，否则会在错的位置点「点击关闭」。"""
    templates = load_gift_support_templates(NAVIGATION_TEMPLATES)
    others = [
        STORY_FIXTURES / "friendship_points_popup.png",
        STORY_FIXTURES / "friend_request.png",
        STORY_FIXTURES / "stamina_popup_live_20260809.png",
        FIXTURES / "network_disconnected.png",
        FIXTURES / "intimacy_level_up_live_20260815.png",
    ]

    for path in others:
        if not path.is_file():
            continue
        screen = np.asarray(Image.open(path).convert("RGB"))[:1132, :1982]
        assert find_gift_support_close(
            screen, templates.title, templates.close
        ) is None, path.name


def test_global_guard_dismisses_gift_support_popup():
    """守卫必须能消费掉领取支援弹窗，然后露出骑士团主页。"""
    popup = _world_boss_screen("gift_support_popup.png")
    knights_home = _world_boss_screen("knights_home_after_popup.png")
    screens = iter([popup, popup, knights_home])
    clicks: list[tuple[int, int]] = []
    logs: list[str] = []
    clock = FakeClock()
    runtime = Runtime(
        lambda: next(screens),
        clicks.append,
        monotonic=clock.now,
        emit=logs.append,
    )
    runtime.set_capture_guard(
        Epic7GlobalPopupGuard(
            load_network_reconnect_templates(TEMPLATES),
            gift_support_templates=load_gift_support_templates(
                NAVIGATION_TEMPLATES
            ),
            sleep=clock.sleep,
            now=clock.now,
        )
    )

    received = runtime.capture()

    assert np.array_equal(received, knights_home)
    assert len(clicks) == 1
    assert 900 <= clicks[0][0] <= 1020
    assert 830 <= clicks[0][1] <= 880
    assert any("动作=close-gift-support" in line for line in logs)


def test_knights_weekly_reward_popup_is_recognized_from_both_anchors():
    popup = _world_boss_screen("knights_weekly_reward_popup.png")
    templates = load_knights_weekly_reward_templates(NAVIGATION_TEMPLATES)

    match = find_knights_weekly_reward_close(popup, templates.title, templates.close)

    assert match is not None
    # 「点击关闭」实测中心 (959, 843)。
    assert 900 <= match.center[0] <= 1020
    assert 820 <= match.center[1] <= 875


def test_knights_weekly_reward_popup_requires_title_and_close_anchor():
    popup = _world_boss_screen("knights_weekly_reward_popup.png")
    templates = load_knights_weekly_reward_templates(NAVIGATION_TEMPLATES)
    without_title = popup.copy()
    without_title[260:350, 700:1300] = 0
    without_close = popup.copy()
    without_close[810:890, 860:1160] = 0

    assert find_knights_weekly_reward_close(
        without_title, templates.title, templates.close
    ) is None
    assert find_knights_weekly_reward_close(
        without_close, templates.title, templates.close
    ) is None


def test_knights_weekly_reward_popup_rejects_the_page_underneath_it():
    """点掉弹窗后的骑士团主页不能还被当成弹窗（否则会无限点下去）。"""
    templates = load_knights_weekly_reward_templates(NAVIGATION_TEMPLATES)

    for name in ("knights_home.png", "knights_home_after_popup.png", "worldboss_home.png"):
        assert find_knights_weekly_reward_close(
            _world_boss_screen(name), templates.title, templates.close
        ) is None, name


def test_knights_weekly_reward_popup_rejects_other_knights_popups():
    """两个弹窗标题共用同一块 ROI，必须靠标题文字互相区分开。"""
    templates = load_knights_weekly_reward_templates(NAVIGATION_TEMPLATES)

    assert find_knights_weekly_reward_close(
        _world_boss_screen("knights_signin_popup.png"),
        templates.title,
        templates.close,
    ) is None
    assert find_knights_weekly_reward_close(
        _world_boss_screen("gift_support_popup.png"),
        templates.title,
        templates.close,
    ) is None


def test_knights_weekly_reward_popup_rejects_unrelated_global_popups():
    """别的全局弹窗不能被误判成周结算奖励弹窗，否则会在错的位置点「点击关闭」。"""
    templates = load_knights_weekly_reward_templates(NAVIGATION_TEMPLATES)
    others = [
        STORY_FIXTURES / "friendship_points_popup.png",
        STORY_FIXTURES / "friend_request.png",
        STORY_FIXTURES / "stamina_popup_live_20260809.png",
        FIXTURES / "network_disconnected.png",
        FIXTURES / "intimacy_level_up_live_20260815.png",
    ]

    for path in others:
        if not path.is_file():
            continue
        screen = np.asarray(Image.open(path).convert("RGB"))[:1132, :1982]
        assert find_knights_weekly_reward_close(
            screen, templates.title, templates.close
        ) is None, path.name


def test_global_guard_dismisses_knights_weekly_reward_popup():
    """守卫必须能消费掉周结算奖励弹窗，然后露出骑士团主页。"""
    popup = _world_boss_screen("knights_weekly_reward_popup.png")
    knights_home = _world_boss_screen("knights_home_after_popup.png")
    screens = iter([popup, popup, knights_home])
    clicks: list[tuple[int, int]] = []
    logs: list[str] = []
    clock = FakeClock()
    runtime = Runtime(
        lambda: next(screens),
        clicks.append,
        monotonic=clock.now,
        emit=logs.append,
    )
    runtime.set_capture_guard(
        Epic7GlobalPopupGuard(
            load_network_reconnect_templates(TEMPLATES),
            knights_weekly_reward_templates=load_knights_weekly_reward_templates(
                NAVIGATION_TEMPLATES
            ),
            sleep=clock.sleep,
            now=clock.now,
        )
    )

    received = runtime.capture()

    assert np.array_equal(received, knights_home)
    assert len(clicks) == 1
    assert 900 <= clicks[0][0] <= 1020
    assert 820 <= clicks[0][1] <= 875
    assert any("动作=close-knights-weekly-reward" in line for line in logs)


def test_knights_weekly_reward_pc_live_frame_is_consumed_by_the_guard():
    """PC 周结算弹窗回归：原样标题/关闭分数 0.44/0.63（阈值 0.80），文字回退可达 0.86。"""
    popup = np.asarray(
        Image.open(
            KNIGHTS_PC_FIXTURES / "weekly_reward_popup_pc_live_20261204.png"
        ).convert("RGB")
    )[:1132, :1982]
    knights_home = _world_boss_screen("knights_home_after_popup.png")
    templates = load_knights_weekly_reward_templates(NAVIGATION_TEMPLATES)

    match = find_knights_weekly_reward_close(popup, templates.title, templates.close)
    assert match is not None
    # 「点击关闭」实测中心 (959, 844)。
    assert 900 <= match.center[0] <= 1020
    assert 820 <= match.center[1] <= 875

    screens = iter([popup, popup, knights_home])
    clicks: list[tuple[int, int]] = []
    logs: list[str] = []
    clock = FakeClock()
    runtime = Runtime(
        lambda: next(screens),
        clicks.append,
        monotonic=clock.now,
        emit=logs.append,
    )
    runtime.set_capture_guard(
        Epic7GlobalPopupGuard(
            load_network_reconnect_templates(TEMPLATES),
            knights_weekly_reward_templates=templates,
            sleep=clock.sleep,
            now=clock.now,
        )
    )

    received = runtime.capture()

    assert np.array_equal(received, knights_home)
    assert len(clicks) == 1
    assert any("动作=close-knights-weekly-reward" in line for line in logs)


def test_worldboss_support_reward_popup_is_recognized_from_both_anchors():
    """世界首领辅助队伍奖励需标题与关闭双锚；覆盖层遮挡底页入口。"""
    popup = _world_boss_screen("worldboss_support_reward_live_20261019.png")
    templates = load_worldboss_support_reward_templates(NAVIGATION_TEMPLATES)

    match = find_worldboss_support_reward_close(
        popup, templates.title, templates.close
    )

    assert match is not None
    # 底部「点击关闭」实测中心 (960, 813)。
    assert 900 <= match.center[0] <= 1020
    assert 780 <= match.center[1] <= 850


def test_worldboss_support_reward_popup_requires_title_and_close_anchor():
    """两个锚点缺一不可：标题挡住「点击关闭」的乱命中，关闭点给出点击位置。"""
    popup = _world_boss_screen("worldboss_support_reward_live_20261019.png")
    templates = load_worldboss_support_reward_templates(NAVIGATION_TEMPLATES)
    without_title = popup.copy()
    without_title[262:342, 700:1220] = 0
    without_close = popup.copy()
    without_close[770:860, 860:1160] = 0

    assert (
        find_worldboss_support_reward_close(
            without_title, templates.title, templates.close
        )
        is None
    )
    assert (
        find_worldboss_support_reward_close(
            without_close, templates.title, templates.close
        )
        is None
    )


def test_worldboss_support_reward_popup_rejects_the_page_underneath_it():
    """点掉弹窗后的世界首领战主页不能还被当成弹窗（否则会一直点下去）。"""
    templates = load_worldboss_support_reward_templates(NAVIGATION_TEMPLATES)

    for name in (
        "worldboss_home.png",
        "worldboss_home_chest_claimable.png",
        "worldboss_home_exhausted.png",
        "knights_home_after_popup.png",
    ):
        assert (
            find_worldboss_support_reward_close(
                _world_boss_screen(name), templates.title, templates.close
            )
            is None
        ), name


def test_worldboss_support_reward_title_is_exclusive_against_sibling_popups():
    """标题必须在**同类**弹窗之间也能分开 —— 它们共用同一块标题 ROI。

    全库 280 张横屏帧实测：标题跨页最高 **0.3320**（骑士团签到弹窗），
    门槛 0.80 的余量 0.47；而「点击关闭」那行灰字在 `reward_popup` 上就有
    **0.8993** ⇒ 那一个点**绝不能单独当判据**（这里一并钉住）。
    """
    templates = load_worldboss_support_reward_templates(NAVIGATION_TEMPLATES)

    for name in (
        "knights_signin_popup.png",
        "gift_support_popup.png",
        "knights_weekly_reward_popup.png",
    ):
        assert (
            find_worldboss_support_reward_close(
                _world_boss_screen(name), templates.title, templates.close
            )
            is None
        ), name

    reward_popup = np.asarray(
        Image.open(
            ROOT / "tests" / "fixtures" / "epic7_hero" / "reward_popup.png"
        ).convert("RGB")
    )[:1132, :1982]
    assert (
        find_worldboss_support_reward_close(
            reward_popup, templates.title, templates.close
        )
        is None
    ), "「点击关闭」在别的领奖弹窗上分数很高，标题必须把它挡住"


def test_global_guard_dismisses_worldboss_support_reward_popup():
    """守卫必须能把这一层消费掉，露出世界首领战主页（10-19 那次失败的现场）。"""
    popup = _world_boss_screen("worldboss_support_reward_live_20261019.png")
    home = _world_boss_screen("worldboss_home_chest_claimable.png")
    screens = iter([popup, popup, home])
    clicks: list[tuple[int, int]] = []
    logs: list[str] = []
    clock = FakeClock()
    runtime = Runtime(
        lambda: next(screens),
        clicks.append,
        monotonic=clock.now,
        emit=logs.append,
    )
    runtime.set_capture_guard(
        Epic7GlobalPopupGuard(
            load_network_reconnect_templates(TEMPLATES),
            worldboss_support_reward_templates=(
                load_worldboss_support_reward_templates(NAVIGATION_TEMPLATES)
            ),
            sleep=clock.sleep,
            now=clock.now,
        )
    )

    received = runtime.capture()

    assert np.array_equal(received, home)
    assert len(clicks) == 1
    assert 900 <= clicks[0][0] <= 1020
    assert 780 <= clicks[0][1] <= 850
    assert any("动作=close-worldboss-support-reward" in line for line in logs)


def test_global_guard_requires_two_frames_then_returns_recovered_screen():
    popup = load_screen("network_reconnect_navigation.png")
    normal = np.asarray(
        Image.open(ROOT / "tests" / "fixtures" / "epic7_story" / "stage.png").convert("RGB")
    )[:1132, :1982]
    screens = iter([popup, popup, normal])
    clicks = []
    clock = FakeClock()
    runtime = Runtime(
        lambda: next(screens),
        clicks.append,
        monotonic=clock.now,
        emit=lambda _: None,
    )
    runtime.set_capture_guard(
        Epic7GlobalPopupGuard(
            load_network_reconnect_templates(TEMPLATES),
            sleep=clock.sleep,
            now=clock.now,
        )
    )

    started = runtime.now()
    received = runtime.capture()

    assert np.array_equal(received, normal)
    assert len(clicks) == 1
    assert runtime.now() == started


# ---- 宠物小屋礼物角标（快捷菜单页，宠物送礼时挂出） --------------------------
#
# ⚠️ 它是本文件里**唯一一条单锚点**判据：那个角标没有「标题 + 关闭点」，
# 整个角标就是要点的目标（理由见 global_popups.py 的 _PET_GIFT_BADGE_REGION 注释）。
# 排他性由「区域限定 + 图形独特」保证，实测余量见那里的注释。

PET_BADGE_BOX = (1630, 338, 96, 94)  # x, y, w, h —— 与模板裁剪一致


def test_pet_gift_badge_is_recognized_on_the_quick_menu():
    screen = load_screen("pet_gift_live_20260928.png")
    templates = load_pet_gift_templates(TEMPLATES)

    match = find_pet_gift_badge(screen, templates.badge)

    assert match is not None
    # 实测角标中心约 (1678, 385)。
    assert 1600 <= match.center[0] <= 1760
    assert 330 <= match.center[1] <= 435
    assert match.score >= 0.95


def test_pet_gift_badge_requires_the_badge_itself():
    """把角标抹掉后就不能再命中（否则会把没有礼物的菜单页也点一下）。"""
    screen = load_screen("pet_gift_live_20260928.png")
    templates = load_pet_gift_templates(TEMPLATES)
    x, y, w, h = PET_BADGE_BOX
    erased = screen.copy()
    erased[y : y + h, x : x + w] = 0

    assert find_pet_gift_badge(screen, templates.badge) is not None
    assert find_pet_gift_badge(erased, templates.badge) is None


def test_pet_gift_badge_rejects_unrelated_frames():
    """别的页面不能被误判成宠物礼物角标，否则会在菜单页以外乱点。"""
    templates = load_pet_gift_templates(TEMPLATES)
    others = [
        STORY_FIXTURES / "friendship_points_popup.png",
        STORY_FIXTURES / "stamina_popup_live_20260809.png",
        FIXTURES / "network_disconnected.png",
        FIXTURES / "intimacy_level_up_live_20260815.png",
        WORLD_BOSS_FIXTURES / "knights_home.png",
    ]

    for path in others:
        if not path.is_file():
            continue
        screen = np.asarray(Image.open(path).convert("RGB"))[:1132, :1982]
        assert find_pet_gift_badge(screen, templates.badge) is None, path.name


def test_global_guard_dismisses_pet_gift_badge():
    """守卫必须能消费掉礼物角标，然后交回「角标已消失」的那一帧。"""
    with_badge = load_screen("pet_gift_live_20260928.png")
    without = with_badge.copy()
    x, y, w, h = PET_BADGE_BOX
    without[y : y + h, x : x + w] = 0
    screens = iter([with_badge, with_badge, without])
    clicks: list[tuple[int, int]] = []
    logs: list[str] = []
    clock = FakeClock()
    runtime = Runtime(
        lambda: next(screens),
        clicks.append,
        monotonic=clock.now,
        emit=logs.append,
    )
    runtime.set_capture_guard(
        Epic7GlobalPopupGuard(
            load_network_reconnect_templates(TEMPLATES),
            pet_gift_templates=load_pet_gift_templates(TEMPLATES),
            sleep=clock.sleep,
            now=clock.now,
        )
    )

    received = runtime.capture()

    assert np.array_equal(received, without)
    assert len(clicks) == 1
    assert 1600 <= clicks[0][0] <= 1760
    assert 330 <= clicks[0][1] <= 435
    assert any("动作=claim-pet-gift" in line for line in logs)


@pytest.mark.parametrize(
    ("fixture_name", "legacy_point", "game_point"),
    [
        ("intimacy_level_up_live_20260815.png", (1135, 475), (1135, 423)),
        ("intimacy_level_up_short_live_20261216.png", (1135, 552), (1135, 500)),
    ],
)
def test_global_guard_dismisses_intimacy_popup_before_returning_result_frame(
    fixture_name, legacy_point, game_point,
):
    from auto_game_unified.core.frame_geometry import to_render_point

    popup = load_screen(fixture_name)
    normal = np.asarray(
        Image.open(ROOT / "tests" / "fixtures" / "epic7_repeat" / "results.png").convert("RGB")
    )[:1132, :1982]
    screens = iter([popup, popup, normal])
    clicks: list[tuple[int, int]] = []
    logs: list[str] = []
    clock = FakeClock()
    runtime = Runtime(
        lambda: next(screens),
        clicks.append,
        monotonic=clock.now,
        emit=logs.append,
    )
    runtime.set_capture_guard(
        Epic7GlobalPopupGuard(
            load_network_reconnect_templates(TEMPLATES),
            intimacy_templates=load_intimacy_level_up_templates(TEMPLATES),
            sleep=clock.sleep,
            now=clock.now,
        )
    )

    received = runtime.capture()

    assert np.array_equal(received, normal)
    assert len(clicks) == 1
    assert clicks == [legacy_point]
    assert to_render_point(clicks[0]) == game_point
    assert any("动作=dismiss-intimacy-level-up" in line for line in logs)


def test_persistent_intimacy_popup_clicks_four_times_then_safely_stops(tmp_path):
    popup = load_screen("intimacy_level_up_live_20260815.png")
    clock = FakeClock()
    clicks: list[tuple[int, int]] = []
    runtime = Runtime(
        lambda: popup,
        clicks.append,
        monotonic=clock.now,
        diagnostic_dir=tmp_path,
        emit=lambda _: None,
    )
    runtime.set_capture_guard(
        Epic7GlobalPopupGuard(
            load_network_reconnect_templates(TEMPLATES),
            intimacy_templates=load_intimacy_level_up_templates(TEMPLATES),
            sleep=clock.sleep,
            now=clock.now,
        )
    )

    with pytest.raises(
        RuntimeError,
        match=f"亲密度提升弹窗点击{popups_module._MAX_POPUP_CLICKS}次后仍未消失",
    ):
        runtime.capture()

    assert len(clicks) == popups_module._MAX_POPUP_CLICKS
    assert len(list(tmp_path.glob("*_intimacy_level_up_failed.png"))) == 1


def test_global_guard_clicks_four_times_then_safely_stops_if_popup_persists(tmp_path):
    from zipfile import ZipFile

    popup = load_screen()
    clock = FakeClock()
    clicks = []
    runtime = Runtime(
        lambda: popup,
        clicks.append,
        monotonic=clock.now,
        diagnostic_dir=tmp_path,
        emit=lambda _: None,
    )
    runtime.set_capture_guard(
        Epic7GlobalPopupGuard(
            load_network_reconnect_templates(TEMPLATES),
            sleep=clock.sleep,
            now=clock.now,
        )
    )

    with pytest.raises(
        RuntimeError,
        match=f"网络异常提示重试操作{popups_module._MAX_POPUP_CLICKS}次后仍未消失",
    ) as failure:
        runtime.capture()

    assert len(clicks) == popups_module._MAX_POPUP_CLICKS
    assert len(list(tmp_path.glob("*_network_retry_failed.png"))) == 1
    runtime.record_failure(failure.value)
    with ZipFile(tmp_path / "last_failure.zip") as window:
        # The first click requires two observed frames. Subsequent retries must not displace them.
        assert len([name for name in window.namelist() if name.startswith("frames/")]) == 2


def test_global_guard_allowance_resets_after_popup_disappears():
    popup = load_screen()
    normal = np.asarray(
        Image.open(ROOT / "tests" / "fixtures" / "epic7_story" / "stage.png").convert("RGB")
    )[:1132, :1982]
    screens = iter([popup, popup, normal, popup, popup, normal])
    clicks = []
    clock = FakeClock()
    runtime = Runtime(
        lambda: next(screens),
        clicks.append,
        monotonic=clock.now,
        emit=lambda _: None,
    )
    runtime.set_capture_guard(
        Epic7GlobalPopupGuard(
            load_network_reconnect_templates(TEMPLATES),
            sleep=clock.sleep,
            now=clock.now,
        )
    )

    assert np.array_equal(runtime.capture(), normal)
    assert np.array_equal(runtime.capture(), normal)
    assert len(clicks) == 2


def test_global_guard_checks_manual_stop_while_waiting_on_popup():
    popup = load_screen()
    stop_states = iter([False, True])
    runtime = Runtime(
        lambda: popup,
        lambda _: None,
        stop_requested=lambda: next(stop_states),
        emit=lambda _: None,
    )
    runtime.set_capture_guard(
        Epic7GlobalPopupGuard(
            load_network_reconnect_templates(TEMPLATES),
            sleep=lambda _: None,
        )
    )

    with pytest.raises(ManualStop):
        runtime.capture()


# ---- 游戏内网页「网络错误」长条（横屏 WebView，2026-10-07 新接的第九个）---------
#
# ⚠️ 这条与上面那条「断线重连弹窗」是**两种不同的网络失败**，别并成一条：
#   断线弹窗是**模态**的 —— 点画面任何位置都会触发重试，所以命中就点屏幕中央；
#   这条长条**没有按钮** —— 唯一能消掉它的是网页容器右上角那颗圆钮 X。
# 下面专门用一组测试把「两者各认各的」钉死（混为一条的代价：网页报错时会去点
# 屏幕中央，那儿什么都没有，白白烧光点击预算）。
#
# 实测余量（2026-10-07，生产口径 `load_template` + `find_template`）：
#   长条正例 1.0000 ×2（相隔 40 分钟两张真机帧）；「还在转圈」0.2455/0.2450；
#   正常网页列表 0.2161；**全库 227 张横屏夹具最高 0.4908**（阈值 0.80）。
#   圆钮正例 1.0000，但在**正常网页帧**上也有 0.9970/0.9739 ⇒ 它单独**不能当判据**，
#   只能当「点哪儿」—— 这就是这里必须双锚点的原因。

# 实测裁剪框（与 `global_popups.py` 的 `_WEB_NETWORK_MESSAGE_REGION` /
# `_WEB_ERROR_CLOSE_REGION` 对应）。⚠️ 这里**独立写死**，绝不从被测函数里取：
# 否则函数挪到哪儿、断言就跟着挪到哪儿，反向注入违规会纹丝不动（已踩过）。
WEB_BAR_BOX = (624, 550, 672, 84)
WEB_CLOSE_BOX = (1852, 66, 54, 54)


def _erase(screen: np.ndarray, box: tuple[int, int, int, int]) -> np.ndarray:
    erased = screen.copy()
    x, y, w, h = box
    erased[y : y + h, x : x + w] = 0
    return erased


def test_web_network_error_is_dismissed_from_the_top_right_close():
    screen = load_screen("web_network_error_live_20261007.png")
    templates = load_web_network_error_templates(NAVIGATION_TEMPLATES)

    match = find_web_network_error_close(screen, templates)

    assert match is not None
    # 圆钮实测中心 (1879, 93)。
    assert 1860 <= match.center[0] <= 1900
    assert 75 <= match.center[1] <= 110
    assert match.score >= 0.99


def test_web_network_error_requires_the_message_bar():
    """判据是那条**黑底白字长条**：抹掉它就不许再命中（哪怕 X 还挂在那儿）。"""
    screen = load_screen("web_network_error_live_20261007.png")
    templates = load_web_network_error_templates(NAVIGATION_TEMPLATES)

    assert find_web_network_error_close(screen, templates) is not None
    assert find_web_network_error_close(_erase(screen, WEB_BAR_BOX), templates) is None


def test_web_network_error_requires_the_close_button():
    """⚠️ 反向：抹掉 X 也必须不命中 —— 专门盯住「长条在、X 却定位不到」那一支。

    那一支**必须返回 None**，不许退回一个猜的坐标：旁边就是屏幕右边缘，
    点偏了没有第二次机会（保守不动手，让上层照旧失败并留诊断帧）。
    """
    screen = load_screen("web_network_error_live_20261007.png")
    templates = load_web_network_error_templates(NAVIGATION_TEMPLATES)

    assert find_web_network_error_close(screen, templates) is not None
    assert find_web_network_error_close(_erase(screen, WEB_CLOSE_BOX), templates) is None


def test_web_network_error_rejects_unrelated_landscape_frames():
    """别的画面不能被误判成网页报错 —— 否则会在屏幕右上角乱点（那儿是返回/关闭）。"""
    templates = load_web_network_error_templates(NAVIGATION_TEMPLATES)
    others = [
        FIXTURES / "network_reconnect.png",
        FIXTURES / "network_reconnect_navigation.png",
        FIXTURES / "network_disconnected.png",
        FIXTURES / "network_disconnected_live_20261004.png",
        FIXTURES / "intimacy_level_up_live_20260815.png",
        FIXTURES / "pet_gift_live_20260928.png",
        WORLD_BOSS_FIXTURES / "knights_home.png",
        STORY_FIXTURES / "stage.png",
    ]

    for path in others:
        if not path.is_file():
            continue
        screen = np.asarray(Image.open(path).convert("RGB"))[:1132, :1982]
        assert find_web_network_error_close(screen, templates) is None, path.name


def test_the_two_network_failures_do_not_recognize_each_other():
    """两种网络失败**各认各的**：网页报错帧上认不出断线弹窗，断线弹窗帧上也认不出长条。

    这是「别把它们并成一条」的机器守门 —— 并了的后果是网页报错时去点屏幕中央
    （那里什么都没有），点满 4 次才熔断，社区那一轮全废。
    """
    reconnect = load_network_reconnect_templates(TEMPLATES)
    web = load_web_network_error_templates(NAVIGATION_TEMPLATES)

    web_error_frame = load_screen("web_network_error_live_20261007.png")
    assert find_network_retry(web_error_frame, reconnect) is None

    for name in ("network_reconnect.png", "network_disconnected.png"):
        assert find_web_network_error_close(load_screen(name), web) is None, name


def test_global_guard_dismisses_web_network_error():
    """守卫必须能消费掉这条长条，然后交回「长条已消失」的那一帧。"""
    with_error = load_screen("web_network_error_live_20261007.png")
    recovered = _erase(with_error, WEB_BAR_BOX)
    screens = iter([with_error, with_error, recovered])
    clicks: list[tuple[int, int]] = []
    logs: list[str] = []
    clock = FakeClock()
    runtime = Runtime(
        lambda: next(screens),
        clicks.append,
        monotonic=clock.now,
        emit=logs.append,
    )
    runtime.set_capture_guard(
        Epic7GlobalPopupGuard(
            load_network_reconnect_templates(TEMPLATES),
            web_network_error_templates=load_web_network_error_templates(
                NAVIGATION_TEMPLATES
            ),
            sleep=clock.sleep,
            now=clock.now,
        )
    )

    received = runtime.capture()

    assert np.array_equal(received, recovered)
    assert len(clicks) == 1
    assert 1860 <= clicks[0][0] <= 1900
    assert 75 <= clicks[0][1] <= 110
    assert any("动作=dismiss-web-network-error" in line for line in logs)


# 段位升级奖励：首次升至某段位后出现的第二层弹窗。


def _global_screen(name: str) -> np.ndarray:
    return np.asarray(Image.open(FIXTURES / name).convert("RGB"))


def _arena_screen(name: str) -> np.ndarray:
    return np.asarray(Image.open(ARENA_FIXTURES / name).convert("RGB"))


def _hero_screen(name: str) -> np.ndarray:
    return np.asarray(Image.open(HERO_FIXTURES / name).convert("RGB"))


# PC 段位升级奖励文字变体；PC 和模拟器判页口径分别回归。
PC_NAVIGATION_TEMPLATES = TemplateDir(NAVIGATION_TEMPLATES, "pc")




def test_shared_arena_rank_reward_templates_do_not_fire_on_the_pc_frame():
    """隔离铁律：模拟器口径仍解析到共享图，这颗 PC 帧上判据原样不成立。"""
    popup = _global_screen("arena_rank_reward_pc_live_20261106.png")
    templates = load_arena_rank_reward_templates(NAVIGATION_TEMPLATES)

    assert (
        find_arena_rank_reward_close(popup, templates.title, templates.close)
        is None
    )


def test_pc_arena_rank_reward_still_requires_both_anchors():
    """换图不许把「双锚点」这层保护一起换掉。"""
    popup = _global_screen("arena_rank_reward_pc_live_20261106.png")
    templates = load_arena_rank_reward_templates(PC_NAVIGATION_TEMPLATES)
    without_title = popup.copy()
    without_title[285:365, 820:1180] = 0
    without_close = popup.copy()
    without_close[795:905, 860:1140] = 0

    assert (
        find_arena_rank_reward_close(
            without_title, templates.title, templates.close
        )
        is None
    )
    assert (
        find_arena_rank_reward_close(
            without_close, templates.title, templates.close
        )
        is None
    )


def test_pc_arena_rank_reward_popup_rejects_neighbour_pages():
    templates = load_arena_rank_reward_templates(PC_NAVIGATION_TEMPLATES)

    for name in (
        "rank_promotion_master.png",
        "selected.png",
        "result_defeat_live_20260925.png",
    ):
        assert (
            find_arena_rank_reward_close(
                _arena_screen(name), templates.title, templates.close
            )
            is None
        ), name




def test_arena_rank_reward_popup_is_recognized_from_both_anchors():
    """标题「升级奖励」+ 底部「点击关闭」，两个锚点都命中才算。

    夹具就是那次失败帧：`20261020_080245_283281_no_transition_confirming_to_list.png`。
    """
    popup = _global_screen("arena_rank_reward_live_20261020.png")
    templates = load_arena_rank_reward_templates(NAVIGATION_TEMPLATES)

    match = find_arena_rank_reward_close(popup, templates.title, templates.close)

    assert match is not None
    # 「点击关闭」实测中心 (961, 832)。
    assert 900 <= match.center[0] <= 1020
    assert 800 <= match.center[1] <= 865


def test_arena_rank_reward_popup_requires_title_and_close_anchor():
    """两个锚点缺一不可：标题挡乱命中，关闭点给点击位置。"""
    popup = _global_screen("arena_rank_reward_live_20261020.png")
    templates = load_arena_rank_reward_templates(NAVIGATION_TEMPLATES)
    without_title = popup.copy()
    without_title[285:365, 820:1180] = 0
    without_close = popup.copy()
    without_close[795:905, 860:1140] = 0

    assert (
        find_arena_rank_reward_close(
            without_title, templates.title, templates.close
        )
        is None
    )
    assert (
        find_arena_rank_reward_close(
            without_close, templates.title, templates.close
        )
        is None
    )


def test_arena_rank_reward_close_alone_is_not_exclusive():
    """⚠️ 这条钉住「为什么必须双锚点」，别把标题那半拆掉。

    底部「点击关闭」是游戏里**通用**的一行灰字：在「刻印结果」弹窗上它单独就有
    0.95+，比任何合理阈值都高。所以它是**点击点**，不是判据 —— 判据是标题。
    这条测试同时证明两件事：那张图上「关闭点」确实很高分，而**整个判据仍然返回 None**。
    """
    from auto_game_unified.core.matcher import find_template

    other = _hero_screen("imprint_result_popup.png")
    templates = load_arena_rank_reward_templates(NAVIGATION_TEMPLATES)

    close_only = find_template(
        other,
        templates.close,
        popups_module._ARENA_RANK_REWARD_THRESHOLD,
        region=popups_module._ARENA_RANK_REWARD_CLOSE_REGION,
        reference_size=(1982, 1132),
    )
    assert close_only is not None, "这行灰字在别的弹窗上应当仍然像"
    assert close_only.score > 0.90

    assert find_arena_rank_reward_close(other, templates.title, templates.close) is None


def test_arena_rank_reward_popup_rejects_the_pages_around_it():
    """弹窗出现前那一页（段位提升）与消失后那一页（对手列表/详情）都不能命中。

    否则守卫会在这两页上反复点、把流程顶住 —— 比不认更糟。

    ⚠️ 只用 1982x1132 的帧：``list.png`` / ``rank_confirm.png`` 是 3200x2000
    （另一条采集通道），喂进来会先撞 ``matcher`` 的宽高比守卫，
    测不到判据本身，等于白测。
    """
    templates = load_arena_rank_reward_templates(NAVIGATION_TEMPLATES)

    for name in (
        "rank_promotion_master.png",
        "selected.png",
        "result_defeat_live_20260925.png",
    ):
        assert (
            find_arena_rank_reward_close(
                _arena_screen(name), templates.title, templates.close
            )
            is None
        ), name


def _smith_screen(name):
    return np.asarray(Image.open(FIXTURES.parent / "epic7_blacksmith" / name).convert("RGB"))


def test_smith_upgrade_guard_stops_after_four_unconfirmed_clicks():
    popup = _smith_screen("emu_08_levelup_01.png")
    clock = FakeClock()
    clicks = []
    runtime = Runtime(lambda: popup, clicks.append, monotonic=clock.now)
    runtime.set_capture_guard(Epic7GlobalPopupGuard(
        load_network_reconnect_templates(TEMPLATES),
        smith_upgrade_templates=popups_module.load_smith_upgrade_templates(TEMPLATES),
        sleep=clock.sleep, now=clock.now,
    ))
    with pytest.raises(RuntimeError, match="铁匠铺升级弹窗点击4次"):
        runtime.capture()
    assert len(clicks) == 4


def test_smith_upgrade_guard_requires_both_anchors_and_returns_underlying_page():
    from auto_game_unified.core.matcher import matching_backend

    templates = popups_module.load_smith_upgrade_templates(TEMPLATES)
    for backend, name in [
        ("emulator", "emu_08_levelup_01.png"),
        ("emulator", "emu_03_after_sell_02.png"),
        ("emulator", "emu_16_after_confirm_01.png"),
        ("pc", "pc_smith_upgrade_20261214.png"),
    ]:
        with matching_backend(backend):
            popup = _smith_screen(name)
            recovered = _smith_screen("pc_skill_panel_20261213.png" if backend == "pc" else "emu_01_home_02.png")
            screens = iter([popup, popup, recovered])
            clicks = []
            clock = FakeClock()
            runtime = Runtime(screens.__next__, clicks.append, monotonic=clock.now)
            guard = Epic7GlobalPopupGuard(
                load_network_reconnect_templates(TEMPLATES), smith_upgrade_templates=templates,
                sleep=clock.sleep, now=clock.now,
            )
            runtime.set_capture_guard(guard)
            assert runtime.capture() is recovered
            assert len(clicks) == 1
            assert 940 <= clicks[0][0] <= 980 and 1080 <= clicks[0][1] <= 1105
            for top, bottom in [(200, 340), (1040, 1130)]:
                partial = popup.copy()
                partial[top:bottom] = 0
                assert guard._find_popup(partial)[0] is None
            for other in ("emu_13_challenge_confirm_01.png", "emu_16_challenge_win_01.png",
                          "emu_09_skill_panel_01.png", "emu_05_storage_list_01.png"):
                assert guard._find_popup(_smith_screen(other))[0] is None


@pytest.mark.parametrize(("backend", "popup_name", "normal_name"), [
    ("emulator", "emu_08_levelup_01.png", "emu_01_home_02.png"),
    ("emulator", "emu_03_after_sell_02.png", "emu_09_skill_panel_01.png"),
    ("emulator", "emu_16_after_confirm_01.png", "emu_16_challenge_win_01.png"),
    ("pc", "pc_smith_upgrade_20261214.png", "pc_skill_panel_20261213.png"),
])
def test_original_smith_upgrade_observation_matches_legacy(backend, popup_name, normal_name):
    from auto_game_unified.core import frame_geometry
    from auto_game_unified.core.matcher import matching_backend

    templates = popups_module.load_smith_upgrade_templates(TEMPLATES)
    guard = Epic7GlobalPopupGuard(
        load_network_reconnect_templates(TEMPLATES), smith_upgrade_templates=templates,
    )
    with matching_backend(backend):
        legacy = _smith_screen(popup_name)
        original = frame_geometry.render_view(legacy)
        expected = popups_module.find_smith_upgrade_close(legacy, templates)
        observed = popups_module.find_smith_upgrade_close(original, templates, content_render=original)
        assert expected is not None and observed is not None
        assert observed.center == expected.center
        assert observed.score == pytest.approx(expected.score)
        evidence = guard.inspect_original(original)
        assert (evidence.status, evidence.name) == ("confirmed", "smith_upgrade")

        normal = frame_geometry.render_view(_smith_screen(normal_name))
        assert guard.inspect_original(normal).name != "smith_upgrade"
        for top, bottom in [(200, 340), (1040, 1130)]:
            partial = legacy.copy()
            partial[top:bottom] = 0
            assert guard.inspect_original(frame_geometry.render_view(partial)).name != "smith_upgrade"


def test_guard_dismisses_the_arena_rank_reward_popup():
    popup = _global_screen("arena_rank_reward_live_20261020.png")
    # 弹窗消掉之后落回的「对手详情/列表」那一页（1982x1132，见上一条的尺寸说明）。
    recovered = _arena_screen("selected.png")
    screens = iter([popup, popup, recovered])
    clicks = []
    logs = []
    clock = FakeClock()
    runtime = Runtime(
        lambda: next(screens),
        clicks.append,
        monotonic=clock.now,
        emit=logs.append,
    )
    runtime.set_capture_guard(
        Epic7GlobalPopupGuard(
            load_network_reconnect_templates(TEMPLATES),
            arena_rank_reward_templates=load_arena_rank_reward_templates(
                NAVIGATION_TEMPLATES
            ),
            sleep=clock.sleep,
            now=clock.now,
        )
    )

    received = runtime.capture()

    assert np.array_equal(received, recovered)
    assert len(clicks) == 1
    assert 900 <= clicks[0][0] <= 1020
    assert 800 <= clicks[0][1] <= 865
    assert any("动作=close-arena-rank-reward" in line for line in logs)


# 战斗记录是竞技场入口的防守战报及段位变动通知，与战后升级奖励不同。


def test_battle_record_popup_is_recognized_from_both_anchors():
    """战斗记录标题与底部关闭控件双锚均须命中。"""
    popup = _global_screen("battle_record_live_20261030.png")
    templates = load_battle_record_templates(NAVIGATION_TEMPLATES)

    match = find_battle_record_close(popup, templates.title, templates.close)

    assert match is not None
    # 「点击关闭」实测中心 (961, 879)。
    assert 900 <= match.center[0] <= 1020
    assert 845 <= match.center[1] <= 915


def test_battle_record_popup_requires_title_and_close_anchor():
    """两个锚点缺一不可：标题挡乱命中，关闭点给点击位置。"""
    popup = _global_screen("battle_record_live_20261030.png")
    templates = load_battle_record_templates(NAVIGATION_TEMPLATES)
    without_title = popup.copy()
    without_title[226:306, 820:1180] = 0
    without_close = popup.copy()
    without_close[795:905, 860:1140] = 0

    assert (
        find_battle_record_close(without_title, templates.title, templates.close)
        is None
    )
    assert (
        find_battle_record_close(without_close, templates.title, templates.close)
        is None
    )


def test_battle_record_popup_rejects_the_pages_around_it():
    """弹窗出现前后那几页都不能命中 —— 否则守卫会反复点、把流程顶住。

    最贴近现场的那张是 ``quick_menu_over_arena_live_20261030``：同一次事故里
    弹窗消掉之后、回家卡住的那一帧（快捷菜单展开在竞技场页上）。
    """
    templates = load_battle_record_templates(NAVIGATION_TEMPLATES)

    for frame in (
        np.asarray(
            Image.open(
                ROOT
                / "tests"
                / "fixtures"
                / "epic7_navigation"
                / "quick_menu_over_arena_live_20261030.png"
            ).convert("RGB")
        ),
        _arena_screen("selected.png"),
        _arena_screen("result_defeat_live_20260925.png"),
    ):
        assert find_battle_record_close(frame, templates.title, templates.close) is None


def test_guard_dismisses_the_battle_record_popup():
    popup = _global_screen("battle_record_live_20261030.png")
    # 弹窗消掉之后落回的「对手详情」那一页。
    recovered = _arena_screen("selected.png")
    screens = iter([popup, popup, recovered])
    clicks = []
    logs = []
    clock = FakeClock()
    runtime = Runtime(
        lambda: next(screens),
        clicks.append,
        monotonic=clock.now,
        emit=logs.append,
    )
    runtime.set_capture_guard(
        Epic7GlobalPopupGuard(
            load_network_reconnect_templates(TEMPLATES),
            battle_record_templates=load_battle_record_templates(
                NAVIGATION_TEMPLATES
            ),
            sleep=clock.sleep,
            now=clock.now,
        )
    )

    received = runtime.capture()

    assert np.array_equal(received, recovered)
    assert len(clicks) == 1
    assert 900 <= clicks[0][0] <= 1020
    assert 845 <= clicks[0][1] <= 915
    assert any("动作=close-battle-record" in line for line in logs)


# 骑士团成长 Rank 提升通知：覆盖骑士团主页的独立弹窗。


def test_knights_growth_rank_popup_is_recognized_from_both_anchors():
    """标题「骑士团成长Rank提升」+ 底部「点击关闭」，两个锚点都命中才算。"""
    popup = _global_screen("knights_growth_rank_live_20261030.png")
    templates = load_knights_growth_rank_templates(NAVIGATION_TEMPLATES)

    match = find_knights_growth_rank_close(popup, templates.title, templates.close)

    assert match is not None
    # 「点击关闭」实测中心 (960, 1034)。它比段位奖励那层（y≈879）低得多 ——
    # 这层弹窗更高，所以关闭点在更下面。
    assert 900 <= match.center[0] <= 1020
    assert 1000 <= match.center[1] <= 1070


def test_knights_growth_rank_popup_requires_title_and_close_anchor():
    """两个锚点缺一不可。"""
    popup = _global_screen("knights_growth_rank_live_20261030.png")
    templates = load_knights_growth_rank_templates(NAVIGATION_TEMPLATES)
    without_title = popup.copy()
    without_title[160:250, 720:1220] = 0
    without_close = popup.copy()
    without_close[995:1085, 880:1100] = 0

    assert (
        find_knights_growth_rank_close(without_title, templates.title, templates.close)
        is None
    )
    assert (
        find_knights_growth_rank_close(without_close, templates.title, templates.close)
        is None
    )


def test_knights_growth_rank_popup_rejects_the_pages_around_it():
    """弹窗背后的骑士团主页 / 快捷菜单 / 大厅都不能命中。"""
    templates = load_knights_growth_rank_templates(NAVIGATION_TEMPLATES)

    for name in ("quick_menu_over_lobby", "lobby"):
        frame = np.asarray(
            Image.open(
                ROOT / "tests" / "fixtures" / "epic7_navigation" / f"{name}.png"
            ).convert("RGB")
        )
        assert (
            find_knights_growth_rank_close(frame, templates.title, templates.close)
            is None
        ), name


def test_guard_dismisses_the_knights_growth_rank_popup():
    popup = _global_screen("knights_growth_rank_live_20261030.png")
    # 弹窗消掉之后落回的大厅那一页。
    recovered = np.asarray(
        Image.open(
            ROOT / "tests" / "fixtures" / "epic7_navigation" / "lobby.png"
        ).convert("RGB")
    )
    screens = iter([popup, popup, recovered])
    clicks = []
    logs = []
    clock = FakeClock()
    runtime = Runtime(
        lambda: next(screens),
        clicks.append,
        monotonic=clock.now,
        emit=logs.append,
    )
    runtime.set_capture_guard(
        Epic7GlobalPopupGuard(
            load_network_reconnect_templates(TEMPLATES),
            knights_growth_rank_templates=load_knights_growth_rank_templates(
                NAVIGATION_TEMPLATES
            ),
            sleep=clock.sleep,
            now=clock.now,
        )
    )

    received = runtime.capture()

    assert np.array_equal(received, recovered)
    assert len(clicks) == 1
    assert 900 <= clicks[0][0] <= 1020
    assert 1000 <= clicks[0][1] <= 1070
    assert any("动作=close-knights-growth-rank" in line for line in logs)










# 轻触后解锁教学遮罩。




def test_tutorial_unlock_does_not_fire_on_other_global_popups():
    """排他回归：别的全局弹窗 / 正常页面不许被认成这层教学遮罩。"""
    pc_templates = load_tutorial_unlock_templates(TemplateDir(TEMPLATES, "pc"))
    for name in (
        "arena_rank_reward_live_20261020.png",
        "date_change_pc_live_20261103.png",
        "login_reward_pc_live_20261103.png",
        "network_reconnect.png",
        "friendship_points_pc_20260830.png",
    ):
        assert find_tutorial_unlock_skip(load_screen(name), pc_templates) is None, name




# 新手教学期间常驻的跳过教学控件。




def test_tutorial_skip_button_is_recognised_on_emulator_and_points_at_the_cross():
    """跳过教学以不含可变角标的文字判页，独立 X 控件决定点击落点。"""
    screen = load_screen("tutorial_skip_emulator_live_20261122.png")
    templates = load_tutorial_skip_templates(TemplateDir(TEMPLATES, "emulator"))

    match = find_tutorial_skip_point(screen, templates)

    assert match is not None
    assert match.score >= 0.95
    assert abs(match.center[0] - 1873) <= 8, match.center
    assert abs(match.center[1] - 104) <= 8, match.center
    # 点的是 ✕，不是「跳过教学」四个字（文字中心约在 x=1748）
    assert match.center[0] > 1820, match.center


def test_tutorial_skip_does_not_fire_on_other_pages():
    """排他回归：别的弹窗 / 普通页面不许被认成「跳过教学」。"""
    pc_templates = load_tutorial_skip_templates(TemplateDir(TEMPLATES, "pc"))
    for name in (
        # ⚠️「轻触后解锁」那层遮罩**自己也带着同一个 ✕**（上面那条 `tutorial_unlock`
        #    守卫点的就是它），所以它不算这条判据的误判，不放进排他列表。
        "arena_rank_reward_live_20261020.png",
        "date_change_pc_live_20261103.png",
        "login_reward_pc_live_20261103.png",
        "network_reconnect.png",
        "friendship_points_pc_20260830.png",
    ):
        assert find_tutorial_skip_point(load_screen(name), pc_templates) is None, name


def test_shared_tutorial_skip_on_pc_still_clicks_the_cross():
    screen = load_screen("tutorial_skip_pc_live_20261106.png")
    templates = load_tutorial_skip_templates(resolve_template_dir(TEMPLATES, "pc"))

    match = find_tutorial_skip_point(screen, templates)

    assert match is not None
    assert 1855 <= match.center[0] <= 1894 and 80 <= match.center[1] <= 122




# 每周排名开始通知覆盖竞技场对手列表。


def test_weekly_rank_start_popup_is_recognized_from_both_anchors():
    popup = _arena_screen("weekly_rank_start_popup.png")
    templates = load_weekly_rank_start_templates(NAVIGATION_TEMPLATES)

    match = find_weekly_rank_start_close(popup, templates.title, templates.close)

    assert match is not None
    # 这一层的「点击关闭」比别的弹窗低：中心约 (961, 936)。
    assert 900 <= match.center[0] <= 1020
    assert 890 <= match.center[1] <= 970


def test_weekly_rank_start_popup_requires_both_anchors():
    """标题与关闭点缺一不可；单靠通用灰字会乱点。"""
    popup = _arena_screen("weekly_rank_start_popup.png")
    templates = load_weekly_rank_start_templates(NAVIGATION_TEMPLATES)
    without_title = popup.copy()
    without_title[180:300, 740:1240] = 0
    without_close = popup.copy()
    without_close[850:980, 820:1160] = 0

    assert (
        find_weekly_rank_start_close(without_title, templates.title, templates.close)
        is None
    )
    assert (
        find_weekly_rank_start_close(without_close, templates.title, templates.close)
        is None
    )


def test_weekly_rank_start_popup_rejects_nearby_popups_and_pages():
    """旁边的两层竞技场弹窗和普通页都不能命中，否则守卫会反复点。"""
    templates = load_weekly_rank_start_templates(NAVIGATION_TEMPLATES)

    for frame in (
        _arena_screen("selected.png"),
        _global_screen("battle_record_live_20261030.png"),
        # 跨路线反例：同一天另一条 ✗ 的首领战主页现场帧（1982x1132，与基准画布一致）。
        _world_boss_screen("worldboss_home_manage_support_team.png"),
    ):
        assert (
            find_weekly_rank_start_close(frame, templates.title, templates.close)
            is None
        )


def test_guard_dismisses_weekly_rank_start_popup():
    popup = _arena_screen("weekly_rank_start_popup.png")
    recovered = _arena_screen("selected.png")
    screens = iter([popup, popup, recovered])
    clicks = []
    logs = []
    clock = FakeClock()
    runtime = Runtime(
        lambda: next(screens),
        clicks.append,
        monotonic=clock.now,
        emit=logs.append,
    )
    runtime.set_capture_guard(
        Epic7GlobalPopupGuard(
            load_network_reconnect_templates(TEMPLATES),
            weekly_rank_start_templates=load_weekly_rank_start_templates(
                NAVIGATION_TEMPLATES
            ),
            sleep=clock.sleep,
            now=clock.now,
        )
    )

    received = runtime.capture()

    assert np.array_equal(received, recovered)
    assert len(clicks) == 1
    assert 900 <= clicks[0][0] <= 1020
    assert 890 <= clicks[0][1] <= 970
    assert any("动作=close-weekly-rank-start" in line for line in logs)


# 每周排名选择奖励：默认钻石，须按偏好选择奖励并核实选中状态后提交。


def _lit_claim_confirm(frame: np.ndarray) -> np.ndarray:
    """造一帧「已经选中钻石」：把领取按钮那行灰字整体提亮。

    只抬亮度、不动形状 —— 真机上按钮可用时就是文字转白，形状不变。
    """
    lit = frame.astype(np.int16).copy()
    lit[831:869, 853:1066] = np.clip(lit[831:869, 853:1066] + 70, 0, 255)
    return lit.astype(np.uint8)


def test_weekly_rank_select_popup_points_at_the_diamond_card_first():
    popup = _arena_screen("weekly_rank_select_popup.png")
    templates = load_weekly_rank_select_templates(NAVIGATION_TEMPLATES)

    choice = find_weekly_rank_select_action(popup, templates)

    assert choice is not None
    match, action = choice
    assert action == "select-weekly-rank-diamond"
    # 左侧天空石卡片整块是 (773,575,127,127)，中心 (836,638)。
    assert 820 <= match.center[0] <= 850, match.center
    assert 620 <= match.center[1] <= 655, match.center


def test_current_weekly_rank_popup_respects_reward_preference_before_claim():
    popup = _arena_screen("weekly_rank_choice_pc_live_20261203.png")
    selected = _arena_screen("weekly_rank_choice_selected_pc_live_20261203.png")
    templates = load_weekly_rank_select_templates(NAVIGATION_TEMPLATES)

    assert find_weekly_rank_select_action(popup, templates)[1] == "select-weekly-rank-diamond"
    assert find_weekly_rank_select_action(popup, templates, reward="mystic")[1] == "select-weekly-rank-mystic"
    assert find_weekly_rank_select_action(selected, templates)[1] == "claim-weekly-rank-select"
    assert find_weekly_rank_select_action(selected, templates, reward="mystic")[1] == "select-weekly-rank-mystic"


def test_current_weekly_rank_popup_submits_claim_only_once_when_receipt_stalls():
    popup = _arena_screen("weekly_rank_choice_selected_pc_live_20261203.png")
    clicks = []
    clock = FakeClock()
    runtime = Runtime(lambda: popup, clicks.append, monotonic=clock.now, emit=lambda _: None)
    runtime.set_capture_guard(Epic7GlobalPopupGuard(
        load_network_reconnect_templates(TEMPLATES),
        weekly_rank_select_templates=load_weekly_rank_select_templates(NAVIGATION_TEMPLATES),
        sleep=clock.sleep, now=clock.now, poll_seconds=0.1,
        retry_interval_seconds=0.0, failure_seconds=0.45,
    ))

    with pytest.raises(popups_module.SharedNoticeCloseUnconfirmed, match="已提交一次"):
        runtime.capture()
    assert len(clicks) == 1


def test_weekly_rank_select_popup_can_be_switched_to_the_mystic_card():
    """选择神秘书签偏好时点击右侧奖励卡；不得代选其它奖励。"""
    popup = _arena_screen("weekly_rank_select_popup.png")
    templates = load_weekly_rank_select_templates(NAVIGATION_TEMPLATES)

    choice = find_weekly_rank_select_action(popup, templates, reward="mystic")

    assert choice is not None
    match, action = choice
    assert action == "select-weekly-rank-mystic"
    # 右侧神秘奖励卡整块是 (1021,568,127,127)，中心约 (1084,631)。
    assert 1060 <= match.center[0] <= 1105, match.center
    assert 610 <= match.center[1] <= 655, match.center


def test_weekly_rank_select_popup_never_falls_back_to_the_other_card():
    """要的那张卡认不出来时不点另一张：一周一次，领错就没了。"""
    popup = _arena_screen("weekly_rank_select_popup.png")
    templates = load_weekly_rank_select_templates(NAVIGATION_TEMPLATES)
    broken = popup.copy()
    broken[535:735, 1000:1160] = 0     # 抹掉右侧神秘卡

    assert find_weekly_rank_select_action(broken, templates, reward="mystic") is None
    assert find_weekly_rank_select_action(broken, templates) is not None


def test_weekly_rank_claim_needs_the_card_selected_not_just_a_lit_button():
    """亮按钮不是选中证据：两张卡均无金边时只选卡，不提交领取。"""
    popup = _arena_screen("weekly_rank_select_popup.png")
    lit = _lit_claim_confirm(popup)
    templates = load_weekly_rank_select_templates(NAVIGATION_TEMPLATES)

    before = find_weekly_rank_select_action(popup, templates)
    after = find_weekly_rank_select_action(lit, templates)

    assert before is not None and before[1] == "select-weekly-rank-diamond"
    assert after is not None
    match, action = after
    assert action == "select-weekly-rank-diamond", action
    # 选卡落点仍是左卡中心 (836,638)
    assert 820 <= match.center[0] <= 850, match.center


def test_weekly_rank_claim_rejects_both_cards_selected():
    """双选无法判断用户意图：不提交领取。"""
    popup = _arena_screen("weekly_rank_choice_selected_pc_live_20261203.png")
    both = popup.copy()
    # 把左卡的金边带复制到右卡同一高度，制造「两张都选中」。
    both[515:560, 965:1195] = popup[515:560, 715:945]
    templates = load_weekly_rank_select_templates(NAVIGATION_TEMPLATES)

    choice = find_weekly_rank_select_action(both, templates)

    assert choice is not None
    assert choice[1] == "select-weekly-rank-diamond", choice[1]


def test_weekly_rank_select_popup_needs_all_three_anchors():
    """标题、卡片、领取按钮缺一不可：缺了就宁可不点，也不能猜一个坐标去领奖。"""
    popup = _arena_screen("weekly_rank_select_popup.png")
    templates = load_weekly_rank_select_templates(NAVIGATION_TEMPLATES)

    without_title = popup.copy()
    without_title[275:385, 740:1200] = 0
    without_card = popup.copy()
    without_card[535:735, 735:945] = 0
    without_confirm = popup.copy()
    without_confirm[800:900, 820:1120] = 0

    assert find_weekly_rank_select_action(without_title, templates) is None
    assert find_weekly_rank_select_action(without_card, templates) is None
    assert find_weekly_rank_select_action(without_confirm, templates) is None


def test_weekly_rank_select_popup_rejects_other_arena_pages():
    """竞技场别的弹窗与普通页都不能命中，否则守卫会在那些页面上乱点。"""
    templates = load_weekly_rank_select_templates(NAVIGATION_TEMPLATES)

    for frame in (
        _arena_screen("selected.png"),
        _global_screen("battle_record_live_20261030.png"),
    ):
        assert find_weekly_rank_select_action(frame, templates) is None


def test_guard_selects_the_diamond_then_claims_the_reward():
    """端到端：第一帧点钻石卡片，选中后下一帧点领取，弹窗消失后放行。"""
    popup = _arena_screen("weekly_rank_select_popup.png")
    # 第二帧必须是「真的选中了卡」：亮按钮本身不是选中证据。
    selected = _arena_screen("weekly_rank_choice_selected_pc_live_20261203.png")
    recovered = _arena_screen("selected.png")
    screens = iter([popup, popup, selected, recovered])
    clicks = []
    logs = []
    clock = FakeClock()
    runtime = Runtime(
        lambda: next(screens),
        clicks.append,
        monotonic=clock.now,
        emit=logs.append,
    )
    runtime.set_capture_guard(
        Epic7GlobalPopupGuard(
            load_network_reconnect_templates(TEMPLATES),
            weekly_rank_select_templates=load_weekly_rank_select_templates(
                NAVIGATION_TEMPLATES
            ),
            sleep=clock.sleep,
            now=clock.now,
            poll_seconds=0.1,
            retry_interval_seconds=0.0,
        )
    )

    received = runtime.capture()

    assert np.array_equal(received, recovered)
    assert len(clicks) == 2, clicks
    assert 820 <= clicks[0][0] <= 850, clicks
    assert 620 <= clicks[0][1] <= 655, clicks
    assert 900 <= clicks[1][0] <= 1020, clicks
    assert 830 <= clicks[1][1] <= 875, clicks
    assert any("动作=select-weekly-rank-diamond" in line for line in logs)
    assert any("动作=claim-weekly-rank-select" in line for line in logs)


# 背包已满：模拟器三按钮中只允许点击取消，不整理或扩充背包。


def test_equipment_bag_full_emulator_frame_closes_with_cancel():
    templates = load_equipment_bag_full_templates(TEMPLATES)
    assert templates is not None
    screen = _global_screen("equipment_bag_full_emulator_live_20261118.png")

    match = find_equipment_bag_full_close(screen, templates)

    assert match is not None
    assert 590 <= match.center[0] <= 690, match.center  # 左侧那颗「取消」
    assert 760 <= match.center[1] <= 830, match.center


def test_equipment_bag_full_does_not_fire_on_an_unrelated_page():
    templates = load_equipment_bag_full_templates(TEMPLATES)
    # 弹窗关掉之后落回的准备战斗页：同一屏、弹窗没了 —— 模板必须一个都不命中。
    screen = _global_screen("equipment_bag_full_dismissed_emulator_live_20261118.png")

    assert find_equipment_bag_full_close(screen, templates) is None


def test_guard_closes_the_bag_full_popup_and_records_the_stop():
    """守卫只点取消一次，记录资源阻断并返回触发帧供路线收尾。"""
    popup = _global_screen("equipment_bag_full_emulator_live_20261118.png")
    # 阻断弹窗**不追求交还干净帧**：点掉这一层，主循环立刻按资源耗尽收工，
    # 所以守卫原样返回触发那一帧（对比普通弹窗会一直 recapture 到干净为止）。
    screens = iter([popup, popup])
    clicks: list[tuple[int, int]] = []
    logs: list[str] = []
    clock = FakeClock()
    runtime = Runtime(
        lambda: next(screens),
        clicks.append,
        monotonic=clock.now,
        emit=logs.append,
    )
    runtime.set_capture_guard(
        Epic7GlobalPopupGuard(
            load_network_reconnect_templates(TEMPLATES),
            equipment_bag_full_templates=load_equipment_bag_full_templates(TEMPLATES),
            sleep=clock.sleep,
            now=clock.now,
            poll_seconds=0.1,
            retry_interval_seconds=0.0,
        )
    )

    received = runtime.capture()

    assert np.array_equal(received, popup)
    assert len(clicks) == 1, clicks
    assert 590 <= clicks[0][0] <= 690, clicks
    assert 760 <= clicks[0][1] <= 830, clicks
    assert runtime.consume_blocking_popup() == "装备背包已满"
    assert any("弹出=装备背包已满" in line for line in logs)


# 未知弹窗兜底默认关闭，显式授权后作为最后匹配项；两帧稳定、两次点击预算。
# 通用关闭文字不排他，原 515 张夹具中 22 张弹窗超过 0.85，不能代替业务判页。


def _unknown_close_guard(clock):
    """只装配队尾兜底所需的最小守卫：worldboss 那张「点击关闭」模板。"""
    return Epic7GlobalPopupGuard(
        load_network_reconnect_templates(TEMPLATES),
        worldboss_support_reward_templates=load_worldboss_support_reward_templates(
            NAVIGATION_TEMPLATES
        ),
        sleep=clock.sleep,
        now=clock.now,
        poll_seconds=0.1,
    )


def test_generic_click_close_hits_the_unregistered_popup():
    """正例（圣域已解锁弹窗）：复用现成模板就能定位到那行灰字。"""
    screen = load_screen("unregistered_click_close_live_20261122.png")
    match = find_generic_click_close(
        screen,
        load_worldboss_support_reward_templates(NAVIGATION_TEMPLATES).close,
    )
    assert match is not None
    assert match.score >= 0.85
    # 落点在屏幕下方那行关闭文案附近（实测 (960, 834)）。
    assert 820 <= match.center[0] <= 1100
    assert 760 <= match.center[1] <= 920


@pytest.mark.parametrize(
    "fixture",
    [
        # 全部是 1982x1132 标准画布的正常业务页（旧画布 3200x2000 会触发
        # 宽高比守卫抛错，用不了）。战斗 / 关卡 / 世界首领主页 / 断线弹窗。
        (STORY_FIXTURES / "battle_auto_on_live_20260809.png"),
        (STORY_FIXTURES / "stage_pc_live_20261101.png"),
        (WORLD_BOSS_FIXTURES / "worldboss_home.png"),
        (FIXTURES / "network_reconnect.png"),
    ],
)
def test_generic_click_close_rejects_normal_game_frames(fixture):
    """反向护栏：正常业务页（关卡/结算/战斗/列表/断线弹窗）一个都不许命中。

    那行灰字本身不排他，正是靠这一条证明「正常页没有它」，
    兜底才敢只在卡死时启用。
    """
    screen = np.asarray(Image.open(fixture).convert("RGB"))
    match = find_generic_click_close(
        screen,
        load_worldboss_support_reward_templates(NAVIGATION_TEMPLATES).close,
    )
    assert match is None, f"{fixture.name} 不该命中通用关闭文案"


@pytest.mark.parametrize(
    "fixture",
    [
        "unregistered_click_close_with_arrow_live_20261122.png",
        "unregistered_click_close_with_arrow_second_live_20261122.png",
    ],
)
def test_generic_click_close_point_lands_on_the_arrow_not_the_label(fixture):
    """关闭落点应为文字下方箭头；样本文字与箭头中心相差 46~53px。"""
    screen = load_screen(fixture)
    match = find_generic_click_close(
        screen,
        load_worldboss_support_reward_templates(NAVIGATION_TEMPLATES).close,
    )
    assert match is not None
    # 两张真机帧的箭头中心 y≈887 / 889；文字行中心 y≈834 / 843。
    # 与历史上成功 24+ 次的专用判据落点 (960,885) 对齐。
    assert 880 <= match.center[1] <= 895, f"落点不在箭头开关上：{match.center}"


def test_unknown_popup_is_dismissed_when_nothing_else_matches():
    """显式授权且登记类别均未命中时才清理未知通知，关闭后返回正常业务页。"""
    popup = load_screen("unregistered_click_close_with_arrow_live_20261122.png")
    normal = np.asarray(
        Image.open(STORY_FIXTURES / "battle_auto_on_live_20260809.png").convert("RGB")
    )
    screens = iter([popup, popup, normal])
    clicks: list[tuple[int, int]] = []
    logs: list[str] = []
    clock = FakeClock()
    runtime = Runtime(
        lambda: next(screens), clicks.append, monotonic=clock.now, emit=logs.append
    )
    runtime.set_capture_guard(_unknown_close_guard(clock))
    # 兜底默认关闭（路线自己的奖励弹窗也命中那行灰字）：用例显式打开。
    runtime.note_unknown_popup_allowed(True)

    received = runtime.capture()

    assert np.array_equal(received, normal)
    assert len(clicks) == 1, clicks
    # 落点在箭头开关上（文字行 y≈834，箭头 y≈887）。
    assert 880 <= clicks[0][1] <= 895, clicks
    assert any("动作=dismiss-unknown-popup" in line for line in logs)


def test_unknown_popup_does_not_fire_on_normal_business_pages():
    """反向护栏：正常业务页（战斗 / 关卡 / 世界首领主页 / 断线弹窗）一次都不点。

    这条是「兜底能进每帧守卫」的前提 —— 那行灰字不排他，全靠「正常页没有它」。
    """
    normal = np.asarray(
        Image.open(STORY_FIXTURES / "battle_auto_on_live_20260809.png").convert("RGB")
    )
    screens = iter([normal, normal, normal])
    clicks: list[tuple[int, int]] = []
    logs: list[str] = []
    clock = FakeClock()
    runtime = Runtime(
        lambda: next(screens), clicks.append, monotonic=clock.now, emit=logs.append
    )
    runtime.set_capture_guard(_unknown_close_guard(clock))
    # 兜底默认关闭（路线自己的奖励弹窗也命中那行灰字）：用例显式打开。
    runtime.note_unknown_popup_allowed(True)

    runtime.capture()

    assert clicks == []


def test_unknown_popup_skipped_without_worldboss_template():
    """没装配 worldboss 模板时（如某些后端）整段跳过，行为与改动前一致。"""
    popup = load_screen("unregistered_click_close_live_20261122.png")
    screens = iter([popup, popup])
    clicks: list[tuple[int, int]] = []
    logs: list[str] = []
    clock = FakeClock()
    runtime = Runtime(
        lambda: next(screens), clicks.append, monotonic=clock.now, emit=logs.append
    )
    runtime.set_capture_guard(
        Epic7GlobalPopupGuard(
            load_network_reconnect_templates(TEMPLATES),
            sleep=clock.sleep,
            now=clock.now,
            poll_seconds=0.1,
        )
    )

    runtime.capture()

    assert clicks == []


def test_unknown_popup_gives_up_after_two_clicks():
    """点 2 次还在 ⇒ 抛「已尝试清理未成功」，不再继续点（预算就是 2）。

    这是「封锁类弹窗」的收口：点掉也没用的时候，不能变成点-撞-点的死循环，
    要让整条路线按失败收工，并把口径写进异常文案。
    """
    popup = load_screen("unregistered_click_close_with_arrow_live_20261122.png")
    screens = iter([popup] * 6)
    clicks: list[tuple[int, int]] = []
    logs: list[str] = []
    clock = FakeClock()
    runtime = Runtime(
        lambda: next(screens), clicks.append, monotonic=clock.now, emit=logs.append
    )
    runtime.set_capture_guard(
        Epic7GlobalPopupGuard(
            load_network_reconnect_templates(TEMPLATES),
            worldboss_support_reward_templates=load_worldboss_support_reward_templates(
                NAVIGATION_TEMPLATES
            ),
            sleep=clock.sleep,
            now=clock.now,
            poll_seconds=0.1,
            retry_interval_seconds=0.0,
            failure_seconds=0.0,
        )
    )
    runtime.note_unknown_popup_allowed(True)

    with pytest.raises(RuntimeError, match="已尝试清理未成功"):
        runtime.capture()

    assert len(clicks) == 2, clicks


def test_unknown_popup_can_be_switched_off_by_runtime():
    """``unknown_popup_allowed=False``（月光剧场票提交窗口）⇒ 队尾兜底整段不参与。"""
    popup = load_screen("unregistered_click_close_with_arrow_live_20261122.png")
    screens = iter([popup, popup, popup])
    clicks: list[tuple[int, int]] = []
    logs: list[str] = []
    clock = FakeClock()
    runtime = Runtime(
        lambda: next(screens), clicks.append, monotonic=clock.now, emit=logs.append
    )
    runtime.set_capture_guard(_unknown_close_guard(clock))
    runtime.note_unknown_popup_allowed(False)

    runtime.capture()

    assert clicks == []


@pytest.mark.parametrize("backend", ["emulator", "pc"])
def test_route_owned_reward_is_not_consumed_by_the_generic_fallback(backend):
    """主线奖励帧必须留给主线读取：守卫不许抢在回执之前点掉它。

    两端正常入口装配守卫，通用「点击关闭」那行灰字在奖励弹窗上也命中
    （实测 0.8982），兜底默认开启时会把它当成 unknown_popup 关掉。
    """
    frame = np.asarray(Image.open(STORY_FIXTURES / "bonus_reward.png").convert("RGB"))[
        :1132, :1982
    ]
    clicks: list[tuple[int, int]] = []
    logs: list[str] = []
    clock = FakeClock()
    runtime = Runtime(
        lambda: frame, clicks.append, monotonic=clock.now, emit=logs.append
    )
    root = resolve_template_dir(ROOT / "games" / "epic7" / "templates", backend)
    guard = Epic7GlobalPopupGuard(
        load_network_reconnect_templates(root / "global"),
        worldboss_support_reward_templates=load_worldboss_support_reward_templates(
            root / "navigation"
        ),
        sleep=clock.sleep,
        now=clock.now,
        poll_seconds=0.1,
    )
    runtime.set_capture_guard(guard)

    match, popup, _action, _label, _message = guard._find_popup(frame)
    assert popup is None, f"奖励弹窗被兜底认成了 {popup}（{match}）"
    assert np.array_equal(runtime.capture(), frame)
    assert clicks == []


# 开战确认由全局守卫处理，必须在已授权的开战窗口内只提交一次。

EXPEDITION_FIXTURES = ROOT / "tests" / "fixtures" / "epic7_expedition"
BATTLE_START_CONFIRM_FIXTURE = "battle_start_confirm_emulator_live_20261129.png"


def test_original_battle_start_is_foreground_evidence_not_an_action(monkeypatch):
    from auto_game_unified.core import frame_geometry
    from auto_game_unified.tools.frame_geometry_pair import _foreground_reader

    screen = load_screen(BATTLE_START_CONFIRM_FIXTURE)
    guard = _foreground_reader("emulator")
    assert guard._find_popup(screen)[1] == "battle_start_confirm"
    assert guard._find_popup(screen, allow_battle_start=False)[1] != "battle_start_confirm"

    def no_padding(*args, **kwargs):
        pytest.fail("original foreground inspection rebuilt the old canvas")

    monkeypatch.setattr(legacy_frame_archive, "embed_render_frame", no_padding)
    assert guard.inspect_original(frame_geometry.render_view(screen)) == (
        popups_module.OriginalPopupEvidence("confirmed", "battle_start_confirm")
    )
    team = np.asarray(Image.open(EXPEDITION_FIXTURES / "team.png").convert("RGB"))[:1132, :1982]
    assert guard.inspect_original(frame_geometry.render_view(team)).name != "battle_start_confirm"
    missing_choice = screen.copy()
    missing_choice[780:930, 1090:1490] = 0
    assert guard.inspect_original(frame_geometry.render_view(missing_choice)).name != "battle_start_confirm"


def test_battle_start_confirm_is_dismissed_from_the_never_again_button():
    """点「不再显示」那一颗：三颗按钮结果不同，这是用户拍板的业务口径。"""
    screen = load_screen(BATTLE_START_CONFIRM_FIXTURE)
    templates = load_battle_start_confirm_templates(TEMPLATES)

    match = find_battle_start_confirm(screen, templates)

    assert match is not None
    # 只要落在那颗按钮上就行（深灰胶囊 + 白字，实测中心 1274,849）。
    assert 1100 <= match.center[0] <= 1450
    assert 780 <= match.center[1] <= 920


def test_battle_start_confirm_requires_both_anchors():
    """标题与「不再显示」缺一都不动手：只认标题会在没弹窗的画面上点空白处。"""
    screen = load_screen(BATTLE_START_CONFIRM_FIXTURE)
    templates = load_battle_start_confirm_templates(TEMPLATES)

    assert find_battle_start_confirm(
        screen, replace(templates, title=None)
    ) is None
    assert find_battle_start_confirm(
        screen, replace(templates, never_again=None)
    ) is None


def test_battle_start_confirm_rejects_the_team_page_underneath_it():
    """队伍页右下角那颗绿色按钮上印的**也是**「战斗开始」。

    这是本判据最容易翻车的地方：标题必须限定在弹窗中部，否则没弹窗的队伍页会被
    认成弹窗，然后去点「不再显示」那个坐标（那里是别的东西）。

    ⚠️ 队伍页是**所有战斗路线共用**的那一屏 —— 所以竞技场、主线、月塔的队伍页
    一并过一遍，不能只验远征。
    """
    templates = load_battle_start_confirm_templates(TEMPLATES)

    team_pages = [
        EXPEDITION_FIXTURES / "team.png",
        EXPEDITION_FIXTURES / "team_quick_battle_live_20260918.png",
        ROOT / "tests" / "fixtures" / "epic7_arena" / "team.png",
        ROOT / "tests" / "fixtures" / "epic7_story" / "team.png",
        ROOT / "tests" / "fixtures" / "epic7_story" / "team_live_20260917.png",
        ROOT / "tests" / "fixtures" / "epic7_tower" / "team.png",
    ]
    checked = 0
    for path in team_pages:
        if not path.is_file():
            continue
        checked += 1
        screen = np.asarray(Image.open(path).convert("RGB"))[:1132, :1982]
        assert find_battle_start_confirm(screen, templates) is None, path.name
    assert checked >= 4, "队伍页夹具没读到，别当成通过"


def test_battle_start_confirm_rejects_every_other_expedition_page():
    """全库远征夹具逐张过：只有那张弹窗自己命中，别的页面零误报。

    反向保证的意义：「不再显示」点过一次之后，这一页当天就不再出现 —— 如果它会把
    别的页面认成自己，那么当天剩下的每一场都会在错误的位置点一下。
    """
    templates = load_battle_start_confirm_templates(TEMPLATES)
    hit = []
    for path in sorted(EXPEDITION_FIXTURES.glob("*.png")):
        screen = np.asarray(Image.open(path).convert("RGB"))[:1132, :1982]
        if find_battle_start_confirm(screen, templates) is not None:
            hit.append(path.name)

    assert hit == []


def test_global_guard_dismisses_battle_start_confirm():
    """守卫消费掉这一层，然后交回底下的队伍页（业务看不到弹窗这一页）。

    「不再显示」= 提交开战，所以只有**本轮已承诺开战**时才允许点它 ——
    这里由 ``note_battle_entry_committed(True)`` 打开窗口，模拟真实战斗路线的移交段。
    """
    popup = load_screen(BATTLE_START_CONFIRM_FIXTURE)
    team = np.asarray(Image.open(EXPEDITION_FIXTURES / "team.png").convert("RGB"))[
        :1132, :1982
    ]
    screens = iter([popup, popup, team])
    clicks: list[tuple[int, int]] = []
    logs: list[str] = []
    clock = FakeClock()
    runtime = Runtime(
        lambda: next(screens),
        clicks.append,
        monotonic=clock.now,
        emit=logs.append,
    )
    runtime.set_capture_guard(
        Epic7GlobalPopupGuard(
            load_network_reconnect_templates(TEMPLATES),
            battle_start_confirm_templates=load_battle_start_confirm_templates(
                TEMPLATES
            ),
            sleep=clock.sleep,
            now=clock.now,
            poll_seconds=0.1,
        )
    )
    runtime.note_battle_entry_committed(True)

    received = runtime.capture()

    assert np.array_equal(received, team)
    assert len(clicks) == 1
    assert any("动作=dismiss-battle-start-confirm" in line for line in logs)


@pytest.mark.parametrize("backend", ["emulator", "pc"])
def test_global_guard_never_starts_a_battle_outside_the_committed_window(backend):
    """成就领取 / 只读巡检的首帧就是这层确认：两端守卫都必须一次都不点。

    「不再显示」那颗按钮点下去就是提交开战 —— 没发出过开战动作的路线撞上这张
    残留画面时，替用户白打一场比什么都不做更糟。
    """
    popup = load_screen(BATTLE_START_CONFIRM_FIXTURE)
    clicks: list[tuple[int, int]] = []
    logs: list[str] = []
    clock = FakeClock()
    runtime = Runtime(
        lambda: popup,
        clicks.append,
        monotonic=clock.now,
        emit=logs.append,
    )
    templates = resolve_template_dir(ROOT / "games" / "epic7" / "templates", backend)
    runtime.set_capture_guard(
        Epic7GlobalPopupGuard(
            load_network_reconnect_templates(TEMPLATES),
            battle_start_confirm_templates=load_battle_start_confirm_templates(
                templates / "global"
            ),
            sleep=clock.sleep,
            now=clock.now,
            poll_seconds=0.1,
        )
    )

    received = runtime.capture()

    assert np.array_equal(received, popup)
    assert clicks == []
    assert not any("battle-start-confirm" in line for line in logs)


def test_late_battle_start_confirm_is_not_submitted_again():
    """合法开战点过一次之后，战斗结束再出现的同一层确认不许再提交。

    窗口按「移交开始 → 监督返回」闭合：迟到的那一帧只说明画面还没换过去，
    再点一次就是在已经开打的局上补一次开战。
    """
    popup = load_screen(BATTLE_START_CONFIRM_FIXTURE)
    team = np.asarray(Image.open(EXPEDITION_FIXTURES / "team.png").convert("RGB"))[
        :1132, :1982
    ]
    clicks: list[tuple[int, int]] = []
    logs: list[str] = []
    clock = FakeClock()
    screens = iter([popup, popup, team, popup, popup, popup])
    runtime = Runtime(
        lambda: next(screens),
        clicks.append,
        monotonic=clock.now,
        emit=logs.append,
    )
    runtime.set_capture_guard(
        Epic7GlobalPopupGuard(
            load_network_reconnect_templates(TEMPLATES),
            battle_start_confirm_templates=load_battle_start_confirm_templates(
                TEMPLATES
            ),
            sleep=clock.sleep,
            now=clock.now,
            poll_seconds=0.1,
        )
    )

    runtime.note_battle_entry_committed(True)
    assert np.array_equal(runtime.capture(), team)
    assert len(clicks) == 1

    # 战斗打完（窗口关闭）之后，同一张确认帧又迟到地出现一次。
    runtime.note_battle_entry_committed(False)
    late = runtime.capture()

    assert np.array_equal(late, popup)
    assert len(clicks) == 1
    assert sum("动作=dismiss-battle-start-confirm" in line for line in logs) == 1


def test_the_battle_confirm_is_submitted_only_once_while_it_stays_visible():
    """确认框一直不动时只许提交一次：点第二次是拿同一个坐标再提交一遍开战。

    服务器回执慢、画面卡住的日子里，旧预算会连点 4 次「不再显示」——
    第一下已经开打了，后三下落点早已不是那颗按钮。
    """
    popup = load_screen(BATTLE_START_CONFIRM_FIXTURE)
    clicks: list[tuple[int, int]] = []
    logs: list[str] = []
    clock = FakeClock()
    runtime = Runtime(
        lambda: popup,
        clicks.append,
        monotonic=clock.now,
        emit=logs.append,
    )
    runtime.set_capture_guard(
        Epic7GlobalPopupGuard(
            load_network_reconnect_templates(TEMPLATES),
            battle_start_confirm_templates=load_battle_start_confirm_templates(
                TEMPLATES
            ),
            sleep=clock.sleep,
            now=clock.now,
            poll_seconds=0.1,
        )
    )
    runtime.note_battle_entry_committed(True)

    # 画面始终不变 ⇒ 有界熔断（不是无限补点）。
    with pytest.raises(RuntimeError):
        runtime.capture()

    assert sum("动作=dismiss-battle-start-confirm" in line for line in logs) == 1
    assert len(clicks) == 1


@pytest.mark.parametrize("backend", ["emulator", "pc"])
def test_next_battle_reopens_the_confirm_submission(backend):
    """上一局关、下一局开之间一帧都没抓到，也要允许点下一次确认。

    重置挂在开窗沿（Runtime.note_battle_entry_committed），不依赖守卫恰好采到
    「授权关闭」那一帧。否则第二局会被当成第一局已提交，一直等到超时。
    """
    popup = load_screen(BATTLE_START_CONFIRM_FIXTURE)
    team = np.asarray(Image.open(EXPEDITION_FIXTURES / "team.png").convert("RGB"))[
        :1132, :1982
    ]
    screens = iter([popup, popup, team, popup, popup, team])
    clicks: list[tuple[int, int]] = []
    logs: list[str] = []
    clock = FakeClock()
    runtime = Runtime(
        lambda: next(screens),
        clicks.append,
        monotonic=clock.now,
        emit=logs.append,
    )
    templates = resolve_template_dir(ROOT / "games" / "epic7" / "templates", backend)
    runtime.set_capture_guard(
        Epic7GlobalPopupGuard(
            load_network_reconnect_templates(TEMPLATES),
            battle_start_confirm_templates=load_battle_start_confirm_templates(
                templates / "global"
            ),
            sleep=clock.sleep,
            now=clock.now,
            poll_seconds=0.1,
        )
    )

    runtime.note_battle_entry_committed(True)
    assert np.array_equal(runtime.capture(), team)
    assert len(clicks) == 1

    # 关 → 开，中间没有任何抓帧。
    runtime.note_battle_entry_committed(False)
    runtime.note_battle_entry_committed(True)
    assert np.array_equal(runtime.capture(), team)

    assert len(clicks) == 2
    assert sum("动作=dismiss-battle-start-confirm" in line for line in logs) == 2


@pytest.mark.parametrize("backend", ["emulator", "pc"])
def test_battle_confirm_submission_survives_a_plain_frame(backend):
    """同一次开战授权里「确认框 → 普通帧 → 确认框」也只提交一次。

    提交记录按**本次开战操作**保存在守卫上，不是单次抓帧的局部变量；
    中间夹一帧普通画面，不等于这是一道新的确认。
    """
    popup = load_screen(BATTLE_START_CONFIRM_FIXTURE)
    team = np.asarray(Image.open(EXPEDITION_FIXTURES / "team.png").convert("RGB"))[
        :1132, :1982
    ]
    screens = iter([popup, popup, team, team, popup, popup, team])
    clicks: list[tuple[int, int]] = []
    logs: list[str] = []
    clock = FakeClock()
    runtime = Runtime(
        lambda: next(screens),
        clicks.append,
        monotonic=clock.now,
        emit=logs.append,
    )
    templates = resolve_template_dir(ROOT / "games" / "epic7" / "templates", backend)
    runtime.set_capture_guard(
        Epic7GlobalPopupGuard(
            load_network_reconnect_templates(TEMPLATES),
            battle_start_confirm_templates=load_battle_start_confirm_templates(
                templates / "global"
            ),
            sleep=clock.sleep,
            now=clock.now,
            poll_seconds=0.1,
        )
    )
    runtime.note_battle_entry_committed(True)

    assert np.array_equal(runtime.capture(), team)
    assert np.array_equal(runtime.capture(), team)
    assert np.array_equal(runtime.capture(), team)

    assert len(clicks) == 1
    assert sum("动作=dismiss-battle-start-confirm" in line for line in logs) == 1


class _HandoffWindowRunner(ModeRunnerBase):
    """最小 Runner：只跑 ``_commit_battle``，用来核对窗口的开合时机。"""

    _MODE_LABEL = "开战窗口测试"

    def __init__(self, runtime: Runtime, seen: list[bool]) -> None:
        super().__init__(machine=object(), runtime=runtime)
        self._seen = seen

    def _timeout_for(self, state) -> float:
        return 1e9

    def _run_committed_battle(self, *, cycle: int) -> None:
        self._seen.append(self.runtime.battle_entry_committed)


def test_the_battle_window_is_open_only_during_the_handoff():
    """默认只监督；只有显式声明本轮开战的移交才开窗，前后都为假。

    漏掉这一步的开窗口，守卫就退化成「谁撞上都点」；漏掉关窗口，打完一局后
    迟到的确认会被再提交一次。
    """
    seen: list[bool] = []
    runtime = Runtime(lambda: None, lambda point: None, emit=lambda _: None)
    runner = _HandoffWindowRunner(runtime, seen)

    assert runtime.battle_entry_committed is False
    runner._commit_battle(cycle=1)
    runner._commit_battle(cycle=1, authorize_battle_confirm=True)

    assert seen == [False, True]
    assert runtime.battle_entry_committed is False


_SHARED_NOTICE_CASES = (
    ("gift_claim", "gift_claim_pc_live_20261102.png", (962, 856)),
    ("side_story_notice", "side_story_notice_pc_live_20261101.png", (961, 886)),
    ("reward_notice", "reward_notice_pc_live_20261101.png", (962, 844)),
)


@pytest.mark.parametrize("backend", ["emulator", "pc"])
@pytest.mark.parametrize("key,filename,center", _SHARED_NOTICE_CASES)
def test_deleted_notice_overlay_uses_shared_close_and_exact_title(backend, key, filename, center):
    root = resolve_template_dir(TEMPLATES.parent, backend) / "global"
    templates = getattr(popups_module, f"load_{key}_templates")(root)
    assert templates is not None and templates.title is None
    frame = load_screen(filename)[:1132, :1982]
    recognize = getattr(popups_module, f"find_{key}_close")
    match = recognize(frame, templates)
    assert match is not None
    assert match.score >= 0.85
    assert abs(match.center[0] - center[0]) <= 6
    assert abs(match.center[1] - center[1]) <= 6
    # A shared close label is not sufficient to dismiss a different notice.
    for other, other_frame, _ in _SHARED_NOTICE_CASES:
        if other != key:
            assert recognize(load_screen(other_frame)[:1132, :1982], templates) is None
    without_title = frame.copy()
    without_title[240:370, 760:1300] = 0
    assert recognize(without_title, templates) is None


def test_original_gift_claim_distinguishes_other_shared_notice():
    from auto_game_unified.core import frame_geometry
    from auto_game_unified.core.matcher import matching_backend

    root = resolve_template_dir(TEMPLATES.parent, "pc") / "global"
    templates = popups_module.load_gift_claim_templates(root)
    assert templates is not None
    guard = Epic7GlobalPopupGuard(
        load_network_reconnect_templates(root), gift_claim_templates=templates,
    )
    screen = load_screen("gift_claim_pc_live_20261102.png")
    other = load_screen("reward_notice_pc_live_20261101.png")
    with matching_backend("pc"):
        render = frame_geometry.render_view(screen)
        old, name, *_ = guard._find_popup(screen)
        raw = popups_module.find_gift_claim_close(render, templates, content_render=render)
        assert name == "gift_claim" and old is not None and raw is not None
        assert raw.center == old.center
        assert raw.score == pytest.approx(old.score, abs=1e-5)
        assert guard.inspect_original(render) == popups_module.OriginalPopupEvidence("confirmed", "gift_claim")

        render_other = frame_geometry.render_view(other)
        assert guard.inspect_original(render_other).name != "gift_claim"
        assert guard._find_popup(other)[1] != "gift_claim"
        without_title = screen.copy()
        without_title[240:370, 760:1300] = 0
        assert guard.inspect_original(frame_geometry.render_view(without_title)).name != "gift_claim"


@pytest.mark.parametrize("key,filename", [
    ("side_story_notice", "side_story_notice_pc_live_20261101.png"),
    ("reward_notice", "reward_notice_pc_live_20261101.png"),
])
def test_original_shared_notice_preserves_screen_and_receipt_ownership(key, filename, monkeypatch):
    from auto_game_unified.core import frame_geometry
    from auto_game_unified.core.matcher import matching_backend
    from auto_game_unified.tools.frame_geometry_pair import _foreground_reader

    from auto_game_unified.games.epic7.modes import MODE_SPECS
    from auto_game_unified.tools.frame_geometry_check import _read_only_navigator

    guard = _foreground_reader("pc")
    recognize = getattr(popups_module, f"find_{key}_close")
    templates = getattr(guard, key + "_templates")
    screen = load_screen(filename)
    render = frame_geometry.render_view(screen)
    other_filename = next(archive for name, archive, _ in _SHARED_NOTICE_CASES
                          if name != key and name != "gift_claim")
    with matching_backend("pc"):
        old, name, *_ = guard._find_popup(screen)
        assert old is not None and name == key

        def no_legacy_canvas(*args, **kwargs):
            pytest.fail("shared notice inspection reconstructed the old canvas")

        monkeypatch.setattr(legacy_frame_archive, "embed_render_frame", no_legacy_canvas)
        raw = recognize(render, templates, content_render=render)
        assert raw is not None and raw.center == old.center
        assert raw.score == pytest.approx(old.score, abs=1e-5)
        assert guard.inspect_original(render) == popups_module.OriginalPopupEvidence("confirmed", key)
        other = frame_geometry.render_view(load_screen(other_filename))
        assert recognize(other, templates, content_render=other) is None
        # On the real expedition first hop, a blocked first frame exits before
        # rebuilding the canvas or considering a click on the second frame.
        navigator = _read_only_navigator("pc", battle_content_pilot=False)
        step = MODE_SPECS["expedition"].navigation_plan.steps[0]
        lobby_path = ROOT / "tests/fixtures/epic7_navigation/lobby_bright_illustration_live_20261215.png"
        lobby = frame_geometry.render_view(np.asarray(Image.open(lobby_path).convert("RGB")))
        assert navigator.observe_lobby_anchors_content(lobby) is not None
        assert make_lobby_battle_review(navigator, guard, step)(render, lobby) is None
        # A route that owns its reward receipt does not configure the global rule.
        setattr(guard, key + "_templates", None)
        assert guard.inspect_original(render).name != key


def test_shared_reward_notice_preserves_route_receipt_ownership():
    from auto_game_unified.games.epic7.modes import get_mode

    root = resolve_template_dir(TEMPLATES.parent, "pc") / "global"
    receipt = _hero_screen("reward_popup.png")
    templates = popups_module.load_reward_notice_templates(root)
    assert templates is not None
    assert popups_module.find_reward_notice_close(receipt, templates) is not None
    for route in ("hero_synthesis", "knights_donation", "moonlight_theater"):
        spec = get_mode(route)
        assert spec.reward_notice_guard is False
        guard = Epic7GlobalPopupGuard(
            load_network_reconnect_templates(root),
            reward_notice_templates=templates if spec.reward_notice_guard else None,
        )
        assert guard._find_popup(receipt)[0] is None


@pytest.mark.parametrize("key,filename,center", _SHARED_NOTICE_CASES)
def test_shared_notice_guard_emits_one_close_and_returns_next_frame(key, filename, center):
    root = resolve_template_dir(TEMPLATES.parent, "pc") / "global"
    templates = getattr(popups_module, f"load_{key}_templates")(root)
    popup = load_screen(filename)[:1132, :1982]
    normal = _arena_screen("list.png")
    clock = FakeClock()
    guard = Epic7GlobalPopupGuard(
        load_network_reconnect_templates(root),
        **{f"{key}_templates": templates},
        sleep=clock.sleep, now=clock.now,
    )
    clicks = []
    logs = []
    frames = iter([popup, popup, normal])
    runtime = Runtime(lambda: next(frames), clicks.append, monotonic=clock.now, emit=logs.append)
    runtime.set_capture_guard(guard)
    assert np.array_equal(runtime.capture(), normal)
    assert len(clicks) == 1
    assert abs(clicks[0][0] - center[0]) <= 6
    assert abs(clicks[0][1] - center[1]) <= 6


def test_weekly_rank_claim_is_not_resubmitted_after_a_blank_frame():
    """领取提交账本跨抓帧保留；短暂空白后同一弹窗重现时不得重复提交。"""
    popup = _arena_screen("weekly_rank_choice_selected_pc_live_20261203.png")
    blank = np.zeros_like(popup)
    clicks = []
    clock = FakeClock()
    frames = iter([popup, popup, blank, popup, popup, blank])
    runtime = Runtime(
        lambda: next(frames, blank), clicks.append, monotonic=clock.now, emit=lambda _: None
    )
    runtime.set_capture_guard(Epic7GlobalPopupGuard(
        load_network_reconnect_templates(TEMPLATES),
        weekly_rank_select_templates=load_weekly_rank_select_templates(NAVIGATION_TEMPLATES),
        sleep=clock.sleep, now=clock.now, poll_seconds=0.1,
        retry_interval_seconds=0.0, failure_seconds=0.45,
    ))

    runtime.capture()
    assert len(clicks) == 1, clicks

    # 第二次抓帧：弹窗重现也只能等回执，不再提交。
    runtime.capture()
    assert len(clicks) == 1, clicks


def test_weekly_rank_claim_waits_for_receipt_instead_of_clicking_again():
    """弹窗持续重现时按「回执未明」停止，而不是补点第二次。"""
    popup = _arena_screen("weekly_rank_choice_selected_pc_live_20261203.png")
    clicks = []
    clock = FakeClock()
    frames = iter([popup] * 12)
    runtime = Runtime(
        lambda: next(frames, popup), clicks.append, monotonic=clock.now, emit=lambda _: None
    )
    runtime.set_capture_guard(Epic7GlobalPopupGuard(
        load_network_reconnect_templates(TEMPLATES),
        weekly_rank_select_templates=load_weekly_rank_select_templates(NAVIGATION_TEMPLATES),
        sleep=clock.sleep, now=clock.now, poll_seconds=0.1,
        retry_interval_seconds=0.0, failure_seconds=0.45,
    ))

    with pytest.raises(popups_module.SharedNoticeCloseUnconfirmed, match="已提交一次"):
        runtime.capture()
    assert len(clicks) == 1, clicks


def test_popup_content_crops_preserve_recognition_and_reject_wrong_page(monkeypatch):
    from auto_game_unified.core import frame_geometry

    original = frame_geometry.crop_at_legacy_region
    boxes = []
    intimacy = load_intimacy_level_up_templates(TEMPLATES)
    friendship = load_friendship_points_templates(TEMPLATES)
    weekly = load_weekly_rank_select_templates(NAVIGATION_TEMPLATES)
    frames = (
        load_screen("intimacy_level_up_live_20260815.png"),
        load_screen("friendship_points_pc_20260830.png"),
        _arena_screen("weekly_rank_choice_selected_pc_live_20261203.png"),
        _arena_screen("result.png"),
    )

    def checked(frame, box):
        boxes.append(box)
        return original(frame, box)

    def legacy(frame, box):
        x, y, w, h = box
        return frame[y:y+h, x:x+w]

    def decide():
        return (
            find_intimacy_level_up_dismiss(frames[0], intimacy),
            find_friendship_points_popup_close(frames[1], friendship.title, friendship.close),
            find_weekly_rank_select_action(frames[2], weekly),
            find_weekly_rank_select_action(frames[3], weekly),
        )

    monkeypatch.setattr(frame_geometry, "crop_at_legacy_region", checked)
    actual = decide()
    assert boxes and actual[0] and actual[1]
    assert actual[2][1] == "claim-weekly-rank-select" and actual[3] is None
    monkeypatch.setattr(frame_geometry, "crop_at_legacy_region", legacy)
    assert actual == decide()


@pytest.mark.parametrize(("name", "load_screen", "filename", "prefix"), [
    ("battle_record", _global_screen, "battle_record_live_20261030.png", "_BATTLE_RECORD"),
    ("weekly_rank_start", _arena_screen, "weekly_rank_start_popup.png", "_WEEKLY_RANK_START"),
    ("knights_growth_rank", _global_screen, "knights_growth_rank_live_20261030.png", "_KNIGHTS_GROWTH"),
])
def test_original_dual_anchor_notice_does_not_authorize_close(name, load_screen, filename, prefix, monkeypatch):
    from auto_game_unified.core import frame_geometry

    def forbid(*_):
        pytest.fail("original notice evidence must not rebuild an old canvas")

    monkeypatch.setattr(legacy_frame_archive, "embed_render_frame", forbid)
    load = getattr(popups_module, f"load_{name}_templates")
    find = getattr(popups_module, f"find_{name}_close")
    templates = load(NAVIGATION_TEMPLATES)
    guard = Epic7GlobalPopupGuard(load_network_reconnect_templates(TEMPLATES), **{f"{name}_templates": templates})
    legacy = load_screen(filename)
    render = frame_geometry.render_view(legacy)
    expected = find(legacy, templates.title, templates.close)
    actual = find(render, templates.title, templates.close, content_render=render)
    assert expected is not None and actual is not None
    assert actual.center == expected.center
    assert actual.score == pytest.approx(expected.score)
    evidence = guard.inspect_original(render)
    assert (evidence.status, evidence.name) == ("confirmed", name)
    assert not hasattr(evidence, "action") and not hasattr(evidence, "center")

    for suffix in ("_TITLE_REGION", "_CLOSE_REGION"):
        x, y, width, height = getattr(popups_module, prefix + suffix)
        incomplete = legacy.copy()
        incomplete[y:y + height, x:x + width] = 0
        assert guard.inspect_original(frame_geometry.render_view(incomplete)).name != name


@pytest.mark.parametrize(("backend", "name"), [
    ("emulator", "weekly_rank_select_popup.png"),
    ("pc", "weekly_rank_choice_pc_live_20261203.png"),
    ("pc", "weekly_rank_choice_selected_pc_live_20261203.png"),
])
def test_original_weekly_rank_choice_only_reads_the_title(backend, name, monkeypatch):
    from auto_game_unified.core import frame_geometry
    from auto_game_unified.core.matcher import matching_backend

    def forbid(*_, **__):
        pytest.fail("original reward-title veto must not choose or claim a reward")

    monkeypatch.setattr(legacy_frame_archive, "embed_render_frame", forbid)
    templates = popups_module.load_weekly_rank_select_templates(NAVIGATION_TEMPLATES)
    guard = Epic7GlobalPopupGuard(
        load_network_reconnect_templates(TEMPLATES), weekly_rank_select_templates=templates,
    )
    with matching_backend(backend):
        legacy = _arena_screen(name)
        assert popups_module.find_weekly_rank_select_action(legacy, templates) is not None
        render = frame_geometry.render_view(legacy)
        monkeypatch.setattr(popups_module, "find_weekly_rank_select_action", forbid)
        assert guard.inspect_original(render) == popups_module.OriginalPopupEvidence(
            "unsafe", "weekly_rank_select", "reward-choice-unchecked",
        )
        cleared_title = legacy.copy()
        cleared_title[:370] = 0
        assert guard.inspect_original(frame_geometry.render_view(cleared_title)).name != "weekly_rank_select"


def test_original_pet_gift_badge_does_not_supply_a_click():
    from auto_game_unified.core import frame_geometry

    legacy = load_screen("pet_gift_live_20260928.png")
    render = frame_geometry.render_view(legacy)
    pet = popups_module.load_pet_gift_templates(TEMPLATES)
    guard = Epic7GlobalPopupGuard(load_network_reconnect_templates(TEMPLATES), pet_gift_templates=pet)
    old = popups_module.find_pet_gift_badge(legacy, pet.badge)
    raw = popups_module.find_pet_gift_badge(render, pet.badge, content_render=render)
    assert old is not None and raw is not None
    assert old.center == raw.center and old.score == pytest.approx(raw.score)
    result = guard.inspect_original(render)
    assert (result.status, result.name) == ("confirmed", "pet_gift")
    assert not hasattr(result, "center") and not hasattr(result, "action")


@pytest.mark.parametrize(
    ("fixture", "expected_popup", "option", "loader"),
    [
        ("date_change_pc_live_20261103.png", "date_change", "date_change_templates", "load_date_change_templates"),
        ("login_reward_pc_live_20261103.png", "login_reward", "login_reward_templates", "load_login_reward_templates"),
    ],
)
def test_production_shared_notice_content_roi_keeps_legacy_evidence(
    fixture, expected_popup, option, loader, monkeypatch,
):
    from auto_game_unified.core.recognition_trace import note_frame, recognition_scope
    from auto_game_unified.core.matcher import matching_backend

    screen = load_screen(fixture)
    templates = resolve_template_dir(TEMPLATES, "pc")
    setup = {option: getattr(popups_module, loader)(templates)}
    guard = Epic7GlobalPopupGuard(load_network_reconnect_templates(templates), **setup)
    used = []
    crop = popups_module.frame_geometry.crop_at_content_region

    def note_crop(frame, region):
        view, origin = crop(frame, region)
        assert frame is screen and np.shares_memory(view, frame)
        used.append(origin)
        return view, origin

    monkeypatch.setattr(popups_module.frame_geometry, "crop_at_content_region", note_crop)
    with matching_backend("pc"), recognition_scope() as actual_trace:
        note_frame(screen)
        actual = guard._find_popup(screen)
    assert actual[1] == expected_popup
    expected_regions = {
        "date_change": [(800, 320), (800, 720)],
        "login_reward": [(760, 190), (860, 1040)],
    }
    assert used[-2:] == expected_regions[expected_popup]

    def original_exact(self, region, literal, *, white_text=False, prefer_white_mask=False):
        return popups_module.find_exact_text(
            self.screen, region, literal, popups_module._REFERENCE_SIZE, white_text=white_text,
            prefer_white_mask=prefer_white_mask,
        )

    monkeypatch.setattr(popups_module._PopupRegionReader, "exact", original_exact)
    with matching_backend("pc"), recognition_scope() as legacy_trace:
        note_frame(screen)
        assert guard._find_popup(screen) == actual

    literal_events = [event for event in actual_trace.events if event["method"] == "ocr"]
    assert literal_events == [event for event in legacy_trace.events if event["method"] == "ocr"]
    assert any(event["result"] == "unique" and event["frame"] == 1 for event in literal_events)


def test_production_notice_does_not_crop_partial_or_scaled_frame(monkeypatch):
    monkeypatch.setattr(
        popups_module.frame_geometry, "crop_at_content_region",
        lambda *_: pytest.fail("partial or scaled frames must keep legacy OCR"),
    )
    calls = []
    monkeypatch.setattr(popups_module, "find_exact_text", lambda *args, **kw: calls.append((args, kw)))
    screen = load_screen("date_change_pc_live_20261103.png")
    clipped = (800, 20, 400, 120)
    interior = (800, 320, 400, 120)
    popups_module._PopupRegionReader(screen, None).exact(clipped, "变更日期")
    popups_module._PopupRegionReader(screen[::2, ::2], None).exact(interior, "变更日期")
    assert len(calls) == 2
    assert calls[0][0][1] == clipped
    assert calls[1][0][1] == interior


def test_production_content_date_notice_with_unreadable_close_still_blocks():
    from auto_game_unified.core.matcher import matching_backend

    screen = load_screen("date_change_pc_live_20261103.png").copy()
    x, y, w, h = popups_module._DATE_CHANGE_CLOSE_REGION
    screen[y:y + h, x:x + w] = 0
    templates = resolve_template_dir(TEMPLATES, "pc")
    guard = Epic7GlobalPopupGuard(
        load_network_reconnect_templates(templates),
        date_change_templates=popups_module.load_date_change_templates(templates),
    )
    with matching_backend("pc"), pytest.raises(popups_module.SharedNoticeCloseUnconfirmed, match="关闭标签"):
        guard._find_popup(screen, allow_unknown_popup=True)


@pytest.mark.parametrize(("backend", "name"), [
    ("emulator", "weekly_rank_select_popup.png"),
    ("pc", "weekly_rank_choice_pc_live_20261203.png"),
    ("pc", "weekly_rank_choice_selected_pc_live_20261203.png"),
])
def test_rank_choice_reads_original_pixels_with_unchanged_card_policy(backend, name, monkeypatch):
    from auto_game_unified.core import frame_geometry, matcher
    legacy = _arena_screen(name)
    assert legacy.shape[:2] == (1132, 1982)
    original = frame_geometry.render_view(legacy)
    templates = load_weekly_rank_select_templates(NAVIGATION_TEMPLATES)

    def forbid_full_canvas(_render):
        raise AssertionError("weekly rank choice should use complete local windows")

    monkeypatch.setattr(legacy_frame_archive, "embed_render_frame", forbid_full_canvas)
    with matcher.matching_backend(backend):
        for reward in ("diamond", "mystic"):
            expected = find_weekly_rank_select_action(legacy, templates, reward=reward)
            assert expected is not None
            assert find_weekly_rank_select_action(
                original, templates, reward=reward, content_render=original,
            ) == expected
        # An unreadable target reward card cannot silently fall back to the other one.
        if "selected" not in name:
            missing_card = legacy.copy()
            missing_card[535:735, 995:1170] = 0
            missing_original = frame_geometry.render_view(missing_card)
            assert find_weekly_rank_select_action(missing_card, templates, reward="mystic") is None
            assert find_weekly_rank_select_action(
                missing_original, templates, reward="mystic", content_render=missing_original,
            ) is None


def test_shop_guard_timing_counts_only_the_checks_actually_reached():
    from auto_game_unified.core.capture_timing import CaptureTiming

    root = resolve_template_dir(TEMPLATES.parent, "pc") / "global"
    guard = Epic7GlobalPopupGuard(
        load_network_reconnect_templates(root),
        date_change_templates=popups_module.load_date_change_templates(root),
        login_reward_templates=popups_module.load_login_reward_templates(root),
        weekly_rank_select_templates=load_weekly_rank_select_templates(NAVIGATION_TEMPLATES),
    )
    costs = CaptureTiming()
    with costs.collect():
        assert guard._find_popup(load_screen("date_change_pc_live_20261103.png")[:1132, :1982])[1] == "date_change"
        assert costs.calls == {"date_change": 1}
        assert guard._find_popup(_arena_screen("list.png"))[0] is None
    assert costs.calls == {"date_change": 2, "login_reward": 1, "weekly_rank": 1}


def test_shop_light_guard_only_runs_always_possible_popups():
    root = resolve_template_dir(TEMPLATES.parent, "pc") / "global"
    guard = Epic7GlobalPopupGuard(
        load_network_reconnect_templates(root),
        date_change_templates=popups_module.load_date_change_templates(root),
        login_reward_templates=popups_module.load_login_reward_templates(root),
        weekly_rank_select_templates=load_weekly_rank_select_templates(NAVIGATION_TEMPLATES),
        friendship_templates=load_friendship_points_templates(TEMPLATES),
    )
    date_change = load_screen("date_change_pc_live_20261103.png")[:1132, :1982]
    friendship = np.asarray(
        Image.open(STORY_FIXTURES / "friendship_points_popup.png").convert("RGB")
    )[:1132, :1982]
    assert guard._find_popup(date_change, light=True)[1] == "date_change"
    assert guard._find_popup(date_change)[1] == "date_change"
    assert guard._find_popup(friendship, light=True)[0] is None
    assert guard._find_popup(friendship)[1] == "friendship_points"


def test_shop_guard_spends_full_check_once_and_keeps_light_frames_unchecked():
    from auto_game_unified.core.runtime import Runtime

    friendship = np.asarray(
        Image.open(STORY_FIXTURES / "friendship_points_popup.png").convert("RGB")
    )[:1132, :1982]
    normal = np.asarray(
        Image.open(ROOT / "tests" / "fixtures" / "epic7_story" / "stage.png").convert("RGB")
    )[:1132, :1982]
    clock = FakeClock()
    screens = iter([friendship, friendship, normal])
    clicks: list[tuple[int, int]] = []
    runtime = Runtime(
        lambda: next(screens), clicks.append, monotonic=clock.now, emit=lambda _m: None,
    )
    runtime.popup_guard_light = True
    runtime.popup_full_check_pending = False
    runtime.set_capture_guard(
        Epic7GlobalPopupGuard(
            load_network_reconnect_templates(TEMPLATES),
            friendship_templates=load_friendship_points_templates(TEMPLATES),
            sleep=clock.sleep, now=clock.now,
        )
    )
    assert np.array_equal(runtime.capture(), friendship)
    assert clicks == [] and runtime.popup_full_check_pending is False

    clock2 = FakeClock()
    screens2 = iter([friendship, friendship, normal])
    clicks2: list[tuple[int, int]] = []
    runtime2 = Runtime(
        lambda: next(screens2), clicks2.append, monotonic=clock2.now, emit=lambda _m: None,
    )
    runtime2.popup_guard_light = True
    runtime2.popup_full_check_pending = True
    runtime2.set_capture_guard(
        Epic7GlobalPopupGuard(
            load_network_reconnect_templates(TEMPLATES),
            friendship_templates=load_friendship_points_templates(TEMPLATES),
            sleep=clock2.sleep, now=clock2.now,
        )
    )
    assert np.array_equal(runtime2.capture(), normal)
    assert clicks2 and runtime2.popup_full_check_pending is False


def test_shared_notice_white_mask_is_shop_opt_in_only(monkeypatch):
    from auto_game_unified.core.matcher import Match

    flags = []
    def exact(_self, _region, literal, *, white_text=False, prefer_white_mask=False):
        flags.append((literal, prefer_white_mask))
        return Match((100, 100), 0.99)

    monkeypatch.setattr(popups_module._PopupRegionReader, "exact", exact)
    screen = np.zeros((1080, 1920, 3), dtype=np.uint8)
    date = popups_module.DateChangeTemplates(None, None, shared_only=True)
    reward = popups_module.LoginRewardTemplates(None, None, shared_only=True)
    for find, template in [(popups_module.find_date_change_close, date),
                           (popups_module.find_login_reward_close, reward)]:
        flags.clear()
        assert find(screen, template) is not None
        assert [flag for _, flag in flags] == [False, False]
        flags.clear()
        assert find(screen, template, prefer_white_mask=True) is not None
        assert [flag for _, flag in flags] == [True, False]
