from dataclasses import replace
from pathlib import Path

import cv2
import numpy as np
import pytest

from auto_game_unified.core import frame_geometry
from auto_game_unified.core.runtime import ManualStop, Runtime
from auto_game_unified.games.epic7 import shop_refresh as shop_refresh_module
from auto_game_unified.games.epic7.evidence.shop_refresh import (
    ShopItemKind,
    ShopObservation,
    ShopPage,
    ShopRowObservation,
    SHOP_LIST_CONTENT_REGION,
    build_shop_refresh_observer,
    raw_list_fingerprint,
)
from auto_game_unified.games.epic7.shop_refresh import (
    COVENANT_PRICE,
    FRIENDSHIP_PURCHASE_LIMIT,
    MYSTIC_PRICE,
    ShopPhase,
    ShopRefreshRunner,
    ShopRefreshStateMachine,
    ShopRunStats,
)


ROOT = Path(__file__).resolve().parents[1]
TEMPLATES = ROOT / "games" / "epic7" / "templates"
FIXTURES = ROOT / "tests" / "fixtures" / "epic7_shop_refresh"


def _fixture(name: str) -> np.ndarray:
    bgr = cv2.imread(str(FIXTURES / f"{name}.png"), cv2.IMREAD_COLOR)
    assert bgr is not None
    return cv2.cvtColor(bgr, cv2.COLOR_BGR2RGB)


def _row(kind: ShopItemKind, row_key: str = "row-a", y: int = 300) -> ShopRowObservation:
    return ShopRowObservation(
        kind=kind,
        item_center=(850, y),
        buy_point=(1770, y),
        item_score=0.92,
        alternate_score=0.20,
        row_key=row_key,
    )


def _frame(value: int) -> np.ndarray:
    # Synthetic, constant RGB frames model receipt timing without faking a live screenshot.
    return np.full((1080, 1920, 3), value, dtype=np.uint8)


class _Clock:
    def __init__(self) -> None:
        self.value = 0.0

    def now(self) -> float:
        return self.value

    def sleep(self, seconds: float) -> None:
        self.value += seconds


class _Observer:
    def __init__(
        self,
        observations: dict[int, ShopObservation],
        *,
        live_transactions_verified: bool = True,
    ) -> None:
        self.observations = observations
        self.live_transactions_verified = live_transactions_verified

    def observe(self, screen: np.ndarray) -> ShopObservation:
        return self.observations[int(screen[0, 0, 0])]


class _NativeRuntime(Runtime):
    """Feed an explicit source through the actual capture contract before direct transaction tests."""

    def __init__(self, capture, click, **kwargs):
        self.source_frame = None

        def next_frame():
            if self.source_frame is not None:
                frame = self.source_frame
                self.source_frame = None
                return frame
            return capture()

        super().__init__(next_frame, click, raw_landscape_capture=True,
                         landscape_input_is_content=True, **kwargs)

    def prime(self, frame):
        self.source_frame = frame
        assert self.capture() is frame
        return frame


def _runtime(
    screens: list[np.ndarray],
    *,
    clock: _Clock,
    clicks: list[tuple[tuple[int, int], str]],
    swipes: list[tuple[tuple[int, int], tuple[int, int], int]],
    logs: list[str],
    raw_landscape_capture: bool = True,
    landscape_input_is_content: bool = True,
) -> Runtime:
    assert raw_landscape_capture and landscape_input_is_content
    frames = iter(screens)
    runtime = _NativeRuntime(
        lambda: next(frames),
        lambda point: clicks.append((point, "backend")),
        swipe=lambda start, end, duration: swipes.append((start, end, duration)),
        emit=logs.append,
        monotonic=clock.now,
    )
    original_click = runtime.click

    def named_click(point: tuple[int, int], action: str, **kwargs) -> None:
        clicks.append((point, action))
        original_click(point, action, **kwargs)

    runtime.click = named_click
    return runtime


def test_initial_purchases_do_not_enter_paid_hit_rate():
    stats = ShopRunStats(target_refreshes=2)

    stats.commit_purchase(ShopItemKind.COVENANT)

    assert stats.initial_covenant == 1
    assert stats.paid_covenant == 0
    assert stats.covenant_hit_rate == 0.0
    assert stats.covenant_gold == COVENANT_PRICE


def test_shop_stability_signature_does_not_use_exact_animated_fingerprint():
    first = ShopObservation(page=ShopPage.SHOP, layout="top", complete_layout="top", list_fingerprint="0000000000000000")
    second = ShopObservation(page=ShopPage.SHOP, layout="top", complete_layout="top", list_fingerprint="0000000000000003")

    assert (
        ShopRefreshRunner._observation_signature(first)
        == ShopRefreshRunner._observation_signature(second)
    )


def test_paid_covenant_and_mystic_are_counted_separately():
    stats = ShopRunStats(target_refreshes=2)
    stats.commit_refresh()

    stats.commit_purchase(ShopItemKind.COVENANT)
    stats.commit_purchase(ShopItemKind.MYSTIC)

    assert (stats.paid_covenant, stats.paid_mystic) == (1, 1)
    assert stats.covenant_hit_rate == 1.0
    assert stats.mystic_hit_rate == 1.0
    assert (stats.covenant_gold, stats.mystic_gold) == (
        COVENANT_PRICE,
        MYSTIC_PRICE,
    )
    assert stats.total_gold == COVENANT_PRICE + MYSTIC_PRICE
    assert stats.skystone_spent == 3


def test_same_paid_batch_can_count_two_same_type_purchases():
    stats = ShopRunStats(target_refreshes=1)
    stats.commit_refresh()

    stats.commit_purchase(ShopItemKind.COVENANT)
    stats.commit_purchase(ShopItemKind.COVENANT)

    assert stats.paid_covenant == 2
    assert stats.covenant_hit_rate == 2.0


def test_refresh_is_committed_only_after_business_completion():
    machine = ShopRefreshStateMachine(target_refreshes=1)
    machine.complete_top_scan()
    machine.complete_scroll()
    machine.complete_bottom_scan()

    machine.begin_refresh(source_price=3, source_fingerprint="old-list")

    assert machine.stats.completed_refreshes == 0
    assert machine.phase is ShopPhase.WAIT_REFRESH_CONFIRM
    machine.mark_refresh_confirm_clicked()
    assert machine.stats.completed_refreshes == 0
    machine.complete_refresh()
    assert machine.stats.completed_refreshes == 1
    assert machine.phase is ShopPhase.SCAN_TOP


def test_last_refreshed_batch_is_scanned_before_completion():
    machine = ShopRefreshStateMachine(target_refreshes=1)
    machine.complete_top_scan()
    machine.complete_scroll()
    machine.complete_bottom_scan()
    machine.begin_refresh(source_price=3, source_fingerprint="old-list")
    machine.mark_refresh_confirm_clicked()
    machine.complete_refresh()

    assert machine.phase is ShopPhase.SCAN_TOP
    machine.complete_top_scan()
    machine.complete_scroll()
    machine.complete_bottom_scan()

    assert machine.phase is ShopPhase.COMPLETE
    assert machine.stats.completed_refreshes == 1


def test_purchase_popup_must_match_pending_item_and_price():
    machine = ShopRefreshStateMachine(target_refreshes=1)
    machine.begin_purchase(_row(ShopItemKind.COVENANT))

    assert machine.validate_purchase_popup(ShopItemKind.COVENANT, COVENANT_PRICE)
    assert not machine.validate_purchase_popup(ShopItemKind.MYSTIC, MYSTIC_PRICE)
    assert not machine.validate_purchase_popup(ShopItemKind.COVENANT, MYSTIC_PRICE)


def test_open_purchase_retry_requires_original_row_to_remain():
    machine = ShopRefreshStateMachine(target_refreshes=1)
    original = _row(ShopItemKind.COVENANT, "row-a")
    machine.begin_purchase(original)

    assert machine.can_retry_open_purchase(original)
    # 光效/动画会改写逐像素哈希，同一行必须仍认作同一行，否则补点预算会被永久锁死。
    assert machine.can_retry_open_purchase(_row(ShopItemKind.COVENANT, "row-b"))
    assert not machine.can_retry_open_purchase(
        _row(ShopItemKind.COVENANT, "row-b", y=734)
    )
    assert not machine.can_retry_open_purchase(
        _row(ShopItemKind.MYSTIC, "row-b")
    )


def test_purchase_confirm_latch_can_only_be_armed_once():
    machine = ShopRefreshStateMachine(target_refreshes=1)
    machine.begin_purchase(_row(ShopItemKind.MYSTIC))

    assert machine.mark_purchase_confirm_clicked()
    assert not machine.mark_purchase_confirm_clicked()


def test_popup_exit_without_target_disappearance_does_not_commit():
    machine = ShopRefreshStateMachine(target_refreshes=1)
    machine.begin_purchase(_row(ShopItemKind.COVENANT))
    machine.mark_purchase_confirm_clicked()

    assert not machine.complete_purchase(target_row_still_visible=True)
    assert machine.stats.initial_covenant == 0
    assert machine.phase is ShopPhase.WAIT_PURCHASE_RESULT


def test_purchase_commits_only_after_target_disappears():
    machine = ShopRefreshStateMachine(target_refreshes=1)
    machine.begin_purchase(_row(ShopItemKind.MYSTIC))
    machine.mark_purchase_confirm_clicked()

    assert machine.complete_purchase(target_row_still_visible=False)

    assert machine.stats.initial_mystic == 1
    assert machine.phase is ShopPhase.SCAN_TOP


def test_refresh_confirm_latch_can_only_be_armed_once():
    machine = ShopRefreshStateMachine(target_refreshes=1)
    machine.complete_top_scan()
    machine.complete_scroll()
    machine.complete_bottom_scan()
    machine.begin_refresh(source_price=3, source_fingerprint="old-list")

    assert machine.mark_refresh_confirm_clicked()
    assert not machine.mark_refresh_confirm_clicked()


def test_refresh_popup_cannot_be_confirmed_without_price_three_source():
    machine = ShopRefreshStateMachine(target_refreshes=1)
    machine.complete_top_scan()
    machine.complete_scroll()
    machine.complete_bottom_scan()

    machine.begin_refresh(source_price=None, source_fingerprint="old-list")

    assert not machine.can_confirm_refresh


def test_stop_reason_is_preserved_for_summary():
    machine = ShopRefreshStateMachine(target_refreshes=5)

    machine.stop("金币不足")

    assert machine.phase is ShopPhase.STOPPED
    assert machine.stats.stop_reason == "金币不足"
    assert "金币不足" in machine.stats.summary()


def test_bookmark_note_adds_initial_and_refreshed_purchases():
    """结算里「买到几张」要把开局那批和刷新后买的加起来，不能只报一半。"""
    stats = ShopRunStats(
        target_refreshes=2,
        initial_covenant=2, paid_covenant=1,
        initial_mystic=1, paid_mystic=1,
    )

    # 汇总包括三类商品数量、刷新次数和天空石花费。
    assert stats.bookmark_note() == "购入 5 件（誓约 3 / 神秘 2 / 友情 0）｜刷新 0 次｜钻石 0｜金币 0"


