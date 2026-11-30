"""支线刷新倒计时：**只读巡检**那一支（2026-11-12 用户要求）。

需求原话：「在所有的路线跑完的最后，额外跑一次这个支线路线，进入到这个页面看一下
它还有多长时间，把它记下来」。

两条铁律钉在这个文件里，改代码的人先读这两条再动手：

1. **只读**。``countdown_only=True`` 之后，状态机只许点两下 —— 支线故事页的
   「支线故事」标签、支线列表里普通条目的「入场」。地图 / 队伍 / 场景 / 战斗页上
   **一个动作都不许产出**：那上面任何一次点击都是「开始打图」，与"只是看一眼"相反。
   反向验证放在 ``test_countdown_mode_never_produces_a_click_on_any_other_page``，
   它**遍历整个夹具目录**，别改成只测一两张。
2. **读不到不猜**。Episode 详情页上 OCR 没读出「剩余 N 天 N 小时」就返回
   ``(True, None)``（这一页归我管、但不动手），靠状态超时收场 —— 绝不用上一帧、
   上一个页面或任何默认值顶替。
"""

from __future__ import annotations

import importlib.util
from pathlib import Path

import numpy as np
import pytest

from auto_game_unified.games.epic7 import side_story as side_story_module
from auto_game_unified.games.epic7.side_story import (
    SideStoryCountdownEnded,
    SideStoryCountdownRead,
    build_side_story_machine,
    read_period_countdown,
)
from auto_game_unified.tests.fixture_images import read_rgb_fixture as _load


ROOT = Path(__file__).resolve().parents[1]
FIXTURES = ROOT / "tests" / "fixtures" / "epic7_side_story"
TEMPLATES = ROOT / "games" / "epic7" / "templates" / "side_story"

def list_page() -> np.ndarray:
    """「可进入的支线故事」列表（2026-11-12 真机）。

    两条活动条目左下角有绿色「剩余 N 天」，最上面那条普通支线只有右下角「入场」
    ⇒ `enter_normal_sub_story` 应当挑中它（1842,767 一带）。
    """

    return _load(FIXTURES / "sub_story_list_live_20261112.png")


def episode_page() -> np.ndarray:
    """Episode 详情页（2026-11-12 真机）：左下角「剩余 13天 12小时」。"""

    return _load(FIXTURES / "episode_countdown_live_20261112.png")


def story_hub_page() -> np.ndarray:
    """支线故事页（旧的 `side_story.png`）：有「快速入场」+ 右上「支线故事」标签。"""

    return _load(FIXTURES / "side_story.png")


def countdown_ended_page() -> np.ndarray:
    """倒计时结束态（2026-11-26 真机）：Episode 页左下角只剩「开启其他支线故事」，
    没有「剩余 N天N小时」——本期已到期、可开启新一期。"""

    return _load(FIXTURES / "episode_countdown_ended_live_20261126.png")


# 只读巡检**允许**动手的三页（各自的断言在下面单独写）。
_CHAIN_FIXTURES = frozenset(
    {
        "side_story.png",
        "sub_story_list_live_20261112.png",
        # 2026-11-27 的列表实拍（「入场」右下角多了一颗小绿装饰），同属巡检链上的
        # 合法页面：巡检本来就要在列表上点「入场」，不在这条"不许动手"的护栏里。
        "sub_story_list_entry_decoration_20261127.png",
        "episode_countdown_live_20261112.png",
        # 2026-11-29 模拟器实拍：剩余不足一天时游戏把「N小时」换成「N分」
        # （「剩余 11天 51分」）。同属巡检链上的合法终点页。
        "episode_countdown_minutes_live_20261129.png",
        # 结束态也是巡检链上的合法终点（读不到数字但能正常收工），不是"其他页"。
        # 它的断言单列在 ①b，不在这条"不许动手"的护栏里。
        "episode_countdown_ended_live_20261126.png",
    }
)


