"""模板路径解析：PC 与模拟器的**唯一**差异点必须只有图片。

背景（2026-09-28 这次重构）：以前平台差异散在业务代码里 —— 7 个证据模块各有一张
``PC_THRESHOLD_OVERRIDES``，竞技场 / 导航 / 英雄合成还有就地写死的
``0.85 if backend == "pc" else 0.90``。结果是「改 PC」= 到处找这些分叉，
改一处漏一处不会报错。现在全部收敛到 ``template_paths.TemplateDir``：
平台只决定**去哪个目录取图**，别的什么都不决定。

这组用例守三件事：
1. 正常入口使用共享图，历史覆盖图仍可用于离线回放；
2. ``.name`` / ``.parent`` 必须还原到共享目录 —— 业务代码靠 ``.name`` 认路线，
   靠 ``.parent`` 跨路线取图，退化成纯 ``Path`` 或变成 ``"pc"`` 都会出真错；
3. 业务代码里不许再长出门槛分叉（``PC_THRESHOLD_OVERRIDES`` / ``thresholds_for``）。
"""

from pathlib import Path

from auto_game_unified.games.epic7.template_paths import (
    PC_SUBDIR,
    TemplateDir,
    resolve_template,
    resolve_template_dir,
    forbidden_production_resources,
    validate_production_resources,
)


GAMES = Path(__file__).resolve().parents[1] / "games"
REAL_ROOT = GAMES / "epic7" / "templates"


def _story_layout(root: Path) -> Path:
    """``<root>/story/{skip.png, pc/skip.png, select_team.png}`` 的最小布局。"""
    story = root / "story"
    (story / PC_SUBDIR).mkdir(parents=True)
    (story / "skip.png").write_bytes(b"shared")
    (story / PC_SUBDIR / "skip.png").write_bytes(b"pc")
    (story / "select_team.png").write_bytes(b"shared")
    return story


def test_emulator_never_reads_the_pc_subdir(tmp_path):
    story = _story_layout(tmp_path)
    directory = resolve_template_dir(story)

    assert (directory / "skip.png").read_bytes() == b"shared"
    assert (directory / "select_team.png").read_bytes() == b"shared"
    assert directory.backend == "emulator"


def test_pc_shared_run_keeps_backend_but_uses_shared_templates(tmp_path):
    story = _story_layout(tmp_path)

    root = resolve_template_dir(tmp_path, "pc")
    assert root.backend == "pc"
    assert (root / "story" / "skip.png") == story / "skip.png"
    assert ((root / "story").parent / "story/skip.png") == story / "skip.png"
    assert resolve_template(root / "story", "skip.png", "pc") == story / "skip.png"


def test_pc_shared_run_rejects_an_explicit_override(tmp_path):
    import pytest

    from auto_game_unified.games.epic7.hero_vision_pc import load_pc_red_dot_template

    _story_layout(tmp_path)
    root = resolve_template_dir(tmp_path, "pc")
    with pytest.raises(FileNotFoundError, match="PC"):
        root / "story/pc/skip.png"
    # 红点图随 PC 覆盖图整体删除：取不到时返回 None、退回共享判据，不再抛错。
    assert load_pc_red_dot_template(root) is None


def test_legacy_pc_replay_prefers_the_override_and_falls_back_per_file(tmp_path):
    story = _story_layout(tmp_path)
    directory = TemplateDir(story, "pc")

    # 有 PC 图 ⇒ 用 PC 图。
    assert (directory / "skip.png") == story / PC_SUBDIR / "skip.png"
    assert (directory / "skip.png").read_bytes() == b"pc"
    # 没 PC 图 ⇒ 自动回落共享图（不是「找不到就报错」）。
    assert (directory / "select_team.png") == story / "select_team.png"
    assert (directory / "select_team.png").read_bytes() == b"shared"


def test_name_and_parent_stay_on_the_shared_directory(tmp_path):
    """``.name`` / ``.parent`` 必须还原到共享目录，不许变成 ``"pc"``。

    ⚠️ 这两条都是**真踩过的坑**：
    - ``pre_battle.py`` 靠 ``template_dir.name in {"story", "repeat", ...}``
      认路线，``.name`` 一旦变成 ``"pc"``，战前页会认错路线；
    - 远征 / 世界首领战会 ``template_dir.parent`` 之后跨到 ``story`` 取图，
      ``.parent`` 退回纯 ``Path`` 就把覆盖能力断在这一跳上。
    """
    (tmp_path / "arena").mkdir()
    story = _story_layout(tmp_path)
    directory = resolve_template_dir(story, "pc")
    overridden = directory / "skip.png"

    assert directory.name == "story"
    assert str(directory) == str(story)
    assert overridden.parent == story
    # … 但目录对象自己仍然代表共享目录。
    assert str(directory.parent) == str(tmp_path)

    sibling = directory.parent / "arena"
    assert isinstance(sibling, TemplateDir)
    assert sibling.backend == "pc"
    assert sibling.name == "arena"


