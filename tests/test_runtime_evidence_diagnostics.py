import json
from pathlib import Path
from types import SimpleNamespace

import cv2
import numpy as np

from auto_game_unified.tests import legacy_frame_archive
from auto_game_unified.games.epic7.evidence.diagnostics import (
    save_runtime_evidence_diagnostic,
)
from auto_game_unified.core.image_io import imwrite
from auto_game_unified.core.runtime import Runtime
from auto_game_unified.core.recognition_trace import (
    recognition_scope, recognition_snapshot, record_observation,
)
from auto_game_unified.games.epic7.arena import ArenaRunner, ArenaState
from auto_game_unified.games.epic7.evidence.common import (
    AtomEvidence,
    EvidenceProfile,
    PageEvidence,
)
from auto_game_unified.games.epic7.expedition import ExpeditionRunner, ExpeditionState
from auto_game_unified.games.epic7.hero_synthesis import HeroSynthRunner
from auto_game_unified.games.epic7.runner_base import ModeRunnerBase
from auto_game_unified.games.epic7.story import StoryRunner
from auto_game_unified.games.epic7.transactional_runner_base import (
    TransactionalRunnerBase,
)


class FakeRuntime:
    def __init__(self, diagnostic_dir: Path):
        self.diagnostic_dir = diagnostic_dir
        self.messages = []

    def log(self, message: str) -> None:
        self.messages.append(message)

    def save_diagnostic(self, label: str, screen: np.ndarray) -> Path:
        path = self.diagnostic_dir / f"{label}.png"
        path.parent.mkdir(parents=True, exist_ok=True)
        imwrite(path, cv2.cvtColor(screen, cv2.COLOR_RGB2BGR))
        return path


def _profile(tmp_path: Path) -> tuple[EvidenceProfile, np.ndarray]:
    template = np.arange(100, dtype=np.uint8).reshape(10, 10)
    template_rgb = np.repeat(template[:, :, None], 3, axis=2)
    imwrite(
        tmp_path / "anchor.png",
        cv2.cvtColor(template_rgb, cv2.COLOR_RGB2BGR),
    )
    screen = np.zeros((40, 40, 3), dtype=np.uint8)
    screen[10:20, 10:20] = template_rgb
    profile = EvidenceProfile(
        atoms={
            "anchor": AtomEvidence(
                "anchor",
                "anchor.png",
                (10, 10, 20, 20),
                0.90,
                reference_size=(40, 40),
            )
        },
        pages=(PageEvidence("sample.page", required=("anchor",)),),
        config_path="games/epic7/evidence/sample.py",
        template_root=tmp_path,
    )
    return profile, screen


def test_runtime_evidence_diagnostic_writes_self_contained_profile_report(tmp_path):
    profile, screen = _profile(tmp_path)
    runtime = FakeRuntime(tmp_path / "diagnostics")
    legacy = runtime.save_diagnostic("timeout_list", screen)

    output = save_runtime_evidence_diagnostic(
        runtime,
        screen,
        profile,
        legacy_path=legacy,
        mode="主线",
        action="start_mission",
        source="story.ready",
        targets=("story.battle",),
        attempt=4,
        conclusion="目标页面未出现",
    )

    assert output == legacy.with_suffix("") / "evidence.json"
    assert (output.parent / "screen.png").is_file()
    payload = json.loads(output.read_text(encoding="utf-8"))
    assert payload["evidence"]["profile"]["config"] == profile.config_path
    assert payload["evidence"]["atoms"]["anchor"]["region"] == [10, 10, 20, 20]
    assert payload["evidence"]["atoms"]["anchor"]["score"] >= 0.90
    assert payload["evidence"]["pages"]["sample.page"]["state"] == "SAFE"


def test_runtime_evidence_diagnostic_resolves_relative_legacy_path_under_runtime_dir(
    tmp_path, monkeypatch
):
    profile, screen = _profile(tmp_path)
    runtime = FakeRuntime(tmp_path / "diagnostics")
    monkeypatch.chdir(tmp_path)
    runtime.save_diagnostic("relative", screen)

    output = save_runtime_evidence_diagnostic(
        runtime,
        screen,
        profile,
        legacy_path=Path("relative.png"),
        mode="竞技场",
        action="refresh-opponents",
        source="arena.list",
        targets=("arena.list",),
        attempt=1,
        conclusion="目标页面未出现",
    )

    assert output == runtime.diagnostic_dir / "relative" / "evidence.json"


