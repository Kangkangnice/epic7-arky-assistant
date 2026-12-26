from hashlib import sha1
from pathlib import Path

import cv2
import numpy as np
import pytest

from auto_game_unified.core.frame_geometry import render_view
from auto_game_unified.core.matcher import Match
from auto_game_unified.games.epic7.evidence import shop_refresh as shop_evidence
from auto_game_unified.games.epic7.evidence.common import validate_profile
from auto_game_unified.games.epic7.evidence.shop_refresh import (
    LIST_FINGERPRINT_CHANGE_BITS,
    LIVE_TRANSACTIONS_VERIFIED,
    PURCHASE_PRICES,
    ROW_FINGERPRINT_CHANGED_ROWS,
    ROW_FINGERPRINT_TOTAL_BITS,
    SHOP_LIST_CONTENT_REGION,
    ShopItemKind,
    ShopPage,
    ShopRefreshObserver,
    build_shop_refresh_evidence,
    build_shop_refresh_observer,
    changed_shop_rows,
    classify_item_scores,
    raw_list_fingerprint,
    raw_shop_scroll_difference,
    same_shop_row,
    shelf_layout,
    shop_fingerprint_distance,
    shop_row_fingerprints,
)
from auto_game_unified.games.epic7.template_paths import TemplateDir, resolve_template_dir


ROOT = Path(__file__).resolve().parents[1]
TEMPLATES = ROOT / "games" / "epic7" / "templates"
FIXTURES = ROOT / "tests" / "fixtures" / "epic7_shop_refresh"
PC_FIXTURES = ROOT / "tests" / "fixtures" / "epic7_shop_refresh_pc"


def _screen(name: str) -> np.ndarray:
    bgr = cv2.imread(str(FIXTURES / f"{name}.png"), cv2.IMREAD_COLOR)
    assert bgr is not None
    return cv2.cvtColor(bgr, cv2.COLOR_BGR2RGB)


def _template(name: str) -> np.ndarray:
    bgr = cv2.imread(
        str(TEMPLATES / "shop_refresh" / f"{name}.png"),
        cv2.IMREAD_COLOR,
    )
    assert bgr is not None
    return cv2.cvtColor(bgr, cv2.COLOR_BGR2RGB)


def test_profile_declares_existing_current_client_templates():
    profile = build_shop_refresh_evidence(TEMPLATES)

    assert validate_profile(profile, TEMPLATES) == []
    assert profile.atom("shop_title").reference_size == (1982, 1132)
    assert profile.atom("refresh_button_3").threshold >= 0.80


def test_current_shop_top_and_bottom_are_safe_shop_pages():
    observer = build_shop_refresh_observer(TEMPLATES)

    assert observer.observe(_screen("shop_top_live")).page is ShopPage.SHOP
    assert observer.observe(_screen("shop_bottom_live")).page is ShopPage.SHOP


def test_refresh_confirmation_uses_exact_prompt_when_the_text_rendering_changes():
    screen = _screen("refresh_confirm_pc_live_20261203")
    observer = build_shop_refresh_observer(TEMPLATES)

    confirmation = observer.observe(screen)
    assert confirmation.page is ShopPage.REFRESH_CONFIRM
    assert confirmation.cancel_point[0] < confirmation.confirm_point[0]

    screen[475:570, 650:1350] = 0
    assert observer.observe(screen).page is not ShopPage.REFRESH_CONFIRM





def test_emulator_secret_shop_still_uses_single_buy_candidate():
    """隔离铁律：模拟器下备选图不存在 ⇒ 退回单模板，行为不变。"""
    observer = build_shop_refresh_observer(TEMPLATES)
    assert len(observer._buy_candidates()) == 1


def test_shop_fingerprint_ignores_small_animation_but_separates_scroll_position():
    observer = build_shop_refresh_observer(TEMPLATES)
    top = _screen("shop_top_live")
    animated = top.copy()
    animated[300:330, 1200:1230] = np.clip(
        animated[300:330, 1200:1230].astype(np.int16) + 12,
        0,
        255,
    ).astype(np.uint8)
    top_fingerprint = observer.observe(top).list_fingerprint
    animated_fingerprint = observer.observe(animated).list_fingerprint
    bottom_fingerprint = observer.observe(_screen("shop_bottom_live")).list_fingerprint

    assert shop_fingerprint_distance(top_fingerprint, animated_fingerprint) < (
        LIST_FINGERPRINT_CHANGE_BITS
    )
    assert shop_fingerprint_distance(top_fingerprint, bottom_fingerprint) >= (
        LIST_FINGERPRINT_CHANGE_BITS
    )


