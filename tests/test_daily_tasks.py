"""「每日任务」编排层的测试。

这里守的是「编排」而不是「路线」：路线本身各有自己的测试，本模块只负责
**按次序调它们、失败跳过、段间回大厅、最后汇总**。

⚠️ 与路线测试同一条教训（2026-09-25 两次事故都发生在状态机与主循环**之间**）：
判据再好，没接进循环就等于没写。所以这里的重点用例全部走 ``run_daily_tasks``
这个真入口，而不是单独测小函数。
"""

from __future__ import annotations

import functools
from unittest.mock import Mock

import pytest

from auto_game_unified.core.runtime import ManualStop
from auto_game_unified.games.epic7.daily_tasks import (
    DAILY_TASKS,
    DailyOutcome,
    DailyReport,
    ensure_at_lobby,
    normalize_selection,
    run_daily_tasks,
)


# --------------------------------------------------------------------------
# 清单本身
# --------------------------------------------------------------------------


def test_daily_list_keeps_the_agreed_order():
    """``DAILY_TASKS`` 是**默认清单**（命令行不带 ``--daily-tasks`` 时按它跑）。

    界面不读它 —— 界面把用户勾的那几条按勾选先后传下来。次序本身仍有讲究：
    世界首领战与骑士团捐赠都从骑士团进，放一起省一趟导航。
    """
    assert [task.mode for task in DAILY_TASKS] == [
        "world_boss",
        "knights_donation",
        "sanctuary",
        "shop_refresh",
        "labyrinth_stone",
        "arena",
        # 月光剧场每日探查可用观览。
        "moonlight_theater",
        # 成就领取。
        "achievement",
        # 宠物领养与用品。
        "pet_adoption",
    ]
    # 标签统一由 ModeSpec.label 派生。
    assert [task.label for task in DAILY_TASKS] == [
        "世界首领战",
        "骑士团捐赠",
        "圣域收菜",
        "刷书签",
        "迷宫强化石",
        "竞技场",
        "月光剧场",
        "成就领取",
        "宠物领养",
    ]


def test_daily_task_labels_come_from_mode_specs():
    """名字与次数都派生自 ``MODE_SPECS``，本模块不再自己留一份。

    这条防「又抄回去」：如果哪天有人给 ``DailyTask`` 加回 ``label`` / ``cycles``
    字段，这条会立刻发现。
    """
    from auto_game_unified.games.epic7.modes import MODE_SPECS

    for task in DAILY_TASKS:
        spec = MODE_SPECS[task.mode]
        assert task.label == spec.label
        assert task.cycles == spec.default_cycles


def test_every_daily_mode_exists_in_mode_specs():
    """清单里的模式名必须是**真路线**，否则跑起来才发现是接线错误。

    这条同时也是「每日任务不是新路线」的护栏：它只引用已有路线。
    """
    from auto_game_unified.games.epic7.modes import MODE_SPECS

    missing = sorted({task.mode for task in DAILY_TASKS} - set(MODE_SPECS))
    assert missing == [], f"每日任务引用了不存在的路线：{missing}"


def test_daily_cycles_meet_each_route_floor_and_match_known_daily_limits():
    from auto_game_unified.games.epic7.modes import MODE_SPECS

    # 次数下限由 ModeSpec.min_cycles 声明；刷书签0次表示不付费刷新。
    assert all(
        task.cycles >= MODE_SPECS[task.mode].min_cycles for task in DAILY_TASKS
    )
    # 世界首领战每天固定 2 次；骑士团捐赠请求支援一天一次；
    # 刷书签默认 0 次付费刷新（花天空石那一步不做；界面可改）；
    # 迷宫强化石 / 圣域收菜都是跑一遍。
    limits = {task.mode: task.cycles for task in DAILY_TASKS}
    assert limits["world_boss"] == 2
    assert limits["knights_donation"] == 1
    assert limits["shop_refresh"] == 0
    assert limits["labyrinth_stone"] == 1
    assert limits["sanctuary"] == 1
    # 「0 次」这条口子只开给刷书签：别的路线一旦变成 0 就是接错线了。
    assert [
        task.mode for task in DAILY_TASKS if task.cycles == 0
    ] == ["shop_refresh"]


def test_only_shop_refresh_allows_zero_cycles():
    """``min_cycles=0`` 是**唯一**例外 —— 多开一条就是「次数可以是 0」的语义泄漏。"""
    from auto_game_unified.games.epic7.modes import MODE_SPECS

    zero_routes = [
        name for name, spec in MODE_SPECS.items() if spec.min_cycles == 0
    ]
    assert zero_routes == ["shop_refresh"]
    assert MODE_SPECS["shop_refresh"].min_cycles == 0
    assert MODE_SPECS["shop_refresh"].default_cycles == 0
    # 其余路线的下限仍是 1（不许被顺手改成 0）。
    for name, spec in MODE_SPECS.items():
        if name != "shop_refresh":
            assert spec.min_cycles == 1, f"{name} 的次数下限不该被改动"


# --------------------------------------------------------------------------
# 勾选规整
# --------------------------------------------------------------------------


def test_no_selection_means_the_default_list():
    """``None``（命令行没写 ``--daily-tasks``）⇒ 按默认清单全跑。"""
    assert normalize_selection(None) == (
        "world_boss",
        "knights_donation",
        "sanctuary",
        "shop_refresh",
        "labyrinth_stone",
        "arena",
        "moonlight_theater",
        "achievement",
        "pet_adoption",
    )


def test_selection_keeps_the_given_order():
    """执行顺序保持显式选择的顺序，不按默认清单重排。"""
    assert normalize_selection(["arena", "world_boss"]) == ("arena", "world_boss")
    assert normalize_selection(
        ["arena", "labyrinth_stone", "world_boss", "shop_refresh", "knights_donation"]
    ) == (
        "arena",
        "labyrinth_stone",
        "world_boss",
        "shop_refresh",
        "knights_donation",
    )


def test_any_known_route_can_be_selected():
    """显式选择保留已登记路线，拒绝未知或退役路线。"""
    assert normalize_selection(["story", "arena"]) == ("story", "arena")
    with pytest.raises(ValueError, match="未知路线"):
        normalize_selection(["survivor"])


def test_duplicate_selection_keeps_the_first_position():
    """同一个模式名写两遍只算第一次出现的位置（后面那次不再重排）。"""
    assert normalize_selection(["arena", "story", "arena"]) == ("arena", "story")


def test_single_selection_is_kept():
    assert normalize_selection(["knights_donation"]) == ("knights_donation",)


def test_empty_selection_is_rejected():
    with pytest.raises(ValueError, match="至少"):
        normalize_selection([])


def test_unknown_selection_fails_closed():
    with pytest.raises(ValueError, match="nope"):
        normalize_selection(["arena", "nope"])


# --------------------------------------------------------------------------
# 汇总
# --------------------------------------------------------------------------


def test_summary_line_reports_each_task_and_abort_reason():
    report = DailyReport(
        outcomes=[
            DailyOutcome("world_boss", "世界首领战", "completed"),
            DailyOutcome("knights_donation", "骑士团捐赠", "failed"),
            DailyOutcome("arena", "竞技场", "skipped"),
        ],
        aborted_reason="竞技场 之前无法回到首页（RuntimeError: boom）",
    )

    line = report.summary_line()

    assert "世界首领战 ✓" in line
    assert "骑士团捐赠 ✗" in line
    assert "竞技场 —" in line
    assert "已中止" in line


def test_resource_exhausted_without_natural_end_evidence_is_incomplete():
    """资源退出但没有可信证据：不算失败，也不能写成完成。

    2026-12-05 口径：只有已兑现目标或证实自然终点才显示「完成」。缺依据的
    资源退出写「未完成」，限制原因留在明细。
    """

    report = DailyReport(
        outcomes=[DailyOutcome("arena", "竞技场", "resource", "轮次=1")]
    )

    assert report.any_failed is False
    assert report.any_incomplete is True
    assert "—(未完成)" in report.summary_line()
    assert "竞技场 · 未完成" in report.result_lines()[1]


def test_natural_end_resource_exit_is_reported_as_completed():
    """自然终点保留机器成功标记；玩家看到「正常结束」和未出战原因。"""

    report = DailyReport(
        outcomes=[
            DailyOutcome(
                "world_boss", "世界首领战", "resource",
                cycles=0, target_cycles=2, natural_end=True,
                resource_reason="今日次数已用完",
                note="今日次数已用完，本轮未出战",
            )
        ]
    )

    assert report.any_failed is False
    assert report.any_incomplete is False
    assert "世界首领战 ✓" in report.summary_line()
    assert "世界首领战 · 正常结束 · 今日次数已用完，本次未出战" in report.result_lines()[1]


def test_reaching_planned_cycles_counts_as_completed_even_if_flagged_resource():
    """轮次达到计划就是已兑现目标：即使路线标了资源退出也按完成显示。"""

    report = DailyReport(
        outcomes=[
            DailyOutcome(
                "world_boss", "世界首领战", "resource",
                cycles=2, target_cycles=2,
                note="完成首领战 2 场",
            )
        ]
    )

    assert "世界首领战 · 完成 · 2 场" in report.result_lines()[1]
    assert "世界首领战 ✓" in report.summary_line()
    assert "完成 1 项" in report.result_lines()[0]


def test_a_failed_task_carries_its_reason_into_the_summary():
    """失败的条目必须带一句原因 —— 只打一个 ✗ 等于把真因藏起来。

    2026-10-24 月光剧场连挂三次，日志里只有 ``月光剧场 ✗``，一份原因都没有，
    只能去翻子进程的原始输出猜。``detail`` 早就记下来了，没打而已。
    """
    report = DailyReport(
        outcomes=[
            DailyOutcome(
                "moonlight_theater",
                "月光剧场",
                "failed",
                "RuntimeError: 应恰好找到一个支持的雷电模拟器窗口，实际找到 0 个",
            )
        ]
    )

    line = report.summary_line()
    assert "月光剧场 ✗" in line
    assert "雷电模拟器窗口" in line, "失败原因必须进汇总行"


def test_the_summary_drops_the_long_diagnostics_path():
    """诊断路径对「为什么失败」没有信息量，还会把日志/手机通知撑爆。"""
    report = DailyReport(
        outcomes=[
            DailyOutcome(
                "moonlight_theater",
                "月光剧场",
                "failed",
                "RuntimeError: 返回首页失败：连按 2 次 ESC 页面都没有变化（停在页面=unknown）"
                "；已保存诊断 D:\\AI\\codex\\auto_game\\auto_game_unified\\runtime_diagnostics"
                "\\epic7_moonlight_theater\\20261024_155157_650123_return_home_v2_esc_no_effect.png",
            )
        ]
    )

    line = report.summary_line()
    assert "连按 2 次 ESC" in line
    assert "runtime_diagnostics" not in line
    assert ".png" not in line


def test_network_popup_history_does_not_override_failure_conclusion():
    detail = (
        "RuntimeError: 导航转场 竞技场模式选择 → arena_ready 失败"
        "；本次处理网络异常提示 5 次"
        "；已保存诊断 D:/runtime_diagnostics/epic7_arena/x.png"
    )
    report = DailyReport(
        outcomes=[DailyOutcome("arena", "竞技场", "failed", detail)]
    )
    for line in (report.result_lines()[1], report.summary_line()):
        assert "导航转场" in line
        assert "网络连接中断" not in line
        assert "需恢复网络" not in line
        assert "已保存诊断" not in line and ".png" not in line
    assert "本次处理网络异常提示 5 次" in report.summary_line()


def test_short_failure_keeps_the_plain_reason_without_network():
    """没有断网事实时，沿用原来的表象文案，不臆造网络结论。"""
    detail = (
        "RuntimeError: 动作 prepare_battle 点击4次后画面未推进"
        "；已保存诊断 D:\\runtime_diagnostics\\epic7_story\\x.png"
    )
    line = DailyReport(
        outcomes=[DailyOutcome("story", "主线", "failed", detail)]
    ).result_lines()[1]
    assert "点击4次后画面未推进" in line
    assert "断网" not in line


# --------------------------------------------------------------------------
# 结算明细：展示已记录轮次、耗时及失败原因，不推断额外业务结果。
# --------------------------------------------------------------------------


def _mixed_report() -> DailyReport:
    return DailyReport(
        outcomes=[
            DailyOutcome(
                "arena", "竞技场", "completed",
                cycles=10, target_cycles=10, elapsed_seconds=130,
                outcome_summary="胜 7 / 负 3",
            ),
            DailyOutcome(
                "shop_refresh", "刷书签", "resource",
                cycles=1, target_cycles=1, elapsed_seconds=42,
            ),
            DailyOutcome(
                "sanctuary", "圣域收菜", "failed",
                "RuntimeError: 认不出页面", elapsed_seconds=63,
            ),
            DailyOutcome("achievement", "成就领取", "not_supported"),
            DailyOutcome("tower", "月塔", "skipped", "上一段之后回不到首页"),
        ],
        elapsed_seconds=372,
    )


def test_result_lines_put_the_totals_first():
    lines = _mixed_report().result_lines()
    assert "任务 5 项" in lines[0]
    assert "完成 2 项" in lines[0], "竞技场与刷书签（1/1 达到计划）都算完成"
    assert "无剩余内容" not in lines[0], "不再单列「无剩余内容」统计"
    assert "失败 1 项" in lines[0]
    assert "未执行 2 项" in lines[0]
    assert "6分12秒" in lines[0]


def test_result_lines_show_what_each_route_actually_did():
    text = "\n".join(_mixed_report().result_lines())
    assert "竞技场 · 完成 · 10 轮 · 7 胜 3 负 · 2分10秒" in text
    assert "刷书签 · 完成 · 1 轮 · 42秒" in text
    assert "圣域收菜 · 失败 · 1分03秒 · 认不出页面" in text
    assert "成就领取 · 未执行 · 当前运行环境不提供此路线" in text
    assert "月塔 · 未执行 · 上一段之后回不到首页" in text


def test_result_lines_do_not_count_non_success_as_done():
    report = _mixed_report()
    assert report.any_failed is True
    assert "完成 2 项" in report.result_lines()[0]
    assert "失败 1 项" in report.result_lines()[0]
    assert "未执行 2 项" in report.result_lines()[0]


