"""迷宫强化石（``labyrinth_stone``）的判据测试。

三条硬要求（都是本项目踩过的坑）：

1. **拿真夹具跑**：判据写反 / 阈值抄错 / 名字拼错，全都表现为「永远认不出」，
   单看代码看不出来。本文件每张断言都建立在 ``tests/fixtures/epic7_labyrinth_stone``
   里那 20 张实拍帧上。
2. **必须有真 Runner 级的用例**：两次事故都发生在**状态机与主循环之间**
   （判据写对了却没接上）。只测 ``next_action`` 是测不出来的 —— 必须让真
   ``ModeRunnerBase.run()`` 把整条链走一遍。
3. **每个动作都要有转场契约**：``_REQUIRE_TRANSITION_CONTRACT`` 只保证「缺声明会抛错」，
   不保证「声明的是对的」；这里逐个动作点名核对。

⚠️ 画面一律转 RGB：``load_template`` 会把模板转成 RGB，用 BGR 读夹具会让蓝色控件的
分数凭空掉一大截（蓝菱形实测 1.0000 → 0.2528）。
"""

from collections.abc import Iterable, Iterator
from pathlib import Path

import cv2
from auto_game_unified.core.image_io import imread
import numpy as np
import pytest

from auto_game_unified.core import frame_geometry
from auto_game_unified.core.runtime import PurchaseReceiptUnclear, SceneEvidenceUnconfirmed, ShopScanUnconfirmed
from auto_game_unified.games.epic7 import labyrinth_stone
from auto_game_unified.games.epic7.evidence.shop_refresh import raw_list_fingerprint
from auto_game_unified.games.epic7.template_paths import TemplateDir, resolve_template_dir
from auto_game_unified.games.epic7.labyrinth_stone import (
    LabyrinthStoneRunner,
    LabyrinthStoneState,
    detect_resume_point,
)
from auto_game_unified.games.epic7.unknown_screen import UnrecognizedScreen
from auto_game_unified.tests.fixture_images import iter_named_frames

ROOT = Path(__file__).resolve().parents[1]
TEMPLATE_ROOT = ROOT / "games" / "epic7" / "templates"
FIXTURES = ROOT / "tests" / "fixtures" / "epic7_labyrinth_stone"
REFERENCE_SIZE = (1920, 1080)


def frame(name: str) -> np.ndarray:
    raw = imread(str(FIXTURES / f"{name}.png"), cv2.IMREAD_COLOR)
    assert raw is not None, f"缺夹具 {name}.png"
    return cv2.cvtColor(raw, cv2.COLOR_BGR2RGB)


def build_machine(**flags):
    from auto_game_unified.games.epic7.modes import get_mode

    spec = get_mode("labyrinth_stone")
    machine = spec.build_machine(TEMPLATE_ROOT, spec.default_state)
    for key, value in flags.items():
        setattr(machine, key, value)
    return machine


# ---- ① 每张夹具认得出它该认的那一页 -------------------------------------------

PAGE_CASES = [
    ("battle_menu", LabyrinthStoneState.BATTLE_MENU),
    ("labyrinth_list", LabyrinthStoneState.LABYRINTH_LIST),
    ("labyrinth_detail", LabyrinthStoneState.LABYRINTH_DETAIL),
    ("detail_after_giveup", LabyrinthStoneState.LABYRINTH_DETAIL),
    ("team_ready", LabyrinthStoneState.TEAM),
    ("story", LabyrinthStoneState.STORY),
    ("room", LabyrinthStoneState.ROOM),
    ("room_entering", LabyrinthStoneState.ROOM),
    ("room_west", LabyrinthStoneState.ROOM),
    # ⚠️ 这一张是整套判据里最容易翻车的一组：迷宫房间与真战斗**左上角都挂着士气笑脸**，
    # 唯一的差别是底部那条回合条。顺序排反了这里就会红。
    ("battle", LabyrinthStoneState.BATTLE),
    ("map", LabyrinthStoneState.MAP),
    ("map_pinned", LabyrinthStoneState.MAP),
    ("teleport_confirm", LabyrinthStoneState.TELEPORT_CONFIRM),
    ("unknown_dialog", LabyrinthStoneState.UNKNOWN_DIALOG),
    ("merchant_room", LabyrinthStoneState.MERCHANT_ROOM),
    ("shop", LabyrinthStoneState.SHOP),
    ("shop_mostly_bought", LabyrinthStoneState.SHOP),
    ("buy_confirm", LabyrinthStoneState.BUY_CONFIRM),
    ("pause_menu", LabyrinthStoneState.PAUSE),
    ("giveup_confirm", LabyrinthStoneState.GIVEUP),
    ("quick_menu", LabyrinthStoneState.QUICK_MENU),
    ("lobby", LabyrinthStoneState.LOBBY),
]


@pytest.mark.parametrize("fixture,expected", PAGE_CASES)
def test_fixture_is_recognised_as_its_page(fixture: str, expected: LabyrinthStoneState):
    machine = build_machine()
    assert machine.observe_page(frame(fixture)) is expected


# ---- ② 每一页想点的那一下（含点击坐标来自模板，不是写死的）--------------------

# (夹具, 状态机上的跨帧标记, 期望动作名, 期望出口)
#
# ⚠️ 跨帧标记是这套判据的关键：地图页 / 商人房 / 商店页的画面都和「迷宫房间」长得很像，
# 而「传送过了没」「商店逛完没」这些**画面上看不出来**，只能靠标记。
ACTION_CASES = [
    # ⚠️ 落点必须含「迷宫详情页」：PC 客户端上点「迷宫」卡片**直接进详情页**，
    # 中间的「迷宫列表」只在某些情况下出现（2026-11-03 08:48 实测漏写就报
    # 「迷宫列表未识别」、干等 45 秒）。
    ("battle_menu", {}, "open-labyrinth", ("迷宫列表", "迷宫详情页")),
    ("labyrinth_list", {}, "open-labyrinth-entry", ("迷宫详情页",)),
    ("labyrinth_detail", {}, "open-team", ("准备战斗页",)),
    (
        "team_ready",
        {},
        "start-battle",
        ("迷宫房间", "开场剧情", "迷宫内战斗（本路线不该出现）"),
    ),
    ("story", {"entered": True}, "skip-story", ("迷宫房间",)),
    ("room", {"entered": True}, "open-map", ("地图页",)),
    # 地图页：视口里没有商人 pin ⇒ 先拖；拖出来之后才点那个出口。
    ("map", {"entered": True}, "pan-map", ()),
    ("map_pinned", {"entered": True}, "use-exit-pin", ("传送确认弹窗",)),
    (
        "teleport_confirm",
        {"entered": True, "teleport_armed": True},
        "confirm-teleport",
        ("迷宫房间",),
    ),
    ("room_west", {"entered": True, "teleported": True}, "walk-west", ()),
    (
        "merchant_room",
        {"entered": True, "teleported": True},
        "open-shop",
        ("商店页",),
    ),
    ("shop", {"entered": True, "teleported": True}, "buy-stone", ("购买确认弹窗",)),
    ("battle", {"entered": True}, "open-pause", ("暂停菜单",)),
    ("pause_menu", {"entered": True}, "give-up", ("放弃战斗确认框",)),
    ("giveup_confirm", {"entered": True}, "confirm-give-up", ("迷宫详情页",)),
    # 详情页来两次，画面一模一样、下一步却相反 ⇒ 只看 ``entered``。
    ("detail_after_giveup", {"entered": True}, "open-quick-menu", ("右上角快捷菜单",)),
    ("quick_menu", {"entered": True}, "go-tavern", ("大厅",)),
    (
        "unknown_dialog",
        {"entered": True},
        "cancel-unknown-dialog",
        ("地图页", "迷宫房间", "商人房", "商店页"),
    ),
]


@pytest.mark.parametrize("fixture,flags,action,targets", ACTION_CASES)
def test_action_and_its_declared_exit(
    fixture: str, flags: dict, action: str, targets: tuple[str, ...]
):
    machine = build_machine(**flags)
    screen = frame(fixture)

    result = machine.next_action(screen)

    assert result is not None, f"{fixture} 上应该有动作，实际收工了"
    assert result.name == action
    assert result.target_pages == targets
    # 契约两半都不能空：从哪来 + 到哪去（同页动作用页内证据）。
    assert result.source_page, f"{action} 没声明来源页面"
    assert result.target_pages or result.in_page_evidence, (
        f"{action} 既没写去处也没写页内验收依据"
    )


def test_lobby_has_no_action_and_closes_the_pass():
    machine = build_machine(shop_done=True)
    assert machine.next_action(frame("lobby")) is None
    assert machine.completed_cycles == 1
    assert machine.state is LabyrinthStoneState.FINISHED


# ---- ③ 「选中的不是 1 区域」那一支 ---------------------------------------------
#
# ⚠️ **这条判据只有正例**：勘探那天拍到的详情页上选中的就是 1 区域
# （金色选中框 y 568~709、区域 1 标签中心 y=621、落差 69）。
# 「选中的是 2 区域」那一帧没有拍到 ⇒ 这里用把容差收紧到 5 的办法**模拟**，
# 只能证明「分支接上了、点的是 1 区域那一行的坐标」，证明不了落差阈值本身。
# 真机上第一次撞上会由主循环记日志 + 留诊断。


def test_switches_to_region_one_when_it_is_not_selected(monkeypatch):
    machine = build_machine()
    screen = frame("labyrinth_detail")

    assert machine.next_action(screen).name == "open-team"

    monkeypatch.setattr(labyrinth_stone, "REGION_ROW_TOLERANCE", 5)
    machine.entered = False
    switched = machine.next_action(screen)

    # 新口径：先把区域列表拖回顶部（拖的过程中固定选中槽逐行套过去），
    # 拖到上界仍不满足才退回点选。回落点仍是模板量出来的区域 1 标签中心。
    assert switched.name == "scroll-regions"
    assert switched.point == (1080, 569)
    assert switched.target_pages == ()
    assert switched.in_page_evidence, "同页动作必须写清页内验收依据"

    machine.region_scrolls = labyrinth_stone.MAX_REGION_SCROLLS
    fallback = machine.next_action(screen)
    assert fallback.name == "select-region-1"
    assert fallback.point == (1080, 569)


def test_selecting_region_one_is_sent_as_a_double_click():
    """区域行单击在 PC 上常被吞：同一坐标按人手节奏连点两下（与支线节点同口径）。

    12-10 现场同一坐标补点 4 次仍停在原页；双击是同一动作内的第二下，不改变
    主循环的重试次数与页内验收依据。
    """
    machine = build_machine()
    runtime = FakeRuntime([frame("labyrinth_detail")])
    assert runtime.capture().shape == (1080, 1920, 3)
    runner = LabyrinthStoneRunner(machine, runtime, sleep=lambda _: None, poll_seconds=0.0)

    runner._perform_action(
        machine._action(
            "select-region-1",
            point=(1080, 569),
            source_page="迷宫详情页",
            reason="测试",
        )
    )
    runner._perform_action(
        machine._action(
            "open-team",
            point=(1666, 994),
            source_page="迷宫详情页",
            target_pages=("准备战斗页",),
            reason="测试",
        )
    )

    assert runtime.clicks == [
        ((1080, 569), "select-region-1"),
        ((1080, 569), "select-region-1_2"),
        ((1666, 994), "open-team"),
    ]


