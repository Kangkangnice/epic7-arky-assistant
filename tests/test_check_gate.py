"""开发门禁护栏：范围选择、全量提示、内存预算、单进程全量及输出编码。

全量提示须说明原因和定向入口；暂存区为空使用工作区时须提示。
默认按文件映射定向检查，未映射时提示，显式 --full 执行完整测试。
测试既验证提示内容，也验证门禁实际调用提示。
"""

from __future__ import annotations

import ast
import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from auto_game_unified.tools import check as check_module
from auto_game_unified.tools.check import (
    WORKSPACE_MODE_NOTICE,
    full_run_notice,
)

CHECK_SOURCE = (Path(__file__).resolve().parents[1] / "tools" / "check.py").read_text(
    encoding="utf-8"
)


class FullRunNoticeTests(unittest.TestCase):
    """判成全量时的喊话。"""

    def test_it_says_why_the_gate_decided_on_a_full_run(self):
        reason = "改了共享模块 main.py"
        self.assertIn(reason, full_run_notice(reason, ["main.py", "tests/test_a.py"]))

    def test_it_offers_the_narrow_command_with_the_changed_files(self):
        notice = full_run_notice("改了共享模块", ["games/epic7/arena.py", "tests/test_a.py"])
        self.assertIn("--files", notice)
        self.assertIn("games/epic7/arena.py", notice)
        self.assertIn("tests/test_a.py", notice)

    def test_it_points_at_the_staged_alternative(self):
        # 「先 git add 再不带参数跑」是挡住并发会话 / 旧改动污染的唯一姿势，必须写进提示。
        self.assertIn("git add", full_run_notice("改了共享模块", ["main.py"]))

    def test_it_stays_useful_when_there_is_nothing_to_name(self):
        notice = full_run_notice("认不出归属", [])
        self.assertIn("--files", notice)
        self.assertIn("<改到的文件>", notice)

    def test_the_notice_is_actually_printed_by_the_gate(self):
        # 只断言「函数还在」不够 —— 留着函数却删掉调用，提示一样不会出现在屏幕上。
        self.assertIn("print(full_run_notice(", CHECK_SOURCE)


