"""从桌面路线声明与已复核的业务结论生成现状页。

从仓库父目录运行 python -m auto_game_unified.tools.gen_status。
路线的启动范围、次数和接力来自相应声明。验收结论须有业务证据，单独登记。
"""

from __future__ import annotations

from pathlib import Path

from auto_game_unified.desktop import catalog
from auto_game_unified.games.epic7 import modes

STATUS_PATH = Path(__file__).resolve().parents[1] / "docs" / "STATUS.md"
TITLE = "# 现状速查"

# 界面允许启动只代表入口开放。单轮、局部和离线证据各自按已验证范围记录。
ACCEPTANCE = {
    "hero_synthesis": ("历史摘要记有模拟器单轮闭环", "相似副本切换、传送后返回及双端完整闭环；材料按三星筛选与级别降序范围选择（[#141 历史确认](https://github.com/Kangkangnice/epic7-arky-assistant/issues/141)），非逐材料卡星级识别"),
    "story": ("历史摘要记有 PC 主流程片段", "两端当前版本的连续刷图，战败、体力不足与章节解锁收尾"),
    "arena": ("模拟器主流程实机通过，历史有玩家对战，已记录每日入口 NPC 10 场与购旗续打", "[竞技场证据](SAFETY_MATRIX.md#竞技场桌面实机复核)；购旗对账、拒绝与版本；周奖、结算日和 PC 组合"),
    "expedition": ("有离线回放", "难度三从出战到公开招募的完整一轮；阶段一确认有离线实帧，难度一、二实机出战仍待确认"),
    "tower": ("历史摘要记有 PC 单层实机记录", "完整赛季通关、阶段选择、耗尽体力或战败时的收尾"),
    "repeat": ("实机闭环待验", "从任意可刷页面接力，含结算与轮数核对"),
    "side_story": ("历史摘要记有模拟器整期；另有到期只读巡检与回大厅记录", "本期关卡与据点、BOSS 加难衔接、双端普通支线场景页接力"),
    "shop_refresh": ("模拟器每日入口 50 次刷新、14 笔购买及回大厅实机记录；历史 PC 记录可追溯到部分进度", "[刷书签证据](maintenance/shop_refresh.md#验收证据)；扣款、回执不明收尾与边界"),
    "activity_story": ("历史摘要记有多段剧情与战斗片段", "本期已看完的页面、完整收尾与 PC 当前闭环；确认看完的结果分类 [#380](https://github.com/Kangkangnice/epic7-arky-assistant/issues/380)"),
    "blacksmith": ("模拟器回放覆盖计时、领奖、出售、技能与挑战结算，双端实帧验证升级通知识别", "失败结算仅模拟，公共守卫实机关闭及双端长测待验"),
    "world_boss": ("历史摘要记有 PC 单轮；另有模拟器次数用完后回大厅及现场帧核对两场结算、0/2 预耗尽结果词的记录", "当前版本实际出战和结算后领奖"),
    "knights_donation": ("模拟器请求支援、支援成员、领取每周任务奖励和回大厅实机通过", "不同里程碑奖励、支援额度和读数变体、PC 选中确认"),
    "labyrinth_stone": ("模拟器历史实机已验购买后离店并回大厅，末屏收尾已补离线回放", "当前 PC 末屏和退出、逐笔扣款及配额变化待实机复验"),
    "sanctuary": ("模拟器实机见一次领取完成弹窗，随后确认三行倒计时并回大厅", "第二笔领取的独立回执、可照料分支、PC 领奖及其余圣域页面"),
    "community": ("国服模拟器每日主流程实机通过一轮，含 4 笔兑换及回大厅", "[社区证据](maintenance/community_checkin.md#验收证据)；积分余额、版本与竖屏接力"),
    "moonlight_theater": ("历史摘要记有 PC 首幕实机记录", "多幕连续观览、停止非免费探票后继续免费巡检及收尾"),
    "achievement": ("模拟器已验逐分类巡检，无奖励时回大厅", "有奖励时逐分类领取、效果升级弹窗和 PC 当前闭环"),
    "daily_shop": ("国服 MuMu 完整实机闭环（两件0/1、行动力+80、友情点−100、正常回厅）；PC历史分步与当前原图回放通过", "PC 完整实机闭环及国际服实际运行待复验"),
    "pet_adoption": ("模拟器免费领养、商店用品不可购买及回大厅实机通过", "用品可购买时的确认、回执与安全退出"),
    "penguin_purchase": ("历史摘要记有模拟器连续购买记录", "红叶不足时的明确提示和停止；PC 接入待验"),
    "craft_equipment": ("历史摘要记有模拟器制作、出售和萃取记录", "最后一轮整理后才记完成（[#146 历史修复](https://github.com/Kangkangnice/epic7-arky-assistant/issues/146)）；资源不足、整理与回大厅衔接及 PC 完整实机待复验"),
}


def _pc_state(route: catalog.RouteInfo) -> str:
    if route.cn_emulator_only:
        return "无此功能（仅国服模拟器）"
    if route.expired:
        return "活动已结束"
    if route.paused:
        return "暂缓"
    return "可启动" if route.mode in catalog.PC_READY_ROUTES else "未放行"


def _emulator_state(route: catalog.RouteInfo) -> str:
    if route.expired:
        return "活动已结束"
    if route.paused:
        return "暂缓"
    return "可启动"


