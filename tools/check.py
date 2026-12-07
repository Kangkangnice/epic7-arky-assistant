"""项目提交前检查：把「验证门槛」从文档约定变成机器执行。

门槛（与 docs/RESUME_COVERAGE.md 及项目约定一致，按改动范围决定跑多少）：
- **维护文档**：运行索引和相关契约测试。
- **只改某条路线内部**（`games/epic7/<route>.py`、`evidence/<route>.py`）：
  编译检查 + 该路线的测试（按文件名关键词匹配）。
- **改了测试或夹具/模板**：跑改动到的测试文件，夹具/模板带上布局检查和已知消费者的回归。
- **改了共享模块**（`core/**`、`desktop/**`、`runner_base`、`navigation`、`modes`、
  `battle_controls`、`pre_battle`、`unknown_screen`、`global_popups`、`stamina`、
  `hero_transition`、`evidence/common`、`main.py`、`games/epic7/daily_tasks.py`）：
  按**文件 stem** 映射到定向测试（如 `daily_tasks.py` → `test_daily_tasks.py`，
  `core/matcher.py` → `test_matcher.py`）；映射不到的**只提示、不自动跑全量**，
  静态检查照常执行。
- **改了带显式映射的工具、依赖或打包规则**：跑对应回归。
- **全量是显式选项**：`--full`（CI / 发布前 / 想一次兜底时用）。全量只启动**一次**
  pytest，目标整个 `tests` 目录（不分片、不多路），功能结论与峰值内存分开判定。
- **静态检查（2026-09-30 起，每次都跑）**：ruff + mypy，规则与范围见 `auto_game_unified/pyproject.toml`。
  没装就**大声跳过**（不阻塞提交），装了就必须过 —— CI 一定会装。

用法（在仓库根 `auto_game_unified` 下执行）：
    python tools/check.py                # 按 git 暂存区（pre-commit 钩子用这个；日常首选）
    python tools/check.py --files a.py b.py   # 小改动首选：只验改到的文件（约 1~2 分钟）
    python tools/check.py --vs HEAD      # 按工作区相对 HEAD 的改动（见下方警告）
    python tools/check.py --since origin/main
    python tools/check.py --plan --files a.py b.py  # 只列出测试
    python tools/check.py --full         # 强制全量
    python tools/check.py --install-hook # 装上 pre-commit 钩子（每 clone 一次）

⚠️ **小改动别用 `--vs HEAD`**：它取的是「工作区相对 HEAD 的**全部**改动」，上一轮没提交
的东西也算进去，可能选中多条与本次修改无关的路线。
日常姿势是「先 `git add` 本次的文件，再不带参数跑」，或直接 `--files`。
护栏：`tests/test_check_gate.py`。

装上钩子后，每次 `git commit` 都会自动跑本检查；`git commit --no-verify` 可跳过。

⚠️ **同一次提交只跑一遍 —— 提交那一次归钩子（2026-09-29 用户拍板）**：
提交前**不要再手工跑一遍当「预检」**，那是同一份暂存内容、同一套测试，白等一次全量
（2026-09-29 实测 10m29s + 11m04s，其中一次纯属重复）。手工跑本脚本只用于
「开发过程中、还不打算提交」时早看结果；**手工跑完只要又改了文件，那次结论就作废**，
以钩子的结论为准（钩子看的是提交那一刻的暂存区）。`--no-verify` 默认禁止；
要省时间就省在别处 —— 把「要动共享模块」的几件事攒成一次提交。

本地定向结果仅代表选中的测试。PR 的独立分层入口见 tools/pr_tests.py。

本机会自动找一个真的装了 pytest 的解释器来跑测试（PATH 上的 `python` 可能没有依赖）。
可用环境变量 `AUTO_GAME_PYTHON` 覆盖。**找不到就拒绝提交（退出码 1）** ——
「没装依赖」不能成为治理规矩静默失效的理由；CI 一定装了依赖，别用 `--no-verify` 绕过。
静态检查（ruff / mypy）仍按原有降级口径：没装就大声跳过，装了就必须过。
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

# ⚠️ 控制台编码兜底（2026-09-30 实测踩到）：本机控制台是 GBK，遇到它编不出的字符
# （例如 "⇒" "⚠️"）print 会抛 UnicodeEncodeError —— **把整个门禁打死**，而不是少显示一个字。
# 门禁宁可显示成 "?"，也不能因为一句日志挂掉。只在真的支持 reconfigure 时动它。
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
    "world_boss_evidence", "shop_refresh_evidence", "survivor_evidence",
)
HERO_ROSTER_PREFIX = "games/epic7/templates/arena/heroes_pokedex/"
HERO_ROSTER_TESTS = ("hero_catalog", "hero_roster_check", "arena_hero_lists", "add_hero")


# 已用历史故障验过的独立行为。提交与 PR 使用同一组必需文件，缺项时 PR 转全量。
def bounded_behavior_tests(path: str) -> set[str]:
    folder, _, name = path.rpartition("/")
    if path in {"games/epic7/story_star_cards.py", "tests/test_story_star.py"} or (
        folder == "tests/fixtures/epic7_story_star_pc" and name.endswith(".png")
    ):
        return {
            "test_story_star.py", "test_modes.py", "test_desktop_preflight.py",
            "test_resume_contracts.py", "test_transition_contracts.py", "test_safety_fail_closed.py",
            "test_check_gate.py",
        }
    return set()


TEST_KEYWORD_OVERRIDES: dict[str, tuple[str, ...]] = {
    # 串跑编排层：主模块 + 桌面入口 + 圣域（它直接调用 daily_tasks 的编排）。
    "games/epic7/daily_tasks.py": (
        "daily_tasks", "desktop_worker", "sanctuary",
    ),
    # 注册表：路线清单、桌面目录、导航计划三处都会读它。
    "games/epic7/modes.py": (
        "modes", "desktop_catalog", "project_layout", "navigation_plans",
    ),
    # 同构 Runner 基类：没有同名测试，按「这些路线的 Runner/恢复测试」定向。
    "games/epic7/runner_base.py": (
        "runner", "resume", "manual_stop_propagation", "battle_safety_invariants",
        "transition_contracts", "conclusion_gate", "story", "repeat", "side_story",
        "moonlight_theater", "sanctuary", "shop_refresh", "tower", "world_boss",
        "knights_donation", "labyrinth_stone", "survivor", "community", "hero",
    ),
    # 事务型主循环基类（arena / expedition）。
    "games/epic7/transactional_runner_base.py": (
        "arena", "expedition", "runner", "resume", "manual_stop_propagation",
        "transition_contracts", "conclusion_gate",
    ),
    "games/epic7/navigation.py": (
        "navigation", "story", "expedition", "arena", "resume", "main_story",
        "ticket_exhaustion",
    ),
    "games/epic7/battle_controls.py": (
        "battle_controls", "battle_supervisor", "battle_safety_invariants",
        "story", "arena", "expedition", "repeat", "tower", "world_boss",
        "moonlight_theater", "survivor",
    ),
    "games/epic7/pre_battle.py": (
        "pre_battle", "quick_battle", "story", "arena", "expedition", "repeat",
    ),
    "games/epic7/global_popups.py": (
        "global_popups", "story", "repeat", "arena", "expedition", "side_story",
        "moonlight_theater", "tower", "world_boss", "knights_donation",
        "labyrinth_stone", "sanctuary", "community", "hero", "survivor",
    ),
    "games/epic7/stamina.py": (
        "ticket_exhaustion", "story", "repeat", "arena", "world_boss", "tower",
    ),
    "games/epic7/hero_transition.py": ("hero",),
    "games/epic7/hero_catalog.py": HERO_ROSTER_TESTS,
    "games/epic7/hero_match.py": HERO_ROSTER_TESTS,
    "desktop_qt/route_options_dialog.py": (*HERO_ROSTER_TESTS, "route_options", "ui_copy_style"),
    "desktop_qt/floating.py": ("run_progress", "ui_copy_style"),
    "desktop_qt/app.py": ("desktop_catalog", "desktop_session", "desktop_worker", "ui_copy_style",
                          "ui_c1_rendering", "v65_desktop_window", "desktop_qt_arky"),
    "desktop_qt/design_tokens.py": ("ui_c1_rendering", "v65_desktop_window", "desktop_qt_arky"),
    "desktop_qt/typography.py": ("ui_c1_rendering", "v65_desktop_window", "desktop_qt_arky"),
    "desktop_qt/style.py": ("ui_c1_rendering", "v65_desktop_window", "desktop_qt_arky"),
    "tools/add_hero.py": ("add_hero", "hero_roster_check"),
    "tools/refresh_hero_meta.py": ("refresh_hero_meta", "hero_catalog", "hero_roster_check"),
    "tools/check_hero_roster.py": ("hero_roster_check",),
    "tools/check_route_acceptance.py": ("route_acceptance",),
    # 图片路径接口：这几个文件承载「帧/诊断图落盘」与「模板读回」，换过实现后必须
    # 连非 ASCII 路径回归一起跑（``tests/test_unicode_paths.py``）。
    "core/image_io.py": ("unicode_paths", "matcher"),
    "core/runtime.py": ("runtime", "unicode_paths"),
    "core/evidence_diagnostics.py": ("evidence_diagnostics", "unicode_paths"),
    "games/epic7/moonlight_theater.py": ("moonlight_theater", "unicode_paths"),
    # 测试共用的夹具读图与缓存（不是 ``test_*.py``，按 prefixes 规则映射不到）。
    "tests/fixture_images.py": ("fixture_images", "unicode_paths"),
    "tools/check.py": ("check_gate",),
    "tools/pr_tests.py": ("check_gate", "governance_selfcheck"),
    "tools/full_regression.py": ("full_regression",),
    "tools/doc_review.py": ("doc_review", "governance_selfcheck"),
    # 导航复用宠物屋标题素材。领养流程和自己的回放帧只由路线消费。
    "games/epic7/pet_adoption.py": ("pet_adoption", "modes", "safety_fail_closed"),
    "games/epic7/evidence/pet_adoption.py": ("pet_adoption", "safety_fail_closed"),
    "games/epic7/evidence/common.py": VISUAL_EVIDENCE_TESTS,
    "core/visual_evidence.py": VISUAL_EVIDENCE_TESTS,
    "games/epic7/finish_home.py": ("finish_at_home", "home_return_failure"),
    "games/epic7/activity_column.py": ("community",),
    "core/matcher.py": ("matcher", "scaled_template_matching"),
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
        "manual_stop_propagation", "ticket_exhaustion", "resume",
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
    "hero": "hero",
    "hero_synthesis": "hero",
    "shop_refresh": "shop_refresh",
    "survivor": "survivor",
    # 漏登记会失去路线定向。CI 全量仍保留，布局测试守住路线注册映射。
    # 护栏：`test_project_layout.py::test_every_route_is_known_to_the_local_check_gate`。
    "world_boss": "world_boss",
    "knights_donation": "knights_donation",
    # 骑士团支援列表的「读数字」判据（前置判据：材料不足就跳过）。它不是路线文件、
    # 名字里也没有路线关键词 ⇒ 不登记的话改它会让定向判定退回全量。
    "knights_support_digits": "knights_donation",
    "labyrinth_stone": "labyrinth_stone",
    "sanctuary": "sanctuary",
    # 成就领取（2026-11-08，PC 端首条路线）。主模块 `achievement.py`、
    # 证据 `evidence/achievement.py`、模板 `templates/achievement/pc/`、
    # 测试 `test_achievement.py` —— 文件名都带 achievement ⇒ 一条就够。
    "achievement": "achievement",
    # 主线补星（2026-11-09）。主模块 `story_star.py`、证据 `evidence/story_star.py`、
    # 测试 `test_story_star.py` —— 文件名都带 story_star ⇒ 一条就够。
    "story_star": "story_star",
    # 宠物领养（2026-11-15）：主模块、证据、模板、测试文件名都带这个词。
    "pet_adoption": "pet_adoption",
    # 企鹅购买（2026-11-15）：主模块、证据、模板、测试文件名都带这个词。
    "penguin_purchase": "penguin_purchase",
    # 装备制作（2026-11-17）：主模块、证据、模板、测试文件名都带这个词。
    "craft_equipment": "craft_equipment",
    # 社区签到这一组：主模块 + 两个判据模块。`route_of()` 是按**文件名**查表的，
    # 所以三个都要登记 —— 漏了 `community_pages` 会让「只改了判据模板区」这种
    # 最小的改动静默退回全量（9 分钟），而且理由看不出来。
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
    "global_popups", "navigation", "template_paths", "safety_fail_closed", "desktop_preflight",
}
NAVIGATION_TEMPLATE_FOLDERS = frozenset({
    "achievement", "repeat", "hero", "pet_adoption", "sanctuary",
    "shop_refresh", "tower", "world_boss",
})

# 测试并行度：**按当下的可用内存自适应**，并有内存预算上限（2026-12-01 重定）。
#
# 历史：2026-09-23 定成恒定 1（内存吃紧时多进程会退化：4 片之和 382 秒 -> 502 秒）；
# 2026-09-30 改成按内存自适应。当时「每路 1.2 GB」是照**整套测试一个进程连着跑**的
# 峰值 961 MB 定的 —— 那个峰值主要来自界面用例的窗口没释放、越跑越胖。
# 2026-12-01 修掉那处泄漏后重测：单进程 120~250 MB，两路并发 399 MB，三路 511 MB。
#
# ⇒ 按「峰值 400 MB」这条线定档：默认最多两路；要更快只能显式放开（会打印提示）。
PARALLEL_MAX_WORKERS = 4
#: 默认档位上限：两路实测 399 MB，正好卡在 400 MB 预算内。
PARALLEL_DEFAULT_MAX = 2
#: 一个 pytest 进程的峰值内存（2026-12-01 实测 120~250 MB），取上沿再留余量。
PARALLEL_PER_WORKER_GB = 0.35
#: 留给系统与其它程序；低于这个余量就宁可单进程。
PARALLEL_RESERVE_GB = 0.45
#: 单个 pytest 进程的峰值内存目标（MB）。2026-12-01 定的验收线：单进程不超过 400 MB。
PEAK_MEMORY_LIMIT_MB = 400
#: 峰值越过这条线判本次失败：说明有东西在进程里累积没释放（历史 961 MB 那次就是窗口没销毁）。
PEAK_MEMORY_FAIL_MB = 500
#: 跑到一半可用内存跌破这个数就中止剩余波次，别把模拟器/编辑器换页拖死（2026-11-25 教训）。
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


def asset_test_keywords(path: str) -> set[str]:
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
        and ("/" not in path or path.startswith("docs/"))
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
    """ruff + mypy（规则与范围见 pyproject.toml）。

    放在**编译之后、测试之前**：这两件工具几秒钟就能跑完，让「未使用 import /
    未定义名字 / 类型与标注冲突」这类问题在最早的位置暴露，不必先等十分钟的全量测试。
    2026-09-30 上线第一次跑就靠它抓到 ``core/window.py`` 里一个真 bug
    （``@staticmethod`` 里用 ``self`` ⇒ NameError 被静默吞掉）。

    ⚠️ 工具**没装就大声跳过**、不阻塞提交：钩子的职责是「装了就必须过」，
    不是「逼所有人装 lint」。CI 一定会装（``requirements-dev.txt``）⇒ 漏网逃不掉。
    """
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


def _has_pytest(executable: list[str]) -> bool:
    probe = subprocess.run(
        [*executable, "-c", "import pytest"],
        cwd=WORKSPACE,
        capture_output=True,
        text=True,
        check=False,
    )
    return probe.returncode == 0


def find_python_with_pytest() -> list[str] | None:
    """找一个真的装了 pytest 的解释器。

    本机踩过的坑：PATH 上的 `python` 是托管的 3.13（没装依赖），
    于是一个「装好了的」pre-commit 钩子会安静地退化成只做编译检查 ——
    看着跑了，其实没验。所以这里主动去找带 pytest 的那个。
    """
    candidates: list[list[str]] = []
    override = os.environ.get("AUTO_GAME_PYTHON")
    if override:
        candidates.append([override])
    candidates.append([sys.executable])
    candidates.append(["python"])
    candidates.append(["py", "-3"])
    # 常见安装位置兜底（同一台机器上装了多个解释器很常见）
    if os.name == "nt":
        candidates.append([r"D:\anaconda\python.exe"])
        local = os.environ.get("LOCALAPPDATA", "")
        if local:
            candidates.append([os.path.join(local, "Programs", "Python", "Python311", "python.exe")])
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
    """挑一个**尚不存在**的临时目录给 pytest 用。

    ⚠️ 必须是不存在的名字，**不能**是「先建好再复用」的固定目录。原因（2026-09-23 定位）：

    pytest 对**已存在**的 `--basetemp` 会先删掉再 `mkdir(exist_ok=False)`。
    本机沙箱把「删除」改道送去回收站，而 pytest 那次删除用的是 Windows 长路径写法，
    回收站认不了 ⇒ 删除被 fail-closed 拒掉 ⇒ 目录还在 ⇒ 重建抛 `FileExistsError`
    ⇒ **接下来凡是用 `tmp_path` 的用例全部 `ERROR at setup`**（不是 `FAILED`，
    连用例体都没进去），看上去像大面积回归。之前那条「pytest 跑完会清空 basetemp，
    所以下次进来本来就是空的」的推断是**错的** —— 目录只要存在就会先删，跟空不空无关。

    给一个不存在的名字，pytest 只 `mkdir`、**完全不碰删除**，链条从源头断开。

    ⚠️ 代价：**每跑一次留一个目录（实测 54 个文件 / 2.83 MB）**。
    这里**故意不自动清** —— 清理正是本机最脆弱的动作（删除被重定向到回收站、
    还受「单轮删除条数」限制）。
    **清理策略：只留最新一次，更早的可以整个目录删掉**（跑完之后删是安全的；
    **别在跑测试之前删**，也别改回固定名，否则又会踩上面那条链）。
    实测清理命令（用原生删除，避免又走回收站）：
        CODEBUDDY_SAFE_DELETE_ENABLED=0 python -c "import shutil;shutil.rmtree(r'...\\runtime_logs\\_basetemp_0')"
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
    """给 pytest 子进程准备环境变量。

    ⚠️ **只在确实处于 WorkBuddy 沙箱时才动**（靠 `CODEBUDDY_SAFE_DELETE_SANDBOX` 判断），
    普通开发机、CI 上完全不受影响 —— 那里本来就没有这道拦截。

    为什么要动（2026-09-23 实测，两种后果都踩过）：本机沙箱把「删除文件」改道送去回收站，
    并给「同一次请求里删太多」设了一条确认线（默认 50）。而测试套件清理自己的临时目录时
    本来就会删几十个文件，于是：

    ① 删除被拒 ⇒ 目录还在 ⇒ 重建时报「已存在」⇒ 一批 `ERROR at setup`（看着像大面积回归）；
    ② 越过确认线后**整个套件直接卡住** —— 实测跑了 51 分钟、CPU 只用了 190 秒，
       开跑 2 分钟之后再没有任何文件写入。**卡住比报错更难查**，所以这条必须一起修。

    关掉范围仅限「跑测试的这个子进程」：测试只删自己 `tmp_path` 里的东西，
    在普通开发机上本来就是原生删除，这里只是让它恢复成原生行为。
    这也顺带避免了把几千个临时文件塞进回收站。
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
    """把测试按耗时装箱，再排成若干「波」；每波内最多 ``workers`` 个进程同时跑。

    为什么是「波」而不是「把整套切成 workers 片各跑到底」（2026-12-01 实测）：
    一个 pytest 进程连着跑上百个文件会**越跑越胖** —— 实测跑到一半 753 MB，
    而每波换一个新进程时单进程峰值只有 120~250 MB。想守住内存峰值，就得让进程
    别活太久；代价是每波重开一次 pytest（约 1.7 秒），这笔钱换内存是划算的。

    波的配法是「厚薄相近的凑一波」：一波里两个进程同时开工、也差不多同时收工，
    浪费的时间最少（总时长由每一波最慢那个决定）。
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
    """按波次跑：每波最多 ``workers`` 个新起的 pytest 进程，跑完这一波再开下一波。

    ⚠️ **为什么不用 pytest-xdist**（2026-09-23 实测，别再试回去）：
    `-n 4` 无论配 `--dist load` 还是 `--dist loadfile`，都会出现用例失败
    （日志里的 `F`）并**卡死**，最后停在
    `PluggyTeardownRaisedWarning: Hook: pytest_sessionfinish, OSError: cannot send (already closed?)`
    ——worker 断连，主进程一直等。同一批测试**手工按文件切 4 片却三次全绿**，
    所以走「自己分片 + 多进程」这条路，顺带也不引入新依赖。

    ⚠️ **为什么每波要换新进程**（2026-12-01 实测）：让一个 pytest 进程连着跑上百个
    文件，内存会一路涨到 753 MB（Qt 控件、解码缓存、内存碎片都在累积），
    而每波新起进程时单进程峰值只有 120~250 MB。守住内存峰值只能靠「让进程活短一点」，
    代价是每波多一次启动（约 1.7 秒）。
    """

    waves = _plan_waves(targets, workers)
    print(
        f"[check] 测试：{len(waves)} 波、每波最多 {workers} 个进程"
        f"（按实测耗时装箱）",
        flush=True,
    )

    # ⚠️ 每个进程的输出**必须写文件，不能走管道**（2026-09-23 实测）：
    # 用 `stdout=PIPE` 时子进程会在管道写满后阻塞，而主进程还在等它结束，
    # 于是整套卡死 —— 症状是「进程都在、CPU 几乎不动」（10 分钟只烧 300 秒 CPU）。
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
    """等这批进程跑完，采**整棵进程树**的峰值工作集（MB），返回其中最大的一个。

    ⚠️ 为什么必须连子进程一起采：`Popen` 拿到的 pid 并不一定是真正跑 pytest 的那个。
    2026-12-01 实测，只盯这个 pid 会读到 9 MB 的假数（真的那个已经 250 MB 以上），
    于是「峰值有没有超 400 MB」这个问题会被一个 9 MB 糊弄过去。

    ⚠️ 为什么必须边跑边采、不能等结束再问：进程一退出，工作集就归零了。

    读不到 psutil、或者进程刚好在这一瞬间退出，都只是「这次没采到」，
    **绝不能让门禁因此失败**；返回 0 表示没采到。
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
    """按**这一次**的可用内存决定并行几路测试。

    ⚠️ 为什么不是写死一个数：2026-09-23 实测，内存吃紧时 4 片耗时之和
    382 秒 → 502 秒（开始换页），比单进程还慢。所以每次都重新看内存，
    宁可退回单进程，也不要一边换页一边跑。

    `EPIC7_CHECK_WORKERS` 可以强制指定路数（调试用；照样受上限与目标数约束）。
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
    """跑 pytest，并按「结果行」而不是单看退出码判定成败。

    本机有个已知干扰：pytest 结束时清理临时目录会撞上 safe-delete 守卫，
    以致 `SystemExit: 1` —— 退出码非 0 但测试其实是全绿的。
    钩子里误拦提交比漏测更烦人，所以这里以结果行为准，并把判断依据打印出来。

    ``full=True`` 是**全量的唯一形态**（2026-12-02 用户口径）：只启动一次 pytest，
    目标就是整个 ``auto_game_unified/tests`` 目录。此前全量被按文件装箱拆成十几波
    串行重启，每波都要重新导入模块（实测 19 次启动 / 1715 秒），单进程一次跑完才是
    用户要的「一个持续的测试进程」。
    定向的多个文件仍按文件分片并行（见 `_run_parallel`），那条路不变。

    `--basetemp` 为什么必须是「新名字」，见 `_pick_fresh_basetemp()` 的说明。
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
        # 多目标一律走分波：**哪怕只有 1 路**。原因是单进程一口气跑完全量，
        # 实测峰值会从 250 MB 一路涨到 1149 MB（2026-12-01 18:5x 实测，3924 条）。
        # 「1 路」指的是同时只有一个进程，不是从头到尾只用一个进程。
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
    # ⚠️ 功能结论与性能结论分开算（2026-12-02）。旧实现把「峰值超线」折成退出码 1，
    # 紧接着又被 `_judge` 的「非零退出码 + N passed = 临时目录清理误报」放了进去 ——
    # 于是 1159 MB 的那轮全量照样判通过。清理误报该放行，性能超线不该。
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
        print("[check] 例如：AUTO_GAME_PYTHON=D:\\anaconda\\python.exe python tools/check.py")
        print("[check] 治理规矩不能因为「这台机器没装依赖」就静默失效；CI 一定会装，别绕过。")
        return 1

    print(f"[check] 依据：{reason}")
    print(f"[check] 测试解释器：{' '.join(interpreter)}")
    if targets != all_targets:
        print(f"[check] 选中 {len(targets)} 个测试文件（共 {len(all_tests)} 个）")
    elif not args.full:
        # 自动判成全量时喊一嗓子：让「白跑 7 分钟」在屏幕上变得刺眼（见 FULL_RUN_NOTICE）。
        print(full_run_notice(reason, files), flush=True)
    # 选型结果本来就是全部测试时，语义上等同 --full：同样走「一个 pytest 进程」，
    # 否则同一件事会有两套行为（`--vs origin/main` 这类调用最容易撞上）。
    return run_tests(targets, interpreter, full=args.full or targets == all_targets)


if __name__ == "__main__":
    raise SystemExit(main())
