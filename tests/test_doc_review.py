"""文档漂移审查工具的护栏。

分两半：
- **纯函数**（``affected_docs`` / ``review_note_missing``）：不碰 git 不碰磁盘，拿假数据验；
- **接线**（映射表里的文档是否还存在、关键路径有没有规则）：这类错误不会自己冒出来，
  必须有人守着 —— 比如某份维护手册改了名，映射表还指着旧名字，工具就静默少提醒一份。
"""

from __future__ import annotations

from pathlib import Path

import pytest

from auto_game_unified.tools import doc_review

ROOT = Path(__file__).resolve().parents[1]


# ---------------------------------------------------------------- 映射规则


def test_a_route_module_points_at_its_own_manual_and_the_status_page() -> None:
    docs = doc_review.affected_docs(["games/epic7/arena.py"])
    assert "docs/maintenance/arena.md" in docs, "改竞技场模块却没提醒去看竞技场手册"
    assert "docs/STATUS.md" in docs, "改路线模块不会影响放行名单吗？至少该看一眼 STATUS"


@pytest.mark.parametrize(
    ("changed_file", "manual"),
    [
        ("games/epic7/craft_equipment.py", "docs/maintenance/craft_equipment.md"),
        ("games/epic7/penguin_purchase.py", "docs/maintenance/penguin_purchase.md"),
        ("games/epic7/community_pages.py", "docs/maintenance/community_checkin.md"),
        ("games/epic7/shop_refresh.py", "docs/maintenance/shop_refresh.md"),
        ("games/epic7/evidence/shop_refresh.py", "docs/maintenance/shop_refresh.md"),
    ],
)
def test_route_changes_include_their_specialized_manual(changed_file: str, manual: str) -> None:
    assert manual in doc_review.affected_docs([changed_file])


def test_only_tools_with_documented_contracts_require_review() -> None:
    docs = doc_review.affected_docs(
        ["tests/test_arena.py", "tools/_private_probe.py", "runtime_logs/a.py"]
    )
    assert docs == [], f"这些路径不该映射到文档，却给出 {docs}"
    for tool in ("tools/check.py", "tools/pr_tests.py"):
        assert doc_review.affected_docs([tool]) == ["CONTRIBUTING.md"]


def test_docs_do_not_remind_you_to_read_themselves() -> None:
    """改文档本身不需要「提醒你去复审文档」。"""
    assert doc_review.affected_docs(["docs/ARCHITECTURE.md"]) == []


def test_shared_modules_pull_in_the_contract_docs() -> None:
    docs = doc_review.affected_docs(["core/matcher.py"])
    assert "docs/ARCHITECTURE.md" in docs
    assert "docs/TRANSITION_CONTRACTS.md" in docs


def test_pc_changes_remind_you_of_the_pc_guide() -> None:
    """反向验证：PC 主文档自称唯一权威，改了窗口层就必须提醒复审它。

    2026-11-08 治理时发现映射表 0 条指向它 —— 也就是说这份 666 行文档
    当时没有任何机制会让人回头看。守卫的就是「补了规则又悄悄删掉」。
    """
    for changed in (
        "core/pc_window.py",
        "games/epic7/template_paths.py",
        "games/epic7/templates/story/home.png",
        "desktop/catalog.py",
        "main.py",
    ):
        docs = doc_review.affected_docs([changed])
        assert "docs/PC_TEMPLATE_MIGRATION.md" in docs, (
            f"改了 {changed} 却没提醒复审 PC 客户端接入指南：{docs}"
        )


def test_shared_templates_remind_you_of_both_backends() -> None:
    """PC 会回落共享模板，改共享图必须同时看采集规范与 PC 结论。"""
    docs = doc_review.affected_docs(["games/epic7/templates/story/home.png"])
    assert "docs/TEMPLATE_CAPTURE.md" in docs
    assert "docs/PC_TEMPLATE_MIGRATION.md" in docs


