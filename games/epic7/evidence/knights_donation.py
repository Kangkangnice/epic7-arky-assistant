"""骑士团捐赠视觉证据：模板、区域、阈值与页面组合。
业务决策见 games/epic7/knights_donation.py 及对应维护手册。

活动入口不依赖红点；仅处理资源支援与每周任务。
支援逐行读取持有和需求，未知或不足均不提交；可能直接出现奖励或先出现确认框。
只以明确奖励回执确认支援成功，瞬时材料不足提示不作稳定证据。
多按钮须扫描整列；双按钮夹具 support_page_two_buttons.png 分数为0.9360/0.9278。

## 页面互斥标定（203 张实测夹具）

可执行回归见 tests/test_knights_donation.py::EXPECTATIONS；输入统一 RGB。
BGR/RGB 不一致会扭曲分数，例如支援页签从 1.0000 降为 0.8195。


| 锚点 | 本路线最高 | 不该命中的帧里最高 | 余量 |
|---|---|---|---|
| ``activity_entry`` | 1.0000 | 0.3847（gift_support_popup） | +0.6153 |
| ``panel_title`` | 1.0000 | 0.7821（hero/reward_popup） | +0.2179 |
| ``request_support_button`` | 1.0000 | 0.3646（request_popup） | +0.6354 |
| ``support_one_button`` | 1.0000 | 0.5358（weekly_tasks_claimable） | +0.4642 |
| ``points_label`` | 1.0000 | 0.6852（reward_popup） | +0.3148 |
| ``claim_button`` | 1.0000 | 0.6650（weekly_tasks_claimed） | +0.3350 |
| ``popup_title`` | 1.0000 | 0.4123（fodder/special_book） | +0.5877 |
| ``flower_cell`` | 1.0000 | 0.8279（**本弹窗的选中态**） | +0.1721 |
| ``flower_cell_selected`` | 1.0000 | 0.7878（**本弹窗的未选中态**） | +0.2122 |
| ``popup_confirm`` | 1.0000 | 0.4162（story/battle_auto_off） | +0.5838 |
| ``reward_title`` | 1.0000 | 0.5446（shop_refresh/covenant_purchase） | +0.4554 |
| ``tab_resource_support`` | 1.0000 | 0.9181（每周任务页——页签文字本来就一直在） | 不排他，见下 |
| ``tab_weekly_tasks`` | 1.0000 | 0.9548（资源支援页，同上） | 不排他，见下 |

points_label 仅裁固定标题，不含变化点数；覆盖层反例0.6852，低于0.80。

### 本路线内部（11 张夹具）的对账 —— 比跨库更严的一把尺子

口径写在 ``tests/test_knights_donation.py::EXPECTATIONS``（**表就是断言**，改一处就红）：
它给每个锚点**显式声明**「必须过阈」和「必须不过阈」的夹具集合，两集合并集必须覆盖
全部 11 张 —— 不留「没表态」的格子。

| 锚点 | 阈值 | 正向最低 | 负向最高 | 余量 |
|---|---|---|---|---|
| ``activity_entry`` | 0.80 | **0.9259（有红点那张）** | 0.1563 | +0.7696 |
| ``request_support_button`` | 0.80 | 0.9578（确认框那一帧——**它没盖住右上角**） | 0.3646 | +0.5932 |
| ``support_one_button`` | 0.80 | 0.9360（两按钮那张里较高那个） | 0.5358 | +0.4002 |
| ``points_label`` | 0.80 | 0.9874 | 0.6852 | +0.3022 |
| ``claim_button`` | 0.80 | 1.0000 | 0.6650 | +0.3350 |
| ``popup_title`` | 0.80 | 1.0000 | 0.1900 | +0.8100 |
| ``flower_cell`` | 0.88 | 1.0000 | 0.8279（自己的选中态） | +0.1721 |
| ``flower_cell_selected`` | 0.85 | 1.0000 | 0.7878（自己的未选中态） | +0.2122 |
| ``popup_confirm`` | 0.80 | 1.0000 | 0.0422 | +0.9578 |
| ``reward_title`` | 0.80 | 1.0000 | 0.3203 | +0.6797 |
| ``support_confirm_title`` | 0.80 | 1.0000 | 0.2079（reward_popup） | +0.7921 |
| ``support_confirm_button`` | 0.80 | 1.0000 | 0.2166（weekly_tasks_claimable） | +0.7834 |

⚠️ **``activity_entry`` 余量最薄的地方是「有红点」那张、不是「无红点」那张**：
红点盖在图标左上角，把分数从 1.0000 压到 **0.9259**（对 0.80 只剩 +0.1259）。
11×11 的角标在 75×73 的模板里占 1.4% 的像素、吃掉 7.4% 的分数是正常的 ——
但以后红点若变大或位置上移，这里会**先顶到阈值**。

### 三张「**故意不排他**」的模板：它们只当点击目标

``panel_title`` 与两张页签在**五个活动子页上全部过阈**（panel_title 0.9764~1.0000、
tab_resource_support 0.8195~1.0000、tab_weekly_tasks 0.8464~1.0000）；
``panel_title`` 在确认框那一帧也过阈（0.9720 —— 确认框只盖住中间，左上角标题没被挡）。

- 同一段文字/标题在三个页签页上**本来就在**（页签只有高亮态不同），「排他」在物理上
  不成立，拿 ``min(正向) - max(负向)`` 算余量会得到负数 —— 那不是缺陷。
- 用途只有两处：``panel_title`` 是「活动界面里页签没认出来」的兜底锚点，两张页签是
  点击目标。**都不进 ``_PAGES``**，所以「在多页上命中」不构成串页风险。
- ⚠️ 两张页签是**低对比度**的（蓝底白字）：夹具里最低的是 ``support_page_two_buttons``
  （**0.8195 / 0.8464**），实拍淡入中途的帧上还会掉到 **0.8112 / 0.8194**
  （对 0.80 只剩 +0.011 / +0.019）。好消息是**匹配中心完全没动**：实拍帧上
  两张页签的中心恒为 ``(255,265)`` / ``(255,465)``，与分数无关 ⇒ 分数低的时候是
  「**不肯点**」（``_required`` 失败关闭、安全停止），不是「点错地方」。
  再加主循环有两帧稳定确认，淡入帧本来就不会被拿来发动作。

### 三个「命中是**对的**、不该当成误报」的特例

1. **``activity_entry`` 在别的路线的骑士团主页上必然命中** —— 骑士团主页在
   ``epic7_world_boss`` 组里也有两张夹具（``knights_home.png`` /
   ``knights_home_after_popup.png``），那是同一个页面。扫描表里把它们算进「本路线」。
2. **reward_title 不排他**：英雄奖励页也可达0.9989；须结合路线及前景正文，
   不凭通用标题单独授权业务成功或跨路线点击。
3. **``tab_resource_support`` / ``tab_weekly_tasks`` 是点击目标、不是页面锚点** ——
   同一段文字在别的页签页上也存在（只是没高亮），详见上面「故意不排他」那一节。

### 阈值

- 统一 ``0.80``；``panel_title`` 取 **0.85**（它在 ``hero/reward_popup`` 上实测
  0.7821，按 0.80 就只剩 0.018，太薄）。
- ``flower_cell`` 取 **0.88**、``flower_cell_selected`` 取 **0.85** ——
  这两张互为对方最强的干扰源（同一格子的两种状态），必须夹在 0.8279 与 0.7878 之上。
- **没有一处是按「凑一个好看的余量」调过阈值的**，除上面两条外全是默认 0.80。
  实测余量最薄的两处（``flower_cell`` +0.1721、``activity_entry`` 有红点那张 +0.1259）
  都在 0.12 以上。

## 角标：颜色及形态

本路线只用骑士团活动界面里的角标，**颜色不固定**（实测两种都有）：

| 画面 | 角标中心均值（RGB） | 色 | 尺寸/面积/填充率 |
|---|---|---|---|
| 左栏「每周任务」页签左侧 | ≈(19, 72, 176) | **蓝**（H≈102） | 17×17 / 219 / 0.758 |
| 每周任务「骑士团点数」可领档位左上（``weekly_tasks_claimable.png``，可领 500 分） | 同上 | **蓝** | 17×17 / 219 / 0.758 |
| 同上（现场帧 ``…_at_1500.png``，可领 1500 分，2026-09-26 采） | ≈(175, 71, 20) | **橙**（H≈28） | 17×17 / 219 / 0.758 |

角标可呈蓝或橙，不以色相为限制。主页暖棕墙区域可含16447个高饱和像素，
但亮度约98；采用 S≥120、V≥190。主页角标不参与入口决策。

| 帧 | 「每周任务」页签角标区 (78,432,40,40) | 里程碑带 (672,264,1101,50) |
|---|---|---|
| ``weekly_tasks_claimable.png``（可领，500 分） | 1 块 17×17 / 219 | 角标中心 **(1073,286)** |
| ``weekly_tasks_claimable_at_1500.png``（可领，1500 分，2026-09-26 新增） | 1 块 17×17 / 219 | 角标中心 **(1260,286)** |
| ``weekly_tasks_claimed.png``（已领完） | 0 | None |
| 资源支援页五张（``support_page`` / ``_scrolled`` / ``_two_buttons`` / ``_short_material`` / ``support_limit_full``） | 0 | None |
| 骑士团主页两张 / 弹窗三张 | 0 | None |

⇒ 判据走三步：① 掩膜 ``S≥120 & V≥190``（**不看色相**）→ ② 连通块
**面积 ∈ [60, 900]、宽高 ∈ [8, 32]、不贴 ROI 边界** → ③ **填充率（面积 ÷ 外接矩形）≥ 0.60**。

- **面积下限 60** 是必需的：里程碑领完之后原位置会留下 ``字体/宝箱`` 的碎片
  （实测面积 43 / 22 / 50 / 20），不卡就会把「已领」读成「可领」。
- 填充率0.60 排除里程碑带内绿字（0.193~0.286）、图标碎片（0.375）
  及已领绿勾（0.563）；实心角标为0.758。
- 决策只使用 milestone 搜索区；weekly_tab 与 dot_present() 保留供回归。

正向档位标定来自同一模拟器分辨率的500、1500分两帧；七档及双端覆盖
不由这两张样本推定，缺口见路线手册及关联 Issue。

## 实拍回归

全屏夹具 support_page_two_buttons.png、support_confirm.png、
weekly_tasks_claimable_at_1500.png 覆盖多按钮、确认框及中间档位。
历史实拍档案10帧扫描未见串页或未知，不等于当前双端验收。
activity_panel 缺独立实拍正例，仅用于识别活动界面后切回资源支援页签。
"""

