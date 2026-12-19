from dataclasses import dataclass, replace
from functools import partial
from math import isfinite
from pathlib import Path
from typing import Any, Callable, Mapping, Optional

import numpy as np

from auto_game_unified.games.epic7.arena import (
    ARENA_ENTRY_PAGE,
    ArenaOriginalSettlementMachine,
    ArenaRunner,
    ArenaState,
    ArenaStateMachine,
    build_templates,
    detect_resume_point,
)
from auto_game_unified.games.epic7.story import (
    STORY_ENTRY_PAGE,
    StoryRunner,
    StoryState,
    StoryStateMachine,
    build_story_templates,
    detect_resume_point as detect_story_resume_point,
)
from auto_game_unified.games.epic7.expedition import (
    EXPEDITION_BATTLE_MENU_PAGE,
    EXPEDITION_ENTRY_PAGE,
    EXPEDITION_RESUME_PAGES,
    EXPEDITION_SEASON_PAGE,
    ExpeditionRunner,
    ExpeditionState,
    ExpeditionStateMachine,
    detect_resume_point as detect_expedition_resume_point,
)
from auto_game_unified.games.epic7.repeat import (
    RepeatRunner,
    RepeatState,
    RepeatStateMachine,
    build_repeat_templates,
)
from auto_game_unified.games.epic7.activity_story import (
    ActivityStoryRunner,
    ActivityStoryStateMachine,
    build_activity_story_machine,
)
from auto_game_unified.games.epic7.blacksmith import (
    BlacksmithRunner,
    BlacksmithState,
    BlacksmithStateMachine,
    build_blacksmith_machine,
)
from auto_game_unified.games.epic7.side_story import (
    SideStoryRunner,
    SideStoryStateMachine,
    build_side_story_machine,
    detect_resume_point as detect_side_story_resume_point,
)
# 以「模块对象」形式再导一次：``_preflight_community`` 要在调用时读
# ``LIVE_RUN_READY``（理由见该函数，与刷书签那条同源）。
from auto_game_unified.games.epic7 import community as _community
from auto_game_unified.games.epic7.community import (
    CommunityRunner,
    CommunityState,
    build_community_machine,
)
from auto_game_unified.games.epic7.hero_synthesis import (
    HeroSynthRunner,
    HeroSynthState,
    HeroSynthStateMachine,
    build_hero_templates,
)
# 以「模块对象」形式再导一次：``_preflight_shop_refresh`` 要在调用时读
# ``LIVE_TRANSACTIONS_VERIFIED``（理由见该函数），不能只在 import 期绑一份名字。
from auto_game_unified.games.epic7.evidence import shop_refresh as _shop_refresh_evidence
from auto_game_unified.games.epic7.evidence.shop_refresh import (
    build_shop_refresh_observer,
)
from auto_game_unified.games.epic7.evidence.survivor import build_survivor_observer
from auto_game_unified.games.epic7.shop_refresh import (
    ShopPhase,
    ShopRefreshRunner,
    ShopRefreshStateMachine,
    detect_resume_point as detect_shop_resume_point,
)
from auto_game_unified.games.epic7.survivor import (
    SurvivorRunner,
    SurvivorState,
    SurvivorStateMachine,
)
from auto_game_unified.games.epic7.tower import (
    TOWER_BATTLE_MENU_PAGE,
    TOWER_ENTRY_PAGE,
    TOWER_RESUME_PAGES,
    TOWER_SEASON_PAGE,
    TowerRunner,
    TowerState,
    TowerStateMachine,
    detect_resume_point as detect_tower_resume_point,
)
from auto_game_unified.games.epic7.navigation_plan import (
    QUICK_MENU_PAGE,
    NavigationPlan,
    NavigationStep,
)
from auto_game_unified.games.epic7.runner_base import ModeRunnerBase
from auto_game_unified.games.epic7.template_paths import is_pc
from auto_game_unified.games.epic7.knights_donation import (
    KNIGHTS_GUILD_HOME_PAGE,
    KnightsDonationRunner,
    KnightsDonationState,
    KnightsDonationStateMachine,
    detect_resume_point as detect_knights_donation_resume_point,
)
from auto_game_unified.games.epic7.labyrinth_stone import (
    LabyrinthStoneRunner,
    LabyrinthStoneState,
    LabyrinthStoneStateMachine,
    detect_resume_point as detect_labyrinth_stone_resume_point,
)
from auto_game_unified.games.epic7.sanctuary import (
    SANCTUARY_HOME_PAGE,
    SanctuaryRunner,
    SanctuaryState,
    SanctuaryStateMachine,
    detect_resume_point as detect_sanctuary_resume_point,
)
from auto_game_unified.games.epic7.achievement import (
    ACHIEVEMENT_PAGE,
    AchievementRunner,
    AchievementState,
    AchievementStateMachine,
    build_achievement_templates,
    detect_achievement_resume_point,
)
from auto_game_unified.games.epic7.pet_adoption import (
    PET_HOUSE_PAGE,
    PetAdoptionRunner,
    PetAdoptionState,
    PetAdoptionStateMachine,
    build_pet_adoption_templates,
    detect_resume_point as detect_pet_adoption_resume_point,
)
from auto_game_unified.games.epic7.penguin_purchase import (
    DEFAULT_CYCLES as PENGUIN_DEFAULT_CYCLES,
    ROUTE_LABEL as PENGUIN_LABEL,
    PenguinPage,
    PenguinPurchaseRunner,
    PenguinPurchaseStateMachine,
    build_penguin_purchase_templates,
    detect_resume_point as detect_penguin_purchase_resume_point,
)
from auto_game_unified.games.epic7.craft_equipment import (
    CRAFT_HOME_PAGE,
    DEFAULT_CYCLES as CRAFT_DEFAULT_CYCLES,
    CraftEquipmentRunner,
    CraftEquipmentStateMachine,
    CraftPage,
    CraftPlan,
    build_craft_equipment_templates,
    detect_resume_point as detect_craft_equipment_resume_point,
)
from auto_game_unified.games.epic7.moonlight_theater import (
    MoonlightRunner,
    MoonlightState,
    MoonlightStateMachine,
)
from auto_game_unified.games.epic7.story_star import (
    STORY_STAR_ENTRY_PAGE,
    StoryStarRunner,
    StoryStarState,
    StoryStarStateMachine,
    build_story_star_templates,
    detect_story_star_resume_point,
)
from auto_game_unified.games.epic7.world_boss import (
    WORLD_BOSS_ENTRY_PAGE,
    WorldBossRunner,
    WorldBossState,
    WorldBossStateMachine,
    detect_resume_point as detect_world_boss_resume_point,
)
from auto_game_unified.games.epic7.route_contract import (
    RouteContract,
    validate_contract,
)


MachineFactory = Callable[[Path, str], Any]


@dataclass(frozen=True)
class ResumePoint:
    """开局接力的落点：认出停在哪儿之后，调用方据此决定「怎么接着往下跑」。"""

    page: str                       # 中文页面名，给日志和诊断看
    state: Optional[str] = None     # 要拨过去的状态机状态值；None = 不动状态机
    entry: Optional[str] = None     # 已经在导航链的这个页面上，从这里接着导航
                                    # （None = 已在业务入口，不需要导航）


# 「接力探针」：给 (状态机, 一帧画面, 导航器)，认出用户停在本路线的哪一步就返回落点，
# 认不出来返回 None。命中即接管，调用方跳过「回大厅 → 按路线导航」。
# 传导航器是因为有些页面（比如竞技场模式选择页）只有导航器认得出来。
ResumeProbe = Callable[[Any, np.ndarray, Any], Optional[ResumePoint]]

# 运行前校验：返回拒绝原因则拦截实跑，None 表示放行。
# 路线自行声明实跑前置证据，不在主入口追加具名路线分支。
Preflight = Callable[[str, bool], Optional[str]]

# 路线构造选项：由仓库根、干跑标志及路线参数生成 Runner 关键字参数。
# 参数名、默认值及清洗由 route_options 与各路线负责。
RunnerOptions = Callable[[Path, bool, Mapping[str, Any]], dict[str, Any]]


@dataclass(frozen=True)
class ModeSpec:
    """路线注册事实的唯一来源：名称、默认次数、构造、导航与执行选项。

    CLI、桌面和每日编排均从此派生中文名与次数规则，避免重复声明。
    """

    name: str
    label: str
    default_state: str
    states: frozenset[str]
    build_machine: MachineFactory
    runner_type: type
    # 默认跑几次。``cycles_editable=False`` 表示这条路线的次数**由游戏规则决定、
    # 不给用户选**（每天上限固定，或跑一遍就结束）⇒ 各入口直接采用本值、不问用户。
    default_cycles: int = 1
    cycles_editable: bool = True
    # 允许填的最小次数。默认 1（次数必须是正整数）；只有「0 次本身就是一种有意义的
    # 业务模式」的路线才设成 0 —— 目前**只有** ``shop_refresh``：0 次 = 照常进商店、
    # 从上到下扫一遍、把想要的买掉，但**一次都不付费刷新**（秘密商店自己会随时间自动刷新）。
    # 各入口的「次数必须为正」校验一律以本字段为准
    # （``desktop/worker.py`` / ``main.py`` / ``shop_refresh.py``）。
    min_cycles: int = 1
    needs_navigation: bool = True
    resume_probe: Optional[ResumeProbe] = None
    # 这条路线「从大厅走到自己入口」的那段路（声明式数据，见 ``navigation_plan`` 模块）。
    # ⚠️ ``needs_navigation=False`` 的路线**必须**留空；有导航却漏声明会在加载期报错
    # （``_assert_navigation_declared``）。``navigation.Epic7Navigator.navigate()``
    # 只认这一份数据，**不再认识任何具名路线**。
    navigation_plan: Optional[NavigationPlan] = None
    # 路线级的运行前闸门与额外构造参数，见上面两个类型别名的说明。
    # ⚠️ 这两个钩子就是「新路线需要专属校验 / 专属参数」时的唯一入口 ——
    # 不要再回去 ``main.py`` 里加 ``if spec.name == ...``。
    preflight: Optional[Preflight] = None
    runner_options: Optional[RunnerOptions] = None
    # 通知和业务回执可能有相同外观；路线拥有回执时由路线自己验证和关闭。
    reward_notice_guard: bool = True
    # 路线最低契约声明；缺失或与欠债名单冲突时加载期报错。
    contract: Optional[RouteContract] = None
    # 空字符串表示未声明；None 刻意不展示内部轮次。
    player_result_unit: str | None = ""
    player_result_evidence: str = ""
    # 原图全流程回放使用独立工厂；默认路线仍取 build_machine。
    build_content_machine: MachineFactory | None = None
    original_closeout_page: Callable[[Any, np.ndarray], str | None] | None = None

    def resolve_state(self, requested: str | None) -> str:
        state = requested or self.default_state
        if state not in self.states:
            choices = ", ".join(sorted(self.states))
            raise ValueError(f"起始状态 {state!r} 不适用于模式 {self.name}；可选：{choices}")
        return state

def _build_arena(template_root: Path, state: str) -> ArenaStateMachine:
    return ArenaStateMachine(
        build_templates(template_root),
        initial_state=ArenaState(state),
    )


def _build_arena_original(template_root: Path, state: str) -> ArenaStateMachine:
    machine = ArenaOriginalSettlementMachine(
        build_templates(template_root), initial_state=ArenaState(state),
    )
    machine.allow_original_opponent_list = True
    machine.allow_original_tabs = True
    machine.allow_original_mode_switch = True
    machine.allow_original_refresh = True
    machine.allow_original_ticket_actions = True
    return machine


def _build_story(
    template_root: Path, state: str, *, content_pixels: bool = False,
) -> StoryStateMachine:
    return StoryStateMachine(
        build_story_templates(template_root / "story"),
        initial_state=StoryState(state),
        pc_rules=is_pc(template_root),
        story_cutscene=True,
        content_pixels=content_pixels,
    )


def _build_expedition(
    template_root: Path, state: str, *, content_pixels: bool = False,
) -> ExpeditionStateMachine:
    return ExpeditionStateMachine(
        template_root / "expedition",
        initial_state=ExpeditionState(state),
        content_pixels=content_pixels,
    )


def _build_tower(
    template_root: Path, state: str, *, content_pixels: bool = False,
) -> TowerStateMachine:
    return TowerStateMachine(
        template_root / "tower",
        initial_state=TowerState(state),
        content_pixels=content_pixels,
    )


def _build_repeat(
    template_root: Path, state: str, *, content_pixels: bool = False,
) -> RepeatStateMachine:
    # repeat 素材目录与 pre_battle 的共享开战控件加载约定一致。
    return RepeatStateMachine(
        build_repeat_templates(template_root / "repeat"),
        initial_state=RepeatState(state),
        content_pixels=content_pixels,
    )