def test_hero_roster_assets_point_only_to_their_actual_consumers() -> None:
    docs = doc_review.affected_docs([
        "games\\epic7\\templates\\arena\\heroes_pokedex\\英雄.png",
        "games/epic7/templates/arena/heroes_pokedex/meta.json",
    ])
    assert docs == ["docs/maintenance/arena.md", "docs/maintenance/hero_roster.md"]


def test_duplicates_are_collapsed() -> None:
    """多个模块映射到同一份文档时只出现一次。"""
    docs = doc_review.affected_docs(["games/epic7/arena.py", "games/epic7/arena.py"])
    assert docs.count("docs/STATUS.md") == 1


def test_windows_separators_are_handled() -> None:
    """git 在 Windows 上可能给反斜杠，别因此漏掉规则。"""
    assert doc_review.affected_docs(["games\\epic7\\arena.py"]) == doc_review.affected_docs(
        ["games/epic7/arena.py"]
    )


def test_every_mapped_document_really_exists() -> None:
    """映射表里点到的文档必须真的存在。

    守的是「手册改名 / 搬家之后，映射表还指着旧路径」——那种情况工具不会报错，
    只会静默少提醒一份文档，正是这次治理要防的那类失效。
    """
    missing = []
    for _prefix, targets in doc_review.DOC_RULES:
        for doc in targets:
            if not (ROOT / doc).exists():
                missing.append(doc)
    assert not missing, (
        "doc_review.DOC_RULES 里这些文档不存在（改名了？）：\n  "
        + "\n  ".join(sorted(set(missing)))
        + "\n请同步修正映射表，否则复审时会静默漏掉它们。"
    )


# ---------------------------------------------------------------- 映射覆盖率


def test_every_critical_path_has_a_review_target() -> None:
    """映射表不许漏掉关键路径。

    守的是「新加了一个模块 / 改了某条通道，映射表却没登记」—— 工具不会报错，
    只会静默少提醒一份文档。2026-11-09 就漏过 ``core/pc_window.py``。
    """
    missing = [path for path in doc_review.MUST_MAP if not doc_review.affected_docs([path])]
    assert not missing, (
        "这些关键改动路径没有任何复审规则：\n  "
        + "\n  ".join(missing)
        + "\n请在 doc_review.DOC_RULES 补一条，别靠人记得。"
    )


def test_staged_mode_reads_the_index_not_a_cursor(monkeypatch) -> None:
    """复审只看本次改动，不再依赖任何「上次审到哪」的状态。"""
    calls: list[tuple[str, ...]] = []

    def fake_git(*args: str) -> str:
        calls.append(args)
        return "core/pc_window.py\0games/epic7/templates/arena/heroes_pokedex/英雄.png\0"

    monkeypatch.setattr(doc_review, "_git", fake_git)
    files = doc_review.staged_files()
    assert files == ["core/pc_window.py", "games/epic7/templates/arena/heroes_pokedex/英雄.png"]
    assert "-z" in calls[0] and "--no-renames" in calls[0]
    assert calls[0][:2] == ("diff", "--cached")


# ---------------------------------------------------------------- 提交留痕


def test_a_commit_that_changes_mapped_code_needs_a_note(tmp_path: Path) -> None:
    """命中规则的提交，没写复审留痕就该被拦。"""
    docs = doc_review.affected_docs(["core/pc_window.py"])
    assert docs, "前提不成立：这条路径本来就该命中规则"
    message = tmp_path / "COMMIT_EDITMSG"
    message.write_text("修一个窗口问题\n", encoding="utf-8")
    assert doc_review.review_note_missing(message, docs)


def test_a_commit_with_the_note_passes(tmp_path: Path) -> None:
    message = tmp_path / "COMMIT_EDITMSG"
    message.write_text(
        "修一个窗口问题\n\nDoc-reviewed: PC 主文档现行结论未变\n",
        encoding="utf-8",
    )
    assert not doc_review.review_note_missing(message, ["docs/PC_TEMPLATE_MIGRATION.md"])


