"""Capture documentation previews from the actual Qt UI, without running a game."""

from __future__ import annotations

import argparse
import gc
import os
from pathlib import Path
import tempfile
from unittest.mock import patch


def capture(output: Path) -> None:
    print('[preview] Import Qt', flush=True)
    from PySide6.QtCore import QCoreApplication, QEvent
    from PySide6.QtGui import QFont, QFontDatabase, QFontMetrics
    from PySide6.QtWidgets import QApplication, QWidget

    from auto_game_unified.core.adb_connection import AdbConnection
    from auto_game_unified.desktop.catalog import PRODUCT_VERSION
    from auto_game_unified.desktop.controller import DesktopController
    from auto_game_unified.desktop.worker import WorkerController
    from auto_game_unified.desktop_qt import brand
    from auto_game_unified.desktop_qt.adb_dialog import AdbConnectionDialog
    from auto_game_unified.desktop_qt.app import QtDesktopWindow, apply_theme, configure_qt

    print('[preview] Qt and application imports complete', flush=True)
    output = output.resolve()
    output.mkdir(parents=True, exist_ok=True)
    configure_qt()
    print('[preview] Create QApplication', flush=True)
    app = QApplication([])
    print(f'[preview] QPA: {app.platformName()}', flush=True)
    # The font is supplied only to the screenshot process, never to the package.
    family = None
    font_path = os.environ.get("ARKY_PREVIEW_FONT")
    if font_path:
        font_id = QFontDatabase.addApplicationFont(font_path)
        families = QFontDatabase.applicationFontFamilies(font_id) if font_id >= 0 else []
        if not families:
            raise RuntimeError("无法加载指定的中文预览字体")
        family = families[0]
        for name in ("Microsoft YaHei UI", "Microsoft YaHei"):
            QFont.insertSubstitution(name, family)
    else:
        fonts = Path(os.environ.get("WINDIR", r"C:\Windows")) / "Fonts"
        for name in ("msyh.ttc", "msyhbd.ttc", "simsun.ttc", "simhei.ttf"):
            path = fonts / name
            if path.is_file():
                QFontDatabase.addApplicationFont(str(path))
    apply_theme(app)
    if family:
        font = app.font()
        font.setFamily(family)
        app.setFont(font)
    sample = "亚卡助手任务中心运行日志"
    if not all(QFontMetrics(app.font()).inFontUcs4(ord(char)) for char in sample):
        raise RuntimeError("缺少可渲染中文的界面字体；不得使用方框截图")
    print(f"[preview] CJK font: {app.font().family()}", flush=True)

    def save(widget, filename: str) -> None:
        if family:
            for child in [widget, *widget.findChildren(QWidget)]:
                if not all(child.fontMetrics().inFontUcs4(ord(char)) for char in sample):
                    font = child.font()
                    font.setFamily(family)
                    child.setFont(font)
        app.processEvents()
        print(f"[preview] Capture {filename}: {widget.width()}x{widget.height()}", flush=True)
        pixmap = widget.grab()
        if pixmap.isNull() or not pixmap.save(str(output / filename), "PNG"):
            raise RuntimeError(f"无法保存截图：{filename}")

    with tempfile.TemporaryDirectory(prefix="arky-preview-") as temp:
        root = Path(temp)
        worker = WorkerController(repo_parent=root, data_root=root)
        # Do not open the consent dialog, connect to a game or query GitHub.
        with (
            patch.object(QtDesktopWindow, "_ensure_consent", lambda self: None),
            patch.object(QtDesktopWindow, "_start_update_check", lambda self: None),
            # The virtual offscreen monitor is not the target documentation viewport.
            patch.object(QtDesktopWindow, "_clamp_window_frame", lambda self: None),
        ):
            print('[preview] Create desktop window', flush=True)
            window = QtDesktopWindow(
                controller=DesktopController(worker=worker),
                worker=worker,
                data_root=root,
                template_root=root,
            )
            try:
                print('[preview] Show desktop window', flush=True)
                window.resize(1160, 740)
                window.show()
                app.processEvents()
                if PRODUCT_VERSION not in window.windowTitle():
                    raise RuntimeError("标题栏版本与候选版本不一致")
                for mode in ("arena", "world_boss", "sanctuary", "knights_donation", "labyrinth_stone"):
                    window._route_checks[mode].click()
                if tuple(window.controller.selection) != ("arena", "world_boss", "sanctuary", "knights_donation", "labyrinth_stone"):
                    raise RuntimeError("任务预览选择不一致")
                window._show_usage_detail()
                save(window, "app-preview.png")

                dialog = AdbConnectionDialog(window, AdbConnection.guided("mumu"))
                dialog.show()
                save(dialog, "emulator-connection.png")
                dialog.close()
                dialog.deleteLater()
                QCoreApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)
                del dialog

                window.stackedWidget.setCurrentWidget(window.log_page)
                window.navigationInterface.setCurrentItem("logView")
                app.processEvents()
                if not window.log_page.isVisible():
                    raise RuntimeError("运行日志页面未打开")
                details = "\n".join((
                    "任务 5/5 · 总用时 10分20秒",
                    "竞技场 · 完成 · 8 胜 2 负 · 6分20秒",
                    "世界首领战 · 完成 · 完成 2 场 · 50秒",
                    "圣域收菜 · 完成 · 已领取：精灵之泉 · 1分20秒",
                    "骑士团捐赠 · 完成 · 支援与每周任务巡检结束 · 40秒",
                    "迷宫强化石 · 完成 · 购入强化石 3 件 · 1分10秒",
                ))
                window._show_run_result("演示数据", "演示数据", details, 0)
                if len(window._detail_rows) != 5:
                    raise RuntimeError("演示结果未按逐条结果渲染")
                save(window, "run-results.png")
            finally:
                print("[preview] Dispose Qt windows", flush=True)
                window._poll_timer.stop()
                window.close()
                # FloatingRunner owns a separate top-level widget and has no Qt parent.
                window.floating.panel.close()
                window.floating.panel.deleteLater()
                window.floating.deleteLater()
                window.deleteLater()
                QCoreApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)
                app.processEvents()
                del window
                # Cached GUI resources must be released while QApplication is alive.
                brand.icon.cache_clear()
                brand.icon_pixmap.cache_clear()
                brand.logo_pixmap.cache_clear()
                brand.artwork.cache_clear()
                gc.collect()
                QCoreApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)
                app.processEvents()
                print("[preview] Qt cleanup complete", flush=True)
    print('[preview] Capture complete', flush=True)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    # Isolate any module-level data paths before importing the desktop UI.
    with tempfile.TemporaryDirectory(prefix="arky-preview-data-") as data:
        with patch.dict(os.environ, {"EPIC7_DATA_DIR": data}):
            capture(args.output)


if __name__ == "__main__":
    main()
