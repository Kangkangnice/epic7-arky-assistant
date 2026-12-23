"""治理机制自己的护栏：防止「规矩还写在文档里、实现却被改回去」。

为什么需要这一层
----------------
2026-11-09 验收发现，文档治理 v1 写得挺完整，却没有任何测试在盯：
生成器会不会被本机临时文件骗、钩子是不是真的会拦、游标是不是又回来了。
规矩一旦被悄悄改回去，其余门禁照样全绿 —— 这是最危险的一种失效。

本文件只做一件事：**每条治理规矩都要能证明「拆掉它就会变红」**。
"""

from __future__ import annotations

from pathlib import Path
import re
import sys
import tomllib

from auto_game_unified.tools import check, doc_review

ROOT = Path(__file__).resolve().parents[1]


def _text(relative: str) -> str:
    return (ROOT / relative).read_text(encoding="utf-8")


# ---------------------------------------------------------------- 现状页口径


def test_reader_pages_keep_developer_commands_out() -> None:
    for page in (
        "docs/STATUS.md", "docs/USER_GUIDE.md",
        "docs/TROUBLESHOOTING.md", "docs/howto/route_change.md",
    ):
        content = _text(page)
        assert "```" not in content, page
        assert "python -m" not in content, page
        assert "runtime_logs/" not in content, page


def test_issue_tracking_does_not_restore_a_separate_backlog() -> None:
    """问题统一由 Issue 管理，旧清单及其文档路径不能重新出现。"""
    retired = "TODO.md"
    assert not (ROOT / "docs" / retired).exists()
    candidates = list(ROOT.glob("*.md")) + list(ROOT.glob("*.py"))
    for directory in ("docs", ".agents", ".github", "games", "core", "desktop", "desktop_qt", "tools", "tests"):
        candidates.extend(
            path for path in (ROOT / directory).rglob("*")
            if path.is_file() and path.suffix in {".md", ".py", ".yml", ".yaml", ".toml", ".json", ".mjs"}
        )
    offenders = [
        str(path.relative_to(ROOT)) for path in candidates
        if path != Path(__file__).resolve() and retired in path.read_text(encoding="utf-8")
    ]
    assert not offenders, f"旧待办文件引用尚未移除：{offenders}"


# ---------------------------------------------------------------- 绕不过去


def test_the_pre_commit_hook_fails_closed() -> None:
    """找不到解释器时拒绝提交，不许静默放行。"""
    src = _text("tools/githooks/pre-commit")
    assert "exit 1" in src
    assert "找不到 python" in src
    assert "跳过检查（不影响提交）" not in src, "fail-open 的老写法又回来了"


def test_check_py_refuses_when_no_test_interpreter() -> None:
    src = _text("tools/check.py")
    assert "拒绝提交：本机找不到装了 pytest 的解释器" in src
    assert "return 1" in src


def test_the_commit_msg_hook_requires_a_review_note() -> None:
    hook = ROOT / "tools" / "githooks" / "commit-msg"
    assert hook.exists(), "提交信息钩子不见了，复审留痕就没人查了"
    src = hook.read_text(encoding="utf-8")
    assert "--require-note" in src
    assert "--staged" in src


def test_ci_has_a_separate_governance_gate() -> None:
    """本地 --no-verify 能跳，干净检出的 CI 不能。"""
    src = _text(".github/workflows/tests.yml")
    assert "Governance gate" in src
    from auto_game_unified.tools.pr_tests import GOVERNANCE
    gate = src.split("- name: Governance gate", 1)[1].split("- name:", 1)[0]
    for name in GOVERNANCE:
        assert f"tests/test_{name}.py" in gate


