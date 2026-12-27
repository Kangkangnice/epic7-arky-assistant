"""Full foreground-first secret shop observation on native game pixels."""

from dataclasses import asdict
from enum import Enum
from hashlib import sha256
import json
from pathlib import Path

import pytest

from auto_game_unified.core.matcher import matching_backend
from auto_game_unified.games.epic7.evidence.shop_refresh import (
    ShopItemKind, ShopPage, build_shop_refresh_observer,
)
from auto_game_unified.games.epic7.shop_refresh import (
    ShopPhase, ShopRefreshRunner, ShopRefreshStateMachine,
)
from auto_game_unified.games.epic7.template_paths import resolve_template_dir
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
def test_original_shop_exact_business_evidence(backend, name, page):
    fixtures = ROOT / "tests" / "fixtures" / "epic7_shop_refresh"
    original = _fixture(name)
    expected = json.loads((fixtures / "original_expectations.json").read_text(encoding="utf-8"))[f"{backend}/{name}"]
    assert sha256(original.tobytes()).hexdigest() == expected["sha256_pixels"]
    template_root = resolve_template_dir(ROOT / "games" / "epic7" / "templates", backend)
    with matching_backend(backend):
        actual = build_shop_refresh_observer(template_root).observe(original)
    assert actual.page is page
    assert actual.shelf_readability_verified is (page is ShopPage.SHOP)
    # Recorded baseline over exactly the same real native pixels; tolerate only OpenCV numeric noise.
    result = json.loads(json.dumps(asdict(actual),default=lambda x:x.value if isinstance(x, Enum) else str(x)))
    reference = expected["observation"]
    assert result.pop("scores") == pytest.approx(reference.pop("scores"), abs=1e-6)
    rows = result.pop("rows")
    expected_rows = reference.pop("rows")
    assert len(rows) == len(expected_rows)
    for got, want in zip(rows, expected_rows, strict=True):
        for field in ("item_score", "alternate_score"):
            assert got.pop(field) == pytest.approx(want.pop(field), abs=1e-6)
        assert got == want
    assert result == reference

@pytest.fixture(params=["pc", "emulator"])
def backend_scope(request):
    with matching_backend(request.param):
        yield request.param


@pytest.mark.parametrize("wrong_item", [False, True], ids=["receipt", "wrong-foreground"])
def test_real_shop_runner_purchase_keeps_centers_and_requires_correct_receipt(backend_scope, wrong_item):
    source, popup, sold = (
        _fixture(name) for name in (
            "covenant_row_live_20260831",
            "mystic_purchase_confirm_live_20260831" if wrong_item else "covenant_purchase_confirm_live_20260831",
            "covenant_purchased_row_live_20260831",
        )
    )
    observer = build_shop_refresh_observer(resolve_template_dir(ROOT / "games" / "epic7" / "templates", backend_scope))
    clock, clicks = _Clock(), []
    runtime = _runtime(
        [source, popup, popup, sold, sold], clock=clock, clicks=clicks, swipes=[], logs=[],
        raw_landscape_capture=True, landscape_input_is_content=True,
    )
    assert runtime.capture() is source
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
    raw = tuple(_fixture(f"shop_scroll_{step}_live_20260914_{sample}") for step in ("top", "peak", "bottom"))
    observer = build_shop_refresh_observer(ROOT / "games" / "epic7" / "templates")
    clock, swipes, clicks = _Clock(), [], []
    runtime = _runtime(
        [raw[0], raw[1], raw[2], raw[2]], clock=clock, clicks=clicks, swipes=swipes, logs=[],
        raw_landscape_capture=True, landscape_input_is_content=True,
    )
    assert runtime.capture() is raw[0]  # 绑定当前原图帧，滑动前需已有同空间画面
    runner = ShopRefreshRunner(ShopRefreshStateMachine(1), runtime, observer=observer, sleep=clock.sleep)
    runner.machine.complete_top_scan()
    runner._scroll_to_bottom(raw[0], runner._observe(raw[0]))
    assert runner.machine.phase is ShopPhase.SCAN_BOTTOM
    assert swipes == [((1380, 798), (1380, 168), 500)]
    assert clicks == []


