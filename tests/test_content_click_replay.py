"""Use the real navigation recognizer; simulated coordinates are never sent to a device."""

from pathlib import Path

import cv2
import numpy as np
import pytest

from auto_game_unified.core import frame_geometry
from auto_game_unified.core.image_io import imread
from auto_game_unified.core.runtime import ManualStop, SceneEvidenceUnconfirmed
from auto_game_unified.tools.content_click_replay import (
    ContentReplayClick,
    ContentReplayFrame,
    replay_content_click,
)
from auto_game_unified.tools.frame_geometry_check import inspect_native_lobby_battle


FIXTURES = Path(__file__).parent / "fixtures" / "epic7_navigation"
TARGET = "archive:epic7-emulator-5554"


def _fixture(name: str) -> np.ndarray:
    image = imread(FIXTURES / (name + ".png"))
    assert image is not None
    return cv2.cvtColor(image, cv2.COLOR_BGR2RGB)


@pytest.fixture(scope="module")
def lobby():
    return frame_geometry.render_view(_fixture("lobby_bright_illustration_live_20261215"))


def _locate_real_lobby_battle(render: np.ndarray, backend: str) -> ContentReplayClick | None:
    assert not render.flags.writeable
    # The real navigator still supplies some page-order gates through legacy
    # readers. Only the verified native-coordinate result is eligible here.
    report = inspect_native_lobby_battle(render, backend=backend)
    if report["status"] != "same_fallback_and_point":
        return None
    verified = report["verified_point_in_content"]
    assert verified == report["native_evidence"]["point_in_content"]
    return ContentReplayClick(report["shadow_page"], tuple(verified))


def _replay(samples, *, locate, **kwargs):
    source = iter(samples)
    return replay_content_click(
        lambda: next(source), locate, target=TARGET, page="lobby",
        max_age_seconds=4, **kwargs,
    )


@pytest.mark.parametrize("backend", ["pc", "emulator"])
def test_real_expedition_first_hop_records_content_point_on_lobby(lobby, backend):
    # Same real capture replayed at two sample positions to model a stable
    # first hop. It is not evidence of two independent live captures.
    result = _replay(
        [ContentReplayFrame(TARGET, 1, lobby), ContentReplayFrame(TARGET, 2, lobby.copy())],
        locate=lambda frame: _locate_real_lobby_battle(frame, backend),
        monotonic=lambda: 1,
    )
    assert result == ContentReplayClick("lobby", (1818, 486))


@pytest.mark.parametrize("name", ["quick_menu_over_lobby", "arena_mode"])
def test_real_first_hop_does_not_survive_a_new_page(lobby, name):
    wrong_page = frame_geometry.render_view(_fixture(name))
    with pytest.raises(SceneEvidenceUnconfirmed, match="预期页面"):
        _replay(
            [ContentReplayFrame(TARGET, 1, lobby), ContentReplayFrame(TARGET, 2, wrong_page)],
            locate=lambda frame: _locate_real_lobby_battle(frame, "pc"),
            monotonic=lambda: 1,
        )


@pytest.mark.parametrize(("target", "sequence", "domain", "reason"), [
    ("archive:other-window", 2, "content", "目标或坐标域"),
    (TARGET, 1, "content", "未取得更新"),
    (TARGET, 0, "content", "未取得更新"),
    (TARGET, 2, "legacy", "尺寸或类型"),
    (TARGET, 2, "untyped", "目标或坐标域"),
])
def test_rejects_wrong_identity_stale_or_legacy_frames(lobby, target, sequence, domain, reason):
    frame = _fixture("lobby_bright_illustration_live_20261215") if domain == "legacy" else lobby
    candidate = frame if domain == "untyped" else ContentReplayFrame(target, sequence, frame)
    with pytest.raises(SceneEvidenceUnconfirmed, match=reason):
        _replay(
            [ContentReplayFrame(TARGET, 1, lobby), candidate],
            locate=lambda _: ContentReplayClick("lobby", (1818, 486)),
            monotonic=lambda: 1,
        )


@pytest.mark.parametrize("point", [(1920, 0), (0, 1080), (0, -1), (False, 0)])
def test_refuses_points_outside_raw_game(lobby, point):
    with pytest.raises(SceneEvidenceUnconfirmed, match="超出游戏范围"):
        _replay(
            [ContentReplayFrame(TARGET, 1, lobby)],
            locate=lambda _: ContentReplayClick("lobby", point),
            monotonic=lambda: 1,
        )


def test_second_observation_must_confirm_same_point_and_stay_fresh(lobby):
    samples = [ContentReplayFrame(TARGET, 1, lobby), ContentReplayFrame(TARGET, 2, lobby)]
    points = iter([(1818, 486), (1820, 486)])
    with pytest.raises(SceneEvidenceUnconfirmed, match="点击点已变化"):
        _replay(samples, locate=lambda _: ContentReplayClick("lobby", next(points)))
    clock = iter([0.0, 4.01])
    with pytest.raises(SceneEvidenceUnconfirmed, match="证据已经过时"):
        _replay(
            samples, locate=lambda _: ContentReplayClick("lobby", (1818, 486)),
            monotonic=lambda: next(clock),
        )


def test_stop_after_second_capture_prevents_click_simulation(lobby):
    calls = 0

    def stop():
        nonlocal calls
        calls += 1
        if calls == 5:
            raise ManualStop()

    with pytest.raises(ManualStop):
        _replay(
            [ContentReplayFrame(TARGET, 1, lobby), ContentReplayFrame(TARGET, 2, lobby)],
            locate=lambda _: ContentReplayClick("lobby", (1818, 486)),
            check_stop=stop,
        )
    assert calls == 5
