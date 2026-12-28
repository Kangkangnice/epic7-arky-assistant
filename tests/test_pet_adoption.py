# -*- coding: utf-8 -*-
"""宠物领养路线的判据与决策护栏（2026-11-15 模拟器实机帧）。

## 这组测试守什么

1. **只点带「免费」标记的领养** —— 今天采到的是「已领完」的付费态。
   认不出状态的领养弹窗必须安全停止并留证，绝不产生任何点击坐标。
   这是用户反复强调的红线：没有免费标记的那颗按钮会消耗宠物领养券。
2. **弹窗优先于小屋** —— 领养弹窗是半透明遮罩，底下小屋标题实测 0.9996。
3. **业务流程不因「今天不买」而跳过** —— 默认不买也要进商店、滑到底、
   确认三件用品状态，再收工。
4. **一轮只记一次**，preview 试算不能推进业务进度。
5. **两态判据互不串页** —— 全库反向验证里，标题类跨页最高 0.6472，
   券图标跨页最高 0.1572，0.80 门槛两侧都有余量。
"""

from pathlib import Path
from dataclasses import replace

import numpy as np
import pytest

from auto_game_unified.core import frame_geometry
from auto_game_unified.core.matcher import matching_backend
from auto_game_unified.core.runtime import (
    PurchaseReceiptUnclear,
    Runtime,
    ShopScanUnconfirmed,
)
from auto_game_unified.core.visual_evidence import EvidenceState, EvidenceTruth
from auto_game_unified.games.epic7.evidence.diagnostics import inspect_profile
from auto_game_unified.games.epic7.navigation import Epic7Navigator, build_navigation_templates
from auto_game_unified.games.epic7.pet_adoption import (
    SUPPLY_ROW,
    PetAdoptionRunner,
    PetAdoptionState,
    PetAdoptionStateMachine,
    state_label,
    build_pet_adoption_templates,
    detect_resume_point,
)
from auto_game_unified.games.epic7.evidence.shop_purchase import read_shop_row
from auto_game_unified.games.epic7.unknown_screen import UnrecognizedScreen

ROOT = Path(__file__).resolve().parents[1]
FIXTURES = ROOT / "tests" / "fixtures" / "epic7_pet_adoption"
TEMPLATES = ROOT / "games" / "epic7" / "templates"


def load(name: str) -> np.ndarray:
    """读一张整屏夹具；走 imdecode 绕开 conftest 的图像缓存。"""
    import cv2

    data = (FIXTURES / f"{name}.png").read_bytes()
    bgr = cv2.imdecode(np.frombuffer(data, np.uint8), cv2.IMREAD_COLOR)
    rgb = cv2.cvtColor(bgr, cv2.COLOR_BGR2RGB)
    frame_geometry.require_render_frame(rgb)
    return rgb


@pytest.fixture(scope="module")
def templates():
    return build_pet_adoption_templates(TEMPLATES)


def machine(templates, **kwargs) -> PetAdoptionStateMachine:
    return PetAdoptionStateMachine(templates, **kwargs)


# ── 页面识别 ────────────────────────────────────────────────────────────────


@pytest.mark.parametrize(
    ("fixture", "expected"),
    [
        ("house", PetAdoptionState.HOUSE),
        ("house_after_adopt", PetAdoptionState.HOUSE),
        ("adopt_popup_paid", PetAdoptionState.ADOPT_POPUP),
        ("shop_top", PetAdoptionState.SHOP),
        ("shop_bottom", PetAdoptionState.SHOP),
        ("shop_bottom_still", PetAdoptionState.SHOP),
        # 两轮连跑时列表停在略有不同的滚动位置（2026-11-15 实跑超时帧）。
        ("shop_bottom_scrolled", PetAdoptionState.SHOP),
        # 2026-11-16 额度刷新后采到的亮态与购买确认框。
        ("shop_bottom_bright", PetAdoptionState.SHOP),
        ("purchase_modal", PetAdoptionState.PURCHASE),
        # 2026-11-23 弹窗改版：标题/问句上移、绿色按钮下移 120px。
        ("purchase_modal_v2", PetAdoptionState.PURCHASE),
        # 2026-12-10 实机玩具单件确认：同一套弹窗压在滚动后的列表上，半透明底图
        # 让标题模板原样只剩 0.7378；靠 ``confirm_title`` 的「购买商品」文字佐证认回。
        ("purchase_modal_toy_live_20261210", PetAdoptionState.PURCHASE),
        ("adopt_popup_free", PetAdoptionState.ADOPT_POPUP),
        ("adopt_result", PetAdoptionState.ADOPT_RESULT),
    ],
)
def test_recognizes_its_own_pages(templates, fixture, expected):
    assert machine(templates).observe_page(load(fixture)) is expected


@pytest.mark.parametrize("fixture", ["lobby", "quick_menu"])
def test_other_pages_are_not_mistaken_for_route_pages(templates, fixture):
    assert machine(templates).observe_page(load(fixture)) is None


