from importlib import import_module
from pathlib import Path

import numpy as np
from PIL import Image

from auto_game_unified.core.matcher import Match


ROOT = Path(__file__).resolve().parents[1]
FIXTURES = ROOT / "tests" / "fixtures" / "epic7_arena"
TEMPLATES = ROOT / "games" / "epic7" / "templates" / "global"


def fixture(name: str) -> np.ndarray:
    frame = np.asarray(Image.open(FIXTURES / f"{name}.png").convert("RGB"))
    assert frame.shape == (1080, 1920, 3)
    return frame


def detector_api():
    module = import_module("auto_game_unified.games.epic7.pre_battle")
    return (
        module.PreBattleMode,
        module.QuickBattleDetector,
        module.load_quick_battle_templates,
    )


def test_live_quick_page_requires_button_and_white_switch():
    mode, detector_type, load_templates = detector_api()
    detector = detector_type(load_templates(TEMPLATES))

    observation = detector.observe(
        fixture("quick_battle_selected_live_20260826"),
        normal_start=None,
    )

    assert observation.mode is mode.QUICK
    assert observation.switch_point is not None
    assert 1380 <= observation.switch_point[0] <= 1490
    assert 943 <= observation.switch_point[1] <= 1048
    # 快速战斗宽按钮的落点：实测 1.0000 @ (1257,993)；点击点取自模板中心，
    # 不在路线里另写坐标。
    assert observation.quick_point is not None
    assert 1200 <= observation.quick_point[0] <= 1320
    assert 948 <= observation.quick_point[1] <= 1038


def test_live_normal_page_uses_route_start_anchor():
    mode, detector_type, load_templates = detector_api()
    detector = detector_type(load_templates(TEMPLATES))

    observation = detector.observe(
        fixture("normal_battle_ready_live_20260826"),
        normal_start=Match((1258, 991), 1.0),
    )

    assert observation.mode is mode.NORMAL
    assert observation.normal_score == 1.0
    assert observation.switch_point is None


def test_switch_control_alone_identifies_the_quick_page():
    """2026-09-18 起判定不再要求按钮锚点单独成立。

    主线队伍准备页的宽「快速战斗」按钮对竞技场版模板只有 0.7341（门槛 0.88），
    而同一帧右侧切换控件 0.9883。按钮过不了阈也必须能判出快速战斗页——否则主线
    会照普通页去点开始按钮的位置，连点 4 次无进展后安全停止（2026-09-18 15:34 实跑）。
    """
    mode, detector_type, load_templates = detector_api()
    detector = detector_type(load_templates(TEMPLATES))
    screen = fixture("quick_battle_selected_live_20260826").copy()
    screen[943:1053, 1000:1380] = 0

    observation = detector.observe(screen, normal_start=None)

    assert observation.mode is mode.QUICK
    assert observation.quick_score == 0.0
    assert observation.quick_point is None
    assert observation.switch_point is not None
    assert 1380 <= observation.switch_point[0] <= 1490


def test_story_wide_quick_button_is_located_by_the_shared_text_fallback():
    """真实现场（PC 主线队伍准备页）：宽按钮原样 0.7341，低通兜底 0.9141。

    兜底只在 PC 生效，且只是把按钮认出来；QUICK 仍只由切换控件授权 ——
    同一帧抹掉切换控件后，按钮匹配不作数，必须判成 UNKNOWN。
    """
    mode, detector_type, load_templates = detector_api()
    detector = detector_type(load_templates(TEMPLATES))
    path = (
        ROOT
        / "tests"
        / "fixtures"
        / "epic7_story"
        / "team_quick_battle_live_20260918.png"
    )
    screen = np.asarray(Image.open(path).convert("RGB"))

    observation = detector.observe(screen, normal_start=None)

    assert observation.mode is mode.QUICK
    assert observation.quick_score >= 0.88
    assert observation.quick_point is not None
    assert 1600 <= observation.quick_point[0] <= 1780
    assert 948 <= observation.quick_point[1] <= 1038
    assert observation.switch_score > 0.95
    assert observation.switch_point is not None
    assert 1800 <= observation.switch_point[0] <= 1930
    assert 943 <= observation.switch_point[1] <= 1048

    without_switch = screen.copy()
    without_switch[943:1053, 1800:1935] = 0
    assert detector.observe(without_switch, normal_start=None).mode is mode.UNKNOWN