def test_bookmark_note_when_nothing_was_bought():
    stats = ShopRunStats(target_refreshes=0)

    assert stats.bookmark_note() == "本轮未购入｜刷新 0 次｜钻石 0｜金币 0"


def test_bookmark_note_reports_costs_and_paid_hit_rates():
    """初始货架不计入付费刷新命中率，但保留其购买花费。"""
    stats = ShopRunStats(
        target_refreshes=2,
        initial_covenant=1,
        paid_covenant=1,
        paid_mystic=2,
        covenant_gold=COVENANT_PRICE * 2,
        mystic_gold=MYSTIC_PRICE * 2,
        completed_refreshes=2,
    )

    note = stats.bookmark_note()

    assert f"金币 {stats.total_gold:,}" in note
    assert f"钻石 {stats.skystone_spent}" in note and "刷新 2 次" in note
    assert "誓约命中率 50.00%" in note and "神秘命中率 100.00%" in note


def test_route_note_stays_empty_on_a_dry_run():
    """干跑没碰游戏，结算里不该冒出「这轮没买到书签」这种假消息。"""
    from types import SimpleNamespace

    runner = object.__new__(ShopRefreshRunner)
    runner.runtime = SimpleNamespace(dry_run=True)

    assert runner.route_note() == ""


@pytest.mark.parametrize("terminal_page", [ShopPage.SHOP, ShopPage.UNKNOWN])
def test_scroll_low_motion_does_not_accept_hash_or_skip_terminal_review(terminal_page):
    machine = ShopRefreshStateMachine(1)
    machine.complete_top_scan()
    top = ShopObservation(page=ShopPage.SHOP, layout="top", complete_layout="top", list_fingerprint="0" * 16)
    apparent_bottom = ShopObservation(page=ShopPage.SHOP, layout="top", complete_layout="top", list_fingerprint="f" * 16)
    terminal = ShopObservation(page=terminal_page, list_fingerprint=top.list_fingerprint)
    swipes, seen = [], []
    clock = _Clock()

    class CountedObserver(_Observer):
        def observe(self, screen):
            seen.append(int(screen[0, 0, 0]))
            return super().observe(screen)

    runner = ShopRefreshRunner(
        machine,
        _runtime(
            [_frame(9), _frame(11)] * 2, clock=clock, clicks=[], swipes=swipes, logs=[],
        ),
        observer=CountedObserver({9: apparent_bottom, 11: terminal}),
        sleep=clock.sleep,
        poll_seconds=.1,
        transaction_timeout=.2,
    )
    with pytest.raises(RuntimeError, match="滚动到底部结果不明确"):
        runner._scroll_to_bottom(runner.runtime.prime(_frame(10)), top)
    # 旧行为在首轮未动后自动补拖第二次；没有新证据的重拖已禁止。
    assert len(swipes) == 1
    assert seen == [11]
    assert machine.phase is ShopPhase.STOPPED


@pytest.mark.parametrize("dropped_input", [False, True])
def test_purchase_transaction_retries_only_if_needed_and_commits_once(dropped_input):
    row = _row(ShopItemKind.COVENANT)
    source = ShopObservation(
        page=ShopPage.SHOP, layout="top", complete_layout="top",
        rows=(row,),
        refresh_point=(330, 1045),
        list_fingerprint="source",
    )
    confirm = ShopObservation(
        page=ShopPage.PURCHASE_CONFIRM,
        confirm_point=(1220, 815),
        cancel_point=(720, 815),
        purchase_kind=ShopItemKind.COVENANT,
        purchase_price=COVENANT_PRICE,
    )
    sold_row = ShopRowObservation(
        kind=ShopItemKind.COVENANT,
        item_center=(850, 305),
        buy_point=None,
        item_score=0.91,
        alternate_score=0.20,
        row_key="row-sold",
    )
    returned = ShopObservation(
        page=ShopPage.SHOP, layout="top", complete_layout="top",
        rows=(sold_row,),
        refresh_point=(330, 1045),
        list_fingerprint="sold",
    )
    clock = _Clock()
    clicks: list[tuple[tuple[int, int], str]] = []
    runner = ShopRefreshRunner(
        ShopRefreshStateMachine(1),
        _runtime(
            [_frame(1), _frame(1)]
            + ([_frame(1), _frame(1)] if dropped_input else [])
            + [_frame(2), _frame(2)],
            clock=clock,
            clicks=clicks,
            swipes=[],
            logs=[],
        ),
        observer=_Observer({1: confirm, 2: returned}),
        sleep=clock.sleep,
        poll_seconds=0.1,
        open_retry_seconds=0.1,
    )

    runner.runtime.prime(_frame(10))
    runner._purchase_transaction(row, source)

    actions = [action for _point, action in clicks]
    assert actions.count("open_purchase_confirm") == 1
    assert actions.count("confirm_purchase") == (2 if dropped_input else 1)
    assert runner.machine.stats.initial_covenant == 1
    assert runner._is_known_sold(sold_row)


def test_current_mystic_purchase_fixtures_complete_one_real_transaction():
    observer = build_shop_refresh_observer(TEMPLATES)
    source_screen = _fixture("mystic_row_live_20260831")
    popup_screen = _fixture("mystic_purchase_confirm_live_20260831")
    sold_screen = _fixture("mystic_purchased_row_live_20260831")
    source = observer.observe(source_screen)
    row = next(row for row in source.rows if row.kind is ShopItemKind.MYSTIC)
    clock = _Clock()
    clicks: list[tuple[tuple[int, int], str]] = []
    logs: list[str] = []
    runner = ShopRefreshRunner(
        ShopRefreshStateMachine(1),
        _runtime(
            [popup_screen, popup_screen, sold_screen, sold_screen],
            clock=clock,
            clicks=clicks,
            swipes=[],
            logs=logs,
        ),
        observer=observer,
        sleep=clock.sleep,
        poll_seconds=0.1,
    )

    runner.runtime.prime(source_screen)
    runner._purchase_transaction(row, source, source_screen=source_screen)

    actions = [action for _point, action in clicks]
    assert actions.count("open_purchase_confirm") == 1
    assert actions.count("confirm_purchase") == 1
    assert runner.machine.stats.initial_mystic == 1
    assert any("流程统计=记为购买" in line and
               "判定依据=货架稳定且未识别到原可买货位" in line for line in logs)
    sold = observer.observe(sold_screen)
    sold_row = next(row for row in sold.rows if row.kind is ShopItemKind.MYSTIC)
    assert runner._is_known_sold(sold_row)


def test_current_pc_friendship_popup_completes_one_purchase():
    observer = build_shop_refresh_observer(TEMPLATES)
    source_screen = _fixture("friendship_row_live_20261031")
    popup_screen = _fixture("friendship_purchase_confirm_pc_live_20261203")
    sold_screen = _fixture("friendship_purchased_row_scrolled_live_20261111")
    source = observer.observe(source_screen)
    row = next(row for row in source.rows if row.kind is ShopItemKind.FRIENDSHIP)
    clock = _Clock()
    clicks: list[tuple[tuple[int, int], str]] = []
    runner = ShopRefreshRunner(
        ShopRefreshStateMachine(1),
        _runtime(
            [popup_screen, popup_screen, popup_screen, sold_screen, sold_screen],
            clock=clock,
            clicks=clicks,
            swipes=[],
            logs=[],
        ),
        observer=observer,
        sleep=clock.sleep,
        poll_seconds=0.1,
    )

    runner.runtime.prime(source_screen)
    runner._purchase_transaction(row, source, source_screen=source_screen)

    actions = [action for _point, action in clicks]
    assert actions.count("open_purchase_confirm") == 1
    assert actions.count("confirm_purchase") == 1
    assert runner.machine.stats.initial_friendship == 1
    assert runner.machine.stats.friendship_gold == 18_000


def test_current_covenant_purchase_fixtures_complete_one_real_transaction():
    observer = build_shop_refresh_observer(TEMPLATES)
    source_screen = _fixture("covenant_row_live_20260831")
    popup_screen = _fixture("covenant_purchase_confirm_live_20260831")
    sold_screen = _fixture("covenant_purchased_row_live_20260831")
    source = observer.observe(source_screen)
    row = next(row for row in source.rows if row.kind is ShopItemKind.COVENANT)
    clock = _Clock()
    clicks: list[tuple[tuple[int, int], str]] = []
    runner = ShopRefreshRunner(
        ShopRefreshStateMachine(1),
        _runtime(
            [popup_screen, popup_screen, sold_screen, sold_screen],
            clock=clock,
            clicks=clicks,
            swipes=[],
            logs=[],
        ),
        observer=observer,
        sleep=clock.sleep,
        poll_seconds=0.1,
    )

    runner.runtime.prime(source_screen)
    runner._purchase_transaction(row, source, source_screen=source_screen)

    actions = [action for _point, action in clicks]
    assert actions.count("open_purchase_confirm") == 1
    assert actions.count("confirm_purchase") == 1
    assert runner.machine.stats.initial_covenant == 1
    sold = observer.observe(sold_screen)
    sold_row = next(row for row in sold.rows if row.kind is ShopItemKind.COVENANT)
    assert runner._is_known_sold(sold_row)


@pytest.mark.parametrize(
    "scenario,expected_attempts",
    [("stalled", 4), ("exited", 1), ("wrong_item", 1), ("recovered", 4)],
)
def test_purchase_confirmation_retries_only_valid_source_with_bound(scenario, expected_attempts):
    row = _row(ShopItemKind.MYSTIC)
    source = ShopObservation(page=ShopPage.SHOP, layout="top", complete_layout="top", rows=(row,))
    confirm = ShopObservation(
        page=ShopPage.PURCHASE_CONFIRM,
        confirm_point=(1220, 815),
        cancel_point=(720, 815),
        purchase_kind=ShopItemKind.MYSTIC,
        purchase_price=MYSTIC_PRICE,
    )
    clock = _Clock()
    clicks: list[tuple[tuple[int, int], str]] = []
    frames = {
        "stalled": [_frame(1)] * 42,
        "exited": [_frame(1), _frame(1)] + [_frame(2)] + [_frame(1)] * 40,
        # 弹窗打开正确、但确认阶段内容始终不是目标商品：一次确认都不许点。
        "wrong_item": [_frame(1), _frame(1)] + [_frame(3)] * 40,
        # 来源页仍在、控件有一帧认不出，之后恢复：预算不得被永久锁死。
        "recovered": [_frame(1), _frame(1), _frame(3)] + [_frame(1)] * 40,
    }[scenario]
    runner = ShopRefreshRunner(
        ShopRefreshStateMachine(1),
        _runtime(
            frames,
            clock=clock,
            clicks=clicks,
            swipes=[],
            logs=[],
        ),
        observer=_Observer({
            1: confirm,
            2: source,
            3: ShopObservation(page=ShopPage.PURCHASE_CONFIRM, confirm_point=(1220, 815),
                               purchase_kind=ShopItemKind.COVENANT, purchase_price=COVENANT_PRICE),
        }),
        sleep=clock.sleep,
        poll_seconds=1.0,
        transaction_timeout=9.0,
        open_retry_seconds=1.0,
    )

    with pytest.raises(RuntimeError, match="购买结果待确认"):
        runner.runtime.prime(_frame(10))
        runner._purchase_transaction(row, source)

    actions = [action for _point, action in clicks]
    assert actions.count("confirm_purchase") == expected_attempts
    assert runner.machine.stats.initial_mystic == 0


