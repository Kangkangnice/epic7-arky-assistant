# -*- coding: utf-8 -*-
"""企鹅购买：页面判据、动作顺序与购买安全护栏（2026-11-15 模拟器真机帧）。

## 这组测试守什么

1. 一轮 = 购入 50 只（不是 1 只），默认 10 轮 = 500 只；轮数可调。
2. 数量不是 50/50 先点「最多」补齐；第二轮起数量沿用 50/50，不再补点。
3. 每轮「购买」只发一次，完成弹窗「关闭」只点一次，点被吞掉也不重发扣费动作。
4. 报价与数量必须配对：1/50 认 102，50/50 认 5,100，任一不符即安全停止。
5. 同名不同义的对象不能串页：宠物商店的绿色「购买」、精灵之森里的「企鹅巢穴」行、
   成长祭坛里 170 / 850 / 4,250 的其它商品按钮。
6. 认不出的页面立即安全停止并留诊断，不猜坐标、不等超时。
"""

from pathlib import Path
from dataclasses import replace

import numpy as np
import pytest

from auto_game_unified.core.matcher import find_template
from auto_game_unified.core.visual_evidence import EvidenceState, EvidenceTruth
from auto_game_unified.games.epic7.evidence.diagnostics import inspect_profile
from auto_game_unified.core.runtime import Runtime
from auto_game_unified.games.epic7.evidence.common import validate_profile
from auto_game_unified.games.epic7.evidence.penguin_purchase import (
    build_penguin_purchase_evidence,
)
from auto_game_unified.games.epic7.penguin_purchase import (
    DEFAULT_CYCLES,
    PENGUINS_PER_CYCLE,
    Observation,
    PenguinPage,
    PenguinPurchaseRunner,
    PenguinPurchaseStateMachine,
    SANCTUARY_HOME_PAGE,
    build_penguin_purchase_templates,
    detect_resume_point,
)
from auto_game_unified.games.epic7.unknown_screen import UnrecognizedScreen
from auto_game_unified.core.matcher import matching_backend
from auto_game_unified.games.epic7.shared_text import read_text_backed_atom
from auto_game_unified.tests.fixture_images import read_rgb_fixture
from auto_game_unified.tests.route_evidence import EvidenceScenario, MeasuredScene, ReferenceROI

ROOT = Path(__file__).resolve().parents[1]
FIXTURES = ROOT / "tests" / "fixtures" / "epic7_penguin_purchase"
TEMPLATES = ROOT / "games" / "epic7" / "templates"


def load(name: str) -> np.ndarray:
    """Read the same RGB reference canvas through the shared fixture reader."""
    return read_rgb_fixture(FIXTURES / f"{name}.png")


@pytest.fixture(scope="module")
def templates():
    return build_penguin_purchase_templates(TEMPLATES)


def machine(templates, cycles: int = 1) -> PenguinPurchaseStateMachine:
    return PenguinPurchaseStateMachine(templates, cycles=cycles)


def drive(m, fixtures):
    """按主循环口径回放：每帧先试算（进度还原），再真正提交一次。"""
    actions = []
    for name in fixtures:
        frame = load(name)
        m.preview(frame)
        actions.append(m.next_action(frame))
    return actions


def names(actions):
    return [action.name if action is not None else None for action in actions]


@pytest.fixture(scope="module")
def measured_scenes(templates):
    """L2 consumes named real measurements; it does not repeat pixel inference."""
    m = machine(templates)
    with matching_backend("pc"):
        return {
            name: MeasuredScene.measure(
                name, "pc", load(name), templates.evidence.atoms, m._read_atom,
            )
            for name in ("sanctuary_home", "forest_with_altar", "altar_popup",
                         "quantity_initial", "quantity_max", "complete_popup")
        }


def scenario(m, scenes):
    return EvidenceScenario(m, scenes, backend="pc")


def assert_action_contract(action):
    if action is not None:
        assert action.source_page
        assert action.target_pages or action.in_page_evidence
        assert 0 <= action.point[0] < 1982 and 0 <= action.point[1] < 1132


# ── 判据文件与页面识别 ──────────────────────────────────────────────────────


def test_every_required_template_is_a_real_file(templates):
    folder = TEMPLATES / "penguin_purchase"
    errors = validate_profile(build_penguin_purchase_evidence(folder), folder)
    assert errors == []
    for key in build_penguin_purchase_evidence(folder).atoms:
        assert getattr(templates, key) is not None


