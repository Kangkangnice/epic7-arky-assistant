import pytest

from auto_game_unified.desktop import catalog
from auto_game_unified.desktop.catalog import (
    BACKENDS,
    GROUPS,
    NOTE_HEADING,
    PC_READY_ROUTES,
    PRODUCT_NAME,
    ROUTES,
    group_description,
    route_by_name,
    visible_backends,
)


def test_the_pc_backend_is_back_on_the_ui():
    """PC 客户端 2026-11-01 重新露面：竞技场已通过 PC 真机验收。"""
    assert visible_backends() == ("emulator", "pc")
    assert BACKENDS == ("emulator", "pc")


def test_pc_ready_routes_only_names_verified_ones():
    """界面只放行**已验收**的路线 ⇒ 这条名单必须写真凭实据，不许写「估计能跑」。

    加一条进来的唯一依据：按 `docs/PC_TEMPLATE_MIGRATION.md` 第 3 节走完五步验收。
    """
    assert "arena" in PC_READY_ROUTES
    for mode in PC_READY_ROUTES:
        assert route_by_name(mode) is not None


def test_catalog_lists_every_route_in_menu_order():
    assert PRODUCT_NAME == "亚卡助手"
    assert [route.mode for route in ROUTES] == [
        "hero_synthesis",
        "story",
        "arena",
        "expedition",
        "tower",
        "repeat",
        "side_story",
        "shop_refresh",
        "survivor",
        "activity_story",
        "world_boss",
        "knights_donation",
        "labyrinth_stone",
        "sanctuary",
        "community",
        "moonlight_theater",
        "achievement",
            "story_star",
            "pet_adoption",
            "penguin_purchase",
            "craft_equipment",
        ]
    # 2026-10-20 用户拍板：路线不再分「正式 / 实验」—— 十五条他都实机验证过了。
    # 这条守着「分级彻底没有」：字段、属性都不该回来（不是把值都改成「正式功能」）。
    assert all(not hasattr(route, "status") for route in ROUTES)
    assert all(not hasattr(route, "experimental") for route in ROUTES)


def test_community_explains_daily_exchange_and_limits():
    """社区签到：确认稿要求写清不点赞、可调整兑换项，并标明国服。"""
    community = route_by_name("community")

    assert community.label == "社区签到"
    assert community.display_label == "社区签到（国服）"
    assert community.cycles_editable is False
    assert "不执行点赞任务" in community.description
    assert "可在设置中调整兑换项目" in community.description
    assert "仅支持国服" in community.description


def test_survivor_keeps_a_short_history_and_ended_notice():
    survivor = route_by_name("survivor")

    assert survivor.label == "活动"
    assert survivor.display_label == "活动（已结束）"
    # 确认稿只保留简短历史与结束状态；旧的启动页、玩法细节不再重复。
    assert "夏日活动" in survivor.description
    assert "当前活动已结束，暂不可使用" in survivor.description
    assert "选第一张卡" not in survivor.description
    assert survivor.selectable is False


def test_shop_refresh_explains_cycle_semantics():
    shop = route_by_name("shop_refresh")

    # 用户 2026-09-29 拍板：默认 **0 次** —— 秘密商店自己会随时间自动刷新，
    # 每天进店扫一遍、把自动刷出来的买掉就行，0 次不花天空石。
    assert shop.default_cycles == 0
    assert shop.min_cycles == 0
    # 2026-10-20 改写说明（去掉「付费刷新」「初始页面」这类偏实现的措辞）时，
    # 断言跟着换成语义等价的锚点：**默认不刷新**、**刷新要花天空石**、
    # **商店自己会刷新**这三件事必须还写在界面上。
    assert "0 次" in shop.description
    assert "天空石" in shop.description
    assert "刷新" in shop.description
    # 「0 次」这条口子只开给刷书签，别的路线照样必须为正。
    for route in ROUTES:
        if route.mode != "shop_refresh":
            assert route.min_cycles == 1, f"{route.mode} 的次数下限不该被改动"


def test_hero_synthesis_is_fixed_to_one_cycle():
    hero = route_by_name("hero_synthesis")
    assert hero.default_cycles == 1
    assert hero.cycles_editable is False


def test_world_boss_explains_current_support_team_and_auto_team():
    """说明游戏当前选中的辅助队伍和自动编队，不重复次数与体力单价。"""
    world_boss = route_by_name("world_boss")

    assert world_boss.label == "世界首领战"
    assert "沿用游戏当前选中的辅助队伍" in world_boss.description
    assert "自动配置功能编队" in world_boss.description
    assert "20 体力" not in world_boss.description
    assert "2 次" not in world_boss.description


def test_world_boss_is_fixed_to_two_cycles():
    """每天就 2 次，用户明确要求「不要让我选择次数」。"""
    world_boss = route_by_name("world_boss")

    assert world_boss.default_cycles == 2
    assert world_boss.cycles_editable is False