def test_open_purchase_retries_when_the_same_source_row_remains():
    row = _row(ShopItemKind.COVENANT)
    source = ShopObservation(page=ShopPage.SHOP, layout="top", complete_layout="top", rows=(row,))
    confirm = ShopObservation(
        page=ShopPage.PURCHASE_CONFIRM,
        confirm_point=(1220, 815),
        cancel_point=(720, 815),
        purchase_kind=ShopItemKind.COVENANT,
        purchase_price=COVENANT_PRICE,
    )
    returned = ShopObservation(page=ShopPage.SHOP, layout="top", complete_layout="top", rows=(), list_fingerprint="sold")
    clock = _Clock()
    clicks: list[tuple[tuple[int, int], str]] = []
    runner = ShopRefreshRunner(
        ShopRefreshStateMachine(1),
        _runtime(
            [_frame(1), _frame(1), _frame(2), _frame(2), _frame(3), _frame(3)],
            clock=clock,
            clicks=clicks,
            swipes=[],
            logs=[],
        ),
        observer=_Observer({1: source, 2: confirm, 3: returned}),
        sleep=clock.sleep,
        poll_seconds=0.1,
        open_retry_seconds=0.1,
    )

    runner.runtime.prime(_frame(10))
    runner._purchase_transaction(row, source)

    actions = [action for _point, action in clicks]
    assert actions.count("open_purchase_confirm") == 2
    assert actions.count("confirm_purchase") == 1


def test_scroll_requires_motion_and_complete_bottom_slots():
    machine = ShopRefreshStateMachine(1)
    machine.complete_top_scan()
    top = ShopObservation(page=ShopPage.SHOP, layout="top", complete_layout="top", list_fingerprint="top")
    bottom = ShopObservation(page=ShopPage.SHOP, layout="bottom", complete_layout="bottom", list_fingerprint="bottom")
    clock = _Clock()
    swipes: list[tuple[tuple[int, int], tuple[int, int], int]] = []
    runner = ShopRefreshRunner(
        machine,
        _runtime(
            [_frame(70), _frame(30), _frame(30)],
            clock=clock,
            clicks=[],
            swipes=swipes,
            logs=[],
        ),
        observer=_Observer({70: bottom, 30: bottom}),
        sleep=clock.sleep,
        poll_seconds=0.1,
    )

    runner._scroll_to_bottom(runner.runtime.prime(_frame(10)), top)

    assert len(swipes) == 1
    assert machine.phase is ShopPhase.SCAN_BOTTOM


@pytest.mark.parametrize("sample", ["a", "b", "c"])
@pytest.mark.parametrize("path", ["ordered", "unchanged", "bounced"])
def test_original_shop_scroll_replay_preserves_runner_decisions(sample, path):
    raw = [_fixture(f"shop_scroll_{stage}_live_20260914_{sample}")
              for stage in ("top", "peak", "bottom")]
    observer = build_shop_refresh_observer(TEMPLATES)
    measured = [observer.observe(image) for image in raw]
    sequence = {"ordered": (0, 1, 2, 2), "unchanged": (0,) * 12,
                "bounced": (1,) + (0,) * 11}[path]
    # Peak screenshots already contain all five buttons; the actual recorded
    # slot evidence cannot discriminate a synthetic later return to top.
    if path == "bounced":
        measured[1] = replace(measured[1], complete_layout=None)

    def replay(frames, readings):
        machine = ShopRefreshStateMachine(1)
        machine.complete_top_scan()
        clock, clicks, swipes = _Clock(), [], []
        by_frame = {id(frame): result for frame, result in zip(frames, readings, strict=True)}

        capture_count = 0
        observations = []

        class RecordedObservation:
            def observe(self, screen):
                observations.append(id(screen))
                return by_frame[id(screen)]

        runtime = _runtime([frames[i] for i in sequence], clock=clock, clicks=clicks,
                           swipes=swipes, logs=[])
        runtime.prime(frames[0])
        capture = runtime.capture

        def counted_capture():
            nonlocal capture_count
            capture_count += 1
            return capture()

        runtime.capture = counted_capture
        runner = ShopRefreshRunner(
            machine, runtime,
            observer=RecordedObservation(), sleep=clock.sleep, poll_seconds=.1, transaction_timeout=.4,
        )
        if path == "ordered":
            runner._scroll_to_bottom(frames[0], readings[0])
        else:
            with pytest.raises(RuntimeError, match="滚动到底部结果不明确"):
                runner._scroll_to_bottom(frames[0], readings[0])
        assert clicks == []
        if path == "ordered":
            assert capture_count == 2
            assert len(observations) == 1
        elif path == "unchanged":
            # 只发送一次手势：未动帧全部跳过识别，仅超时终检看一帧。
            assert capture_count > len(observations) == 1
            assert observations == [id(frames[0])]
        else:
            assert 2 < len(observations) <= capture_count
            assert observations[-1] == id(frames[0])
        return machine.phase, swipes

    original = [replace(result, list_fingerprint=raw_list_fingerprint(image, SHOP_LIST_CONTENT_REGION))
                for result, image in zip(measured, raw, strict=True)]
    expected = ShopPhase.SCAN_BOTTOM if path == "ordered" else ShopPhase.STOPPED
    # SCAN_BOTTOM is the runner's next phase, not proof of the physical bottom.
    # 每次滚动只允许一个手势：未动/回弹超时后不再自动补拖。
    planned = [((1380, 798), (1380, 168), 500)]
    assert replay(raw, original) == replay(raw, measured) == (expected, planned)


@pytest.mark.parametrize("dropped_input", [False, True])
@pytest.mark.parametrize("timing_enabled", [False, True])
def test_refresh_transaction_retries_only_if_needed_and_commits_once(dropped_input, timing_enabled, monkeypatch):
    monkeypatch.setenv("EPIC7_SHOP_TIMING", "1" if timing_enabled else "0")
    logs = []
    machine = ShopRefreshStateMachine(1)
    machine.complete_top_scan()
    machine.complete_scroll()
    machine.complete_bottom_scan()
    source = ShopObservation(
        page=ShopPage.SHOP, layout="top", complete_layout="top",
        refresh_point=(330, 1045),
        list_fingerprint="old",
        refresh_price=3,
    )
    confirm = ShopObservation(
        page=ShopPage.REFRESH_CONFIRM,
        confirm_point=(1120, 742),
        cancel_point=(800, 742),
    )
    unknown = ShopObservation(page=ShopPage.UNKNOWN)
    new_shop = ShopObservation(
        page=ShopPage.SHOP, layout="top", complete_layout="top",
        refresh_point=(330, 1045),
        list_fingerprint="new",
        refresh_price=3,
    )
    clock = _Clock()
    clicks: list[tuple[tuple[int, int], str]] = []
    runner = ShopRefreshRunner(
        machine,
        _runtime(
            [_frame(1), _frame(1)]
            + ([_frame(1), _frame(1)] if dropped_input else [])
            + [_frame(90), _frame(20), _frame(20)],
            clock=clock,
            clicks=clicks,
            swipes=[],
            logs=logs,
        ),
        observer=_Observer({1: confirm, 90: unknown, 20: new_shop}),
        sleep=clock.sleep,
        poll_seconds=0.1,
        open_retry_seconds=0.1,
    )

    runner._refresh_transaction(runner.runtime.prime(_frame(10)), source)

    actions = [action for _point, action in clicks]
    assert actions.count("open_refresh_confirm") == 1
    assert actions.count("confirm_refresh") == (2 if dropped_input else 1)
    stage = [line for line in logs if "性能阶段=confirm_refresh " in line]
    detail = [line for line in logs if "取图明细阶段=confirm_refresh " in line]
    if timing_enabled:
        assert len(stage) == len(detail) == 1
        assert f"输入尝试数={2 if dropped_input else 1} " in stage[0]
        sequence = "仍在确认框→仍在确认框→" if dropped_input else ""
        assert (
            f"刷新回执帧序={sequence}非货架:unknown→回执已确认"
            in detail[0]
        )
        assert "ADB普通PNG毫秒/次数=未记录" in detail[0]
    else:
        assert stage == detail == []
    assert machine.stats.completed_refreshes == 1
    assert machine.phase is ShopPhase.SCAN_TOP


def test_refresh_without_motion_or_fingerprint_change_stops_without_commit():
    machine = ShopRefreshStateMachine(1)
    machine.complete_top_scan()
    machine.complete_scroll()
    machine.complete_bottom_scan()
    source = ShopObservation(
        page=ShopPage.SHOP, layout="top", complete_layout="top",
        refresh_point=(330, 1045),
        list_fingerprint="same",
        refresh_price=3,
    )
    confirm = ShopObservation(
        page=ShopPage.REFRESH_CONFIRM,
        confirm_point=(1120, 742),
        cancel_point=(800, 742),
    )
    unchanged = ShopObservation(
        page=ShopPage.SHOP, layout="top", complete_layout="top",
        refresh_point=(330, 1045),
        list_fingerprint="same",
        refresh_price=3,
    )
    clock = _Clock()
    clicks: list[tuple[tuple[int, int], str]] = []
    observations = []

    class CountingObserver(_Observer):
        def observe(self, screen):
            observations.append(int(screen[0, 0, 0]))
            return super().observe(screen)

    runner = ShopRefreshRunner(
        machine,
        _runtime(
            [_frame(1), _frame(1)] + [_frame(10)] * 20,
            clock=clock,
            clicks=clicks,
            swipes=[],
            logs=[],
        ),
        observer=CountingObserver({1: confirm, 10: unchanged}),
        sleep=clock.sleep,
        poll_seconds=1.0,
        transaction_timeout=5.0,
    )

    with pytest.raises(RuntimeError, match="刷新结果不明确"):
        runner._refresh_transaction(runner.runtime.prime(_frame(10)), source)

    assert observations == [1, 1, 10, 10, 10, 10, 10]
    actions = [action for _point, action in clicks]
    assert actions.count("confirm_refresh") == 1
    assert machine.stats.completed_refreshes == 0


