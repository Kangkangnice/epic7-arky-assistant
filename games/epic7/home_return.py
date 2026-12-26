"""公共回大厅流程。

优先确认大厅及前景控件；快捷菜单可用时选择酒馆，否则受控 ESC 返回。
局内暂停、放弃确认及前景提示须按各自证据处理，不能点击被遮挡的底层控件。
快捷菜单的形状匹配还须通过亮蓝状态检查：归一化相关匹配对亮度缩放不敏感，
暗帧也可能命中。暂停图标的标定正例最低 0.9036、反例最高 0.5588，阈值 0.82。

_ActionVerifier 以页面身份验证动作结果；同页连续两次无效的点击停用，
页面身份变化后重新评估。ESC 不因验收无效而立即重复发送。
无页面观察器时明确记录验收降级。返回预算为 8 次 ESC、120 秒，
实际参数以本模块常量为准。

调用资格由入口与路线终点契约决定；人工停止、回执不明等保护性异常不得盲目恢复。
业务流程见 docs/flowcharts/common.md，路线终点见 docs/maintenance/route_finish_points.md。
"""

from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path
from time import sleep as default_sleep
from typing import Callable, Iterator, Optional

import numpy as np

from auto_game_unified.core import frame_geometry
from auto_game_unified.core.recognition_trace import trace_content_search
from auto_game_unified.games.epic7.lobby_text_evidence import LOBBY_CONTENT_REGIONS
from auto_game_unified.core.battle_supervisor import valid_game_frame, valid_game_frame_content
from auto_game_unified.core.matcher import (
    MATCH_MODE_RAW,
    MATCH_MODE_WHITE_MASK,
    Match,
    load_template,
    locate_with_fallback,
)
from auto_game_unified.core.runtime import Runtime, SceneEvidenceUnconfirmed
from auto_game_unified.core.failure_history import freeze_before_retry, operation_basis, retry_recovered
from auto_game_unified.core.supervisor import StableObservation
from auto_game_unified.core.visual_geometry import hsv_fraction
from auto_game_unified.games.epic7.shared_text import confirm_text_template
from auto_game_unified.games.epic7.unknown_screen import LobbySpectatorWake
from auto_game_unified.games.epic7.evidence.labyrinth_stone import (
    REFERENCE_SIZE,
    REGIONS as LABYRINTH_REGIONS,
)

__all__ = [
    "HomeReturnTemplates",
    "build_home_return_templates",
    "return_home_v2",
]


# ---- 判据 ------------------------------------------------------------------------
# 需要回大厅的路线统一使用 return_home_v2；导航入口复用同一实现。
#
# 模板名 -> 判定区。区域全部**照抄** ``evidence/labyrinth_stone.py::REGIONS``
# （用 ``LABYRINTH_REGIONS[...]`` 取值，不写字面量），理由见模块 docstring。
_REGIONS = {
    "lobby_story": (1450, 220, 480, 200),       # navigation，不在迷宫 REGIONS 里
    "lobby_story_tight_white": (1450, 220, 480, 200),  # 同区域，白字口径
    "lobby_arena": (1600, 520, 330, 220),
    "lobby_battle": (1650, 430, 332, 220),
    "quick_menu_button": LABYRINTH_REGIONS["quick_menu_button"],
    "quick_menu_tavern": LABYRINTH_REGIONS["quick_menu_tavern"],
    "pause_icon": LABYRINTH_REGIONS["pause_icon"],
    "pause_title": LABYRINTH_REGIONS["pause_title"],
    "giveup_button": LABYRINTH_REGIONS["giveup_button"],
    "giveup_dialog_finish": LABYRINTH_REGIONS["giveup_dialog_finish"],
}

# 阈值：全部沿用迷宫那套（一律 0.82），**一个都没重调**。
# 大厅主锚点用导航那边的 0.80（``observe()`` 里写死的那个）。
_THRESHOLDS = {name: 0.82 for name in _REGIONS}
_THRESHOLDS["lobby_story"] = 0.80
# 白字口径与原来样口径不在同一量纲，阈值必须单定；沿用 0.80 会放进冒牌。
_THRESHOLDS["lobby_story_tight_white"] = 0.90

# 观测预算：与老 ``return_home`` 同规格（transition_frames * 4 帧 × poll_seconds）。
_OBSERVATION_SECONDS = 120.0
_MAX_BACKS = 8

# ESC 后固定4秒退避给画面转换时间，不代替 _ActionVerifier 的动作验收。
_ESC_SETTLE_SECONDS = 4.0

# 动作验收窗口（秒）：动作发出去之后，最多等这么久，看页面身份有没有变。
#
# 取 12 秒的由来：转场快的（点酒馆、点蓝四格）1~4 秒就翻过去了；
# 慢的（放弃战斗 → 结算 → 回大厅）实测能到 8~10 秒。
# 12 秒给这两类都留了余量，同时**远小于**老的 ``_BACK_RETRY_SECONDS = 15``
# —— 老流程那个是「等满整个转场窗口」，这里只需要「确认有没有动」。
_VERIFY_TIMEOUT_SECONDS = 12.0

# 无效帧只等待，超过90帧预算后报错，不向黑屏发送输入。
_INVALID_FRAME_LIMIT = 90

# 同一页同一点击连续两次无效即停用；可改走受控 ESC 兜底。
_MAX_INEFFECTIVE_CLICKS = 2