def _build_side_story(
    template_root: Path, state: str, *, content_pixels: bool = False,
) -> SideStoryStateMachine:
    # 模板子目录是 templates/side_story，里面只放本路线独有的五张图；
    # 主线那一整套（队伍/战斗/剧情/结算）由 build_side_story_machine 从兄弟目录
    # templates/story 复用，不重新加载一遍。
    return build_side_story_machine(template_root / "side_story", state, content_pixels=content_pixels)


def _build_activity_story(
    template_root: Path, state: str, *, content_pixels: bool = False,
) -> ActivityStoryStateMachine:
    # 同 _build_side_story：目录里只放本路线独有的三张图（标题 / 票券徽章 /
    # 免费的标记），主线那一整套从兄弟目录 templates/story 复用。
    return build_activity_story_machine(template_root / "activity_story", state, content_pixels=content_pixels)


def _build_blacksmith(
    template_root: Path, state: str, *, content_pixels: bool = False,
) -> BlacksmithStateMachine:
    # 本路线自带模板目录：页面判据全部来自 templates/blacksmith，不跨路线复用。
    return build_blacksmith_machine(template_root / "blacksmith", state, content_pixels=content_pixels)


def _parse_blacksmith_hours(raw: object) -> Optional[float]:
    """把「运行时长（小时）」解析成秒；空白、0、00 均表示不限时。

    负数与非数字必须报错，不能静默当成无限：那样用户以为设了限制，实际整夜在跑。
    """

    text = str(raw or "").strip()
    if not text:
        return None
    try:
        hours = float(text)
    except ValueError as error:
        raise ValueError(f"运行时长必须是数字（小时），当前为「{text}」") from error
    if not isfinite(hours * 3600):
        raise ValueError("运行时长必须是有限数字")
    if hours < 0:
        raise ValueError(f"运行时长不能为负数，当前为「{text}」")
    if hours == 0:
        return None
    return hours * 3600.0


def _blacksmith_runner_options(
    root: Path, dry_run: bool, params: Mapping[str, str]
) -> dict[str, Any]:
    seconds = _parse_blacksmith_hours((params or {}).get("hours", ""))
    if seconds is None:
        return {}
    return {"duration_seconds": seconds}


def _build_hero_synthesis(
    template_root: Path, state: str, *, content_pixels: bool = False,
) -> HeroSynthStateMachine:
    """两端使用同一英雄状态机和共享视觉观察。"""
    return HeroSynthStateMachine(
        build_hero_templates(template_root),
        initial_state=HeroSynthState(state),
        content_pixels=content_pixels,
    )


def _build_shop_refresh(
    template_root: Path, state: str, *, content_pixels: bool = False,
) -> ShopRefreshStateMachine:
    if state != ShopPhase.SCAN_TOP.value:
        raise ValueError(f"刷书签起始阶段无效：{state}")
    return ShopRefreshStateMachine(
        1,
        observer=build_shop_refresh_observer(template_root),
        content_pixels=content_pixels,
    )


def _resume_probe(
    detect: Callable[..., Any],
    *,
    use_navigator: bool = False,
    on_hit: Optional[Callable[[Any], None]] = None,
) -> ResumeProbe:
    """接力探针工厂：把「认出落点 → 拨状态机 → 交回落点」这套固定流程写死一次。

    ⚠️ 它存在的理由是**一个真发生过的错**：手抄这段流程时最容易漏掉
    ``machine.resume_from(found.state)`` —— 漏了之后接力**看起来**是命中的
    （日志照打「开局=接力」），但状态机没拨过去，Runner 会原地干等到超时，而不是自愈。
    这个错当年**没有任何测试能发现**（见 ``docs/maintenance/route_extensibility_review.md``
    第四节）。⇒ 把那句话做成**代码**，新路线就不可能再漏。

    参数：

    - ``detect``：这条路线自己的 ``detect_resume_point``。
    - ``use_navigator``：判据要用导航器认出的页面名。**只有三条路线的判据接受
      ``observed_page=`` 参数**（arena / story / expedition —— 它们的接力点里有
      「导航链中间站」），所以这个开关同时决定「要不要问导航器」和「怎么调用判据」。
    - ``on_hit``：命中后的路线专属动作（目前只有刷书签用：打一个
      ``mark_resumed_at_shop()`` 记号，让 Runner 先把列表拨回顶部再开扫）。

    落点状态一律**归一成字符串**再放进 ``ResumePoint.state``（判据那边给的可能是 Enum）；
    ``state is None`` 表示「这个落点不需要拨状态」（如刷书签/骑士团捐赠/迷宫的落点）。
    """
    def probe(
        machine: Any,
        screen: np.ndarray,
        navigator: Any,
    ) -> Optional[ResumePoint]:
        if use_navigator:
            observed = (
                navigator.observe(screen).name if navigator is not None else None
            )
            found = detect(machine, screen, observed_page=observed)
        else:
            found = detect(machine, screen)
        if found is None:
            return None
        state = found.state
        if state is not None:
            # 命中即接管：必须把状态一起拨好，否则 Runner 会原地干等到超时。
            machine.resume_from(state)
        if on_hit is not None:
            on_hit(machine)
        return ResumePoint(
            page=found.page,
            # Enum ⇒ ``.value``；判据直接给字符串（或恒为 None）时原样带出。
            state=getattr(state, "value", state),
            entry=found.entry,
        )

    # 记下「这个探针是用哪条判据造的」（标准内省约定 ``__wrapped__``）。
    # 各路线自己的 ``tests/test_<路线>_resume.py`` 靠它断言「注册的探针确实是这条路线
    # 的判据造的」，而不是隔壁那条路线的 —— 抄注册行最容易犯的错就是漏改这个参数。
    probe.__wrapped__ = detect
    return probe


def _build_survivor(template_root: Path, state: str) -> SurvivorStateMachine:
    # 整轮循环都在活动小游戏内部，起点固定是用户人工停好的「选第一张卡」页，
    # 所以只允许这一个起始状态。
    if state != SurvivorState.CARD.value:
        raise ValueError(f"幸存者起始状态无效：{state}")
    return SurvivorStateMachine(
        observer=build_survivor_observer(template_root),
    )


def _build_world_boss(
    template_root: Path, state: str, *, content_pixels: bool = False,
) -> WorldBossStateMachine:
    return WorldBossStateMachine(
        template_root / "world_boss",
        initial_state=WorldBossState(state),
        content_pixels=content_pixels,
    )


def _build_labyrinth_stone(
    template_root: Path, state: str, *, content_pixels: bool = False,
) -> LabyrinthStoneStateMachine:
    # 模板子目录是 templates/labyrinth_stone；工厂必须把它当根，不能当 templates 根。
    return LabyrinthStoneStateMachine(
        template_root / "labyrinth_stone",
        initial_state=LabyrinthStoneState(state),
        content_pixels=content_pixels,
    )


def _build_knights_donation(
    template_root: Path, state: str, *, content_pixels: bool = False,
) -> KnightsDonationStateMachine:
    return KnightsDonationStateMachine(
        template_root / "knights_donation",
        initial_state=KnightsDonationState(state),
        content_pixels=content_pixels,
    )


def _build_sanctuary(
    template_root: Path, state: str, *, content_pixels: bool = False,
) -> SanctuaryStateMachine:
    # 模板子目录是 templates/sanctuary；工厂必须把它当根，不能当 templates 根。
    return SanctuaryStateMachine(
        template_root / "sanctuary",
        initial_state=SanctuaryState(state),
        content_pixels=content_pixels,
    )


def _build_achievement(
    template_root: Path, state: str, *, content_pixels: bool = False,
) -> AchievementStateMachine:
    # 与圣域反过来：成就的模板根是 templates/achievement，但 story 的跳过图在
    # templates/story/，所以工厂吃**总根**，由 build_achievement_templates 自己拼。
    return AchievementStateMachine(
        build_achievement_templates(template_root),
        initial_state=AchievementState(state),
        content_pixels=content_pixels,
    )


def _build_pet_adoption(
    template_root: Path, state: str, *, content_pixels: bool = False,
) -> PetAdoptionStateMachine:
    # 与成就同构：模板在 templates/pet_adoption，工厂吃总根由构建器自己拼。
    return PetAdoptionStateMachine(
        build_pet_adoption_templates(template_root),
        initial_state=PetAdoptionState(state),
        content_pixels=content_pixels,
    )


def _build_penguin_purchase(
    template_root: Path, state: str, *, content_pixels: bool = False,
) -> PenguinPurchaseStateMachine:
    # 模板在 templates/penguin_purchase，另复用 templates/sanctuary/forest_row.png。
    # 状态机每帧重判页面，default_state 只用于加载期校验，不拨状态。
    return PenguinPurchaseStateMachine(
        build_penguin_purchase_templates(template_root), content_pixels=content_pixels,
    )


def _craft_equipment_runner_options(
    root: Path, dry_run: bool, params: Mapping[str, Any]
) -> dict[str, Any]:
    """把「讨伐 / 部位 / 整理方式」翻译成运行计划。

    轮数不在这里：它由界面次数框经 ``run(max_cycles)`` 传进来，与企鹅同一条通道。
    """
    from auto_game_unified.games.epic7.route_options import clean

    values = clean("craft_equipment", params)
    return {
        "plan": CraftPlan(
            hunt=values["hunt"],
            slot=values["slot"],
            tidy=values["tidy"],
        )
    }


def _build_craft_equipment(
    template_root: Path, state: str, *, content_pixels: bool = False,
) -> CraftEquipmentStateMachine:
    # 状态机每帧重判页面，default_state 只用于加载期校验，不拨状态。
    return CraftEquipmentStateMachine(
        build_craft_equipment_templates(template_root), content_pixels=content_pixels,
    )


def _build_story_star(template_root: Path, state: str) -> StoryStarStateMachine:
    # 与成就同一种口径：工厂吃**总根**，由 ``build_story_star_templates`` 自己拼
    # ``story_star/`` 与 ``story/``（战斗链路复用主线那套模板）。
    return StoryStarStateMachine(
        build_story_star_templates(template_root),
        initial_state=StoryStarState(state),
    )


def _build_moonlight_theater(
    template_root: Path, state: str, *, content_pixels: bool = False,
) -> MoonlightStateMachine:
    # 模板子目录是 templates/moonlight_theater；两张复用图由证据档案用相对路径
    # （../side_story、../sanctuary）指过去，本目录里没有副本。
    return MoonlightStateMachine(
        template_root / "moonlight_theater",
        initial_state=MoonlightState(state),
        content_pixels=content_pixels,
    )


# 路线级实跑闸门在创建 Runtime 前执行；选项钩子负责构造参数翻译。


def _preflight_shop_refresh(mode: str, dry_run: bool) -> Optional[str]:
    """刷书签的实跑闸门：目标商品与购买价格没在当前客户端实证过就不许实跑。"""
    # ⚠️ 标志位必须**在调用时**从 ``evidence.shop_refresh`` 的模块属性上读，不能
    # ``from ... import LIVE_TRANSACTIONS_VERIFIED`` 在 import 期绑一份到本模块 ——
    # 绑了之后测试改成 ``patch.object(evidence.shop_refresh, ...)`` 就拦不住它，
    # 这条闸门会悄悄退化成空转。
    if dry_run or _shop_refresh_evidence.LIVE_TRANSACTIONS_VERIFIED:
        return None
    return "刷书签目标商品和购买价格尚未通过当前客户端实证，当前只允许空跑采样"


def _preflight_community(mode: str, dry_run: bool) -> Optional[str]:
    """社区实跑准入由竖屏链路的证据就绪标志决定。

    调用时读取 community.LIVE_RUN_READY，未就绪只允许干跑。
    不在导入期复制标志，以便证据状态和测试使用同一来源。
    """
    if dry_run or _community.LIVE_RUN_READY:
        return None
    return (
        "社区签到还没通过当前客户端的实测：竖屏段还缺 "
        f"{_community.MISSING_LIVE_DATA}；当前只允许空跑采样"
    )


def _arena_runner_options(
    root: Path, dry_run: bool, params: Mapping[str, Any]
) -> dict[str, Any]:
    """把竞技场可选项翻译成 Runner 构造参数。

    键名与默认值来自 ``games/epic7/route_options.py``：干跑、命令行单跑、
    旧会话存档缺字段三条路径都走同一份清洗，不会出现界面与执行各读一套。
    """
    from auto_game_unified.games.epic7.route_options import clean

    values = clean("arena", params)
    options: dict[str, Any] = {
        "refresh_mode": values["refresh_mode"],
        "max_gold_refreshes": values["max_gold_refreshes"],
        "ticket_mode": values["ticket_mode"],
        "max_skystone_purchases": values["max_skystone_purchases"],
        "opponent_source": values["opponent_source"],
        "opponent_preference": values["opponent_preference"],
        "quick_battle": values["quick_battle"] == "yes",
        "hero_blacklist": values["hero_blacklist"],
        "hero_whitelist": values["hero_whitelist"],
        "hero_list_conflict": values["hero_list_conflict"],
    }
    # 购买额度由游戏页面决定，不用本地日期推断服务器重置状态。
    return options