def test_refresh_popup_itself_is_not_counted_as_list_motion():
    machine = ShopRefreshStateMachine(1)
    machine.complete_top_scan()
    machine.complete_scroll()
    machine.complete_bottom_scan()
    source = ShopObservation(
        page=ShopPage.SHOP, layout="top", complete_layout="top",
        refresh_point=(330, 1045),
        list_fingerprint="same",
        refresh_price=3,
    )
    confirm = ShopObservation(
        page=ShopPage.REFRESH_CONFIRM,
        confirm_point=(1120, 742),
        cancel_point=(800, 742),
    )
    unchanged = ShopObservation(
        page=ShopPage.SHOP, layout="top", complete_layout="top",
        refresh_point=(330, 1045),
        list_fingerprint="same",
        refresh_price=3,
    )
    clock = _Clock()
    clicks: list[tuple[tuple[int, int], str]] = []
    runner = ShopRefreshRunner(
        machine,
        _runtime(
            [_frame(1), _frame(1), _frame(1), _frame(1)]
            + [_frame(10)] * 20,
            clock=clock,
            clicks=clicks,
            swipes=[],
            logs=[],
        ),
        observer=_Observer({1: confirm, 10: unchanged}),
        sleep=clock.sleep,
        poll_seconds=1.0,
        transaction_timeout=5.0,
    )

    with pytest.raises(RuntimeError, match="刷新结果不明确"):
        runner._refresh_transaction(runner.runtime.prime(_frame(10)), source)

    assert machine.stats.completed_refreshes == 0
    assert [action for _point, action in clicks].count("confirm_refresh") == 1


def test_open_refresh_retries_when_the_shop_source_remains():
    machine = ShopRefreshStateMachine(1)
    machine.complete_top_scan()
    machine.complete_scroll()
    machine.complete_bottom_scan()
    source = ShopObservation(
        page=ShopPage.SHOP, layout="top", complete_layout="top",
        refresh_point=(330, 1045),
        list_fingerprint="old",
        refresh_price=3,
    )
    confirm = ShopObservation(
        page=ShopPage.REFRESH_CONFIRM,
        confirm_point=(1120, 742),
        cancel_point=(800, 742),
    )
    new_shop = ShopObservation(
        page=ShopPage.SHOP, layout="top", complete_layout="top",
        refresh_point=(330, 1045),
        list_fingerprint="new",
        refresh_price=3,
    )
    clock = _Clock()
    clicks: list[tuple[tuple[int, int], str]] = []
    runner = ShopRefreshRunner(
        machine,
        _runtime(
            [_frame(1), _frame(1), _frame(2), _frame(2), _frame(90), _frame(3), _frame(3)],
            clock=clock,
            clicks=clicks,
            swipes=[],
            logs=[],
        ),
        observer=_Observer({1: source, 2: confirm, 90: ShopObservation(page=ShopPage.UNKNOWN), 3: new_shop}),
        sleep=clock.sleep,
        poll_seconds=0.1,
        open_retry_seconds=0.1,
    )

    runner._refresh_transaction(runner.runtime.prime(_frame(10)), source)

    actions = [action for _point, action in clicks]
    assert actions.count("open_refresh_confirm") == 2
    assert actions.count("confirm_refresh") == 1


def test_runner_scans_initial_and_last_refreshed_batch_end_to_end():
    machine = ShopRefreshStateMachine(1)
    clock = _Clock()
    logs: list[str] = []
    runner = ShopRefreshRunner(
        machine,
        _runtime(
            [],
            clock=clock,
            clicks=[],
            swipes=[],
            logs=logs,
        ),
        observer=_Observer({}),
        sleep=clock.sleep,
    )
    observations = iter(
        [
            (_frame(10), ShopObservation(page=ShopPage.SHOP, layout="top", complete_layout="top", list_fingerprint="initial-top")),
            (
                _frame(20),
                ShopObservation(
                    page=ShopPage.SHOP,
                    list_fingerprint="initial-bottom",
                    refresh_point=(330, 1045),
                    refresh_price=3,
                ),
            ),
            (_frame(30), ShopObservation(page=ShopPage.SHOP, layout="top", complete_layout="top", list_fingerprint="paid-top")),
            (_frame(40), ShopObservation(page=ShopPage.SHOP, layout="top", complete_layout="top", list_fingerprint="paid-bottom")),
        ]
    )
    calls = {"stable": 0, "scroll": 0, "refresh": 0}

    def stable_shop():
        calls["stable"] += 1
        return next(observations)

    def scroll_to_bottom(_screen, _observation):
        calls["scroll"] += 1
        machine.complete_scroll()

    def refresh_transaction(_screen, observation):
        calls["refresh"] += 1
        machine.begin_refresh(
            source_price=observation.refresh_price,
            source_fingerprint=observation.list_fingerprint,
        )
        assert machine.mark_refresh_confirm_clicked()
        machine.complete_refresh()

    runner._stable_shop = stable_shop
    runner._scroll_to_bottom = scroll_to_bottom
    runner._refresh_transaction = refresh_transaction

    assert runner.run(max_cycles=1) == 1
    assert calls == {"stable": 4, "scroll": 2, "refresh": 1}
    assert machine.phase is ShopPhase.COMPLETE
    assert any("本轮汇总" in log for log in logs)


@pytest.mark.parametrize(
    ("unreadable_bottom", "stop_after_scroll", "expected_reads", "replace_frame"),
    [(False, False, 7, False), (True, False, 9, False), (False, True, 3, False),
     (False, False, 9, True)],
)
def test_runner_hands_off_stable_transaction_frames_to_next_scan(
    unreadable_bottom, stop_after_scroll, expected_reads, replace_frame
):
    def shelf(fingerprint: str, layout: str = "top") -> ShopObservation:
        return ShopObservation(
            page=ShopPage.SHOP, layout=layout, complete_layout=layout, list_fingerprint=fingerprint,
            refresh_point=(330, 993), refresh_price=3,
        )

    top = shelf("0000000000000000")
    bottom = shelf("ffffffffffffffff", "bottom")
    observations = {
        10: top, 30: bottom, 31: bottom,
        40: ShopObservation(page=ShopPage.REFRESH_CONFIRM, confirm_point=(1120, 690)),
        50: top, 70: bottom,
    }
    frames = {value: np.full((1080, 1920, 3), value, dtype=np.uint8) for value in observations}

    class CountingObserver(_Observer):
        def observe(self, screen):
            frame_geometry.require_render_frame(screen)
            return super().observe(screen)

        def frame_readable(self, screen):
            frame_geometry.require_render_frame(screen)
            return not unreadable_bottom or int(screen[0, 0, 0]) != 30

    clock = _Clock()
    sent_clicks, swipes, reads, logs = [], [], [], []
    current = 10
    reads_at_current = 0

    def capture():
        nonlocal reads_at_current
        value = 31 if current == 30 and unreadable_bottom and reads_at_current >= 2 else current
        reads_at_current += 1
        reads.append(value)
        return frames[value]

    def click(point):
        nonlocal current
        sent_clicks.append(point)
        current = {30: 40, 40: 50}[current]

    def swipe(*args):
        nonlocal current, reads_at_current
        swipes.append(args)
        current = {10: 30, 50: 70}[current]
        reads_at_current = 0

    runtime = Runtime(
        capture,
        click,
        swipe=swipe,
        emit=logs.append,
        monotonic=clock.now,
        raw_landscape_capture=True,
        landscape_input_is_content=True,
        stop_requested=lambda: stop_after_scroll and any(
            "目标=商店底部" in line for line in logs
        ),
    )
    if replace_frame:
        runtime.set_capture_guard(lambda rt, frame: (frame.copy() if len(reads) == 3 else frame, False))
    machine = ShopRefreshStateMachine(1)
    runner = ShopRefreshRunner(
        machine, runtime,
        observer=CountingObserver(observations),
        sleep=clock.sleep,
    )

    if stop_after_scroll:
        with pytest.raises(ManualStop):
            runner.run(max_cycles=1)
        assert machine.phase is ShopPhase.STOPPED
        assert not sent_clicks
        assert len(swipes) == 1
    else:
        assert runner.run(max_cycles=1) == 1
        assert machine.phase is ShopPhase.COMPLETE
        assert sent_clicks == [
            (330, 993),
            (1120, 690),
        ]
        assert len(swipes) == 2
        assert sum("批次底部=扫描完成" in line for line in logs) == 2
    assert len(reads) == expected_reads


@pytest.mark.parametrize("second_row", [False, True], ids=["single", "same-item-second-row"])
def test_runner_reuses_purchase_receipt_without_rebuying(second_row):
    row = _row(ShopItemKind.COVENANT)
    remaining = (_row(ShopItemKind.COVENANT, row_key="row-b", y=520),) if second_row else ()
    source = ShopObservation(
        page=ShopPage.SHOP, layout="top", complete_layout="top", rows=(row, *remaining), list_fingerprint="0000000000000000",
    )
    receipt = replace(source, rows=remaining)
    final_shelf = replace(source, rows=())
    bottom = replace(final_shelf, layout="bottom", complete_layout="bottom", list_fingerprint="ffffffffffffffff")
    popup = ShopObservation(
        page=ShopPage.PURCHASE_CONFIRM, confirm_point=(1120, 742),
        purchase_kind=ShopItemKind.COVENANT, purchase_price=COVENANT_PRICE,
    )
    reads: list[int] = []

    class CountingObserver(_Observer):
        def observe(self, screen):
            reads.append(int(screen[0, 0, 0]))
            return super().observe(screen)

        def frame_readable(self, screen):
            return True

    frames = [10, 10, 20, 20, 30, 30]
    if second_row:
        frames.extend([20, 20, 40, 40])
    frames.extend([50])
    clicks, swipes = [], []
    clock = _Clock()
    machine = ShopRefreshStateMachine(0)
    runner = ShopRefreshRunner(
        machine,
        _runtime([_frame(v) for v in frames], clock=clock, clicks=clicks, swipes=swipes, logs=[]),
        observer=CountingObserver({10: source, 20: popup, 30: receipt, 40: final_shelf, 50: bottom}),
        sleep=clock.sleep,
    )

    assert runner.run(max_cycles=0) == 0
    expected_purchases = 2 if second_row else 1
    assert machine.stats.initial_covenant == expected_purchases
    assert machine.stats.paid_covenant == 0
    assert [a for _, a in clicks if a != "backend"] == [
        "open_purchase_confirm", "confirm_purchase",
    ] * expected_purchases
    assert [p for p, action in clicks if action == "open_purchase_confirm"] == (
        [target.buy_point for target in source.rows]
    )
    assert len(swipes) == 1
    assert reads == frames


