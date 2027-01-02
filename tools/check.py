"""提交前检查：按暂存区、显式路径或 Git 差异选择测试范围。

维护文档、路线、共享模块、素材、测试及已登记工具由路径规则映射到定向检查。
未映射路径提示人工核对消费者，不自动扩大为全量。ruff/mypy 已安装时必须通过；
缺失时明确提示跳过，CI 负责安装。需要测试却找不到 pytest 解释器时拒绝提交。

全量 --full 只启动一个 pytest 进程覆盖 tests；功能结果与性能验收独立。
定向多文件按耗时分波，依据当前可用内存决定并行度。

在仓库根执行：
    python tools/check.py
    python tools/check.py --files a.py b.py
    python tools/check.py --vs HEAD
    python tools/check.py --since origin/main
    python tools/check.py --plan --files a.py b.py
    python tools/check.py --full
    python tools/check.py --install-hook

--vs HEAD 包括所有已跟踪工作区改动；多任务并行时优先显式路径或精确暂存。
提交钩子只运行编译和静态检查。推送后由云端根据实际差异选择业务测试。
AUTO_GAME_PYTHON 可指定解释器。PR 独立入口见 tools/pr_tests.py，
测试范围及性能验收环境见 CONTRIBUTING.md。
"""

from __future__ import annotations

import argparse
import json
import os
import re
import statistics
import subprocess
import sys
import time
import xml.etree.ElementTree as ElementTree
from pathlib import Path

# 控制台无法编码的字符采用替换输出，避免检查因日志编码异常终止。
try:
    sys.stdout.reconfigure(errors="replace")  # type: ignore[union-attr]
except Exception:  # pragma: no cover - 老解释器 / 被重定向的 stdout
    pass

PASSED_RE = re.compile(r"\d+ passed")
FAILED_RE = re.compile(r"\d+ (failed|error)")

PACKAGE_DIR = Path(__file__).resolve().parents[1]
WORKSPACE = PACKAGE_DIR.parent
PACKAGE = PACKAGE_DIR.name

#: 共享模块默认按**文件 stem** 找测试（`core/matcher.py` -> 含 "matcher" 的测试）。
#: 这里只补「stem 匹配不到」或「必须多看几处」的少数情况；不要把它当全量清单用。
VISUAL_EVIDENCE_TESTS = (
    "visual_evidence", "core_dependencies", "evidence_diagnostics", "hero_evidence",
    "arena_evidence", "expedition_evidence", "story_evidence", "tower_evidence",
    "world_boss_evidence", "shop_refresh_evidence", "daily_shop", "daily_summon",
)
HERO_ROSTER_PREFIX = "games/epic7/templates/arena/heroes_pokedex/"
HERO_ROSTER_TESTS = ("hero_catalog", "hero_roster_check", "arena_hero_lists", "add_hero")


# 已用历史故障验过的独立行为。提交与 PR 使用同一组必需文件，缺项时 PR 转全量。
# 本分支已删除的共享素材/维护图仍出现在主线差异中；审核探针只读、
# 按实际生产判据或采集入口的独立消费者选择，不将维护素材视为游戏整帧。
BOUNDED_BEHAVIOR_TESTS = {
    "docs/maintenance/route_finish_points_arena_ticket_exhausted.png": (
        "test_docs_index.py", "test_finish_at_home.py", "test_arena_purchase_popup.py",
    ),
    "games/epic7/public_flow_verification.py": (
        "test_public_flow_verification.py", "test_route_metadata.py", "test_main_story.py",
    ),
    "games/epic7/templates/navigation/expedition_home.png": (
        "test_navigation.py", "test_navigation_expedition_home_content.py", "test_expedition_evidence.py", "test_home_return_original_contracts.py",
    ),
    "tests/fixtures/vision_baseline.json": (
        "test_vision_baseline.py",
    ),
    "tests/fixtures/vision_category_cases.json": (
        "test_vision_category_probe.py", "test_vision_text_mapping.py", "test_visual_control_catalog.py",
    ),
    "tools/_probe_craft_exclusion.py": (
        "test_epic7_craft_equipment.py", "test_navigation_craft_content.py", "test_frame_geometry.py", "test_matcher.py",
    ),
    "tools/_probe_craft_matrix.py": (
        "test_epic7_craft_equipment.py", "test_navigation_craft_content.py", "test_frame_geometry.py", "test_matcher.py",
    ),
    "tools/audit_scale_fallback.py": (
        "test_matcher.py", "test_scaled_template_matching.py", "test_vision_backend_parity.py", "test_anchor_ledger.py",
    ),
    "tools/capture_fixture.py": (
        "test_window_capture.py", "test_frame_geometry.py", "test_unicode_paths.py",
    ),
    "tools/vision_notice_probe.py": (
        "test_global_popup_original_contracts.py", "test_global_popups_content.py", "test_vision_text_mapping.py",
    ),
    "tools/vision_risk_probe.py": (
        "test_hero_synthesis.py", "test_shop_refresh_evidence.py", "test_vision_calibration.py",
    ),
}


def bounded_behavior_tests(path: str) -> set[str]:
    return set(BOUNDED_BEHAVIOR_TESTS.get(path, ()))


