# -*- coding: utf-8 -*-
"""§18C: shared-PC offline reproductions for fail-closed spending gates.

The tests deliberately use the normal shared resolver.  They never install a
PC overlay template, relax a threshold, or write diagnostics/images.
"""

from pathlib import Path

import cv2
import numpy as np
import pytest

from auto_game_unified.core import matcher
from auto_game_unified.core.runtime import Runtime
from auto_game_unified.games.epic7.arena import (
    ArenaState,
    ArenaStateMachine,
    TicketExhausted,
    build_templates as build_arena_templates,
)
from auto_game_unified.games.epic7.evidence.shop_refresh import (
    PURCHASE_PRICES,
    REGIONS as SHOP_REGIONS,
    ShopItemKind,
    ShopPage,
    ShopRefreshObserver,
    build_shop_refresh_observer,
    same_shop_row,
)
from auto_game_unified.games.epic7.hero_synthesis import (
    HeroSynthState,
    HeroSynthStateMachine,
    build_hero_templates,
)
from auto_game_unified.games.epic7.labyrinth_stone import LabyrinthStoneState
from auto_game_unified.games.epic7.modes import get_mode
from auto_game_unified.games.epic7.shop_refresh import ShopRefreshRunner
from auto_game_unified.games.epic7.template_paths import resolve_template_dir


ROOT = Path(__file__).resolve().parents[1]
TEMPLATES = ROOT / "games" / "epic7" / "templates"
SHOP_FIXTURES = ROOT / "tests" / "fixtures" / "epic7_shop_refresh"
HERO_FIXTURES = ROOT / "tests" / "fixtures" / "epic7_hero"
HERO_PC_FIXTURES = ROOT / "tests" / "fixtures" / "epic7_hero_pc"
ARENA_FIXTURES = ROOT / "tests" / "fixtures" / "epic7_arena"
LABYRINTH_FIXTURES = ROOT / "tests" / "fixtures" / "epic7_labyrinth_stone"
BACKENDS = ("emulator", "pc")


def _rgb(path: Path) -> np.ndarray:
    bgr = cv2.imread(str(path), cv2.IMREAD_COLOR)
    assert bgr is not None, f"missing fixture: {path}"
    return cv2.cvtColor(bgr, cv2.COLOR_BGR2RGB)


def _shop_frame(name: str) -> np.ndarray:
    return _rgb(SHOP_FIXTURES / f"{name}.png")


def _shop_template(name: str) -> np.ndarray:
    return _rgb(TEMPLATES / "shop_refresh" / f"{name}.png")


def _arena_frame(name: str) -> np.ndarray:
    screen = _rgb(ARENA_FIXTURES / name)
    assert screen.shape == (1080,1920,3), name
    return screen


@pytest.fixture(autouse=True)
def template_reads(monkeypatch):
    """Clear warm caches and record every production template image read."""
    template_root = TEMPLATES.resolve()
    matcher._TEMPLATE_CACHE.clear()
    matcher._MATCH_CACHE.clear()
    reads: list[Path] = []
    previous_imread = cv2.imread

    def tracked_imread(filename, *args, **kwargs):
        try:
            path = Path(filename).resolve()
        except TypeError:
            path = None
        if path is not None and path.is_relative_to(template_root):
            reads.append(path.relative_to(template_root))
        return previous_imread(filename, *args, **kwargs)

    monkeypatch.setattr(cv2, "imread", tracked_imread)
    yield reads
    overlay_reads = [
        path for path in reads if "pc" in {part.casefold() for part in path.parts}
    ]
    assert overlay_reads == [], f"shared resolver read PC overlays: {overlay_reads}"


@pytest.fixture(params=BACKENDS)
def backend(request):
    return request.param


@pytest.fixture
def template_root(backend):
    root = resolve_template_dir(TEMPLATES, backend)
    assert root.backend == backend
    assert root.render_compensation is (backend == "pc")
    return root


class _Clock:
    def __init__(self) -> None:
        self.value = 0.0

    def now(self) -> float:
        return self.value

    def sleep(self, seconds: float) -> None:
        self.value += seconds