class TargetedSelectionTests(unittest.TestCase):
    """共享模块按文件名定向；无映射时提示。"""

    ALL_TESTS = [
        "test_daily_tasks.py",
        "test_desktop_worker.py",
        "test_modes.py",
        "test_moonlight_theater.py",
        "test_project_layout.py",
    ]

    def test_shared_module_maps_to_its_own_test(self):
        picked, reason, warnings = check_module.plan_tests(
            ["games/epic7/daily_tasks.py"], self.ALL_TESTS
        )
        self.assertIn("test_daily_tasks.py", picked)
        self.assertIn("test_desktop_worker.py", picked)
        self.assertNotIn("test_moonlight_theater.py", picked)
        self.assertEqual([], warnings)
        self.assertIn("daily_tasks", reason)

    def test_core_module_maps_by_stem(self):
        self.assertIn("matcher", check_module.test_keywords("core/matcher.py"))
        picked, _reason, _warnings = check_module.plan_tests(
            ["core/matcher.py"], ["test_matcher.py", "test_modes.py"]
        )
        self.assertEqual(["test_matcher.py"], picked)

    def test_unknown_module_warns_instead_of_running_everything(self):
        picked, _reason, warnings = check_module.plan_tests(
            ["games/epic7/no_such_module.py"], self.ALL_TESTS
        )
        self.assertEqual([], picked)
        self.assertTrue(any("no_such_module" in warning for warning in warnings))

    def test_conftest_is_warn_only(self):
        picked, _reason, warnings = check_module.plan_tests(
            ["tests/conftest.py"], self.ALL_TESTS
        )
        self.assertEqual([], picked)
        self.assertTrue(any("conftest" in warning for warning in warnings))

    def test_the_gate_no_longer_has_a_force_full_shared_list(self):
        self.assertIn("TEST_KEYWORD_OVERRIDES", CHECK_SOURCE)
        self.assertIn("plan_tests(", CHECK_SOURCE)
        self.assertNotIn("SHARED_PATHS", CHECK_SOURCE)
        self.assertNotIn("SHARED_PREFIXES", CHECK_SOURCE)

    def test_assets_still_pull_in_the_layout_test(self):
        picked, _reason, _warnings = check_module.plan_tests(
            ["tests/fixtures/epic7_moonlight_theater/story_dim.png"],
            self.ALL_TESTS,
        )
        self.assertIn("test_project_layout.py", picked)

    def test_portrait_change_hits_catalog_and_arena_without_hero_synthesis(self):
        all_tests = [
            *self.ALL_TESTS, "test_hero_catalog.py", "test_arena_hero_lists.py",
            "test_hero_roster_check.py", "test_add_hero.py", "test_hero_synthesis.py",
        ]
        picked, _reason, _warnings = check_module.plan_tests(
            ["games/epic7/templates/arena/heroes_pokedex/英雄.png"], all_tests,
        )
        self.assertEqual([
            "test_add_hero.py", "test_arena_hero_lists.py", "test_hero_catalog.py",
            "test_hero_roster_check.py", "test_project_layout.py",
        ], picked)

    def test_shared_story_templates_include_their_consuming_routes(self):
        all_tests = [
            *self.ALL_TESTS, "test_story.py", "test_epic7_repeat.py",
            "test_story_star.py", "test_navigation.py",
        ]
        picked, _reason, _warnings = check_module.plan_tests(
            ["games/epic7/templates/story/pc/auto_off.png"], all_tests,
        )
        self.assertTrue({"test_epic7_repeat.py", "test_story_star.py", "test_navigation.py"}.issubset(picked))

    def test_tool_and_spec_overrides_are_reachable(self):
        picked, _reason, _warnings = check_module.plan_tests(
            ["tools/add_hero.py", "tools/full_regression.py", "packaging/epic7_auto_assistant.spec"],
            [*self.ALL_TESTS, "test_add_hero.py", "test_arky_packaging.py",
             "test_full_regression.py", "test_packaging_entry.py"],
        )
        self.assertEqual(
            ["test_add_hero.py", "test_arky_packaging.py", "test_full_regression.py", "test_packaging_entry.py"],
            picked,
        )

    def test_packaging_changes_select_real_repository_tests(self):
        all_tests = sorted(path.name for path in (check_module.PACKAGE_DIR / "tests").glob("test_*.py"))
        expected = {"test_arky_packaging.py", "test_packaging_build_gate.py",
                    "test_packaging_entry.py", "test_packaging_self_check.py"}
        self.assertTrue(expected.issubset(all_tests))
        for path in ("packaging/build.py", "packaging/entry.py", "packaging/epic7_auto_assistant.spec",
                     "packaging/verify_release.py", "requirements.txt", "requirements-build.txt", "NOTICE.md"):
            with self.subTest(path=path):
                picked, _reason, warnings = check_module.plan_tests([path], all_tests)
                self.assertTrue(expected.issubset(picked))
                self.assertFalse(warnings)

    def test_fixture_folder_prefers_the_most_specific_route(self):
        picked, _reason, _warnings = check_module.plan_tests(
            ["tests/fixtures/epic7_story_star_pc/lobby.png"],
            [*self.ALL_TESTS, "test_main_story.py", "test_story_star.py"],
        )
        self.assertEqual(["test_modes.py", "test_project_layout.py", "test_story_star.py"], picked)

    def test_shared_fixtures_select_consumers_outside_their_folder(self):
        all_tests = [*self.ALL_TESTS, "test_navigation.py", "test_hero_synthesis.py"]
        for folder in ("epic7_global", "epic7_navigation"):
            with self.subTest(folder=folder):
                picked, _reason, _warnings = check_module.plan_tests(
                    [f"tests/fixtures/{folder}/popup.png"], all_tests,
                )
                self.assertIn("test_hero_synthesis.py", picked)
                self.assertIn("test_navigation.py", picked)

    def test_navigation_reuses_route_and_legacy_root_assets(self):
        all_tests = [*self.ALL_TESTS, "test_navigation.py"]
        for path in (
            "games/epic7/templates/tower/pc/tower_home.png",
            "games/epic7/evidence/world_boss.py",
            "games/epic7/templates/list_ready.png",
        ):
            with self.subTest(path=path):
                picked, _reason, _warnings = check_module.plan_tests([path], all_tests)
                self.assertIn("test_navigation.py", picked)

    def test_diff_preserves_unicode_and_reports_both_paths_of_a_move(self):
        old = "games/epic7/templates/arena/heroes_pokedex/旧名.png"
        new = "games/epic7/templates/arena/heroes_pokedex/新名.png"
        result = mock.Mock(returncode=0, stdout=f"{old}\0{new}\0".encode())
        with mock.patch.object(check_module.subprocess, "run", return_value=result) as run:
            self.assertEqual([old, new], check_module.git("--cached"))
        self.assertIn("-z", run.call_args.args[0])
        self.assertIn("--no-renames", run.call_args.args[0])

    def test_plan_prints_targets_without_compiling_or_executing(self):
        argv = ["check.py", "--plan", "--files", "games/epic7/templates/tower/pc/card.png"]
        with (
            mock.patch.object(check_module.sys, "argv", argv),
            mock.patch.object(check_module, "run") as execute,
            mock.patch("builtins.print") as output,
        ):
            self.assertEqual(0, check_module.main())
        execute.assert_not_called()
        self.assertTrue(any("test_tower" in str(call) for call in output.call_args_list))