def _machine():
    return build_side_story_machine(TEMPLATES, countdown_only=True)


def _pc_machine():
    """PC 模板根（`templates/side_story/pc/` 里才有期次主页那两颗判据图）。

    模拟器侧它们必须是空元组 ⇒ 本函数只在「PC 专属中间页」那一条用例里用。
    离线回放按历史规则直接构造 ``TemplateDir`` 读 ``pc/`` 素材，不走
    ``resolve_template_dir`` —— 正常入口的取图策略（共享/覆盖）归 PC 迁移管，
    本用例只验「认不出落点时不补点」，不跟着它的口径变。
    """

    from auto_game_unified.games.epic7.template_paths import TemplateDir

    root = ROOT / "games" / "epic7" / "templates"
    return build_side_story_machine(
        TemplateDir(root / "side_story", "pc"), countdown_only=True
    )


class _StubOCR:
    """把 `read_period_countdown` 换成固定读数（不依赖可选依赖、也不烧 1.1 秒）。

    用上下文管理器而不是裸 monkeypatch：这些用例要在同一个用例里**多次**开关它
    （尤其遍历夹具那条），进出必须成对。
    """

    def __init__(self, payload):
        self.payload = payload
        self._original = None

    def __enter__(self):
        self._original = side_story_module.read_period_countdown
        side_story_module.read_period_countdown = lambda screen: self.payload
        return self

    def __exit__(self, *exc_info):
        side_story_module.read_period_countdown = self._original
        return False


# --------------------------------------------------------------------------
# ① 只读：不许在「会开始打图」的页面上产出动作
# --------------------------------------------------------------------------


def test_countdown_mode_goes_for_the_list_then_the_episode():
    """正路：支线故事页 → 点标签进列表 → 点普通支线的入场 → 到 Episode 详情。"""

    action = _machine().next_action(story_hub_page())
    assert action is not None
    assert action.name == "open_sub_story_list", (
        "只读巡检也必须走「标签 → 列表」这条新入口，"
        "不能退回「快速入场」（有活动时会被顶掉）"
    )
    assert action.source_page == "支线故事"

    action = _machine().next_action(list_page())
    assert action is not None
    assert action.name == "enter_normal_sub_story"
    assert action.source_page == "支线列表"


def test_countdown_page_raises_with_the_payload_and_stashes_it():
    """Episode 详情页读到了 ⇒ 抛 ``SideStoryCountdownRead`` 并留在账本上。

    为什么要「先记账再抛」：抛出去之后基类主循环只打一行日志就收工，没人能再把
    栈上的对象捞回来 —— 落盘靠调用方在 ``run()`` 返回后读 ``machine.countdown_read``。
    """

    payload = {"days": 13, "hours": 12, "raw": "剩余 13天 12小时"}
    machine = _machine()
    with _StubOCR(payload):
        with pytest.raises(SideStoryCountdownRead) as caught:
            machine.next_action(episode_page())

    assert caught.value.payload == payload
    assert "13" in str(caught.value) and "12" in str(caught.value)
    assert machine.countdown_read == payload


def test_countdown_page_without_readable_text_does_not_click():
    """读不到字 ⇒ 这一页归我管但不动手（不猜、不乱点）。"""

    machine = _machine()
    with _StubOCR(None):
        action = machine.next_action(episode_page())

    assert action is None
    assert machine.countdown_read is None


def test_countdown_mode_walks_the_pc_event_home_instead_of_getting_stuck():
    """PC 上点完「入场」先落「期次主页」，点「故事」才到 Episode 详情。

    不接这一步的话巡检在 PC 上永远停在期次主页等到超时 —— 而 ``side_story`` 是
    在 ``PC_READY_ROUTES`` 里的，那就是一条死代码。模拟器侧这两颗模板是空元组，
    本用例用 PC 模板根单独验。
    """

    action = _pc_machine().next_action(_load(FIXTURES / "event_home.png"))
    assert action is not None
    assert action.name == "enter_event_story"
    assert action.source_page == "期次主页"

    # 反证：模拟器口径下这一帧不归巡检管（也不归普通模式管），不会点任何东西。
    with _StubOCR(None):
        assert _machine().next_action(_load(FIXTURES / "event_home.png")) is None