@dataclass(frozen=True)
class HomeReturnTemplates:
    """v2 要用到的一整套模板（大厅三个 + 迷宫那六个）。"""

    lobby_story: np.ndarray
    # 抗背景第二形态（与 navigation.NavigationTemplates 同源，见那里的注释）。
    lobby_story_tight_white: np.ndarray
    lobby_arena: np.ndarray
    lobby_battle: np.ndarray
    quick_menu_button: np.ndarray
    quick_menu_tavern: np.ndarray
    pause_icon: np.ndarray
    pause_title: np.ndarray
    giveup_button: np.ndarray
    giveup_dialog_finish: np.ndarray
    # 骑士团活动为整屏业务页，PC 上 ESC 可能无效；仅收尾处理，不能由常驻守卫关闭。
    knights_activity_title: np.ndarray | None = None
    knights_activity_close: np.ndarray | None = None
    # 主线完成故事等整屏通知复用 story/complete_close.png。
    # 通用关闭控件不排他，仅回大厅且身份未知时使用。
    notice_close: np.ndarray | None = None


def build_home_return_templates(
    template_root: Path, navigator_templates
) -> HomeReturnTemplates:
    """从两个已有来源拼出 v2 的全套模板。

    ``template_root`` 是 ``games/epic7/templates``；``navigator_templates`` 是
    ``navigation.build_navigation_templates`` 的产物（大厅那两个锚点在里面）。

    ⚠️ 迷宫那五个**直接读同一批模板文件**（``templates/labyrinth_stone/``），
    与迷宫路线同源，**不另存第二份** —— 同一个控件维护两份迟早漂移。

    菜单展开以页面身份 ``quick_menu`` 为判据，详见 ``return_home_v2`` 第 ③ 段。
    """
    labyrinth = template_root / "labyrinth_stone"

    def labyrinth_template(key: str) -> np.ndarray:
        return load_template(str(labyrinth / f"{key}.png"))

    def global_optional(key: str):
        """加载 global 下可选模板；文件缺失返回 None。"""
        path = template_root / "global" / f"{key}.png"
        return load_template(str(path)) if path.is_file() else None

    # 「点击关闭」与主线共用同一张图：主线那边是 ``complete`` 动作的落点，
    # 这里只用于回家路上关掉挡路的章节完成弹窗。
    notice_close_path = template_root / "story" / "complete_close.png"
    notice_close = (
        load_template(str(notice_close_path))
        if notice_close_path.is_file()
        else None
    )

    return HomeReturnTemplates(
        lobby_story=navigator_templates.lobby_story,
        lobby_story_tight_white=navigator_templates.lobby_story_tight_white,
        lobby_arena=navigator_templates.lobby_arena,
        lobby_battle=navigator_templates.lobby_battle,
        quick_menu_button=labyrinth_template("quick_menu_button"),
        quick_menu_tavern=labyrinth_template("quick_menu_tavern"),
        pause_icon=labyrinth_template("pause_icon"),
        pause_title=labyrinth_template("pause_title"),
        giveup_button=labyrinth_template("giveup_button"),
        giveup_dialog_finish=labyrinth_template("giveup_dialog_finish"),
        knights_activity_title=global_optional("knights_activity_title"),
        knights_activity_close=global_optional("knights_activity_close"),
        notice_close=notice_close,
    )