def _stamina_runner_options(mode: str) -> Callable[..., dict[str, Any]]:
    """把「是否使用生命之叶 / 用几片」翻译成 Runner 构造参数。

    六条消耗体力的路线共用一份口径；``0`` 在上限里表示不限，这里转成 ``None``，
    与 ``StaminaBudget`` 的语义一致。
    """

    def translate(
        root: Path, dry_run: bool, params: Mapping[str, Any]
    ) -> dict[str, Any]:
        from auto_game_unified.games.epic7.route_options import clean

        values = clean(mode, params)
        options: dict[str, Any] = {
            "stamina_enabled": values["stamina_enabled"] == "yes",
            "stamina_limit": values["stamina_limit"] or None,
        }
        return options

    return translate


def _shop_refresh_runner_options(
    root: Path, dry_run: bool, params: Mapping[str, Any]
) -> dict[str, Any]:
    """刷书签的友情点数开关与上限；誓约、神秘固定购入。"""
    from auto_game_unified.games.epic7.route_options import clean

    values = clean("shop_refresh", params)
    return {
        "friendship_enabled": values["friendship_enabled"] == "yes",
        "friendship_limit": values["friendship_limit"],
    }


def _pet_adoption_runner_options(
    root: Path, dry_run: bool, params: Mapping[str, Any]
) -> dict[str, Any]:
    """宠物商店用品的两个独立开关；免费领养不设开关，每天固定执行。"""
    from auto_game_unified.games.epic7.route_options import clean

    values = clean("pet_adoption", params)
    return {
        "buy_food": values["buy_food"] == "yes",
        "buy_toys": values["buy_toys"] == "yes",
    }


def _labyrinth_runner_options(
    root: Path, dry_run: bool, params: Mapping[str, Any]
) -> dict[str, Any]:
    """迷宫的友情点数开关；强化石与两类书签固定购入。"""
    from auto_game_unified.games.epic7.route_options import clean

    values = clean("labyrinth_stone", params)
    return {"buy_friendship": values["buy_friendship"] == "yes"}


def _community_runner_options(
    root: Path, dry_run: bool, params: Mapping[str, Any]
) -> dict[str, Any]:
    """社区签到的兑换清单开关：行动力与两类强化石各自独立。"""
    from auto_game_unified.games.epic7.route_options import clean

    values = clean("community", params)
    return {
        "redeem_energy": values["redeem_energy"] == "yes",
        "redeem_stone": values["redeem_stone"] == "yes",
    }


# 「接力」豁免名单：**必须写明理由**，才允许一条有导航的路线不挂 ``resume_probe``。
#
# 与转场契约的 ``_REQUIRE_TRANSITION_CONTRACT`` 是两件事：那个管「跑起来之后每个动作
# 有没有出口验收」，这个管「开局时人停在半路能不能接上」。一个是逐动作、一个是
# 开局一次性，所以卡法不同 —— 见 ``docs/TRANSITION_CONTRACTS.md``「接力契约」。
#
# 名单在模块加载时自查（见文件末尾 ``_assert_resume_declared``）：新路线漏了接力，
# **import 阶段就报错**，不会等到有人停在半路才发现自己白走一趟大厅。
#
# ``needs_navigation=False`` 的路线自动豁免，不用进这张表 —— 它的起点本来就是人工把
# 游戏推进到活动内部再启动，连「回大厅」这条路径都没有，谈不上接力。
RESUME_EXEMPT = {
    "hero_synthesis": (
        "传送选择、确认与奖励页的 auto_select_label 均可达1.000；"
        "运行期需要状态上下文区分这些页面。开局缺少该上下文，"
        "误接力可能重复提交不可逆传送，因此不提供接力探针。"
    ),
    "community": (
        "接力的**判据**其实够用（活动页三态与网页活动列表都有专有锚点），缺的是"
        "**更前一步**：这条路线有一半时间在竖屏，而人停在社区里时，开局那一步"
        "`home_return()` 是拿**横屏**通道去取图的（`Epic7Window.capture`），"
        "竖屏下它会直接抛「LDPlayer render size changed」—— 起步就失败，"
        "连探针都轮不到跑。"
        "⇒ 要争取力，得先把「起步时若模拟器是竖屏，就先退出社区」这一步放到 "
        "`_enter_mode` **之前**；那是 `main.py` 的活，属于另一件事。"
        "在那之前挂探针等于给用户一个「看起来能接力、实际一起步就炸」的假承诺。"
    ),
    "moonlight_theater": (
        "从入口按剧场顺序巡检；分集页仅凭一帧无法可靠区分刚入场与本轮处理后返回。"
        "缺少本轮观览及门票账本的接力可能重复观览或消耗已有门票，"
        "因此不提供半途接力。"
    ),
}


# 「动作验收方式」的豁免名单：**必须写清「用自己的什么机制验收」**，才允许一条路线
# 不打开基类的转场强制开关（``ModeRunnerBase._REQUIRE_TRANSITION_CONTRACT``）。
#
# 与上面的 ``RESUME_EXEMPT`` 是**路线准入的两半**，形状刻意做成一样的（一份表 + 一句理由 +
# 加载期自查），因为它们回答的是同一类问题：「这条路线有没有对某件事表过态」。
#   - ``RESUME_EXEMPT`` 管「开局停在半路，做不做接力」；
#   - ``TRANSITION_EXEMPT`` 管「跑起来之后，动作的出口验收靠什么」。
#
# 判定规则见 ``_assert_transition_stance_declared``：**打开开关、或进本名单，二选一**。
# 漏了在 **import 阶段**就报错，不会等到实跑才发现某个动作点了不回头。
#
# ⚠️ 名单里标着「**已知欠债**」的两条是真缺判据，不是「用了别的机制」——
# 把缺口写在明处，比假装它不存在强。它们各自的补法写在理由里。
TRANSITION_EXEMPT = {
    "arena": (
        "继承**事务型主循环基类** `TransactionalRunnerBase`，但**保留自己的 `run()`**"
        "（循环策略与远征不同，见 `arena.ArenaRunner` 的类 docstring）⇒ 这个开关的"
        "读取点在 `ModeRunnerBase.run()` 里，对它无效。转场那一段走基类的 "
        "`_execute_transition`：`Action.source_state` / `target_states` 缺任一"
        "**直接 raise**，且目标页要连续两帧才算转场成功 —— 比开关更严。"
    ),
    "expedition": (
        "继承 TransactionalRunnerBase，ModeRunnerBase 的强制开关不适用。"
        "动作由 _execute_transition 核对来源与目标，目标状态连续两帧成立后提交；"
        "缺少必要契约时拒绝执行。"
    ),
    "tower": (
        "与 `expedition` 同族：继承**事务型主循环基类** `TransactionalRunnerBase`，"
        "**不是** `ModeRunnerBase` ⇒ 这个开关的读取点在基类 `run()` 里，对它无效。"
        "它走 `TowerAction.source_page` / `target_pages` ＋ 基类 `_execute_transition`："
        "来源/目标合同缺任一**直接 raise**，且目标页要连续两帧才算转场成功。"
    ),
    "shop_refresh": (
        "自带独立主循环，验收靠自己的 `_wait_stable` / `_open_with_retry`："
        "每次购买或刷新都「点完等到目标页稳定」才放行，不经过基类的转场账本。"
    ),
    "survivor": (
        "自带独立主循环，用 `_observe_stable(page, timeout)` 验收。"
        "⚠️ **已知欠债**：出口验收确实缺 —— 点完不回头看，没生效只能靠"
        "`_BATTLE_TIMEOUT_SECONDS=1800` 兜（那是安全网，不是判据）。"
    ),
    "repeat": (
        "已知欠债：走 ModeRunnerBase，但 RepeatAction 继承的来源与出口字段未填充，"
        "目前不具备动作级出入口声明；开战授权及稳定判页不替代完整转场验收。"
    ),
    "story": (
        "走 ModeRunnerBase；常规主线动作统一由 _action 构造，"
        "工厂要求显式传入 source_page、target_pages 和 reason。"
        "共享 RouteAction 的字段本身有默认值，当前未开启基类强制校验；"
        "工厂约束不等于所有调用点均受运行时强制保护。"
    ),
}


# 路线契约欠债名单当前为空；新路线不得借此省略最低契约声明。
_CONTRACT_BACKLOG_REASON = "待第二阶段逐条确认终点与覆盖层；五项声明均未写入 contract"
# 保留结构检查，见 _assert_route_contract_declared。
CONTRACT_BACKLOG: dict[str, str] = {}