def test_runtime_prunes_evidence_directory_with_legacy_png(tmp_path):
    profile, screen = _profile(tmp_path)
    diagnostic_dir = tmp_path / "diagnostics"
    runtime = Runtime(
        lambda: screen,
        lambda point: None,
        diagnostic_dir=diagnostic_dir,
        diagnostic_limit=2,
    )
    saved = []
    for index in range(3):
        legacy = runtime.save_diagnostic(f"failure_{index}", screen)
        output = save_runtime_evidence_diagnostic(
            runtime,
            screen,
            profile,
            legacy_path=legacy,
            mode="主线",
            action="observe",
            source="story.page",
            targets=(),
            attempt=1,
            conclusion="页面失败",
        )
        assert output is not None
        saved.append((legacy, output.parent))

    assert not saved[0][0].exists()
    assert not saved[0][1].exists()
    assert all(path.exists() and directory.exists() for path, directory in saved[1:])


def test_runtime_evidence_diagnostic_never_raises_when_failure_log_also_fails(
    tmp_path,
):
    profile, screen = _profile(tmp_path)
    missing_profile = EvidenceProfile(
        atoms={
            "missing": AtomEvidence(
                "missing", "missing.png", (0, 0, 10, 10), 0.90
            )
        },
        config_path=profile.config_path,
        template_root=tmp_path,
    )
    runtime = FakeRuntime(tmp_path / "diagnostics")
    legacy = runtime.save_diagnostic("missing_template", screen)
    runtime.log = lambda message: (_ for _ in ()).throw(RuntimeError("log failed"))

    output = save_runtime_evidence_diagnostic(
        runtime,
        screen,
        missing_profile,
        legacy_path=legacy,
        mode="远征",
        action="observe",
        source="expedition.page",
        targets=(),
        attempt=1,
        conclusion="页面失败",
    )

    assert output is None


def test_diagnostic_label_with_path_separator_still_lands_as_one_file(tmp_path):
    """多目标标签里的 ``/`` 不能把诊断落点变成**不存在的子目录**。

    2026-10-03 实测：导航拼 ``f"navigation_{source}_to_{target_label}_failed"``，
    而 ``target_label = "/".join(targets)`` —— 多目标（``battle_menu/season_menu``）
    时这个 ``/`` 被 ``Path`` 当**目录分隔符**，落点变成不存在的子目录 ⇒
    ``cv2.imwrite`` 失败 ⇒ 抛「诊断截图保存失败」。而它是在处理**另一个失败**的过程中
    抛的 ⇒ **把真正的「导航转场失败」盖掉**（远征 21:10:43 日志里只剩存图失败）。
    """
    screen = np.zeros((20, 20, 3), dtype=np.uint8)
    runtime = Runtime(
        lambda: screen,
        lambda point: None,
        dry_run=True,
        diagnostic_dir=tmp_path / "diagnostics",
    )

    path = runtime.save_diagnostic(
        "navigation_lobby_to_battle_menu/season_menu_failed", screen
    )

    assert path.is_file()
    assert path.parent == runtime.diagnostic_dir
    assert "/" not in path.name and "\\" not in path.name


def test_formal_route_failure_entry_points_write_evidence_packs(tmp_path):
    profile, screen = _profile(tmp_path)
    runtime = FakeRuntime(tmp_path / "diagnostics")
    machine = SimpleNamespace(
        templates=SimpleNamespace(evidence=profile),
        state=SimpleNamespace(value="list"),
    )

    base = object.__new__(ModeRunnerBase)
    base.machine = machine
    base.runtime = runtime
    base._MODE_LABEL = "主线"
    legacy = runtime.save_diagnostic("story_timeout", screen)
    story_output = base._save_failure_diagnostic(
        legacy, screen, action=None, attempt=1, conclusion="页面超时"
    )

    arena = object.__new__(ArenaRunner)
    arena.machine = SimpleNamespace(
        templates=SimpleNamespace(evidence=profile),
        state=ArenaState.LIST,
    )
    arena.runtime = runtime
    legacy = runtime.save_diagnostic("arena_timeout", screen)
    arena_output = arena._save_failure_diagnostic(
        legacy, screen, action=None, attempt=1, conclusion="页面超时"
    )

    expedition = object.__new__(ExpeditionRunner)
    expedition.machine = SimpleNamespace(
        templates=SimpleNamespace(evidence=profile),
        state=ExpeditionState.HOME,
    )
    expedition.runtime = runtime
    # ⚠️ 2026-09-26：远征的失败诊断入口从自有方法 ``_diagnostic(label)`` 并入了
    # ``TransactionalRunnerBase._save_failure_diagnostic(label, ...)``。
    # 两族的**同名方法签名不同**，各自自洽：本族（远征/竞技场迁移后）收 label、
    # 自己落盘；``ModeRunnerBase`` 那一支（主线/杂交/骑士团……）收已存好的路径。
    expedition_output = expedition._save_failure_diagnostic(
        "expedition_timeout", screen
    )

    assert story_output.is_file()
    assert arena_output.is_file()
    assert expedition_output.is_file()
    assert (runtime.diagnostic_dir / "expedition_timeout" / "evidence.json").is_file()
    assert issubclass(StoryRunner, ModeRunnerBase)
    assert issubclass(HeroSynthRunner, ModeRunnerBase)
    # 远征走的是**另一族**主循环 —— 它是本用例唯一不继承 ModeRunnerBase 的路线。
    assert issubclass(ExpeditionRunner, TransactionalRunnerBase)
    assert not issubclass(ExpeditionRunner, ModeRunnerBase)