def test_fingerprint_confirms_real_scroll_bottom_frames():
    """2026-09-14 三次实跑都栽在滚动到底部：指纹距离 6~8 低于阈值被判「未改变」。"""

    observer = build_shop_refresh_observer(TEMPLATES)

    for suffix in ("a", "b", "c"):
        top = observer.observe(
            _screen(f"shop_scroll_top_live_20260914_{suffix}")
        ).list_fingerprint
        peak = observer.observe(
            _screen(f"shop_scroll_peak_live_20260914_{suffix}")
        ).list_fingerprint
        bottom = observer.observe(
            _screen(f"shop_scroll_bottom_live_20260914_{suffix}")
        ).list_fingerprint

        scrolled = shop_fingerprint_distance(top, bottom)
        assert scrolled >= LIST_FINGERPRINT_CHANGE_BITS, (
            f"{suffix}: 顶部→底部距离 {scrolled} 低于阈值 "
            f"{LIST_FINGERPRINT_CHANGE_BITS}，滚动会被误判为未发生"
        )
        settled = shop_fingerprint_distance(peak, bottom)
        assert settled < LIST_FINGERPRINT_CHANGE_BITS, (
            f"{suffix}: 同一底部列表的静帧距离 {settled} 达到阈值 "
            f"{LIST_FINGERPRINT_CHANGE_BITS}，噪声会伪装成列表变化"
        )


@pytest.mark.parametrize("suffix", ["a", "b", "c"])
def test_raw_scroll_matches_legacy_fingerprint_and_motion_on_real_trajectory(suffix):
    from auto_game_unified.games.epic7.shop_refresh import ShopRefreshRunner

    legacy = [
        _screen(f"shop_scroll_{phase}_live_20260914_{suffix}")
        for phase in ("top", "peak", "bottom")
    ]
    raw = [render_view(frame) for frame in legacy]
    fingerprints = tuple(raw_list_fingerprint(frame, SHOP_LIST_CONTENT_REGION) for frame in raw)
    assert fingerprints == tuple(ShopRefreshObserver._fingerprint(frame) for frame in legacy)
    top, peak, bottom = fingerprints
    assert shop_fingerprint_distance(top, bottom) >= LIST_FINGERPRINT_CHANGE_BITS
    assert shop_fingerprint_distance(peak, bottom) < LIST_FINGERPRINT_CHANGE_BITS

    for first, last in ((0, 1), (0, 2), (1, 2), (2, 2)):
        motion = raw_shop_scroll_difference(raw[first], raw[last])
        assert motion == ShopRefreshRunner._visual_difference(legacy[first], legacy[last])
    assert raw_shop_scroll_difference(raw[0], raw[2]) >= 2.0
    assert raw_shop_scroll_difference(raw[2], raw[2]) == 0.0


@pytest.mark.parametrize("channels", [(0, 2, 3), (1, 2, 3), (1, 3, 3)])
def test_raw_scroll_motion_keeps_exact_threshold_scale(channels):
    before = np.zeros((1080, 1920, 3), dtype=np.uint8)
    after = before.copy()
    x, y, w, h = shop_evidence.SHOP_SCROLL_MOTION_REGION
    after[y:y + h, x:x + w] = channels
    # A change outside the motion ROI must not be counted.
    after[0, 0] = 255
    expected = sum(channels) / len(channels)
    assert raw_shop_scroll_difference(before, after) == expected
    assert raw_shop_scroll_difference(after, before) == expected


def test_raw_scroll_requires_explicit_native_frames_and_valid_roi():
    legacy = _screen("shop_scroll_top_live_20260914_a")
    raw = render_view(legacy)
    with pytest.raises(ValueError):
        raw_list_fingerprint(legacy, SHOP_LIST_CONTENT_REGION)
    with pytest.raises(ValueError):
        raw_shop_scroll_difference(raw, legacy)
    with pytest.raises(ValueError):
        raw_list_fingerprint(raw, (650, 88, 1271, 992))


def test_raw_labyrinth_list_fingerprint_static_archive_only():
    from auto_game_unified.games.epic7.labyrinth_stone import (
        SHOP_LIST_CONTENT_REGION as labyrinth_region,
        LabyrinthStoneStateMachine,
    )

    path = ROOT / "tests" / "fixtures" / "epic7_labyrinth_stone" / "shop_clipped_bottom_row_live_20261019.png"
    bgr = cv2.imread(str(path), cv2.IMREAD_COLOR)
    assert bgr is not None
    legacy = cv2.cvtColor(bgr, cv2.COLOR_BGR2RGB)
    raw = render_view(legacy)
    assert raw_list_fingerprint(raw, labyrinth_region) == LabyrinthStoneStateMachine._shop_list_fingerprint(legacy)


def test_fingerprint_keeps_sold_row_in_the_same_batch_as_unchanged():
    """同批买掉一行不是换批次，不能触发「列表已改变」。"""

    observer = build_shop_refresh_observer(TEMPLATES)

    for kind in ("mystic", "covenant"):
        before = observer.observe(_screen(f"{kind}_row_live_20260831")).list_fingerprint
        after = observer.observe(
            _screen(f"{kind}_purchased_row_live_20260831")
        ).list_fingerprint

        distance = shop_fingerprint_distance(before, after)
        assert distance < LIST_FINGERPRINT_CHANGE_BITS, (
            f"{kind}: 同批内买掉一行距离 {distance} 达到阈值 "
            f"{LIST_FINGERPRINT_CHANGE_BITS}，会被误判为换了一批商品"
        )


def test_refresh_confirmation_requires_current_prompt_and_both_buttons():
    observer = build_shop_refresh_observer(TEMPLATES)

    result = observer.observe(_screen("refresh_confirm_live"))

    assert result.page is ShopPage.REFRESH_CONFIRM
    assert result.confirm_point is not None
    assert result.cancel_point is not None