class TestLayerSelection(unittest.TestCase):
    def test_card_selection_stays_isolated_from_inputs_and_other_routes(self):
        root = check_module.PACKAGE_DIR
        module = root / "games/epic7/story_star_cards.py"
        imports = set()
        for node in ast.walk(ast.parse(module.read_bytes())):
            if isinstance(node, ast.Import):
                imports.update(alias.name for alias in node.names)
            elif isinstance(node, ast.ImportFrom):
                imports.add(node.module)
        self.assertLessEqual(imports, {"__future__", "numpy", "collections.abc"})
        consumers = []
        sources = [root / "main.py"]
        for folder in ("core", "games", "desktop", "desktop_qt"):
            sources.extend((root / folder).rglob("*.py"))
        for source in sources:
            if source == module:
                continue
            content = source.read_bytes()
            if b"story_star_cards" not in content:
                continue
            for node in ast.walk(ast.parse(content)):
                if isinstance(node, (ast.Import, ast.ImportFrom)):
                    names = [alias.name for alias in node.names]
                    if isinstance(node, ast.ImportFrom) and node.module:
                        names.append(node.module)
                    if any(name.split(".")[-1] == "story_star_cards" for name in names):
                        consumers.append(source.relative_to(root).as_posix())
                        break
        self.assertEqual(["games/epic7/story_star.py"], consumers)

    def test_story_star_card_changes_have_one_local_and_pr_contract(self):
        from auto_game_unified.tools.pr_tests import plan_pr

        files = ["games/epic7/story_star_cards.py", "tests/test_story_star.py",
                 "tests/fixtures/epic7_story_star_pc/22_now.png"]
        suite = sorted(p.name for p in (check_module.PACKAGE_DIR / "tests").glob("test_*.py"))
        local, _, warnings = check_module.plan_tests(files, suite)
        merged, _ = plan_pr(files)
        self.assertEqual([], warnings)
        self.assertEqual(local, merged)
        self.assertTrue({"test_story_star.py", "test_modes.py", "test_resume_contracts.py",
                         "test_safety_fail_closed.py", "test_desktop_preflight.py"}.issubset(local))
        self.assertNotIn("test_navigation.py", local)
        for extra in ("games/epic7/story_star.py", "games/epic7/stamina.py",
                      "games/epic7/navigation.py", "games/epic7/templates/story/pc/home.png"):
            self.assertIsNone(plan_pr([*files, extra])[0], extra)
        missing = [test for test in suite if test != "test_story_star.py"]
        self.assertTrue(check_module.plan_tests(files[:1], missing)[2])

    def test_mapped_change_does_not_hide_an_unmapped_python_file(self):
        for unknown in ("core/unknown_dependency.py", "tools/new_helper.py", "tests/shared_factory.py"):
            with self.subTest(unknown=unknown):
                picked, _, warnings = check_module.plan_tests(
                    ["games/epic7/craft_equipment.py", unknown], ["test_epic7_craft_equipment.py"]
                )
                self.assertEqual(["test_epic7_craft_equipment.py"], picked)
                self.assertIn(unknown, " ".join(warnings))

    def test_pet_runner_fixture_and_shared_title_have_different_consumers(self):
        tests = ["test_pet_adoption.py", "test_navigation.py", "test_safety_fail_closed.py"]
        for path in ("games/epic7/pet_adoption.py", "tests/fixtures/epic7_pet_adoption/house.png"):
            picked, _, _ = check_module.plan_tests([path], tests)
            self.assertIn("test_pet_adoption.py", picked)
            self.assertNotIn("test_navigation.py", picked)
        picked, _, _ = check_module.plan_tests(["games/epic7/pet_adoption.py"], tests)
        self.assertIn("test_safety_fail_closed.py", picked)
        picked, _, _ = check_module.plan_tests(["games/epic7/templates/pet_adoption/house_title.png"], tests)
        self.assertIn("test_navigation.py", picked)

    def test_pr_can_bound_docs_roster_and_route_replay_together(self):
        from auto_game_unified.tools.pr_tests import plan_pr

        files = [
            "docs/RESUME_COVERAGE.md", "docs/TRANSITION_CONTRACTS.md",
            "docs/README.md", "games/epic7/templates/arena/heroes_pokedex/meta.json",
            "tests/fixtures/epic7_craft_equipment/frame.png", "tests/test_epic7_craft_equipment.py",
        ]
        picked, _ = plan_pr(files)
        self.assertIsNotNone(picked)
        for name in ("test_resume_contracts.py", "test_transition_contracts.py", "test_ui_copy_style.py",
                     "test_hero_catalog.py", "test_arena_hero_lists.py", "test_epic7_craft_equipment.py"):
            self.assertIn(name, picked)
        self.assertNotIn("test_navigation.py", picked)

    def test_readme_screenshot_is_targeted_locally_and_in_the_pr(self):
        from auto_game_unified.tools.pr_tests import plan_pr

        files = ["docs/images/app-preview.png"]
        suite = sorted(p.name for p in (check_module.PACKAGE_DIR / "tests").glob("test_*.py"))
        local, _, warnings = check_module.plan_tests(files, suite)
        merged, _ = plan_pr(files)
        self.assertEqual([], warnings)
        self.assertEqual(local, merged)
        self.assertIn("test_docs_index.py", local)
        self.assertNotIn("test_navigation.py", local)
        self.assertIsNone(plan_pr([*files, "core/matcher.py"])[0])

    def test_pr_template_uses_governance_scope_without_relaxing_runtime_checks(self):
        from auto_game_unified.tools.pr_tests import plan_pr

        files = ["AGENTS.md", ".github/PULL_REQUEST_TEMPLATE.md"]
        suite = sorted(p.name for p in (check_module.PACKAGE_DIR / "tests").glob("test_*.py"))
        local, _, warnings = check_module.plan_tests(files, suite)
        merged, _ = plan_pr(files)
        self.assertEqual([], warnings)
        self.assertEqual(local, merged)
        self.assertTrue({"test_docs_index.py", "test_status_doc.py", "test_governance_selfcheck.py"}.issubset(local))
        self.assertNotIn("test_navigation.py", local)
        for extra in ("core/matcher.py", ".github/workflows/tests.yml", ".github/unregistered.md"):
            self.assertIsNone(plan_pr([*files, extra])[0], extra)

    def test_pr_records_only_a_successful_full_suite(self):
        from auto_game_unified.tools import pr_tests

        for picked, exit_code, expected in (
            (None, 0, "full=true\n"),
            (None, 1, ""),
            (["test_check_gate.py"], 0, ""),
        ):
            with self.subTest(picked=picked, exit_code=exit_code), tempfile.TemporaryDirectory() as folder:
                output = Path(folder) / "github-output"
                with (
                    mock.patch.dict("os.environ", {"GITHUB_OUTPUT": str(output)}),
                    mock.patch.object(pr_tests.sys, "argv", ["pr_tests", "--base", "HEAD^1"]),
                    mock.patch.object(check_module, "git", return_value=["core/matcher.py"]),
                    mock.patch.object(pr_tests, "plan_pr", return_value=(picked, "test scope")),
                    mock.patch.object(pr_tests.subprocess, "run", return_value=mock.Mock(returncode=exit_code)),
                ):
                    self.assertEqual(exit_code, pr_tests.main())
                self.assertEqual(expected, output.read_text(encoding="utf-8") if output.exists() else "")

    def test_pr_defaults_to_full_for_unbounded_or_mixed_changes(self):
        from auto_game_unified.tools.pr_tests import plan_pr

        self.assertIsNone(plan_pr([])[0])
        for path in ("core/matcher.py", "games/epic7/pet_adoption.py",
                     "tests/conftest.py", "tests/fixtures/epic7_navigation/frame.png",
                     "tools/new_helper.py", ".github/workflows/tests.yml",
                     "requirements.txt", "requirements-build.txt", "docs/manual_review/knights_donation/list.png",
                     "games/epic7/templates/arena/heroes_pokedex/new_config.json"):
            with self.subTest(path=path):
                picked, reason = plan_pr(["README.md", path])
                self.assertIsNone(picked)
                self.assertIn(path, reason)

    def test_pr_uses_tree_diff_and_propagates_pytest_failure_on_fallback(self):
        from auto_game_unified.tools import pr_tests

        with (
            mock.patch.object(pr_tests.sys, "argv", ["pr_tests", "--base", "HEAD^1"]),
            mock.patch.object(check_module, "git", side_effect=RuntimeError("shallow")) as diff,
            mock.patch.object(pr_tests.subprocess, "run", return_value=mock.Mock(returncode=2)) as run,
        ):
            self.assertEqual(2, pr_tests.main())
        diff.assert_called_once_with("HEAD^1", "HEAD")
        self.assertEqual("auto_game_unified/tests", run.call_args.args[0][-1])
        # 回退全量与本地 --full 一致：单次 pytest 覆盖完整目录。
        run.assert_called_once()
        command = run.call_args.args[0]
        self.assertIn("pytest", command)
        self.assertEqual(1, command.count("auto_game_unified/tests"))


