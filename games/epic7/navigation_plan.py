"""声明式导航计划与接力数据契约。

本模块仅定义数据结构，不导入游戏路线、modes 或 navigation，避免循环依赖。
每条需导航的路线通过 ModeSpec.navigation_plan 提供计划。
NavigationStep 声明来源、目标、锚点与日志动作；already_at 命中目标时跳过该步及此前步骤，
skip_if_observed 命中当前页面时跳过本步，否则由执行器完成转场并传递新画面。
接力目标顺序由浅至深，允许接力的页面以显式白名单为准。
"""

from __future__ import annotations

from dataclasses import dataclass

# 快捷菜单的**页面身份名**（右上蓝四格打开的那层浮层）。
#
# 放这里是因为它是**跨 ``modes`` 与 ``navigation`` 的共享名字**，而本模块是唯一
# 两边都能 import 的纯数据模块（``navigation`` import ``modes``，``modes`` 不能反向
# import ``navigation``）。字面量必须与 ``navigation.PAGE_LABELS`` 里的键一致
# —— ``tests/test_navigation.py`` 有护栏钉住。
QUICK_MENU_PAGE = "quick_menu"


@dataclass(frozen=True)
class NavigationStep:
    """导航链上的一步：一次「点某个锚点，从 source 页去 targets 页」。"""

    source: str
    # 这一步可能到达的页面名。**单目标也要写成元组**（执行器按长度决定
    # 传给 ``_transition`` 的是 str 还是 tuple —— 那里有 ``target == "hero_list"``
    # 这类身份比较，形状不能变）。
    targets: tuple[str, ...]
    # 导航锚点名：必须在 ``Epic7Navigator._REGIONS`` 与 ``NavigationTemplates`` 上都有。
    anchor: str
    # 日志里的中文动作名（``模式=导航 页面=… 目标=… 动作=…``）。
    label: str
    # 落到这一步时，若当前画面已被 ``observe()`` 认成这些页名，就跳过这一步。
    skip_if_observed: tuple[str, ...] = ()
    # ⚠️ 可选：**已标定的入口中心**（原图 1920×1080）。给了它，这一步就不再用模板定位
    # —— 适用于「按钮上带会动的元素、模板裁不干净」的目标（社区路线的
    # 「前往活动页」按钮：上面有一颗来回滑动的光球，跨天从满分掉到 0.73，
    # 模板定位必然抛「缺少导航锚点」，连点都没点就整条路线进不去）。
    # 固定落点不替代来源页和目标页验收；未确认目标页时按转场预算处理。
    fixed_point: tuple[int, int] | None = None
    # ⚠️ 可选：**重试前先滚一屏**的动作名（``Epic7Navigator`` 上必须有一个同名的
    # ``_scroll_<名字>`` 方法）。给「目标会被挤到视野外」的步骤用。
    #
    # 活动入口可能因列表滚动处于可视区域之外；由具名滚动方法执行，滚动后重新定位。
    scroll_before_retry: str | None = None


@dataclass(frozen=True)
class NavigationPlan:
    """一条路线的整条导航链 + 接力日志文案。"""

    mode: str
    steps: tuple[NavigationStep, ...]
    # 允许 ``navigate(already_at=...)`` 的页面白名单。**保持显式、不从 steps 派生**：
    # 「链条上有这个页面」不等于「允许从它接力」（迷宫的落点全在业务链上，
    # 它的白名单就该是空的）。``__post_init__`` 只保证它是链条页面的**子集**。
    resume_entries: frozenset[str] = frozenset()
    # 「导航完成」日志的 ``前提=`` 半句；空串表示不打（走通用的一行）。
    ready_note: str = ""
    # 接力日志的模式字段默认「导航」，可由路线指定显示名称。
    resume_log_mode: str = "导航"
    resume_action: str = ""
    # 停在链条中间（不是末端）时的 ``动作=``；留空表示与 resume_action 相同。
    resume_action_middle: str = ""
    resume_state_done: str = ""
    resume_state_middle: str = "从当前这一级继续"

    def __post_init__(self) -> None:
        if not self.mode:
            raise ValueError("NavigationPlan.mode 不能为空")
        if not self.steps:
            raise ValueError(
                f"路线 {self.mode} 的 NavigationPlan 一步都没有；"
                "不需要导航的路线（needs_navigation=False）不该挂计划"
            )
        chain_pages = {page for step in self.steps for page in step.targets}
        for step in self.steps:
            if not step.targets:
                raise ValueError(f"路线 {self.mode} 的第 [{step.source}] 步没有目标页")
            if not step.anchor or not step.label:
                raise ValueError(
                    f"路线 {self.mode} 的第 [{step.source}] 步缺少 anchor 或 label"
                )
        unknown = sorted(self.resume_entries - chain_pages)
        if unknown:
            # 接力白名单必须是导航目标页面的子集。
            raise ValueError(
                f"路线 {self.mode} 的接力白名单里有链条之外的页面 {unknown}；"
                f"导航链只到得了 {sorted(chain_pages)}"
            )
        if self.resume_entries and not self.resume_action:
            raise ValueError(
                f"路线 {self.mode} 声明了接力白名单，却没有接力日志文案 resume_action"
            )
        if self.resume_entries and not self.resume_state_done:
            raise ValueError(
                f"路线 {self.mode} 声明了接力白名单，却没有接力落点文案 resume_state_done"
            )

    def transition_target(self, step: NavigationStep) -> str | tuple[str, ...]:
        """按原 ``_transition`` 的调用形状还原目标：单目标给 str，多目标给 tuple。

        ⚠️ 不能图省事一律给 tuple：``_transition`` 里有 ``target == "hero_list"``
        这类**身份比较**（英雄列表容器那两段分支），形状一变就整段失效。
        """
        return step.targets[0] if len(step.targets) == 1 else step.targets

    def resume_log(self, *, page: str, terminal: bool) -> str:
        """接力命中时的日志行（``page`` 由调用方用 ``navigation.page_label`` 译好）。"""
        action = self.resume_action
        if not terminal and self.resume_action_middle:
            action = self.resume_action_middle
        state = self.resume_state_done if terminal else self.resume_state_middle
        return (
            f"模式={self.resume_log_mode} 开局=接力 页面={page} "
            f"动作={action} 状态={state}"
        )

    def ready_log(self, mode_label: str) -> str:
        """导航收尾的日志行（``mode_label`` 取 ``modes.MODE_LABELS``）。"""
        base = f"模式={mode_label} 状态=导航完成"
        return f"{base} 前提={self.ready_note}" if self.ready_note else base
