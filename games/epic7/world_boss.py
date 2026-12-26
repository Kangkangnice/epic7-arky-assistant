"""骑士团世界首领战状态机及运行器。

主页优先检查每周贡献度宝箱，再判断剩余出战次数；配置队伍、战斗监督、
结算及等级奖励按页面证据推进。动作声明来源页及目标页或同页变化证据，
同页动作不得以原页面仍存在作为成功回执。

次数优先读取选择队伍按钮数字，无法读数才使用颜色判据；管理辅助队伍
按钮变体表示资源类结束。颜色兜底结合绝对绿像素比例与相对亮度，
避免淡入暗帧被误判为次数耗尽。

世界首领战的跳过锚点与通用战斗识别共同提供战斗证据。
跳过搜索区必须与剧情页同名控件隔离：标定战斗帧 0.9086、剧情反例 0.2803，
阈值 0.80；技能演出短暂隐藏 UI 不等于离开战斗。

两档每周宝箱分别使用模板与搜索区，形状和亮度比同时成立才允许领取。
第一档搜索区右边界用于隔离第二档；已领取宝箱可能仍有高形状分，
不能取消亮度检查。领取后以发光状态消失为同页证据，扫描未命中也记录实测分数。
体力补充复用公共生命之叶流程，不消耗钻石。
现行流程及验收范围见 docs/maintenance/world_boss.md。
"""

from dataclasses import asdict, dataclass, replace
from enum import Enum
from pathlib import Path
from time import sleep as default_sleep
from typing import Callable, Optional

import cv2
import numpy as np

from auto_game_unified.core import frame_geometry
from auto_game_unified.core.run_events import report_confirmed_units
from auto_game_unified.core.battle_supervisor import (
    AutoBattleState,
    BattleConfig,
    BattleObservation,
    BattleOutcome,
    BattleSupervisor,
    valid_game_frame,
    valid_game_frame_content,
)
from auto_game_unified.core.matcher import (
    Match,
    find_best_template,
    find_template,
    load_template,
    locate_with_fallback,
)
from auto_game_unified.core.recognition_trace import trace_content_search, trace_reference_window
from auto_game_unified.core.recovery import RecoveryGate
from auto_game_unified.core.runtime import (
    ResourceExhausted,
    Runtime,
    StaminaExhausted,
)
from auto_game_unified.core.supervisor import meaningful_change, meaningful_change_content
from auto_game_unified.games.epic7.battle_controls import (
    BattleControls,
    battle_scene_visible,
    battle_scene_visible_content,
    observe_battle_controls,
    observe_battle_controls_content,
)
from auto_game_unified.games.epic7.evidence.common import EvidenceState
from auto_game_unified.games.epic7.evidence.world_boss import (
    KNIGHTS_ENTRY_REGION,
    KNIGHTS_ENTRY_THRESHOLD,
    REFERENCE_SIZE as WORLD_BOSS_REFERENCE_SIZE,
    SHARED_TEXT_ANCHORS,
    build_world_boss_evidence,
)
from auto_game_unified.games.epic7.shared_text import (
    button_highlight_visible,
    confirm_text_template,
    find_foreground_white_text,
)
from auto_game_unified.games.epic7.knights_donation import KNIGHTS_GUILD_HOME_PAGE
from auto_game_unified.games.epic7.knights_support_digits import (
    glyph_boxes,
    glyph_score,
    normalize_glyph,
)
from auto_game_unified.games.epic7.resume_probe import ResumePoint
from auto_game_unified.games.epic7.route_action import RouteAction
from auto_game_unified.games.epic7.runner_base import ModeRunnerBase
from auto_game_unified.games.epic7.stamina import (
    STAMINA_REGIONS,
    StaminaBudget,
    load_stamina_templates,
    next_stamina_decision,
)
from auto_game_unified.games.epic7.unknown_screen import UnknownPage
from auto_game_unified.games.epic7.template_paths import is_template_root


class AttemptsExhausted(ResourceExhausted):
    """挑战次数自然耗尽或未开放；沿 ResourceExhausted 通道退出。
    实际结算场次由 battles_done 单独记录。
    """

    stop_label = "本次无法进入首领战"
    # 今日次数打完（或进场前就已用完）是内容到底的自然终点：结果词写「完成」，
    # 实际打了几场由 ``battles_done`` 如实报在轮次里，不用资源限制口径吓人。
    natural_end = True


class ConfirmedAttemptsExhausted(AttemptsExhausted):
    """按钮次数读数明确为零。"""

    stop_label = "今日次数已用完"


class AttemptsUnconfirmed(AttemptsExhausted):
    stop_label = "未确认首领战剩余次数"
    natural_end = False


class WorldBossState(Enum):
    HOME = "home"
    TEAM_SELECT = "team_select"
    TEAM_CONFIG = "team_config"
    BATTLE = "battle"
    RESULT = "result"
    LEVEL_REWARD = "level_reward"
    RESULT_CONFIRM = "result_confirm"


# 日志用画面名：state.value -> 中文画面描述
STATE_LABELS = {
    WorldBossState.HOME: "世界首领战主页",
    WorldBossState.TEAM_SELECT: "选择辅助队伍",
    WorldBossState.TEAM_CONFIG: "配置队伍",
    WorldBossState.BATTLE: "战斗中",
    WorldBossState.RESULT: "战斗结算",
    WorldBossState.LEVEL_REWARD: "战斗级别奖励",
    WorldBossState.RESULT_CONFIRM: "结算确认",
}


def state_label(state: WorldBossState) -> str:
    return STATE_LABELS.get(state, state.value)


# 操作位置取自双端原图，只有归档回放才投影到历史画布。奖励按钮优先使用文字中心。
CLICK_POINTS = {
    "open-team-select": (1781, 1000),   # 主页「选择队伍」
    "build-team": (1631, 986),         # 选择辅助队伍页「组成战斗队伍」
    "auto-configure": (246, 982),      # 配置队伍页「自动配置」
    "battle-start": (1376, 984),       # 配置队伍页「战斗开始」
    "open-level-reward": (1730, 984),  # 结算页「确认」→ 弹奖励
    "open-all-chests": (961, 942),      # 奖励弹窗「全部开启」
    "confirm-level-reward": (959, 942), # 奖励弹窗「确认」（同一按钮换字）
    "confirm-result": (1730, 984),     # 结算页「确认」→ 回主页
}

_LEVEL_REWARD_OPENED_PAGE = "战斗级别奖励（已开箱）"
_LEVEL_REWARD_BUTTON_TEXT = (880, 960, 160, 65)

# 选择队伍按钮绿色条带 ROI：基准画布 (1550,1066) 至 (1894,1099)。
SELECT_TEAM_BAR = (1550, 1066, 344, 33)

# 绿条判据（第一道）：绿色像素占比达到此值即认为按钮可点。
SELECT_TEAM_ENABLED_GREEN_RATIO = 0.10

# 绝对绿占比在淡入暗帧会下降：亮度减半时 0.5924→0.0102，低于 0.10。
# 相对亮度标定：可点 1.900~1.952、不可点 0.568~0.615，门槛 1.2。
# 两者为次数 OCR 未知时的颜色兜底，不等于可靠读到 0/2。
SELECT_TEAM_BAR_RELATIVE_V = 1.2

# HSV 绿色范围，与 fodder 判「亮色按钮」用的是同一套。
_GREEN_LOWER = np.array([35, 80, 90])
_GREEN_UPPER = np.array([90, 255, 255])


def _read_world_boss_crop(
    screen: np.ndarray, rect: tuple[int, int, int, int], reference_size: tuple[int, int],
    *, scale_endpoints: bool = False,
) -> np.ndarray:
    """Read a complete canonical interior ROI via the shared content geometry."""
    if reference_size == frame_geometry.REFERENCE_SIZE and screen.shape[:2] == reference_size[::-1]:
        return frame_geometry.crop_at_legacy_region(screen, rect)

    # Noncanonical callers retain the original rounding convention for each ROI.
    x, y, width, height = rect
    sx, sy = screen.shape[1] / reference_size[0], screen.shape[0] / reference_size[1]
    left, top = round(x * sx), round(y * sy)
    if scale_endpoints:
        right, bottom = round((x + width) * sx), round((y + height) * sy)
    else:
        right, bottom = left + round(width * sx), top + round(height * sy)
    return screen[top:bottom, left:right]


def _content_crop(
    screen: np.ndarray, region: tuple[int, int, int, int], reference_size: tuple[int, int],
) -> np.ndarray:
    if reference_size != frame_geometry.REFERENCE_SIZE:
        raise ValueError("raw World Boss ROI requires the declared reference geometry")
    with trace_reference_window(screen, screen, region) as patch:
        return patch


