"""路线动作契约（``route_action.RouteAction``）的护栏。

守的是 2026-09-30 的收敛：9 个 ``XxxAction`` 原先各自声明字段，名字与顺序都能自由漂。
实测后果不是「看着乱」，而是**契约静默失效**：

- 世界首领战的 ``in_page_evidence`` 曾经**根本不存在**（规则写「A 或 B」，B 不存在）；
- 英雄合成把同页证据叫 ``source_observation``，机器认的是 ``in_page_evidence``；
- 竞技场按**位置**传 5 个参数，第 3 个是自己的 ``source_state`` —— 而契约里第 3 个位置是
  ``source_page``，字段一重排就会把状态枚举静默当成页面名，**不报错**。

最要紧的是最后一条：所以这里有一条 AST 用例，任何 ``*Action`` 调用超过 2 个位置参数就红。
"""

import ast
from dataclasses import fields
from pathlib import Path

from auto_game_unified.games.epic7 import (
    arena,
    expedition,
    hero_synthesis,
    knights_donation,
    labyrinth_stone,
    repeat,
    sanctuary,
    story,
    world_boss,
)
from auto_game_unified.games.epic7.route_action import RouteAction

PACKAGE = Path(__file__).resolve().parents[1]

#: 全部路线动作类型。新增路线时**必须**加进来 —— 漏了的话它就绕过了这里所有检查。
ACTION_TYPES = (
    arena.Action,
    expedition.ExpeditionAction,
    repeat.RepeatAction,
    hero_synthesis.HeroAction,
    knights_donation.KnightsDonationAction,
    labyrinth_stone.LabyrinthStoneAction,
    sanctuary.SanctuaryAction,
    story.StoryAction,
    world_boss.WorldBossAction,
)

#: 带默认值的公共字段 -> 文档里承诺的默认值。
DEFAULTED_FIELDS = {
    "source_page": "",
    "target_pages": (),
    "in_page_evidence": "",
    "reason": "",
    # 推进型动作的开放出口（2026-11-28）：认得出当前是哪一页就算这一步结束。
    # 适用条件与「不许拿它当挡箭牌」的边界见 docs/TRANSITION_CONTRACTS.md。
    "advance_any": False,
    # 这一下就是开战（2026-11-30）：开战确认的授权窗口从点击前开始算。
    # 用户是远征与月塔的「battle-start」。
    "starts_battle": False,
    "frame_size": (1920, 1080),
}


def test_every_route_action_inherits_the_shared_contract():
    for action_type in ACTION_TYPES:
        assert issubclass(action_type, RouteAction), action_type.__name__


def test_every_route_action_carries_the_contract_field_names():
    for action_type in ACTION_TYPES:
        names = {field.name for field in fields(action_type)}
        assert {"name", "point"} <= names, action_type.__name__
        assert set(DEFAULTED_FIELDS) <= names, action_type.__name__


def test_the_documented_defaults_hold():
    for action_type in ACTION_TYPES:
        action = action_type("x", (1, 2))
        for field_name, expected in DEFAULTED_FIELDS.items():
            assert getattr(action, field_name) == expected, (
                action_type.__name__,
                field_name,
            )


def test_every_route_action_accepts_the_contract_by_keyword():
    for action_type in ACTION_TYPES:
        action = action_type(
            "x",
            (1, 2),
            source_page="来源",
            target_pages=("目标",),
            in_page_evidence="页内证据",
            reason="理由",
            frame_size=(1080, 1920),
        )
        assert action.source_page == "来源"
        assert action.target_pages == ("目标",)
        assert action.in_page_evidence == "页内证据"
        assert action.reason == "理由"
        assert action.frame_size == (1080, 1920)
        assert next(f for f in fields(action_type) if f.name == "frame_size").kw_only


def test_no_action_call_passes_more_than_two_positional_arguments():
    """位置参数只允许 ``name`` 与 ``point``。

    多传的位置参数在字段重排后会**静默绑到别的字段上**（2026-09-30 实测：竞技场的
    ``source_state`` 会落到 ``source_page``，一个枚举被当成页面名，全程不报错）。
    """
    offenders: list[str] = []
    for path in sorted(PACKAGE.rglob("*.py")):
        if "__pycache__" in path.parts or "runtime_logs" in path.parts:
            continue
        tree = ast.parse(path.read_text(encoding="utf-8"))
        for node in ast.walk(tree):
            if not isinstance(node, ast.Call):
                continue
            func = node.func
            name = getattr(func, "id", None) or getattr(func, "attr", None) or ""
            if name.endswith("Action") and len(node.args) > 2:
                offenders.append(
                    f"{path.name}:{node.lineno} {name}(...) 位置参数={len(node.args)}"
                )
    assert offenders == [], "\n".join(offenders)


def test_arena_actions_declare_their_coordinate_space():
    tree = ast.parse(Path(arena.__file__).read_text(encoding="utf-8"))
    missing = [
        node.lineno for node in ast.walk(tree)
        if isinstance(node, ast.Call) and isinstance(node.func, ast.Name)
        and node.func.id == "Action" and any(
            kw.arg == "frame_size" and ast.literal_eval(kw.value) != (1920, 1080)
            for kw in node.keywords
        )
    ]
    assert not missing


def test_arena_keeps_the_field_names_the_transactional_runner_reads():
    """``TransactionalRunnerBase`` 按名字读这两个字段，改名就等于静默改契约。"""
    names = {field.name for field in fields(arena.Action)}
    assert {"source_state", "target_states"} <= names


def test_hero_synthesis_no_longer_drifts_from_the_contract_field_names():
    """英雄合成的同页证据**已对齐** —— 不再有 ``source_observation`` 这个自造字段。

    2026-10-04 之前这里断言的是「仍叫 ``source_observation``（登记在册的例外）」，
    用意是「哪天字段名对齐了就跟着改，不能悄悄漂」—— 现在正是那个时刻：对齐后
    `_REQUIRE_TRANSITION_CONTRACT` 才真能管到那 12 个同页动作（原来它们靠
    ``target_pages`` 里塞当前页过检查，契约是「形式合规、实质没用」）。
    """
    names = {field.name for field in fields(hero_synthesis.HeroAction)}
    assert "source_observation" not in names, (
        "英雄合成又冒出 source_observation 了 —— 同页证据要用基类字段 in_page_evidence"
    )
    # 路线专用字段只保留动作变化类型及结构化卡片评级；同页证据仍用公共字段。
    assert names - set(DEFAULTED_FIELDS) - {"name", "point"} == {
        "transition_kind",
        "card_rating",
    }
    assert hero_synthesis.HeroAction("x", (1, 2)).card_rating is hero_synthesis.SafetyClass.UNKNOWN
    assert hero_synthesis.HeroAction(
        "x", (1, 2), card_rating=hero_synthesis.SafetyClass.SSS,
    ).card_rating is hero_synthesis.SafetyClass.SSS
