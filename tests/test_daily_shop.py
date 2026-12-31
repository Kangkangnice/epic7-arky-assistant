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

    lobby = (
        frame("lobby") if backend == "emulator" else
        load_template(str(ROOT / "tests/fixtures/epic7_navigation/lobby_sanctuary_pc_live_20261203_noon.png"))
    )
    target = (
        frame("intro") if backend == "emulator" else
        load_template(str(ROOT / "tests/fixtures/epic7_daily_shop/intro.png"))
    )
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
    assert shop.templates.balance(screen) == 1526
    assert shop.next_action(screen).point == (604, 903)
    # 卡片换位后，实际点击必须跟随商品而非固定坐标。
    card = screen[595:947, 460:750].copy()
    screen[595:947, 460:750] = 0
    screen[595:947, 1066:1356] = card
    assert shop.next_action(screen).point == (1210, 903)
    screen[595:947, 1066:1356] = 0
    assert shop.templates.card(screen, ENERGY) is None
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
    assert shop.templates.card(screen, ENERGY) is None
    monkeypatch.setattr(shop.templates, "balance", lambda screen: 99)
    assert shop.next_action(frame("shelf")) is None
    assert "不足" in shop.done[-1]


def test_balance_boundary_with_disabled_price(shop, monkeypatch):
    shop.done = ("免费已购",)
    shop.buy_energy = True
    screen = frame("shelf")
    monkeypatch.setattr(shop.templates, "balance", lambda screen: 100)
    assert shop.next_action(screen).name == "open-energy"
    screen[871:935, 471:734] = 0
    monkeypatch.setattr(shop.templates, "balance", lambda screen: 99)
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
        assert shop.templates.dialog(bad, ENERGY) is None
    shop.submitted = True
    with pytest.raises(RuntimeError, match="等待"):
        shop.next_action(screen)


def test_bought_free_shows_zero_quota_and_repositions_energy(shop):
    shop.buy_energy = True
    screen = frame("dismiss-free3")
    assert shop.templates.card(screen, FREE).sold
    assert shop.next_action(screen) is None
    assert shop.done == (FREE + "已购",)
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
    assert shop.templates.balance(screen) == 1526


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
    assert shop.templates.dialog(screen, ENERGY) is None


@pytest.mark.parametrize("item", [FREE, ENERGY])
@pytest.mark.parametrize("card_state", ["missing", "available", "blocked", "wrong-item"])
def test_pending_transaction_never_skips_scrolls_or_reopens(shop, monkeypatch, item, card_state):
    shop.buy_energy = item == ENERGY
    if item == ENERGY:
        shop.done = (FREE + "已购",)
    before = shop.done
    shop.pending = item
    shop.submitted = True
    monkeypatch.setattr(shop.templates, "general", lambda _: True)
    monkeypatch.setattr(shop.templates, "balance", lambda _: 0)
    cards = {
        "missing": None,
        "available": Card(item, (1, 1), False),
        "blocked": Card(item, (1, 1), False, "超过持有上限"),
        "wrong-item": Card(ENERGY if item == FREE else FREE, (1, 1), True),
    }
    monkeypatch.setattr(shop.templates, "card", lambda *_: cards[card_state])
    with pytest.raises(RuntimeError, match="等待"):
        shop.next_action(None)
    assert shop.pending == item and shop.submitted
    assert shop.done == before and shop.scrolls == 0 and shop.completed_cycles == 0


def test_energy_receipt_only_after_confirm_input(shop, monkeypatch):
    shop.buy_energy = True
    shop.done = (FREE + "已购",)
    shop.pending = ENERGY
    monkeypatch.setattr(shop.templates, "dialog", lambda *_: None)
    monkeypatch.setattr(shop.templates, "general", lambda _: True)
    monkeypatch.setattr(shop.templates, "card", lambda *_: Card(ENERGY, (1, 1), True))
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
        assert shop.templates.store(pixels) is not None
        assert shop.templates.general(pixels) is False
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
        assert shop.templates.store(pixels) is None
        assert detect_resume_point(shop, pixels) is None


