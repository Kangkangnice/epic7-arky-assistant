"""Capture documentation previews from the actual Qt UI, without running a game."""

from __future__ import annotations

import argparse
import os
from pathlib import Path
import tempfile
from unittest.mock import patch


def capture(output: Path) -> None:
    from PySide6.QtGui import QFontDatabase, QFontMetrics
    from PySide6.QtWidgets import QApplication

    from auto_game_unified.core.adb_connection import AdbConnection
    from auto_game_unified.desktop.catalog import PRODUCT_VERSION
    from auto_game_unified.desktop.controller import DesktopController
    from auto_game_unified.desktop.worker import WorkerController
    from auto_game_unified.desktop_qt.adb_dialog import AdbConnectionDialog
    from auto_game_unified.desktop_qt.app import QtDesktopWindow, apply_theme, configure_qt

    output = output.resolve()
    output.mkdir(parents=True, exist_ok=True)
    configure_qt()
    app = QApplication([])
    # Register installed Windows CJK fonts if Qt has not discovered them.
    fonts = Path(os.environ.get("WINDIR", r"C:\Windows")) / "Fonts"
    for name in ("msyh.ttc", "msyhbd.ttc", "simsun.ttc", "simhei.ttf"):
        path = fonts / name
        if path.is_file():
            QFontDatabase.addApplicationFont(str(path))
    apply_theme(app)
    metrics = QFontMetrics(app.font())
    if not all(metrics.inFontUcs4(ord(char)) for char in "亚卡助手任务中心运行日志"):
        raise RuntimeError("缺少可渲染中文的界面字体；不得使用方框截图")

    def save(widget, filename: str) -> None:
        app.processEvents()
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
        ):
            window = QtDesktopWindow(
                controller=DesktopController(worker=worker),
                worker=worker,
                data_root=root,
                template_root=root,
            )
            try:
                window.resize(1560, 1024)
                window.show()
                app.processEvents()
                if PRODUCT_VERSION not in window.windowTitle():
                    raise RuntimeError("标题栏版本与候选版本不一致")
                for mode in ("arena", "world_boss", "sanctuary"):
                    window._route_checks[mode].click()
                if tuple(window.controller.selection) != ("arena", "world_boss", "sanctuary"):
                    raise RuntimeError("任务预览选择不一致")
                save(window, "app-preview.png")

                dialog = AdbConnectionDialog(window, AdbConnection.guided("mumu"))
                dialog.show()
                save(dialog, "emulator-connection.png")
                dialog.close()

                window.navigationInterface.widget("logView").click()
                app.processEvents()
                if not window.log_page.isVisible():
                    raise RuntimeError("运行日志页面未打开")
                details = "\n".join((
                    "任务 3/3 · 总用时 8分30秒",
                    "竞技场 · 完成 · 10/10 · 胜 8 负 2 · 6分20秒",
                    "世界首领战 · 完成 · 1/1 · 50秒",
                    "圣域收菜 · 完成 · 1/1 · 1分20秒",
                ))
                window._show_run_result("演示数据", "演示数据", details, 0)
                if len(window._detail_rows) != 3:
                    raise RuntimeError("演示结果未按逐条结果渲染")
                save(window, "run-results.png")
            finally:
                window.close()
                app.processEvents()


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