def test_adopt_popup_wins_over_the_house_underneath(templates):
    """半透明遮罩下 house_title 实测仍 0.9996，弹窗必须排在前面。"""
    assert machine(templates).observe_page(load("adopt_popup_paid")) is (
        PetAdoptionState.ADOPT_POPUP
    )


@pytest.mark.parametrize("backend", ("pc", "emulator"))
def test_live_house_is_accepted_by_navigation_and_route(templates, backend):
    screen = load("house_pc_live_20261203")
    nav = Epic7Navigator(
        build_navigation_templates(TEMPLATES), Runtime(lambda: screen, lambda _: None),
    )
    m = machine(templates)
    with matching_backend(backend):
        assert nav.observe(screen).name == "pet_house"
        assert m.observe_page(screen) is PetAdoptionState.HOUSE
        resume = detect_resume_point(m, screen)
        assert resume is not None and resume.entry == "pet_house"
        action = m.next_action(screen)
        assert (action.name, action.point) == ("open-adopt", (1341, 1004))
        inspection = inspect_profile(screen, m.templates.evidence, m.templates.evidence.template_root)
        assert inspection.pages["pet_adoption.house"] is EvidenceState.SAFE


@pytest.mark.parametrize(
    ("fixture", "expected"),
    [
        ("house_loading_pc_live_20261203", None),
        ("adopt_popup_paid", PetAdoptionState.ADOPT_POPUP),
        ("adopt_popup_free", PetAdoptionState.ADOPT_POPUP),
        ("adopt_result", PetAdoptionState.ADOPT_RESULT),
        ("shop_top", PetAdoptionState.SHOP),
    ],
)
def test_covered_house_and_other_titles_are_not_navigation_targets(templates, fixture, expected):
    screen = load(fixture)
    nav = Epic7Navigator(
        build_navigation_templates(TEMPLATES), Runtime(lambda: screen, lambda _: None),
    )
    m = machine(templates)
    assert nav.observe(screen).name != "pet_house"
    assert m.observe_page(screen) is expected
    inspection = inspect_profile(screen, m.templates.evidence, m.templates.evidence.template_root)
    assert inspection.pages["pet_adoption.house"] is not EvidenceState.SAFE


# ── 一整轮动作顺序 ──────────────────────────────────────────────────────────


def test_full_round_action_sequence_and_points(templates):
    m = machine(templates)
    sequence = [
        "house",
        "adopt_popup_paid",
        "house_after_adopt",
        "shop_top",
        "shop_bottom",
    ]
    actions = []
    for name in sequence:
        action = m.next_action(load(name))
        actions.append(None if action is None else (action.name, action.point))
    assert actions == [
        ("open-adopt", (1341, 1004)),
        ("close-adopt", (992, 1038)),
        ("open-shop", (205, 999)),
        ("scroll-shop", (700, 978)),
        None,
    ]
    assert m.completed_cycles == 1
    assert m.adopt_checked is True
    assert m.shop_scrolls == 1


def test_scrolled_shop_still_ends_the_round_without_extra_scrolls(templates):
    """商店底部滚动位置偏移约 40px 的正例，宽区域匹配 0.9878，窄区域 0.2797；未滑到底反例 0.4242。不得在已到边界时继续盲滑。"""
    m = machine(templates)
    m.adopt_checked = True
    action = m.next_action(load("shop_bottom_scrolled"))
    assert action is None
    assert m.shop_scrolls == 0
    assert m.completed_cycles == 1
    assert "3/3" in m.finish_reason


def test_two_rounds_each_count_once(templates):
    """preview 必须还原业务状态，正式提交每轮只计一次；多轮运行不设置永久收工锁。"""
    m = machine(templates)
    m.adopt_checked = True
    m.shop_scrolls = 1
    for expected in (1, 2):
        action, _ = m.preview(load("shop_bottom"))
        assert action is None
        assert m.completed_cycles == expected - 1
        assert m.next_action(load("shop_bottom")) is None
        assert m.completed_cycles == expected


def test_preview_does_not_advance_progress(templates):
    m = machine(templates)
    for _ in range(3):
        action, _state = m.preview(load("house"))
        assert action.name == "open-adopt"
        assert m.adopt_checked is False
        assert m.completed_cycles == 0


# ── 安全边界 ────────────────────────────────────────────────────────────────


def test_unknown_adopt_popup_stops_without_any_click(templates):
    """三条证据互相矛盾（只抹掉券图标）：安全停止，绝不点任何领养按钮。"""
    frame = load("adopt_popup_paid").copy()
    frame[883:951, 565:627] = 0
    m = machine(templates)
    with pytest.raises(UnrecognizedScreen, match="三条证据对不上"):
        m.next_action(frame)
    assert m.adopt_checked is False


