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

# ``template_paths.py`` 是开关的**定义处**，不参与预算；它会由下面第二条用例守住。
_DEFINITION = "games/epic7/template_paths.py"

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
            if relative == _DEFINITION or "__pycache__" in relative:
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


def test_retired_platform_metadata_cannot_return():
    """所有素材已共享，不允许旧名字再次混淆素材目录与识别画像。"""
    retired = []
    for base in ("games", "core"):
        for path in (ROOT / base).rglob("*.py"):
            if any(token in path.read_text(encoding="utf-8") for token in ("shared_only", "pc_rules", "assume_non_max_rating")):
                retired.append(path.relative_to(ROOT).as_posix())
    assert retired == []