def test_other_purchase_popup_is_not_misclassified_as_a_bookmark():
    observer = build_shop_refresh_observer(TEMPLATES)

    result = observer.observe(_screen("purchase_confirm_other_live"))

    assert result.page is ShopPage.PURCHASE_CONFIRM
    assert result.purchase_kind is ShopItemKind.OTHER


def test_unverified_target_popup_does_not_invent_a_visual_price():
    screen = _screen("purchase_confirm_other_live").copy()
    covenant = _template("covenant_candidate")
    height, width = covenant.shape[:2]
    x, y = 760, 500
    screen[y : y + height, x : x + width] = covenant
    observer = build_shop_refresh_observer(TEMPLATES)

    result = observer.observe(screen)

    assert result.page is ShopPage.PURCHASE_CONFIRM
    assert result.purchase_kind is ShopItemKind.COVENANT
    assert result.purchase_price is None


def test_current_client_mystic_row_is_actionable():
    observer = build_shop_refresh_observer(TEMPLATES)

    result = observer.observe(_screen("mystic_row_live_20260831"))

    mystic_rows = [row for row in result.rows if row.kind is ShopItemKind.MYSTIC]
    assert len(mystic_rows) == 1
    assert mystic_rows[0].item_score >= 0.90
    assert mystic_rows[0].buy_point is not None


def test_current_client_mystic_popup_proves_price_280000():
    observer = build_shop_refresh_observer(TEMPLATES)

    result = observer.observe(_screen("mystic_purchase_confirm_live_20260831"))

    assert result.page is ShopPage.PURCHASE_CONFIRM
    assert result.purchase_kind is ShopItemKind.MYSTIC
    assert result.purchase_price == 280_000
    assert result.confirm_point is not None
    assert result.cancel_point is not None


def test_current_client_purchased_mystic_row_is_not_actionable():
    observer = build_shop_refresh_observer(TEMPLATES)

    result = observer.observe(_screen("mystic_purchased_row_live_20260831"))

    mystic_rows = [row for row in result.rows if row.kind is ShopItemKind.MYSTIC]
    assert len(mystic_rows) == 1
    assert mystic_rows[0].buy_point is None
    assert mystic_rows[0].sold_out


def test_purchased_row_after_scroll_is_reported_as_sold_out():
    """2026-11-11 12:00 现场帧：买完友情点数、滚动到底后同一行又出现在列表里。

    这一行的售罄标记 `0/1` 上有两样动态内容，原样口径认不出（0.5818）：
      * 整行被游戏压暗（已购行的标准处理）；
      * 焦点还留在这一行，白色快捷键提示「空格」正好叠在数字上。
    判不出售罄 ⇒ 走到「目标商品缺少同行购买按钮且并非本轮已购槽位」把整条路线打断
    （日志 12:00:03 就是这么死的）。改按黄色掩膜比 `0/1` 后本帧 0.8590；
    同一张模板在鼠标箭头压住的那帧（08:37）是 0.8975，而可买行的 `1/1` 只有 0.573。
    """
    observer = build_shop_refresh_observer(TEMPLATES)

    result = observer.observe(_screen("friendship_purchased_row_scrolled_live_20261111"))

    rows = [row for row in result.rows if row.kind is ShopItemKind.FRIENDSHIP]
    assert len(rows) == 1
    assert rows[0].sold_out
    assert rows[0].buy_point is None


def test_current_client_covenant_row_is_actionable():
    observer = build_shop_refresh_observer(TEMPLATES)

    result = observer.observe(_screen("covenant_row_live_20260831"))

    rows = [row for row in result.rows if row.kind is ShopItemKind.COVENANT]
    assert len(rows) == 1
    assert rows[0].item_score >= 0.90
    assert rows[0].buy_point is not None


def test_current_client_friendship_row_is_actionable():
    """2026-10-31 真机帧：第一行是「货币 · 友情点数」18,000 ⇒ 认成 friendship 且可买。

    用户当天要求把友情点数也加进购买候选（原话：「我发现这个材料我也缺了」）。
    这一屏另外 4 行是英雄/装备（泰拉纳德巡逻兵、史嘉雷小恶魔、寒气碎片、
    蜥蜴勇士的戒指）—— 它们**一个都不能**被认成三种书签之一，
    所以顺便钉住「第三张候选没有把别的商品吸进来」。
    """
    observer = build_shop_refresh_observer(TEMPLATES)

    result = observer.observe(_screen("friendship_row_live_20261031"))

    rows = [row for row in result.rows if row.kind is ShopItemKind.FRIENDSHIP]
    assert len(rows) == 1
    assert rows[0].item_score >= 0.95
    assert rows[0].buy_point is not None
    assert not rows[0].sold_out
    # 非目标商品不该被吸进来（这一帧上除了友情点数，其余都不是书签）
    assert len(result.rows) == 1