def test_mixed_free_evidence_stops_instead_of_guessing(templates):
    """只认出「免费」但提示条没了 ⇒ 证据不齐，安全停止（不点免费也不点关闭）。

    这条守的是"宁可少领一次，也不在两种解释之间猜"：免费窗口一天只有一次，
    猜错就是花券或者白丢。
    """
    frame = load("adopt_popup_free").copy()
    frame[816:868, 700:866] = 0
    m = machine(templates)
    with pytest.raises(UnrecognizedScreen, match="三条证据对不上"):
        m.next_action(frame)


def test_black_frame_does_not_produce_a_click(templates):
    m = machine(templates)
    with pytest.raises(UnrecognizedScreen):
        m.next_action(np.zeros((1080, 1920, 3), dtype=np.uint8))


def test_paid_state_never_clicks_a_ticket_button(templates):
    """付费态只允许点「点击关闭」；免费领养按钮坐标不在动作里。"""
    m = machine(templates)
    action = m.next_action(load("adopt_popup_paid"))
    assert action.name == "close-adopt"
    assert action.point == (992, 1038)
    assert "不执行付费领养；选择底部「点击关闭」" in action.reason


def test_free_state_adopts_without_spending_anything(templates):
    """免费态（券图标也在）：点的是「免费」二字，目标是领养结果，不花券。"""
    m = machine(templates)
    action = m.next_action(load("adopt_popup_free"))
    assert action.name == "adopt-free"
    assert action.target_pages == ("领养结果",)
    assert action.point == (640, 913)
    assert m.adopt_checked is True


def test_result_popup_only_closes_never_adopts_again(templates):
    """结果弹窗只点「点击关闭」；右下「再领养一次」要花券，坐标不在动作里。"""
    m = machine(templates)
    action = m.next_action(load("adopt_result"))
    assert action.name == "dismiss-result"
    # 关掉结果弹窗露出的是下面的领养弹窗（2026-11-16 实跑实测），不是小屋。
    assert action.target_pages == ("领养宠物",)
    assert action.point == (992, 1038)
    assert "再领养一次" in action.reason


def test_bright_row_opens_the_purchase_dialog(templates):
    """亮态 + 开饲料购入 ⇒ 先开确认框；落点由商品名派生，且在画布内。"""
    m = machine(templates, buy_food=True)
    action = m.next_action(load("shop_bottom_bright"))
    assert action.name == "open-purchase"
    assert action.target_pages == ("购买确认",)
    assert 0 <= action.point[0] < 1920 and 0 <= action.point[1] < 1080
    assert "一般饲料" in action.reason
    assert m.pending_buy is not None and m.pending_buy[0] == "food"


def test_purchase_dialog_confirms_on_the_green_button(templates):
    """确认框里点绿「购买」，点完记下这一轮已经买过饲料、清掉待确认标记。"""
    m = machine(templates, buy_food=True)
    assert m.next_action(load("shop_bottom_bright")).name == "open-purchase"
    action = m.next_action(load("purchase_modal"))
    assert action.name == "confirm-purchase"
    assert action.target_pages == ("宠物商店",)
    # 落点必须在绿色「购买」二字里：2026-11-17 真机诊断帧实测中心 (1227, 749)。
    # 旧断言按 y 900..980 写，是自造的坐标，真机按钮根本不在那儿。
    assert 1180 <= action.point[0] <= 1300 and 708 <= action.point[1] <= 798, action.point
    # 2026-12-05：点绿「购买」只算提交一次，回店核对配额变化后才计入已买。
    assert m.bought_rows == []
    assert m.receipt_buy is None
    assert m.pending_buy == ("food", 535)


def test_redesigned_purchase_dialog_confirms_on_the_moved_button(templates):
    """购买弹窗渲染变体：标题/问句参考分数 0.7897/0.6048（门槛 0.80），购买按钮中心从 y=801 移至 y=921。判页与点击落点均须跟随当前证据。"""
    m = machine(templates, buy_food=True)
    assert m.next_action(load("shop_bottom_bright")).name == "open-purchase"
    action = m.next_action(load("purchase_modal_v2"))
    assert action.name == "confirm-purchase"
    assert action.target_pages == ("宠物商店",)
    assert 1180 <= action.point[0] <= 1300 and 838 <= action.point[1] <= 898, action.point


def test_toy_dialog_confirms_when_single_digit_price_is_unreadable(templates):
    """玩具单件确认框的单价读不出也不拦，同行商品、货币与授权数量仍须一致。"""
    m = machine(templates, buy_food=False, buy_toys=True)
    trigger = m.next_action(load("shop_bottom_bright"))
    assert trigger.name == "open-purchase" and m.pending_buy[0] == "toys"
    action = m.next_action(load("purchase_modal_toy_live_20261210"))
    assert action.name == "confirm-purchase"
    assert action.target_pages == ("宠物商店",)
    assert 1180 <= action.point[0] <= 1300 and 708 <= action.point[1] <= 798, action.point