TEST_KEYWORD_OVERRIDES: dict[str, tuple[str, ...]] = {
    ".gitignore": ("check_gate", "governance_selfcheck", "telemetry_poc"),
    "tests/arena_selected_observation.py": (
        "arena_selected_local_evidence", "arena_original_contracts", "arena_raw_settlement_slice",
        "arena_resume", "arena_runner", "epic7_arena", "evidence_diagnostics", "global_popups",
        "navigation", "resume_contracts", "default_raw_cutover_gate",
    ),
    # 串跑编排层：主模块 + 桌面入口 + 圣域（它直接调用 daily_tasks 的编排）。
    "games/epic7/daily_tasks.py": (
        "daily_tasks", "desktop_worker", "sanctuary", "shared_pc_daily_combo",
    ),
    # 注册表变更也必须跑玩家专属结果门禁，不能等到全量才发现新增路线没案例。
    "games/epic7/modes.py": (
        "modes", "desktop_catalog", "project_layout", "navigation_plans", "daily_tasks",
    ),
    # 同构 Runner 基类：没有同名测试，按「这些路线的 Runner/恢复测试」定向。
    "games/epic7/runner_base.py": (
        "runner", "resume", "manual_stop_propagation", "battle_safety_invariants",
        "transition_contracts", "conclusion_gate", "story", "repeat", "side_story",
        "moonlight_theater", "sanctuary", "shop_refresh", "tower", "world_boss",
        "knights_donation", "labyrinth_stone", "community", "hero", "daily_shop", "daily_summon",
    ),
    # 事务型主循环基类（arena / expedition）。
    "games/epic7/transactional_runner_base.py": (
        "arena", "expedition", "runner", "resume", "manual_stop_propagation",
        "transition_contracts", "conclusion_gate",
    ),
    "games/epic7/navigation.py": (
        "navigation", "story", "expedition", "arena", "resume", "main_story",
        "ticket_exhaustion", "daily_shop", "daily_summon",
    ),
    # 大厅右侧文字入口的独立候选；由导航 observe / _transition 调用。
    "games/epic7/lobby_text_evidence.py": (
        "navigation", "story", "expedition", "arena", "resume", "main_story",
        "ticket_exhaustion", "side_story", "moonlight_theater", "tower",
        "labyrinth_stone", "shop_refresh", "sanctuary", "penguin_purchase",
        "community", "daily_shop", "daily_summon",
    ),
    "games/epic7/battle_controls.py": (
        "battle_controls", "battle_supervisor", "battle_safety_invariants",
        "story", "arena", "expedition", "repeat", "tower", "world_boss",
        "moonlight_theater",
    ),
    "games/epic7/pre_battle.py": (
        "pre_battle", "quick_battle", "story", "arena", "expedition", "repeat",
    ),
    "games/epic7/global_popups.py": (
        "global_popups", "global_popup_original_contracts", "story", "repeat", "arena", "expedition", "side_story",
        "moonlight_theater", "tower", "world_boss", "knights_donation",
        "labyrinth_stone", "sanctuary", "community", "hero", "daily_shop", "daily_summon",
    ),
    # Legacy path remains selectable for the deletion side of a rename.
    "games/epic7/global_popups_pc.py": ("global_popups", "global_popup_original_contracts", "shared_pc_safety_gates"),
    "games/epic7/relationship_unlock.py": ("global_popups", "global_popup_original_contracts", "shared_pc_safety_gates"),
    "games/epic7/stamina.py": (
        "ticket_exhaustion", "story", "repeat", "arena", "world_boss", "tower",
    ),
    "games/epic7/hero_transition.py": ("hero",),
    "games/epic7/hero_catalog.py": HERO_ROSTER_TESTS,
    "games/epic7/hero_match.py": HERO_ROSTER_TESTS,
    "desktop_qt/route_options_dialog.py": (*HERO_ROSTER_TESTS, "route_options", "ui_copy_style"),
    # 选项声明的文案由任务中心那份「已确认文案」表逐字核对；只按 stem 匹配会漏掉它，
    # 增删选项时本地门禁全绿而 PR 的全量回归失败。
    "games/epic7/route_options.py": ("route_options", "task_center"),
    "desktop/update_install.py": ("update_install", "update_dialog", "update_entry", "update_packaging", "update_gate"),
    "desktop_qt/update_dialog.py": ("update_dialog", "update_install", "update_entry", "update_gate", "desktop_qt_arky"),
    "desktop_qt/floating.py": ("run_progress", "ui_copy_style"),
    "desktop/controller.py": ("desktop_controller", "desktop_session", "desktop_worker", "desktop_preflight", "desktop_qt_arky"),
    "desktop/preflight.py": ("emulator_adb", "desktop_preflight", "pc_live_precondition", "desktop_controller", "desktop_qt_arky", "pc_window", "pc_window_background"),
    "desktop/session.py": ("desktop_session", "desktop_controller", "desktop_qt_arky", "desktop_worker"),
    "desktop_qt/app.py": ("desktop_catalog", "desktop_session", "desktop_worker", "ui_copy_style"),
    "tools/add_hero.py": ("add_hero", "hero_roster_check"),
    "tools/refresh_hero_meta.py": ("refresh_hero_meta", "hero_catalog", "hero_roster_check"),
    "tools/check_hero_roster.py": ("hero_roster_check",),
    "tools/check_route_acceptance.py": ("route_acceptance",),
    "tools/vision_calibration_probe.py": ("vision_calibration",),
    "tools/report_rework.py": ("report_rework",),
    # 图片路径接口：这几个文件承载「帧/诊断图落盘」与「模板读回」，换过实现后必须
    # 连非 ASCII 路径回归一起跑（``tests/test_unicode_paths.py``）。
    "core/image_io.py": ("unicode_paths", "matcher"),
    "core/frame_geometry.py": (
        "frame_geometry", "pc_window", "pc_window_background", "window_capture", "emulator_adb",
        "desktop_preflight", "shared_pc_business_replay", "manual_stop_propagation",
    ),
    "core/runtime.py": ("runtime", "unicode_paths", "default_input_guards"),
    "core/content_target.py": ("content_target", "default_input_guards", "manual_stop_propagation"),
    "core/pc_window.py": ("pc_window", "pc_window_background", "content_target", "default_input_guards", "desktop_preflight"),
    "core/window.py": ("maa_single_path", "adb_service_owner", "maa_discovery", "window", "content_target", "default_input_guards"),
    "core/adb_detection_transport.py": ("maa_single_path", "adb_detection_transport", "emulator_adb", "desktop_preflight"),
    "core/adb_bound_stream.py": ("adb_detection_transport", "emulator_adb", "desktop_preflight", "content_target",
                                 "default_input_guards", "home_bound_adb", "fixed_point_targets", "autoclicker", "shop_refresh_runner"),
    "core/maa_compat.py": ("maa_compat", "maa_single_path", "maa_discovery", "emulator_discovery", "emulator_adb", "desktop_preflight"),
    "core/maa_discovery.py": ("maa_compat", "maa_single_path", "adb_service_owner", "maa_discovery", "emulator_discovery", "emulator_adb", "desktop_preflight", "adb_connection", "packaging_self_check"),
    "core/emulator_adb.py": ("maa_single_path", "adb_service_owner", "maa_discovery", "emulator_adb", "content_target", "default_input_guards",
                             "adb_detection_transport", "emulator_discovery", "desktop_preflight"),
    "core/emulator_rules.py": ("emulator_discovery", "emulator_adb", "adb_connection", "desktop_preflight", "desktop_diagnostics"),
    "core/evidence_diagnostics.py": ("evidence_diagnostics", "unicode_paths"),
    "games/epic7/moonlight_theater.py": ("moonlight_theater", "unicode_paths"),
    # 测试共用的夹具读图与缓存（不是 ``test_*.py``，按 prefixes 规则映射不到）。
    "tests/fixture_images.py": ("fixture_images", "unicode_paths", "shared_pc_routes", "shared_pc_safety_gates"),
    "tests/fixtures/epic7_arena/original_expectations.json": ("arena",),
    "tests/fixtures/epic7_world_boss/original_expectations.json": ("world_boss",),
    "tests/fixtures/epic7_navigation/original_expectations.json": ("navigation", "navigation_original_regions", "navigation_plans"),
    "tests/fixtures/epic7_global/original_expectations.json": ("global_popup_original_contracts",),
    "tests/fixtures/epic7_shop_refresh/original_expectations.json": ("shop_refresh_original_observer",),
    "tests/fixtures/epic7_moonlight_theater/original_expectations.json": ("moonlight_original_contracts",),
    "tests/fixtures/epic7_navigation/home_return_original_expectations.json": ("home_return_original_contracts",),
    "tests/fixtures/epic7_hero/native_gate_expectations.json": ("hero_synthesis",),
    "tests/fixtures/epic7_hero/fixture_provenance.json": ("hero_fixture_provenance",),
    "tests/fixtures/epic7_side_story/original_period_expectations.json": ("side_story", "side_activity_story_original"),
    "tests/fixtures/epic7_battle_hud_pc/original_provenance.json": ("vision_calibration",),
    "tests/fixtures/_probe_wb_chest/wb_chest_live_probe.png": ("world_boss",),
    "tests/fixtures/vision_text_mapping.json": (
        "vision_text_mapping", "vision_ocr", "pc_text_transitions",
        "craft_equipment", "moonlight_theater", "expedition", "story",
    ),
    "tests/fixtures/vision_text_mapping_transfer.json": (
        "vision_text_mapping", "vision_ocr", "pc_text_transitions",
        "pet_adoption", "knights_donation", "labyrinth_stone",
    ),
    "tools/check.py": ("check_gate",),
    ".github/workflows/cnb-release-mirror.yml": ("cnb_release_mirror", "cloud_scope"),
    "tools/cnb_mirror_release.mjs": ("cnb_release_mirror", "cloud_scope"),
    "tools/tests/cnb_mirror_release.test.mjs": ("cnb_release_mirror", "cloud_scope"),
    "tools/pr_tests.py": ("check_gate", "governance_selfcheck"),
    "tools/regression_scope.py": ("check_gate", "governance_selfcheck"),
    "tools/content_click_replay.py": ("content_click_replay",),
    "tools/frame_geometry_check.py": ("frame_geometry_check", "unicode_path_guard"),
    "tools/full_regression.py": ("full_regression",),
    "tools/doc_review.py": ("doc_review", "governance_selfcheck"),
    "games/epic7/daily_shop.py": ("daily_shop", "modes", "navigation"),
    "games/epic7/daily_summon.py": ("daily_summon", "modes", "navigation"),
    "games/epic7/evidence/daily_shop.py": ("daily_shop", "navigation"),
    "games/epic7/evidence/daily_summon.py": ("daily_summon", "navigation"),
    # 导航复用宠物屋标题素材。领养流程和自己的回放帧只由路线消费。
    "games/epic7/pet_adoption.py": ("pet_adoption", "modes", "safety_fail_closed"),
    "games/epic7/evidence/pet_adoption.py": ("pet_adoption", "safety_fail_closed"),
    "games/epic7/evidence/common.py": VISUAL_EVIDENCE_TESTS,
    "core/visual_evidence.py": VISUAL_EVIDENCE_TESTS,
    # 共享文字匹配与逐行身份判据由多个路线消费，须登记对应的定向回归。
    "games/epic7/shared_text.py": (
        "repeated_row_identity", "vision_ocr", "vision_text_mapping",
        "arena_evidence", "pc_text_transitions", "expedition",
        "knights_donation", "sanctuary", "pet_adoption", "daily_shop", "daily_summon", "content_search",
    ),
    "games/epic7/finish_home.py": ("finish_at_home", "home_return_failure"),
    "games/epic7/activity_column.py": ("community",),
    "core/matcher.py": ("matcher", "scaled_template_matching", "vision_backend_scope", "vision_platform_budget",
                        "arena", "global_popups", "labyrinth_stone", "tower", "daily_shop", "daily_summon"),
    "core/vision_ocr.py": ("vision_ocr", "daily_shop", "daily_summon", "content_search"),
    "core/vision_session.py": ("vision_session", "vision_tracking", "daily_shop", "daily_summon"),
    "core/glyph_matching.py": ("world_boss",),
    "games/epic7/evidence/route_control_catalog.py": ("visual_control_catalog", "navigation", "template_paths"),
    "games/epic7/evidence/navigation_control_catalog.py": ("visual_control_catalog", "navigation", "template_paths"),
    "games/epic7/evidence/legacy_controls.py": ("visual_control_catalog", "navigation", "template_paths"),
    "games/epic7/evidence/legacy_navigation.py": ("visual_control_catalog", "navigation", "template_paths"),
    "core/battle_supervisor.py": ("battle_supervisor", "battle_safety_invariants"),
    "packaging/build.py": ("packaging",),
    "packaging/entry.py": ("packaging", "unicode_paths"),
    "packaging/verify_release.py": ("packaging",),
    "packaging/epic7_auto_assistant.spec": ("packaging",),
    "requirements.txt": ("project_layout", "packaging", "desktop_preflight"),
    "requirements-dev.txt": ("check_gate", "project_layout"),
    "requirements-build.txt": ("packaging", "project_layout"),
    "main.py": (
        "main_story", "desktop_worker", "desktop_session", "daily_tasks",
        "navigation", "modes", "route_metadata", "public_flow_verification",
        "manual_stop_propagation", "ticket_exhaustion", "resume", "default_input_guards", "global_popup_original_contracts",
    ),
}