from dataclasses import replace
from pathlib import Path

import cv2
import numpy as np

from auto_game_unified.core.matcher import overseas_text_enabled
from auto_game_unified.core.visual_evidence import VisualKind
from .common import AtomEvidence, EvidenceProfile, PageEvidence


REFERENCE_SIZE = (1920, 1080)

DEFAULT_THRESHOLD = 0.80

REGIONS = {
    # 骑士团主页左侧「骑士团活动」图标。
    "activity_entry": (20, 418, 150, 140),
    # 骑士团活动面板左上角标题（在活动界面里但页签认不出时的兜底锚点）。
    "panel_title": (60, 88, 300, 90),
    # 左栏两个页签（**只当点击目标**，不进 _PAGES，见模块 docstring）。
    "tab_resource_support": (160, 173, 190, 75),
    "tab_weekly_tasks": (160, 368, 190, 90),
    # 资源支援页右上角「请求支援」按钮：本页排他锚点，也是点击点。
    "request_support_button": (1470, 88, 360, 90),
    # 已提交请求的回执：列表第一行的「本人」标识，与灰色请求按钮共同使用。
    "request_owner": (1585, 240, 195, 102),
    # 资源支援列表右侧的绿色「支援 N 个」按钮候选；搜索区覆盖整列。
    # 列表会重排，必须动态定位且用实际完整按钮文字复核，不按固定行坐标点击。
    "support_one_button": (1520, 298, 310, 700),
    # 每周任务标题仅裁固定文字（46×258），不含变化点数。
    # 行剖面标题5~29、空白30~46、47起为图标及数字；含数字模板反例仅0.5366。
    "points_label": (450, 228, 340, 110),
    # 每周任务右侧的绿色「领取」按钮；搜索区罩住整列（任务行会随完成情况增删）。
    "claim_button": (1490, 328, 340, 620),
    # 「请求支援」弹窗标题。
    "popup_title": (200, 98, 260, 90),
    # 弹窗网格里「下级精灵之花」那一格：未选中态 / 选中态各一张。
    "flower_cell": (1500, 508, 250, 220),
    "flower_cell_selected": (1500, 508, 250, 220),
    # 弹窗底部绿色「请求支援」按钮。
    "popup_confirm": (1310, 848, 420, 110),
    # 游戏通用「获得奖励」弹窗标题（支援成功、每周任务领奖共用）。
    "reward_title": (830, 198, 260, 100),
    # 部分支援须先过资源确认框；标题与列表同文按钮分开定位。
    "support_confirm_title": (830, 238, 260, 90),
    "support_confirm_button": (940, 728, 360, 130),
}

