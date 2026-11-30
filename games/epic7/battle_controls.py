from enum import Enum

import cv2
import numpy as np


class BattleControls(Enum):
    AUTO_CONTROLS = "auto_controls"
    MANUAL_CONTROLS = "manual_controls"
    TRANSITION = "transition"


_REFERENCE_SIZE = (1982, 1132)
_CONTROL_ROI = (1400, 940, 520, 192)
_AUTO_CONTROL_CENTERS = (1505, 1623, 1740, 1858)
_MANUAL_CONTROL_CENTERS = (1534, 1683, 1834)

# ⚠️ 这里**只有一套布局**：模拟器与 PC 客户端通用。
#
# 曾经存在过一套「PC 专用坐标」（自动 1553/1674/1795/1918、手动 1599/1737/1885），
# 2026-09-28 已删除。它**不是平台差异** —— 那几个数字恰好等于上面这套坐标乘
# 1982/1920（=1.0323），是当初量在一张**被整帧拉伸过的老口径 PC 截图**上写下来的。
# 截图口径已于 2026-08-29 改为「客户区 1920×1080 原样贴入画布」，两边坐标逐像素一致
# （实测：同一模板在两个客户端的战斗帧上落点相差 1 像素）。
#
# ⇒ 不要因为「PC 上认不出」就往这里加第二套坐标。先按
# `docs/PC_TEMPLATE_MIGRATION.md` 第 1.2 节确认你手上的帧是不是老口径。


def _reference_frame(screen: np.ndarray) -> np.ndarray:
    if screen.shape[:2] == (_REFERENCE_SIZE[1], _REFERENCE_SIZE[0]):
        return screen
    return cv2.resize(screen, _REFERENCE_SIZE, interpolation=cv2.INTER_AREA)


