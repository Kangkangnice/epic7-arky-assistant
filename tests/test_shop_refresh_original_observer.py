"""Full foreground-first secret shop observation on archived original pixels."""

from dataclasses import replace
from pathlib import Path

import pytest

from auto_game_unified.tools import legacy_frame_archive
from auto_game_unified.core import frame_geometry
from auto_game_unified.games.epic7.evidence.shop_refresh import (
    ShopItemKind, ShopPage, build_shop_refresh_observer,
)
from auto_game_unified.games.epic7.shop_refresh import (
    ShopPhase, ShopRefreshRunner, ShopRefreshStateMachine,
)
from auto_game_unified.games.epic7.template_paths import resolve_template_dir
from auto_game_unified.tests.fixture_images import read_rgb_fixture
from auto_game_unified.tests.test_shop_refresh_runner import _Clock, _fixture, _runtime


ROOT = Path(__file__).resolve().parents[1]


@pytest.mark.parametrize(
    ("backend", "name", "page"),
    [
        ("emulator", "shop_top_live", ShopPage.SHOP),
        ("emulator", "shop_bottom_live", ShopPage.SHOP),
        ("emulator", "covenant_row_live_20260831", ShopPage.SHOP),
        ("emulator", "covenant_purchase_confirm_live_20260831", ShopPage.PURCHASE_CONFIRM),
        ("emulator", "covenant_purchased_row_live_20260831", ShopPage.SHOP),
        ("emulator", "mystic_purchase_confirm_live_20260831", ShopPage.PURCHASE_CONFIRM),
        ("emulator", "purchase_confirm_other_live", ShopPage.PURCHASE_CONFIRM),
        ("emulator", "refresh_confirm_live", ShopPage.REFRESH_CONFIRM),
        ("emulator", "refresh_source_20261106", ShopPage.SHOP),
        ("emulator", "refresh_after_20261106", ShopPage.SHOP),
        ("pc", "friendship_purchase_confirm_pc_live_20261203", ShopPage.PURCHASE_CONFIRM),
        ("pc", "refresh_confirm_pc_live_20261203", ShopPage.REFRESH_CONFIRM),
        ("pc", "shop_frame_blackout_pc_live_20261126", ShopPage.UNKNOWN),
        ("pc", "lobby_shop_entry", ShopPage.UNKNOWN),
    ],
)
def test_original_shop_exact_business_evidence(backend, name, page, monkeypatch):
    archived = read_rgb_fixture(ROOT / "tests" / "fixtures" / "epic7_shop_refresh" / f"{name}.png")
    original = frame_geometry.render_view(archived).copy()
    template_root = resolve_template_dir(ROOT / "games" / "epic7" / "templates", backend)
    reference = build_shop_refresh_observer(template_root).observe(archived)

    def no_full_canvas(*_args):
        pytest.fail("original shop observer reconstructed the full padded canvas")

    monkeypatch.setattr(legacy_frame_archive, "embed_render_frame", no_full_canvas)
    actual = build_shop_refresh_observer(template_root).observe(original, content_pixels=True)
    assert actual.page is reference.page is page
    # OpenCV may sum in a different order for a non-contiguous archival ROI.
    assert actual.scores == pytest.approx(reference.scores, abs=1e-6)
    assert len(actual.rows) == len(reference.rows)
    for got, expected in zip(actual.rows, reference.rows, strict=True):
        assert got.item_score == pytest.approx(expected.item_score, abs=1e-6)
        assert got.alternate_score == pytest.approx(expected.alternate_score, abs=1e-6)
        assert replace(got, item_score=0, alternate_score=0) == replace(
            expected, item_score=0, alternate_score=0,
        )
    # Includes modal classification and item price, clickpoints and both fingerprints.
    assert replace(actual, rows=(), scores=None) == replace(reference, rows=(), scores=None)

