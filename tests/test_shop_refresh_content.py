"""原图货架仅提供判页线索，不能越过前景观察。"""

from pathlib import Path

import numpy as np
import pytest

from auto_game_unified.core.frame_geometry import render_view
from auto_game_unified.core.matcher import load_template
from auto_game_unified.games.epic7.evidence.shop_refresh import (
    REGIONS,
    ShopPage,
    _SHOP_ANCHORS_CONTENT,
    build_shop_refresh_observer,
)

ROOT = Path(__file__).resolve().parents[1]


@pytest.fixture(scope="module")
def observer():
    return build_shop_refresh_observer(ROOT / "games" / "epic7" / "templates")


def frame(name):
    return load_template(str(ROOT / "tests" / "fixtures" / f"epic7_{name}.png"))


@pytest.mark.parametrize("name", [
    "shop_refresh/shop_top_live",
    "shop_refresh/shop_scroll_peak_live_20260914_a",
    "shop_refresh/shop_scroll_bottom_live_20260914_c",
    "shop_refresh_pc/secret_shop_page_pc_20261104_072013",
    "shop_refresh_pc/shop_refresh_unknown_pc_live_20261106",
])
def test_shelf_confidence_matches_navigation(observer, name):
    screen = frame(name)
    observed = observer.observe(screen)
    assert observed.page is ShopPage.SHOP
    expected = min(observed.scores[k] for k in ("shop_title", "refresh_button_3", "buy_button"))
    assert observer.observe_shop_anchors_content(render_view(screen)) == pytest.approx(expected)


@pytest.mark.parametrize("name", [
    "navigation/lobby",
    "shop_refresh/lobby_shop_entry",
    "shop_refresh/shop_frame_blackout_pc_live_20261126",
    "shop_refresh/refresh_confirm_live",
    "shop_refresh/friendship_purchase_confirm_pc_live_20261203",
    "labyrinth_stone/shop_clipped_bottom_row_live_20261019",
    "labyrinth_stone/buy_confirm",
])
def test_non_shelf_has_no_anchors(observer, name):
    assert observer.observe_shop_anchors_content(render_view(frame(name))) is None


def test_synthetic_modal_over_visible_shelf_still_requires_foreground_check(observer):
    screen = frame("shop_refresh/shop_top_live").copy()
    popup = frame("shop_refresh/refresh_confirm_live")
    screen[300:920, 500:1450] = popup[300:920, 500:1450]
    assert observer.observe_shop_anchors_content(render_view(screen)) is not None
    assert observer.observe(screen).page is ShopPage.REFRESH_CONFIRM


def test_rejects_legacy_canvas(observer):
    with pytest.raises(ValueError):
        observer.observe_shop_anchors_content(frame("shop_refresh/shop_top_live"))

@pytest.mark.parametrize("name", [
    "shop_refresh/shop_top_live",
    "shop_refresh/shop_scroll_bottom_live_20260914_c",
    "shop_refresh_pc/secret_shop_page_pc_20261104_072013",
    "shop_refresh/shop_frame_blackout_pc_live_20261126",
    "shop_refresh/friendship_purchase_confirm_pc_live_20261203",
])
def test_native_shelf_anchors_and_title_preserve_legacy_visible_pixels(observer, name):
    legacy = frame(name)
    render = render_view(legacy)
    for key, region in _SHOP_ANCHORS_CONTENT.items():
        x, y, width, height = region.rect
        lx, ly, lw, lh = REGIONS[key]
        assert np.array_equal(render[y:y + height, x:x + width], legacy[ly:ly + lh, lx:lx + lw])
    assert observer.frame_readable(render, content_pixels=True) is observer.frame_readable(legacy)


def test_native_title_readability_never_uses_legacy_window(observer, monkeypatch):
    def refuse_legacy_window(*args, **kwargs):
        raise AssertionError("original title readability invoked a legacy window")

    monkeypatch.setattr(
        "auto_game_unified.games.epic7.evidence.shop_refresh.trace_reference_window",
        refuse_legacy_window,
    )
    assert observer.frame_readable(render_view(frame("shop_refresh/shop_top_live")), content_pixels=True)
    assert not observer.frame_readable(
        render_view(frame("shop_refresh/shop_frame_blackout_pc_live_20261126")), content_pixels=True,
    )