# ---- ④ 地图：搜 → 拖 → 再搜，认不出就收工 --------------------------------------


def test_map_pans_until_the_merchant_pin_shows_up():
    machine = build_machine(entered=True)

    panned = machine.next_action(frame("map"))
    assert panned.name == "pan-map"
    assert panned.in_page_evidence, "拖动是同页动作，必须写清页内验收依据"

    pinned = machine.next_action(frame("map_pinned"))
    assert pinned.name == "use-exit-pin"
    # 坐标不是写死的：松鼠 pin 量出来在 (528,289)，出口 pin 在它的 (+171,-159) 处。
    assert pinned.point == (699, 78)


def test_map_closes_itself_after_three_pans():
    """拖到上限仍看不到目标 pin ⇒ 关地图收工，绝不在地图上原地打转。"""
    machine = build_machine(entered=True)

    screen = frame("map")
    runtime = FakeRuntime([screen])
    assert runtime.capture() is screen
    runner = LabyrinthStoneRunner(machine, runtime)
    for _ in range(6):
        assert machine.next_action(screen).name == "pan-map"
    assert machine.map_drags == 0

    for _ in range(labyrinth_stone.MAX_MAP_DRAGS):
        action = machine.next_action(screen)
        assert action.name == "pan-map"
        runner._perform_action(action)

    assert machine.next_action(screen).name == "close-map"
    assert machine.map_done is True
    assert machine.map_drags == len(runtime.swipes) == labyrinth_stone.MAX_MAP_DRAGS
    assert not runtime.clicks


@pytest.mark.parametrize("backend", ["pc", "emulator"])
def test_map_pan_budget_is_consumed_only_by_real_swipes(backend):
    """Repeated observation during the 8s retry wait cannot consume a gesture."""
    from auto_game_unified.core.matcher import matching_backend
    from auto_game_unified.core.runtime import ManualStop
    from auto_game_unified.games.epic7.modes import get_mode

    class StopAtMapClose(FakeRuntime):
        def click(self, point, name):
            super().click(point, name)
            if name == "close-map":
                raise ManualStop("test stop after observing close request")

    screen = frame("map")
    with matching_backend(backend):
        spec = get_mode("labyrinth_stone")
        machine = spec.build_machine(TEMPLATE_ROOT, spec.default_state)
        machine.mark_entered()
        runtime = StopAtMapClose([screen], step=1.0)
        runner = LabyrinthStoneRunner(machine, runtime, sleep=lambda _: None, poll_seconds=0.0)
        with pytest.raises(ManualStop, match="test stop"):
            runner.run(max_cycles=1)

    expected_swipe = (
        labyrinth_stone.MAP_PAN_START,
        labyrinth_stone.MAP_PAN_END,
        labyrinth_stone.MAP_PAN_DURATION_MS,
        "labyrinth-map-pan",
    )
    assert runtime.swipes == [expected_swipe] * labyrinth_stone.MAX_MAP_DRAGS
    assert machine.map_drags == len(runtime.swipes)
    assert [name for _, name in runtime.clicks] == ["close-map"]
    assert sum("地图拖动=输入调用返回" in line for line in runtime.messages) == labyrinth_stone.MAX_MAP_DRAGS
    assert not any("地图位移=已确认" in line for line in runtime.messages)



@pytest.mark.parametrize(("target", "expected"), [
    ((1160, 290), (-74, 0)),        # #261：右界仅超出10，向左拉回地图内侧
    ((-10, 290), (74, 0)),
    ((784, -7), (0, 75)),           # #261：第一帧，基准坐标上界外11
    ((784, 1074), (0, -74)),
    ((1160, -7), (-74, 75)),
    ((1536, 290), (-376, 0)),       # 单次幅度不超过既有搜索手势
    ((699, 78), (0, 0)),
])
def test_map_pan_correction_only_moves_outside_axes(target, expected):
    assert labyrinth_stone._map_pan_correction(target) == expected


@pytest.mark.parametrize("backend", ["emulator", "pc"])
def test_map_overflow_correction_reaches_clickable_exit_with_real_runner(backend, monkeypatch):
    from auto_game_unified.core.matcher import Match, matching_backend
    from auto_game_unified.core.runtime import ManualStop
    from auto_game_unified.games.epic7.modes import get_mode

    # Reported #261 physical coordinates. The page is a real fixture, with only
    # the merchant match injected.
    screen = frame("map_pinned")
    observed = {"pin": (989, 449)}

    class ReplayedMap(FakeRuntime):
        def swipe(self, start, end, duration_ms, name):
            super().swipe(start, end, duration_ms, name)
            observed["pin"] = tuple(p + e - a for p, a, e in zip(observed["pin"], start, end, strict=True))

        def click(self, point, name):
            super().click(point, name)
            if name == "use-exit-pin":
                raise ManualStop("exit point observed")

    with matching_backend(backend):
        spec = get_mode("labyrinth_stone")
        machine = spec.build_machine(TEMPLATE_ROOT, spec.default_state)
        machine.mark_entered()
        locate = machine._locate
        monkeypatch.setattr(
            machine, "_locate",
            lambda pixels, name, **kw: Match(observed["pin"], .9831)
            if name == "map_pin_merchant" else locate(pixels, name, **kw),
        )
        runtime = ReplayedMap([screen], step=1.0)
        runner = LabyrinthStoneRunner(machine, runtime, sleep=lambda _: None, poll_seconds=0.0)
        action = machine.preview(screen)[0]
        assert action.name == "pan-map" and action.map_pan_delta == (-74, 0)
        assert "(1160, 290)" in action.reason and "x=0~1150" in action.reason
        assert machine.map_drags == 0
        assert not machine.teleport_armed
        with pytest.raises(ManualStop, match="exit point observed"):
            runner.run(max_cycles=1)

    assert runtime.swipes == [(
        (575, 534),
        (501, 534),
        600,
        "labyrinth-map-pan",
    )]
    assert runtime.clicks == [((1086, 290), "use-exit-pin")]
    assert machine.map_drags == 1


def test_map_correction_direction_is_part_of_stable_signature(monkeypatch):
    from auto_game_unified.core.matcher import Match

    machine = build_machine(entered=True)
    runtime = FakeRuntime([])
    runner = LabyrinthStoneRunner(machine, runtime)
    screen = frame("map_pinned")
    locate = machine._locate
    predicted = {"pin": None}

    def locate_for_test(pixels, name):
        if name == "map_pin_merchant":
            return Match(predicted["pin"], .98) if predicted["pin"] is not None else None
        return locate(pixels, name)

    monkeypatch.setattr(machine, "_locate", locate_for_test)
    no_pin, outcome = machine.preview(screen)
    assert no_pin.map_pan_delta is None
    assert "未识别到商人标记" in no_pin.reason
    predicted["pin"] = (989, 449)
    overflow, outcome2 = machine.preview(screen)
    assert runner._stable_action_signature(no_pin, outcome) != runner._stable_action_signature(overflow, outcome2)
    predicted["pin"] = (-181, 449)
    opposite, outcome3 = machine.preview(screen)
    assert runner._stable_action_signature(overflow, outcome2) != runner._stable_action_signature(opposite, outcome3)
    predicted["pin"] = (989, 449)
    machine.map_drags = labyrinth_stone.MAX_MAP_DRAGS
    closed = machine.next_action(screen)
    assert closed.name == "close-map"
    assert "出口候选(1160, 290)超出地图范围" in machine.blocked_reason
    assert not runtime.swipes and not runtime.clicks

def test_map_pan_exception_stops_without_confirming_input(monkeypatch):
    machine = build_machine(entered=True)
    runtime = FakeRuntime([frame("map")], step=1.0)
    runner = LabyrinthStoneRunner(machine, runtime, sleep=lambda _: None, poll_seconds=0.0)

    def partial_input(*args, **kwargs):
        runtime.swipes.append(args)
        raise RuntimeError("uncertain input dispatch")

    monkeypatch.setattr(runtime, "swipe", partial_input)
    with pytest.raises(RuntimeError, match="uncertain input dispatch"):
        runner.run(max_cycles=1)

    assert len(runtime.swipes) == 1  # transport call attempted; outcome is uncertain
    assert machine.map_drags == 0
    assert not runtime.clicks
    assert not any("地图拖动=输入调用返回" in line for line in runtime.messages)


def test_map_pan_dry_run_does_not_consume_the_real_budget():
    machine = build_machine(entered=True)
    screen = frame("map")
    runtime = FakeRuntime([screen])
    runtime.dry_run = True
    assert runtime.capture() is screen
    runner = LabyrinthStoneRunner(machine, runtime)
    runner._perform_action(machine.next_action(screen))

    assert machine.map_drags == 0
    assert not runtime.clicks
    assert not any("地图拖动=输入调用返回" in line for line in runtime.messages)


def test_teleport_dialog_is_cancelled_when_the_route_did_not_ask_for_it():
    """地图上未取得传送授权的确认框只允许取消。"""
    machine = build_machine(entered=True)

    action = machine.next_action(frame("teleport_confirm"))

    assert action.name == "cancel-teleport"
    assert action.point == (802, 744)  # 弹窗左边的「取消」（模板量出来的）


def test_a_room_that_has_not_settled_yet_waits_instead_of_giving_up():
    """迷宫行走或淡入时地图按钮未命中须等待，不得直接放弃。真实淡入参考 0.337（阈值 0.80）；本测试用房间背景覆盖左上角模拟，不冒充真实淡入帧。"""
    machine = build_machine(entered=True)
    faded = frame("room").copy()
    faded[0:188, 0:260] = faded[560:748, 900:1160]

    assert machine.observe_page(faded) is LabyrinthStoneState.ROOM
    with pytest.raises(UnrecognizedScreen) as caught:
        machine.next_action(faded)

    assert "不放弃" in str(caught.value)
    assert machine.map_done is False, "「还没站稳」绝不能记成「地图这段认输了」"
    assert machine.blocked_reason == "", "没放弃就不该有「做不成」的原因"


def test_the_map_button_is_found_by_its_blue_blob_when_the_template_fades(monkeypatch):
    """菱形是半透明的，走路时会掉分 ⇒ 模板过不了阈时靠「左上角那坨蓝色」兜住。"""
    monkeypatch.setattr(labyrinth_stone, "MAP_BUTTON_MIN_SCORE", 1.01)  # 模板那条彻底失效
    machine = build_machine(entered=True)

    action = machine.next_action(frame("room"))

    assert action.name == "open-map"
    assert "蓝色块" in action.reason


