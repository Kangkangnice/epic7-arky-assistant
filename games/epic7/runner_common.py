"""Shared runner outcome accounting and normal finish-home invocation.

Callers own the exit decision, transaction/receipt checks and exception policy.
"""

from typing import Callable, Protocol

from auto_game_unified.core.runtime import ResourceExhausted, Runtime


class ResourceExitState(Protocol):
    resource_exhausted: bool
    natural_end: bool
    resource_reason: str | None


def record_resource_exit(runner: ResourceExitState, error: ResourceExhausted) -> None:
    """Record resource-exit facts without deciding whether to close out."""
    runner.resource_exhausted = True
    runner.natural_end = bool(getattr(error, "natural_end", False))
    runner.resource_reason = str(error) or error.stop_label


def run_finish_home(
    runtime: Runtime,
    mode_label: str,
    finish_home: Callable[[], str | None] | None,
) -> None:
    """Invoke the installed normal-exit hook once and preserve its warning.

    Do not turn an absent callback into an action or catch an exception here;
    the installed callback owns failure reporting and the caller owns exit timing.
    """
    if finish_home is None:
        return
    failure = finish_home()
    if failure is not None:
        runtime.log(
            f"模式={mode_label} 收尾=回首页失败 原因={failure} "
            "处理=已忽略（不影响本次运行结论）"
        )