def test_quick_source_is_unknown_when_switch_anchor_is_removed():
    mode, detector_type, load_templates = detector_api()
    detector = detector_type(load_templates(TEMPLATES))
    screen = fixture("quick_battle_selected_live_20260826").copy()
    screen[943:1053, 1380:1490] = 0

    observation = detector.observe(screen, normal_start=None)

    assert observation.mode is mode.UNKNOWN
    assert observation.switch_point is None


def test_conflicting_quick_and_normal_evidence_is_unknown():
    mode, detector_type, load_templates = detector_api()
    detector = detector_type(load_templates(TEMPLATES))

    observation = detector.observe(
        fixture("quick_battle_selected_live_20260826"),
        normal_start=Match((1258, 991), 0.95),
    )

    assert observation.mode is mode.UNKNOWN
    assert observation.switch_point is None


def test_native_quick_match_coordinates_and_confidence_both_endpoints():
    from auto_game_unified.core.matcher import matching_backend
    import pytest

    mode, detector_type, load_templates = detector_api()
    wide = np.asarray(Image.open(
        FIXTURES.parent / "epic7_story" / "team_quick_battle_live_20260918.png"
    ).convert("RGB"))
    normal = fixture("normal_battle_ready_live_20260826")
    arena = fixture("quick_battle_selected_live_20260826")
    detector = detector_type(load_templates(TEMPLATES))
    for backend in ("pc", "emulator"):
        with matching_backend(backend):
            actual = detector.observe(arena, normal_start=None)
            assert actual.mode is mode.QUICK
            assert actual.switch_point == (1432, 993)
            assert actual.quick_point == (1257, 993)
            assert actual.switch_score == pytest.approx(1.0, abs=1e-6)
            assert actual.quick_score == pytest.approx(1.0, abs=1e-6)
            actual = detector.observe(wide, normal_start=None)
            assert actual.mode is mode.QUICK
            assert actual.switch_point == (1863, 992)
            assert actual.switch_score == pytest.approx(.9882564544677734, abs=1e-5)
            if backend == "pc":
                assert actual.quick_point == (1691, 990)
                assert actual.quick_score == pytest.approx(.9140977263450623, abs=1e-5)
            else:
                assert actual.quick_point is None and actual.quick_score == 0.0
            assert detector.observe(normal, normal_start=Match((1258, 991), 1.)).mode is mode.NORMAL
            assert detector.observe(arena, normal_start=Match((1258, 991), 1.)).mode is mode.UNKNOWN
            with pytest.raises(ValueError):
                detector.observe(arena[:-1], normal_start=None)


def test_native_route_switch_is_not_battle_start_and_agrees_with_supervisor():
    from auto_game_unified.core.matcher import matching_backend
    from auto_game_unified.games.epic7.arena import ArenaState, ArenaStateMachine, build_templates
    from auto_game_unified.games.epic7.expedition import ExpeditionState, ExpeditionStateMachine
    from auto_game_unified.games.epic7.repeat import RepeatState, RepeatStateMachine, build_repeat_templates
    from auto_game_unified.games.epic7.story import StoryState, StoryStateMachine, build_story_templates
    from auto_game_unified.games.epic7.template_paths import resolve_template_dir

    wide = np.asarray(Image.open(
        FIXTURES.parent / "epic7_story" / "team_quick_battle_live_20260918.png"
    ).convert("RGB"))
    arena = fixture("quick_battle_selected_live_20260826")
    for backend in ("pc", "emulator"):
        with matching_backend(backend):
            root = resolve_template_dir(TEMPLATES.parent, backend)
            cases = (
                (ArenaStateMachine(build_templates(root), initial_state=ArenaState.TEAM), arena, (1432, 993)),
                (StoryStateMachine(build_story_templates(root / "story"), initial_state=StoryState.TEAM, content_pixels=True), wide, (1863, 992)),
                (ExpeditionStateMachine(root / "expedition", initial_state=ExpeditionState.TEAM), wide, (1863, 992)),
                (RepeatStateMachine(build_repeat_templates(root / "repeat"), initial_state=RepeatState.TEAM), arena, (1432, 993)),
            )
            for machine, frame, point in cases:
                observed = machine.observe_battle(frame, None)
                assert observed.pre_battle_visible
                assert observed.allowed_action == ("switch-to-normal-battle", point)
                action = machine.next_action(frame)
                assert action.name.replace("_", "-") == "switch-to-normal-battle"
                assert action.point == point
                assert not action.starts_battle