def return_home_v2(
    *,
    templates: HomeReturnTemplates,
    runtime: Runtime,
    observe: Optional[Callable[[np.ndarray], str]] = None,
    dismiss: Optional[Callable[[np.ndarray], bool]] = None,
    invalid_frame_limit: int = _INVALID_FRAME_LIMIT,
    stop_probe: Optional[Callable[[np.ndarray], bool]] = None,
    sleep: Callable[[float], None] = default_sleep,
    poll_seconds: float = 0.5,
) -> np.ndarray:
    """把游戏送回大厅（v2）。

    与老 ``navigation.return_home`` 的接口差别：老流程依赖整个 navigator，
    这里只吃 ``templates + runtime + observe``，所以它也能被没有导航器的场景复用。

    ``observe`` 是**「长眼睛」的入口**：给一张画面，返回一个**页面身份字符串**
    （就是 ``navigator.observe(screen).name``）。它有两个用途：

    1. 动作验收 —— 动作前记身份、动作后等身份变了才放行（见模块 docstring）；
    2. 按 ESC 判「无效」时，能说清「我按完还停在哪个页面上」。

    ⚠️ **它是可选参数，但传与不传行为不同**：不传时退化为整帧比对 + 固定等待，
    并记一行「验收降级」日志。``main.HomeReturn`` 一定会传（它手上有 navigator），
    可选是为了让没导航器的场景（以及老测试）还能用。

    ``dismiss`` 是「清路障」钩子：给一张画面，返回 True 表示**刚刚处理掉一个挡路的
    东西**（系统弹窗 / 退出确认框 / 剧情演出），本帧就此打住、重新观察。

    ⚠️ 为什么不由 v2 自己认这些：它们是**各路线共享的系统弹窗**，模板和判据长在导航层
    （``navigation``），v2 只认识「回家」这一件事。让调用方注入，和 ``observe`` 一个
    道理 —— 一套判据全项目只该有一处，抄第二份迟早漂移。**退出确认框尤其要交给它**：
    那种框上按 ESC 等于「确认退出」，会把游戏真的退掉。

    ``stop_probe`` 是「接力」钩子。大厅已确认时不执行探针；其余稳定页面在明确
    路障处理后检查接力点。命中即交还当前画面。

    开局允许接力且有效画面仍未知时，在所有明确动作均未识别的情况下只点击中心一次。
    此后只观察，等待确认大厅或明确接力点；未能确认时按现有预算停止。
    无接力资格或已识别其他页面时保留原返回动作。

    返回「到家」的那一帧（或者接力命中的那一帧）。
    """
    runtime.log("模式=导航 目标=大厅 流程=v2 状态=开始")
    back_count = 0
    invalid_count = 0
    waiting_resume = False
    # 只为了让「120 秒超时」那条报错说清**最后停在哪一页** —— 没有这个，
    # 事故报告里就只剩「超过 120 秒」五个字，跟 8 行一模一样的动作日志对不上。
    last_observed = ""
    started_at = runtime.now()
    stable = StableObservation(required=2)
    verifier = _ActionVerifier(runtime, observe, sleep, poll_seconds)
    content_pixels = getattr(runtime, "raw_landscape_capture", False) is True
    click_options = {"content_pixels": True} if content_pixels else {}
    valid_frame = valid_game_frame_content if content_pixels else valid_game_frame
    if content_pixels and observe is None:
        raise SceneEvidenceUnconfirmed("原图回大厅未接入页面识别，未发送返回操作")

    def locate(screen: np.ndarray, template: np.ndarray, name: str) -> Match | None:
        return _locate(screen, template, name, content_pixels=content_pixels)

    def _observe_page(screen: np.ndarray) -> str:
        """取页面身份字符串（与导航层 ``observe`` 同一套口径）。

        有 ``observe`` 时直接用它的页面名；没有（降级场景）时用模板 ``_at_lobby``
        认大厅、其余记为非大厅；两种情况均使用页面名连续两帧稳定约定。
        """
        if observe is None:
            return "lobby" if _at_lobby(screen, templates, content_pixels=content_pixels) else "unknown"
        try:
            return observe(screen) or ""
        except SceneEvidenceUnconfirmed:
            raise
        except Exception as error:
            if content_pixels:
                raise SceneEvidenceUnconfirmed("原图回大厅页面判据异常，未发送返回操作") from error
            return ""

    while True:
        if runtime.now() - started_at >= _OBSERVATION_SECONDS:
            if waiting_resume:
                diagnostic = _save(runtime, "opening_resume_unconfirmed")
                raise SceneEvidenceUnconfirmed(
                    f"开局接力待确认超过 {_OBSERVATION_SECONDS:.0f} 秒；"
                    f"未确认大厅或接力点，已保存诊断 {diagnostic}"
                )
            diagnostic = _save(runtime, "return_home_v2_timeout")
            raise RuntimeError(
                f"返回首页失败：超过 {_OBSERVATION_SECONDS:.0f} 秒仍未回到大厅"
                f"（最后一帧认作页面={last_observed or '未知'}）；"
                f"已保存诊断 {diagnostic}"
            )
        # 一次探测后暂停全局弹窗守卫的主动操作，等待明确画面。
        screen = runtime.capture_unguarded() if waiting_resume else runtime.capture()
        if runtime.diagnostic_dir is not None:
            runtime.save_current_frame(screen)

        # 无效游戏帧只等，不执行返回动作；持续无效时退出并保留诊断。
        # 帧有效性与导航层共用，每个有效帧只进行一次判页。
        if not valid_frame(screen):
            if stop_probe is not None:
                stable.reset()
            invalid_count += 1
            if invalid_count >= invalid_frame_limit:
                diagnostic = _save(runtime, "return_home_v2_black_screen")
                error_type = SceneEvidenceUnconfirmed if waiting_resume else RuntimeError
                raise error_type(
                    f"返回首页失败：画面持续黑屏或非游戏帧"
                    f"（连续 {invalid_count} 帧）；已保存诊断 {diagnostic}"
                )
            sleep(poll_seconds)
            continue
        invalid_count = 0

        observed = _observe_page(screen)
        if content_pixels and not observed:
            raise SceneEvidenceUnconfirmed("原图回大厅没有页面观测，未发送返回操作")
        last_observed = observed
        is_stable = stable.update(observed)

        # ① 大厅 —— **必须第一个问**。大厅右上角也有蓝色四格，晚一步就会去点它。
        #
        # 连续两帧认出大厅即返回，不再让路线探针覆写已确认的大厅身份。
        if observed == "lobby" and is_stable:
            mark_lobby = getattr(stop_probe, "mark_lobby_confirmed", None)
            if callable(mark_lobby):
                mark_lobby()
            runtime.log("模式=导航 流程=v2 页面=大厅 状态=已确认")
            retry_recovered(runtime, "回大厅动作无效")
            return screen

        # ①-补 **等画面稳定**（排在大厅判定之后）：页面身份还在变时先等，
        # 别对着「还在动」的页面误判/误点。
        #
        # ⚠️ 稳定判据已**统一到全局的** ``StableObservation(required=2)``（**按页面名**
        # 两帧），与导航层 ``_wait_for_page`` / ``_transition`` 同一套 —— 不再用像素比对
        # （旧 ``_StableTwo`` 那种）。动画大厅页名永远是「大厅」⇒ 秒稳、不慢；
        # 且「过渡大厅帧」交给导航层方案 A 兜底（认不到 ``lobby_shop_entry`` 就重等稳定来源页）。
        # 「回家」全程只有这一处稳定判据，和全项目口径一致，好维护、好扩展。
        if not is_stable:
            runtime.log("模式=导航 流程=v2 状态=等画面稳定 原因=页面身份还在变")
            sleep(poll_seconds)
            continue

        # 一次未知画面探测后只等待明确接力点或上方已确认的大厅。
        # 未知不是战斗证据，也不允许恢复、ESC 或再次点击。
        if waiting_resume:
            if stop_probe is not None and observed not in {
                "friendship_points_popup", "arena_rank_promotion",
                "story_playing", "story_skip_confirm", "exit_dialog",
            } and stop_probe(screen):
                runtime.log("模式=导航 流程=v2 动作=接力点命中 状态=停止返回大厅")
                return screen
            sleep(poll_seconds)
            continue

        # ② 清路障：系统弹窗 / 退出确认框 / 剧情演出（能力由调用方注入，见 docstring）。
        #    排在接力**之前** —— 弹窗挡着的时候，接力点根本认不出来。
        if dismiss is not None and dismiss(screen):
            stable.reset()
            sleep(poll_seconds)
            continue

        # ③ 接力：命中就把这一帧交还调用方（口径与老流程一致）。
        if stop_probe is not None and stop_probe(screen):
            runtime.log("模式=导航 流程=v2 动作=接力点命中 状态=停止返回大厅")
            retry_recovered(runtime, "回大厅动作无效")
            return screen

        # 菜单展开后点酒馆；各点击分支遵守 is_retired 停用闸门。
        # 菜单身份由 observe 确认，图标标定0.997+，全库次高0.41。
        # 不要求大网格模板命中：动态底图下可降至0.7977（阈0.82），酒杯仍0.9979。
        tavern = locate(screen, templates.quick_menu_tavern, "quick_menu_tavern")
        if (
            observed == "quick_menu"
            and tavern is not None
            and not verifier.is_retired("点酒馆", observed)
        ):
            runtime.log(
                f"模式=导航 流程=v2 页面=快捷菜单 动作=点酒馆 "
                f"置信度={tavern.score:.3f} 坐标={tavern.center}"
            )
            verifier.act(
                "点酒馆",
                lambda: runtime.click(tavern.center, "go-tavern", **click_options),  # noqa: B023
                screen,
            )
            stable.reset()
            sleep(poll_seconds)
            continue

        # ④ 在局内（右上角有 ‖）⇒ 按 ESC。
        #    ⚠️ 必须在「蓝色四格」**前面**：局内那颗四格是灰的，但亮度变化骗不过
        #    模板匹配（商店帧实测 0.9053）⇒ 不先挡住就会去点灰按钮。
        if locate(screen, templates.pause_icon, "pause_icon") is not None:
            back_count = verifier.press_esc(back_count, observed, screen, "局内")
            stable.reset()
            continue

        # ⑤ 暂停菜单 ⇒ 点「放弃战斗」。
        pause_menu = locate(screen, templates.pause_title, "pause_title")
        if pause_menu is not None and not verifier.is_retired("放弃战斗", observed):
            give_up = locate(screen, templates.giveup_button, "giveup_button")
            if give_up is None:
                # 页面名可以先稳定，按钮仍在淡入。复抓后仍要确认暂停页，
                # 画面已换时交回主循环判断前景。
                sleep(poll_seconds)
                screen = runtime.capture()
                if locate(screen, templates.pause_title, "pause_title") is None:
                    stable.reset()
                    continue
                give_up = locate(screen, templates.giveup_button, "giveup_button")
            if give_up is None:
                diagnostic = (
                    runtime.save_diagnostic("return_home_pause_without_giveup", screen)
                    if runtime.diagnostic_dir is not None else None
                )
                detail = f"（诊断={diagnostic}）" if diagnostic is not None else ""
                raise RuntimeError(f"返回首页失败：暂停菜单里找不到「放弃战斗」按钮{detail}")
            runtime.log(
                f"模式=导航 流程=v2 页面=暂停菜单 动作=放弃战斗 "
                f"置信度={give_up.score:.3f} 坐标={give_up.center}"
            )
            verifier.act(
                "放弃战斗",
                lambda: runtime.click(give_up.center, "give-up", **click_options),  # noqa: B023
                screen,
            )
            stable.reset()
            sleep(poll_seconds)
            continue

        # ⑥ 放弃确认框 ⇒ 点「结束」。
        finish = locate(
            screen, templates.giveup_dialog_finish, "giveup_dialog_finish"
        )
        if finish is not None and not verifier.is_retired(
            "结束（放弃战斗）", observed
        ):
            runtime.log(
                f"模式=导航 流程=v2 页面=放弃战斗确认框 动作=结束 "
                f"置信度={finish.score:.3f} 坐标={finish.center}"
            )
            verifier.act(
                "结束（放弃战斗）",
                lambda: runtime.click(finish.center, "confirm-give-up", **click_options),  # noqa: B023
                screen,
            )
            stable.reset()
            sleep(poll_seconds)
            continue

        # 「骑士团活动」整屏页 ⇒ 点底部「✕ 点击关闭」（PC 专属，模拟器整段跳过）。
        activity_close = _activity_close_point(screen, templates, content_pixels=content_pixels)
        if activity_close is not None and not verifier.is_retired("关闭骑士团活动", observed):
            runtime.log(
                f"模式=导航 流程=v2 页面=骑士团活动 动作=点击关闭 "
                f"置信度={activity_close.score:.3f} 坐标={activity_close.center}"
            )
            verifier.act(
                "关闭骑士团活动",
                lambda center=activity_close.center: runtime.click(
                    center, "close-knights-activity", **click_options
                ),
                screen,
            )
            stable.reset()
            sleep(poll_seconds)
            continue

        # 未知整屏通知的关闭控件；按 is_retired 限制重复输入。
        notice = (
            _notice_close_point(screen, templates, content_pixels=content_pixels)
            if observed == "unknown" else None
        )
        if notice is not None and not verifier.is_retired("关闭整屏提示", observed):
            runtime.log(
                f"模式=导航 流程=v2 页面=整屏提示 动作=点击关闭 "
                f"置信度={notice.score:.3f} 坐标={notice.center}"
            )
            verifier.act(
                "关闭整屏提示",
                lambda center=notice.center: runtime.click(center, "close-notice", **click_options),
                screen,
            )
            stable.reset()
            sleep(poll_seconds)
            continue

        # ⑦ 已知前景仍在时，即使前景动作已停用，也不能点击底层四格。
        if not any((pause_menu, finish, activity_close, notice)) and not verifier.is_retired(
            "打开快捷菜单", observed
        ):
            blue_grid = _visible_quick_menu_button(
                screen, templates.quick_menu_button, content_pixels=content_pixels,
            )
            if blue_grid is not None:
                runtime.log(
                    f"模式=导航 流程=v2 动作=打开快捷菜单 "
                    f"置信度={blue_grid.score:.3f} 坐标={blue_grid.center}"
                )
                verifier.act(
                    "打开快捷菜单",
                    lambda center=blue_grid.center: runtime.click(center, "open-quick-menu", **click_options),
                    screen,
                )
                stable.reset()
                sleep(poll_seconds)
                continue

        if (
            stop_probe is not None
            and observed == "unknown"
            and not any((pause_menu, finish, activity_close, notice))
            and not verifier.is_retired("打开快捷菜单", observed)
            and not runtime.dry_run
        ):
            center = LobbySpectatorWake.CENTER
            point = center if content_pixels else frame_geometry.to_legacy_point(center)
            if point is None:
                raise SceneEvidenceUnconfirmed("开局接力探测点超出游戏内容")
            waiting_resume = True
            runtime.log("模式=导航 流程=v2 动作=探测未知画面 次数=1/1 状态=待确认接力")
            with operation_basis(runtime, screen):
                runtime.click(point, "opening-resume-probe", content_pixels=content_pixels)
            stable.reset()
            sleep(poll_seconds)
            continue

        # 未找到可用返回动作：按一次 ESC，重新观察后再决定下一步。
        back_count = verifier.press_esc(back_count, observed, screen, "兜底")
        stable.reset()