def _match_content_window(
    screen: np.ndarray, region: tuple[int, int, int, int],
    read: Callable[[np.ndarray, tuple[int, int, int, int], tuple[int, int]], Match | None],
    *, source: np.ndarray | None = None,
) -> Match | None:
    """Project a local hit from the actual search origin."""
    if source is None or source is screen:
        visible = frame_geometry.clip_legacy_region_to_render(region)
        if visible is None:
            raise ValueError("World Boss anchor outside game content")
        region = visible
        window = trace_content_search(screen, frame_geometry.ContentSearchRegion(visible))
    else:
        window = trace_reference_window(source, screen, region)
    with window as pixels:
        size = (pixels.shape[1], pixels.shape[0])
        match = read(pixels, (0, 0, *size), size)
    if match is None:
        return None
    return replace(match, center=(match.center[0] + region[0], match.center[1] + region[1]))


def _frame_value_mean(screen: np.ndarray, *, content_pixels: bool) -> float:
    values = cv2.cvtColor(screen, cv2.COLOR_RGB2HSV)[:, :, 2]
    if not content_pixels:
        return float(values.mean())
    # The threshold is calibrated against the complete reference area, including nominal zero margins.
    width, height = WORLD_BOSS_REFERENCE_SIZE
    return float(values.sum(dtype=np.uint64)) / (width * height)


def select_team_green_ratio(
    screen: np.ndarray, *, reference_size=WORLD_BOSS_REFERENCE_SIZE, content_pixels: bool = False,
) -> float:
    """量「选择队伍」按钮底板的绿色像素占比（0.0~1.0）。"""
    patch = (
        _content_crop(screen, SELECT_TEAM_BAR, reference_size) if content_pixels
        else _read_world_boss_crop(screen, SELECT_TEAM_BAR, reference_size)
    )
    if patch.size == 0:
        return 0.0
    mask = cv2.inRange(cv2.cvtColor(patch, cv2.COLOR_RGB2HSV), _GREEN_LOWER, _GREEN_UPPER)
    return float(mask.mean()) / 255.0


def select_team_bar_relative_v(
    screen: np.ndarray, *, reference_size=WORLD_BOSS_REFERENCE_SIZE, content_pixels: bool = False,
) -> float:
    """量「选择队伍」高亮带**相对整幅画面**的亮度比（对整屏压暗免疫）。

    淡入会把高亮带和背景**一起**压暗，比值几乎不变；按钮真变灰则是
    「背景照旧、高亮带塌掉」，比值掉到 0.6 上下。实测数据见
    ``SELECT_TEAM_BAR_RELATIVE_V`` 的注释与 ``runtime_logs/_wb_fade_probe.py``。
    """
    patch = (
        _content_crop(screen, SELECT_TEAM_BAR, reference_size) if content_pixels
        else _read_world_boss_crop(screen, SELECT_TEAM_BAR, reference_size)
    )
    if patch.size == 0:
        return 0.0
    frame_v = _frame_value_mean(screen, content_pixels=content_pixels)
    if frame_v <= 0.0:
        return 0.0
    band_v = float(cv2.cvtColor(patch, cv2.COLOR_RGB2HSV)[:, :, 2].mean())
    return band_v / frame_v


# 「每周贡献度」宝箱 #1（`27,500,000` 那一档）在画布上的位置与搜索区。
# 包围盒由用户 1920×1080 实拍截图按 (0,+52) 还原成画布后实测。
WEEKLY_CHEST_BOX = (1594, 308, 126, 128)
# 搜索区套住宝箱 #1，且右边界收在 1785 —— **不盖到进度条右侧的宝箱 #2**（x≈1755 起）。
# 搜索窗口的宽度就是锚点的一部分：放宽会把「是不是宝箱 #1 可领」变成赌注。
WEEKLY_CHEST_REGION = (1535, 250, 250, 250)

# 可领 / 未点亮的阈值。全库 193 张夹具实测（`runtime_logs/_wb_chest_build_assets.py`）：
# 可领 1.0000、未点亮的主页两版都是 0.6559、其它路线最高 0.4878。
# ⇒ 0.80 下方余量 0.14、上方余量 0.31。**改这个数前先重跑那个探针。**
WEEKLY_CHEST_THRESHOLD = 0.80

# 宝箱形状与亮度须同时满足：已领宝箱形状分实测 0.8069，高于 0.80。
# 227 帧标定：可领亮度比 2.013、已领 1.081；其他页最高 1.760，
# 但形状分只有 0.10~0.31，故不可只凭亮度判断。
WEEKLY_CHEST_BRIGHTNESS_RATIO = 1.5

# 宝箱是「同页动作」：点完不换页，只能靠它自己不再发光来判断生效。
# 有界收场 —— **真的点了**这么多次还在发光就不再点它（计数在 ``WorldBossRunner``
# 的点击后钩子里，不在状态机里，理由见 ``WorldBossStateMachine._chest_given_up``），
# 让流程继续走到「选择队伍」那一步正常收尾（次数用完 ⇒ 退出码 2），
# 而不是靠「回大厅重来」把整条路线拖住。
#
# ⚠️ 两个槽位**共用**这把尺子（谁先发光就先点谁，总共最多点这么多次）：
# 磨不动通常意味着判据本身出了偏差，此时两个槽位一起撒手是更保守的选择。
WEEKLY_CHEST_MAX_CLICKS = 3

# 第二宝箱对应 4400 万贡献度，中心 (1824,527)，局部峰值窗口 126×128。
# 第一宝箱模板在第二位置仅 0.5161；使用独立模板及 ROI。
# 234 帧标定：正例 1.0000、负例最高 0.4928、第一宝箱 0.4873、
# 未开启状态 0.2593；门槛 0.80。
WEEKLY_CHEST2_BOX = (1761, 463, 126, 128)
# 搜索区只套住 #2：x 上界 1920 就是模拟器渲染区的右边界，不再往外扩到画布黑边
# （黑边是固定内容，扩进去只会让搜索窗口失去「只框这一个槽位」的意义）。
WEEKLY_CHEST2_REGION = (1700, 440, 220, 320)


def weekly_chest_brightness_ratio(
    screen: np.ndarray,
    reference_size=WORLD_BOSS_REFERENCE_SIZE,
    *,
    box: tuple[int, int, int, int] = WEEKLY_CHEST_BOX,
    content_pixels: bool = False,
) -> float:
    """宝箱区亮度 ÷ 整幅画面亮度。发光时 ≈2.0，不发光时 ≤1.1。

    用比值而不是绝对亮度：整幅画面被压暗（淡入淡出）时两边一起降，比值不变
    —— 与 ``select_team_bar_relative_v`` 同一个思路。

    ``box`` 默认宝箱 #1；宝箱 #2 传 ``WEEKLY_CHEST2_BOX``（两档位置不同，
    这块区域必须跟着槽位走，否则量的是隔壁箱子）。
    """
    patch = (
        _content_crop(screen, box, reference_size) if content_pixels
        else _read_world_boss_crop(screen, box, reference_size)
    )
    if patch.size == 0:
        return 0.0
    frame_v = _frame_value_mean(screen, content_pixels=content_pixels)
    if frame_v <= 0.0:
        return 0.0
    box_v = float(cv2.cvtColor(patch, cv2.COLOR_RGB2HSV)[:, :, 2].mean())
    return box_v / frame_v


def find_weekly_chest(
    screen: np.ndarray,
    template: np.ndarray,
    *,
    region: tuple[int, int, int, int] = WEEKLY_CHEST_REGION,
    box: tuple[int, int, int, int] = WEEKLY_CHEST_BOX,
    reference_size=WORLD_BOSS_REFERENCE_SIZE,
    content_pixels: bool = False,
) -> Optional[Match]:
    """在主页「每周贡献度」面板里找**发光（可领）**的宝箱。命中返回 Match。

    两道取「与」：**形状像**（模板）**且在发光**（亮度比）。理由与实测数据见
    ``WEEKLY_CHEST_BRIGHTNESS_RATIO``。

    默认量的是宝箱 #1（`27,500,000`）；宝箱 #2（`44,000,000`）传自己的模板
    加 ``region=WEEKLY_CHEST2_REGION, box=WEEKLY_CHEST2_BOX`` ——
    两档的外观与位置都不同，**不能混用**（理由见 ``WEEKLY_CHEST2_BOX``）。
    """
    if (
        weekly_chest_brightness_ratio(screen, reference_size, box=box, content_pixels=content_pixels)
        < WEEKLY_CHEST_BRIGHTNESS_RATIO
    ):
        return None
    if content_pixels:
        return _match_content_window(
            screen, region,
            lambda pixels, area, size: find_template(pixels, template, WEEKLY_CHEST_THRESHOLD, area, size),
        )
    return find_template(
        screen,
        template,
        WEEKLY_CHEST_THRESHOLD,
        region=region,
        reference_size=reference_size,
    )