@pytest.mark.parametrize("invalid_page", [ShopPage.REFRESH_CONFIRM, ShopPage.UNKNOWN])
@pytest.mark.parametrize("work_seconds", [0.2, 0.8])
def test_scroll_only_credits_work_after_eligible_fresh_candidate(invalid_page, work_seconds):
    top = ShopObservation(page=ShopPage.SHOP, layout="top", complete_layout="top", list_fingerprint="0000000000000000")
    bottom = ShopObservation(page=ShopPage.SHOP, layout="bottom", complete_layout="bottom", list_fingerprint="ffffffffffffffff")
    clock, swipes = _Clock(), []
    frames = [_frame(value) for value in (20, 30, 30)]
    captured, capture_starts, capture_returns = [], [], []

    class TimedObserver(_Observer):
        def observe(self, screen):
            clock.sleep(work_seconds)
            return super().observe(screen)

    def grab():
        capture_starts.append(clock.now())
        clock.sleep(1.2)
        capture_returns.append(clock.now())
        frame = frames[len(captured)]
        captured.append(frame)
        return frame

    def swipe(*args):
        swipes.append(args)
        clock.sleep(.5)

    runtime = _NativeRuntime(grab, lambda _: pytest.fail("scroll must not click"),
                      swipe=swipe, monotonic=clock.now)
    machine = ShopRefreshStateMachine(1)
    machine.complete_top_scan()
    runner = ShopRefreshRunner(
        machine, runtime, observer=TimedObserver({20: ShopObservation(page=invalid_page), 30: bottom}),
        sleep=clock.sleep, poll_seconds=.5,
    )
    frame, result = runner._scroll_to_bottom(runtime.prime(_frame(10)), top)
    assert result is bottom
    assert frame is frames[1]
    assert machine.phase is ShopPhase.SCAN_BOTTOM
    assert swipes == [((1380, 798), (1380, 168), 500)]
    assert capture_starts[1] - capture_returns[0] == pytest.approx(work_seconds)
    assert len(capture_starts) == 2


@pytest.mark.parametrize(
    ("capture_seconds", "guard_seconds", "observation_seconds", "click_seconds", "expected"),
    [
        pytest.param(1.1, 0, .20, .12, 8.54, id="slow-capture-assumptions"),
        pytest.param(.70, 0, .13, .15, 5.78, id="emulator-budget-example"),
        pytest.param(.25, 0, .18, .15, 3.59, id="pc-budget-example"),
        pytest.param(1.1, .25, .20, .12, 10.04, id="overlap-clean-guard-and-evidence"),
    ],
)
@pytest.mark.parametrize("timing_enabled", [False, True])
def test_steady_shop_round_credits_capture_time_against_poll_waits(
    capture_seconds, guard_seconds, observation_seconds, click_seconds, expected, timing_enabled, monkeypatch,
):
    """Costs are injected, not measured performance. Use the runner to verify the equation."""
    from auto_game_unified.core.logging_service import format_log_line
    from auto_game_unified.tools.analyze_shop_timing import analyze

    def shelf(fingerprint, layout="top"):
        return ShopObservation(
            page=ShopPage.SHOP, layout=layout, complete_layout=layout, list_fingerprint=fingerprint,
            refresh_point=(330, 1045), refresh_price=3,
            shelf_readability_verified=True,
        )

    views = {
        10: shelf("0000000000000000"),
        30: shelf("ffffffffffffffff", "bottom"),
        40: ShopObservation(page=ShopPage.REFRESH_CONFIRM, confirm_point=(1120, 742)),
        50: shelf("0000000000000000"),
    }
    clock = _Clock()
    current = 10
    receipts = []
    timings = []
    log_lines = []
    captures = 0
    sleeps = 0
    actions = []
    monkeypatch.setenv("EPIC7_SHOP_TIMING", "1" if timing_enabled else "0")
    monkeypatch.setattr(shop_refresh_module, "perf_counter_ns", lambda: round(clock.now() * 1e9))

    class TimedObserver(_Observer):
        def observe(self, screen):
            clock.sleep(observation_seconds)
            return super().observe(screen)

        def frame_readable(self, screen):
            pytest.fail("A verified shelf observation must not re-check the same image")

    def grab():
        nonlocal captures
        captures += 1
        clock.sleep(capture_seconds)
        return _frame(current)

    def click(point):
        nonlocal current
        clock.sleep(click_seconds)
        actions.append(point)
        current = {30: 40, 40: 50}[current]

    def swipe(*args):
        nonlocal current
        actions.append(args)
        clock.sleep(args[2] / 1000)
        assert current in {10, 50}
        current = 30

    def sleep(seconds):
        nonlocal sleeps
        sleeps += 1
        clock.sleep(seconds)

    def record(message):
        log_lines.append(format_log_line(message))
        if "业务成功=刷新 " in message:
            receipts.append((clock.now(), captures, sleeps))
        if "性能阶段=" in message:
            timings.append(message)

    runtime = _NativeRuntime(grab, click, swipe=swipe, monotonic=clock.now, emit=record)

    def guard(_runtime, screen):
        clock.sleep(guard_seconds)
        return screen, False

    runtime.set_capture_guard(guard)
    machine = ShopRefreshStateMachine(2)
    runner = ShopRefreshRunner(machine, runtime, observer=TimedObserver(views), sleep=sleep)
    assert runner.run(max_cycles=2) == 2
    assert machine.stats.skystone_spent == 6
    assert machine.stats.total_gold == 0
    assert len(receipts) == 2
    before, after = receipts
    stage_wait = max(0.0, 0.5 - (capture_seconds + guard_seconds + observation_seconds))
    round_waits = 1 if stage_wait > 0 else 0
    assert (after[1] - before[1], after[2] - before[2]) == (4, round_waits)
    assert after[0] - before[0] == pytest.approx(expected - 2 * (capture_seconds + guard_seconds + observation_seconds + stage_wait))
    assert actions[3:6] == [((1380, 798), (1380, 168), 500), (330, 1045), (1120, 742)]
    if timing_enabled:
        parsed = analyze(log_lines)
        assert parsed["rounds"] == 1
        assert not parsed["rejected"]
        assert parsed["median_stages_ms"]["confirm_refresh"]["取图与守卫毫秒"] == pytest.approx(
            (capture_seconds + guard_seconds) * 1000
        )
        assert len(timings) == 7  # Two transactions plus the final scan.
        assert [line.split("性能阶段=")[1].split()[0] for line in timings[:3]] == [
            "scroll_bottom", "open_refresh_confirm", "confirm_refresh",
        ]
        for line in timings:
            frame_count = 2 if "性能阶段=open_refresh_confirm " in line else 1
            assert f"取图帧数={frame_count} 识别帧数={frame_count}" in line
            assert f"取图与守卫毫秒={(capture_seconds + guard_seconds) * frame_count * 1000:.1f}" in line
            assert f"商店识别毫秒={observation_seconds * frame_count * 1000:.1f}" in line
        for index, line in enumerate(timings[:3]):
            input_seconds = .5 if index == 0 else click_seconds
            candidate = input_seconds + capture_seconds + guard_seconds + observation_seconds
            assert f"输入尝试数=1 输入调用毫秒={input_seconds * 1000:.1f}" in line
            sleep_seconds = stage_wait if index == 1 else 0.0
            frame_count = 2 if index == 1 else 1
            assert f"轮询休眠毫秒={sleep_seconds * 1000:.1f} 其他毫秒=0.0" in line
            assert f"首帧满足转场候选毫秒={candidate * 1000:.1f}" in line
            assert f"总毫秒={(input_seconds + frame_count * (capture_seconds + guard_seconds + observation_seconds) + sleep_seconds) * 1000:.1f}" in line
    else:
        assert timings == []
        assert analyze(log_lines)["rounds"] == 0



def test_state_machine_accepts_zero_refreshes_but_not_negative():
    """0 是合法目标（只扫不刷新）；负数才是坏值。

    用户 2026-09-29 拍板：秘密商店自己会随时间自动刷新 ⇒ 默认 0 次。
    """
    machine = ShopRefreshStateMachine(0)

    assert machine.stats.target_refreshes == 0
    assert machine.phase is ShopPhase.SCAN_TOP

    with pytest.raises(ValueError, match="负数"):
        ShopRefreshStateMachine(-1)


def test_zero_refresh_run_scans_the_initial_list_and_never_refreshes():
    """0 次 = 照常进店、从上到下扫一遍、把想要的买掉，**一次都不付费刷新**。

    这是默认档位的可测形式：主循环必须走到 COMPLETE 就收工，而不是转成
    ``READY_REFRESH`` 去点那个花天空石的「立即更新」。
    """
    machine = ShopRefreshStateMachine(0)
    clock = _Clock()
    logs: list[str] = []
    runner = ShopRefreshRunner(
        machine,
        _runtime([], clock=clock, clicks=[], swipes=[], logs=logs),
        observer=_Observer({}),
        sleep=clock.sleep,
    )
    observations = iter(
        [
            (
                _frame(10),
                ShopObservation(page=ShopPage.SHOP, layout="top", complete_layout="top", list_fingerprint="initial-top"),
            ),
            (
                _frame(20),
                ShopObservation(
                    page=ShopPage.SHOP, layout="top", complete_layout="top",
                    list_fingerprint="initial-bottom",
                    refresh_point=(330, 1045),
                    refresh_price=3,
                ),
            ),
        ]
    )
    calls = {"stable": 0, "scroll": 0}

    def stable_shop():
        calls["stable"] += 1
        return next(observations)

    def scroll_to_bottom(_screen, _observation):
        calls["scroll"] += 1
        machine.complete_scroll()

    def refresh_transaction(_screen, _observation):
        raise AssertionError("0 次不该走到付费刷新 —— 这一步会花天空石")

    runner._stable_shop = stable_shop
    runner._scroll_to_bottom = scroll_to_bottom
    runner._refresh_transaction = refresh_transaction
    def finish_home():
        assert runner.runtime.popup_guard_light is False
        assert runner.runtime.popup_full_check_pending is False
        return None
    runner.finish_home = finish_home

    assert runner.run(max_cycles=0) == 0

    # 顶部一次 + 底部一次；付费刷新一次都没有。
    assert calls == {"stable": 2, "scroll": 1}
    assert machine.phase is ShopPhase.COMPLETE
    assert machine.stats.target_refreshes == 0
    assert machine.stats.completed_refreshes == 0
    assert machine.stats.skystone_spent == 0
    assert "刷新=0/0" in logs[-1]
    # 0 次不是「没本钱了」—— 它是一个正常完成的结论，退出码不该变 2。
    assert runner.resource_exhausted is False


def test_target_icon_without_same_row_buy_button_or_sold_mark_is_ignored():
    """只有目标图标、既无同行购买按钮也无 0/1 售罄标记的候选不是货架行。

    PC 购买完成提示层里的商品图标即此形态：忽略该候选，不终止本轮，
    不改用等待去区分它是否为瞬时元素。
    """
    machine = ShopRefreshStateMachine(1)
    clock = _Clock()
    logs: list[str] = []
    runner = ShopRefreshRunner(
        machine,
        _runtime([], clock=clock, clicks=[], swipes=[], logs=logs),
        observer=_Observer({}),
        sleep=clock.sleep,
    )
    non_shelf = ShopRowObservation(
        kind=ShopItemKind.COVENANT,
        item_center=(850, 305),
        buy_point=None,
        item_score=0.91,
        alternate_score=0.20,
        row_key="non-shelf",
    )
    observation = ShopObservation(
        page=ShopPage.SHOP, layout="top", complete_layout="top",
        rows=(non_shelf,),
        list_fingerprint="source",
    )
    calls = {"stable": 0, "scroll": 0}

    def stable_shop():
        calls["stable"] += 1
        return _frame(10), observation

    def scroll_to_bottom(_screen, _observation):
        calls["scroll"] += 1
        machine.complete_scroll()

    runner._stable_shop = stable_shop
    runner._scroll_to_bottom = scroll_to_bottom

    assert runner.run(max_cycles=0) == 0

    assert calls == {"stable": 2, "scroll": 1}
    assert machine.phase is ShopPhase.COMPLETE
    assert any("忽略非货架行" in line and "non-shelf" in line for line in logs)


