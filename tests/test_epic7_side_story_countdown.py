"""支线倒计时只读巡检回归。

仅在已知巡检入口链上推进；地图、队伍、场景、战斗及未知页不得产生业务输入。
到达详情与 OCR 读数分开确认；读数缺失等待超时，结束态独立确认。
全夹具目录负例验证不得缩减为少量样本。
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
    """支线列表：两条活动有剩余天数标记，普通条目入口约(1842,715)。"""

    return _load(FIXTURES / "sub_story_list_live_20261112.png")


def episode_page() -> np.ndarray:
    """Episode详情夹具，倒计时13天12小时。"""

    return _load(FIXTURES / "episode_countdown_live_20261112.png")


def story_hub_page() -> np.ndarray:
    """支线故事页（旧的 `side_story.png`）：有「快速入场」+ 右上「支线故事」标签。"""

    return _load(FIXTURES / "side_story.png")


def countdown_ended_page() -> np.ndarray:
    """Episode结束态，无剩余时间数字，允许提示开启其他支线。"""

    return _load(FIXTURES / "episode_countdown_ended_live_20261126.png")


# 只读巡检**允许**动手的三页（各自的断言在下面单独写）。
_CHAIN_FIXTURES = frozenset(
    {
        "side_story.png",
        "event_home_hub.png",
        "sub_story_list_live_20261112.png",
        # 普通列表带入口装饰，属于巡检合法输入页。
        "sub_story_list_entry_decoration_20261127.png",
        "episode_countdown_live_20261112.png",
        # PC列表标题原样0.57不过阈，文字兜底确认后才允许入场。
        "sub_story_list_pc_live_20261204.png",
        # 11天51分是合法终点读数。
        "episode_countdown_minutes_live_20261129.png",
        # 结束态也是巡检链上的合法终点（读不到数字但能正常收工），不是"其他页"。
        # 它的断言单列在 ①b，不在这条"不许动手"的护栏里。
        "episode_countdown_ended_live_20261126.png",
    }
)


def _machine():
    return build_side_story_machine(TEMPLATES, countdown_only=True)


def _pc_machine():
    """直接构造 PC TemplateDir 的离线巡检机；不代表生产入口解析策略。"""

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


def test_countdown_can_open_the_ordinary_list_from_the_event_banners():
    action = _machine().next_action(_load(FIXTURES / "event_home_hub.png"))

    assert action is not None
    assert action.name == "open_sub_story_list"
    assert not action.starts_battle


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


# 倒计时结束态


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


@pytest.mark.parametrize("text, expected", [
    ("剩余 13天 12小时", {"days": 13, "hours": 12}),
    ("剩余 11天 51分", {"days": 11, "minutes": 51}),
    ("剩余15小时 9分", {"days": 0, "hours": 15, "minutes": 9}),
    ("剩余 15小时", {"days": 0, "hours": 15}),
    ("剩余 9分", {"days": 0, "minutes": 9}),
    ("剩余 2天3小时40分", {"days": 2, "hours": 3, "minutes": 40}),
])
def test_countdown_pattern_reads_every_unit_combination(monkeypatch, text, expected):
    """游戏左下角可显示天/小时/分任意组合（不足一天没有「天」），按原文保留不折算。"""

    def engine(image, **options):
        return [[None, text, 0.9]], 0.0

    monkeypatch.setattr(side_story_module, "_ocr_engine", lambda: engine)

    payload = read_period_countdown(episode_page())
    assert payload is not None
    assert payload["raw"] == text
    assert set(payload) == set(expected) | {"raw"}
    for key, value in expected.items():
        assert payload[key] == value


@pytest.mark.parametrize("text", [
    "距可开启其他支线故事",
    "开启其他支线故事",
    "剩余 3天",
    "剩余 30秒",
])
def test_countdown_pattern_abstains_without_hours_or_minutes(monkeypatch, text):
    """没有小时或分钟读数时不伪造倒计时（天数单独出现不是有效读数）。"""

    def engine(image, **options):
        return [[None, text, 0.9]], 0.0

    monkeypatch.setattr(side_story_module, "_ocr_engine", lambda: engine)

    assert read_period_countdown(episode_page()) is None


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


# 只读外部月光剧场免费F角标，不进入剧场。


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
    blank[348:448, 1520:1660] = blank[448:548, 1520:1660]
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


@pytest.mark.parametrize("backend", ["emulator", "pc"])
@pytest.mark.parametrize("countdown_only", [False, True])
def test_single_normal_card_ignores_green_art_outside_card_text(
    backend, countdown_only,
):
    # Reuse the existing ordinary card at row 1 on the list, with a green
    # background fragment beside the header and unrelated green art on the left.
    frame = list_page().copy()
    frame[225:469, 1385:1885] = frame[495:739, 1385:1885].copy()
    frame[495:739, 1385:1885] = 0
    frame[107:119, 1867:1877] = (0, 230, 0)
    frame[433:453, 1300:1310] = (0, 230, 0)
    from auto_game_unified.core.matcher import matching_backend
    with matching_backend(backend):
        machine = build_side_story_machine(TEMPLATES, countdown_only=countdown_only)
        action = machine.next_action(frame)
    assert action is not None and action.name == "enter_normal_sub_story"
    assert action.point[1] == 445 and 1825 <= action.point[0] <= 1850


@pytest.mark.parametrize("backend", ["emulator", "pc"])
def test_no_normal_card_does_not_click_green_art_outside_card_text(backend):
    frame = list_page().copy()
    # Keep only the activity row; there is no ordinary entry in the second row.
    frame[495:739, 1385:1885] = 0
    frame[107:119, 1867:1877] = (0, 230, 0)
    from auto_game_unified.core.matcher import matching_backend
    with matching_backend(backend):
        machine = build_side_story_machine(TEMPLATES, countdown_only=True)
        assert machine._pick_normal_sub_story(frame) is None


def test_normal_entry_point_ignores_the_small_decoration_on_the_button_edge():
    """入口点击落在文字而非小绿装饰；标定文字面积250、装饰43，目标约(1842,715)。"""

    screen = _load(FIXTURES / "sub_story_list_entry_decoration_20261127.png")
    point = _machine()._pick_normal_sub_story(screen)

    assert point is not None
    x, y = point
    assert y == 715
    assert 1825 <= x <= 1850, f"点击点 {point} 落在「入场」按钮之外"


def test_normal_entry_point_still_picks_the_plain_entry_on_the_old_list():
    """反向：旧列表（没有那颗小装饰）的点击点不许被这次改动带到别处。"""

    point = _machine()._pick_normal_sub_story(
        _load(FIXTURES / "sub_story_list_live_20261112.png")
    )

    assert point is not None
    x, y = point
    assert y == 715
    assert 1825 <= x <= 1850


# 到达详情与倒计时读数分开确认；未知观看故事列表不得沿用旧来源补点。


def minutes_page() -> np.ndarray:
    """模拟器分钟格式夹具：剩余11天51分。"""

    return _load(FIXTURES / "episode_countdown_minutes_live_20261129.png")


def pc_watch_story_page() -> np.ndarray:
    """PC观看故事列表夹具：右下观看，无倒计时。"""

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
    """即使 OCR 无读数，也须确认已到达Episode详情，禁止补点旧入口。"""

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

    def capture_unguarded(self):
        """只读探针返回同一脚本帧，不执行守卫或任何输入。"""
        return self.capture()

    def click(self, point, action=""):
        assert 0 <= point[0] < 1920 and 0 <= point[1] < 1080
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
    """主循环回放：仅点一次入场；详情读数缺失时等待超时并留证。"""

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




# --------------------------------------------------------------------------
# ⑤ 巡检装配（main.inspect_side_story_countdown）：分钟落盘与读不到保留旧读数
# --------------------------------------------------------------------------


def _inspect_with_payload(monkeypatch, tmp_path, payload):
    """替掉探针与 run_mode，只验巡检装配这一段：账本 → 落盘 → 返回。"""

    from types import SimpleNamespace

    from auto_game_unified import main as main_module
    from auto_game_unified.core import countdown

    monkeypatch.setenv("EPIC7_DATA_DIR", str(tmp_path))
    probe = _ReplayRuntime([np.zeros((1080, 1920, 3), dtype=np.uint8)])
    navigator = SimpleNamespace(observe=lambda _screen: SimpleNamespace(name="unknown"))
    monkeypatch.setattr(main_module, "_build_daily_probe", lambda **kw: (probe, navigator))
    # 本用例仅验账本、落盘和返回；替代账号OCR避免初始化无关引擎。
    # 标定峰值内存831MB，替代后243MB；真实账号OCR另有边界测试。
    monkeypatch.setattr(main_module, "read_account", lambda _screen: None)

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


def test_inspect_persists_hours_and_minutes_together(monkeypatch, tmp_path):
    reported, countdown = _inspect_with_payload(
        monkeypatch, tmp_path,
        {"days": 0, "hours": 15, "minutes": 9, "raw": "剩余15小时 9分"},
    )

    assert reported["hours"] == 15
    assert reported["minutes"] == 9
    stored = countdown.load_countdown()
    assert stored["days"] == 0
    assert stored["hours"] == 15
    assert stored["minutes"] == 9
    assert stored["raw"] == "剩余15小时 9分"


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
    from types import SimpleNamespace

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
    observed_pages = []

    def observe(frame):
        np.testing.assert_array_equal(frame, screen)
        observed_pages.append("unknown")
        return SimpleNamespace(name="unknown")

    navigator = SimpleNamespace(observe=observe)
    monkeypatch.setattr(main, "_build_daily_probe", lambda **kwargs: (probe, navigator))
    monkeypatch.setattr(main, "_build_runtime", lambda *args, **kwargs: runtime)
    monkeypatch.setattr(main, "read_account", lambda frame: None)

    def capture_at_entry(_spec, _machine, _navigator, guarded_runtime, _home_return):
        guarded_runtime.capture()
        raise EndOfRecording

    monkeypatch.setattr(main, "_enter_mode", capture_at_entry)

    with pytest.raises(EndOfRecording):
        main.inspect_side_story_countdown(window_backend=backend, stop_file=None)

    assert clicks == []
    assert observed_pages == ["unknown"]


@pytest.mark.parametrize("backend", ["pc", "emulator"])
@pytest.mark.parametrize(("name", "action_name", "point"), [
    ("side_story.png", "open_sub_story_list", (1712, 315)),
    ("event_home_hub.png", "open_sub_story_list", (1712, 315)),
    ("sub_story_list_live_20261112.png", "enter_normal_sub_story", (1842, 715)),
    ("sub_story_list_entry_decoration_20261127.png", "enter_normal_sub_story", (1842, 715)),
    ("pc_watch_story_list_live_20261129.png", None, None),
])
def test_original_countdown_clicks_match_exact_recorded_positions(backend, name, action_name, point):
    from auto_game_unified.core.matcher import matching_backend
    from auto_game_unified.games.epic7.template_paths import resolve_template_dir

    if backend == "emulator" and name == "event_home_hub.png":
        point = (1739, 319)
    with matching_backend(backend):
        machine = build_side_story_machine(resolve_template_dir(TEMPLATES, backend), countdown_only=True)
        current = machine.next_action(_load(FIXTURES / name))
    if action_name is None:
        assert current is None
    else:
        assert current is not None
        assert (current.name, current.point) == (action_name, point)


@_NEEDS_OCR
@pytest.mark.parametrize("archive", [episode_page, minutes_page])
def test_original_countdown_read_and_closeout_require_current_episode(archive, countdown_ocr_model):
    original = archive()
    now = read_period_countdown(original)
    assert now is not None
    assert (now["days"], now.get("hours"), now.get("minutes")) == (
        (13, 12, None) if archive is episode_page else (11, None, 51)
    )
    machine = build_side_story_machine(TEMPLATES, countdown_only=True)
    assert machine.countdown_exit_page(original) is None
    with pytest.raises(SideStoryCountdownRead):
        machine.next_action(original)
    assert machine.countdown_exit_page(original) == "fodder_episode_detail"
    for different in (story_hub_page(), list_page(), pc_watch_story_page()):
        assert machine.countdown_exit_page(different) is None
