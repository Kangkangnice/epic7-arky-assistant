"""Qt brand and animation wiring, with a worker that only emits test events."""

import os

import pytest


@pytest.fixture
def qt_app(monkeypatch):
    monkeypatch.setenv("QT_QPA_PLATFORM", os.environ.get("QT_QPA_PLATFORM") or "offscreen")
    pytest.importorskip("PySide6")
    pytest.importorskip("qfluentwidgets")
    from PySide6.QtWidgets import QApplication

    from auto_game_unified.desktop_qt.app import apply_theme

    app = QApplication.instance() or QApplication([])
    apply_theme(app)
    return app


def test_task_page_shows_brand_art_and_every_route_icon(qt_app, tmp_path, monkeypatch):
    from PySide6.QtCore import QCoreApplication, QEvent
    from PySide6.QtGui import QImage
    from PySide6.QtWidgets import QLabel
    from qfluentwidgets import SegmentedWidget

    from auto_game_unified.desktop.catalog import ROUTES, grouped_routes
    from auto_game_unified.desktop.controller import DesktopController
    from auto_game_unified.desktop.worker import WorkerController, WorkerEvent
    from auto_game_unified.desktop_qt.app import QtDesktopWindow
    from auto_game_unified.desktop_qt import brand

    monkeypatch.setattr(QtDesktopWindow, "_ensure_consent", lambda self: None)
    monkeypatch.setattr(QtDesktopWindow, "_start_update_check", lambda self: None)
    worker = WorkerController(repo_parent=tmp_path, data_root=tmp_path)
    window = QtDesktopWindow(
        controller=DesktopController(worker=worker),
        worker=worker,
        data_root=tmp_path,
        template_root=tmp_path,
    )
    try:
        window.show()
        qt_app.processEvents()
        assert window.windowTitle().startswith("亚卡助手")
        about_labels = [label.text() for label in window.findChildren(QLabel)]
        assert any("以匿名方式统计任务使用情况及运行结果" in label for label in about_labels)
        assert any("不收集游戏账号或个人身份信息" in label for label in about_labels)
        assert not any("当前仅供维护者测试" in label for label in about_labels)
        assert any("https://hcnjvsxvem97.feishu.cn/wiki/RJSywG3M0iL9UVkFf8HcOSiKn0f" in label
                   and "https://hcnjvsxvem97.feishu.cn/wiki/AqF9wl2LZieKePkaIJBcWClWnSc" in label
                   for label in about_labels)
        assert not window.windowIcon().isNull()
        assert window.titleBar.iconLabel.isHidden()
        assert window.sidebar_mascot.isVisible()
        assert QImage(str(brand.HERO_ART)).size().toTuple() == (384, 384)
        assert QImage(str(brand.COMPLETE_ART)).size().toTuple() == (384, 384)
        assert not QImage(str(brand.BADGE_ART)).isNull()
        icons = window.findChildren(QLabel, "routeEmblem")
        visible = {route.mode for route in ROUTES if not route.hidden}
        assert {icon.property("routeMode") for icon in icons} == visible
        assert set(brand.ROUTE_ICONS) == visible
        assert len(set(brand.ROUTE_ICONS.values())) == len(visible)
        assert len({icon.pixmap().cacheKey() for icon in icons}) == len(visible)
        assert all(not icon.pixmap().isNull() for icon in icons)
        tabs = window.findChild(SegmentedWidget)
        for group, routes in grouped_routes():
            tabs.widget(group).click()
            assert {icon.property("routeMode") for icon in icons if icon.isVisible()} == {
                route.mode for route in routes
            }
        tabs.widget(grouped_routes()[0][0]).click()
        window._route_checks["arena"].click()
        window._route_checks["world_boss"].click()
        assert window.selection_summary.text() == "已选 2 项"
        assert tuple(window.controller.selection) == ("arena", "world_boss")
        assert window._route_orders["arena"].text() == "01"
        assert window._route_orders["world_boss"].text() == "02"
        desktop_nav = window.navigationInterface.widget("taskView")
        assert desktop_nav.mapTo(window, desktop_nav.rect().topLeft()).y() >= window.titleBar.height()

        window._enter_floating_mode((("arena", "竞技场"), ("world_boss", "世界首领战")))
        window._return_to_main_window()
        summary = "每日任务汇总：竞技场 ✓ / 世界首领战 ✓"
        monkeypatch.setattr(WorkerController, "recent_output", property(lambda self: (summary,)))
        monkeypatch.setattr(worker, "drain_events", lambda: (
            WorkerEvent("log", summary), WorkerEvent("finished", "运行完成", 0),
        ))
        window._poll_worker()
        qt_app.processEvents()
        assert window.result_mascot.isVisible()
        assert window.run_animation.state == "success"
        assert window.run_progress_bar.value() == 100
    finally:
        window.close()
        window.deleteLater()
        QCoreApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)
        qt_app.processEvents()


