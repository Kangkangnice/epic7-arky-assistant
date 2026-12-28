import json
from pathlib import Path
import subprocess
import sys

import cv2
import numpy as np

from auto_game_unified.core.evidence_diagnostics import write_evidence_diagnostic
from auto_game_unified.core.image_io import imwrite
from auto_game_unified.games.epic7.evidence.diagnostics import inspect_profile
from auto_game_unified.games.epic7.evidence.common import (
    AtomEvidence,
    EvidenceProfile,
    EvidenceState,
    PageEvidence,
)


def _profile(tmp_path: Path) -> EvidenceProfile:
    template = np.arange(100, dtype=np.uint8).reshape(10, 10)
    template_rgb = np.repeat(template[:, :, None], 3, axis=2)
    imwrite(
        tmp_path / "anchor.png",
        cv2.cvtColor(template_rgb, cv2.COLOR_RGB2BGR),
    )
    return EvidenceProfile(
        atoms={
            "anchor": AtomEvidence(
                "anchor",
                "anchor.png",
                (10, 10, 20, 20),
                0.9,
                reference_size=(1920, 1080),
            )
        },
        pages=(PageEvidence("sample.page", required=("anchor",)),),
    )


def test_inspect_profile_reports_match_score_and_page_state(tmp_path: Path):
    profile = _profile(tmp_path)
    screen = np.zeros((1080, 1920, 3), dtype=np.uint8)
    template = np.arange(100, dtype=np.uint8).reshape(10, 10)
    screen[10:20, 10:20] = np.repeat(template[:, :, None], 3, axis=2)

    report = inspect_profile(screen, profile, tmp_path)

    assert report.atoms["anchor"].observed is True
    assert report.atoms["anchor"].score >= 0.9
    assert report.pages["sample.page"] is EvidenceState.SAFE


def test_inspect_profile_keeps_score_below_threshold(tmp_path: Path):
    profile = _profile(tmp_path)
    atom = profile.atom("anchor")
    profile = EvidenceProfile(
        atoms={
            "anchor": AtomEvidence(
                atom.key,
                atom.template_path,
                atom.region,
                0.9999,
                reference_size=atom.reference_size,
            )
        },
        pages=profile.pages,
    )
    template = np.arange(100, dtype=np.uint8).reshape(10, 10)
    changed = template.copy()
    changed[:3, :3] = 0
    screen = np.zeros((1080, 1920, 3), dtype=np.uint8)
    screen[10:20, 10:20] = np.repeat(changed[:, :, None], 3, axis=2)

    report = inspect_profile(screen, profile, tmp_path)
    observation = report.atoms["anchor"]

    assert observation.observed is False
    assert observation.score is not None
    assert observation.score < observation.threshold


def test_inspect_profile_honours_the_atom_match_mode(tmp_path: Path):
    """诊断包必须跟路线走**同一个比对口径**。

    画面是「深色噪点底上的一枚白色方块」，模板生在中灰噪点底上：原样比够不着
    阈值，白掩膜比满分。诊断侧要是漏了口径，工具就会报一个比实跑低得多的分数
    —— 排查时等于骗人。

    ⚠️ 两侧底图都必须**有纹理**：``TM_CCOEFF_NORMED`` 减均值除标准差，纯色底
    换成另一个纯色底分数一点都不会掉（实测 1.0000），那样这条用例就白写了。
    """
    rng = np.random.default_rng(4)
    template = rng.integers(110, 190, (6, 6, 3), dtype=np.uint8)
    template[2:4, 2:4] = 255
    imwrite(
        tmp_path / "icon.png",
        cv2.cvtColor(template, cv2.COLOR_RGB2BGR),
    )
    # Constructed diagnostic sample: retain precisely the same local noise and ROI.
    screen = np.zeros((1080, 1920, 3), dtype=np.uint8)
    screen[:20, :20] = rng.integers(0, 80, (20, 20, 3), dtype=np.uint8)
    block = rng.integers(0, 80, (6, 6, 3), dtype=np.uint8)
    block[2:4, 2:4] = 255
    screen[7:13, 7:13] = block

    def build(mode: str) -> EvidenceProfile:
        return EvidenceProfile(
            atoms={
                "icon": AtomEvidence(
                    "icon",
                    "icon.png",
                    (0, 0, 20, 20),
                    0.95,
                    reference_size=(1920, 1080),
                    match_mode=mode,
                )
            }
        )

    masked = inspect_profile(screen, build("white_mask"), tmp_path)
    raw = inspect_profile(screen, build("raw"), tmp_path)

    assert masked.atoms["icon"].observed is True
    assert masked.atoms["icon"].score > 0.99
    assert raw.atoms["icon"].score < 0.95, "原样比这一帧本来就不该过阈"