class WorkspaceModeNoticeTests(unittest.TestCase):
    """暂存区为空、退化成「整个工作区判定」时的提醒。"""

    def test_it_says_the_whole_workspace_is_being_judged(self):
        self.assertIn("整个工作区", WORKSPACE_MODE_NOTICE)

    def test_it_offers_both_ways_out(self):
        self.assertIn("git add", WORKSPACE_MODE_NOTICE)
        self.assertIn("--files", WORKSPACE_MODE_NOTICE)

    def test_the_notice_is_actually_printed_by_the_gate(self):
        self.assertIn("print(WORKSPACE_MODE_NOTICE", CHECK_SOURCE)


#: 会走到控制台/报告里的调用名 —— 只有这些位置上的字符串才受编码约束。
#  - print / *.log：Runtime.log 的默认出口就是 print；
#  - assert*：pytest 把断言消息原样打印出来（GBK 控制台上会抛 UnicodeEncodeError）；
#  - raise：异常消息进 traceback（stderr）。
# ⚠️ 「任意调用」不行：像 `PublicFlowVerification(mechanism="…⚠️…")` 那种是**文档数据**，
#    还有 `report_workspace_tidy.add("| **⚠️ 别删** | …")` 是**写进 UTF-8 文件**的表格 ——
#    文档数据与 UTF-8 文件输出不属于控制台编码检查范围。
_CONSOLE_CALL_NAMES = ("print", "log")


