"""Read-only archived-frame geometry and native no-spend gesture review."""

import numpy as np
import pytest

from auto_game_unified.core.frame_geometry import render_view
from auto_game_unified.core.runtime import Runtime
from auto_game_unified.games.epic7.evidence.shop_refresh import build_shop_refresh_observer
from auto_game_unified.games.epic7.shop_refresh import ShopPhase, ShopRefreshRunner, ShopRefreshStateMachine
from auto_game_unified.tools.shop_shelf_geometry import _rail_pixels, admits_stroke, read_geometry
from auto_game_unified.tools.shop_shelf_review import (
    ShelfReplayRuntime, ShelfScrollReview, review_native_shelf_descent,
)
from auto_game_unified.games.epic7.template_paths import resolve_template_dir
from auto_game_unified.tests.test_shop_refresh_original_observer import ROOT
from auto_game_unified.tests.test_shop_refresh_runner import _Clock, _fixture


def _raw(name):
    return render_view(_fixture(name)).copy()


@pytest.fixture
def divider():
    # Known full ornament, no stock name, icon or purchase text in the crop.
    return _rail_pixels(_raw("shop_scroll_top_live_20260914_a"))[346:507, 996:1011].copy()


def _pilot(backend, frames):
    clock = _Clock()
    runtime = ShelfReplayRuntime(frames, monotonic=clock.now)
    runner = ShopRefreshRunner(
        ShopRefreshStateMachine(0), runtime,
        observer=build_shop_refresh_observer(resolve_template_dir(
            ROOT / "games" / "epic7" / "templates", backend,
        )), sleep=clock.sleep, transaction_timeout=2.1,
    )
    return runner, runtime.planned_swipes, runtime.forbidden_actions


@pytest.mark.parametrize("backend", ["pc", "emulator"])
@pytest.mark.parametrize("sample", ["a", "b", "c"])
def test_archived_same_batch_covers_fixture_six_slots(backend, sample, divider):
    top, peak, end = [_raw(f"shop_scroll_{part}_live_20260914_{sample}")
                      for part in ("top", "peak", "bottom")]
    runner, swipes, clicks = _pilot(backend, [top, peak, peak, end, end])
    assert review_native_shelf_descent(runner, divider=divider, expected_slots=6) is ShelfScrollReview.COVERAGE_CONFIRMED
    assert swipes == [((1300, 798), (1300, 168), 500)]
    assert not clicks and runner.machine.phase is ShopPhase.SCAN_TOP


@pytest.mark.parametrize("backend", ["pc", "emulator"])
@pytest.mark.parametrize("expected_slots", [None, 7])
def test_unconfirmed_slot_contract_never_declares_endpoint(backend, divider, expected_slots):
    top, bottom = [_raw(f"shop_scroll_{part}_live_20260914_a") for part in ("top", "bottom")]
    runner, swipes, clicks = _pilot(backend, [top, bottom, bottom])
    assert review_native_shelf_descent(runner, divider=divider, expected_slots=expected_slots) is ShelfScrollReview.ENDPOINT_UNCONFIRMED
    assert len(swipes)==1 and not clicks


@pytest.mark.parametrize("backend", ["pc", "emulator"])
@pytest.mark.parametrize("shift", [108, 156])
def test_midway_is_not_full_six_slot_coverage(backend, divider, shift):
    top, bottom = [_raw(f"shop_scroll_{part}_live_20260914_a") for part in ("top", "bottom")]
    # Synthesized intermediate frames, not recorded physical positions.
    partial = top.copy()
    partial[88:1080-shift,650:1868] = top[88+shift:1080,650:1868]
    partial[1080-shift:1080,650:1868] = bottom[1080-326:1080-326+shift,650:1868]
    if shift == 108:
        from auto_game_unified.games.epic7.evidence.shop_refresh import shelf_layout
        assert shelf_layout(partial, content_pixels=True) == "bottom"
    runner, swipes, clicks = _pilot(backend, [top, partial, partial])
    assert review_native_shelf_descent(runner, divider=divider, expected_slots=6) is ShelfScrollReview.ENDPOINT_UNCONFIRMED
    assert len(swipes)==1 and not clicks


@pytest.mark.parametrize("backend", ["pc", "emulator"])
@pytest.mark.parametrize("case", ["modal", "shifted", "reverse", "replacement"])
def test_path_and_batch_reject_negative(backend, case, divider):
    top, bottom = [_raw(f"shop_scroll_{part}_live_20260914_a") for part in ("top", "bottom")]
    popup = _raw("refresh_confirm_live")
    shifted = top.copy()
    shifted[:, 600:1920] = 0
    shifted[:, 600:1720] = top[:, 800:1920]
    other = _raw("shop_bottom_live")
    frames = {"modal":[top,popup], "shifted":[shifted],
              "reverse":[bottom,top,top], "replacement":[top,other,other]}[case]
    runner,swipes,clicks = _pilot(backend, frames)
    result = review_native_shelf_descent(runner, divider=divider, expected_slots=6)
    assert result is not ShelfScrollReview.COVERAGE_CONFIRMED
    assert not clicks and len(swipes) <= 1
    if case == "modal":
        assert result is ShelfScrollReview.SHELF_LOST and len(swipes) == 1
    if case == "shifted":
        assert not swipes


