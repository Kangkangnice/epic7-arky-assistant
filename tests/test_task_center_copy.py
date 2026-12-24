"""2026-11-28 任务中心与设置确认稿的逐字回归。

这份用例直接钉住玩家可见文案与参数声明，防止后续改动把确认稿删掉的冗余说明
又加回来，或把「已结束活动」「国服」「不可撤销」等边界写丢。文案改动时先改
确认稿并同步本文件，不允许只改实现让用例追着跑。
"""

from __future__ import annotations

from auto_game_unified.desktop import catalog
from auto_game_unified.games.epic7.route_options import options_for


EXPECTED_DESCRIPTIONS = {
    "hero_synthesis": (
        "自动整理三星英雄，完成刻印合成，并传送符合条件的多余同名英雄副本。\n"
        "· 跳过已达 SSS 的英雄\n"
        "· 不处理四星及五星英雄\n"
        "· 自动处理整份英雄名单，不支持指定个别英雄\n"
        "注意事项\n"
        "· 英雄数量较多时，运行耗时较长\n"
        "· 英雄合成及传送不可撤销"
    ),
    "story": (
        "自动推进主线剧情，完成关卡挑战、剧情跳过及战斗结算。\n"
        "· 根据游戏当前关卡进度继续执行\n"
        "· 自动连续推进，直到体力不足\n"
        "· 体力不足时默认使用生命之叶，可在设置中关闭或限制数量"
    ),
    "arena": (
        "自动完成竞技场挑战、对手刷新及周结算奖励领取。\n"
        "· 支持玩家对战和 NPC 对战\n"
        "· 玩家对战支持英雄避战名单、优先名单及积分偏好\n"
        "· 支持设置对手刷新方式及周结算奖励\n"
        "注意事项\n"
        "· 默认仅免费刷新、使用友情点购买旗帜\n"
        "· 金币刷新最多30次；不使用天空石购买旗帜\n"
        "· 刷新对手会中断连胜"
    ),
    "expedition": (
        "自动使用通缉传单挑战远征，并在未击败首领时发起公开招募。\n"
        "· 优先挑战第三阶段；未解锁时按 3→2→1 选择明确已解锁的阶段\n"
        "· 当前画面已选中某阶段且确认可用时直接确认，不再重复点选\n"
        "· 按通缉传单列表顺序依次挑战\n"
        "· 次数为计划处理的通缉传单数量"
    ),
    "tower": (
        "自动逐层挑战欧多马顿塔，推进月塔进度。\n"
        "· 装置三选一时固定选择中间选项\n"
        "· 体力不足时默认使用生命之叶，可在设置中关闭或限制数量"
    ),
    "repeat": (
        "对已解锁的关卡执行重复挑战，适用于狗粮、催化剂副本、精灵祭坛、讨伐等可原地重开的关卡。\n"
        "· 固定使用当前关卡与当前队伍，不切换副本、难度或队伍\n"
        "· 次数为连续挑战的轮数\n"
        "· 体力不足时默认使用生命之叶，可在设置中关闭或限制数量\n"
        "注意事项\n"
        "· 需提前进入关卡，停留在选择辅助队伍或队伍编成页面\n"
        "· 运行结束后停留在重开页面，不返回大厅\n"
        "· 仅支持单独运行，不可与其他任务组合执行"
    ),
    "side_story": (
        "自动完成当前开启的常驻支线故事，包括以下内容：\n"
        "· 普通剧情关卡\n"
        "· 摩罗戈拉据点\n"
        "· 哥布林据点\n"
        "· BOSS 各难度关卡\n"
        "注意事项\n"
        "· 仅处理常驻支线故事，不包含限时活动剧情\n"
        "· 体力不足时默认使用生命之叶，可在设置中关闭或限制数量"
    ),
    "shop_refresh": (
        "自动扫描及刷新秘密商店，购买誓约书签、神秘书签和友情点数。\n"
        "· 友情点数默认购买，可在设置中关闭或限制数量\n"
        "· 次数为付费刷新次数，每次刷新消耗 3 天空石\n"
        "· 填写 0 次时，仅扫描并购买当前商店商品，不进行付费刷新\n"
        "注意事项\n"
        "· 购买商品会消耗金币\n"
        "· 不购买其他商品"
    ),
    "survivor": (
        "曾用于夏日活动中的类吸血鬼幸存者小游戏，支持自动选卡、走位及重复挑战。\n"
        "· 当前活动已结束，暂不可使用"
    ),
    "activity_story": (
        "自动完成限时活动的支线故事，包括剧情跳过、关卡挑战及后续剧情推进。\n"
        "· 与常驻支线故事相互独立\n"
        "注意事项\n"
        "· 需提前进入「观看故事」页面\n"
        "· 仅支持单独运行，不可与其他任务组合执行"
    ),
    "blacksmith": (
        "自动完成铁匠之路活动的制作与养成循环。\n"
        "· 领取可领的活动任务奖励\n"
        "· 活动装备达到40件或满箱时一键出售\n"
        "· 自动升级可升级的技能\n"
        "· 等级条件满足时挑战等级上限，未通过则再次挑战\n"
        "· 狂热能量满时自动开启\n"
        "注意事项\n"
        "· 铁匠铺升至12级并解锁自动锻造后，停在活动主页\n"
        "· 运行时长留空或填0为不限时，结束不返回大厅\n"
        "· 仅支持单独运行，不可与其他任务组合执行"
    ),
    "world_boss": (
        "自动完成世界首领战及每周贡献度奖励领取。\n"
        "· 沿用游戏当前选中的辅助队伍，并通过游戏内的自动配置功能编队"
    ),
    "knights_donation": (
        "自动完成骑士团资源支援及每周任务奖励领取。\n"
        "· 请求下级精灵之花\n"
        "· 向其他团员捐赠材料\n"
        "· 领取每周任务及点数奖励\n"
        "· 持有材料不足时自动跳过"
    ),
    "labyrinth_stone": (
        "自动前往「混乱的提雷尔城」第一区域的流浪商人，购买每日资源。\n"
        "· 购买强化石、誓约书签及神秘书签\n"
        "· 默认购买友情点数，可在设置中关闭"
    ),
    "sanctuary": (
        "自动领取圣域精灵之森的产出，并在可以照料时完成照料。\n"
        "· 仅处理精灵之森，不涉及其他圣域建筑"
    ),
    "community": (
        "自动完成游戏社区的每日任务及资源兑换。\n"
        "· 完成签到、浏览及分享任务，不执行点赞任务\n"
        "· 兑换行动力、装备强化石及饰品强化石\n"
        "· 可在设置中调整兑换项目\n"
        "注意事项\n"
        "· 仅支持国服"
    ),
    "moonlight_theater": (
        "自动完成各个月光剧场的免费观览，并使用已持有的剧场门票继续观看。\n"
        "· 不消耗金币购买门票\n"
        "· 剧情无法跳过，运行耗时较长"
    ),
    "achievement": "自动领取各分类下已完成的成就奖励，并完成可进行的持续效果升级。",
    "story_star": (
        "自动查找并挑战主线中未达到三星的关卡，帮助补齐主线星数。\n"
        "· 覆盖第六时代及 Episode 1～5\n"
        "· 自动跳过已达三星的关卡\n"
        "· 体力不足时默认使用生命之叶，可在设置中关闭或限制数量"
    ),
    "pet_adoption": (
        "自动完成每日免费宠物领养，并按设置购买宠物用品。\n"
        "· 支持购买一般饲料及两种宠物玩具，默认不购买\n"
        "· 仅进行免费领养，不购买宠物领养券"
    ),
    "penguin_purchase": (
        "自动在成长祭坛批量购买企鹅。\n"
        "· 每轮购买 50 只，可调整购买轮数\n"
        "· 红叶不足以购买 50 只时停止"
    ),
    "craft_equipment": (
        "自动在钢铁工坊批量制作装备，并按设置进行装备整理。\n"
        "· 支持选择讨伐类型及装备部位\n"
        "· 支持制作后出售、萃取或保留装备，默认保留\n"
        "· 每轮制作 10 件，可调整制作轮数\n"
        "注意事项\n"
        "· 出售及萃取不可撤销，需提前确认游戏内的「快速选择」规则\n"
        "· 助手不负责判断装备价值\n"
        "· 资源不足或装备背包已满时提前结束"
    ),
}