def test_write_evidence_diagnostic_saves_json_and_crops(tmp_path: Path):
    screen = np.zeros((40, 50, 3), dtype=np.uint8)
    output = write_evidence_diagnostic(
        tmp_path / "diagnostic",
        screen,
        mode="竞技场",
        action="challenge",
        source="arena.list",
        targets=("arena.selected",),
        attempt=2,
        evidence={
            "list_ready": {
                "score": 0.91,
                "threshold": 0.88,
                "observed": True,
            }
        },
        conclusion="来源仍在，目标未进入",
        source_region=(0, 0, 20, 20),
        target_region=(20, 20, 20, 20),
    )

    assert output == tmp_path / "diagnostic" / "evidence.json"
    assert (output.parent / "screen.png").is_file()
    assert (output.parent / "source.png").is_file()
    assert (output.parent / "target.png").is_file()
    payload = json.loads(output.read_text(encoding="utf-8"))
    assert payload["mode"] == "竞技场"
    assert payload["action"] == "challenge"
    assert payload["attempt"] == 2
    assert payload["evidence"]["list_ready"]["score"] == 0.91
    assert payload["conclusion"] == "来源仍在，目标未进入"


def test_check_evidence_rejects_unknown_mode(capsys):
    root = Path(__file__).resolve().parents[1]
    result = subprocess.run(
        [
            sys.executable,
            str(root / "tools" / "check_evidence.py"),
            "--mode",
            "unknown",
            "--screen",
            "missing.png",
        ],
        capture_output=True,
        encoding="utf-8",
        errors="replace",
        check=False,
    )
    assert result.returncode == 2
    assert "不支持的模式" in result.stdout


def test_check_evidence_prints_maintenance_location_and_region():
    root = Path(__file__).resolve().parents[1]
    result = subprocess.run(
        [
            sys.executable,
            str(root / "tools" / "check_evidence.py"),
            "--mode",
            "arena",
            "--screen",
            str(root / "tests" / "fixtures" / "epic7_arena" / "quick_battle_selected_live_20260826.png"),
        ],
        capture_output=True,
        encoding="utf-8",
        errors="replace",
        check=False,
    )

    assert result.returncode == 0
    assert "config=" in result.stdout
    assert "region=" in result.stdout
    assert "reference_size=" in result.stdout
    assert "页面 key=arena.team 状态=SAFE" in result.stdout


def test_selected_page_diagnostics_classify_measured_local_anchor_observations():
    # The CLI's complete original-frame contract is exercised independently.
    # This unique historical detail witness keeps real local scores only.
    from auto_game_unified.games.epic7.arena import ArenaStateMachine, build_templates
    from auto_game_unified.games.epic7.evidence.arena import evaluate_arena_pages
    from auto_game_unified.games.epic7.evidence.common import AtomObservation
    from auto_game_unified.tests.arena_selected_observation import selected_anchor

    root = Path(__file__).resolve().parents[1]
    machine = ArenaStateMachine(build_templates(root / "games" / "epic7" / "templates"))
    observations = {}
    for key in ("challenge", "list_ready"):
        match = selected_anchor(machine, key)
        observations[key] = AtomObservation(
            key, key, "local-selected-witness", machine._REGIONS[key], (1920, 1080),
            machine._THRESHOLDS[key], True, match.score, match.center,
        )
    assert evaluate_arena_pages(observations)["arena.selected"] is EvidenceState.SAFE


def test_check_evidence_survives_a_non_utf8_windows_console(monkeypatch):
    """CI 的英文 Windows 控制台是 cp1252，打印中文不许让脚本以 1 退出。"""
    monkeypatch.setenv("PYTHONIOENCODING", "cp1252")
    root = Path(__file__).resolve().parents[1]
    result = subprocess.run(
        [
            sys.executable,
            str(root / "tools" / "check_evidence.py"),
            "--mode",
            "unknown",
            "--screen",
            "missing.png",
        ],
        capture_output=True,
        encoding="utf-8",
        errors="replace",
        check=False,
    )
    assert result.returncode == 2
    assert "不支持的模式" in result.stdout


