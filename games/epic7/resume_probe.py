"""开局接力公共落点与 observe_page 探针。

统一页面名、状态及导航入口字段；复用稳定判页后的接力控制流。
不同路线的专属判据和优先级由各路线维护，不合并为通用的任意首命中规则。
"""

from __future__ import annotations

from typing import Any, Callable, NamedTuple, Optional

import numpy as np


class ResumePoint(NamedTuple):
    """接力落点：认出停在哪儿之后，调用方据此决定「怎么接着往下跑」。

    ⚠️ 这是**路线侧构造用**的形状，与 ``modes.ResumePoint`` 字段同名同义 —— 后者是对外的
    公开形状，``modes._resume_probe`` 负责把前者归一化过去（``state`` 是枚举就取 ``.value``）。
    两者不合并是因为 ``modes`` 会 import 各路线，而各路线不能反过来 import ``modes``（成环）。
    """

    page: str                       # 中文页面名，给日志和诊断看
    state: Any = None               # 要拨过去的状态机状态；None = 不动状态机
    entry: Optional[str] = None     # 非空 = 已经在导航链的某一级上，从这里接着导航


def observe_page_probe(
    machine: Any,
    screen: np.ndarray,
    *,
    resumable: Any,
    label: Callable[[Any], str],
    entry_page: Any = None,
    entry: str = "",
    after_entry: Any = (),
) -> Optional[ResumePoint]:
    """「重判页面 → 命中就接管」这一形态的执行器。

    接力控制流：

    1. ``observe_page`` 认不出、或认出的页**不在** ``resumable`` 里 -> 返回 None（不接力，
       调用方按路线声明处理导航）；
    2. 认出的页在 ``after_entry`` 里 -> 先调 ``machine.mark_entered()``（迷宫那条需要：停在
       已经进过迷宫的页面上，不记这一笔会被当成「还没进场」）；
    3. 认出的页正是 ``entry_page`` -> 落点额外带上 ``entry``（那一页在导航链上，从这里接着
       导航能省掉一次点击）；
    4. 否则 -> 只给页面名的落点。

    ⚠️ ``resumable`` 必须包含 ``entry_page`` —— 否则第 3 步永远走不到（先被第 1 步拦掉）。
    ⚠️ ``state`` 恒为 None：这三条路线都是**每帧重判页面**，拨了下一帧就被覆盖，留着只会
    制造「日志说拨到了 A、实际画面是 B」的假象。
    """
    page = machine.observe_page(screen)
    if page is None or page not in resumable:
        return None
    if after_entry and page in after_entry:
        machine.mark_entered()
    if entry_page is not None and page is entry_page:
        return ResumePoint(page=label(page), entry=entry)
    return ResumePoint(page=label(page))
