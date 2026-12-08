"""试算业务状态快照：深拷贝对象的非 stable 属性，恢复时删除新增业务字段。

stable 仅用于明确排除只读基础设施；新增业务字段默认纳入快照。
"""

from __future__ import annotations

import copy
from typing import Any, Mapping


def snapshot(obj: object, *, stable: frozenset[str]) -> dict[str, Any]:
    """深拷贝 ``obj.__dict__``，跳过运行期只读的 ``stable`` 字段。"""
    return {
        name: copy.deepcopy(value)
        for name, value in vars(obj).items()
        if name not in stable
    }


def restore(
    obj: object,
    snapshot: Mapping[str, Any],
    *,
    stable: frozenset[str] = frozenset(),
) -> None:
    """把对象还原到快照时刻：写回旧字段，**并删掉预览期间新长出来的字段**。

    stable 是排除在快照外的只读基础设施，不参与增删；预览新增的业务字段必须移除。
    """
    for name in set(vars(obj)) - set(snapshot) - set(stable):
        delattr(obj, name)
    for name, value in snapshot.items():
        setattr(obj, name, value)