def test_ci_has_one_owner_for_full_regression():
    src = _text(".github/workflows/tests.yml")
    assert "ready_for_review" in src and "converted_to_draft" in src
    assert "HEAD^1" in src and "merge-base origin/main HEAD" in src
    assert "schedule:" not in src
    assert "queue: max" in src
    plan = src.split("\n  plan:\n", 1)[1].split("\n  full-shards:\n", 1)[0]
    full = src.split("\n  full-shards:\n", 1)[1].split("\n  targeted-shards:\n", 1)[0]
    targeted = src.split("\n  targeted-shards:\n", 1)[1].split("\n  pytest:\n", 1)[0]
    gate = src.split("\n  pytest:\n", 1)[1]
    assert "timeout-minutes: 45" in full
    assert "runs-on: windows-latest" in full
    assert "max-parallel: 4" in full and "shard: [1, 2, 3, 4]" in full
    assert "fail-fast: false" in full and "if-no-files-found: error" in full
    assert "outputs.reused != 'true'" in full and "outputs.mode == 'full'" in full
    assert src.count("tools.full_regression_shards run --shard") == 1
    assert "resubmit" in plan and "Require a valid plan" in plan
    assert "throw '缺少有效的验证范围'" in plan
    # 拒绝未重新送审的候选现在由聚合门禁执行；分片结束不等于允许合并。
    fresh = gate.split("- name: Require a valid and fresh submission", 1)[1].split("- name:", 1)[0]
    assert '"$MODE" == blocked' in fresh
    assert '"$MODE" == resubmit && "$REUSED" != true' in fresh
    assert "exit 1" in fresh

    assert "needs: [candidate, plan, full-shards, targeted-shards]" in gate
    assert "max-parallel: 4" in targeted and "shard: [1, 2, 3, 4]" in targeted
    assert "outputs.reused != 'true'" in targeted
    assert "if-no-files-found: error" in targeted
    assert "tools.full_regression_shards run-targeted" in targeted
    assert "needs.targeted-shards.result" in gate
    assert '"$TARGETED_SHARDS" != success' in gate
    assert "Verify complete targeted-suite coverage" in gate
    assert '--expected-target-hash "$PLANNED_TARGET_HASH"' in gate
    assert "draft-checks" in gate and "'pytest'" in gate
    assert "quick-checks" in gate and "release-regression" in gate
    assert "needs.full-shards.result" in gate
    assert ' "$SHARDS" != success' in gate
    assert "tools.full_regression_shards verify" in gate
    proof = gate.split("- name: Full regression passed", 1)[1]
    assert "if: steps.full_coverage.outcome == 'success'" in proof
    assert _text("tools/githooks/pre-commit").count("tools/check.py --commit") == 2

    vision = _text(".github/workflows/vision-baseline.yml")
    assert "Full offline regression" not in vision
    assert "full-regression:" not in vision
    assert "github.event.pull_request.number" in vision
    assert "Measure seed real frames" in vision


# ---------------------------------------------------------------- 复审即时化


def test_no_cursor_came_back() -> None:
    """游标是「要人记得推进的状态」，不许复活。"""
    src = _text("tools/doc_review.py")
    assert "CURSOR_PATH" not in src
    assert "read_cursor" not in src
    assert "def staged_files" in src
    assert not (ROOT / "docs" / "doc-review-cursor.txt").exists()


def test_the_review_note_is_actually_enforced(monkeypatch, tmp_path: Path) -> None:
    """行为验证：命中规则的提交，没留痕必须被拒、补上才放行。"""
    monkeypatch.setattr(doc_review, "staged_files", lambda: ["core/pc_window.py"])
    message = tmp_path / "COMMIT_EDITMSG"

    message.write_text("修一个窗口问题\n", encoding="utf-8")
    assert doc_review.main(["--staged", "--require-note", str(message)]) == 1

    message.write_text("修一个窗口问题\n\nDoc-reviewed: 无变化\n", encoding="utf-8")
    assert doc_review.main(["--staged", "--require-note", str(message)]) == 0


# ---------------------------------------------------------------- 分类边界


def test_the_index_explains_the_two_new_boundaries() -> None:
    """「决策草稿期」与「已知缺口」这两类边界不许被删掉。"""
    src = _text("docs/README.md")
    assert "Doc-reviewed:" in src
    assert "已知缺口" in src
    assert "草稿期可改正文" in src
    template = _text("docs/decisions/_TEMPLATE.md")
    assert "草稿期" in template


def test_python_baseline_matches_ci_and_static_targets() -> None:
    version = _text(".python-version").strip()
    assert re.fullmatch(r"\d+\.\d+\.\d+", version)
    assert ".".join(map(str, sys.version_info[:3])) == version
    major, minor, _ = version.split(".")
    required_workflows = {"tests.yml", "vision-baseline.yml", "package-smoke.yml", "research-performance.yml"}
    workflows = sorted((ROOT / ".github" / "workflows").glob("*.y*ml"))
    assert required_workflows <= {path.name for path in workflows}
    for path in workflows:
        filename = path.name
        src = path.read_text(encoding="utf-8")
        if filename not in required_workflows and "uses: actions/setup-python@" not in src:
            continue
        assert src.count("uses: actions/setup-python@") == src.count(
            "python-version-file: auto_game_unified/.python-version"
        )
        assert "uses: actions/setup-python@" in src
        assert not re.search(r"^\s*python-version:", src, flags=re.MULTILINE)
        if filename != "tests.yml":
            if filename in required_workflows:
                assert re.search(r"""^\s*-\s+['"]\.python-version['"]\s*$""", src.split("jobs:", 1)[0], flags=re.MULTILINE)
    config = tomllib.loads(_text("pyproject.toml"))["tool"]
    assert config["ruff"]["target-version"] == f"py{major}{minor}"
    assert config["mypy"]["python_version"] == f"{major}.{minor}"


def test_local_pytest_probe_rejects_other_python_versions(monkeypatch) -> None:
    assert check._has_pytest([sys.executable])
    monkeypatch.setattr(check, "required_python_version", lambda: (0, 0, 0))
    assert not check._has_pytest([sys.executable])
