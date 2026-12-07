"""Best-effort reporting on a terminal safety path; never perform game input here."""
from typing import Any, Callable, ParamSpec

from auto_game_unified.core.runtime import ManualStop, PurchaseReceiptUnclear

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


def interrupted_purchase(
    runtime: Any, action: str, error: Exception, *, stage: str,
) -> PurchaseReceiptUnclear:
    """Construct a conservative terminal result using only the cached frame.

    The caller owns the transaction boundary; an exception at the send boundary
    does not establish whether the device received the command. Never recapture,
    retry, or claim a successful debit here.
    """
    detail = f"{type(error).__name__}: {error}"
    diagnostic = "not-available"
    try:
        read_last = getattr(runtime, "last_frame", None)
        frame = read_last() if callable(read_last) else None
        if frame is not None and getattr(runtime, "diagnostic_dir", None) is not None:
            diagnostic = str(runtime.save_diagnostic(f"receipt_interrupted_{action}", frame))
    except Exception as save_error:
        diagnostic = f"保存失败({type(save_error).__name__}: {save_error})"
    pending = PurchaseReceiptUnclear(
        f"不可逆操作[{action}] {stage}；{detail}。"
        f"无法完成本地对账，禁止重发或恢复导航，请核对实际扣费。最后可用证据={diagnostic}"
    )
    preserve_terminal_error(
        pending, runtime.log,
        f"动作={action} 回执=待确认 阶段={stage} 原异常={detail} 处理=保留现场 诊断={diagnostic}",
    )
    return pending


def remember_completed_cycles(error: BaseException, cycles: int) -> None:
    """Attach measured progress without replacing the original exception type."""
    if type(cycles) is int and cycles >= 0:
        error.__dict__["_confirmed_completed_cycles"] = cycles


def interrupted_cycles(error: BaseException) -> int | None:
    cycles = getattr(error, "_confirmed_completed_cycles", None)
    return cycles if type(cycles) is int and cycles >= 0 else None


class RecoveryStopped(ManualStop):
    """A route failed first, then the user stopped its failure closeout."""

    def __init__(self, stop: ManualStop, original: BaseException | None) -> None:
        message = str(stop)
        if original is not None:
            message = f"{type(original).__name__}: {original}；异常收尾时用户手动停止"
        super().__init__(message)
        self.original = original
        if original is not None:
            cycles = interrupted_cycles(original)
            if cycles is not None:
                remember_completed_cycles(self, cycles)


def report_closeout_log(runtime: Any, message: str) -> str | None:
    """A completed closeout or a selected closeout warning is not undone by I/O."""
    try:
        runtime.log(message)
    except Exception as error:
        return f"收尾日志留存失败：{type(error).__name__}: {error}"
    return None
