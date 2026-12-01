"""无控制台启动桌面界面，供桌面快捷方式使用。

``pythonw.exe`` 下 ``sys.stdout`` / ``sys.stderr`` 可能是 ``None``，而 qfluentwidgets
导入时会写 stdout，Qt 平台插件错误会写 stderr。必须在导入界面前重定向标准流，
确保启动失败时保留诊断信息。
"""

from __future__ import annotations

from pathlib import Path
import sys
import traceback

PACKAGE_DIR = Path(__file__).resolve().parents[1]
WORKSPACE = PACKAGE_DIR.parent

if str(WORKSPACE) not in sys.path:
    sys.path.insert(0, str(WORKSPACE))


def _default_log_path() -> Path:
    from auto_game_unified.core.data_paths import data_root

    return data_root() / "runtime_logs" / "desktop_qt_launch.log"


LOG_PATH = _default_log_path()
_MAX_LOG_BYTES = 1 * 1024 * 1024


def _open_log():
    LOG_PATH.parent.mkdir(parents=True, exist_ok=True)
    if LOG_PATH.exists() and LOG_PATH.stat().st_size > _MAX_LOG_BYTES:
        LOG_PATH.replace(LOG_PATH.with_suffix(LOG_PATH.suffix + ".1"))
    return LOG_PATH.open("a", encoding="utf-8", errors="replace")


def main() -> int:
    log = _open_log()
    sys.stdout = log
    sys.stderr = log
    print("=== Qt 界面启动 ===", flush=True)
    try:
        from auto_game_unified.desktop_qt.app import main as run_app
    except BaseException:
        traceback.print_exc()
        log.flush()
        return 1
    try:
        return run_app()
    except BaseException:
        # 无窗口启动时没人看得到，必须落进日志，否则故障就是「双击没反应」。
        traceback.print_exc()
        return 1
    finally:
        log.flush()


if __name__ == "__main__":
    raise SystemExit(main())