class _ActionVerifier:
    """验收动作是否改变页面身份，并维护无效点击与 ESC 账本。

    同页动画 frac_gt8 可达0.9004，真实换页最低0.7840，像素差不能单独证明换页。
    缺少有效页面身份时显式记录降级，并以画面变化粗判。
    """

    def __init__(
        self,
        runtime: Runtime,
        observe: Optional[Callable[[np.ndarray], str]],
        sleep: Callable[[float], None],
        poll_seconds: float,
    ) -> None:
        self._runtime = runtime
        self._content_pixels = getattr(runtime, "raw_landscape_capture", False) is True
        self._observe = observe
        self._sleep = sleep
        self._poll_seconds = poll_seconds
        # 降级日志只记一次：每次动作都刷屏会把真正的日志淹掉。
        self._downgrade_logged = False
        # 「按了 ESC 但页面没动」的连续次数：用来给重复按止损。
        self._esc_ineffective = 0
        # 「点了按钮但页面没动」的连续次数，按动作名分开记。
        self._click_ineffective: dict[str, int] = {}
        # 已被证明「在这个页面上点了没用」的动作 ⇒ 动作名 -> 当时的页面身份。
        # 页面身份一变就重新放开（见 ``is_retired``）。
        self._retired_clicks: dict[str, str] = {}

    # ---- 动作 ----------------------------------------------------------------

    def act(
        self,
        action: str,
        perform: Callable[[], None],
        before_screen: np.ndarray,
    ) -> bool:
        """做一个动作，然后验收。返回「这一下生效了吗」。

        ``before_screen`` 是**动作前**那一帧（调用方刚截的）。
        生效判「页面身份变了」；降级时判「画面明显变了」。

        ⚠️ ``return_home_v2`` 里有 4 处 ``verifier.act(..., lambda: ...)`` 带
        ``# noqa: B023``：那些 lambda 定义在 ``while`` 循环里、引用当轮才赋值的局部
        变量，而 ``perform()`` 就在本方法里**当场同步调用**（见下面那行），取不到下一轮的
        值 —— ruff 只能看语法、判不出调用时机，是误报。**人工核过**才标的 noqa；
        哪天 ``act`` 改成延迟/批量执行，这 4 处就会变成真 bug（届时要改成
        ``lambda x=x:`` 把值绑进闭包）。
        """
        before = self._page_of(before_screen)
        if self._content_pixels and not before:
            raise SceneEvidenceUnconfirmed("原图回大厅动作来源未确认，未发送输入")
        self._runtime.log(
            f"模式=导航 流程=v2 动作={action} 状态=已发出 动作前页面={before or '未知'}"
        )
        with operation_basis(self._runtime, before_screen):
            perform()
        changed = self._wait_for_change(action, before, before_screen)
        self._record_click_verdict(action, changed, before)
        return changed

    # ---- 「点了没用」的止损 -----------------------------------------------------

    def _record_click_verdict(self, action: str, changed: bool, page: str) -> None:
        """记点击验收；同一页重复无效达到上限时停用动作，避免反复消耗预算。"""
        if changed:
            retry_recovered(self._runtime, "回大厅动作无效")
            self._click_ineffective.pop(action, None)
            self._retired_clicks.pop(action, None)
            return
        freeze_before_retry(self._runtime, "回大厅动作无效")
        count = self._click_ineffective.get(action, 0) + 1
        self._click_ineffective[action] = count
        if count < _MAX_INEFFECTIVE_CLICKS:
            return
        self._retired_clicks[action] = page
        self._runtime.log(
            f"模式=导航 流程=v2 动作={action} 连续无效={count} "
            f"页面={page or '未知'} 状态=停用该动作改走ESC兜底"
        )

    def is_retired(self, action: str, page: str) -> bool:
        """这个动作在**当前页面**上是否已被证明没用？页面一变就重新放开。

        为什么要跟着页面身份走：动作没用是「这一页上没用」，不是「永远没用」。
        卡在同一个 ``unknown`` 上时它一直停用（正是我们要的），一旦换了页
        （哪怕只是 ESC 退成功一层），旧结论立刻作废、动作重新可用。
        """
        retired_on = self._retired_clicks.get(action)
        if retired_on is None:
            return False
        if retired_on != page:
            self._retired_clicks.pop(action, None)
            self._click_ineffective.pop(action, None)
            return False
        return True

    def press_esc(
        self,
        back_count: int,
        before_page: str,
        before_screen: np.ndarray,
        reason: str,
    ) -> int:
        """按一次 ESC 并验收。返回新的计数。

        ``before_page`` 是**按 ESC 之前那一帧的页面名**（由主循环算好传进来），
        不要在这里再对画面调一次 ``observe`` 重算 —— 那是同一帧，结果必一致，
        重算只是白调一次识别；而且「点击验收」的判据对「识别被调了几次」是敏感的
        （``test_the_verdict_follows_the_page_identity_not_the_pixels`` 就靠这个钉死）。
        「按之前 vs 按之后」的页面名对比在 ``_wait_for_change`` 里做（那是**不同**的两帧，
        必须各认一次）。``before_screen`` 只留给降级分支做像素比对，正常路径不用它。

        ⚠️ **验收判「无效」时，不重复按同一个 ESC** —— 那正是本次要修的 bug。
        无效时把控制权交回主循环（它下一轮会重新识别当前页面，该走别的分支就走），
        同时立「连续无效」的止损：

        - 第 1 次无效：记日志，继续。可能只是转场慢，主循环重看一遍就知道了。
        - 连续第 2 次无效：说明 ESC 在这个页面上**根本不管用**（比如卡在某个
          不吃 ESC 的浮层上），再按下去只是烧预算 ⇒ **报错并留诊断**。

        为什么止损点选「2」而不是 8（上限）：8 次是留给「层数深、每层退一次」
        这种正常情况的；**同一条 ESC 连按两次都没反应是另一种故障**，
        跟层数无关。硬撑到 8 次只会把预算全烧在同一个死页面上，
        最后还是报错 —— 但那时日志里已经分不清是哪一次出的问题了。
        """
        back_count += 1
        if back_count > _MAX_BACKS:
            diagnostic = _save(self._runtime, "return_home_v2_failed")
            raise RuntimeError(
                f"返回首页失败：按 ESC {_MAX_BACKS} 次后仍未回到大厅；"
                f"已保存诊断 {diagnostic}"
            )
        self._runtime.log(
            f"模式=导航 流程=v2 动作=按ESC 原因={reason} "
            f"次数={back_count}/{_MAX_BACKS}"
        )
        before = before_page
        with operation_basis(self._runtime, before_screen):
            self._runtime.back("受控返回大厅")
        self._sleep(_ESC_SETTLE_SECONDS)
        if self._wait_for_change("按ESC", before, before_screen):
            retry_recovered(self._runtime, "回大厅动作无效")
            self._esc_ineffective = 0
            return back_count

        freeze_before_retry(self._runtime, "回大厅动作无效")
        self._esc_ineffective += 1
        self._runtime.log(
            f"模式=导航 流程=v2 动作=按ESC 原因={reason} 返回验收=无效 "
            f"动作前页面={before or '未知'} 连续无效={self._esc_ineffective} "
            "状态=不重复按同一个ESC"
        )
        if self._esc_ineffective >= 2:
            # ESC 连续两次无效，先复查模拟器输入通道再报告失败。
            self._runtime.ensure_input_channel()
            diagnostic = _save(self._runtime, "return_home_v2_esc_no_effect")
            note = getattr(self._runtime, "network_popup_note", None)
            network_note = note() if callable(note) else ""
            raise RuntimeError(
                f"返回首页失败：连按 {self._esc_ineffective} 次 ESC 页面都没有变化"
                f"（停在页面={before or '未知'}）{network_note}；"
                f"已保存诊断 {diagnostic}"
            )
        return back_count

    # ---- 内部 ----------------------------------------------------------------

    def _wait_for_change(
        self, action: str, before: str, before_screen: np.ndarray
    ) -> bool:
        """等页面身份确实变了才放行；超时就判「没生效」。"""
        if self._observe is not None and before:
            started = self._runtime.now()
            while True:
                screen = self._runtime.capture()
                if self._runtime.diagnostic_dir is not None:
                    self._runtime.save_current_frame(screen)
                current = self._page_of(screen)
                if current and current != before:
                    self._runtime.log(
                        f"模式=导航 流程=v2 动作={action} 点击验收=生效 "
                        f"从={before} 到={current} "
                        f"耗时={self._runtime.now() - started:.1f}秒"
                    )
                    return True
                if self._runtime.now() - started >= _VERIFY_TIMEOUT_SECONDS:
                    self._runtime.log(
                        f"模式=导航 流程=v2 动作={action} 点击验收=无效 "
                        f"页面={before} 已等={_VERIFY_TIMEOUT_SECONDS:.0f}秒"
                    )
                    return False
                self._sleep(self._poll_seconds)

        if self._content_pixels:
            raise SceneEvidenceUnconfirmed("原图回大厅未接入页面验收")
        self._log_downgrade_once()
        return _StableTwo.sees_change(before_screen, self._runtime.capture())

    def _page_of(self, screen: np.ndarray) -> str:
        observe = self._observe
        if observe is None:
            return ""
        try:
            return observe(screen) or ""
        except Exception as error:  # noqa: BLE001 —— 认不出不等于流程该崩
            if self._content_pixels:
                raise SceneEvidenceUnconfirmed("原图回大厅页面验收异常，停止后续输入") from error
            # ``observe`` 认不出来时会返回 ``unknown``/``invalid``，正常；
            # 真抛异常说明识别链路本身坏了 —— 不该让回家流程跟着崩，
            # 但**必须留痕**，否则又是「悄悄降级」。
            self._runtime.log(
                f"模式=导航 流程=v2 状态=页面识别异常 错误={error!r} 验收=降级"
            )
            return ""

    def _log_downgrade_once(self) -> None:
        if self._downgrade_logged:
            return
        self._downgrade_logged = True
        self._runtime.log(
            "模式=导航 流程=v2 状态=验收降级 "
            "原因=没有页面识别能力(observe 未接入) "
            "替代判据=整帧比对 说明=这不是正常路径，只是不让老调用方崩掉"
        )