EXPECTED_GROUPS = {
    "每日": (
        "适合每日执行的常驻任务，帮助完成日常玩法、领取奖励及获取资源。\n"
        "· 支持整组勾选，也可按需选择单个任务"
    ),
    "按需": (
        "根据游戏进度、资源需求及养成计划选择执行的任务。\n"
        "· 部分任务涉及大量资源消耗或不可逆操作，运行前需确认相关设置"
    ),
    "赛季": "随赛季或周期刷新的游戏玩法，可根据当前完成进度及资源需求选择执行。",
    "单独": (
        "需人工将游戏停留在指定页面后单独执行的任务，具体内容随游戏内容更新。\n"
        "· 需提前进入对应页面\n"
        "· 每次仅可运行一项任务，不可与其他任务组合执行"
    ),
}


def test_every_route_description_matches_the_confirmed_copy():
    assert set(EXPECTED_DESCRIPTIONS) == {route.mode for route in catalog.ROUTES}
    for mode, expected in EXPECTED_DESCRIPTIONS.items():
        actual = catalog.route_by_name(mode).description
        assert actual == expected, f"{mode} 的说明与确认稿不一致：\n{actual!r}"


def test_group_descriptions_match_the_confirmed_copy():
    for group, expected in EXPECTED_GROUPS.items():
        assert catalog.group_description(group) == expected, group