def test_a_real_battle_in_the_labyrinth_is_given_up_with_its_own_reason():
    """撞上真战斗才撤 —— 回合条是**看得见的事实**，不是「没看见某个东西」。

    但要记下自己的原因：回家之后日志得写「撞上了战斗」，而不是「商店没有可买的强化石」。
    """
    machine = build_machine(entered=True)

    action = machine.next_action(frame("battle"))

    assert action.name == "open-pause"
    assert "战斗" in machine.blocked_reason


def test_walking_west_is_bounded():
    """往西走满 3 间房还没到商人 ⇒ 撤出，但**必须记下真实原因**（回家后报错）。"""
    machine = build_machine(entered=True, teleported=True)

    names = [machine.next_action(frame("room_west")).name for _ in range(4)]

    assert names == ["walk-west"] * 3 + ["open-pause"]
    assert "还没走到流浪商人" in machine.blocked_reason


# ---- ⑤ 商店：只买「强化石」，买过的行跳过 ---------------------------------------


def test_shop_buys_friendship_points_first_when_they_sit_on_top():
    """友情点数 18,000 属目标商品，按图标识别。混排顺序为友情点数、下级装备强化石、传说神器强化石、下级装备强化石、强化拳套；类别与按钮配对标定偏移 -82（错误反例 +139），强化拳套不得购买。"""
    machine = build_machine(entered=True, teleported=True)

    action = machine.next_action(frame("shop"))

    assert action.name == "buy-stone"
    assert action.point == (1792, 247), "最上面那行是友情点数，现在它是目标商品"


def test_shop_refuses_the_glove_row_that_is_the_only_one_still_alive():
    """``shop_mostly_bought`` 上唯一还亮着的那一行是**强化拳套**（18,000）⇒ 不点。

    ⚠️ 这是事故里**真的被买走**的那一行：4 行强化石都已买过（按钮变灰），
    只剩强化拳套亮着；旧判据借下一行「强化石」的类别把它认成了强化石。
    """
    machine = build_machine(entered=True, teleported=True)

    action = machine.next_action(frame("shop_mostly_bought"))

    assert action.name == "scroll-shop", "强化拳套不是强化石，一块都不许买"


def test_the_stone_name_lock_still_holds_when_the_category_pairing_slips(monkeypatch):
    """把类别配对**拨回事故那个错值**：光靠它就会去买强化拳套，石字锁必须兜住。

    这是「两道锁」里第二道存在的全部意义 —— 两条问的是不同的事，不会一起错。
    """
    monkeypatch.setattr(labyrinth_stone, "BUY_TO_CATEGORY_DY", 139)
    machine = build_machine(entered=True, teleported=True)

    assert machine.next_action(frame("shop_mostly_bought")).name == "scroll-shop"


def test_shop_skips_the_rows_that_are_already_bought(monkeypatch):
    """售罄行必须跳过：与秘密商店共用的 0/1 黄模板判售罄（实测售罄 0.93~0.99、可买 0.57，阈 0.72）。"""
    machine = build_machine(entered=True, teleported=True)

    assert machine.next_action(frame("shop")).name == "buy-stone"

    # 反证：把售罄门槛抬到 1 以上（等于撤掉这条判据），已经卖完的行就会被当成还能买。
    # shop_mostly_bought 上第一行名字读得出的售罄行是 (1792,356)「传说饰品强化石」。
    monkeypatch.setattr(labyrinth_stone, "SOLD_OUT_THRESHOLD", 1.01)
    machine = build_machine(entered=True, teleported=True)
    row = machine._buyable_row(frame("shop_mostly_bought"))
    assert row is not None
    assert row[0].center == (1792, 356)


def test_a_clipped_sold_out_row_is_not_bought():
    """裁切售罄行反例 shop_clipped_bottom_row_live_20261019：旧白字口径被邻行碎片抬到 239，现行 0/1 模板仍判售罄（0.9766），那行不许点。"""
    from auto_game_unified.games.epic7.evidence import labyrinth_stone as evidence

    screen = frame("shop_clipped_bottom_row_live_20261019")

    # 同时把「旧口径在这帧上确实会翻车」钉住 —— 反证必须指着真会发生的后果。
    half_w, half_h = evidence.BUY_PAD_HALF
    cx, cy = 1792, 1009
    wide_window = screen[cy - half_h : cy + half_h, cx - half_w : cx + half_w]
    assert int(wide_window.max(axis=2).max()) == 239, "旧口径应当被邻行碎片抬到 239"

    assert evidence.button_white_pixels(screen, (cx, cy)) == 3

    machine = build_machine(entered=True, teleported=True)
    action = machine.next_action(screen)

    # 2026-10-31：友情点数（(1792,791) 那行，图标判据）现在是目标商品 ⇒ 会买它；
    # 但**被裁掉的那行 (1792,1009) 仍然不能点** —— 那才是这条用例守的东西。
    assert action.name == "buy-stone"
    assert action.point == (1792, 791)
    assert action.point != (cx, cy), "被裁的售罄行（3 颗白字）居然被点了"


def test_sold_template_separates_sold_and_buyable_rows():
    """同一张 0/1 模板：售罄行 0.93+、可买行 0.57，阈值 0.72 两头都留够。"""
    machine = build_machine()
    sold = [
        machine._row_sold_out_score(frame("shop_mostly_bought"), y)
        for y in (139, 356, 574, 1009)
    ]
    live = [
        machine._row_sold_out_score(frame("shop"), y)
        for y in (247, 464, 682, 899)
    ]
    threshold = labyrinth_stone.SOLD_OUT_THRESHOLD

    assert min(sold) >= threshold + 0.1, sold
    assert max(live) <= threshold - 0.1, live


def test_bottom_shelf_sold_stones_are_skipped_instead_of_bought():
    """末屏唯一可买的是「强化拳套」（不是强化石）；三条已售罄强化石一律跳过。"""
    machine = build_machine(entered=True, teleported=True)

    action = machine.next_action(frame("shop_mostly_bought"))

    assert action.name == "scroll-shop"
    assert machine.buy_armed is False
    assert [center[1] for center in machine._sold_out_stone_rows(frame("shop_mostly_bought"))] == [
        356, 574, 1009,
    ]


def test_shop_refuses_a_row_whose_category_cannot_be_paired(monkeypatch):
    """强化石须按同一行类别配对；友情点数以商品图标识别（迷宫类别为召唤、秘密商店为货币）。破坏类别偏移后只能购买友情点数，不猜测强化石。"""
    machine = build_machine(entered=True, teleported=True)
    assert machine.next_action(frame("shop")).name == "buy-stone"

    monkeypatch.setattr(labyrinth_stone, "BUY_TO_CATEGORY_DY", 0)
    machine = build_machine(entered=True, teleported=True)
    action = machine.next_action(frame("shop"))
    assert action.name == "buy-stone"
    assert action.point == (1792, 247), "类别坏了之后只剩图标那一路：买友情点数"


# ---- ⑤ 附：秘密商店那几种书签也买（2026-11-07）--------------------------------

SHOP_FIXTURES = ROOT / "tests" / "fixtures" / "epic7_shop_refresh"

# 秘密商店真夹具里两张书签图标的实测中心（模板分 0.9815 / 0.966，阈 0.80）。
# 迷宫商店至今没有「恰好刷出书签」的真帧，接线验证用**真图标块 + 真商店版面**拼一张。
BOOKMARK_ICON_SOURCES = {
    "covenant_candidate": ("covenant_row_live_20260831", (901, 643)),
    "mystic_candidate": ("mystic_row_live_20260831", (901, 524)),
}


def shop_frame_with_bookmark_icon(kind: str) -> np.ndarray:
    """把秘密商店真帧里的书签图标，平移到迷宫商店「唯一还亮着」那行的图标位。

    只挪图标那一列（x 818~1006），不碰类别 / 商品名 / 购买按钮三列 —— 这一行的
    类别与名字仍写着「强化拳套」，能不能买就**只取决于图标判据**接没接上。
    """
    source_name, (sx, sy) = BOOKMARK_ICON_SOURCES[kind]
    raw = imread(str(SHOP_FIXTURES / f"{source_name}.png"), cv2.IMREAD_COLOR)
    assert raw is not None, f"缺夹具 {source_name}.png"
    source = cv2.cvtColor(raw, cv2.COLOR_BGR2RGB)
    frame_geometry.require_render_frame(source)
    half_w, half_h = 94, 70
    patch = source[sy - half_h : sy + half_h, sx - half_w : sx + half_w]
    assert patch.shape == (2 * half_h, 2 * half_w, 3)

    screen = frame("shop_mostly_bought").copy()
    # 该行按钮中心 (1792,791)，同一行的商品图标中心实测比它高 43 像素。
    tx, ty = 912, 748
    screen[ty - half_h : ty + half_h, tx - half_w : tx + half_w] = patch
    return screen


def test_three_target_icons_share_one_search_region_and_threshold():
    """三张商品图都在同一列、同一把尺子下找，别有谁偷偷换了区域或阈值。"""
    profile = build_machine().templates.evidence
    keys = (*BOOKMARK_ICON_SOURCES, "friendship_candidate")
    assert len({profile.atom(key).region for key in keys}) == 1
    assert len({profile.atom(key).threshold for key in keys}) == 1
    assert profile.atom("covenant_candidate").region == (830, 98, 200, 982)


@pytest.mark.parametrize("kind", list(BOOKMARK_ICON_SOURCES))
@pytest.mark.parametrize(
    "fixture",
    ["shop", "shop_mostly_bought", "shop_clipped_bottom_row_live_20261019"],
)
def test_bookmark_icons_never_false_positive_on_real_labyrinth_frames(fixture, kind):
    """真迷宫帧里没有书签 ⇒ 两张新图一颗都不许命中。

    实测最高分：圣约 0.559 / 神秘 0.391，离阈值 0.80 还有一大截 ⇒ 判据能证伪。
    """
    machine = build_machine()
    assert machine._locate_all(frame(fixture), kind) == []


@pytest.mark.parametrize("kind", list(BOOKMARK_ICON_SOURCES))
def test_copied_bookmark_icon_matches_original_physical_region_only(kind):
    """An explicitly composed icon negative control, not a real maze shop screenshot."""
    machine = build_machine(entered=True, teleported=True)
    original = frame("shop_mostly_bought")
    screen = shop_frame_with_bookmark_icon(kind)
    hits = machine._locate_all(screen, kind)
    assert len(hits) == 1
    assert hits[0].center == (912, 748)
    assert hits[0].score >= machine.templates.evidence.atom(kind).threshold
    x, dy, w, h = labyrinth_stone.MERCHANT_ROW.name
    y = 791 + dy
    np.testing.assert_array_equal(screen[y:y+h, x:x+w], original[y:y+h, x:x+w])
    np.testing.assert_array_equal(screen[:, 1010:], original[:, 1010:])