def test_subdirectories_preserve_the_shared_policy(tmp_path):
    (tmp_path / "hero" / PC_SUBDIR).mkdir(parents=True)
    (tmp_path / "hero" / "filter_button.png").write_bytes(b"shared")
    (tmp_path / "hero" / PC_SUBDIR / "filter_button.png").write_bytes(b"pc")

    hero = resolve_template_dir(tmp_path, "pc") / "hero"

    assert isinstance(hero, TemplateDir)
    assert hero.name == "hero"
    assert (hero / "filter_button.png").read_bytes() == b"shared"

    # 子目录里没放的图照样回落。
    (tmp_path / "hero" / "rating_sss.png").write_bytes(b"shared")
    assert (hero / "rating_sss.png").read_bytes() == b"shared"


def test_resolve_template_agrees_with_the_directory_rule(tmp_path):
    story = _story_layout(tmp_path)

    assert resolve_template(story, "skip.png", "pc") == story / "skip.png"
    assert resolve_template(story, "select_team.png", "pc") == (
        story / "select_team.png"
    )
    assert resolve_template(story, "skip.png", "emulator") == story / "skip.png"




def test_no_platform_threshold_table_is_left_in_the_business_code():
    """平台门槛表不许复活。

    以前 7 个证据模块各有一张 ``PC_THRESHOLD_OVERRIDES`` 加一个 ``thresholds_for()``，
    另有就地写死的 ``if backend == "pc"``。它们让「改 PC」变成满仓库找分叉，
    而且实测（``runtime_logs/pc_template_scores.md``）那些放宽几乎救不回任何锚点 ——
    只是把「认不出」推迟成「认错」。这里扫源码把它们钉死在门外。

    ⚠️ 只扫**真代码**：``evidence/arena.py`` 等处的 docstring 里会点名
    ``PC_THRESHOLD_OVERRIDES`` 解释「为什么删掉它」，那是说明不是复活。
    所以先把注释和字符串 token 剔掉再扫（同 ``route_metadata`` 用 AST 而不是
    文本匹配的道理一样：文本匹配会把文档里的话当成真代码）。
    """
    banned = (
        "PC_THRESHOLD_OVERRIDES",
        "PC_DEFAULT_THRESHOLD",
        "thresholds_for",
        'backend == "pc"',
        "supported_backends",
        "validate_backend",
    )
    offenders = []
    for path in sorted(GAMES.rglob("*.py")):
        if path.name == "template_paths.py":
            # 唯一「认识 pc 这个概念」的模块，它的文档里会点名这些历史名字。
            continue
        code = _code_only(path.read_text(encoding="utf-8"))
        for token in banned:
            if token in code:
                offenders.append(f"{path.relative_to(GAMES.parent)}: {token}")

    assert [] == offenders


def _code_only(source: str) -> str:
    """去掉注释与所有字符串字面量，只留真正的代码文本。"""
    import io
    import tokenize

    kept: list[str] = []
    for token in tokenize.generate_tokens(io.StringIO(source).readline):
        if token.type in (tokenize.COMMENT, tokenize.STRING):
            continue
        kept.append(token.string)
    return "\n".join(kept)


def test_real_template_root_has_no_pc_override_files():
    """仓库里不许再出现 PC 专属运行模板（2026-12-01 收口）。

    ``templates/**/pc/**`` 已整体删除，0009 的「运行时零 PC 专属模板」从
    「不读」变成「没有」。这条用例是那句结论的白纸黑字：多一张就红，
    逼着补图的人先回来改决定，而不是悄悄塞一张进去。
    """
    actual = {
        str(path.relative_to(REAL_ROOT)).replace("\\", "/")
        for path in REAL_ROOT.rglob("*")
        if PC_SUBDIR in (part.casefold() for part in path.relative_to(REAL_ROOT).parts)
    }
    assert actual == set()

    shared = resolve_template_dir(REAL_ROOT)
    pc = resolve_template_dir(REAL_ROOT, "pc")

    # 两个后端解析到同一张共享图；PC 的 shared_only 还会拒绝显式覆盖路径。
    assert shared / "story" / "skip.png" == pc / "story" / "skip.png"
    assert pc / "story" / "stamina_popup.png" == (
        REAL_ROOT / "story" / "stamina_popup.png"
    )


def test_production_resource_gate_rejects_nested_case_insensitive_directories(tmp_path):
    import pytest

    (tmp_path / "hero" / "PC" / "nested").mkdir(parents=True)
    (tmp_path / "hero" / "PC" / "nested" / "example.png").write_bytes(b"legacy")
    (tmp_path / "story" / "fixtures").mkdir(parents=True)
    assert forbidden_production_resources(tmp_path) == [
        "hero/PC", "hero/PC/nested", "hero/PC/nested/example.png", "story/fixtures"
    ]
    with pytest.raises(RuntimeError, match="PC"):
        validate_production_resources(tmp_path)


def test_production_resource_gate_keeps_shared_assets_and_external_fixtures(tmp_path):
    root = tmp_path / "templates"
    (root / "hero").mkdir(parents=True)
    (root / "hero" / "rating_sss.png").write_bytes(b"shared")
    (tmp_path / "tests" / "fixtures" / "epic7_hero_pc").mkdir(parents=True)
    assert forbidden_production_resources(root) == []
    validate_production_resources(root)