# 次数字符实测高 24~28、宽 10~16；按钮正文位于 x>=1700，排除在 ROI 外。
SELECT_TEAM_COUNT_REGION = (1555, 1038, 1680, 1082)

# 六张标定帧（0/2 三张、1/2、2/2、暗帧各一）：正确分 0.95~1.00，
# 错配最高 0.30（示例 0.287、0.047）；读取门槛 0.80。
SELECT_TEAM_COUNT_MIN_SCORE = 0.80

# 0/2 为次数耗尽，1/2、2/2 为仍有次数。
SELECT_TEAM_COUNT_DIGITS = (0, 1, 2)


def select_team_count_glyph(
    screen: np.ndarray, *, reference_size=WORLD_BOSS_REFERENCE_SIZE, content_pixels: bool = False,
) -> Optional[np.ndarray]:
    """切出「x/2」里**最左边那个数字**并归一化到统一画布；切不出返回 None。

    这里只负责「切字形」，不认识数字 —— 字形模板由 ``load_select_team_digits`` 提供，
    生成脚本 ``runtime_logs/_wb_digits_build.py`` 也调这个函数切样本，
    保证「造模板」与「读画面」走同一条路。
    """
    x0, y0, x1, y1 = SELECT_TEAM_COUNT_REGION
    region = (x0, y0, x1 - x0, y1 - y0)
    patch = (
        _content_crop(screen, region, reference_size) if content_pixels
        else _read_world_boss_crop(screen, region, reference_size, scale_endpoints=True)
    )
    if patch.size == 0:
        return None
    gray = cv2.cvtColor(patch, cv2.COLOR_RGB2GRAY)
    # 自适应阈值（Otsu）跟着这一帧的明暗自己定分割线，所以整屏压暗不影响切字：
    # 实测 2/2 帧压到 20% 亮度仍切出同一字形（读数 0.985）。
    _, binary = cv2.threshold(gray, 0, 255, cv2.THRESH_BINARY + cv2.THRESH_OTSU)
    # ⚠️ 交给 ``normalize_glyph`` 的必须是 **0/1 掩膜**（它内部会再乘 255）：
    # 传 0/255 会在 uint8 里 255*255 溢出回绕成 1，字模存下来就是一张几乎全黑的图。
    mask = (binary > 0).astype(np.uint8)
    boxes = glyph_boxes(mask)
    if not boxes:
        return None
    return normalize_glyph(mask, boxes[0])


def read_select_team_attempts(
    screen: np.ndarray,
    digits: dict[int, np.ndarray],
    *,
    reference_size=WORLD_BOSS_REFERENCE_SIZE,
    content_pixels: bool = False,
) -> Optional[int]:
    """优先读取 x/2 的次数，证据不足返回 None，不猜测数字。"""
    glyph = select_team_count_glyph(screen, reference_size=reference_size, content_pixels=content_pixels)
    if glyph is None:
        return None
    best_digit, best_score = None, -1.0
    for digit, template in digits.items():
        score = glyph_score(glyph, template)
        if score > best_score:
            best_digit, best_score = digit, score
    if best_score < SELECT_TEAM_COUNT_MIN_SCORE:
        return None
    return best_digit


def load_select_team_digits(template_dir) -> dict[int, np.ndarray]:
    """读 ``<template_dir>/digits/{0,1,2}.png`` 的次数字模。

    缺一个就抛：字模是判据的一部分，缺了会让「读数字」安静失效、退回那条会误判的
    颜色判据（「判据不许静默降级」）。
    """
    directory = template_dir / "digits"
    glyphs: dict[int, np.ndarray] = {}
    for digit in SELECT_TEAM_COUNT_DIGITS:
        path = directory / f"{digit}.png"
        if not path.exists():
            raise FileNotFoundError(
                f"缺世界首领战次数字模 {path}；「x/2 读到 0 才收工」这条判据依赖它，"
                "请用 runtime_logs/_wb_digits_build.py 重新生成"
            )
        image = load_template(str(path))
        glyphs[digit] = (image[:, :, 0] >= 128).astype(np.uint8) * 255
    return glyphs


def select_team_enabled(screen: np.ndarray, *, content_pixels: bool = False) -> bool:
    """次数 OCR 未知时，按绿占比或相对亮度判断按钮可用性。
    两项为或关系；暗帧可能压低绝对绿占比，不能改为同时满足。
    """
    if select_team_green_ratio(screen, content_pixels=content_pixels) >= SELECT_TEAM_ENABLED_GREEN_RATIO:
        return True
    return select_team_bar_relative_v(screen, content_pixels=content_pixels) >= SELECT_TEAM_BAR_RELATIVE_V


# 配置队伍页的「三队槽位区」（基准画布坐标）：1/2/3 队的底座与战斗力数字。
TEAM_SLOTS_ROI = (30, 660, 1450, 900)

# 队伍槽位区域细节量标定：空队伍 347~451、已配置样本 1181，门槛 700。
# 按钮颜色与配置状态无稳定对应；同为空队伍的样本可出现橙像素 784、
# 蓝像素 16767 等显著差异，因此不以按钮颜色验收配置。
TEAM_CONFIGURED_DETAIL = 700.0


def team_detail(
    screen: np.ndarray, *, reference_size=WORLD_BOSS_REFERENCE_SIZE,
    content_pixels: bool = False,
) -> float:
    """量队伍槽位区的画面细节量（拉普拉斯方差；越大越像「有头像」）。"""
    x0, y0, x1, y1 = TEAM_SLOTS_ROI
    region = (x0, y0, x1 - x0, y1 - y0)
    if content_pixels:
        return _team_detail(_content_crop(screen, region, reference_size))
    return _team_detail(_read_world_boss_crop(screen, region, reference_size, scale_endpoints=True))


def _team_detail(patch: np.ndarray) -> float:
    if patch.size == 0:
        return 0.0
    gray = cv2.cvtColor(patch, cv2.COLOR_RGB2GRAY)
    return float(cv2.Laplacian(gray, cv2.CV_64F).var())


def team_configured(screen: np.ndarray, *, content_pixels: bool = False) -> bool:
    """三队是否**真的**已经配好（槽位里有英雄，而不是空描边）。

    这是配置队伍页的**验收依据**：点了「自动配置」之后，只有当它变 True
    才允许推进到「战斗开始」—— 也就是「按一次、验收一次」。
    """
    return team_detail(screen, content_pixels=content_pixels) >= TEAM_CONFIGURED_DETAIL


# 战斗画面右上角「跳过 」的搜索区（画布坐标）。
# ⚠️ 这个**窗口宽度就是锚点的一部分**，别放大成整条右上角：
# 「跳过」这个图形与剧情播放页的跳过是同一个，但两页里它出现的位置不同
# （世界首领战 x≈1581~1682，剧情播放页 x≈1769~1886）。窗口收到 x<1760 之后，
# 剧情页从 0.8585 掉到 0.2803，而真实战斗帧仍是 0.9086 —— 间距 0.63。
BATTLE_SKIP_REGION = (1500, 55, 260, 110)

# 「跳过」阈值。全库 192 张夹具实测（`runtime_logs/_wb_battle_anchor_probe.py`）：
# 真实战斗帧 0.9086、boss 技能演出帧 0.2529（UI 整块隐藏，预期不命中）、
# 本路线其它页最高 0.3607（knights_signin_popup）、跨路线最高 0.3815。
# ⇒ 0.80 下方余量 0.44，上方余量 0.11。
BATTLE_SKIP_THRESHOLD = 0.80


def find_world_boss_skip(
    screen: np.ndarray,
    template: np.ndarray,
    *,
    reference_size=WORLD_BOSS_REFERENCE_SIZE,
    content_pixels: bool = False,
) -> Optional[Match]:
    """共享「跳过」视觉与文字证据（两端同一份模板与阈值）。"""
    if content_pixels:
        # The battle supervisor still accepts reference points from every route.
        with trace_reference_window(screen, screen, BATTLE_SKIP_REGION) as pixels:
            size = pixels.shape[1], pixels.shape[0]
            hit = _find_skip(pixels, template, (0, 0, *size), size)
        if hit is None:
            return None
        x, y, _, _ = frame_geometry.visible_reference_region(BATTLE_SKIP_REGION)
        return replace(hit, center=(x + hit.center[0], y + hit.center[1]))
    return _find_skip(screen, template, BATTLE_SKIP_REGION, reference_size)


