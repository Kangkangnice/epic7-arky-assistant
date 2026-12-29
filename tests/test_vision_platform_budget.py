"""平台开关的预算闸门：只许减少，不许悄悄新增。

「新路线默认走共享视觉」不能只写在文档里 —— 只要有人图省事在路线里加一句
``if is_pc(...)``，共享规则就又多了一条平台分叉，而这种事在评审里极难发现：
它往往只占一行，还要配合某个后端的特定帧才看得出后果。

这里把**当前已知的平台开关**冻结成一份名单：新文件出现开关就红，删干净了就
必须回来把这一行去掉。与 ``CONTRACT_BACKLOG`` / ``PAUSED_ROUTES`` 是同一个套
路 —— 让「又加了一条平台分支」变成一次显式的、要写理由的改动。

判据取自源码文本而不是运行期，所以它不需要任何夹具，也拦得住还没写测试的新路线。
"""
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]

# 平台开关的三种写法：按目录判后端、按识别画像启用渲染补偿、读模板包里的平台位。
# 第三、四种：属性读与 ``getattr`` 兜底，漏掉任何一种都等于留了后门；
# 同时阻止重新引入已退役的路线端别参数 pc_rules。
_TOKENS = ("is_pc(", "render_compensation", "shared_only", "templates.pc", 'self.templates, "pc"', "pc_rules")

# 共享素材画像与公共补偿选择器是定义处，不计入路线文件预算。
_DEFINITION = "games/epic7/template_paths.py"
_POLICY_DEFINITION = "core/matcher.py"

# 只减不增。每一条都对应一条还没收掉的平台分支，理由见各自的源码注释。
PLATFORM_BRANCH_FILES = frozenset(
    {
        "games/epic7/arena.py",
        "games/epic7/evidence/hero_synthesis.py",
        "games/epic7/evidence/shop_refresh.py",
        "games/epic7/global_popups.py",
        "games/epic7/labyrinth_stone.py",
        "games/epic7/navigation.py",
        "games/epic7/tower.py",
    }
)


def _files_with_platform_switches() -> set[str]:
    found = set()
    for base in ("games", "core"):
        for path in (ROOT / base).rglob("*.py"):
            relative = path.relative_to(ROOT).as_posix()
            if relative in (_DEFINITION, _POLICY_DEFINITION) or "__pycache__" in relative:
                continue
            source = path.read_text(encoding="utf-8")
            if any(token in source for token in _TOKENS):
                found.add(relative)
    return found


def test_no_route_adds_a_platform_switch_it_did_not_have():
    found = _files_with_platform_switches()
    added = sorted(found - PLATFORM_BRANCH_FILES)
    assert added == [], (
        "新增了平台开关："
        f"{added}。共享视觉路径要求路线声明含义、公共层选择表示 —— "
        "不要让路线自己判断后端。若确有真实布局差异，先在交接单里写明证据，"
        "再把文件登记进 PLATFORM_BRANCH_FILES。"
    )


def test_the_budget_shrinks_when_a_switch_is_removed():
    """删干净了要回来改名单，否则这份名单会慢慢变成「历史合集」。"""
    leftover = sorted(PLATFORM_BRANCH_FILES - _files_with_platform_switches())
    assert leftover == [], f"这些文件已经没有平台开关，请从 PLATFORM_BRANCH_FILES 移除：{leftover}"


def test_the_switch_definition_still_lives_in_one_place():
    source = (ROOT / _DEFINITION).read_text(encoding="utf-8")
    assert "def is_pc(" in source
    assert "render_compensation" in source
    assert "def render_compensation_enabled(" in (ROOT / _POLICY_DEFINITION).read_text(encoding="utf-8")


def test_retired_platform_metadata_cannot_return():
    """所有素材已共享，不允许旧名字再次混淆素材目录与识别画像。"""
    retired = []
    roots = [ROOT / "main.py"]
    for base in ("games", "core", "desktop", "desktop_qt", "packaging"):
        roots.extend((ROOT / base).rglob("*.py"))
    for path in roots:
        source = path.read_text(encoding="utf-8")
        if any(token in source for token in (
            "shared_only", "pc_rules", "assume_non_max_rating", "PC_ONLY_ROUTES",
        )):
            retired.append(path.relative_to(ROOT).as_posix())
    assert retired == []

