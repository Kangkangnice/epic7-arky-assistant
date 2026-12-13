"""公共流程动作验收声明及结构检查。

不经路线状态机发出的输入也须明确验收机制或豁免理由。
ACTION_BEARING_MODULES 与 PUBLIC_FLOW_VERIFICATION 必须一致；
assert_public_flow_verification_declared 检查每项声明二选一，
assert_module_inventory_matches 用 AST 核对真实动作模块。
路线及 Runner 基类由路线级契约负责。这里只检查声明与清单，
识别准确性和实际验收由各模块回归测试负责。
"""

from __future__ import annotations

import ast
from dataclasses import dataclass
from pathlib import Path
from typing import Optional

__all__ = [
    "ACTION_BEARING_MODULES",
    "PUBLIC_FLOW_VERIFICATION",
    "PublicFlowVerification",
    "assert_public_flow_verification_declared",
    "assert_module_inventory_matches",
    "route_module_names",
]


@dataclass(frozen=True)
class PublicFlowVerification:
    """一条公共流程的表态。

    ``mechanism`` 与 ``exempt_reason`` **二选一**（都写或都不写都报错）：

    - ``mechanism``：**用什么机制验收动作**。必须写清是哪个判据
      （如 ``StableObservation`` / ``left_page`` / 自带稳定判定）。
    - ``exempt_reason``：**为什么不需要验收**。不许写「暂时没有」这种空话 ——
      豁免的代价是这里失去保护，所以理由要能站住。

    ``actions``：动作入口的定位说明，仅供维护者阅读，不参与结构校验。
    """

    module: str
    mechanism: Optional[str] = None
    exempt_reason: Optional[str] = None
    actions: str = ""


# ---- 实际带动作的公共流程模块（写死，供反向护栏对照） -------------------------
#
# 判定标准：**模块自己直接调用 ``runtime.click/back/swipe``**。
# 只是「被别的模块调用」不算（如 ``finish_home`` 只加载期自查、不发动作）。
#
# ⚠️ 新写一个带动作的公共流程模块，必须同时加到这里和 ``PUBLIC_FLOW_VERIFICATION``；
# 只加一处会被 ``assert_module_inventory_matches`` 拦下。
ACTION_BEARING_MODULES = frozenset(
    {
        "navigation.py",
        "home_return.py",
        "global_popups.py",
        "general_shop_swipe.py",
        "unknown_screen.py",
    }
)
# unknown_screen 只有 LobbySpectatorWake 在明确上下文和有界判据下授权输入。


# ---- 表态清单 ----------------------------------------------------------------
#
# 形状刻意与 ``modes.RESUME_EXEMPT`` / ``modes.TRANSITION_EXEMPT`` 一致
# （一份表 + 一句理由 + 加载期自查），因为它们回答的是同一类问题：
# **这块代码对「动作要不要长眼睛」表过态没有。**
PUBLIC_FLOW_VERIFICATION = {
    "general_shop_swipe.py": PublicFlowVerification(
        module="general_shop_swipe.py",
        mechanism=(
            "PC 后台一般商店横滑须同时命中三个页面锚点。投递一次拖动后，"
            "在同页的两张新帧上确认三个商品纹理块同向一致位移，超时或页面身份变化就停止。"
        ),
        actions="swipe：一般商店商品展示区的后台横滑",
    ),
    "navigation.py": PublicFlowVerification(
        module="navigation.py",
        mechanism=(
            "导航转场由 _transition 按 left_page 与 _CLICK_VERIFY_SECONDS 验收；"
            "_dismiss_roadblock 负责弹窗与剧情回退；return_home 委托 "
            "home_return.return_home_v2 的 _ActionVerifier。"
        ),
        actions=(
            "_transition；_dismiss_roadblock（_dismiss_global_popup / _recover_story）"
        ),
    ),
    "home_return.py": PublicFlowVerification(
        module="home_return.py",
        mechanism=(
            "return_home_v2 通过 observe 回调确认页面身份变化；"
            "点击经 _ActionVerifier 验收，无效达到上限的动作停用，换路或报错。"
            "没有有效来源身份时记录降级，并通过 _StableTwo 比对画面。"
        ),
        actions="return_home_v2: verifier.act / verifier.press_esc",
    ),
    "global_popups.py": PublicFlowVerification(
        module="global_popups.py",
        mechanism=(
            "按弹窗身份重新抓帧验收；常规输入要求两帧稳定命中，"
            "常规点击预算4次、未知弹窗2次、已承诺开战确认1次。"
            "周奖领取提交后只等回执；装备背包满按阻断通知处理。"
            "具体超时与授权见 GlobalPopupGuard 的实现。"
        ),
        actions="GlobalPopupGuard.__call__：弹窗处理及回执等待",
    ),
    "unknown_screen.py": PublicFlowVerification(
        module="unknown_screen.py",
        mechanism=(
            "LobbySpectatorWake.handle 仅在等大厅、有效画布、非干跑、恢复未锁定、"
            "有效帧且相邻帧有变化且非战斗时点击安全区(1000,600)。"
            "最多2次，调用方重新识别大厅验收；普通未知画面不输入。"
        ),
        actions="LobbySpectatorWake.handle",
    ),
}