def test_current_client_friendship_popup_proves_price_18000():
    """2026-10-31 真机事故帧：友情点数购买确认弹窗必须能证明单价 18,000。

    事故经过：当天先给秘密商店和迷宫加了「友情点数」这个**商品**候选，但漏了
    **价格条**那一维 ⇒ 弹窗上商品认对了（kind=friendship）、价格取不到
    （price=None）⇒ 与待买记录的 18,000 对不上 ⇒ 判 UNKNOWN 并拒绝购买。
    （程序拒绝是对的，真实花钱的地方必须 fail-closed。）

    本用例钉住：认出友情图标之后，价格条也要对得上，且数值来自
    ``PURCHASE_PRICES`` 这个**单一来源**（与 runner 记账用同一个常量）。
    """
    observer = build_shop_refresh_observer(TEMPLATES)

    result = observer.observe(
        _screen("friendship_purchase_confirm_live_20261031")
    )

    assert result.page is ShopPage.PURCHASE_CONFIRM
    assert result.purchase_kind is ShopItemKind.FRIENDSHIP
    assert result.purchase_price == PURCHASE_PRICES[ShopItemKind.FRIENDSHIP]
    assert result.purchase_price == 18_000
    assert result.confirm_point is not None
    assert result.cancel_point is not None


def test_current_pc_friendship_popup_recognizes_purchase_title_and_price():
    observer = build_shop_refresh_observer(TEMPLATES)
    screen = _screen("friendship_purchase_confirm_pc_live_20261203")

    result = observer.observe(screen)

    assert result.page is ShopPage.PURCHASE_CONFIRM
    assert result.purchase_kind is ShopItemKind.FRIENDSHIP
    assert result.purchase_price == 18_000
    assert result.cancel_point[0] < result.confirm_point[0]


def test_current_pc_friendship_popup_requires_a_purchase_title():
    observer = build_shop_refresh_observer(TEMPLATES)
    screen = _screen("friendship_purchase_confirm_pc_live_20261203")
    screen[250:325, 840:1080] = 0

    assert observer.observe(screen).page is not ShopPage.PURCHASE_CONFIRM


def test_current_pc_friendship_popup_does_not_infer_price_from_the_item():
    observer = build_shop_refresh_observer(TEMPLATES)
    screen = _screen("friendship_purchase_confirm_pc_live_20261203")
    other_price = _screen("mystic_purchase_confirm_live_20260831")
    screen[780:851, 905:1125] = other_price[780:851, 905:1125]

    result = observer.observe(screen)

    assert result.page is ShopPage.PURCHASE_CONFIRM
    assert result.purchase_kind is ShopItemKind.FRIENDSHIP
    assert result.purchase_price is None


def test_other_purchase_popup_is_not_priced_as_friendship():
    """别的商品的价格条跟友情点数很像（0.9519，单独看会过阈）⇒ 不许给它定成 18,000。

    两者共用同一个金币图标，差别只在数字位数。所以价格条**不能单独当判据** ——
    必须商品图标（``_popup_kind``）先认出来，价格条只作第二道确认。
    这一帧上三种书签图标都不过阈 ⇒ 必须判 ``OTHER`` 且 ``price is None``。
    """
    observer = build_shop_refresh_observer(TEMPLATES)

    result = observer.observe(_screen("purchase_confirm_other_live"))

    assert result.page is ShopPage.PURCHASE_CONFIRM
    assert result.purchase_kind is ShopItemKind.OTHER
    assert result.purchase_price is None


def test_current_client_covenant_popup_proves_price_184000():
    observer = build_shop_refresh_observer(TEMPLATES)

    result = observer.observe(_screen("covenant_purchase_confirm_live_20260831"))

    assert result.page is ShopPage.PURCHASE_CONFIRM
    assert result.purchase_kind is ShopItemKind.COVENANT
    assert result.purchase_price == 184_000
    assert result.confirm_point is not None
    assert result.cancel_point is not None


def test_current_client_purchased_covenant_row_is_not_actionable():
    observer = build_shop_refresh_observer(TEMPLATES)

    result = observer.observe(_screen("covenant_purchased_row_live_20260831"))

    rows = [row for row in result.rows if row.kind is ShopItemKind.COVENANT]
    assert len(rows) == 1
    assert rows[0].buy_point is None
    assert rows[0].sold_out


def test_both_current_client_transactions_are_verified_for_live_runs():
    assert LIVE_TRANSACTIONS_VERIFIED


def test_close_target_scores_fail_closed():
    assert classify_item_scores(0.84, 0.82) is ShopItemKind.UNKNOWN
    assert classify_item_scores(0.83, 0.20) is ShopItemKind.COVENANT
    assert classify_item_scores(0.20, 0.83) is ShopItemKind.MYSTIC
    assert classify_item_scores(0.60, 0.20) is ShopItemKind.OTHER


def test_item_and_buy_button_must_be_in_the_same_row():
    assert same_shop_row(item_y=300, buy_y=320)
    assert same_shop_row(item_y=300, buy_y=333)
    assert same_shop_row(item_y=300, buy_y=351)
    assert not same_shop_row(item_y=300, buy_y=280)
    assert not same_shop_row(item_y=300, buy_y=388)
    assert not same_shop_row(item_y=300, buy_y=530)