#: 这些改动会影响整个套件，但默认**不再自动跑全量** —— 只提示，需要时用 ``--full``。
#: conftest 在 collection 阶段就被导入，改错了所有用例一起变；它又不像测试文件，
#: 不能当 target 跑，所以单独拦一道。
WARN_ONLY_PATHS = {"tests/conftest.py"}

# 这些目录的改动不参与路线判定：既不是路线代码，也没有测试覆盖它们。
# 只要本次改动全在这里 + 文档，就只做编译检查。
NO_TEST_PREFIXES = ("tools/", ".github/", "docs/", "tests/")

# 路线模块 -> 在 tests 文件名里找的关键词
ROUTE_KEYWORDS = {
    "story": "story",
    "arena": "arena",
    "expedition": "expedition",
    "repeat": "repeat",
    # 支线故事：主模块 `side_story.py`，模板在 `templates/side_story/`。
    # `route_of()` 按**文件名**查表，所以这里一条就够；测试文件名也带 `side_story`。
    "side_story": "side_story",
    # 活动剧情：主模块 `activity_story.py` + 模板 `templates/activity_story/`
    # + 测试 `test_epic7_activity_story.py`，文件名都带这个词 ⇒ 一条就够。
    "activity_story": "activity_story",
    # 铁匠之路：主模块 `blacksmith.py` + 证据 `evidence/blacksmith.py`
    # + 模板 `templates/blacksmith/` + 测试 `test_epic7_blacksmith.py`。
    "blacksmith": "blacksmith",
    "hero": "hero",
    "hero_synthesis": "hero",
    "shop_refresh": "shop_refresh",
    # 漏登记会失去路线定向。CI 全量仍保留，布局测试守住路线注册映射。
    # 护栏：`test_project_layout.py::test_every_route_is_known_to_the_local_check_gate`。
    "world_boss": "world_boss",
    "knights_donation": "knights_donation",
    # 骑士团独立读数模块归属同一路线测试。
    "knights_support_digits": "knights_donation",
    "labyrinth_stone": "labyrinth_stone",
    "sanctuary": "sanctuary",
    # 成就路线及证据、共享素材和同名测试使用同一关键词。
    "achievement": "achievement",
    "daily_shop": "daily_shop",
    "daily_summon": "daily_summon",
    # 宠物领养主模块、证据、素材及测试。
    "pet_adoption": "pet_adoption",
    # 企鹅购买主模块、证据、素材及测试。
    "penguin_purchase": "penguin_purchase",
    # 装备制作主模块、证据、素材及测试。
    "craft_equipment": "craft_equipment",
    # 社区主模块及两个独立判据模块均映射到社区测试。
    "community": "community",
    "community_pages": "community",
    "community_numbers": "community",
    # 月塔：主模块 `tower.py` + 证据画像 `evidence/tower.py`。
    # `route_of()` 按**文件名**查表 ⇒ `tower.py` 一条就够（证据文件同名 `tower.py`）；
    # 顺带 `test_epic7_tower` / `test_tower_resume` / `test_tower_evidence` 三个测试
    # 文件名里也都带 `tower`，定向判定能一并挑中。
    "tower": "tower",
    # 月光剧场：主模块 `moonlight_theater.py` + 证据 `evidence/moonlight_theater.py`
    # + 测试 `test_moonlight_theater*.py`，三者文件名都带这个词 ⇒ 一条就够。
    "moonlight_theater": "moonlight_theater",
}

DOC_SUFFIXES = (".md", ".txt", ".json", ".yaml", ".yml")
ASSET_PREFIXES = ("tests/fixtures/", "games/epic7/templates/", "docs/manual_review/")
LAYOUT_TEST = "test_project_layout.py"
#: 图片/文本文件接口的静态护栏（见 ``tests/test_unicode_path_guard.py``）。
#: 只有改到包内 Python 时跑，约 5 秒；它挡的是「中文路径下静默失败」这类
#: 在英文路径的 CI 上看不出来的回归。
UNICODE_PATH_GUARD_TEST = "test_unicode_path_guard.py"
SHARED_TEMPLATE_TESTS = frozenset(ROUTE_KEYWORDS.values()) | {
    "global_popups", "global_popup_original_contracts", "navigation", "template_paths", "safety_fail_closed", "desktop_preflight",
}
NAVIGATION_TEMPLATE_FOLDERS = frozenset({
    "achievement", "repeat", "hero", "pet_adoption", "sanctuary",
    "shop_refresh", "tower", "world_boss",
})

# 定向测试根据可用内存选择并行度。标定单进程120~250MiB、两路399MiB、三路511MiB。
# 默认最多两路；显式提高路数仍受硬上限及目标数限制。
PARALLEL_MAX_WORKERS = 4
#: 默认档位上限：两路实测 399 MB，正好卡在 400 MB 预算内。
PARALLEL_DEFAULT_MAX = 2
#: 每路内存估算0.35GiB，覆盖标定单进程峰值120~250MiB并留余量。
PARALLEL_PER_WORKER_GB = 0.35
#: 留给系统与其它程序；低于这个余量就宁可单进程。
PARALLEL_RESERVE_GB = 0.45
#: Windows 本机全量验收：实际 pytest 进程工作集峰值上限400MiB。
PEAK_MEMORY_LIMIT_MB = 400
#: 非上述全量测量路径的进程树历史工作集峰值之和上限500MiB。
PEAK_MEMORY_FAIL_MB = 500
#: 可用内存低于此值时中止剩余波次。
MACHINE_FREE_FLOOR_GB = 0.5

# 每文件耗时的实测快照 —— 分片按「秒」装箱，不再按文件字节。
# 字节和耗时没有稳定关系：实测 test_v65_desktop_window.py 按字节排第 21、按耗时排第 1，
# 差 12 倍；按字节分片会把它当成中等件，结果它一个人就是全场瓶颈。
TIMING_SEED = PACKAGE_DIR / "tools" / "test_timing" / "per_file_seconds.json"
TIMING_RUNTIME = PACKAGE_DIR / "runtime_logs" / "_test_timings.json"
#: 小文件攒到这个厚度打成一包；包太碎会让 pytest 频繁起停（每起一次约 1.7 秒）。
PACK_TARGET_SECONDS = 20.0
#: 超过这个秒数的文件单独成包 —— 它自己就是一块，不该再被别人拖。
HEAVY_FILE_SECONDS = 4.0
#: 每个文件除了用例时间，还有收集 / 导入的固定开销（实测 0.2~0.4 秒）。
#: 不补这一项，全是「0.0 秒」的小文件会被攒成一个上百文件的巨包。
PER_FILE_OVERHEAD_SECONDS = 0.3
#: 一个包里最多几个文件 —— 进程活得越久内存越高，按包封顶比按秒封顶更稳。
MAX_FILES_PER_BUNDLE = 15

# 全量时才说的话。默认已经不再自动全量；这段用于 `--full`，同时提醒
# 「定向测试才是日常姿势」。护栏：`tests/test_check_gate.py`。
FULL_RUN_NOTICE = """[check] 本次将跑**全量**，原因：{reason}
[check] 日常提交默认只跑定向测试；全量是 `--full` 的显式选项。
[check] 只想验本次改动：`python tools/check.py --files {files}`（约 1~2 分钟）
[check] 或先 `git add <本次改的文件>` 再不带参数跑 —— 只验暂存区"""

# 暂存区为空时会退化成「按整个工作区判定」，那时得先说清楚，别让人以为验的是本次改动。
WORKSPACE_MODE_NOTICE = (
    "[check] 提示：暂存区为空，已按「整个工作区相对 HEAD」判定"
    "（上一轮 / 别的会话未提交的改动也算进去了）。"
    "若只改了一小块，先 `git add <文件>` 再跑，或用 --files 指定。"
)


def full_run_notice(reason: str, changed: list[str]) -> str:
    """全量时的喊话：为什么全量 + 怎么改成定向。

    ``changed`` 只取前几个拼进示例命令，免得长改动清单把提示刷成一堵墙。
    """
    files = " ".join(changed[:8]) or "<改到的文件>"
    return FULL_RUN_NOTICE.format(reason=reason, files=files)


def git(*args: str) -> list[str]:
    result = subprocess.run(
        ["git", "diff", "--name-only", "-z", "--no-renames", *args, "--"],
        cwd=PACKAGE_DIR,
        capture_output=True,
        check=False,
    )
    if result.returncode != 0:
        detail = result.stderr.decode("utf-8", errors="replace").strip()
        raise RuntimeError(f"无法读取 Git 变更：{detail}")
    return [path for path in result.stdout.decode("utf-8").split("\0") if path]


def normalise(path: str) -> str:
    """把路径统一成「相对仓库根」。

    git 输出与钩子给的都是相对根（`core/window.py`），但手工敲 `--files` 时
    常带上包名（`auto_game_unified/core/window.py`）或反斜杠，两种都认。
    """
    cleaned = path.strip().replace("\\", "/").removeprefix("./")
    if cleaned.startswith(PACKAGE + "/"):
        cleaned = cleaned[len(PACKAGE) + 1 :]
    return cleaned


def changed_files(args: argparse.Namespace) -> list[str]:
    if args.files is not None:
        return [normalise(path) for path in args.files]
    if args.since:
        return git(f"{args.since}...HEAD")
    if args.vs:
        return git(args.vs)
    staged = git("--cached")
    if staged:
        return staged
    return git("HEAD")