@pytest.mark.parametrize("name", [
    "refresh_confirm_live", "covenant_purchase_confirm_live_20260831",
    "shop_frame_blackout_pc_live_20261126",
])
def test_no_positive_rail_and_controls_on_wrong_foreground(name, divider):
    assert read_geometry(_raw(name), divider) is None


def test_sold_out_row_is_not_dropped_from_geometry(divider):
    geometry = read_geometry(_raw("friendship_purchased_row_scrolled_live_20261111"), divider)
    assert geometry is not None
    assert len(geometry.rails) == 4 and geometry.paired_rows == 3


def test_distinct_pc_shelf_has_bounds_but_legacy_stroke_is_inconclusive(divider):
    import cv2
    root = ROOT / "tests" / "fixtures" / "epic7_shop_refresh_pc"
    for name in ("secret_shop_page_pc_20261104_072013", "secret_shop_page_pc_20261104_072146",
                 "secret_shop_page_pc_20261104_072304"):
        im = cv2.cvtColor(cv2.imread(str(root / (name+".png"))), cv2.COLOR_BGR2RGB)
        raw = render_view(im).copy()
        geometry = read_geometry(raw, divider)
        assert geometry is not None
        # The recorded long stock text intersects x1300. Inconclusive does
        # not mean text obstructs the game. Do not send the unvalidated stroke.
        assert not admits_stroke(geometry, (1300,798), (1300,168), frame=raw)
        # A separate offline corridor candidate, not a dispatched input.
        assert admits_stroke(geometry, (1380,798), (1380,168), frame=raw)
        for color in ((0,0,0), (32,32,32), (255,255,255), (70,25,25)):
            blocked = raw.copy()
            blocked[430:550,1366:1395] = color
            assert read_geometry(blocked, divider) == geometry
            assert not admits_stroke(geometry, (1380,798), (1380,168), frame=blocked)


@pytest.mark.parametrize("sample", ["a", "b", "c"])
def test_archived_top_supports_actual_stroke_and_independent_candidate(sample, divider):
    raw = _raw(f"shop_scroll_top_live_20260914_{sample}")
    geometry = read_geometry(raw, divider)
    assert admits_stroke(geometry, (1300,798), (1300,168), frame=raw)
    assert admits_stroke(geometry, (1380,798), (1380,168), frame=raw)


def test_ordinary_independent_emulator_top_still_supports_actual_stroke(divider):
    raw = _raw("shop_top_live")
    geometry = read_geometry(raw, divider)
    assert admits_stroke(geometry, (1300,798), (1300,168), frame=raw)


