"""Review 06 without running purchase/refresh or assuming visual endpoint metadata."""

import numpy as np
import pytest

from auto_game_unified.core.frame_geometry import render_view
from auto_game_unified.core.runtime import Runtime
from auto_game_unified.games.epic7.evidence.shop_refresh import build_shop_refresh_observer
from auto_game_unified.games.epic7.shop_refresh import ShopPhase, ShopRefreshRunner, ShopRefreshStateMachine
from auto_game_unified.tools.shop_shelf_review import ShelfScrollReview, review_native_shelf_descent
from auto_game_unified.games.epic7.template_paths import resolve_template_dir
from auto_game_unified.tests.test_shop_refresh_original_observer import ROOT
from auto_game_unified.tests.test_shop_refresh_runner import _Clock, _fixture


def _raw(name):
    return render_view(_fixture(name)).copy()


def _pilot(backend, frames):
    clock, swipes, clicks = _Clock(), [], []
    remaining = iter(frames)
    last = frames[-1]
    runtime = Runtime(
        lambda: next(remaining, last),
        clicks.append,
        swipe=lambda *args: swipes.append(args),
        emit=lambda _msg: None,
        monotonic=clock.now,
        raw_landscape_capture=True,
        landscape_input_is_content=True,
    )
    runner = ShopRefreshRunner(
        ShopRefreshStateMachine(0),
        runtime,
        observer=build_shop_refresh_observer(resolve_template_dir(
            ROOT / "games" / "epic7" / "templates", backend,
        )),
        sleep=clock.sleep,
        transaction_timeout=2.1,
    )
    return runner, swipes, clicks


@pytest.mark.parametrize("backend", ["pc", "emulator"])
@pytest.mark.parametrize("sample", ["a", "b", "c"])
def test_pilot_requires_endpoint_evidence_even_with_repeated_real_shelf(backend, sample):
    top, peak, end = [
        _raw(f"shop_scroll_{part}_live_20260914_{sample}")
        for part in ("top", "peak", "bottom")
    ]
    runner, swipes, clicks = _pilot(backend, [top, peak, peak, end, end])
    assert review_native_shelf_descent(
        runner, path_verified=lambda *_: True, bottom_witness=lambda _: False,
    ) is ShelfScrollReview.ENDPOINT_UNCONFIRMED
    assert swipes == [((1300, 798), (1300, 168), 500)]
    assert not clicks and runner.machine.phase is ShopPhase.SCAN_TOP


@pytest.mark.parametrize("backend", ["pc", "emulator"])
@pytest.mark.parametrize("obstruction", ["layout", "overlay"])
def test_pilot_withholds_input_if_path_evidence_missing(backend, obstruction):
    # Capture is real; the missing path proof is deliberately injected.
    top = _raw("shop_scroll_top_live_20260914_a")
    runner, swipes, clicks = _pilot(backend, [top])
    seen = []
    assert review_native_shelf_descent(
        runner,
        path_verified=lambda _frame, start, end: seen.append((obstruction, start, end)) or False,
        bottom_witness=lambda _: pytest.fail("no movement was authorized"),
    ) is ShelfScrollReview.PATH_UNCONFIRMED
    assert seen == [(obstruction, (1300, 798), (1300, 168))]
    assert not swipes and not clicks


@pytest.mark.parametrize("backend", ["pc", "emulator"])
def test_pilot_waits_through_synthetic_partial_pause_and_accepts_only_explicit_witness(backend):
    top, bottom = [_raw(f"shop_scroll_{label}_live_20260914_a") for label in ("top", "bottom")]
    # This intentionally injected in-between position is not an archived gameplay observation.
    partial = top.copy()
    partial[88:1080-156, 650:1868] = top[88+156:1080, 650:1868]
    partial[1080-156:1080, 650:1868] = bottom[1080-326:1080-326+156, 650:1868]
    runner, swipes, clicks = _pilot(backend, [top, partial, partial, bottom, bottom])
    accepted = []

    def witness(frame):
        if np.array_equal(frame, bottom):
            accepted.append(frame)
            return True
        return False

    assert review_native_shelf_descent(
        runner, path_verified=lambda *_: True, bottom_witness=witness,
    ) is ShelfScrollReview.ENDPOINT_CONFIRMED
    assert len(accepted) == 2 and len(swipes) == 1
    assert not clicks and runner.machine.phase is ShopPhase.SCAN_TOP


@pytest.mark.parametrize("backend", ["pc", "emulator"])
def test_pilot_refuses_witness_on_same_shelf_after_reverse_scroll(backend):
    bottom, top = [_raw(f"shop_scroll_{label}_live_20260914_a") for label in ("bottom", "top")]
    runner, swipes, clicks = _pilot(backend, [bottom, top, top])
    assert review_native_shelf_descent(
        runner, path_verified=lambda *_: True, bottom_witness=lambda _: True,
    ) is ShelfScrollReview.ENDPOINT_UNCONFIRMED
    assert len(swipes) == 1 and not clicks


@pytest.mark.parametrize("backend", ["pc", "emulator"])
def test_pilot_does_not_retry_input_after_foreground_modal(backend):
    top = _raw("shop_scroll_top_live_20260914_a")
    popup = _raw("refresh_confirm_pc_live_20261203" if backend == "pc" else "refresh_confirm_live")
    runner, swipes, clicks = _pilot(backend, [top, popup])
    assert review_native_shelf_descent(
        runner,
        path_verified=lambda *_: True,
        bottom_witness=lambda _: pytest.fail("a foreground modal cannot supply a shelf witness"),
    ) is ShelfScrollReview.SHELF_LOST
    assert len(swipes) == 1 and not clicks
