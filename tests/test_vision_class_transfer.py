"""Retrospective representative controls, using the original shared assets."""
import dataclasses
from pathlib import Path

import numpy as np
import pytest

from auto_game_unified.core import frame_geometry, matcher
from auto_game_unified.core.battle_supervisor import AutoBattleState
from auto_game_unified.core.visual_evidence import EvidenceTruth, VisualKind
from auto_game_unified.core.vision_session import read_profile_atom
from auto_game_unified.games.epic7.evidence.arena import build_arena_evidence
from auto_game_unified.games.epic7.evidence.penguin_purchase import build_penguin_purchase_evidence
from auto_game_unified.games.epic7.evidence.pet_adoption import build_pet_adoption_evidence
from auto_game_unified.games.epic7.evidence.diagnostics import inspect_profile
from auto_game_unified.games.epic7.expedition import ExpeditionStateMachine
from auto_game_unified.games.epic7.story import StoryStateMachine, build_story_templates
from auto_game_unified.games.epic7.template_paths import resolve_template_dir
from auto_game_unified.tests import legacy_frame_archive
from auto_game_unified.tests.fixture_images import read_rgb_fixture


ROOT = Path(__file__).resolve().parents[1]
TEMPLATES = ROOT / "games/epic7/templates"
FIXTURES = ROOT / "tests/fixtures"


@pytest.mark.parametrize("backend", ["emulator", "pc"])
@pytest.mark.parametrize("route", ["story", "expedition"])
def test_white_glyph_transfers_across_battle_backgrounds(route, backend):
    root = resolve_template_dir(TEMPLATES, backend)
    machine = (StoryStateMachine(build_story_templates(root / route)) if route == "story"
               else ExpeditionStateMachine(root / route))
    profile = machine.templates.evidence
    # The still arrow shape can be visible even when the battle layout is AUTO.
    examples = (
        ("epic7_expedition/battle.png", True),
        ("epic7_tower/battle_manual_auto_icon_dead_zone.png", True),
        ("epic7_story/battle_auto_on_live_20260809.png", False),
        ("epic7_tower_pc/battle_clear_pc_20261104.png", False),
    )
    def fixture_frame(filename: str) -> np.ndarray:
        frame = read_rgb_fixture(FIXTURES / filename)
        if route == "expedition":
            return frame if frame.shape[:2] == frame_geometry.RENDER_SIZE[::-1] else frame_geometry.render_view(frame)
        return legacy_frame_archive.embed_render_frame(frame) if frame.shape[:2] == frame_geometry.RENDER_SIZE[::-1] else frame

    with matcher.matching_backend(backend):
        for filename, expected in examples:
            frame = fixture_frame(filename)
            found = machine._locate(frame, "auto_off")
            assert (found is not None) == expected, filename
            diagnostic = inspect_profile(
                frame, profile, profile.template_root, content_pixels=(route == "expedition"),
            ).atoms["auto_off"]
            assert diagnostic.observed == expected, filename
            if expected:
                assert diagnostic.center == found.center
                assert diagnostic.score == pytest.approx(found.score)
        automatic = machine.observe_battle(fixture_frame(examples[0][0]), None)
        assert automatic.auto_state is AutoBattleState.AUTO
        assert automatic.auto_point is None
    assert profile.atom("auto_off").visual_kind is VisualKind.WHITE_GLYPH