MODE_SPECS = {
    "arena": ModeSpec(
        player_result_unit="轮",
        player_result_evidence="对战结算提供胜负和未确认场数；轮次是执行进度，不是胜场。",
        name="arena",
        label="竞技场",
        default_state=ArenaState.LIST.value,
        states=frozenset(state.value for state in ArenaState),
        # 竞技场默认10场，可按用户需要调整。
        default_cycles=10,
        build_machine=_build_arena,
        build_content_machine=_build_arena_original,
        runner_type=ArenaRunner,
        # 已确认接力页面直接接管；其他起点走公共导航。
        resume_probe=_resume_probe(detect_resume_point, use_navigator=True),
        # 买票不再落盘记账：当天还能不能买由游戏判定，见
        # ArenaRunner._transition_failure_message。路径只有主线装配层知道仓库根。
        runner_options=_arena_runner_options,
        navigation_plan=NavigationPlan(
            mode="arena",
            steps=(
                NavigationStep("lobby", ("arena_mode",), "lobby_arena", "进入竞技场"),
                NavigationStep(
                    # novice_arena 是入口锚点名，覆盖新手竞技场与普通竞技场外观。
                    "arena_mode", ("arena_ready",), "novice_arena", "进入竞技场"
                ),
            ),
            resume_entries=frozenset({ARENA_ENTRY_PAGE}),
            resume_log_mode="竞技场",
            resume_action="跳过回大厅与进入竞技场",
            resume_state_done="直接进竞技场",
        ),
        # 终点见 docs/maintenance/route_finish_points.md 表第 1 行与注①：
        # 结算回对手列表（购买旗帜弹窗先取消），不是 result / confirming。
        # 覆盖层取全局守卫里竞技场自己会撞到的那几类，见 docs/maintenance/arena.md
        # 页面链路与判据节（每周排名两层、段位奖励、战斗记录、断网）。
        contract=RouteContract(
            mode="arena",
            terminal=ArenaState.LIST.value,
            finish_at_home=True,
            overlays=frozenset(
                {
                    "weekly_rank_start",
                    "weekly_rank_select",
                    "arena_rank_reward",
                    "battle_record",
                    "network",
                }
            ),
            empty_states=(),
            # 开关的读取点在 ModeRunnerBase.run()，竞技场继承的是
            # TransactionalRunnerBase；动作仍带 source_state / target_states，
            # 由基类 _execute_transition 连续两帧验收（见 TRANSITION_EXEMPT 理由）。
            action_evidence="transition_contract",
        ),
    ),
    "story": ModeSpec(
        player_result_unit="关",
        player_result_evidence="按主线完成流程记录已完成关卡。",
        name="story",
        label="主线",
        default_state=StoryState.STAGE.value,
        states=frozenset(state.value for state in StoryState),
        build_machine=_build_story,
        build_content_machine=partial(_build_story, content_pixels=True),
        runner_type=StoryRunner,
        # 主线自动推进；999 是保护上限而非业务目标。
        # 体力预算及无法继续的关卡结论由路线自身判据处理。
        default_cycles=999,
        cycles_editable=False,
        # 开局不无脑回大厅：先看停在主线哪一步。关卡入口直接接管，队伍准备/战斗中
        # 就接着打，结算/通关提示/额外奖励就接着收奖励（这几页回大厅会白丢奖励）。
        # ⚠️ 落点必须把状态拨对：``next_action`` 有两支依赖进来时的状态才肯点
        # （``prepare_battle`` 在 WAIT_COMPLETE/WAIT_NEXT_STAGE 下只记轮次不点；
        # 战斗控件分支只在 WAIT_SKIP_CONFIRM/WAIT_BATTLE/ACTIVE 下跑），
        # 拨错会让 Runner 原地干等到超时，而不是自愈。
        resume_probe=_resume_probe(detect_story_resume_point, use_navigator=True),
        navigation_plan=NavigationPlan(
            mode="story",
            steps=(
                NavigationStep("lobby", ("story_ready",), "lobby_story", "进入主线"),
            ),
            resume_entries=frozenset({STORY_ENTRY_PAGE}),
            resume_action="跳过回大厅与进入主线",
            resume_state_done="已在关卡入口",
        ),
        # 终点见 route_finish_points.md 表第 2 行：每轮结算后状态机回到 stage
        # 再进下一关，跑满 max_cycles 就停在关卡入口（story.py 轮次记账处）。
        # 覆盖层见 docs/maintenance/story.md：无法控制 / 教学解锁 / 给予协助的朋友
        # / 支线故事通知 / 获得奖励，外加断网；行动力不足是路线自己的两段式判据，
        # 不属全局弹窗类别，不在这里重复声明。
        contract=RouteContract(
            mode="story",
            terminal=StoryState.STAGE.value,
            finish_at_home=True,
            overlays=frozenset(
                {
                    "uncontrollable",
                    "tutorial_unlock",
                    "friend_request",
                    "side_story_notice",
                    "reward_notice",
                    "network",
                }
            ),
            empty_states=(),
            # 主线 _action 工厂要求显式传入来源与目标；基类强制开关未开启。
            action_evidence="transition_contract",
        ),
    ),
    "expedition": ModeSpec(
        player_result_unit="场",
        player_result_evidence="按远征结算记录场数，不推断胜场。",
        name="expedition",
        label="远征",
        default_state=ExpeditionState.HOME.value,
        states=frozenset(state.value for state in ExpeditionState),
        build_machine=_build_expedition,
        build_content_machine=partial(_build_expedition, content_pixels=True),
        original_closeout_page=lambda machine, frame: machine.original_closeout_page(frame),
        runner_type=ExpeditionRunner,
        # 开局不无脑回大厅：导航链四级（战斗菜单/赛季菜单/远征主页）都开放接力，
        # 业务页从通缉传单一路到公开招募也都接得住。
        # ⚠️ 落点必须拨状态：``next_action`` 是纯状态驱动的，拨错**不会自愈**
        # （会走到 ``_required`` 失败或点错按钮）。
        resume_probe=_resume_probe(detect_expedition_resume_point, use_navigator=True),
        navigation_plan=NavigationPlan(
            mode="expedition",
            steps=(
                NavigationStep(
                    # 战斗入口可落在一般、赛季或其他页签；其他页签仍需点赛季。
                    "lobby",
                    (EXPEDITION_BATTLE_MENU_PAGE, EXPEDITION_SEASON_PAGE, "battle_other_menu"),
                    "lobby_battle",
                    "进入战斗菜单",
                ),
                NavigationStep(
                    EXPEDITION_BATTLE_MENU_PAGE,
                    (EXPEDITION_SEASON_PAGE,),
                    "expedition_season_tab",
                    "切换到赛季",
                    skip_if_observed=(EXPEDITION_SEASON_PAGE,),
                ),
                NavigationStep(
                    EXPEDITION_SEASON_PAGE,
                    (EXPEDITION_ENTRY_PAGE,),
                    "expedition_entry",
                    "进入远征队",
                ),
            ),
            resume_entries=EXPEDITION_RESUME_PAGES,
            resume_action="跳过回大厅与进入远征队",
            resume_action_middle="跳过回大厅与进入战斗菜单",
            resume_state_done="已在远征主页",
        ),
        # 终点见 docs/maintenance/route_finish_points.md 表第 3 行：跑满轮次回到
        # 远征主页（expedition.py 只在 return-to-expedition-home 落到 HOME 时记一轮）。
        # 空态是 posters：通缉传单耗尽即停列表页，退出码 2 不算失败。
        contract=RouteContract(
            mode="expedition",
            terminal=ExpeditionState.HOME.value,
            finish_at_home=True,
            # 手册与代码没有登记会挡住本路线的全局守卫类别。
            overlays=frozenset(),
            empty_states=(ExpeditionState.POSTERS.value,),
            # 未开基类开关（理由见 TRANSITION_EXEMPT），但动作仍带
            # source_page / target_pages，由基类连续两帧验收，口径同竞技场。
            action_evidence="transition_contract",
        ),
    ),
    "tower": ModeSpec(
        player_result_unit="层",
        player_result_evidence="到达后续队伍页才记已处理层数。",
        name="tower",
        label="月塔",
        default_state=TowerState.HOME.value,
        states=frozenset(state.value for state in TowerState),
        build_machine=_build_tower,
        build_content_machine=partial(_build_tower, content_pixels=True),
        original_closeout_page=lambda machine, frame: machine.original_closeout_page(frame),
        runner_type=TowerRunner,
        # 默认25层；逐层体力标定15。体力补充按路线设置及预算执行。
        default_cycles=25,
        # 自动执行，固定轮次由 ModeSpec 与 session._clean_cycles 约束。
        cycles_editable=False,
        # 开局不无脑回大厅：导航链四级（战斗菜单/赛季菜单/月塔主页）都开放接力，
        # 业务页从楼层列表一路到结算页也都接得住。
        # ⚠️ 落点必须拨状态：``next_action`` 是纯状态驱动的，拨错**不会自愈**。
        resume_probe=_resume_probe(detect_tower_resume_point, use_navigator=True),
        navigation_plan=NavigationPlan(
            mode="tower",
            steps=(
                NavigationStep(
                    # 战斗入口接受三个页签；赛季锚点在其他页/一般页标定1.0000/0.8975。
                    "lobby",
                    (TOWER_BATTLE_MENU_PAGE, TOWER_SEASON_PAGE, "battle_other_menu"),
                    "lobby_battle",
                    "进入战斗菜单",
                ),
                NavigationStep(
                    TOWER_BATTLE_MENU_PAGE,
                    (TOWER_SEASON_PAGE,),
                    "expedition_season_tab",
                    "切换到赛季",
                    skip_if_observed=(TOWER_SEASON_PAGE,),
                ),
                # ⚠️ 最后一步用**固定坐标**：月塔卡片没有自己那一格的专有锚点
                # （`season_tower_title` 是卡片标题，实测在卡片被点开前后都在，
                # 拿它定位会点到标题而不是卡片中心）；而卡片在赛季页上的位置
                # 实测稳定（标题 x=[992,1197] y=[331,373]，点 (1000, 420)）。
                # 为什么敢用固定坐标：**来源页身份仍由本步的 ``targets`` 验收**
                # （点空了 `tower_home` 不出现 ⇒ 按额度重试 ⇒ 失败留诊断），
                # 页面身份这一道「眼睛」没有少（与社区「前往活动页」同一个道理）。
                NavigationStep(
                    TOWER_SEASON_PAGE,
                    (TOWER_ENTRY_PAGE,),
                    "lobby_battle",
                    "进入月塔",
                    fixed_point=(1000, 420),
                ),
            ),
            resume_entries=TOWER_RESUME_PAGES,
            resume_action="跳过回大厅与进入月塔",
            resume_action_middle="跳过回大厅与进入战斗菜单",
            resume_state_done="已在月塔主页",
        ),
        # docs/maintenance/tower.md 与 tower.py：认出「征服欧多马顿塔」即收工，
        # 那是整条路线终点，一个按钮都不点。
        contract=RouteContract(
            mode="tower",
            terminal=TowerState.CONQUERED.value,
            finish_at_home=True,
            # 战力差弹窗与体力弹窗都由路线自己的判据处理，
            # 手册没有登记会挡住本路线的全局守卫类别。
            overlays=frozenset(),
            empty_states=(),
            # 在 TRANSITION_EXEMPT 里，但 TowerAction 的 source_page /
            # target_pages 必填，基类连续两帧验收，口径同竞技场。
            action_evidence="transition_contract",
        ),
    ),
    "repeat": ModeSpec(
        player_result_unit="场",
        player_result_evidence="按重复挑战结算记录场数。",
        name="repeat",
        label="重复刷图",
        default_state=RepeatState.TEAM.value,
        states=frozenset(state.value for state in RepeatState),
        build_machine=_build_repeat,
        build_content_machine=partial(_build_repeat, content_pixels=True),
        runner_type=RepeatRunner,
        # 用户先选择副本并停在可刷页面；本路线不导航，须单独运行。
        needs_navigation=False,
        contract=RouteContract(
            mode="repeat",
            # 跑满轮次停在重开页（最后一轮不再点重开），原地待命，不做回大厅动作。
            terminal=RepeatState.REPLAY.value,
            finish_at_home=False,
            finish_note="needs_navigation=False，跑完停在重开页，不做回大厅动作",
            overlays=frozenset(),
            empty_states=(),
            # 已知欠债：RepeatAction 只有 name/point，没有来源与目标页判据。
            action_evidence="无：RepeatAction 仅 name/point（已知欠债）",
        ),
    ),
    "side_story": ModeSpec(
        player_result_unit="关",
        player_result_evidence="按支线完成流程记录已完成关卡。",
        name="side_story",
        label="支线故事",
        default_state=StoryState.STAGE.value,
        # 复用主线状态集；地图及场景位置按当前画面识别。
        states=frozenset(state.value for state in StoryState),
        build_machine=_build_side_story,
        build_content_machine=partial(_build_side_story, content_pixels=True),
        runner_type=SideStoryRunner,
        # 自动推进本期关卡；99 是保护上限，真实终点由支线路线证据判定。
        default_cycles=99,
        cycles_editable=False,
        # 接力复用运行期页面证据；场景页优先于共享战斗布局，避免误接战斗。
        resume_probe=_resume_probe(detect_side_story_resume_point),
        navigation_plan=NavigationPlan(
            mode="side_story",
            steps=(
                # 与狗粮第一步**逐字相同**：同一个大厅入口、同一个落点页
                # （导航器对这个页面的名字就叫 `fodder_side_story`，它认的是
                # 右下那颗「特别的时间之书」，两支线共用同一页）。
                # ⚠️ 导航只做这一跳，往后的「快速入场 / 冒险 / 关卡地图 / 场景页」
                # 一律交给 `SideStoryStateMachine` 自己认 —— 那几页不在导航器的
                # 页面表里，为了导航再补一遍锚点等于同一件事写两份判据，
                # 而两份判据迟早会分叉。
                NavigationStep(
                    "lobby", ("fodder_side_story",), "lobby_side_story", "进入支线故事"
                ),
            ),
            ready_note="支线故事页已就绪",
        ),
        # docs/maintenance/side_story.md：打通一期后点「离开」回关卡地图，
        # 再由基类收尾回大厅；关卡地图在共享 StoryState 里就是 stage。
        contract=RouteContract(
            mode="side_story",
            terminal=StoryState.STAGE.value,
            finish_at_home=True,
            # 手册与代码未登记会挡住本路线的全局守卫类别。
            overlays=frozenset(),
            empty_states=(),
            action_evidence="transition_contract",
        ),
    ),
    "moonlight_theater": ModeSpec(
        player_result_unit=None,
        player_result_evidence="已有观览说明优先；内部 99 上限不作玩家进度。",
        name="moonlight_theater",
        label="月光剧场",
        default_state=MoonlightState.ENTRY.value,
        states=frozenset(state.value for state in MoonlightState),
        build_machine=_build_moonlight_theater,
        build_content_machine=partial(_build_moonlight_theater, content_pixels=True),
        original_closeout_page=lambda machine, frame: machine.original_closeout_page(frame),
        runner_type=MoonlightRunner,
        reward_notice_guard=False,  # 观览奖励是路线自己的完成回执。
        # 巡检免费与已有门票，不购买金币门票；99 为保护上限。
        # 观览进度由状态机记账，列表停止条件由路线确认。
        default_cycles=99,
        cycles_editable=False,
        # 半途接力豁免及原因见 RESUME_EXEMPT。
        navigation_plan=NavigationPlan(
            mode="moonlight_theater",
            steps=(
                # 与支线故事 / 狗粮第一步**逐字相同**：同一个大厅入口、同一个落点页。
                # 导航只做这一跳；往后的「月光剧场入口 → 剧场选择页 → 分集页 → 剧情页」
                # 一律交给 MoonlightStateMachine 自己认 —— 那几页不在导航器页面表里，
                # 为了导航再补一遍锚点等于同一件事写两份判据，而两份判据迟早会分叉。
                NavigationStep(
                    "lobby", ("fodder_side_story",), "lobby_side_story", "进入支线故事"
                ),
            ),
            ready_note="支线故事页已就绪",
        ),
        # route_finish_points.md 表第 11 行与手册：停「剧场选择页」，
        # 「往右换不动」即收工；内部 FINISHED 只是记账，不是页面。
        contract=RouteContract(
            mode="moonlight_theater",
            terminal=MoonlightState.LIST.value,
            finish_at_home=True,
            # 观览奖励由状态机验证并关闭；全局守卫不抢占路线回执。
            overlays=frozenset({"reward_notice"}),
            empty_states=(),
            action_evidence="transition_contract",
        ),
    ),
    "hero_synthesis": ModeSpec(
        player_result_unit=None,
        player_result_evidence="只能确认检查过英雄列表，没有可靠刻印成功件数。",
        name="hero_synthesis",
        label="英雄合成",
        default_state=HeroSynthState.HERO_LIST.value,
        states=frozenset(state.value for state in HeroSynthState),
        build_machine=_build_hero_synthesis,
        build_content_machine=partial(_build_hero_synthesis, content_pixels=True),
        runner_type=HeroSynthRunner,
        # 传送奖励属于不可逆交易回执；同外观的公共奖励守卫必须让路线先核验。
        # 共享关闭控件标定中心(960,843)。
        reward_notice_guard=False,
        # 英雄合成跑完一遍列表就结束，没有「跑几遍」这件事 ⇒ 不给用户选。
        cycles_editable=False,
        navigation_plan=NavigationPlan(
            mode="hero_synthesis",
            steps=(
                # 使用布局固定的快捷菜单英雄入口，不使用账号自定义横排。
                NavigationStep(
                    "lobby", (QUICK_MENU_PAGE,), "lobby_quick_menu_button", "打开快捷菜单"
                ),
                NavigationStep(
                    QUICK_MENU_PAGE, ("hero_list",), "quick_menu_hero", "进入英雄列表"
                ),
            ),
            ready_note="英雄信息页已就绪",
        ),
        # 终点见 route_finish_points.md 表第 5 行：跑完一遍回到英雄列表，
        # 合成/传送不消耗门票类资源（周期不可改，见 cycles_editable=False）。
        # 覆盖层只登记全局守卫里会压住英雄列表的类别：本路线关掉了奖励通知守卫
        # 正是为了自己看到传送奖励层（reward_notice_guard=False 的理由见上）。
        # 合成结果 / 传送结果 / SSS 警告是路线自己的状态与页内判据，不是守卫类别。
        contract=RouteContract(
            mode="hero_synthesis",
            terminal=HeroSynthState.HERO_LIST.value,
            finish_at_home=True,
            overlays=frozenset({"reward_notice", "network"}),
            empty_states=(),
            # 本路线打开了 _REQUIRE_TRANSITION_CONTRACT，12 个同页动作也带契约。
            action_evidence="transition_contract",
        ),
    ),
    "shop_refresh": ModeSpec(
        player_result_unit="轮",
        player_result_evidence="按购买回执计算件数和分类，刷新及钻石另报。",
        name="shop_refresh",
        label="刷书签",
        default_state=ShopPhase.SCAN_TOP.value,
        states=frozenset({ShopPhase.SCAN_TOP.value}),
        build_machine=_build_shop_refresh,
        build_content_machine=partial(_build_shop_refresh, content_pixels=True),
        runner_type=ShopRefreshRunner,
        # 默认**不付费刷新**（0 次）：秘密商店自己会随时间自动刷新，每天进去扫一遍、
        # 把自动刷出来的目标商品买掉即可 —— 0 次不花天空石，所以是安全默认值。
        # ⚠️ 这也是唯一 ``min_cycles=0`` 的路线，见 ``ModeSpec.min_cycles``。
        default_cycles=0,
        min_cycles=0,
        # 开局不无脑回大厅：先看一眼是不是已经站在秘密商店页上 —— 是的话就地接管
        # （回大厅会白走一趟「大厅 → 秘密商店」导航，中间还可能被别的弹窗截住）。
        # 判据是三个锚点（商店标题 + 立即更新 + 购买按钮）同时过阈，不是「像商店」。
        # 落点**不拨状态**（phase 是内部阶段、起始恒为 SCAN_TOP），只打一个
        # ``mark_resumed_at_shop`` 记号：Runner 据此先把列表拨回顶部再开扫，
        # 免得人停在列表半截时被当成「顶部批次」。判据自带走观察器，用不到导航器。
        resume_probe=_resume_probe(
            detect_shop_resume_point,
            on_hit=lambda machine: machine.mark_resumed_at_shop(),
        ),
        # 这条路线会真花钱 ⇒ 目标商品与购买价格没在当前客户端实证过就不许实跑
        # （干跑不受影响）。闸门本体见 ``_preflight_shop_refresh``。
        preflight=_preflight_shop_refresh,
        navigation_plan=NavigationPlan(
            mode="shop_refresh",
            steps=(
                NavigationStep(
                    "lobby", ("shop_refresh",), "lobby_shop_entry", "进入秘密商店"
                ),
            ),
            ready_note="秘密商店顶部已就绪",
        ),
        # route_finish_points.md 表第 6 行：一批扫完停在商店页；本路线状态集合
        # 只有 scan_top（其余 phase 是页内阶段），金币/钻石不足也停在这一页。
        contract=RouteContract(
            mode="shop_refresh",
            terminal=ShopPhase.SCAN_TOP.value,
            finish_at_home=True,
            # 没有登记会挡住本路线的全局守卫类别。
            overlays=frozenset(),
            empty_states=(),
            # 未开基类开关：自带主循环，靠 _wait_stable / _open_and_wait
            # 等目标页稳定，不经过基类转场账本（理由见 TRANSITION_EXEMPT）。
            action_evidence="自有 _wait_stable/_open_with_retry",
        ),
    ),
    "survivor": ModeSpec(
        player_result_unit="局",
        player_result_evidence="按已结算并确认重新开始计局；不把蓝卡点击写成到账。",
        name="survivor",
        label="活动",
        default_state=SurvivorState.CARD.value,
        states=frozenset({SurvivorState.CARD.value}),
        build_machine=_build_survivor,
        runner_type=SurvivorRunner,
        # 界面默认填 3 轮，但用户可以改（这条路线没有每日上限）。
        default_cycles=3,
        # 起点是用户人工推进到的活动小游戏内部页面，不需要从大厅导航过来，
        # 出问题时也不做任何「回大厅」动作（Back 会退回活动主页那个未知状态）。
        needs_navigation=False,
        # 状态集合只登记 card：虽然小游戏内有 battle / level_up / result，
        # 但那几页归监督循环，不参与路线状态机（见 survivor.py 模块头）。
        contract=RouteContract(
            mode="survivor",
            terminal=SurvivorState.CARD.value,
            finish_at_home=False,
            finish_note="起点由用户人工推进到小游戏内部；没有导航器，出错也不做回大厅动作",
            overlays=frozenset(),
            empty_states=(),
            # 已知欠债：_observe_stable 点完不回头看，1800 秒超时是安全网不是判据。
            action_evidence="无：_observe_stable 点完不回头看（已知欠债）",
        ),
    ),
    "activity_story": ModeSpec(
        player_result_unit="段",
        player_result_evidence="按回到剧情入口确认已处理段数。",
        name="activity_story",
        label="活动剧情",
        default_state=StoryState.STAGE.value,
        # 复用主线的状态集：本路线的状态机就是 `StoryStateMachine` 的子类，
        # 独有页面（观看故事页）不占新状态 —— 它每帧靠画面现判。
        states=frozenset(state.value for state in StoryState),
        build_machine=_build_activity_story,
        build_content_machine=partial(_build_activity_story, content_pixels=True),
        runner_type=ActivityStoryRunner,
        # 「一次把本期看完」⇒ 没有「看几遍」的概念，次数不给用户选。
        # 99 只是兜底上限；真实终点是右下角按钮**不再消耗票**，那一步抛
        # `ActivityStoryCleared` 提前收工（退出码 2 = 干完了但没得干了）。
        default_cycles=99,
        cycles_editable=False,
        # 起点是用户人工停在「观看故事」页再启动：活动入口每期都会变，写死一条
        # 导航链反而是负担（与活动小游戏同一种用法）⇒ 只能单独跑，跑完也不回家。
        needs_navigation=False,
        # 每帧现判「观看故事」页；全部看完抛 ActivityStoryCleared，停在 stage。
        contract=RouteContract(
            mode="activity_story",
            terminal=StoryState.STAGE.value,
            finish_at_home=False,
            finish_note="needs_navigation=False，跑完不做回大厅动作，停在当前页",
            overlays=frozenset(),
            empty_states=(),
            # 本路线打开了 _REQUIRE_TRANSITION_CONTRACT，动作带必填来源与目标页。
            action_evidence="transition_contract",
        ),
    ),
    "blacksmith": ModeSpec(
        player_result_unit=None,
        player_result_evidence="报告实际用时和到时等有据的停止原因，不推断产量。",
        name="blacksmith",
        label="铁匠之路",
        default_state=BlacksmithState.HOME.value,
        states=frozenset(state.value for state in BlacksmithState),
        build_machine=_build_blacksmith,
        build_content_machine=partial(_build_blacksmith, content_pixels=True),
        runner_type=BlacksmithRunner,
        # 路线按运行时长跑，没有「打几轮」的概念：completed_cycles 只在整轮业务收尾时
        # 增加，本路线没有整轮终点（靠到时或人工停止收工）⇒ 给 1 并禁止编辑，
        # 各入口不问用户次数。
        default_cycles=1,
        cycles_editable=False,
        # 起点由人工停在活动主页：活动入口每期会变，写死导航链反而是负担。
        # 同时「接力」按规则自动豁免（needs_navigation=False）。
        needs_navigation=False,
        # 界面只给一个「运行时长（小时）」；空白、0、00 不限时，负数与非数字报错。
        runner_options=_blacksmith_runner_options,
        contract=RouteContract(
            mode="blacksmith",
            terminal=BlacksmithState.HOME.value,
            finish_at_home=False,
            finish_note="needs_navigation=False，起点由人工停在活动主页；跑完不做回大厅动作，留在活动内",
            overlays=frozenset({"smith_upgrade", "network"}),
            empty_states=(),
            action_evidence="transition_contract",
        ),
    ),
    "world_boss": ModeSpec(
        player_result_unit="场",
        player_result_evidence="已观察结算才记场数，入口状态不证明实际出战。",
        name="world_boss",
        label="世界首领战",
        default_state=WorldBossState.HOME.value,
        states=frozenset(state.value for state in WorldBossState),
        build_machine=_build_world_boss,
        build_content_machine=partial(_build_world_boss, content_pixels=True),
        runner_type=WorldBossRunner,
        # 每天固定 2 次（主页「剩余/上限」就是 2），用户明确要求「不要让我选择次数」。
        default_cycles=2,
        cycles_editable=False,
        # 开局不无脑回大厅：主页 / 选择辅助队伍 / 配置队伍 / 战斗结算 / 战斗级别奖励
        # 就地从那一步接着跑，停在局内则把这一局打完再说。骑士团主页这个导航链
        # 中间站也接（省掉「回大厅 → 进骑士团」两级）。
        # ⚠️ 落点必须拨状态 —— 不是为了让页面判得准（``next_action`` 每页都现判），
        # 而是为了让 ``WorldBossRunner`` 拿到 ``resumed_from``：停在局内时要靠它跳过
        # 状态机、把这一局直接交给战斗监督，不能按 Back 回大厅。
        resume_probe=_resume_probe(detect_world_boss_resume_point),
        navigation_plan=NavigationPlan(
            mode="world_boss",
            steps=(
                # 骑士团通过固定快捷菜单进入，不使用账号自定义横排。
                NavigationStep(
                    "lobby", (QUICK_MENU_PAGE,), "lobby_quick_menu_button", "打开快捷菜单"
                ),
                NavigationStep(
                    QUICK_MENU_PAGE,
                    (KNIGHTS_GUILD_HOME_PAGE,),
                    "quick_menu_knights",
                    "进入骑士团",
                ),
                NavigationStep(
                    KNIGHTS_GUILD_HOME_PAGE,
                    (WORLD_BOSS_ENTRY_PAGE,),
                    "worldboss_entry",
                    "进入世界首领战",
                ),
            ),
            resume_entries=frozenset({KNIGHTS_GUILD_HOME_PAGE, WORLD_BOSS_ENTRY_PAGE}),
            resume_action="跳过回大厅与进入骑士团",
            resume_state_done="已在世界首领战主页",
            ready_note="世界首领战主页已就绪",
        ),
        # route_finish_points.md 表第 8 行：跑满次数或今日次数用完都停主页。
        # 导航链必经骑士团主页（lobby → quick_menu → knights_home → wb_home），
        # 该页那五类全局弹窗都会把入口压住，另有进主页才弹的支援奖励层。
        contract=RouteContract(
            mode="world_boss",
            terminal=WorldBossState.HOME.value,
            finish_at_home=True,
            overlays=frozenset(
                {
                    "worldboss_support_reward",
                    "knights_signin",
                    "gift_support",
                    "gift_claim",
                    "knights_weekly_reward",
                    "knights_growth_rank",
                }
            ),
            empty_states=(),
            action_evidence="transition_contract",
        ),
    ),
    "knights_donation": ModeSpec(
        player_result_unit=None,
        player_result_evidence="报告请求支援及巡检结果，巡检不代表已捐赠。",
        name="knights_donation",
        label="骑士团捐赠",
        # 路线从骑士团主页开始（导航把画面停在那儿），第一步就是点「骑士团活动」图标。
        default_state=KnightsDonationState.GUILD_HOME.value,
        # 终态 ``FINISHED`` 不给当起始状态：它不是一页画面，是「本轮已收工」的记号。
        states=frozenset(
            state.value
            for state in KnightsDonationState
            if state is not KnightsDonationState.FINISHED
        ),
        build_machine=_build_knights_donation,
        build_content_machine=partial(_build_knights_donation, content_pixels=True),
        original_closeout_page=lambda machine, frame: machine.original_closeout_page(frame),
        runner_type=KnightsDonationRunner,
        # 骑士团支援奖励属于路线自身回执，不允许公共奖励守卫抢先关闭。
        # 同帧 reward_title 0.99999 @(960,302)、通用关闭1.0000 @(960,843)。
        # _at_reward_popup 核验回执并维护支援巡检账本。
        reward_notice_guard=False,
        # 每天跑一遍就够：请求支援一天只能发一次、红点领完就没了 ⇒ 不给用户选。
        cycles_editable=False,
        # 开局不无脑回大厅：停在骑士团主页 / 资源支援列表 / 每周任务上就地接管。
        # 三个弹窗与活动界面兜底页不接（不可逆 / 判据不排他 / 无正例），
        # 见 knights_donation._RESUMABLE_STATES 上方的理由。
        # 落点状态恒为 None（本路线每帧重判页面，不需要拨状态）；停在大厅认不出
        # （``activity_entry`` 在骑士团主页上，大厅上不成立），照旧走「回大厅 → 进骑士团」。
        resume_probe=_resume_probe(detect_knights_donation_resume_point),
        navigation_plan=NavigationPlan(
            mode="knights_donation",
            steps=(
                # 与世界首领战共用固定快捷菜单的骑士团入口。
                NavigationStep(
                    "lobby", (QUICK_MENU_PAGE,), "lobby_quick_menu_button", "打开快捷菜单"
                ),
                NavigationStep(
                    QUICK_MENU_PAGE,
                    (KNIGHTS_GUILD_HOME_PAGE,),
                    "quick_menu_knights",
                    "进入骑士团",
                ),
            ),
            resume_entries=frozenset({KNIGHTS_GUILD_HOME_PAGE}),
            resume_log_mode="骑士团捐赠",
            resume_action="跳过回大厅与进入骑士团",
            resume_state_done="已在骑士团主页",
            ready_note="骑士团主页已就绪",
        ),
        # route_finish_points.md 表第 9 行：每周任务无可领就停每周任务页。
        # 手册写明本路线关掉了「获得奖励」守卫（支援奖励层必须自己看到），
        # 骑士团主页另外四层由全局守卫处理，见 global_popups.py 各类注释。
        contract=RouteContract(
            mode="knights_donation",
            terminal="weekly_tasks",
            finish_at_home=True,
            overlays=frozenset(
                {
                    "reward_notice",
                    "knights_signin",
                    "gift_support",
                    "gift_claim",
                    "knights_weekly_reward",
                    "knights_growth_rank",
                }
            ),
            empty_states=(),
            action_evidence="transition_contract",
        ),
    ),
    "labyrinth_stone": ModeSpec(
        player_result_unit="轮",
        player_result_evidence="报告已确认购入件数及没识别未购数量。",
        name="labyrinth_stone",
        label="迷宫强化石",
        # 导航把画面停在战斗菜单（「一般」页），第一步就是点迷宫卡片。
        default_state=LabyrinthStoneState.BATTLE_MENU.value,
        states=frozenset(
            state.value
            for state in LabyrinthStoneState
            if state is not LabyrinthStoneState.FINISHED
        ),
        build_machine=_build_labyrinth_stone,
        build_content_machine=partial(_build_labyrinth_stone, content_pixels=True),
        runner_type=LabyrinthStoneRunner,
        # 迷宫采购一天一次，跑一遍就结束 ⇒ 不给用户选。
        cycles_editable=False,
        # 开局不无脑回大厅：停在战斗菜单 / 迷宫列表 / 详情页 / 准备战斗页时接着往里走，
        # 停在迷宫里 / 暂停菜单 / 放弃确认框 / 快捷菜单时接着往外走。
        # 判据与运行期同源（状态机自己的 ``observe_page``）；停在「已经进过迷宫」的那几页
        # 时 ``detect_resume_point`` 会顺手把 ``entered`` 拨对，落点状态本身恒为 None。
        resume_probe=_resume_probe(detect_labyrinth_stone_resume_point),
        navigation_plan=NavigationPlan(
            mode="labyrinth_stone",
            steps=(
                NavigationStep(
                    # 游戏保留战斗菜单页签；允许一般、赛季和其他三个落点。
                    # 其他页签必须独立识别，避免误跳过切回一般页。
                    # 反例夹具 battle_menu_third_tab_20261012.png。
                    "lobby",
                    ("battle_menu", "season_menu", "battle_other_menu"),
                    "lobby_battle",
                    "进入战斗菜单",
                ),
                # 迷宫入口只在「一般」页；从**赛季页或第三页**切回就这一步。
                #
                # ``source`` 写 ``season_menu`` 只是沿用，它**不参与等页**（``navigate``
                # 把上一跳返回的帧直接喂进来）—— 落到第三页时日志里的「页面=赛季菜单」
                # 指的是「这一步本来是为赛季页准备的」，别据此判断实际在哪一页。
                NavigationStep(
                    "season_menu",
                    ("battle_menu",),
                    "battle_general_tab",
                    "切回一般页",
                    skip_if_observed=("battle_menu",),
                    # 按 battle_general_tab 定位；赛季与其他页签底纹不同，使用两候选。
                    # 其他页单候选标定0.8185（阈0.82）；两候选中心(225±5,222±3)。
                ),
            ),
            ready_note="战斗菜单「一般」页已就绪",
        ),
        # route_finish_points.md 表第 10 行与第一节链路：放弃战斗后停在迷宫详情页，
        # 再由 return home 接手；迷宫不消耗门票，没有资源耗尽出口。
        contract=RouteContract(
            mode="labyrinth_stone",
            terminal=LabyrinthStoneState.LABYRINTH_DETAIL.value,
            finish_at_home=True,
            # docs/maintenance/labyrinth_stone.md：装备背包已满会盖住准备页，
            # 模拟器缺模板时守卫整段跳过是历史故障原因。
            overlays=frozenset({"equipment_bag_full"}),
            empty_states=(),
            action_evidence="transition_contract",
        ),
    ),
    "sanctuary": ModeSpec(
        player_result_unit=None,
        player_result_evidence="仅列领取动作后确认奖励弹窗的来源，不推断物品名或数量。",
        name="sanctuary",
        label="圣域收菜",
        # 导航把画面停在圣域主页（大厅左侧最上面那个入口进去），第一步就是点「精灵之森」。
        default_state=SanctuaryState.HOME.value,
        # 终态 ``FINISHED`` 不给当起始状态：它不是一页画面，是「本轮已收工」的记号。
        states=frozenset(
            state.value
            for state in SanctuaryState
            if state is not SanctuaryState.FINISHED
        ),
        build_machine=_build_sanctuary,
        build_content_machine=partial(_build_sanctuary, content_pixels=True),
        runner_type=SanctuaryRunner,
        # 每天跑一遍就够：圣域材料按天刷新，收完就没有可领的了 ⇒ 不给用户选。
        cycles_editable=False,
        # 开局不无脑回大厅：停在圣域主页时就地接管（并且把落点 ``entry`` 交给导航，
        # 省掉「回大厅 → 再进圣域」那一趟）；停在精灵之森页也接得住。
        # 领取完成弹窗刻意不接（它的动作只有一个「点关闭」，而回大厅路上的 ESC
        # 本来就会把它关掉）；停在大厅认不出（``forest_row`` 在大厅上不成立），
        # 照旧走「回大厅 → 进圣域」。
        # 落点状态恒为 None（本路线每帧重判页面，不需要拨状态）。
        resume_probe=_resume_probe(detect_sanctuary_resume_point),
        navigation_plan=NavigationPlan(
            mode="sanctuary",
            steps=(
                NavigationStep(
                    "lobby", (SANCTUARY_HOME_PAGE,), "lobby_sanctuary", "进入圣域"
                ),
            ),
            resume_entries=frozenset({SANCTUARY_HOME_PAGE}),
            resume_log_mode="圣域收菜",
            resume_action="跳过回大厅与进入圣域",
            resume_state_done="已在圣域主页",
            ready_note="圣域主页已就绪",
        ),
        # docs/maintenance/sanctuary.md：无可领行且照料不亮时收工，状态机那一刻在 forest。
        # 领奖弹窗是路线自己的 claim_popup 状态，不是全局守卫类别。
        contract=RouteContract(
            mode="sanctuary",
            terminal="forest",
            finish_at_home=True,
            overlays=frozenset(),
            empty_states=(),
            action_evidence="transition_contract",
        ),
    ),
    # 成就领取：平台状态见 STATUS。
    "achievement": ModeSpec(
        player_result_unit=None,
        player_result_evidence="分开表述可领取判断与已确认领取；判断不是到账。",
        name="achievement",
        label="成就领取",
        default_state=AchievementState.PAGE.value,
        # DONE 为四分类巡检结束的业务标记，不是起始页面。
        states=frozenset(
            state.value
            for state in AchievementState
            if state is not AchievementState.DONE
        ),
        build_machine=_build_achievement,
        build_content_machine=partial(_build_achievement, content_pixels=True),
        runner_type=AchievementRunner,
        # 一天领一遍就够，领完当天不会再长出来 ⇒ 不给用户选次数。
        cycles_editable=False,
        # 开局接力：停在成就页或任一弹窗上都就地接管（判据与运行期同源）。
        resume_probe=_resume_probe(detect_achievement_resume_point),
        # 导航链：大厅 →（右上角蓝四格）快捷菜单 →（第 4 排第 1 个「成就」）成就页。
        # ⚠️ 入口图标左上角挂着会变数字的橙红角标，模板**从角标下边缘起裁**
        # （与大厅那颗蓝四格同一套裁法，见 ``NavigationTemplates.achievement_entry``）。
        navigation_plan=NavigationPlan(
            mode="achievement",
            steps=(
                NavigationStep(
                    "lobby", ("quick_menu",), "lobby_quick_menu_button", "打开快捷菜单"
                ),
                NavigationStep(
                    "quick_menu", (ACHIEVEMENT_PAGE,), "achievement_entry", "进入成就"
                ),
            ),
            resume_entries=frozenset({ACHIEVEMENT_PAGE}),
            resume_action="跳过回大厅与进入成就",
            resume_state_done="已在成就页",
            ready_note="成就页已就绪",
        ),
        # 手册：每个分类确认「全部领取灰 + 没有升级按钮」后收工，停在成就页；
        # 奖励与升级弹窗由状态机先于成就页判定，不属全局守卫类别。
        contract=RouteContract(
            mode="achievement",
            terminal="page",
            finish_at_home=True,
            overlays=frozenset(),
            empty_states=(),
            action_evidence="transition_contract",
        ),
    ),
    # 宠物领养：平台及回执验收状态见 STATUS。
    "pet_adoption": ModeSpec(
        player_result_unit=None,
        player_result_evidence="显示已核对的购买状态；巡检不能证明领养或购买完成。",
        name="pet_adoption",
        label="宠物领养",
        # 导航停在宠物小屋，第一步是点底部「领养」确认当日免费额度。
        default_state=PetAdoptionState.HOUSE.value,
        # 终态 FINISHED 不是一页画面，不给当起始状态。
        states=frozenset(
            state.value
            for state in PetAdoptionState
            if state is not PetAdoptionState.FINISHED
        ),
        build_machine=_build_pet_adoption,
        build_content_machine=partial(_build_pet_adoption, content_pixels=True),
        original_closeout_page=lambda machine, frame: machine.original_closeout_page(frame),
        runner_type=PetAdoptionRunner,
        # 每天免费领养一次、商店用品按周刷新，跑一遍就够，不给用户选次数。
        cycles_editable=False,
        # 接力：停在宠物小屋 / 领养弹窗 / 宠物商店都能就地接管。
        resume_probe=_resume_probe(detect_pet_adoption_resume_point),
        # 导航链：大厅 → 快捷菜单 → 第 2 行中间「宠物小屋」。
        navigation_plan=NavigationPlan(
            mode="pet_adoption",
            steps=(
                NavigationStep(
                    "lobby", ("quick_menu",), "lobby_quick_menu_button", "打开快捷菜单"
                ),
                NavigationStep(
                    "quick_menu", (PET_HOUSE_PAGE,), "pet_house_entry", "进入宠物小屋"
                ),
            ),
            resume_entries=frozenset({PET_HOUSE_PAGE}),
            resume_action="跳过回大厅与进入宠物小屋",
            resume_state_done="已在宠物小屋",
            ready_note="宠物小屋已就绪",
        ),
        # 手册：滑到底确认三件用品都在冷却或本周已购后收工，停在商店段；
        # 今日已领完是 adopt_popup 内的判据分支，不是独立状态。
        contract=RouteContract(
            mode="pet_adoption",
            terminal="shop",
            finish_at_home=True,
            overlays=frozenset(),
            empty_states=(),
            action_evidence="transition_contract",
        ),
    ),
    # 企鹅购买：平台及实机验收状态见 STATUS。
    "penguin_purchase": ModeSpec(
        player_result_unit="轮",
        player_result_evidence="只从已确认购买结果报告企鹅数量。",
        name="penguin_purchase",
        label=PENGUIN_LABEL,
        default_state=PenguinPage.HOME.value,
        states=frozenset(
            page.value
            for page in PenguinPage
            if page not in (PenguinPage.UNKNOWN, PenguinPage.CURRENCY_SHORT)
        ),
        build_machine=_build_penguin_purchase,
        build_content_machine=partial(_build_penguin_purchase, content_pixels=True),
        original_closeout_page=lambda machine, frame: machine.original_closeout_page(frame),
        runner_type=PenguinPurchaseRunner,
        # 一轮 = 50 只，默认 10 轮 = 500 只；次数框表达的是轮数，可调整。
        default_cycles=PENGUIN_DEFAULT_CYCLES,
        cycles_editable=True,
        # 接力只落在不会扣费的圣域主页 / 精灵之森 / 成长祭坛。
        resume_probe=_resume_probe(detect_penguin_purchase_resume_point),
        # 前半段完全沿用圣域收菜的导航链：大厅 → 圣域主页。
        navigation_plan=NavigationPlan(
            mode="penguin_purchase",
            steps=(
                NavigationStep(
                    "lobby", (SANCTUARY_HOME_PAGE,), "lobby_sanctuary", "进入圣域"
                ),
            ),
            resume_entries=frozenset({SANCTUARY_HOME_PAGE}),
            resume_log_mode=PENGUIN_LABEL,
            resume_action="跳过回大厅与进入圣域",
            resume_state_done="已在圣域主页",
            ready_note="圣域主页已就绪",
        ),
        # 每轮在「企鹅成长完成」弹窗关掉、画面回到成长祭坛后才提交；
        # 红叶不足的 CURRENCY_SHORT 不是状态，收工由基类回大厅。
        contract=RouteContract(
            mode="penguin_purchase",
            terminal="成长祭坛",
            finish_at_home=True,
            overlays=frozenset(),
            empty_states=(),
            action_evidence="transition_contract",
        ),
    ),
    # 装备制作：平台及实机验收状态见 STATUS。
    "craft_equipment": ModeSpec(
        player_result_unit="轮",
        player_result_evidence="报告已确认制作件数；选择的整理方式不等于已完成整理。",
        name="craft_equipment",
        label="装备制作",
        default_state=CraftPage.HOME.value,
        states=frozenset(
            page.value for page in CraftPage if page is not CraftPage.UNKNOWN
        ),
        build_machine=_build_craft_equipment,
        build_content_machine=partial(_build_craft_equipment, content_pixels=True),
        original_closeout_page=lambda machine, frame: machine.original_closeout_page(frame),
        runner_type=CraftEquipmentRunner,
        # 一轮 = 10 件，默认 20 轮 = 200 件；次数框表达的是轮数，可调整。
        default_cycles=CRAFT_DEFAULT_CYCLES,
        cycles_editable=True,
        # 接力只落在不会扣材料的制作页（未选部位 / 已选部位）。
        resume_probe=_resume_probe(detect_craft_equipment_resume_point),
        # 讨伐 / 部位 / 整理方式从路线可选项来。
        runner_options=_craft_equipment_runner_options,
        # 导航链：大厅 →（右上角蓝四格）快捷菜单 →（第 3 行第 3 列）钢铁工坊。
        navigation_plan=NavigationPlan(
            mode="craft_equipment",
            steps=(
                NavigationStep(
                    "lobby", (QUICK_MENU_PAGE,), "lobby_quick_menu_button", "打开快捷菜单"
                ),
                NavigationStep(
                    QUICK_MENU_PAGE,
                    (CRAFT_HOME_PAGE,),
                    "craft_workshop_entry",
                    "进入钢铁工坊",
                ),
            ),
            resume_entries=frozenset({CRAFT_HOME_PAGE}),
            resume_action="跳过回大厅与进入钢铁工坊",
            resume_state_done="已在制作装备页",
            ready_note="制作装备页已就绪",
        ),
        # 默认 tidy=none 时在制作结果页提交轮次并收工；整理模式落结果页整理态。
        # 手册明确「装备背包已满」走全局守卫通道，属本路线的覆盖层。
        contract=RouteContract(
            mode="craft_equipment",
            terminal=CraftPage.RESULT.value,
            finish_at_home=True,
            overlays=frozenset({"equipment_bag_full"}),
            empty_states=(),
            action_evidence="transition_contract",
        ),
    ),
    # 主线补星当前暂缓；平台范围与恢复条件见 STATUS/TODO。
    "story_star": ModeSpec(
        player_result_unit=None,
        player_result_evidence="当前只能说明处理或巡检，不把轮次解释为获得的星数。",
        name="story_star",
        label="主线补星",
        default_state=StoryStarState.EPISODE.value,
        # 终态 DONE 不是一页画面（是「6 个 Episode 都扫完了」的记号），不给当起始状态。
        states=frozenset(
            state.value
            for state in StoryStarState
            if state is not StoryStarState.DONE
        ),
        build_machine=_build_story_star,
        runner_type=StoryStarRunner,
        # 一次运行 = 把 6 个 Episode 扫一遍，不是「打 N 关」⇒ 不给次数。
        cycles_editable=False,
        # 开局接力：只接篇章面板 / 小节列表两页（判据与运行期同源）。
        # 准备 / 结算页刻意不接：认不出属于哪个 Episode，接着打会越过补星范围。
        resume_probe=_resume_probe(detect_story_star_resume_point),
        # 导航链与主线**同一条**：两条路线进的是同一个关卡列表页。
        navigation_plan=NavigationPlan(
            mode="story_star",
            steps=(
                NavigationStep(
                    "lobby", (STORY_STAR_ENTRY_PAGE,), "lobby_story", "进入主线"
                ),
            ),
            resume_entries=frozenset({STORY_STAR_ENTRY_PAGE}),
            resume_log_mode="主线补星",
            resume_action="跳过回大厅与进入主线",
            resume_state_done="已在关卡列表",
            ready_note="关卡列表已就绪",
        ),
        # 六章扫完时停在篇章面板（episode）；DONE 是收工记号，不是页面。
        # 体力弹窗走共用的 stamina 两段式判据，不属全局守卫类别。
        contract=RouteContract(
            mode="story_star",
            terminal="episode",
            finish_at_home=True,
            overlays=frozenset(),
            empty_states=(),
            action_evidence="transition_contract",
        ),
    ),
    "community": ModeSpec(
        player_result_unit=None,
        player_result_evidence="只报已观察签到和页面完成状态，不推断本次兑换数量。",
        name="community",
        label="社区签到",
        # 导航把画面停在**横屏的**网页活动列表；第一步就是点「游戏社区」——
        # 点完模拟器整块转成竖屏，之后由 `core/portrait.py` 那条 adb 链路接管。
        # 所以「起始状态」有一半是横屏的（WEB_ENTRY 就是那一半）。
        default_state=CommunityState.WEB_ENTRY.value,
        # 终态 `DONE` 不给当起始状态：它不是一页画面，是「本轮已收工」的记号。
        states=frozenset(
            state.value
            for state in CommunityState
            if state is not CommunityState.DONE
        ),
        build_machine=build_community_machine,
        build_content_machine=partial(build_community_machine, content_pixels=True),
        runner_type=CommunityRunner,
        # 每天跑一遍就够：三条任务与兑换清单都是按天刷新的 ⇒ 不给用户选次数。
        cycles_editable=False,
        # ⚠️ 竖屏段要用的真机数据还没采齐 ⇒ **拦住实跑**（干跑照常）。
        # 理由与「PC 后端被收起来」同源：缺数据时状态机一定会抛「缺数据」，
        # 让用户一键选中一次**必然失败**的运行，失败原因还像程序坏了。
        preflight=_preflight_community,
            navigation_plan=NavigationPlan(
                mode="community",
                steps=(
                    # 活动页保留上次选中状态；未选中及已选中均为有效导航出口。
                    # 此跳从大厅出发，不能用 skip_if_observed 代替目标页声明。
                    NavigationStep(
                        "lobby",
                        ("activity_menu", "activity_web_promo"),
                        "lobby_activity",
                        "进入活动",
                    ),
                    # 先扫描到活动列顶部，再按「网页活动入口」分组定位更多精彩活动。
                    # 选中态有白字锚点；灰字无法匹配时用分组标题下第一行的结构补救。
                    NavigationStep(
                        "activity_menu",
                        ("activity_web_promo",),
                        "activity_more",
                        "选中更多精彩活动",
                        # 已经停在推广态（那一行是选中态）⇒ 不要再点：
                        # 再点一下会把选中**取消**掉。
                        skip_if_observed=("activity_web_promo",),
                        scroll_before_retry="activity_column",
                    ),
                    NavigationStep(
                        "activity_web_promo",
                        ("web_activity_list",),
                        "web_activity_gate",
                        "打开网页活动列表",
                        skip_if_observed=("web_activity_list",),
                    # 选中更多精彩活动后按固定入口坐标(1722,985)点击；
                    # 按钮光球遮字使分数可降至0.7282（阈0.82），两页位置标定0.9673。
                    # 必须验收 web_activity_list，未出现则按预算重试并失败留证。
                        fixed_point=(1722, 985),
                    ),
                ),
                ready_note=(
                    "网页活动列表已就绪（点「游戏社区」进竖屏，之后横屏通道认不出这页）"
                ),
            ),
        # 状态机自己的最后一站是 CLOSING（已点退出、等转回横屏），
        # 转回那一帧才 _finish；真正的「大厅首页」由基类收尾抵达，不在 states 里。
        # 手册区分三种网络失败，其中 WebView 网络错误长条归全局守卫的 web_network_error。
        contract=RouteContract(
            mode="community",
            terminal=CommunityState.CLOSING.value,
            finish_at_home=True,
            overlays=frozenset({"web_network_error"}),
            # 积分不够是 RedeemBudgetExhausted 正常退出，不占状态。
            empty_states=(),
            action_evidence="transition_contract",
        ),
    ),
}

