"""User-facing route metadata for the desktop application."""

from dataclasses import dataclass
from typing import Mapping

from auto_game_unified.games.epic7.modes import MODE_SPECS, PC_ONLY_ROUTES


PRODUCT_NAME = "亚卡助手"
PRODUCT_VERSION = "0.1.4"

# ── 「每日任务」面板里的四个分组（2026-10-18「按需」单独成组；2026-11-30「活动」改名「单独」）──
#
# 分组的依据是**「这条路线该按什么节奏跑」**：
#
# - `GROUP_DAILY`（每日）：**几乎每天都要跑**的常驻日常。天天在，且跑不跑不该犹豫。
# - `GROUP_ONDEMAND`（按需）：**内容常驻、但跑不跑看当下需不需要**。主线 / 英雄合成 /
#   支线故事 / 月光剧场都属于这档 —— 它们不是限时内容，只是不用天天跑。
# - `GROUP_SEASON`（赛季）：**按赛季轮换**的路线。赛季一换，内容与阶段就变了。
# - `GROUP_SOLO`（单独）：**起点必须由人先摆好、只能单跑**的路线。活动剧情与活动小游戏
#   如此；重复刷图自 2026-11-30 起也如此（它不再自己导航进关卡）。
#   组内路线由 `RouteInfo.standalone_only`（= `needs_navigation=False`）派生，
#   界面据此与其它路线**双向互斥**。
#
# ⚠️ 四个名字是**界面分组**，与「路线本身是什么」无关：
#   - 它们**不进** `ModeSpec`（模式名 / 次数 / 状态机才是路线的属性）；
#   - 「每日」这个分组名与模块 `daily_tasks` 不是一回事 —— 后者是「把几条串起来
#     一次跑完」的**编排**，它读的清单仍然按勾选先后走，与分组无关。
#   - ⚠️ 分组的**顺序**就是面板上从上到下的顺序，由 `GROUPS` 定死，
#     不从 `ROUTES` 的书写顺序派生（免得插一条新路线就把面板顺序搅乱）。
GROUP_DAILY = "每日"
GROUP_ONDEMAND = "按需"
GROUP_SEASON = "赛季"
GROUP_SOLO = "单独"

# 面板上从上到下的分组次序。**顺序即展示优先级**。
#
# 「每日」放第一（天天要用的最顺手），「按需」紧随其后（同属常驻内容、
# 只是节奏不同），然后才是按赛季 / 按活动轮换的两组。
#
# ⚠️ 「单独」放最后且**单独一组**是刻意的：组内路线的 `needs_navigation=False`
# （起点得由人先把游戏摆好），所以界面上它们不能与其它路线一起勾 —— 见
# `RouteInfo.standalone_only`。单独列一组，用户一眼就能看出
# 「这条不能和别的混着选」。
GROUPS: tuple[str, ...] = (GROUP_DAILY, GROUP_ONDEMAND, GROUP_SEASON, GROUP_SOLO)

# 分组说明与路线说明采用同一套说明 / 指南体：
# 第 1 段列本组包含的项目（名称必须与界面一致），第 2 段说明执行节奏与规则，
# 第 3 段说明勾选分组标题的效果。不使用第二人称与口语。
GROUP_DESCRIPTIONS: Mapping[str, str] = {
    GROUP_DAILY: (
        "适合每日执行的常驻任务，帮助完成日常玩法、领取奖励及获取资源。\n"
        "· 支持整组勾选，也可按需选择单个任务"
    ),
    GROUP_ONDEMAND: (
        "根据游戏进度、资源需求及养成计划选择执行的任务。\n"
        "· 部分任务涉及大量资源消耗或不可逆操作，运行前需确认相关设置"
    ),
    GROUP_SEASON: (
        "随赛季或周期刷新的游戏玩法，可根据当前完成进度及资源需求选择执行。"
    ),
    GROUP_SOLO: (
        "需人工将游戏停留在指定页面后单独执行的任务，具体内容随游戏内容更新。\n"
        "· 需提前进入对应页面\n"
        "· 每次仅可运行一项任务，不可与其他任务组合执行"
    ),
}