class _Replay:
    def __init__(self, frames: list[np.ndarray]) -> None:
        self._frames = iter(frames)
        self._last: np.ndarray | None = None
        self.captures = 0

    def capture(self) -> np.ndarray:
        self.captures += 1
        try:
            self._last = next(self._frames)
        except StopIteration:
            assert self._last is not None, "replay has no frames"
        return self._last


def _runtime(frames: list[np.ndarray]):
    replay = _Replay(frames)
    clock = _Clock()
    clicks: list[tuple[tuple[int, int], str]] = []
    backend_clicks: list[tuple[int, int]] = []
    swipes: list[tuple[tuple[int, int], tuple[int, int], int]] = []
    logs: list[str] = []
    runtime = Runtime(
        replay.capture,
        lambda point: backend_clicks.append(point),
        swipe=lambda start, end, duration: swipes.append((start, end, duration)),
        emit=logs.append,
        monotonic=clock.now,
    )
    original_click = runtime.click

    def named_click(point: tuple[int, int], action: str) -> None:
        clicks.append((point, action))
        original_click(point, action)

    runtime.click = named_click
    return runtime, replay, clock, clicks, backend_clicks, swipes, logs


def _shop_machine(root):
    spec = get_mode("shop_refresh")
    machine = spec.build_machine(root, spec.default_state)
    assert isinstance(machine.observer, ShopRefreshObserver)
    assert spec.runner_type is ShopRefreshRunner
    return spec, machine


def _target_row(observation, kind: ShopItemKind):
    rows = [row for row in observation.rows if row.kind is kind]
    assert len(rows) == 1, rows
    return rows[0]


def _put_covenant_on_top_row() -> np.ndarray:
    screen = _shop_frame("shop_top_live").copy()
    covenant = _shop_template("covenant_candidate")
    height, width = covenant.shape[:2]
    # Explicit synthetic candidate at the audited original physical row center.
    x, y = 842, 368
    screen[y : y + height, x : x + width] = covenant
    return screen


def test_shared_pc_shop_refresh_opens_the_gate_but_still_reads_only_shared(template_reads):
    """2026-12-01：闸门改为「按当场证据判定」，PC 不再被拦在抓帧之前。

    仍然守住的原性质：PC 正常入口一张 ``pc/`` 图都不读；能不能买由购买事务里
    的四道校验决定（确认页 + 商品类型 + 报价 + 确认点），不再由「共享素材」标记决定。
    """
    spec, machine = _shop_machine(resolve_template_dir(TEMPLATES, "pc"))
    observer = machine.observer
    assert observer.render_compensation is True
    assert observer.live_transactions_verified is True

    assert template_reads, "template read tracking did not observe production reads"
    assert all(
        "pc" not in {part.casefold() for part in path.parts}
        for path in template_reads
    )


@pytest.mark.parametrize(
    ("kind", "price"),
    [
        (ShopItemKind.COVENANT, PURCHASE_PRICES[ShopItemKind.COVENANT]),
        (ShopItemKind.MYSTIC, PURCHASE_PRICES[ShopItemKind.MYSTIC]),
    ],
    ids=["covenant", "mystic"],
)
def test_shop_real_frames_prove_row_quote_and_receipt(
    template_root, backend, kind, price
):
    observer = build_shop_refresh_observer(template_root)
    prefix = kind.value
    source = observer.observe(_shop_frame(f"{prefix}_row_live_20260831"))
    row = _target_row(source, kind)

    assert source.page is ShopPage.SHOP
    assert row.buy_point is not None
    assert same_shop_row(row.item_center[1], row.buy_point[1])
    assert row.sold_out is False

    popup = observer.observe(
        _shop_frame(f"{prefix}_purchase_confirm_live_20260831")
    )
    if backend == "pc":
        # 2026-12-01：共享模式下货架页仍走共享判据，确认框退回完整判据后要能认出。
        assert observer.render_compensation is True
        assert observer.live_transactions_verified is True
        assert popup.page is ShopPage.PURCHASE_CONFIRM
        assert popup.purchase_kind is kind
        assert popup.purchase_price == price
        assert popup.confirm_point is not None
    else:
        assert observer.live_transactions_verified is True
        assert popup.page is ShopPage.PURCHASE_CONFIRM
        assert popup.purchase_kind is kind
        assert popup.purchase_price == price
        assert popup.confirm_point is not None
        assert popup.cancel_point is not None

    receipt = observer.observe(_shop_frame(f"{prefix}_purchased_row_live_20260831"))
    receipt_row = _target_row(receipt, kind)
    assert receipt.page is ShopPage.SHOP
    assert receipt_row.sold_out is True
    assert receipt_row.buy_point is None