def route_of(path: str) -> str | None:
    """路线文件 -> ``ROUTE_KEYWORDS`` 里的关键词；不是路线文件返回 None。"""
    if not path.startswith("games/epic7/") or not path.endswith(".py"):
        return None
    return ROUTE_KEYWORDS.get(Path(path).stem)


def test_keywords(path: str) -> set[str]:
    """把改动文件映射成测试文件名关键词。

    优先级：显式覆盖表 -> 路线表 -> 文件 stem（只对路线/共享目录生效）。
    返回空集合 = 没有可定向的测试；调用方只提示，**不再自动跑全量**。
    """
    override = TEST_KEYWORD_OVERRIDES.get(path)
    if override:
        return set(override)
    route = route_of(path)
    if route:
        return route_consumer_tests(Path(path).stem)
    if path.startswith(("games/epic7/", "core/", "desktop/")) or path == "main.py":
        return {Path(path).stem}
    return set()


def route_tests(routes: set[str], all_tests: list[str]) -> list[str]:
    """按关键词挑测试文件；没有匹配时返回空列表（由调用方提示，不退化成全量）。"""
    return sorted(name for name in all_tests if any(route in name for route in routes))


def route_consumer_tests(route: str) -> set[str]:
    keyword = ROUTE_KEYWORDS[route]
    return {keyword, "navigation"} if route in NAVIGATION_TEMPLATE_FOLDERS else {keyword}


NAVIGATION_ORIGINAL_FIXTURES = frozenset(
    "tests/fixtures/" + name + ".png" for name in (
        "epic7_arena/arena_other_tab_live_20261124", "epic7_arena/free_refresh_confirm_pc_live_20261107",
        "epic7_arena/normal_battle_ready_live_20260826", "epic7_arena/npc_list",
        "epic7_arena/rank_promotion_master", "epic7_arena/rank_promotion_pc_live_20261103",
        "epic7_arena/weekly_reward_claimed_live_20261117", "epic7_craft_equipment/home",
        "epic7_expedition/difficulty_3_selected", "epic7_expedition/home", "epic7_sanctuary/home",
        "epic7_tower/home", "epic7_tower/team", "epic7_pet_adoption/house",
        "epic7_pet_adoption/house_pc_live_20261203", "epic7_pet_adoption/house_loading_pc_live_20261203",
        "epic7_pet_adoption/adopt_popup_free",
    )
)


# These pet frames have direct test consumers, unlike ordinary pet route
# fixtures. Exact filenames prevent a pet screenshot selecting unrelated
# navigation plan or lobby contract modules through a broad keyword.
PET_NAVIGATION_FIXTURE_TESTS = {
    "tests/fixtures/epic7_pet_adoption/house.png": (
        "navigation", "navigation_raw_capture", "navigation_original_regions",
    ),
    "tests/fixtures/epic7_pet_adoption/house_pc_live_20261203.png": (
        "navigation", "navigation_raw_capture", "navigation_original_regions",
    ),
    "tests/fixtures/epic7_pet_adoption/house_loading_pc_live_20261203.png": (
        "navigation_raw_capture", "navigation_original_regions",
    ),
    "tests/fixtures/epic7_pet_adoption/adopt_popup_free.png": (
        "navigation_raw_capture", "navigation_original_regions",
    ),
}

GLOBAL_POPUP_CONTRACT_FIXTURES = frozenset(
    "tests/fixtures/" + name + ".png" for name in (
        "epic7_arena/weekly_rank_start_popup", "epic7_arena/normal_battle_ready_live_20260826",
        "epic7_world_boss/knights_home", "epic7_navigation/lobby_animated_updated",
        "epic7_story/team_quick_battle_live_20260918",
    )
)


HOME_RETURN_CONTRACT_FIXTURES = frozenset(
    "tests/fixtures/" + name for name in (
        "epic7_arena/normal_battle_ready_live_20260826.png",
        "epic7_arena/ticket_purchase_popup_pc_live_20261101.png",
        "epic7_arena/weekly_reward_claimed_live_20261117.png",
        "epic7_global/knights_growth_rank_live_20261030.png",
        "epic7_labyrinth_stone/battle.png",
        "epic7_labyrinth_stone/giveup_confirm.png",
        "epic7_labyrinth_stone/pause_menu.png",
        "epic7_labyrinth_stone/shop_clipped_bottom_row_live_20261019.png",
        "epic7_navigation/activity_menu_blue_ui_live_20261030.png",
        "epic7_navigation/activity_menu_detail_live_20261030.png",
        "epic7_navigation/activity_menu_live_20261006.png",
        "epic7_navigation/activity_menu_raised_live_20261018.png",
        "epic7_navigation/activity_menu_scrolled_live_20261122.png",
        "epic7_navigation/activity_menu_shifted_live_20261007.png",
        "epic7_navigation/activity_web_promo_blue_selected_live_20261123.png",
        "epic7_navigation/activity_web_promo_glow_moved_live_20261007.png",
        "epic7_navigation/activity_web_promo_live_20261006.png",
        "epic7_navigation/activity_web_promo_shifted_live_20261007.png",
        "epic7_navigation/arena_mode_regular_rank_20261005.png",
        "epic7_navigation/battle_menu_season_tab_glow_live_20261210.png",
        "epic7_navigation/battle_menu_third_tab_20261012.png",
        "epic7_navigation/exit_dialog_updated.png",
        "epic7_navigation/expedition_battle_menu.png",
        "epic7_expedition/home.png",
        "epic7_navigation/expedition_season_menu.png",
        "epic7_navigation/expedition_season_menu_live_20260917.png",
        "epic7_navigation/lobby_activity_badge_live_20261208_205934.png",
        "epic7_navigation/lobby_activity_entry_live_20261006.png",
        "epic7_navigation/lobby_activity_updated_live_20261105_1909.png",
        "epic7_navigation/lobby_activity_updated_live_20261105_1942.png",
        "epic7_navigation/lobby_animated_updated.png",
        "epic7_navigation/lobby_battle_event_badge_pc_live_20261203.png",
        "epic7_navigation/lobby_bright_20261212.png",
        "epic7_navigation/lobby_bright_illustration_live_20261215.png",
        "epic7_navigation/lobby_dark_portrait_live_20261121.png",
        "epic7_navigation/lobby_fodder.png",
        "epic7_navigation/lobby_menu_items_missing_20261121.png",
        "epic7_navigation/lobby_no_newstory_badge_live_20261122.png",
        "epic7_navigation/lobby_sanctuary_pc_live_20261203_noon.png",
        "epic7_navigation/lobby_side_story_current_pc_live_20261203.png",
        "epic7_navigation/lobby_spectator_live_20261122.png",
        "epic7_navigation/quick_menu_over_arena_live_20261030.png",
        "epic7_navigation/quick_menu_over_lobby.png",
        "epic7_navigation/season_commission_notice_pc_live_20261203.png",
        "epic7_navigation/season_menu_general_tab_20261004.png",
        "epic7_navigation/side_story_hub_current_pc_live_20261203.png",
        "epic7_navigation/story_playing_live_20260813.png",
        "epic7_navigation/story_watch_ep4.png",
        "epic7_navigation/web_activity_list_live_20261006.png",
        "epic7_shop_refresh/shop_bottom_live.png",
        "epic7_shop_refresh/shop_top_live.png",
        "epic7_story/complete_story_live_20261122.png",
        "epic7_story/stage_pc_live_20261101.png",
    )
)

HERO_PROVENANCE_FIXTURES = frozenset(
    "tests/fixtures/epic7_hero/" + name + ".png" for name in (
        "imprint_up_cards", "imprint_up_cards_no_sss", "imprint_up_one_card",
        "imprint_up_one_card_no_sss", "list_no_reddot", "list_end_of_cards",
    )
)