def test_material_sources_and_public_visual_kinds():
    """13 new crops are exact simulator pixels; three controls reuse shared assets."""
    import numpy as np
    from auto_game_unified.core.visual_evidence import VisualKind
    from auto_game_unified.games.epic7.evidence.daily_shop import build_daily_shop_evidence

    group = {
        "entrance": ("emu_lobby", (1783, 760, 75, 41), VisualKind.TEXT),
        "header": ("emu_intro", (99, 22, 81, 53), VisualKind.TEXT),
        "category": ("emu_intro", (103, 789, 72, 41), VisualKind.TEXT),
        "general": ("emu_shelf", (540, 150, 70, 42), VisualKind.STATE),
        "free_name": ("emu_shelf", (508, 243, 190, 34), VisualKind.TEXT),
        "free_available": ("emu_shelf", (472, 243, 258, 99), VisualKind.COMPOSITE),
        "energy_name": ("emu_shelf", (539, 609, 130, 34), VisualKind.TEXT),
        "energy_available": ("emu_shelf", (539, 609, 191, 84), VisualKind.COMPOSITE),
        "free_price": ("emu_shelf", (576, 522, 56, 32), VisualKind.TEXT),
        "quota": ("emu_shelf", (672, 293, 39, 23), VisualKind.NUMERIC),
        "quota_zero": ("emu_dismiss_free", (1583, 661, 34, 22), VisualKind.NUMERIC),
        "heart": ("emu_shelf", (573, 26, 49, 46), VisualKind.ICON),
        "energy_price": ("emu_open_energy", (900, 715, 190, 75), VisualKind.COMPOSITE),
    }
    folder = TEMPLATES / "daily_shop"
    profile = build_daily_shop_evidence(TEMPLATES)
    reused = {
        "purchase": "shop_refresh/purchase_title.png",
        "cancel": "labyrinth_stone/buy_dialog_cancel.png",
        "buy": "penguin_purchase/quantity_buy_text.png",
    }
    assert set(profile.atoms) == set(group) | set(reused)
    assert set(group) == {p.stem for p in folder.glob("*.png")}
    for key, path in reused.items():
        atom = profile.atoms[key]
        assert atom.visual_kind is VisualKind.TEXT and atom.text_fallback
        assert atom.template_path == path and (TEMPLATES / path).is_file()
    originals = {name: frame(name) for name in {entry[0] for entry in group.values()}}
    for key, (name, (x, y, w, h), kind) in group.items():
        atom = profile.atoms[key]
        assert atom.visual_kind is kind
        assert atom.text_fallback is (kind is VisualKind.TEXT)
        if key in ("free_available", "energy_available"):
            assert atom.threshold == 0.83
        assert atom.template_path == f"daily_shop/{key}.png"
        assert np.array_equal(load_template(str(TEMPLATES / atom.template_path)), originals[name][y:y+h, x:x+w])


def test_pc_historical_full_receipt_flow_with_public_popup_guard():
    """Replay actual PC frames, including the reward guard and delayed receipt."""
    from auto_game_unified.core.matcher import matching_backend
    from auto_game_unified.games.epic7.global_popups import build_global_popup_guard

    names = ["intro", "shelf", "open-free3", "dismiss-free3", "open-energy3", "confirm-energy3", "bought"]
    actual = {name: load_template(str(ROOT / f"tests/fixtures/epic7_daily_shop/{name}.png")) for name in names}
    expected = [
        ("intro", (140, 928)),
        ("shelf", (604, 537)),
        ("open-free3", (962, 791)),
        ("dismiss-free3", (604, 537)),  # 复合图中心换算，仍为同一绿色购买按钮
        ("open-energy3", (1229, 763)),
    ]
    phase = [0]
    delay = [0, ""]
    clock = [0.0]
    calls, captures = [], []

    def capture():
        if delay[0]:
            delay[0] -= 1
            name = delay[1]
        elif phase[0] == 5:
            phase[0] += 1  # reward animation before stable sold-out receipt
            name = names[5]
        else:
            name = names[min(phase[0], 6)]
        captures.append(name)
        return actual[name].copy()

    def click(point):
        name, target = expected[len(calls)]
        assert captures[-1] == name
        assert point == target
        calls.append((name, point))
        phase[0] += 1
        if name in ("shelf", "open-energy3"):
            delay[:] = [2, name]

    runtime = Runtime(capture, click, monotonic=lambda: clock[0])
    guard = build_global_popup_guard(
        TEMPLATES, reward_notice_guard=True, weekly_reward="diamond",
        allow_battle_start_confirm=False,
    )
    guard.sleep = lambda n: clock.__setitem__(0, clock[0] + n)
    guard.now = lambda: clock[0]
    runtime.set_capture_guard(guard)
    with matching_backend("pc"):
        machine = DailyShopMachine(TEMPLATES, ShopState.MENU.value)
        runner = DailyShopRunner(machine, runtime, buy_energy=True, sleep=guard.sleep)
        assert runner.run(1) == 1
    assert calls == expected
    assert captures.count("confirm-energy3") == 1
    assert captures.count("bought") >= 2
    assert machine.done == (FREE + "已确认售罄", ENERGY + "已确认售罄")
    assert not machine.pending