def test_countdown_mode_never_produces_a_click_on_any_other_page():
    """**反向验证**：除那三页之外，夹具目录里的每一帧都不许产出动作。

    这是「只读」这条铁律唯一的机器守卫。地图帧上普通模式会给 ``pick_stage``、
    队伍页给 ``start_mission``、场景页给 ``advance_stage`` —— 只读巡检一个都不能给。
    """

    machine = _machine()
    checked = 0
    with _StubOCR(None):
        for path in sorted(FIXTURES.glob("*.png")):
            if path.name in _CHAIN_FIXTURES:
                continue
            action = machine.next_action(_load(path))
            assert action is None, (
                f"{path.name} 上产出了动作 {getattr(action, 'name', action)!r}；"
                "只读巡检不许在任何会开始打图的页面上点东西"
            )
            checked += 1

    assert checked >= 20, "夹具目录没扫全，这条反向验证等于没跑"


# --------------------------------------------------------------------------
# ①b 倒计时结束态：左下角变成「开启其他支线故事」（2026-11-26 用户要求）
# --------------------------------------------------------------------------


def test_countdown_ended_page_stops_cleanly_instead_of_waiting_forever():
    """结束态帧必须**正常收工**，不是 return None 干等到页面超时。

    这帧上 `adventure` 命中 0.9997（点「入场」其实成功了、已站在 Episode 页），
    但左下角是循环箭头 + 一行「开启其他支线故事」，没有倒计时数字 ⇒ OCR 返回
    None。旧代码在 adventure 分支里读不到就 `(True, None)`，主循环白等 900 秒
    再报「页面无进展」。用户口径：这表示本期已结束、可以打新支线了。
    """

    machine = _machine()
    with pytest.raises(SideStoryCountdownEnded) as caught:
        machine.next_action(countdown_ended_page())

    assert caught.value.payload["ended"] is True
    assert caught.value.payload["raw"] == "开启其他支线故事"
    assert machine.countdown_read is caught.value.payload


def test_countdown_ended_does_not_fire_on_an_active_episode_page():
    """反证：未结束的 Episode 页读到的是倒计时，不能被结束态判据抢走。"""

    machine = _machine()
    with _StubOCR({"days": 13, "hours": 12, "raw": "剩余 13天 12小时"}):
        with pytest.raises(SideStoryCountdownRead) as caught:
            machine.next_action(episode_page())
    assert caught.value.payload.get("ended") is not True


def test_countdown_ended_icon_abstains_on_every_other_fixture():
    """反向验证：结束态图标除这一帧外不在任何夹具上命中（阈值 0.80 两头留空档）。"""

    from auto_game_unified.games.epic7.side_story import _COUNTDOWN_ENDED_THRESHOLD

    machine = _machine()
    for path in sorted(FIXTURES.glob("*.png")):
        if path.name == "episode_countdown_ended_live_20261126.png":
            continue
        assert machine._locate(_load(path), "countdown_ended", _COUNTDOWN_ENDED_THRESHOLD) is None, (
            f"{path.name} 误命中结束态图标，阈值需要重扫"
        )


# --------------------------------------------------------------------------
# ② OCR：真跑一次（缺可选依赖就跳过，不让它变成假绿灯）
# --------------------------------------------------------------------------

_NEEDS_OCR = pytest.mark.skipif(
    importlib.util.find_spec("rapidocr_onnxruntime") is None,
    reason="没装可选的 OCR 依赖（rapidocr-onnxruntime）",
)