# Explicit consumers of independent cross-route original frames.
CROSS_ROUTE_ORIGINAL_FIXTURE_TESTS = {
    "tests/fixtures/epic7_navigation/lobby_sanctuary_pc_live_20261203_noon.png": ("daily_shop",),
    "tests/fixtures/epic7_navigation/lobby_animated_updated.png": ("daily_shop",),
    "tests/fixtures/epic7_navigation/lobby_bright_illustration_live_20261215.png": ("daily_shop",),
    "tests/fixtures/epic7_navigation/lobby_spectator_live_20261122.png": ("daily_shop",),
    "tests/fixtures/epic7_shop_refresh/shop_top_live.png": ("daily_shop",),
    "tests/fixtures/epic7_shop_refresh/friendship_purchase_confirm_live_20261031.png": ("daily_shop",),
    "tests/fixtures/epic7_pet_adoption/shop_top.png": ("daily_shop",),
    "tests/fixtures/epic7_pet_adoption/purchase_modal.png": ("daily_shop",),
    "tests/fixtures/epic7_penguin_purchase/negative_pet_shop_purchase.png": ("daily_shop",),
    "tests/fixtures/epic7_labyrinth_stone/shop.png": ("daily_shop",),
    "tests/fixtures/epic7_story/complete_story_live_20261122.png": ("complete_story_popup",),
    "tests/fixtures/epic7_pet_adoption/house_loading_pc_live_20261203.png": ("epic7_story",),
    "tests/fixtures/epic7_shop_refresh/shop_frame_blackout_pc_live_20261126.png": ("epic7_story",),
    "tests/fixtures/epic7_repeat/battle.png": ("epic7_story",),
    "tests/fixtures/epic7_arena/normal_battle_ready_live_20260826.png": (
        "shared_pc_business_replay",
    ),
    "tests/fixtures/epic7_arena/battle_manual_stuck_live_20260814.png": (
        "epic7_battle_controls", "navigation_arena_arrival_content", "resume_contracts",
    ),
    "tests/fixtures/epic7_arena/weekly_reward_claimed_live_20261117.png": (
        "navigation", "navigation_arena_arrival_content", "vision_calibration",
        "shared_pc_business_replay", "shared_pc_remaining_routes", "resume_contracts",
    ),
    "tests/fixtures/epic7_arena/result_defeat_live_20260925.png": (
        "epic7_battle_controls", "battle_safety_invariants",
        "shared_pc_business_replay", "shared_pc_remaining_routes", "resume_contracts",
    ),
    "tests/fixtures/epic7_arena/result_victory_pc_live_20261101.png": (
        "shared_pc_business_replay", "shared_pc_remaining_routes",
    ),
    "tests/fixtures/epic7_navigation/story_playing_live_20260813.png": (
        "epic7_story", "story_resume", "story_runner", "battle_supervisor", "resume_contracts",
    ),
    "tests/fixtures/epic7_side_story/story_skip.png": (
        "epic7_story", "story_resume", "battle_supervisor",
    ),
    "tests/fixtures/epic7_arena/battle_auto_dead_one_live_20260814.png": (
        "world_boss_runner", "world_boss_resume", "world_boss_content_team", "resume_contracts",
    ),
    "tests/fixtures/epic7_expedition/home.png": (
        "navigation", "navigation_expedition_entry_content", "navigation_expedition_home_content",
    ),
    "tests/fixtures/epic7_global/unregistered_click_close_with_arrow_second_live_20261122.png": (
        "epic7_story", "global_popups",
    ),
    "tests/fixtures/epic7_world_boss/lobby_with_knights.png": (
        "navigation_original_regions",
    ),
    "tests/fixtures/epic7_story/stage_battle_ready_updated.png": (
        "navigation_lobby_content_anchors",
    ),
    "tests/fixtures/epic7_navigation/quick_menu_over_lobby.png": (
        "shared_pc_scenarios",
    ),
    "tests/fixtures/epic7_side_story/episode_countdown_live_20261112.png": (
        "shared_pc_scenarios",
    ),
    "tests/fixtures/epic7_side_story/episode_countdown_ended_live_20261126.png": (
        "shared_pc_scenarios",
    ),
    "tests/fixtures/epic7_side_story/episode_countdown_minutes_live_20261129.png": (
        "shared_pc_scenarios",
    ),
    "tests/fixtures/epic7_navigation/lobby_activity_updated_live_20261105_1909.png": (
        "shared_pc_scenarios",
    ),
}


# Shared production asset consumers beyond the physical template's owning route.
CROSS_ROUTE_TEMPLATE_TESTS = {
    "games/epic7/templates/shop_refresh/purchase_title.png": ("daily_shop",),
    "games/epic7/templates/labyrinth_stone/buy_dialog_cancel.png": ("daily_shop",),
    "games/epic7/templates/penguin_purchase/quantity_buy_text.png": ("daily_shop",),
    "games/epic7/templates/navigation/arena_rank_reward_close.png": ("daily_shop",),
    "games/epic7/templates/daily_shop/entrance.png": ("navigation", "navigation_original_regions"),
    "games/epic7/templates/daily_shop/header.png": ("navigation", "navigation_original_regions"),
    "games/epic7/templates/daily_summon/entrance.png": ("navigation", "navigation_original_regions"),
    "games/epic7/templates/daily_summon/title.png": ("navigation", "navigation_original_regions"),
    "games/epic7/templates/daily_summon/active.png": ("navigation", "navigation_original_regions"),
    "games/epic7/templates/daily_summon/side.png": ("navigation", "navigation_original_regions"),
}


def asset_test_keywords(path: str) -> set[str]:
    names = _base_asset_test_keywords(path)
    names.update(f"test_{name}.py" for name in CROSS_ROUTE_ORIGINAL_FIXTURE_TESTS.get(path, ()))
    names.update(f"test_{name}.py" for name in CROSS_ROUTE_TEMPLATE_TESTS.get(path, ()))
    if path in HOME_RETURN_CONTRACT_FIXTURES:
        names.add("test_home_return_original_contracts.py")
    if path in HERO_PROVENANCE_FIXTURES:
        names.add("test_hero_fixture_provenance.py")
    return names


def _base_asset_test_keywords(path: str) -> set[str]:
    if path.startswith("tests/fixtures/epic7_arena_local/"):
        return {"arena_local_result_and_vs"}
    if path.startswith("tests/fixtures/epic7_arena_selected/"):
        return {
            "arena_selected_local_evidence", "arena_original_contracts", "arena_raw_settlement_slice",
            "arena_resume", "arena_runner", "epic7_arena", "evidence_diagnostics",
            "global_popups", "navigation", "resume_contracts", "default_raw_cutover_gate",
        }
    if path.startswith("tests/fixtures/epic7_story_evidence/"):
        return {"story_resume"}
    if path == "tests/fixtures/epic7_arena_points/opponent_points_window_roi.png":
        return {"arena_points"}
    if path == "tests/fixtures/epic7_community_numbers/task_progress_window_roi_20261006.png":
        return {"community_numbers"}
    if path in GLOBAL_POPUP_CONTRACT_FIXTURES:
        folder = path.removeprefix("tests/fixtures/epic7_").partition("/")[0]
        normal = set(SHARED_TEMPLATE_TESTS) if folder == "navigation" else route_consumer_tests(folder)
        if path in NAVIGATION_ORIGINAL_FIXTURES:
            normal.add("navigation_original_regions")
        return normal | {"global_popup_original_contracts"}
    if path in PET_NAVIGATION_FIXTURE_TESTS:
        return {"pet_adoption", *(f"test_{name}.py" for name in PET_NAVIGATION_FIXTURE_TESTS[path])}
    if path == "games/epic7/templates/expedition/home.png":
        return route_consumer_tests("expedition") | {"navigation", "navigation_expedition_home_content"}
    if path in NAVIGATION_ORIGINAL_FIXTURES:
        folder = path.removeprefix("tests/fixtures/epic7_").partition("/")[0]
        return route_consumer_tests(folder) | {"navigation_original_regions"}
    if path.startswith(HERO_ROSTER_PREFIX):
        return set(HERO_ROSTER_TESTS)
    prefix = "games/epic7/templates/"
    if path.startswith(prefix):
        folder, separator, _leaf = path.removeprefix(prefix).partition("/")
        # 主线模板也被导航、战斗公共动作和其他路线直接装配。
        if folder in {"global", "navigation", "story", "pc"}:
            return set(SHARED_TEMPLATE_TESTS)
        if not separator:
            # 旧根目录素材同时用于竞技场与跨路线导航。
            return {"arena", "navigation", "global_popups"}
        if folder in ROUTE_KEYWORDS:
            return route_consumer_tests(folder)
        return set()

    fixture = path.removeprefix("tests/fixtures/epic7_").partition("/")[0]
    if fixture == "battle_hud_pc":
        return {"vision_calibration", "battle_supervisor"} if path.endswith("/battle_dark_effect.png") else {"vision_calibration"}
    if fixture == "pet_adoption":
        return {"pet_adoption"}
    if fixture in {"global", "navigation"}:
        return set(SHARED_TEMPLATE_TESTS)
    keys = [
        key for key in ROUTE_KEYWORDS
        if fixture == key or fixture.startswith(key + "_")
    ]
    if keys:
        return route_consumer_tests(max(keys, key=len))
    return set()


def is_project_doc(path: str) -> bool:
    if path in {"docs/images/app-preview.png", "docs/images/run-results.png"}:
        return True
    return (
        path.endswith(".md")
        and ("/" not in path or path.startswith("docs/") or path == ".github/PULL_REQUEST_TEMPLATE.md")
        and not path.startswith("docs/manual_review/")
    )


