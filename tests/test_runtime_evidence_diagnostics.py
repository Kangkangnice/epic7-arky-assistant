import json
from pathlib import Path
from types import SimpleNamespace

import cv2
import numpy as np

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