# 比文件级名单更细：唯一允许的端别读取位置。新增分歧先审查它究竟是图像映射、产品范围
# 还是业务授权；已知文件内藏一条新业务分支同样会报错。
PROFILE_READ_SITES = {
    "arena.py": {
        "build_templates", "find_rank_promotion_confirm",
        "ArenaStateMachine._locate_window", "ArenaStateMachine._has_overlay",
        "ArenaStateMachine._raw_ticket_cancel", "ArenaStateMachine._quick_count_title_visible",
        "ArenaStateMachine.free_refresh_confirm", "ArenaStateMachine._rank_promotion_match",
        "ArenaStateMachine.observe_battle", "ArenaRunner._quick_count_cancel",
    },  # 购买、回执与接力采用原模拟器规则；只保留真实渲染映射等已有画像差异，详细证据见竞技场手册。
    "evidence/hero_synthesis.py": {"build_hero_evidence"},  # 有实证的 SSS ROI。
    "evidence/knights_donation.py": {"build_knights_donation_evidence"},  # 外服标题近失的独立按钮见证。
    "evidence/shop_refresh.py": {"ShopRefreshObserver.__init__", "ShopRefreshObserver._observe_shared_shop"},
    "global_popups.py": {
        "load_arena_rank_reward_templates", "load_date_change_recognition",
        "load_login_reward_recognition", "find_arena_rank_reward_close",
        "find_date_change_close", "find_login_reward_close",
        "Epic7GlobalPopupGuard.inspect_original", "Epic7GlobalPopupGuard._find_popup",
    },  # 通知文字与候选筛选，无独立业务授权。
    "labyrinth_stone.py": {"build_labyrinth_stone_templates", "LabyrinthStoneStateMachine._locate"},
    "navigation.py": {
        "build_navigation_templates", "Epic7Navigator._observe_page", "Epic7Navigator._dismiss_global_popup",
    },  # 传递相同视觉候选给公共通知识别。
    "shared_text.py": {"confirm_scoped_modal_title"},
    "tower.py": {"build_tower_templates", "TowerStateMachine._locate_window"},
}


def test_platform_profile_reads_stay_inside_reviewed_sites():
    import ast

    class Reads(ast.NodeVisitor):
        def __init__(self):
            self.stack = []
            self.sites = set()

        def visit_ClassDef(self, node):
            self.stack.append(node.name)
            self.generic_visit(node)
            self.stack.pop()

        def visit_FunctionDef(self, node):
            self.stack.append(node.name)
            self.generic_visit(node)
            self.stack.pop()

        visit_AsyncFunctionDef = visit_FunctionDef

        def visit_Attribute(self, node):
            if node.attr in ("render_compensation", "backend") and isinstance(node.ctx, ast.Load):
                self.sites.add(".".join(self.stack))
            self.generic_visit(node)

        def visit_Call(self, node):
            name = getattr(node.func, "id", getattr(node.func, "attr", ""))
            if name in ("overseas_text_enabled", "is_pc", "active_backend", "text_fallback_scales", "render_compensation_enabled") or (
                name == "getattr" and len(node.args) >= 2 and isinstance(node.args[1], ast.Constant)
                and node.args[1].value in ("backend", "render_compensation")
            ):
                self.sites.add(".".join(self.stack))
            self.generic_visit(node)

        def visit_Compare(self, node):
            if any(isinstance(value, ast.Constant) and value.value in ("pc", "emulator")
                   for value in (node.left, *node.comparators)):
                self.sites.add(".".join(self.stack))
            self.generic_visit(node)

    base = ROOT / "games" / "epic7"
    found = {}
    for path in base.rglob("*.py"):
        if path.name == "template_paths.py":
            continue
        visitor = Reads()
        visitor.visit(ast.parse(path.read_text(encoding="utf-8-sig")))
        if visitor.sites:
            found[path.relative_to(base).as_posix()] = visitor.sites
    assert found == PROFILE_READ_SITES, "端别读取位置发生变化：核实映射职责及业务授权后才允许调整名单"