def test_known_sold_row_remains_known_after_scrolling_to_a_new_y_position():
    machine = ShopRefreshStateMachine(1)
    clock = _Clock()
    runner = ShopRefreshRunner(
        machine,
        _runtime(
            [],
            clock=clock,
            clicks=[],
            swipes=[],
            logs=[],
        ),
        observer=_Observer({}),
        sleep=clock.sleep,
    )
    original = ShopRowObservation(
        kind=ShopItemKind.COVENANT,
        item_center=(850, 705),
        buy_point=None,
        item_score=0.91,
        alternate_score=0.20,
        row_key="same-item-content",
    )
    runner._remember_sold(original, ShopObservation(page=ShopPage.SHOP, layout="top", complete_layout="top", rows=(original,)))
    machine.complete_top_scan()
    machine.complete_scroll()
    moved = ShopRowObservation(
        kind=ShopItemKind.COVENANT,
        item_center=(850, 305),
        buy_point=None,
        item_score=0.91,
        alternate_score=0.20,
        row_key="same-item-content",
    )

    assert runner._is_known_sold(moved)


def test_explicit_zero_of_one_row_is_known_sold_before_this_run():
    machine = ShopRefreshStateMachine(1)
    clock = _Clock()
    runner = ShopRefreshRunner(
        machine,
        _runtime(
            [],
            clock=clock,
            clicks=[],
            swipes=[],
            logs=[],
        ),
        observer=_Observer({}),
        sleep=clock.sleep,
    )
    sold = ShopRowObservation(
        kind=ShopItemKind.COVENANT,
        item_center=(850, 705),
        buy_point=None,
        item_score=0.95,
        alternate_score=0.20,
        row_key="preexisting-sold",
        sold_out=True,
    )

    assert runner._is_known_sold(sold)


def test_scroll_does_not_accept_motion_that_returns_to_the_same_top_list():
    machine = ShopRefreshStateMachine(1)
    machine.complete_top_scan()
    top = ShopObservation(page=ShopPage.SHOP, layout="top", complete_layout="top", list_fingerprint="top")
    clock = _Clock()
    runner = ShopRefreshRunner(
        machine,
        _runtime(
            [_frame(70), _frame(10), _frame(10)] * 8,
            clock=clock,
            clicks=[],
            swipes=[],
            logs=[],
        ),
        observer=_Observer({70: top, 10: top}),
        sleep=clock.sleep,
        poll_seconds=1.0,
        transaction_timeout=5.0,
    )

    with pytest.raises(RuntimeError, match="滚动到底部结果不明确"):
        runner._scroll_to_bottom(runner.runtime.prime(_frame(10)), top)

    assert machine.phase is ShopPhase.STOPPED
    assert "来源指纹=top" in machine.stats.stop_reason


def test_live_run_is_blocked_until_current_target_evidence_is_verified():
    machine = ShopRefreshStateMachine(1)
    clock = _Clock()
    logs: list[str] = []
    runner = ShopRefreshRunner(
        machine,
        _runtime(
            [],
            clock=clock,
            clicks=[],
            swipes=[],
            logs=logs,
        ),
        observer=_Observer({}, live_transactions_verified=False),
        sleep=clock.sleep,
    )

    with pytest.raises(RuntimeError, match="当前客户端实证"):
        runner.run(max_cycles=1)

    assert machine.phase is ShopPhase.STOPPED
    assert "当前客户端实证" in machine.stats.stop_reason
    assert any("停止原因=目标商品和购买价格尚未通过当前客户端实证" in log for log in logs)


def test_manual_stop_is_not_summarized_as_normal_completion():
    machine = ShopRefreshStateMachine(1)
    clock = _Clock()
    logs: list[str] = []
    runner = ShopRefreshRunner(
        machine,
        _runtime(
            [],
            clock=clock,
            clicks=[],
            swipes=[],
            logs=logs,
        ),
        observer=_Observer({}),
        sleep=clock.sleep,
    )

    def manual_stop():
        raise ManualStop("用户按下 P，正在中断自动化")

    runner._stable_shop = manual_stop

    with pytest.raises(ManualStop):
        runner.run(max_cycles=1)

    assert machine.phase is ShopPhase.STOPPED
    assert machine.stats.stop_reason == "用户手动停止"
    assert any("停止原因=用户手动停止" in log for log in logs)


def _drivable_shop_runner(
    *,
    resumed: bool,
    observations: list[tuple[np.ndarray, ShopObservation]],
    frames: list[np.ndarray],
):
    """搭一个能跑完一轮的 Runner，记录「第一次扫描时已经滑过几次」。"""

    machine = ShopRefreshStateMachine(1)
    if resumed:
        from auto_game_unified.games.epic7.modes import get_mode

        machine.observer = _Observer({1: observations[0][1]})
        point = get_mode("shop_refresh").resume_probe(machine, frames[0], None)
        assert point is not None and point.entry is None
    clock = _Clock()
    logs: list[str] = []
    swipes: list[tuple[tuple[int, int], tuple[int, int], int]] = []
    runner = ShopRefreshRunner(
        machine,
        _runtime(frames, clock=clock, clicks=[], swipes=swipes, logs=logs),
        observer=_Observer({1: observations[0][1]}),
        sleep=clock.sleep,
    )
    pending = iter(observations)
    scans: list[int] = []

    def stable_shop():
        scans.append(len(swipes))
        return next(pending)

    def scroll_to_bottom(_screen, _observation):
        machine.complete_scroll()

    def refresh_transaction(_screen, observation):
        machine.begin_refresh(
            source_price=observation.refresh_price,
            source_fingerprint=observation.list_fingerprint,
        )
        assert machine.mark_refresh_confirm_clicked()
        machine.complete_refresh()

    runner._stable_shop = stable_shop
    runner._scroll_to_bottom = scroll_to_bottom
    runner._refresh_transaction = refresh_transaction
    return runner, machine, swipes, scans, logs


def _drive_observations():
    return [
        (
            _frame(10),
            ShopObservation(page=ShopPage.SHOP, layout="top", complete_layout="top", list_fingerprint="initial-top"),
        ),
        (
            _frame(20),
            ShopObservation(
                page=ShopPage.SHOP,
                list_fingerprint="initial-bottom",
                refresh_point=(330, 1045),
                refresh_price=3,
            ),
        ),
        (
            _frame(30),
            ShopObservation(page=ShopPage.SHOP, layout="top", complete_layout="top", list_fingerprint="paid-top"),
        ),
        (
            _frame(40),
            ShopObservation(page=ShopPage.SHOP, layout="top", complete_layout="top", list_fingerprint="paid-bottom"),
        ),
    ]


@pytest.mark.parametrize("resumed", [False, True], ids=["from_lobby", "resume_in_shop"])
def test_shop_starts_scanning_without_a_preliminary_swipe(resumed):
    runner, _machine, swipes, scans, logs = _drivable_shop_runner(
        resumed=resumed,
        observations=_drive_observations(),
        frames=[_frame(1)] * 4,
    )

    assert runner.run(max_cycles=1) == 1
    assert scans == [0, 0, 0, 0]
    assert swipes == []
    assert not any("接力准备" in log for log in logs)


def test_friendship_total_counts_the_initial_batch_as_well():
    """上限按**整轮**算：开局那一批 + 刷出来的都算进 `friendship_bought`。

    ⚠️ 只数 `paid_friendship` 会让开局买的那几个逃出上限 —— 它们记在
    `initial_friendship` 上（`commit_purchase` 按「刷新过没有」分账）。
    """

    stats = ShopRunStats(target_refreshes=1)

    stats.commit_purchase(ShopItemKind.FRIENDSHIP)
    assert stats.friendship_bought == 1

    stats.commit_refresh()
    stats.commit_purchase(ShopItemKind.FRIENDSHIP)
    assert stats.friendship_bought == 2


def test_friendship_purchases_stop_at_the_per_run_limit():
    """友情点数每轮至多买10个；达到上限后仍购买其他授权商品并正常收尾。"""

    machine = ShopRefreshStateMachine(0)
    clock = _Clock()
    logs: list[str] = []
    runner = ShopRefreshRunner(
        machine,
        _runtime([], clock=clock, clicks=[], swipes=[], logs=logs),
        observer=_Observer({}),
        sleep=clock.sleep,
    )

    friendship_only = ShopObservation(
        page=ShopPage.SHOP,
        list_fingerprint="same-list",
        rows=[_row(ShopItemKind.FRIENDSHIP)],
    )
    covenant_only = ShopObservation(
        page=ShopPage.SHOP,
        list_fingerprint="same-list",
        rows=[_row(ShopItemKind.COVENANT)],
    )
    empty = ShopObservation(page=ShopPage.SHOP, layout="top", complete_layout="top", list_fingerprint="same-list")
    # ⚠️ 这里写死 11 而不是 ``FRIENDSHIP_PURCHASE_LIMIT + 1``：跟着常量走的话，
    # 常量改大测试也跟着改大，就永远「买满常量个」而不是「买满 10 个」——
    # 那是一条自己证明自己的假护栏。
    feed = iter(
        [friendship_only] * 11
        + [covenant_only]
        + [empty] * 2
    )
    runner._stable_shop = lambda: (_frame(10), next(feed))
    runner._scroll_to_bottom = lambda screen, observation: machine.complete_scroll()

    bought: list[ShopItemKind] = []

    def purchase(row, observation, *, source_screen):
        bought.append(row.kind)
        machine.begin_purchase(row)
        assert machine.mark_purchase_confirm_clicked()
        assert machine.complete_purchase(target_row_still_visible=False)

    runner._purchase_transaction = purchase

    runner.run(max_cycles=0)

    assert bought.count(ShopItemKind.FRIENDSHIP) == 10
    assert bought.count(ShopItemKind.COVENANT) == 1
    assert machine.phase is ShopPhase.COMPLETE
    assert any("友情点数=达到上限" in log for log in logs)


def test_the_friendship_limit_is_ten():
    """固定每轮友情点数购买上限为10。"""

    assert FRIENDSHIP_PURCHASE_LIMIT == 10