# 六条消耗体力的路线：把「是否使用生命之叶 / 用几片」挂到执行层。
# 统一在这里补挂，避免在 MODE_SPECS 里逐条抄同一段翻译函数。
for _stamina_mode in (
    "story",
    "story_star",
    "repeat",
    "world_boss",
    "side_story",
    "tower",
):
    MODE_SPECS[_stamina_mode] = replace(
        MODE_SPECS[_stamina_mode],
        runner_options=_stamina_runner_options(_stamina_mode),
    )

# 刷书签：友情点数买不买、买几个交给使用者；誓约与神秘固定购入。
MODE_SPECS["shop_refresh"] = replace(
    MODE_SPECS["shop_refresh"],
    runner_options=_shop_refresh_runner_options,
)

# 迷宫：友情点数买不买交给使用者；强化石与两类书签固定购入。
MODE_SPECS["labyrinth_stone"] = replace(
    MODE_SPECS["labyrinth_stone"],
    runner_options=_labyrinth_runner_options,
)

# 社区签到：兑换行动力与两类强化石各自独立开关。
MODE_SPECS["community"] = replace(
    MODE_SPECS["community"],
    runner_options=_community_runner_options,
)

# 宠物领养：一般饲料与宠物玩具各自独立开关，默认都不买。
MODE_SPECS["pet_adoption"] = replace(
    MODE_SPECS["pet_adoption"],
    runner_options=_pet_adoption_runner_options,
)