def assert_public_flow_verification_declared() -> None:
    """验证动作模块与声明表一致，每条声明必须在机制与豁免中二选一。

    只检查结构，实际判据由模块回归测试验证。
    """
    for name in sorted(ACTION_BEARING_MODULES):
        declared = PUBLIC_FLOW_VERIFICATION.get(name)
        if declared is None:
            raise RuntimeError(
                f"公共流程模块 {name} 带有模拟器动作，却没有对「动作验收」表态。"
                "请在 PUBLIC_FLOW_VERIFICATION 里写清「用什么机制验收」"
                "或「为什么不需要验收」；规矩见 docs/TRANSITION_CONTRACTS.md"
                "「公共流程也要长眼睛」。"
            )
    for name, declared in PUBLIC_FLOW_VERIFICATION.items():
        if name not in ACTION_BEARING_MODULES:
            raise RuntimeError(
                f"PUBLIC_FLOW_VERIFICATION 里有 {name}，但它不在 "
                "ACTION_BEARING_MODULES 清单里；两处必须一致。"
            )
        has_mechanism = bool(declared.mechanism)
        has_exempt = bool(declared.exempt_reason)
        if has_mechanism == has_exempt:
            raise RuntimeError(
                f"公共流程 {name} 的验收表态必须**二选一**："
                "写 `mechanism`（用什么机制验收）或 `exempt_reason`（为什么不需要），"
                "不能都写、也不能都不写。"
            )


def route_module_names() -> frozenset[str]:
    """从 MODE_SPECS 派生路线 Runner 模块名，排除路线级契约所管理的模块。

    惰性导入避免在公共声明加载时拉入所有路线。
    """
    from auto_game_unified.games.epic7.modes import MODE_SPECS

    names = set()
    for spec in MODE_SPECS.values():
        module = getattr(spec.runner_type, "__module__", "")
        if module:
            names.add(f"{module.rsplit('.', 1)[-1]}.py")
    return frozenset(names)


def assert_module_inventory_matches(package_dir: Path) -> None:
    """反向护栏：源码里实际带动作的公共流程模块，必须都在 ``ACTION_BEARING_MODULES`` 里。

    ⚠️ 这条防的是**最阴的一种漏**：新写了个公共流程模块、忘了登记。
    那种漏**不会让任何测试变红**，只会让上面那条自查悄悄少管一块代码 ——
    看起来护栏还在，其实已经漏了。所以这里拿真实源码扫一遍，两边对不上就报错。

    扫描口径：``games/epic7/`` 下，**不含** ``_`` 开头的文件、不含 ``modes.py``
    （那是路线准入的表，不是公共流程）、不含各路线模块、也不含**两族的 Runner 基类**
    （``runner_base.py`` / ``transactional_runner_base.py``）—— 那些由 ``runner_base``
    与 ``modes`` 的契约管，不在本模块的职责内。

    ⚠️ **用 AST 解析，不用字符串匹配** —— 这个决定是实测逼出来的：
    本模块自己的 docstring 里就写着 ``runtime.click(``，
    字符串匹配会把它当成"带动作的模块"（一写出来就误报）。
    AST 只认**真正的调用节点**，注释与文档字符串天然被排除。
    """

    routes = route_module_names()
    # Runner 基类由路线级转场、结论及收尾契约管理，不计入公共流程。
    skip = {
        "modes.py",
        "runner_base.py",
        "transactional_runner_base.py",
        "__init__.py",
        Path(__file__).name,
    }
    action_calls = {"click", "back", "swipe"}

    found: set[str] = set()
    for path in sorted(package_dir.glob("*.py")):
        name = path.name
        if name.startswith("_") or name in skip or name in routes:
            continue
        if _calls_runtime_action(path, action_calls):
            found.add(name)

    missing = found - set(ACTION_BEARING_MODULES)
    extra = set(ACTION_BEARING_MODULES) - found
    if missing:
        raise RuntimeError(
            f"这些模块带了模拟器动作，但没登记进 ACTION_BEARING_MODULES："
            f"{sorted(missing)}。登记后还要在 PUBLIC_FLOW_VERIFICATION 里表态"
            "（写清用什么机制验收，或为什么不需要）。"
        )
    if extra:
        raise RuntimeError(
            f"ACTION_BEARING_MODULES 里这些模块扫不到动作：{sorted(extra)}。"
            "要么动作被移走了（那就从清单和表态表里划掉），要么扫描口径要跟着更新。"
        )


def _calls_runtime_action(path: Path, action_calls: set[str]) -> bool:
    """这个文件里有没有真正的 ``X.click(...)`` / ``X.back(...)`` / ``X.swipe(...)`` 调用。

    ⚠️ **用 AST 而不是字符串匹配**：字符串匹配会把 docstring / 注释里提到的
    ``runtime.click(`` 也算上（本模块自己就中过这个招）。AST 只认调用节点。

    只要求「属性名是这三个之一」而不要求接收者一定叫 ``runtime``：
    实际代码里有 ``self.runtime.click`` / ``runtime.click`` 两种写法，
    钉死接收者名字会漏掉真调用 —— 而这里的目标恰恰是**宁滥勿缺**（漏了护栏就失效）。
    """

    try:
        tree = ast.parse(path.read_text(encoding="utf-8"))
    except SyntaxError:  # 语法错的文件交给编译检查去报，这里不重复报
        return False

    for node in ast.walk(tree):
        if not isinstance(node, ast.Call):
            continue
        func = node.func
        if isinstance(func, ast.Attribute) and func.attr in action_calls:
            return True
    return False