@pytest.mark.parametrize("raw", [False, True], ids=["compatibility", "original"])
@pytest.mark.parametrize("wrong_item", [False, True], ids=["receipt", "wrong-foreground"])
def test_real_shop_runner_purchase_keeps_centers_and_requires_correct_receipt(raw, wrong_item):
    source, popup, sold = (
        _fixture(name) for name in (
            "covenant_row_live_20260831",
            "mystic_purchase_confirm_live_20260831" if wrong_item else "covenant_purchase_confirm_live_20260831",
            "covenant_purchased_row_live_20260831",
        )
    )
    if raw:
        source, popup, sold = (frame_geometry.render_view(frame).copy() for frame in (source, popup, sold))
    observer = build_shop_refresh_observer(ROOT / "games" / "epic7" / "templates")
    clock, clicks = _Clock(), []
    runtime = _runtime([popup, popup, sold, sold], clock=clock, clicks=clicks, swipes=[], logs=[])
    runtime.raw_landscape_capture = raw
    runner = ShopRefreshRunner(ShopRefreshStateMachine(0), runtime, observer=observer, sleep=clock.sleep)
    state = runner._observe(source)
    row = next(row for row in state.rows if row.kind is ShopItemKind.COVENANT)
    if wrong_item:
        with pytest.raises(RuntimeError, match="商品或价格与待购买目标不一致"):
            runner._purchase_transaction(row, state, source_screen=source)
        assert [name for _point, name in clicks if name != "backend"] == ["open_purchase_confirm"]
        assert runner.machine.stats.initial_covenant == 0
    else:
        runner._purchase_transaction(row, state, source_screen=source)
        assert [name for _point, name in clicks if name != "backend"] == [
            "open_purchase_confirm", "confirm_purchase",
        ]
        assert runner.machine.stats.initial_covenant == 1
        assert runner.machine.stats.covenant_gold > 0


@pytest.mark.parametrize("sample", ["a", "b", "c"])
def test_real_original_shop_runner_scroll_reads_actual_frames(sample):
    old = tuple(_fixture(f"shop_scroll_{step}_live_20260914_{sample}") for step in ("top", "peak", "bottom"))
    raw = tuple(frame_geometry.render_view(frame).copy() for frame in old)
    observer = build_shop_refresh_observer(ROOT / "games" / "epic7" / "templates")
    clock, swipes, clicks = _Clock(), [], []
    runtime = _runtime([raw[1], raw[2], raw[2]], clock=clock, clicks=clicks, swipes=swipes, logs=[])
    runtime.raw_landscape_capture = True
    runner = ShopRefreshRunner(ShopRefreshStateMachine(1), runtime, observer=observer, sleep=clock.sleep)
    runner.machine.complete_top_scan()
    runner._scroll_to_bottom(raw[0], runner._observe(raw[0]))
    assert runner.machine.phase is ShopPhase.SCAN_BOTTOM
    assert swipes == [((1300, 850), (1300, 220), 500)]
    assert clicks == []


@pytest.mark.parametrize("backend", ["pc", "emulator"])
@pytest.mark.parametrize("raw", [False, True], ids=["current", "original"])
def test_paid_refresh_real_runner_requires_three_skystones_and_real_changed_shelf(backend, raw):
    # The before/after pair are from one recorded list refresh. The confirm
    # modal is an independent client-specific sample used as the intermediate stage.
    source, popup, after = (
        _fixture("refresh_source_20261106"),
        _fixture("refresh_confirm_pc_live_20261203" if backend == "pc" else "refresh_confirm_live"),
        _fixture("refresh_after_20261106"),
    )
    if raw:
        source, popup, after = (
            frame_geometry.render_view(frame).copy() for frame in (source, popup, after)
        )
    observer = build_shop_refresh_observer(resolve_template_dir(ROOT / "games" / "epic7" / "templates", backend))
    clock, clicks = _Clock(), []
    runtime = _runtime([popup, popup, after, after], clock=clock, clicks=clicks, swipes=[], logs=[])
    runtime.raw_landscape_capture = raw
    machine = ShopRefreshStateMachine(1)
    runner = ShopRefreshRunner(machine, runtime, observer=observer, sleep=clock.sleep)
    machine.complete_top_scan()
    machine.complete_scroll()
    machine.complete_bottom_scan()
    original = runner._observe(source)
    assert original.refresh_price == 3
    runner._refresh_transaction(source, original)
    seen = [(point, action) for point, action in clicks if action != "backend"]
    assert seen == [
        (original.refresh_point, "open_refresh_confirm"),
        (runner._observe(popup).confirm_point, "confirm_refresh"),
    ]
    assert machine.stats.completed_refreshes == 1
    assert machine.stats.skystone_spent == 3


def test_original_resume_rechecks_foreground_before_sending_reset():
    # A real purchase dialog appeared after the original shelf observation.
    # Do not reuse that earlier shelf to swipe through the dialog.
    popup = frame_geometry.render_view(_fixture("covenant_purchase_confirm_live_20260831")).copy()
    observer = build_shop_refresh_observer(ROOT / "games" / "epic7" / "templates")
    clock, swipes, clicks = _Clock(), [], []
    runtime = _runtime([popup] * 12, clock=clock, clicks=clicks, swipes=swipes, logs=[])
    runtime.raw_landscape_capture = True
    machine = ShopRefreshStateMachine(0, observer=observer, content_pixels=True)
    machine.mark_resumed_at_shop()
    runner = ShopRefreshRunner(
        machine, runtime, sleep=clock.sleep, poll_seconds=.1, transaction_timeout=.4,
    )
    with pytest.raises(RuntimeError, match="shop"):
        runner._reset_list_to_top_after_resume()
    assert clicks == swipes == []