def _at_lobby(
    screen: np.ndarray, templates: HomeReturnTemplates, *, content_pixels: bool = False,
) -> bool:
    """大厅判定：**双锚点组合**，与 ``navigation.observe()`` 同一套口径。

    单靠 ``lobby_story`` 不够 —— 它在大厅上 1.0000，但别的地方也可能像。
    要求「主线入口」与（「竞技场」或「战斗」）**同时**命中，取两者的低分。
    """
    # 与 navigation.observe() 同构：原模板或抗背景白字模板任一命中即可。
    story = _locate(screen, templates.lobby_story, "lobby_story", content_pixels=content_pixels) or _locate(
        screen, templates.lobby_story_tight_white, "lobby_story_tight_white", content_pixels=content_pixels,
    )
    if story is None:
        return False
    for name in ("lobby_arena", "lobby_battle"):
        template = getattr(templates, name, None)
        if template is None:
            continue
        secondary = _locate(screen, template, name, content_pixels=content_pixels)
        if secondary is not None:
            return True
    return False


# 「骑士团活动」整屏页（PC 专属）。区域照那两张图的实测包围盒留余量：
# 标题 bbox (103,152) 215x42；「点击关闭」bbox (933,1082) 92x21。
_ACTIVITY_TITLE_REGION = (60, 120, 340, 110)
_ACTIVITY_CLOSE_REGION = (820, 1040, 400, 80)
_ACTIVITY_TITLE_THRESHOLD = 0.82
_ACTIVITY_CLOSE_THRESHOLD = 0.85
# 「点击关闭」这一行字的搜索区，与主线 ``story._COMPLETE_CLOSE_REGION`` 必须一致：
# 同一张图、同一个控件，框换了就会两边各自漂移。
_NOTICE_CLOSE_REGION = (820, 700, 270, 140)
# 章节完成帧0.9553；远征胜利/等级提升/首领支援奖励反例0.9528/0.9145/0.8402。
# 仅在回大厅路径且 observed=unknown 时作为关闭位置。
_NOTICE_CLOSE_THRESHOLD = 0.85