@pytest.mark.parametrize("kind", list(BOOKMARK_ICON_SOURCES))
def test_bookmark_icon_without_a_matching_item_name_cannot_authorize_purchase(kind):
    machine = build_machine(entered=True, teleported=True)
    screen = shop_frame_with_bookmark_icon(kind)
    row = machine._buyable_row(screen)
    assert row is not None and row[0].center == (1792, 791)
    assert row[3] == "强化拳套"
    with pytest.raises(ShopScanUnconfirmed, match="商品名未确认"):
        machine.next_action(screen)
    assert machine.pending_row is None and not machine.buy_armed and machine.bought == 0


@pytest.mark.parametrize("kind", list(BOOKMARK_ICON_SOURCES))
def test_bookmark_icon_cannot_authorize_mismatched_name_from_row_reader(kind, monkeypatch):
    # Independent safety decision with explicit mocked text; the real OCR case
    # above is not replaced. Matching the icon itself still uses actual pixels.
    machine = build_machine(entered=True, teleported=True)
    screen = shop_frame_with_bookmark_icon(kind)
    monkeypatch.setattr(labyrinth_stone, "read_shop_row_name", lambda *args: "强化拳套")
    row = machine._buyable_row(screen)
    assert row is not None and row[0].center == (1792, 791)
    assert row[2] == kind.removesuffix("_candidate")
    with pytest.raises(ShopScanUnconfirmed, match="商品名未确认"):
        machine._at_shop(screen)
    assert machine.pending_row is None and not machine.buy_armed and machine.bought == 0


def test_a_purchase_dialog_the_route_did_not_ask_for_is_cancelled():
    """不是本路线点出来的购买框 ⇒ 按取消。花的是真金白银，不能替人按「确定」。"""
    machine = build_machine(entered=True, teleported=True)

    action = machine.next_action(frame("buy_confirm"))

    assert action.name == "cancel-buy"
    assert action.point == (722, 763)  # 弹窗左边的「取消」（模板量出来的）


def test_rows_remember_whether_they_are_stones_friendship_or_bookmarks():
    """同屏混排商品须识别具体种类；关闭友情点数购买后直接寻找强化石。"""
    machine = build_machine()

    first = machine._buyable_row(frame("shop"))
    assert first is not None
    button, _live, kind, name = first
    assert button.center == (1792, 247)
    assert kind == "friendship"
    assert name == "友情点数"

    machine.handled_rows.append(button.center[1])
    second = machine._buyable_row(frame("shop"))
    assert second is not None
    assert second[0].center == (1792, 464)
    assert second[2] == "stone", "买了友情点数之后，强化石行仍应可买且记得品类"

    machine.buy_friendship = False
    without_friendship = machine._buyable_row(frame("shop"))
    assert without_friendship is not None
    assert without_friendship[2] == "stone"


def test_stone_identity_is_decided_by_the_ocr_row_name(monkeypatch):
    """名字判据就是同行 OCR 整行名：读成强化石才买，别的名字不买。"""
    machine = build_machine(entered=True, teleported=True, buy_friendship=False)

    def name_by_row(screen, y, layout):
        return "下级饰品强化石" if y == 464 else "下级强化拳套"

    monkeypatch.setattr(labyrinth_stone, "read_shop_row_name", name_by_row)

    row = machine._buyable_row(frame("shop"))
    assert row is not None
    assert row[0].center[1] == 464
    assert row[2] == "stone"


def test_unreadable_ocr_name_records_the_row_instead_of_buying(monkeypatch):
    """OCR 读不出名字：不买，但必须记账，不能静默跳过。"""
    machine = build_machine(entered=True, teleported=True, buy_friendship=False)
    monkeypatch.setattr(
        labyrinth_stone, "read_shop_row_name", lambda screen, y, layout: None
    )

    assert machine._buyable_row(frame("shop")) is None
    assert machine.unrecognised_buyable_rows, "认不出名字的行必须记账"


def test_sold_out_rows_use_the_ocr_row_name():
    """卖完的强化石行也要靠 OCR 名字认出并计入，而不是「没认出来」。

    同一帧 (1792,139) 售罄但名字读不出、(1792,791) 名字是「强化拳套」：都不计入。
    """
    machine = build_machine(entered=True, teleported=True)

    sold = [center[1] for center in machine._sold_out_stone_rows(frame("shop_mostly_bought"))]

    assert sold == [356, 574, 1009]


def test_leaving_the_shop_closes_the_pass_instead_of_reopening_it():
    """逛完商店回到商人房：不能再点蓝松鼠把商店开第二次。"""
    machine = build_machine(entered=True, teleported=True, shop_done=True)

    assert machine.next_action(frame("merchant_room")).name == "open-pause"


# ---- ⑥ 真 Runner：整条链走一遍 -------------------------------------------------


class FakeRuntime:
    """按顺序吐真夹具帧的假 Runtime。

    ⚠️ 时钟**必须走**：主循环对「同名动作连点」有一条「等 8 秒再看」的窗口
    （``_SHORT_RETRY_SECONDS``），而商店要连着下滑三次 —— 时钟停着的话第二次
    永远不会发出去，测试会原地打转。每抓一帧走 10 秒，刚好越过 8 秒的重试窗口，
    又远小于任何一条状态超时。
    """

    diagnostic_dir = None
    dry_run = False

    def __init__(self, frames: Iterable[np.ndarray], step: float = 10.0) -> None:
        self._frames = iter(frames)
        self._last_frame: np.ndarray | None = None
        self._step = step
        self.now_value = 0.0
        self.clicks: list[tuple[tuple[int, int], str]] = []
        self.swipes: list[tuple[tuple[int, int], tuple[int, int], int, str]] = []
        self.messages: list[str] = []

    def now(self) -> float:
        return self.now_value

    def capture(self) -> np.ndarray:
        # 取完就停在最后一帧：让主循环自己收尾，不要越界。
        self._last_frame = next(self._frames, self._last_frame)
        self.now_value += self._step
        if self._last_frame is None:
            raise IndexError("replay has no frames")
        return self._last_frame

    def require_action_frame(self, frame_size: tuple[int, int]) -> None:
        if frame_size != (1920, 1080):
            raise SceneEvidenceUnconfirmed("test action direction does not match landscape")
        try:
            frame_geometry.require_render_frame(self._last_frame)
        except ValueError as error:
            raise SceneEvidenceUnconfirmed("test input lacks an admitted original frame") from error

    def click(self, point, name) -> None:
        self.require_action_frame((1920, 1080))
        assert frame_geometry.is_content_point(point)
        self.clicks.append((point, name))

    def swipe(self, start, end, duration_ms, name) -> None:
        self.require_action_frame((1920, 1080))
        assert frame_geometry.is_content_point(start) and frame_geometry.is_content_point(end)
        self.swipes.append((start, end, duration_ms, name))

    def log(self, message: str) -> None:
        self.messages.append(message)

    def last_frame(self):
        return self._last_frame

    def save_diagnostic(self, label, screen):
        return Path(label)


def _script(*fixtures: str, repeat: int = 2) -> Iterator[np.ndarray]:
    """每一帧重复 repeat 次：主循环要**两帧稳定**才肯发动作。"""
    return iter_named_frames(frame, ((name, repeat) for name in fixtures))


# 商店在脚本里出现 4 次：三次下滑 + 一次离开（每次 2 帧才凑够一次稳定动作）。
FULL_CHAIN = (
    "battle_menu",
    "labyrinth_list",
    "labyrinth_detail",
    "team_ready",
    "story",
    "room",
    "map",
    "map_pinned",
    "teleport_confirm",
    "room_west",
    "merchant_room",
    "shop",
    "shop",
    "shop",
    "shop",
    "merchant_room",
    "pause_menu",
    "giveup_confirm",
    "detail_after_giveup",
    "quick_menu",
    "lobby",
)


def replay_shop(*screens, entered=False, step=None):
    machine = build_machine(entered=entered, teleported=entered)
    initial = [] if entered else list(_script(*FULL_CHAIN[:11]))
    if step is None:
        step = 5.0 if entered else 10.0
    runtime = FakeRuntime([*initial, *screens], step=step)
    runner = LabyrinthStoneRunner(machine, runtime, sleep=lambda _: None, poll_seconds=0.0)
    return machine, runtime, runner


def shifted_shop(screen):
    shifted = screen.copy()
    shifted[102:960, 652:1870] = screen[222:1080, 652:1870]
    shifted[1012:, 652:1870] = 0
    return shifted


@pytest.mark.parametrize("backend", ["pc", "emulator"])
@pytest.mark.parametrize("allow_entry", [True, False], ids=["recovered", "unconfirmed"])
def test_team_title_requires_consecutive_observations(backend, allow_entry):
    from auto_game_unified.core.matcher import matching_backend
    from auto_game_unified.core.supervisor import StableObservation
    from auto_game_unified.games.epic7.modes import get_mode
    from auto_game_unified.games.epic7.runner_base import NOT_STABLE

    confirmed = frame("team_ready")
    unconfirmed = confirmed.copy()
    # Hide only the title, leaving the prepare-page and start anchors intact.
    unconfirmed[173:231, 1384:1642] = unconfirmed[177, 1600]
    first, second = (confirmed, unconfirmed) if allow_entry else (unconfirmed, confirmed)

    with matching_backend(backend):
        spec = get_mode("labyrinth_stone")
        machine = spec.build_machine(TEMPLATE_ROOT, spec.default_state)
        runtime = FakeRuntime([])
        runner = LabyrinthStoneRunner(machine, runtime)
        stable = StableObservation(required=2)

        def review(screen):
            return runner._stable_next_action_checked(screen, stable)

        for screen in (first, second, first):
            assert review(screen) is NOT_STABLE
            assert not machine.entered
        if allow_entry:
            assert review(first).name == "start-battle"
        else:
            with pytest.raises(labyrinth_stone.LabyrinthMapTitleUnconfirmed):
                review(first)
            assert not machine.entered
        assert runtime.clicks == []


def test_runner_leaves_shop_when_scroll_reaches_verified_bottom(monkeypatch):
    machine, runtime, runner = replay_shop(
        *_script("shop", "shop_mostly_bought", *FULL_CHAIN[15:])
    )
    # These fixtures cover the movement and exit chain. Purchase authorisation
    # and same-row receipts are exercised separately with their own fixtures.
    monkeypatch.setattr(machine, "_buyable_row", lambda screen: None)

    for name in ("shop", "shop_mostly_bought"):
        screen = frame(name)
        assert raw_list_fingerprint(screen,
                                    labyrinth_stone.SHOP_LIST_CONTENT_REGION) == machine._shop_list_fingerprint(screen)

    assert runner.run(max_cycles=1) == 1

    assert machine.shop_scroll_verified == 1
    assert machine.shop_done
    assert not machine.shop_scan_unproven
    assert [name for *_, name in runtime.swipes].count("labyrinth-shop-scroll") == 1
    [(start, end, duration)] = [entry[:3] for entry in runtime.swipes if entry[-1] == "labyrinth-shop-scroll"]
    assert (start, end, duration) == (
        (1400, 828), (1400, 528), 500,
    )
    clicks = [name for _, name in runtime.clicks]
    assert clicks.count("leave-shop") == 1
    assert clicks.count("give-up") == 1
    assert "scroll-shop" not in clicks
    assert any("未识别到符合购买条件的目标商品" in line for line in runtime.messages)
    assert machine._purchase_tally() == "（本轮确认购买 0 件）"


