"""Preserve pytest's own result categories, including per-node subtest reports."""

from collections import Counter
import json
from pathlib import Path


def terminal_records(stats):
    records = []
    for category, entries in stats.items():
        for entry in entries:
            if not hasattr(entry, "nodeid") or not hasattr(entry, "outcome"):
                continue
            node = entry.nodeid.replace("\\", "/")
            context = getattr(entry, "context", None)
            detail = str(context) if context is not None else ""
            if "subtest" in type(entry).__name__.lower() and not detail:
                detail = str(getattr(entry, "head_line", ""))
            reason = ""
            if entry.outcome == "skipped":
                longrepr = getattr(entry, "longrepr", None)
                if isinstance(longrepr, tuple):
                    reason = str(longrepr[-1])
            records.append([
                node, category, entry.when, entry.outcome, detail,
                str(getattr(entry, "wasxfail", "")), reason,
            ])
    return records


def read_results(path: Path) -> Counter:
    records = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(records, list) or not records:
        raise ValueError("Missing pytest terminal outcomes")
    if any(not isinstance(row, list) or len(row) != 7
           or not all(isinstance(field, str) for field in row) for row in records):
        raise ValueError("Invalid pytest terminal outcome record")
    return Counter(tuple(row) for row in records)