def test_a_commit_that_touches_nothing_mapped_needs_no_note(tmp_path: Path) -> None:
    """没命中规则就不该逼人写标记，否则大家会学会无脑复制。"""
    message = tmp_path / "COMMIT_EDITMSG"
    message.write_text("只改了测试\n", encoding="utf-8")
    assert not doc_review.review_note_missing(message, [])
    assert doc_review.affected_docs(["tests/test_arena.py"]) == []


def test_an_unreadable_commit_message_is_rejected(tmp_path: Path) -> None:
    """读不到提交信息时 fail-closed，别当成「审过了」。"""
    assert doc_review.review_note_missing(tmp_path / "missing", ["docs/STATUS.md"])


def test_the_note_marker_is_exact(tmp_path: Path) -> None:
    """大小写/别名不算留痕，避免随手一句「看过文档」就蒙混过去。"""
    message = tmp_path / "COMMIT_EDITMSG"
    message.write_text("doc-reviewed: 看过了\n", encoding="utf-8")
    assert doc_review.review_note_missing(message, ["docs/STATUS.md"])


# ---------------------------------------------------------------- 开发闭环
# 这张清单是「开工读什么 / 改完更新什么」的唯一来源，它自己也会过期：
# 文档改名、章节重写、锚点删掉，工具不会报错，只会静默把 Agent 指到错地方。


def _concrete(step: doc_review.DocStep) -> bool:
    """带 <...> 的是占位符（如 <route>），不做存在性检查。"""
    return "<" not in step.target


def test_every_scenario_document_really_exists() -> None:
    missing: list[str] = []
    for scenario in doc_review.SCENARIOS:
        for step in (*scenario.read_first, *scenario.update_after):
            if _concrete(step) and not (ROOT / step.target).exists():
                missing.append(f"{scenario.key}: {step.target}")
    assert not missing, (
        "开发闭环清单指向了不存在的文档：\n  "
        + "\n  ".join(missing)
        + "\n改了文档名字就同步改 tools/doc_review.py::SCENARIOS。"
    )


def test_every_scenario_section_anchor_still_exists() -> None:
    """锚点写成标题前缀；STATUS 那种带动态数字的标题也能匹配。"""
    missing: list[str] = []
    for scenario in doc_review.SCENARIOS:
        for step in (*scenario.read_first, *scenario.update_after):
            if not _concrete(step) or not step.section:
                continue
            path = ROOT / step.target
            if not path.is_file():
                continue
            headings = [
                line.lstrip("#").strip()
                for line in path.read_text(encoding="utf-8").splitlines()
                if line.startswith(("## ", "### ", "#### "))
            ]
            if not any(h.startswith(step.section) for h in headings):
                missing.append(f"{scenario.key}: {step.target} §{step.section}")
    assert not missing, (
        "开发闭环清单指向的章节已经不在了：\n  "
        + "\n  ".join(missing)
        + "\n章节改了标题就同步改 tools/doc_review.py::SCENARIOS。"
    )


def test_scenario_detection_prefers_the_most_specific_trigger() -> None:
    """`modes.py` 必须压过泛前缀 `games/epic7/`，否则新增路线永远被判成修 bug。"""
    assert doc_review.scenario_for(["games/epic7/modes.py"]).key == "new-route"
    assert doc_review.scenario_for(["games/epic7/global_popups.py"]).key == "new-mechanism"
    assert doc_review.scenario_for(["games/epic7/arena.py"]).key == "fix-bug"
    assert doc_review.scenario_for(["core/matcher.py"]).key == "fix-bug"


def test_scenario_detection_ignores_doc_only_changes() -> None:
    """只改文档不该硬套一个开发场景。"""
    assert doc_review.scenario_for(["docs/README.md"]) is None
    assert doc_review.scenario_for(["tests/test_arena.py"]) is None