# 中文名的**唯一来源**。``main`` / ``navigation`` 直接用它；桌面助手的
# 菜单与面板也从这里取（见 ``desktop/catalog.py``）。⚠️ 别在别处再抄一份名字表 —— 抄了就会漂移，
# 因为没有任何机制会告诉你「另一处的名字没跟着改」。
MODE_LABELS = {name: spec.label for name, spec in MODE_SPECS.items()}


def get_mode(name: str) -> ModeSpec:
    return MODE_SPECS[name]


def _assert_resume_declared() -> None:
    """加载期自查：每条有导航的路线都必须对「接力」表态。

    两种合法表态，二选一，**不能两边都写、也不能两边都不写**：

    - 挂 ``resume_probe``（能接力）；
    - 进 ``RESUME_EXEMPT`` 并写明理由（不做接力）。

    只查结构，不跑判据 —— 判据准不准要靠拿真夹具跑一遍（
    ``tests/test_resume_contracts.py``），代码里看不出来。
    """
    for name, spec in MODE_SPECS.items():
        if not spec.needs_navigation:
            continue
        has_probe = spec.resume_probe is not None
        exempt = name in RESUME_EXEMPT
        if has_probe and exempt:
            raise RuntimeError(
                f"路线 {name} 既挂了接力探针、又躺在 RESUME_EXEMPT 里；"
                "两边只能写一边（挂了探针就把豁免那条划掉）。"
            )
        if not has_probe and not exempt:
            raise RuntimeError(
                f"路线 {name} 既没有 resume_probe，也不在 RESUME_EXEMPT 里。"
                "要么挂接力探针，要么在 RESUME_EXEMPT 里写明为什么不做接力；"
                "规矩见 docs/TRANSITION_CONTRACTS.md「接力契约」。"
            )