def test_the_window_title_and_the_packaged_product_share_one_name():
    """界面标题与自检、安装包用的产品名必须是同一个。

    两处常量（``desktop_qt/brand.py`` 与 ``desktop/catalog.py``）分属界面层与业务层，
    不能互相 import；只能靠这条用例钉住，避免改名只改一半。
    """
    # brand 顶层 import Qt；无 GUI 依赖的解释器（如钩子选中的 Anaconda）跳过，
    # 与本文件其他用例口径一致。正式环境（.venv 带 PySide6）会真正执行。
    pytest.importorskip("PySide6")
    pytest.importorskip("qfluentwidgets")
    from auto_game_unified.desktop.catalog import PRODUCT_NAME
    from auto_game_unified.desktop_qt import brand

    assert brand.APP_NAME == PRODUCT_NAME == "亚卡助手"


def test_normal_end_renders_without_a_warning_and_failure_still_stands_out(qt_app, tmp_path, monkeypatch):
    from PySide6.QtCore import QCoreApplication, QEvent

    from auto_game_unified.desktop.controller import DesktopController
    from auto_game_unified.desktop.worker import WorkerController
    from auto_game_unified.desktop_qt.app import QtDesktopWindow

    monkeypatch.setattr(QtDesktopWindow, "_ensure_consent", lambda self: None)
    monkeypatch.setattr(QtDesktopWindow, "_start_update_check", lambda self: None)
    worker = WorkerController(repo_parent=tmp_path, data_root=tmp_path)
    window = QtDesktopWindow(
        controller=DesktopController(worker=worker),
        worker=worker,
        data_root=tmp_path,
        template_root=tmp_path,
    )
    try:
        arena = "竞技场 · 正常结束 · 5/10 轮 · 4 胜 1 负 · 28分45秒 · 旗帜用完，未能补充"
        window._show_run_result("", "", arena, 2)
        assert window.run_title.text() == "正常结束"
        assert window._shown_rows[0].tone == "success"
        assert "正常结束" in window.result_metrics.text()
        assert "4 胜 1 负" in window._shown_rows[0].text

        window._show_run_result("", "", arena + "\n月塔 · 失败 · 2分02秒 · 未能进入楼层列表", 1)
        assert window.run_title.text() == "任务失败"
        assert [row.tone for row in window._shown_rows] == ["success", "danger"]
        assert window.run_reason.text() == "月塔：未能进入楼层列表"
    finally:
        window.close()
        window.deleteLater()
        QCoreApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)
        qt_app.processEvents()


