"""每日一般商店原图识别、消费边界和任务编排。"""

from pathlib import Path

import pytest

from auto_game_unified.core.matcher import load_template
from auto_game_unified.core.runtime import PurchaseReceiptUnclear, Runtime, SceneEvidenceUnconfirmed
from auto_game_unified.games.epic7.daily_shop import DailyShopMachine, DailyShopRunner, ShopState
from auto_game_unified.games.epic7.evidence.daily_shop import Card, ENERGY, FREE
from auto_game_unified.games.epic7.modes import MODE_SPECS
from auto_game_unified.games.epic7.unknown_screen import UnknownPage

ROOT = Path(__file__).resolve().parents[1]
TEMPLATES = ROOT / "games/epic7/templates"


EMU = {
    "lobby": "emu_lobby",
    "intro": "emu_intro",
    "shelf": "emu_shelf",
    "lateral": "emu_lateral",
    "open-free3": "emu_open_free",
    "dismiss-free3": "emu_dismiss_free",
    "open-energy3": "emu_open_energy",
}


def frame(name):
    return load_template(
        str(ROOT / f"tests/fixtures/epic7_daily_shop/{EMU.get(name, name)}.png")
    ).copy()


@pytest.mark.parametrize("backend", ["emulator", "pc"])
def test_lobby_first_hop_uses_original_frame(backend):
    """用完整大厅和目标页回放校验入口中心，不向游戏发送输入。"""
    from auto_game_unified.core.matcher import matching_backend
    from auto_game_unified.games.epic7.navigation import Epic7Navigator, build_navigation_templates

    lobby = frame("lobby")
    target = frame("intro")
    root = TEMPLATES
    mode = "daily_shop"
    plan = MODE_SPECS[mode].navigation_plan
    calls = []
    runtime = Runtime(lambda: (target if calls else lobby).copy(), calls.append)
    with matching_backend(backend):
        nav = Epic7Navigator(
            build_navigation_templates(root), runtime, template_root=root,
            sleep=lambda _: None, transition_frames=6,
        )
        assert nav.observe(lobby).name == "lobby"
        assert nav.observe(target).name == "daily_store"
        with pytest.raises(ValueError):
            nav.observe(lobby[:, :-1])
        nav.navigate(mode, plan=plan)
    assert calls == [(1820, 780)]


@pytest.fixture
def shop():
    return DailyShopMachine(TEMPLATES, ShopState.MENU.value)


def test_default_no_spend(shop):
    options = MODE_SPECS["daily_shop"].runner_options
    assert options(ROOT, False, {}) == {"buy_energy": False}
    assert options(ROOT, False, {"buy_energy": "yes"}) == {"buy_energy": True}
    assert shop.next_action(frame("intro")).name == "select-store"
    assert shop.next_action(frame("shelf")).name == "open-free"
    shop.done = ("免费已购",)
    assert shop.next_action(frame("shelf")) is None
    assert shop.completed_cycles == 1


def test_moved_card_and_wrong_offers(shop):
    screen = frame("shelf")
    shop.buy_energy = True
    shop.done = ("免费已购",)
    assert shop.reader.balance(screen) == 1526
    assert shop.next_action(screen).point == (604, 903)
    # 卡片换位后，实际点击必须跟随商品而非固定坐标。
    card = screen[595:947, 460:750].copy()
    screen[595:947, 460:750] = 0
    screen[595:947, 1066:1356] = card
    assert shop.next_action(screen).point == (1210, 903)
    screen[595:947, 1066:1356] = 0
    assert shop.reader.card(screen, ENERGY) is None
    assert shop.next_action(screen).name.startswith("scroll-")