def group_description(group: str, backend: str | None = None) -> str:
    """这一组的说明。分组名从 `GROUPS` 取，别在界面层写中文字面量。

    ``backend`` 参数保留是为了兼容调用方；分组说明本身不再列路线名单，
    某条路线在哪个后端隐藏由任务卡片与标题下方的状态提示负责。
    """
    try:
        return GROUP_DESCRIPTIONS[group]
    except KeyError as error:
        raise ValueError(f"未知分组：{group}") from error

# 界面可选后端；具体路线是否可启动由下方名单及暂停状态决定。
BACKENDS: tuple[str, str] = ("emulator", "pc")

# 后端文案的唯一来源，供界面和测试直接使用，无需加载 Qt。
STARTUP_ORDER_HINT = "启动模拟器并进入游戏大厅，确认分辨率为 1920 × 1080（横屏）后检测环境。"
STARTUP_HINTS: dict[str, str] = {
    "emulator": STARTUP_ORDER_HINT,
    "pc": "PC 客户端仅支持窗口模式。关闭游戏内全屏，进入大厅后检测环境。",
}
BACKEND_LABELS: dict[str, str] = {
    "emulator": "安卓模拟器",
    "pc": "PC 客户端",
}

# PC 可启动路线，不等同于完整实机验收或稳定支持。
# 支持范围与验收缺口以 docs/STATUS.md 和 docs/TODO.md 为准。
PC_READY_ROUTES: frozenset[str] = frozenset(
    {
        "arena",
        "story",
        "sanctuary",
        "knights_donation",
        "shop_refresh",
        "labyrinth_stone",
        "tower",
        "moonlight_theater",
        "world_boss",
        "expedition",
        "repeat",
        "pet_adoption",
        "penguin_purchase",
        "craft_equipment",
        "side_story",
        "activity_story",
        "achievement",
        "hero_synthesis",
    }
)

# 两端均暂停的路线：界面仍列出，执行计划跳过；支持原因见现行状态页。
PAUSED_ROUTES: frozenset[str] = frozenset({"story_star"})


def visible_backends(environ: Mapping[str, str] | None = None) -> tuple[str, ...]:
    """界面上出现的窗口后端。"""
    return BACKENDS


# 后端不可用说明由可启动名单计算，避免说明与执行准入漂移。
BACKEND_UNAVAILABLE_NOTES: dict[str, str] = {
    "pc": "当前客户端暂不支持该任务，运行计划将跳过此项。",
    "emulator": "该路线当前仅在 PC 客户端提供，运行计划将跳过此项。",
}

# 按路线补充说明（放行名单之外的具体原因）。没有登记的走 ``BACKEND_UNAVAILABLE_NOTES``。
#
# ⚠️ 只写**用户能看懂的业务后果**，不写判据、模板、阈值这些实现词；也不写路线名
# （``test_unavailable_note_never_names_a_route`` 会拦）。名单本身仍然只有
# ``PC_READY_ROUTES`` 一处 —— 这里只解释「为什么被跳过」，不参与放行判定。
_ROUTE_UNAVAILABLE_REASONS: dict[tuple[str, str], str] = {}


def unavailable_note(mode: str, backend: str) -> str:
    """这条路线在当前后端会不会被跳过：能跑返回空串。

    判据与 ``desktop/controller.py::resolve_plan`` **同一份名单**
    （``PC_READY_ROUTES`` / ``PC_ONLY_ROUTES``），不在这里另立标准 ——
    否则会出现「界面说不跳过、跑起来却被跳过」。
    """
    if backend == "pc":
        if not route_by_name(mode).visible_on(backend):
            return "仅国服模拟器提供此路线。"
        if mode in PC_READY_ROUTES:
            return ""
        return _ROUTE_UNAVAILABLE_REASONS.get(
            (mode, "pc"), BACKEND_UNAVAILABLE_NOTES["pc"]
        )
    if backend == "emulator":
        return (
            BACKEND_UNAVAILABLE_NOTES["emulator"] if mode in PC_ONLY_ROUTES else ""
        )
    raise ValueError(f"未知窗口后端：{backend}")