def test_global_usage_copy_matches_the_confirmed_copy():
    assert catalog.USAGE_TITLE == "任务使用说明"
    assert catalog.USAGE_INTRO == "根据需要选择任务，助手将按照勾选顺序自动执行。"
    assert catalog.USAGE_ITEMS == (
        "使用前需在游戏内解锁对应玩法，并满足相关参与条件",
        "战斗任务默认使用游戏内已配置的阵容，需提前完成队伍搭配",
        "世界首领战等使用游戏自身自动编队功能的特殊任务除外",
        "部分任务支持自定义设置，可根据需要调整",
    )
    assert catalog.NOTICE_ITEMS == (
        ("助手不负责阵容搭配，也不保证战斗胜利", False),
        ("运行期间不要手动操作游戏或最小化游戏窗口", True),
    )


def test_emphasis_points_at_phrases_that_are_actually_present():
    assert catalog.ROUTE_EMPHASIS["hero_synthesis"] == ("英雄合成及传送不可撤销",)
    assert catalog.ROUTE_EMPHASIS["craft_equipment"] == (
        "出售及萃取不可撤销，需提前确认游戏内的「快速选择」规则",
    )
    assert catalog.ROUTE_EMPHASIS["survivor"] == ("当前活动已结束，暂不可使用",)
    assert catalog.GROUP_EMPHASIS["单独"] == (
        "每次仅可运行一项任务，不可与其他任务组合执行",
    )
    for mode, phrases in catalog.ROUTE_EMPHASIS.items():
        text = catalog.route_by_name(mode).description
        assert all(phrase in text for phrase in phrases), mode
    for group, phrases in catalog.GROUP_EMPHASIS.items():
        text = catalog.group_description(group)
        assert all(phrase in text for phrase in phrases), group


# (展示名称, 默认值, 说明, 选项文字, 最小值, 最大值, 分段)
EXPECTED_OPTIONS = {
    "arena": {
        "weekly_reward": ("周结算奖励", "diamond", "每周竞技场结算时自动选择的奖励。",
                          ("钻石", "神秘书签"), None, None, "基础设置"),
        "opponent_source": ("对战类型", "player", "玩家对战不可挑战时，将自动切换为 NPC 对战。",
                            ("玩家对战", "NPC 对战"), None, None, "基础设置"),
        "quick_battle": ("快速战斗", "no", "开启后优先使用快速战斗；关闭时使用普通战斗。不会使用钻石购买快速战斗次数。",
                         ("使用", "不使用"), None, None, "基础设置"),
        "opponent_preference": ("积分偏好", "none", "优先挑战积分较高或较低的对手。",
                                ("不指定", "优先最高积分", "优先最低积分"), None, None, "玩家对战偏好"),
        "hero_blacklist": ("英雄避战名单", (), "跳过包含指定英雄的对手队伍。",
                           (), None, None, "玩家对战偏好"),
        "hero_whitelist": ("英雄优先名单", (), "优先挑战包含指定英雄的对手队伍；未遇到时仍会正常选择对手。同一英雄不能同时加入两份名单。",
                           (), None, None, "玩家对战偏好"),
        "hero_list_conflict": ("名单冲突处理", "blacklist", "对手同时包含避战和优先名单中的英雄时，按照此规则处理。",
                               ("优先避战", "优先挑战"), None, None, "玩家对战偏好"),
        "refresh_mode": ("对手刷新方式", "free", "刷新对手会中断连胜。金币刷新按设置的次数上限执行。",
                         ("仅免费刷新", "允许金币刷新"), None, None, "资源设置"),
        "max_gold_refreshes": ("金币刷新次数上限", 0, "本次任务最多使用金币刷新的次数；0 表示不额外消费。",
                               (), 0, 30, "资源设置"),
        "ticket_mode": ("旗帜补充方式", "friendship", "天空石购旗已停用；旧设置在缺少旗帜时停止，可改为仅友情点购买。",
                        ("仅友情点购买", "旧设置已停用（缺旗时停止）"), None, None, "资源设置"),
        "max_skystone_purchases": ("天空石购买次数上限", 0, "本次任务最多使用天空石购买旗帜的次数；0 表示不额外消费。",
                                   (), 0, 10, "资源设置"),
    },
    "story": {
        "stamina_enabled": ("使用生命之叶", "yes", "体力不足时，自动使用生命之叶补充体力。",
                            ("使用", "不使用"), None, None, ""),
        "stamina_limit": ("生命之叶使用上限", 0, "本次任务最多使用的生命之叶数量；0 表示不限。",
                          (), 0, 9999, ""),
    },
    "shop_refresh": {
        "friendship_enabled": ("购买友情点数", "yes", "商店出现友情点数时自动购买。誓约书签和神秘书签默认购买。",
                               ("购买", "不购买"), None, None, ""),
        "friendship_limit": ("友情点数购买上限", 10, "整次任务累计购买的友情点数商品数量，包括刷新前后的商品；0 表示不购买。",
                             (), 0, 9999, ""),
    },
    "labyrinth_stone": {
        "buy_friendship": ("购买友情点数", "yes", "流浪商人出售友情点数时自动购买。强化石、誓约书签及神秘书签默认购买。",
                           ("购买", "不购买"), None, None, ""),
    },
    "community": {
        "redeem_energy": ("兑换行动力", "yes", "自动兑换每日可兑换的行动力。",
                          ("兑换", "不兑换"), None, None, ""),
        "redeem_stone": ("兑换强化石", "yes", "自动兑换装备强化石及饰品强化石。",
                         ("兑换", "不兑换"), None, None, ""),
    },
    "pet_adoption": {
        "buy_food": ("购买一般饲料", "no", "宠物商店中的一般饲料可购买时自动购买。",
                     ("购买", "不购买"), None, None, ""),
        "buy_toys": ("购买宠物玩具", "no", "自动购买商店中可购买的两种宠物玩具。",
                     ("购买", "不购买"), None, None, ""),
    },
    "craft_equipment": {
        "hunt": ("讨伐类型", "dragon", "选择制作装备所使用的讨伐材料。",
                 ("双足飞龙（龙讨伐）", "魔像（木讨伐）", "报丧妖（水讨伐）",
                  "阿吉玛纳克（暗讨伐）", "卡戴斯（光讨伐）"), None, None, ""),
        "slot": ("装备部位", "weapon", "选择本次需要制作的装备部位。",
                 ("武器", "头盔", "铠甲", "项链", "戒指", "鞋子"), None, None, ""),
        "tidy": ("制作后整理", "none", "选择每批装备制作完成后的处理方式。",
                 ("不整理", "出售", "萃取"), None, None, ""),
    },
}

