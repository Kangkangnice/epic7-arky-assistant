"""Faults injected into independent offline evidence, never into live inputs."""
from copy import deepcopy

import numpy as np
import pytest

from auto_game_unified.tools import offline_replay_diff as replay


@pytest.fixture(scope="module")
def baseline():
    return replay.export()


def test_same_version(baseline):
    assert replay.compare(baseline, deepcopy(baseline)) == (0, [])
    for device in replay.DEVICES:
        rows = baseline[device]
        assert rows["A008"]["visible"][2:] == [520, 232]
        assert rows["A153"]["visible"][2:] == [400, 140]
        assert rows["A084"]["visible"][2] == (400 if device == "pc" else 180)
        assert rows["B029"]["visible"][2] == 100
        assert rows["B038"]["visible"][2] == 1920
        assert rows["B027"]["candidates"]
        assert rows["B027"]["probe"]["clipped"] is None
        assert rows["history"]["padding"] == "incomparable"


@pytest.mark.parametrize("fault,field", [
    ("double_offset", "end"),
    ("scale", "point"),
    ("short_lobby", "candidates"),
    ("wrong_page", "actions"),
    ("missing_frame", "frames"),
    ("order", "candidates"),
    ("foreign", "device"),
    ("duplicate", "bottom"),
    ("digest", "sha256"),
    ("missing", "duration_ms"),
    ("refused", "status"),
    ("uncertain", "status"),
    ("skipped", "status"),
])
def test_fault(baseline, fault, field):
    old = deepcopy(baseline)
    if fault == "order":
        old["pc"]["B027"]["candidates"].append({"point": [1, 2], "score": 0.81})
    new = deepcopy(old)
    shop = new["pc"]["shop"]
    actions = shop["actions"]
    lobby = new["pc"]["B027"]
    if fault == "double_offset":
        actions[1]["end"][1] -= 52
    elif fault == "scale":
        actions[0]["point"][0] = round(actions[0]["point"][0] * 1920 / 1982)
    elif fault == "short_lobby":
        lobby["rect"][2] = 270
        lobby["candidates"] = []
        lobby["status"] = "miss"
    elif fault == "wrong_page":
        actions.append(dict(actions[0], frame=shop["frames"][-1]["frame"], page="returned"))
    elif fault == "missing_frame":
        shop["frames"].pop(1)
    elif fault == "order":
        lobby["candidates"].reverse()
    elif fault == "foreign":
        shop["frames"][1]["device"] = "emulator"
    elif fault == "duplicate":
        shop["bottom"] += 1
    elif fault == "digest":
        shop["frames"][0]["sha256"] = "changed"
    elif fault == "missing":
        del actions[1]["duration_ms"]
    else:
        lobby["status"] = fault
    code, errors = replay.compare(old, new)
    print(fault, code, *errors)
    assert code == 1
    assert any("pc/" in error and field in error for error in errors)


def test_review_only(baseline):
    new = deepcopy(baseline)
    new["pc"]["B007"]["rect"][2] -= 1
    assert replay.compare(baseline, new)[0] == 2


def test_both_missing(baseline):
    broken = deepcopy(baseline)
    del broken["emulator"]["shop"]["bottom"]
    assert replay.compare(broken, broken)[0] == 1

@pytest.mark.parametrize("key,size", [
    ("A008", (520, 232)), ("A153", (462, 140)), ("B029", (162, 80)),
    ("B038", (1982, 840)), ("B007", (332, 220)),
])
def test_edge_geometry(key, size):
    frame = np.full((1080, 1920, 3), 17, np.uint8)
    rect = replay.regions("emulator")[key][2]
    window = replay.geometry.render_roi_for_legacy_region(frame, rect, clip_reference=True)
    assert window.pixels.shape[1::-1] == size
    width = min(size[0], 1920 - rect[0])
    assert np.all(window.pixels[:, :width] == 17)
    assert not window.pixels[:, width:].any()

