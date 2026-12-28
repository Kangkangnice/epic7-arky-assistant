# -*- coding: utf-8 -*-
"""公共入口 ``scan_repeated_by_literal`` 的正反回归（2026-12-08 上收公共层）。

为什么单独一份：这条入口在共享层，按 AGENTS.md §3「关键规则必须有文档、代码门槛及
正反回归」，它的判据不能只靠各路线的测试间接覆盖 —— 路线测试只证明「骑士团这么用
是对的」，证明不了「别人用错了会被拦住」。

判据本身的依据见 ``games/epic7/shared_text.py`` 里那段注释；各路线的 accept /
reject 文案与候选门槛的实测依据见各自的证据表。
"""

from __future__ import annotations

from pathlib import Path
import re

import cv2
from auto_game_unified.core.image_io import imread
import numpy as np
import pytest

from auto_game_unified.core.matcher import (
    InvalidVisualMeasurement,
    load_template,
    scan_repeated_templates,
)
from auto_game_unified.games.epic7 import shared_text
from auto_game_unified.games.epic7.evidence import pet_adoption as pet_evidence
from auto_game_unified.games.epic7.evidence import sanctuary as sanctuary_evidence
from auto_game_unified.games.epic7.shared_text import (
    RepeatedRowScan,
    read_row_label,
    scan_repeated_by_literal,
)

ROOT = Path(__file__).resolve().parents[1]
KNIGHTS_FIXTURES = ROOT / "tests" / "fixtures" / "epic7_knights_donation"
KNIGHTS_TEMPLATES = ROOT / "games" / "epic7" / "templates" / "knights_donation"
SANCTUARY_FIXTURES = ROOT / "tests" / "fixtures" / "epic7_sanctuary"
PET_FIXTURES = ROOT / "tests" / "fixtures" / "epic7_pet_adoption"
TEMPLATE_ROOT = ROOT / "games" / "epic7" / "templates"

SUPPORT_SIZE = (1920, 1080)
# 骑士团支援按钮的搜索区与行距（见 ``evidence/knights_donation.py``）。
SUPPORT_REGION = (1520, 298, 310, 700)
SUPPORT_MIN_GAP = 60
SUPPORT_PROBE = 0.55


def frame_of(directory: Path, name: str) -> np.ndarray:
    raw = imread(str(directory / f"{name}.png"), cv2.IMREAD_COLOR)
    assert raw is not None, f"缺夹具 {directory.name}/{name}.png"
    return cv2.cvtColor(raw, cv2.COLOR_BGR2RGB)


def knights_frame(name: str) -> np.ndarray:
    return frame_of(KNIGHTS_FIXTURES, name)


def support_template() -> np.ndarray:
    return load_template(str(KNIGHTS_TEMPLATES / "support_one_button.png"))


def passed_rows(image: np.ndarray) -> tuple:
    """调用方那套像素口径：按锚点阈值认出已经确认的行。"""
    scan = scan_repeated_templates(
        image, support_template(), 0.80, region=SUPPORT_REGION,
        reference_size=SUPPORT_SIZE, min_gap=SUPPORT_MIN_GAP,
    )
    assert scan.rejection is None
    return scan.matches


def scan_rows(image: np.ndarray, *, passed=(), accept="支援1个", reject_prefixes=(), **kwargs):
    return scan_repeated_by_literal(
        image, support_template(), region=SUPPORT_REGION, reference_size=SUPPORT_SIZE,
        passed=passed, probe_threshold=SUPPORT_PROBE, min_gap=SUPPORT_MIN_GAP,
        accept=accept, reject_prefixes=reject_prefixes, **kwargs,
    )


def fake_ocr(monkeypatch, reads):
    """把读字换成可控读数：``reads`` 按调用顺序逐个给，``None`` 表示「读不出」。"""
    queue = list(reads)
    calls: list[int] = []

    def _read(pixels, shape, scale=2.0):
        calls.append(len(calls))
        text = queue[min(len(calls) - 1, len(queue) - 1)]
        return () if text is None else ((text, 0.99, np.zeros(2)),)

    monkeypatch.setattr(shared_text, "_read_region", _read)
    return calls


# ---- ① 身份怎么定下来的：救回 / 拒绝 / 未确认 三条路各自成立 --------------------


def test_row_confirmed_by_its_text_is_rescued(monkeypatch):
    """像素没过阈（这里用 passed=() 模拟），但文字读出本行文案 ⇒ 救回并可用。"""
    fake_ocr(monkeypatch, ["支援1个"])

    rows = scan_rows(knights_frame("support_page_two_buttons"), passed=())

    assert len(rows.rescued) == 2
    assert len(rows.candidates) == 2
    assert rows.rejected == () and rows.unconfirmed == ()
    assert rows.rejection is None