@pytest.mark.parametrize(
    ("fixture", "expected"),
    [
        ("sanctuary_home", PenguinPage.HOME),
        ("forest_with_altar", PenguinPage.FOREST),
        ("forest_pc_live_20261204", PenguinPage.FOREST),
        ("forest_pc_live_20261205_a", PenguinPage.FOREST),
        ("forest_pc_live_20261205_b", PenguinPage.FOREST),
        ("altar_popup", PenguinPage.ALTAR),
        ("negative_other_prices", PenguinPage.ALTAR),
        ("quantity_initial", PenguinPage.QUANTITY),
        ("quantity_max", PenguinPage.QUANTITY),
        ("quantity_second_round", PenguinPage.QUANTITY),
        ("complete_popup", PenguinPage.COMPLETE),
    ],
)
def test_recognizes_its_own_pages(templates, fixture, expected):
    assert machine(templates).observe_page(load(fixture)) is expected


@pytest.mark.parametrize("fixture", ["lobby", "negative_pet_shop_purchase"])
def test_other_pages_are_not_mistaken_for_route_pages(templates, fixture):
    assert machine(templates).observe_page(load(fixture)) is None


def test_complete_popup_wins_over_the_altar_underneath(templates):
    """半透明遮罩下成长祭坛标题实测仍 0.86，完成弹窗必须排在前面。"""
    assert machine(templates).observe_page(load("complete_popup")) is PenguinPage.COMPLETE


def test_pc_live_forest_frame_still_opens_the_altar(templates):
    """PC 精灵之森整屏正例，须识别森林并给出合法动作。"""
    frame = load("forest_pc_live_20261204")
    m = machine(templates)
    assert m.observe_page(frame) is PenguinPage.FOREST
    assert m.next_action(frame).name == "open-altar"


@pytest.mark.parametrize(
    "fixture", ["forest_pc_live_20261205_a", "forest_pc_live_20261205_b"]
)
def test_both_pc_live_failure_frames_walk_home_forest_altar(templates, fixture):
    """两张 PC 森林渲染变体的独立标题低通参考分数 0.7966，低于 0.80；共享森林标题须支持 HOME → FOREST → open-altar，并且只发一次 open-altar。"""
    m = machine(templates, cycles=1)
    home = load("sanctuary_home")
    assert m.preview(home)[0].name == "open-forest"

    frame = load(fixture)
    assert m.observe_page(frame) is PenguinPage.FOREST
    action = m.next_action(frame)
    assert action is not None
    assert action.name == "open-altar"
    # 页面结论由「标题 + 成长祭坛按钮 + 弹窗排除」共同给出，单看标题分数不算数。
    assert action.source_page == PenguinPage.FOREST.value
    assert action.target_pages == (PenguinPage.ALTAR.value,)
    assert m._read_atom(frame, "altar_button").truth is EvidenceTruth.PRESENT


def test_penguin_reuses_the_sanctuary_forest_title_evidence(templates):
    """两条路线必须共用同一份森林标题证据：素材、ROI、阈值、读法都一致。"""
    from auto_game_unified.games.epic7.evidence.sanctuary import (
        SANCTUARY_FOREST_TITLE,
        build_sanctuary_evidence,
    )
    from auto_game_unified.games.epic7.sanctuary import build_sanctuary_templates

    penguin_atom = templates.evidence.atom("forest_title")
    sanctuary_atom = build_sanctuary_evidence(TEMPLATES / "sanctuary").atom(
        "forest_title"
    )
    assert sanctuary_atom is SANCTUARY_FOREST_TITLE
    assert penguin_atom.region == sanctuary_atom.region
    assert penguin_atom.threshold == sanctuary_atom.threshold
    assert penguin_atom.reference_size == sanctuary_atom.reference_size
    assert penguin_atom.visual_kind is sanctuary_atom.visual_kind
    assert penguin_atom.text_fallback is sanctuary_atom.text_fallback
    # 比对的关键是「解析到同一张图」：企鹅侧用的是 ../sanctuary/forest_title.png。
    penguin_path = (
        TEMPLATES / "penguin_purchase" / penguin_atom.template_path
    ).resolve()
    assert penguin_path == (TEMPLATES / "sanctuary" / "forest_title.png").resolve()
    assert np.array_equal(
        templates.forest_title,
        build_sanctuary_templates(TEMPLATES / "sanctuary").forest_title,
    )


def test_other_prices_are_not_a_buy_target(templates):
    """后三列 170 / 850 / 4,250 的绿色按钮不能变成点击落点。"""
    match = find_template(
        load("negative_other_prices"),
        templates.nest_buy_button,
        0.80,
        region=(100, 790, 1800, 130),
    )
    assert match is not None
    assert match.center[0] < 500, "购买落点必须落在第一列企鹅蛋"


# ── 数量与报价 ──────────────────────────────────────────────────────────────