def test_merchant_face_tracks_body_click_despite_pose_change():
    screen = frame("merchant_room")
    screen[518:688, 800:1180] = np.roll(screen[518:688, 800:1180], 14, axis=1)
    machine = build_machine(entered=True)
    action = machine.next_action(screen)
    assert action.name == "open-shop"
    assert action.point == pytest.approx((958, 560), abs=3)


def test_merchant_label_alone_cannot_open_shop():
    machine = build_machine(entered=True)
    screen = frame("merchant_room")
    screen[418:688, 800:1180] = 0
    with pytest.raises(UnrecognizedScreen, match="merchant_body"):
        machine.next_action(screen)


@pytest.mark.parametrize("name", ["shop", "shop_mostly_bought", "shop_clipped_bottom_row_live_20261019"])
@pytest.mark.parametrize("truncate", [False, True])
def test_shop_row_bands_match_content_pixels_for_actual_list_frames(name, truncate):
    screen = frame(name)
    machine = build_machine()
    if truncate:
        screen = screen[:1000, :1250]
        with pytest.raises(ValueError):
            machine.observe_page(screen)
    # Include both visible edges.
    for top, bottom in [(0, 33), (177, 232), (612, 667), (829, 884), (1025, 1080)]:
        band = machine._shop_row_band(screen, top, bottom)
        np.testing.assert_array_equal(band, screen[top:bottom, 833:1280])


def test_duplicate_stones_require_an_unambiguous_full_scroll():
    machine = build_machine()
    top = frame("shop")
    bottom = frame("shop_mostly_bought")
    machine._shop_sig_at_top = machine._shop_signature(top)
    # 同款商品在半行位置更像原图，另一行仍能区分整页与半行。
    bottom[721:776, 833:1280] = top[829:884, 833:1280]
    assert machine._shop_full_page_moved(bottom)
    bottom[504:559, 833:1280] = top[612:667, 833:1280]
    bottom[721:776, 833:1280] = top[612:667, 833:1280]
    top[829:884, 833:1280] = top[612:667, 833:1280]
    machine._shop_sig_at_top = machine._shop_signature(top)
    assert not machine._shop_full_page_moved(bottom)


def test_mid_scroll_with_bottom_like_button_positions_does_not_close_shop():
    top = frame("shop")
    bottom = frame("shop_mostly_bought")
    mid = top.copy()
    mid[102:972, 652:1870] = top[210:1080, 652:1870]
    sold_out_button = bottom[551:597, 1747:1837]
    # 售罄行必须按钮与配额一起售罄（配额 0/1），否则「按钮灰、配额还在」是自相矛盾的帧。
    sold_out_quota = bottom[331:379, 1630:1710]
    for y in (139, 356, 574, 791, 1009):
        mid[y - 23:y + 23, 1747:1837] = sold_out_button
        mid[y - 25:y + 23, 1630:1710] = sold_out_quota
    machine, _, runner = replay_shop(entered=True)
    for screen in (top, mid):
        assert raw_list_fingerprint(screen,
                                    labyrinth_stone.SHOP_LIST_CONTENT_REGION) == machine._shop_list_fingerprint(screen)
    machine._shop_scroll_candidate = machine._shop_signature(top)
    machine._shop_fp_candidate = machine._shop_list_fingerprint(top)
    runner._after_action_click(
        labyrinth_stone.LabyrinthStoneAction(
            "scroll-shop", (0, 0)
        )
    )

    rows = sorted(button.center[1] for button in machine._locate_all(mid, "buy_button"))
    assert machine._shop_rows_match(rows, labyrinth_stone.SHOP_BOTTOM_BUY_ROWS)
    action = machine.next_action(mid)

    assert machine.shop_scroll_verified == 1
    assert action.name == "scroll-shop"
    assert not machine.shop_done


@pytest.mark.parametrize("movement", ["none", "once", "repeated"])
def test_runner_records_real_swipes_and_requires_verified_shop_bottom(movement):
    first = frame("shop_mostly_bought")
    shifted = shifted_shop(first)
    after = [first] * 12
    expected_moves = 0
    if movement == "once":
        after = [shifted] * 12
        expected_moves = 1
    elif movement == "repeated":
        after = [shifted] * 2 + [shifted_shop(shifted)] * 10
        expected_moves = 2
    # The no-movement case retains the entire map-to-shop chain. The other
    # movement variants concern only the admitted shop state, with the same
    # real shelf frames, clock step, scroll budget and failed scan contract.
    entered = movement != "none"
    machine, runtime, runner = replay_shop(first, first, *after, entered=entered, step=10.0)

    with pytest.raises(ShopScanUnconfirmed, match="无法确认已翻到底"):
        runner.run(max_cycles=1)

    assert machine.shop_scan_unproven and not machine.shop_done
    assert machine.shop_scrolls == 3
    assert machine.shop_scroll_verified == expected_moves
    names = [name for _, name in runtime.clicks]
    if entered:
        assert names == []
    else:
        assert names[-1] == "open-shop"
    assert "leave-shop" not in names and "give-up" not in names
    assert [name for *_, name in runtime.swipes] == [
        *([] if entered else ["labyrinth-map-pan"]),
        "labyrinth-shop-scroll", "labyrinth-shop-scroll", "labyrinth-shop-scroll",
    ]
    assert [entry[:3] for entry in runtime.swipes if entry[-1] == "labyrinth-shop-scroll"] == [
        (labyrinth_stone.SHOP_SCROLL_START, labyrinth_stone.SHOP_SCROLL_END,
         labyrinth_stone.SHOP_SCROLL_DURATION_MS),
    ] * 3


def friendship_confirmation(shop):
    """拼接友情点数购买确认框：只认商品名（实拍确认框属于传说神器强化石）。"""
    modal = frame("buy_confirm")
    modal[498:550, 950:1260] = shop[183:235, 1010:1320]
    return modal


def changed_quota(screen, y):
    updated = screen.copy()
    updated[y - 25:y + 23, 1630:1710] = frame("shop_mostly_bought")[331:379, 1630:1710]
    return updated


def sold_row(screen, y):
    """把末屏一条真售罄行（按钮 + 0/1 配额）贴到 ``y``，商品名保留原样。"""
    bottom = frame("shop_mostly_bought")
    updated = screen.copy()
    updated[y - 95:y + 95, 1500:1920] = bottom[261:451, 1500:1920]
    updated[y - 61:y - 13, 1010:1320] = screen[y - 61:y - 13, 1010:1320]
    return updated


def test_runner_buys_friendship_only_after_the_same_row_turns_sold():
    shop = frame("shop")
    modal = friendship_confirmation(shop)
    done = sold_row(shop, 247)
    # 两张原售罄前帧等确认框，两张售罄帧核对回执；随后立刻进入下一行（强化石）。
    # 不能多喂同配额帧：那会被公共补点当成「这一下没生效」再点一次下一行。
    machine, runtime, runner = replay_shop(
        shop, shop, modal, modal, modal, shop, shop, done, done,
        frame("buy_confirm"), frame("buy_confirm"), entered=True,
    )

    with pytest.raises(ShopScanUnconfirmed, match="购买确认未匹配"):
        runner.run(max_cycles=1)

    assert runtime.clicks == [
        ((1792, 247), "buy-stone"), ((1127, 770), "confirm-buy"), ((1792, 464), "buy-stone"),
    ]
    assert not runtime.swipes
    assert machine.purchase_rows == [247]
    assert machine.purchase_kinds == ["friendship"]
    assert machine.bought == 1
    assert "友情点数 1 件" in machine.purchase_breakdown()


def test_runner_retries_confirm_while_the_dialog_is_still_open():
    """确认框点完还挂着 = 这一下没生效：按公共口径同名补点。

    第二下必须拿得到「这一笔买的是哪一行」——点击钩子把行记账清掉的话，
    补点会直接断言失败，这里就是钉住那条路径。补点使用公共5秒间隔，
    假时钟每抓一帧走5秒，持续确认框最多发出四次输入。
    """
    shop = frame("shop")
    modal = friendship_confirmation(shop)
    done = sold_row(shop, 247)
    machine, runtime, runner = replay_shop(
        shop, shop, *([modal] * 14),
        shop, shop, done, done,
        frame("buy_confirm"), frame("buy_confirm"), entered=True,
    )

    with pytest.raises(ShopScanUnconfirmed, match="购买确认未匹配"):
        runner.run(max_cycles=1)

    names = [name for _, name in runtime.clicks]
    assert names[:2] == ["buy-stone", "confirm-buy"]
    assert names.count("confirm-buy") == 4, f"框一直挂着，应按公共额度补点：{names}"
    assert names[-1] == "buy-stone"
    assert machine.purchase_rows == [247]
    assert machine.purchase_kinds == ["friendship"]
    assert machine.bought == 1


@pytest.mark.parametrize("change", ["dim_button", "neighbor", "unchanged"])
def test_runner_waits_for_the_same_row_to_turn_sold_then_times_out(change):
    shop = frame("shop")
    modal = friendship_confirmation(shop)
    changed = shop.copy()
    if change == "dim_button":
        changed[233:266, 1750:1835] //= 2
    elif change == "neighbor":
        changed = changed_quota(changed, 464)
    machine, runtime, runner = replay_shop(
        shop, shop, modal, modal, changed, entered=True,
    )

    # 确认框已关、同行却没变售罄：这一下发出过，但不重买、不重发；
    # 等不到回执就按「待确认」收尾（不回大厅、标待对账）。
    with pytest.raises(PurchaseReceiptUnclear, match="请对账实际扣费"):
        runner.run(max_cycles=1)

    assert [name for _, name in runtime.clicks] == ["buy-stone", "confirm-buy"]
    assert not runtime.swipes
    assert machine.receipt_row == 247
    assert machine.bought == 0 and not machine.purchase_rows


def test_matching_real_stone_modal_authorizes_only_the_observed_price():
    machine = build_machine(entered=True, teleported=True, handled_rows=[247, 464])
    shop, modal = frame("shop"), frame("buy_confirm")

    assert machine.next_action(shop).point == (1792, 682)

    confirmation = machine.next_action(modal)
    assert confirmation.name == "confirm-buy"
    assert confirmation.point == (1127, 770)
    assert confirmation.target_pages == ("商店页",)
    assert machine.bought == 0 and machine.receipt_row is None