@pytest.fixture(scope="module")
def countdown_ocr_model():
    with pytest.MonkeyPatch.context() as patch:
        patch.setattr(side_story_module, "_OCR_ENGINE", None)
        yield


@_NEEDS_OCR
def test_real_ocr_reads_the_live_frame(countdown_ocr_model):
    """真机帧上确实能读出「剩余 13天 12小时」（这一行字只有约 24px 高）。"""

    payload = read_period_countdown(episode_page())
    assert payload is not None, "这一帧读不出倒计时 —— 换过模板 / 改过裁切区域？"
    assert payload["days"] == 13
    assert payload["hours"] == 12
    assert "13" in payload["raw"]


@_NEEDS_OCR
def test_ocr_returns_none_on_a_page_without_the_line(countdown_ocr_model):
    """列表页没有那行字 ⇒ 必须返回 None（判据不能"什么都能读出个东西"）。"""

    assert read_period_countdown(list_page()) is None


@_NEEDS_OCR
@pytest.mark.parametrize("name", ["side_story.png", "event_home.png", "outpost_team.png", "map.png"])
def test_ocr_abstains_on_other_real_pages(name, countdown_ocr_model):
    assert read_period_countdown(_load(FIXTURES / name)) is None


@_NEEDS_OCR
def test_countdown_detector_does_not_upscale_the_short_edge(monkeypatch):
    import rapidocr_onnxruntime
    from unittest.mock import Mock

    constructor = Mock()
    monkeypatch.setattr(rapidocr_onnxruntime, "RapidOCR", constructor)
    monkeypatch.setattr(side_story_module, "_OCR_ENGINE", None)

    assert side_story_module._ocr_engine() is constructor.return_value
    constructor.assert_called_once_with(det_limit_type="max", det_model_path=None)


# --------------------------------------------------------------------------
# ③ 账本：同一帧只跑一次 OCR，换帧必须重读
# --------------------------------------------------------------------------


def test_same_frame_only_runs_ocr_once():
    """主循环对一帧会问两遍（preview 一遍、next_action 一遍），OCR 单次约 1.1 秒。

    不缓存就白烧一倍时间；缓存到**下一帧**又会把上一页的读数当成这一页的。
    """

    machine = _machine()
    calls: list[int] = []

    def counting(screen):
        calls.append(1)
        return {"days": 3, "hours": 4, "raw": "剩余 3天 4小时"}

    original = side_story_module.read_period_countdown
    side_story_module.read_period_countdown = counting
    try:
        frame = episode_page()
        # preview 也会抛（它跑的就是同一个 next_action），结论门槛靠的是它的重复次数。
        with pytest.raises(SideStoryCountdownRead):
            machine.preview(frame)
        with pytest.raises(SideStoryCountdownRead):
            machine.next_action(frame)
        assert len(calls) == 1, "同一帧被 OCR 了两遍"

        # 换一帧（即便像素一模一样，也是另一个对象）必须重新读。
        with pytest.raises(SideStoryCountdownRead):
            machine.next_action(episode_page().copy())
    finally:
        side_story_module.read_period_countdown = original

    assert len(calls) == 2


def test_normal_mode_is_untouched_by_the_countdown_branch():
    """不打开开关时行为一个字节都不变（Episode 详情页照旧点「冒险」）。"""

    action = build_side_story_machine(TEMPLATES).next_action(episode_page())
    assert action is not None
    assert action.name == "enter_adventure"


# --------------------------------------------------------------------------
# ③ 顺手读「月光剧场入口卡左上角有没有绿 F」（2026-11-15 用户要求）
#
# 用户原话：「同时看下月光剧场左上是否有绿 F 记录下来，写在刷新时间旁边」，
# 补一句「不要进到里面，就看外面这个 F 就行」。所以这一趟**一步都不进剧场** ——
# 那张卡就长在支线故事页右侧，站在原地看着读。
# --------------------------------------------------------------------------