def test_notify_daily_forwards_the_desktop_result(monkeypatch, capsys):
    from auto_game_unified import main as main_module
    from auto_game_unified.desktop.run_progress import extract_run_result

    sent: list[tuple[str, str]] = []
    monkeypatch.setattr(
        main_module, "send_qqbot_c2c",
        lambda title, body: sent.append((title, body)),
    )

    report = _mixed_report()
    report.countdown_note = "支线剧情剩余 2 天"
    main_module._notify_daily(live=True, report=report, elapsed_seconds=372)
    main_module._print_run_report(report)
    _, desktop_lines = extract_run_result(capsys.readouterr().out.splitlines())

    assert len(sent) == 1
    title, body = sent[0]
    assert "有失败" in title
    blocks = body.split("\n\n")
    assert blocks[0] == desktop_lines[0]
    assert blocks[-1] == desktop_lines[-1]
    assert [
        block.removeprefix("• ").replace("\n", " · ", 1) for block in blocks[1:-1]
    ] == list(desktop_lines[1:-1])
    assert "2分10秒" in body and "1分03秒" in body and "6分12秒" in body
    assert "认不出页面" in body and "支线剧情剩余 2 天" in body


def test_notify_daily_does_not_call_a_resource_limited_run_completed(monkeypatch):
    """已证明资源限制还没做完的一轮，通知标题不能写「每日任务已完成」。"""

    from auto_game_unified import main as main_module

    sent: list[tuple[str, str]] = []
    monkeypatch.setattr(
        main_module, "send_qqbot_c2c",
        lambda title, body: sent.append((title, body)),
    )
    report = DailyReport(
        outcomes=[
            DailyOutcome(
                "arena", "竞技场", "resource",
                cycles=1, target_cycles=3, resource_reason="挑战券不足",
            )
        ],
        elapsed_seconds=42,
    )

    main_module._notify_daily(live=True, report=report, elapsed_seconds=42)

    title, body = sent[0]
    assert title == "第七史诗：每日任务有未完成"
    assert "未完成" in body
    assert "挑战券不足" in body


def test_notify_daily_labels_a_natural_no_battle_end(monkeypatch):
    """今日次数用完时自然结束；不写打完，也不是未完成告警。"""

    from auto_game_unified import main as main_module

    sent: list[tuple[str, str]] = []
    monkeypatch.setattr(
        main_module, "send_qqbot_c2c",
        lambda title, body: sent.append((title, body)),
    )
    report = DailyReport(
        outcomes=[
            DailyOutcome(
                "world_boss", "世界首领战", "resource",
                cycles=0, target_cycles=2, natural_end=True,
                note="今日次数已用完，本轮未出战",
            )
        ],
        elapsed_seconds=42,
    )

    main_module._notify_daily(live=True, report=report, elapsed_seconds=42)

    title, _body = sent[0]
    assert title == "第七史诗：每日任务正常结束"


def test_result_lines_show_what_the_shop_bought():
    """刷书签的全部意义就是买到书签，只报「完成 1 轮」等于没说。"""
    report = DailyReport(
        outcomes=[
            DailyOutcome(
                "shop_refresh", "刷书签", "completed",
                cycles=1, target_cycles=1, elapsed_seconds=42,
                note="买到 5 张书签（誓约 3 / 神秘 2）",
            )
        ],
        elapsed_seconds=42,
    )

    line = report.result_lines()[1]
    assert "买到 5 张书签（誓约 3 / 神秘 2）" in line
    assert "42秒" in line


def test_result_lines_also_show_what_the_shop_bought():
    """通知是精简版，但「买到了什么」是这条路线的结果，不能省掉。"""
    report = DailyReport(
        outcomes=[
            DailyOutcome(
                "shop_refresh", "刷书签", "completed",
                note="买到 5 张书签（誓约 3 / 神秘 2）",
            )
        ]
    )

    assert "买到 5 张书签" in "\n".join(report.result_lines())


def test_run_daily_tasks_carries_the_route_note_through():
    class FakeResult:
        completed_cycles = 1
        resource_exhausted = False
        outcome_summary = None
        note = "买到 5 张书签（誓约 3 / 神秘 2）"

    report = run_daily_tasks(
        selected=("shop_refresh",),
        dry_run=True,
        run_mode=lambda **kwargs: FakeResult(),
    )

    assert report.outcomes[0].note == "买到 5 张书签（誓约 3 / 神秘 2）"


def test_run_daily_tasks_carries_natural_end_and_limit_reason_through():
    """Runner 的可信字段（自然终点 / 限制原因）要原样进汇总，不能靠日志中文猜。"""

    class NaturalEnd:
        completed_cycles = 0
        resource_exhausted = True
        natural_end = True
        resource_reason = "今日次数已用完"
        outcome_summary = None
        note = "今日次数已用完，本轮未出战"

    report = run_daily_tasks(
        selected=("world_boss",),
        dry_run=True,
        run_mode=lambda **kwargs: NaturalEnd(),
    )
    outcome = report.outcomes[0]
    assert outcome.natural_end is True
    assert outcome.resource_reason == "今日次数已用完"
    assert outcome.display_word() == "完成"
    assert report.any_incomplete is False

    class ResourceLimit:
        completed_cycles = 1
        resource_exhausted = True
        natural_end = False
        resource_reason = "挑战券不足"
        outcome_summary = None
        note = None

    report = run_daily_tasks(
        selected=("arena",),
        dry_run=True,
        run_mode=lambda **kwargs: ResourceLimit(),
    )
    outcome = report.outcomes[0]
    assert outcome.display_word() == "未完成"
    assert report.any_incomplete is True
    assert "挑战券不足" in report.result_lines()[1]


@pytest.mark.parametrize(("exhausted", "status"), [(False, "completed"), (True, "resource")])
def test_last_route_keeps_business_result_and_exposes_closeout_warning(exhausted, status):
    from auto_game_unified.main import RunResult

    report = run_daily_tasks(
        selected=("arena",),
        dry_run=False,
        run_mode=lambda **kwargs: RunResult(
            1, resource_exhausted=exhausted, closeout_warning="RuntimeError: 回大厅超时"
        ),
    )

    assert report.outcomes[0].status == status
    assert report.outcomes[0].cycles == 1
    assert report.any_failed is False
    assert "收尾待确认" in report.summary_line()
    assert "收尾待确认 1 项" in report.result_lines()[0]
    assert "收尾待确认（回大厅超时）" in report.result_lines()[1]
    assert "收尾待确认（回大厅超时）" in report.result_lines()[1]


def test_manual_stop_during_closeout_preserves_result_and_stops_daily_batch():
    from auto_game_unified.main import RunResult

    called = []

    def run_mode(**kwargs):
        called.append(kwargs["spec"].name)
        return RunResult(1, closeout_warning="用户手动停止", stopped_during_closeout=True)

    report = run_daily_tasks(
        selected=("arena", "sanctuary"), dry_run=False, run_mode=run_mode,
        inspect=lambda: pytest.fail("用户手动停止后不得巡检"),
    )

    assert called == ["arena"]
    assert report.stopped_by_user is True
    assert report.outcomes[0].status == "completed"
    assert "收尾待确认（用户手动停止）" in report.result_lines()[1]


def test_purchase_receipt_unclear_only_stops_its_own_route():
    """购买回执未明：这一条记待确认，其余任务照常跑完。

    口径：单条路线的证据不足只结束它自己 —— 对账现场已由 Runner 留证，
    整轮中止只留给用户手动停止与段间回不到大厅。
    """
    from auto_game_unified.core.runtime import PurchaseReceiptUnclear
    from auto_game_unified.main import RunResult

    called = []

    def run_mode(**kwargs):
        called.append(kwargs["spec"].name)
        if kwargs["spec"].name == "arena":
            raise PurchaseReceiptUnclear("购买已提交一次，回执未明")
        return RunResult(completed_cycles=1)

    report = run_daily_tasks(
        selected=("arena", "sanctuary"), dry_run=False, run_mode=run_mode,
        inspect=lambda: None,
    )

    assert called == ["arena", "sanctuary"], f"其余任务必须照常跑：{called}"
    assert report.outcomes[0].status == "awaiting_confirmation"
    assert "PurchaseReceiptUnclear" in report.outcomes[0].detail
    assert report.outcomes[1].status == "completed"
    assert report.aborted_reason is None
    assert "待确认" in report.result_lines()[1]



def test_unconfirmed_shop_scan_only_stops_its_own_route():
    from auto_game_unified.core.runtime import ShopScanUnconfirmed
    from auto_game_unified.main import RunResult

    attempted = []

    def run_mode(**kwargs):
        attempted.append(kwargs["spec"].name)
        if kwargs["spec"].name == "labyrinth_stone":
            raise ShopScanUnconfirmed("商店扫描未确认，保留商店现场")
        return RunResult(completed_cycles=1)

    report = run_daily_tasks(
        selected=("labyrinth_stone", "sanctuary"),
        dry_run=False,
        run_mode=run_mode,
        inspect=lambda: None,
    )
    assert attempted == ["labyrinth_stone", "sanctuary"]
    assert report.outcomes[0].status == "failed"
    assert "商店扫描未确认" in report.result_lines()[1]
    assert report.outcomes[1].status == "completed"
    assert report.aborted_reason is None


def test_single_purchase_unclear_keeps_exit_code_and_prints_result(monkeypatch, capsys):
    from auto_game_unified import main
    from auto_game_unified.core.runtime import PurchaseReceiptUnclear
    from auto_game_unified.desktop.run_progress import RunProgress, extract_run_result, parse_result_details

    def run_mode(**_kwargs):
        raise PurchaseReceiptUnclear("友情点数已提交一次，未见额度扣减")

    monkeypatch.setattr(main, "run_mode", run_mode)
    code = main.main(["--mode", "labyrinth_stone"])
    assert code == 1
    output = capsys.readouterr().out.splitlines()
    progress = RunProgress((("labyrinth_stone", main.MODE_LABELS["labyrinth_stone"]),))
    for line in output:
        progress.note_line(line)
    _summary, details = extract_run_result(output)
    rows, _headline, _extra = parse_result_details(details)

    assert progress.outcome(code) == "awaiting_confirmation"
    assert rows[0].status == "待确认"
    assert rows[0].reason == "友情点数已提交一次，未见额度扣减"


def test_shared_notice_with_unconfirmed_close_only_stops_its_own_route():
    from auto_game_unified.games.epic7.global_popups import SharedNoticeCloseUnconfirmed
    from auto_game_unified.main import RunResult

    attempted = []

    def run_mode(**kwargs):
        attempted.append(kwargs["spec"].name)
        if kwargs["spec"].name == "world_boss":
            raise SharedNoticeCloseUnconfirmed("变更日期的关闭标签无法确认")
        return RunResult(completed_cycles=1)

    report = run_daily_tasks(
        selected=("world_boss", "sanctuary"),
        dry_run=False,
        run_mode=run_mode,
        inspect=lambda: None,
    )

    assert attempted == ["world_boss", "sanctuary"]
    assert [outcome.status for outcome in report.outcomes] == ["failed", "completed"]
    assert report.aborted_reason is None
    assert "关闭标签无法确认" in report.result_lines()[1]


def test_shared_notice_during_closeout_preserves_completed_work_and_keeps_going():
    from auto_game_unified.main import RunResult

    def run_mode(**kwargs):
        if kwargs["spec"].name == "world_boss":
            return RunResult(
                completed_cycles=1, closeout_warning="关闭标签无法确认", closeout_aborted=True,
            )
        return RunResult(completed_cycles=1)

    report = run_daily_tasks(
        selected=("world_boss", "sanctuary"),
        dry_run=False,
        run_mode=run_mode,
        inspect=lambda: None,
    )

    assert [outcome.mode for outcome in report.outcomes] == ["world_boss", "sanctuary"]
    assert report.outcomes[0].cycles == 1
    assert report.outcomes[0].closeout_warning == "关闭标签无法确认"
    assert report.outcomes[1].status == "completed"
    assert report.aborted_reason is None


def test_run_daily_tasks_fills_cycles_time_and_outcome():
    class FakeResult:
        completed_cycles = 3
        resource_exhausted = False
        outcome_summary = "胜 2 / 负 1"

    report = run_daily_tasks(
        selected=("arena",),
        cycles_override={"arena": 3},
        dry_run=True,
        run_mode=lambda **kwargs: FakeResult(),
    )

    outcome = report.outcomes[0]
    assert outcome.status == "completed"
    assert outcome.cycles == 3
    assert outcome.target_cycles == 3
    assert outcome.outcome_summary == "胜 2 / 负 1"
    assert outcome.elapsed_seconds is not None


def test_failed_route_also_records_how_long_it_was_stuck():
    def boom(**kwargs):
        raise RuntimeError("认不出页面")

    report = run_daily_tasks(
        selected=("arena",), dry_run=True, run_mode=boom
    )

    outcome = report.outcomes[0]
    assert outcome.status == "failed"
    assert outcome.elapsed_seconds is not None


def test_run_daily_prints_result_lines(monkeypatch, capsys):
    from auto_game_unified import main as main_module

    monkeypatch.setattr(
        main_module, "run_daily_tasks", lambda **kwargs: _mixed_report()
    )
    monkeypatch.setattr(main_module, "_notify_daily", lambda **kwargs: None)

    code = main_module._run_daily(main_module.parse_args(["--daily"]))
    out = capsys.readouterr().out

    assert "每日任务汇总：" in out, "进度条还靠这一行收尾，不能删"
    assert "每日任务结果：任务 5 项" in out
    assert "每日任务结果：竞技场 · 完成" in out
    assert code == 1


# --------------------------------------------------------------------------
# 路线结算说明：用替身 Runner 验证现有字段的展示，不执行游戏动作。
# --------------------------------------------------------------------------


NOTE_RUNNERS = {
    "achievement": "AchievementRunner",
    "labyrinth_stone": "LabyrinthStoneRunner",
    "moonlight_theater": "MoonlightRunner",
    "world_boss": "WorldBossRunner",
    "knights_donation": "KnightsDonationRunner",
    "sanctuary": "SanctuaryRunner",
}


def _note_runner(module_name: str, *, dry_run: bool = False, **machine):
    import importlib
    from types import SimpleNamespace

    module = importlib.import_module(
        f"auto_game_unified.games.epic7.{module_name}"
    )
    runner = object.__new__(getattr(module, NOTE_RUNNERS[module_name]))
    runner.runtime = SimpleNamespace(dry_run=dry_run)
    runner.machine = SimpleNamespace(**machine)
    if module_name == "sanctuary":
        runner._claimed_sources = []
    return runner


@pytest.mark.parametrize("route", tuple(NOTE_RUNNERS))
def test_every_daily_route_exposes_a_note_hook(route):
    import importlib

    module = importlib.import_module(
        f"auto_game_unified.games.epic7.{route}"
    )
    assert callable(getattr(getattr(module, NOTE_RUNNERS[route]), "route_note", None))


