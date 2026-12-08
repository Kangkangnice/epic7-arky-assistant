"""Performance reporting must not narrow or misreport a complete suite."""

import json
from unittest.mock import Mock

from auto_game_unified.tools import measure_full_suite as measure
from auto_game_unified.tools import check


def test_full_command_cannot_select_only_a_subset(tmp_path):
    command = measure.full_command(tmp_path / "junit.xml")
    assert command[-1] == f"{check.PACKAGE}/tests"
    assert "-k" not in command
    assert "-m" in command
    assert any(arg.startswith("--junitxml=") for arg in command)


def test_junit_summary_reports_cases_and_sums_file_times(tmp_path):
    xml = tmp_path / "junit.xml"
    xml.write_text(
        '<testsuites><testsuite>'
        '<testcase classname="pkg.tests.test_a" name="first" time="1.5"/>'
        '<testcase classname="pkg.tests.test_a" name="second" time="2.5"><skipped/></testcase>'
        '<testcase classname="pkg.tests.test_b" name="third" time="3"><failure/></testcase>'
        '</testsuite></testsuites>', encoding="utf-8",
    )
    data = measure.junit_summary(xml)
    assert data["xml_cases"] == 3
    assert data["xml_skipped"] == 1
    assert data["xml_failures"] == 1
    assert data["xml_case_seconds"] == 7
    assert data["file_seconds"] == {"test_a": 4, "test_b": 3}
    assert data["slow_cases"][0]["case"].endswith("::third")


def test_measure_preserves_failure_and_never_invents_missing_metrics(tmp_path, monkeypatch):
    monkeypatch.setenv("PYTEST_ADDOPTS", "-k sample")
    monkeypatch.setenv("EPIC7_CI_PERFORMANCE_DIR", "nested")

    def run(command, *, cwd, env, check):
        assert command[-1].endswith("/tests")
        assert "PYTEST_ADDOPTS" not in env
        assert "EPIC7_CI_PERFORMANCE_DIR" not in env
        assert not check
        assert cwd is not None
        return Mock(returncode=2)

    monkeypatch.setattr(measure.subprocess, "run", run)
    monkeypatch.setattr(measure.subprocess, "check_output", lambda *args, **kwargs: "candidate-sha\n")
    assert measure.measure(tmp_path) == 2
    data = json.loads((tmp_path / "performance.json").read_text(encoding="utf-8"))
    assert data["exit_code"] == 2
    assert data["process_metrics"] is None
    assert data["junit"] is None
    assert len(data["measurement_errors"]) == 4


def test_pr_full_measurement_keeps_failure_and_targeted_scope(tmp_path, monkeypatch):
    from auto_game_unified.tools import pr_tests

    monkeypatch.setattr(pr_tests.sys, "argv", ["pr_tests", "--base", "HEAD^1"])
    monkeypatch.setattr(check, "git", lambda *args: ["core/matcher.py"])
    monkeypatch.setenv("GITHUB_OUTPUT", str(tmp_path / "github-output"))
    monkeypatch.setattr(pr_tests, "plan_pr", lambda files: (None, "full"))
    commands = []

    def run(command, **kwargs):
        commands.append(command)
        return Mock(returncode=2)

    monkeypatch.setattr(pr_tests.subprocess, "run", run)
    monkeypatch.setenv("EPIC7_CI_PERFORMANCE_DIR", str(tmp_path))
    assert pr_tests.main() == 2
    assert commands[-1][1:] == [
        "-m", "auto_game_unified.tools.measure_full_suite",
        "--output", str(tmp_path),
    ]
    assert not (tmp_path / "github-output").exists()

    monkeypatch.setenv("EPIC7_CI_PERFORMANCE_DIR", str(tmp_path))
    monkeypatch.setattr(pr_tests, "plan_pr", lambda files: (["test_check_gate.py"], "targeted"))
    assert pr_tests.main() == 2
    assert commands[-1][-1] == f"{check.PACKAGE}/tests/test_check_gate.py"
    assert not (tmp_path / "github-output").exists()