def test_other_routes_purchase_dialog_is_not_a_pet_purchase(templates):
    """企鹅数量弹窗与新版宠物购买弹窗是同款皮肤，不能串到这条路线来。

    那一帧上 v2 标题/问句和绿「购买」都是 1.0000 —— 唯一能证伪的是底页
    「宠物商店」标题：宠物弹窗 0.9998、企鹅 0.4741（阈 0.80）。
    判据若把这个排他锚点摘掉，本路线就会在别人的弹窗上点绿色「购买」。
    """
    import cv2

    path = (
        ROOT
        / "tests"
        / "fixtures"
        / "epic7_penguin_purchase"
        / "quantity_initial.png"
    )
    data = path.read_bytes()
    bgr = cv2.imdecode(np.frombuffer(data, np.uint8), cv2.IMREAD_COLOR)
    frame = cv2.cvtColor(bgr, cv2.COLOR_BGR2RGB)
    assert machine(templates).observe_page(frame) is None


def test_purchase_dialog_without_a_pending_buy_stops(templates):
    """无待确认购买记录时，两颗按钮都不点击。"""
    m = machine(templates)
    with pytest.raises(ShopScanUnconfirmed, match="无待确认购买记录"):
        m.next_action(load("purchase_modal"))


def test_grey_rows_never_buy_even_with_options_on(templates):
    """三行全灰（0/3、0/1、0/1）⇒ 开了购入也不买，正常收工。"""
    m = machine(templates, buy_food=True, buy_toys=True)
    assert m.next_action(load("shop_bottom")) is None
    assert m.completed_cycles == 1


def test_weekly_cooldown_rows_never_buy(templates):
    """周额度用尽时三行灰态不得购买；小时与天数的冷却变体均依靠共有文字「后可购买」判定。"""
    m = machine(templates, buy_food=True, buy_toys=True)
    assert m.next_action(load("shop_bottom_weekly_cooldown")) is None
    assert m.completed_cycles == 1
    assert m.pending_buy is None


def test_switches_off_means_no_click_on_bright_rows(templates):
    """亮态但两个开关都关着 ⇒ 一个点击都不发。"""
    m = machine(templates)
    assert m.next_action(load("shop_bottom_bright")) is None
    assert m.pending_buy is None


def test_same_row_is_never_bought_twice_in_one_cycle(templates):
    """同一行一轮只买一次：饲料买完仍是 2/3 亮态，不许在同一行回购。"""
    m = machine(templates, buy_food=True)
    m.bought_rows.append(("food", 535))
    assert m.next_action(load("shop_bottom_bright")) is None


def test_both_toy_rows_get_their_own_purchase(templates):
    """两行宠物玩具是两种商品：买掉第一行之后，第二行照样要买。"""
    m = machine(templates, buy_toys=True)
    m.bought_rows.append(("toys", 753))
    action = m.next_action(load("shop_bottom_bright"))
    assert action.name == "open-purchase"
    # 第二行玩具的按钮在画面更下方（名字 1023 + 40）。
    assert abs(action.point[1] - 1011) <= 8, action.point


def test_toys_buy_the_topmost_bright_row(templates):
    """玩具有两行：一轮只买最上面那行，点的是它自己的购买按钮（名字 +531/+40）。"""
    m = machine(templates, buy_toys=True)
    action = m.next_action(load("shop_bottom_bright"))
    assert action.name == "open-purchase"
    assert m.pending_buy == ("toys", 753)
    assert abs(action.point[0] - 1651) <= 6 and abs(action.point[1] - 793) <= 6, action.point


def test_row_still_looks_buyable_after_one_purchase(templates):
    """购买后配额由 3/3 变 2/3，但按钮仍亮；同轮禁止回购依赖逐行记账，而非冷却文字。"""
    m = machine(templates, buy_food=True)
    assert m.observe_page(load("purchase_done")) is PetAdoptionState.SHOP
    assert m.next_action(load("purchase_done")).name == "open-purchase"


def replay_purchase(templates, wait_frames, *, buy_food=True, buy_toys=False, modal=None):
    bright = load("shop_bottom_bright")
    modal = load("purchase_modal") if modal is None else modal
    captures = iter([bright, bright, modal, modal, *wait_frames])
    last = modal
    elapsed = 0.0
    actions = []

    def capture():
        nonlocal last, elapsed
        elapsed += 3
        current = next(captures, last)
        if isinstance(current, Exception):
            raise current
        last = current
        return current

    runtime = Runtime(
        capture, lambda point: actions.append(point), monotonic=lambda: elapsed,
    )
    m = machine(templates)
    runner = PetAdoptionRunner(
        m, runtime, sleep=lambda _: None, poll_seconds=0.0,
        buy_food=buy_food, buy_toys=buy_toys,
    )
    return m, runner, actions