@dataclass(frozen=True)
class RouteInfo:
    """桌面助手视角下的一条路线。

    ⚠️ 只有 ``description`` / ``group`` 是**桌面助手特有的**（界面文案，
    别的入口用不上）。中文名与次数都**从 ``modes.MODE_SPECS`` 读**，不在这里
    再写一份 —— 以前它们是字段，与 CLI / 菜单三处手工对齐，实测漂移过
    （``shop_refresh`` 这里叫「刷书签」、每日任务里叫「商店刷新」）。

    ⚠️ **路线之间不再分「正式 / 实验」**（2026-10-20 用户拍板：十五条路线他都
    实机验证过了，界面上那个 ``[正式]`` / ``[实验]`` 角标与启动前的「实验功能提醒」
    一起删掉）。以前这里有个 ``status`` 字段加 ``experimental`` 属性，删掉时**没有**
    留下一个恒为 ``"正式功能"`` 的哑字段 —— 留着它，下一个人就会以为这里还有一道分级。
    以后真要重新引入分级，请先想清楚「谁来看、看到之后做什么」，别只加一个字符串。
    """

    mode: str
    description: str
    # 「每日任务」面板里的分组（见 `docs/maintenance/daily_tasks_grouping.md`）。
    # ⚠️ 这个字段是**界面分组**，不是路线本身的属性 —— 所以留在 catalog，
    # 不进 `ModeSpec`（模式名 / 次数 / 状态机那些才是路线的属性）。
    group: str = GROUP_DAILY
    expired: bool = False
    cn_emulator_only: bool = False
    automatic_cycles: bool = False

    @property
    def label(self) -> str:
        return MODE_SPECS[self.mode].label

    @property
    def display_label(self) -> str:
        label = self.label
        if self.expired:
            return f"{label}（已结束）"
        if self.paused:
            return f"{label}（暂缓）"
        if self.cn_emulator_only:
            return f"{label}（国服）"
        return label

    def visible_on(self, backend: str) -> bool:
        return backend != "pc" or not self.cn_emulator_only

    @property
    def paused(self) -> bool:
        """暂缓任务：卡片与实现保留，本轮不参与执行。"""
        return self.mode in PAUSED_ROUTES

    @property
    def disabled_hint(self) -> str:
        """卡片置灰时给用户的具体原因；可勾选时为空。"""
        if self.expired:
            return "活动已结束，暂不可使用"
        if self.paused:
            return "任务暂缓，暂不可使用"
        return ""

    @property
    def selectable(self) -> bool:
        """界面上还能不能勾选；已结束活动与暂缓任务保留说明与实现，但不参与执行。"""
        return not self.expired and not self.paused

    @property
    def default_cycles(self) -> int:
        return MODE_SPECS[self.mode].default_cycles

    @property
    def cycles_editable(self) -> bool:
        return MODE_SPECS[self.mode].cycles_editable

    @property
    def min_cycles(self) -> int:
        """次数框允许的最小值（正常是 1；「刷书签」是 0 —— 只扫一遍、不付费刷新）。"""
        return MODE_SPECS[self.mode].min_cycles

    def count_text(self, cycles: int) -> str:
        if self.automatic_cycles:
            return "自动跑完"
        if self.mode == "shop_refresh":
            return "只扫不刷新" if cycles == 0 else f"刷新 {cycles} 次"
        if not self.cycles_editable:
            return f"固定 {cycles} 次"
        return f"{cycles} 次"

    @property
    def standalone_only(self) -> bool:
        """只能单独跑：起点是用户人工摆好的页面，跑起来也不做任何「回家」动作。

        派生自 ``needs_navigation=False`` —— 目前只有「活动」是这样。界面据此
        把这条路线的勾选与其它路线**互斥**：它的前置条件是「人先把游戏停在选卡页」，
        串在别的路线后面时那个前置条件早就被上一段破坏掉了。
        """
        return not MODE_SPECS[self.mode].needs_navigation