def _find_skip(screen, template, region, reference_size) -> Match | None:
    match = find_template(
        screen,
        template,
        BATTLE_SKIP_THRESHOLD,
        region=region,
        reference_size=reference_size,
    )
    if match is None:
        return confirm_text_template(
            screen, template, region, "跳过", reference_size
        )
    return match


def world_boss_battle_visible(
    screen: np.ndarray,
    template: np.ndarray,
    *,
    reference_size=WORLD_BOSS_REFERENCE_SIZE,
    content_pixels: bool = False,
) -> bool:
    """这一帧是不是「世界首领战的战斗画面」。

    两条独立判据取或：

    - ``battle_scene_visible``：竞技场/远征那套「4 格底座 + 左侧行动顺序」布局
      （世界首领战的某种演出帧会命中这里）；
    - 右上角「跳过 」命中：世界首领战团本布局的**唯一稳定锚点**
      （`battle_scene_visible` 在这种帧上恒为 False，见模块 docstring）。
    技能演出帧两条都不命中是**预期行为**：那种帧 UI 整块隐藏，靠下一帧复位看门狗。
    """
    scene_visible = battle_scene_visible_content if content_pixels else battle_scene_visible
    if scene_visible(screen):
        return True
    return find_world_boss_skip(
        screen, template, reference_size=reference_size, content_pixels=content_pixels
    ) is not None

@dataclass(frozen=True)
class WorldBossAction(RouteAction):
    """世界首领战动作；由 RouteAction 声明来源、出口或页内变化证据。"""
    in_page_evidence: str = ""


@dataclass(frozen=True)
class WorldBossTemplates:
    knights_title: np.ndarray
    worldboss_title: np.ndarray
    select_team_button: np.ndarray
    # 次数用完/未开放时右下角按钮的变体：「管理辅助队伍」。
    manage_support_team: np.ndarray
    team_select_title: np.ndarray
    team_config_auto: np.ndarray
    level_reward_title: np.ndarray
    result_title: np.ndarray
    # 战斗画面右上角的「跳过 」（点它衔接到结算页，也是战斗画面的识别锚点）。
    battle_skip: np.ndarray
    # 主页「每周贡献度」宝箱 #1 的**可领（发光）**外观。未点亮时同位置得分掉到 0.66。
    weekly_chest: np.ndarray
    # 宝箱 #2 的**可领（发光）**外观。与 #1 不是同一个形状（#2 对 #1 的模板只有
    # 0.5161），所以必须是各自一份模板与各自的搜索区。未到档时得分 0.2593。
    weekly_chest2: np.ndarray
    # 「世界首领辅助队伍奖励」弹窗标题，用来把压暗的主页叠层排除在 home 之外。
    support_reward_popup: np.ndarray
    stamina_popup: np.ndarray
    stamina_material: np.ndarray
    stamina_confirm: np.ndarray
    # 「选择队伍」按钮上「x/2」的次数字模（0/1/2）：读到 0 才算次数用完。
    digits: dict
    threshold: float = 0.80
    evidence: object = None
    knights_entry: np.ndarray | None = None


def build_world_boss_templates(template_dir: Path) -> WorldBossTemplates:
    template_root = template_dir.parent

    def load(name: str) -> np.ndarray:
        return load_template(str(template_dir / f"{name}.png"))

    return WorldBossTemplates(
        knights_title=load("knights_title"),
        worldboss_title=load("worldboss_title"),
        select_team_button=load("select_team_button"),
        manage_support_team=load("manage_support_team"),
        team_select_title=load("team_select_title"),
        team_config_auto=load("team_config_auto"),
        level_reward_title=load("level_reward_title"),
        result_title=load("result_title"),
        battle_skip=load("battle_skip"),
        weekly_chest=load("weekly_chest_lit"),
        weekly_chest2=load("weekly_chest2_lit"),
        support_reward_popup=load_template(
            str(template_root / "navigation" / "worldboss_support_reward_title.png")
        ),
        **asdict(load_stamina_templates(template_root / "story")),
        digits=load_select_team_digits(template_dir),
        evidence=build_world_boss_evidence(template_dir),
        knights_entry=(
            load_template(str(template_root / "navigation" / "worldboss_entry.png"))
        ),
    )


# evidence 页面键 -> 状态机状态。判定顺序就是这个元组的顺序。
_PAGE_STATES = (
    ("world_boss.level_reward", WorldBossState.LEVEL_REWARD),
    ("world_boss.result", WorldBossState.RESULT),
    ("world_boss.team_select", WorldBossState.TEAM_SELECT),
    ("world_boss.team_config", WorldBossState.TEAM_CONFIG),
    ("world_boss.home", WorldBossState.HOME),
)