def test_missing_optional_template_is_exported_as_unknown(tmp_path):
    profile, screen = _profile(tmp_path)
    profile = EvidenceProfile(
        atoms={
            **profile.atoms,
            "missing": AtomEvidence(
                "missing", "missing.png", (0, 0, 20, 20), 0.90,
                required=False, reference_size=(40, 40),
            ),
        },
        pages=profile.pages,
        config_path=profile.config_path,
        template_root=tmp_path,
    )
    runtime = FakeRuntime(tmp_path / "diagnostics")
    legacy = runtime.save_diagnostic("missing", screen)
    output = save_runtime_evidence_diagnostic(
        runtime, screen, profile, legacy_path=legacy, mode="主线",
        action="observe", source="story.page", targets=(), attempt=1,
        conclusion="页面验收未通过",
    )
    assert output is not None
    atoms = json.loads(output.read_text(encoding="utf-8"))["evidence"]["atoms"]
    assert atoms["anchor"]["truth"] == "PRESENT"
    assert atoms["anchor"]["observed"] is True
    assert atoms["missing"]["truth"] == "UNKNOWN"
    assert atoms["missing"]["observed"] is None
    assert atoms["missing"]["score"] is None


def test_diagnostic_remeasurement_does_not_enter_runtime_recognition_trace(tmp_path):
    profile, screen = _profile(tmp_path)
    runtime = FakeRuntime(tmp_path / "diagnostics")
    legacy = runtime.save_diagnostic("trace", screen)
    with recognition_scope():
        record_observation("runtime_anchor", "raw", "hit", frame=screen, details={})
        before = recognition_snapshot()
        output = save_runtime_evidence_diagnostic(
            runtime, screen, profile, legacy_path=legacy, mode="主线",
            action="observe", source="story.page", targets=(), attempt=1,
            conclusion="页面验收未通过",
        )
        assert output is not None
        assert recognition_snapshot() == before