def test_purchase_counts_only_after_the_row_quota_text_changes(templates):
    bright, modal, done = (load(name) for name in (
        "shop_bottom_bright", "purchase_modal", "purchase_done",
    ))
    m, runner, actions = replay_purchase(templates, [
        modal, bright, done, done, done, done,
    ])

    assert runner.run(max_cycles=1) == 1
    assert len(actions) == 2
    assert m.bought_rows == m.submitted_rows == [("food", 535)]
    assert m.receipt_buy is None
    assert "一般饲料 1 件" in runner.route_note()


def test_greyed_out_row_counts_as_purchased(templates):
    """买完最后一次整行变灰：数字读不出走不通「数额减 1」，靠冷却标记兜住仍算买成。"""
    bright = load("shop_bottom_bright")
    cooldown = load("shop_bottom_weekly_cooldown")
    m = machine(templates)
    quote = read_shop_row(bright, 535, SUPPLY_ROW)
    assert quote is not None and quote.name == "一般饲料"
    m.pending_quote = quote

    assert m._verify_purchase_receipt(cooldown)


def test_greyed_out_row_counts_as_purchased_by_gray_button(templates):
    """冷却文字认不出时，整行买空靠购买按钮变灰兜住（模拟器灰态夹具）。"""
    bad = replace(templates, shop_cooldown=np.full_like(templates.shop_cooldown, 255))
    bright = load("shop_bottom_bright")
    grey = load("shop_bottom_weekly_cooldown")
    m = machine(bad)
    quote = read_shop_row(bright, 535, SUPPLY_ROW)
    assert quote is not None
    m.pending_quote = quote

    assert m._verify_purchase_receipt(grey)


def test_bright_row_is_not_mistaken_for_greyed_out(templates):
    """同行还亮着（没买到）时不得被当成变灰买成，否则漏买会被记成买过。"""
    bright = load("shop_bottom_bright")
    m = machine(templates)
    quote = read_shop_row(bright, 535, SUPPLY_ROW)
    assert quote is not None
    m.pending_quote = quote

    assert not m._verify_purchase_receipt(bright)


@pytest.mark.parametrize("change", ["unchanged", "left", "neighbor"])
def test_same_quota_frame_waits_for_receipt_then_times_out(templates, change):
    """确认框已关、同行配额却没扣：不重买、不重发，按「待确认」收尾。

    入口/出口标志已表明这一下发出过，但配额读数不支持入账 ⇒ 等回执；
    等不到就是待对账现场（不回大厅、标待确认），不是普通失败。
    """
    bright = load("shop_bottom_bright")
    changed = bright.copy()
    if change == "left":
        changed[516:547, 805:905] = 255 - changed[516:547, 805:905]
    elif change == "neighbor":
        changed[772:820, 1480:1564] = load("shop_bottom")[772:820, 1480:1564]
    m, runner, actions = replay_purchase(templates, [changed])

    with pytest.raises(PurchaseReceiptUnclear, match="请对账实际扣费"):
        runner.run(max_cycles=1)

    assert len(actions) == 2
    assert m.bought_rows == []
    assert m.receipt_buy == ("food", 535)
    assert m.submitted_rows == [("food", 535)]


def test_still_visible_purchase_modal_is_retried_by_the_public_path(templates):
    """购买弹窗点完还挂着 = 这一下没生效：按公共口径同名补点，而不是只提交一次。"""
    m, runner, actions = replay_purchase(templates, [load("purchase_modal")])

    with pytest.raises(PurchaseReceiptUnclear):
        runner.run(max_cycles=1)

    assert len(actions) == 5, f"一次打开弹窗、四次确认输入：{actions}"
    assert runner._action_retry_seconds("confirm-purchase") == 5.0
    assert runner._action_retry_seconds("open-purchase") == 5.0
    assert runner._action_retry_seconds("scroll-shop") == 8.0
    assert m.bought_rows == []
    assert m.receipt_buy == ("food", 535)


def test_runner_cannot_confirm_a_modal_for_another_item(templates):
    m, runner, actions = replay_purchase(
        templates, [], buy_food=False, buy_toys=True, modal=load("purchase_modal"),
    )

    with pytest.raises(RuntimeError, match="授权数量不一致"):
        runner.run(max_cycles=1)

    assert len(actions) == 1
    assert not m.submitted_rows and not m.bought_rows


def test_switches_off_says_supplies_purchase_not_enabled(templates):
    m = machine(templates)
    m.adopt_checked = True
    m.next_action(load("shop_bottom"))
    assert "用品未开启购买" in m.finish_reason


def test_preview_does_not_mark_the_row_as_bought(templates):
    """试算两帧稳定确认不许把「已购买」提前记上，否则真跑就不买了。"""
    m = machine(templates, buy_food=True)
    m.preview(load("shop_bottom_bright"))
    assert m.pending_buy is None and m.bought_rows == []
    assert m.next_action(load("shop_bottom_bright")).name == "open-purchase"