@pytest.mark.parametrize(
    ("kind", "route", "key", "present", "absent"),
    [
        (VisualKind.TEXT, "pet_adoption", "adopt_result_title",
         "epic7_pet_adoption/adopt_result.png", "epic7_pet_adoption/adopt_popup_free.png"),
        (VisualKind.ICON, "arena", "rank_promotion_arrow",
         "epic7_arena/rank_promotion_pc_live_20261103.png", "epic7_arena/free_refresh_confirm_pc_live_20261107.png"),
        (VisualKind.NUMERIC, "penguin_purchase", "quantity_50_50",
         "epic7_penguin_purchase/quantity_max.png", "epic7_penguin_purchase/quantity_initial.png"),
        (VisualKind.STATE, "pet_adoption", "free_adopt_text",
         "epic7_pet_adoption/adopt_popup_free.png", "epic7_pet_adoption/adopt_popup_paid.png"),
    ],
    ids=["text-result-title", "icon-promotion-arrow-pc", "numeric-full-batch", "state-free-adoption"],
)
def test_declared_class_on_labelled_real_pair(kind, route, key, present, absent):
    # These pre-existing labels come from the route regressions for promotion,
    # adoption and quantity. Exercise the frozen reader, with no threshold fit.
    builders = {"arena": build_arena_evidence, "penguin_purchase": build_penguin_purchase_evidence,
                "pet_adoption": build_pet_adoption_evidence}
    profile = builders[route](TEMPLATES if route == "arena" else TEMPLATES / route)
    atom = profile.atom(key)
    assert atom.visual_kind is kind
    template = matcher.load_template(str(profile.template_root / atom.template_path))
    for filename, expected in ((present, EvidenceTruth.PRESENT), (absent, EvidenceTruth.ABSENT)):
        frame = read_rgb_fixture(FIXTURES / filename)
        assert read_profile_atom(frame, atom, template).truth is expected, filename


# ── 推广试验：一条没参与拟合的路线，PC 侧必须零新增 ────────────────────────────
#
# 选装备制作的理由：文字阈值来自竞技场/企鹅/圣域，文字迁移检验用成就，尺度标定
# 用主线战斗帧，白色字形用主线/远征 —— 装备制作一次都没进过拟合，也没贡献过一个
# 阈值、一个尺度或一个类别样本。它的业务结果由
# ``test_shared_pc_business_replay.py::test_craft_equipment_default_ten_item_receipt_and_closeout``
# 在两端各跑一遍整链；这里只管「PC 拿到的素材和模拟器是不是同一套」。

HELD_OUT_MODULE = "craft_equipment"


def test_a_held_out_route_declares_no_platform_parameter_or_branch():
    """静态：这条路线里不许出现平台开关（有开关就等于有 PC 专用路径）。"""
    source = (ROOT / "games/epic7" / f"{HELD_OUT_MODULE}.py").read_text(encoding="utf-8")
    for token in ("is_pc", "shared_only", "templates.pc"):
        assert token not in source, f"{HELD_OUT_MODULE}.py 里出现了平台开关：{token}"


def test_a_held_out_route_gets_the_same_assets_on_both_backends():
    """动态：两个后端装配出来的模板与证据画像必须逐个相等。

    比「读了哪些文件」更硬：只要 PC 侧多读一张覆盖图、少读一张共享图，或者换了
    阈值、区域，这里就会先红。
    """
    from auto_game_unified.games.epic7.craft_equipment import build_craft_equipment_templates

    bundles = {
        backend: build_craft_equipment_templates(resolve_template_dir(TEMPLATES, backend))
        for backend in ("emulator", "pc")
    }
    emulator, pc = bundles["emulator"], bundles["pc"]

    for field in dataclasses.fields(emulator):
        if field.name == "evidence":
            continue
        expected = getattr(emulator, field.name)
        actual = getattr(pc, field.name)
        if field.name == "hunt_icons":
            # Each entry is a tab identifier plus its own image array.
            assert len(actual) == len(expected), field.name
            for (expected_key, expected_icon), (actual_key, actual_icon) in zip(expected, actual, strict=True):
                assert actual_key == expected_key, field.name
                assert np.array_equal(expected_icon, actual_icon), f"{field.name}:{expected_key}"
        else:
            assert np.array_equal(expected, actual), field.name

    def atoms(bundle):
        return {
            key: (atom.template_path, atom.region, atom.threshold)
            for key, atom in bundle.evidence.atoms.items()
        }

    assert atoms(pc) == atoms(emulator)
