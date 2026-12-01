import ctypes
import json
import os
from pathlib import Path
import sys
from time import monotonic

sys.path.insert(0, str(Path.cwd()))

import psutil
import pytest

_test_process = psutil.Process()

state, profile = (Path(item) for item in sys.argv[1:3])

# unittest.mock.patch.dict restores os.environ on Windows through the CRT,
# which removes empty native variables. Reapply only the existing empty
# Git config values so subprocesses inherit exactly the original config.
empty_git_values = [
    name for name, value in os.environ.items()
    if name.startswith("GIT_CONFIG_VALUE_") and value == ""
]
set_env = ctypes.windll.kernel32.SetEnvironmentVariableW
set_env.argtypes = (ctypes.c_wchar_p, ctypes.c_wchar_p)
set_env.restype = ctypes.c_int


class Progress:
    def __init__(self):
        self.last = 0
        self.count = 0
        self.timings = {}
        self.failures = []
        self.peak_by_test = []

    def pytest_runtest_logstart(self, nodeid):
        self.count += 1
        now = monotonic()
        if now - self.last > 0.9:
            state.write_text(json.dumps(dict(count=self.count, node=nodeid)), encoding="utf-8")
            self.last = now

    def pytest_runtest_logreport(self, report):
        if report.when == "teardown":
            info = _test_process.memory_info()
            self.peak_by_test.append((report.nodeid, info.rss, info.peak_wset, info.private))
            for name in empty_git_values:
                if os.environ.get(name) == "":
                    set_env(name, "")

        path = report.nodeid.split("::", 1)[0]
        self.timings[path] = self.timings.get(path, 0.0) + report.duration
        if report.failed:
            self.failures.append(report.nodeid)

    def pytest_sessionfinish(self, session):
        profile.with_suffix(".memory.json").write_text(json.dumps(self.peak_by_test), encoding="utf-8")
        profile.write_text(json.dumps(dict(count=self.count, timings=self.timings, failures=self.failures), indent=2), encoding="utf-8")

raise SystemExit(pytest.main(sys.argv[3:], plugins=[Progress()]))

