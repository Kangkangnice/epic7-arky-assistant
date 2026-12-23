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

from auto_game_unified.core.frame_geometry import render_view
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

ROOT = Path(__file__).resolve().parents[1]
FIXTURES = ROOT / "tests" / "fixtures" / "epic7_penguin_purchase"
TEMPLATES = ROOT / "games" / "epic7" / "templates"


def load(name: str) -> np.ndarray:
    """读一张整屏夹具；走 imdecode 绕开 conftest 的图像缓存。"""
    import cv2

    data = (FIXTURES / f"{name}.png").read_bytes()
    bgr = cv2.imdecode(np.frombuffer(data, np.uint8), cv2.IMREAD_COLOR)
    return cv2.cvtColor(bgr, cv2.COLOR_BGR2RGB)[:1132, :1982]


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
    """两条路线共用森林标题的素材、ROI 与阈值；企鹅侧按纯文字 OCR 判读。"""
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
    assert penguin_atom.ocr_literal == "精灵之森"
    assert penguin_atom.text_fallback is False
    assert sanctuary_atom.ocr_literal == ""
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


@pytest.mark.parametrize("content_pixels", [False, True])
def test_max_quantity_with_unit_price_does_not_send_purchase(templates, content_pixels):
    full = load("quantity_max").copy()
    initial = load("quantity_initial")
    # Keep the recorded 50/50 quantity but substitute the recorded unit price.
    x, y, w, h = templates.evidence.atom("full_price").region
    full[y:y+h, x:x+w] = initial[y:y+h, x:x+w]
    screen = render_view(full).copy() if content_pixels else full
    m = PenguinPurchaseStateMachine(templates, cycles=1, content_pixels=content_pixels)
    obs = m.observation(screen)
    assert obs.page is PenguinPage.QUANTITY
    assert obs.quantity_is_max and not obs.price_is_expected
    with pytest.raises(UnrecognizedScreen, match="报价与企鹅固定报价不符"):
        m.next_action(screen)
    assert not m._buy_issued and m.total_penguins == 0


def test_original_return_uses_only_the_altar_after_confirmed_receipt(templates):
    m = PenguinPurchaseStateMachine(templates, cycles=1, content_pixels=True)
    altar = render_view(load("altar_popup")).copy()
    assert m.original_closeout_page(altar) is None
    m.mark_issued("buy")
    m.mark_issued("close-complete")
    assert m.original_closeout_page(altar) is None
    m.commit("close-complete")
    assert m.original_closeout_page(altar) == PenguinPage.ALTAR.value
    for name in ("quantity_max", "complete_popup", "negative_pet_shop_purchase"):
        assert m.original_closeout_page(render_view(load(name)).copy()) is None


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


def test_buy_is_never_repeated_when_the_transition_is_not_seen(templates):
    m = machine(templates)
    assert names(drive(m, ["quantity_max", "quantity_max"])) == ["buy", None]


def test_close_is_never_repeated(templates):
    m = machine(templates)
    assert names(
        drive(m, ["quantity_max", "complete_popup", "complete_popup"])
    ) == ["buy", "close-complete", None]


def test_unknown_page_stops_bounded_without_any_click(templates):
    m = machine(templates)
    with pytest.raises(UnrecognizedScreen):
        m.next_action(load("lobby"))


def test_pet_shop_purchase_button_never_produces_an_action(templates):
    m = machine(templates)
    with pytest.raises(UnrecognizedScreen):
        m.next_action(load("negative_pet_shop_purchase"))


def test_every_action_declares_its_transition_contract(templates):
    m = machine(templates, cycles=2)
    for action in drive(m, ONE_ROUND):
        if action is None:
            continue
        assert action.source_page
        assert action.target_pages or action.in_page_evidence
        assert 0 <= action.point[0] < 1982 and 0 <= action.point[1] < 1132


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


def test_machine_keeps_buying_past_the_default_ten_rounds(templates):
    """上限设为 20 后，跑满 10 轮不应提前收工，第 11 轮仍要继续购入。"""
    m = machine(templates, cycles=20)
    frames = ["sanctuary_home", "forest_with_altar"]
    frames += ["altar_popup", "quantity_max", "complete_popup"] * 10
    frames += ["altar_popup"]
    actions = drive(m, frames)
    assert names(actions)[-1] == "open-quantity"
    assert m.completed_cycles == 10
    assert m.total_penguins == 500

def test_unknown_forbidden_overlay_is_not_proven_absent(templates, monkeypatch):
    """OCR 读不到禁止态弹窗时留 UNKNOWN，不许当成确认缺席而放行页面。"""
    from auto_game_unified.core.vision_session import Attempt, NativeAtomReading
    from auto_game_unified.games.epic7 import penguin_purchase as pp_module

    frame = load("forest_with_altar")
    def unavailable(screen, atom, *, content_pixels=False):
        return NativeAtomReading(
            EvidenceTruth.UNKNOWN,
            Attempt(mode="ocr", scale=2.0, match=None, rejection="ocr_unavailable"),
        )

    monkeypatch.setattr(pp_module, "read_literal_atom", unavailable)
    m = machine(templates)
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



def test_penguin_content_matching_preserves_all_evidence_on_archived_frames(templates):
    from dataclasses import replace

    from auto_game_unified.core.matcher import matching_backend

    profile = templates.evidence
    assert profile is not None and all(atom.prefer_content_view for atom in profile.atoms.values())
    legacy = replace(templates, evidence=replace(profile, atoms={
        k: replace(v, prefer_content_view=False) for k, v in profile.atoms.items()
    }))

    def decision(state_machine, frame):
        try:
            return state_machine.next_action(frame)
        except RuntimeError as err:
            return type(err).__name__, str(err)

    backends = set()
    for path in sorted(FIXTURES.glob("*.png")):
        frame = load(path.stem)
        if frame.shape != (1132, 1982, 3):
            continue
        backend = "pc" if "_pc_" in path.name else "emulator"
        backends.add(backend)
        with matching_backend(backend):
            before, after = machine(legacy), machine(templates)
            for key in profile.atoms:
                assert after._read_atom(frame, key) == before._read_atom(frame, key), (path.name, key)
            assert decision(after, frame) == decision(before, frame), path.name
    assert backends == {"pc", "emulator"}