THRESHOLDS = {key: DEFAULT_THRESHOLD for key in REGIONS}
THRESHOLDS["panel_title"] = 0.85
THRESHOLDS["flower_cell"] = 0.88
THRESHOLDS["flower_cell_selected"] = 0.85

REQUEST_SUPPORT_TEXT = "请求支援"

_TEMPLATE_PATHS = {key: f"{key}.png" for key in REGIONS}

_PAGES = (
    # ⚠️ 本元组的**顺序即「先判谁」的意图声明**（弹窗在前），但它不是判定顺序的
    # 权威 —— 真正决定 ``observe_page`` 走哪条的是 ``games/epic7/knights_donation.py``
    # 的 ``_PAGE_STATES``（两处必须一致）。``EvidenceProfile.pages`` 的消费方
    # （``page()`` / ``evaluate_pages()`` / 诊断报告）都是按 key 查的，与顺序无关。
    # 两个弹窗必须排在最前：它们盖在底页上，而模板匹配对「压暗」不敏感。
    # 实测奖励弹窗开着时，资源支援页的 request_support_button 掉到 0.3646、
    # 每周任务页的 points_label 掉到 0.6852 —— 都不会串页，但顺序上先判弹窗更稳。
    PageEvidence("knights_donation.reward_popup", required=("reward_title",)),
    PageEvidence(
        "knights_donation.request_popup",
        required=("popup_title",),
        # 标题 + 「花朵格子」两态之一：只认标题的话，任何写着「请求支援」四个字的
        # 地方都会命中（资源支援页自己那个按钮就叫这个名字，只是位置不同）。
        any_of=(("flower_cell", "flower_cell_selected"),),
    ),
    # 「支援资源」确认框：盖在资源支援列表上，所以必须排在 resource_support **之前**。
    PageEvidence("knights_donation.support_confirm", required=("support_confirm_title",)),
    PageEvidence("knights_donation.resource_support", required=("request_support_button",)),
    PageEvidence("knights_donation.weekly_tasks", required=("points_label",)),
    # 兜底：活动界面里但页签没认出来（例如停在「团员商店」上）。
    PageEvidence("knights_donation.activity_panel", required=("panel_title",)),
    # 首页放最后：它的锚点在左栏图标上，活动界面的左栏是页签、不是这个图标，
    # 实测活动各页对 activity_entry 只有 0.14~0.16。
    PageEvidence("knights_donation.guild_home", required=("activity_entry",)),
)

