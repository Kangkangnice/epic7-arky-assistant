"""探针口径测试：句柄采集与失败计数不能依赖日志文案。"""
from unittest.mock import patch

import numpy as np

from auto_game_unified.core.pc_window import Epic7PcWindow
from auto_game_unified.tools.benchmark_pc_capture import (
    _ReadOnlyWindow,
    gui_object_counts,
)


def test_gui_object_counts_reads_the_current_process():
    gdi, user = gui_object_counts()
    assert isinstance(gdi, int) and isinstance(user, int)
    assert gdi >= 0 and user >= 0


def test_failure_count_does_not_depend_on_log_text():
    # event_sink 一条日志都不产出，计数仍然要对：改文案不该让指标归零。
    window = _ReadOnlyWindow(event_sink=lambda _line: None)
    with patch.object(Epic7PcWindow, "_capture_client_bitblt", return_value=None):
        assert window._capture_client_bitblt(1) is None
    assert window.capture_failures == 1


def test_success_is_not_counted_as_failure():
    window = _ReadOnlyWindow(event_sink=lambda _line: None)
    frame = np.zeros((1080, 1920, 3), dtype=np.uint8)
    with patch.object(Epic7PcWindow, "_capture_client_bitblt", return_value=frame):
        assert window._capture_client_bitblt(1) is frame
    assert window.capture_failures == 0