# 结论门槛：动作和终止结论均不得以单帧未知或单帧判定直接放行。
# ModeRunnerBase.run 原样继承时自动满足结构声明，覆写及其他执行器须显式声明。
CONCLUSION_GATE_DECLARATION = {
    "arena": (
        "继承**事务型主循环基类** ``TransactionalRunnerBase``，但**保留自己的 "
        "``run()``**（循环策略与远征不同，见 ``arena.ArenaRunner`` 的类 docstring）。"
        "``ConclusionGate`` 接在它自己的 ``run()`` 里：``preview`` 抛出的终止性结论"
        "先过门槛、两帧一致才允许按结论处理。覆盖见 "
        "``tests/test_conclusion_gate.py::ArenaLoopConclusionTests``。"
    ),
    "expedition": (
        "继承**事务型主循环基类** ``TransactionalRunnerBase``（不是 ``ModeRunnerBase``）。"
        "``ConclusionGate`` 接在基类 ``run()`` 里：``preview`` 抛出的终止性结论先过门槛、"
        "两帧一致才允许按结论处理。覆盖见 "
        "``tests/test_conclusion_gate.py::ExpeditionLoopConclusionTests``。"
    ),
    "tower": (
        "与 ``expedition`` 同族：继承**事务型主循环基类** ``TransactionalRunnerBase``"
        "（不是 ``ModeRunnerBase``）。``ConclusionGate`` 接在基类 ``run()`` 里："
        "``preview`` 抛出的终止性结论先过门槛、两帧一致才允许按结论处理。"
        "⚠️ 月塔的终止性结论目前只有一条 —— 打满 25 层（``FloorsConquered``）；"
        "「体力不足」是**资源耗尽**通道（``StaminaExhausted``，退出码 2），"
        "不经过这道门槛。"
    ),
    "story": (
        "重写 ``run()`` 只处理「接力落在局内」的战后监督（``resumed_from``），"
        "随后转调 ``super().run()`` —— 主循环与结论门槛仍在 ``ModeRunnerBase``。"
    ),
    "side_story": (
        "继承 ``StoryRunner`` 的 ``run()``：同样只处理局内接力，随后转调 "
        "``super().run()`` —— 主循环与结论门槛仍在 ``ModeRunnerBase``。"
    ),
    "activity_story": (
        "重写 ``run()`` 只在正常收工时补一张诊断帧，随后转调 ``super().run()`` —— "
        "主循环与结论门槛仍在 ``ModeRunnerBase``。"
    ),
    "world_boss": (
        "重写 ``run()`` 只处理「接力落在局内」的战后监督（``resumed_from``），"
        "随后转调 ``super().run()`` —— 主循环与结论门槛仍在 ``ModeRunnerBase``。"
    ),
    "penguin_purchase": (
        "重写 ``run()`` 只把界面次数同步给状态机，随后转调 ``super().run()`` —— "
        "主循环与结论门槛仍在 ``ModeRunnerBase``。"
    ),
    "craft_equipment": (
        "重写 ``run()`` 只把界面轮数同步给状态机，随后转调 ``super().run()`` —— "
        "主循环与结论门槛仍在 ``ModeRunnerBase``。"
    ),
    "labyrinth_stone": (
        "重写 ``run()`` 只把「购买已提交、同行配额未核对到」转成 ``PurchaseReceiptUnclear`` "
        "对账现场，随后转调 ``super().run()`` —— 主循环与结论门槛仍在 ``ModeRunnerBase``。"
    ),
    "pet_adoption": (
        "重写 ``run()`` 只把「购买已提交、同行配额未核对到」转成 ``PurchaseReceiptUnclear`` "
        "对账现场，随后转调 ``super().run()`` —— 主循环与结论门槛仍在 ``ModeRunnerBase``。"
    ),
    "community": (
        "重写 ``run()`` 只接竖屏通道与失败兜底，主循环仍转调 ``super().run()`` —— "
        "结论门槛仍在 ``ModeRunnerBase``。"
    ),
    "shop_refresh": (
        "不是「每帧下一结论」的形态：全程靠 ``_wait_stable`` / ``_observe_stable`` "
        "先等画面稳定再判定，认不出也只有**超时之后**才失败，不存在单帧收工。"
    ),
    "survivor": (
        "同上：靠 ``_observe_stable(page, timeout)`` 验收，``_failure`` 全部发生在"
        "「页面已稳定确认」或「超时」之后，不存在单帧收工。"
    ),
}