@pytest.mark.parametrize("route", tuple(NOTE_RUNNERS))
def test_note_is_empty_on_a_dry_run(route):
    """干跑没碰游戏，不该冒出「领了 N 次 / 打了 N 场」这种假消息。"""
    assert _note_runner(route, dry_run=True, completed_cycles=0).route_note() == ""


def test_achievement_note_reports_claims_and_effects():
    runner = _note_runner("achievement", _claims=5, _effects=1)
    assert runner.route_note() == "成就领取决策 5 次；持续效果升级决策 1 次"


def test_achievement_note_when_nothing_new():
    runner = _note_runner("achievement", _claims=0, _effects=0)
    assert runner.route_note() == "本轮未记录成就领取或持续效果升级决策"


def test_labyrinth_note_reports_what_was_bought():
    runner = _note_runner(
        "labyrinth_stone", bought=3,
        purchase_rows=[1, 3, 5],
    )
    # 汇总仅展示商品，不携带过程账单行号。
    note = runner.route_note()
    assert note == "购入目标商品 3 件（强化石 / 友情点数 / 书签）"
    assert "行" not in note


def test_labyrinth_failure_is_not_a_confirmed_empty_shop():
    runner = _note_runner(
        "labyrinth_stone", blocked_reason="未完成迷宫商店巡检", bought=0, purchase_rows=[]
    )
    assert runner.route_note() == ""


def test_moonlight_note_reports_acts():
    assert _note_runner("moonlight_theater", completed_cycles=4).route_note() == "本轮观览处理记账 4 幕"


def test_moonlight_note_when_no_new_act():
    runner = _note_runner("moonlight_theater", completed_cycles=0)
    assert runner.route_note() == "本轮未记入观览处理进度"


def test_world_boss_note_reports_battles_not_cycles():
    """这条路线 completed_cycles 恒为 0，场次得用另记的 battles_done。"""
    runner = _note_runner("world_boss", completed_cycles=0)
    runner.battles_done = 2
    assert runner.route_note() == "完成首领战 2 场"


def test_world_boss_note_carries_the_stop_basis_when_nothing_was_fought():
    """零场战斗必须展示实际收工依据，供人工核对。"""
    runner = _note_runner("world_boss", completed_cycles=0, stop_basis="主页按钮读到 0/2")
    runner.battles_done = 0
    assert runner.route_note() == "主页按钮读到 0/2，本轮未记录首领战结算"


def test_knights_note_reports_the_request():
    runner = _note_runner(
        "knights_donation", completed_cycles=1, request_done=True
    )
    assert runner.route_note() == "请求支援环节已结束（含开局灰态）；支援与每周任务巡检结束"
    runner.machine.request_done = False
    assert runner.route_note() == "支援与每周任务巡检结束"


def test_sanctuary_note_only_after_a_finished_round():
    runner = _note_runner("sanctuary", completed_cycles=0)
    assert runner.route_note() == ""
    runner.machine.completed_cycles = 1
    assert runner.route_note() == "未确认领取结果；巡检结束时未识别到可领取产出"


def test_reported_cycles_prefers_the_runner_hook_over_the_raw_completed_count():
    """世界首领的 ``completed_cycles`` 停在 0，真场次在 ``battles_done``。

    执行器把「用于展示的轮次」交给 ``reported_cycles(completed)`` 一处生成，结果行
    才写得出「2/2 轮」，而不是把 0 原样报出去。
    """
    from auto_game_unified import main as main_module

    class _Hooked:
        def reported_cycles(self, completed: int) -> int:
            return completed + 2

    assert main_module._reported_cycles(_Hooked(), 0) == 2


def test_reported_cycles_defaults_to_the_completed_count_without_a_hook():
    from auto_game_unified import main as main_module

    class _Plain:
        pass

    assert main_module._reported_cycles(_Plain(), 3) == 3


# --------------------------------------------------------------------------
# 执行器：真入口
# --------------------------------------------------------------------------


class FakeRuntime:
    def __init__(self) -> None:
        self.lines: list[str] = []
        self.captures = 0

    def capture(self):
        self.captures += 1
        return object()

    def log(self, message: str) -> None:
        self.lines.append(message)

    def log_line(self, message: str) -> None:  # 兼容别的调用习惯
        self.lines.append(message)


class FakeObservation:
    def __init__(self, name: str) -> None:
        self.name = name


class FakeNavigator:
    def __init__(self, *, lobby: bool = True, return_home_error: Exception | None = None):
        self._lobby = lobby
        self._error = return_home_error
        self.return_calls = 0

    def observe(self, _screen):
        return FakeObservation("lobby" if self._lobby else "battle")

    def return_home(self):
        self.return_calls += 1
        if self._error is not None:
            raise self._error
        self._lobby = True


class FakeResult:
    def __init__(self, *, resource_exhausted: bool = False, completed: int = 1):
        self.resource_exhausted = resource_exhausted
        self.completed_cycles = completed


def test_runs_each_selected_mode_once_in_order():
    calls = []

    def run_mode(**kwargs):
        calls.append(kwargs["spec"].name)
        return FakeResult()

    report = run_daily_tasks(
        selected=None,
        dry_run=True,
        run_mode=run_mode,
    )

    assert calls == [
        "world_boss",
        "knights_donation",
        "sanctuary",
        "shop_refresh",
        "labyrinth_stone",
        "arena",
        "moonlight_theater",
        "achievement",
        "pet_adoption",
    ]
    # 模拟器默认清单的九条路线均应派发。
    assert [o.status for o in report.outcomes] == ["completed"] * 9
    assert report.any_failed is False
    assert report.aborted_reason is None


def test_subset_runs_in_the_given_order():
    """勾选的子集按**给定次序**跑，不再是默认清单的次序。"""
    calls = []

    def run_mode(**kwargs):
        calls.append(kwargs["spec"].name)
        return FakeResult()

    report = run_daily_tasks(
        selected=["arena", "knights_donation"],
        dry_run=True,
        run_mode=run_mode,
    )

    assert calls == ["arena", "knights_donation"]
    assert [o.label for o in report.outcomes] == ["竞技场", "骑士团捐赠"]


def test_cycles_are_passed_from_the_daily_list():
    seen = []

    def run_mode(**kwargs):
        seen.append((kwargs["spec"].name, kwargs["max_cycles"]))
        return FakeResult()

    run_daily_tasks(selected=None, dry_run=True, run_mode=run_mode)

    assert seen == [
        ("world_boss", 2),
        ("knights_donation", 1),
        ("sanctuary", 1),
        ("shop_refresh", 0),
        ("labyrinth_stone", 1),
        # 竞技场默认10次。
        ("arena", 10),
        ("moonlight_theater", 99),
        ("achievement", 1),
        ("pet_adoption", 1),
    ]


def test_cycles_override_replaces_only_the_named_modes():
    """界面上改过的次数要真的传进 ``run_mode``；没改的仍用默认值。

    这张表是**稀疏覆盖**（不是必须齐全的对照表），所以这里只给 arena 一条。
    """
    seen = []

    def run_mode(**kwargs):
        seen.append((kwargs["spec"].name, kwargs["max_cycles"]))
        return FakeResult()

    run_daily_tasks(
        selected=None,
        dry_run=True,
        run_mode=run_mode,
        cycles_override={"arena": 5},
    )

    assert seen == [
        ("world_boss", 2),
        ("knights_donation", 1),
        ("sanctuary", 1),
        ("shop_refresh", 0),
        ("labyrinth_stone", 1),
        ("arena", 5),
        ("moonlight_theater", 99),
        ("achievement", 1),
        ("pet_adoption", 1),
    ]


def test_cycles_override_is_ignored_for_unselected_modes():
    """覆盖表里有没勾的路线 ⇒ 不跑它，也就不该有任何副作用。"""
    seen = []

    def run_mode(**kwargs):
        seen.append(kwargs["spec"].name)
        return FakeResult()

    report = run_daily_tasks(
        selected=["arena"],
        dry_run=True,
        run_mode=run_mode,
        cycles_override={"arena": 2, "world_boss": 9},
    )

    assert seen == ["arena"]
    assert [o.label for o in report.outcomes] == ["竞技场"]


def test_a_failing_task_is_skipped_and_the_rest_still_run():
    """失败策略：跳过继续，最后汇总 —— 一条挂了不能带崩整轮。"""
    calls = []

    def run_mode(**kwargs):
        mode = kwargs["spec"].name
        calls.append(mode)
        if mode == "knights_donation":
            raise RuntimeError("模板缺失")
        return FakeResult()

    report = run_daily_tasks(selected=None, dry_run=True, run_mode=run_mode)

    # 默认清单按声明顺序派发。
    assert calls == [
        "world_boss",
        "knights_donation",
        "sanctuary",
        "shop_refresh",
        "labyrinth_stone",
        "arena",
        "moonlight_theater",
        "achievement",
        "pet_adoption",
    ]
    assert [o.status for o in report.outcomes] == [
        "completed",
        "failed",
        "completed",
        "completed",
        "completed",
        "completed",
        "completed",
        "completed",
        "completed",
    ]
    assert report.any_failed is True
    assert "模板缺失" in report.outcomes[1].detail


def test_resource_exhaustion_is_recorded_but_not_a_failure():
    def run_mode(**kwargs):
        if kwargs["spec"].name == "world_boss":
            return FakeResult(resource_exhausted=True)
        return FakeResult()

    report = run_daily_tasks(selected=None, dry_run=True, run_mode=run_mode)

    assert report.outcomes[0].status == "resource"
    assert report.any_failed is False


def test_manual_stop_ends_the_round_and_keeps_earlier_results():
    calls = []

    def run_mode(**kwargs):
        mode = kwargs["spec"].name
        calls.append(mode)
        if mode == "knights_donation":
            raise ManualStop("用户按了 P")
        return FakeResult()

    report = run_daily_tasks(selected=None, dry_run=True, run_mode=run_mode)

    # 第三条没跑（用户要求停），前两条的结论保留。
    assert calls == ["world_boss", "knights_donation"]
    assert report.stopped_by_user is True
    assert report.outcomes[0].status == "completed"
    assert report.outcomes[1].status == "stopped"
    assert not report.any_failed
    assert "已停止 1 项" in report.result_lines()[0]
    assert any(line.startswith("骑士团捐赠 · 已停止") and line.endswith("用户手动停止") for line in report.result_lines())


# --------------------------------------------------------------------------
# 段间「确保在首页」
# --------------------------------------------------------------------------


def test_manual_stop_between_routes_keeps_next_route_pending():
    class StoppedRuntime(FakeRuntime):
        def capture(self):
            raise ManualStop("用户按了 P")

    run_mode = Mock(return_value=FakeResult())
    inspect = Mock()
    report = run_daily_tasks(
        selected=["arena", "knights_donation"],
        dry_run=False,
        run_mode=run_mode,
        build_probe=lambda: (StoppedRuntime(), FakeNavigator()),
        inspect=inspect,
    )

    assert report.stopped_by_user
    assert report.aborted_reason is None
    assert [(outcome.mode, outcome.status) for outcome in report.outcomes] == [("arena", "completed")]
    assert run_mode.call_count == 1
    inspect.assert_not_called()


def test_dry_run_never_builds_a_probe():
    """干跑不碰游戏，也就不该去连窗口 —— 建 probe 会让干跑假报「回不了家」。"""
    built = []

    def build_probe():
        built.append(True)
        return FakeRuntime(), FakeNavigator()

    def run_mode(**kwargs):
        return FakeResult()

    run_daily_tasks(
        selected=None,
        dry_run=True,
        run_mode=run_mode,
        build_probe=build_probe,
    )

    assert built == []


def test_live_run_checks_lobby_between_tasks_and_skips_when_already_there():
    """段间已在首页 ⇒ 不用 return_home（省一趟，且零点击）。"""
    runtime = FakeRuntime()
    navigator = FakeNavigator(lobby=True)
    order = []

    def run_mode(**kwargs):
        order.append(("run", kwargs["spec"].name))
        # 每跑完一条就「离开大厅」，逼下一条做检查
        navigator._lobby = False
        return FakeResult()

    def build_probe():
        order.append(("probe",))
        return runtime, navigator

    report = run_daily_tasks(
        selected=["world_boss", "knights_donation"],
        dry_run=False,
        run_mode=run_mode,
        build_probe=build_probe,
    )

    # probe 只建一次（复用），且第一条之前**不**检查。
    assert [item[0] for item in order].count("probe") == 1
    assert order[0] == ("run", "world_boss")
    assert navigator.return_calls == 1  # 只在第二条之前拉了一次
    assert [o.status for o in report.outcomes] == ["completed", "completed"]


def test_live_run_aborts_the_rest_when_it_cannot_get_back_home():
    """回不了首页 ⇒ 放弃剩余任务并写清原因，而不是让下一条去撞同一堵墙。"""
    runtime = FakeRuntime()
    navigator = FakeNavigator(
        lobby=False, return_home_error=RuntimeError("点了 8 次返回还在战斗页")
    )
    calls = []

    def run_mode(**kwargs):
        calls.append(kwargs["spec"].name)
        return FakeResult()

    report = run_daily_tasks(
        selected=None,
        dry_run=False,
        run_mode=run_mode,
        build_probe=lambda: (runtime, navigator),
    )

    assert calls == ["world_boss"]  # 第二条起全部放弃
    assert report.aborted_reason is not None
    assert "骑士团捐赠" in report.aborted_reason
    assert [outcome.status for outcome in report.outcomes] == ["completed", *["skipped"] * 8]
    assert report.any_failed is True


def test_ensure_at_lobby_never_raises():
    """契约：绝不外抛 —— 失败用返回值表达（与路线收尾的约定一致）。"""

    class ExplodingRuntime(FakeRuntime):
        def capture(self):
            raise OSError("窗口没了")

    reason = ensure_at_lobby(
        navigator=FakeNavigator(),
        runtime=ExplodingRuntime(),
        mode_label="竞技场",
    )

    assert reason is not None
    assert "OSError" in reason


def test_ensure_at_lobby_skips_return_home_when_already_in_lobby():
    navigator = FakeNavigator(lobby=True)

    assert ensure_at_lobby(
        navigator=navigator, runtime=FakeRuntime(), mode_label="竞技场"
    ) is None
    assert navigator.return_calls == 0


def test_ensure_at_lobby_logs_which_branch_it_took():
    runtime = FakeRuntime()
    ensure_at_lobby(
        navigator=FakeNavigator(lobby=True), runtime=runtime, mode_label="竞技场"
    )

    assert any("已在首页" in line for line in runtime.lines)


# --------------------------------------------------------------------------
# 与真 main.run_mode 的接线
# --------------------------------------------------------------------------


