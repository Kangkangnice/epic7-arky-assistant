"""Exploratory scale report: measure one-sided spans without claiming symmetric coverage."""

from types import SimpleNamespace

import numpy as np
import pytest

from auto_game_unified.tools import check, report_scale_margin as report


def _measurement(_screen, template, *, template_scale=1.0, **_kwargs):
    """Controlled asymmetric positive plateau, plus a narrow one-point plateau."""
    scale = round(template_scale, 2)
    if int(template[0, 0, 0]) == 1:
        scores = {0.98: 0.81, 0.99: 0.86, 1.00: 0.91, 1.01: 0.95, 1.02: 0.99}
    else:
        scores = {1.00: 0.91}
    return SimpleNamespace(score=scores.get(scale, 0.40))


def _atom(name):
    return SimpleNamespace(
        template_path=f"{name}.png", threshold=0.80, region=(0, 0, 10, 10),
        reference_size=(10, 10), match_mode="raw",
    )


def test_plateau_retains_larger_one_sided_span_not_symmetric_width(monkeypatch):
    monkeypatch.setattr(report, "find_best_template", _measurement)
    screen = np.zeros((10, 10, 3), dtype=np.uint8)
    first = np.ones((2, 2, 3), dtype=np.uint8)
    second = np.full((2, 2, 3), 2, dtype=np.uint8)
    assert report.plateau(_atom("wide"), first, screen) == pytest.approx((0.99, 0.04))
    assert report.plateau(_atom("narrow"), second, screen) == pytest.approx((0.91, 0.00))


def test_report_output_keeps_numeric_band_and_labels_actual_one_sided_scope(
    monkeypatch, tmp_path, capsys,
):
    root = tmp_path / "templates"
    route_dir = root / "sample"
    route_dir.mkdir(parents=True)
    (route_dir / "wide.png").touch()
    (route_dir / "narrow.png").touch()
    fixture_root = tmp_path / "fixtures"
    frame_dir = fixture_root / "sample_frames"
    frame_dir.mkdir(parents=True)
    (frame_dir / "one.png").touch()
    atoms = {name: _atom(name) for name in ("wide", "narrow")}
    monkeypatch.setattr(report, "ROUTES", {"sample": (lambda _: SimpleNamespace(atoms=atoms), "sample_frames")})
    monkeypatch.setattr(report, "TEMPLATES", root)
    monkeypatch.setattr(report, "FIXTURES", fixture_root)
    monkeypatch.setattr(report, "resolve_template_dir", lambda base, _backend: base)
    monkeypatch.setattr(report, "load_rgb", lambda path: (
        np.ones((2, 2, 3), dtype=np.uint8) if path.stem == "wide"
        else np.full((2, 2, 3), 2, dtype=np.uint8) if path.stem == "narrow"
        else np.zeros((10, 10, 3), dtype=np.uint8)
    ))
    monkeypatch.setattr(report, "find_best_template", _measurement)

    assert report.main(["report_scale_margin", "pc"]) == 0
    output = capsys.readouterr().out
    summary, narrow_candidates = output.split("=== 当前夹具最大单侧连续过阈跨度 < 0.02 的抽查候选 ===")
    assert "最高0.9900 最大单侧连续过阈跨度=0.04" in summary
    assert "最高0.9100 最大单侧连续过阈跨度=0.00" in summary
    assert "narrow" in narrow_candidates and "wide" not in narrow_candidates
    assert "单侧跨度=0.00" in narrow_candidates
    assert "±" not in output


def test_tool_only_change_selects_its_specific_regression():
    picked, _, warnings = check.plan_tests(
        ["tools/report_scale_margin.py"], ["test_report_scale_margin.py", "test_route_compliance.py"],
    )
    assert picked == ["test_report_scale_margin.py"]
    assert not warnings
