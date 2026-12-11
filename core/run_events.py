"""Text transport contract for task state, independent of diagnostic logs."""

SUMMARY_PREFIX = "每日任务汇总："
RESULT_PREFIX = "每日任务结果："
PROGRESS_PREFIX = "每日任务进度："
STARTED = "started"


def progress_line(mode: str, state: str) -> str:
    return f"{PROGRESS_PREFIX}{mode} {state}"
