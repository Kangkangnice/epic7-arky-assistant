"""The native task plan and run strip share the real desktop controls."""

import os

import pytest


_THEME_APPLIED = False
_SAVED_REPORT = "E7-20261210-1200-ABCD.zip"


@pytest.fixture
def desktop_window(tmp_path, monkeypatch, request):
    """每个用例一个干净窗口，但**主题只设一次、窗口用完即销毁**。

    ``apply_theme`` 会在 QApplication 级刷新样式和字体，只需设置一次。
    ``close()`` 不销毁控件；每个窗口须调用 ``deleteLater`` 并处理延迟删除事件。
    """

    global _THEME_APPLIED

    monkeypatch.setenv("QT_QPA_PLATFORM", os.environ.get("QT_QPA_PLATFORM") or "offscreen")
    pytest.importorskip("PySide6")
    pytest.importorskip("qfluentwidgets")
    from PySide6.QtCore import QCoreApplication, QEvent
    from PySide6.QtWidgets import QApplication

    from auto_game_unified.desktop.controller import DesktopController
    from auto_game_unified.desktop.worker import WorkerController
    from auto_game_unified.desktop_qt.app import QtDesktopWindow, apply_theme

    app = QApplication.instance() or QApplication([])
    if not _THEME_APPLIED:
        apply_theme(app)
        _THEME_APPLIED = True
    monkeypatch.setattr(QtDesktopWindow, "_ensure_consent", lambda self: None)
    monkeypatch.setattr(QtDesktopWindow, "_start_update_check", lambda self: None)
    if getattr(request, "param", None) == "restart-with-report":
        from zipfile import ZipFile

        from auto_game_unified.desktop import session

        reports = tmp_path / "reports"
        reports.mkdir()
        with ZipFile(reports / _SAVED_REPORT, "w") as saved:
            saved.writestr("metadata.json", '{"run": "A"}')
        session.save(
            session.session_path(tmp_path),
            session.SessionState(
                selection=("world_boss",),
                last_run=session.LastRun(
                    at="2026-12-10 12:00", summary="竞技场 ✓", report_name=_SAVED_REPORT,
                ),
            ),
        )
    elif getattr(request, "param", None) == "foreground-session":
        from auto_game_unified.desktop import session

        session.save(
            session.session_path(tmp_path),
            session.SessionState(backend="pc", pc_input_mode="foreground"),
        )
    worker = WorkerController(repo_parent=tmp_path, data_root=tmp_path)
    window = QtDesktopWindow(
        controller=DesktopController(worker=worker), worker=worker,
        data_root=tmp_path, template_root=tmp_path,
    )
    window.show()
    app.processEvents()
    try:
        yield window
    finally:
        window.close()
        window.deleteLater()
        QCoreApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)
        app.processEvents()


def _admit_backend(window, backend):
    """通过实际检测完成回调更新环境，不模拟已经取消的事前选择控件。"""
    from auto_game_unified.desktop.preflight import PreflightReport, PreflightStatus

    window._on_check_done((backend, PreflightReport(PreflightStatus.PASS, "检测通过")))


def test_card_list_and_selection_filter_share_the_actual_run_plan(desktop_window):
    window = desktop_window
    window._route_checks["arena"].click()
    window._route_checks["world_boss"].click()
    assert window.selection_summary.text() == "已选 2 项"
    assert tuple(window.controller.selection) == ("arena", "world_boss")
    assert window._route_orders["arena"].text() == "01"
    assert window._route_orders["world_boss"].text() == "02"
    window.layout_button.click()
    window.only_selected.click()
    assert window._route_tiles["arena"].isVisible()
    assert not window._route_tiles["sanctuary"].isVisible()
    window.clear_plan_button.click()
    assert window.selection_summary.text() == "已选 0 项"
    assert window.controller.plan() == ()


def test_selection_numbers_continue_across_groups(desktop_window):
    """序号按 controller 的全局勾选顺序，切分组不重排、不回 01。"""
    from auto_game_unified.desktop.catalog import grouped_routes

    window = desktop_window
    picked = []
    for group, _routes in grouped_routes():
        if len(picked) == 2:
            break
        window.route_tabs.widget(group).click()
        for route in _routes:
            box = window._route_checks[route.mode]
            if box.isEnabled():
                box.click()
                picked.append(route.mode)
                break
    assert len(picked) == 2
    assert tuple(window.controller.selection) == tuple(picked)
    window.route_tabs.widget(grouped_routes()[0][0]).click()
    for index, mode in enumerate(picked, start=1):
        assert window._route_orders[mode].text() == f"{index:02d}"
    assert window.selection_summary.text() == "已选 2 项"


def test_task_list_is_default_and_keeps_the_settings_column_aligned(desktop_window):
    from PySide6.QtCore import QPoint
    from PySide6.QtWidgets import QApplication, QLineEdit

    window = desktop_window
    window.resize(1180, 800)
    QApplication.processEvents()
    assert window.layout_button.text() == "卡片视图"
    settings_buttons = [window._route_option_buttons[mode] for mode in ("arena", "shop_refresh", "world_boss")]
    assert all(button.text() == "设置" for button in settings_buttons)
    assert len({button.mapTo(window, QPoint()).x() for button in settings_buttons}) == 1
    for mode in ("arena", "shop_refresh"):
        editor = window._route_spins[mode].findChild(QLineEdit)
        assert editor.width() >= 24
        assert editor.text().isdigit()
    window.layout_button.click()
    assert window.layout_button.text() == "列表视图"


def test_custom_cycle_fields_fit_four_digits_in_both_layouts(desktop_window):
    from PySide6.QtWidgets import QApplication, QLineEdit

    window = desktop_window
    for size in ((1180, 800), (860, 560)):
        window.resize(*size)
        QApplication.processEvents()
        for list_view in (True, False):
            window._set_route_view(list_view)
            QApplication.processEvents()
            for mode, spin in window._route_spins.items():
                assert spin.maximum() == 9999
                spin.setValue(9999)
                editor = spin.findChild(QLineEdit)
                assert editor.text() == "9999"
                assert editor.contentsRect().width() >= editor.fontMetrics().horizontalAdvance("9999") + 6
                assert window.controller.cycles[mode] == 9999
    assert "world_boss" not in window._route_spins
    assert "tower" not in window._route_spins


def test_log_has_two_independent_vertical_scroll_regions(desktop_window):
    from PySide6.QtWidgets import QApplication, QListWidgetItem

    window = desktop_window
    window.resize(860, 560)
    window.switchTo(window.log_page)
    for index in range(50):
        window.run_routes.addItem(QListWidgetItem(f"任务 {index}"))
        window._append_log(f"记录 {index}")
    QApplication.processEvents()
    result_bottom = window.run_routes.mapTo(window, window.run_routes.rect().bottomRight()).y()
    log_top = window.log_text.mapTo(window, window.log_text.rect().topLeft()).y()
    assert result_bottom < log_top
    result_bar, log_bar = window.run_routes.verticalScrollBar(), window.log_text.verticalScrollBar()
    assert result_bar.maximum() and log_bar.maximum()
    log_bar.setValue(0)
    result_bar.setValue(result_bar.maximum())
    assert log_bar.value() == 0


def test_community_disappears_from_the_pc_cards_list_details_and_plan(desktop_window):
    window = desktop_window
    card = window._route_tiles["community"]
    assert card.isVisible()
    assert window._route_checks["community"].accessibleName() == "社区签到（国服）"
    window._route_checks["community"].click()
    assert "社区签到（国服）" in window.detail_title.text()
    _admit_backend(window, "pc")
    assert not card.isVisible()
    assert "社区签到" not in window.detail_title.text()
    assert "社区签到" not in window.detail_body.text()
    assert window.selection_summary.text() == "已选 0 项"
    window._group_checks["每日"].click()
    assert "community" not in dict(window.controller.plan())
    assert window._group_checks["每日"].isChecked()
    window.layout_button.click()
    assert not card.isVisible()
    _admit_backend(window, "emulator")
    assert card.isVisible()
    assert not window._route_checks["community"].isChecked()
    # 切换后端时，隐藏过的路线详情会退回分组说明；分组说明不再罗列路线名。
    assert "每日 · 分组说明" in window.detail_title.text()
    assert "社区签到" not in window.detail_body.text()


def test_unavailable_selected_route_keeps_order_and_skip_reason(desktop_window):
    from auto_game_unified.desktop.catalog import route_by_name, unavailable_note

    window = desktop_window
    _admit_backend(window, "pc")
    window._group_checks["每日"].click()
    skipped = [mode for mode in window.controller.selection if unavailable_note(mode, "pc")]
    if not skipped:
        pytest.skip("当前每日分组已全部通过 PC 验收")
    for mode in skipped:
        index = window.controller.selection.index(mode) + 1
        marker = window._route_orders[mode]
        assert marker.text() == f"{index:02}!"
        assert "本次跳过" in marker.toolTip()
        assert unavailable_note(mode, "pc") in marker.toolTip()
        assert route_by_name(mode).count_text(window.controller.cycles[mode]) in marker.toolTip()
    window.layout_button.click()
    for mode in skipped:
        assert "!" in window._route_tile_controls[mode][1].caption.text()
    window.clear_plan_button.click()
    assert all(window._route_orders[mode].text() == "—" for mode in skipped)


