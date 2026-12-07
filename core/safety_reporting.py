"""Best-effort reporting on a terminal safety path; never perform game input here."""
from typing import Callable, ParamSpec

P = ParamSpec("P")


def preserve_terminal_error(
    error: BaseException, report: Callable[P, object], /,
    *args: P.args, **kwargs: P.kwargs,
) -> None:
    """Keep a previously determined exception even if ancillary reporting fails.

    Call only for logs or diagnostics after the decision to stop. Do not use for
    observation, input, or ordinary execution: those failures must remain visible.
    """
    try:
        report(*args, **kwargs)
    except Exception as report_error:
        error.add_note(f"附加报告失败：{type(report_error).__name__}: {report_error}")