def test_moonlight_free_badge_is_read_on_the_story_hub_page():
    """支线故事页：既能点「支线故事」标签，也能读到绿 F = 今天的免费已更新。"""

    machine = _machine()
    action = machine.next_action(story_hub_page())

    assert action is not None and action.name == "open_sub_story_list"
    assert machine.moonlight_free is True


def test_missing_badge_reads_as_used_not_as_yesterday_s_value():
    """**反向验证**：把角标那块抹掉，同一页必须读成 ``False``。

    这条钉子防的是「判据写成了恒真」—— 恒真的话，用户第二天会看到"免费已更新"
    却点了没有免费，那比不显示更糟。
    """

    blank = story_hub_page().copy()
    blank[400:500, 1520:1660] = blank[500:600, 1520:1660]
    machine = _machine()
    machine.next_action(blank)

    assert machine.moonlight_free is False


def test_moonlight_free_stays_unknown_when_the_card_was_never_seen():
    """只走到列表页（那张卡根本不在这一页）⇒ 留 ``None``。

    不拿"没看见"冒充"没有"：便签上宁可少一句，也不写一句没读到的结论。
    """

    machine = _machine()
    machine.next_action(list_page())

    assert machine.moonlight_free is None


def test_normal_entry_point_ignores_the_small_decoration_on_the_button_edge():
    """普通支线「入场」的点击点必须落在字上，不能取按钮右缘外的小装饰。

    2026-11-27 实跑：这一版列表的「入场」右下角多了一个 10x13 的小绿块
    （中心 1863,780，面积 43），而「入场」两个字是 22x23、面积 250、中心 1836。
    原来按「最右」挑 + 右移 6，算出 (1869,767) —— 落在按钮外面，四次点击
    全部无反应，整条路线卡在「来源页面=支线列表仍在」重试到失败。
    改成按面积最大挑之后回到 (1842,767)，实测一击即入期次主页。
    """

    screen = _load(FIXTURES / "sub_story_list_entry_decoration_20261127.png")
    point = _machine()._pick_normal_sub_story(screen)

    assert point is not None
    x, y = point
    assert y == 767
    assert 1825 <= x <= 1850, f"点击点 {point} 落在「入场」按钮之外"


def test_normal_entry_point_still_picks_the_plain_entry_on_the_old_list():
    """反向：旧列表（没有那颗小装饰）的点击点不许被这次改动带到别处。"""

    point = _machine()._pick_normal_sub_story(
        _load(FIXTURES / "sub_story_list_live_20261112.png")
    )

    assert point is not None
    x, y = point
    assert y == 767
    assert 1825 <= x <= 1850


# --------------------------------------------------------------------------
# ④ 2026-11-29 两处实跑故障的回归
#
# 模拟器 10:12：详情页已到达（adventure 0.9996）、OCR 读出「剩余 11天 51分」，
#   但旧 _COUNTDOWN_PATTERN 只认「天＋小时」⇒ 读数 None ⇒ 巡检把「读不到」当成
#   「转场未确认」，主循环按过期来源页（支线列表）补点旧「入场」坐标四次。
# PC 13:46：点期次主页「故事」后落在「观看故事」列表（右下「观看」、无倒计时）。
#   该页没有任何已登记判据（watch_story 原始分仅 0.34），巡检返回 (True, None)
#   却不清来源确认 ⇒ 主循环差点按过期来源页（期次主页）补点 (1710,440)。
# 共同根因：「已到达详情页」与「已读取倒计时」没有分开确认。
# --------------------------------------------------------------------------


def minutes_page() -> np.ndarray:
    """2026-11-29 10:12 模拟器现场帧：左下角「剩余 11天 51分」。"""

    return _load(FIXTURES / "episode_countdown_minutes_live_20261129.png")


def pc_watch_story_page() -> np.ndarray:
    """2026-11-29 13:46 PC 停止帧：「观看故事」章节列表，右下「观看」，无倒计时。"""

    return _load(FIXTURES / "pc_watch_story_list_live_20261129.png")