def test_list_and_cards_use_the_same_parameter_cells_and_keep_plan_counts(desktop_window):
    from PySide6.QtWidgets import QApplication, QLabel
    from qfluentwidgets import SegmentedWidget

    window = desktop_window
    window.resize(1180, 800)
    QApplication.processEvents()
    for header in window._list_heads:
        assert "#" not in [label.text() for label in header.findChildren(QLabel)]
    for mode in ("arena", "shop_refresh", "world_boss"):
        checkbox = window._route_checks[mode]
        icon = window._route_tile_controls[mode][0]
        assert icon.x() - (checkbox.x() + checkbox.width()) <= 6

    window._route_checks["world_boss"].click()
    window._route_checks["shop_refresh"].click()
    window.findChild(SegmentedWidget).widget("按需").click()
    window._route_checks["side_story"].click()
    from auto_game_unified.desktop.catalog import route_by_name
    plan = window.controller.plan()
    assert [route_by_name(mode).count_text(count) for mode, count in plan] == ["固定 2 次", "只扫不刷新", "自动跑完"]
    for index, (mode, _) in enumerate(plan, 1):
        assert window._route_orders[mode].text() == f"{index:02}"
    assert window.selection_summary.text() == "已选 3 项"
    assert tuple(window.controller.plan())[:2] == (("world_boss", 2), ("shop_refresh", 0))
    assert "side_story" not in window._route_spins
    assert "world_boss" not in window._route_spins
    for _ in range(2):
        QApplication.processEvents()
        auto_labels = [window._route_tile_controls[mode][2] for mode in ("world_boss", "side_story")]
        assert all(label.text() == "自动执行" for label in auto_labels)
        assert auto_labels[0].styleSheet() == auto_labels[1].styleSheet()
        assert {label.size().toTuple() for label in auto_labels} == {(64, 24)}
        assert window._route_tile_controls["arena"][2].text() == "次"
        assert window._route_tile_controls["shop_refresh"][2].text() == "刷新"
        window.layout_button.click()


def test_penguin_name_matches_plan_details_results_and_old_saved_logs(desktop_window, monkeypatch):
    from auto_game_unified.desktop.worker import WorkerEvent
    from auto_game_unified.desktop_qt.route_options_dialog import RouteOptionsDialog

    window = desktop_window
    mode = "penguin_purchase"
    window._show_run_result("", "", "企鹅批量购买 · 完成 · 1 轮", 0)
    restored = window.run_routes.item(0).text()
    assert "企鹅购买" in restored and "企鹅批量购买" not in restored
    assert window._route_checks[mode].accessibleName() == "企鹅购买"
    window._route_checks[mode].click()
    assert "企鹅购买" in window._route_tile_controls[mode][1].caption.text()
    window._show_route_detail(mode)
    assert window.detail_title.text() == "企鹅购买"
    names = []
    monkeypatch.setitem(window.controller.options, mode, {})
    monkeypatch.setattr(RouteOptionsDialog, "exec", lambda dialog: names.append(dialog.windowTitle()))
    window._on_route_options_clicked(mode)
    assert "企鹅购买" in names[0]
    assert "企鹅批量购买" not in names[0]
    window._enter_floating_mode(((mode, "企鹅购买"),))
    assert "企鹅购买" in window.floating.status_text
    events = iter((
        WorkerEvent("started", "自动化已启动"),
        WorkerEvent("log", "企鹅购买开始"),
        WorkerEvent("log", "每日任务汇总：企鹅购买 ✓"),
        WorkerEvent("finished", "运行完成", 0),
    ))
    monkeypatch.setattr(window.worker, "drain_events", lambda: events)
    window._poll_worker()
    assert "企鹅购买" in window.run_routes.item(0).text()
    assert "企鹅购买开始" in window.log_text.toPlainText()
    window._show_run_result("", "每日任务汇总：企鹅批量购买 ✓", "")
    assert "企鹅购买" in window.result_text.text()
    assert "企鹅批量购买" not in window.result_text.text()


def test_finished_run_shows_one_row_per_route_and_puts_the_reason_on_top(desktop_window):
    window = desktop_window
    window._enter_floating_mode((("arena", "竞技场"), ("world_boss", "世界首领战")))
    details = "\n".join(
        (
            "亚卡",
            "等级 71",
            "任务 2 项 · 完成 1 项 · 失败 1 项 · 总用时 6分30秒",
            "竞技场 · 完成 · 10/10 轮 · 胜 7 / 负 3 · 4分20秒",
            "世界首领战 · 失败 · 0/2 轮 · 2分10秒 · 入口按钮连点 3 次仍无响应",
        )
    )

    window._show_run_result("2026-11-28 12:01", "竞技场 ✓ / 世界首领战 ✗", details, 1)

    # 一条路线一行，名称与状态都要落在行上；不再是一段话。
    assert window.run_routes.count() == 2
    assert "竞技场" in window.run_routes.item(0).text()
    assert "失败" in window.run_routes.item(1).text()
    # 统计口径闭合：完成 1 + 失败 1 = 2 项。
    metrics = window.result_metrics.text()
    assert "完成" in metrics and "失败" in metrics
    # 结论带直接给出第一处卡点，读者不用往下找。
    assert window.run_reason.text() == "世界首领战：入口按钮连点 3 次仍无响应"
    assert window.run_meta.text() == "总用时 6分30秒"
    assert window.run_meta.parent() is window.result_card
    # 解析成功时不该再出现整段文本。
    assert window.result_scroll.isHidden()


def test_resource_limited_and_natural_end_share_one_display_language(desktop_window, monkeypatch):
    """自然终点写「完成」、资源限制写「未完成」；统计列不再出现「无剩余内容」。"""

    from auto_game_unified.desktop.worker import WorkerEvent

    window = desktop_window
    window._enter_floating_mode((("world_boss", "世界首领战"), ("shop_refresh", "刷书签")))
    events = iter((
        WorkerEvent("started", "自动化已启动"),
        WorkerEvent(
            "log",
            "每日任务汇总：世界首领战 —(未完成)[挑战券不足] / 刷书签 ✓",
        ),
        WorkerEvent("finished", "已达资源或次数边界", 2),
    ))
    monkeypatch.setattr(window.worker, "drain_events", lambda: events)
    window._poll_worker()

    texts = [
        window.run_routes.item(index).text()
        for index in range(window.run_routes.count())
    ]
    assert any("未完成" in text for text in texts)
    assert any("完成" in text and "未完成" not in text for text in texts)
    metrics = window.result_metrics.text()
    assert "未完成" in metrics and "完成" in metrics
    assert "无剩余内容" not in metrics



def test_purchase_pending_worker_result_survives_restore(desktop_window, monkeypatch):
    from auto_game_unified.desktop import session
    from auto_game_unified.desktop.worker import WorkerEvent

    window = desktop_window
    reason = "已提交友情点数购买，尚未见同一行额度扣减"
    window._enter_floating_mode((("arena", "竞技场"), ("world_boss", "世界首领战")))
    output = (
        "每日任务进度：arena purchase_pending",
        "每日任务汇总：竞技场 —(待确认) ｜ 已中止：购买回执未明",
        f"每日任务结果：竞技场 · 待确认 · 1秒 · {reason}",
    )
    window.worker._recent_output.extend(output)
    events = [WorkerEvent("log", line) for line in output]
    events.append(WorkerEvent("finished", "运行有未确认结果", 1))
    monkeypatch.setattr(window.worker, "drain_events", lambda: iter(events))
    window._poll_worker()

    assert window.floating.outcome == "awaiting_confirmation"
    assert "待确认" in window.run_title.text()
    assert "待确认" in window.run_routes.item(0).text()
    assert "未执行" in window.run_routes.item(1).text()
    assert "失败" not in window.result_metrics.text()
    assert reason in window.run_reason.text()

    saved = session.load(window._session_path).last_run
    assert saved.exit_code == 1
    window.floating.start_run(())
    window._show_run_result(saved.at, saved.summary, saved.details, saved.exit_code)
    assert "待确认" in window.run_title.text()
    assert reason in window.run_reason.text()


def test_legacy_result_words_are_normalized_on_restore(desktop_window):
    """旧存档里的「无剩余内容」按当前口径读成「未完成」，统计与明细一致。"""

    window = desktop_window
    window._show_run_result(
        "",
        "",
        "任务 2 项 · 完成 1 项 · 无剩余内容 1 项 · 总用时 2分00秒\n"
        "世界首领战 · 完成 · 2/2 轮\n"
        "刷书签 · 无剩余内容 · 1/1 轮 · 42秒",
        2,
    )

    texts = [
        window.run_routes.item(index).text()
        for index in range(window.run_routes.count())
    ]
    assert any("未完成" in text for text in texts)
    assert not any("无剩余内容" in text for text in texts)
    metrics = window.result_metrics.text()
    assert "未完成" in metrics and "完成" in metrics
    assert "无剩余内容" not in metrics


def test_finished_run_keeps_the_log_open_unless_user_collapses_it(desktop_window):
    window = desktop_window
    assert not window.log_text.isHidden()
    window._show_run_result(
        "2026-11-28 12:01", "竞技场 ✓", "竞技场 · 完成 · 1/1 轮 · 4分20秒", 0
    )
    assert window._log_expanded is True
    assert not window.log_text.isHidden()
    assert window.log_toggle_button.text() == "收起"
    window._set_log_expanded(False)
    assert window.log_text.isHidden()
    window._set_log_expanded(True)
    assert window._log_expanded is True
    assert not window.log_text.isHidden()
    assert window.log_toggle_button.text() == "收起"