class WorldBossStateMachine:
    """世界首领战一轮循环的纯视觉决策。

    页面识别使用 ``evidence/world_boss.py`` 的页面证据组合，不从状态机上下文推定页面。
    """

    _REFERENCE_SIZE = WORLD_BOSS_REFERENCE_SIZE
    _THRESHOLD = 0.80
    _REGIONS = {
        "knights_title": (0, 30, 500, 180),
        "worldboss_title": (0, 30, 500, 180),
        "select_team_button": (1450, 990, 532, 130),
        "manage_support_team": (1450, 990, 532, 130),
        "team_select_title": (0, 140, 520, 140),
        "team_config_auto": (100, 1000, 300, 110),
        "level_reward_title": (600, 120, 800, 160),
        "result_title": (1400, 50, 400, 110),
        "support_reward_popup": (700, 262, 520, 80),
        **STAMINA_REGIONS,
    }

    def __init__(
        self,
        templates: WorldBossTemplates | Path,
        *,
        initial_state: WorldBossState = WorldBossState.HOME,
        content_pixels: bool = False,
    ) -> None:
        self.templates = (
            build_world_boss_templates(templates)
            if is_template_root(templates)
            else templates
        )
        self.state = initial_state
        self.content_pixels = content_pixels
        if self.templates.evidence is not None:
            self._REGIONS = {
                key: atom.region for key, atom in self.templates.evidence.atoms.items()
            }
            self._REGIONS.update(STAMINA_REGIONS)
            self._THRESHOLD = min(
                atom.threshold for atom in self.templates.evidence.atoms.values()
            )
        self.completed_cycles = 0
        # 保留本次自然收工依据，供结果汇总与视觉判据复核。
        self.stop_basis = ""
        self.stamina_replenished = 0
        # 体力预算由 Runner 按路线选项注入；默认「使用、不限」。
        self.stamina_budget = StaminaBudget()
        self.auto_click_attempted = False
        self._confirmed_page = ""
        self._stamina_material_clicked = False
        # 「本轮别再碰那个宝箱了」的标记，由 Runner 在**点够次数仍不消失**后置位
        # （见 ``WorldBossRunner._WEEKLY_CHEST_MAX_CLICKS``）。
        # ⚠️ 计数不能做在状态机里：主循环在等重试窗口的那几秒里会反复调用
        # ``next_action``，状态机数的是「被问了几次」而不是「点了几次」，
        # 上限值对不上真实点击（实测 3 次上限会在第 2 次点击后就撒手）。
        self._chest_given_up = False
        # 本次停在主页时「宝箱扫描」的一句话结论（**只用于写日志**，见
        # ``_chest_scan_report``）。离开主页要去别处时清空，下次回主页重新量。
        self._chest_scan_note = ""
        # 「接力」进来的落点；None = 本轮是正常从主页开始的。Runner 靠它认出
        # 「这一局不是本进程点开的，但已经打起来了」⇒ 跳过状态机直接交战斗监督。
        self.resumed_from: Optional[WorldBossState] = None

    def resume_from(self, state: WorldBossState) -> None:
        """接管已确认的当前业务进度，保留接力来源并清空旧页面确认。"""
        self.state = state
        self.resumed_from = state
        self._confirmed_page = ""

    def _confirm_page(self, page: str) -> None:
        """登记当前已确认页面，供主循环核对动作转场。"""
        self._confirmed_page = page

    def _action(
        self,
        name: str,
        *,
        source_page: str,
        reason: str,
        target_pages: tuple[str, ...] = (),
        in_page_evidence: str = "",
        advance_any: bool = False,
        point: tuple[int, int] | None = None,
    ) -> WorldBossAction:
        """构造动作并登记出处，确保转场契约有对账依据。

        ``target_pages`` 默认空 = 「这个动作不换页」。⚠️ 同页动作**不要**写
        ``target_pages=(本页,)``：那样 ``_transition_completed`` 永远返回 True，
        验收形同虚设，分不出「点了没生效」和「点了生效了」。

        **同页动作必须填 ``in_page_evidence``** —— 填「点完这一页会有什么变化能证明它生效了」。
        它和 ``target_pages`` 二选一，本路线的 Runner 已打开机器强制
        （``_REQUIRE_TRANSITION_CONTRACT``），**两个都空会在发动作前报错**。

        ``point`` 为 None 时按 ``CLICK_POINTS`` 查表；调用方也可显式传坐标
        （体力弹窗的两个步骤的坐标是运行期算出来的，不在表里）。
        """
        self._confirm_page(source_page)
        return WorldBossAction(
            name=name,
            point=point if point is not None else frame_geometry.point_for_capture(
                CLICK_POINTS[name], content_pixels=self.content_pixels,
            ),
            content_pixels=self.content_pixels,
            source_page=source_page,
            target_pages=target_pages,
            reason=reason,
            in_page_evidence=in_page_evidence,
            advance_any=advance_any,
        )

    _TEAM_ANCHORS = ("team_select_title", "team_config_auto", "stamina_popup")

    def _locate(self, screen: np.ndarray, name: str) -> Optional[Match]:
        if getattr(self.templates, name, None) is None:
            return None
        if self.content_pixels:
            match = self._locate_content_anchor(screen, name)
            if match is None and name == "level_reward_title":
                return self._read_white_text(screen, (720, 175, 565, 160), "战斗级别奖励")
            return match
        if name in self._TEAM_ANCHORS and self._REFERENCE_SIZE == frame_geometry.REFERENCE_SIZE:
            render = frame_geometry.canonical_render_view(screen)
            if render is not None:
                return self._locate_content_anchor(render, name, source=screen)
        return self._locate_in_window(screen, name, self._REGIONS[name], self._REFERENCE_SIZE)

    def _locate_content_anchor(
        self, render: np.ndarray, name: str, *, source: np.ndarray | None = None,
    ) -> Match | None:
        return _match_content_window(
            render, self._REGIONS[name],
            lambda pixels, box, size: self._locate_in_window(
                pixels, name, box, size, include_level_reward_text=False,
            ),
            source=source,
        )

    def _locate_in_window(
        self, screen: np.ndarray, name: str, region: tuple[int, int, int, int],
        reference_size: tuple[int, int], *, include_level_reward_text: bool = True,
    ) -> Optional[Match]:
        template = getattr(self.templates, name, None)
        if template is None:
            return None
        # 走 ``locate_with_fallback``（与导航层、视觉诊断**同一把尺子**）：原样先比，
        # 不过阈才按 ``SMOOTH_FALLBACK_ANCHORS`` / ``SCALE_FALLBACK_ANCHORS`` 补一次。
        # 名字不在任何名单里时，这里的判定与从前逐字节一致。
        match = locate_with_fallback(
            name,
            screen,
            template,
            self._THRESHOLD,
            region=region,
            reference_size=reference_size,
        )
        if match is None and name in SHARED_TEXT_ANCHORS:
            match = confirm_text_template(
                screen, template, region,
                SHARED_TEXT_ANCHORS[name], reference_size,
            )
        if match is None and name == "level_reward_title" and include_level_reward_text:
            return find_foreground_white_text(
                screen, (720, 175, 565, 160), "战斗级别奖励", self._REFERENCE_SIZE,
            )
        if match is None and name == "result_title":
            # 半透明结算面板的底色随战斗画面变化。原匹配失败时在本页区域以
            # 前景白字确认；页面组合仍排除战斗级别奖励面板。
            return find_foreground_white_text(
                screen, region, SHARED_TEXT_ANCHORS[name],
                reference_size,
            )
        return match

    def _read_white_text(
        self, screen: np.ndarray, region: tuple[int, int, int, int], literal: str,
    ) -> Match | None:
        if not self.content_pixels:
            return find_foreground_white_text(screen, region, literal, self._REFERENCE_SIZE)
        return _match_content_window(
            screen, region,
            lambda pixels, box, size: find_foreground_white_text(pixels, box, literal, size),
        )

    def _reward_button_visible(self, screen: np.ndarray, center: tuple[int, int]) -> bool:
        size = frame_geometry.RENDER_SIZE if self.content_pixels else self._REFERENCE_SIZE
        return button_highlight_visible(screen, center, size)

    def _level_reward_action(self, screen: np.ndarray) -> WorldBossAction | None:
        opened = self._read_white_text(screen, _LEVEL_REWARD_BUTTON_TEXT, "确认")
        unopened = self._read_white_text(screen, _LEVEL_REWARD_BUTTON_TEXT, "全部开启")
        if opened is not None and not self._reward_button_visible(screen, opened.center):
            opened = None
        if unopened is not None and not self._reward_button_visible(screen, unopened.center):
            unopened = None
        if opened is not None and unopened is None:
            self.state = WorldBossState.RESULT_CONFIRM
            return self._action(
                "confirm-level-reward",
                source_page=_LEVEL_REWARD_OPENED_PAGE,
                target_pages=(state_label(WorldBossState.RESULT),),
                reason="奖励已开箱，点「确认」关闭弹窗",
                point=opened.center,
            )
        if self.state is WorldBossState.RESULT_CONFIRM:
            self._confirm_page("")
            return None
        self.state = WorldBossState.LEVEL_REWARD
        if unopened is not None and opened is None:
            action = self._action(
                "open-all-chests",
                source_page=state_label(WorldBossState.LEVEL_REWARD),
                target_pages=(_LEVEL_REWARD_OPENED_PAGE,),
                reason="奖励弹窗「全部开启」，等待按钮换成「确认」",
                advance_any=True,
                point=unopened.center,
            )
            return action
        self._confirm_page("")
        return None

    def battle_visible(self, screen: np.ndarray) -> bool:
        """这一帧是不是世界首领战的战斗画面（含右上角「跳过」锚点）。"""
        return world_boss_battle_visible(
            screen, self.templates.battle_skip, content_pixels=self.content_pixels,
        )

    def observe_page(self, screen: np.ndarray) -> Optional[WorldBossState]:
        """优先识别战斗，再按 _PAGE_STATES 的页面证据顺序识别弹窗及业务页。
        世界首领战战斗证据含通用 HUD 或专用跳过按钮；无法识别返回 None。
        """
        if self.content_pixels:
            frame_geometry.require_render_frame(screen)
        if self.battle_visible(screen):
            return WorldBossState.BATTLE

        profile = getattr(self.templates, "evidence", None)
        if profile is None:
            return None
        flags = {
            key: self._locate(screen, key) is not None for key in profile.atoms
        }
        for page_key, state in _PAGE_STATES:
            if profile.page(page_key).evaluate(flags) is EvidenceState.SAFE:
                return state
        return None

    def at_knights_home(self, screen: np.ndarray) -> bool:
        """这一帧是不是**骑士团主页**（导航链的中间站，不是本路线的业务页）。

        正常装配使用共享世界首领战入口图标，避免只凭被遮住的骑士团标题接力。
        无入口模板的历史注入对象保留原标题画像判据。

        它不进 ``observe_page``：那一页没有「世界首领战要做什么」的决策，
        只有接力用得上（停在这一页就跳过「回大厅 → 进骑士团」那两级）。
        """
        if self.templates.knights_entry is not None:
            if self.content_pixels:
                return _match_content_window(
                    screen, KNIGHTS_ENTRY_REGION,
                    lambda pixels, area, size: find_template(
                        pixels, self.templates.knights_entry, KNIGHTS_ENTRY_THRESHOLD, area, size,
                    ),
                ) is not None
            return find_template(
                screen, self.templates.knights_entry, KNIGHTS_ENTRY_THRESHOLD,
                KNIGHTS_ENTRY_REGION, self._REFERENCE_SIZE,
            ) is not None
        profile = getattr(self.templates, "evidence", None)
        if profile is None:
            return False
        flags = {key: self._locate(screen, key) is not None for key in profile.atoms}
        return (
            profile.page("world_boss.knights_home").evaluate(flags)
            is EvidenceState.SAFE
        )

    def _handle_stamina(self, screen: np.ndarray) -> Optional[WorldBossAction]:
        decision = next_stamina_decision(
            screen, self._locate, material_clicked=self._stamina_material_clicked
        )
        if decision.status == "idle":
            if self._stamina_material_clicked:
                self.stamina_replenished += 1
                self.stamina_budget.consume()
                self._stamina_material_clicked = False
            return None
        if self.stamina_budget.exhausted:
            raise StaminaExhausted(self.stamina_budget.player_usage())
        # 体力弹窗的两个步骤都在弹窗内完成、**不换页**，所以不声明 target_pages
        # （同页写本页会让验收永远通过，见 TEAM_CONFIG 分支的说明）。
        # 验收依据写进 ``in_page_evidence``；实际判定仍由「下一帧重判画面」承担：
        # 弹窗还在 ⇒ next_action 继续返回该动作，按 45 秒窗口有界重试；
        # 弹窗消失 ⇒ 自然回到原页继续。
        if decision.status == "material":
            self._stamina_material_clicked = True
            return self._action(
                "stamina_material",
                point=decision.point,
                source_page="行动力不足弹窗",
                reason="选生命之叶卡片",
                in_page_evidence=(
                    "同一弹窗仍在，但阶段由「选材料」前进到「待确认」——"
                    "下一次 next_action 报出的是 stamina_confirm 而不是它"
                ),
            )
        if decision.status == "waiting":
            raise StaminaExhausted("生命之叶购买按钮不可用")
        return self._action(
            "stamina_confirm",
            point=decision.point,
            source_page="行动力不足弹窗",
            reason="点确认购买生命之叶",
            in_page_evidence=(
                "购买完成后弹窗自身的锚点消失（stamina_popup 不再命中），"
                "画面回到弹窗底下的业务页"
            ),
        )

    def observe_battle(
        self,
        screen: np.ndarray,
        previous_screen: np.ndarray | None,
    ) -> BattleObservation:
        observe_controls = observe_battle_controls_content if self.content_pixels else observe_battle_controls
        scene_visible = battle_scene_visible_content if self.content_pixels else battle_scene_visible
        frame_valid = valid_game_frame_content if self.content_pixels else valid_game_frame
        scene_changed = meaningful_change_content if self.content_pixels else meaningful_change
        controls = observe_controls(screen)
        auto_state = {
            BattleControls.AUTO_CONTROLS: AutoBattleState.AUTO,
            BattleControls.MANUAL_CONTROLS: AutoBattleState.MANUAL,
            BattleControls.TRANSITION: AutoBattleState.UNKNOWN,
        }[controls]
        # 结算标题或战斗级别奖励标题均可作为战斗出口证据。
        # 奖励覆盖底页时结算标题实测仅 0.7103，低于 0.80，故不可只认底页。
        result_visible = (
            self._locate(screen, "result_title") is not None
            or self._locate(screen, "level_reward_title") is not None
        )
        # 右上角「跳过」：既是「我在战斗画面」的锚点，也是把这一局推向结算的动作。
        # 交给监督去点（``allowed_action``），而不是在观察函数里直接点 ——
        # 监督有「点 4 次没进展就算失败」的有界重试账本，观察函数没有。
        skip = find_world_boss_skip(
            screen, self.templates.battle_skip, content_pixels=self.content_pixels,
        )
        return BattleObservation(
            pre_battle_visible=self._locate(screen, "team_select_title") is not None,
            battle_visible=scene_visible(screen) or skip is not None,
            result_visible=result_visible,
            frame_valid=frame_valid(screen),
            auto_state=auto_state,
            auto_evidence=f"布局={controls.value} 自动关图标=未使用(世界首领战默认自动)",
            auto_point=None,
            business_progress=(
                auto_state is AutoBattleState.AUTO
                and scene_changed(previous_screen, screen)
            ),
            allowed_action=None if skip is None else ("skip-battle", skip.center),
            pre_battle_business_visible=self._locate(screen, "stamina_popup") is not None,
        )

    def _find_claimable_chest(
        self, screen: np.ndarray
    ) -> tuple[Optional[Match], str]:
        """找出主页两个槽位里**正发光**的那个，返回 ``(命中, 槽位标签)``。

        #1 排在前面：两档同时可领时先领 #1、下一帧再领 #2，从左到右，日志也好读。
        两个槽位用各自的模板与搜索区（外观不同、位置不同，理由见 ``WEEKLY_CHEST2_BOX``）。
        """
        chest = find_weekly_chest(
            screen, self.templates.weekly_chest, content_pixels=self.content_pixels,
        )
        if chest is not None:
            return chest, "#1"
        chest = find_weekly_chest(
            screen,
            self.templates.weekly_chest2,
            region=WEEKLY_CHEST2_REGION,
            box=WEEKLY_CHEST2_BOX,
            content_pixels=self.content_pixels,
        )
        if chest is not None:
            return chest, "#2"
        return None, ""

    def _chest_scan_report(self, screen: np.ndarray) -> str:
        """记录两个宝箱槽位的形状分、亮度比及门槛，便于复核未命中原因。"""
        parts = []
        for slot, template, region, box in (
            ("#1", self.templates.weekly_chest, WEEKLY_CHEST_REGION, WEEKLY_CHEST_BOX),
            ("#2", self.templates.weekly_chest2, WEEKLY_CHEST2_REGION, WEEKLY_CHEST2_BOX),
        ):
            if self.content_pixels:
                best = _match_content_window(
                    screen, region, lambda pixels, area, size, tmpl=template: find_best_template(pixels, tmpl, area, size),
                )
            else:
                best = find_best_template(
                    screen, template, region=region, reference_size=self._REFERENCE_SIZE
                )
            shape = best.score if best is not None else 0.0
            lit = weekly_chest_brightness_ratio(
                screen, self._REFERENCE_SIZE, box=box, content_pixels=self.content_pixels
            )
            parts.append(f"{slot} 形状{shape:.2f}/亮度比{lit:.2f}")
        return (
            "宝箱扫描=" + "，".join(parts)
            + f"（可领门槛：形状≥{WEEKLY_CHEST_THRESHOLD} 且 亮度比≥{WEEKLY_CHEST_BRIGHTNESS_RATIO}）"
            "⇒ 这一屏未识别到可领宝箱"
        )

    def next_action(self, screen: np.ndarray) -> Optional[WorldBossAction]:
        stamina = self._handle_stamina(screen)
        if stamina is not None:
            return stamina

        page = self.observe_page(screen)

        if page is WorldBossState.LEVEL_REWARD:
            return self._level_reward_action(screen)

        if page is WorldBossState.RESULT:
            # 同一个「战斗结果」页，进来一次与从奖励弹窗回来一次要做的事不同：
            # 前者是「点确认弹奖励」，后者是「点确认回主页」。
            if self.state is WorldBossState.RESULT_CONFIRM:
                return self._action(
                    "confirm-result",
                    source_page=state_label(WorldBossState.RESULT),
                    target_pages=(state_label(WorldBossState.HOME),),
                    reason="奖励已领完，回结算页点确认回主页",
                )
            if self.state is WorldBossState.LEVEL_REWARD:
                self._confirm_page("")
                return None
            self.state = WorldBossState.RESULT
            return self._action(
                "open-level-reward",
                source_page=state_label(WorldBossState.RESULT),
                target_pages=(state_label(WorldBossState.LEVEL_REWARD), _LEVEL_REWARD_OPENED_PAGE),
                reason="结算页点确认弹出奖励",
            )

        if page is WorldBossState.TEAM_SELECT:
            self.state = WorldBossState.TEAM_SELECT
            return self._action(
                "build-team",
                source_page=state_label(WorldBossState.TEAM_SELECT),
                target_pages=(state_label(WorldBossState.TEAM_CONFIG),),
                reason="辅助队伍页点「组成战斗队伍」进配置队伍页",
            )

        if page is WorldBossState.TEAM_CONFIG:
            # 先验收队伍槽位细节量，再授权开战；配置不通过时仍在本页配置。
            self.state = WorldBossState.TEAM_CONFIG
            if not team_configured(screen, content_pixels=self.content_pixels):
                return self._action(
                    "auto-configure",
                    source_page=state_label(WorldBossState.TEAM_CONFIG),
                    reason="三队槽位为空=尚未自动配置",
                    in_page_evidence=(
                        "三队槽位被填上英雄（team_configured 由不成立变成成立）"
                    ),
                )
            return self._action(
                "battle-start",
                source_page=state_label(WorldBossState.TEAM_CONFIG),
                target_pages=(state_label(WorldBossState.BATTLE),),
                reason="队伍槽位区域通过配置判据，提交开战",
            )

        if page is WorldBossState.BATTLE:
            # 确认战斗页后交给监督，不再重发开战动作。
            self.state = WorldBossState.BATTLE
            self._confirm_page(state_label(WorldBossState.BATTLE))
            return None

        if page is WorldBossState.HOME:
            self.state = WorldBossState.HOME
            # 先处理可领宝箱，再判次数；即使读到 0/2 也不能跳过宝箱。
            chest, chest_slot = self._find_claimable_chest(screen)
            if chest is None and not self._chest_scan_note:
                # 保留未命中的实测分数，供收工依据和日志复核。
                self._chest_scan_note = self._chest_scan_report(screen)
            if chest is not None and not self._chest_given_up:
                # 同页动作（点完箱子不发光，页面不变）⇒ ``target_pages`` 留空。
                # 验收靠**页面内状态证据**：宝箱不再发光（同「自动配置」按钮橙→蓝）。
                # 点它多按一次没副作用，所以重试窗口用短尺子（见 ``_action_retry_seconds``）。
                return self._action(
                    "claim-weekly-chest",
                    source_page=state_label(WorldBossState.HOME),
                    point=chest.center,
                    reason=(
                        f"每周贡献度宝箱{chest_slot}发光"
                        f"（得分 {chest.score:.4f}）= 可领"
                    ),
                    in_page_evidence=(
                        "宝箱不再发光（weekly_chest 模板由命中变成不命中）"
                    ),
                )
            # 宝箱点击预算耗尽后不再追加输入，转入次数判定。
            # 判据及自然收工仍受主循环稳定确认约束。
            note, self._chest_scan_note = self._chest_scan_note, ""
            # 管理辅助队伍是独立按钮形态，优先于次数 OCR 与颜色兜底。
            if self._locate(screen, "manage_support_team") is not None:
                self.stop_basis = "主页按钮为「管理辅助队伍」"
                raise AttemptsExhausted(
                    "主页按钮为「管理辅助队伍」，未提供出战入口"
                    + (f"；{note}" if note else "")
                )
            # 优先读次数；仅 OCR 未知时使用颜色判据。
            attempts = read_select_team_attempts(
                screen, self.templates.digits, content_pixels=self.content_pixels,
            )
            if attempts is not None:
                if attempts <= 0:
                    self.stop_basis = f"主页按钮读到 {attempts}/2"
                    raise ConfirmedAttemptsExhausted(
                        f"主页按钮读到 {attempts}/2（今天次数已用完）"
                        + (f"；{note}" if note else "")
                    )
            elif not select_team_enabled(screen, content_pixels=self.content_pixels):
                self.stop_basis = "未确认「选择队伍」按钮可用，剩余次数未确认"
                raise AttemptsUnconfirmed(
                    self.stop_basis
                    + (f"；{note}" if note else "")
                )
            return self._action(
                "open-team-select",
                source_page=state_label(WorldBossState.HOME),
                target_pages=(state_label(WorldBossState.TEAM_SELECT),),
                reason=(
                    f"主页读到 {attempts}/2，点「选择队伍」进辅助队伍页"
                    if attempts is not None
                    else "主页点「选择队伍」进辅助队伍页"
                )
                + (f"；{note}" if note else ""),
            )

        # 战斗演出/过场：画面既不匹配任何已知页面，也不该乱点，等下一帧。
        if self.state is WorldBossState.BATTLE:
            return None
        # 认不出画面时清空对账依据：下一帧站在哪一页是未知的，拿旧页面去比对
        # 只会产生假契约（story 同样是清空后抛）。
        self._confirmed_page = ""
        raise UnknownPage(f"世界首领战画面[{state_label(self.state)}]未识别")

    def preview(self, screen: np.ndarray):
        snapshot = (
            self.state,
            self.completed_cycles,
            self.stamina_replenished,
            self.stamina_budget.used,
            self.auto_click_attempted,
            self._confirmed_page,
            self._stamina_material_clicked,
            self._chest_scan_note,
        )
        try:
            action = self.next_action(screen)
            return action, (self.state, self.completed_cycles)
        finally:
            (
                self.state,
                self.completed_cycles,
                self.stamina_replenished,
                self.stamina_budget.used,
                self.auto_click_attempted,
                self._confirmed_page,
                self._stamina_material_clicked,
                self._chest_scan_note,
            ) = snapshot


