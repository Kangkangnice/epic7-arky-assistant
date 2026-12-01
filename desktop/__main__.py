"""``python -m auto_game_unified.desktop``：桌面入口。

唯一交互界面为 Qt / Fluent；本模块只负责设置包路径并转发到 ``desktop_qt.app``。
"""

from __future__ import annotations

from auto_game_unified.desktop_qt.app import main

if __name__ == "__main__":
    raise SystemExit(main())