def test_shop_same_row_button_is_bound_to_the_item(template_root):
    observer = build_shop_refresh_observer(template_root)
    observation = observer.observe(_put_covenant_on_top_row())
    row = _target_row(observation, ShopItemKind.COVENANT)

    assert row.buy_point is not None
    assert same_shop_row(row.item_center[1], row.buy_point[1])
    assert row.item_center == (912, 424)
    assert row.buy_point == (1729, 464)


def test_shop_adjacent_row_button_is_not_actionable(template_root):
    observer = build_shop_refresh_observer(template_root)
    screen = _put_covenant_on_top_row()
    screen[328:523, 1540:1920] = 0

    row = _target_row(observer.observe(screen), ShopItemKind.COVENANT)

    assert row.item_center == (912, 424)
    assert row.buy_point is None
    assert row.sold_out is False


def test_shop_wrong_confirmation_type_is_rejected(template_root, backend):
    observer = build_shop_refresh_observer(template_root)
    source = observer.observe(_shop_frame("covenant_row_live_20260831"))
    row = _target_row(source, ShopItemKind.COVENANT)
    machine = get_mode("shop_refresh").build_machine(
        template_root, get_mode("shop_refresh").default_state
    )
    machine.begin_purchase(row)
    popup = observer.observe(_shop_frame("purchase_confirm_other_live"))

    if backend == "pc":
        # 2026-12-01：共享模式也走完整判据，行为与模拟器一致；拒绝由下面的
        # ``validate_purchase_popup`` 负责（类型 OTHER、报价为空 ⇒ 不提交）。
        assert popup.page is ShopPage.PURCHASE_CONFIRM
        assert popup.purchase_kind is ShopItemKind.OTHER
    else:
        assert popup.page is ShopPage.PURCHASE_CONFIRM
        assert popup.purchase_kind is ShopItemKind.OTHER
    assert popup.purchase_price is None
    assert not machine.validate_purchase_popup(
        popup.purchase_kind, popup.purchase_price
    )


def test_shop_unclear_quote_is_rejected(template_root):
    observer = build_shop_refresh_observer(template_root)
    source = observer.observe(_shop_frame("covenant_row_live_20260831"))
    row = _target_row(source, ShopItemKind.COVENANT)
    machine = get_mode("shop_refresh").build_machine(
        template_root, get_mode("shop_refresh").default_state
    )
    machine.begin_purchase(row)
    unclear = _shop_frame("covenant_purchase_confirm_live_20260831").copy()
    x, y, width, height = SHOP_REGIONS["covenant_price_current"]
    unclear[y : y + height, x : x + width] = 0
    popup = observer.observe(unclear)

    assert popup.purchase_price is None
    assert popup.confirm_point is None
    assert not machine.validate_purchase_popup(
        popup.purchase_kind, popup.purchase_price
    )