def test_original_landscape_evidence_matches_archived_sanctuary_and_exports_space(tmp_path, monkeypatch):
    from auto_game_unified.core import frame_geometry
    from auto_game_unified.core.image_io import imread
    from auto_game_unified.core.matcher import matching_backend
    from auto_game_unified.desktop.report import _failure_summary, _top_scores
    from auto_game_unified.games.epic7.evidence.diagnostics import inspect_profile
    from auto_game_unified.games.epic7.evidence.sanctuary import build_sanctuary_evidence
    from auto_game_unified.tests.fixture_images import read_rgb_fixture

    root = Path(__file__).resolve().parents[1]
    source = read_rgb_fixture(root / "tests/fixtures/epic7_sanctuary/home.png", crop_to_reference=False)
    raw = frame_geometry.render_view(source).copy()
    original = legacy_frame_archive.embed_render_frame(raw)
    profile = build_sanctuary_evidence(root / "games/epic7/templates/sanctuary")

    def forbid_canvas(*_a, **_kw):
        raise AssertionError("diagnostic measurement must not rebuild the whole canvas")

    scan = frame_geometry.render_roi_for_legacy_region

    def bounded(frame, roi, **kw):
        assert roi[2] * roi[3] < 1982 * 1132
        return scan(frame, roi, **kw)

    monkeypatch.setattr(legacy_frame_archive, "embed_render_frame", forbid_canvas)
    monkeypatch.setattr(frame_geometry, "render_roi_for_legacy_region", bounded)
    for backend in ("pc", "emulator"):
        with matching_backend(backend):
            before = inspect_profile(original, profile, profile.template_root)
            after = inspect_profile(raw, profile, profile.template_root, content_pixels=True)
            assert before.pages == after.pages
            assert before.atom_truths == after.atom_truths
            assert before.strict_pages == after.strict_pages
            for key, old in before.atoms.items():
                measured = after.atoms[key]
                assert measured.score == old.score and measured.scale == old.scale
                assert measured.reference_size == frame_geometry.RENDER_SIZE
                assert measured.region == frame_geometry.clip_legacy_region_to_render(old.region)
                if old.center is not None:
                    assert measured.center == frame_geometry.to_render_point(old.center)
            assert after.atoms["forest_row"].score >= .99
            assert after.pages["sanctuary.home"].value == "SAFE"
            runtime = FakeRuntime(tmp_path / backend)
            existing = runtime.save_diagnostic("actual", original)
            output = save_runtime_evidence_diagnostic(
                runtime, original, profile, legacy_path=existing, mode="sanctuary",
                action="open-sanctuary", source="lobby", targets=("sanctuary.home",),
                attempt=1, conclusion="archive",
            )
        assert output is not None
        path = output.parent / "screen.png"
        np.testing.assert_array_equal(cv2.cvtColor(imread(path), cv2.COLOR_BGR2RGB), raw)
        payload = json.loads(output.read_text(encoding="utf-8"))
        assert payload["evidence"]["atoms"]["forest_row"]["center"] == [1786, 260]
        assert payload["evidence"]["atoms"]["forest_row"]["region"] == [1650, 228, 270, 70]
        assert payload["evidence"]["pages"]["sanctuary.home"]["state"] == "SAFE"
        assert payload["image_coordinate_space"] == "game_content_px"
        assert payload["evidence_coordinate_space"] == "game_content_px"
        assert _failure_summary(payload, output.parent, tmp_path, ())["image_coordinate_space"] == "game_content_px"
        assert all(row["coordinate_space"] == "game_content_px" for row in _top_scores(payload))


def test_raw_diagnostics_rejects_full_or_padding_only_windows_without_allocating(tmp_path, monkeypatch):
    from auto_game_unified.core import frame_geometry
    from auto_game_unified.core.visual_evidence import EvidenceTruth
    from auto_game_unified.games.epic7.evidence.diagnostics import inspect_profile

    def forbidden(*_a, **_kw):
        raise AssertionError("unsupported domains must not enter the crop helper")

    monkeypatch.setattr(frame_geometry, "render_roi_for_legacy_region", forbidden)
    profile = EvidenceProfile(
        atoms={
            key: AtomEvidence(key, "does-not-need-a-template.png", region, .8)
            for key, region in (
                ("full", (0, 0, 3000, 3000)), ("top", (0, 0, 20, 52)),
                ("right", (1920, 52, 20, 10)),
            )
        },
        pages=(PageEvidence("cant-confirm", required=("full",), forbidden=("top",)),),
        config_path="test",
    )
    raw = np.zeros((1080, 1920, 3), dtype=np.uint8)
    observation = inspect_profile(raw, profile, tmp_path, content_pixels=True)
    assert set(observation.atom_truths.values()) == {EvidenceTruth.UNKNOWN}
    assert observation.pages["cant-confirm"].value == "UNKNOWN"
    assert all(row.score is None and row.center is None for row in observation.atoms.values())


def test_raw_diagnostics_does_not_read_unsupported_blocker_as_absent(tmp_path):
    from auto_game_unified.core.visual_evidence import EvidenceTruth
    from auto_game_unified.games.epic7.evidence.diagnostics import inspect_profile

    image = np.random.default_rng(1).integers(0, 255, (12, 12, 3), dtype=np.uint8)
    imwrite(tmp_path / "positive.png", cv2.cvtColor(image, cv2.COLOR_RGB2BGR))
    raw = np.zeros((1080, 1920, 3), dtype=np.uint8)
    raw[20:32, 10:22] = image
    profile = EvidenceProfile(
        atoms={
            "ready": AtomEvidence("ready", "positive.png", (10, 72, 12, 12), .8),
            "blocking": AtomEvidence("blocking", "unused.png", (0, 0, 1982, 1132), .8),
        },
        pages=(PageEvidence("ready", required=("ready",), forbidden=("blocking",)),),
    )
    result = inspect_profile(raw, profile, tmp_path, content_pixels=True)
    assert result.atom_truths["ready"] is EvidenceTruth.PRESENT
    assert result.atom_truths["blocking"] is EvidenceTruth.UNKNOWN
    assert result.pages["ready"].value == "UNKNOWN"