@pytest.mark.parametrize("backend", ["emulator", "pc"])
@pytest.mark.parametrize("case", ["bounce_then_settle", "unreadable_at_timeout"])
def test_scroll_strict_evidence_stops_on_rebound_or_unreadable_frame(backend, case):
    """旧行为：回弹后仍补拖并接受到底、不可读帧只等到超时。

    旧期望已不安全：同轮滚动出现回弹必须作废；异常/不可读前景立即停止，
    且只发送一次手势。
    """
    from auto_game_unified.games.epic7.template_paths import resolve_template_dir

    raw = [
        _fixture(f"shop_scroll_{name}_live_20260914_c").copy()
        for name in ("top", "peak", "bottom")
    ]
    top, peak, bottom = raw
    # Actual full peak and settled frames have the same five slot positions.
    # Model an incomplete transition explicitly rather than assert a later
    # synthetic jump invalidates a complete earlier frame.
    peak[970:1070, 1500:] = 0
    covered = top.copy()
    # Simulate an unreadable title without touching the list fingerprint.
    covered[:130, :500] = 0
    assert raw_list_fingerprint(covered, SHOP_LIST_CONTENT_REGION) == raw_list_fingerprint(
        top, SHOP_LIST_CONTENT_REGION,
    )
    source, peak_frame, final = (top, peak, bottom)
    frames = (
        [peak_frame, source, source, final, source, final, final]
        if case == "bounce_then_settle"
        else [covered, covered, covered]
    )
    clock, clicks, swipes, logs = _Clock(), [], [], []
    runtime = _runtime(
        [source, *frames], clock=clock, clicks=clicks, swipes=swipes, logs=logs,
        raw_landscape_capture=True, landscape_input_is_content=True,
    )
    assert runtime.capture() is source  # 绑定当前原图帧，滑动前需已有同空间画面
    observer = build_shop_refresh_observer(resolve_template_dir(TEMPLATES, backend))
    source_observation = observer.observe(source)
    assert source_observation.page is ShopPage.SHOP
    machine = ShopRefreshStateMachine(1)
    machine.complete_top_scan()
    runner = ShopRefreshRunner(
        machine, runtime, observer=observer, sleep=clock.sleep, poll_seconds=.1,
        transaction_timeout=.4,
    )
    expected = "回弹或反向位移" if case == "bounce_then_settle" else "滚动期间"
    with pytest.raises(RuntimeError, match=expected):
        runner._scroll_to_bottom(source, source_observation)
    assert len(swipes) == 1 and not clicks
    assert machine.phase is ShopPhase.STOPPED


@pytest.mark.parametrize("capture,interval,expected", [(.05, .5, .15), (.3, .5, 0), (.62, .5, 0), (.3, .8, .2)])
@pytest.mark.parametrize("guard", ["clear", "popup", "replace", "input"])
def test_candidate_poll_credits_frame_work_and_prior_pause(
    capture, interval, expected, guard,
):
    clock = _Clock()

    def grab():
        clock.sleep(capture)
        return _frame(1)

    runtime = _NativeRuntime(grab, lambda point: None, monotonic=clock.now)
    runner = ShopRefreshRunner(ShopRefreshStateMachine(1), runtime, observer=_Observer({}),
                               sleep=clock.sleep, poll_seconds=interval)

    def pause(rt, frame):
        clock.sleep(2)
        return frame, True

    runtime.set_capture_guard(pause)
    runtime.capture()

    def check(rt, frame):
        # Guard processing is part of the credited work for a clean frame.
        clock.sleep(.3)
        if guard == "input":
            rt.click((1, 1), "fixture", content_pixels=True)
        return (frame.copy() if guard == "replace" else frame), guard == "popup"

    runtime.set_capture_guard(check)
    frame = runtime.capture()
    before = clock.now()
    runner._wait_for_candidate_poll(None, frame)
    wait = expected if guard == "clear" else interval
    assert clock.now() - before == pytest.approx(wait)


@pytest.mark.parametrize("slow_open,slow_confirm", [(True, False), (False, True), (True, True), (False, False)])
@pytest.mark.parametrize("timing", ["0", "1"])
def test_refresh_samples_after_observed_transition_only(slow_open, slow_confirm, timing, monkeypatch):
    monkeypatch.setenv("EPIC7_SHOP_TIMING", timing)
    clock = _Clock()
    machine = ShopRefreshStateMachine(3)
    clicks, samples = [], []
    source = ShopObservation(page=ShopPage.SHOP, layout="top", complete_layout="top", refresh_point=(330, 1045),
                             refresh_price=3, list_fingerprint="0" * 16)
    views = {
        1: ShopObservation(page=ShopPage.UNKNOWN),
        2: ShopObservation(page=ShopPage.REFRESH_CONFIRM, confirm_point=(1120, 742)),
        3: replace(source, list_fingerprint="f" * 16),
    }

    def grab():
        opening = len(clicks) % 2 == 1
        late = slow_open if opening else slow_confirm
        early = late and clock.now() - clicks[-1][1] < .35
        value = 1 if early else (2 if opening else 3)
        samples.append(value)
        clock.sleep(.25)
        return _frame(value)

    logs = []
    runtime = _NativeRuntime(grab, lambda point: clicks.append((point, clock.now())), monotonic=clock.now,
                      emit=logs.append)
    monkeypatch.setattr(shop_refresh_module, "perf_counter_ns", lambda: round(clock.now() * 1e9))
    runner = ShopRefreshRunner(machine, runtime, observer=_Observer(views), sleep=clock.sleep)
    for cycle in range(3):
        machine.complete_top_scan()
        machine.complete_scroll()
        machine.complete_bottom_scan()
        samples.clear()
        logs.clear()
        runner._refresh_transaction(runtime.prime(_frame(10)), source)
        assert machine.stats.skystone_spent == 3 * (cycle + 1)
        assert [p for p, _ in clicks] == [(330, 1045), (1120, 742)] * (cycle + 1)
        details = [line for line in logs if "取图明细阶段=" in line]
        if timing == "1":
            assert len(details) == 2
            for line, slow in zip(details, (slow_open, slow_confirm), strict=True):
                assert f"首次取图前休眠毫秒={500 if cycle and slow else 0}.0" in line
        else:
            assert not details
        assert samples == ([1] if slow_open and not cycle else []) + [2, 2] + (
            [1] if slow_confirm and not cycle else []
        ) + [3]


def test_stop_during_initial_sample_delay_prevents_next_capture():
    clock = _Clock()
    clicks = []
    runtime = _NativeRuntime(lambda: pytest.fail("capture after stop"), clicks.append,
                      stop_requested=lambda: clock.now() >= .5, monotonic=clock.now)
    machine = ShopRefreshStateMachine(1)
    machine.complete_top_scan()
    machine.complete_scroll()
    machine.complete_bottom_scan()
    runner = ShopRefreshRunner(machine, runtime, observer=_Observer({}), sleep=clock.sleep)
    runner._delay_open_sample = True
    with pytest.raises(ManualStop):
        runner._refresh_transaction(runtime.prime(_frame(1)), ShopObservation(
            page=ShopPage.SHOP, layout="top", complete_layout="top", refresh_point=(330, 1045), refresh_price=3, list_fingerprint="old",
        ))
    assert clicks == [(330, 1045)]
    assert machine.stats.skystone_spent == 0


def test_pending_target_row_without_buy_button_changes_shop_signature():
    """刷新逐行动画中目标行可能已有图标但按钮未就绪，稳定签名必须保留该行。

    若把缺同行按钮的目标行从观察结果中过滤掉，动画早期连续两帧可能都是空签名，
    会被“连续两帧相同”误判为稳定并提前确认刷新。
    """
    empty = ShopObservation(page=ShopPage.SHOP, layout="top", complete_layout="top", rows=())
    pending_row = ShopRowObservation(
        kind=ShopItemKind.COVENANT,
        item_center=(850, 305),
        buy_point=None,
        item_score=0.91,
        alternate_score=0.20,
        row_key="pending-row",
    )
    pending = ShopObservation(page=ShopPage.SHOP, layout="top", complete_layout="top", rows=(pending_row,))

    assert (
        ShopRefreshRunner._observation_signature(empty)
        != ShopRefreshRunner._observation_signature(pending)
    )


def _refresh_runner_for_stability(observer_cls, screens):
    machine = ShopRefreshStateMachine(1)
    machine.complete_top_scan()
    machine.complete_scroll()
    machine.complete_bottom_scan()
    clock = _Clock()
    clicks: list[tuple[tuple[int, int], str]] = []
    logs: list[str] = []
    runner = ShopRefreshRunner(
        machine,
        _runtime(screens, clock=clock, clicks=clicks, swipes=[], logs=logs),
        observer=observer_cls(),
        sleep=clock.sleep,
        poll_seconds=0.1,
        open_retry_seconds=0.1,
    )
    return machine, runner, logs


def test_refresh_requires_complete_slots_not_only_target_signature():
    """不足四个槽位即使签名一致也不可确认；完整槽位无需背景静止。"""
    class CountingObserver(_Observer):
        def __init__(self):
            super().__init__({1: ShopObservation(
                page=ShopPage.REFRESH_CONFIRM,
                confirm_point=(1120, 742),
                cancel_point=(800, 742),
            ), 30: replace(new_shop, complete_layout=None), 80: replace(new_shop, complete_layout=None), 90: new_shop})
            self.seen: list[int] = []

        def observe(self, screen):
            self.seen.append(int(screen[0, 0, 0]))
            return super().observe(screen)

    source = ShopObservation(
        page=ShopPage.SHOP, layout="top", complete_layout="top",
        refresh_point=(330, 1045),
        refresh_price=3,
        list_fingerprint="old",
    )
    new_shop = ShopObservation(
        page=ShopPage.SHOP, layout="top", complete_layout="top",
        refresh_point=(330, 1045),
        refresh_price=3,
        list_fingerprint="new",
    )
    machine, runner, _ = _refresh_runner_for_stability(
        CountingObserver,
        [_frame(1), _frame(1), _frame(30), _frame(80), _frame(90), _frame(90)],
    )
    observer = runner.observer

    runner._refresh_transaction(runner.runtime.prime(_frame(10)), source)

    assert observer.seen == [1, 1, 30, 80, 90]
    assert machine.stats.completed_refreshes == 1


def test_refresh_rejects_dark_transition_frames_until_complete_bright_shelf():
    """弹窗关闭/换货过渡的整体压暗帧不能当成新货架。"""
    class CountingObserver(_Observer):
        def __init__(self):
            super().__init__({1: ShopObservation(
                page=ShopPage.REFRESH_CONFIRM,
                confirm_point=(1120, 742),
                cancel_point=(800, 742),
            ), 50: new_shop, 120: new_shop})
            self.seen: list[int] = []

        def observe(self, screen):
            self.seen.append(int(screen[0, 0, 0]))
            return super().observe(screen)

    source = ShopObservation(
        page=ShopPage.SHOP, layout="top", complete_layout="top",
        refresh_point=(330, 1045),
        refresh_price=3,
        list_fingerprint="old",
    )
    new_shop = ShopObservation(
        page=ShopPage.SHOP, layout="top", complete_layout="top",
        refresh_point=(330, 1045),
        refresh_price=3,
        list_fingerprint="new",
    )
    machine, runner, _ = _refresh_runner_for_stability(
        CountingObserver,
        [_frame(1), _frame(1), _frame(50), _frame(50), _frame(120), _frame(120)],
    )
    observer = runner.observer

    runner._refresh_transaction(runner.runtime.prime(_frame(100)), source)

    assert observer.seen == [1, 1, 50, 50, 120]
    assert machine.stats.completed_refreshes == 1