def test_row_read_as_a_known_non_row_is_rejected_without_being_reported(monkeypatch):
    """读成明确非本行（「本人」）⇒ 业务上就该跳过，不进候选，也**不算未确认**。"""
    fake_ocr(monkeypatch, ["本人"])

    rows = scan_rows(
        knights_frame("support_page_two_buttons"), passed=(),
        reject_prefixes=("本人", "持有", "已满"),
    )

    assert rows.candidates == ()
    assert len(rows.rejected) == 2
    assert rows.unconfirmed == ()


def test_unreadable_row_is_unconfirmed_and_never_a_candidate(monkeypatch):
    """读不出字 ⇒ 既不救回也不当作没有，必须落进 ``unconfirmed`` 等调用方报出去。"""
    fake_ocr(monkeypatch, [None])

    rows = scan_rows(knights_frame("support_page_two_buttons"), passed=(), reject_prefixes=("本人",))

    assert rows.candidates == ()
    assert len(rows.unconfirmed) == 2
    assert rows.rejected == ()


def test_misread_text_is_unconfirmed_not_silently_dropped(monkeypatch):
    """误读（「支援1个」读成「支覆1个」）既不 accept 也不 reject ⇒ 必须报出去。

    这条是本机制最要紧的反例：把它当成「这行不是本行」静默跳过，就等于一次误读
    把真控件吞了 —— 正是要修的那个病。
    """
    fake_ocr(monkeypatch, ["支覆1个"])

    rows = scan_rows(
        knights_frame("support_page_two_buttons"), passed=(),
        reject_prefixes=("本人", "持有", "已满"),
    )

    assert rows.candidates == ()
    assert len(rows.unconfirmed) == 2


def test_accept_pattern_matches_a_varying_count(monkeypatch):
    """需求个数会变（实测有「支援2个」「支援4个」）：正则要接住，全等写法接不住。"""
    fake_ocr(monkeypatch, ["支援2个"])
    image = knights_frame("support_page_two_buttons")

    pattern_rows = scan_rows(image, passed=(), accept=re.compile(r"支援\d+个"))
    literal_rows = scan_rows(image, passed=(), accept="支援1个")

    assert len(pattern_rows.rescued) == 2
    assert literal_rows.candidates == () and len(literal_rows.unconfirmed) == 2


def test_pattern_must_match_the_whole_label(monkeypatch):
    """``fullmatch`` 而不是 ``search``：「支援」后面没有数字就不该算本行。"""
    fake_ocr(monkeypatch, ["支援"])

    rows = scan_rows(knights_frame("support_page_two_buttons"), passed=(), accept=re.compile(r"支援\d+个"))

    assert rows.candidates == () and len(rows.unconfirmed) == 2


# ---- ② 调用方已确认的行不被改写，也不被算两次 ----------------------------------


def test_passed_rows_are_untouched_and_never_duplicated():
    """``passed`` 的判定仍归调用方：原样进候选，且探针不会把同一行再报一次。"""
    image = knights_frame("support_page_two_buttons")
    passed = passed_rows(image)
    assert len(passed) == 2

    rows = scan_rows(image, passed=passed)

    assert list(rows.candidates) == list(passed)
    assert rows.rescued == () and rows.unconfirmed == ()


def test_real_ocr_reads_the_row_and_rescues_it():
    """不打桩：真实帧上低门槛候选确实读得出本行文案（骑士团实测依据）。"""
    rows = scan_rows(knights_frame("support_page_two_buttons"), passed=(), accept=re.compile(r"支援\d+个"))

    assert len(rows.rescued) == 2
    assert rows.unconfirmed == ()


# ---- ③ 结构性失败不能被当成「这一页没有这几行」 --------------------------------


def test_structural_failure_is_reported_not_an_empty_list():
    """画面比例对不上时必须给 ``rejection``，不能退化成空结果。"""
    rows = scan_rows(np.zeros((300, 400, 3), dtype=np.uint8), passed=())

    assert rows.rejection is not None
    assert rows.candidates == ()


# ---- ④ 读字缓存：同一行只花一次钱 --------------------------------------------


def test_label_cache_reads_each_row_only_once(monkeypatch):
    """同一行会被逐帧重判，读字很贵（首次约 1.3 秒）⇒ 按行 y 缓存。"""
    image = knights_frame("support_page_two_buttons")
    cache: dict[int, str] = {}
    calls = fake_ocr(monkeypatch, ["支援1个"])

    scan_rows(image, passed=(), label_cache=cache)
    first = len(calls)
    scan_rows(image, passed=(), label_cache=cache)

    assert first == 2, "首帧两行各读一次"
    assert len(calls) == first, "第二次必须全走缓存，不再读字"
    assert len(cache) == 2