def test_runner_refuses_a_mismatching_maze_purchase_dialog():
    shop, modal = frame("shop"), frame("buy_confirm")
    machine, runtime, runner = replay_shop(shop, shop, modal, modal, entered=True)

    with pytest.raises(ShopScanUnconfirmed, match="购买确认未匹配"):
        runner.run(max_cycles=1)

    assert [name for _, name in runtime.clicks] == ["buy-stone"]
    assert not machine.bought and not machine.handled_rows and machine.receipt_row is None


def test_open_shop_uses_short_retry_not_the_45s_transition_window():
    """开店点击被短暂入场遮罩吞掉后，按公共5秒间隔复核来源再补点。"""
    runner = LabyrinthStoneRunner(
        build_machine(),
        FakeRuntime([]),
        sleep=lambda _: None,
        poll_seconds=0.0,
    )
    assert "open-shop" in LabyrinthStoneRunner._ORDINARY_TRANSITION_ACTIONS
    assert runner._action_retry_seconds("open-shop") == 5.0
    assert runner._action_retry_seconds("confirm-buy") == 5.0
    assert runner._action_retry_seconds("buy-stone") == 5.0
    assert runner._action_retry_seconds("scroll-shop") == 8.0
    # 传送等未审查动作沿用原预算。
    assert runner._action_retry_seconds("confirm-teleport") == 45


def test_runner_refuses_an_action_without_an_exit_declaration():
    """开关打开后，缺「从哪来 / 到哪去」的动作一步都点不出去。"""
    machine = build_machine()
    runtime = FakeRuntime(_script("battle_menu"))
    runner = LabyrinthStoneRunner(
        machine, runtime, sleep=lambda _: None, poll_seconds=0.0
    )

    broken = labyrinth_stone.LabyrinthStoneAction(
        name="open-labyrinth", point=(1, 1)
    )
    with pytest.raises(RuntimeError, match="缺少转场契约"):
        runner._require_transition_contract(broken)


# 中途卡死的那一支：地图拖不动（MAX_MAP_DRAGS=0 模拟）⇒ 关地图 → 撤 → 回家。
BLOCKED_CHAIN = (
    "battle_menu",
    "labyrinth_list",
    "labyrinth_detail",
    "team_ready",
    "story",
    "room",
    "map",
    "room",
    "pause_menu",
    "giveup_confirm",
    "detail_after_giveup",
    "quick_menu",
    "lobby",
)


def test_runner_fails_loudly_when_the_pass_was_blocked(monkeypatch):
    """**回家 ≠ 完成**：带着「没做成」的原因回大厅，必须报错退出（退出码 1）。

    翻车那次的症状正是「刚进迷宫就放弃，日志却写『已完成一遍』」。这条用例钉住
    ``_check_cycle_completed`` 那道闸：只要 ``blocked_reason`` 非空，
    人虽然平安到家，这一趟照样不算完成。
    """
    monkeypatch.setattr(labyrinth_stone, "MAX_MAP_DRAGS", 0)
    machine = build_machine()
    runtime = FakeRuntime(_script(*BLOCKED_CHAIN))
    runner = LabyrinthStoneRunner(
        machine, runtime, sleep=lambda _: None, poll_seconds=0.0
    )

    with pytest.raises(RuntimeError) as caught:
        runner.run(max_cycles=1)

    expected = "未识别到通往流浪商人的出口；未购入目标商品，已返回大厅"
    assert str(caught.value) == expected
    assert any("停止=未识别到通往流浪商人的出口" in message for message in runtime.messages)

    from auto_game_unified.games.epic7.daily_tasks import DailyOutcome, DailyReport

    report = DailyReport([DailyOutcome("labyrinth_stone", "迷宫强化石", "failed", detail=str(caught.value))])
    assert report.result_lines()[-1] == f"迷宫强化石 · 失败 · {expected}"
    assert f"• 迷宫强化石\n失败 · {expected}" in report.notification_text()
    # **先回家，随后报错**：人必须真的走完退出链路，不能把人丢在迷宫里。
    assert [name for _, name in runtime.clicks] == [
        "open-labyrinth",
        "open-labyrinth-entry",
        "open-team",
        "start-battle",
        "skip-story",
        "open-map",
        "close-map",
        "open-pause",
        "give-up",
        "confirm-give-up",
        "open-quick-menu",
        "go-tavern",
    ]
    # 人是平安回家的，但这趟的成绩单是「没买到」。
    assert machine.bought == 0
    assert machine.state is LabyrinthStoneState.FINISHED


# ---- ⑦ 开局接力 ---------------------------------------------------------------


def test_resume_takes_over_on_every_business_page():
    machine = build_machine()
    point = detect_resume_point(machine, frame("labyrinth_detail"))
    assert point is not None
    assert point.page == "迷宫详情页"
    assert point.entry is None  # 接力的落点都在业务链上，不再需要导航


@pytest.mark.parametrize(
    "fixture", ["room", "map", "teleport_confirm", "merchant_room", "shop"]
)
def test_resume_marks_entered_when_the_player_is_already_inside(fixture: str):
    """停在迷宫里 ⇒ 详情页的下一步必须是「回大厅」。

    不拨这个标记的话，回到详情页会被当成「还没进场」，又点一次「选择队伍」
    把人再送进迷宫 —— 与接力「就地接着做」的本意正好相反。
    """
    machine = build_machine()
    point = detect_resume_point(machine, frame(fixture))
    assert point is not None
    assert machine.entered is True


def test_resume_ignores_the_lobby_because_it_is_the_finish_line():
    machine = build_machine()
    assert detect_resume_point(machine, frame("lobby")) is None


def test_resume_refuses_to_take_over_a_purchase_dialog():
    """停在「购买确认框」上不接力：认不出这一行买的是什么，就不能替人按确定。

    宁可回大厅重走一遍，也不能替用户花掉一笔钱（万一是他自己点的「强化拳套」）。
    """
    machine = build_machine()
    assert detect_resume_point(machine, frame("buy_confirm")) is None


def test_resume_refuses_the_global_quick_menu():
    """停在快捷菜单上不接力：那是全路线共用的覆盖页，分不出哪条路线开的。

    2026-12-08 07:31 实跑：回家流程为了回大厅自己打开了快捷菜单，接力把它认成
    迷宫落点 ⇒ 跳过整条路线，回家后收尾报「未完成迷宫商店巡检」。
    """
    machine = build_machine()
    assert detect_resume_point(machine, frame("quick_menu")) is None


# ---- ⑧ 1 区域「完成探险」：今天这趟已经打过（2026-11-04 14:18 真机）---------------

PC_LAB_FIXTURES = ROOT / "tests" / "fixtures" / "epic7_labyrinth_stone_pc"


def pc_lab_frame(name: str) -> np.ndarray:
    raw = imread(str(PC_LAB_FIXTURES / f"{name}.png"), cv2.IMREAD_COLOR)
    assert raw is not None, f"缺 PC 夹具 {name}.png"
    return cv2.cvtColor(raw, cv2.COLOR_BGR2RGB)


def pc_lab_machine(**flags):
    machine = labyrinth_stone.LabyrinthStoneStateMachine(
        TemplateDir(TEMPLATE_ROOT, "pc") / "labyrinth_stone"
    )
    for key, value in flags.items():
        setattr(machine, key, value)
    return machine


def shared_lab_machine(monkeypatch):
    root = resolve_template_dir(TEMPLATE_ROOT, "pc")
    return labyrinth_stone.LabyrinthStoneStateMachine(root / "labyrinth_stone")


@pytest.mark.parametrize(
    "name",
    (
        "labyrinth_list_pc_20261104",
        "labyrinth_list_pc_20261104_toast",
        "labyrinth_list_pc_20261106_live",
        "labyrinth_list_pc_20261106_timeout",
    ),
)
def test_shared_pc_enters_the_visible_labyrinth_card(name, monkeypatch):
    machine = shared_lab_machine(monkeypatch)
    screen = pc_lab_frame(name)

    assert machine.observe_page(screen) is LabyrinthStoneState.LABYRINTH_LIST
    action = machine.next_action(screen)
    assert action.name == "open-labyrinth-entry"
    assert 1635 <= action.point[0] <= 1710
    assert 408 <= action.point[1] <= 453


def test_shared_pc_completed_first_region_still_selects_it(monkeypatch):
    machine = shared_lab_machine(monkeypatch)
    completed = pc_lab_frame("region1_completed_pc_20261104")

    assert machine.observe_page(completed) is LabyrinthStoneState.LABYRINTH_DETAIL
    # 该帧的区域列表不在顶部（标签 y≈468、选中框 y≈691）：先把列表拖回顶部。
    assert machine.next_action(completed).name == "scroll-regions"
    assert not machine.blocked_reason
    assert not machine.entered

    # 拖到上界仍选不中 ⇒ 退回原有的点选，之后照常开队伍。
    machine.region_scrolls = labyrinth_stone.MAX_REGION_SCROLLS
    assert machine.next_action(completed).name == "select-region-1"
    assert machine.next_action(frame("labyrinth_detail")).name == "open-team"


def test_returning_to_lobby_without_scanning_is_a_failure():
    machine = build_machine()
    runtime = FakeRuntime(_script("lobby"))
    runner = LabyrinthStoneRunner(machine, runtime, sleep=lambda _: None, poll_seconds=0.0)

    with pytest.raises(RuntimeError, match="未完成迷宫商店巡检"):
        runner.run(max_cycles=1)
    assert runtime.clicks == []
    assert machine.completed_cycles == 0


def test_shared_pc_selects_first_region_before_opening_team(monkeypatch):
    machine = shared_lab_machine(monkeypatch)
    locate = machine._locate

    def miss_selected_box(screen, name):
        return None if name == "region_selected_box" else locate(screen, name)

    monkeypatch.setattr(machine, "_locate", miss_selected_box)

    # 量不出选中框就当「没选中」：先把列表拖回顶部，上界后仍不能证明选中才点选。
    assert machine.next_action(frame("labyrinth_detail")).name == "scroll-regions"
    machine.region_scrolls = labyrinth_stone.MAX_REGION_SCROLLS
    assert machine.next_action(frame("labyrinth_detail")).name == "select-region-1"
    assert not machine.entered







# ---- ⑨ 迷宫列表页（2026-11-04 23:53 真机整链卡死）------------------------------

PC_LIST_FIXTURES = {
    # 同一轮的两次现场帧：一张干净、一张右上角叠了「玩家林下老屋召唤了…」Toast。
    "labyrinth_list_pc_20261104": "干净列表页",
    "labyrinth_list_pc_20261104_toast": "列表页 + Toast",
}






