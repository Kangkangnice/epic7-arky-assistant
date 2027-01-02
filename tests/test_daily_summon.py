"""圣约免费单抽和十连分批验收与负例。"""

from pathlib import Path

import pytest

from auto_game_unified.core.matcher import load_template
from auto_game_unified.core.runtime import (
    ManualStop,
    PurchaseReceiptUnclear,
    Runtime,
    SceneEvidenceUnconfirmed,
)
from auto_game_unified.games.epic7.daily_summon import (
    DailySummonMachine,
    DailySummonRunner,
    next_free_batch,
)
from auto_game_unified.games.epic7.modes import MODE_SPECS

ROOT = Path(__file__).resolve().parents[1]


def frame(name):
    return load_template(str(ROOT / "tests/fixtures/epic7_daily_summon" / f"{name}.png")).copy()


def test_pc_lobby_first_hop_uses_original_frame():
    """用完整大厅和目标页回放校验入口中心，不向游戏发送输入。"""
    from auto_game_unified.core.matcher import matching_backend
    from auto_game_unified.games.epic7.navigation import Epic7Navigator, build_navigation_templates
    from auto_game_unified.games.epic7.template_paths import resolve_template_dir
    from auto_game_unified.tests.fixture_images import read_rgb_fixture

    lobby = read_rgb_fixture(
        ROOT / "tests/fixtures/epic7_navigation/lobby_battle_event_badge_pc_live_20261203.png"
    )
    target = frame("entry")
    root = resolve_template_dir(ROOT / "games/epic7/templates", "pc")
    mode = "daily_summon"
    plan = MODE_SPECS[mode].navigation_plan
    calls = []
    runtime = Runtime(lambda: (target if calls else lobby).copy(), calls.append)
    with matching_backend("pc"):
        nav = Epic7Navigator(
            build_navigation_templates(root),
            runtime,
            template_root=root,
            sleep=lambda _: None,
            transition_frames=6,
        )
        assert nav.observe(lobby).name == "lobby"
        assert nav.observe(target).name == "summon_list"
        with pytest.raises(ValueError):
            nav.observe(lobby[:, :-1])
        nav.navigate(mode, plan=plan)
    assert calls == [(1818, 682)]


@pytest.fixture
def machine():
    return DailySummonMachine(ROOT / "games/epic7/templates")


def test_shared_release_contract():
    from auto_game_unified.desktop.catalog import PC_READY_ROUTES

    spec = MODE_SPECS["daily_summon"]
    assert "daily_summon" in PC_READY_ROUTES
    assert not spec.cycles_editable and not spec.reward_notice_guard


def test_different_pool_and_price(machine):
    entry = frame("entry")
    assert machine.reader.free_offer(entry) is None
    assert machine.next_action(entry).name == "choose-covenant"
    offer = frame("offer")
    assert machine.next_action(offer).point == (1399, 993)
    offer[962:1020, 1199:1300] = entry[962:1020, 1199:1300]
    with pytest.raises(SceneEvidenceUnconfirmed):
        machine.next_action(offer)


@pytest.mark.parametrize(
    "box",
    [
        (10, 568, 138, 604),
        (1186, 890, 1464, 939),
        (1588, 966, 1665, 1017),
        (1326, 968, 1470, 1025),
        (90, 626, 284, 690),
        (973, 810, 1081, 868),
    ],
)
def test_missing_field(machine, box):
    s = frame("offer")
    x, y, right, bottom = box
    s[y:bottom, x:right] = 0
    assert machine.reader.free_offer(s) is None