def test_candidate_covenant_icon_is_bound_to_the_current_row_buy_button():
    screen = _screen("shop_top_live").copy()
    covenant = _template("covenant_candidate")
    height, width = covenant.shape[:2]
    x, y = 842, 420
    screen[y : y + height, x : x + width] = covenant
    observer = build_shop_refresh_observer(TEMPLATES)

    result = observer.observe(screen)

    covenant_rows = [row for row in result.rows if row.kind is ShopItemKind.COVENANT]
    assert len(covenant_rows) == 1
    assert covenant_rows[0].buy_point is not None
    assert abs(covenant_rows[0].buy_point[1] - covenant_rows[0].item_center[1]) <= 90


def test_target_without_same_row_buy_button_is_not_actionable():
    screen = _screen("shop_top_live").copy()
    covenant = _template("covenant_candidate")
    height, width = covenant.shape[:2]
    x, y = 842, 420
    screen[y : y + height, x : x + width] = covenant
    screen[380:575, 1540:1920] = 0
    observer = build_shop_refresh_observer(TEMPLATES)

    result = observer.observe(screen)

    covenant_rows = [row for row in result.rows if row.kind is ShopItemKind.COVENANT]
    assert len(covenant_rows) == 1
    assert covenant_rows[0].buy_point is None


# ---- 「整批换了」的逐行判据（2026-11-06 22:21 真机 60 位的灰区）--------------
#
# 那一轮：整批商品**全换了**，整块指纹却只有 **60 位**（阈 64，差 4 位）⇒ 判
# 「刷新结果不明确，禁止重复确认」当场停住。病根是那一批 5 行里 4 行都是
# 「4 星英雄 + 29,000 金币」，版面结构一样、低频分量抓不到细节差别；同一帧的
# 整块画面差只有 6.68，比「买掉一行」的 7.10 还小 —— 所以画面差那条路也走不通。
# 逐行指纹分得开，下面四条把两侧都钉住。


def test_a_whole_batch_change_is_detected_when_the_global_hash_stops_short():
    source = _screen("refresh_source_20261106")
    after = _screen("refresh_after_20261106")

    global_distance = shop_fingerprint_distance(
        ShopRefreshObserver._fingerprint(source),
        ShopRefreshObserver._fingerprint(after),
    )
    changed, total = changed_shop_rows(
        shop_row_fingerprints(source), shop_row_fingerprints(after)
    )

    # 先钉住「整块指纹确实不够用」——否则这条测试就成了摆设
    assert global_distance < LIST_FINGERPRINT_CHANGE_BITS
    assert changed >= ROW_FINGERPRINT_CHANGED_ROWS
    assert total >= ROW_FINGERPRINT_TOTAL_BITS


def test_buying_one_row_is_not_mistaken_for_a_refresh():
    """买掉一行（誓约书签 / 神秘奖牌） ⇒ 逐行判据必须说「没换」。

    误判成「换了」的代价是**多花 3 钻再刷一次**，所以这条比上面那条更要紧。
    """
    for before, after in (
        ("covenant_row_live_20260831", "covenant_purchased_row_live_20260831"),
        ("mystic_row_live_20260831", "mystic_purchased_row_live_20260831"),
    ):
        changed, total = changed_shop_rows(
            shop_row_fingerprints(_screen(before)),
            shop_row_fingerprints(_screen(after)),
        )
        assert changed < ROW_FINGERPRINT_CHANGED_ROWS, (before, changed, total)
        assert total < ROW_FINGERPRINT_TOTAL_BITS, (before, changed, total)


def test_the_same_list_does_not_move_at_all():
    changed, total = changed_shop_rows(
        shop_row_fingerprints(_screen("shop_scroll_top_live_20260914_a")),
        shop_row_fingerprints(_screen("shop_scroll_top_live_20260914_b")),
    )
    assert changed == 0
    assert total < ROW_FINGERPRINT_TOTAL_BITS // 4


def test_missing_row_fingerprints_fall_back_to_the_global_hash():
    """取不到逐行指纹 ⇒ 返回 (0, 0)，绝不许凭它单方面宣布「换了」。"""
    assert changed_shop_rows((), ()) == (0, 0)
    assert changed_shop_rows(("a", "b"), ("a",)) == (0, 0)