def test_main_daily_selection_parser_defaults_to_the_default_list():
    from auto_game_unified.main import _parse_daily_selection

    assert _parse_daily_selection("") == [task.mode for task in DAILY_TASKS]
    assert _parse_daily_selection("  ") == [task.mode for task in DAILY_TASKS]
    assert _parse_daily_selection("arena, knights_donation") == [
        "arena",
        "knights_donation",
    ]


def test_main_daily_selection_parser_strips_the_cycle_suffix():
    """``arena:3`` 里的次数不归它管，名字要干净地切出来。"""
    from auto_game_unified.main import _parse_daily_selection

    assert _parse_daily_selection("arena:3") == ["arena"]
    assert _parse_daily_selection("arena:3, knights_donation") == [
        "arena",
        "knights_donation",
    ]


def test_main_daily_cycles_parser_takes_only_the_explicit_ones():
    """没写次数的路线不出现在结果里 ⇒ 执行器照用默认次数。"""
    from auto_game_unified.main import _parse_daily_cycles

    assert _parse_daily_cycles("world_boss,arena:3") == {"arena": 3}
    assert _parse_daily_cycles("") == {}


def test_main_daily_cycles_parser_fails_closed_on_bad_numbers():
    """命令行入口写错了就报错 —— 静默退回默认值等于把「我写了 3」吞掉。"""
    from auto_game_unified.main import _parse_daily_cycles

    with pytest.raises(SystemExit, match="整数"):
        _parse_daily_cycles("arena:三")
    # 下限按路线走：一般路线 0 就是坏值……
    with pytest.raises(SystemExit, match="正整数"):
        _parse_daily_cycles("arena:0")
    with pytest.raises(SystemExit, match="正整数"):
        _parse_daily_cycles("knights_donation:0")
    # ……负数更不行。
    with pytest.raises(SystemExit, match="正整数"):
        _parse_daily_cycles("arena:-1")


def test_main_daily_cycles_parser_allows_zero_for_shop_refresh():
    """界面所有启动都走 ``--daily --daily-tasks``（见 ``desktop/worker.py``）。

    刷书签的默认次数就是 0，界面会把 ``shop_refresh:0`` 原样传下来 ⇒ 这条解析
    必须放行，否则默认那一档一按「开始任务」就报「必须是正整数」。
    """
    from auto_game_unified.main import _parse_daily_cycles

    assert _parse_daily_cycles("shop_refresh:0") == {"shop_refresh": 0}
    assert _parse_daily_cycles("world_boss:2,shop_refresh:0") == {
        "world_boss": 2,
        "shop_refresh": 0,
    }
    # 只开给刷书签：别的路线跟着写 0 仍然报错（同一串里也不行）。
    with pytest.raises(SystemExit, match="正整数"):
        _parse_daily_cycles("shop_refresh:0,arena:0")
    # 刷书签自己也不能为负。
    with pytest.raises(SystemExit, match="不能为负数"):
        _parse_daily_cycles("shop_refresh:-1")


def test_main_daily_cycles_parser_checks_custom_maximum():
    from auto_game_unified.main import _parse_daily_cycles

    assert _parse_daily_cycles("arena:9999,shop_refresh:9999,world_boss:2") == {
        "arena": 9999, "shop_refresh": 9999, "world_boss": 2,
    }
    with pytest.raises(SystemExit, match="9999"):
        _parse_daily_cycles("shop_refresh:10000")


def test_main_run_daily_passes_the_edited_cycles(monkeypatch):
    """接线：``_run_daily`` 必须把解析出来的次数覆盖表传下去。"""
    from auto_game_unified.main import _run_daily, parse_args

    captured = {}

    def fake_run_daily_tasks(**kwargs):
        captured.update(kwargs)
        return DailyReport()

    monkeypatch.setattr("auto_game_unified.main.run_daily_tasks", fake_run_daily_tasks)
    monkeypatch.setattr("auto_game_unified.main._notify_daily", lambda **kwargs: None)

    _run_daily(
        parse_args(
            ["--daily", "--daily-tasks", "arena:4,world_boss", "--live", "--confirm", "RUN"]
        )
    )

    assert captured["selected"] == ["arena", "world_boss"]
    assert captured["cycles_override"] == {"arena": 4}


def test_main_run_daily_wires_the_real_run_mode(monkeypatch):
    """``_run_daily`` 必须把**真的** ``run_mode`` 传下去。

    这是「判据没接上」的典型位置：逻辑都对，但接了别的函数就白写了。
    """
    from auto_game_unified.main import _run_daily, parse_args

    captured = {}

    def fake_run_daily_tasks(**kwargs):
        captured.update(kwargs)
        return DailyReport()

    monkeypatch.setattr("auto_game_unified.main.run_daily_tasks", fake_run_daily_tasks)
    monkeypatch.setattr("auto_game_unified.main._notify_daily", lambda **kwargs: None)

    def replay_sleep(_seconds):
        return None

    monkeypatch.setattr("auto_game_unified.main.telemetry_poc.route_session", lambda *_args: None)
    exit_code = _run_daily(
        parse_args(["--daily", "--daily-tasks", "arena", "--live", "--confirm", "RUN"]),
        sleep=replay_sleep,
    )

    from auto_game_unified.main import run_mode as real_run_mode

    wired = captured["run_mode"]
    assert isinstance(wired, functools.partial)
    assert wired.func is real_run_mode
    assert set(wired.keywords) == {"sleep"}
    assert wired.keywords["sleep"] is replay_sleep
    assert captured["dry_run"] is False
    assert captured["selected"] == ["arena"]
    assert exit_code == 0


@pytest.mark.parametrize("backend", ["emulator", "pc"])
def test_batch_uses_shared_segment_probe_and_keeps_countdown_inspection(monkeypatch, backend):
    from unittest.mock import MagicMock

    from auto_game_unified import main as main_module

    runtime = MagicMock()
    monkeypatch.delenv("EPIC7_PC_OVERLAY_OFF", raising=False)
    monkeypatch.setattr(main_module, "_build_runtime", lambda *args, **kwargs: runtime)
    monkeypatch.setattr(main_module, "_notify_daily", lambda **kwargs: None)
    monkeypatch.setattr(main_module, "read_account", lambda _: None)
    # 24 小时闸默认读真实数据目录里的那份读数：开发者机器上「刚好过了 24 小时」
    # 才会放行，跨天一到就变成「本次跳过」而红。这例只验后端接线，把闸拨成放行。
    monkeypatch.setattr(main_module, "recent_reading_note", lambda account="": None)
    inspect_countdown = MagicMock()
    monkeypatch.setattr(main_module, "inspect_side_story_countdown", inspect_countdown)

    def fake_daily(**kwargs):
        _, navigator = kwargs["build_probe"]()
        assert navigator.templates.render_compensation is (backend == "pc")
        runtime.set_capture_guard.assert_not_called()
        runtime.capture_unguarded.assert_called_once_with()
        runtime.capture.assert_not_called()
        kwargs["inspect"]()
        inspect_countdown.assert_called_once_with(
            window_backend=backend, stop_file=None, respect_interval=True
        )
        return DailyReport()

    monkeypatch.setattr(main_module, "run_daily_tasks", fake_daily)
    assert main_module._run_daily(main_module.parse_args([
        "--daily", "--daily-tasks", "world_boss", "--window-backend", backend,
    ])) == 0


def test_daily_run_passes_no_inspect_when_the_reminder_is_off(monkeypatch, capsys):
    """界面「游戏提醒」关掉 ⇒ 整轮连收尾巡检都不排（省掉重新组装窗口的时间）。"""

    from auto_game_unified import main as main_module

    captured: dict[str, object] = {}
    monkeypatch.setattr(
        main_module,
        "run_daily_tasks",
        lambda **kwargs: captured.update(kwargs) or DailyReport(),
    )
    monkeypatch.setattr(main_module, "_notify_daily", lambda **kwargs: None)

    code = main_module._run_daily(main_module.parse_args([
        "--daily", "--daily-tasks", "arena", "--live", "--confirm", "RUN",
        "--countdown-reminder", "off",
    ]))

    assert code == 0
    assert captured["inspect"] is None
    assert "不执行收尾巡检" in capsys.readouterr().out


def test_run_daily_exit_codes(monkeypatch):
    from auto_game_unified import main as main_module

    monkeypatch.setattr(main_module, "_notify_daily", lambda **kwargs: None)

    cases = [
        (DailyReport(), 0),
        (
            DailyReport(
                outcomes=[DailyOutcome("arena", "竞技场", "failed", "boom")],
            ),
            1,
        ),
        (
            DailyReport(
                outcomes=[DailyOutcome("arena", "竞技场", "skipped", "用户手动停止")],
                stopped_by_user=True,
            ),
            130,
        ),
        (
            DailyReport(
                outcomes=[DailyOutcome("arena", "竞技场", "skipped", "回不去")],
                aborted_reason="骑士团捐赠 之前无法回到首页（boom）",
            ),
            1,
        ),
    ]
    for report, expected in cases:
        monkeypatch.setattr(
            main_module, "run_daily_tasks", lambda report=report, **kwargs: report
        )
        code = main_module._run_daily(
            main_module.parse_args(["--daily", "--live", "--confirm", "RUN"])
        )
        assert code == expected, report.summary_line()


def test_daily_requires_live_confirmation(monkeypatch):
    """实跑必须显式 --confirm RUN，与单路线同一道闸。"""
    from auto_game_unified import main as main_module

    monkeypatch.setattr(main_module, "_run_daily", lambda args: 0)

    with pytest.raises(SystemExit):
        main_module.main(["--daily", "--live"])


def test_manual_stop_does_not_send_a_notification(monkeypatch):
    """手动停止不发送通知；验证通知入口的显式停止保护。"""
    from auto_game_unified import main as main_module
    from auto_game_unified.games.epic7.daily_tasks import DailyReport

    sent: list[tuple[str, str]] = []
    monkeypatch.setattr(
        main_module,
        "send_qqbot_c2c",
        lambda title, body: sent.append((title, body)),
    )

    main_module._notify_daily(
        live=True,
        report=DailyReport(stopped_by_user=True),
        elapsed_seconds=12,
    )

    assert sent == [], f"手动停止不该发通知，实际发了：{sent}"


# --------------------------------------------------------------------------
# 收尾巡检不是独立路线，不计入 outcomes；倒计时仅进入 countdown_note。
# --------------------------------------------------------------------------


def _ok_result():
    class FakeResult:
        completed_cycles = 1
        resource_exhausted = False
        outcome_summary = None
        note = None

    return FakeResult()


class _LobbyProbe:
    """「段间检查」的替身：永远答"人在大厅"。

    真 probe 是 ``(runtime, navigator)``：前者要 ``capture()``、后者要 ``observe()``。
    这里同一个对象两件事都能干，省掉一层嵌套。
    """

    class _Observation:
        name = "lobby"

    def capture(self):
        return None

    def observe(self, screen):  # noqa: ARG002 - 契约形参
        return self._Observation()

    def log(self, line: str) -> None:  # noqa: ARG002 - 契约形参
        return None


class _BrokenProbe:
    """取不到图（窗口被关掉之类）⇒ 段间检查必然失败 ⇒ 整轮中止。"""

    def capture(self):
        raise RuntimeError("窗口没了")

    def observe(self, screen):  # pragma: no cover - 走不到
        raise RuntimeError("窗口没了")


def _run_with_inspect(inspect, **overrides):
    options = dict(
        selected=("arena",),
        dry_run=False,
        build_probe=lambda: (_LobbyProbe(), _LobbyProbe()),
        run_mode=lambda **kwargs: _ok_result(),
        inspect=inspect,
    )
    options.update(overrides)
    return run_daily_tasks(**options)


def test_inspect_note_carries_the_moonlight_free_badge_when_it_was_read():
    """绿 F 观测与倒计时在同一条巡检说明中展示。"""

    def inspect():
        return {
            "days": 13,
            "hours": 12,
            "raw": "剩余 13天 12小时",
            "moonlight_free": True,
        }

    report = _run_with_inspect(inspect)

    assert report.countdown_note == (
        "支线刷新倒计时：剩余 13 天 12 小时｜月光剧场免费已更新"
    )
    assert report.result_lines()[-1].endswith("｜月光剧场免费已更新")


def test_inspect_note_omits_the_badge_when_it_was_not_read():
    """没走到那张卡所在的那一页 ⇒ 一个字都不多写（``None`` 不等于"没有"）。"""

    def inspect():
        return {"days": 13, "hours": 12, "raw": "剩余 13天 12小时"}

    report = _run_with_inspect(inspect)

    assert "月光剧场" not in report.countdown_note


def test_inspect_runs_once_after_the_routes_and_records_the_note():
    calls: list[int] = []

    def inspect():
        calls.append(1)
        return {"days": 13, "hours": 12, "raw": "剩余 13天 12小时"}

    report = _run_with_inspect(inspect)

    assert calls == [1], "收尾巡检必须跑且只跑一次"
    assert report.countdown_note == "支线刷新倒计时：剩余 13 天 12 小时"
    # 读数出现在明细里，但**不是一条任务** —— 总账那行仍然只数路线。
    lines = report.result_lines()
    assert lines[-1] == "支线刷新倒计时：剩余 13 天 12 小时"
    assert "任务 1 项" in lines[0]
    assert all("支线刷新" not in line for line in lines[1:-1])


def test_inspect_is_skipped_on_a_dry_run():
    """干跑本来就没碰游戏，巡检要真点真读 —— 硬做只会假报一次失败。"""

    calls: list[int] = []
    report = _run_with_inspect(lambda: calls.append(1), dry_run=True)

    assert calls == []
    assert report.countdown_note is None


def test_inspect_is_skipped_when_the_user_pressed_stop():
    """按了 P 就是「别动了」，这时候再点进游戏是添乱。"""

    calls: list[int] = []

    def stop(**kwargs):
        raise ManualStop()

    report = _run_with_inspect(lambda: calls.append(1), run_mode=stop)

    assert report.stopped_by_user is True
    assert calls == []
    assert report.countdown_note is None


def test_inspect_is_skipped_when_the_run_aborted():
    """回不到首页（整轮中止）⇒ 巡检只会再撞同一堵墙。"""

    calls: list[int] = []

    report = run_daily_tasks(
        selected=("arena", "world_boss"),
        dry_run=False,
        # 第二条之前的段间检查取不到图 ⇒ 中止剩余任务（与真跑撞上「窗口没了」同一条路）。
        build_probe=lambda: (_BrokenProbe(), _BrokenProbe()),
        run_mode=lambda **kwargs: _ok_result(),
        inspect=lambda: calls.append(1),
    )

    assert report.aborted_reason is not None
    assert calls == []
    assert report.countdown_note is None


