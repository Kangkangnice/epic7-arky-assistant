"""更新入口的任务互斥判定：有任务/连点/关机流程在进行时不得开始更新。

构造 QtDesktopWindow 代价太大，这里直接测被 _open_update_dialog 复用的纯判定函数。
"""

from __future__ import annotations

import pytest

pytest.importorskip("PySide6")

from auto_game_unified.desktop_qt.update_dialog import blocked_reason  # noqa: E402

_ALL_IDLE = {
    "checking": False,
    "worker_running": False,
    "autoclicker_running": False,
    "shutdown_scheduled": False,
    "shutdown_waiting": False,
}


def test_fully_idle_allows_update():
    assert blocked_reason(**_ALL_IDLE) is None


@pytest.mark.parametrize(
    "flag",
    [
        "checking",
        "worker_running",
        "autoclicker_running",
        "shutdown_scheduled",
        "shutdown_waiting",
    ],
)
def test_any_single_busy_state_blocks_the_update(flag):
    state = dict(_ALL_IDLE)
    state[flag] = True
    assert blocked_reason(**state) is not None