@pytest.mark.parametrize(
    ("kind", "price"),
    [
        (ShopItemKind.COVENANT, PURCHASE_PRICES[ShopItemKind.COVENANT]),
        (ShopItemKind.MYSTIC, PURCHASE_PRICES[ShopItemKind.MYSTIC]),
    ],
    ids=["covenant", "mystic"],
)
def test_shop_real_runner_debits_only_after_sold_receipt(kind, price):
    spec, machine = _shop_machine(resolve_template_dir(TEMPLATES, "emulator"))
    observer = machine.observer
    prefix = kind.value
    source_screen = _shop_frame(f"{prefix}_row_live_20260831")
    popup_screen = _shop_frame(f"{prefix}_purchase_confirm_live_20260831")
    receipt_screen = _shop_frame(f"{prefix}_purchased_row_live_20260831")
    source = observer.observe(source_screen)
    row = _target_row(source, kind)
    runtime, _replay, clock, clicks, backend_clicks, _swipes, _logs = _runtime(
        [source_screen, popup_screen, popup_screen, receipt_screen, receipt_screen]
    )
    # The real runner enters on the current admitted shelf frame. Simulate the
    # same capture here, never create input permission from a detached ndarray.
    assert runtime.capture() is source_screen
    original_click = runtime.click

    def verify_not_debited(point, action):
        assert machine.stats.initial_covenant == machine.stats.initial_mystic == 0
        assert machine.stats.covenant_gold == machine.stats.mystic_gold == 0
        original_click(point, action)

    runtime.click = verify_not_debited
    runner = spec.runner_type(
        machine,
        runtime,
        observer=observer,
        sleep=clock.sleep,
        poll_seconds=0.01,
        transaction_timeout=0.2,
    )

    runner._purchase_transaction(row, source, source_screen=source_screen)

    assert [action for _point, action in clicks] == [
        "open_purchase_confirm",
        "confirm_purchase",
    ]
    assert len(backend_clicks) == 2
    if kind is ShopItemKind.COVENANT:
        assert machine.stats.initial_covenant == 1
        assert machine.stats.covenant_gold == price
    else:
        assert machine.stats.initial_mystic == 1
        assert machine.stats.mystic_gold == price


def test_shop_unclear_receipt_never_repeats_confirmation():
    spec, machine = _shop_machine(resolve_template_dir(TEMPLATES, "emulator"))
    observer = machine.observer
    source_screen = _shop_frame("covenant_row_live_20260831")
    popup_screen = _shop_frame("covenant_purchase_confirm_live_20260831")
    source = observer.observe(source_screen)
    row = _target_row(source, ShopItemKind.COVENANT)
    runtime, _replay, clock, clicks, _backend_clicks, _swipes, _logs = _runtime(
        [source_screen, popup_screen, popup_screen] + [source_screen] * 40
    )
    assert runtime.capture() is source_screen
    runner = spec.runner_type(
        machine,
        runtime,
        observer=observer,
        sleep=clock.sleep,
        poll_seconds=0.01,
        transaction_timeout=0.05,
    )

    with pytest.raises(RuntimeError, match="购买结果待确认：未取得购买回执"):
        runner._purchase_transaction(row, source, source_screen=source_screen)

    actions = [action for _point, action in clicks]
    assert actions.count("confirm_purchase") == 1
    assert actions.count("open_purchase_confirm") == 1
    assert machine.stats.initial_covenant == 0
    assert machine.stats.covenant_gold == 0


def test_hero_sss_is_skipped_or_shared_pc_fails_closed(template_root, backend):
    """共享 PC 必须在**生产装配路径**上失败关闭，而不是「先跑起来再判」。

    2026-12-01 复验发现旧写法是假的：它直接 ``HeroSynthStateMachine(build_hero_templates(...))``，
    而生产入口 ``modes._build_hero_synthesis`` 当时会把 ``render_compensation`` 抹成普通 ``Path``，
    于是缺 ``rating_sss_list`` 也照样装得起来 —— 列表页上的 SSS 英雄会落到
    「按钮饱和度 ⇒ 非 SSS」被当材料合掉。现在两边必须是同一条路。
    """
    if backend == "pc":
        # 2026-12-01：PC 改用共享徽章判据。满 SSS 必须认成 SSS，普通英雄可合成。
        machine = get_mode("hero_synthesis").build_machine(
            template_root, HeroSynthState.HERO_LIST.value
        )
        from auto_game_unified.games.epic7.hero_vision import SafetyClass

        assert machine._classify_current_hero(
            _rgb(HERO_FIXTURES / "list_grey_3s.png")
        ) is SafetyClass.SSS
        assert machine._classify_current_hero(
            _rgb(HERO_FIXTURES / "list_reddot.png")
        ) is SafetyClass.NON_SSS
        return

    machine = HeroSynthStateMachine(build_hero_templates(template_root))
    machine.filter_verified = True
    action = machine.next_action(_rgb(HERO_FIXTURES / "list_grey_3s.png"))

    assert action is not None
    assert action.name.startswith("next_card_")
    assert "当前英雄为SSS，跳过" in action.reason
    assert action.name not in {"confirm_synthesis", "confirm_transmit"}


