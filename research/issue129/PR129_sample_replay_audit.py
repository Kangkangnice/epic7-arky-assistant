"""Offline pytest audit plug-in; use for equivalence, not timing.

Usage: set EPIC7_REPLAY_AUDIT path to JSON and PYTHONPATH to this file's folder,
then pytest -p PR129_sample_replay_audit <sample selectors>. No game access.
"""
from dataclasses import asdict, is_dataclass
from hashlib import sha256
from pathlib import Path
import json
import os
import pytest

RECORDS = []
ROUTES = {'knights_donation', 'expedition', 'shop_refresh', 'craft_equipment', 'penguin_purchase', 'sanctuary', 'pet_adoption', 'repeat', 'blacksmith', 'tower'}

def digest(frame):
    if frame.shape == (1132, 1982, 3):
        frame = frame[52:1132, :1920]
    return sha256(frame.tobytes()).hexdigest()

def point(x, native):
    return [int(x[0]), int(x[1]) - (0 if native else 52)]

@pytest.hookimpl(hookwrapper=True)
def pytest_runtest_call(item):
    from auto_game_unified.tests import test_shared_pc_business_replay as business
    from auto_game_unified.core.runtime import Runtime
    original = business._run_replay
    capture = Runtime.capture_unguarded
    operation = Runtime._record_operation
    patch = pytest.MonkeyPatch()

    def replay(monkeypatch, tmp_path, route, stages, **kwargs):
        if route not in ROUTES:
            return original(monkeypatch, tmp_path, route, stages, **kwargs)
        from auto_game_unified.games.epic7.evidence import shop_purchase
        shop_purchase._digit_glyphs.cache_clear()
        assert shop_purchase._digit_glyphs.cache_info().currsize == 0
        raw = kwargs.get("raw_landscape_capture", False)
        record = {
            "node": item.nodeid, "route": route, "backend": kwargs["backend"],
            "raw": raw, "runtime_content_capture": kwargs.get("runtime_content_capture", False),
            "params": kwargs.get("params"), "max_cycles": kwargs.get("max_cycles", 1),
            "closeout_required": kwargs.get("expect_closeout", True),
            "stages": [{"name": s.name, "digest": digest(s.frame),
                        "original_shape": list(s.frame.shape),
                        "events": [asdict(e) for e in s.events], "wait_captures": s.wait_captures}
                       for s in stages],
            "captures": [], "actual_input": [],
        }
        RECORDS.append(record)
        def record_capture(runtime):
            frame = capture(runtime)
            row = {"shape": list(frame.shape), "sha256": digest(frame)}
            if record["captures"] and all(record["captures"][-1][k] == v for k,v in row.items()):
                record["captures"][-1]["count"] += 1
            else:
                record["captures"].append(dict(row, count=1))
            return frame

        def record_operation(runtime, kind, action, parameters, *, content_pixels=False):
            payload = dict(parameters)
            for name in ("point", "start", "end"):
                if name in payload:
                    payload[name] = point(payload[name], content_pixels)
            record["actual_input"].append({"kind":kind, "action":action, **payload})
            return operation(runtime, kind, action, parameters, content_pixels=content_pixels)
        with pytest.MonkeyPatch.context() as scope:
            scope.setattr(Runtime, "capture_unguarded", record_capture)
            scope.setattr(Runtime, "_record_operation", record_operation)
            try:
                result, logs, observed, reads = original(monkeypatch, tmp_path, route, stages, **kwargs)
            except BaseException as err:
                record["exception"] = {"type": type(err).__name__, "message": str(err)}
                raise
        record["result"] = asdict(result) if is_dataclass(result) else vars(result)
        record["observed"] = observed
        record["templates"] = list(map(str, reads))
        record["receipt_logs"] = [x[20:] for x in logs if "收尾=" in x or "下一关入口" in x or "主页按钮为" in x]
        return result, logs, observed, reads

    patch.setattr(business, "_run_replay", replay)
    try:
        yield
    finally:
        patch.undo()

def pytest_sessionfinish(session, exitstatus):
    path = os.environ["EPIC7_REPLAY_AUDIT"]
    Path(path).write_text(json.dumps({"exitstatus":int(exitstatus), "records":RECORDS},
                                      ensure_ascii=False, indent=2, default=str), encoding="utf-8")