@_NEEDS_OCR
def test_real_ocr_reads_the_minutes_format_without_dropping_it(countdown_ocr_model):
    """剩余不足一天时游戏写「N分」而不是「N小时」：分钟必须原值带回。"""

    payload = read_period_countdown(minutes_page())
    assert payload is not None, "分钟格式的倒计时读不出来（2026-11-29 10:12 现场）"
    assert payload["days"] == 11
    assert payload["minutes"] == 51
    assert "hours" not in payload, "分钟读数不许伪装成 0 小时"
    assert "51分" in payload["raw"]


@_NEEDS_OCR
def test_real_ocr_still_reads_the_hours_format(countdown_ocr_model):
    """反证：旧格式「剩余 13天 12小时」一个字都不许改坏。"""

    payload = read_period_countdown(episode_page())
    assert payload is not None
    assert payload["days"] == 13
    assert payload["hours"] == 12
    assert "minutes" not in payload


def test_minutes_reading_reaches_the_stop_message_and_the_ledger():
    """分钟读数要原样进停止文案与账本（落盘/汇总/便签在各自文件里另验）。"""

    payload = {"days": 11, "minutes": 51, "raw": "剩余 11天 51分"}
    machine = _machine()
    with _StubOCR(payload):
        with pytest.raises(SideStoryCountdownRead) as caught:
            machine.next_action(minutes_page())

    assert caught.value.payload == payload
    assert "11" in str(caught.value) and "51 分" in str(caught.value)
    assert machine.countdown_read == payload


def test_episode_arrival_is_confirmed_even_when_ocr_reads_nothing():
    """「已到达详情页」与「已读取倒计时」分开确认：读不到字也要认页。

    不认页的话 `_confirmed_page` 停留在上一个动作的来源页（支线列表），
    主循环会判「来源仍在」而补点旧「入场」坐标 —— 2026-11-29 10:12 实跑形态。
    """

    for frame in (episode_page(), minutes_page()):
        machine = _machine()
        with _StubOCR(None):
            action = machine.next_action(frame)
        assert action is None, "读不到字只许继续观察，不许产出动作"
        assert machine._confirmed_page == "Episode详情"


def test_runner_accepts_the_arrival_and_never_reclicks_the_entry():
    """主循环验收口径：详情页确认之后，旧「入场」动作必须被判转场完成。"""

    from auto_game_unified.games.epic7.side_story import SideStoryRunner

    machine = _machine()
    enter = machine.next_action(list_page())
    assert enter.name == "enter_normal_sub_story"
    runner = SideStoryRunner(machine, _ReplayRuntime(), sleep=lambda _: None)

    with _StubOCR(None):
        action = machine.next_action(minutes_page())

    assert action is None
    assert runner._transition_completed(enter, action, machine._confirmed_page)
    assert machine._confirmed_page != enter.source_page, (
        "来源页确认过期：主循环会据此补点旧坐标"
    )


def test_watch_story_list_frame_is_read_only_and_drops_the_stale_source():
    """PC「观看故事」列表：不发观看/冒险/开战，也不许留着过期来源页等补点。

    现有判据认不出这一页（也不许为它增图）：正确行为是清掉来源确认、只等待，
    由状态超时失败关闭留证 —— 而不是拿「期次主页」的旧坐标再点一次。
    """

    from auto_game_unified.games.epic7.side_story import SideStoryRunner

    machine = _pc_machine()
    enter = machine.next_action(_load(FIXTURES / "event_home.png"))
    assert enter.name == "enter_event_story"
    assert machine._confirmed_page == "期次主页"

    action = machine.next_action(pc_watch_story_page())
    assert action is None, "观看故事列表上不许发出任何动作（观看=开始打图）"
    assert machine._confirmed_page == "", (
        "认不出的页面必须清掉来源确认，否则主循环按过期来源页补点旧坐标"
    )
    runner = SideStoryRunner(machine, _ReplayRuntime(), sleep=lambda _: None)
    assert not runner._transition_completed(enter, action, machine._confirmed_page)
    assert machine._confirmed_page != enter.source_page

    # 模拟器口径同一帧也只读不动（反向护栏会再扫一遍全夹具）。
    with _StubOCR(None):
        assert _machine().next_action(pc_watch_story_page()) is None