def test_no_blind_or_duplicate_submission(shop):
    screen = frame("shelf")
    shop.pending = FREE
    with pytest.raises(RuntimeError, match="等待"):
        shop.next_action(screen)
    shop.pending = ""
    with pytest.raises(UnknownPage):
        shop.next_action(screen // 2)
    assert shop.next_action(frame("lateral")).name == "scroll-reset-0"
    shop.scrolls = 6
    with pytest.raises(SceneEvidenceUnconfirmed):
        shop.next_action(frame("lateral"))


def test_balance_and_currency(shop, monkeypatch):
    shop.done = ("免费已购",)
    shop.buy_energy = True
    screen = frame("shelf")
    screen[871:935, 520:610] = 0
    assert shop.reader.card(screen, ENERGY) is None
    monkeypatch.setattr(shop.reader, "balance", lambda screen: 99)
    assert shop.next_action(frame("shelf")) is None
    assert "不足" in shop.done[-1]


def test_balance_boundary_with_disabled_price(shop, monkeypatch):
    shop.done = ("免费已购",)
    shop.buy_energy = True
    screen = frame("shelf")
    monkeypatch.setattr(shop.reader, "balance", lambda screen: 100)
    assert shop.next_action(screen).name == "open-energy"
    screen[871:935, 471:734] = 0
    monkeypatch.setattr(shop.reader, "balance", lambda screen: 99)
    assert shop.next_action(screen) is None
    assert "不足" in shop.done[-1]
    shop.done = ("免费已购",)
    shop.pending = ENERGY
    shop.submitted = True
    with pytest.raises(RuntimeError, match="等待"):
        shop.next_action(screen)
    assert shop.pending == ENERGY
    assert shop.done == ("免费已购",)


def test_guarded_dry_run(shop):
    calls = []
    runtime = Runtime(
        lambda: frame("shelf"),
        calls.append,
        dry_run=True,
    )
    assert DailyShopRunner(shop, runtime).run(1) == 0
    assert not calls and not shop.pending


def test_confirmation_requires_matching_transaction_and_terms(shop):
    screen = frame("open-energy3")
    with pytest.raises(UnknownPage):
        shop.next_action(screen)
    shop.pending = FREE
    with pytest.raises(RuntimeError, match="等待"):
        shop.next_action(screen)
    shop.pending = ENERGY
    shop.buy_energy = True
    assert shop.next_action(screen).name == "confirm-energy"
    for y, x in [(500, 951), (215, 900), (715, 900), (715, 990), (730, 1185), (20, 565)]:
        bad = screen.copy()
        bad[y : y + 48, x : x + 80] = 0
        assert shop.reader.dialog(bad, ENERGY) is None
    shop.submitted = True
    with pytest.raises(RuntimeError, match="等待"):
        shop.next_action(screen)


def test_bought_free_shows_zero_quota_and_repositions_energy(shop):
    shop.buy_energy = True
    screen = frame("dismiss-free3")
    assert shop.reader.card(screen, FREE).sold
    offer = shop.next_action(screen)
    assert (offer.name, offer.point) == ("open-energy", (604, 537))


def test_real_frames_through_runner_with_delayed_receipts(shop):
    events = [("intro", (139, 809)), ("shelf", (604, 537))]
    end = "dismiss-free3"
    calls = []
    ticks = [0.0]
    frames = {name: frame(name) for name, _ in events}
    frames[end] = frame(end)
    after = [None, 0]

    def capture():
        if after[1]:
            after[1] -= 1
            return frames[after[0]]
        return frames[events[len(calls)][0] if len(calls) < len(events) else end]

    def click(point):
        key, expected = events[len(calls)]
        assert point == expected
        calls.append(point)
        if key == "shelf":
            after[:] = ["shelf", 2]

    runtime = Runtime(capture, click, monotonic=lambda: ticks[0])
    runner = DailyShopRunner(
        shop, runtime, sleep=lambda n: ticks.__setitem__(0, ticks[0] + n)
    )
    assert runner.run(1) == 1
    assert calls == [p for _, p in events]
    assert len(shop.done) == 1
    assert not shop.pending


def test_already_bought_on_reentry(shop):
    screen = frame("dismiss-free3")
    assert shop.preview(screen)[0] is None
    assert not shop.done
    assert shop.next_action(screen) is None
    assert shop.done == (FREE + "已购",)
    assert shop.reader.balance(screen) == 1526


def test_failed_capture_after_free_input_preserves_receipt(shop):
    from auto_game_unified.core.runtime import PurchaseReceiptUnclear

    calls = []

    def capture():
        if calls:
            raise TimeoutError
        return frame("shelf")

    runtime = Runtime(
        capture, calls.append
    )
    with pytest.raises(PurchaseReceiptUnclear):
        DailyShopRunner(shop, runtime, sleep=lambda _: None).run(1)
    assert calls == [(604, 537)]


def test_swipe_before_using_partial_offer(shop):
    calls = []
    runtime = Runtime(
        lambda: frame("lateral"),
        calls.append,
        swipe=lambda *args: calls.append(args),
    )
    runner = DailyShopRunner(shop, runtime)
    for _ in range(6):
        runner._perform_action(shop.next_action(runtime.capture()))
    with pytest.raises(SceneEvidenceUnconfirmed):
        shop.next_action(frame("lateral"))
    assert len(calls) == 6
    assert calls[0][0][0] < calls[0][1][0]
    assert calls[-1][0][0] > calls[-1][1][0]


def test_unreadable_offer_is_skipped_without_confirmation(shop):
    shop.buy_energy = True
    shop.done = ("免费已购",)
    screen = frame("shelf")
    # 报价读不出来时只能继续查找，不能盲点购买。
    screen[871:935, 472:735] = 0
    assert shop.next_action(screen).name.startswith("scroll-")


def test_manual_stop_interrupts_pending_order(shop):
    from auto_game_unified.core.runtime import ManualStop

    calls = []
    runtime = Runtime(
        lambda: frame("shelf"),
        calls.append,
        stop_requested=lambda: bool(calls),
    )
    with pytest.raises(ManualStop):
        DailyShopRunner(shop, runtime, buy_energy=True, sleep=lambda _: None).run(1)
    assert calls == [(604, 537)]


def test_unavailable_template_fails_closed(tmp_path):
    with pytest.raises(FileNotFoundError):
        DailyShopMachine(tmp_path, ShopState.MENU.value)


def test_disabled_buy_button(shop):
    import cv2

    screen = frame("open-energy3")
    button = screen[710:815, 890:1360]
    button[:] = cv2.cvtColor(cv2.cvtColor(button, cv2.COLOR_RGB2GRAY), cv2.COLOR_GRAY2RGB)
    assert shop.reader.dialog(screen, ENERGY) is None


@pytest.mark.parametrize("item", [FREE, ENERGY])
@pytest.mark.parametrize("card_state", ["missing", "available", "blocked", "wrong-item"])
def test_pending_transaction_never_skips_scrolls_or_reopens(shop, monkeypatch, item, card_state):
    shop.buy_energy = item == ENERGY
    if item == ENERGY:
        shop.done = (FREE + "已购",)
    before = shop.done
    shop.pending = item
    shop.submitted = True
    monkeypatch.setattr(shop.reader, "general", lambda _: True)
    monkeypatch.setattr(shop.reader, "balance", lambda _: 0)
    cards = {
        "missing": None,
        "available": Card(item, (1, 1), False),
        "blocked": Card(item, (1, 1), False, "超过持有上限"),
        "wrong-item": Card(ENERGY if item == FREE else FREE, (1, 1), True),
    }
    monkeypatch.setattr(shop.reader, "card", lambda *_: cards[card_state])
    with pytest.raises(RuntimeError, match="等待"):
        shop.next_action(None)
    assert shop.pending == item and shop.submitted
    assert shop.done == before and shop.scrolls == 0 and shop.completed_cycles == 0


def test_energy_receipt_only_after_confirm_input(shop, monkeypatch):
    shop.buy_energy = True
    shop.done = (FREE + "已购",)
    shop.pending = ENERGY
    monkeypatch.setattr(shop.reader, "dialog", lambda *_: None)
    monkeypatch.setattr(shop.reader, "general", lambda _: True)
    monkeypatch.setattr(shop.reader, "card", lambda *_: Card(ENERGY, (1, 1), True))
    with pytest.raises(RuntimeError, match="等待"):
        shop.next_action(None)
    assert shop.pending == ENERGY and not shop.submitted
    shop.submitted = True
    assert shop.next_action(None) is None
    assert shop.pending == "" and shop.done[-1] == ENERGY + "已确认售罄"
    assert shop.completed_cycles == 1


def test_pending_disallows_normal_home_closeout(shop):
    returns = []
    runtime = Runtime(lambda: frame("shelf"), lambda _: None)
    runner = DailyShopRunner(shop, runtime)
    runner._finish_home = lambda: returns.append(True)
    shop.pending = FREE
    shop.submitted = True
    with pytest.raises(PurchaseReceiptUnclear, match="结果待确认"):
        runner._close_out()
    assert not returns and shop.pending == FREE

@pytest.mark.parametrize("backend,scene,expected", [
    ("emulator", "emu_intro", (139, 809)),
    ("pc", "intro", (140, 928)),
])
def test_shared_foreground_shop_entry_on_real_frames(shop, backend, scene, expected):
    from auto_game_unified.core.matcher import matching_backend

    pixels = load_template(str(ROOT / f"tests/fixtures/epic7_daily_shop/{scene}.png"))
    with matching_backend(backend):
        assert shop.reader.store(pixels) is not None
        assert shop.reader.general(pixels) is False
        action = shop.next_action(pixels)
        assert action.name == "select-store"
        assert action.point == expected


@pytest.mark.parametrize("backend", ["emulator", "pc"])
@pytest.mark.parametrize("scene", ["emu_open_energy", "emu_open_free", "open-energy3", "reward_energy_first"])
def test_foreground_modal_is_not_store_resume(shop, backend, scene):
    from auto_game_unified.core.matcher import matching_backend
    from auto_game_unified.games.epic7.daily_shop import detect_resume_point

    pixels = load_template(str(ROOT / f"tests/fixtures/epic7_daily_shop/{scene}.png"))
    with matching_backend(backend):
        assert shop.reader.store(pixels) is None
        assert detect_resume_point(shop, pixels) is None
