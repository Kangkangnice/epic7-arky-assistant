"""铁匠之路：页面识别与动作选择回归。

用双端实机帧驱动状态机，覆盖页面判定、主页六问顺序、未知画面不点击。
"""

from pathlib import Path

import cv2
import numpy as np
import pytest

from auto_game_unified.tools.legacy_frame_archive import embed_render_frame
from auto_game_unified.core.image_io import imread
from auto_game_unified.core.vision_numbers import parse_fraction
from auto_game_unified.games.epic7.blacksmith import (
    BlacksmithState,
    build_blacksmith_machine,
)
from auto_game_unified.games.epic7.unknown_screen import UnrecognizedScreen

FIXTURES = Path(__file__).parent / "fixtures" / "epic7_blacksmith"
TEMPLATES = Path(__file__).resolve().parents[1] / "games" / "epic7" / "templates" / "blacksmith"


def _screen(name: str) -> np.ndarray:
    image = imread(str(FIXTURES / name))
    assert image is not None, name
    # 运行期 window.capture 给的是 RGB，imread 给 BGR，这里对齐。
    return cv2.cvtColor(image, cv2.COLOR_BGR2RGB)


def test_reward_progress_without_gold():
    from auto_game_unified.games.epic7.blacksmith import _reward_ready

    screen = _screen("emu_02_after_reward_01.png")
    gray = cv2.cvtColor(screen, cv2.COLOR_RGB2GRAY)
    assert _reward_ready(cv2.cvtColor(gray, cv2.COLOR_GRAY2RGB))


@pytest.mark.parametrize("text, ready", [
    ("1/1", True), ("10/10", True), ("0/10", False), ("9/10", False),
    ("0/0", False), ("", False), ("1/?", False),
])
def test_reward_progress_requires_equal_positive_numbers(monkeypatch, text, ready):
    from auto_game_unified.games.epic7 import blacksmith

    monkeypatch.setattr(blacksmith, "read_fraction_in_content", lambda *_: parse_fraction(text))
    assert blacksmith._reward_ready(_screen("emu_02_rewards_done_01.png")) is ready


@pytest.fixture()
def machine():
    """已从活动主页启动的状态机。

    路线只允许从主页首次接手（其余页面一点就是不可逆动作），
    所以逐页判定要先喂一帧主页把启动闸门打开。
    """

    instance = build_blacksmith_machine(TEMPLATES)
    instance.next_action(_screen("emu_12_challenge_ready_01.png"))
    return instance


PAGE_CASES = (
    ("emu_01_home_02.png", BlacksmithState.HOME),
    ("emu_02_reward_01.png", BlacksmithState.HOME),
    ("emu_03_storage_01.png", BlacksmithState.STORAGE),
    ("emu_05_storage_list_01.png", BlacksmithState.STORAGE),
    ("emu_09_skill_panel_01.png", BlacksmithState.SKILL_PANEL),
    ("emu_11_skills_no_arrow_01.png", BlacksmithState.SKILL_PANEL),
    ("emu_13_challenge_confirm_01.png", BlacksmithState.CHALLENGE_PANEL),
    ("emu_14_challenge_battle_01.png", BlacksmithState.BATTLE),
    ("emu_16_challenge_win_01.png", BlacksmithState.CHALLENGE_WIN),
    ("emu_16_after_confirm_02.png", BlacksmithState.HOME),
)


def test_pc_live_home_uses_shared_text_fallback():
    from auto_game_unified.core.matcher import matching_backend
    from auto_game_unified.core.visual_evidence import EvidenceState
    from auto_game_unified.games.epic7.evidence.diagnostics import inspect_profile

    model = build_blacksmith_machine(TEMPLATES)
    screen = _screen("pc_home_full_20261213.png")
    with matching_backend("pc"):
        assert model.next_action(screen).name == "open_storage"
        result = inspect_profile(screen, model._evidence, TEMPLATES)
        assert result.pages["blacksmith.home"] is EvidenceState.SAFE
        assert result.atoms["home_title"].center == model._locate(screen, "home_title").center