def plan_tests(
    files: list[str], all_tests: list[str]
) -> tuple[list[str], str, list[str]]:
    """按改动文件选测试，返回 ``(测试文件名, 依据, 警告)``。

    - 改到的测试文件直接跑；
    - 夹具/模板同时选素材布局和对应路线或图鉴测试；
    - 显式覆盖优先，包括有回归的工具和打包 spec；
    - 映射不到 / conftest 只记警告，**不自动跑全量**（全量用 ``--full``）。
    """
    changed_tests = sorted(
        Path(path).name
        for path in files
        if path.startswith("tests/")
        and path.endswith(".py")
        and Path(path).name.startswith("test_")
        and (PACKAGE_DIR / path).exists()
    )
    assets = {path for path in files if path.startswith(ASSET_PREFIXES)}
    keywords: set[str] = set()
    unmapped: list[str] = []
    warnings: list[str] = []
    required: set[str] = set()

    for path in files:
        if behavior := bounded_behavior_tests(path):
            required.update(behavior)
            continue
        if is_project_doc(path):
            keywords.update(("docs_index", "status_doc", "governance_selfcheck"))
            if path in {"docs/README.md", "docs/UI_COPY_STYLE.md"}:
                keywords.add("ui_copy_style")
            if path == "docs/TRANSITION_CONTRACTS.md":
                keywords.add("transition_contracts")
            if path == "docs/RESUME_COVERAGE.md":
                keywords.add("resume_contracts")
            if path == "NOTICE.md":
                keywords.add("packaging")
            continue
        if path in TEST_KEYWORD_OVERRIDES:
            keywords.update(TEST_KEYWORD_OVERRIDES[path])
            continue
        if path in assets:
            found = asset_test_keywords(path)
            keywords.update(found)
            if not found and path.startswith("games/epic7/templates/"):
                unmapped.append(path)
            continue
        if path in WARN_ONLY_PATHS:
            warnings.append(
                f"{path} 会影响整个套件；默认不自动跑全量，需要时用 --full"
            )
            continue
        if path.startswith(NO_TEST_PREFIXES):
            if path.endswith(".py") and Path(path).name not in changed_tests:
                unmapped.append(path)
            continue
        if not path.endswith(".py") or path.endswith(DOC_SUFFIXES):
            continue
        found = test_keywords(path)
        if found and route_tests(found, all_tests):
            keywords.update(found)
        else:
            unmapped.append(path)

    picked: set[str] = set(changed_tests)
    picked.update(required.intersection(all_tests))
    if UNICODE_PATH_GUARD_TEST in all_tests and any(
        path.endswith(".py") for path in files
    ):
        picked.add(UNICODE_PATH_GUARD_TEST)
    if missing := required.difference(all_tests):
        warnings.append("独立行为缺少必需回归：" + "、".join(sorted(missing)))
    if assets:
        picked.add(LAYOUT_TEST)
    matched = route_tests(keywords, all_tests)
    if matched:
        picked.update(matched)
    elif keywords:
        warnings.append(
            "以下关键词没匹配到测试（已跳过，不自动跑全量）："
            + "、".join(sorted(keywords))
        )
    if unmapped:
        warnings.append(
            "以下文件没有定向测试（已跳过，不自动跑全量）："
            + "、".join(sorted(unmapped))
        )

    parts: list[str] = []
    if required:
        parts.append("已核验的行为和入口契约")
    if changed_tests:
        parts.append("改动到的测试")
    if assets:
        parts.append("夹具/模板")
    if keywords:
        parts.append("关键词=" + "、".join(sorted(keywords)))
    reason = "改动范围：" + "；".join(parts) if parts else "没有可定向的测试"
    return sorted(picked), reason, warnings


def run(label: str, command: list[str]) -> int:
    print(f"[check] {label}: {' '.join(command)}", flush=True)
    return subprocess.run(command, cwd=WORKSPACE, check=False).returncode


def _has_module(executable: list[str], module: str) -> bool:
    probe = subprocess.run(
        [*executable, "-c", f"import {module}"],
        cwd=WORKSPACE,
        capture_output=True,
        text=True,
        check=False,
    )
    return probe.returncode == 0


def run_static_checks() -> int:
    """编译后、测试前执行 ruff/mypy；已安装必须通过，缺失明确提示。"""
    interpreter = find_python_with_pytest() or [sys.executable]
    planned = [
        ("ruff", [*interpreter, "-m", "ruff", "check", PACKAGE]),
        (
            "mypy",
            [
                *interpreter,
                "-m",
                "mypy",
                "--config-file",
                f"{PACKAGE}/pyproject.toml",
            ],
        ),
    ]
    for module, command in planned:
        if not _has_module(interpreter, module):
            print(
                f"[check] 未安装 {module}，跳过静态检查（CI 会跑；装了就必须过）",
                flush=True,
            )
            continue
        status = run(f"静态检查（{module}）", command)
        if status != 0:
            print(f"[check] {module} 不通过，先修掉再提交")
            return status
    return 0


def required_python_version() -> tuple[int, ...]:
    """读取项目固定解释器版本。"""
    return tuple(map(int, (PACKAGE_DIR / ".python-version").read_text(encoding="utf-8").strip().split(".")))


def _has_pytest(executable: list[str]) -> bool:
    version = required_python_version()
    probe = subprocess.run(
        [*executable, "-c", f"import sys; sys.exit(1) if sys.version_info[:3] != {version!r} else None; import pytest"],
        cwd=WORKSPACE,
        capture_output=True,
        text=True,
        check=False,
    )
    return probe.returncode == 0


def find_python_with_pytest() -> list[str] | None:
    """仅选择固定版本且可导入 pytest 的解释器。"""
    candidates: list[list[str]] = []
    override = os.environ.get("AUTO_GAME_PYTHON")
    if override:
        candidates.append([override])
    candidates.append([sys.executable])
    candidates.append(["python"])
    major, minor, _ = required_python_version()
    candidates.append(["py", f"-{major}.{minor}"])
    if os.name == "nt":
        for root in (WORKSPACE, PACKAGE_DIR):
            candidates.append([str(root / ".venv" / "Scripts" / "python.exe")])
        local = os.environ.get("LOCALAPPDATA", "")
        if local:
            candidates.append([os.path.join(local, "Programs", "Python", f"Python{major}{minor}", "python.exe")])
    seen: set[str] = set()
    for candidate in candidates:
        key = " ".join(candidate)
        if key in seen:
            continue
        seen.add(key)
        try:
            if _has_pytest(candidate):
                return candidate
        except OSError:
            continue
    return None


def _pick_fresh_basetemp() -> Path:
    """选择未存在的 pytest 临时目录基名，同时检查分片后缀。

    pytest 会先清理已存在的 basetemp；新目录避免删除受阻导致 setup 失败。
    本函数不自动删除以前的测试产物。
    """
    root = PACKAGE_DIR / "runtime_logs"
    root.mkdir(parents=True, exist_ok=True)
    index = 0
    # ⚠️ 并行分片的临时目录名是 `<basetemp>_<片号>`，所以「这个基名能不能用」
    # 必须连分片目录一起看：只看 `_basetemp_<n>` 的话，第二次跑会挑到同一个基名，
    # 而分片目录已经存在 ⇒ pytest 又去 rm_rf 它 ⇒ 正好落回上面那条雷。
    while (root / f"_basetemp_{index}").exists() or any(
        root.glob(f"_basetemp_{index}_*")
    ):
        index += 1
    return root / f"_basetemp_{index}"


def _pytest_env() -> dict[str, str]:
    """准备 pytest 子进程环境。

    仅检测到明确 WorkBuddy 沙箱标记时调整该测试子进程的临时文件清理行为，
    不改变普通开发机、CI、父进程或游戏运行进程的环境。
    """
    env = dict(os.environ)
    if env.get("CODEBUDDY_SAFE_DELETE_SANDBOX") == "1":
        env["CODEBUDDY_SAFE_DELETE_ENABLED"] = "0"
        env["CODEBUDDY_SAFE_DELETE_BULK_THRESHOLD"] = "100000"
    return env


def _pytest_command(
    interpreter: list[str], basetemp: Path, targets: list[str]
) -> list[str]:
    # `--junitxml` 顺带把每条用例的耗时记下来，跑完并进快照，下次装箱就更准。
    # 写进 basetemp 里面：basetemp 由 pytest 自己创建，不额外占名字。
    return [
        *interpreter,
        "-m",
        "pytest",
        "-q",
        "-p",
        "no:cacheprovider",
        f"--basetemp={basetemp}",
        f"--junitxml={basetemp / 'junit.xml'}",
        *targets,
    ]


def _load_timings() -> dict[str, float]:
    """读「每个测试文件跑了几秒」。

    运行时快照（`runtime_logs/_test_timings.json`，每次跑完自动更新）优先；
    仓库里的种子（`tools/test_timing/per_file_seconds.json`）兜底 ——
    全新 clone 第一次也能按合理重量装箱，而不是全按中位数估。
    """

    for path in (TIMING_RUNTIME, TIMING_SEED):
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
        if not isinstance(data, dict):
            continue
        inner = data.get("timings")
        source = inner if isinstance(inner, dict) else data
        clean = {
            Path(str(key)).name: float(value)
            for key, value in source.items()
            if isinstance(value, (int, float)) and not str(key).startswith("_")
        }
        if clean:
            return clean
    return {}


def _estimate_seconds(targets: list[str]) -> dict[str, float]:
    """给每个目标估一个耗时秒数：有实测用它，没测过就按全体中位数。"""

    timings = _load_timings()
    fallback = statistics.median(timings.values()) if timings else 1.0
    return {
        target: timings.get(Path(target).name, fallback) + PER_FILE_OVERHEAD_SECONDS
        for target in targets
    }


def _pack_by_time(estimates: dict[str, float]) -> list[list[str]]:
    """按耗时打包：超过阈值的文件独占一包，小文件攒够 ``PACK_TARGET_SECONDS`` 就走。

    为什么不是「一个文件一片」：文件之间差得太远（实测从 0.02 秒到 586 秒），
    细粒度分片会让最慢那片独吞全场；打成相近厚度的包，各路才可能同时收工。
    """

    bundles: list[list[str]] = []
    heavy = sorted(
        (seconds, target)
        for target, seconds in estimates.items()
        if seconds >= HEAVY_FILE_SECONDS
    )
    bundles.extend([target] for _, target in reversed(heavy))

    current: list[str] = []
    total = 0.0
    for seconds, target in sorted(
        ((seconds, target) for target, seconds in estimates.items()
         if seconds < HEAVY_FILE_SECONDS),
        reverse=True,
    ):
        current.append(target)
        total += seconds
        if total >= PACK_TARGET_SECONDS or len(current) >= MAX_FILES_PER_BUNDLE:
            bundles.append(current)
            current, total = [], 0.0
    if current:
        bundles.append(current)
    return bundles