def test_single_diagnostic_button_in_verdict_card(desktop_window):
    window = desktop_window
    archive = window.data_root / "reports" / "E7-20261128-1201-9D38.zip"
    archive.parent.mkdir(exist_ok=True)
    archive.touch()
    window.worker.latest_report = archive
    window._show_report_card(str(archive))
    assert window.export_button.text() == "查看诊断包"
    assert window.export_button.parent() is window.verdict_panel
    from PySide6.QtWidgets import QPushButton
    assert type(window.export_button) is QPushButton
    assert not window.export_button.icon().isNull()
    assert window.export_button.iconSize().toTuple() == (18, 18)
    assert window.export_button.toolTip() == str(archive)
    assert not hasattr(window, "report_strip")
    archive.unlink()
    window._refresh_diagnostic_button()
    assert window.export_button.text() == "导出环境诊断"


def test_worker_finishing_keeps_the_strip_until_user_restores_log(desktop_window, monkeypatch):
    from PySide6.QtWidgets import QTextEdit

    from auto_game_unified.desktop.worker import WorkerEvent

    window = desktop_window
    window._enter_floating_mode((("arena", "竞技场"),))
    assert window.floating.panel.isVisible() and not window.isVisible()
    events = iter((
        WorkerEvent("log", "每日任务汇总：竞技场 ✓"),
        WorkerEvent("finished", "运行完成", 0),
    ))
    monkeypatch.setattr(window.worker, "drain_events", lambda: events)
    window._poll_worker()
    assert window.floating.panel.isVisible() and not window.isVisible()
    text = window.floating.panel.findChild(QTextEdit, "runStripLogText")
    rows = text.toPlainText().splitlines()
    assert sum("每日任务汇总：竞技场" in row for row in rows) == 1
    assert any("运行结束（退出码 0）" in row for row in rows)
    window.floating.open_main_requested.emit()
    assert window.isVisible() and not window.floating.panel.isVisible()
    assert window.stackedWidget.currentWidget() is window.log_page


def test_task_actions_fit_the_compact_window_after_one_resize(desktop_window):
    from PySide6.QtTest import QTest

    window = desktop_window
    window.resize(1440, 900)
    QTest.qWait(40)
    window.resize(860, 560)
    QTest.qWait(40)
    assert window.size().toTuple() == (860, 560)
    assert window.task_banner.isVisible()
    assert window.task_banner.height() == 56
    assert window.environment_panel.height() == 44
    assert window.task_actions_panel.height() == 76
    assert window.start_button.mapTo(window, window.start_button.rect().bottomRight()).y() < 560


@pytest.mark.parametrize("size", ((860, 560), (1180, 800), (1920, 1080)))
def test_group_changes_do_not_move_the_task_panels_or_footer(desktop_window, size):
    from PySide6.QtCore import QPoint, QRect
    from PySide6.QtWidgets import QApplication

    window = desktop_window
    window.resize(*size)
    QApplication.processEvents()

    def bounds(widget):
        return QRect(widget.mapTo(window, QPoint()), widget.size())

    panels = (window.route_panel, window.detail_panel, window.start_button, window.stop_button)
    expected = [bounds(widget) for widget in panels]
    assert expected[0].height() == expected[1].height()
    for group in ("每日", "按需", "赛季", "单独"):
        window.route_tabs.widget(group).click()
        QApplication.processEvents()
        assert [bounds(widget) for widget in panels] == expected
    window._route_checks["activity_story"].click()
    QApplication.processEvents()
    assert tuple(window.controller.selection) == ("activity_story",)
    assert window._route_orders["activity_story"].text() == "01"
    assert [bounds(widget) for widget in panels] == expected
    window.only_selected.click()
    QApplication.processEvents()
    assert [bounds(widget) for widget in panels] == expected


def test_capture_v3_layout_evidence(desktop_window, tmp_path):
    """Capture the real widgets, never game frames or synthetic UI mockups.

    Optional ARKY_UI_SCREENSHOT_DIR copies evidence into a caller-selected
    folder. Normal test runs keep images under pytest's temporary directory.
    """
    from pathlib import Path

    from PySide6.QtTest import QTest
    from PySide6.QtWidgets import QApplication

    window = desktop_window
    output = Path(os.environ.get("ARKY_UI_SCREENSHOT_DIR") or str(tmp_path / "ui-v3"))
    output.mkdir(parents=True, exist_ok=True)

    def capture(widget, name, expect=None):
        QApplication.processEvents()
        QTest.qWait(40)
        image = widget.grab()
        assert not image.isNull(), name
        if expect is not None:
            actual = (widget.width(), widget.height())
            assert actual == expect, (
                f"{name}: 证据名写 {expect[0]}x{expect[1]}，实际控件 {actual[0]}x{actual[1]}"
            )
        assert image.save(str(output / f"{name}.png")), name

    def size_exactly(width, height):
        # 固定窗口尺寸，确保截图文件名与实际控件尺寸一致。
        window.setFixedSize(width, height)

    window._route_checks["arena"].click()
    window._route_checks["shop_refresh"].click()
    window._route_checks["world_boss"].click()
    for width, height in ((860, 560), (1180, 800), (1920, 1080)):
        size_exactly(width, height)
        for group, slug in (("每日", "daily"), ("按需", "ondemand"),
                            ("赛季", "season"), ("单独", "solo")):
            window.route_tabs.widget(group).click()
            capture(window, f"task-{width}x{height}-{slug}", (width, height))
        window.route_tabs.widget("每日").click()
        window._show_route_detail("shop_refresh")
        capture(window, f"task-{width}x{height}-detail", (width, height))

    size_exactly(1180, 800)
    window.switchTo(window.log_page)
    capture(window, "run-log", (1180, 800))
    from PySide6.QtWidgets import QWidget

    tools_page = window.findChild(QWidget, "toolsView")
    assert tools_page is not None
    window.switchTo(tools_page)
    capture(window, "tools", (1180, 800))
    window.setMinimumSize(860, 560)
    window.setMaximumSize(16777215, 16777215)
    window._open_autoclicker()
    dialog = window._autoclicker_dialog
    try:
        capture(dialog, "autoclicker-dialog")
    finally:
        dialog.close()


def test_result_rows_wrap_long_display_text(desktop_window):
    from PySide6.QtWidgets import QListWidgetItem

    window = desktop_window
    window.resize(860, 560)
    window.switchTo(window.log_page)
    widget = window.run_routes
    item = QListWidgetItem("任务名称和运行结果应在格子内完整换行显示。" * 7)
    widget.addItem(item)
    widget.doItemsLayout()
    assert widget.wordWrap()
    assert widget.visualItemRect(item).height() > widget.fontMetrics().height() * 2


def test_environment_bar_is_one_line_and_preserves_failure_hint(desktop_window, monkeypatch):
    from PySide6.QtCore import QPoint, QRect
    from PySide6.QtWidgets import QApplication

    window = desktop_window
    window.resize(860, 560)
    window._set_environment_status("error", "运行环境复检失败", "完整失败原因")
    QApplication.processEvents()
    panel = window.environment_panel
    controls = (window.backend_label, window.status_icon, window.status_label,
                window.check_button, window.hint_label)
    rects = [QRect(w.mapTo(panel, QPoint()), w.size()) for w in controls]
    assert panel.height() == 44
    assert not hasattr(window, "adb_settings_button")
    assert not hasattr(window, "backend_combo")
    assert window.backend_label.text() == "自动识别"
    assert not window.hint_label.icon().isNull()
    assert window.hint_label.width() >= 32
    assert window.hint_label.iconSize().width() >= 18
    assert window.hint_label.accessibleName()
    assert not window.status_label.wordWrap()
    assert window.status_label.toolTip() == "完整失败原因"
    assert all(panel.rect().contains(rect) for rect in rects)
    assert max(r.top() for r in rects) <= min(r.bottom() for r in rects)
    assert all(a.right() < b.left() for a, b in zip(rects, rects[1:], strict=False))
    notifications = []
    monkeypatch.setattr(window, "_notify", lambda *args: notifications.append(args))
    window.hint_label.click()
    assert "完整失败原因" in notifications[-1][2]
    assert window.hint_label.toolTip() in notifications[-1][2]


def test_tool_dialog_is_single_modeless_instance_and_cancels_pick_on_close(desktop_window, monkeypatch):
    from PySide6.QtWidgets import QApplication

    window = desktop_window
    stop_calls = []
    monkeypatch.setattr(window.autoclicker, "stop", lambda: stop_calls.append(True))
    window._open_autoclicker()
    dialog = window._autoclicker_dialog
    window._open_autoclicker()
    assert window._autoclicker_dialog is dialog
    assert dialog.isVisible() and not dialog.isModal()
    QApplication.processEvents()
    pick = dialog.tool.pick_button
    assert pick.height() >= 32
    assert dialog.tool.y_spin.geometry().bottom() < pick.y()
    dialog.tool.target_mode.setCurrentIndex(1)  # Explicit legacy foreground mode.
    dialog.tool._begin_pick()
    assert dialog.tool._pick_timer.isActive()
    dialog.close()
    QApplication.processEvents()
    assert stop_calls
    assert not dialog.tool._pick_timer.isActive()
    assert dialog.tool._countdown == 0
    assert not dialog.isVisible()


def test_log_progress_counts_failures_but_keeps_the_route_result(desktop_window):
    window = desktop_window
    window._enter_floating_mode((("arena", "竞技场"), ("sanctuary", "圣域收菜")))
    window.floating.note_line("每日任务进度：arena failed")
    assert window.run_progress_bar.value() == 50
    assert "已处理 1 / 2" in window.run_count.text()
    assert "失败" in window.run_routes.item(0).text()