def test_quantity_and_price_are_judged_as_a_pair(templates):
    m = machine(templates)
    assert m.observation(load("quantity_initial")) == Observation(
        PenguinPage.QUANTITY,
        quantity_is_max=False,
        max_button_visible=True,
        price_is_expected=True,
    )
    assert m.observation(load("quantity_max")) == Observation(
        PenguinPage.QUANTITY,
        quantity_is_max=True,
        max_button_visible=True,
        price_is_expected=True,
    )
    assert m.observation(load("quantity_second_round")) == Observation(
        PenguinPage.QUANTITY,
        quantity_is_max=True,
        max_button_visible=True,
        price_is_expected=True,
    )


# ── 整轮动作顺序 ────────────────────────────────────────────────────────────


ONE_ROUND = [
    "sanctuary_home",
    "forest_with_altar",
    "altar_popup",
    "quantity_initial",
    "quantity_max",
    "complete_popup",
    "altar_popup",
]


def test_one_round_buys_fifty_penguins(templates):
    m = machine(templates, cycles=1)
    actions = drive(m, ONE_ROUND)
    for action in actions:
        assert_action_contract(action)
    assert names(actions) == [
        "open-forest",
        "open-altar",
        "open-quantity",
        "set-max",
        "buy",
        "close-complete",
        None,
    ]
    assert m.completed_cycles == 1
    assert m.total_penguins == PENGUINS_PER_CYCLE == 50


def test_second_round_skips_max_and_buys_another_fifty(templates):
    m = machine(templates, cycles=2)
    second_round = ["quantity_max", "complete_popup", "altar_popup"]
    actions = drive(m, ONE_ROUND + second_round)
    for action in actions:
        assert_action_contract(action)
    assert names(actions) == [
        "open-forest",
        "open-altar",
        "open-quantity",
        "set-max",
        "buy",
        "close-complete",
        "open-quantity",
        "buy",
        "close-complete",
        None,
    ]
    assert m.completed_cycles == 2
    assert m.total_penguins == 100


def test_default_is_ten_rounds_of_fifty_each():
    assert DEFAULT_CYCLES == 10
    assert DEFAULT_CYCLES * PENGUINS_PER_CYCLE == 500


def test_buy_is_never_repeated_when_the_transition_is_not_seen(templates, measured_scenes, monkeypatch):
    m = machine(templates)
    replay = scenario(m, measured_scenes)
    assert names([replay.advance("quantity_max", monkeypatch) for _ in range(2)]) == ["buy", None]
    assert m.completed_cycles == 0


def test_close_is_never_repeated(templates, measured_scenes, monkeypatch):
    m = machine(templates)
    replay = scenario(m, measured_scenes)
    assert names([
        replay.advance(name, monkeypatch)
        for name in ("quantity_max", "complete_popup", "complete_popup")
    ]) == ["buy", "close-complete", None]
    assert m.completed_cycles == 0


def test_unknown_page_stops_bounded_without_any_click(templates):
    m = machine(templates)
    with pytest.raises(UnrecognizedScreen):
        m.next_action(load("lobby"))


def test_pet_shop_purchase_button_never_produces_an_action(templates):
    m = machine(templates)
    with pytest.raises(UnrecognizedScreen):
        m.next_action(load("negative_pet_shop_purchase"))


def test_every_action_declares_its_transition_contract(templates, measured_scenes, monkeypatch):
    m = machine(templates, cycles=2)
    replay = scenario(m, measured_scenes)
    for name in ONE_ROUND:
        assert_action_contract(replay.advance(name, monkeypatch))
    assert m.completed_cycles == 1


def test_runner_requires_the_transition_contract():
    assert PenguinPurchaseRunner._REQUIRE_TRANSITION_CONTRACT is True


# ── 开局接力 ────────────────────────────────────────────────────────────────


def test_resume_only_on_pages_that_cannot_spend_red_leaves(templates):
    m = machine(templates)
    point = detect_resume_point(m, load("sanctuary_home"))
    assert point is not None and point.entry == SANCTUARY_HOME_PAGE
    assert detect_resume_point(m, load("forest_with_altar")) is not None
    assert detect_resume_point(m, load("altar_popup")) is not None
    # 数量弹窗与完成弹窗都紧邻扣费，不接力；让人从大厅重新导航更安全。
    assert detect_resume_point(m, load("quantity_max")) is None
    assert detect_resume_point(m, load("complete_popup")) is None


# ── 轮数上限（2026-11-15 20 轮实跑事故）────────────────────────────────────


def test_runner_uses_the_requested_cycle_limit(templates):
    """界面填 20 轮时，状态机的上限必须跟着变。

    事故：状态机按默认 10 轮返回「收工」，主循环仍在等 20 轮，
    画面停在成长祭坛干等 45 秒后报状态超时。
    """
    m = machine(templates, cycles=DEFAULT_CYCLES)
    runtime = Runtime(
        lambda: load("altar_popup"),
        lambda *args: None,
        dry_run=True,
        emit=lambda line: None,
    )
    runner = PenguinPurchaseRunner(m, runtime)
    runner.run(max_cycles=20)
    assert m.cycles == 20