def test_pc_skill_panel_over_visible_home(machine):
    from auto_game_unified.core.matcher import matching_backend

    with matching_backend("pc"):
        screen = _screen("pc_skill_panel_20261213.png")
        assert machine._locate(screen, "home_title") is not None
        action = machine.next_action(screen)
        assert machine.state is BlacksmithState.SKILL_PANEL
        assert action.name == "upgrade_skill"
        assert action.point == (220, 995)


def test_visual_profile_covers_every_shared_asset():
    from auto_game_unified.core.visual_evidence import VisualKind, validate_profile
    from auto_game_unified.tools.vision_baseline import _profile

    profile = _profile("blacksmith", TEMPLATES.parent)
    assert validate_profile(profile, TEMPLATES) == []
    assert {a.template_path for a in profile.atoms.values()} == {p.name for p in TEMPLATES.glob("*.png")}
    for key, atom in profile.atoms.items():
        if key == "challenge_win_portrait":
            assert atom.visual_kind == VisualKind.ICON
            assert not atom.text_fallback
            continue
        composite = key in {"challenge_bar", "battle_retry_button"}
        assert atom.visual_kind == (VisualKind.COMPOSITE if composite else VisualKind.TEXT)
        assert atom.text_fallback == (key != "battle_retry_button")


def test_challenge_confirmation_is_not_a_sell_button(machine):
    assert machine._locate(_screen("emu_13_challenge_confirm_01.png"), "storage_sell_all") is None


def test_no_fixed_click_when_target_missing(machine, monkeypatch):
    monkeypatch.setattr(machine, "_locate", lambda *_: None)
    with pytest.raises(UnrecognizedScreen):
        machine.next_action(_screen("emu_05_storage_list_01.png"))


@pytest.mark.parametrize("backend", ["emulator", "pc"])
@pytest.mark.parametrize("name,expected", PAGE_CASES)
def test_page_detection(machine, name, expected, backend):
    from auto_game_unified.core.matcher import matching_backend

    with matching_backend(backend):
        machine.next_action(_screen(name))
    assert machine.state is expected


ACTION_CASES = (
    # 主页六问顺序：领奖 > 出售 > 升技能 > 挑战 > 狂热 > 等待。
    ("emu_02_reward_01.png", "claim_reward"),
    ("emu_01_home_02.png", "open_storage"),
    ("emu_12_challenge_ready_01.png", "open_storage"),
    ("emu_02_after_reward_01.png", "claim_reward"),
    ("emu_02_rewards_done_01.png", "open_storage"),
    ("emu_16_after_confirm_02.png", "claim_reward"),
    ("emu_18_fever_consumed_01.png", "claim_reward"),
    ("emu_03_after_sell_01.png", "open_skill_panel"),
    # 子页面动作。
    ("emu_03_storage_01.png", "sell_all"),
    ("emu_09_skill_panel_01.png", "upgrade_skill"),
    ("emu_11_skills_no_arrow_01.png", "close_skill_panel"),
    ("emu_13_challenge_confirm_01.png", "start_challenge"),
    ("emu_16_challenge_win_01.png", "confirm_challenge_win"),
)


@pytest.mark.parametrize("name,action_name", ACTION_CASES)
def test_action_choice(machine, name, action_name):
    action = machine.next_action(_screen(name))
    assert action is not None, name
    assert action.name == action_name


def test_route_never_dismisses_a_smith_notice_itself(machine):
    with pytest.raises(UnrecognizedScreen):
        machine.next_action(_screen("emu_08_levelup_01.png"))


def test_battle_waits_without_click(machine):
    """挑战自动进行：挑战界面不产生任何点击。"""

    assert machine.next_action(_screen("emu_14_challenge_battle_01.png")) is None


def test_black_screen_is_unrecognized(machine):
    """未知画面必须抛未识别，不能产生点击。"""

    black = np.zeros((1132, 1982, 3), dtype=np.uint8)
    with pytest.raises(UnrecognizedScreen):
        machine.next_action(black)


def test_home_actions_declare_evidence(machine):
    """每个动作要么声明目标页，要么声明页内证据，不能两者皆空。"""

    for name, _ in ACTION_CASES:
        action = machine.next_action(_screen(name))
        assert action is not None
        assert action.target_pages or action.in_page_evidence, action.name
        assert action.source_page