def test_a_failed_route_does_not_stop_the_inspect():
    """某条路线失败 ≠ 整轮中止：后面照跑，收尾巡检也照做。"""

    def boom_once(**kwargs):
        if not boom_once.called:
            boom_once.called = True
            raise RuntimeError("认不出页面")
        return _ok_result()

    boom_once.called = False

    report = run_daily_tasks(
        selected=("arena", "world_boss"),
        dry_run=False,
        build_probe=lambda: (_LobbyProbe(), _LobbyProbe()),
        run_mode=boom_once,
        inspect=lambda: {"days": 1, "hours": 2},
    )

    assert report.any_failed is True
    assert report.aborted_reason is None
    assert report.countdown_note == "支线刷新倒计时：剩余 1 天 2 小时"


def test_inspect_failure_never_turns_the_run_into_a_failure():
    """读不到就是「这次没读到」，不是「今天没做完」。"""

    def boom():
        raise RuntimeError("等待动作[enter_normal_sub_story]目标画面超时")

    report = _run_with_inspect(boom)

    assert report.any_failed is False, "巡检失败把整轮判成失败 → 通知里会误报"
    assert report.countdown_note is not None
    assert report.countdown_note.startswith("支线刷新倒计时：未读取")
    assert "等待动作" in report.countdown_note


def test_inspect_reporting_nothing_is_a_miss_not_a_zero():
    """OCR 没认出那一行字 ⇒ 说"没读到"，绝不写成「剩余 0 天 0 小时」。"""

    report = _run_with_inspect(lambda: None)

    assert report.countdown_note == "支线刷新倒计时：未读取（页面未显示倒计时信息）"


def test_inspect_note_carries_minutes_without_dropping_them():
    """分钟字段及原始读数须保留；天数与分钟可以同时存在。"""

    report = _run_with_inspect(
        lambda: {"days": 11, "minutes": 51, "raw": "剩余 11天 51分"}
    )

    assert report.countdown_note == "支线刷新倒计时：剩余 11 天 51 分"
    assert report.result_lines()[-1] == "支线刷新倒计时：剩余 11 天 51 分"


def test_inspect_note_keeps_the_badge_next_to_minutes():
    report = _run_with_inspect(
        lambda: {
            "days": 11,
            "minutes": 51,
            "raw": "剩余 11天 51分",
            "moonlight_free": True,
        }
    )

    assert report.countdown_note == (
        "支线刷新倒计时：剩余 11 天 51 分｜月光剧场免费已更新"
    )


def test_inspect_note_reports_a_skipped_reading_without_prefixing_it_twice():
    """24 小时内已读过 ⇒ 巡检替身只回一句「本次跳过」，汇总行原样带出。"""

    report = _run_with_inspect(
        lambda: {
            "account": "康康626",
            "rank": "S.Rank.20",
            "skipped": "剩余 13 天 12 小时（11-30 08:00 已读取，本次跳过）",
        }
    )

    assert report.countdown_note == (
        "支线刷新倒计时：剩余 13 天 12 小时（11-30 08:00 已读取，本次跳过）"
    )
    assert report.account == "康康626"
    assert report.account_rank == "S.Rank.20"
    assert report.any_failed is False


def test_inspect_countdown_ended_is_reported_as_ended_not_as_a_miss():
    """结束态（左下角「开启其他支线故事」）⇒ 如实写「本期已到期，可开启新支线」。

    不能落在「未读取」：那会让用户以为工具坏了；更不能写成「剩余 0 天 0 小时」：
    结束态根本没有数字，写 0 是假读数。
    """

    report = _run_with_inspect(
        lambda: {"ended": True, "raw": "开启其他支线故事", "account": "康康626"}
    )

    assert report.any_failed is False
    assert report.countdown_note == "支线刷新倒计时：本期已到期、可开启新支线"
    assert report.account == "康康626"


def test_inspect_pressing_stop_is_recorded_as_a_manual_stop():
    """巡检途中按 P 也算整轮手动停止（游戏已经被他撂在那儿了）。"""

    def stop():
        raise ManualStop()

    report = _run_with_inspect(stop)

    assert report.stopped_by_user is True
    assert report.countdown_note == "支线刷新倒计时：未读取（用户手动停止）"
    assert report.any_failed is False


# --------------------------------------------------------------------------
# 巡检的**接线**：`main.inspect_side_story_countdown`
#
# 它把「每日任务收尾」和「支线只读巡检」接起来：用改过的 ModeSpec 复用
# `run_mode`（导航链 / 弹窗守卫 / 收尾回首页全都不用另写一份），跑完把读数落盘。
# 这里不碰游戏窗口 —— `run_mode` 被替身顶掉，只验「拿到的 spec 对不对」。
# --------------------------------------------------------------------------


def _stub_countdown_entry_lock(monkeypatch, main_module):
    """隔离入口锁检查及真实窗口，提供带 capture 接口的探针替身。"""

    from types import SimpleNamespace

    import numpy as np

    from auto_game_unified.core.runtime import Runtime

    image = np.zeros((1080, 1920, 3), dtype=np.uint8)
    probe = Runtime(lambda: image, lambda _point: pytest.fail("只读巡检探针不得发输入"))
    navigator = SimpleNamespace(observe=lambda _frame: SimpleNamespace(name="unknown"))
    monkeypatch.setattr(main_module, "_build_daily_probe", lambda **_kw: (probe, navigator))
    monkeypatch.setattr(main_module, "_side_story_entry_locked", lambda *_a, **_kw: False)



@pytest.mark.parametrize("backend", ["emulator", "pc"])
def test_countdown_first_account_read_does_not_execute_guard(monkeypatch, backend):
    from auto_game_unified import main as main_module
    from auto_game_unified.core.runtime import Runtime
    from types import SimpleNamespace
    import numpy as np

    image = np.zeros((1080, 1920, 3), dtype=np.uint8)
    probe = Runtime(lambda: image, lambda _point: pytest.fail("只读入口不允许输入"))
    probe.set_capture_guard(lambda *_args: pytest.fail("读取账号不允许处置弹窗"))
    navigator = SimpleNamespace(observe=lambda _frame: SimpleNamespace(name="lobby"))
    monkeypatch.setattr(main_module, "_build_daily_probe", lambda **_kwargs: (probe, navigator))
    monkeypatch.setattr(main_module, "read_account", lambda _frame: {"name": "test", "rank": "65"})
    monkeypatch.setattr(main_module, "_side_story_entry_locked", lambda *_args: True)
    with pytest.raises(RuntimeError, match="入口未解锁"):
        main_module.inspect_side_story_countdown(window_backend=backend, stop_file=None, respect_interval=False)


def test_countdown_interval_uses_current_probe_owner_before_route(monkeypatch, tmp_path):
    import subprocess
    import sys
    from types import SimpleNamespace

    import numpy as np

    from auto_game_unified import main as main_module
    from auto_game_unified.core import account, countdown
    from auto_game_unified.core.runtime import Runtime

    monkeypatch.setenv("EPIC7_DATA_DIR", str(tmp_path))
    render = np.zeros((1080, 1920, 3), dtype=np.uint8)
    probe = Runtime(lambda: render, lambda _point: pytest.fail("缓存探针不得发输入"))
    probe.set_capture_guard(lambda *_args: pytest.fail("缓存探针不得执行弹窗守卫"))
    navigator = SimpleNamespace(observe=lambda _frame: SimpleNamespace(name="lobby"))
    monkeypatch.setattr(main_module, "_build_daily_probe", lambda **_kwargs: (probe, navigator))
    monkeypatch.setattr(main_module, "_side_story_entry_locked", lambda *_args, **_kwargs: False)
    owners = iter((
        {"name": "账号乙", "rank": "65"},
        {"name": "账号甲", "rank": "70"},
        None,
        None,
    ))
    monkeypatch.setattr(main_module, "read_account", lambda _frame: next(owners))
    countdown.save_ended(account="账号甲", rank="70")
    monkeypatch.setenv(account.ACCOUNT_ENV, "账号甲")

    calls = []

    def route(*, spec, start_state, **_kwargs):
        calls.append(spec.name)
        machine = spec.build_machine(
            main_module.ROOT / "games" / "epic7" / "templates", start_state
        )
        machine.countdown_read = {"days": 2, "hours": 1}
        return None

    monkeypatch.setattr(main_module, "run_mode", route)
    first = main_module._inspect_countdown_with_interval(window_backend="emulator", stop_file=None)
    assert first["account"] == "账号乙"
    assert countdown.load_countdown("账号乙")["days"] == 2
    before = countdown.load_countdown("账号甲")
    second = main_module._inspect_countdown_with_interval(window_backend="emulator", stop_file=None)
    assert second["account"] == "账号甲"
    assert "本次跳过" in second["skipped"]
    assert calls == ["side_story"]
    assert countdown.load_countdown("账号甲") == before

    anonymous = main_module._inspect_countdown_with_interval(window_backend="emulator", stop_file=None)
    assert anonymous["account"] == ""
    assert "skipped" not in anonymous
    cached = main_module._inspect_countdown_with_interval(window_backend="emulator", stop_file=None)
    assert cached["account"] == ""
    assert "skipped" not in cached
    assert calls == ["side_story", "side_story", "side_story"]
    assert countdown.load_countdown("账号甲") == before

    # 另一个进程只凭存档即可按账号命中普通及到期读数。
    process = subprocess.run(
        [
            sys.executable,
            "-c",
            "from auto_game_unified.core.countdown import recent_reading_note as note;"
            "import sys; assert all(note(owner) for owner in sys.argv[1:]); "
            "assert note('missing-owner') is None",
            "账号甲",
            "账号乙",
            "",
        ],
        cwd=main_module.ROOT.parent,
        capture_output=True,
        check=False,
    )
    assert process.returncode == 0, process.stderr


def test_countdown_inspect_reuses_the_side_story_spec_but_drops_resume(monkeypatch, tmp_path):
    from auto_game_unified import main as main_module
    from auto_game_unified.core import countdown as countdown_module
    from auto_game_unified.games.epic7 import modes as modes_module
    from auto_game_unified.games.epic7.side_story import SideStoryStateMachine

    monkeypatch.setenv("EPIC7_DATA_DIR", str(tmp_path))
    monkeypatch.setattr(countdown_module, "DATA_DIR_ENV", "EPIC7_DATA_DIR", raising=False)

    templates_root = main_module.ROOT / "games" / "epic7" / "templates"
    seen: dict[str, object] = {}

    def fake_run_mode(*, spec, start_state, max_cycles, **kwargs):
        machine = spec.build_machine(templates_root, start_state)
        seen["spec"] = spec
        seen["machine"] = machine
        seen["start_state"] = start_state
        seen["max_cycles"] = max_cycles
        seen["machine_countdown_only"] = machine._countdown_only
        # 真跑里这一步由状态机在 Episode 详情页完成；这里直接给答案。
        machine.countdown_read = {"days": 13, "hours": 12, "raw": "剩余 13天 12小时"}
        # 同一趟在支线故事页顺手读到的绿 F。
        machine.moonlight_free = True

        class _Result:
            completed_cycles = 0
            resource_exhausted = True
            outcome_summary = None
            note = None

        return _Result()

    monkeypatch.setattr(main_module, "run_mode", fake_run_mode)
    _stub_countdown_entry_lock(monkeypatch, main_module)

    payload = main_module.inspect_side_story_countdown(
        window_backend="emulator", stop_file=None
    )

    spec = seen["spec"]
    assert spec.name == "side_story", (
        "模式名必须保持 side_story —— 导航链是按 MODE_SPECS[名字] 查的"
        "（navigation._plan_for），改名第一跳就抛「导航不支持的模式」"
    )
    assert spec.resume_probe is None, "巡检不做接力：半路接着跑会把读数变成打图"
    assert spec.navigation_plan is modes_module.MODE_SPECS["side_story"].navigation_plan
    assert seen["start_state"] == modes_module.MODE_SPECS["side_story"].default_state
    assert seen["max_cycles"] == 1
    assert isinstance(seen["machine"], SideStoryStateMachine)
    assert seen["machine_countdown_only"] is True, "装配时没打开只读开关"

    # 探针画面没有大厅身份，账号与等级必须留空，不得沿用其他来源。
    assert payload == {
        "days": 13,
        "hours": 12,
        "raw": "剩余 13天 12小时",
        "account": "",
        "rank": "",
    }
    saved = countdown_module.load_countdown()
    assert (saved["days"], saved["hours"]) == (13, 12)
    assert saved["moonlight_free"] is True, "巡检读到的绿 F 没落盘"


def test_countdown_inspect_returns_none_when_nothing_was_read(monkeypatch, tmp_path):
    """状态机没读到（OCR 没认出字 / 走岔了）⇒ 返回 None，**不写盘、不编一个 0**。"""

    from auto_game_unified import main as main_module
    from auto_game_unified.core import countdown as countdown_module

    monkeypatch.setenv("EPIC7_DATA_DIR", str(tmp_path))

    def fake_run_mode(*, spec, start_state, **kwargs):
        spec.build_machine(
            main_module.ROOT / "games" / "epic7" / "templates", start_state
        )

        class _Result:
            completed_cycles = 0
            resource_exhausted = False

        return _Result()

    monkeypatch.setattr(main_module, "run_mode", fake_run_mode)
    _stub_countdown_entry_lock(monkeypatch, main_module)

    assert (
        main_module.inspect_side_story_countdown(
            window_backend="emulator", stop_file=None
        )
        is None
    )
    assert countdown_module.load_countdown() is None


def test_countdown_inspect_ended_saves_an_ended_marker_not_a_fake_zero(
    monkeypatch, tmp_path
):
    """结束态：带回汇总并落盘一个 **没有天数** 的 ended 标记。

    先前的写法是「不碰文件」，但那样底部提醒永远看不到「已到期」（文件里还是
    上一期的天数）。这里守住两条：存了 ``ended``，且绝不出现 days=0 的假读数。
    """

    from auto_game_unified import main as main_module
    from auto_game_unified.core import countdown as countdown_module

    monkeypatch.setenv("EPIC7_DATA_DIR", str(tmp_path))

    def fake_run_mode(*, spec, start_state, **kwargs):
        machine = spec.build_machine(
            main_module.ROOT / "games" / "epic7" / "templates", start_state
        )
        machine.countdown_read = {"ended": True, "raw": "开启其他支线故事"}

        class _Result:
            completed_cycles = 0
            resource_exhausted = True

        return _Result()

    monkeypatch.setattr(main_module, "run_mode", fake_run_mode)
    _stub_countdown_entry_lock(monkeypatch, main_module)

    payload = main_module.inspect_side_story_countdown(
        window_backend="emulator", stop_file=None
    )

    assert payload["ended"] is True
    assert "days" not in payload and "hours" not in payload
    saved = countdown_module.load_countdown()
    assert saved is not None
    assert saved["ended"] is True
    assert "days" not in saved and "hours" not in saved, "结束态不许写 0 天"