def _activity_close_point(
    screen: np.ndarray, templates: "HomeReturnTemplates", *, content_pixels: bool = False,
) -> Optional[Match]:
    """「骑士团活动」页底部「点击关闭」。

    两张模板任一缺失时返回 None，跳过该识别。
    标题不成立 ⇒ 也返回 None —— **不许**只凭「有个关闭按钮」就点。
    """
    if (
        templates.knights_activity_title is None
        or templates.knights_activity_close is None
    ):
        return None
    title = _home_match(
        screen, templates.knights_activity_title, "knights_activity_title",
        _ACTIVITY_TITLE_REGION, _ACTIVITY_TITLE_THRESHOLD, content_pixels=content_pixels,
    )
    if title is None:
        return None
    return _home_match(
        screen, templates.knights_activity_close, "knights_activity_close",
        _ACTIVITY_CLOSE_REGION, _ACTIVITY_CLOSE_THRESHOLD, content_pixels=content_pixels,
    )


def _notice_close_point(
    screen: np.ndarray, templates: HomeReturnTemplates, *, content_pixels: bool = False,
) -> Match | None:
    """定位整屏通知的关闭控件，不作为页面身份判据；调用方须限定 observed=unknown。"""
    if templates.notice_close is None:
        return None
    return _home_match(
        screen, templates.notice_close, "notice_close",
        _NOTICE_CLOSE_REGION, _NOTICE_CLOSE_THRESHOLD, content_pixels=content_pixels,
    )