# 每条 ``description`` 的写法（2026-11-13 定为说明 / 指南体，2026-11-22 改为分点式）：
#
#   ┌ 第 1 行：一句话讲清本路线做了什么（不写怎么认出来的）
#   ├ 中间行（按需）：以「· 」开头的分点 —— 可调整项、固定项、消耗与前提
#   ├ 单独一行（按需）：「注意事项」
#   └ 末段行（按需）：以「· 」开头的分点 —— 风险、不执行的操作、启动前提
#
# 分点式取自参考项目 **绝区零一条龙**的实际界面文案：
#   - `battle_assistant_interface.py` 的使用说明：引导句 + 逐条编号 + 收尾句；
#   - `predefined_team_interface.py`：`▎小节标题` + 每句一行；
#   - `pre_flight_check_dialog.py`：标题 + 引导句 + 每条一个独立控件。
# 共同点：**陈述行为与条件，不与使用者对话；标签是名词，说明是短句。**
#
# ⚠️ 六条硬规矩：
#   1. **不用口语**：禁止第二人称（你 / 您）、祈使口语（请、别、点一下、就行）、
#      语气词、比喻与括号里的俏皮话；统一用「支持 / 不支持」「需 / 无需」
#      「固定 / 可调整」「执行 / 不执行」「即结束 / 即停止」。
#   2. **不写识别方式与实现细节**：不写「识别」「判定」「模板」「坐标」「滚轮」
#      「点右上角那颗按钮」「后端」「素材」。写业务结果与业务前提。
#   3. **平台限制不逐条写在这里**：放行范围由 ``PC_READY_ROUTES`` 决定、启动时
#      由 ``STARTUP_HINTS`` 统一说明。逐条写「只支持模拟器」正是这里历史上一再
#      过期的原因（PC 放行后没人回来改文案）。
#   4. **只写代码中可验证的事实**：次数、默认值、固定项以 ``MODE_SPECS`` 为准；
#      分组内容以 ``grouped_routes()`` 为准；不放宽、不推测、不写「以后会支持」。
#   5. **不许写 Markdown 星号**。这段文字直接进界面 Label，`**重点**` 会原样显示。
#   6. **分点是「· 」+ 真换行**（``\n``）：Label 按自己的宽度自动折行，这里只负责分行。
ROUTES = (
    RouteInfo(
        "hero_synthesis",
        "自动整理三星英雄，完成刻印合成，并传送符合条件的多余同名英雄副本。\n"
        "· 跳过已达 SSS 的英雄\n"
        "· 不处理四星及五星英雄\n"
        "· 自动处理整份英雄名单，不支持指定个别英雄\n"
        "注意事项\n"
        "· 英雄数量较多时，运行耗时较长\n"
        "· 英雄合成及传送不可撤销",
        group=GROUP_ONDEMAND,
    ),
    RouteInfo(
        "story",
        "自动推进主线剧情，完成关卡挑战、剧情跳过及战斗结算。\n"
        "· 根据游戏当前关卡进度继续执行\n"
        "· 自动连续推进，直到体力不足\n"
        "· 体力不足时默认使用生命之叶，可在设置中关闭或限制数量",
        group=GROUP_ONDEMAND,
        # 次数固定，界面显示「自动执行」而不是填写框（用户 2026-11-29 要求）。
        # 真实终点是体力见底，见 `docs/maintenance/story.md`。
        automatic_cycles=True,
    ),
    RouteInfo(
        "arena",
        # 2026-10-20 用户指出「不只是新手竞技场」——旧文案写着「新手竞技场循环」，
        # 那只是**入口锚点**文件名叫 novice_arena 留下的印象。实际入口锚点有两张
        # 候选（新手期「新手竞技场」/ 脱离新手期「竞技场」），段位提升、段位升级
        # 奖励弹窗都能处理。但代码里**没有按竞技场种类分支**，所以这里不写
        # 「支持所有竞技场」那种话 —— 见 `docs/maintenance/arena.md`。
        # 2026-11-21 用户要求把「玩家 / NPC」做成设置项：`opponent_source` 在路线
        # 设置里（界面名称「对战类型」），默认玩家对战，等于改动前的口径。
        "自动完成竞技场挑战、对手刷新及周结算奖励领取。\n"
        "· 支持玩家对战和 NPC 对战\n"
        "· 玩家对战支持英雄避战名单、优先名单及积分偏好\n"
        "· 支持设置对手刷新方式、旗帜补充方式及周结算奖励\n"
        "注意事项\n"
        "· 默认仅免费刷新、使用友情点购买旗帜\n"
        "· 金币刷新按设置的次数上限执行；天空石购旗暂不支持\n"
        "· 刷新对手会中断连胜",
    ),
    RouteInfo(
        "expedition",
        "自动使用通缉传单挑战远征，并在未击败首领时发起公开招募。\n"
        "· 优先挑战第三阶段；未解锁时按 3→2→1 选择明确已解锁的阶段\n"
        "· 当前画面已选中某阶段且确认可用时直接确认，不再重复点选\n"
        "· 按通缉传单列表顺序依次挑战\n"
        "· 次数为计划处理的通缉传单数量",
        group=GROUP_SEASON,
    ),
    RouteInfo(
        "tower",
        "自动逐层挑战欧多马顿塔，推进月塔进度。\n"
        "· 装置三选一时固定选择中间选项\n"
        "· 体力不足时默认使用生命之叶，可在设置中关闭或限制数量",
        group=GROUP_SEASON,
    ),
    RouteInfo(
        "repeat",
        "对已解锁的关卡执行重复挑战，适用于狗粮、催化剂副本、精灵祭坛、讨伐等可原地重开的关卡。\n"
        "· 固定使用当前关卡与当前队伍，不切换副本、难度或队伍\n"
        "· 次数为连续挑战的轮数\n"
        "· 体力不足时默认使用生命之叶，可在设置中关闭或限制数量\n"
        "注意事项\n"
        "· 需提前进入关卡，停留在选择辅助队伍或队伍编成页面\n"
        "· 运行结束后停留在重开页面，不返回大厅\n"
        "· 仅支持单独运行，不可与其他任务组合执行",
        group=GROUP_SOLO,
    ),
    RouteInfo(
        "side_story",
        "自动完成当前开启的常驻支线故事，包括以下内容：\n"
        "· 普通剧情关卡\n"
        "· 摩罗戈拉据点\n"
        "· 哥布林据点\n"
        "· BOSS 各难度关卡\n"
        "注意事项\n"
        "· 仅处理常驻支线故事，不包含限时活动剧情\n"
        "· 体力不足时默认使用生命之叶，可在设置中关闭或限制数量",
        group=GROUP_ONDEMAND,
        automatic_cycles=True,
    ),
    RouteInfo(
        "shop_refresh",
        "自动扫描及刷新秘密商店，购买誓约书签、神秘书签和友情点数。\n"
        "· 友情点数默认购买，可在设置中关闭或限制数量\n"
        "· 次数为付费刷新次数，每次刷新消耗 3 天空石\n"
        "· 填写 0 次时，仅扫描并购买当前商店商品，不进行付费刷新\n"
        "注意事项\n"
        "· 购买商品会消耗金币\n"
        "· 不购买其他商品",
    ),
    RouteInfo(
        "survivor",
        "曾用于夏日活动中的类吸血鬼幸存者小游戏，支持自动选卡、走位及重复挑战。\n"
        "· 当前活动已结束，暂不可使用",
        group=GROUP_SOLO,
        expired=True,
    ),
    RouteInfo(
        "activity_story",
        "自动完成限时活动的支线故事，包括剧情跳过、关卡挑战及后续剧情推进。\n"
        "· 与常驻支线故事相互独立\n"
        "注意事项\n"
        "· 需提前进入「观看故事」页面\n"
        "· 仅支持单独运行，不可与其他任务组合执行",
        group=GROUP_SOLO,
        automatic_cycles=True,
    ),
    RouteInfo(
        "world_boss",
        "自动完成世界首领战及每周贡献度奖励领取。\n"
        "· 沿用游戏当前选中的辅助队伍，并通过游戏内的自动配置功能编队",
    ),
    RouteInfo(
        "knights_donation",
        "自动完成骑士团资源支援及每周任务奖励领取。\n"
        "· 请求下级精灵之花\n"
        "· 向其他团员捐赠材料\n"
        "· 领取每周任务及点数奖励\n"
        "· 持有材料不足时自动跳过",
    ),
    RouteInfo(
        "labyrinth_stone",
        "自动前往「混乱的提雷尔城」第一区域的流浪商人，购买每日资源。\n"
        "· 购买强化石、誓约书签及神秘书签\n"
        "· 默认购买友情点数，可在设置中关闭",
    ),
    RouteInfo(
        "sanctuary",
        "自动领取圣域精灵之森的产出，并在可以照料时完成照料。\n"
        "· 仅处理精灵之森，不涉及其他圣域建筑",
    ),
    RouteInfo(
        "community",
        "自动完成游戏社区的每日任务及资源兑换。\n"
        "· 完成签到、浏览及分享任务，不执行点赞任务\n"
        "· 兑换行动力、装备强化石及饰品强化石\n"
        "· 可在设置中调整兑换项目\n"
        "注意事项\n"
        "· 仅支持国服",
        cn_emulator_only=True,
    ),
    RouteInfo(
        "moonlight_theater",
        "自动完成各个月光剧场的免费观览，并使用已持有的剧场门票继续观看。\n"
        "· 不消耗金币购买门票\n"
        "· 剧情无法跳过，运行耗时较长",
        group=GROUP_ONDEMAND,
        automatic_cycles=True,
    ),
    RouteInfo(
        "achievement",
        # 2026-11-09 已补齐模拟器素材并从 PC_ONLY_ROUTES 移出，且补上大厅 →
        # 快捷菜单 → 成就页的导航链。旧文案「只有 PC 版素材、只在 PC 出现」
        # 与「必须人工停在成就页」均已失效，勿写回。
        "自动领取各分类下已完成的成就奖励，并完成可进行的持续效果升级。",
        group=GROUP_DAILY,
    ),
    RouteInfo(
        "story_star",
        "自动查找并挑战主线中未达到三星的关卡，帮助补齐主线星数。\n"
        "· 覆盖第六时代及 Episode 1～5\n"
        "· 自动跳过已达三星的关卡\n"
        "· 体力不足时默认使用生命之叶，可在设置中关闭或限制数量",
        group=GROUP_ONDEMAND,
    ),
    RouteInfo(
        "pet_adoption",
        "自动完成每日免费宠物领养，并按设置购买宠物用品。\n"
        "· 支持购买一般饲料及两种宠物玩具，默认不购买\n"
        "· 仅进行免费领养，不购买宠物领养券",
        group=GROUP_DAILY,
    ),
    RouteInfo(
        "penguin_purchase",
        "自动在成长祭坛批量购买企鹅。\n"
        "· 每轮购买 50 只，可调整购买轮数\n"
        "· 红叶不足以购买 50 只时停止",
        group=GROUP_ONDEMAND,
    ),
    RouteInfo(
        "craft_equipment",
        "自动在钢铁工坊批量制作装备，并按设置进行装备整理。\n"
        "· 支持选择讨伐类型及装备部位\n"
        "· 支持制作后出售、萃取或保留装备，默认保留\n"
        "· 每轮制作 10 件，可调整制作轮数\n"
        "注意事项\n"
        "· 出售及萃取不可撤销，需提前确认游戏内的「快速选择」规则\n"
        "· 助手不负责判断装备价值\n"
        "· 资源不足或装备背包已满时提前结束",
        group=GROUP_ONDEMAND,
    ),
)