def test_network_overlay_is_not_home(machine):
    with pytest.raises(UnrecognizedScreen):
        machine.next_action(_screen("emu_01_home_01.png"))


@pytest.mark.parametrize("text,expected", [
    ("39/40", False), ("40/40", True), ("40/100", True), ("117/125", True),
    ("30/30", True), ("39/30", False), ("4?/40", False), ("0/0", False),
])
def test_storage_threshold(text, expected):
    from auto_game_unified.games.epic7.blacksmith import _sale_due
    assert _sale_due(parse_fraction(text)) is expected


@pytest.mark.parametrize("raw,seconds", [
    ("", None), ("0", None), ("00", None), ("3", 10800), ("5", 18000),
])
def test_timer_options(raw, seconds):
    from auto_game_unified.games.epic7.modes import _blacksmith_runner_options
    assert _blacksmith_runner_options(TEMPLATES, False, {"hours": raw}).get("duration_seconds") == seconds


@pytest.mark.parametrize("raw", ["-1", "abc", "NaN", "inf", "1e309"])
def test_invalid_duration(raw):
    from auto_game_unified.games.epic7.modes import _parse_blacksmith_hours
    with pytest.raises(ValueError):
        _parse_blacksmith_hours(raw)


def test_pc_reward_two_precedes_full_storage(machine):
    from auto_game_unified.core.matcher import matching_backend

    screen = _screen("pc_home_full_20261213.png")
    screen[145:330, 1460:1890] = _screen("pc_reward_two_20261214.png")
    with matching_backend("pc"):
        assert machine.next_action(screen).name == "claim_reward"


def test_pc_challenge_win_confirms_reward(machine):
    from auto_game_unified.core.matcher import matching_backend

    with matching_backend("pc"):
        action = machine.next_action(_screen("pc_challenge_win_20261214.png"))
    assert action.name == "confirm_challenge_win"
    assert action.point == (960, 827)


def test_pc_storage_full_38_uses_current_frame_and_sell_button(machine):
    from auto_game_unified.core.matcher import matching_backend

    with matching_backend("pc"):
        action = machine.next_action(_screen("pc_storage_38_20261214.png"))
    assert action.name == "sell_all"
    assert "38/38" in action.reason
    assert action.point == (961, 982)


def test_storage_rechecks_amount_before_selling(machine):
    box = _screen("emu_03_storage_01.png")
    box[244:292, 851:1069] = 0
    with pytest.raises(UnrecognizedScreen):
        machine.next_action(box)


def test_failure_button_requires_title_and_result_position(monkeypatch):
    from auto_game_unified.games.epic7 import blacksmith
    rows = [([[10, 10], [130, 10], [130, 60], [10, 60]], "重新挑战", .99)]
    monkeypatch.setattr(blacksmith, "run_ocr", lambda *a, **kw: (rows, None))
    screen = _screen("emu_14_challenge_battle_01.png")
    assert blacksmith._retry_point(screen) is None
    rows.append((rows[0][0], "挑战失败", .99))
    assert blacksmith._retry_point(screen) is None


@pytest.mark.parametrize(("backend", "home", "page", "action"), [
    ("emulator", "emu_01_home_02.png", "emu_02_reward_01.png", "claim_reward"),
    ("emulator", "emu_01_home_02.png", "emu_17_fever_full_01.png", "open_storage"),
    ("pc", "pc_home_full_20261213.png", "pc_skill_panel_20261213.png", "upgrade_skill"),
    ("pc", "pc_home_full_20261213.png", "pc_storage_38_20261214.png", "sell_all"),
])
def test_blacksmith_original_sees_same_archived_confirms(backend, home, page, action):
    from auto_game_unified.core.frame_geometry import render_view
    from auto_game_unified.core.matcher import matching_backend

    with matching_backend(backend):
        old = build_blacksmith_machine(TEMPLATES)
        new = build_blacksmith_machine(TEMPLATES, content_pixels=True)
        saved_home, saved_page = _screen(home), _screen(page)
        from dataclasses import replace
        from auto_game_unified.core.frame_geometry import to_render_point

        for frame in (saved_home, saved_page):
            expected = old.next_action(frame)
            decision = new.next_action(render_view(frame))
            assert decision == (None if expected is None else replace(
                expected, point=to_render_point(expected.point), content_pixels=True,
            ))
        assert decision is not None and decision.name == action