def test_shared_pc_shop_reads_the_foreground_and_holds_transactions(monkeypatch):
    from auto_game_unified.core.matcher import load_template

    observer = build_shop_refresh_observer(
        resolve_template_dir(TEMPLATES, "pc")
    )
    for path in sorted(PC_FIXTURES.glob("*.png")):
        observed = observer.observe(load_template(str(path)))
        assert observed.page is ShopPage.SHOP, path.name
        assert observed.list_fingerprint and observed.row_fingerprints
        assert (observed.refresh_point is None) == (observed.refresh_price is None)
        if observed.refresh_price is not None:
            assert observed.refresh_price == 3
            score = observer._locate(load_template(str(path)), "refresh_button_3")
            assert score is not None and score.score >= 0.82
        assert observed.confirm_point is None
    # 2026-12-01：闸门改为「按当场证据判定」，PC 不再被「共享素材」这个标记判死。
    assert observer.live_transactions_verified

    fixtures = ROOT / "tests" / "fixtures"
    for relative in (
        "epic7_shop_refresh/shop_frame_blackout_pc_live_20261126.png",
    ):
        observed = observer.observe(load_template(str(fixtures / relative)))
        assert observed.page is ShopPage.UNKNOWN, relative
        assert observed.confirm_point is None

    # 迷宫那张相似的购买框会被判成「同页但类型 OTHER、报价为空」——
    # 拒绝由 ``validate_purchase_popup`` 负责，不再依赖「共享模式一律 UNKNOWN」。
    other = observer.observe(load_template(str(fixtures / "epic7_labyrinth_stone/buy_confirm.png")))
    assert other.page is ShopPage.PURCHASE_CONFIRM
    assert other.purchase_price is None

    # 购买确认框要能认出来：共享判据认不出货架页时退回完整判据。
    confirm = observer.observe(
        load_template(str(fixtures / "epic7_shop_refresh/covenant_purchase_confirm_live_20260831.png"))
    )
    assert confirm.page is ShopPage.PURCHASE_CONFIRM
    assert confirm.confirm_point is not None


def test_readable_shop_frames_are_not_blocked():
    """反向：正常商店帧（模拟器与 PC 各一张）必须仍然可读。"""
    emulator = build_shop_refresh_observer(TEMPLATES)
    assert emulator.frame_readable(_screen("shop_bottom_live")) is True

    pc = build_shop_refresh_observer(TemplateDir(TEMPLATES, "pc"))
    bgr = cv2.imread(
        str(PC_FIXTURES / "secret_shop_page_pc_20261104_072013.png"),
        cv2.IMREAD_COLOR,
    )
    assert bgr is not None
    assert pc.frame_readable(cv2.cvtColor(bgr, cv2.COLOR_BGR2RGB)) is True


def test_shared_shop_recovers_fingerprints_without_guessing_paid_refresh():
    from auto_game_unified.core.matcher import load_template

    frame = load_template(str(PC_FIXTURES / "shop_refresh_unknown_pc_live_20261106.png"))
    observations = [
        build_shop_refresh_observer(resolve_template_dir(TEMPLATES, backend)).observe(frame)
        for backend in ("emulator", "pc")
    ]
    for observed in observations:
        assert observed.page is ShopPage.SHOP
        assert observed.list_fingerprint and observed.row_fingerprints
        assert any(r.kind is ShopItemKind.COVENANT and r.buy_point is not None
                   for r in observed.rows)
        assert (observed.refresh_point is None) == (observed.refresh_price is None)
    assert observations[0].list_fingerprint == observations[1].list_fingerprint
    assert observations[0].rows == observations[1].rows

def test_real_shop_rows_keep_the_same_key_in_content_coordinates():
    from auto_game_unified.core.matcher import load_template

    cases = (
        ("emulator", FIXTURES / "mystic_row_live_20260831.png"),
        ("pc", PC_FIXTURES / "shop_refresh_unknown_pc_live_20261106.png"),
    )
    for backend, fixture in cases:
        observer = build_shop_refresh_observer(resolve_template_dir(TEMPLATES, backend))
        frame = load_template(str(fixture))
        observation = observer.observe(frame)
        assert observation.page is ShopPage.SHOP and observation.rows
        for row in observation.rows:
            _, center_y = row.item_center
            original = frame[max(140, center_y - 85):center_y + 85, 650:1500]
            gray = cv2.cvtColor(original, cv2.COLOR_RGB2GRAY)
            reduced = cv2.resize(gray, (48, 12), interpolation=cv2.INTER_AREA)
            assert row.row_key == sha1(reduced.tobytes()).hexdigest()[:12]


def test_invalid_competing_scores_never_choose_a_shop_item():
    for invalid in (float("nan"), float("inf"), float("-inf")):
        for scores in ((invalid, 0.2, 0.1), (0.99, invalid, 0.1),
                       (0.99, 0.2, invalid)):
            assert classify_item_scores(*scores) is ShopItemKind.UNKNOWN


def test_invalid_item_measurement_is_not_a_refreshable_shelf(monkeypatch):
    from auto_game_unified.core.matcher import InvalidVisualMeasurement
    from auto_game_unified.games.epic7.evidence import shop_refresh

    observer = build_shop_refresh_observer(TEMPLATES)
    frame = _screen("shop_top_live")
    assert observer.observe(frame).page is ShopPage.SHOP
    observer._peaks_key = None

    def invalid(*args, **kwargs):
        raise InvalidVisualMeasurement("Nonfinite competing-template measurement")

    monkeypatch.setattr(shop_refresh, "scan_competing_templates", invalid)
    result = observer.observe(frame)
    assert result.page is ShopPage.UNKNOWN
    assert result.rows == ()
    assert result.refresh_point is None and result.refresh_price is None
    assert result.scores == {"item_competition_invalid": -1.0}