_CONTENT_REGIONS = {
    **LOBBY_CONTENT_REGIONS,
    "quick_menu_button": frame_geometry.ContentSearchRegion((1790, 0, 130, 103)),
    "quick_menu_tavern": frame_geometry.ContentSearchRegion((1590, 808, 230, 200)),
    "pause_icon": frame_geometry.ContentSearchRegion((1780, 0, 140, 98)),
    "pause_title": frame_geometry.ContentSearchRegion((850, 218, 240, 130)),
    "giveup_button": frame_geometry.ContentSearchRegion((700, 348, 500, 140)),
    "giveup_dialog_finish": frame_geometry.ContentSearchRegion((940, 608, 360, 140)),
    "knights_activity_title": frame_geometry.ContentSearchRegion((60, 68, 340, 110)),
    "knights_activity_close": frame_geometry.ContentSearchRegion((820, 988, 400, 80)),
    "notice_close": frame_geometry.ContentSearchRegion((820, 648, 270, 140)),
}


@contextmanager
def _home_window(
    screen: np.ndarray, name: str, region: tuple[int, int, int, int], *, content_pixels: bool,
) -> Iterator[tuple[np.ndarray, tuple[int, int, int, int], tuple[int, int], tuple[int, int]]]:
    if not content_pixels:
        yield screen, region, REFERENCE_SIZE, (0, 0)
        return
    search = _CONTENT_REGIONS[name]
    with trace_content_search(screen, search) as patch:
        size = search.rect[2:]
        yield patch, (0, 0, *size), size, search.rect[:2]