def test_machine_keeps_buying_past_the_default_ten_rounds(templates, measured_scenes, monkeypatch):
    """Long-horizon accounting is a business contract, not 33 image inferences."""
    m = machine(templates, cycles=20)
    replay = scenario(m, measured_scenes)

    def advance(name):
        action = replay.advance(name, monkeypatch)
        assert_action_contract(action)
        return action.name if action is not None else None

    assert advance("sanctuary_home") == "open-forest"
    assert advance("forest_with_altar") == "open-altar"
    for cycle in range(10):
        assert advance("altar_popup") == "open-quantity"
        assert m.completed_cycles == cycle
        assert advance("quantity_max") == "buy"
        assert m.completed_cycles == cycle
        assert advance("complete_popup") == "close-complete"
        assert m.completed_cycles == cycle
    assert advance("altar_popup") == "open-quantity"
    assert m.completed_cycles == 10
    assert m.total_penguins == 500


def test_unknown_forbidden_overlay_is_not_proven_absent(templates):
    frame = load("forest_with_altar")
    broken = replace(templates, altar_title=np.full_like(templates.altar_title, 255))
    m = machine(broken)
    assert m._read_atom(frame, "altar_title").truth is EvidenceTruth.UNKNOWN
    assert m.observe_page(frame) is None
    with pytest.raises(UnrecognizedScreen):
        m.next_action(frame)


def test_unmeasured_quantity_never_authorizes_max_or_purchase(templates):
    frame = load("quantity_initial")
    broken = replace(templates, quantity_50_50=np.full_like(templates.quantity_50_50, 255))
    m = machine(broken)
    assert m.observe_page(frame) is PenguinPage.QUANTITY
    assert m._read_atom(frame, "quantity_50_50").truth is EvidenceTruth.UNKNOWN
    with pytest.raises(UnrecognizedScreen):
        m.next_action(frame)
    assert not m._buy_issued
    assert m._max_attempts == 0
    assert m.completed_cycles == 0


def test_strict_native_diagnostics_agree_with_migrated_page_contract(templates):
    m = machine(templates)
    profile = templates.evidence
    assert profile.strict_native
    for fixture, page in (
        ("forest_with_altar", "penguin_purchase.forest"),
        ("altar_popup", "penguin_purchase.altar"),
        ("quantity_max", "penguin_purchase.quantity"),
    ):
        frame = load(fixture)
        inspection = inspect_profile(frame, profile, profile.template_root)
        assert inspection.pages[page] is EvidenceState.SAFE
        assert inspection.strict_pages[page] is EvidenceState.SAFE
        for key in profile.page(page).required:
            reading = m._read_atom(frame, key)
            assert reading.truth is EvidenceTruth.PRESENT
            assert inspection.candidate_details[key][0]["status"] == "PRESENT"
            assert inspection.atoms[key].center == reading.candidate.center

def test_unknown_completion_overlay_blocks_quantity_purchase(templates):
    m = machine(replace(templates, complete_title=np.full_like(templates.complete_title, 255)))
    frame = load("quantity_max")
    assert m.observe_page(frame) is None
    with pytest.raises(UnrecognizedScreen):
        m.next_action(frame)
    assert not m._buy_issued and m.completed_cycles == 0


@pytest.mark.parametrize("backend", ("emulator", "pc"))
@pytest.mark.parametrize("fixture", ("quantity_initial", "quantity_max", "complete_popup",
                                     "negative_pet_shop_purchase"))
def test_native_roi_preserves_atom_truth_and_coordinates(templates, backend, fixture):
    """L1 equivalence: real positive, negative and overlay pixels; no guessed scores."""
    frame = load(fixture)
    with matching_backend(backend):
        for key, atom in templates.evidence.atoms.items():
            template = getattr(templates, key)
            whole = read_text_backed_atom(frame, atom, template)
            roi = ReferenceROI.from_frame(frame, atom)
            local = roi.read(atom, template, read_text_backed_atom)
            assert local.truth is whole.truth, (fixture, backend, key)
            assert local.attempt.rejection == whole.attempt.rejection, (fixture, backend, key)
            assert local.attempt.mode == whole.attempt.mode
            assert local.attempt.scale == whole.attempt.scale
            assert local.attempt.threshold == whole.attempt.threshold
            for actual, expected in (
                (local.candidate, whole.candidate),
                (local.attempt.match, whole.attempt.match),
                (local.attempt.alternative, whole.attempt.alternative),
            ):
                if expected is None:
                    assert actual is None, (fixture, backend, key)
                else:
                    assert actual is not None, (fixture, backend, key)
                    assert actual.center == expected.center, (fixture, backend, key)
                    assert actual.scale == expected.scale
                    assert actual.score == pytest.approx(expected.score, abs=1e-6, rel=0)