def test_verified_plan_starts_without_a_second_dialog(desktop_window, monkeypatch):
    from qfluentwidgets import MessageBox

    from auto_game_unified.desktop.preflight import PreflightReport, PreflightStatus

    window = desktop_window
    window._route_checks["arena"].click()
    requests = []
    monkeypatch.setattr(MessageBox, "exec", lambda _box: pytest.fail("unexpected second confirmation"))
    monkeypatch.setattr(window.worker, "start", requests.append)
    window._on_start_done(PreflightReport(PreflightStatus.PASS, "检测通过"), None)
    assert requests[0].modes == ("arena",)
    assert window.floating.panel.isVisible() and not window.isVisible()


def test_preflight_keeps_the_autoclicker_and_worker_exclusive(desktop_window, monkeypatch):
    from auto_game_unified.desktop.preflight import PreflightReport, PreflightStatus

    window = desktop_window
    window._route_checks["arena"].click()
    monkeypatch.setattr(type(window.autoclicker), "running", property(lambda _clicker: True))
    monkeypatch.setattr(window.worker, "start", lambda _request: pytest.fail("worker must stay idle"))

    window._checking = True
    assert window._autoclick_block_reason()
    window._on_start_done(PreflightReport(PreflightStatus.PASS, "检测通过"), None)
    assert not window._checking and window.isVisible()


def test_pc_mode_option_is_gone_and_ui_stays_background(desktop_window):
    from PySide6.QtWidgets import QWidget

    window = desktop_window
    assert not any(widget.accessibleName() == "前台模式" for widget in window.findChildren(QWidget))
    assert not hasattr(window, "foreground_check")
    _admit_backend(window, "pc")
    assert window.controller.pc_input_mode == "background"


@pytest.mark.parametrize("desktop_window", ["foreground-session"], indirect=True)
def test_saved_foreground_mode_is_ignored_by_ui(desktop_window):
    window = desktop_window
    assert window.controller.selected_backend == "pc"
    assert window.controller.pc_input_mode == "background"
    assert window.backend_label.text() == "自动识别"


def test_task_environment_uses_simple_select_all(desktop_window):
    from PySide6.QtWidgets import QWidget

    window = desktop_window
    assert not any(widget.accessibleName() == "不占用前台" for widget in window.findChildren(QWidget))
    assert {box.text() for box in window._group_checks.values()} == {"全选"}
    _admit_backend(window, "pc")
    assert "以管理员身份启动本助手" not in window.hint_label.toolTip()


def test_opted_in_shutdown_is_visible_on_strip_and_can_be_cancelled_from_logs(desktop_window, monkeypatch):
    from PySide6.QtWidgets import QLabel

    window = desktop_window
    window._enter_floating_mode((("arena", "竞技场"),))
    window.floating.finish(1)
    # No actual shutdown commands are executed in the UI regression.
    def schedule():
        window.shutdown.scheduled = True
        return True

    def cancel():
        window.shutdown.scheduled = False
        return True

    monkeypatch.setattr(window.shutdown, "schedule", schedule)
    monkeypatch.setattr(window.shutdown, "cancel", cancel)
    window._schedule_shutdown_now()
    assert "关机" in window.floating.status_text
    title = window.floating.panel.findChild(QLabel, "runStripTitle")
    assert "关机" in title.text()
    window._return_to_main_window()
    assert window.log_cancel_shutdown_button.isVisible()
    window.log_cancel_shutdown_button.click()
    assert not window.shutdown.scheduled
    assert not window.log_cancel_shutdown_button.isVisible()


def test_offline_routes_are_absent_from_task_center(desktop_window):
    window = desktop_window
    for mode in ("survivor", "story_star"):
        assert mode not in window._route_checks
        assert mode not in window._route_tile_controls
        assert mode not in window._route_option_buttons
    window.route_tabs.widget("按需").click()
    assert "story_star" not in window._route_checks
    window.route_tabs.widget("单独").click()
    assert "survivor" not in window._route_checks


def test_arena_options_are_grouped_and_npc_greys_player_preferences(desktop_window):
    from auto_game_unified.desktop_qt.route_options_dialog import RouteOptionsDialog

    dialog = RouteOptionsDialog(desktop_window, "arena", "竞技场", {}, lambda *_: None)
    source = dialog._controls["opponent_source"]
    try:
        assert tuple(option.key for option in dialog._options) == (
            "weekly_reward", "opponent_source", "quick_battle",
            "opponent_preference", "hero_blacklist", "hero_whitelist",
            "hero_list_conflict",
            "refresh_mode", "max_gold_refreshes",
        )
        assert [option.group for option in dialog._options] == (
            ["基础设置"] * 3 + ["玩家对战偏好"] * 4 + ["资源设置"] * 2
        )

        source.setCurrentIndex(source.findData("npc"))
        # NPC 模式下玩家偏好只置灰、不隐藏，已保存名单保留。
        for key in (
            "opponent_preference", "hero_blacklist", "hero_whitelist",
            "hero_list_conflict",
        ):
            assert not dialog._rows[key].isHidden(), key
            assert not dialog._rows[key].isEnabled(), key
        for key in (
            "weekly_reward", "opponent_source", "quick_battle",
            "refresh_mode",
        ):
            assert dialog._rows[key].isEnabled(), key
        # 资源默认仅免费刷新，次数上限仍置灰；天空石购旗不再展示。
        assert not dialog._rows["max_gold_refreshes"].isEnabled()
        assert dialog._controls["max_gold_refreshes"].maximum() == 30
        assert "ticket_mode" not in dialog._controls
        assert "max_skystone_purchases" not in dialog._controls
        assert dialog._player_pref_note is not None
        assert not dialog._player_pref_note.isHidden()

        source.setCurrentIndex(source.findData("player"))
        for key in (
            "opponent_preference", "hero_blacklist", "hero_whitelist",
            "hero_list_conflict",
        ):
            assert dialog._rows[key].isEnabled(), key
        assert dialog._player_pref_note.isHidden()
    finally:
        dialog.close()


def test_retired_skystone_legacy_settings_require_explicit_currency_change(desktop_window):
    from auto_game_unified.desktop_qt.route_options_dialog import RouteOptionsDialog
    from auto_game_unified.games.epic7.route_options import clean

    dialog = RouteOptionsDialog(desktop_window, "arena", "竞技场",
                                {"ticket_mode": "skystone", "max_skystone_purchases": 10}, lambda *_: None)
    try:
        assert "max_skystone_purchases" not in dialog._controls
        ticket = dialog._controls["ticket_mode"]
        assert ticket.currentData() == "skystone"
        assert "max_skystone_purchases" not in clean("arena", dialog._collect())
        assert clean("arena", dialog._collect())["ticket_mode"] == "skystone"
        ticket.setCurrentIndex(ticket.findData("friendship"))
        assert clean("arena", dialog._collect())["ticket_mode"] == "friendship"
    finally:
        dialog.close()


def test_arena_npc_switch_keeps_saved_hero_lists(desktop_window):
    from auto_game_unified.desktop_qt.route_options_dialog import RouteOptionsDialog

    dialog = RouteOptionsDialog(
        desktop_window, "arena", "竞技场",
        {"hero_blacklist": ["拉斯"], "hero_whitelist": ["迪埃妮"]},
        lambda *_: None,
    )
    source = dialog._controls["opponent_source"]
    try:
        source.setCurrentIndex(source.findData("npc"))
        assert dialog._roster_values["hero_blacklist"] == ["拉斯"]
        assert dialog._roster_values["hero_whitelist"] == ["迪埃妮"]
        source.setCurrentIndex(source.findData("player"))
        assert dialog._roster_values["hero_blacklist"] == ["拉斯"]
        assert dialog._roster_values["hero_whitelist"] == ["迪埃妮"]
        assert dialog._collect()["hero_blacklist"] == ["拉斯"]
        assert dialog._collect()["hero_whitelist"] == ["迪埃妮"]
    finally:
        dialog.close()


def test_switch_options_grey_their_dependent_limit_rows(desktop_window):
    from auto_game_unified.desktop_qt.route_options_dialog import RouteOptionsDialog

    arena = RouteOptionsDialog(desktop_window, "arena", "竞技场", {}, lambda *_: None)
    story = RouteOptionsDialog(desktop_window, "story", "主线", {}, lambda *_: None)
    shop = RouteOptionsDialog(desktop_window, "shop_refresh", "刷书签", {}, lambda *_: None)
    try:
        refresh = arena._controls["refresh_mode"]
        assert not arena._rows["max_gold_refreshes"].isEnabled()
        refresh.setCurrentIndex(refresh.findData("gold"))
        assert arena._rows["max_gold_refreshes"].isEnabled()
        refresh.setCurrentIndex(refresh.findData("free"))
        assert not arena._rows["max_gold_refreshes"].isEnabled()

        stamina = story._controls["stamina_enabled"]
        assert story._rows["stamina_limit"].isEnabled()
        stamina.setCurrentIndex(stamina.findData("no"))
        assert not story._rows["stamina_limit"].isEnabled()
        stamina.setCurrentIndex(stamina.findData("yes"))
        assert story._rows["stamina_limit"].isEnabled()

        friendship = shop._controls["friendship_enabled"]
        friendship.setCurrentIndex(friendship.findData("no"))
        assert not shop._rows["friendship_limit"].isEnabled()
        friendship.setCurrentIndex(friendship.findData("yes"))
        assert shop._rows["friendship_limit"].isEnabled()
    finally:
        arena.close()
        story.close()
        shop.close()


def test_usage_detail_is_default_and_can_be_returned_to(desktop_window):
    window = desktop_window
    assert window.detail_title.text() == "任务使用说明"
    usage = window.detail_body.text()
    assert "世界首领战等使用游戏自身自动编队功能的特殊任务除外" in usage
    assert "<b>运行期间不要手动操作游戏；模拟器窗口可最小化，PC 游戏窗口不要最小化</b>" in usage
    assert "**" not in usage

    window._show_route_detail("hero_synthesis")
    detail = window.detail_body.text()
    assert "<b>英雄合成及传送不可撤销</b>" in detail
    assert "**" not in detail

    window.usage_button.click()
    assert window.detail_title.text() == "任务使用说明"