def test_unreadable_row_is_cached_as_unreadable(monkeypatch):
    """读不出也要缓存（存空串），否则每帧都会为一个读不出的位置重花 1.3 秒。"""
    image = knights_frame("support_page_two_buttons")
    cache: dict[int, str] = {}
    calls = fake_ocr(monkeypatch, [None])

    scan_rows(image, passed=(), label_cache=cache)
    first = len(calls)
    scan_rows(image, passed=(), label_cache=cache)

    assert first == 2, "两行各读一次，都读不出"
    assert len(calls) == first, "第二次必须全走缓存"
    assert set(cache.values()) == {""}


def test_read_row_label_returns_none_when_the_box_leaves_the_frame():
    """越界裁切按「读不出」处理，不外抛、也不去读半张图。"""
    assert read_row_label(knights_frame("support_page_two_buttons"), (5, 5), (266, 70)) is None


def test_read_row_label_survives_an_ocr_failure(monkeypatch):
    """OCR 故障按「读不出」处理，不许影响判据本身。"""

    def boom(pixels, shape, scale=2.0):
        raise RuntimeError("OCR unavailable")

    monkeypatch.setattr(shared_text, "_read_region", boom)

    assert read_row_label(knights_frame("support_page_two_buttons"), (1681, 517), (266, 70)) is None


# ---- ⑤ 路线接线：认不全就停（fail-closed），不许静默漏行 ------------------------


def test_sanctuary_stops_when_a_claim_row_identity_is_unconfirmed(monkeypatch):
    """圣域旧口径把「认不出的行」当成「这页没得领」提前收工 ⇒ 现在必须停下留证。"""
    image = frame_of(SANCTUARY_FIXTURES, "forest_two_claimable_00")
    template = load_template(str(TEMPLATE_ROOT / "sanctuary" / "claim_text.png"))
    unconfirmed = scan_repeated_templates(
        image, template, 0.80, region=(1470, 366, 430, 400),
        reference_size=image.shape[1::-1], min_gap=60,
    ).matches
    monkeypatch.setattr(
        sanctuary_evidence, "scan_repeated_by_literal",
        lambda *args, **kwargs: RepeatedRowScan(unconfirmed=unconfirmed[:1]),
    )

    with pytest.raises(InvalidVisualMeasurement, match="身份未确认"):
        sanctuary_evidence.claimable_rows(image, template)


def test_pet_stops_when_a_cooldown_row_identity_is_unconfirmed(monkeypatch):
    """宠物冷却行少认一行，那一行会被当成「可买」而去点 ⇒ 认不全必须停。"""
    image = frame_of(PET_FIXTURES, "shop_bottom")
    template = load_template(str(TEMPLATE_ROOT / "pet_adoption" / "shop_cooldown.png"))
    unconfirmed = scan_repeated_templates(
        image, template, 0.80, region=(720, 148, 320, 920),
        reference_size=image.shape[1::-1], min_gap=120,
    ).matches
    monkeypatch.setattr(
        pet_evidence, "scan_repeated_by_literal",
        lambda *args, **kwargs: RepeatedRowScan(unconfirmed=unconfirmed[:1]),
    )

    with pytest.raises(InvalidVisualMeasurement, match="身份未确认"):
        pet_evidence.cooldown_rows(image, template)


# ---- ⑥ 候选门槛的定值依据：噪声帧既不能被救回，也不能被当成「认不全」 ------------


def test_sanctuary_probe_threshold_ignores_the_dimmed_popup_noise():
    """``CLAIM_CANDIDATE_PROBE = 0.70`` 的依据：``popup_penguin`` 里弹窗把底页压暗，
    同一位置仍有 0.550 的像样候选（读不出字）。门槛高于它，这条噪声才既不会
    被救回成可领行、也不会因为「身份未确认」把整条路线误停。"""
    image = frame_of(SANCTUARY_FIXTURES, "popup_penguin")
    template = load_template(str(TEMPLATE_ROOT / "sanctuary" / "claim_text.png"))

    assert sanctuary_evidence.claimable_rows(image, template) == []


def test_pet_probe_threshold_ignores_the_purchase_modal_noise():
    """``COOLDOWN_CANDIDATE_PROBE = 0.75`` 的依据：``purchase_modal``（购买确认弹窗，
    另一页）里同一形状有 0.681 的候选，读出的是「定要购买」。门槛高于它，弹窗淡入、
    页面判定还停在商店页时才不会把确认弹窗当成冷却行。"""
    image = frame_of(PET_FIXTURES, "purchase_modal")
    template = load_template(str(TEMPLATE_ROOT / "pet_adoption" / "shop_cooldown.png"))

    assert pet_evidence.cooldown_rows(image, template) == []