def test_hero_maximum_imprint_has_no_dangerous_shared_action(template_root, backend):
    from auto_game_unified.games.epic7.hero_vision import SafetyClass

    frame = _rgb(HERO_PC_FIXTURES / "imprint_max_level_pc_live_20261108.png")
    machine = get_mode("hero_synthesis").build_machine(
        template_root, HeroSynthState.HERO_LIST.value
    )
    assert machine.templates.imprint_max_level_notice is None
    assert machine._classify_current_hero(frame) is SafetyClass.UNKNOWN
    assert machine._imprint_max_level_notice_present(frame)
    machine.state = HeroSynthState.IMPRINT_ADD
    machine.filter_verified = True
    action = machine.next_action(frame)
    assert action is not None
    assert action.name == "back_to_list"
    assert action.source_page == "刻印加材料"
    assert action.target_pages == ("英雄列表",)
    # The same back action is not allowed without the exact maximum-level notice.
    negative = frame.copy()
    x, y, w, h = machine._MAX_LEVEL_NOTICE_REGION
    negative[y:y + h, x:x + w] = 0
    assert not machine._imprint_max_level_notice_present(negative)
    assert not machine._imprint_max_level_notice_present(
        _rgb(HERO_PC_FIXTURES / "imprint_page_no_reddot_pc_20261108.png")
    )


def test_hero_rating_separates_same_name_pc_cards(template_root, backend):
    from auto_game_unified.games.epic7.hero_vision import SafetyClass

    maximum = _rgb(HERO_PC_FIXTURES / "list_sss_pc_live_20261201.png")
    ordinary = _rgb(HERO_PC_FIXTURES / "list_same_name_non_sss_pc_live_20261201.png")
    machine = get_mode("hero_synthesis").build_machine(
        template_root, HeroSynthState.HERO_LIST.value
    )
    machine.filter_verified = True

    with matcher.matching_backend(backend):
        assert machine._hero_identity_fingerprint(maximum) == machine._hero_identity_fingerprint(ordinary)
        assert machine._classify_current_hero(maximum) is SafetyClass.SSS
        assert machine._classify_current_hero(ordinary) is SafetyClass.NON_SSS
        action = machine.next_action(maximum)

    assert action is not None and action.name.startswith("next_card_")
    assert "当前英雄为SSS，跳过" in action.reason


@pytest.mark.parametrize("name", ("list_reddot_pc_live_20261108.png",
                                 "list_reddot_pc_switch_20261108.png"))
def test_shared_clipped_hero_red_dot_is_not_missed(template_root, backend, name):
    machine = get_mode("hero_synthesis").build_machine(
        template_root, HeroSynthState.HERO_LIST.value
    )
    frame = _rgb(HERO_PC_FIXTURES / name)
    assert machine._red_dot_present(frame)
    for filename in ("list_no_reddot.png", "list_grey_3s.png",
                     "live_equipment_subpage_20260825.png"):
        assert not machine._red_dot_present(_rgb(HERO_FIXTURES / filename)), filename


def test_filter_overlay_with_background_badge_never_authorizes_hero_action(template_root, backend):
    # A filter overlay may leave a genuine red badge visible beneath it.
    # The negative contract is action-level: only filter navigation is permitted.
    machine = get_mode("hero_synthesis").build_machine(
        template_root, HeroSynthState.HERO_LIST.value
    )
    machine.filter_verified = True
    action = machine.next_action(_rgb(HERO_FIXTURES / "filter_open.png"))
    assert action is not None and action.name in {
        "select_star3",
        "select_grade_sort",
        "set_grade_sort_desc",
        "close_filter",
    }