def test_pc_same_row_energy_receipt_and_eighty_are_distinguished(shop):
    """真实图拼合反例：售罄40点与可买80点在同行，不误购且能确认回执。"""
    from auto_game_unified.core.matcher import matching_backend

    shelf = load_template(str(ROOT / "tests/fixtures/epic7_daily_shop/shelf.png")).copy()
    bought = load_template(str(ROOT / "tests/fixtures/epic7_daily_shop/bought.png"))
    # 从真实PC售罄帧复制40点卡片到80点所在的上行；原40点卡片替换为已有其他商品。
    shelf[226:580, 470:710] = bought[592:946, 1680:1920]
    shelf[592:946, 460:750] = shelf[592:946, 763:1053].copy()
    with matching_backend("pc"):
        card = shop.templates.card(shelf, ENERGY)
        assert card is not None and card.sold
        assert card.button[1] == 537
        shop.done = (FREE + "已购",)
        shop.buy_energy = True
        assert shop.next_action(shelf) is None


def test_known_receipt_is_committed_before_next_item_error(shop):
    from auto_game_unified.core.matcher import matching_backend

    screen = frame("dismiss-free3")
    screen[25:76, 622:722] = 0  # resource number hidden in the next purchase precondition
    calls = []
    runtime = Runtime(lambda: screen.copy(), calls.append)
    runner = DailyShopRunner(shop, runtime, buy_energy=True, sleep=lambda _: None)
    shop.pending = FREE
    shop.submitted = True
    with matching_backend("emulator"), pytest.raises(SceneEvidenceUnconfirmed, match="友情点余额.*已确认项目.*普琳"):
        runner.run(1)
    assert shop.done == (FREE + "已确认售罄",)
    assert not shop.pending and not calls


def test_unknown_frame_breaks_shared_two_frame_action_gate(shop):
    from auto_game_unified.core.supervisor import StableObservation
    from auto_game_unified.games.epic7.runner_base import NOT_STABLE

    known, unknown = frame("shelf"), frame("open-energy3")
    runner = DailyShopRunner(shop, Runtime(lambda: known, lambda _: pytest.fail("read-only")))
    stable = StableObservation(required=2)
    assert runner._stable_next_action_checked(known, stable) is NOT_STABLE
    assert runner._stable_next_action_checked(unknown, stable) is NOT_STABLE
    assert runner._stable_next_action_checked(known, stable) is NOT_STABLE
    assert runner._stable_next_action_checked(known, stable).name == "open-free"


@pytest.mark.parametrize("sold_first", [False, True])
def test_same_daily_item_in_two_rows_is_conflicting_evidence(shop, sold_first):
    """Negative formed by copying whole real cards, never a claimed live capture."""
    base = frame("shelf")
    sold = frame("dismiss-free3")
    # Both 1/1 and 0/1 belong to the same daily item; neither may win by scan order.
    active_card = base[225:580, 460:750].copy()
    sold_card = sold[591:946, 1368:1658].copy()
    base[225:580, 460:750] = sold_card if sold_first else active_card
    base[591:946, 460:750] = active_card if sold_first else sold_card
    if sold_first:
        shop.pending = FREE
        shop.submitted = True
    with pytest.raises(SceneEvidenceUnconfirmed, match="多行"):
        shop.next_action(base)
    assert not shop.done and shop.completed_cycles == 0
    if sold_first:
        assert shop.pending == FREE and shop.submitted