# ⚠️ 这里**故意不放**「页面键 -> 中文名」的对照表：日志用的页面名由
# ``games/epic7/knights_donation.py::STATE_LABELS`` 独家所有，状态机的
# ``source_page`` / ``target_pages`` 全部从它派生（``state_label``）。
# 两处各留一张表迟早会漂移 —— 而主循环的转场对账只做**字符串相等**，
# 一旦漂移就是「转场永远验收不通过」而不是报错。


_VISUAL_KINDS = {
    "activity_entry": VisualKind.ICON,
    "panel_title": VisualKind.TEXT,
    "tab_resource_support": VisualKind.TEXT,
    "tab_weekly_tasks": VisualKind.TEXT,
    "request_support_button": VisualKind.COMPOSITE,
    "request_owner": VisualKind.TEXT,
    "support_one_button": VisualKind.STATE,
    "points_label": VisualKind.TEXT,
    "claim_button": VisualKind.STATE,
    "popup_title": VisualKind.TEXT,
    "flower_cell": VisualKind.STATE,
    "flower_cell_selected": VisualKind.STATE,
    "popup_confirm": VisualKind.TEXT,
    "reward_title": VisualKind.TEXT,
    "support_confirm_title": VisualKind.TEXT,
    "support_confirm_button": VisualKind.TEXT,
}