@pytest.mark.parametrize("content_pixels", [False, True], ids=["legacy", "raw"])
@pytest.mark.parametrize(
    ("hits", "ocr_hit", "kind", "expected_page", "expected_keys"),
    [
        (
            {"shop_title", "refresh_button_3", "buy_button"},
            False,
            ShopItemKind.UNKNOWN,
            ShopPage.SHOP,
            {
                "refresh_cancel", "refresh_prompt", "purchase_cancel", "purchase_title",
                "shop_title", "refresh_button_3", "buy_button",
            },
        ),
        (
            {"refresh_prompt", "shop_title", "refresh_button_3", "buy_button"},
            False,
            ShopItemKind.UNKNOWN,
            ShopPage.UNKNOWN,
            {"refresh_cancel", "refresh_prompt", "purchase_cancel", "purchase_title"},
        ),
        (
            {"purchase_title", "shop_title", "refresh_button_3", "buy_button"},
            False,
            ShopItemKind.UNKNOWN,
            ShopPage.UNKNOWN,
            {"refresh_cancel", "refresh_prompt", "purchase_cancel", "purchase_title"},
        ),
        (
            {"refresh_cancel", "refresh_confirm", "purchase_title", "purchase_cancel", "purchase_action"},
            True,
            ShopItemKind.COVENANT,
            ShopPage.REFRESH_CONFIRM,
            {"refresh_cancel", "refresh_confirm", "refresh_prompt"},
        ),
        (
            {"purchase_cancel", "purchase_action", "covenant_price_current"},
            True,
            ShopItemKind.COVENANT,
            ShopPage.PURCHASE_CONFIRM,
            {
                "refresh_cancel", "refresh_prompt", "purchase_cancel", "purchase_action",
                "purchase_title", "covenant_price_current",
            },
        ),
        (
            {"purchase_title", "purchase_cancel", "purchase_action", "mystic_price_current"},
            False,
            ShopItemKind.COVENANT,
            ShopPage.PURCHASE_CONFIRM,
            {
                "refresh_cancel", "refresh_prompt", "purchase_cancel", "purchase_action",
                "purchase_title", "covenant_price_current",
            },
        ),
    ],
    ids=["shelf", "incomplete-refresh", "incomplete-purchase", "refresh-ocr-first", "purchase-ocr", "wrong-price"],
)
def test_observe_only_matches_anchors_needed_for_the_page(
    monkeypatch, content_pixels, hits, ocr_hit, kind, expected_page, expected_keys
):
    observer = build_shop_refresh_observer(TEMPLATES)
    calls = []
    ocr_calls = []

    def locate(_screen, key, *, content_pixels):
        calls.append((key, content_pixels))
        return Match((123, 456), 1.0) if key in hits else None

    def reference_text(*args, **kwargs):
        ocr_calls.append((args, kwargs))
        return Match((123, 456), 1.0) if ocr_hit else None

    def no_fallback(*args, **kwargs):
        pytest.fail("An incomplete modal or a validated shelf must not reach shared fallback")

    monkeypatch.setattr(observer, "_locate", locate)
    monkeypatch.setattr(observer, "_popup_kind", lambda *a, **k: kind)
    monkeypatch.setattr(observer, "_rows", lambda *a, **k: ())
    monkeypatch.setattr(observer, "frame_readable", lambda *a, **k: True)
    monkeypatch.setattr(observer, "_observe_shared_shop", no_fallback)
    monkeypatch.setattr(shop_evidence, "_reference_text", reference_text)
    screen = np.zeros((1080, 1920, 3) if content_pixels else (1132, 1982, 3), dtype=np.uint8)

    result = observer.observe(screen, content_pixels=content_pixels)

    assert result.page is expected_page
    assert len(calls) == len(expected_keys)
    assert set(calls) == {(key, content_pixels) for key in expected_keys}
    assert result.scores == {key: (1.0 if key in hits else -1.0) for key in expected_keys}
    assert bool(ocr_calls) is ocr_hit
    if expected_page is ShopPage.PURCHASE_CONFIRM:
        expected_price = PURCHASE_PRICES[kind] if "covenant_price_current" in hits else None
        assert result.purchase_price == expected_price


@pytest.mark.parametrize("content_pixels", [False, True], ids=["legacy", "raw"])
def test_shared_shop_fallback_receives_native_price_after_shelf_short_circuit(
    monkeypatch, content_pixels
):
    observer = build_shop_refresh_observer(TEMPLATES)
    calls = []
    priced_refresh = Match((250, 1000), 1.0)
    screen = np.zeros((1080, 1920, 3) if content_pixels else (1132, 1982, 3), dtype=np.uint8)

    def locate(_screen, key, *, content_pixels):
        calls.append(key)
        return priced_refresh if key == "refresh_button_3" else None

    def fallback(actual_screen, native, *, content_pixels):
        assert actual_screen is screen
        assert native is priced_refresh
        assert content_pixels == (screen.shape[0] == 1080)
        return shop_evidence.ShopObservation(page=ShopPage.UNKNOWN)

    monkeypatch.setattr(observer, "_locate", locate)
    monkeypatch.setattr(observer, "_observe_shared_shop", fallback)

    assert observer.observe(screen, content_pixels=content_pixels).page is ShopPage.UNKNOWN
    assert calls.count("refresh_button_3") == 1
    assert "buy_button" not in calls