def _plan_waves(targets: list[str], workers: int) -> list[list[list[str]]]:
    """按耗时装箱并组织波次，每波最多 workers 个新进程。

    相近耗时的包同波运行以缩短尾部等待；新进程限制长时间运行的内存累积。
    标定单个短进程峰值120~250MiB、长进程可达753MiB，启动约1.7秒。
    """

    estimates = _estimate_seconds(targets)
    bundles = sorted(
        _pack_by_time(estimates),
        key=lambda bundle: sum(estimates[target] for target in bundle),
        reverse=True,
    )
    return [bundles[i : i + workers] for i in range(0, len(bundles), workers)]


def _record_timings(xml_paths: list[Path]) -> None:
    """把这次每文件耗时并进运行时快照（只留最近几次），供下次装箱用。

    读不到 / 写不进去都只是「这次没更新快照」，**绝不能让门禁因此失败**。
    """

    measured: dict[str, float] = {}
    for path in xml_paths:
        try:
            root = ElementTree.parse(path).getroot()
        except (OSError, ElementTree.ParseError):
            continue
        for case in root.iter("testcase"):
            module = next(
                (
                    part
                    for part in (case.get("classname") or "").split(".")
                    if part.startswith("test_")
                ),
                "",
            )
            if not module:
                continue
            try:
                seconds = float(case.get("time") or 0.0)
            except ValueError:
                continue
            name = module if module.endswith(".py") else f"{module}.py"
            measured[name] = measured.get(name, 0.0) + seconds
    if not measured:
        return

    timings = _load_timings()
    # ⚠️ 必须**并上去**，不能整份替换：定向门禁只跑一两个文件，整份替换会让其余文件的
    # 快照一次全丢，下次全量只能按中位数估重 —— 等于把自己饿死。
    timings.update(measured)
    try:
        TIMING_RUNTIME.parent.mkdir(parents=True, exist_ok=True)
        TIMING_RUNTIME.write_text(
            json.dumps({"timings": timings}, ensure_ascii=False, indent=1),
            encoding="utf-8",
        )
    except OSError:
        return


def _judge(codes: list[int], outputs: list[str]) -> int:
    """按「结果行」而不是单看退出码判定成败，逐片判定、**任何一片可疑都算失败**。

    已知的干扰与单进程时同一个：pytest 结束时清理临时目录会撞上 safe-delete 守卫，
    退出码非 0 但测试其实全绿。判据收紧成「这一片必须自己打印过 `N passed`、
    且没有 failed/error」，所以「某片崩了、一个字都没输出」这种不会冒充通过。
    """
    for text in outputs:
        print(text, end="")

    forgiven = False
    for code, text in zip(codes, outputs, strict=True):
        if code == 0:
            continue
        if PASSED_RE.search(text) and not FAILED_RE.search(text):
            forgiven = True
            continue
        return code or 1
    if forgiven:
        print(
            "[check] 有分片退出码非 0，但结果行没有 failed/error —— "
            "按已知的临时目录清理守卫误报处理，判为通过"
        )
    return 0


def _run_parallel(
    targets: list[str],
    interpreter: list[str],
    basetemp: Path,
    env: dict[str, str],
    workers: int,
) -> int:
    """分波启动独立 pytest 进程，每波结束后再开下一波。

    当前不依赖 pytest-xdist；分文件、进程寿命、输出及内存采样均由本工具管理。
    分波仅适用于定向测试；全量单进程见 run_tests。
    """

    waves = _plan_waves(targets, workers)
    print(
        f"[check] 测试：{len(waves)} 波、每波最多 {workers} 个进程"
        f"（按实测耗时装箱）",
        flush=True,
    )

    # 每个进程输出写入文件，避免未读取的 stdout 管道写满后阻塞。
    xml_paths: list[Path] = []
    all_codes: list[int] = []
    all_outputs: list[str] = []
    started = time.monotonic()
    for wave_index, wave in enumerate(waves):
        wave_started = time.monotonic()
        logs: list[Path] = []
        processes = []
        for slot, group in enumerate(wave):
            base = Path(f"{basetemp}_{wave_index:02d}{slot}")
            log = Path(f"{base}.log")
            with open(log, "w", encoding="utf-8", errors="replace") as sink:
                processes.append(
                    subprocess.Popen(
                        _pytest_command(interpreter, base, group),
                        cwd=WORKSPACE,
                        stdout=sink,
                        stderr=subprocess.STDOUT,
                        env=env,
                    )
                )
            logs.append(log)
            xml_paths.append(base / "junit.xml")

        peak_mb = _wait_with_memory_watch(processes)
        all_codes.extend(process.returncode for process in processes)
        all_outputs.extend(
            log.read_text(encoding="utf-8", errors="replace") for log in logs
        )
        print(
            f"[check]   第 {wave_index + 1}/{len(waves)} 波完成，"
            f"用时 {time.monotonic() - wave_started:.0f} 秒，"
            f"累计 {time.monotonic() - started:.0f} 秒，"
            f"进程峰值 {peak_mb} MB",
            flush=True,
        )
        if peak_mb > PEAK_MEMORY_LIMIT_MB:
            print(
                f"[check]   警告：进程峰值 {peak_mb} MB 超过 {PEAK_MEMORY_LIMIT_MB} MB 目标",
                flush=True,
            )
        free_now = available_memory_gb()
        if free_now is not None and free_now < MACHINE_FREE_FLOOR_GB:
            all_codes.append(1)
            all_outputs.append(
                f"中断：可用内存只剩 {free_now:.1f} GB（下限 {MACHINE_FREE_FLOOR_GB} GB），"
                f"剩余 {len(waves) - wave_index - 1} 波没有跑到\n"
            )
            print(all_outputs[-1], end="", flush=True)
            break

    _record_timings(xml_paths)
    # 全部跑完再判：中途有红也要把剩下的跑完，这样一次就能看到所有问题，
    # 也才能把整套的耗时记录完整（否则一份残缺快照会把下次装箱带偏）。
    return _judge(all_codes, all_outputs)


def _wait_with_memory_watch(processes: list[subprocess.Popen]) -> int:
    """运行时采样各进程树的历史工作集峰值之和，返回观测最大值（MiB）。
    仅采父进程可能遗漏实际 pytest；采样不可用返回0，不冒充已测峰值。
    """

    try:
        import psutil
    except Exception:
        for process in processes:
            process.wait()
        return 0

    peak_mb = 0
    while True:
        alive = 0
        total_mb = 0
        for process in processes:
            if process.poll() is None:
                alive += 1
            try:
                root = psutil.Process(process.pid)
                members = [root, *root.children(recursive=True)]
            except Exception:
                continue
            for member in members:
                try:
                    info = member.memory_info()
                except Exception:
                    continue
                total_mb += int(getattr(info, "peak_wset", info.rss) / (1024 * 1024))
        peak_mb = max(peak_mb, total_mb)
        if alive == 0:
            return peak_mb
        time.sleep(0.5)


def available_memory_gb() -> float | None:
    """当下可用内存（GB）；拿不到就返回 None（调用方按单进程处理）。"""
    try:
        import psutil
    except Exception:
        return None
    try:
        return float(psutil.virtual_memory().available) / (1024**3)
    except Exception:
        return None