class _ReplayRuntime:
    """够主循环跑的最小替身：抓帧按脚本、点击只记账、时钟手动拨。"""

    diagnostic_dir = None
    dry_run = False

    def __init__(self, frames=(), clock=None):
        self.frames = list(frames)
        self.clicks: list[tuple[int, int]] = []
        self.lines: list[str] = []
        self.clock = clock if clock is not None else [0.0]

    def capture(self):
        if len(self.frames) > 1:
            return self.frames.pop(0)
        return self.frames[0]

    def click(self, point, action=""):
        self.clicks.append(point)

    def log(self, message):
        self.lines.append(message)

    def save_diagnostic(self, label, screen=None):
        return None

    def now(self):
        return self.clock[0]


def _replay(machine, frames, monkeypatch=None):
    """跑真主循环直到收工或超时；返回 (runtime, 异常或 None)。"""

    from auto_game_unified.games.epic7.side_story import SideStoryRunner

    runtime = _ReplayRuntime(frames)
    runner = SideStoryRunner(
        machine, runtime, sleep=lambda _: runtime.clock.__setitem__(0, runtime.clock[0] + 2.0),
        poll_seconds=0.0,
    )
    try:
        runner.run(max_cycles=1)
    except RuntimeError as error:
        return runtime, error
    return runtime, None


def test_main_loop_replay_emu_minutes_frame_clicks_entry_only_once():
    """回放 2026-11-29 10:12：列表点一次入场 → 详情页读不到字只观察 → 超时留证。

    旧行为在这里点四次旧「入场」坐标（日志 10:10:28 尝试=4/4）。
    """

    machine = _machine()
    with _StubOCR(None):
        runtime, error = _replay(machine, [list_page(), list_page(), minutes_page()])

    assert len(runtime.clicks) == 1, f"补点了旧坐标：{runtime.clicks}"
    assert any(
        "完成=enter_normal_sub_story" in line and "Episode详情" in line
        for line in runtime.lines
    ), "详情页到达没有被确认为转场完成"
    assert not any("重试=enter_normal_sub_story" in line for line in runtime.lines)
    assert error is not None, "读不到字必须失败关闭留证，不许静默收工"


def test_main_loop_replay_pc_watch_story_frame_never_reclicks_story_point():
    """回放 2026-11-29 13:46：期次主页点一次「故事」→ 观看故事列表只等待 → 超时留证。

    旧行为把过期来源页「期次主页」当成「来源仍在」，45 秒后会在观看故事列表上
    补点 (1710,440)（落在章节列表行上）。用户 13:46:28 手动停止才没点上。
    """

    machine = _pc_machine()
    runtime, error = _replay(
        machine,
        [_load(FIXTURES / "event_home.png"), _load(FIXTURES / "event_home.png"),
         pc_watch_story_page()],
    )

    assert len(runtime.clicks) == 1, f"在观看故事列表上补点了旧坐标：{runtime.clicks}"
    assert not any("重试=enter_event_story" in line for line in runtime.lines)
    assert error is not None, "认不出的落点必须失败关闭留证"
    assert "enter_event_story" in str(error)


# --------------------------------------------------------------------------
# ⑤ 巡检装配（main.inspect_side_story_countdown）：分钟落盘与读不到保留旧读数
# --------------------------------------------------------------------------