@pytest.mark.parametrize("content_pixels", [False, True], ids=["legacy", "raw"])
def test_shop_anchors_pass_but_unreadable_shelf_checks_readability_only_once(
    monkeypatch, content_pixels,
):
    observer = build_shop_refresh_observer(TEMPLATES)
    screen = np.zeros((1080, 1920, 3) if content_pixels else (1132, 1982, 3), dtype=np.uint8)
    readability_checks = []

    def locate(_screen, key, *, content_pixels):
        assert content_pixels == (screen.shape[0] == 1080)
        return Match((123, 456), 1.0) if key in {"shop_title", "refresh_button_3", "buy_button"} else None

    def unreadable(actual_screen, *, content_pixels):
        assert actual_screen is screen
        readability_checks.append(content_pixels)
        return False

    def must_not_match(_screen, **_kwargs):
        pytest.fail("Neither native nor shared recognition may scan an unreadable shelf")

    monkeypatch.setattr(observer, "_locate", locate)
    monkeypatch.setattr(observer, "frame_readable", unreadable)
    monkeypatch.setattr(observer, "_rows", must_not_match)

    assert observer.observe(screen, content_pixels=content_pixels) == shop_evidence.ShopObservation(
        page=ShopPage.UNKNOWN,
    )
    assert readability_checks == [content_pixels]


@pytest.mark.parametrize(
    ("fixture_dir", "name", "expected"),
    [
        ("epic7_shop_refresh", "shop_top_live", "top"),
        ("epic7_shop_refresh", "shop_bottom_live", "bottom"),
        ("epic7_shop_refresh", "shop_scroll_top_live_20260914_a", "top"),
        ("epic7_shop_refresh", "shop_scroll_bottom_live_20260914_a", "bottom"),
        ("epic7_shop_refresh", "covenant_purchased_row_live_20260831", "top"),
        ("epic7_shop_refresh_pc", "secret_shop_page_pc_20261104_072013", "top"),
        ("epic7_shop_refresh", "refresh_confirm_live", None),
    ],
)
def test_shelf_layout_uses_fixed_green_button_phase_on_both_backends(
    fixture_dir, name, expected,
):
    legacy = _screen(name) if fixture_dir == "epic7_shop_refresh" else cv2.cvtColor(
        cv2.imread(str(ROOT / "tests" / "fixtures" / fixture_dir / f"{name}.png")),
        cv2.COLOR_BGR2RGB,
    )
    assert shelf_layout(legacy) == expected
    assert shelf_layout(render_view(legacy), content_pixels=True) == expected



@pytest.mark.parametrize("backend", ["emulator", "pc"])
@pytest.mark.parametrize(
    ("name", "expected"),
    [
        ("shop_top_live", "top"),
        ("shop_bottom_live", "bottom"),
        ("covenant_purchased_row_live_20260831", "top"),
        ("mystic_purchased_row_live_20260831", "bottom"),
        ("friendship_purchased_row_scrolled_live_20261111", "bottom"),
        ("refresh_confirm_live", None),
        ("shop_frame_blackout_pc_live_20261126", None),
    ],
)
def test_complete_fixed_shop_slots_on_real_archive(backend, name, expected):
    observer = build_shop_refresh_observer(resolve_template_dir(TEMPLATES, backend))
    legacy = _screen(name)
    assert observer.observe(legacy).complete_layout == expected
    assert observer.observe(render_view(legacy), content_pixels=True).complete_layout == expected


@pytest.mark.parametrize("backend", ["emulator", "pc"])
@pytest.mark.parametrize(("name", "layout"), [("shop_top_live", "top"), ("shop_bottom_live", "bottom")])
def test_complete_shop_slots_accept_sold_controls_but_reject_missing_slot(backend, name, layout):
    observer = build_shop_refresh_observer(resolve_template_dir(TEMPLATES, backend))
    raw = render_view(_screen(name)).copy()
    sold = render_view(_screen("mystic_purchased_row_live_20260831"))
    slots = shop_evidence.SHELF_SLOTS[layout]
    # Controlled construction uses only an actual 0/1 control from the archive;
    # it is a detector test, not a claim of an observed all-sold session.
    for y in slots:
        raw[y - 67:y + 14, 1590:1870] = sold[533:614, 1590:1870]
    observation = observer.observe(raw, content_pixels=True)
    assert observation.page is ShopPage.SHOP
    assert observation.complete_layout == layout
    raw[slots[-1] - 90:slots[-1] + 35, 1500:] = 0
    assert observer.observe(raw, content_pixels=True).complete_layout is None


@pytest.mark.parametrize("name", ["secret_shop_page_pc_20261104_072013", "secret_shop_page_pc_20261104_072146",
                                  "secret_shop_page_pc_20261104_072304", "shop_refresh_unknown_pc_live_20261106"])
def test_complete_slots_on_pc_actual_archive(name):
    from auto_game_unified.core.matcher import load_template

    image = load_template(str(PC_FIXTURES / f"{name}.png"))
    observer = build_shop_refresh_observer(resolve_template_dir(TEMPLATES, "pc"))
    expected = "bottom" if "unknown" in name else "top"
    assert observer.observe(render_view(image), content_pixels=True).complete_layout == expected