def _visible_quick_menu_button(
    screen: np.ndarray, template: np.ndarray, *, content_pixels: bool = False,
) -> Match | None:
    match = _locate(screen, template, "quick_menu_button", content_pixels=content_pixels)
    if match is None:
        return None

    if content_pixels:
        screen_width, screen_height = REFERENCE_SIZE
    else:
        screen_height, screen_width = screen.shape[:2]
    width = round(template.shape[1] * match.scale * screen_width / REFERENCE_SIZE[0])
    height = round(template.shape[0] * match.scale * screen_height / REFERENCE_SIZE[1])
    x, y = match.center
    region = (x - width // 2, y - height // 2, width, height)
    size = frame_geometry.RENDER_SIZE if content_pixels else (screen_width, screen_height)
    bright_blue = hsv_fraction(
        screen, region, size, lower=(90, 75, 175), upper=(125, 255, 255),
    )
    # 实拍的正常按钮约 31%～36% 为亮蓝，商店和购旗遮罩下为 0%。
    return match if bright_blue is not None and bright_blue >= 0.15 else None


def _home_match(
    screen: np.ndarray, template: np.ndarray, name: str, region: tuple[int, int, int, int],
    threshold: float, *, content_pixels: bool,
) -> Match | None:
    with _home_window(screen, name, region, content_pixels=content_pixels) as (pixels, box, size, origin):
        match = locate_with_fallback(
            name, pixels, template, threshold, region=box, reference_size=size,
            mode=MATCH_MODE_WHITE_MASK if name == "lobby_story_tight_white" else MATCH_MODE_RAW,
        )
        if match is None and name == "giveup_button":
            match = confirm_text_template(
                pixels, template, box, "放弃战斗", size, threshold=threshold, white_text=True,
            )
    if match is None or origin == (0, 0):
        return match
    return Match((match.center[0] + origin[0], match.center[1] + origin[1]), match.score, match.scale)


def _locate(
    screen: np.ndarray, template: np.ndarray, name: str, *, content_pixels: bool = False,
) -> Match | None:
    # 内容窗口与旧搜索窗口共用同一模板、原样优先和共享兜底；原图直接返回物理落点。
    return _home_match(screen, template, name, _REGIONS[name], _THRESHOLDS[name],
                       content_pixels=content_pixels)


def _save(runtime: Runtime, label: str) -> str:
    if runtime.diagnostic_dir is None:
        return "not-configured"
    return runtime.save_diagnostic(label)


class _StableTwo:
    """画面级变化比较仅用于缺少页面身份的降级验收。

    回大厅主循环使用按页面名的 StableObservation；_ActionVerifier 仅调用 sees_change。
    update/reset 保留为兼容接口。
    """

    _TOLERANCE = 3.0

    def __init__(self) -> None:
        self._previous: Optional[np.ndarray] = None

    def update(self, screen: np.ndarray) -> bool:
        previous = self._previous
        self._previous = screen
        if previous is None or previous.shape != screen.shape:
            return False
        difference = np.abs(
            screen.astype(np.int16) - previous.astype(np.int16)
        )
        return float(difference.mean()) <= self._TOLERANCE

    def reset(self) -> None:
        self._previous = None

    @classmethod
    def sees_change(cls, before: np.ndarray, after: np.ndarray) -> bool:
        """两帧「差得够明显吗」—— **只用于没有页面识别时的降级判据**。

        ⚠️ 别拿它当正常的验收判据：真帧实测同一页自己动也能差很多
        （``frac_gt8`` 到 0.9004），它会漏掉「页面没换但画面在动」，
        也会把「转场动画」误判成生效。正常路径一律走页面身份。
        """
        if before.shape != after.shape:
            return True
        difference = np.abs(
            after.astype(np.int16) - before.astype(np.int16)
        )
        return float(difference.mean()) > cls._TOLERANCE