def test_standalone_group_emphasises_its_rule(desktop_window):
    window = desktop_window
    window._show_group_detail("单独")
    text = window.detail_body.text()
    assert "<b>每次仅可运行一项任务，不可与其他任务组合执行</b>" in text
    assert "**" not in text


def test_selecting_activity_story_marks_the_standalone_group(desktop_window):
    window = desktop_window
    window._route_checks["activity_story"].click()
    assert window.controller.selection == ["activity_story"]
    # 单独组可选的有「重复刷图」「活动剧情」「铁匠之路」三条。
    assert window.route_tabs.widget("单独").text() == "单独 1/3"
    # 只选了一条 ⇒ 组全选框不勾（全勾才勾）。
    assert not window._group_checks["单独"].isChecked()


def test_stamina_limit_zero_shows_unlimited_hint(desktop_window):
    from auto_game_unified.desktop_qt.route_options_dialog import RouteOptionsDialog

    dialog = RouteOptionsDialog(desktop_window, "story", "主线", {}, lambda *_: None)
    note = dialog._dynamic_notes["stamina_limit"]
    try:
        assert not note.isHidden()
        assert note.text() == "当前不限生命之叶使用数量"

        enabled = dialog._controls["stamina_enabled"]
        enabled.setCurrentIndex(enabled.findData("no"))
        assert note.isHidden()
        enabled.setCurrentIndex(enabled.findData("yes"))

        limit = dialog._controls["stamina_limit"]
        limit.setValue(3)
        assert note.isHidden()
        limit.setValue(0)
        assert not note.isHidden()
    finally:
        dialog.close()


def test_craft_tidy_warning_follows_the_selected_mode(desktop_window):
    from auto_game_unified.desktop_qt.route_options_dialog import RouteOptionsDialog

    dialog = RouteOptionsDialog(
        desktop_window, "craft_equipment", "装备制作", {}, lambda *_: None
    )
    note = dialog._dynamic_notes["tidy"]
    tidy = dialog._controls["tidy"]
    try:
        assert note.text() == "制作完成的装备将保留在背包中。"
        tidy.setCurrentIndex(tidy.findData("sell"))
        assert "出售操作不可撤销" in note.text()
        tidy.setCurrentIndex(tidy.findData("extract"))
        assert "萃取操作不可撤销" in note.text()
        tidy.setCurrentIndex(tidy.findData("none"))
        assert note.text() == "制作完成的装备将保留在背包中。"
    finally:
        dialog.close()


def test_tower_shows_auto_execute_without_cycle_field(desktop_window):
    window = desktop_window
    assert "tower" not in window._route_spins
    assert window._route_tile_controls["tower"][2].text() == "自动执行"
    window._route_checks["tower"].click()
    assert window.controller.plan() == (("tower", 25),)

def test_about_revisiting_consent_keeps_existing_record(desktop_window, monkeypatch):
    from auto_game_unified.desktop.onboarding import has_consent

    window = desktop_window
    path = window.data_root
    monkeypatch.setattr("auto_game_unified.desktop_qt.app.prompt_consent", lambda parent: True)
    window._show_consent()
    assert window.consented
    assert has_consent(path)
    monkeypatch.setattr("auto_game_unified.desktop_qt.app.prompt_consent", lambda parent: False)
    window._show_consent()
    assert window.consented
    assert has_consent(path)


@pytest.mark.parametrize("exception", [False, True])
def test_blocked_detection_clears_previous_pass(desktop_window, monkeypatch, exception):
    from auto_game_unified.desktop.preflight import PreflightReport, PreflightStatus

    window = desktop_window
    notifications = []
    monkeypatch.setattr(window, "_notify", lambda *args: notifications.append(args))
    window.consented = True
    window._route_checks["arena"].click()
    window._on_check_done(PreflightReport(PreflightStatus.PASS, "通过"))
    assert window.controller.can_start
    reason = "检测到多个正在运行第七史诗的模拟器实例"
    result = RuntimeError(reason) if exception else PreflightReport(PreflightStatus.BLOCK, reason)
    window._on_check_done(result)
    assert notifications[-1][0] == "error"
    assert "失败" in window.status_label.text()
    assert not window.controller.can_start
    assert not window.start_button.isEnabled()
    log = (window.data_root / "runtime_logs" / "desktop_preflight.log").read_text(encoding="utf-8")
    assert "环境检测通过：通过" in log
    assert f"环境检测阻止：{reason}" in log


def test_auto_detected_pc_updates_selected_backend(desktop_window):
    from auto_game_unified.desktop.preflight import PreflightReport, PreflightStatus

    window = desktop_window
    window._on_check_done(("pc", PreflightReport(PreflightStatus.PASS, "ok")))
    assert window.backend_label.text() == "PC 客户端"
    assert window.controller.selected_backend == "pc"
    assert window.controller.preflight_report.can_start


def test_overseas_emulator_greys_out_and_unchecks_community(desktop_window):
    """检测到外服后：社区签到取消勾选、置灰，并给出仅国服提供的说明。"""
    from auto_game_unified.desktop.preflight import PreflightReport, PreflightStatus

    window = desktop_window
    window.consented = True
    window._route_checks["community"].click()
    assert "community" in window.controller.selection

    window._on_check_done(
        PreflightReport(
            PreflightStatus.PASS,
            "模拟器和截图检查通过",
            emulator_package="com.stove.epic7.google",
        )
    )

    assert "community" not in window.controller.selection
    assert not window._route_checks["community"].isChecked()
    assert not window._route_checks["community"].isEnabled()
    assert "国服" in window._route_checks["community"].toolTip()
    assert window._route_checks["arena"].isEnabled()


def test_start_recheck_distinguishes_environment_and_task_failures(desktop_window, monkeypatch):
    from auto_game_unified.desktop.preflight import PreflightReport, PreflightStatus

    window = desktop_window
    window.consented = True
    window._route_checks["arena"].click()
    notifications = []
    monkeypatch.setattr(window, "_notify", lambda *args: notifications.append(args))
    passed = PreflightReport(PreflightStatus.PASS, "通过")
    window._on_start_done(passed, RuntimeError("竞技场：缺少模板"))
    assert window.start_button.isEnabled()
    assert notifications[-1][1] == "任务检查失败"

    window._on_start_done(None, RuntimeError("模拟器窗口截图调用失败"))
    assert not window.start_button.isEnabled()
    assert notifications[-1][1] == "运行环境复检失败"
    assert "未最小化" in window.status_label.toolTip()
    log = (window.data_root / "runtime_logs" / "desktop_preflight.log").read_text(encoding="utf-8")
    assert "运行环境复检通过：通过" in log
    assert "任务检查失败：竞技场：缺少模板" in log
    assert "运行环境复检阻止：模拟器窗口截图调用失败" in log


def test_exports_pc_environment_failure_without_selecting_a_route(desktop_window, monkeypatch):
    from zipfile import ZipFile

    window = desktop_window
    monkeypatch.setattr(window, "_notify", lambda *_: None)
    window.controller.select_backend("pc")
    reason = "PC 游戏处于全屏模式"
    window._on_check_done(RuntimeError(reason))

    assert not window.controller.selection
    assert not window.start_button.isEnabled()
    assert "窗口模式" in window.status_label.toolTip()
    assert reason in window.log_text.toPlainText()
    assert not window.export_button.isVisible()
    window.switchTo(window.log_page)
    assert window.export_button.isVisible()
    window.export_button.click()

    archive_path, = (window.data_root / "reports").glob("*.zip")
    assert not list((window.data_root / "diagnostics").glob("*.zip"))
    with ZipFile(archive_path) as archive:
        assert f"后端=pc 环境检测阻止：{reason}" in archive.read(
            "logs/desktop_preflight.log"
        ).decode("utf-8")
        assert all(not name.startswith("diagnostics/") for name in archive.namelist())


def test_saves_report_identity_from_finished_run_instead_of_next_worker(desktop_window):
    from auto_game_unified.desktop import session

    window = desktop_window
    reports = window.data_root / "reports"
    window.worker.latest_report = reports / "E7-20261210-1300-FFFF.zip"
    window._save_last_run(
        0, output=("每日任务汇总：竞技场 ✓",), report=reports / _SAVED_REPORT,
    )
    last = session.load(window._session_path).last_run
    assert last.summary == "竞技场 ✓"
    assert last.report_name == _SAVED_REPORT


