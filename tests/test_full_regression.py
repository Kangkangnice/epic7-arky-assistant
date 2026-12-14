"""只有可核实的同树、同环境完整通过记录才能免跑标签全量。"""

from __future__ import annotations

from urllib.parse import parse_qs, urlsplit

import pytest

from auto_game_unified.tools import full_regression


def test_fingerprint_changes_with_tree_and_test_environment():
    baseline = full_regression.fingerprint("tree-a", ["Windows", "image-1", "3.11", "pytest==9"])
    for tree, environment in (
        ("tree-b", ["Windows", "image-1", "3.11", "pytest==9"]),
        ("tree-a", ["Windows", "image-2", "3.11", "pytest==9"]),
        ("tree-a", ["Windows", "image-1", "3.12", "pytest==9"]),
        ("tree-a", ["Windows", "image-1", "3.11", "pytest==8"]),
    ):
        assert full_regression.fingerprint(tree, environment) != baseline


@pytest.mark.parametrize(
    ("job_name", "job_result", "step_name", "step_result", "reused"),
    [
        ("pytest", "success", "Full regression passed (match)", "success", True),
        ("pytest", "success", "Full regression passed (different)", "success", False),
        ("pytest", "success", "Full regression passed (match)", "skipped", False),
        ("pytest", "failure", "Full regression passed (match)", "success", False),
        ("quick-checks", "success", "Full regression passed (match)", "success", False),
        ("pytest", "success", "Run PR regression", "success", False),
    ],
)
def test_release_accepts_only_successful_full_evidence_for_same_identity(
    job_name, job_result, step_name, step_result, reused,
):
    jobs = {
        "jobs": [{
            "name": job_name, "conclusion": job_result,
            "steps": [{"name": step_name, "conclusion": step_result}],
        }],
    }

    def api(endpoint):
        path = urlsplit(endpoint)
        if path.path.endswith("/commits/tag-sha/pulls"):
            return [{
                "merged_at": "2026-12-06", "merge_commit_sha": "tag-sha",
                "base": {"ref": "main"}, "head": {"sha": "pr-sha"},
            }]
        if path.path.endswith("/actions/workflows/tests.yml/runs"):
            query = parse_qs(path.query)
            if query["head_sha"] == ["pr-sha"] and query["event"] == ["pull_request"]:
                return {"workflow_runs": [{"id": 51, "run_attempt": 2, "conclusion": "success"}]}
            return {"workflow_runs": []}
        assert path.path.endswith("/actions/runs/51/attempts/2/jobs")
        return jobs

    assert full_regression.find_prior_full(api, "tag-sha", "match") == (51 if reused else None)


@pytest.mark.parametrize("tested_revision", ["tag-sha", "candidate-sha"])
def test_tag_can_reuse_a_manual_full_pass_on_its_release_candidate(tested_revision):
    def api(endpoint):
        path = urlsplit(endpoint)
        if path.path.endswith("/commits/tag-sha/pulls"):
            return [{
                "merged_at": "2026-12-06", "merge_commit_sha": "tag-sha",
                "base": {"ref": "main"}, "head": {"sha": "candidate-sha"},
            }]
        if path.path.endswith("/actions/workflows/tests.yml/runs"):
            query = parse_qs(path.query)
            if query["head_sha"] == [tested_revision] and query["event"] == ["workflow_dispatch"]:
                return {"workflow_runs": [{"id": 42, "run_attempt": 1, "conclusion": "success"}]}
            return {"workflow_runs": []}
        assert path.path.endswith("/actions/runs/42/attempts/1/jobs")
        return {"jobs": [{
            "name": "release-regression", "conclusion": "success",
            "steps": [{"name": "Full regression passed (match)", "conclusion": "success"}],
        }]}

    assert full_regression.find_prior_full(api, "tag-sha", "match") == 42



def test_unavailable_evidence_leaves_release_full_enabled(monkeypatch, tmp_path):
    output = tmp_path / "github-output"
    monkeypatch.setenv("GITHUB_OUTPUT", str(output))
    monkeypatch.setattr(full_regression.sys, "argv", ["full_regression", "--reuse"])
    monkeypatch.setattr(full_regression, "current_identity", lambda: ("tag-sha", "match"))

    def unavailable(_endpoint):
        raise OSError("unavailable")

    monkeypatch.setattr(full_regression, "github_api", unavailable)
    assert full_regression.main() == 0
    assert output.read_text(encoding="utf-8") == "key=match\n"


@pytest.mark.parametrize(("marker", "expected"), [
    ("Targeted regression passed (scope)", "targeted"),
    ("Full regression passed (exact)", "full"),
    ("Business regression passed (business)", "docs"),
    ("Full regression passed (wrong)", None),
])
def test_same_pr_scope_and_docs_are_not_release_evidence(marker, expected):
    job = {"name": "pytest", "conclusion": "success",
           "steps": [{"name": marker, "conclusion": "success"}]}
    assert full_regression.match_job(job, "exact", "scope", "business") == expected
    assert full_regression.match_job(job, "exact", None, None) == ("full" if expected == "full" else None)
    job["conclusion"] = "cancelled"
    assert full_regression.match_job(job, "exact", "scope", "business") is None


def test_pr_reuses_same_branch_result_only_for_exact_selection(monkeypatch):
    monkeypatch.setenv("PR_HEAD", "topic")
    def api(endpoint):
        path = urlsplit(endpoint)
        if path.path.endswith("/actions/workflows/tests.yml/runs"):
            query = parse_qs(path.query)
            assert query["head_sha"] == ["topic"]
            return {"workflow_runs": [{"id": 11, "run_attempt": 1, "conclusion": "success"}]}
        assert path.path.endswith("/actions/runs/11/attempts/1/jobs")
        return {"jobs": [{"name": "quick-checks", "conclusion": "success",
                          "steps": [{"name": "Targeted regression passed (sel)", "conclusion": "success"}]}]}

    prior = full_regression.prior_result
    assert prior(api, "merge", "exact", "sel") == (11, "targeted")
    assert prior(api, "merge", "exact", "other") == (None, None)
    assert prior(api, "merge", "exact") == (None, None)


def test_document_exception_cannot_cross_pull_requests(monkeypatch):
    monkeypatch.setenv("PR_HEAD", "topic")
    monkeypatch.setenv("GITHUB_HEAD_REF", "branch")
    monkeypatch.setenv("PR_NUMBER", "7")

    def api(endpoint):
        path = urlsplit(endpoint)
        if path.path.endswith("/actions/workflows/tests.yml/runs"):
            if "branch" not in parse_qs(path.query):
                return {"workflow_runs": []}
            return {"workflow_runs": [{"id": 12, "run_attempt": 1, "conclusion": "success",
                                       "pull_requests": [{"number": 7}]}]}
        return {"jobs": [{"name": "pytest", "conclusion": "success",
                          "steps": [{"name": "Business regression passed (body)", "conclusion": "success"}]}]}

    prior = full_regression.prior_result
    assert prior(api, "sha", "exact", business="body") == (12, "docs")
    monkeypatch.setenv("PR_NUMBER", "8")
    assert prior(api, "sha", "exact", business="body") == (None, None)
