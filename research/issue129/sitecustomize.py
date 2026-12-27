"""Research-only image dimension audit of known picture-bearing Python children.

This module is on PYTHONPATH only in isolated research runs. It deliberately
does nothing in all ordinary runs, and in unrelated test helper processes.
"""
import atexit
import json
import os
from pathlib import Path
import sys

def _init():
    directory = os.getenv("ARKY129_CHILD_AUDIT_DIR")
    node = os.getenv("ARKY129_CHILD_AUDIT_NODE")
    if not directory or not node:
        return
    script = Path(sys.argv[0])
    # Evidence CLI performs actual offline screenshot decoding; packaging entry
    # exercises image I/O in its existing self-check. The main pytest process
    # already installs the same hooks. Other child calls are inventoried there.
    if (script.name, script.parent.name) not in {
        ("check_evidence.py", "tools"), ("entry.py", "packaging"),
    }:
        return
    import bench129
    bench129._NODE = node
    bench129._install_picture_audit()
    def finish():
        path = Path(directory) / f"child-{os.getpid()}.json"
        data = {
            "node": node,
            "script": script.name,
            "events": dict(bench129._EVENTS[node]),
            "legacy_sites": [
                {"node": n, "kind": k, "file": p, "line": i, "count": c}
                for (n, k, p, i), c in sorted(bench129._OLD_SITES.items())
            ],
        }
        with path.open("x", encoding="utf-8") as f:
            json.dump(data, f, ensure_ascii=False, indent=2)
    atexit.register(finish)

_init()