@pytest.mark.parametrize("desktop_window", ["restart-with-report"], indirect=True)
def test_exports_the_saved_run_not_the_current_selection(desktop_window, monkeypatch):
    from zipfile import ZipFile

    from auto_game_unified.desktop import session
    from auto_game_unified.desktop.worker import WorkerController
    from auto_game_unified.desktop_qt import app

    window = desktop_window
    reports = window.data_root / "reports"
    archive = reports / _SAVED_REPORT
    notices = []
    monkeypatch.setattr(window, "_notify", lambda *args: notices.append(args))
    selected = []
    monkeypatch.setattr(app.QtDesktopWindow, "_select_report_file",
                        staticmethod(lambda path: selected.append(path) or True))
    assert tuple(window.controller.selection) == ("world_boss",)
    assert window.worker.latest_report is None

    window._on_export_clicked()
    assert notices[-1] == ("success", "运行诊断包", str(archive))
    assert list(reports.glob("*.zip")) == [archive]
    assert selected == [archive]

    archive.unlink()
    window._on_export_clicked()
    assert "不含运行现场" in notices[-1][1]
    assert len(selected) == 2 and str(selected[-1]) == notices[-1][2]
    assert selected[-1].is_file()
    with ZipFile(notices[-1][2]) as fallback:
        assert '"mode": null' in fallback.read("metadata.json").decode()
        assert all("world_boss" not in name for name in fallback.namelist())

    before = list(reports.glob("*.zip"))
    with monkeypatch.context() as active:
        active.setattr(WorkerController, "running", property(lambda _self: True))
        window._on_export_clicked()
    assert notices[-1][1] == "本次运行尚未结束"
    assert list(reports.glob("*.zip")) == before

    with monkeypatch.context() as finalizing:
        finalizing.setattr(WorkerController, "finalizing", property(lambda _self: True))
        window._on_export_clicked()
    assert notices[-1][1] == "本次运行正在收尾"
    assert list(reports.glob("*.zip")) == before

    window._on_check_done(RuntimeError("窗口不可用"))
    assert session.load(window._session_path).last_run.report_name is None


def test_environment_export_location_failure_preserves_zip(desktop_window, monkeypatch):
    from zipfile import ZipFile
    from auto_game_unified.desktop_qt import app

    window = desktop_window
    selected, notices = [], []
    monkeypatch.setattr(window, "_notify", lambda *args: notices.append(args))
    monkeypatch.setattr(app.QtDesktopWindow, "_select_report_file",
                        staticmethod(lambda path: selected.append(path) or False))

    window._on_export_clicked()

    assert len(selected) == 1 and selected[0].is_file()
    assert notices[-1] == ("warning", "环境诊断已导出，文件定位失败", str(selected[0]))
    with ZipFile(selected[0]) as archive:
        assert '"mode": null' in archive.read("metadata.json").decode()


def test_environment_export_failure_does_not_open_file(desktop_window, monkeypatch):
    from auto_game_unified.desktop_qt import app

    window = desktop_window
    selected, notices = [], []
    monkeypatch.setattr(window, "_notify", lambda *args: notices.append(args))
    monkeypatch.setattr(app.QtDesktopWindow, "_select_report_file",
                        staticmethod(lambda path: selected.append(path) or True))

    def fail(*args, **kwargs):
        raise OSError("导出测试失败")

    monkeypatch.setattr(app, "export_diagnostics", fail)
    window._on_export_clicked()
    assert not selected
    assert notices[-1] == ("error", "导出失败", "导出测试失败")


@pytest.mark.parametrize("desktop_window", ["restart-with-report"], indirect=True)
@pytest.mark.parametrize("phase", ["packaging", "finished-queued", "no-report"])
def test_close_preserves_the_new_run_export(desktop_window, monkeypatch, phase):
    from zipfile import ZipFile

    from auto_game_unified.desktop import session
    from auto_game_unified.desktop.controller import DesktopController
    from auto_game_unified.desktop.worker import WorkerController, WorkerEvent
    from auto_game_unified.desktop_qt import app

    window = desktop_window
    worker = window.worker
    window._poll_timer.stop()
    packaging = phase == "packaging"
    monkeypatch.setattr(WorkerController, "finalizing", property(lambda _: packaging))
    monkeypatch.setattr(window, "_notify", lambda *_: None)
    worker._events.put(WorkerEvent("started", "自动化已启动"))
    window._poll_worker()
    assert session.load(window._session_path).last_run.report_name == _SAVED_REPORT

    if packaging:
        assert not window.close()
        assert window.isVisible()
        assert not window.start_button.isEnabled()
        preflight_results = []
        monkeypatch.setattr(window, "_show_preflight_result", lambda *args, **kwargs: preflight_results.append(args))
        window._on_start_done(None, RuntimeError("late start recheck"))
        assert preflight_results == []
        packaging = False

    report_name = "E7-20261210-1300-FFFF.zip" if phase != "no-report" else None
    report = window.data_root / "reports" / report_name if report_name else None
    if report is not None:
        with ZipFile(report, "w") as archive:
            archive.writestr("metadata.json", '{"run": "B"}')
    worker._events.put(WorkerEvent(
        "finished", "运行完成", exit_code=0,
        finished_output=("每日任务汇总：刷书签 ✓",), finished_report=report,
    ))

    if phase == "packaging":
        window._poll_worker()
        assert not window.isVisible()
    else:
        assert window.close()
    last = session.load(window._session_path).last_run
    assert last.report_name == report_name
    assert last.summary == "刷书签 ✓"

    new_worker = WorkerController(repo_parent=window.data_root, data_root=window.data_root)
    restarted = app.QtDesktopWindow(
        controller=DesktopController(worker=new_worker), worker=new_worker,
        data_root=window.data_root, template_root=window.data_root,
    )
    try:
        assert tuple(restarted.controller.selection) == ("world_boss",)
        notices = []
        monkeypatch.setattr(restarted, "_notify", lambda *args: notices.append(args))
        monkeypatch.setattr(app.QtDesktopWindow, "_select_report_file", staticmethod(lambda _: True))
        restarted._on_export_clicked()
        if report is not None:
            assert notices[-1] == ("success", "运行诊断包", str(report))
        else:
            assert "不含运行现场" in notices[-1][1]
    finally:
        restarted.close()
        restarted.deleteLater()


def test_reminder_switch_turns_the_closeout_inspection_off_and_back_on(
    desktop_window, monkeypatch
):
    """「游戏提醒」开关：关 ⇒ 存档与下一轮请求都是关，内容行改写说明；开 ⇒ 换回读数。"""
    from auto_game_unified.core import countdown
    from auto_game_unified.desktop import session
    from auto_game_unified.desktop_qt import design_tokens as t

    window = desktop_window
    # 读数文件落在为此次用例新建的目录里：别去读开发者机器上真实那份。
    monkeypatch.setenv("EPIC7_DATA_DIR", str(window.data_root))
    countdown.save_countdown(13, 12, moonlight_free=True)
    window._refresh_reminder()

    assert window.reminder_switch.isChecked()
    assert "支线 13天12时" in window.reminder_label.toolTip()
    assert "月光有免费次数" in window.reminder_label.toolTip()
    assert "font-weight" not in window.reminder_label.styleSheet(), "正常读数不该高亮"
    assert f"color: {t.INK}" in window.reminder_label.styleSheet(), "普通态要和其它文字同色（正文墨色）"

    window.reminder_switch.toggleChecked()

    assert window.controller.countdown_reminder is False
    assert not window.reminder_switch.isChecked()
    assert "提醒已关闭" in window.reminder_label.toolTip()
    assert "已关闭「游戏提醒」" in window.log_text.toPlainText()
    saved = session.load(window._session_path)
    assert saved is not None and saved.countdown_reminder is False

    window.reminder_switch.toggleChecked()

    assert window.controller.countdown_reminder is True
    assert "支线 13天12时" in window.reminder_label.toolTip()


def test_reminder_line_highlights_an_ended_countdown(desktop_window, monkeypatch):
    """支线到期（或免费次数用完）⇒ 这一行加粗、换成警示色，扫一眼就能看到。"""
    from auto_game_unified.core import countdown

    window = desktop_window
    monkeypatch.setenv("EPIC7_DATA_DIR", str(window.data_root))
    countdown.save_ended(moonlight_free=False)
    window._refresh_reminder()

    assert "支线已到期" in window.reminder_label.toolTip()
    assert "月光无免费次数" in window.reminder_label.toolTip()
    assert "font-weight: 600" in window.reminder_label.styleSheet()


def test_environment_check_keeps_automatic_connection_after_session_restore(desktop_window):
    from auto_game_unified.core.adb_connection import AdbConnection
    from auto_game_unified.desktop import session

    window = desktop_window
    window.controller.select_backend("emulator")
    window.controller.apply_session(session.SessionState(backend="emulator"))
    assert window.controller.adb_connection == AdbConnection()
    assert window.check_button.isEnabled()
    assert not hasattr(window, "_on_adb_settings_clicked")


def test_first_run_and_invalid_geometry_are_centered(desktop_window, monkeypatch):
    from types import SimpleNamespace
    from PySide6.QtCore import QRect
    from auto_game_unified.desktop_qt import app as qt_app
    from auto_game_unified.desktop import session

    available = QRect(100, 40, 1600, 1000)
    monkeypatch.setattr(qt_app.QApplication, "primaryScreen", lambda: SimpleNamespace(availableGeometry=lambda: available))
    window = desktop_window
    window.resize(1216, 817)
    window.move(1600, 900)
    window._restore_geometry(None)
    assert available.contains(window.geometry())
    assert available.contains(window.frameGeometry())
    assert abs(window.frameGeometry().center().x() - available.center().x()) <= 2
    window._restore_geometry(session.SessionState(window={"x": 2000, "y": 2000, "w": 900, "h": 600}))
    assert available.contains(window.geometry())
    assert available.contains(window.frameGeometry())
    window._restore_geometry(session.SessionState(window={"x": 2000, "y": 2000, "w": 2000, "h": 2000}))
    assert available.contains(window.geometry())
    assert available.contains(window.frameGeometry())
    window._restore_geometry(session.SessionState(window={"x": 300, "y": 200, "w": 900, "h": 600}))
    assert window.geometry().topLeft().x() == 300
    assert window.geometry().topLeft().y() == 200


def test_detection_hint_remains_in_log_after_notification(desktop_window):
    from auto_game_unified.desktop.preflight import PreflightReport, PreflightStatus

    window = desktop_window
    window._on_check_done(PreflightReport(
        PreflightStatus.BLOCK, "初始化失败", error_code="ENV-ADB-INIT",
    ))
    assert "ENV-ADB-INIT" in window.status_label.toolTip()
    assert "导出诊断包" in window.log_text.toPlainText()
    assert "模拟器" in window.status_label.toolTip()