def _inspect_with_payload(monkeypatch, tmp_path, payload):
    """替掉探针与 run_mode，只验巡检装配这一段：账本 → 落盘 → 返回。"""

    from types import SimpleNamespace

    from auto_game_unified import main as main_module
    from auto_game_unified.core import countdown

    monkeypatch.setenv("EPIC7_DATA_DIR", str(tmp_path))
    probe = _ReplayRuntime([np.zeros((1132, 1982, 3), dtype=np.uint8)])
    monkeypatch.setattr(main_module, "_build_daily_probe", lambda **kw: (probe, None))

    def fake_run_mode(*, spec, **kwargs):
        machine = spec.build_machine(ROOT / "games" / "epic7" / "templates", "stage")
        machine.countdown_read = payload
        return SimpleNamespace(stopped_during_closeout=False)

    monkeypatch.setattr(main_module, "run_mode", fake_run_mode)
    return main_module.inspect_side_story_countdown(
        window_backend="emulator", stop_file=None
    ), countdown


def test_inspect_persists_minutes_without_losing_them(monkeypatch, tmp_path):
    reported, countdown = _inspect_with_payload(
        monkeypatch, tmp_path, {"days": 11, "minutes": 51, "raw": "剩余 11天 51分"}
    )

    assert reported["minutes"] == 51
    stored = countdown.load_countdown()
    assert stored["days"] == 11
    assert stored["minutes"] == 51
    assert "hours" not in stored
    assert stored["raw"] == "剩余 11天 51分"


def test_inspect_persists_the_old_hours_format_unchanged(monkeypatch, tmp_path):
    reported, countdown = _inspect_with_payload(
        monkeypatch, tmp_path, {"days": 13, "hours": 12, "raw": "剩余 13天 12小时"}
    )

    assert reported["hours"] == 12
    stored = countdown.load_countdown()
    assert stored["hours"] == 12
    assert "minutes" not in stored


def test_inspect_keeps_the_last_good_reading_and_its_stamp_when_unreadable(
    monkeypatch, tmp_path
):
    """读不到（OCR 无结果）⇒ 不覆盖上一次成功读数，read_at 保留原时间。"""

    from auto_game_unified.core import countdown

    monkeypatch.setenv("EPIC7_DATA_DIR", str(tmp_path))
    countdown.save_countdown(13, 12, raw="剩余 13天 12小时")
    path = countdown.countdown_path()
    before = path.read_text(encoding="utf-8")

    reported, _ = _inspect_with_payload(monkeypatch, tmp_path, None)

    assert reported is None
    assert path.read_text(encoding="utf-8") == before, "读不到时覆盖了上一次读数"

@pytest.mark.parametrize("backend", ["emulator", "pc"])
def test_countdown_inspection_never_confirms_a_battle_popup(monkeypatch, backend):
    from auto_game_unified import main
    from auto_game_unified.core.runtime import Runtime

    screen = _load(
        FIXTURES.parent / "epic7_global" / "battle_start_confirm_emulator_live_20261129.png"
    )
    clicks = []
    captures = 0

    class EndOfRecording(BaseException):
        pass

    def capture():
        nonlocal captures
        if captures == 2:
            raise EndOfRecording
        captures += 1
        return screen.copy()

    runtime = Runtime(capture, clicks.append, back=lambda: None)
    probe = Runtime(lambda: screen.copy(), clicks.append)
    monkeypatch.setattr(main, "_build_daily_probe", lambda **kwargs: (probe, None))
    monkeypatch.setattr(main, "_build_runtime", lambda *args, **kwargs: runtime)
    monkeypatch.setattr(main, "read_account", lambda frame: None)

    def capture_at_entry(_spec, _machine, _navigator, guarded_runtime, _home_return):
        guarded_runtime.capture()
        raise EndOfRecording

    monkeypatch.setattr(main, "_enter_mode", capture_at_entry)

    with pytest.raises(EndOfRecording):
        main.inspect_side_story_countdown(window_backend=backend, stop_file=None)

    assert clicks == []