def test_countdown_inspect_closeout_stop_preserves_prior_outcomes(monkeypatch):
    from auto_game_unified import main as main_module

    def run_until_countdown_closeout(*, spec, start_state, **kwargs):
        templates = main_module.ROOT / "games" / "epic7" / "templates"
        machine = spec.build_machine(templates, start_state)
        machine.countdown_read = {"days": 1, "hours": 2}
        return main_module.RunResult(
            0, resource_exhausted=True, closeout_warning="用户手动停止",
            stopped_during_closeout=True,
        )

    monkeypatch.setattr(main_module, "run_mode", run_until_countdown_closeout)
    _stub_countdown_entry_lock(monkeypatch, main_module)
    monkeypatch.setattr(main_module, "save_countdown", lambda *args, **kwargs: pytest.fail(
        "收尾时收到手动停止，巡检没有正常返回"
    ))

    report = _run_with_inspect(
        lambda: main_module.inspect_side_story_countdown(window_backend="emulator", stop_file=None)
    )

    assert report.stopped_by_user is True
    assert report.countdown_note == "支线刷新倒计时：未读取（用户手动停止）"
    assert [outcome.status for outcome in report.outcomes] == ["completed"]


# ── 账号及等级汇总 ───────────────────────────────


def test_summary_starts_with_account_name_and_rank():
    """账号名一行、等级一行，之后才是原来的总账与明细。"""

    def inspect():
        return {
            "days": 13,
            "hours": 12,
            "raw": "剩余 13天 12小时",
            "account": "康康626",
            "rank": "S.Rank.20",
        }

    report = _run_with_inspect(inspect)

    lines = report.result_lines()
    assert lines[0] == "康康626"
    assert lines[1] == "S.Rank.20"
    assert lines[2].startswith("任务 1 项")
    # 精简版（QQ 通知）用同一套开头，两处口径不能各写一份。
    assert report.result_lines()[:2] == ["康康626", "S.Rank.20"]


def test_summary_says_unidentified_when_the_inspect_read_a_blank_account():
    """这趟读过、但没认出昵称 ⇒ 如实写「未识别账号」，不冒用上一次的名字。"""

    def inspect():
        return {"days": 13, "hours": 12, "raw": "", "account": "", "rank": ""}

    report = _run_with_inspect(inspect)

    assert report.result_lines()[0] == "未识别账号"


def test_summary_has_no_account_block_when_the_inspect_never_answered():
    """巡检未提供账号字段时省略整个账号区块。"""

    report = _run_with_inspect(lambda: {"days": 13, "hours": 12, "raw": ""})

    assert report.result_lines()[0].startswith("任务 1 项")


# --------------------------------------------------------------------------
# 离线每日任务组合证据（第二批任务 3）
#
# 这一组全部走真入口 ``run_daily_tasks``，但用假 Runtime / 假 Navigator /
# 假 Result 顶掉窗口与主循环 —— 不启动游戏、不补模板、不碰 PC 覆盖图。
#
# 证据边界（写清楚，免得把替身当成实跑回执）：
# - 「段间回大厅」「探针复用」「失败保留」「巡检汇报」验的是**编排**本身，
#   用的是本文件现有的 FakeNavigator / _LobbyProbe / FakeResult 替身；
# - 「社区签到 / 过期活动」的**界面筛选**住在 desktop.catalog 与
#   controller.resolve_plan（另见 test_desktop_controller.py），编排层只接收
#   筛后的列表；这里验证的是「筛掉之后余下的组合确实能跑完」，不是重跑界面判据；
# - 本文件没有假时钟夹具，耗时只验「有记录」（既有用例已覆盖），不伪造精确秒数。
# --------------------------------------------------------------------------


def test_offline_combo_returns_to_lobby_before_the_next_task_starts():
    """时序证据：下一条开跑那一刻，上一条必须已经回到大厅。

    已有的 ``test_live_run_checks_lobby_between_tasks_and_skips_when_already_there``
    只数了 ``return_calls``，没钉住「返回发生在下一条 run_mode **之前**」。
    这里把每次 run 当时的 ``(是否在大厅, 已返回次数)`` 记进事件序列。
    """
    events = []
    navigator = FakeNavigator(lobby=True)

    def run_mode(**kwargs):
        events.append(("run", kwargs["spec"].name, navigator._lobby, navigator.return_calls))
        # 每条跑完就离开大厅，逼下一条做段间检查（替身不碰游戏）。
        navigator._lobby = False
        return FakeResult()

    def build_probe():
        events.append(("probe",))
        return FakeRuntime(), navigator

    report = run_daily_tasks(
        selected=("world_boss", "knights_donation", "sanctuary"),
        dry_run=False,
        run_mode=run_mode,
        build_probe=build_probe,
    )

    assert [event for event in events if event[0] == "run"] == [
        ("run", "world_boss", True, 0),
        ("run", "knights_donation", True, 1),
        ("run", "sanctuary", True, 2),
    ]
    assert navigator.return_calls == 2
    assert events.count(("probe",)) == 1
    assert [outcome.status for outcome in report.outcomes] == ["completed"] * 3
    assert report.aborted_reason is None


def test_offline_combo_failure_keeps_the_cycles_already_done():
    """中途一条失败 ⇒ 前后两条的已完成轮数照实保留，失败条另记一笔。

    ``run_mode`` 抛异常时编排拿不到它的轮数（记 ``None``），这是真实行为，
    不能伪造一个回执；能证明的是**失败没有抹掉别人的完成量**。
    """
    def run_mode(**kwargs):
        mode = kwargs["spec"].name
        if mode == "knights_donation":
            raise RuntimeError("模板缺失")
        return FakeResult(completed=7 if mode == "world_boss" else 2)

    report = run_daily_tasks(
        selected=("world_boss", "knights_donation", "sanctuary"),
        dry_run=True,
        run_mode=run_mode,
    )

    assert [outcome.status for outcome in report.outcomes] == [
        "completed", "failed", "completed"
    ]
    assert report.outcomes[0].cycles == 7
    assert report.outcomes[1].cycles is None
    assert report.outcomes[2].cycles == 2
    assert "模板缺失" in report.outcomes[1].detail
    assert report.any_failed is True
    assert report.aborted_reason is None


def test_offline_combo_reuses_one_segment_probe_with_shared_templates():
    """段间探针只建一次，三条共用同一个（含共享模板）替身。

    ``templates`` 是给替身挂的标记，对应真探针里 ``navigator.templates.render_compensation``
    那层「共享模板」；这里只验编排是否重复建探针 / 换实例，不验模板内容。
    """
    from types import SimpleNamespace

    built = []
    navigator = FakeNavigator(lobby=True)
    templates = SimpleNamespace(render_compensation=True)
    navigator.templates = templates
    seen = []

    def build_probe():
        built.append(True)
        return FakeRuntime(), navigator

    def run_mode(**kwargs):
        seen.append((kwargs["spec"].name, navigator.templates is templates))
        navigator._lobby = False  # 逼下一条走段间返回，仍复用同一 navigator
        return FakeResult()

    report = run_daily_tasks(
        selected=("world_boss", "arena", "sanctuary"),
        dry_run=False,
        run_mode=run_mode,
        build_probe=build_probe,
    )

    assert built == [True], f"探针应只建一次：{built}"
    assert seen == [
        ("world_boss", True),
        ("arena", True),
        ("sanctuary", True),
    ], f"三条应共用同一探针/共享模板：{seen}"
    assert [outcome.status for outcome in report.outcomes] == ["completed"] * 3


def test_offline_combo_reports_the_countdown_once_after_all_routes():
    """组合跑完才做一次只读巡检：读数落在汇总行，不占一条任务。"""
    events = []

    def run_mode(**kwargs):
        events.append(("run", kwargs["spec"].name))
        return _ok_result()

    def inspect():
        events.append(("inspect",))
        return {
            "days": 13,
            "hours": 12,
            "raw": "剩余 13天 12小时",
            "moonlight_free": True,
        }

    report = run_daily_tasks(
        selected=("arena", "sanctuary", "moonlight_theater"),
        dry_run=False,
        build_probe=lambda: (_LobbyProbe(), _LobbyProbe()),
        run_mode=run_mode,
        inspect=inspect,
    )

    assert events == [
        ("run", "arena"),
        ("run", "sanctuary"),
        ("run", "moonlight_theater"),
        ("inspect",),
    ]
    assert report.countdown_note == (
        "支线刷新倒计时：剩余 13 天 12 小时｜月光剧场免费已更新"
    )
    assert len(report.outcomes) == 3
    assert all("支线刷新" not in line for line in report.result_lines()[1:-1])


def test_offline_combo_filters_paused_expired_and_cn_only_routes(monkeypatch):
    """暂停的示例路线 / 过期活动（已结束）/ 社区签到（仅国服模拟器）按 catalog
    判据筛掉后，余下的可运行任务在编排里照常按勾选顺序跑完。

    筛选本身归 ``desktop.catalog`` / ``controller.resolve_plan``（另有专测），
    编排层接收的是筛后的列表；这里只证明「筛掉不影响可运行那几条」。
    """
    from auto_game_unified.desktop import catalog
    from auto_game_unified.desktop.catalog import route_by_name

    from dataclasses import replace
    monkeypatch.setattr(catalog, "PAUSED_ROUTES", frozenset({"story"}))
    monkeypatch.setattr(catalog, "ROUTES", tuple(
        replace(route, expired=True) if route.mode == "activity_story" else route
        for route in catalog.ROUTES
    ))
    picked = ["story", "community", "activity_story", "arena", "sanctuary"]
    backend = "pc"
    runnable = [
        mode for mode in picked
        if route_by_name(mode).selectable and route_by_name(mode).visible_on(backend)
    ]
    # 模拟暂停、活动过期、社区签到仅国服模拟器，均被界面筛掉。
    assert runnable == ["arena", "sanctuary"]

    calls = []

    def run_mode(**kwargs):
        calls.append(kwargs["spec"].name)
        return FakeResult()

    report = run_daily_tasks(
        selected=runnable, dry_run=True, run_mode=run_mode
    )

    assert calls == ["arena", "sanctuary"]
    assert [outcome.status for outcome in report.outcomes] == ["completed", "completed"]
    assert report.aborted_reason is None


def test_emulator_runs_registered_story_and_arena_in_order():
    """模拟器为业务基准，已有两条路线不受 PC 放行名单影响。"""
    calls = []

    def run_mode(**kwargs):
        calls.append(kwargs["spec"].name)
        return FakeResult()

    report = run_daily_tasks(
        selected=("story", "arena"),
        dry_run=True,
        window_backend="emulator",
        run_mode=run_mode,
    )
    assert calls == ["story", "arena"]
    assert [outcome.status for outcome in report.outcomes] == ["completed", "completed"]
    assert report.aborted_reason is None
    assert report.any_failed is False


def test_summary_omits_diagnostic_reference_without_claiming_saved():
    report = DailyReport(outcomes=[
        DailyOutcome("arena", "竞技场", "failed",
                     "RuntimeError: 转场超时；诊断=D:/runtime_diagnostics/arena/x.png")
    ])
    for line in (report.result_lines()[1], report.summary_line()):
        assert "转场超时" in line
        assert "runtime_diagnostics" not in line
        assert ".png" not in line


def test_player_results_cover_each_registered_route_without_inventing_counts():
    from auto_game_unified.desktop.run_progress import parse_result_details
    from auto_game_unified.games.epic7.modes import MODE_SPECS

    outcomes = [
        DailyOutcome(mode, spec.label, "failed", "RuntimeError: 等待动作[enter_shop]目标画面超时")
        for mode, spec in MODE_SPECS.items()
    ]
    report = DailyReport(outcomes)
    rows, _, _ = parse_result_details(report.result_lines())
    assert [row.label for row in rows] == [outcome.label for outcome in outcomes]
    assert all(row.status == "失败" and row.reason == "操作后未确认进入预期页面" for row in rows)
    assert all(not row.meta for row in rows)
    assert all("操作后未确认进入预期页面" in line and "enter_shop" not in line for line in report.result_lines()[1:])
    assert "enter_shop" in report.summary_line()


def test_player_results_keep_confirmed_shop_count_and_hide_internal_positions():
    report = DailyReport([
        DailyOutcome(
            "labyrinth_stone", "迷宫强化石", "completed",
            note="购入目标商品 2 件；另有 1 行可买按钮没认出商品类别（y=130），未购买",
        ),
        DailyOutcome(
            "achievement", "成就领取", "completed",
            note="成就领取决策 3 次；持续效果升级决策 1 次",
        ),
    ])
    lines = report.result_lines()
    assert "购入目标商品 2 件" in lines[1] and "另有 1 行商品未能识别，未购买" in lines[1]
    assert "y=130" not in lines[1]
    assert "识别到成就领取选项 3 次" in lines[2] and "已领取" not in lines[2]


def test_player_results_keep_mixed_status_and_note_separate_from_reason():
    from auto_game_unified.desktop.run_progress import parse_result_details

    report = DailyReport([
        DailyOutcome("arena", "竞技场", "completed", outcome_summary="胜 2 / 负 1"),
        DailyOutcome("tower", "月塔", "resource", cycles=2, target_cycles=5, note="已通过两层"),
        DailyOutcome("shop_refresh", "刷书签", "awaiting_confirmation", note="购入 2 件（誓约 2 / 神秘 0 / 友情 0）"),
        DailyOutcome("story", "主线", "stopped"),
        DailyOutcome("achievement", "成就领取", "not_supported"),
    ])
    rows, _, _ = parse_result_details(report.result_lines())
    assert [row.status for row in rows] == ["完成", "未完成", "待确认", "已停止", "未执行"]
    assert rows[0].text == "2 胜 1 负"
    assert rows[1].meta == "2/5 层" and rows[1].text == "已通过两层"
    assert rows[2].text == "购入 2 件（誓约 2 / 神秘 0 / 友情 0）" and rows[2].reason == "结果待确认"
    assert "当前运行环境不提供此路线" in report.result_lines()[-1]