def _base_conclusion_gate_protected(runner_type: type) -> bool:
    """只有原样继承 ModeRunnerBase.run 才自动获得结论门槛声明。

    覆写主循环须显式声明保障机制；运行时另检查稳定确认是否实际执行。
    """

    return (
        issubclass(runner_type, ModeRunnerBase)
        and runner_type.run is ModeRunnerBase.run
    )


def _assert_conclusion_gate_declared() -> None:
    """加载期自查：每条路线都必须对「不一帧下结论」表态。

    两种合法表态，二选一，**不能两边都写、也不能两边都不写**：

    - 走 ``ModeRunnerBase`` 主循环、且门槛没被自己绕过去（见
      ``_base_conclusion_gate_protected``）；
    - 进 ``CONCLUSION_GATE_DECLARATION`` 并写明「自己靠什么保证」。

    与 ``_assert_transition_stance_declared`` 是同一类护栏的两半：那个管「点了
    之后有没有回头看」，这个管「下结论之前有没有看够两帧」。
    """
    for name, spec in MODE_SPECS.items():
        runner_type = spec.runner_type
        guarded = _base_conclusion_gate_protected(runner_type)
        declared = name in CONCLUSION_GATE_DECLARATION
        if guarded and declared:
            raise RuntimeError(
                f"路线 {name} 走基类主循环、门槛已经生效，却又躺在 "
                "CONCLUSION_GATE_DECLARATION 里；两边只能写一边（走基类就把登记划掉）。"
            )
        if not guarded and not declared:
            raise RuntimeError(
                f"路线 {name} 既不在基类门槛的保护下、也没登记自己的结论门槛。"
                "要么别重写 run()/_stable_next_action（让基类的 ConclusionGate 生效），"
                "要么在 CONCLUSION_GATE_DECLARATION 里写清「自己靠什么保证不一帧下结论」；"
                "规矩见 docs/TRANSITION_CONTRACTS.md「结论门槛（全局强制）」。"
            )


def _assert_transition_stance_declared() -> None:
    """校验转场强制开关与 TRANSITION_EXEMPT 二选一。

    只有 ModeRunnerBase 主循环读取该开关；其他执行器的验收机制由各自声明。
    此处只检查声明结构，实际行为见各路线回归。
    """
    for name, spec in MODE_SPECS.items():
        enforced = (
            getattr(spec.runner_type, "_REQUIRE_TRANSITION_CONTRACT", False) is True
        )
        exempt = name in TRANSITION_EXEMPT
        if enforced and exempt:
            raise RuntimeError(
                f"路线 {name} 既打开了转场强制开关、又躺在 TRANSITION_EXEMPT 里；"
                "两边只能写一边（打开了就把豁免那条划掉）。"
            )
        if not enforced and not exempt:
            raise RuntimeError(
                f"路线 {name} 既没有打开 _REQUIRE_TRANSITION_CONTRACT，"
                "也不在 TRANSITION_EXEMPT 里。要么打开开关（此后每个动作必须带 "
                "source_page + target_pages / in_page_evidence），要么在 "
                "TRANSITION_EXEMPT 里写清「用自己的什么机制验收」；"
                "规矩见 docs/TRANSITION_CONTRACTS.md。"
            )

def _assert_navigation_declared() -> None:
    """需要导航的路线必须声明 navigation_plan；无需导航的路线必须留空。"""
    for name, spec in MODE_SPECS.items():
        plan = spec.navigation_plan
        if not spec.needs_navigation:
            if plan is not None:
                raise RuntimeError(
                    f"路线 {name} 声明了 navigation_plan，却 needs_navigation=False；"
                    "不需要导航的路线不该挂计划（它连回大厅那条路都没有）。"
                )
            continue
        if plan is None:
            raise RuntimeError(
                f"路线 {name} 需要导航，却没有 navigation_plan。"
                "在 modes.MODE_SPECS 的注册项里补一份 NavigationPlan（字段语义见 "
                "navigation_plan 模块 docstring），或把 needs_navigation 显式设成 False "
                "并写明理由。"
            )
        if plan.mode != name:
            raise RuntimeError(
                f"路线 {name} 的 navigation_plan.mode 是 {plan.mode!r}，对不上；"
                "抄注册行最容易漏改的就是它。"
            )


def _assert_route_contract_declared() -> None:
    """加载期自查：每条路线都必须对「路线级最低声明」表态。

    三种合法形态：

    - 写了 ``contract``（五项声明齐备且与代码对得上）；
    - 机制建立前就在 ``CONTRACT_BACKLOG`` 里的老路线（欠债公开可查）；
    - 新路线**没有**第三种形态 —— 不写契约、想进欠债名单都会在 import 阶段报错。

    ⚠️ 与另三套表态一样只查结构：终态、覆盖层、空态、回执的交叉校验交给
    ``validate_contract``，判据准不准仍是第二阶段逐条实机的事。
    """
    for name in CONTRACT_BACKLOG:
        if name not in MODE_SPECS:
            raise RuntimeError(
                f"CONTRACT_BACKLOG 里的 {name} 已经不在 MODE_SPECS 了；"
                "名单只减不增，过期条目请直接删掉。"
            )

    for name, spec in MODE_SPECS.items():
        contract = spec.contract
        owed = name in CONTRACT_BACKLOG
        if contract is None:
            if owed:
                continue
            raise RuntimeError(
                f"路线 {name} 既没有 contract，也不在 CONTRACT_BACKLOG 里。"
                "在 MODE_SPECS 注册项补一份 RouteContract：terminal / finish_at_home / "
                "overlays / empty_states / action_evidence（finish_at_home=False 时还要 "
                "finish_note）；规矩见 docs/ROUTE_CONTRACT.md。"
            )
        if owed:
            raise RuntimeError(
                f"路线 {name} 既写了 contract、又躺在 CONTRACT_BACKLOG 里；"
                "两边只能写一边（补了契约就把欠债那条划掉）。"
            )
        if contract.mode != name:
            raise RuntimeError(
                f"路线 {name} 的 contract.mode 是 {contract.mode!r}，对不上注册名；"
                "抄契约最容易漏改的就是它。"
            )
        problems = validate_contract(contract, spec.states, transition_exempt=TRANSITION_EXEMPT)
        if problems:
            raise RuntimeError(
                f"路线 {name} 的 contract 声明与代码对不上：{'；'.join(problems)}。"
                "规矩见 docs/ROUTE_CONTRACT.md。"
            )


# PC_ONLY_ROUTES 表示模拟器侧缺少该路线资源，供编排和界面选择阶段使用。
# 当前路线的开放与实际验收另以 catalog、STATUS 和 TODO 为准。
PC_ONLY_ROUTES: frozenset[str] = frozenset({"story_star"})

# OFFLINE_ROUTES：已下线路线。任务中心、命令行模式选项与现状页不再展示，也不进入打包模板自检；
# 实现、回归与维护手册保留，恢复上线时从此集合移除并重新验收入口与业务闭环。
OFFLINE_ROUTES: frozenset[str] = frozenset({"survivor", "story_star"})


def _assert_player_results_declared() -> None:
    """拒绝漏写结果语义的路线；None 表示有意隐藏内部轮次。"""
    for name, spec in MODE_SPECS.items():
        if spec.player_result_unit not in {None, "轮", "关", "场", "层", "段", "局"}:
            raise RuntimeError(f"路线 {name} 未声明有效的 player_result_unit")
        if not spec.player_result_evidence.strip():
            raise RuntimeError(f"路线 {name} 未声明 player_result_evidence")


def _run_load_time_checks() -> None:
    """加载时执行路线导航、接力、转场、结论及最低契约的结构检查。"""
    _assert_navigation_declared()
    _assert_resume_declared()
    _assert_transition_stance_declared()
    _assert_conclusion_gate_declared()
    _assert_route_contract_declared()
    _assert_player_results_declared()


_run_load_time_checks()