def test_shared_templates_and_pc_canvas(tmp_path):
    import shutil

    shared = tmp_path / "blacksmith"
    shutil.copytree(TEMPLATES, shared, ignore=shutil.ignore_patterns("pc"))
    model = build_blacksmith_machine(shared)
    model.next_action(_screen("emu_01_home_02.png"))
    for filename, expected in ACTION_CASES:
        # 用模拟器游戏内容验证 PC 补边映射，不代表 PC 实机截图。
        content = _screen(filename)[52:, :1920]
        action = model.next_action(embed_render_frame(content))
        assert action.name == expected
        x, y = action.point
        assert 0 <= x < 1920 and 0 <= y - 52 < 1080


@pytest.mark.parametrize("skill_x", [220, 1584])
def test_skill_receipt_preserves_selected_card_pixels(skill_x):
    screen = _screen("pc_skills_1123.png")
    instance = build_blacksmith_machine(TEMPLATES)
    instance.skill_x = skill_x
    original = np.concatenate((
        screen[650:793, skill_x - 55:skill_x + 75].reshape(-1, 3),
        screen[972:1011, skill_x - 38:skill_x + 61].reshape(-1, 3),
    ))
    np.testing.assert_array_equal(instance._progress_region(screen, "upgrade_skill"), original)


def test_reward_receipt_preserves_task_number_pixels():
    screen = _screen("emu_02_after_reward_01.png")
    instance = build_blacksmith_machine(TEMPLATES)
    np.testing.assert_array_equal(
        instance._progress_region(screen, "claim_reward"), screen[165:194, 1580:1690],
    )


def test_fever_and_challenge_signals_are_independent_of_priority():
    from auto_game_unified.games.epic7.blacksmith import _challenge_ready, _fever_full
    assert _fever_full(_screen("emu_17_fever_full_01.png"))
    assert _fever_full(_screen("emu_02_reward_01.png"))
    assert not _fever_full(_screen("emu_18_fever_consumed_01.png"))
    assert _challenge_ready(_screen("emu_12_challenge_ready_01.png"))
    assert not _challenge_ready(_screen("emu_16_after_confirm_02.png"))


def test_content_template_pilot_matches_original_measurements_on_both_clients():
    from dataclasses import replace

    from auto_game_unified.core.matcher import load_template, matching_backend
    from auto_game_unified.core.vision_session import read_profile_atom
    from auto_game_unified.games.epic7.evidence.blacksmith import build_blacksmith_evidence

    profile = build_blacksmith_evidence(TEMPLATES)
    atoms = [atom for atom in profile.atoms.values() if atom.prefer_content_view]
    assert len(atoms) == 7 and profile.atom("home_title").prefer_content_view
    templates = {atom.key: load_template(str(TEMPLATES / atom.template_path)) for atom in atoms}
    covered = set()
    for path in sorted(FIXTURES.glob("*.png")):
        screen = _screen(path.name)
        if screen.shape != (1132, 1982, 3):
            continue
        backend = "pc" if path.name.startswith("pc_") else "emulator"
        covered.add(backend)
        with matching_backend(backend):
            for atom in atoms:
                template = templates[atom.key]
                original = read_profile_atom(screen, replace(atom, prefer_content_view=False), template)
                current = read_profile_atom(screen, atom, template)
                assert current == original, (path.name, atom.key)
    assert covered == {"pc", "emulator"}


def test_overseas_reuses_text_fallback_with_actual_pc_style_home_and_skill():
    from auto_game_unified.core import matcher, frame_geometry
    from auto_game_unified.core.vision_session import vision_execution

    home = frame_geometry.render_view(_screen("pc_home_full_20261213.png"))
    skill = frame_geometry.render_view(_screen("pc_skill_panel_20261213.png"))
    # PC archives are proxies for this rendering, not independent overseas proof.
    with vision_execution("emulator"):
        model = build_blacksmith_machine(TEMPLATES, content_pixels=True)
        assert model._detect_page(home) is None
        matcher.configure_overseas_text(True)
        assert model._detect_page(home) == "blacksmith.home"
        assert model._detect_page(skill) == "blacksmith.skill_panel"