def test_player_results_show_route_specific_units_and_hide_internal_cycles():
    from auto_game_unified.desktop.run_progress import parse_result_details

    outcomes = [
        DailyOutcome("story", "主线", "completed", cycles=3, target_cycles=3),
        DailyOutcome("expedition", "远征", "completed", cycles=1, target_cycles=1),
        DailyOutcome("side_story", "支线", "completed", cycles=3, target_cycles=3),
        DailyOutcome("repeat", "重复挑战", "completed", cycles=2),
        DailyOutcome("activity_story", "活动剧情", "completed", cycles=1),
        DailyOutcome("hero_synthesis", "英雄合成", "completed", cycles=1),
        DailyOutcome("community", "社区签到", "completed", cycles=1, note="已确认签到"),
        DailyOutcome("blacksmith", "铁匠之路", "resource", cycles=0, target_cycles=1,
                     elapsed_seconds=60, natural_end=True, resource_reason="运行时长已到"),
    ]
    rows, _, _ = parse_result_details(DailyReport(outcomes).result_lines())
    assert [row.meta for row in rows] == [
        "3 关", "1 场", "3 关", "2 场", "1 段", "", "", "1分00秒",
    ]
    assert not rows[-3].text
    assert rows[-2].text == "已确认签到"
    assert rows[-1].status == "完成" and rows[-1].text == "运行时长已到"


def test_community_player_note_uses_observed_status_without_claiming_new_rewards():
    from types import SimpleNamespace

    from auto_game_unified.games.epic7.community import CommunityProgress, CommunityRunner

    progress = CommunityProgress(signed_in=True, tasks={"read": "done", "share": "todo"},
                                 redeemed={1: 4})
    runner = SimpleNamespace(runtime=SimpleNamespace(dry_run=False),
                             machine=SimpleNamespace(progress=progress))
    assert CommunityRunner.route_note(runner) == "已确认签到；任务页显示 1/2 项已完成"
    progress.signed_in = None
    progress.tasks.clear()
    assert CommunityRunner.route_note(runner) == ""
    runner.runtime.dry_run = True
    progress.signed_in = True
    assert CommunityRunner.route_note(runner) == ""


def test_sanctuary_reports_only_sources_with_a_confirmed_reward_popup():
    from types import SimpleNamespace

    from auto_game_unified.games.epic7.evidence.sanctuary import CLAIM_ROW_CENTERS

    runner = _note_runner("sanctuary", completed_cycles=1)
    claim = SimpleNamespace(name="claim-row", point=(1600, CLAIM_ROW_CENTERS[0]), frame_size=(1920, 1080))
    care = SimpleNamespace(name="care", point=(1600, CLAIM_ROW_CENTERS[2]), frame_size=(1920, 1080))
    assert "未确认领取结果" in runner.route_note()
    runner._transition_success_detail(care, None)
    assert "未确认领取结果" in runner.route_note()
    runner._transition_success_detail(claim, None)
    assert runner.route_note() == "已确认领取：企鹅巢穴；奖励种类和数量未读取"
    second = SimpleNamespace(name="claim-row", point=(1600, CLAIM_ROW_CENTERS[1]), frame_size=(1920, 1080))
    runner._transition_success_detail(second, None)
    assert runner.route_note() == "已确认领取：企鹅巢穴、精灵之泉；奖励种类和数量未读取"
    runner.runtime.dry_run = True
    assert runner.route_note() == ""


@pytest.mark.parametrize(
    ("status", "exit_facts", "word"),
    [
        ("completed", {"cycles": 2, "target_cycles": 2}, "完成"),
        ("resource", {"cycles": 0, "natural_end": True}, "完成"),
        ("resource", {"cycles": 1, "target_cycles": 2}, "未完成"),
        ("failed", {}, "失败"),
        ("stopped", {}, "已停止"),
        ("skipped", {}, "未执行"),
        ("not_supported", {}, "未执行"),
        ("awaiting_confirmation", {}, "待确认"),
    ],
)
def test_every_route_player_channel_preserves_outcome_status(status, exit_facts, word):
    from auto_game_unified.desktop.run_progress import parse_result_details
    from auto_game_unified.games.epic7.modes import MODE_SPECS

    outcomes = [
        DailyOutcome(mode, spec.label, status, **exit_facts)
        for mode, spec in MODE_SPECS.items()
    ]
    report = DailyReport(outcomes)
    lines = report.result_lines()
    rows, _, _ = parse_result_details(lines)
    assert len(rows) == len(MODE_SPECS) == len(lines) - 1
    for row, outcome, note in zip(rows, outcomes, lines[1:], strict=True):
        expected = "未完成" if outcome.mode == "world_boss" and outcome.cycles == 0 else word
        assert row.status == expected
        assert f"{row.label} · {expected}" in note
        assert outcome.status == status
    assert "任务 " + str(len(MODE_SPECS)) + " 项" in lines[0]


def test_player_result_uses_known_stop_detail_and_keeps_raw_summary_protocol():
    from auto_game_unified.desktop.run_progress import parse_result_details

    report = DailyReport([
        DailyOutcome("arena", "竞技场", "completed", outcome_summary="玩家对战 · 胜 8 / 负 2"),
        DailyOutcome("world_boss", "世界首领战", "completed", cycles=0, target_cycles=2,
                     note="主页按钮为「管理辅助队伍」，本轮未记录首领战结算",
                     resource_reason="主页按钮为「管理辅助队伍」（今日次数已用完或未开放）"),
        DailyOutcome("community", "社区签到", "failed",
                     detail="等待画面[图片被放大成全屏，已按返回键等它消失]超时无进展；已停止"),
        DailyOutcome("arena", "竞技场", "failed",
                     detail="快速战斗等待页消失后落回已知页面；已安全停止并保存诊断 D:/bundle/a.png"),
        DailyOutcome("labyrinth_stone", "迷宫强化石", "completed",
                     note="购入强化石 3 件、友情点数 1 件；另有 3 行没认出商品类别（y=734、y=408、y=843），未购买"),
        DailyOutcome("moonlight_theater", "月光剧场", "resource", cycles=1, target_cycles=99,
                     natural_end=True, note="本轮观览处理记账 1 幕",
                     resource_reason="向右切换后中间海报未见变化，达到列表停止条件；本轮巡检结束"),
        DailyOutcome("shop_refresh", "刷书签", "completed", cycles=0, target_cycles=0,
                     note="购入 1 件（誓约 0 / 神秘 0 / 友情 1）｜刷新 0 次 · 钻石 0"),
    ])
    rows, _, _ = parse_result_details(report.result_lines())
    assert rows[0].text == "玩家对战；8 胜 2 负"
    assert rows[1].status == "正常结束" and not rows[1].meta
    assert rows[1].text == "当前没有开战入口，未记录首领战结算"
    assert "图片被放大成全屏" in rows[2].reason and "已按返回键" in rows[2].reason
    assert "未确认流程推进" in rows[2].reason and "等待画面[" not in rows[2].reason
    assert "快速战斗" in rows[3].reason and "已安全停止" in rows[3].reason
    assert "D:/" not in rows[3].reason
    assert "强化石 3 件、友情点数 1 件" in rows[4].text
    assert rows[4].text == "购入强化石 3 件、友情点数 1 件；另有 3 行商品未能识别，未购买"
    assert not rows[5].meta and "观览进度 1 幕" in rows[5].text
    assert "中间海报未见变化" in rows[5].text
    assert not rows[6].meta
    for line in (rows[6].text, report.result_lines()[7]):
        assert "0/0" not in line
        assert all(part in line for part in ("购入 1 件", "友情 1", "刷新 0 次", "钻石 0"))
    assert "正常结束 1 项" in report.result_lines()[0]
    assert "等待画面[" in report.summary_line()


def test_player_result_registration_rejects_missing_declarations(monkeypatch):
    from dataclasses import replace

    from auto_game_unified.games.epic7 import modes

    spec = modes.MODE_SPECS["arena"]
    for changed, field in (
        (replace(spec, player_result_unit=""), "player_result_unit"),
        (replace(spec, player_result_evidence=" "), "player_result_evidence"),
    ):
        monkeypatch.setitem(modes.MODE_SPECS, "arena", changed)
        with pytest.raises(RuntimeError, match=field):
            modes._assert_player_results_declared()


def test_all_registered_routes_use_declared_player_result_unit():
    from auto_game_unified.desktop.run_progress import parse_result_details
    from auto_game_unified.games.epic7.modes import MODE_SPECS

    report = DailyReport([
        DailyOutcome(mode, spec.label, "completed", cycles=2, target_cycles=3)
        for mode, spec in MODE_SPECS.items()
    ])
    rows, _, _ = parse_result_details(report.result_lines())
    for row, spec in zip(rows, MODE_SPECS.values(), strict=True):
        unit = spec.player_result_unit
        expected = ("2/3 场" if spec.name == "world_boss" else f"2 {unit}") if unit else ""
        assert row.meta == expected


def test_player_results_translate_recorded_story_stop_reason():
    from auto_game_unified.desktop.run_progress import parse_result_details

    story_reason = "本期活动剧情已看完：连续2 次点完后画面没有往前走（变化像素=0，阈值=2000）"
    outcomes = [
        DailyOutcome("activity_story", "活动剧情", "resource", cycles=1, resource_reason=story_reason),
    ]
    report = DailyReport(outcomes)
    rows, _, _ = parse_result_details(report.result_lines())
    assert [(row.status, row.reason) for row in rows] == [
        ("未完成", "连续 2 次操作后，未确认剧情推进"),
    ]
    assert "连续 2 次操作后，未确认剧情推进" in report.result_lines()[1]
    assert "变化像素=0，阈值=2000" in report.summary_line()


def test_player_results_keep_world_boss_facts_without_chest_scan_diagnostics():
    from auto_game_unified.desktop.run_progress import parse_result_details

    scan = (
        "宝箱扫描=#1 形状0.39/亮度比0.94，#2 形状0.30/亮度比0.92"
        "（可领门槛：形状≥0.80 且 亮度比≥1.80）⇒ 这一屏未识别到可领宝箱"
    )
    entry = "主页按钮为「管理辅助队伍」（今日次数已用完或未开放）"
    report = DailyReport([
        DailyOutcome("world_boss", "世界首领战", "resource", cycles=2, target_cycles=2,
                     note="完成首领战 2 场", resource_reason=f"{entry}；{scan}"),
        DailyOutcome("world_boss", "世界首领战", "resource", cycles=0, natural_end=True,
                     note="主页按钮为「管理辅助队伍」，本轮未记录首领战结算",
                     resource_reason=f"{entry}；{scan}；确认已领取每周宝箱"),
    ])
    rows, _, _ = parse_result_details(report.result_lines())
    assert rows[0].meta == "2 场" and not rows[0].text
    assert rows[1].text.count("当前没有开战入口，未记录首领战结算") == 1
    assert "确认已领取每周宝箱" in rows[1].text  # 独立已确认事实不能被扫描字段吞掉。
    for line in report.result_lines():
        assert "亮度比" not in line and "今日次数已用完或未开放" not in line
    assert "亮度比" in report.outcomes[0].resource_reason


def test_player_results_hide_moonlight_internal_zero_and_preserve_stop_fact():
    from auto_game_unified.desktop.run_progress import parse_result_details

    reason = "向右切换后中间海报未见变化，达到列表停止条件；本轮巡检结束"
    report = DailyReport([
        DailyOutcome("moonlight_theater", "月光剧场", "resource", cycles=0, target_cycles=1,
                     natural_end=True, note="本轮未记入观览处理进度", resource_reason=reason),
    ])
    rows, _, _ = parse_result_details(report.result_lines())
    assert rows[0].meta == ""
    assert rows[0].text == "本轮未记录观览进度；向右切换后中间海报未见变化"
    assert "巡检结束" not in report.result_lines()[1]
    assert report.outcomes[0].resource_reason == reason


def test_failed_route_keeps_only_opted_in_confirmed_progress():
    from types import SimpleNamespace

    from auto_game_unified.games.epic7.daily_tasks import capture_interrupted_player_cycles

    def run_mode(**kwargs):
        error = RuntimeError("等待动作[challenge]目标画面超时")
        capture_interrupted_player_cycles(
            error, kwargs["spec"].name, SimpleNamespace(confirmed_interruption_cycles=lambda: 1)
        )
        raise error

    report = run_daily_tasks(
        selected=["arena"], cycles_override={"arena": 2}, dry_run=False, run_mode=run_mode,
    )
    assert report.outcomes[0].status == "failed"
    assert report.outcomes[0].cycles == 1
    row = report.result_lines()[1]
    assert "失败" in row and "1/2 轮" in row and "操作后未确认进入预期页面" in row
    assert "challenge" not in row
    assert "等待动作[challenge]目标画面超时" in report.summary_line()


# Frozen #157 rollout baseline at 78619626: these routes still lack an explicitly
# paired route-specific result fixture in this gate. Not a claim about gameplay
# verification. This exemption can only shrink; a restored route must satisfy
# the same result-evidence gate as any newly registered route.
_LEGACY_RESULT_CASE_GAPS = frozenset({
    "achievement",
    "activity_story",
    "blacksmith",
    "community",
    "craft_equipment",
    "expedition",
    "hero_synthesis",
    "knights_donation",
    "labyrinth_stone",
    "moonlight_theater",
    "penguin_purchase",
    "pet_adoption",
    "repeat",
    "sanctuary",
    "shop_refresh",
    "side_story",
    "story",
    "tower",
    "world_boss",
})
_LEGACY_RESULT_CASE_GAPS_SHA256 = "6ce752306d2f808972615b41e4b28f110cfec0c01d1734bfbf80ab3a34108675"


def _player_result_cases():
    # Same historical facts replayed through the formatter, not a live game run.

    return {
        "daily_summon": (
            (DailyOutcome("daily_summon", "每日免费圣约召唤", "completed", cycles=1, target_cycles=1, note="免费召唤11次"), "免费召唤11次"),
            (DailyOutcome("daily_summon", "每日免费圣约召唤", "completed", cycles=1, target_cycles=1, note="剩余免费20次，未开启免费十连，跳过活动额度"), "剩余免费20次，未开启免费十连，跳过活动额度"),
            (DailyOutcome("daily_summon", "每日免费圣约召唤", "failed", detail="未核实圣约免费次数与报价"), "未核实圣约免费次数与报价"),
        ),
        "daily_shop": (
            (DailyOutcome("daily_shop", "每日商店购买", "completed", cycles=1, target_cycles=1,
                          note="普琳每日免费商品已购"), "普琳每日免费商品已购"),
            (DailyOutcome("daily_shop", "每日商店购买", "failed",
                          detail="未确认友情点余额"), "未确认友情点余额"),
        ),
        "arena": (
            (DailyOutcome("arena", "竞技场", "completed", cycles=10, target_cycles=10,
                          outcome_summary="玩家对战 · 胜 8 / 负 2"), "8 胜 2 负"),
            (DailyOutcome("arena", "竞技场", "failed",
                          detail="快速战斗等待页消失后落回已知页面；已安全停止"),
             "快速战斗等待页消失后落回已知页面"),
        ),
    }