def test_route_manual_template_has_two_sections() -> None:
    """手册两部分是模板本身，别悄悄增删。"""
    assert doc_review.ROUTE_MANUAL_SECTIONS == (
        "一、游戏逻辑",
        "二、技术开发",
    )


def test_every_scenario_has_a_closed_loop() -> None:
    """三个环节缺一不可：读在先、改完写回、新发现沉淀，外加一条校验命令。"""
    for scenario in doc_review.SCENARIOS:
        assert scenario.read_first, f"{scenario.key} 没写开工前读什么"
        assert scenario.update_after, f"{scenario.key} 没写改完更新什么"
        assert scenario.deposit, f"{scenario.key} 没写新发现往哪沉淀"
        assert scenario.verify, f"{scenario.key} 没写闭环校验命令"


@pytest.mark.parametrize(
    ("path", "manual"),
    [
        ("games/epic7/evidence/hero_synthesis.py", "hero_synthesis"),
        ("games/epic7/evidence/arena.py", "arena"),
        ("games/epic7/templates/hero/rating_sss_list.png", "hero_synthesis"),
        ("games/epic7/templates/community/entry.png", "community_checkin"),
        ("games/epic7/templates/repeat/replay.png", "repeat"),
    ],
)
def test_evidence_and_route_templates_review_their_manual(path, manual):
    assert f"docs/maintenance/{manual}.md" in doc_review.affected_docs([path])


@pytest.mark.parametrize("path", [
    "core/battle_supervisor.py", "games/epic7/runner_base.py",
    "games/epic7/transactional_runner_base.py", "games/epic7/global_popups.py",
    "games/epic7/daily_tasks.py", "games/epic7/home_return.py",
])
def test_shared_business_changes_review_shared_flow_and_safety(path):
    docs = doc_review.affected_docs([path])
    assert "docs/flowcharts/common.md" in docs
    assert "docs/SAFETY_MATRIX.md" in docs


def test_notification_changes_review_notification_guide():
    for path in ("core/qqbot.py", "core/qqbot_config.py", "desktop_qt/qqbot_dialog.py"):
        assert "docs/QQ_NOTIFICATION.md" in doc_review.affected_docs([path])


@pytest.mark.parametrize(
    ("changed_file", "document"),
    [
        ("games/epic7/arena_points.py", "docs/maintenance/arena.md"),
        ("games/epic7/community_numbers.py", "docs/maintenance/community_checkin.md"),
        ("games/epic7/community_numbers.py", "docs/SAFETY_MATRIX.md"),
        ("games/epic7/activity_column.py", "docs/maintenance/community_checkin.md"),
        ("games/epic7/hero_transition.py", "docs/maintenance/hero_synthesis.md"),
        ("games/epic7/hero_transition.py", "docs/SAFETY_MATRIX.md"),
        ("games/epic7/hero_vision.py", "docs/maintenance/hero_synthesis.md"),
        ("games/epic7/knights_support_digits.py", "docs/maintenance/knights_donation.md"),
        ("games/epic7/knights_support_digits.py", "docs/SAFETY_MATRIX.md"),
        ("games/epic7/global_popups_pc.py", "docs/ARCHITECTURE.md"),
        ("games/epic7/global_popups_pc.py", "docs/TRANSITION_CONTRACTS.md"),
        ("games/epic7/global_popups_pc.py", "docs/SAFETY_MATRIX.md"),
        ("games/epic7/evidence/pre_battle.py", "docs/flowcharts/common.md"),
        ("games/epic7/evidence/pre_battle.py", "docs/TRANSITION_CONTRACTS.md"),
        ("games/epic7/evidence/pre_battle.py", "docs/SAFETY_MATRIX.md"),
        ("games/epic7/route_options.py", "docs/USER_GUIDE.md"),
        ("games/epic7/route_options.py", "docs/SAFETY_MATRIX.md"),
        ("games/epic7/route_options.py", "docs/maintenance/arena.md"),
        ("games/epic7/route_options.py", "docs/maintenance/story.md"),
        ("games/epic7/route_options.py", "docs/maintenance/story_star.md"),
        ("games/epic7/route_options.py", "docs/maintenance/repeat.md"),
        ("games/epic7/route_options.py", "docs/maintenance/world_boss.md"),
        ("games/epic7/route_options.py", "docs/maintenance/side_story.md"),
        ("games/epic7/route_options.py", "docs/maintenance/shop_refresh.md"),
        ("games/epic7/route_options.py", "docs/maintenance/labyrinth_stone.md"),
        ("games/epic7/route_options.py", "docs/maintenance/community_checkin.md"),
        ("games/epic7/route_options.py", "docs/maintenance/tower.md"),
        ("games/epic7/route_options.py", "docs/maintenance/pet_adoption.md"),
        ("games/epic7/route_options.py", "docs/maintenance/craft_equipment.md"),
        ("requirements.txt", "CONTRIBUTING.md"),
        ("requirements.txt", "docs/howto/release.md"),
        ("requirements.txt", "NOTICE.md"),
        ("games/epic7/hero_vision_pc.py", "docs/maintenance/hero_synthesis.md"),
    ],
)
def test_route_helpers_and_shared_options_review_actual_consumers(changed_file, document):
    assert document in doc_review.affected_docs([changed_file])


