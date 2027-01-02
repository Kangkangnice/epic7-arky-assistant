"""路线动作的共享字段契约。

各路线继承共享字段，只声明自身附加信息。
构造时仅 name 与 point 可按位置传入，其余必须使用关键字，
由 tests/test_route_actions.py 的 AST 检查防止字段错配。

继承不等于完成验收声明：需要按路线契约填写目标页或同页证据，
并遵守公共流程的显式验收声明。
"""

from __future__ import annotations

from dataclasses import dataclass, field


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
    # 记录实际判断依据，也可能参与稳定动作签名（普通基类登记的购买动作）；
    # 文案变动须核对消费者，不以理由文字替代输入许可或业务回执。
    reason: str = ""
    # 推进动作：允许当前确认页不在目标名单，包含来源页，但普通基类仍要求下一决策
    # 不再是同名动作；未确认页不能结束转场。下游独立验收业务状态，例如支线节点移动。
    advance_any: bool = False
    # 仅实际开战点击才声明此字段，并在发出前授权全局守卫处理开战确认。
    # 不从目标页含战斗中推断授权，避免队伍等中间页误确认残留弹窗。
    starts_battle: bool = False
    # Community can switch to its explicitly registered portrait capture.
    frame_size: tuple[int, int] = field(default=(1920, 1080), kw_only=True)


def same_frame_size(first: RouteAction, second: RouteAction) -> bool:
    return first.frame_size == second.frame_size