def _assert_required_player_result_cases(registry, cases):
    for mode in registry.keys() - _LEGACY_RESULT_CASE_GAPS:
        examples = cases.get(mode, ())
        assert any(o.status == "completed" for o, _ in examples), (
            f"{mode}: 缺少本路线完成结果用例"
        )
        assert any(o.status in {"failed", "awaiting_confirmation"} for o, _ in examples), (
            f"{mode}: 缺少本路线失败或待确认结果用例"
        )
        for outcome, expected in examples:
            assert outcome.mode == mode
            assert expected.strip() not in {
                "", "完成", "失败", "待确认", "操作后未确认进入预期页面", "原因未记录",
                "未记录失败环节", "结果待确认", "详细情况见诊断日志",
            }, f"{mode}: 专属结果用例必须断言本路线的实际事实"
            if outcome.status in {"failed", "awaiting_confirmation"}:
                generic = outcome.detail
                if generic.startswith("RuntimeError: "):
                    generic = generic.removeprefix("RuntimeError: ")
                assert generic.strip() and not (
                    generic.startswith("等待动作[") and generic.endswith("]目标画面超时")
                ), f"{mode}: 不可用通用超时代替本路线停止证据"


def test_player_result_cases_cover_new_routes_and_actual_outputs():
    from hashlib import sha256

    from auto_game_unified.desktop.run_progress import parse_result_details
    from auto_game_unified.games.epic7.modes import MODE_SPECS

    legacy_bytes = ",".join(sorted(_LEGACY_RESULT_CASE_GAPS)).encode("ascii")
    assert sha256(legacy_bytes).hexdigest() == _LEGACY_RESULT_CASE_GAPS_SHA256, (
        "不得扩大旧路线结果证据缺口基线"
    )
    cases = _player_result_cases()
    assert cases.keys() <= MODE_SPECS.keys()
    _assert_required_player_result_cases(MODE_SPECS, cases)
    for mode, examples in cases.items():
        for outcome, expected in examples:
            # 先保证用例接到已登记路线，再验证真实桌面/控制台及 QQ 出口。
            assert outcome.label == MODE_SPECS[mode].label
            report = DailyReport([outcome])
            lines = report.result_lines()
            rows, _, _ = parse_result_details(lines)
            assert len(rows) == 1 and rows[0].label == outcome.label
            assert rows[0].status == outcome.display_word()
            assert expected in lines[1]
            details = rows[0].reason if outcome.status in {"failed", "awaiting_confirmation"} else rows[0].text
            assert expected in details
            assert expected in report.result_lines()[1]


@pytest.mark.parametrize("mode", ["story_star", "survivor"])
def test_restored_route_cannot_inherit_legacy_result_exemption(mode):
    assert mode not in _LEGACY_RESULT_CASE_GAPS
    with pytest.raises(AssertionError, match="完成结果"):
        _assert_required_player_result_cases({mode: object()}, {})


def test_new_route_player_result_gate_rejects_missing_and_generic_cases():
    mode, label = "new_gate_probe_route", "新路线门禁样例"
    registry = {mode: object()}
    success = (DailyOutcome(mode, label, "completed", note="确认收到训练奖励"), "收到训练奖励")
    generic = (DailyOutcome(mode, label, "failed",
                            detail="RuntimeError: 等待动作[enter_shop]目标画面超时"),
               "等待训练结算")
    specific = (DailyOutcome(mode, label, "awaiting_confirmation",
                             detail="训练奖励结算页已关闭，奖励到账未确认"),
                "奖励到账未确认")
    with pytest.raises(AssertionError, match="完成结果"):
        _assert_required_player_result_cases(registry, {mode: (specific,)})
    with pytest.raises(AssertionError, match="失败或待确认"):
        _assert_required_player_result_cases(registry, {mode: (success,)})
    with pytest.raises(AssertionError, match="通用超时"):
        _assert_required_player_result_cases(registry, {mode: (success, generic)})
    _assert_required_player_result_cases(registry, {mode: (success, specific)})


@pytest.mark.parametrize(
    ("mode", "label", "status", "raw", "player"),
    [
        ("tower", "月塔", "resource", "月塔这一层打不过（战斗 FAILED 结算页）", "本层挑战未通过"),
        ("hero_synthesis", "英雄合成", "failed", "合成结果覆盖层未完整识别，禁止点击底层返回", "未确认合成结果，已停止"),
        ("knights_donation", "骑士团捐赠", "failed", "骑士团请求支援亮度未知，不能判可点或已请求", "未确认请求支援状态，已停止"),
        ("pet_adoption", "宠物领养", "failed", "宠物用品区判据未知，停止并留证", "未确认宠物用品状态，已停止"),
        ("moonlight_theater", "月光剧场", "failed", "月光剧场战斗出现意外结果：unknown", "未确认月光剧场战斗结果"),
        ("achievement", "成就领取", "failed", "奖励弹窗认到了但关闭键定位失败", "未识别到奖励弹窗的关闭按钮"),
        ("craft_equipment", "装备制作", "failed", "装备制作画面未通过页面识别", "未识别到装备制作页面"),
        ("penguin_purchase", "企鹅购买", "failed", "购买企鹅画面未通过页面识别", "未识别到企鹅购买页面"),
    ],
)
def test_player_stop_translation_preserves_raw_reason(mode, label, status, raw, player):
    outcome = DailyOutcome(
        mode, label, status, detail=raw,
        resource_reason=raw if status == "resource" else None,
    )
    report = DailyReport([outcome])
    line = report.result_lines()[1]
    assert player in line and raw not in line
    assert raw in report.summary_line()
    assert outcome.status == status


def test_side_story_natural_exhaustion_does_not_show_internal_default_target():
    reason = "次数已用尽（可入场次数已全部耗尽），支线故事本路线完成"
    for target, show_rounds in ((99, False), (2, True)):
        outcome = DailyOutcome(
            "side_story", "支线故事", "resource",
            cycles=0, target_cycles=target, natural_end=True, resource_reason=reason,
        )
        report = DailyReport([outcome])
        assert outcome.status == "resource"
        assert "本期支线可入场次数已用尽" in report.result_lines()[1]
        assert ("0 关" in report.result_lines()[1]) == show_rounds
        assert f"0/{target}" not in report.result_lines()[1]


def test_player_result_does_not_duplicate_completed_craft_rounds_or_hide_unfinished_target():
    for planned, show_progress in ((2, False), (3, True)):
        outcome = DailyOutcome(
            "craft_equipment", "装备制作", "resource" if show_progress else "completed",
            cycles=2, target_cycles=planned, note="已制作 20 件双足飞龙·武器，共 2 轮，整理方式=出售",
        )
        report = DailyReport([outcome])
        line = report.result_lines()[1]
        assert (f"2/{planned} 轮" in line) == show_progress
        assert "20 件双足飞龙·武器，共 2 轮" in line
        assert "选择的整理方式：出售" in line


def test_moonlight_resource_stop_does_not_turn_internal_cycles_into_viewing_progress():
    report = DailyReport([DailyOutcome(
        "moonlight_theater", "月光剧场", "resource",
        cycles=0, target_cycles=2, resource_reason="装备背包已满",
    )])
    assert report.result_lines()[1] == "月光剧场 · 未完成 · 装备背包已满"


def test_world_boss_only_one_settlement_does_not_count_as_fulfilling_two():
    from auto_game_unified.desktop.run_progress import parse_result_details

    outcome = DailyOutcome(
        "world_boss", "世界首领战", "resource", cycles=1, target_cycles=2,
        natural_end=True, note="完成首领战 1 场",
        resource_reason="主页按钮读到 0/2（今天次数已用完）",
    )
    report = DailyReport([outcome])
    (row,), headline, _ = parse_result_details(report.result_lines())
    assert row.status == "未完成" and row.meta == "1/2 场"
    assert row.reason == "今日次数已用完"
    assert "未完成 1 项" in headline and report.any_incomplete
    assert outcome.status == "resource" and outcome.natural_end


def test_player_stamina_usage_uses_recorded_leaves_without_setting_message():
    from auto_game_unified.games.epic7.stamina import StaminaBudget

    budget = StaminaBudget(limit=2)
    assert budget.player_usage() == "生命之叶消耗 0 片"
    budget.consume()
    budget.consume()
    assert budget.exhausted and budget.player_usage() == "生命之叶消耗 2 片"
    for reason in (budget.player_usage(), "生命之叶已补充2次，按设置停止运行"):
        report = DailyReport([DailyOutcome(
            "story", "主线", "resource", cycles=1, target_cycles=2, resource_reason=reason,
        )])
        assert "生命之叶消耗 2 片" in report.result_lines()[1]
        assert "按设置停止" not in report.result_lines()[1]


def test_player_report_replays_arena_world_boss_and_tower_from_user_feedback(monkeypatch, capsys):
    """同一批实录事实走桌面明细和 QQ 转发，不重复分类。"""
    from auto_game_unified import main as main_module
    from auto_game_unified.desktop.run_progress import extract_run_result, parse_result_details

    report = DailyReport([
        DailyOutcome(
            "arena", "竞技场", "resource", cycles=5, target_cycles=10, elapsed_seconds=1725,
            outcome_summary="玩家对战 · 胜 4 / 负 1",
            resource_reason="旗帜已用尽：未识别到可购买的友情点报价"
                            "（应为 100 友情点换 5 旗帜；今日已购买时会显示冷却倒计时）；未做任何购买",
        ),
        DailyOutcome(
            "world_boss", "世界首领战", "resource", cycles=0, target_cycles=2,
            elapsed_seconds=63, natural_end=True,
            note="主页按钮读到 0/2，本轮未记录首领战结算",
            resource_reason="主页按钮读到 0/2（今天次数已用完）；宝箱扫描=#1 形状0.39",
        ),
        DailyOutcome(
            "tower", "月塔", "failed", elapsed_seconds=122,
            detail="RuntimeError: 动作[enter-tower]未稳定进入[楼层列表]；诊断=local.png",
        ),
    ])
    sent = []
    monkeypatch.setattr(main_module, "send_qqbot_c2c", lambda title, body: sent.append((title, body)))
    main_module._notify_daily(live=True, report=report, elapsed_seconds=1910)
    main_module._print_run_report(report)
    _, lines = extract_run_result(capsys.readouterr().out.splitlines())
    (arena, boss, tower), headline, _ = parse_result_details(lines)
    assert (arena.status, arena.meta, arena.text) == (
        "正常结束", "5/10 轮 · 28分45秒", "玩家对战；4 胜 1 负；旗帜已用完，未识别到可用的友情点补充选项",
    )
    assert (boss.status, boss.meta, boss.text) == (
        "正常结束", "1分03秒", "今日次数已用完，未记录首领战结算",
    )
    assert (tower.status, tower.meta, tower.reason) == ("失败", "2分02秒", "未能进入楼层列表")
    assert "正常结束 2 项 · 失败 1 项" in headline
    title, body = sent[0]
    assert "有失败" in title
    assert body == lines[0] + "\n\n" + "\n\n".join(
        f"• {name}\n{rest}" for name, _, rest in (line.partition(" · ") for line in lines[1:])
    )
    assert [outcome.status for outcome in report.outcomes] == ["resource", "resource", "failed"]
    assert "竞技场 ✓(正常结束)" in report.summary_line()
    assert "enter-tower" in report.summary_line()
    assert "100 友情点" not in body and "未记录结算" not in body


def test_unconfirmed_boss_result_does_not_invent_quota_or_an_unplayed_battle():
    report = DailyReport([
        DailyOutcome("world_boss", "世界首领战", "completed", cycles=0, target_cycles=2,
                     note="未记录收工依据，本轮未记录首领战结算"),
    ])
    assert report.result_lines()[1] == "世界首领战 · 未完成 · 首领战结算未确认"
    assert report.any_incomplete and not report.any_normal_end


def test_player_result_keeps_complete_reason_after_sanitizing_internal_anchor():
    from auto_game_unified.desktop.run_progress import parse_result_details

    detail = (
        "迷宫强化石画面[迷宫地图]未识别到所需控件：map_close_button；"
        "未确认通往流浪商人的出口，未执行购买，也未确认是否已返回大厅"
    )
    report = DailyReport([DailyOutcome("labyrinth_stone", "迷宫强化石", "failed", detail=detail)])
    rows, _, _ = parse_result_details(report.result_lines())
    expected = (
        "迷宫强化石画面[迷宫地图]未识别到当前步骤所需的控件；"
        "未确认通往流浪商人的出口，未执行购买，也未确认是否已返回大厅"
    )
    assert len(expected) > 48
    assert rows[0].reason == expected
    assert report.notification_text().endswith(expected)
    assert "map_close_button" in report.summary_line()


def test_boss_unread_attempts_stays_unknown_in_both_player_channels():
    reason = "主页「选择队伍」显示为灰色，剩余次数未确认"
    report = DailyReport([DailyOutcome(
        "world_boss", "世界首领战", "resource", cycles=0,
        natural_end=True, resource_reason=reason,
    )])
    for output in (report.result_lines()[-1], report.notification_text()):
        assert "剩余次数未确认" in output
        assert "今日次数已用完" not in output
        assert "未记录首领战结算" in output
        assert "本次未出战" not in output



@pytest.mark.parametrize(
    ("status", "closeout", "title_word"),
    [
        ("awaiting_confirmation", None, "有结果待确认"),
        ("completed", "未确认返回大厅", "有结果待确认"),
        ("not_supported", None, "有未执行"),
    ],
)
def test_qq_title_cannot_hide_pending_or_unexecuted(monkeypatch, status, closeout, title_word):
    from auto_game_unified import main as main_module

    sent = []
    monkeypatch.setattr(main_module, "send_qqbot_c2c", lambda title, body: sent.append((title, body)))
    report = DailyReport([DailyOutcome("shop_refresh", "刷书签", status, closeout_warning=closeout)])
    main_module._notify_daily(live=True, report=report, elapsed_seconds=1)
    assert sent[0][0] == f"第七史诗：每日任务{title_word}"
    assert "已完成" not in sent[0][0]


def test_world_boss_missing_count_is_not_a_successful_summary():
    report = DailyReport([DailyOutcome(
        "world_boss", "世界首领战", "resource", cycles=0, target_cycles=2,
        resource_reason="未确认「选择队伍」按钮可用，剩余次数未确认",
    )])
    assert "世界首领战 —(未完成)" in report.summary_line()
    assert "世界首领战 · 未完成" in report.result_lines()[1]
    assert "剩余次数未确认" in report.notification_text()
    assert "次数已用完" not in report.notification_text()