def test_knights_donation_is_fixed_to_one_pass():
    """每天跑一遍就够，用户明确要求「不要让我选择次数」。"""
    donation = route_by_name("knights_donation")

    assert donation.label == "骑士团捐赠"
    assert donation.default_cycles == 1
    assert donation.cycles_editable is False
    # 界面上要能看见「干什么」和「怎么结束的」，否则用户不知道它会自己收工。
    # 2026-10-20 改写说明时为「资源支援页 / 每周任务页」两段，断言跟着换成语义等价的锚点。
    assert "资源支援" in donation.description
    assert "每周任务" in donation.description
    # ⚠️ 用户 2026-09-24 更正：有没有红点都要进 ⇒ 界面上不许再写「没红点就结束」。
    assert "红点" not in donation.description
    # 确认稿写的是「请求下级精灵之花」；不再重复「每日请求一次」。
    assert "请求下级精灵之花" in donation.description


# --------------------------------------------------------------------------
# 说明文字的统一规格（2026-10-20 用户：「说明都很古老了…至少写个几行」）
# --------------------------------------------------------------------------


def test_every_route_description_explains_itself():
    """每条说明都要讲清「干什么 / 哪些可调整」，注意事项只给需要的任务。

    确认稿对简单任务允许只写一句概括，也允许不写注意事项；其余分点仍须统一。
    """
    for route in ROUTES:
        text = route.description
        where = f"路线 {route.mode} 的说明"

        lines = text.split("\n")
        assert all(line.strip() for line in lines), f"{where}有空白行"
        assert not lines[0].startswith("· "), f"{where}首句应是概括，不是分点"

        if NOTE_HEADING in lines:
            note_at = lines.index(NOTE_HEADING)
            body = lines[1:note_at]
            cautions = lines[note_at + 1 :]
            assert cautions, f"{where}的「{NOTE_HEADING}」后没有分点"
            assert all(line.startswith("· ") for line in cautions)
        else:
            body = lines[1:]

        assert all(line.startswith("· ") for line in body), f"{where}的分点格式不对"

        # 这段文字直接进界面 Label，写 `**重点**` 会原样显示成星号。
        assert "**" not in text, f"{where}里混进了 Markdown 星号"

        # 上限按 200 字控住，再长就该搬进维护手册。
        assert len(text) <= 200, f"{where}有 {len(text)} 字，用户要求简明"


#: 界面文案里不许出现的词：这是给玩家看的，不是给写代码的人看的。
#:
#: 用户 2026-10-20 两次收紧：「不要出现代码术语，什么冒烟测试」，
#: 以及「用户不关心你是靠什么识别的…你要跳出技术，回到业务去」。
#: 所以除了实现术语，**描述识别动作的词也一并禁掉**（识别 / 判定 / 坐标 / 按钮）——
#: 要写业务结果（「战斗动画自动跳过」），不写它是怎么认出来的。
CODE_JARGON = (
    "冒烟",
    "报错",
    "阈值",
    "模板",
    "锚点",
    "状态机",
    "字段",
    "参数",
    "变量",
    "函数",
    "接口",
    "日志",
    "重试",
    "轮询",
    "断言",
    # 识别动作 —— 玩家不关心它是靠什么认出来的。
    "识别",
    "判定",
    "坐标",
    "按钮",
    "检测",
    "代码",
    "程序",
    "算法",
    # 2026-11-13 改说明体时补：这些是操作方式或内部概念，不是业务结果。
    "滚轮",
    "拖拽",
    "素材",
    "后端",
    "转场",
)


def test_the_interface_text_never_leaks_code_jargon():
    """说明区是给人看的：不许出现「冒烟测试」这类只有写代码的人懂的词。

    这条也覆盖分组说明 —— 它们和路线说明进的是同一个 Label。
    """
    texts = [("路线 " + route.mode, route.description) for route in ROUTES]
    texts += [("分组 " + group, group_description(group)) for group in GROUPS]

    for where, text in texts:
        for word in CODE_JARGON:
            assert word not in text, f"{where} 的说明里出现了代码术语「{word}」"


def test_every_group_explains_what_ticking_it_does():
    """分组说明：这一组是什么节奏 + 点这个框会发生什么。

    2026-11-28 确认稿不再在说明里罗列组内路线，只保留节奏与勾选规则。
    """
    for group in GROUPS:
        text = group_description(group)
        where = f"分组 {group} 的说明"

        assert text, f"{where}是空的"
        assert "**" not in text, f"{where}里混进了 Markdown 星号"
        assert len(text) <= 160, f"{where}有 {len(text)} 字，太长了"


def test_group_descriptions_use_bullet_points():
    """2026-11-22 分点式：分组说明首句概括，后续每行以「· 」开头。"""

    for group in GROUPS:
        text = group_description(group)
        where = f"分组 {group} 的说明"
        lines = text.split("\n")

        assert all(line.strip() for line in lines), f"{where}有空白行"
        assert not lines[0].startswith("· "), f"{where}首句应是概括，不是分点"
        for line in lines[1:]:
            assert line.startswith("· "), f"{where}的分点「{line}」没有以「· 」开头"


