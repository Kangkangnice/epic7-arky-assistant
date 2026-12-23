"""Text transport contract for task state, independent of diagnostic logs."""

SUMMARY_PREFIX = "每日任务汇总："
RESULT_PREFIX = "每日任务结果："
PROGRESS_PREFIX = "每日任务进度："
STARTED = "started"


def progress_line(mode: str, state: str) -> str:
    return f"{PROGRESS_PREFIX}{mode} {state}"


def units_line(mode: str, completed: int, goal: int) -> str:
    """Report confirmed units only when a genuine finite goal is known."""
    if not 0 <= completed <= goal or goal <= 0:
        raise ValueError("invalid route progress units")
    return progress_line(mode, f"units {completed} {goal}")


def report_confirmed_units(runtime: object, completed: int) -> None:
    """Notify the optional desktop transport after a confirmed business receipt."""
    sink = getattr(runtime, "confirmed_units_sink", None)
    if callable(sink):
        sink(completed)

def elapsed_units_line(mode: str, elapsed: int, goal: int) -> str:
    """Distinct transport for measured time against an explicit time limit."""
    if not 0 <= elapsed <= goal or goal <= 0:
        raise ValueError("invalid elapsed progress units")
    return progress_line(mode, f"elapsed {elapsed} {goal}")