@pytest.mark.parametrize(
    "choice", ["accept", "decline", "close", "escape", "previous", "stale", "update_decline", "write_fail"]
)
def test_startup_consent_before_main_window(qt_app, tmp_path, monkeypatch, choice):
    """Exercise the desktop entry and actual consent dialog, without starting a game."""
    from PySide6.QtCore import QCoreApplication, QEvent, QTimer, Qt
    from PySide6.QtTest import QTest

    from auto_game_unified.desktop import onboarding
    from auto_game_unified.desktop_qt import app as desktop
    from auto_game_unified.desktop_qt.onboarding import ConsentDialog

    if choice == "previous":
        assert onboarding.record_consent(tmp_path)
    elif choice == "stale":
        import json

        assert onboarding.record_consent(tmp_path)
        record = tmp_path / onboarding.CONSENT_FILENAME
        payload = json.loads(record.read_text(encoding="utf-8"))
        payload["version"] -= 1
        record.write_text(json.dumps(payload), encoding="utf-8")

    monkeypatch.setattr(desktop, "DATA_ROOT", tmp_path)
    monkeypatch.setattr(desktop, "REPO_PARENT", tmp_path)
    monkeypatch.setattr(desktop, "configure_qt", lambda: None)
    from PySide6.QtWidgets import QApplication

    class ExistingApplication:
        def __new__(cls, _argv):
            return qt_app

        primaryScreen = staticmethod(QApplication.primaryScreen)

    monkeypatch.setattr(desktop, "QApplication", ExistingApplication)
    monkeypatch.setattr(desktop, "apply_theme", lambda _app: None)
    monkeypatch.setattr(desktop.WindowSession, "open_desktop", lambda _root: None)
    monkeypatch.setattr(desktop.QtDesktopWindow, "_start_update_check", lambda self: None)
    monkeypatch.delenv("ARKY_UPDATE_READY", raising=False)
    ready = tmp_path / ".arky-update-test" / "ready-test"
    if choice == "update_decline":
        ready.parent.mkdir()
        monkeypatch.setenv("ARKY_UPDATE_READY", str(ready))
    if choice == "write_fail":
        monkeypatch.setattr(desktop, "record_consent", lambda _root: False)
    windows, displayed, entered, dialogs = [], [], [], []
    window_class = desktop.QtDesktopWindow
    prompt = desktop.prompt_consent

    def create_window(**kwargs):
        window = window_class(**kwargs)
        windows.append(window)
        original_show = window.show

        def show():
            displayed.append(window.consented)
            original_show()

        monkeypatch.setattr(window, "show", show)
        return window

    def choose(parent):
        assert parent is None
        assert choice != "previous"
        assert not windows[0].isVisible()
        if choice == "update_decline":
            assert ready.read_text(encoding="utf-8") == "ready"

        def act():
            dialog = next(
                widget for widget in qt_app.topLevelWidgets()
                if isinstance(widget, ConsentDialog) and widget.isVisible()
            )
            dialogs.append(dialog)
            if choice in ("accept", "write_fail"):
                dialog.accept_button.click()
            elif choice in ("decline", "stale", "update_decline"):
                dialog.decline_button.click()
            elif choice == "close":
                dialog.close()
            else:
                QTest.keyClick(dialog, Qt.Key.Key_Escape)

        QTimer.singleShot(0, act)
        return prompt(parent)

    def enter():
        entered.append(True)
        return 23

    monkeypatch.setattr(desktop, "QtDesktopWindow", create_window)
    monkeypatch.setattr(desktop, "prompt_consent", choose)
    monkeypatch.setattr(qt_app, "exec", enter)
    try:
        accepted = choice in ("accept", "previous", "write_fail")
        assert desktop.main() == (23 if accepted else 0)
        assert displayed == ([True] if accepted else [])
        assert entered == ([True] if accepted else [])
        assert len(dialogs) == (0 if choice == "previous" else 1)
        assert onboarding.has_consent(tmp_path) is (choice in ("accept", "previous"))
        assert windows[0].isVisible() is accepted
    finally:
        for window in windows:
            window._poll_timer.stop()
            if window.isVisible():
                window.close()
            window.deleteLater()
        QCoreApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)
        qt_app.processEvents()

def test_pc_ownership_can_retry_after_previous_owner_releases(tmp_path, monkeypatch):
    from types import SimpleNamespace
    from auto_game_unified.desktop_qt import app as desktop
    from auto_game_unified.core.pc_window_recovery import WindowSession, current_session

    owner = WindowSession.open_desktop(tmp_path)
    restored = []
    monkeypatch.setattr(desktop, "Epic7PcWindow", lambda: SimpleNamespace(
        restore_desktop_window=lambda: restored.append(True)))
    window = SimpleNamespace(data_root=tmp_path, _pc_session_error=None,
                             _pc_ownership=None, _append_log=lambda *_: None)
    try:
        desktop.QtDesktopWindow._acquire_pc_session(window)
        assert window._pc_session_error is not None
        assert window._pc_ownership is None and not restored
        owner.close()
        desktop.QtDesktopWindow._acquire_pc_session(window)
        assert window._pc_session_error is None
        assert current_session() is window._pc_ownership
        assert restored == [True]
        desktop.QtDesktopWindow._acquire_pc_session(window)
        assert restored == [True]
    finally:
        owner.close()
        desktop.QtDesktopWindow._release_pc_session(window)
    replacement = WindowSession.open_desktop(tmp_path)
    replacement.close()
    assert current_session() is None
