"""Independent checks of common accounting and finish-home warning behavior."""

from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from auto_game_unified.core.runtime import ManualStop, ResourceExhausted, Runtime, StaminaExhausted
from auto_game_unified.games.epic7.runner_common import record_resource_exit, run_finish_home


class NaturalEnd(ResourceExhausted):
    stop_label = "次数已满"
    natural_end = True


@pytest.mark.parametrize(
    ("error", "natural", "reason"),
    [
        (StaminaExhausted("资源明细"), False, "资源明细"),
        (StaminaExhausted(), False, "生命之叶耗尽"),
        (NaturalEnd(), True, "次数已满"),
    ],
)
def test_resource_exit_preserves_reason_and_natural_end(error, natural, reason):
    result = SimpleNamespace(resource_exhausted=False, natural_end=False, resource_reason=None)
    record_resource_exit(result, error)
    assert result.resource_exhausted is True
    assert result.natural_end is natural
    assert result.resource_reason == reason


def test_no_finish_home_hook_does_not_touch_runtime():
    runtime = Mock(spec=Runtime)
    run_finish_home(runtime, "测试路线", None)
    assert runtime.mock_calls == []


@pytest.mark.parametrize("failure", [None, "页面尚未确认", ""])
def test_finish_home_calls_once_and_preserves_warning(failure):
    runtime = Mock(spec=Runtime)
    hook = Mock(return_value=failure)
    run_finish_home(runtime, "测试路线", hook)
    hook.assert_called_once_with()
    if failure is None:
        assert runtime.mock_calls == []
    else:
        runtime.log.assert_called_once_with(
            f"模式=测试路线 收尾=回首页失败 原因={failure} "
            "处理=已忽略（不影响本次运行结论）"
        )


def test_finish_home_does_not_swallow_unexpected_callback_exception():
    runtime = Mock(spec=Runtime)
    error = ManualStop("stop")
    hook = Mock(side_effect=error)
    with pytest.raises(ManualStop) as caught:
        run_finish_home(runtime, "测试路线", hook)
    assert caught.value is error
    hook.assert_called_once_with()
    assert runtime.mock_calls == []