@pytest.mark.parametrize("backend", ["pc", "emulator"])
def test_registered_original_shop_resume_accepts_shelf_not_overlapping_modal(backend):
    from auto_game_unified.games.epic7.modes import get_mode

    spec = get_mode("shop_refresh")
    root = resolve_template_dir(ROOT / "games" / "epic7" / "templates", backend)
    assert spec.build_content_machine is not None and spec.resume_probe is not None
    for name, should_resume in (
        ("shop_scroll_bottom_live_20260914_a", True),
        ("covenant_purchase_confirm_live_20260831", False),
        ("refresh_confirm_live", False),
        ("lobby_shop_entry", False),
    ):
        frame = frame_geometry.render_view(_fixture(name)).copy()
        machine = spec.build_content_machine(root, spec.default_state)
        point = spec.resume_probe(machine, frame, None)
        assert (point is not None) is should_resume
        assert machine.resumed_at_shop is should_resume



@pytest.mark.parametrize("raw", [False, True])
def test_resume_pc_archives_with_animated_shelf_fingerprints(raw):
    # Three actual PC captures of the same first-screen layout: fingerprints
    # differ, although the general row positions are unchanged.
    path = ROOT / "tests" / "fixtures" / "epic7_shop_refresh_pc"
    frames = [read_rgb_fixture(p) for p in sorted(path.glob("secret_shop_page_pc_*.png"))]
    assert len(frames) == 3
    if raw:
        frames = [frame_geometry.render_view(frame).copy() for frame in frames]
    observer = build_shop_refresh_observer(resolve_template_dir(ROOT / "games" / "epic7" / "templates", "pc"))
    clock, swipes, clicks = _Clock(), [], []
    runtime = _runtime([frames[0]] * 2 + frames, clock=clock, clicks=clicks, swipes=swipes, logs=[])
    runtime.raw_landscape_capture = raw
    machine = ShopRefreshStateMachine(0, observer=observer, content_pixels=raw)
    runner = ShopRefreshRunner(machine, runtime, sleep=clock.sleep, poll_seconds=.1, transaction_timeout=.5)
    observations = [runner._observe(frame) for frame in frames]
    assert len({item.list_fingerprint for item in observations}) == 3
    runner._reset_list_to_top_after_resume()
    assert swipes == [((1300, 220), (1300, 850), 500)]
    assert not clicks and machine.phase is ShopPhase.SCAN_TOP
    assert machine.stats.total_gold == machine.stats.skystone_spent == 0


@pytest.mark.parametrize("backend", ["emulator", "pc"])
@pytest.mark.parametrize("raw", [False, True])
@pytest.mark.parametrize("returns_top", [True, False])
def test_resume_replay_same_batch_return_or_failed_swipe(backend, raw, returns_top):
    # These are recorded endpoint frames, replayed in reverse order for the
    # return case; this is not a recording of a physical reverse swipe.
    top, bottom = (_fixture(f"shop_scroll_{stage}_live_20260914_a") for stage in ("top", "bottom"))
    if raw:
        top, bottom = (frame_geometry.render_view(f).copy() for f in (top, bottom))
    observer = build_shop_refresh_observer(resolve_template_dir(ROOT / "games" / "epic7" / "templates", backend))
    machine = ShopRefreshStateMachine(0, observer=observer, content_pixels=raw)
    clock, swipes, clicks = _Clock(), [], []
    runtime = _runtime([bottom] * 2 + ([top] * 4 if returns_top else [bottom] * 10),
                       clock=clock, clicks=clicks, swipes=swipes, logs=[])
    runtime.raw_landscape_capture = raw
    runner = ShopRefreshRunner(machine, runtime, sleep=clock.sleep, poll_seconds=.1, transaction_timeout=.5)
    if returns_top:
        runner._reset_list_to_top_after_resume()
        assert machine.phase is ShopPhase.SCAN_TOP
    else:
        with pytest.raises(RuntimeError, match="接力回顶后未确认货架布局稳定"):
            runner._reset_list_to_top_after_resume()
        assert machine.phase is ShopPhase.STOPPED
    assert swipes == [((1300, 220), (1300, 850), 500)]
    assert not clicks and machine.stats.total_gold == machine.stats.skystone_spent == 0