@pytest.mark.parametrize(
    ("route", "backend", "fixture"),
    (
        ("knights", "emulator", "support_page_two_buttons"),
        ("knights", "emulator", "support_page_short_material"),
        ("knights", "pc", "resource_support_pc_live_20261205_zero_holding"),
        ("knights", "pc", "resource_support_pc_live_20261102"),
        ("pet", "emulator", "shop_bottom_weekly_cooldown"),
        ("pet", "emulator", "shop_bottom_bright"),
        ("pet", "pc", "purchase_modal_toy_live_20261210"),
        ("sanctuary", "emulator", "forest_two_claimable_00"),
        ("sanctuary", "emulator", "forest_all_done"),
        ("sanctuary", "pc", "popup_penguin"),
    ),
)
def test_row_family_reads_content_without_changing_identity_or_trace(
    monkeypatch, route, backend, fixture,
):
    from auto_game_unified.core import frame_geometry, matcher
    from auto_game_unified.core.matcher import matching_backend
    from auto_game_unified.core.recognition_trace import note_frame, recognition_scope
    from auto_game_unified.games.epic7.knights_donation import KnightsDonationStateMachine
    from auto_game_unified.games.epic7.template_paths import resolve_template_dir
    from auto_game_unified.games.epic7.unknown_screen import UnrecognizedScreen

    if route == "knights":
        directory = KNIGHTS_FIXTURES if backend == "emulator" else KNIGHTS_FIXTURES.with_name(
            "epic7_knights_donation_pc"
        )
    else:
        directory = PET_FIXTURES if route == "pet" else SANCTUARY_FIXTURES
    screen = frame_of(directory, fixture)
    frame_geometry.require_render_frame(screen)
    original = matcher._template_search
    sampled = []

    def inspect_native_roi(value, template, region, reference_size, template_scale):
        # The strict repeated scanner takes the physical ROI in its actual
        # template-search primitive, before representation preprocessing.
        result = original(value, template, region, reference_size, template_scale)
        if value is screen and result is not None:
            patch, _prepared_template, x, y = result
            h, w = patch.shape[:2]
            assert reference_size in (None, frame_geometry.RENDER_SIZE)
            np.testing.assert_array_equal(patch, screen[y:y+h, x:x+w])
            assert np.shares_memory(patch, screen)
            if region is not None:
                assert (x, y) == region[:2]
            sampled.append((x, y, w, h))
        elif route == "pet" and result is not None:
            # Pet's repeated scanner receives the explicit physical ROI
            # view, not the whole frame. Prove the precise outer crop and
            # the actual local matcher crop rather than requiring object identity.
            outer_x, outer_y, outer_w, outer_h = pet_evidence.REGIONS["shop_cooldown"]
            assert reference_size == (outer_w, outer_h)
            assert value.shape == (outer_h, outer_w, 3)
            assert np.shares_memory(value, screen)
            np.testing.assert_array_equal(
                value, screen[outer_y:outer_y+outer_h, outer_x:outer_x+outer_w]
            )
            patch, _prepared_template, x, y = result
            h, w = patch.shape[:2]
            assert region is not None and (x, y) == region[:2]
            assert np.shares_memory(patch, value)
            np.testing.assert_array_equal(
                patch, screen[outer_y+y:outer_y+y+h, outer_x+x:outer_x+x+w]
            )
            sampled.append((outer_x+x, outer_y+y, w, h))
        return result

    def read():
        if route == "knights":
            subject = KnightsDonationStateMachine(
                resolve_template_dir(TEMPLATE_ROOT, backend) / "knights_donation"
            )
            candidates = subject._support_candidates(screen)
            return candidates, subject._support_unlabelled, subject._support_rescued
        if route == "pet":
            template = load_template(str(TEMPLATE_ROOT / "pet_adoption" / "shop_cooldown.png"))
            return pet_evidence.cooldown_rows(screen, template)
        template = load_template(str(TEMPLATE_ROOT / "sanctuary" / "claim_text.png"))
        return sanctuary_evidence.claimable_rows(screen, template)

    def observe():
        with matching_backend(backend), recognition_scope() as trace:
            note_frame(screen)
            try:
                result = read()
            except (InvalidVisualMeasurement, UnrecognizedScreen) as error:
                result = (type(error), str(error))
        scans = [event for event in trace.events if event["name"] == "repeated_scan"]
        return result, scans, trace.events

    monkeypatch.setattr(matcher, "_template_search", inspect_native_roi)
    actual = observe()
    assert len(actual[1]) >= 2
    assert sampled
    sample_order = tuple(sampled)
    sampled.clear()
    assert actual == observe()
    assert tuple(sampled) == sample_order
    assert all(event["frame"] == 1 for event in actual[1])