@pytest.mark.parametrize("device", replay.DEVICES)
def test_actual_lobby_backend(monkeypatch, device):
    from auto_game_unified.core import matcher

    seen = []
    original = replay.lobby.locate_lobby_text_anchor

    def observe(*args, **kwargs):
        seen.append(matcher.active_backend())
        return original(*args, **kwargs)

    monkeypatch.setattr(replay.lobby, "locate_lobby_text_anchor", observe)
    other = "pc" if device == "emulator" else "emulator"
    with matcher.matching_backend(other):
        replay.observe(device)
        assert matcher.active_backend() == other
    assert seen and set(seen) == {device}


@pytest.mark.parametrize(("path", "value"), [
    ("shop.frames.0.archive", None),
    ("shop.frames.0.source", None),
    ("shop.frames.0.padding", None),
    ("shop.templates", {"sample": "invalid"}),
    ("shop.receipts.1.frame", 0),
    ("shop.receipts.1.frame", -1),
    ("shop.actions.0.frame", True),
    ("shop.actions.1.duration_ms", -1),
    ("B027.candidates.0.score", 9.0),
    ("B027.candidates.0.score", -0.1),
    ("B027.candidates.0.score", float("nan")),
    ("B027.candidates.0.score", True),
    ("B027.probe.legacy.score", 3),
    ("B027.probe.compatible_roi_exact_pixels", None),
    ("B027.threshold", 2),
    ("B027.page", ""),
    ("B027.bounded_size", None),
    ("B027.default_roi", None),
    ("B027.candidates.0.point", [1920, 0]),
])
def test_invalid_on_both_sides(baseline, path, value):
    report = deepcopy(baseline)
    node = report["pc"]
    *keys, last = path.split(".")
    for key in keys:
        node = node[int(key) if key.isdigit() else key]
    if value is None:
        del node[last]
    else:
        node[last] = value
    assert replay.compare(report, deepcopy(report))[0] == 1


def test_valid_upper_bound(baseline):
    report = deepcopy(baseline)
    report["pc"]["B027"]["candidates"][0]["score"] = 1.0
    assert replay.compare(report, deepcopy(report))[0] == 0

@pytest.mark.parametrize(("point", "delta", "extra", "code"), [
    ([0, 0], 0, None, 1),
    ([1650, 378], -0.01, None, 1),
    ([1650, 378], 0, None, 0),
    ([1919, 597], 0, ([0, 0], -0.01), 0),
    ([1649, 378], 0, None, 1),
    ([1650, 377], 0, None, 1),
    ([1650, 598], 0, None, 1),
    ([1920, 378], 0, None, 1),
    ([0, 0], 0, ([1650, 378], -0.01), 1),
    ([0, 0], -0.01, ([1650, 378], 0), 0),
])
def test_b027_hit_witness(baseline, point, delta, extra, code):
    report = deepcopy(baseline)
    row = report["pc"]["B027"]
    assert row["visible"] == [1650, 378, 270, 220]
    row["candidates"] = [{"point": point, "score": row["threshold"] + delta}]
    if extra:
        row["candidates"].append({"point": extra[0], "score": row["threshold"] + extra[1]})
    assert replay.compare(report, deepcopy(report))[0] == code


@pytest.mark.parametrize("device", replay.DEVICES)
@pytest.mark.parametrize("field", ["source", "padding"])
def test_shop_frame_error_location(baseline, device, field):
    report = deepcopy(baseline)
    del report[device]["shop"]["frames"][1][field]
    code, errors = replay.compare(report, deepcopy(report))
    assert code == 1
    for side in ("baseline", "candidate"):
        assert any(side in error and f"{device}/shop/frames/2/{field}" in error for error in errors)


def test_backend_restored_on_observation_failure(monkeypatch):
    from auto_game_unified.core import matcher

    def fail(device):
        assert matcher.active_backend() == device
        raise RuntimeError("probe failed")

    monkeypatch.setattr(replay, "_observe", fail)
    with matcher.matching_backend("pc"):
        with pytest.raises(RuntimeError, match="probe failed"):
            replay.observe("emulator")
        assert matcher.active_backend() == "pc"