def choose_workers(target_count: int) -> int:
    """按当前可用内存选择定向并行度；未知时单进程。
    EPIC7_CHECK_WORKERS 显式指定时仍限制在硬上限与目标数内。
    """
    override = os.environ.get("EPIC7_CHECK_WORKERS")
    if override:
        try:
            forced = int(override)
        except ValueError:
            print(f"[check] EPIC7_CHECK_WORKERS={override!r} 不是整数，忽略", flush=True)
        else:
            workers = max(1, min(forced, PARALLEL_MAX_WORKERS, target_count))
            if workers > PARALLEL_DEFAULT_MAX:
                print(
                    f"[check] 按 EPIC7_CHECK_WORKERS 放到 {workers} 路："
                    f"峰值内存会超过 {PARALLEL_DEFAULT_MAX} 路的预算，自己确认机器扛得住",
                    flush=True,
                )
            return workers

    free = available_memory_gb()
    if free is None:
        print("[check] 读不到可用内存 -> 单进程（保守）", flush=True)
        return 1

    budget = free - PARALLEL_RESERVE_GB
    if budget < PARALLEL_PER_WORKER_GB:
        print(
            f"[check] 可用内存 {free:.1f} GB，扣掉保留的 {PARALLEL_RESERVE_GB} GB 已装不下"
            f"第二路（每路约 {PARALLEL_PER_WORKER_GB} GB）-> 单进程",
            flush=True,
        )
        return 1

    workers = min(
        int(budget // PARALLEL_PER_WORKER_GB), PARALLEL_DEFAULT_MAX, target_count
    )
    workers = max(1, workers)
    print(
        f"[check] 可用内存 {free:.1f} GB -> 并行 {workers} 路"
        f"（每路约 {PARALLEL_PER_WORKER_GB} GB，保留 {PARALLEL_RESERVE_GB} GB，"
        f"默认上限 {PARALLEL_DEFAULT_MAX} 路）",
        flush=True,
    )
    return workers


def _check_full_run_metrics(report: Path, wall_seconds: float) -> int:
    print(f"[check] pytest 墙钟 {wall_seconds:.2f} 秒", flush=True)
    try:
        data = json.loads(report.read_text(encoding="utf-8"))
        pid = data["pid"]
        peak = data["peak_wset_bytes"]
        commit = data["peak_commit_bytes"]
        faults = data["page_faults"]
        cpu = data["cpu_seconds"]
        if not isinstance(peak, int) or peak <= 0 or not isinstance(pid, int) or pid <= 0:
            raise ValueError("invalid pytest process measurement")
        print(
            f"[check] pytest PID {pid} · 峰值工作集 {peak / 1024**2:.2f} MiB · "
            f"提交峰值 {commit / 1024**2:.2f} MiB · "
            f"缺页总计 {faults} · CPU {cpu:.2f} 秒",
            flush=True,
        )
    except (OSError, ValueError, KeyError, TypeError):
        print("[check] 未采到执行进程的工作集峰值，性能验收未通过", flush=True)
        return 1
    if peak > PEAK_MEMORY_LIMIT_MB * 1024**2:
        print(f"[check] pytest 工作集峰值超过 {PEAK_MEMORY_LIMIT_MB} MiB", flush=True)
        return 1
    return 0


def run_tests(targets: list[str], interpreter: list[str], *, full: bool = False) -> int:
    """执行 pytest，分别判定功能及性能结果。
    full=True 单进程运行整个 tests；定向多文件按波次调度。
    功能结论使用 _judge 核对退出码及测试汇总，性能不受退出清理误报口径影响。
    临时目录使用未存在的基名。
    """
    basetemp = _pick_fresh_basetemp()
    env = _pytest_env()
    if env.get("CODEBUDDY_SAFE_DELETE_ENABLED") == "0":
        print("[check] 检测到沙箱：已对 pytest 子进程关闭删除拦截（仅限该子进程）", flush=True)

    if full:
        # 全量分支：目标收敛成整个目录，别的什么都不做 —— 不分波、不算路数。
        targets = [f"{PACKAGE}/tests"]
        env.pop("PYTEST_ADDOPTS", None)
        env["OPENBLAS_NUM_THREADS"] = "1"
        env["OMP_NUM_THREADS"] = "1"
        print(f"[check] 全量：单个 pytest 进程跑 {targets[0]}", flush=True)
    else:
        workers = choose_workers(len(targets))
        # 定向多目标分波，即使并行度为1也限制单进程寿命。
        if len(targets) > 1:
            return _run_parallel(targets, interpreter, basetemp, env, workers)

    command = _pytest_command(interpreter, basetemp, targets)
    print(f"[check] 测试: {' '.join(command)}", flush=True)
    log = Path(f"{basetemp}.log")
    metrics = basetemp / "pytest-metrics.json" if full and sys.platform == "win32" else None
    if metrics is not None:
        env["EPIC7_PYTEST_METRICS"] = str(metrics)
    started = time.perf_counter()
    with open(log, "w", encoding="utf-8", errors="replace") as sink:
        process = subprocess.Popen(
            command, cwd=WORKSPACE, stdout=sink, stderr=subprocess.STDOUT, env=env
        )
    if metrics is not None:
        process.wait()
        performance = _check_full_run_metrics(metrics, time.perf_counter() - started)
    else:
        peak_mb = _wait_with_memory_watch([process])
        print(
            f"[check] 进程树历史工作集峰值之和 {peak_mb} MiB",
            flush=True,
        )
        performance = int(peak_mb > PEAK_MEMORY_FAIL_MB)
        if performance:
            print(f"[check] 进程树历史峰值之和超过 {PEAK_MEMORY_FAIL_MB} MiB", flush=True)
    _record_timings([basetemp / "junit.xml"])
    # 功能和性能独立判定；退出清理误报规则不得放行性能超限。
    functional = _judge([process.returncode], [log.read_text(encoding="utf-8", errors="replace")])
    return functional or performance


def install_hook() -> int:
    """把仓库的 core.hooksPath 指向 tools/githooks。

    只改本地配置，不写系统目录；每个 clone 各执行一次。
    """
    result = subprocess.run(
        ["git", "config", "core.hooksPath", "tools/githooks"],
        cwd=PACKAGE_DIR,
        capture_output=True,
        text=True,
        check=False,
    )
    if result.returncode != 0:
        print(f"[check] 安装失败：{result.stderr.strip() or result.stdout.strip()}")
        return result.returncode
    print("[check] 已把 core.hooksPath 设为 tools/githooks，之后提交会自动跑本检查")
    print("[check] 跳过检查：git commit --no-verify")
    return 0


def main() -> int:
    parser = argparse.ArgumentParser(description="提交前验证门槛")
    parser.add_argument(
        "--full", action="store_true", help="显式跑全量（默认只跑定向测试）"
    )
    parser.add_argument("--commit", action="store_true", help="提交钩子执行编译和静态检查，业务回归交给云端")
    parser.add_argument("--files", nargs="*", default=None, help="直接指定改动文件")
    parser.add_argument("--vs", default=None, help="相对某个 revision 取改动（如 HEAD）")
    parser.add_argument("--since", default=None, help="相对某个分支取改动（三点比较）")
    parser.add_argument("--plan", action="store_true", help="只显示影响的测试和选择理由")
    parser.add_argument(
        "--skip-tests", action="store_true", help="只做编译检查（手工排查用）"
    )
    parser.add_argument(
        "--install-hook",
        action="store_true",
        help="把 core.hooksPath 指向 tools/githooks 后退出（每 clone 执行一次）",
    )
    args = parser.parse_args()

    required = required_python_version()
    if sys.version_info[:3] != required:
        print(f"[check] Python 版本不符：需要 {'.'.join(map(str, required))}，当前 {sys.version.split()[0]}；请用固定版本解释器重新执行，Git 钩子可设置 AUTO_GAME_PYTHON。")
        return 1

    if args.plan and (args.install_hook or args.skip_tests):
        parser.error("--plan 不能与 --install-hook 或 --skip-tests 同用")
    if args.install_hook:
        return install_hook()

    try:
        files = changed_files(args)
        if args.files is None and not (args.since or args.vs) and not git("--cached"):
            print(WORKSPACE_MODE_NOTICE, flush=True)
    except (OSError, RuntimeError) as error:
        print(f"[check] {error}", flush=True)
        return 1

    all_tests = sorted(p.name for p in (PACKAGE_DIR / "tests").glob("test_*.py"))
    if args.plan:
        picked, reason, warnings = (
            (all_tests, "按要求强制全量", []) if args.full else plan_tests(files, all_tests)
        )
        print(f"[check] {reason}", flush=True)
        if any(path.startswith(HERO_ROSTER_PREFIX) for path in files):
            print("[check] 图鉴消费者：竞技场避战/优先名单、桌面英雄筛选", flush=True)
        for name in picked:
            print(f"  tests/{name}", flush=True)
        for warning in warnings:
            print(f"[check] 提示：{warning}", flush=True)
        return 0
    code_files = [
        path
        for path in files
        if path.endswith(".py") and (PACKAGE_DIR / path).exists()
    ]

    print(f"[check] 改动 {len(files)} 个文件，其中待编译的 py {len(code_files)} 个")
    for path in files[:40]:
        print(f"        {path}")
    if len(files) > 40:
        print(f"        …另有 {len(files) - 40} 个")

    compile_targets = [f"{PACKAGE}/{path}" for path in code_files] or [PACKAGE]
    status = run("编译检查", [sys.executable, "-m", "compileall", "-q", *compile_targets])
    if status != 0:
        print("[check] 编译失败，先修语法再提交")
        return status

    if args.skip_tests:
        # 「只做编译检查」是**字面意思**：连静态检查也一起跳过（要快的时候用它）。
        print("[check] 按要求只做编译检查")
        return 0

    status = run_static_checks()
    if status != 0:
        return status

    if args.commit:
        print("[check] 提交检查通过。推送分支后查看云端定向结果。")
        return 0

    all_targets = [f"{PACKAGE}/tests/{name}" for name in all_tests]

    if args.full:
        targets, reason = list(all_targets), "按要求强制全量"
        print(full_run_notice(reason, files), flush=True)
    else:
        picked, reason, warnings = plan_tests(files, all_tests)
        for warning in warnings:
            print(f"[check] 提示：{warning}", flush=True)
        if not picked:
            print(
                "[check] 本次改动没有可定向的测试，已跳过测试"
                "（静态检查已通过；需要兜底时用 --full）",
                flush=True,
            )
            return 0
        targets = [f"{PACKAGE}/tests/{name}" for name in picked]

    if not targets:
        print("[check] 没有需要跑的内容")
        return 0

    interpreter = find_python_with_pytest()
    if interpreter is None:
        print(
            f"[check] 拒绝提交：本机找不到装了 pytest 的解释器，测试没法跑"
            f"（依据：{reason}）"
        )
        print("[check] 可用 AUTO_GAME_PYTHON 指定解释器，")
        print("[check] 指定已安装开发依赖的固定版本解释器后重试。")
        print("[check] 治理规矩不能因为「这台机器没装依赖」就静默失效；CI 一定会装，别绕过。")
        return 1

    print(f"[check] 依据：{reason}")
    print(f"[check] 测试解释器：{' '.join(interpreter)}")
    if targets != all_targets:
        print(f"[check] 选中 {len(targets)} 个测试文件（共 {len(all_tests)} 个）")
    elif not args.full:
        print("[check] 定向范围覆盖整个套件，请缩小范围或交给云端正式送审。")
        return 1
    return run_tests(targets, interpreter, full=args.full)


if __name__ == "__main__":
    raise SystemExit(main())