def test_paid_refresh_real_runner_requires_three_skystones_and_real_changed_shelf(backend_scope):
    # The before/after pair are from one recorded list refresh. The confirm
    # modal is an independent client-specific sample used as the intermediate stage.
    source, popup, after = (
        _fixture("refresh_source_20261106"),
        _fixture("refresh_confirm_pc_live_20261203" if backend_scope == "pc" else "refresh_confirm_live"),
        _fixture("refresh_after_20261106"),
    )
    observer = build_shop_refresh_observer(resolve_template_dir(ROOT / "games" / "epic7" / "templates", backend_scope))
    clock, clicks = _Clock(), []
    runtime = _runtime(
        [source, popup, popup, after, after], clock=clock, clicks=clicks, swipes=[], logs=[],
        raw_landscape_capture=True, landscape_input_is_content=True,
    )
    assert runtime.capture() is source
    machine = ShopRefreshStateMachine(1)
    runner = ShopRefreshRunner(machine, runtime, observer=observer, sleep=clock.sleep)
    machine.complete_top_scan()
    machine.complete_scroll()
    machine.complete_bottom_scan()
    original = runner._observe(source)
    assert original.refresh_price == 3
    runner._refresh_transaction(source, original)
    seen = [(point, action) for point, action in clicks if action != "backend"]
    assert [point for point, action in clicks if action == "backend"] == [point for point, _ in seen]
    assert seen == [
        (original.refresh_point, "open_refresh_confirm"),
        (runner._observe(popup).confirm_point, "confirm_refresh"),
    ]
    assert machine.stats.completed_refreshes == 1
    assert machine.stats.skystone_spent == 3


def test_original_shop_run_does_not_send_input_when_purchase_dialog_covers_shelf():
    # A real purchase dialog appeared after the original shelf observation.
    # Even after a successful probe, the shared runner must not act on the old shelf.
    popup = _fixture("covenant_purchase_confirm_live_20260831").copy()
    observer = build_shop_refresh_observer(ROOT / "games" / "epic7" / "templates")
    clock, swipes, clicks = _Clock(), [], []
    runtime = _runtime([popup] * 12, clock=clock, clicks=clicks, swipes=swipes, logs=[])
    runtime.raw_landscape_capture = True
    machine = ShopRefreshStateMachine(0, observer=observer, content_pixels=True)
    from auto_game_unified.games.epic7.modes import get_mode

    shelf = _fixture("shop_top_live").copy()
    assert get_mode("shop_refresh").resume_probe(machine, shelf, None) is not None
    runner = ShopRefreshRunner(
        machine, runtime, sleep=clock.sleep, poll_seconds=.1, transaction_timeout=.4,
    )
    with pytest.raises(RuntimeError, match="shop"):
        runner.run(max_cycles=0)
    assert clicks == swipes == []


@pytest.mark.parametrize("backend", ["pc", "emulator"])
def test_registered_original_shop_resume_accepts_shelf_not_overlapping_modal(backend):
    from auto_game_unified.games.epic7.modes import get_mode

    spec = get_mode("shop_refresh")
    root = resolve_template_dir(ROOT / "games" / "epic7" / "templates", backend)
    assert spec.build_content_machine is not None and spec.resume_probe is not None
    for name, expected in (
        ("shop_top_live", ShopPhase.SCAN_TOP),
        ("shop_scroll_bottom_live_20260914_a", ShopPhase.SCAN_BOTTOM),
        ("covenant_purchase_confirm_live_20260831", None),
        ("refresh_confirm_live", None),
        ("lobby_shop_entry", None),
    ):
        frame = _fixture(name).copy()
        machine = spec.build_content_machine(root, spec.default_state)
        point = spec.resume_probe(machine, frame, None)
        assert (point is not None) is (expected is not None)
        assert machine.phase is (expected or ShopPhase.SCAN_TOP)
        if point is not None:
            assert point.state == expected.value