# 「获得奖励」是多种弹窗共用的标题，低通会把「英雄传送奖励」等同款抬到 0.96+。
# 列表里的支援按钮候选和「领取」由独立文字、亮度及回执规则核对，不启用此处的低通。
_TEXT_FALLBACK_ATOMS = frozenset({
    "panel_title", "tab_resource_support", "tab_weekly_tasks", "request_support_button",
    "request_owner", "points_label", "popup_title", "popup_confirm", "support_confirm_title",
    "support_confirm_button",
})


def build_knights_donation_evidence(template_dir: Path) -> EvidenceProfile:
    atoms = {
        key: AtomEvidence(
            key=key,
            template_path=relative_path,
            region=REGIONS[key],
            threshold=THRESHOLDS[key],
            reference_size=REFERENCE_SIZE,
            visual_kind=_VISUAL_KINDS[key],
            text_fallback=key in _TEXT_FALLBACK_ATOMS,
        )
        for key, relative_path in _TEMPLATE_PATHS.items()
    }
    # The overseas title alone accepts similar unrelated popups after
    # smoothing. Require the real confirmation control as a second witness.
    pages = tuple(
        replace(page, required=("support_confirm_title", "support_confirm_button"))
        if page.key == "knights_donation.support_confirm" else page
        for page in _PAGES
    ) if overseas_text_enabled() else _PAGES
    return EvidenceProfile(
        atoms=atoms,
        pages=pages,
        config_path=str(Path(__file__).resolve()),
        template_root=template_dir,
    )


# ---- 角标（红点 / 亮点）：颜色判据 -------------------------------------------------

# 角标搜索区使用 1920×1080 原图；主页角标不参与决策。
DOT_ZONES = {
    # 骑士团活动左栏「每周任务」页签左侧（实测角标 17×17 @ 中心 (97,451)）。
    "weekly_tab": (78, 380, 40, 40),
    # 七档角标中心 x=697/885/1073/1260/1448/1598/1748；500和1500分正例1073/1260。
    # 左右各留25px；y264、高50 保持底边排除已领绿勾（y305~313、面积76）。
    "milestone": (672, 212, 1101, 50),
}