def test_scroll_is_bounded(templates):
    """滑到底判据一直不出现时不许无限下滑。"""
    m = machine(templates)
    m.shop_scrolls = 3
    with pytest.raises(UnrecognizedScreen, match="仍未看到三件宠物用品"):
        m.next_action(load("shop_top"))


def test_every_action_declares_an_exit_contract(templates):
    """新增路线准入：换页动作带 target_pages，同页动作带 in_page_evidence。"""
    m = machine(templates)
    seen = []
    for name in ["house", "adopt_popup_paid", "house_after_adopt", "shop_top"]:
        action = m.next_action(load(name))
        assert action.source_page
        assert bool(action.target_pages) ^ bool(action.in_page_evidence)
        seen.append(action.name)
    assert seen == ["open-adopt", "close-adopt", "open-shop", "scroll-shop"]


# ── 开局接力 ────────────────────────────────────────────────────────────────


@pytest.mark.parametrize(
    ("fixture", "expected_entry"),
    [
        ("house", "pet_house"),
        ("house_after_adopt", "pet_house"),
        ("adopt_popup_paid", None),
        ("shop_bottom", None),
    ],
)
def test_resume_probe_uses_runtime_criteria(templates, fixture, expected_entry):
    m = machine(templates)
    point = detect_resume_point(m, load(fixture))
    assert point is not None
    assert point.entry == expected_entry


def test_resume_probe_rejects_unrelated_pages(templates):
    assert detect_resume_point(machine(templates), load("lobby")) is None
    assert detect_resume_point(machine(templates), load("quick_menu")) is None


def test_page_observation_does_not_scan_repeat_rows(templates, monkeypatch):
    m = machine(templates)
    calls = []
    original = m._read_atom

    def locate(screen, name):
        calls.append(name)
        return original(screen, name)

    monkeypatch.setattr(m, "_read_atom", locate)
    m.observe_page(load("shop_bottom"))
    assert set(calls) == set(m.templates.evidence.page_atom_keys())
    assert not {"shop_cooldown", "supply_toy_name", "supply_food_name"}.intersection(calls)
    assert templates.evidence.atom("shop_cooldown").cardinality == "repeated"
    assert templates.evidence.atom("supply_toy_name").cardinality == "repeated"

def test_purchase_variants_share_production_and_diagnostic_verdict(templates):
    m = machine(templates)
    profile = templates.evidence
    assert profile.strict_native
    for fixture, index in (("purchase_modal", 0), ("purchase_modal_v2", 1)):
        screen = load(fixture)
        reading = m._read_atom(screen, "confirm_question")
        assert reading.truth is EvidenceTruth.PRESENT and reading.selected_index == index
        inspection = inspect_profile(screen, profile, profile.template_root)
        assert inspection.pages["pet_adoption.purchase"] is EvidenceState.SAFE
        assert inspection.atoms["confirm_question"].center == reading.candidate.center


def test_invalid_purchase_variant_never_falls_through_to_shop(templates):
    bad = replace(templates, confirm_title_v2=np.full_like(templates.confirm_title_v2, 255))
    m = machine(bad, buy_food=True)
    m.pending_buy = ("food", 535)
    screen = load("purchase_modal")
    assert m.observe_page(screen) is None
    with pytest.raises(UnrecognizedScreen):
        m.next_action(screen)
    assert m.pending_buy == ("food", 535) and not m.bought_rows


def test_unknown_free_indicator_is_not_exhausted_free_allowance(templates):
    bad = replace(templates, free_adopt_hint=np.full_like(templates.free_adopt_hint, 255))
    m = machine(bad)
    with pytest.raises(UnrecognizedScreen, match="三条证据对不上"):
        m.next_action(load("adopt_popup_paid"))
    assert not m.adopt_checked


@pytest.mark.parametrize("key", ("supply_food_name", "supply_toy_name"))
def test_unknown_supply_name_never_authorizes_purchase_or_finish(templates, key):
    bad = replace(templates, **{key: np.full_like(getattr(templates, key), 255)})
    m = machine(bad, buy_food=(key != "supply_toy_name"), buy_toys=(key == "supply_toy_name"))
    with pytest.raises(UnrecognizedScreen):
        m.next_action(load("shop_bottom_bright"))
    assert m.pending_buy is None and m.completed_cycles == 0 and not m.finish_reason


def test_sold_out_detection_does_not_depend_on_cooldown_text(templates):
    """冷却文字认不出时，购买按钮变灰仍能把三行判成买空，不停路线也不误买。"""
    bad = replace(templates, shop_cooldown=np.full_like(templates.shop_cooldown, 255))
    m = machine(bad, buy_food=True, buy_toys=True)
    assert m.next_action(load("shop_bottom")) is None
    assert m.pending_buy is None and m.completed_cycles == 1