def _console_bound_strings(path: Path) -> list[tuple[int, str]]:
    """文件里**真的会进控制台或断言报告**的字符串字面量 -> [(行号, 内容)]。

    使用 AST 限定实际控制台调用及异常消息，排除注释和 docstring。
    """
    tree = ast.parse(path.read_text(encoding="utf-8"))
    found: list[tuple[int, str]] = []

    def collect(node: ast.AST) -> None:
        for inner in ast.walk(node):
            if isinstance(inner, ast.Constant) and isinstance(inner.value, str):
                found.append((inner.lineno, inner.value))

    for node in ast.walk(tree):
        if isinstance(node, ast.Raise) and node.exc is not None:
            collect(node.exc)
            continue
        if not isinstance(node, ast.Call):
            continue
        func = node.func
        name = getattr(func, "attr", None) or getattr(func, "id", None) or ""
        if name in _CONSOLE_CALL_NAMES or name.startswith("assert"):
            collect(node)
    return found


class AdaptiveWorkerCountTests(unittest.TestCase):
    """并行度必须**按当下的可用内存**决定，不能写死，并受峰值内存预算封顶。

    默认两路上限对应 400 MB 峰值预算的标定参考：单进程 120~250 MB、
    两路 399 MB、三路 511 MB。显式 EPIC7_CHECK_WORKERS 可覆盖默认并行度。
    这些参考值不替代当前机器的可用内存判断。
    """

    def _with_memory(self, gigabytes):
        return mock.patch.object(
            check_module, "available_memory_gb", return_value=gigabytes
        )

    def test_the_default_cap_fits_the_memory_budget(self):
        # 写死上限，避免哪天顺手调大又把 400 MB 预算丢掉。
        self.assertLessEqual(check_module.PARALLEL_DEFAULT_MAX, 2)

    def test_plenty_of_memory_means_parallel_but_capped(self):
        with self._with_memory(16.0):
            self.assertEqual(
                check_module.PARALLEL_DEFAULT_MAX, check_module.choose_workers(70)
            )

    def test_room_for_exactly_two(self):
        with self._with_memory(check_module.PARALLEL_RESERVE_GB + 1.2 * 2):
            self.assertEqual(2, check_module.choose_workers(70))

    def test_tight_memory_falls_back_to_one_process(self):
        with self._with_memory(
            check_module.PARALLEL_RESERVE_GB + check_module.PARALLEL_PER_WORKER_GB / 2
        ):
            self.assertEqual(1, check_module.choose_workers(70))

    def test_unknown_memory_falls_back_to_one_process(self):
        with self._with_memory(None):
            self.assertEqual(1, check_module.choose_workers(70))

    def test_never_more_workers_than_targets(self):
        with self._with_memory(64.0):
            self.assertEqual(2, check_module.choose_workers(2))
            self.assertEqual(1, check_module.choose_workers(1))

    def test_the_env_override_wins_and_is_clamped(self):
        with mock.patch.dict(os.environ, {"EPIC7_CHECK_WORKERS": "3"}):
            self.assertEqual(3, check_module.choose_workers(70))
        with mock.patch.dict(os.environ, {"EPIC7_CHECK_WORKERS": "99"}):
            self.assertEqual(
                check_module.PARALLEL_MAX_WORKERS, check_module.choose_workers(70)
            )
        with mock.patch.dict(os.environ, {"EPIC7_CHECK_WORKERS": "0"}):
            self.assertEqual(1, check_module.choose_workers(70))
        # 写坏了就当没写，回到按内存判断 —— 不能因为一个环境变量把门禁搞挂。
        with mock.patch.dict(os.environ, {"EPIC7_CHECK_WORKERS": "不是数字"}):
            with self._with_memory(64.0):
                self.assertEqual(
                    check_module.PARALLEL_DEFAULT_MAX, check_module.choose_workers(70)
                )

    def test_run_tests_actually_uses_it(self):
        # 留着新函数却还在用旧常量 = 等于没改。
        self.assertIn("workers = choose_workers(", CHECK_SOURCE)
        self.assertNotIn("min(PARALLEL_WORKERS", CHECK_SOURCE)