# 掩膜：只看「高饱和 + 高亮」，**不看色相**（橙红与蓝两种角标都要认）。
DOT_SATURATION_MIN = 120
DOT_VALUE_MIN = 190
DOT_MIN_AREA = 60
DOT_MAX_AREA = 900
DOT_MIN_SIZE = 8
DOT_MAX_SIZE = 32
# 实心角标填充率0.758；绿字0.193~0.286、图标碎片0.375、绿勾0.563。
# 门槛0.60；贴边块另行排除。
DOT_MIN_FILL_RATIO = 0.60

# 「可领档位」图标相对角标中心的偏移（实测：角标中心 (1073,286) → 图标中心 (1107,318)）。
MILESTONE_ICON_OFFSET = (34, 32)


def _dot_mask(patch: np.ndarray) -> np.ndarray:
    hsv = cv2.cvtColor(patch, cv2.COLOR_RGB2HSV)
    return (((hsv[:, :, 1] >= DOT_SATURATION_MIN) & (hsv[:, :, 2] >= DOT_VALUE_MIN)) * 255).astype(
        np.uint8
    )


def find_dot(
    screen: np.ndarray,
    zone: str,
    *,
    reference_size: tuple[int, int] = REFERENCE_SIZE,
    region: tuple[int, int, int, int] | None = None,
) -> tuple[int, int] | None:
    """在 ``zone`` 里找角标，返回**角标中心**的原图或明确局部图坐标；没有则 None。

    ``screen`` 必须是 RGB（与 ``runtime.capture()`` / ``load_template`` 同口径）。
    """
    x, y, width, height = DOT_ZONES[zone] if region is None else region
    if screen.shape != (*reference_size[::-1], 3) or screen.dtype != np.uint8:
        return None
    if min(x, y) < 0 or min(width, height) <= 0 or x + width > reference_size[0] or y + height > reference_size[1]:
        return None
    patch = screen[y : y + height, x : x + width]
    if patch.size == 0:
        return None
    mask = _dot_mask(patch)
    labels_count, _, stats, centroids = cv2.connectedComponentsWithStats(mask, 8)
    for index in range(1, labels_count):
        blob_x, blob_y, blob_w, blob_h, area = stats[index]
        if not (DOT_MIN_AREA <= area <= DOT_MAX_AREA):
            continue
        if not (DOT_MIN_SIZE <= blob_w <= DOT_MAX_SIZE and DOT_MIN_SIZE <= blob_h <= DOT_MAX_SIZE):
            continue
        # 实心圆点才算法角标：文字笔画是细线，填充率只有 0.19~0.38（见 DOT_MIN_FILL_RATIO）。
        if area / float(blob_w * blob_h) < DOT_MIN_FILL_RATIO:
            continue
        # 贴边的块不算：ROI 边缘切出来的半个块不具备「圆点」的形状证据。
        if blob_x <= 0 or blob_y <= 0:
            continue
        if blob_x + blob_w >= width or blob_y + blob_h >= height:
            continue
        center_x = round(x + centroids[index][0])
        center_y = round(y + centroids[index][1])
        return (center_x, center_y)
    return None


def dot_present(
    screen: np.ndarray,
    zone: str,
    *,
    reference_size: tuple[int, int] = REFERENCE_SIZE,
) -> bool:
    return find_dot(screen, zone, reference_size=reference_size) is not None


def milestone_claim_point(dot_center: tuple[int, int]) -> tuple[int, int]:
    """由角标中心推出「可领档位」图标的点击点。

    角标在图标左上角、**不重叠**（角标 x 到 1082 就结束，图标从 1085 起），
    所以直接点角标是点不到图标的 —— 必须按实测偏移挪到图标中心。
    """
    return (
        dot_center[0] + MILESTONE_ICON_OFFSET[0],
        dot_center[1] + MILESTONE_ICON_OFFSET[1],
    )