@pytest.mark.parametrize("backend", ["emulator", "pc"])
def test_other_stores_and_purchase_modals_do_not_resume_daily_shop(shop, backend):
    from auto_game_unified.core.matcher import matching_backend
    from auto_game_unified.games.epic7.daily_shop import detect_resume_point

    negatives = [
        "epic7_shop_refresh/shop_top_live.png",
        "epic7_shop_refresh/friendship_purchase_confirm_live_20261031.png",
        "epic7_pet_adoption/shop_top.png",
        "epic7_pet_adoption/purchase_modal.png",
        "epic7_penguin_purchase/negative_pet_shop_purchase.png",
        "epic7_labyrinth_stone/shop.png",
    ]
    with matching_backend(backend):
        for name in negatives:
            screen = load_template(str(ROOT / "tests/fixtures" / name))
            assert not shop.templates.store(screen), name
            assert not shop.templates.general(screen), name
            assert detect_resume_point(shop, screen) is None, name
            assert shop.templates.dialog(screen, ENERGY) is None, name


def test_pc_both_items_already_bought_need_no_input(shop):
    from auto_game_unified.core.matcher import matching_backend

    screen = load_template(str(ROOT / "tests/fixtures/epic7_daily_shop/bought.png"))
    calls = []
    runtime = Runtime(lambda: screen.copy(), calls.append)
    with matching_backend("pc"):
        assert DailyShopRunner(shop, runtime, buy_energy=True, sleep=lambda _: None).run(1) == 1
    assert shop.done == (FREE + "已购", ENERGY + "已购")
    assert calls == []


def test_emulator_actual_paid_receipt_same_row_eighty_no_input(shop):
    """12/31 MuMu国服实机购买后原图，两件均售罄，80点与40点同排。"""
    from auto_game_unified.core.matcher import matching_backend

    pixels = load_template(str(ROOT / "tests/fixtures/epic7_daily_shop/emu_bought_20261231.png"))
    calls = []
    with matching_backend("emulator"):
        for item in (FREE, ENERGY):
            card = shop.templates.card(pixels, item)
            assert card is not None and card.sold
        runtime = Runtime(lambda: pixels.copy(), calls.append)
        assert DailyShopRunner(shop, runtime, buy_energy=True, sleep=lambda _: None).run(1) == 1
    assert not calls
    assert shop.done == (FREE + "已购", ENERGY + "已购")


def test_energy_dialog_failure_before_confirmation_is_not_purchase_unclear(shop):
    # Opening the known energy dialog is not a payment confirmation.
    before = frame("dismiss-free3")
    calls = []
    ticks = [0.0]

    def capture():
        return before.copy()

    runtime = Runtime(capture, calls.append, monotonic=lambda: ticks[0])
    shop.done = (FREE + "已确认售罄",)
    with pytest.raises(SceneEvidenceUnconfirmed, match="未发出付款确认.*普琳"):
        DailyShopRunner(
            shop, runtime, buy_energy=True, sleep=lambda n: ticks.__setitem__(0, ticks[0] + n),
        ).run(1)
    assert calls == [(604, 537)] and not shop.submitted


@pytest.mark.parametrize("scene", ["lobby_animated_updated", "lobby_bright_illustration_live_20261215"])
def test_daily_shop_uses_public_lobby_text_fallback_only_in_confirmed_lobby(scene):
    from auto_game_unified.core.matcher import matching_backend
    from auto_game_unified.games.epic7.navigation import Epic7Navigator, build_navigation_templates

    screen = load_template(str(ROOT / f"tests/fixtures/epic7_navigation/{scene}.png"))
    nav = Epic7Navigator(
        build_navigation_templates(TEMPLATES), Runtime(lambda: screen, lambda _: pytest.fail("read-only")),
        template_root=TEMPLATES, sleep=lambda _: None,
    )
    with matching_backend("emulator"):
        assert nav.observe(screen).name == "lobby"
        assert nav._locate(screen, "daily_store_entry") is None
        match = nav._locate(screen, "daily_store_entry", lobby_text_fallback=True)
        assert match is not None and match.center == (1819, 780)
        spectator = load_template(str(ROOT / "tests/fixtures/epic7_navigation/lobby_spectator_live_20261122.png"))
        assert nav._locate(spectator, "daily_store_entry", lobby_text_fallback=True) is None