def test_refresh_rejects_bottom_layout_until_new_top_shelf():
    """刷新后仍是底部版面的旧货架不得确认；必须等新货架回到顶部版面。"""
    class CountingObserver(_Observer):
        def __init__(self):
            super().__init__({
                1: ShopObservation(
                    page=ShopPage.REFRESH_CONFIRM,
                    confirm_point=(1120, 742),
                    cancel_point=(800, 742),
                ),
                30: stale_bottom,
                80: new_top,
            })
            self.seen: list[int] = []

        def observe(self, screen):
            self.seen.append(int(screen[0, 0, 0]))
            return super().observe(screen)

    source = ShopObservation(
        page=ShopPage.SHOP, layout="bottom", complete_layout="bottom",
        refresh_point=(330, 1045), refresh_price=3,
        list_fingerprint="old",
    )
    stale_bottom = replace(source, layout="bottom", complete_layout="bottom", list_fingerprint="new")
    new_top = replace(source, layout="top", complete_layout="top", list_fingerprint="new")
    machine, runner, _ = _refresh_runner_for_stability(
        CountingObserver,
        [_frame(1), _frame(1), _frame(30), _frame(30), _frame(80), _frame(80)],
    )
    observer = runner.observer

    runner._refresh_transaction(runner.runtime.prime(_frame(10)), source)

    assert observer.seen == [1, 1, 30, 30, 80]
    assert machine.stats.completed_refreshes == 1


def test_scroll_to_bottom_requires_bottom_layout():
    machine = ShopRefreshStateMachine(1)
    machine.complete_top_scan()
    top = ShopObservation(page=ShopPage.SHOP, layout="top", complete_layout="top", list_fingerprint="top")
    apparent_bottom = ShopObservation(page=ShopPage.SHOP, layout="top", complete_layout="top", list_fingerprint="bottom")
    bottom = ShopObservation(page=ShopPage.SHOP, layout="bottom", complete_layout="bottom", list_fingerprint="bottom")
    clock = _Clock()
    swipes: list[tuple[tuple[int, int], tuple[int, int], int]] = []
    runner = ShopRefreshRunner(
        machine,
        _runtime(
            [_frame(70), _frame(70), _frame(30), _frame(30)],
            clock=clock, clicks=[], swipes=swipes, logs=[],
        ),
        observer=_Observer({70: apparent_bottom, 30: bottom}),
        sleep=clock.sleep,
        poll_seconds=0.1,
        transaction_timeout=1.0,
    )

    runner._scroll_to_bottom(runner.runtime.prime(_frame(10)), top)

    assert len(swipes) == 1
    assert machine.phase is ShopPhase.SCAN_BOTTOM


def test_bottom_relay_zero_refresh_scans_bottom_without_extra_swipe():
    machine = ShopRefreshStateMachine(0)
    machine.resume_from(ShopPhase.SCAN_BOTTOM)
    bottom = ShopObservation(
        page=ShopPage.SHOP, layout="bottom", complete_layout="bottom", shelf_readability_verified=True,
        list_fingerprint="bottom", refresh_price=3, refresh_point=(330, 1045),
    )
    clock, clicks, swipes, logs = _Clock(), [], [], []
    runner = ShopRefreshRunner(
        machine, _runtime([_frame(10), _frame(10)], clock=clock, clicks=clicks, swipes=swipes, logs=logs),
        observer=_Observer({10: bottom}), sleep=clock.sleep, poll_seconds=.1,
    )
    assert runner.run(max_cycles=0) == 0
    assert machine.phase is ShopPhase.COMPLETE
    assert machine.resume_pending is None
    assert not clicks and not swipes
    assert not machine.stats.skystone_spent and not machine.stats.total_gold
    assert not any("批次顶部=扫描完成" in log for log in logs)
    assert any("批次底部=扫描完成" in log for log in logs)


def test_bottom_relay_after_first_refresh_scans_new_top_and_bottom():
    observations = _drive_observations()
    observations[1] = (observations[1][0], replace(observations[1][1], layout="bottom", complete_layout="bottom"))
    runner, machine, swipes, scans, logs = _drivable_shop_runner(
        resumed=True, observations=observations[1:], frames=[_frame(1)] * 3,
    )
    assert machine.phase is ShopPhase.SCAN_BOTTOM
    assert runner.run(max_cycles=1) == 1
    assert len(scans) == 3
    assert not swipes
    assert machine.stats.skystone_spent == 3
    assert sum("批次顶部=扫描完成" in log for log in logs) == 1
    assert sum("批次底部=扫描完成" in log for log in logs) == 2


@pytest.mark.parametrize("probe_phase,layout", [
    (ShopPhase.SCAN_TOP, "bottom"), (ShopPhase.SCAN_BOTTOM, "top"),
])
def test_relay_changed_layout_stops_before_any_business_input(probe_phase, layout):
    machine = ShopRefreshStateMachine(1)
    machine.resume_from(probe_phase)
    shelf = ShopObservation(
        page=ShopPage.SHOP, layout=layout, complete_layout=layout, shelf_readability_verified=True,
        rows=(_row(ShopItemKind.COVENANT),), refresh_point=(330, 1045), refresh_price=3,
    )
    clock, clicks, swipes, logs = _Clock(), [], [], []
    runner = ShopRefreshRunner(
        machine, _runtime([_frame(10), _frame(10)], clock=clock, clicks=clicks, swipes=swipes, logs=logs),
        observer=_Observer({10: shelf}), sleep=clock.sleep, poll_seconds=.1,
    )
    with pytest.raises(RuntimeError, match="接力货架版面变化"):
        runner.run(max_cycles=1)
    assert not clicks and not swipes
    assert machine.stats.completed_refreshes == 0 and machine.stats.total_gold == 0


def test_relay_requires_static_frames_even_if_layout_and_target_signature_agree():
    machine = ShopRefreshStateMachine(0)
    machine.resume_from(ShopPhase.SCAN_BOTTOM)
    shelf = ShopObservation(
        page=ShopPage.SHOP, layout="bottom", complete_layout="bottom", shelf_readability_verified=True,
        list_fingerprint="same",
    )
    clock, clicks, swipes, logs = _Clock(), [], [], []
    frames = [_frame(10), _frame(30), _frame(50), _frame(50)]
    seen = []
    class Observer(_Observer):
        def observe(self, screen):
            seen.append(int(screen[0, 0, 0]))
            return super().observe(screen)
    runner = ShopRefreshRunner(
        machine, _runtime(frames, clock=clock, clicks=clicks, swipes=swipes, logs=logs),
        observer=Observer({i: shelf for i in (10, 30, 50)}),
        sleep=clock.sleep, poll_seconds=.1,
    )
    assert runner.run(max_cycles=0) == 0
    assert seen == [10, 30, 50, 50]
    assert not clicks and not swipes


@pytest.mark.parametrize("phase", [ShopPhase.WAIT_PURCHASE_CONFIRM, ShopPhase.READY_REFRESH, ShopPhase.COMPLETE])
def test_relay_cannot_enter_transaction_or_terminal_phase(phase):
    machine = ShopRefreshStateMachine(0)
    with pytest.raises(ValueError, match="接力阶段无效"):
        machine.resume_from(phase)
    assert machine.phase is ShopPhase.SCAN_TOP


@pytest.mark.parametrize("backend", ["emulator", "pc"])
@pytest.mark.parametrize("name,expected_layout,allows_scroll", [
    ("shop_scroll_top_live_20260914_a", "top", True),
    ("covenant_purchased_row_live_20260831", "top", True),
    ("friendship_purchased_row_scrolled_live_20261111", "bottom", False),
    ("mystic_purchased_row_live_20260831", "bottom", False),
])
def test_real_normal_shelf_position_and_scroll_admission(
    backend, name, expected_layout, allows_scroll,
):
    from auto_game_unified.core.matcher import matching_backend
    from auto_game_unified.games.epic7.shop_refresh import detect_resume_point
    from auto_game_unified.games.epic7.template_paths import resolve_template_dir

    with matching_backend(backend):
        observer = build_shop_refresh_observer(resolve_template_dir(TEMPLATES, backend))
        screen = _fixture(name).copy()
        observation = observer.observe(screen)
        assert observation.page is ShopPage.SHOP
        assert observation.layout == expected_layout
        machine = ShopRefreshStateMachine(0, observer=observer, content_pixels=True)
        resume = detect_resume_point(machine, screen)
        assert resume is not None
        assert resume.state is (
            ShopPhase.SCAN_TOP if expected_layout == "top" else ShopPhase.SCAN_BOTTOM
        )
        if not allows_scroll:
            return
        clock, clicks, swipes, logs = _Clock(), [], [], []
        end = _fixture("shop_scroll_bottom_live_20260914_a").copy()
        runtime = _runtime(
            [screen, end, end], clock=clock, clicks=clicks, swipes=swipes, logs=logs,
            raw_landscape_capture=True, landscape_input_is_content=True,
        )
        assert runtime.capture() is screen
        machine.complete_top_scan()
        runner = ShopRefreshRunner(
            machine, runtime, observer=observer, sleep=clock.sleep,
            poll_seconds=.1, transaction_timeout=.6,
        )
        _final_screen, final_observation = runner._scroll_to_bottom(screen, observation)
        assert machine.phase is ShopPhase.SCAN_BOTTOM
        assert swipes == [((1380, 798), (1380, 168), 500)]
        assert final_observation.layout == "bottom"


@pytest.mark.parametrize("backend", ["emulator", "pc"])
def test_bottom_resume_without_target_rows_completes_scan(backend):
    """底部无目标商品时仍可按底部接力，不依赖可购买按钮。"""
    from auto_game_unified.core.matcher import matching_backend
    from auto_game_unified.games.epic7.shop_refresh import detect_resume_point
    from auto_game_unified.games.epic7.template_paths import resolve_template_dir

    with matching_backend(backend):
        observer = build_shop_refresh_observer(resolve_template_dir(TEMPLATES, backend))
        screen = _fixture("shop_scroll_bottom_live_20260914_a").copy()
        base = observer.observe(screen)
        assert base.layout == "bottom"
        empty = replace(base, rows=())

        class EmptyRowsObserver:
            live_transactions_verified = True

            def observe(self, _screen):
                return empty

        machine = ShopRefreshStateMachine(0, observer=observer, content_pixels=True)
        resume = detect_resume_point(machine, screen)
        assert resume.state is ShopPhase.SCAN_BOTTOM
        machine.resume_from(ShopPhase.SCAN_BOTTOM)
        clock, clicks, swipes, logs = _Clock(), [], [], []
        runner = ShopRefreshRunner(
            machine,
            _runtime(
                [screen, screen, screen], clock=clock, clicks=clicks, swipes=swipes, logs=logs,
                raw_landscape_capture=True, landscape_input_is_content=True,
            ),
            observer=EmptyRowsObserver(), sleep=clock.sleep, poll_seconds=.1,
        )
        assert runner.run(max_cycles=0) == 0
        assert not clicks and not swipes