@pytest.mark.parametrize(
    ("changed_file", "document"),
    [
        ("core/image_io.py", "AGENTS.md"),
        ("core/image_io.py", "docs/TEMPLATE_CAPTURE.md"),
        ("core/image_io.py", "docs/howto/release.md"),
        ("core/pc_capture_gdi.py", "docs/PC_TEMPLATE_MIGRATION.md"),
        ("core/pc_capture_gdi.py", "docs/howto/live_verification.md"),
        ("core/pc_capture_wgc.py", "docs/PC_TEMPLATE_MIGRATION.md"),
        ("core/vision_ocr.py", "docs/PC_TEMPLATE_MIGRATION.md"),
        ("core/vision_ocr.py", "docs/howto/release.md"),
        ("core/vision_session.py", "docs/PC_TEMPLATE_MIGRATION.md"),
        ("core/vision_session.py", "docs/VISION_ROLLOUT.md"),
        ("core/vision_policy.py", "docs/VISION_ROLLOUT.md"),
        ("core/vision_policy.py", "docs/PC_TEMPLATE_MIGRATION.md"),
        ("core/visual_geometry.py", "docs/VISION_ROLLOUT.md"),
        ("core/visual_geometry.py", "docs/PC_TEMPLATE_MIGRATION.md"),
        ("core/matcher.py", "docs/VISION_ROLLOUT.md"),
        ("core/matcher.py", "docs/PC_TEMPLATE_MIGRATION.md"),
        ("tools/full_regression.py", "docs/decisions/0016-test-regression-policy.md"),
        ("tools/full_regression.py", "docs/howto/release.md"),
        ("tools/pr_tests.py", "docs/decisions/0016-test-regression-policy.md"),
        (".github/workflows/tests.yml", "docs/decisions/0016-test-regression-policy.md"),
        (".github/workflows/vision-baseline.yml", "docs/VISION_ROLLOUT.md"),
        (".github/workflows/vision-baseline.yml", "docs/decisions/0016-test-regression-policy.md"),
        ("desktop_qt/design_tokens.py", "docs/UI_DESIGN_SYSTEM.md"),
        ("desktop_qt/design_tokens.py", "docs/UI_COPY_STYLE.md"),
        ("desktop_qt/typography.py", "docs/UI_DESIGN_SYSTEM.md"),
        ("desktop_qt/app.py", "docs/UI_DESIGN_SYSTEM.md"),
    ],
)
def test_current_shared_layers_review_their_contracts(changed_file, document):
    assert (ROOT / changed_file).is_file()
    assert document in doc_review.affected_docs([changed_file])