STAMINA_MODES = (
    "story", "story_star", "repeat", "world_boss", "side_story", "tower",
)


def test_option_copy_defaults_and_ranges_match_the_confirmed_copy():
    for mode, expected in EXPECTED_OPTIONS.items():
        options = options_for(mode)
        assert {option.key for option in options} == set(expected), mode
        by_key = {option.key: option for option in options}
        for key, (
            label, default, note, choice_texts, minimum, maximum, group,
        ) in expected.items():
            option = by_key[key]
            assert option.label == label, f"{mode}.{key} 名称"
            assert option.default == default, f"{mode}.{key} 默认值"
            assert option.note == note, f"{mode}.{key} 说明"
            assert tuple(text for _value, text in option.choices) == choice_texts, (
                f"{mode}.{key} 选项"
            )
            if minimum is not None:
                assert option.minimum == minimum, f"{mode}.{key} 最小值"
            if maximum is not None:
                assert option.maximum == maximum, f"{mode}.{key} 最大值"
            assert option.group == group, f"{mode}.{key} 分段"


def test_stamina_options_are_shared_by_online_routes_and_keep_retired_range():
    expected = EXPECTED_OPTIONS["story"]
    for mode in STAMINA_MODES:
        options = options_for(mode)
        assert tuple(option.key for option in options) == tuple(expected), mode
        for option in options:
            label, default, note, choice_texts, minimum, maximum, _group = (
                expected[option.key]
            )
            assert option.label == label
            assert option.default == default
            assert option.note == note
            assert tuple(text for _value, text in option.choices) == choice_texts
            if minimum is not None:
                assert option.minimum == minimum
            if maximum is not None:
                assert option.maximum == (99 if mode == "story_star" else maximum)


def test_removed_redundant_lines_do_not_come_back():
    removed = (
        "一轮为完成",
        "次数不可调整",
        "生命之叶耗尽即停止",
        "队伍沿用游戏内配置，不作更换",
        "每日上限",
        "选第一张卡",
        "已过期",
        "企鹅批量购买",
        "需从游戏大厅启动",
    )
    for route in catalog.ROUTES:
        for phrase in removed:
            assert phrase not in route.description, f"{route.mode} 又出现了「{phrase}」"
    for group in catalog.GROUPS:
        text = catalog.group_description(group)
        for phrase in removed:
            assert phrase not in text, f"分组 {group} 又出现了「{phrase}」"