def test_overlay_and_wrong_size(machine):
    s = frame("offer")
    for image in (s // 2, s[::2, ::2]):
        assert not machine.reader.free_offer(image)
        assert machine.reader.tab(image) is None


def test_dry_run(machine):
    calls = []
    runtime = Runtime(
        lambda: frame("offer"),
        calls.append,
        dry_run=True,
    )
    assert DailySummonRunner(machine, runtime).run(1) == 0
    assert not calls and not machine.pending


def replay(machine, capture, click, *, allow_ten=False):
    ticks = [0.0]
    runtime = Runtime(
        capture,
        click,
        monotonic=lambda: ticks[0],
    )
    runner = DailySummonRunner(
        machine, runtime, allow_ten=allow_ten, sleep=lambda delay: ticks.__setitem__(0, ticks[0] + delay)
    )
    return runner.run(1)


def test_single_through_animation_and_paid_return(machine):
    images = {n: frame(n) for n in ("entry", "offer", "animation", "result", "paid")}
    calls = []
    steps = ["entry", "offer", "result", "paid"]
    delays = []

    def capture():
        return images[delays.pop(0) if delays else steps[len(calls)]]

    def click(point):
        calls.append(point)
        if len(calls) == 2:
            delays.extend(["offer", "offer", "animation", "animation"])
        if len(calls) == 3:
            delays.extend(["result", "result"])

    assert replay(machine, capture, click) == 1
    assert calls == [(180, 667), (1399, 993), (227, 993)]
    assert machine.before == ("90", "185", "212")
    assert "免费单抽1次" in machine.note and not machine.pending
    assert machine.next_action(images["offer"]) is None


def test_paid_reentry(machine):
    calls = []
    paid = frame("paid")
    assert machine.reader.free_offer(paid) is None
    assert replay(machine, lambda: paid, calls.append) == 1
    assert not calls and "跳过" in machine.note


def test_partial_price_does_not_prove_completion(machine):
    paid = frame("paid")
    paid[965:1012, 1195:1290] = 0
    with pytest.raises(SceneEvidenceUnconfirmed):
        machine.next_action(paid)


def test_wrong_or_missing_receipt(machine):
    assert machine.reader.result_back(frame("result"))
    with pytest.raises(RuntimeError):
        machine.next_action(frame("result"))
    machine.pending = True
    for name in ("paid", "offer", "animation", "entry"):
        with pytest.raises(RuntimeError, match="等待本轮"):
            machine.next_action(frame(name))
    assert machine.completed_cycles == 0


@pytest.mark.parametrize("exception", [OSError, ManualStop])
def test_error_after_submission(machine, exception):
    calls = []
    offer = frame("offer")

    def capture():
        if calls:
            raise exception("停止测试")
        return offer

    with pytest.raises(ManualStop if exception is ManualStop else PurchaseReceiptUnclear):
        replay(machine, capture, calls.append)
    assert calls == [(1399, 993)]
    assert machine.pending and not machine.completed_cycles


@pytest.mark.parametrize("name,point", [("offer", (1399, 993)), ("eleven", (1788, 993))])
def test_blocking_popup_after_summon_preserves_pending_receipt(machine, name, point):
    calls = []
    offer = frame(name)

    def click(target):
        calls.append(target)
        runtime.note_blocking_popup("装备背包已满")

    runtime = Runtime(lambda: offer, click)
    runner = DailySummonRunner(machine, runtime, allow_ten=True, sleep=lambda _: None)
    runner._finish_home = lambda: calls.append("home")
    with pytest.raises(PurchaseReceiptUnclear, match="装备背包已满"):
        runner.run()
    assert calls == [point]
    assert machine.pending and machine.confirmed == machine.completed_cycles == 0


def test_blocking_popup_before_summon_keeps_normal_closeout(machine):
    calls = []
    runtime = Runtime(lambda: frame("offer"), calls.append)
    runtime.note_blocking_popup("装备背包已满")
    runner = DailySummonRunner(machine, runtime)
    runner._finish_home = lambda: calls.append("home")
    assert runner.run() == 0
    assert calls == ["home"] and not machine.pending


def test_balance_changes_require_review(machine):
    paid = frame("paid")
    machine.before = ("90", "190", "212")
    machine.pending = machine.returning = True
    calls = []
    with pytest.raises(PurchaseReceiptUnclear, match="余额"):
        replay(machine, lambda: paid, calls.append)
    assert not calls and machine.pending


def test_field_mismatch_even_with_matching_templates(machine, monkeypatch):
    from auto_game_unified.games.epic7.evidence import daily_summon

    original = daily_summon.literal
    monkeypatch.setattr(
        daily_summon,
        "literal",
        lambda screen, box, pattern=None: original(screen, box, pattern).replace(
            "免费1次", "免费11次"
        ),
    )
    assert machine.reader.free_offer(frame("offer")) is None


def test_incomplete_template_set(tmp_path):
    with pytest.raises(FileNotFoundError):
        DailySummonMachine(tmp_path)


def test_dimmed_button_alone_blocks_summon(machine):
    s = frame("offer")
    s[944:1045, 1136:1505] //= 2
    assert machine.reader.free_offer(s) is None


@pytest.mark.parametrize(
    ("count", "expected"),
    [
        (0, []),
        (1, [1]),
        (9, [1] * 9),
        (10, [10]),
        (11, [10, 1]),
        (22, [10, 10, 1, 1]),
    ],
)
def test_free_batch_policy_offline(count, expected):
    batches = []
    while count:
        size = next_free_batch(count, single_free=True, ten_free=count >= 10, allow_ten=True)
        assert 0 < size <= min(count, 10)
        batches.append(size)
        count -= size
    assert batches == expected


def test_no_batch_without_a_free_price():
    assert next_free_batch(11, single_free=True, ten_free=False, allow_ten=True) == 1
    assert next_free_batch(11, single_free=False, ten_free=False) == 0
    assert next_free_batch(1, single_free=False, ten_free=True) == 0
    assert next_free_batch(0, single_free=True, ten_free=True) == 0


@pytest.mark.parametrize("skip", [True, False])
def test_eleven_in_two_batches(machine, skip):
    steps = ["entry", "eleven", *(["reveal"] if skip else []), "summary", "offer", "result", "paid"]
    images = {name: frame(name) for name in steps}
    # 两日原图的天空石读数不同，回放使用同一次实测中的起始余额。
    for name in ("offer", "paid"):
        images[name][:80, 1000:1445] = images["eleven"][:80, 1000:1445]
    calls = []
    delayed = []

    def capture():
        return images[delayed.pop() if delayed else steps[len(calls)]]

    def click(point):
        delayed.extend([steps[len(calls)]] * 2)
        calls.append(point)

    assert replay(machine, capture, click, allow_ten=True) == 1
    assert calls == [
        (180, 667),
        (1788, 993),
        *([(1828, 56)] if skip else []),
        (227, 993),
        (1399, 993),
        (227, 993),
    ]
    assert "11次" in machine.note


@pytest.mark.parametrize(
    "box",
    [
        (10, 560, 156, 610),
        (1554, 886, 1867, 938),
        (1580, 966, 1668, 1015),
        (1203, 966, 1292, 1015),
        (1700, 964, 1869, 1026),
        (1325, 965, 1470, 1025),
    ],
)
def test_ten_needs_all_fields(machine, box):
    s = frame("eleven")
    x, y, right, bottom = box
    s[y:bottom, x:right] = 0
    with pytest.raises(SceneEvidenceUnconfirmed):
        machine.next_action(s)


def test_ten_rejects_paid_or_dimmed(machine):
    for source in (frame("paid"), frame("eleven") // 2):
        s = frame("eleven")
        s[945:1046, 1520:1890] = source[945:1046, 1520:1890]
        with pytest.raises(SceneEvidenceUnconfirmed):
            machine.next_action(s)


def test_ten_requires_verified_summary_and_balance(machine):
    calls = []
    images = [frame(n) for n in ("eleven", "summary", "offer")]
    with pytest.raises(PurchaseReceiptUnclear, match="余额"):
        replay(machine, lambda: images[len(calls)], calls.append, allow_ten=True)
    assert calls == [(1788, 993), (227, 993)]


def test_ten_never_reissues_or_claims_unrelated_summary(machine):
    for name in ("reveal", "summary"):
        with pytest.raises(RuntimeError):
            machine.next_action(frame(name))
    s = frame("eleven")
    calls = []
    with pytest.raises(PurchaseReceiptUnclear):
        replay(machine, lambda: s, calls.append, allow_ten=True)
    assert calls == [(1788, 993)]


@pytest.mark.parametrize("stop_after", [1, 2, 3])
def test_manual_stop_after_ten_prevents_more_input(machine, stop_after):
    images = [frame(n) for n in ("eleven", "reveal", "summary")]
    calls = []

    def capture():
        if len(calls) == stop_after:
            raise ManualStop("停止")
        return images[len(calls)]

    with pytest.raises(ManualStop):
        replay(machine, capture, calls.append, allow_ten=True)
    assert calls == [(1788, 993), (1828, 56), (227, 993)][:stop_after]
    assert machine.pending and not machine.completed_cycles


def test_summary_needs_covenant_and_remainder(machine):
    for y in (855, 897):
        s = frame("summary")
        s[y : y + 35, 1390:1670] = 0
        assert not machine.reader.summary_back(s)
    assert not machine.reader.summary_back(frame("summary") // 2)
    assert not machine.reader.reveal_skip(frame("result"))
    reveal = frame("reveal")
    assert not machine.reader.reveal_skip(reveal // 2)
    reveal[22:92, 1765:1904] //= 2
    assert not machine.reader.reveal_skip(reveal)


def test_ten_must_not_skip_to_paid(machine):
    images = [frame(n) for n in ("eleven", "summary", "paid")]
    calls = []
    with pytest.raises(PurchaseReceiptUnclear):
        replay(machine, lambda: images[len(calls)], calls.append, allow_ten=True)
    assert calls == [(1788, 993), (227, 993)]


def test_summon_emulator_uses_public_window_binding(monkeypatch):
    from unittest.mock import MagicMock
    from auto_game_unified import main

    window = MagicMock()
    window.game_package = "com.zlongame.cn.epicseven"
    monkeypatch.setattr(main, "Epic7Window", lambda: window)
    monkeypatch.setattr(main, "_make_stop_requested", lambda *_: lambda: False)
    main._build_runtime("daily_summon", dry_run=False, window_backend="emulator")
    window.activate.assert_called_once()
    window.bind_task_input.assert_called_once()
    window.ensure_input_channel.assert_called_once()
    window.click_content.assert_not_called()
    window.capture_content.assert_not_called()


def _with_counts(name, left, total):
    """仅替换数字区域，保留实机文字、按钮和布局，经过实际 OCR。"""
    import cv2

    image = frame(name)
    if name != "summary":
        # 左侧蓝色标签随数字位数变宽，保留“次！”。
        width = 14 if name == "offer" else 28
        suffix = image[570:600, 70 + width : 117 + width].copy()
        end = 70 + 14 * len(str(left))
        image[570:600, 70:end] = (0, 146, 255)
        image[570:600, end : end + 47] = suffix
        cv2.putText(
            image,
            str(left),
            (70, 594),
            cv2.FONT_HERSHEY_SIMPLEX,
            0.68,
            (255, 255, 255),
            2,
            cv2.LINE_AA,
        )

    # 数字在气泡内居中，汇总页文字左对齐。
    text = f"{left}/{total}!"
    summary = name == "summary"
    scale = 0.91 if summary else 0.8
    width = cv2.getTextSize(text, cv2.FONT_HERSHEY_SIMPLEX, scale, 2)[0][0]
    if summary:
        image[897:932, 1548:1800] = (254, 250, 241)
        x = 1548
    else:
        center, start = (1710, 1598) if name == "eleven" else (1324, 1219)
        label = image[898:932, start : start + 128].copy()
        image[898:932, center - 150 : center + 150] = (254, 250, 241)
        x = center + (128 - width) // 2
        image[898:932, x - 128 : x] = label
    cv2.putText(image, text, (x, 924), cv2.FONT_HERSHEY_SIMPLEX, scale, (23, 93, 5), 2, cv2.LINE_AA)
    return image


@pytest.mark.parametrize(
    ("left", "total", "batches"),
    [
        (1, 1, [1]),
        (10, 10, [10]),
        (20, 20, [10, 10]),
        (23, 23, [10, 10, 1, 1, 1]),
        (13, 23, [10, 1, 1, 1]),
    ],
)
def test_dynamic_counts_through_ocr_and_runner(machine, left, total, batches):
    images = []
    expected = []
    balance = frame("paid")[:80, 1000:1445]
    remaining = left
    for batch in batches:
        ten = batch == 10
        pool = _with_counts("eleven" if ten else "offer", remaining, total)
        pool[:80, 1000:1445] = balance
        images.append(pool)
        remaining -= batch
        if ten:
            summary = _with_counts("summary", remaining, total)
            if remaining == 0:
                # 额度用尽时，无免费提示也必须能从汇总安全返回并检查付费报价。
                summary[840:943, 1380:1885] = 0
            images.extend([frame("reveal"), summary])
            expected.extend([(1788, 993), (1828, 56), (227, 993)])
        else:
            images.append(frame("result"))
            expected.extend([(1399, 993), (227, 993)])
    images.append(frame("paid"))
    calls = []
    assert replay(machine, lambda: images[len(calls)], calls.append, allow_ten=True) == 1
    assert calls == expected
    assert f"{left}次" in machine.note


@pytest.mark.parametrize(
    "text",
    [
        "可免费召唤2/1！",
        "可免费召唤-1/20",
        "可免费召唤1/0",
        "可免费召唤1/",
        "可免费召唤1/20/20",
        "可免费召唤1O/20",
        "剩余1/20！",
        "可免费召唤01/20！",
    ],
)
def test_invalid_free_count(text):
    from auto_game_unified.games.epic7.evidence.daily_summon import parse_count

    assert parse_count(text) is None


def test_dynamic_offer_requires_matching_badge_quote_and_price(machine):
    ten = _with_counts("eleven", 20, 20)
    one = _with_counts("offer", 3, 20)
    conflict = ten.copy()
    conflict[554:608, 10:220] = one[554:608, 10:220]
    assert machine.reader.free_offer(conflict) is None
    conflict = ten.copy()
    conflict[892:938, 1150:1500] = one[892:938, 1150:1500]
    assert machine.reader.free_offer(conflict) is None
    assert machine.reader.free_offer(_with_counts("eleven", 3, 20)) is None
    assert machine.reader.free_offer(_with_counts("offer", 0, 20)) is None
    ten[966:1015, 1580:1668] = frame("paid")[966:1015, 1580:1668]
    assert machine.reader.free_offer(ten) is None


def test_ten_price_paid_only_allows_explicit_free_single(machine):
    screen = _with_counts("offer", 10, 20)
    machine.allow_ten = True
    assert machine.next_action(screen).name == "open-free-single"


@pytest.mark.parametrize(("left", "total"), [(20, 20), (9, 20), (10, 21), (11, 20)])
def test_wrong_free_count_after_return_blocks_all_input(machine, left, total):
    first = _with_counts("eleven", 20, 20)
    returned = _with_counts("eleven" if left >= 10 else "offer", left, total)
    returned[:80] = first[:80]
    images = [first, _with_counts("summary", 10, 20), returned]
    calls = []
    with pytest.raises(PurchaseReceiptUnclear, match="次数"):
        replay(machine, lambda: images[len(calls)], calls.append, allow_ten=True)
    assert calls == [(1788, 993), (227, 993)]
    assert machine.pending and not machine.completed_cycles


def test_changed_denominator_needs_two_matching_frames(machine):
    frames = [_with_counts("eleven", 10, 10), _with_counts("eleven", 10, 20)]
    calls = []

    def capture():
        if not frames:
            raise ManualStop("停止")
        return frames.pop(0)

    with pytest.raises(ManualStop):
        replay(machine, capture, calls.append)
    assert not calls


def test_last_ten_not_complete_until_paid_and_balances_checked(machine):
    s = _with_counts("summary", 10, 20)
    assert machine.reader.summary_back(s, expected=(0, 20)) is None
    assert machine.reader.summary_back(s, expected=(10, 10)) is None
    assert machine.reader.summary_back(s, expected=(10, 20))
    s[840:943, 1380:1885] = 0
    assert machine.reader.summary_back(s, expected=(10, 20)) is None
    first = _with_counts("eleven", 10, 10)
    calls = []
    images = [first, s, frame("paid")]
    with pytest.raises(PurchaseReceiptUnclear, match="余额"):
        replay(machine, lambda: images[len(calls)], calls.append, allow_ten=True)
    assert calls == [(1788, 993), (227, 993)]


def test_real_emulator_offer_and_same_pool_paid_receipt(machine):
    from auto_game_unified.core.matcher import matching_backend

    with matching_backend("emulator"):
        offer = machine.reader.free_offer(frame("emu_offer"))
        assert offer is not None
        assert (offer.remaining, offer.total, offer.single, offer.ten) == (1, 1, (1399, 993), None)
        assert machine.reader.free_offer(frame("emu_other")) is None
        assert machine.reader.free_offer(frame("emu_paid")) is None
        assert machine.reader.paid_only(frame("emu_paid"))
        assert machine.reader.result_back(frame("emu_result_hero")) == (227, 993)
        assert machine.reader.result_back(frame("emu_result_hero") // 2) is None


def test_real_emulator_hero_result_replay_and_no_double_summon(machine, monkeypatch):
    from auto_game_unified.core.matcher import matching_backend

    # The public full frames have resource amounts blacked out. The actual
    # private runtime separately verified all three balances unchanged.
    monkeypatch.setattr(machine.reader, "balances", lambda _: ("90", "185", "212"))
    imgs = [frame(n) for n in ("emu_entry", "emu_offer", "emu_result_hero", "emu_paid")]
    calls = []
    with matching_backend("emulator"):
        assert replay(machine, lambda: imgs[len(calls)], calls.append) == 1
    assert len(calls) == 3
    assert calls[0] == (180, 817)
    assert calls[1:] == [(1399, 993), (227, 993)]
    assert machine.confirmed == 1 and not machine.pending
    assert machine.next_action(imgs[-1]) is None


def test_reverse_count_word_order_is_shared():
    from auto_game_unified.games.epic7.evidence.daily_summon import parse_count

    assert parse_count("1/1可免费召唤！") == (1, 1)
    assert parse_count("可免费召唤1/11！") == (1, 11)
    assert parse_count("2/1可免费召唤！") is None
    assert parse_count("01/20可免费召唤！") is None


def test_hero_result_is_not_a_resume_entry(machine):
    with pytest.raises(RuntimeError):
        machine.next_action(frame("emu_result_hero"))
    assert machine.completed_cycles == 0


def test_complete_balances_follow_currency_anchors(machine):
    from auto_game_unified.core.matcher import matching_backend

    image = frame("offer")
    with matching_backend("pc"):
        assert machine.reader.balances(image) == ("90", "185", "212")
        # Shift the whole resource ribbon by 80 pixels without changing digits.
        # This is a controlled layout counterexample, not a real device capture.
        moved = image.copy()
        moved[:95, 780:1448] = 0
        moved[:95, 780:1368] = image[:95, 860:1448]
        assert machine.reader.balances(moved) == ("90", "185", "212")
        moved[:95, 1040:1100] = 0  # Removes the moved gold-book icon.
        assert machine.reader.balances(moved) is None


def test_real_emulator_public_redaction_cannot_be_spending_evidence(machine):
    assert machine.reader.balances(frame("emu_offer")) is None
    assert machine.reader.balances(frame("emu_paid")) is None


def test_emulator_public_lobby_summon_anchor_is_original_pixel(machine):
    from auto_game_unified.core.matcher import matching_backend

    with matching_backend("emulator"):
        hit = machine.reader.entrance(frame("emu_lobby"))
    assert hit is not None and hit.center == (1818, 682)



def test_default_daily_only_and_opt_in_settings(machine):
    options = MODE_SPECS["daily_summon"].runner_options
    assert options(ROOT, False, {}) == {"allow_ten": False}
    assert options(ROOT, False, {"allow_ten": "yes"}) == {"allow_ten": True}
    assert options(ROOT, False, {"allow_ten": "invalid"}) == {"allow_ten": False}
    assert machine.next_action(frame("offer")).name == "open-free-single"


@pytest.mark.parametrize("name,left,total", [("eleven", 11, 11), ("eleven", 20, 20), ("offer", 3, 20)])
def test_default_stops_normally_on_extra_free_quota(machine, name, left, total):
    image = frame(name) if left == total == 11 else _with_counts(name, left, total)
    offer = machine.reader.free_offer(image)
    assert offer is not None and offer.remaining == left
    calls = []
    assert replay(machine, lambda: image, calls.append) == 1
    assert not calls and not machine.pending and machine.confirmed == 0
    assert "未开启活动免费召唤" in machine.note and f"剩余免费{left}次" in machine.note
    assert machine.original_closeout_page(image) == "圣约召唤"