WORLD_BOSS_ENTRY_PAGE = "worldboss_home"
"""世界首领战主页在导航链上的页面名（``navigation._RESUME_ENTRY_PAGES`` 登记的就是它）。"""





# 可停靠的**业务页** -> 它在导航链上的落点。
#
# 顺序无关紧要：``observe_page`` 的页面组合已做过全库排他扫描，一次最多认出一页。
#
# 三类**刻意不接**：
# - ``RESULT_CONFIRM``：已看见开箱回执并允许关闭弹窗的内部进度，
#   不在 ``_PAGE_STATES`` 里。
# - 行动力不足弹窗：点「确认购买」要**消耗生命之叶**（不可逆）。而且它盖在底页上，
#   回大厅的那一下 Back 会先把弹窗关掉，下一帧探针就在底页接管了 —— 效果一样、更安全。
# - 骑士团主页：**不是**本路线的业务页，是导航链的中间站，单独判（它落 ``entry``）。
_RESUMABLE_ENTRIES: dict[WorldBossState, Optional[str]] = {
    WorldBossState.HOME: WORLD_BOSS_ENTRY_PAGE,
    WorldBossState.TEAM_SELECT: None,
    WorldBossState.TEAM_CONFIG: None,
    WorldBossState.RESULT: None,
    WorldBossState.LEVEL_REWARD: None,
}


