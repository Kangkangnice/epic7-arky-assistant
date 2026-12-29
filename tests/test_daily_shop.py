"""每日一般商店原图识别、消费边界和任务编排。"""

from pathlib import Path

import pytest

from auto_game_unified.core.matcher import load_template
from auto_game_unified.core.runtime import Runtime, SceneEvidenceUnconfirmed
from auto_game_unified.games.epic7.daily_shop import DailyShopMachine, DailyShopRunner, ShopState
from auto_game_unified.games.epic7.evidence.daily_shop import ENERGY, FREE
from auto_game_unified.games.epic7.modes import MODE_SPECS
from auto_game_unified.games.epic7.unknown_screen import UnknownPage

ROOT = Path(__file__).resolve().parents[1]
TEMPLATES = ROOT / "games/epic7/templates"


def frame(name):
    return load_template(str(ROOT / f"tests/fixtures/epic7_daily_shop/{name}.png")).copy()


def test_pc_lobby_first_hop_uses_original_frame():
    """用完整大厅和目标页回放校验入口中心，不向游戏发送输入。"""
    from auto_game_unified.core.matcher import matching_backend
    from auto_game_unified.games.epic7.navigation import Epic7Navigator, build_navigation_templates
    from auto_game_unified.games.epic7.template_paths import resolve_template_dir
    from auto_game_unified.tests.fixture_images import read_rgb_fixture

    lobby = read_rgb_fixture(
        ROOT / "tests/fixtures/epic7_navigation/lobby_battle_event_badge_pc_live_20261203.png"
    )
    target = frame("intro")
    root = resolve_template_dir(ROOT / "games/epic7/templates", "pc")
    mode = "daily_shop"
    plan = MODE_SPECS[mode].navigation_plan
    calls = []
    runtime = Runtime(lambda: (target if calls else lobby).copy(), calls.append)
    with matching_backend("pc"):
        nav = Epic7Navigator(
            build_navigation_templates(root), runtime, template_root=root,
            sleep=lambda _: None, transition_frames=6,
        )
        assert nav.observe(lobby).name == "lobby"
        assert nav.observe(target).name == "daily_store"
        with pytest.raises(ValueError):
            nav.observe(lobby[:, :-1])
        nav.navigate(mode, plan=plan)
    assert calls == [(1819, 780)]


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
    assert shop.reader.balance(screen) == 582
    assert shop.next_action(screen).point == (603, 903)
    # 对调同价的旗帜与行动力，实际点击必须跟随商品。
    screen[595:947, 460:750], screen[595:947, 1066:1356] = (
        screen[595:947, 1066:1356].copy(),
        screen[595:947, 460:750].copy(),
    )
    assert shop.next_action(screen).point == (1209, 903)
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
    screen[875:927, 540:587] = 0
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
    assert shop.next_action(screen).name.startswith("scroll-")
    assert shop.pending == ENERGY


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
    for y, x in [(500, 951), (560, 966), (730, 904), (730, 990), (730, 1160), (28, 590)]:
        bad = screen.copy()
        bad[y : y + 48, x : x + 80] = 0
        assert shop.reader.dialog(bad, ENERGY) is None
    shop.submitted = True
    with pytest.raises(RuntimeError, match="等待"):
        shop.next_action(screen)


@pytest.mark.parametrize("name", ["open-free3", "reward_energy_first"])
def test_reward_checks_both_items_in_either_order(shop, name):
    reward = frame(name)
    with pytest.raises(UnknownPage):
        shop.next_action(reward)
    shop.pending = FREE
    assert shop.next_action(reward).name == "dismiss-free"
    assert not shop.reader.reward(reward, ENERGY)
    for x in (880, 1038):
        for top, bottom in ((490, 580), (587, 625)):
            missing = reward.copy()
            missing[top:bottom, x - 68 : x + 68] = 0
            assert not shop.reader.reward(missing, FREE)
    reward[480:630, 960:1116] = reward[480:630, 802:958]
    assert not shop.reader.reward(reward, FREE)