@pytest.mark.parametrize("color", [(0,0,0), (32,32,32), (64,64,64), (255,255,255), (70,25,25)])
@pytest.mark.parametrize("x", [1300, 1380])
def test_synthetic_opaque_corridor_preserves_anchors_but_is_rejected(color, x, divider):
    raw = _raw("shop_scroll_top_live_20260914_a")
    geometry = read_geometry(raw, divider)
    assert admits_stroke(geometry, (x,798), (x,168), frame=raw)
    for y in (168,430,720):
        for width in (29,61,101):
            blocked = raw.copy()
            blocked[y:y+72, x-width//2:x+width//2+1] = color
            assert read_geometry(blocked, divider) == geometry
            assert not admits_stroke(geometry, (x,798), (x,168), frame=blocked)


@pytest.mark.parametrize("backend", ["pc", "emulator"])
@pytest.mark.parametrize("case", ["dark", "colored", "opaque_white", "darkened"])
def test_pilot_withholds_stroke_on_corridor_local_occlusion(backend, case, divider):
    raw = _raw("shop_scroll_top_live_20260914_a")
    blocked = raw.copy()
    if case == "darkened":
        # Explicit synthetic translucent counterexample (not a captured modal).
        blocked[430:550,1286:1315] = np.uint8(blocked[430:550,1286:1315] * .8)
    else:
        blocked[430:550,1286:1315] = {
            "dark": (0,0,0), "colored": (70,25,25), "opaque_white": (255,255,255),
        }[case]
    assert read_geometry(blocked, divider) == read_geometry(raw, divider)
    runner, swipes, clicks = _pilot(backend, [blocked])
    assert review_native_shelf_descent(
        runner, divider=divider, expected_slots=6,
    ) is ShelfScrollReview.PATH_UNCONFIRMED
    assert not swipes and not clicks
    assert runner.machine.phase is ShopPhase.SCAN_TOP


@pytest.mark.parametrize("backend", ["pc", "emulator"])
def test_measured_rebound_ends_pilot_even_if_fingerprint_differs(backend, divider):
    from dataclasses import replace
    top, peak = [_raw(f"shop_scroll_{part}_live_20260914_a") for part in ("top","peak")]
    runner, swipes, clicks = _pilot(backend, [top, peak, top.copy()])
    observe = runner._observe
    calls = []
    def changed_fingerprint_on_return(frame):
        result = observe(frame)
        calls.append(frame)
        # Inject ONLY an altered hash on the returned frame, with actual
        # source pixels restored; actual shift calculation should return zero.
        return replace(result, list_fingerprint="synthetic-changed-hash") if len(calls) >= 3 else result
    runner._observe = changed_fingerprint_on_return
    assert review_native_shelf_descent(
        runner, divider=divider, expected_slots=6,
    ) is ShelfScrollReview.ENDPOINT_UNCONFIRMED
    assert len(calls) == 3 and len(swipes) == 1 and not clicks


@pytest.mark.parametrize("backend", ["pc", "emulator"])
@pytest.mark.parametrize("fault", ["external_runtime", "capture_guard", "replaced_swipe"])
def test_review_refuses_nonisolated_runtime_before_any_capture(backend, fault, divider):
    top = _raw("shop_scroll_top_live_20260914_a")
    runner, swipes, clicks = _pilot(backend, [top])
    forbidden = []

    def external(*args):
        forbidden.append(args)
        raise AssertionError("must not reach externally supplied capture or input")

    if fault == "external_runtime":
        runner.runtime = Runtime(
            external, external, swipe=external, back=external,
            raw_landscape_capture=True, landscape_input_is_content=True,
        )
    elif fault == "capture_guard":
        runner.runtime.set_capture_guard(external)
    else:
        runner.runtime._swipe = external
    assert review_native_shelf_descent(
        runner, divider=divider, expected_slots=6,
    ) is ShelfScrollReview.PATH_UNCONFIRMED
    assert not forbidden and not swipes and not clicks


@pytest.mark.parametrize("first", ["a", "b", "c"])
@pytest.mark.parametrize("last", ["a", "b", "c"])
def test_archived_shelf_overlap_is_not_independent_batch_identity(first, last):
    from auto_game_unified.tools.shop_shelf_review import measure_shelf_displacement
    top = _raw(f"shop_scroll_top_live_20260914_{first}")
    bottom = _raw(f"shop_scroll_bottom_live_20260914_{last}")
    evidence = measure_shelf_displacement(top, bottom)
    assert evidence is not None
    print(f"{first}->{last}: {evidence}")
    # The three labeled captures have the same visible shelf content. Their
    # cross-pair correlation cannot prove the identity of a refresh batch.
    assert evidence.verified and -327 <= evidence.shift_y <= -324


@pytest.mark.parametrize("name", ["refresh_source_20261106", "refresh_after_20261106", "shop_bottom_live", "shop_top_live"])
def test_distinct_archive_shelf_displacement(name):
    from auto_game_unified.tools.shop_shelf_review import measure_shelf_displacement
    first = _raw("shop_scroll_top_live_20260914_a")
    second = _raw(name)
    evidence = measure_shelf_displacement(first, second)
    assert evidence is not None
    print(f"independent {name}: {evidence}")
    assert not evidence.verified



@pytest.mark.parametrize("backend", ["pc", "emulator"])
@pytest.mark.parametrize("event", ["bounce", "modal_last_only", "static"])
def test_later_valid_bottom_cannot_rescue_invalidated_review(backend, event, divider):
    top, peak, bottom = [_raw(f"shop_scroll_{label}_live_20260914_a") for label in ("top", "peak", "bottom")]
    popup = _raw("refresh_confirm_pc_live_20261203" if backend == "pc" else "refresh_confirm_live")
    response = {"bounce": [peak, top], "modal_last_only": [popup, top],
                "static": [top] * 24}[event]
    runner, swipes, clicks = _pilot(backend, [top, *response, bottom, bottom])
    result = review_native_shelf_descent(runner, divider=divider, expected_slots=6)
    assert result is not ShelfScrollReview.COVERAGE_CONFIRMED
    assert swipes == [((1300, 798), (1300, 168), 500)] and not clicks
    assert runner.machine.phase is ShopPhase.SCAN_TOP
    # Re-invoking the same isolated review cannot manufacture another stroke.
    assert review_native_shelf_descent(runner, divider=divider, expected_slots=6) is ShelfScrollReview.PATH_UNCONFIRMED
    assert len(swipes) == 1