class SingleProcessFullRunTests(unittest.TestCase):
    """全量只启动**一次** pytest，目标整个 `auto_game_unified/tests`。

    全量分支跳过 choose_workers 与 _run_parallel，避免重复进程启动和导入，
    并保持整套测试的连续墙钟和峰值统计口径。

    这些断言盯的是「启动了几次 pytest、目标是什么」，不真的跑测试：用一个假进程
    接住 ``subprocess.Popen``。
    """

    def _run_gate(self, argv, *, returncode=0, stdout="", peak_mb=100):
        """跑一次 ``main()``，返回 (退出码, 每次启动的命令, `_run_parallel` 替身)。"""

        started: list[list[str]] = []

        class FakeProcess:
            def __init__(self, command):
                self.args = command
                self.pid = 4242
                self.returncode = returncode

            def poll(self):
                return self.returncode

            def wait(self):
                return self.returncode

        def fake_popen(command, **kwargs):
            started.append(list(command))
            if command[-1] == f"{check_module.PACKAGE}/tests":
                self.assertFalse("PYTEST_ADDOPTS" in kwargs["env"])
                self.assertEqual("1", kwargs["env"].get("OPENBLAS_NUM_THREADS"))
                self.assertEqual("1", kwargs["env"].get("OMP_NUM_THREADS"))
            sink = kwargs.get("stdout")
            if sink is not None and stdout:
                sink.write(stdout)
            metrics_path = kwargs["env"].get("EPIC7_PYTEST_METRICS")
            if metrics_path and peak_mb is not None:
                report = Path(metrics_path)
                self.assertEqual(report.parent, basetemp)
                report.parent.mkdir()
                report.write_text(json.dumps({
                    "pid": 4243,
                    "peak_wset_bytes": int(peak_mb * 1024**2),
                    "peak_commit_bytes": 0,
                    "page_faults": 0,
                    "cpu_seconds": 0.0,
                }), encoding="utf-8")
            return FakeProcess(command)

        basetemp = Path(tempfile.mkdtemp(prefix="check-gate-")) / "_basetemp_0"
        with (
            mock.patch.object(check_module.sys, "platform", "win32"),
            mock.patch.object(check_module.sys, "argv", argv),
            mock.patch.object(check_module, "run", return_value=0),
            mock.patch.object(check_module, "run_static_checks", return_value=0),
            mock.patch.object(
                check_module, "find_python_with_pytest", return_value=["py"]
            ),
            mock.patch.object(
                check_module, "_pick_fresh_basetemp", return_value=basetemp
            ),
            mock.patch.object(check_module, "_record_timings"),
            mock.patch.object(
                check_module, "_wait_with_memory_watch", return_value=peak_mb or 0
            ),
            mock.patch.object(check_module, "_run_parallel", return_value=0) as parallel,
            mock.patch.object(
                check_module.subprocess, "Popen", side_effect=fake_popen
            ),
        ):
            code = check_module.main()
        return code, started, parallel

    def test_full_run_starts_exactly_one_pytest_on_the_whole_suite(self):
        with mock.patch.dict(os.environ, {
            "EPIC7_CHECK_WORKERS": "4", "PYTEST_ADDOPTS": "-k sample -n 2",
        }):
            code, started, parallel = self._run_gate(
                ["check.py", "--full", "--files", "main.py"]
            )

        self.assertEqual(0, code)
        self.assertEqual(1, len(started), f"全量启动了 {len(started)} 次 pytest")
        self.assertEqual(f"{check_module.PACKAGE}/tests", started[0][-1])
        parallel.assert_not_called()

    def test_full_run_keeps_one_log_and_one_junit_report(self):
        # 「一次启动」还不够：验收要读同一份 JUnit 和同一份日志来核对节点与峰值。
        _code, started, _parallel = self._run_gate(
            ["check.py", "--full", "--files", "main.py"]
        )

        command = started[0]
        self.assertTrue(
            any(arg.startswith("--junitxml=") for arg in command), command
        )
        self.assertTrue(any(arg.startswith("--basetemp=") for arg in command), command)
        self.assertEqual(1, command.count(f"{check_module.PACKAGE}/tests"))

    def test_selection_that_covers_every_test_file_also_runs_single_process(self):
        """不带 `--full`，但选型结果本来就是全部测试 ⇒ 同样只启动一次。

        没有这一条，``--vs origin/main`` 这类「等于全量」的调用仍会退回分波多进程，
        同一件事两套行为。
        """

        suite = sorted(
            path.name for path in (check_module.PACKAGE_DIR / "tests").glob("test_*.py")
        )
        with mock.patch.object(
            check_module, "plan_tests", return_value=(suite, "全部命中", [])
        ):
            with mock.patch.dict(os.environ, {"EPIC7_CHECK_WORKERS": "4"}):
                code, started, parallel = self._run_gate(
                    ["check.py", "--files", "main.py"]
                )

        self.assertEqual(0, code)
        self.assertEqual(1, len(started), f"全量启动了 {len(started)} 次 pytest")
        self.assertEqual(f"{check_module.PACKAGE}/tests", started[0][-1])
        parallel.assert_not_called()

    def test_targeted_multi_file_run_still_splits_into_workers(self):
        """定向多文件的行为不改：仍是按文件分片 + 分波。"""

        with mock.patch.dict(os.environ, {"EPIC7_CHECK_WORKERS": "2"}):
            code, started, parallel = self._run_gate(
                ["check.py", "--files", "games/epic7/daily_tasks.py"]
            )

        self.assertEqual(0, code)
        self.assertEqual([], started, "定向多文件不该走单进程那条路")
        parallel.assert_called_once()

    def test_plan_stays_a_pure_preview_even_with_full(self):
        _code, started, parallel = self._run_gate(
            ["check.py", "--plan", "--full", "--files", "main.py"]
        )

        self.assertEqual([], started)
        parallel.assert_not_called()

    def test_green_tests_but_over_memory_still_fail_the_gate(self):
        """pytest 全绿 + 峰值超线 ⇒ 性能验收必须仍然失败。

        旧实现把峰值超线折成「退出码 1」，随后又被 ``_judge`` 的
        「非零退出码 + N passed = 临时目录清理误报」放了进去 —— 于是 1.1 GB 的
        那轮也被判成通过。功能结论与性能结论必须各自成立。
        """

        over = check_module.PEAK_MEMORY_LIMIT_MB + 1 / 1024**2
        code, started, _parallel = self._run_gate(
            ["check.py", "--full", "--files", "main.py"],
            returncode=1,
            stdout="3801 passed, 5 skipped in 400.00s\n",
            peak_mb=over,
        )

        self.assertEqual(1, len(started))
        self.assertNotEqual(0, code, "峰值超线却判了通过")

    def test_windows_full_run_requires_an_executor_measurement(self):
        code, started, _parallel = self._run_gate(
            ["check.py", "--full", "--files", "main.py"], peak_mb=None
        )
        self.assertEqual(1, len(started))
        self.assertNotEqual(0, code, "没有执行进程采样却判了性能通过")

    def test_the_cleanup_false_alarm_is_still_forgiven(self):
        """性能在线时，清理守卫那个已知误报照旧放行（别把老规矩一起改掉）。"""

        code, _started, _parallel = self._run_gate(
            ["check.py", "--full", "--files", "main.py"],
            returncode=1,
            stdout="3801 passed, 5 skipped in 400.00s\n",
            peak_mb=100,
        )

        self.assertEqual(0, code)