def test_unknown_group_has_no_description():
    """拼错的分组名要当场炸，不能返回空字符串让界面显示一片空白。"""
    with pytest.raises(ValueError):
        group_description("每周")


# --------------------------------------------------------------------------
# 「每日任务」面板的三分组 + 批量勾选（用户 2026-10-08 拍板）
# --------------------------------------------------------------------------


def test_groups_are_defined_in_display_order():
    """四个分组名与它们的展示顺序。

    ⚠️ 这里**写死**中文名与顺序，不从实现里读 —— 否则改实现时断言跟着改，
    等于没护栏。分组的顺序就是面板上从上到下的顺序。

    依据用户 2026-10-18 的原话：「最终就是四类：每日、按需、赛季、活动」；
    2026-11-30 用户把「活动」改名为「单独」，并把重复刷图从「按需」移了进去。
    """
    assert catalog.GROUP_DAILY == "每日"
    assert catalog.GROUP_ONDEMAND == "按需"
    assert catalog.GROUP_SEASON == "赛季"
    assert catalog.GROUP_SOLO == "单独"
    assert catalog.GROUPS == ("每日", "按需", "赛季", "单独")


def test_every_route_belongs_to_exactly_one_known_group():
    for route in ROUTES:
        assert route.group in catalog.GROUPS, f"{route.mode} 的分组 {route.group!r} 不认识"


def test_group_membership_is_what_the_user_asked_for():
    """分组归属：**写死一份真值表**，不遍历实现。

    依据用户 2026-10-18 的口述：
      - 「英雄合成、主线、狗粮、支线故事、月光剧场，这几个都是按需」；
      - 「剩下的就是每日」；
      - 赛季（会轮换的远征 + 月塔）与活动（survivor）沿用 2026-10-08 的结论；
      - 活动剧情（2026-10-31 新增）与活动小游戏同属**限时活动** ⇒ 活动组。
    """
    expected = {
        catalog.GROUP_DAILY: [
            "arena",
            "shop_refresh",
            "world_boss",
            "knights_donation",
            "labyrinth_stone",
            "sanctuary",
            "community",
            "achievement",
            "pet_adoption",
        ],
        catalog.GROUP_ONDEMAND: [
            "hero_synthesis",
            "story",
            "side_story",
            "moonlight_theater",
            "story_star",
            "penguin_purchase",
            "craft_equipment",
        ],
        catalog.GROUP_SEASON: ["expedition", "tower"],
        catalog.GROUP_SOLO: ["repeat", "survivor", "activity_story"],
    }
    for group, modes in expected.items():
        assert [route.mode for route in catalog.routes_in_group(group)] == modes


def test_grouped_routes_returns_display_order_and_skips_empty_groups():
    grouped = catalog.grouped_routes()

    assert [group for group, _ in grouped] == ["每日", "按需", "赛季", "单独"]
    # 四组摊平之后必须一条不漏、一条不重。
    #
    # ⚠️ 断言的是**集合**相等，不是「等于 `ROUTES` 的书写顺序」—— 两者本就
    # **故意不同**：分组渲染会把「赛季」那两条提到「按需」全组之后，
    # 而 `ROUTES` 里 `expedition` 写在 `repeat` 前面。要求顺序一致等于
    # 要求「分组不起作用」，是自相矛盾的。
    flattened = [route.mode for _group, routes in grouped for route in routes]
    assert sorted(flattened) == sorted(route.mode for route in ROUTES)
    assert len(flattened) == len(set(flattened)), "有路线被重复渲染了"
    # 组内顺序仍沿用 `ROUTES` 的书写顺序（组内不许被打乱）。
    for group, routes in grouped:
        write_order = [
            route.mode for route in ROUTES if route.group == group
        ]
        assert [route.mode for route in routes] == write_order


def test_routes_in_group_rejects_an_unknown_group():
    with pytest.raises(ValueError):
        catalog.routes_in_group("不存在的分组")



@pytest.mark.parametrize("backend", ["emulator", "pc"])
def test_backend_admission_matches_existing_release_lists_and_ui_hint(backend):
    # Independent snapshot of the current desktop release policy.
    ready_pc = {
        "arena", "story", "sanctuary", "knights_donation", "shop_refresh",
        "labyrinth_stone", "tower", "moonlight_theater", "world_boss",
        "expedition", "repeat", "pet_adoption", "penguin_purchase",
        "craft_equipment", "side_story", "activity_story", "achievement", "hero_synthesis",
    }
    for route in ROUTES:
        expected = route.mode in ready_pc if backend == "pc" else route.mode != "story_star"
        assert catalog.backend_allows_route(route.mode, backend) is expected
        assert bool(catalog.unavailable_note(route.mode, backend)) is not expected
    # Admission does not override separate visibility/selection controls.
    assert not route_by_name("survivor").selectable
    assert not route_by_name("story_star").selectable
    assert not route_by_name("community").visible_on("pc")


def test_backend_admission_rejects_an_unknown_backend():
    with pytest.raises(ValueError, match="未知窗口后端"):
        catalog.backend_allows_route("arena", "unknown")