@pytest.mark.parametrize("backend", ["emulator", "pc"])
@pytest.mark.parametrize("name, expected, page_key", [
    ("emulator_forest_0533_live_20261223", PenguinPage.FOREST, "penguin_purchase.forest"),
    ("emulator_altar_0533_live_20261223", PenguinPage.ALTAR, "penguin_purchase.altar"),
])
def test_0533_emulator_live_frames_are_read_by_ocr_on_both_backends(
    templates, name, expected, page_key, backend
):
    """0533 现场：文字模板原样失分，按限区 OCR 唯一读字两端一致认出，诊断同源。"""
    from auto_game_unified.core.matcher import matching_backend
    from auto_game_unified.games.epic7.template_paths import resolve_template_dir

    frame = load(name)
    assert frame.shape == (1080, 1920, 3)
    with matching_backend(backend):
        root = resolve_template_dir(TEMPLATES, backend)
        m = PenguinPurchaseStateMachine(
            build_penguin_purchase_templates(root), content_pixels=True
        )
        assert m.observe_page(frame) is expected
        inspection = inspect_profile(
            frame, m.templates.evidence, m.templates.evidence.template_root,
            content_pixels=True,
        )
        assert inspection.pages[page_key] is EvidenceState.SAFE


@pytest.mark.parametrize("mode", ["ambiguous", "exception"])
def test_ocr_ambiguity_or_failure_stays_unknown_and_blocks_the_page(
    templates, monkeypatch, mode
):
    """公共 OCR 歧义或异常返回 None 时，严格页面契约须留 UNKNOWN，不放行也不发输入。"""
    from auto_game_unified.games.epic7 import shared_text as st

    original = st._read_region
    # 成长祭坛标题 (260x110) 与企鹅巢穴标签 (260x90) 都是森林页的排除项。
    exclusion_shapes = {(110, 260), (90, 260)}

    def injected(pixels, shape, scale=2.0, **kwargs):
        if shape[:2] in exclusion_shapes:
            if mode == "exception":
                raise RuntimeError("injected OCR failure")
            lines = original(pixels, shape, scale=scale, **kwargs)
            return lines + lines[:1] if lines else lines
        return original(pixels, shape, scale=scale, **kwargs)

    monkeypatch.setattr(st, "_read_region", injected)
    m = machine(templates)
    frame = load("altar_popup")
    assert m._read_atom(frame, "altar_title").truth is EvidenceTruth.UNKNOWN
    assert m._read_atom(frame, "nest_tab_label").truth is EvidenceTruth.UNKNOWN
    assert m.observe_page(frame) is None
    with pytest.raises(UnrecognizedScreen):
        m.next_action(frame)


def test_0533_altar_template_anchor_click_point_matches_content_center(templates):
    """模板锚点返回的已是旧画布坐标，不得再叠加 52；最终落点等于原图按钮中心。"""
    from auto_game_unified.core import frame_geometry

    frame = load("emulator_altar_0533_live_20261223")
    m = PenguinPurchaseStateMachine(templates, content_pixels=True)
    action = m.next_action(frame)
    assert action.name == "open-quantity"
    raw = m._read_atom(frame, "nest_buy_button").candidate.center
    assert action.point == raw
    sent = frame_geometry.to_render_point(action.point)
    assert sent == (raw[0], raw[1] - frame_geometry.LEGACY_TOP)
    assert 100 <= sent[0] <= 500 and 738 <= sent[1] <= 868


def test_quantity_buy_button_click_point_matches_content_center(templates):
    from auto_game_unified.core import frame_geometry

    frame = frame_geometry.render_view(load("quantity_max"))
    m = PenguinPurchaseStateMachine(templates, content_pixels=True)
    action = m.next_action(frame)
    assert action.name == "buy"
    raw = m._read_atom(frame, "quantity_buy_text").candidate.center
    assert action.point == raw
    assert frame_geometry.to_render_point(action.point) == (
        raw[0], raw[1] - frame_geometry.LEGACY_TOP
    )


def test_0533_forest_frame_gives_an_exact_open_altar_point(templates):
    """OCR 原图中心 → 动作 legacy 坐标 → Runtime 输入落点 → 诊断坐标，精确一致。"""
    from auto_game_unified.core import frame_geometry
    from auto_game_unified.games.epic7 import shared_text as st

    frame = load("emulator_forest_0533_live_20261223")
    m = PenguinPurchaseStateMachine(templates, content_pixels=True)
    atom = m.templates.evidence.atom("altar_button")
    ocr = st.find_exact_content_text(
        frame, frame_geometry.ContentSearchRegion.from_legacy(atom.region), atom.ocr_literal
    )
    assert ocr is not None
    action = m.next_action(frame)
    assert action.name == "open-altar"
    assert action.point == (ocr.center[0], ocr.center[1] + frame_geometry.LEGACY_TOP)
    # main.py::click_landscape -> physical_point -> to_render_point(-52)
    assert frame_geometry.to_render_point(action.point) == ocr.center
    inspection = inspect_profile(
        frame, m.templates.evidence, m.templates.evidence.template_root, content_pixels=True
    )
    assert inspection.atoms["altar_button"].center == action.point
    assert frame_geometry.to_render_point(inspection.atoms["altar_button"].center) == ocr.center