def _blank_currency(screen: np.ndarray, row_y: int) -> np.ndarray:
    """在现有亮态夹具上抹掉指定行的货币图标，模拟「这一行读不出来」。"""
    out = screen.copy()
    x, dy = SUPPLY_ROW.currency
    # 行 y 有 ±2px 抖动，抹一块比图标更宽的带，确保任何落点都量不到图标。
    out[row_y + dy - 26 : row_y + dy + 26, x - 24 : x + 24] = 0
    return out


def test_unreadable_row_is_skipped_and_next_item_still_considered(templates):
    """饲料行读数不完整：只跳过这一行，继续看玩具，不因单行停整条路线。"""
    screen = _blank_currency(load("shop_bottom_bright"), 535)
    m = machine(templates, buy_food=True, buy_toys=True)
    action = m.next_action(screen)
    assert action.name == "open-purchase"
    assert m.pending_buy is not None and m.pending_buy[0] == "toys"
    assert any("读数不完整" in note for note in m.scan_notes)


def test_all_unreadable_rows_finish_with_notes_instead_of_stopping(templates):
    """三行都读不出来：不抛异常、不误买，收工结论里逐行报「未购买」。"""
    screen = load("shop_bottom_bright")
    for row_y in (535, 754, 972):
        screen = _blank_currency(screen, row_y)
    m = machine(templates, buy_food=True, buy_toys=True)
    assert m.next_action(screen) is None
    assert m.pending_buy is None and m.completed_cycles == 1
    assert "读数不完整" in m.finish_reason


# ---- 2026-12-04 现场：PC 免费领养弹窗（原仓库诊断帧，未入库）----------------
PC_DIAGNOSTICS = Path(
    r"D:/AI/codex/auto_game/auto_game_unified/runtime_diagnostics/epic7_pet_adoption"
)
_FREE_LIVE = PC_DIAGNOSTICS / "20261204_084904_037289_timeout_house.png"


def _live_frame(path: Path) -> np.ndarray:
    import cv2

    from auto_game_unified.core.image_io import imread
    raw = imread(str(path), cv2.IMREAD_COLOR)
    assert raw is not None, f"缺现场帧 {path}"
    return cv2.cvtColor(raw, cv2.COLOR_BGR2RGB)


@pytest.mark.skipif(not _FREE_LIVE.is_file(), reason="本机没有 2026-12-04 的 PC 领养弹窗帧")
def test_pc_free_popup_is_read_from_title_and_quota_text(templates):
    """PC 免费领养弹窗：标题 0.6924、免费说明 0.5755，低于 0.80，按钮免费文字 0.9360；须在同页证据成立时生成 adopt-free。"""
    frame = _live_frame(_FREE_LIVE)
    m = machine(templates)

    assert m.observe_page(frame) is PetAdoptionState.ADOPT_POPUP
    # 标题与额度文案的模板读数都不过阈；能认出来靠的是同页文字。
    assert m._locate(frame, "adopt_modal_title") is not None
    assert m._read_atom(frame, "free_adopt_hint").truth is EvidenceTruth.ABSENT

    action = m.next_action(frame)

    assert action.name == "adopt-free"
    # 落点在左按钮「免费」二字上，不是付费券、也不是十连。
    assert 580 <= action.point[0] <= 900 and 868 <= action.point[1] <= 968, action.point


@pytest.mark.skipif(not _FREE_LIVE.is_file(), reason="本机没有 2026-12-04 的 PC 领养弹窗帧")
def test_pc_free_popup_stops_when_the_quota_text_disappears(templates):
    """反例：免费额度文案读不到时不点免费，按证据冲突停手。"""
    frame = _live_frame(_FREE_LIVE)
    frame[798:878, 650:910] = 0
    m = machine(templates)

    with pytest.raises(UnrecognizedScreen):
        m.next_action(frame)

    assert not m.adopt_checked


@pytest.mark.parametrize("backend", ("emulator", "pc"))
@pytest.mark.parametrize(
    ("fixture", "action_name"),
    (
        ("shop_bottom_bright", "open-purchase"),
        ("shop_bottom_weekly_cooldown", None),
        ("shop_bottom_scrolled", None),
        ("purchase_done", "open-purchase"),
    ),
)
def test_supply_original_view_preserves_route_decision_and_trace(
    templates, monkeypatch, backend, fixture, action_name,
):
    from auto_game_unified.core.recognition_trace import note_frame, recognition_scope
    from auto_game_unified.games.epic7 import pet_adoption

    screen = load(fixture)
    scan = pet_adoption.scan_repeated_with_fallback
    calls = []

    def observed(name, pixels, template, threshold, **kwargs):
        assert np.shares_memory(pixels, screen)
        x, y, w, h = templates.evidence.atom(name).region
        assert kwargs["reference_size"] == (w, h)
        assert kwargs["region"] == (0, 0, w, h)
        np.testing.assert_array_equal(pixels, screen[y:y+h, x:x+w])
        calls.append(name)
        return scan(name, pixels, template, threshold, **kwargs)

    monkeypatch.setattr(pet_adoption, "scan_repeated_with_fallback", observed)
    m = machine(templates, buy_food=True, buy_toys=True)
    with matching_backend(backend), recognition_scope() as trace:
        note_frame(screen)
        action = m.next_action(screen)
    scan_events = [event for event in trace.events if event["name"] == "repeated_scan"]
    assert (action.name if action else None) == action_name
    assert (m.pending_buy is not None) is (action_name == "open-purchase")
    assert m.completed_cycles == (1 if action is None else 0)
    assert bool(m.finish_reason) is (action is None)
    assert calls and scan_events and all(event["frame"] == 1 for event in scan_events)
    assert all(event["coordinate_space"] == "game_content_px" for event in scan_events)