def test_list_rendering_variants_never_become_an_unrelated_page():
    """各原生画像应识别正常列表；另一画像对不同渲染可安全弃权，也允许正确识别。"""
    from auto_game_unified.core.matcher import matching_backend

    for backend in ("emulator", "pc"):
        with matching_backend(backend):
            machine = labyrinth_stone.LabyrinthStoneStateMachine(
                resolve_template_dir(TEMPLATE_ROOT, backend) / "labyrinth_stone"
            )
            assert machine.observe_page(frame("labyrinth_list")) is LabyrinthStoneState.LABYRINTH_LIST
            for name in PC_LIST_FIXTURES:
                observed = machine.observe_page(pc_lab_frame(name))
                assert observed in (None, LabyrinthStoneState.LABYRINTH_LIST), name
                if backend == "pc":
                    assert observed is LabyrinthStoneState.LABYRINTH_LIST, name


def test_retired_alt_anchor_is_not_registered_by_either_backend():
    """双端只加载存在且登记的共享入口素材。"""
    for backend in ("emulator", "pc"):
        machine = labyrinth_stone.LabyrinthStoneStateMachine(
            resolve_template_dir(TEMPLATE_ROOT, backend) / "labyrinth_stone"
        )
        assert not hasattr(machine.templates, "labyrinth_entry_alt")
        assert "labyrinth_entry_alt" not in machine.templates.evidence.atoms


# ---- ⑩ 入口段：迷宫列表双向查找，区域列表回顶部 ----------------------------
# 目标条目可能排在视口下方，固定标题栏用于确认仍在迷宫列表。
# 目标未命中先向列表头查找一次，再向尾部最多两次；区域列表仍回顶选 1 区。

def list_without_entry() -> np.ndarray:
    """盖掉条目与下方卡片，只留 y≤250 的固定标题栏：模拟「目标条目在当前视口外」。"""
    screen = frame("labyrinth_list").copy()
    screen[300:, 1500:] = 0
    return screen


def test_list_page_is_recognised_by_its_fixed_header_when_entry_is_offscreen():
    machine = build_machine()
    hidden = list_without_entry()

    assert machine.observe_page(hidden) is LabyrinthStoneState.LABYRINTH_LIST

    action = machine.next_action(hidden)
    assert action.name == "scroll-labyrinth-list"
    assert action.target_pages == ()
    assert action.in_page_evidence, "同页动作必须写清页内验收依据"
    assert 1540 <= action.point[0] <= 1790 and 128 <= action.point[1] <= 188


def test_list_scroll_is_bounded_and_fails_closed():
    machine = build_machine()
    machine.list_scrolls = labyrinth_stone.MAX_LIST_SCROLLS

    with pytest.raises(UnrecognizedScreen, match="未识别到「混乱的提雷尔城」入口"):
        machine.next_action(list_without_entry())


@pytest.mark.parametrize("backend", ["emulator", "pc"])
def test_content_list_search_reuses_visible_target_and_stops_after_three_swipes(backend):
    from auto_game_unified.core.matcher import matching_backend

    visible = (frame("labyrinth_list") if backend == "emulator"
               else pc_lab_frame("labyrinth_list_pc_20261104"))
    hidden = visible.copy()
    hidden[300:, 1500:] = 0
    visible, hidden = (img.copy() for img in (visible, hidden))

    with matching_backend(backend):
        machine = labyrinth_stone.LabyrinthStoneStateMachine(
            resolve_template_dir(TEMPLATE_ROOT, backend) / "labyrinth_stone",
        )
        runtime = FakeRuntime([hidden])
        assert runtime.capture() is hidden
        runner = LabyrinthStoneRunner(machine, runtime, sleep=lambda _: None)
        assert machine.next_action(visible).name == "open-labyrinth-entry"
        assert machine.list_scrolls == 0
        assert not runtime.swipes

        for attempt in range(3):
            action, _ = machine.preview(hidden)
            assert machine.list_scrolls == attempt
            assert action.name == "scroll-labyrinth-list"
            runner._perform_action(action)
            runner._after_action_click(action)
            assert machine.list_scrolls == attempt + 1
        assert len(runtime.swipes) == 3
        assert [start[1] < end[1] for start, end, _, _ in runtime.swipes] == [True, False, False]
        assert all(abs(start[1] - end[1]) == 520 and duration == 600
                   for start, end, duration, _ in runtime.swipes)
        with pytest.raises(UnrecognizedScreen, match="未识别到「混乱的提雷尔城」入口"):
            machine.next_action(hidden)
        # 最后一次滑动后出现目标时仍优先选择，不会因预算已耗尽误报。
        assert machine.next_action(visible).name == "open-labyrinth-entry"
        assert not runtime.clicks


def test_region_scroll_is_bounded_and_fails_closed(monkeypatch):
    machine = build_machine()
    locate = machine._locate
    monkeypatch.setattr(
        machine, "_locate",
        lambda screen, name: None
        if name in ("region_row1_label", "region_selected_box")
        else locate(screen, name),
    )
    machine.region_scrolls = labyrinth_stone.MAX_REGION_SCROLLS

    with pytest.raises(UnrecognizedScreen, match="拖到上界仍未确认"):
        machine._at_labyrinth_detail(frame("labyrinth_detail"))


def test_pc_list_header_is_recognised_through_the_text_fallback(monkeypatch):
    """PC 上标题栏原样只有 0.57~0.71：靠声明式的低通+近原生尺度兜底过阈。"""
    machine = shared_lab_machine(monkeypatch)

    for name in PC_LIST_FIXTURES:
        screen = pc_lab_frame(name)
        header = machine._locate(screen, "labyrinth_list_header")
        assert header is not None, name
        assert header.score >= 0.80, (name, header.score)
        assert 1600 <= header.center[0] <= 1790, (name, header.center)
        assert machine.observe_page(screen) is LabyrinthStoneState.LABYRINTH_LIST

    for name in ("region1_completed_pc_20261104", "season_menu_pc_20261104"):
        assert machine._locate(
            pc_lab_frame(name), "labyrinth_list_header"
        ) is None, name


@pytest.mark.parametrize("misses", [1, 2, 3])
def test_runner_searches_list_head_then_tail_before_clicking_entry(misses):
    """首屏未命中先看列表头，再查列表尾；找到即选择。"""
    machine = build_machine()
    hidden = list_without_entry()
    runtime = FakeRuntime([
        *([hidden] * (2 * misses)), *_script("labyrinth_list", "labyrinth_detail"),
    ], step=5.0)
    runner = LabyrinthStoneRunner(machine, runtime, sleep=lambda _: None, poll_seconds=0.0)

    with pytest.raises(RuntimeError):
        runner.run(max_cycles=1)

    assert machine.list_scrolls == misses
    list_swipes = [swipe for swipe in runtime.swipes if swipe[3] == "labyrinth-list-scroll"]
    assert len(list_swipes) == misses
    assert [start[1] < end[1] for start, end, _, _ in list_swipes] == [True, False, False][:misses]
    assert all(abs(start[1] - end[1]) == 520 and duration == 600
               for start, end, duration, _ in list_swipes)
    assert "open-labyrinth-entry" in [name for _, name in runtime.clicks]


# 2026-12-04 现场采集（原仓库 runtime_logs，未入库）：PC 商店顶部 / 滚动后 /
# 购买确认 / 取消后四帧。采集帧留在忽略目录，CI 上整组跳过。
PC_COLLECTION = Path(
    r"D:/AI/codex/auto_game/auto_game_unified/runtime_logs/pc-visual-migration"
    r"/pc-collection-20261204"
)


def _collection_frame(name: str) -> np.ndarray:
    raw = imread(str(PC_COLLECTION / f"{name}.png"), cv2.IMREAD_COLOR)
    assert raw is not None, f"缺采集帧 {name}.png"
    return cv2.cvtColor(raw, cv2.COLOR_BGR2RGB)


def _pc_shop_machine():
    return labyrinth_stone.LabyrinthStoneStateMachine(
        resolve_template_dir(TEMPLATE_ROOT, "pc") / "labyrinth_stone"
    )


_needs_collection = pytest.mark.skipif(
    not all(
        (PC_COLLECTION / f"{name}.png").is_file()
        for name in (
            "labyrinth-shop-confirm-pc",
            "labyrinth-shop-top-pc",
            "labyrinth-shop-scrolled-pc",
        )
    ),
    reason="本机没有 2026-12-04 的迷宫商店采集帧",
)


@_needs_collection
def test_pc_buy_dialog_is_recognized_from_its_literal():
    """PC 商店四帧：确认框靠标题文字认出，商店页本身仍是 SHOP。"""
    machine = _pc_shop_machine()

    assert machine.observe_page(_collection_frame("labyrinth-shop-confirm-pc")) is (
        LabyrinthStoneState.BUY_CONFIRM
    )
    # 反例：同一商店页没有确认框，不得判成确认页。
    assert machine.observe_page(_collection_frame("labyrinth-shop-top-pc")) is (
        LabyrinthStoneState.SHOP
    )


@_needs_collection
def test_pc_manual_buy_dialog_is_only_cancelled():
    """不是本路线点出来的购买框：只取消，不确认。"""
    machine = _pc_shop_machine()

    action = machine.next_action(_collection_frame("labyrinth-shop-confirm-pc"))

    assert action.name == "cancel-buy"
    assert 600 <= action.point[0] <= 1000, action.point
    assert 740 <= action.point[1] <= 880, action.point


@_needs_collection
def test_pc_scroll_does_not_require_the_footer_anchor():
    """底部说明行认不出时改用商店标题当空点，仍然可以翻页。"""
    machine = _pc_shop_machine()

    action = machine.next_action(_collection_frame("labyrinth-shop-scrolled-pc"))

    assert action.name == "scroll-shop"
    # 落点在左上角商店标题内：点标题没有副作用。
    assert 95 <= action.point[0] <= 295, action.point
    assert 55 <= action.point[1] <= 150, action.point


@_needs_collection
def test_pc_top_shelf_still_offers_the_target_row():
    machine = _pc_shop_machine()

    action = machine.next_action(_collection_frame("labyrinth-shop-top-pc"))

    assert action.name == "buy-stone"

def test_runner_shop_pixel_change_cannot_prove_the_scan_complete():
    machine = build_machine()
    first = frame("shop_mostly_bought")
    changed = first.copy()
    changed[133:165, 962:1039] = 255 - changed[133:165, 962:1039]
    initial = list(_script(*FULL_CHAIN[:11]))
    runtime = FakeRuntime([*initial, first, first, *([changed] * 14)])
    runner = LabyrinthStoneRunner(
        machine, runtime, sleep=lambda _: None, poll_seconds=0.0
    )

    with pytest.raises(ShopScanUnconfirmed, match="扫描未确认"):
        runner.run(max_cycles=1)

    assert machine.shop_scroll_verified == 0
    assert machine.shop_scan_unproven
    assert not machine.shop_done
    assert not {"leave-shop", "give-up"} & {name for _, name in runtime.clicks}