def test_real_reorder(shop):
    shop.buy_energy = True
    shop.pending = FREE
    assert shop.next_action(frame("open-free3")).name == "dismiss-free"
    offer = shop.next_action(frame("dismiss-free3"))
    assert (offer.name, offer.point) == ("open-energy", (603, 537))


@pytest.mark.parametrize("energy", [True, False])
@pytest.mark.parametrize("reward", ["open-free3", "reward_energy_first"])
def test_real_frames_through_runner_with_delayed_receipts(shop, energy, reward):
    events = [
        ("intro", (106, 928)),
        ("shelf", (603, 537)),
        (reward, (959, 810)),
    ]
    if energy:
        events.extend([("dismiss-free3", (603, 537)), ("open-energy3", (1225, 766))])
    end = "bought" if energy else "dismiss-free3"
    calls = []
    ticks = [0.0]
    frames = {k: frame(k) for k in [*(n for n, _ in events), end, "confirm-energy3"]}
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
        if key in ("shelf", "dismiss-free3", "open-energy3"):
            after[:] = [key if key != "open-energy3" else "confirm-energy3", 2]

    runtime = Runtime(
        capture,
        click,
        monotonic=lambda: ticks[0],
    )
    runner = DailyShopRunner(
        shop, runtime, buy_energy=energy, sleep=lambda n: ticks.__setitem__(0, ticks[0] + n)
    )
    assert runner.run(1) == 1
    assert calls == [p for _, p in events]
    assert len(shop.done) == (2 if energy else 1)
    assert not shop.pending


def test_already_bought_on_reentry(shop):
    shop.buy_energy = True
    screen = frame("bought")
    assert shop.preview(screen)[0] is None
    assert not shop.done
    assert shop.next_action(screen) is None
    assert shop.done == (FREE + "已购", ENERGY + "已购")
    assert shop.reader.balance(screen) == 482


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
    assert calls == [(603, 537)]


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


def test_rejected_card_is_skipped_without_confirmation(shop):
    shop.buy_energy = True
    shop.done = ("免费已购",)
    screen = frame("shelf")
    # 同一张实机图的灰色限额条移到行动力卡，不能当作购买完成。
    screen[871:935, 471:734] = screen[871:935, 774:1037]
    assert shop.next_action(screen) is None
    assert "超过持有上限" in shop.done[-1]


def test_stove_only_before_runtime(monkeypatch):
    from auto_game_unified import main

    def unexpected():
        pytest.fail("不应启动模拟器")

    monkeypatch.setattr(main, "Epic7Window", unexpected)
    with pytest.raises(RuntimeError, match="STOVE"):
        main._build_runtime("daily_shop", dry_run=False, window_backend="emulator")


@pytest.mark.parametrize(
    "client,title", [("steam", "第七史诗"), ("stove", "第七史詩"), ("stove", "Epic Seven")]
)
def test_wrong_client_or_locale_fails_before_input(client, title):
    from types import SimpleNamespace
    from auto_game_unified.core.pc_window import Epic7PcWindow

    window = SimpleNamespace(
        discover_target=lambda: None,
        _find_window=lambda: 7,
        _binding=lambda hwnd: SimpleNamespace(client=client),
        _all_windows=lambda: [(7, title, "")],
    )
    with pytest.raises(RuntimeError, match="STOVE"):
        Epic7PcWindow.require_stove_zh(window)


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
    assert calls == [(603, 537)]


def test_unavailable_template_fails_closed(tmp_path):
    with pytest.raises(FileNotFoundError):
        DailyShopMachine(tmp_path, ShopState.MENU.value)


def test_disabled_buy_button(shop):
    import cv2

    screen = frame("open-energy3")
    button = screen[710:815, 890:1360]
    button[:] = cv2.cvtColor(cv2.cvtColor(button, cv2.COLOR_RGB2GRAY), cv2.COLOR_GRAY2RGB)
    assert shop.reader.dialog(screen, ENERGY) is None