def test_buffered_report_separates_original_evidence_from_legacy_operation_frame(tmp_path, monkeypatch):
    from zipfile import ZipFile

    from auto_game_unified.core import frame_geometry
    from auto_game_unified.desktop.report import export_failure_report
    from auto_game_unified.games.epic7.evidence.sanctuary import build_sanctuary_evidence
    from auto_game_unified.tests.fixture_images import read_rgb_fixture

    repo = Path(__file__).resolve().parents[1]
    archive = read_rgb_fixture(repo / "tests/fixtures/epic7_sanctuary/home.png", crop_to_reference=False)
    raw = frame_geometry.render_view(archive)
    padded = legacy_frame_archive.embed_render_frame(raw)
    incident = tmp_path / "first-failure.zip"
    monkeypatch.setenv("EPIC7_FAILURE_WINDOW", str(incident))
    runtime = Runtime(lambda: padded, lambda _point: None, emit=lambda _msg: None,
                      diagnostic_dir=tmp_path / "runtime_diagnostics/epic7_sanctuary")
    screen = runtime.capture()
    runtime.click((1786, 312), "fixture-operation")
    legacy_path = runtime.save_diagnostic("fixture-failure", screen)
    assert save_runtime_evidence_diagnostic(
        runtime, screen, build_sanctuary_evidence(repo / "games/epic7/templates/sanctuary"),
        legacy_path=legacy_path, mode="sanctuary", action="fixture-operation",
        source="sanctuary.home", targets=(), attempt=1, conclusion="test",
    ) is not None
    runtime.record_failure(RuntimeError("fixture-failure"))
    output = export_failure_report(
        root=tmp_path, modes=("sanctuary",), backend="emulator", pc_input_mode="background",
        exit_code=1, last_output="fixture-failure", incident_path=incident,
    )
    with ZipFile(output) as bundle:
        payload = json.loads(bundle.read(f"{output.stem}/report.json"))
        assert payload["failure"]["image_coordinate_space"] == "game_content_px"
        assert payload["failure"]["evidence_coordinate_space"] == "game_content_px"
        operation = payload["operations"][-1]
        operation_image = cv2.imdecode(np.frombuffer(bundle.read(f"{output.stem}/" + operation["image"]), np.uint8), 1)
        evidence_path = f'frames/{payload["failure"]["evidence_dir"]}/screen.png'
        evidence_image = cv2.imdecode(np.frombuffer(bundle.read(f"{output.stem}/{evidence_path}"), np.uint8), 1)
        assert operation_image.shape == padded.shape
        np.testing.assert_array_equal(cv2.cvtColor(evidence_image, cv2.COLOR_BGR2RGB), raw)


def test_original_runtime_annotates_only_observed_input_images(tmp_path, monkeypatch):
    from zipfile import ZipFile

    from auto_game_unified.core.failure_history import operation_basis
    from auto_game_unified.core.runtime import SceneEvidenceUnconfirmed

    game = np.zeros((1080, 1920, 3), np.uint8)
    unrelated = game.copy()
    portrait = np.zeros((1920, 1080, 3), np.uint8)
    incident = tmp_path / "input-images.zip"
    monkeypatch.setenv("EPIC7_FAILURE_WINDOW", str(incident))
    inputs = iter((game, portrait))
    runtime = Runtime(lambda: next(inputs), lambda _point: None, emit=lambda _: None,
                      diagnostic_dir=tmp_path / "runtime_diagnostics/epic7_sanctuary",
                      raw_landscape_capture=True)
    assert runtime.capture() is game
    with operation_basis(runtime, game):
        runtime.click((1786, 312), "confirmed")
    with operation_basis(runtime, unrelated):
        runtime.click((1786, 312), "unrelated-copy")
    runtime.click((1786, 312), "most-recent")
    import pytest
    with pytest.raises(SceneEvidenceUnconfirmed, match="原图取图"):
        runtime.capture()
    assert runtime.last_frame() is game
    runtime.record_failure(RuntimeError("fixture failure"))
    with ZipFile(incident) as archive:
        operations = json.loads(archive.read("incident.json"))["operations"]
    assert [op.get("image_coordinate_space") for op in operations] == ["game_content_px", None, "game_content_px"]
    assert all(op["point_coordinate_space"] == "legacy_canvas_px" for op in operations)
    assert [op["frame_relation"] for op in operations] == ["decision_frame", "decision_frame", "last_capture_only"]