# 无导航但已声明可从多种关内进度启动的路线；活动类路线仍要求用户指定起点，
# 不由运行中可识别的页面集合推断其开局接力能力。
_SELF_RESUME_ROUTES = frozenset({"repeat"})


def _resume_state(route: catalog.RouteInfo) -> str:
    spec = modes.MODE_SPECS[route.mode]
    if spec.resume_probe is not None:
        return "支持部分页面"
    if not spec.needs_navigation:
        if route.mode in _SELF_RESUME_ROUTES:
            return "支持关内四个页面"
        return "无，需停在指定页面"
    return "无，从入口开始"


def _listed_routes() -> list[catalog.RouteInfo]:
    """面向使用者的路线清单：暂时停用的 hidden 路线不展示，保留其实现。"""
    return [route for route in catalog.ROUTES if not route.hidden]


def _route_table() -> list[str]:
    rows = [
        "| 路线 | 分组 | 次数设置 | 模拟器 | PC 客户端 | 开局接力 | 验收现状 | 证据边界与已知问题 |",
        "| --- | --- | --- | --- | --- | --- | --- | --- |",
    ]
    for route in _listed_routes():
        count = route.count_text(route.default_cycles)
        if route.cycles_editable:
            count = f"可调 · 默认 {count}"
        accepted, pending = ACCEPTANCE.get(route.mode, ("待验", "正常入口与业务收尾"))
        rows.append(
            f"| {route.display_label} | {route.group} | {count} | {_emulator_state(route)} "
            f"| {_pc_state(route)} | {_resume_state(route)} | {accepted} | {pending} |"
        )
    return rows


def render() -> str:
    """生成面向使用者的当前业务现状。"""
    return "\n".join([
        TITLE,
        "",
        f"**当前仓库源码声明：{catalog.PRODUCT_NAME} v{catalog.PRODUCT_VERSION}**",
        "",
        "本页随当前源码生成，记录开发路线与验收状态；版本字段相同不代表这些改动已发版。已下载的正式工件以对应 [GitHub Release](https://github.com/Kangkangnice/epic7-arky-assistant/releases) 及 Tag 的代码和说明为准。",
        "",
        f"## 一、路线总览（共 {len(_listed_routes())} 条）",
        "",
        *_route_table(),
        "",
        "- **可启动**说明桌面允许选择。**开发检查通过**表示对应离线检查通过。**实机记录或通过**仅覆盖写明的场景。**公开稳定支持**需要用目标工件、游戏版本、设置与业务回执单独验收。[发布条件](howto/route_change.md#6-什么时候可以稳定发布)",
        "- **开局接力**指启动时可从已确认的路线页面继续。部分页面支持接力，购买确认等关键步骤由各路线单独限制。重复刷图的四种关内进度为开战前（辅助队伍或队伍编成）、战斗中、结算和重开。",
        "- **自动跑完**按游戏中的完成条件结束。刷书签默认只扫当前货架、按设置购买目标商品，付费刷新次数为零。",
        "",
        "具体问题与功能建议统一通过 [GitHub Issues](https://github.com/Kangkangnice/epic7-arky-assistant/issues) 跟踪；本页不作为待办清单。",
        "",
        "## 二、哪些能力共用",
        "",
        "| 共用能力 | 哪些路线共用 | 各路线仍需确认什么 |",
        "| --- | --- | --- |",
        "| 进入任务与回大厅 | 从大厅启动并按规则结束的路线 | 认准各自入口和终点，确认回到大厅后再接下一项 |",
        "| 关卡和战斗流程 | 主线、重复刷图及剧情路线共用战斗与结算判据 | 各自识别入口、队伍准备及对应收尾 |",
        "| 公共菜单 | 远征与月塔共用赛季菜单，圣域收菜与企鹅购买共用圣域入口 | 进入各自页面后再选择难度、楼层或商品 |",
        "| 资源操作的安全规则 | 涉及购买、兑换、制作等资源操作的路线 | 按各路线声明核对身份、授权条件、适用数量/价格和回执。社区兑换和竞技场购旗回执不明时原地结束这一条并标为待确认；每日编排在后续段间大厅检查通过后继续；刷书签请立即点「安全停止」结束整轮，再核对余额和货架。 |",
        "| 模拟器和 PC 的共同业务规则 | 同时提供两个客户端的路线 | 目标、完成条件和异常处理可共用，页面差异与操作落点分别验证 |",
        "",
        "## 三、业务验收依据",
        "",
        "- [社区签到](maintenance/community_checkin.md#验收证据)的正常批次记录与历史异常分开列明。成功回执和限购变化可核，实际积分差额、游戏版本及候选工件待核。",
        "- [竞技场](SAFETY_MATRIX.md#竞技场桌面实机复核)记录购旗后续打和回大厅，实际友情点与旗帜差额待核。",
        "- [刷书签](maintenance/shop_refresh.md#验收证据)记录正数刷新与正常回大厅，并分别标明两笔历史扣款的证据缺口。",
        "- [其他实机记录](howto/route_acceptance.md#现状页的实机依据)可按路线查已有实机记录定位、留存日志或 Git 中的历史摘要，并查看待追溯的字段。",
        "",
    ])


def main() -> int:
    STATUS_PATH.write_text(render(), encoding="utf-8", newline="\n")
    print(f"已生成 {STATUS_PATH}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