def observe_battle_controls(screen: np.ndarray) -> BattleControls:
    """Classify stable lower-right battle controls, ignoring scene artwork."""
    frame = _reference_frame(screen)

    roi_x, roi_y, roi_width, roi_height = _CONTROL_ROI
    roi = frame[roi_y : roi_y + roi_height, roi_x : roi_x + roi_width]
    gray = cv2.cvtColor(roi, cv2.COLOR_RGB2GRAY)
    gray = cv2.GaussianBlur(gray, (5, 5), 1)
    detected = cv2.HoughCircles(
        gray,
        cv2.HOUGH_GRADIENT,
        dp=1.2,
        minDist=80,
        param1=120,
        param2=40,
        minRadius=40,
        maxRadius=82,
    )
    circles: list[tuple[int, int, int]] = []
    if detected is not None:
        circles = [
            (int(round(x)) + roi_x, int(round(y)) + roi_y, int(round(radius)))
            for x, y, radius in detected[0]
        ]
    if len(circles) > 8:
        return BattleControls.TRANSITION

    def aligned_count(
        expected_xs: tuple[int, ...],
        expected_y: int,
        radius_range: tuple[int, int],
        tolerance: int,
    ) -> int:
        return sum(
            1
            for expected_x in expected_xs
            if any(
                abs(x - expected_x) <= tolerance
                and abs(y - expected_y) <= tolerance
                and radius_range[0] <= radius <= radius_range[1]
                for x, y, radius in circles
            )
        )

    hsv = cv2.cvtColor(roi, cv2.COLOR_RGB2HSV)

    def has_auto_layout(expected_xs: tuple[int, ...], expected_y: int) -> bool:
        """自动布局 = 底座排确实存在 + 至少 1 格底座是**蓝色（有活人）**。

        底座颜色的语义（2026-09-20 用户澄清，别记错）：
        - **蓝色 = 这个英雄还活着**；
        - **红色 = 这个英雄已经阵亡**（底座变红变黑往下沉）。

        所以「亮」本身分两层，可靠度完全不同：
        - 蓝色（活人）才是「这局还在打」的证据；
        - 红色（阵亡）只说明「这是战斗里的底座排、有伤亡」，不能当活人算。

        而低存活局面的关键在**底座环**：阵亡后底座颜色失效，但底座的位置圈还在，
        所以「底座排是否存在」必须靠对齐圆判断，不能靠颜色数。
        2026-09-20 竞技场实测：`battle_auto_dead_three_live` 就是**活 1 亡 3、圆 4**
        —— 老逻辑「亮 >= 3 格」能撑住，只是因为把 3 个**红（阵亡）也算成了亮**；
        一旦红底座暗到认不出来（底座沉下去），就塌成「亮 1 格」→ 判不出自动战斗
        （详见 memory/topics/battle_auto_flip.md）。

        两道门槛取或：
        - `活 >= 1 且 圆 >= 3`：4 格底座环都在 ⇒ 必然是战斗画面，此时有 1 个活人就成立。
        - `亮 >= 3 且 圆 >= 2`：保留原判据兜底 —— 红底灵魂技/暗冷却槽上的图标会让霍夫圆
          漏检（实测 story/battle_auto_skill_cooldown 只剩 2 个圆），那种帧只能靠颜色数，
          这里红色必须照算（它证明的是「底座排在这」，不是「还有活人」）。
        """
        alive_bases, lit_bases = 0, 0
        for center_x in expected_xs:
            local_x = center_x - roi_x
            slot = hsv[1060 - roi_y :, local_x - 50 : local_x + 50]
            blue = (
                (slot[:, :, 0] >= 85)
                & (slot[:, :, 0] <= 135)
                & (slot[:, :, 1] >= 100)
                & (slot[:, :, 2] >= 70)
            )
            red = (
                ((slot[:, :, 0] <= 10) | (slot[:, :, 0] >= 170))
                & (slot[:, :, 1] >= 100)
                & (slot[:, :, 2] >= 45)
            )
            blue_hit = float(np.mean(blue)) >= 0.40
            red_hit = float(np.mean(red)) >= 0.25
            alive_bases += int(blue_hit)
            lit_bases += int(blue_hit or red_hit)
        aligned_rings = aligned_count(expected_xs, expected_y, (40, 60), 30)
        return (alive_bases >= 1 and aligned_rings >= 3) or (
            lit_bases >= 3 and aligned_rings >= 2
        )

    # 「圆 >= 3」本身就是手动布局的排他证据：手动 3 钮在 x 1440~1982 上最多
    # 只能擦到 2 个自动槽位（1534→1505、1834→1858，另有 2 个按钮落在槽位窗口外），
    # 所以放宽「亮 >= 1」不会被手动布局误命中；全库 176 张夹具 + 187 张实跑
    # 诊断图上，「圆 >= 3」只出现在真实战斗画面里。
    if has_auto_layout(_AUTO_CONTROL_CENTERS, 1047):
        return BattleControls.AUTO_CONTROLS

    manual_circle_count = aligned_count(
        _MANUAL_CONTROL_CENTERS, 1040, (55, 82), 38
    )
    if manual_circle_count != len(_MANUAL_CONTROL_CENTERS):
        return BattleControls.TRANSITION

    # The original full-frame mask only included this annulus at each center.
    yy, xx = np.ogrid[-75:76, -75:76]
    distance_squared = xx**2 + yy**2
    border = (distance_squared >= 55**2) & (distance_squared <= 75**2)
    local_y = 1040 - roi_y
    manual_border_hits = []
    for center_x in _MANUAL_CONTROL_CENTERS:
        local_x = center_x - roi_x
        brightness = hsv[local_y - 75 : local_y + 76, local_x - 75 : local_x + 76, 2]
        manual_border_hits.append(float(np.mean(brightness[border] > 120)) >= 0.35)

    legacy_canvas = not frame[:52].any() and not frame[:, 1920:].any()
    if all(manual_border_hits) or legacy_canvas:
        return BattleControls.MANUAL_CONTROLS
    return BattleControls.TRANSITION


def resolve_auto_state(
    controls: BattleControls, auto_icon_hit: bool
) -> BattleControls:
    """把「布局判据」与「右上角自动关图标」合并成一个判定。

    ## 为什么要合并（2026-10-09 月塔实跑事故）

    这两条路线的原始写法是**同一份复制粘贴**（tower / expedition / arena 各一份）：

        auto_state = {AUTO_CONTROLS: AUTO, MANUAL_CONTROLS: MANUAL,
                      TRANSITION: UNKNOWN}[controls]
        if auto is not None:
            auto_state = MANUAL          # 无条件信图标

    **同一份实现抄了三遍**，于是同一个 bug 也抄了三遍 —— 只是只有月塔的
    背景让图标分数掉进死区，才暴露出来。

    ## 两类证据的强弱

    **强证据**：``AUTO_CONTROLS``（底部四格底座全亮）。实测分离度极大 ——
    自动开 0.83/0.85/0.80/0.67，手动 0.08/0.18/0.17/0.16。四格底座是自动战斗
    特有的版面，命中即「自动确实开着」。

    **弱证据**：右上角「自动关闭」图标。它是共享模板（``story/auto_off.png``），
    底图是**亮灰背景**；叠在月塔那种深色书架背景上，分数会被压低到阈值附近。
    事故帧同一场战斗实测在 **0.77~0.81 之间抖**，而阈值恰好是 0.80。

    ## 事故时间线（同一场战斗，自动其实一直开着）

    ======================  ==========================  ========================
    时刻                     证据                        结论
    ======================  ==========================  ========================
    13:59:13                布局=auto 图标=None          AUTO  「已开启」  ✅
    13:59:29                布局=auto 图标=0.8055        MANUAL「点一下」  ❌ 余量 0.0055
    13:59:30                图标掉下阈                   UNKNOWN
    13:59:43                布局=manual 图标=None        MANUAL 无坐标 -> 判死
    ======================  ==========================  ========================

    13:59:29 那一击是**无中生有**：布局这个强证据明说自动开着，却因为图标
    擦着阈值过了 0.0055 就去点开关 —— 点了个不该点的，还把坐标弄丢了。

    ⇒ 规则：**图标只在布局看不出长相（``TRANSITION``）时才作数。**
    ``TRANSITION`` 时它必须兜底（否则那一帧停在「未知」，而「未知」按安全设计
    不许点自动，战斗会干等到超时）；布局已经给出 auto/manual 时，图标不改判。
    """
    if controls is BattleControls.TRANSITION and auto_icon_hit:
        return BattleControls.MANUAL_CONTROLS
    return controls