def route_by_name(mode: str) -> RouteInfo:
    try:
        return next(route for route in ROUTES if route.mode == mode)
    except StopIteration as error:
        raise ValueError(f"未知路线：{mode}") from error


def routes_in_group(group: str, backend: str | None = None) -> tuple[RouteInfo, ...]:
    """按分组取路线，顺序沿用 `ROUTES` 的书写顺序（= 界面上的顺序）。

    ⚠️ 分组名从 `GROUPS` 里取，**不许在调用处写中文字面量** —— 界面与
    「全选 / 全选（不含单独任务）/ 取消全选」三个按钮读的是同一份常量。
    """
    if group not in GROUPS:
        raise ValueError(f"未知分组：{group}")
    return tuple(
        route for route in ROUTES
        if route.group == group and (backend is None or route.visible_on(backend))
    )


def grouped_routes() -> tuple[tuple[str, tuple[RouteInfo, ...]], ...]:
    """面板从上到下的分组内容：``((分组名, 该组路线), ...)``。

    ⚠️ **空组不返回**。目前三个分组都非空，但「活动」是随活动开合出现的 ——
    哪天 `survivor` 撤了，界面上不该留一个光秃秃的「活动」标题。
    这个过滤放在这里（而不是界面层写 `if routes:`），是为了让「面板渲染什么」
    只有一处来源；界面层拿到什么就画什么。
    """
    return tuple(
        (group, routes)
        for group in GROUPS
        if (routes := routes_in_group(group))
    )