def detect_resume_point(
    machine: WorldBossStateMachine,
    screen: np.ndarray,
) -> Optional[ResumePoint]:
    """世界首领战开局接力：认出用户停在哪一页，认不出返回 None。

    判据就是 ``machine.observe_page`` —— **与运行期同源**，不另定阈值、不加新锚点，
    所以不存在「接力认得出、跑起来认不出」的第二种口径。停在大厅 / 别的路线上返回
    None，调用方照旧走「回大厅 → 按路线导航」（失败关闭，与加这个功能之前一致）。

    **局内排第一**：``observe_page`` 内部先判战斗画面（``battle_scene_visible`` 或
    右上角「跳过」），所以「已经在打的那一局」不会被某个残留锚点抢走。落点状态是
    ``BATTLE``，``WorldBossRunner`` 靠 ``resumed_from`` 收到它就跳过状态机、
    直接把这一局交给战斗监督（不按 Back、不重新导航，奖励不丢）。

    ⚠️ **``RESULT`` 页是有歧义的**：同一个「战斗结果」画面，进来一次与从奖励弹窗回来
    一次要做的事不同（后者依赖已开箱的本轮进度），而接力只看
    到一帧、拿不到这个上下文。这里**保守取「奖励还没领」那一支**（拨 ``RESULT``），
    理由是三条：

    1. 两支点的是**同一个按钮**（``open-level-reward`` 与 ``confirm-result`` 都是
       (1730,1036)），所以猜错也不会误触别的功能、更不会点到危险按钮；
    2. 真停在结算页时，最可能的处境就是「刚打完、奖励还没领」；
    3. 万一猜反（奖励早已领完），游戏会直接回主页 ⇒ 下一帧 ``observe_page`` 认出
       ``HOME``，状态机自己拨正、继续往下跑。代价只是一次无效点击与一次「转场未完成」，
       **不丢奖励、不误点**。

    骑士团主页用 ``machine.at_knights_home`` 单独判：它是导航链的中间站，落 ``entry``
    让导航从该中间站继续执行。
    """
    page = machine.observe_page(screen)
    if page is WorldBossState.BATTLE:
        return ResumePoint("战斗中", WorldBossState.BATTLE)
    if page in _RESUMABLE_ENTRIES:
        return ResumePoint(state_label(page), page, _RESUMABLE_ENTRIES[page])
    if machine.at_knights_home(screen):
        return ResumePoint("骑士团主页", None, KNIGHTS_GUILD_HOME_PAGE)
    return None


