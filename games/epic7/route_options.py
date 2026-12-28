"""路线选项由界面、会话存档与运行参数共同使用。

key 为执行参数名，缺字段按 default 清洗。固定业务规则或资源单价由业务层定义，
不作为用户可调参数；说明写在 note。
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Mapping


# 名单类选项的长度上限。354 名英雄全勾是「不筛选」，没有意义；
# 封顶同时也防止存档被写成几千项。
ROSTER_MAX = 60

# 用户可设置的业务次数/数量统一上限；游戏固定额度、运行时长及重试不适用。
CUSTOM_COUNT_MAX = 9999


@dataclass(frozen=True)
class RouteOption:
    key: str
    label: str
    kind: str
    default: Any
    note: str = ""
    choices: tuple[tuple[str, str], ...] = ()
    minimum: int = 0
    maximum: int = 0
    depends_on: tuple[str, str] | None = None
    # 界面可见条件：只有另一个选项等于指定值时才显示这一行。
    # 只影响界面呈现，不参与 clean() 的取值清洗 —— 隐藏时保留用户上次的选择，
    # 切回去还是原来的设置。
    visible_when: tuple[str, str] | None = None
    # 界面禁用条件：另一个选项不等于指定值时整行置灰，但保留已保存取值。
    # 与 depends_on 不同，这里不参与 clean()，切换回来仍然是原设置。
    disabled_when: tuple[str, str] | None = None
    # 设置弹窗里的分段标题；空串表示紧跟上一段。
    group: str = ""


_STAMINA_OPTIONS = (
    RouteOption(
        key="stamina_enabled",
        label="使用生命之叶",
        kind="choice",
        default="yes",
        note="体力不足时，自动使用生命之叶补充体力。",
        choices=(("yes", "使用"), ("no", "不使用")),
    ),
    RouteOption(
        key="stamina_limit",
        label="生命之叶使用上限",
        kind="count",
        default=0,
        minimum=0,
        maximum=CUSTOM_COUNT_MAX,
        note="本次任务最多使用的生命之叶数量；0 表示不限。",
        depends_on=("stamina_enabled", "yes"),
    ),
)


ROUTE_OPTIONS: dict[str, tuple[RouteOption, ...]] = {
    "arena": (
        # 按基础、玩家对战偏好、资源分组；NPC 对战仍保留资源选项。
        RouteOption(
            key="weekly_reward",
            label="周结算奖励",
            kind="choice",
            default="diamond",
            note="每周竞技场结算时自动选择的奖励。",
            choices=(
                ("diamond", "钻石"),
                ("mystic", "神秘书签"),
            ),
            group="基础设置",
        ),
        RouteOption(
            key="opponent_source",
            label="对战类型",
            kind="choice",
            default="player",
            note="玩家对战不可挑战时，将自动切换为 NPC 对战。",
            choices=(
                ("player", "玩家对战"),
                ("npc", "NPC 对战"),
            ),
            group="基础设置",
        ),
        RouteOption(
            key="quick_battle",
            label="快速战斗",
            kind="choice",
            default="no",
            note="开启后优先使用快速战斗；关闭时使用普通战斗。不会使用钻石购买快速战斗次数。",
            choices=(("yes", "使用"), ("no", "不使用")),
            group="基础设置",
        ),
        RouteOption(
            key="opponent_preference",
            label="积分偏好",
            kind="choice",
            default="none",
            note="优先挑战积分较高或较低的对手。",
            disabled_when=("opponent_source", "player"),
            choices=(
                ("none", "不指定"),
                ("highest", "优先最高积分"),
                ("lowest", "优先最低积分"),
            ),
            group="玩家对战偏好",
        ),
        RouteOption(
            key="hero_blacklist",
            label="英雄避战名单",
            kind="roster",
            default=(),
            note="跳过包含指定英雄的对手队伍。",
            disabled_when=("opponent_source", "player"),
            group="玩家对战偏好",
        ),
        RouteOption(
            key="hero_whitelist",
            label="英雄优先名单",
            kind="roster",
            default=(),
            note="优先挑战包含指定英雄的对手队伍；未遇到时仍会正常选择对手。同一英雄不能同时加入两份名单。",
            disabled_when=("opponent_source", "player"),
            group="玩家对战偏好",
        ),
        RouteOption(
            key="hero_list_conflict",
            label="名单冲突处理",
            kind="choice",
            default="blacklist",
            note="对手同时包含避战和优先名单中的英雄时，按照此规则处理。",
            disabled_when=("opponent_source", "player"),
            choices=(
                ("blacklist", "优先避战"),
                ("whitelist", "优先挑战"),
            ),
            group="玩家对战偏好",
        ),
        RouteOption(
            key="refresh_mode",
            label="对手刷新方式",
            kind="choice",
            default="free",
            note="刷新对手会中断连胜。金币刷新按设置的次数上限执行。",
            choices=(
                ("free", "仅免费刷新"),
                ("gold", "允许金币刷新"),
            ),
            group="资源设置",
        ),
        RouteOption(
            key="max_gold_refreshes",
            label="金币刷新次数上限",
            kind="count",
            default=0,
            minimum=0,
            maximum=30,
            note="本次任务最多使用金币刷新的次数；0 表示不额外消费。",
            depends_on=("refresh_mode", "gold"),
            group="资源设置",
        ),
        RouteOption(
            key="ticket_mode",
            label="旗帜补充方式",
            kind="choice",
            default="friendship",
            note="天空石购旗已停用；旧设置在缺少旗帜时停止，可改为仅友情点购买。",
            choices=(
                ("friendship", "仅友情点购买"),
                ("skystone", "旧设置已停用（缺旗时停止）"),
            ),
            group="资源设置",
        ),
        RouteOption(
            key="max_skystone_purchases",
            label="天空石购买次数上限",
            kind="count",
            default=0,
            minimum=0,
            maximum=10,
            note="本次任务最多使用天空石购买旗帜的次数；0 表示不额外消费。",
            depends_on=("ticket_mode", "skystone"),
            group="资源设置",
        ),
    ),
    # 主线向后推进，重复同一副本由 repeat 路线负责。
    "story": _STAMINA_OPTIONS,
    "repeat": _STAMINA_OPTIONS,
    "world_boss": _STAMINA_OPTIONS,
    "side_story": _STAMINA_OPTIONS,
    "shop_refresh": (
        RouteOption(
            key="friendship_enabled",
            label="购买友情点数",
            kind="choice",
            default="yes",
            note="商店出现友情点数时自动购买。誓约书签和神秘书签默认购买。",
            choices=(("yes", "购买"), ("no", "不购买")),
        ),
        RouteOption(
            key="friendship_limit",
            label="友情点数购买上限",
            kind="count",
            default=10,
            minimum=0,
            maximum=CUSTOM_COUNT_MAX,
            note="整次任务累计购买的友情点数商品数量，包括刷新前后的商品；0 表示不购买。",
            depends_on=("friendship_enabled", "yes"),
        ),
    ),
    "labyrinth_stone": (
        RouteOption(
            key="buy_friendship",
            label="购买友情点数",
            kind="choice",
            default="yes",
            note="流浪商人出售友情点数时自动购买。强化石、誓约书签及神秘书签默认购买。",
            choices=(("yes", "购买"), ("no", "不购买")),
        ),
    ),
    "community": (
        RouteOption(
            key="redeem_energy",
            label="兑换行动力",
            kind="choice",
            default="yes",
            note="自动兑换每日可兑换的行动力。",
            choices=(("yes", "兑换"), ("no", "不兑换")),
        ),
        RouteOption(
            key="redeem_stone",
            label="兑换强化石",
            kind="choice",
            default="yes",
            note="自动兑换装备强化石及饰品强化石。",
            choices=(("yes", "兑换"), ("no", "不兑换")),
        ),
    ),
    "tower": _STAMINA_OPTIONS,
    "daily_shop": (
        RouteOption(
            key="buy_energy", label="花100友情点购买40点行动力",
            kind="choice", default="no",
            note="每日最多购买一次，行动力已满也会购买。",
            choices=(("yes", "购买"), ("no", "不购买")),
        ),
    ),
    "pet_adoption": (
        RouteOption(
            key="buy_food",
            label="购买一般饲料",
            kind="choice",
            default="no",
            note="宠物商店中的一般饲料可购买时自动购买。",
            choices=(("yes", "购买"), ("no", "不购买")),
        ),
        RouteOption(
            key="buy_toys",
            label="购买宠物玩具",
            kind="choice",
            default="no",
            note="自动购买商店中可购买的两种宠物玩具。",
            choices=(("yes", "购买"), ("no", "不购买")),
        ),
    ),
    "blacksmith": (
        RouteOption(
            key="hours",
            label="运行时长（小时）",
            kind="count",
            default=0,
            minimum=0,
            maximum=99,
            note="留空或填 0 表示不限时，到时留在活动内。",
        ),
    ),
    # 装备制作每次只执行一个讨伐类型与部位组合。
    "craft_equipment": (
        RouteOption(
            key="hunt",
            label="讨伐类型",
            kind="choice",
            default="dragon",
            note="选择制作装备所使用的讨伐材料。",
            choices=(
                ("dragon", "双足飞龙（龙讨伐）"),
                ("golem", "魔像（木讨伐）"),
                ("banshee", "报丧妖（水讨伐）"),
                ("azimanak", "阿吉玛纳克（暗讨伐）"),
                ("caides", "卡戴斯（光讨伐）"),
            ),
        ),
        RouteOption(
            key="slot",
            label="装备部位",
            kind="choice",
            default="weapon",
            note="选择本次需要制作的装备部位。",
            choices=(
                ("weapon", "武器"),
                ("helmet", "头盔"),
                ("armor", "铠甲"),
                ("necklace", "项链"),
                ("ring", "戒指"),
                ("boots", "鞋子"),
            ),
        ),
        RouteOption(
            key="tidy",
            label="制作后整理",
            kind="choice",
            default="none",
            note="选择每批装备制作完成后的处理方式。",
            choices=(
                ("none", "不整理"),
                ("sell", "出售"),
                ("extract", "萃取"),
            ),
        ),
    ),
}


def options_for(mode: str) -> tuple[RouteOption, ...]:
    return ROUTE_OPTIONS.get(mode, ())


def options_for_ui(mode: str, values: Mapping[str, Any]) -> tuple[RouteOption, ...]:
    """只展示在用选项；旧购旗设置保留明确切换到友情点的入口。"""
    options = options_for(mode)
    if mode != "arena":
        return options
    return tuple(
        option for option in options
        if option.key != "max_skystone_purchases"
        and (option.key != "ticket_mode" or values.get("ticket_mode") == "skystone")
    )


def defaults_for(mode: str) -> dict[str, Any]:
    return {option.key: option.default for option in options_for(mode)}


def clean(mode: str, raw: object) -> dict[str, Any]:
    """按声明清洗：未知键丢弃，非法值退回默认，依赖未满足时数值归零。"""
    values = defaults_for(mode)
    if not isinstance(raw, Mapping):
        return values
    for option in options_for(mode):
        value = raw.get(option.key, option.default)
        if option.kind == "choice":
            if value not in {choice[0] for choice in option.choices}:
                continue
        elif option.kind == "roster":
            value = _clean_roster(value)
        else:
            if isinstance(value, bool) or not isinstance(value, int):
                continue
            value = max(option.minimum, min(option.maximum, value))
        values[option.key] = value
    for option in options_for(mode):
        if option.depends_on and values.get(option.depends_on[0]) != option.depends_on[1]:
            values[option.key] = option.default
    if mode == "arena":
        # 历史天空石模式仍保留停止语义，不自动切换资源，也不再提供购旗预算。
        values["max_skystone_purchases"] = 0
    return values


def _clean_roster(value: object) -> tuple[str, ...]:
    """名单清洗：只留非空字符串，去重保序，长度封顶。

    ⚠️ 这里**不校验英雄是否存在** —— 校验要读图鉴库（几百张图），放在清洗里会让
    每次读存档都扫一遍盘。缺图由 ``HeroMatcher`` 自己报（``missing_names``），
    并且如实写进日志：「点名了却认不出」比「悄悄少认一个」严重得多。
    """
    if isinstance(value, str):
        value = [value]
    if not isinstance(value, (list, tuple)):
        return ()
    seen: list[str] = []
    for item in value:
        if not isinstance(item, str):
            continue
        name = item.strip()
        if not name or name in seen:
            continue
        seen.append(name)
        if len(seen) >= ROSTER_MAX:
            break
    return tuple(seen)


def clean_all(raw: object) -> dict[str, dict[str, Any]]:
    """整份参数口袋：只保留已声明的路线，缺失的按默认补齐。"""
    source = raw if isinstance(raw, Mapping) else {}
    return {
        mode: clean(mode, source.get(mode, {}))
        for mode in ROUTE_OPTIONS
    }