def test_diagnostics_measures_alternate_and_missing_optional_exclusion(tmp_path):
    from auto_game_unified.core.visual_evidence import EvidenceTruth

    rng = np.random.default_rng(19)
    primary = rng.integers(0, 256, (10, 10, 3), dtype=np.uint8)
    alternate = rng.integers(0, 256, (10, 10, 3), dtype=np.uint8)
    for name, image in (("primary.png", primary), ("alternate.png", alternate)):
        imwrite(tmp_path / name, cv2.cvtColor(image, cv2.COLOR_RGB2BGR))
    screen = np.zeros((1080, 1920, 3), dtype=np.uint8)
    screen[10:20, 10:20] = alternate
    page = PageEvidence("page", required=("anchor",), forbidden=("modal",))
    profile = EvidenceProfile(
        atoms={
            "anchor": AtomEvidence("anchor", "primary.png", (0, 0, 40, 40), 0.99,
                                   reference_size=(1920, 1080), alt_template_paths=("alternate.png",)),
            "modal": AtomEvidence("modal", "missing.png", (0, 0, 40, 40), 0.99,
                                  required=False, reference_size=(1920, 1080)),
        },
        pages=(page,),
    )
    report = inspect_profile(screen, profile, tmp_path)
    assert report.atoms["anchor"].observed
    assert report.atoms["anchor"].template.endswith("alternate.png")
    assert len(report.candidate_details["anchor"]) == 2
    assert report.strict_pages["page"] is EvidenceState.UNKNOWN
    assert page.evaluate_strict({"anchor": EvidenceTruth.PRESENT,
                                 "modal": EvidenceTruth.ABSENT}) is EvidenceState.SAFE
    assert page.evaluate_strict({"modal": EvidenceTruth.PRESENT}) is EvidenceState.UNSAFE


def test_geometry_writer_rejects_crop_using_different_coordinate_space(tmp_path):
    import pytest

    with pytest.raises(ValueError, match="different evidence coordinate space"):
        write_evidence_diagnostic(
            tmp_path / "mixed", np.zeros((4, 4, 3), dtype=np.uint8),
            mode="arena", action="x", source="a", targets=(), attempt=1,
            evidence={}, conclusion="test", source_region=(1, 1, 1, 1),
            image_coordinate_space="game_content_px", evidence_coordinate_space="community_portrait_px",
        )
    assert not (tmp_path / "mixed").exists()


def test_check_evidence_declares_original_input_domain(tmp_path):
    from auto_game_unified.core.image_io import imread

    root = Path(__file__).resolve().parents[1]
    frame = imread(root / "tests/fixtures/epic7_arena/quick_battle_selected_live_20260826.png")
    assert frame is not None and frame.shape == (1080, 1920, 3)
    raw_path = tmp_path / "原图.png"
    imwrite(raw_path, frame)
    command = [sys.executable, str(root / "tools/check_evidence.py"), "--mode", "arena", "--screen", str(raw_path)]
    checked = subprocess.run(command, capture_output=True, encoding="utf-8", check=False)
    assert checked.returncode == 0, checked.stderr
    assert "image_coordinate_space=game_content_px evidence_coordinate_space=game_content_px" in checked.stdout
    assert "页面 key=arena.team 状态=SAFE" in checked.stdout


def test_check_evidence_rejects_non_original_rgb_without_crop(tmp_path):
    root = Path(__file__).resolve().parents[1]
    wrong = tmp_path / "错误尺寸.png"
    imwrite(wrong, np.zeros((1132, 1982, 3), dtype=np.uint8))
    result = subprocess.run(
        [sys.executable, str(root / "tools/check_evidence.py"), "--mode", "arena", "--screen", str(wrong)],
        capture_output=True, encoding="utf-8", check=False,
    )
    assert result.returncode == 2
    assert "1920×1080" in result.stdout
    assert "状态=SAFE" not in result.stdout


def test_diagnostics_treats_another_orientation_as_unknown(tmp_path):
    from auto_game_unified.core.visual_evidence import EvidenceTruth

    profile = _profile(tmp_path)
    portrait = np.zeros((1920, 1080, 3), dtype=np.uint8)
    report = inspect_profile(portrait, profile, tmp_path)
    assert report.atom_truths["anchor"] is EvidenceTruth.UNKNOWN
    assert report.strict_pages["sample.page"] is EvidenceState.UNKNOWN
