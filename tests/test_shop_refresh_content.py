"""原图货架仅提供判页线索，不能越过前景观察。"""

from pathlib import Path

import pytest
import numpy as np

from auto_game_unified.core.matcher import load_template
from auto_game_unified.games.epic7.evidence.shop_refresh import (
    ShopPage,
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
    assert observer.observe_shop_anchors_content(screen) == pytest.approx(expected)


@pytest.mark.parametrize("name", [
    "navigation/lobby_animated_updated",
    "shop_refresh/lobby_shop_entry",
    "shop_refresh/shop_frame_blackout_pc_live_20261126",
    "shop_refresh/refresh_confirm_live",
    "shop_refresh/friendship_purchase_confirm_pc_live_20261203",
    "labyrinth_stone/shop_clipped_bottom_row_live_20261019",
    "labyrinth_stone/buy_confirm",
])
def test_non_shelf_has_no_anchors(observer, name):
    assert observer.observe_shop_anchors_content(frame(name)) is None


def test_synthetic_modal_over_visible_shelf_still_requires_foreground_check(observer):
    screen = frame("shop_refresh/shop_top_live").copy()
    popup = frame("shop_refresh/refresh_confirm_live")
    screen[248:868, 500:1450] = popup[248:868, 500:1450]
    assert observer.observe_shop_anchors_content(screen) is not None
    assert observer.observe(screen).page is ShopPage.REFRESH_CONFIRM


@pytest.mark.parametrize("shape", [(1132, 1982, 3), (1080, 1919, 3), (1920,1080,3)])
def test_rejects_incompatible_dimensions(observer, shape):
    frame = np.zeros(shape,dtype=np.uint8)
    for reader in (observer.observe_shop_anchors_content, observer.observe, observer.frame_readable):
        with pytest.raises(ValueError):
            reader(frame)