# ── 「每日任务」：勾选多条、依次跑 ─────────────────────────────────────────
# 界面上的名字。它同时是那块面板的标题与唯一那个启动按钮的文案来源。
#
# ⚠️ 2026-10-18：面板**卡头整条去掉了**（用户划掉那两行文字要求删），所以
# `DAILY_LABEL` 现在只剩一个引用点 —— 「一条都没勾就点开始」时那个提示框的标题。
# 原来那句操作说明 `DAILY_DESCRIPTION` 也随之删除（它没有别的引用者）。
# 说明文字本身没丢：`docs/maintenance/daily_tasks_grouping.md` 与 USER_GUIDE 里都有。
DAILY_LABEL = "每日任务"

# ── 任务中心默认说明（2026-11-28 确认稿新增）──────────────────────────────
#
# 任务中心首次打开时显示这一段，切换任务或分组后仍可返回查看。它是玩家最先
# 读到的总纲：先解锁玩法、战斗前配好阵容、运行期间不要手动操作或最小化窗口。
# 世界首领战等使用游戏自身自动编队功能的特殊任务，是「阵容预设」的例外，
# 不是「窗口要求」的例外。因此那句「除外」紧跟在阵容要求之后，避免被读成
# 运行时也能手动操作。
#
# 强调用 NOTICE_ITEMS 的布尔位交给界面做真正加粗，正文里不放 Markdown 星号。
NOTE_HEADING = "注意事项"
USAGE_TITLE = "任务使用说明"
USAGE_INTRO = "根据需要选择任务，助手将按照勾选顺序自动执行。"
USAGE_ITEMS: tuple[str, ...] = (
    "使用前需在游戏内解锁对应玩法，并满足相关参与条件",
    "战斗任务默认使用游戏内已配置的阵容，需提前完成队伍搭配",
    "世界首领战等使用游戏自身自动编队功能的特殊任务除外",
    "部分任务支持自定义设置，可根据需要调整",
)
#: 全局注意事项：(文字, 是否在界面上加粗)。
NOTICE_ITEMS: tuple[tuple[str, bool], ...] = (
    ("助手不负责阵容搭配，也不保证战斗胜利", False),
    ("运行期间不要手动操作游戏或最小化游戏窗口", True),
)

#: 路线说明里需要真正加粗的短语。只放确认稿标粗的风险句，不用 Markdown。
ROUTE_EMPHASIS: Mapping[str, tuple[str, ...]] = {
    "hero_synthesis": ("英雄合成及传送不可撤销",),
    "craft_equipment": (
        "出售及萃取不可撤销，需提前确认游戏内的「快速选择」规则",
    ),
    "survivor": ("当前活动已结束，暂不可使用",),
}

#: 分组说明里需要真正加粗的短语。
GROUP_EMPHASIS: Mapping[str, tuple[str, ...]] = {
    GROUP_SOLO: ("每次仅可运行一项任务，不可与其他任务组合执行",),
}