class WorldBossRunner(ModeRunnerBase):
    """世界首领战固定循环 Runner（主循环协议见 ModeRunnerBase）。"""

    _MODE_LABEL = "世界首领战"
    _ORDINARY_TRANSITION_ACTIONS = frozenset({
        "open-team-select", "build-team", "open-level-reward",
        "open-all-chests", "confirm-level-reward", "confirm-result",
    })
    # 普通动作强制声明来源及目标页面或页内证据。
    _REQUIRE_TRANSITION_CONTRACT = True
    _TIMEOUT_SECONDS = {
        WorldBossState.HOME: 45,
        WorldBossState.TEAM_SELECT: 45,
        WorldBossState.TEAM_CONFIG: 45,
        WorldBossState.BATTLE: 120,
        WorldBossState.RESULT: 45,
        WorldBossState.LEVEL_REWARD: 45,
        WorldBossState.RESULT_CONFIRM: 45,
    }
    # 开战后交由战斗监督验收，防止主循环在战斗过程中重复开战。
    _BATTLE_ENTRY_ACTION = "battle-start"
    _CLICK_BEFORE_BATTLE = True
    _SETTLED_BATTLE_STATE = None  # 战斗入口靠上面两条，不走「无动作直接移交」
    # 同一个配置队伍页上，打不起来的战斗**最多重来这么多次**，超过就安全停止。
    # 2 次足够覆盖真实场景（体力弹窗交还一次后，补叶、再点就能开打）。
    _MAX_BATTLE_ATTEMPTS = 2
    # 「每周贡献度宝箱」的同名重试窗口。宝箱是**同页动作**：点完它就不发光了、页面不变，
    # 所以「还亮着」= 这一下没生效，该早一点再点 —— 用默认 45 秒会把领宝箱拖成两三分钟。
    # 点一个宝箱多按几次没有副作用（不是购买/确认类按钮），窗口短一点是安全的。
    # 每周宝箱是连续同页领取；奖励弹窗转场使用公共间隔。
    _WEEKLY_CHEST_RETRY_SECONDS = 3.0

    def __init__(
        self,
        machine: WorldBossStateMachine,
        runtime: Runtime,
        *,
        sleep: Callable[[float], None] = default_sleep,
        poll_seconds: float = 1.0,
        recovery_gate: RecoveryGate | None = None,
        battle_supervisor: BattleSupervisor | None = None,
        stamina_enabled: bool = True,
        stamina_limit: int | None = None,
    ) -> None:
        super().__init__(
            machine,
            runtime,
            sleep=sleep,
            poll_seconds=poll_seconds,
            recovery_gate=recovery_gate,
        )
        machine.stamina_budget = StaminaBudget(
            enabled=stamina_enabled, limit=stamina_limit
        )
        self.battle_supervisor = battle_supervisor or BattleSupervisor(
            runtime,
            self.recovery_gate,
            BattleConfig(
                mode="world_boss",
                mode_label="世界首领战",
                # 跳过只是加速，四次尝试后仍可等待自然结算，最长再等 120 秒。
                allowed_action_retry_seconds=5,
                allowed_action_failure_seconds=120,
                auto_action_failure_seconds=90,
            ),
            now=self.now,
            sleep=sleep,
        )
        self._battle_attempts = 0
        # 「宝箱真的点了几次」，见 ``WEEKLY_CHEST_MAX_CLICKS`` 与 ``_after_action_click``。
        self._chest_clicks = 0
        # 真正打到结算页的场次。这条路线靠「今日次数用完」收工，
        # machine.completed_cycles 恒为 0，不能拿它当场次。
        self.battles_done = 0

    def reported_cycles(self, completed: int) -> int:
        """汇总实际结算场次，不只采用状态机轮次计数。"""
        return max(int(completed), int(self.battles_done))

    def route_note(self) -> str:
        """汇总本次结算场次；零场时附上本次收工判据。"""
        if self.runtime.dry_run:
            return ""
        if not self.battles_done:
            basis = self.machine.stop_basis or "未记录结束依据"
            return f"{basis}，本轮未记录首领战结算"
        return f"完成首领战 {self.battles_done} 场"

    def _state_label(self, state: WorldBossState) -> str:
        return state_label(state)

    def _after_action_click(self, action) -> None:
        """按实际发出的宝箱点击计数，达到预算后停止追加领取输入。"""
        if getattr(action, "name", "") != "claim-weekly-chest":
            return
        self._chest_clicks += 1
        if self._chest_clicks >= WEEKLY_CHEST_MAX_CLICKS:
            self.machine._chest_given_up = True
            self.runtime.log(
                f"模式=世界首领战 宝箱=已发出 {self._chest_clicks} 次领取点击 "
                "处理=达到点击预算，停止追加领取输入，转入次数检查"
            )

    def _action_retry_seconds(self, action_name: str) -> float:
        if action_name == "claim-weekly-chest":
            return self._WEEKLY_CHEST_RETRY_SECONDS
        return super()._action_retry_seconds(action_name)

    def run(self, max_cycles: int | None = None) -> int:
        # 接力落在局内：先把这一局监督完再进主循环。空跑不碰战斗监督（干跑只观察）。
        # 用 getattr 而不是直接取属性：主循环协议里的状态机是鸭子类型
        # （测试里的 FakeMachine 只实现 preview/next_action），缺这个标记时按「没接力」处理。
        if (
            not self.runtime.dry_run
            and getattr(self.machine, "resumed_from", None) is WorldBossState.BATTLE
        ):
            self._resume_into_committed_battle()
        return super().run(max_cycles=max_cycles)

    def _resume_into_committed_battle(self) -> None:
        """接力直接落在局内：这一局不是本进程点开的，但已经打起来了。

        不能走 ``next_action`` 那条路：``BATTLE`` 分支只是「记下页面、返回 None」，
        那是给「刚点完战斗开始」用的；而开局就停在局内时**绝不能按 Back 回大厅** ——
        那是「已承诺战斗」的禁区，会把这一局白打。所以直接交给战斗监督等结算，
        跟点完「战斗开始」之后一样。

        ⚠️ 判据分不出「这是哪条路线的战斗」：``world_boss_battle_visible`` 里的
        ``battle_scene_visible`` 那一条在竞技场/远征/主线的战斗帧上同样成立
        （全库 17 张跨路线战斗夹具实测全部返回「战斗中」）。停在别的路线战斗里启动
        世界首领战，会先把这一局监督完再回大厅重新导航。这仍比老流程好：老流程在局内
        会一直卡在「未知画面等待唤醒」，直到返回大厅预算耗尽然后退出码 1。
        """
        self.runtime.log(
            "模式=世界首领战 开局=接力 页面=战斗中 "
            "动作=交由战斗监督等待结算 状态=不按Back不重新导航"
        )
        self._run_committed_battle(cycle=self.machine.completed_cycles + 1)

    def _run_committed_battle(self, *, cycle: int) -> BattleOutcome:
        """把已确认开打的这一局交给战斗监督，直到结算。

        返回 ``BattleOutcome`` 供主循环判断：``PRE_BATTLE_BUSINESS`` 表示战斗
        **没打起来**（又冒出战前业务弹窗，通常是体力不足），主循环会走有界重试。
        """
        outcome = self.battle_supervisor.run(
            self.machine.observe_battle,
            cycle=cycle,
        )
        if outcome is BattleOutcome.PRE_BATTLE_BUSINESS:
            self.machine.state = WorldBossState.TEAM_CONFIG
            return outcome
        if outcome is not BattleOutcome.RESULT_REACHED:
            raise RuntimeError(f"世界首领战战斗出现意外结果：{outcome.value}")
        self.battles_done += 1
        report_confirmed_units(self.runtime, self.battles_done)
        self.machine.state = WorldBossState.RESULT
        return outcome

    def _on_battle_handoff_failed(self, action: WorldBossAction, screen) -> bool:
        """「战斗开始」点了却没进战斗 ⇒ 有界重试，超限则安全停止。

        与竞技场 / 主线一致：打不起来**不是**「页面没认出来」，而是一个明确的
        业务失败 —— 记日志、留诊断、正常停止，绝不无限重交。
        """
        self._battle_attempts += 1
        if self._battle_attempts <= self._MAX_BATTLE_ATTEMPTS:
            self.runtime.log(
                f"模式={self._MODE_LABEL} 战斗未开启 "
                f"尝试={self._battle_attempts}/{self._MAX_BATTLE_ATTEMPTS} "
                "判断依据=点「战斗开始」后战斗画面未出现 "
                "动作=回配置队伍页重新确认队伍"
            )
            # 回到配置队伍页重新走一遍（两阶段判定会再验一次按钮颜色）。
            self.machine.state = WorldBossState.TEAM_CONFIG
            self.machine._confirmed_page = ""
            return False
        diagnostic = self.runtime.save_diagnostic("battle_start_never_entered", screen)
        self._save_failure_diagnostic(
            diagnostic,
            screen,
            action=action,
            attempt=self._battle_attempts,
            conclusion="多次点击战斗开始后始终未识别到战斗画面",
        )
        self.runtime.log(
            f"模式={self._MODE_LABEL} 停止=始终未识别到战斗画面 "
            f"尝试={self._battle_attempts}次 现场={diagnostic}"
        )
        raise RuntimeError(
            f"点「战斗开始」{self._battle_attempts} 次仍未确认进入战斗；"
            f"已安全停止并保存诊断 {diagnostic}"
        )

    def _on_battle_started(self) -> None:
        """这一局真的打起来了 ⇒ 重试账本清零（下一局重新计数）。"""
        self._battle_attempts = 0

    def _on_action_exhausted(self, action: WorldBossAction, screen) -> bool:
        if action.name == "stamina_confirm":
            self.resource_exhausted = True
            self.resource_reason = "多次确认补充体力后，仍未确认体力补充结果"
            self.runtime.log("模式=世界首领战 停止=多次确认补充体力后，仍未确认体力补充结果")
            return True
        return False