def test_open_rows_with_unreadable_names_are_not_bought():
    """整行名字读不出：不猜、不买，只记账并继续扫描，绝不按名字盲买。"""
    shop = frame("shop")
    for y in (247, 464, 682, 899):
        shop[y - 61:y - 13, 1010:1320] = 0
    machine = build_machine(entered=True, teleported=True)

    assert machine._buyable_row(shop) is None
    assert machine.next_action(shop).name == "scroll-shop"
    assert machine.buy_armed is False and machine.bought == 0
    assert machine.unrecognised_buyable_rows == [247, 464, 682, 899]


def test_a_buyable_row_without_a_recognised_kind_is_recorded_not_silently_skipped(monkeypatch):
    """按钮可买却没认出卖的是什么：不买，但必须记下来由收尾报出去。"""
    machine = build_machine(entered=True, teleported=True)
    real = machine._locate_all

    def only_buttons(image, name):
        return real(image, name) if name == "buy_button" else []

    monkeypatch.setattr(machine, "_locate_all", only_buttons)

    assert machine._buyable_row(frame("shop")) is None
    assert machine.unrecognised_buyable_rows, "可买却没认出货的行必须记下来"

    before = len(machine.unrecognised_buyable_rows)
    machine._buyable_row(frame("shop"))
    assert len(machine.unrecognised_buyable_rows) == before, "同一行逐帧重判只记一次"


def test_a_sold_out_row_is_not_recorded_as_unrecognised(monkeypatch):
    """售罄行是正常跳过，不许混进「没认出货」的账本。"""
    machine = build_machine(entered=True, teleported=True)
    real = machine._locate_all

    def only_buttons(image, name):
        return real(image, name) if name == "buy_button" else []

    monkeypatch.setattr(machine, "_locate_all", only_buttons)

    assert machine._buyable_row(frame("shop_mostly_bought")) is None
    assert not set(machine.unrecognised_buyable_rows) & {356, 574, 1009}


def test_route_note_reports_rows_skipped_without_a_recognised_kind():
    """结算与通知里要看得见「有几行可买却没认出货」。"""
    machine = build_machine(entered=True, teleported=True)
    runtime = FakeRuntime([], step=1.0)
    runner = LabyrinthStoneRunner(machine, runtime, sleep=lambda _: None, poll_seconds=0.0)
    machine.unrecognised_buyable_rows.append(791)

    note = runner.route_note()

    assert "没认出商品类别" in note
    assert "y=791" in note


@pytest.mark.parametrize("backend", ("emulator", "pc"))
@pytest.mark.parametrize(
    ("fixture", "flags", "action_name"),
    (
        ("shop", {}, "buy-stone"),
        ("shop_mostly_bought", {}, "scroll-shop"),
        ("shop_mostly_bought", {"shop_scrolls": labyrinth_stone.MAX_SHOP_SCROLLS}, None),
        ("shop_clipped_bottom_row_live_20261019", {}, "buy-stone"),
    ),
)
def test_shop_content_scan_preserves_actual_route_decisions(
    monkeypatch, backend, fixture, flags, action_name,
):
    from auto_game_unified.core.matcher import matching_backend
    from auto_game_unified.core.recognition_trace import note_frame, recognition_scope

    screen = frame(fixture)
    original_scan = labyrinth_stone.scan_repeated_with_fallback
    expected_rows = {"shop": (247, "friendship"), "shop_clipped_bottom_row_live_20261019": (791, "friendship")}
    machine = build_machine(entered=True, teleported=True, **flags)
    scanned = []

    def observe_scan(name, pixels, *args, **kwargs):
        atom = machine.templates.evidence.atom(name)
        x, y, width, height = atom.region
        expected_patch = screen[y:y+height, x:x+width]
        assert pixels.shape == expected_patch.shape
        assert pixels.ctypes.data == expected_patch.ctypes.data
        assert kwargs["reference_size"] == (width, height)
        assert kwargs["region"] == (0, 0, width, height)
        scanned.append(atom.region)
        return original_scan(name, pixels, *args, **kwargs)

    monkeypatch.setattr(labyrinth_stone, "scan_repeated_with_fallback", observe_scan)
    with matching_backend(backend), recognition_scope() as trace:
        note_frame(screen)
        action = machine.next_action(screen)
    scans = [event for event in trace.events if event["name"] == "repeated_scan"]
    assert scanned and scans
    assert all(event["frame"] == 1 and event["frame_size"] == (1920, 1080)
               and event["coordinate_space"] == "game_content_px" and event["region"] in scanned
               for event in scans)
    assert (action.name if action else None) == action_name
    if action is not None:
        assert action.frame_size == (1920, 1080)
        assert frame_geometry.is_content_point(action.point)
        assert action.source_page == "商店页"
    if action_name == "buy-stone":
        row, kind = expected_rows[fixture]
        assert action.point == (1792, row)
        assert (machine.pending_row, machine.pending_kind) == (row, kind)
        assert action.target_pages == ("购买确认弹窗",)
    elif action_name == "scroll-shop":
        assert machine.pending_row is None and machine.pending_kind is None
        assert action.in_page_evidence
    else:
        assert machine.shop_scan_unproven
        assert machine.pending_row is None and machine.pending_kind is None
        assert "迷宫商店扫描未确认" in machine.blocked_reason
    assert machine.bought == 0


@pytest.mark.parametrize("name", ["room", "room_entering", "room_west"])
def test_original_maze_map_blob_preserves_reference_result(name):
    from auto_game_unified.games.epic7.evidence import labyrinth_stone as visual

    screen = frame(name)
    ratio, center = visual.map_button_blue_blob(screen)
    count, expected = (7395, (186, 132)) if name == "room_west" else (13958, (98, 78))
    assert ratio == pytest.approx(count / 52000)
    assert center == expected


@pytest.mark.parametrize("backend", ["pc", "emulator"])
@pytest.mark.parametrize("name", ["shop", "shop_mostly_bought", "shop_clipped_bottom_row_live_20261019"])
def test_original_maze_merchant_reads_match_reference(name, backend):
    from auto_game_unified.core.matcher import matching_backend
    from auto_game_unified.games.epic7.evidence import labyrinth_stone as visual
    from auto_game_unified.games.epic7.evidence.shop_purchase import (
        read_shop_row_name,
        read_shop_row_quota,
    )

    screen = frame(name)
    expected = {
        "shop": {
            247: (835, '友情点数', (1, 1)),
            464: (844, '下级装备强化石', (1, 1)),
            682: (835, '传说神器强化石', (1, 1)),
            899: (844, '下级装备强化石', (1, 1)),
        },
        "shop_mostly_bought": {
            139: (0, None, (0, 1)),
            356: (0, '传说神器强化石', (0, 1)),
            574: (0, '下级装备强化石', (0, 1)),
            791: (844, '强化拳套', (1, 1)),
            1009: (0, '下级装备强化石', (0, 1)),
        },
        "shop_clipped_bottom_row_live_20261019": {
            139: (817, None, (1, 1)),
            356: (0, '下级神器强化石', (0, 1)),
            574: (835, '梦之卷轴', None),
            791: (844, '友情点数', (1, 1)),
            1009: (3, '下级装备强化石', (0, 1)),
        },
    }[name]
    with matching_backend(backend):
        buttons = build_machine()._locate_all(screen, "buy_button")
        assert len(buttons) == len(expected)
        for button in buttons:
            _, y = button.center
            white, item, quota = expected[y]
            assert visual.button_white_pixels(screen, button.center) == white
            assert read_shop_row_quota(screen, y, labyrinth_stone.MERCHANT_ROW) == quota
            assert read_shop_row_name(screen, y, labyrinth_stone.MERCHANT_ROW) == item


@pytest.mark.parametrize("backend", ["pc", "emulator"])
def test_buy_button_right_occlusion_preserves_original_physical_centers(backend):
    """Controlled right-side overlay on a real shop frame, not an additional live capture."""
    from auto_game_unified.core.matcher import matching_backend, scan_repeated_with_fallback

    screen = frame("shop")
    with matching_backend(backend):
        machine = build_machine()
        template = machine.templates.buy_button
        height, width = template.shape[:2]
        expected = {(1792, y) for y in labyrinth_stone.SHOP_TOP_BUY_ROWS}
        target = (1792, 247)
        left, top = target[0] - width // 2, target[1] - height // 2
        assert width > 60
        blocked = screen.copy()
        # Only the right portion of one button is covered with unrelated actual frame pixels.
        blocked[top:top + height, left + 60:left + width] = screen[:height, :width - 60]
        atom = machine.templates.evidence.atom("buy_button")
        with machine._search_window(blocked, atom.region) as (pixels, region, size):
            full_width = scan_repeated_with_fallback(
                "buy_button", pixels, template, atom.threshold,
                region=region, reference_size=size, text=atom.text_fallback,
            )
        assert full_width.rejection is None
        full_centers = {
            found.center for match in full_width.matches
            if (found := machine._screen_match(match, atom.region)) is not None
        }
        assert full_centers == expected - {target}
        assert {m.center for m in machine._locate_all(screen, "buy_button")} == expected
        assert {m.center for m in machine._locate_all(blocked, "buy_button")} == expected


def test_shop_signature_keeps_bottom_row(monkeypatch):
    from auto_game_unified.core.matcher import Match

    screen = frame("shop_clipped_bottom_row_live_20261019")
    machine = build_machine()
    monkeypatch.setattr(machine, "_locate_all", lambda *_: [Match((1792, 1034), 0.99)])
    measured, = machine._shop_signature(screen)
    assert measured[0] == 1034
    np.testing.assert_array_equal(measured[1], screen[964:1019, 833:1280])


@pytest.mark.parametrize("backend", ["pc", "emulator"])
@pytest.mark.parametrize("case", ["region1", "actual_pc_region2", "synthetic_region4"])
def test_selected_row_number_must_confirm_own_gold_row(monkeypatch, backend, case):
    from auto_game_unified.core.matcher import Match, matching_backend

    screen = (pc_lab_frame("region1_completed_pc_20261104")
              if case == "actual_pc_region2" else frame("labyrinth_detail"))
    if case == "synthetic_region4":
        screen = screen.copy()
        # Explicit synthetic counterexample: copy actual row-4 glyph pixels into the selected row.
        screen[550:586, 1020:1110] = screen[1012:1048, 1020:1110]
    with matching_backend(backend):
        machine = build_machine()
        locate = machine._locate
        if case != "region1":
            # Inject only the documented false region-1 template reading; real gold and OCR stay live.
            monkeypatch.setattr(machine, "_locate", lambda pixels, name, **kwargs:
                Match((1080, 569), .8913) if name == "region_row1_label"
                else locate(pixels, name, **kwargs))
        assert machine._region1_selected(screen) == (case == "region1")
        assert machine._at_labyrinth_detail(screen).name == (
            "open-team" if case == "region1" else "scroll-regions"
        )
        if case != "region1":
            machine.region_scrolls = labyrinth_stone.MAX_REGION_SCROLLS
            with pytest.raises(UnrecognizedScreen, match="仍未确认"):
                machine._at_labyrinth_detail(screen)