def battle_scene_visible(screen: np.ndarray) -> bool:
    """「这一帧是不是战斗画面」——全项目**唯一**的判据，分两层，谁也不能越权。

    ## 两层的关系（2026-11-29 明确）

    **第一层：右下角技能区的排版（强判据，唯一允许「肯定」的一层）**

    - 四格英雄底座 ⇒ 自动战斗排版 ⇒ 在战斗；
    - 三连技能按钮 ⇒ 手动战斗排版 ⇒ 在战斗。

    它回答的是「游戏把技能区排成了哪一种」，这是游戏规则，不是美术：换场景、换章节、
    换昼夜都不变。**它一开口就到此为止** —— 下面那层不许再来否决它。

    ⚠️ 这里原来对 AUTO 还要求「右上控制区白占比落在 8%~85%」，那是**弱判据推翻强判据**：
    暗色技能特效下右上那排图标几乎看不见，于是**明明认出了四格底座，却被判成不在战斗**。
    2026-11-29 实跑就撞在这类吃亏上（事故帧右上白占比只有 0.130、左侧行动条 0.091，
    两项都擦着门槛）。去掉这层否决的理由：`observe_battle_controls` 要求四个圆同时
    落在固定槽位（容差 30px）且至少一格是蓝色活人底座 —— 全库 176 张夹具 + 187 张
    实跑诊断图上，「圆 >= 3」只出现在真实战斗画面里，它自己就足够排他。

    **第二层：版面结构（弱判据，只许「否定」和「排除不了」）**

    只有第一层说不出话（技能演出盖住底座、转场、黑屏）时才上场：

    - 左侧行动条 + 右上控制区**都没有** ⇒ 这不是战斗页（否定）；
    - 两者都在 ⇒ **只能说「排除不了」**，按在战斗处理，因为此处的代价不对称：
      误判成"不在战斗"会让正在打的这一局被当成陌生页而中断，误判成"在"只是多看护几秒。

    ⚠️ 所以 `False` 的含义是「明确不是」，`True` 的含义是「是，或者排除不了」。
    调用方拿它做**看护与识别**时可以直接用；要用它当"证明"（例如确认某个点击生效），
    必须另有独立证据 —— 别把"排除不了"当"证明了"。
    """
    frame = _reference_frame(screen)
    hsv = cv2.cvtColor(frame, cv2.COLOR_RGB2HSV)
    controls = observe_battle_controls(screen)

    # ---- 第一层：强判据说话，弱判据不得否决 ----
    if controls in (BattleControls.AUTO_CONTROLS, BattleControls.MANUAL_CONTROLS):
        return True

    # ---- 第二层：只有第一层瞎了才问版面 ----
    def white_ratio(region: tuple[int, int, int, int]) -> float:
        x1, y1, x2, y2 = region
        roi = hsv[y1:y2, x1:x2]
        white = (roi[:, :, 1] <= 60) & (roi[:, :, 2] >= 160)
        return float(np.mean(white))

    pause_controls = white_ratio((1780, 45, 1920, 165))
    turn_order = white_ratio((0, 120, 140, 900))

    # 两块版面都不亮 ⇒ 明确不是战斗页。上限排除纯白加载帧与整块白色非战斗面板。
    if turn_order < 0.12:
        return False
    return 0.08 <= pause_controls <= 0.85