def test_blacksmith_hours_clear_and_reopen(desktop_window):
    from PySide6.QtCore import Qt
    from PySide6.QtTest import QTest
    from auto_game_unified.desktop_qt.route_options_dialog import RouteOptionsDialog

    controller = desktop_window.controller
    for previous, text, expected in [(0, "3", 3), (3, "", 0), (0, "5", 5), (5, "00", 0)]:
        hours_dialog = RouteOptionsDialog(desktop_window, "blacksmith", "铁匠之路",
                                         controller.options["blacksmith"], controller.set_options)
        hours_dialog.show()
        assert list(hours_dialog._controls) == ["hours"]
        field = hours_dialog._controls["hours"]
        assert field.value() == previous
        field.setFocus()
        field.selectAll()
        QTest.keyClick(field, Qt.Key_Backspace)
        if text:
            QTest.keyClicks(field, text)
        QTest.keyClick(field, Qt.Key_Tab)
        hours_dialog._accept()
        assert controller.options["blacksmith"]["hours"] == expected
        hours_dialog.deleteLater()

def test_saved_world_boss_result_keeps_partial_completion_in_verdict(desktop_window):
    window = desktop_window
    window._show_run_result(
        "", "",
        "任务 1 项 · 未完成 1 项 · 总用时 30秒\n"
        "世界首领战 · 未完成 · 1/2 场 · 30秒 · 今天次数已用完",
        0,
    )
    assert "未完成" in window.run_title.text()
    assert "1/2 场" in window.run_routes.item(0).toolTip()

def test_result_card_does_not_hide_purchase_when_route_is_incomplete(desktop_window):
    from auto_game_unified.desktop_qt.typography import CaptionLabel

    window = desktop_window
    window._show_run_result(
        "", "",
        "任务 1 项 · 未完成 1 项 · 总用时 10秒\n"
        "刷书签 · 未完成 · 购入 1 件（神秘 1）｜刷新 2 次｜钻石 6"
        "｜神秘命中率 50.00%｜金币 280,000 · 10秒 · 金币不足",
        2,
    )
    entry = window.run_routes.item(0)
    row = window.run_routes.itemWidget(entry)
    detail = row.findChild(CaptionLabel, "routeResultDetail")
    for part in ("购入 1 件", "神秘命中率 50.00%", "金币 280,000", "金币不足"):
        assert part in detail.text()


def test_pc_recovery_runs_on_actual_close_not_while_detection_is_pending(desktop_window, monkeypatch):
    from types import SimpleNamespace
    from unittest.mock import Mock

    from auto_game_unified.desktop_qt import app as module

    window = desktop_window
    restore = Mock()
    with monkeypatch.context() as patches:
        patches.setattr(module, "current_session", lambda: SimpleNamespace(owns_window=True))
        patches.setattr(module, "Epic7PcWindow", lambda: SimpleNamespace(restore_desktop_window=restore))
        patches.setattr(window, "_notify", lambda *_: None)
        window._checking = True
        assert not window.close()
        assert window._close_after_check
        restore.assert_not_called()
        window._on_check_done(None)
        restore.assert_called_once()
        assert window._closing


def _use_qt_window_state_on_windows_offscreen(window, monkeypatch):
    """Offscreen Qt has synthetic winIds, not native HWNDs.

    Substitute only the third-party native placement query, using the real Qt
    state. Keep application event dispatch and minimize/restore assertions.
    """
    from PySide6.QtWidgets import QApplication

    if os.name == "nt" and QApplication.platformName() == "offscreen":
        from qframelesswindow.utils import win32_utils

        monkeypatch.setattr(
            win32_utils, "isMaximized", lambda _hwnd: window.isMaximized()
        )


@pytest.mark.parametrize("accept", [False, True])
def test_running_close_confirm_preserves_stop_and_export(desktop_window, monkeypatch, accept):
    from unittest.mock import Mock
    from zipfile import ZipFile

    from auto_game_unified.desktop import session
    from auto_game_unified.desktop.worker import WorkerController, WorkerEvent

    window = desktop_window
    window._poll_timer.stop()
    window._enter_floating_mode((("arena", "竞技场"),))
    window._return_to_main_window()
    window.floating.note_line("每日任务进度：arena started")
    running = True
    packaging = False
    stop = Mock()
    confirm = Mock(return_value=accept)

    with monkeypatch.context() as active:
        active.setattr(WorkerController, "running", property(lambda _: running))
        active.setattr(WorkerController, "finalizing", property(lambda _: packaging))
        active.setattr(window.controller, "stop", stop)
        active.setattr(window, "_confirm_stop_and_exit", confirm)

        assert not window.close()
        confirm.assert_called_once()
        assert window.isVisible()
        assert not window.floating.panel.isVisible()
        if not accept:
            stop.assert_not_called()
            assert not window._close_after_report
            assert not window._stop_requested_by_user
            return

        stop.assert_called_once()
        assert window._close_after_report
        assert window._stop_requested_by_user
        assert not window.start_button.isEnabled()
        assert not window.close()
        confirm.assert_called_once()
        stop.assert_called_once()

        running = False
        packaging = True
        window._poll_worker()
        assert window.isVisible()
        report = window.data_root / "reports" / "E7-20261210-1300-FFFA.zip"
        report.parent.mkdir(exist_ok=True)
        with ZipFile(report, "w") as archive:
            archive.writestr("metadata.json", '{"run":"stop"}')
        window.worker._events.put(WorkerEvent(
            "finished", "运行停止", exit_code=130,
            finished_output=("每日任务汇总：竞技场 —",), finished_report=report,
        ))
        packaging = False
        window._poll_worker()
        assert not window.isVisible()
        assert window._closing
        last = session.load(window._session_path).last_run
        assert last.report_name == report.name


def test_running_exit_dialog_exposes_explicit_actions(desktop_window, monkeypatch):
    from qfluentwidgets import MessageBox

    def inspect(box):
        assert box.yesButton.text() == "停止并退出"
        assert box.cancelButton.text() == "取消"
        assert box.cancelButton.isDefault()
        return 0

    monkeypatch.setattr(MessageBox, "exec", inspect)
    assert not desktop_window._confirm_stop_and_exit()


def test_manual_minimize_return_restores_previous_page(desktop_window, monkeypatch):
    from PySide6.QtWidgets import QApplication
    from auto_game_unified.desktop.worker import WorkerController

    window = desktop_window
    _use_qt_window_state_on_windows_offscreen(window, monkeypatch)
    initial = window.stackedWidget.currentWidget()
    window._enter_floating_mode((("arena", "竞技场"),))
    window._return_to_main_window()
    assert window.stackedWidget.currentWidget() is window.log_page
    window.switchTo(initial)
    with monkeypatch.context() as active:
        active.setattr(WorkerController, "running", property(lambda _self: True))
        window.showMinimized()
        QApplication.processEvents()
        assert window.floating.panel.isVisible()
        assert not window.isVisible()
        window._return_to_main_window()
        assert window.stackedWidget.currentWidget() is initial
        assert window.isVisible() and not window.isMinimized()


def test_floating_minimize_uses_taskbar_without_stopping(desktop_window, monkeypatch):
    from PySide6.QtWidgets import QApplication
    from auto_game_unified.desktop.worker import WorkerController

    window = desktop_window
    _use_qt_window_state_on_windows_offscreen(window, monkeypatch)
    window._enter_floating_mode((("arena", "竞技场"),))
    with monkeypatch.context() as active:
        active.setattr(WorkerController, "running", property(lambda _self: True))
        window.floating.minimize_requested.emit()
        QApplication.processEvents()
        assert window.isMinimized() and window.isVisible()
        assert not window.floating.panel.isVisible()
        assert window.worker.running
        window.showNormal()
        QApplication.processEvents()
        assert window.stackedWidget.currentWidget() is window.log_page
        assert window.isVisible() and not window.floating.panel.isVisible()


def test_diagnostic_selects_exact_windows_archive(monkeypatch, tmp_path):
    from auto_game_unified.desktop_qt import app
    calls = []
    path = tmp_path / "含空格 的诊断包.zip"
    monkeypatch.setattr(app.sys, "platform", "win32")
    monkeypatch.setattr(app.subprocess, "Popen", lambda args: calls.append(args))
    assert app.QtDesktopWindow._select_report_file(path)
    assert calls == [["explorer.exe", f"/select,{path}"]]


def test_background_clicker_requires_bound_game_and_hotkey_cannot_start_foreground(desktop_window, monkeypatch):
    from auto_game_unified.core.autoclicker import FixedPointBinding
    from auto_game_unified.desktop_qt import autoclicker as ui
    import numpy as np

    window = desktop_window
    window._open_autoclicker()
    dialog = window._autoclicker_dialog
    tool = dialog.tool
    starts = []
    monkeypatch.setattr(tool._clicker, "start", lambda plan, *, binding=None: starts.append((plan, binding)))
    monkeypatch.setattr(tool, "_warn", lambda *args: None)
    monkeypatch.setattr(ui, "_pick_content", lambda _, binding: (300, 400))
    binding = FixedPointBinding("test", np.zeros((1080, 1920, 3), dtype=np.uint8), lambda *_: None)
    tool._start(from_hotkey=True)
    assert not starts
    tool._complete_binding(binding, tool._binding_generation)
    assert tool._binding is binding
    tool._start(from_hotkey=True)
    assert len(starts) == 1 and starts[0][0].x == 300 and starts[0][1] is binding
    tool.target_mode.setCurrentIndex(1)
    tool.x_spin.setValue(10)
    tool._start(from_hotkey=True)
    assert len(starts) == 1
    dialog.close()
    tool._start(from_hotkey=True)
    assert len(starts) == 1