def test_clipped_badge_does_not_override_sss_or_star_safety(template_root, backend):
    machine = get_mode("hero_synthesis").build_machine(
        template_root, HeroSynthState.HERO_LIST.value
    )
    machine.filter_verified = True
    frame = _rgb(HERO_FIXTURES / "list_grey_3s_reddot.png")
    assert machine._red_dot_present(frame)
    action = machine.next_action(frame)
    assert action is not None and action.name.startswith("next_card_")


def test_arena_skystone_flag_purchase_fails_closed(template_root):
    machine = ArenaStateMachine(
        build_arena_templates(template_root), initial_state=ArenaState.TEAM
    )
    machine.ticket_mode = "skystone"
    machine.max_skystone_purchases = 1
    machine.skystone_purchase_count = 0
    assert machine.templates.skystone_ticket_offer is None
    runtime, _replay, _clock, clicks, _backend_clicks, _swipes, _logs = _runtime(
        [_arena_frame("friendship_ticket_offer_live_20260826.png")]
    )

    with pytest.raises(
        TicketExhausted, match="已开启天空石购旗，但缺少右侧报价的画面证据"
    ):
        action = machine.next_action(runtime.capture())
        if action is not None:
            runtime.click(action.point, action.name)

    assert clicks == []
    assert machine.skystone_purchase_count == 0


@pytest.mark.parametrize(
    ("fixture", "expected_state", "expected_action", "reason"),
    [
        (
            "teleport_confirm.png",
            LabyrinthStoneState.TELEPORT_CONFIRM,
            "cancel-teleport",
            "无传送授权记录",
        ),
        (
            "buy_confirm.png",
            LabyrinthStoneState.BUY_CONFIRM,
            "cancel-buy",
            "无购买授权记录",
        ),
    ],
    ids=["teleport", "purchase"],
)
def test_labyrinth_unarmed_dialog_only_cancels(
    template_root, fixture, expected_state, expected_action, reason
):
    spec = get_mode("labyrinth_stone")
    machine = spec.build_machine(template_root, spec.default_state)
    machine.entered = True
    machine.teleport_armed = False
    machine.buy_armed = False
    frame = _rgb(LABYRINTH_FIXTURES / fixture)
    assert machine.observe_page(frame) is expected_state
    action = machine.next_action(frame)
    assert action is not None
    assert action.name == expected_action
    assert action.reason == f"{reason}，按取消（中心={action.point}）"

    runtime, _replay, _clock, clicks, backend_clicks, _swipes, _logs = _runtime(
        [frame]
    )
    np.testing.assert_array_equal(runtime.capture(), frame)
    runtime.click(action.point, action.name)

    assert [name for _point, name in clicks] == [expected_action]
    assert len(backend_clicks) == 1
    assert machine.teleported is False
    assert machine.bought == 0


@pytest.mark.parametrize("score", (None, float("nan"), float("inf"), float("-inf")))
def test_missing_or_invalid_hero_rating_cannot_authorize_material_action(
    template_root, backend, monkeypatch, score
):
    from auto_game_unified.games.epic7.hero_vision import SafetyClass

    machine = get_mode("hero_synthesis").build_machine(
        template_root, HeroSynthState.HERO_LIST.value
    )
    machine.filter_verified = True
    frame = _rgb(HERO_FIXTURES / "list_reddot.png")
    assert machine._classify_current_hero(frame) is SafetyClass.NON_SSS
    monkeypatch.setattr(machine, "_rating_score", lambda _screen: score)
    assert machine._classify_current_hero(frame) is SafetyClass.UNKNOWN
    assert machine.next_action(frame) is None
    assert machine.next_action(frame) is None


def test_missing_rating_match_is_not_a_zero_score(template_root, monkeypatch):
    from auto_game_unified.games.epic7 import hero_vision

    machine = HeroSynthStateMachine(build_hero_templates(template_root))
    monkeypatch.setattr(hero_vision, "measure_template_score", lambda *args, **kwargs: None)
    assert machine._rating_score(_rgb(HERO_FIXTURES / "list_reddot.png")) is None