class ConsoleEncodingTests(unittest.TestCase):
    """控制台编码兜底：编不出的字符只能变成 "?"，不能把门禁或实跑打死。

    开发门禁和业务 CLI 均须防止 GBK 等控制台编码异常中断执行。
    """

    def test_the_gate_hardens_its_stdout(self):
        self.assertIn('reconfigure(errors="replace")', CHECK_SOURCE)

    def test_the_cli_entry_hardens_its_stdout(self):
        main_source = (
            Path(__file__).resolve().parents[1] / "main.py"
        ).read_text(encoding="utf-8")
        self.assertIn('reconfigure(errors="replace")', main_source)

    def test_no_printable_string_carries_a_non_console_character(self):
        """源码里随便用 ⇒ / ⚠️；但**会被打印或抛出**的字符串里不许有。

        使用 AST 限定实际输出与异常消息，不将注释、docstring 当作违规。
        静态检查覆盖新增日志。
        """
        offenders: list[str] = []
        root = Path(__file__).resolve().parents[1]
        for path in sorted(root.rglob("*.py")):
            parts = set(path.parts)
            if "__pycache__" in parts or "runtime_logs" in parts:
                continue
            for number, text in _console_bound_strings(path):
                if "⇒" in text or "⚠️" in text:
                    offenders.append(f"{path.name}:{number}: {text[:60]}")
        self.assertEqual([], offenders, "\n".join(offenders))


if __name__ == "__main__":
    unittest.main()
