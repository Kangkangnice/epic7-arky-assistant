"""路线动作的共享字段契约。

各路线继承共享字段，只声明自身附加信息。
构造时仅 name 与 point 可按位置传入，其余必须使用关键字，
由 tests/test_route_actions.py 的 AST 检查防止字段错配。

继承不等于完成验收声明：需要按路线契约填写目标页或同页证据，
并遵守公共流程的显式验收声明。
"""

from __future__ import annotations

from dataclasses import dataclass, field

from auto_game_unified.core.runtime import Runtime


@dataclass(frozen=True)
class RouteAction:
    """一条路线上「点一次」的全部事实（= ``runner_base`` 认的那份转场契约）。"""

    name: str
    point: tuple[int, int]
    # 来源页。换页动作靠它与下一帧的 ``machine._confirmed_page`` 对账。
    source_page: str = ""
    # 允许到达的目标页（换页动作用；与 ``in_page_evidence`` 至少填一个）。
    target_pages: tuple[str, ...] = ()
    # 不换页动作的出口验收依据（同页动作用）。
    in_page_evidence: str = ""
    # 日志里的「判断依据」。给人看，不参与机器判定。
    reason: str = ""
    # 推进动作：只要确认当前页面即可结束本次转场，包含来源页。
    # 例如双击支线节点可能只移动角色，也可能进入难度列表。
    # confirmed_page 为空仍须等待或超时留证；下一步由状态机重新决定。
    advance_any: bool = False
    # 仅实际开战点击才声明此字段，并在发出前授权全局守卫处理开战确认。
    # 不从目标页含战斗中推断授权，避免队伍等中间页误确认残留弹窗。
    starts_battle: bool = False
    # Only migrated landscape actions opt in. One route may also handle legacy popups.
    content_pixels: bool = field(default=False, kw_only=True)


def same_point_space(first: RouteAction, second: RouteAction) -> bool:
    return getattr(first, "content_pixels", False) is getattr(second, "content_pixels", False)


def click_action(runtime: Runtime, action: RouteAction, *, point: tuple[int, int] | None = None) -> None:
    """Keep the action's coordinate space when retrying at a freshly observed point."""
    target = action.point if point is None else point
    content_pixels = getattr(action, "content_pixels", False)
    if content_pixels is False:
        runtime.click(target, action.name)
    else:
        runtime.click(target, action.name, content_pixels=content_pixels)