@pytest.mark.parametrize(
    ("route", "fixture"),
    (
        ("pet", "shop_bottom_bright"),
        ("pet", "purchase_done"),
        ("pet", "purchase_modal"),
        ("pet", "shop_bottom_weekly_cooldown"),
        ("maze", "shop"),
        ("maze", "shop_clipped_bottom_row_live_20261019"),
        ("maze", "shop_mostly_bought"),
    ),
)
def test_shared_purchase_crop_preserves_real_row_decisions_and_diagnostics(
    templates, monkeypatch, route, fixture,
):
    from auto_game_unified.core.recognition_trace import note_frame, recognition_scope
    from auto_game_unified.games.epic7.evidence import shop_purchase
    from auto_game_unified.tests.test_labyrinth_stone import build_machine, frame

    screen = load(fixture) if route == "pet" else frame(fixture)
    original = shop_purchase._patch
    uses = []

    def observed(image, box, **kwargs):
        uses.append((image is screen, box))
        return original(image, box, **kwargs)

    def independent_pixels(image, box, **kwargs):
        x, y, w, h = box
        if x < 0 or y < 0 or x + w > image.shape[1] or y + h > image.shape[0]:
            return image[:0, :0]
        return image[y:y + h, x:x + w]

    def run():
        subject = (
            machine(templates, buy_food=True, buy_toys=True)
            if route == "pet" else build_machine(entered=True, teleported=True)
        )
        if fixture == "purchase_modal":
            assert subject.next_action(load("shop_bottom_bright")).name == "open-purchase"
        with recognition_scope() as trace:
            note_frame(screen)
            action = subject.next_action(screen)
        if fixture == "purchase_modal":
            assert action.name == "confirm-purchase"
        return action, trace.events

    monkeypatch.setattr(shop_purchase, "_patch", observed)
    actual = run()
    # 已售罄的宠物用品可以在报价格之前结束，其他场景确认确实走了共用裁图。
    if fixture != "shop_bottom_weekly_cooldown":
        assert any(from_screen for from_screen, _ in uses)
    monkeypatch.setattr(shop_purchase, "_patch", independent_pixels)
    assert actual == run()


def test_shared_purchase_crop_preserves_bounded_local_and_invalid_boxes():
    from auto_game_unified.games.epic7.evidence.shop_purchase import _patch

    source = load("shop_bottom_bright")
    for image in (source, source[:1000, :1900]):
        for x, y, w, h in ((55, 50, 32, 20), (1010, 480, 280, 40), (1890, 910, 70, 45)):
            actual = _patch(image, (x, y, w, h))
            if x + w <= image.shape[1]:
                assert np.array_equal(actual, image[y:y + h, x:x + w])
            else:
                assert not actual.size
    assert not _patch(source, (-1, 80, 20, 20)).size
    assert not _patch(source, (90, 1080, 40, 20)).size


@pytest.mark.parametrize("backend", ["emulator", "pc"])
@pytest.mark.parametrize(("name", "expected", "point", "target"), [
    ("adopt_popup_free", "adopt-free", (640, 913), PetAdoptionState.ADOPT_RESULT),
    ("adopt_popup_paid", "close-adopt", (992, 1038), PetAdoptionState.HOUSE),
    ("adopt_result", "dismiss-result", (992, 1038), PetAdoptionState.ADOPT_POPUP),
])
def test_raw_pet_adoption_keeps_free_and_paid_actions_separate(templates, backend, name, expected, point, target):
    with matching_backend(backend):
        action = machine(templates).next_action(load(name))
    assert action.name == expected
    assert action.frame_size == frame_geometry.RENDER_SIZE
    assert action.point == point
    assert action.target_pages == (state_label(target),)

@pytest.mark.parametrize("backend", ["pc", "emulator"])
def test_pet_shop_purchase_drag_and_receipt(monkeypatch, tmp_path, backend):
    from auto_game_unified.tests.fixture_images import require_original_frame
    from auto_game_unified.tests.test_shared_pc_business_replay import _replay_pet_adoption

    require_original_frame(monkeypatch)
    _replay_pet_adoption(monkeypatch, tmp_path, backend, buy_food=True)