def _environment_candidate(backend, *, available=True, error_code=None):
    from types import SimpleNamespace

    from auto_game_unified.desktop.preflight import PreflightReport, PreflightStatus

    return SimpleNamespace(
        backend=backend,
        available=available,
        report=PreflightReport(
            PreflightStatus.DISCOVERED if available else PreflightStatus.BLOCK,
            f"{backend} {'已发现游戏' if available else '未发现唯一游戏'}",
            error_code=error_code,
            detection_id=f"{backend}-detection",
        ),
    )


def _inline_check_threads(monkeypatch):
    from auto_game_unified.desktop_qt import app as module

    class InlineThread:
        def __init__(self, *, target, **_kwargs):
            self.target = target

        def start(self):
            self.target()

    monkeypatch.setattr(module.threading, "Thread", InlineThread)
    return module


@pytest.mark.parametrize("backend", ["pc", "emulator"])
def test_detection_auto_admits_only_available_backend(desktop_window, monkeypatch, backend):
    from auto_game_unified.desktop.preflight import PreflightReport, PreflightStatus

    window = desktop_window
    module = _inline_check_threads(monkeypatch)
    chosen = _environment_candidate(backend)
    unavailable = _environment_candidate(
        "emulator" if backend == "pc" else "pc",
        available=False, error_code="ENV-GAME-001",
    )
    calls = []

    def discover(root, connection, **kwargs):
        calls.append(("discover", root, connection))
        assert window.controller.preflight_report is None
        assert not window.start_button.isEnabled()
        return chosen, unavailable

    def verify(root, candidate, **kwargs):
        calls.append(("verify", root, candidate))
        assert candidate is chosen
        assert not window.controller.can_start
        assert not window.start_button.isEnabled()
        assert kwargs["pc_input_mode"] == "background"
        return PreflightReport(PreflightStatus.PASS, "检测通过", detection_id=chosen.report.detection_id)

    monkeypatch.setattr(module, "discover_environment_targets", discover)
    monkeypatch.setattr(module, "verify_environment_target", verify)
    monkeypatch.setattr(window, "_choose_environment", lambda *_: pytest.fail("单候选不得弹窗"))
    window.consented = True
    window._route_checks["arena"].click()
    _admit_backend(window, "emulator" if backend == "pc" else "pc")
    window.check_button.click()
    assert [call[0] for call in calls] == ["discover", "verify"]
    assert window.controller.selected_backend == backend
    assert window.controller.can_start
    assert window.start_button.isEnabled()
    assert window.backend_label.text() == module.BACKEND_LABELS[backend]
    assert not window._checking


@pytest.mark.parametrize("selection", ["pc", "emulator", None])
def test_dual_environment_uses_real_modal_choice_and_cancel_clears_pass(
    desktop_window, monkeypatch, selection,
):
    from PySide6.QtCore import QTimer
    from PySide6.QtWidgets import QApplication, QMessageBox

    from auto_game_unified.desktop.preflight import PreflightReport, PreflightStatus

    window = desktop_window
    module = _inline_check_threads(monkeypatch)
    candidates = _environment_candidate("emulator"), _environment_candidate("pc")
    verified = []
    modal_seen = []

    def verify(_root, candidate, **_kwargs):
        verified.append(candidate)
        assert not window.controller.can_start
        return PreflightReport(PreflightStatus.PASS, "检测通过", detection_id=candidate.report.detection_id)

    monkeypatch.setattr(module, "discover_environment_targets", lambda *_a, **_k: candidates)
    monkeypatch.setattr(module, "verify_environment_target", verify)
    window.consented = True
    window._route_checks["arena"].click()
    _admit_backend(window, "emulator")
    assert window.start_button.isEnabled()

    def click_choice():
        dialog = QApplication.activeModalWidget()
        if not isinstance(dialog, QMessageBox):
            modal_seen.append(None)
            if dialog is not None:
                dialog.close()
            return
        modal_seen.append((window._checking, window.controller.can_start, window.start_button.isEnabled()))
        caption = module.BACKEND_LABELS[selection] if selection else "取消"
        button = next((item for item in dialog.buttons() if item.text() == caption), None)
        if button is None:
            dialog.close()
        else:
            button.click()

    QTimer.singleShot(0, click_choice)
    window.check_button.click()
    assert modal_seen == [(True, False, False)]
    if selection is None:
        assert verified == []
        assert window.controller.preflight_report is None
        assert window.controller.selected_backend == "emulator"
        assert not window.start_button.isEnabled()
        assert window.backend_label.text() == "自动识别"
    else:
        assert verified == [next(item for item in candidates if item.backend == selection)]
        assert window.controller.selected_backend == selection
        assert window.start_button.isEnabled()
    assert not window._checking


@pytest.mark.parametrize("multi_open", [False, True])
def test_discovery_failure_and_multiple_instances_do_not_verify_or_open_choice(
    desktop_window, monkeypatch, multi_open,
):
    window = desktop_window
    module = _inline_check_threads(monkeypatch)
    emulator = _environment_candidate(
        "emulator", available=False, error_code="ENV-GAME-003" if multi_open else "ENV-ADB-001",
    )
    pc = _environment_candidate("pc", available=multi_open, error_code=None if multi_open else "ENV-PC-001")
    monkeypatch.setattr(module, "discover_environment_targets", lambda *_a, **_k: (emulator, pc))
    monkeypatch.setattr(module, "verify_environment_target", lambda *_a, **_k: pytest.fail("不得启动正式检测"))
    monkeypatch.setattr(window, "_choose_environment", lambda *_: pytest.fail("不得弹选择窗"))
    window.consented = True
    window._route_checks["arena"].click()
    _admit_backend(window, "pc")
    window.check_button.click()
    report = window.controller.preflight_report
    assert not report.can_start
    assert not window.start_button.isEnabled()
    assert window.backend_label.text() == "自动识别"
    if multi_open:
        assert report.error_code == "ENV-GAME-003"
        assert report.detection_id == emulator.report.detection_id
    else:
        assert report.error_code == "ENV-PC-001"
        assert "ENV-ADB-001" in report.message
        assert emulator.report.detection_id in report.message
    assert not window._checking


def test_start_recheck_keeps_selected_device_without_discovery_or_choice(desktop_window, monkeypatch):
    from auto_game_unified.core.adb_connection import AdbConnection
    from auto_game_unified.desktop.preflight import PreflightReport, PreflightStatus

    window = desktop_window
    module = _inline_check_threads(monkeypatch)
    connection = AdbConnection.manual(str(window.data_root / "adb.exe"), "127.0.0.1:5555")
    window.consented = True
    window._route_checks["arena"].click()
    window._on_check_done(("emulator", PreflightReport(
        PreflightStatus.PASS, "检测通过", adb_connection=connection,
    )))
    requests = []
    monkeypatch.setattr(module, "discover_environment_targets", lambda *_a, **_k: pytest.fail("复检不得重新发现"))
    monkeypatch.setattr(window, "_choose_environment", lambda *_: pytest.fail("复检不得再次选择"))
    monkeypatch.setattr(module, "recorded_preflight", lambda _root, _backend, _kind, probe: probe())

    def run_preflight(**kwargs):
        requests.append(kwargs)
        return PreflightReport(PreflightStatus.BLOCK, "所选设备已退出", error_code="ENV-GAME-001")

    monkeypatch.setattr(module, "run_preflight", run_preflight)
    window.start_button.click()
    assert len(requests) == 1
    assert requests[0]["window_backend"] == "emulator"
    assert requests[0]["adb_connection"] is connection
    assert requests[0]["pc_manual_check"] is False
    assert not window.controller.can_start


def test_environment_workers_emit_back_to_the_qt_main_thread(desktop_window, monkeypatch):
    import threading
    import time

    from PySide6.QtWidgets import QApplication

    from auto_game_unified.desktop.preflight import PreflightReport, PreflightStatus
    from auto_game_unified.desktop_qt import app as module

    window = desktop_window
    candidate = _environment_candidate("emulator")
    main_thread = threading.get_ident()
    discover_threads = []
    verify_threads = []
    apply_threads = []

    def discover(*_args, **_kwargs):
        discover_threads.append(threading.get_ident())
        return (candidate,)

    def verify(_root, chosen, **_kwargs):
        assert chosen is candidate
        verify_threads.append(threading.get_ident())
        return PreflightReport(PreflightStatus.PASS, "检测通过")

    show_result = window._show_preflight_result

    def apply_result(*args, **kwargs):
        apply_threads.append(threading.get_ident())
        return show_result(*args, **kwargs)

    monkeypatch.setattr(module, "discover_environment_targets", discover)
    monkeypatch.setattr(module, "verify_environment_target", verify)
    monkeypatch.setattr(window, "_show_preflight_result", apply_result)
    monkeypatch.setattr(window, "_choose_environment", lambda *_: pytest.fail("单候选不得弹窗"))
    window.check_button.click()
    assert window._checking
    assert not window.controller.can_start
    deadline = time.monotonic() + 5
    while window._checking and time.monotonic() < deadline:
        QApplication.processEvents()
        time.sleep(0.01)
    assert not window._checking
    assert len(discover_threads) == len(verify_threads) == 1
    assert discover_threads[0] != main_thread and verify_threads[0] != main_thread
    assert apply_threads == [main_thread]
    assert window.backend_label.text() == "安卓模拟器"
    assert window.controller.preflight_report.can_start
