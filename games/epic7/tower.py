"""欧多马顿塔（月塔）的 fail-closed 自动化。

## 业务口径（用户 2026-10-08 拍板，全部有真机实测支撑）

- **一层的定义** = 「点战斗开始」→「结算页点下一层」。`completed_cycles` 在
  **点下一层**那一刻 +1。
- **每层耗 15 点体力**（实测 1318→1303→1288→1273，逐层 -15）。
- **共约 25 层**，默认打满 25 层 = 正常停止。
- **体力不足时用生命之叶补充**（2026-11-15 起，与主线 / 狗粮 / 支线等五条路线
  同一份口径）：弹窗是同一个「行动力不足」，模板、区域、阈值全部复用
  `stamina.py`，本路线只负责把补充完成翻译成记账。补充的开关与上限由路线选项
  决定（默认「使用、不限」）；关闭或达到上限后仍弹窗时走 `StaminaShortage`
  （退出码 2，正常业务退出），**一次都不点购买**。
- **三选一固定选中间那张**（用户拍板）。
- **这一层打不过（FAILED 结算页）= 正常业务退出**（`FloorTooHard`，退出码 2，
  文案「月塔这一层打不过」）：监督在 FAILED 页收手，状态机认出即收工，
  **不点「大厅」也不重打**（重打只会再输一遍）。开局停在 FAILED 屏同样接力认出、
  立刻收工（2026-11-01 接线；判据模板与实测帧 2026-10-31 第 22 层就已入库）。
- **阶段选择弹窗**（首次进场、一赛季只出现一次）**暂不实装**：遇到这一屏会走
  「认不出画面」的安全路径，不误点。等哪个赛季再遇到时补。

## 状态机（一次完整循环）

| 状态 | 页面 | 动作 | 到哪 |
|---|---|---|---|
| HOME | 月塔主页 | 点「入场」 | FLOOR_LIST |
| FLOOR_LIST | 楼层列表 | 点「选择队伍」 | TEAM |
| TEAM | 准备战斗 | 点「战斗开始」 | BATTLE |
| BATTLE | 战斗中 | 等（交战斗监督） | CARD |
| CARD | 三选一 | 点中间卡 → 点「决定装置」 | CARD_CONFIRM |
| CARD_CONFIRM | 三选一（已选中） | 点「决定装置」 | RESULT |
| RESULT | 结算页 | 点右下角按钮 | **TEAM**（下一层，闭环）／**CONQUERED**（打满了） |
| CONQUERED | 「征服欧多马顿塔」 | **不点任何东西**（终点） | 收工 |

⚠️ **`RESULT` 有两个出口，靠「点完之后落到哪」自己分**：第 N（<25）层点下去
约 7 秒落到准备战斗页（`TEAM`，继续下一层）；第 25 层点下去弹出
「征服欧多马顿塔」叙述屏（`CONQUERED`，整条路线到此结束）。

> **「征服」这一屏 = 整条月塔路线的终点**（用户 2026-10-09 实机拍板）：
> 「一碰到这个界面就代表要结束了，就是整个环节的最终的一个终点」。
> 认出它立刻走 `FloorsConquered`（退出码 2，文案「月塔层数已打满」），
> **一个按钮都不点**，随后按统一的收尾机制回大厅。
>
> ⚠️ 别把这一屏当「过场页」去点它底部的「点击关闭」：点了会回到月塔主页
> （实测），而那时**进度已经清空**（主页显示「已占领层 并领取了奖励」）——
> 再往下走既没有业务，又可能误开新的一轮。终点就该收手。

## ⚠️ 两个必须记住的实测事实（2026-10-08）

1. **点「下一层」回到的是准备战斗页（TEAM），不是直接开打**。
   实测：点击后约 **7 秒**落到 TEAM（`team_battle_start = 0.95`），体力未扣。
   ⇒ 所以 `RESULT --下一层--> TEAM` 这条边是**闭环**，下一层**不必再点「选择队伍」**。
   （早先一次勘察误判成「直接开打」，是看帧时机太早；这次连拍 20 秒逐秒记录才坐实。）
2. **`CARD` 与 `CARD_CONFIRM` 是同一页的两态**：三张卡都未选中时
   「决定装置」是**暗态**（不可点，实测该区亮占比 0.000；点击无效）；
   点中间卡后该卡出现描边、按钮转亮（0.100）。
   ⇒ 拆成两个状态，**先点卡再点按钮**，避免在暗态上白点一次。
"""

from dataclasses import dataclass
from enum import Enum
from pathlib import Path
from time import sleep as default_sleep
from typing import Callable, Optional

import numpy as np

from auto_game_unified.core.battle_supervisor import (
    AutoBattleState,
    BattleConfig,
    BattleObservation,
    BattleSupervisor,
    valid_game_frame,
)
from auto_game_unified.core.matcher import (
    MATCH_MODE_SMOOTH,
    MATCH_MODE_WHITE_MASK,
    MATCH_MODE_RAW,
    Match,
    find_best_template,
    find_template,
    load_template,
    locate_with_fallback,
)
from auto_game_unified.core.recovery import RecoveryGate
from auto_game_unified.games.epic7.stamina import (
    STAMINA_REGIONS,
    StaminaBudget,
    next_stamina_decision,
)
from auto_game_unified.core.runtime import Runtime, StaminaExhausted
from auto_game_unified.core.supervisor import meaningful_change
from auto_game_unified.games.epic7.battle_controls import (
    BattleControls,
    battle_scene_visible,
    observe_battle_controls,
    resolve_auto_state,
)
from auto_game_unified.games.epic7.evidence.common import EvidenceProfile
from auto_game_unified.games.epic7.evidence.tower import (
    SHARED_TEXT_LABELS,
    MATCH_MODES as TOWER_MATCH_MODES,
    REFERENCE_SIZE as TOWER_REFERENCE_SIZE,
    REGIONS as TOWER_REGIONS,
    THRESHOLDS as TOWER_THRESHOLDS,
    build_tower_evidence,
)
from auto_game_unified.games.epic7.resume_probe import ResumePoint
from auto_game_unified.games.epic7.route_action import RouteAction
from auto_game_unified.games.epic7.shared_text import confirm_text_template
from auto_game_unified.games.epic7.template_paths import is_template_root
from auto_game_unified.games.epic7.transactional_runner_base import (
    TransactionalRunnerBase,
)
from auto_game_unified.games.epic7.unknown_screen import UnrecognizedScreen


class TowerState(Enum):
    HOME = "home"
    FLOOR_LIST = "floor_list"
    TEAM = "team"
    BATTLE = "battle"
    CARD = "card"
    CARD_CONFIRM = "card_confirm"
    RESULT = "result"
    # 打满 25 层后弹出的「征服欧多马顿塔」叙述屏 —— **整条路线的终点**。
    # 认出它 ⇒ 立刻收工（``FloorsConquered``，退出码 2），**不点任何东西**。
    CONQUERED = "conquered"


# 日志用画面名：state.value -> 中文画面描述
STATE_LABELS = {
    TowerState.HOME: "月塔主页",
    TowerState.FLOOR_LIST: "楼层列表",
    TowerState.TEAM: "准备战斗",
    TowerState.BATTLE: "战斗中",
    TowerState.CARD: "选择装置",
    TowerState.CARD_CONFIRM: "选择装置确认",
    TowerState.RESULT: "月塔结算",
    TowerState.CONQUERED: "月塔已征服",
}


def state_label(state: TowerState) -> str:
    return STATE_LABELS.get(state, state.value)


class FloorsConquered(StaminaExhausted):
    """月塔层数打满（默认 25 层）。

    ⚠️ 与 ``PostersExhausted`` 同构：继承来的 ``stop_label`` 是「生命之叶耗尽」，
    但月塔打满时缺的**不是体力**，是「这一轮能打的层数」。主循环统一把
    ``停止=`` 后面的文案取异常自带的那一个（见 ``core.runtime.ResourceExhausted``），
    写错会把日志和通知带偏 —— 用户看到「生命之叶耗尽」会以为要去买叶子。
    """

    stop_label = "月塔层数已打满"
    # 层数打满是自然终点；同模块的 ``FloorTooHard``（打不过）不加这个标记。
    natural_end = True


class FloorTooHard(StaminaExhausted):
    """这一层**打不过**（战斗 FAILED）。

    ⚠️ 和「打满」是两件事，别混：打满是任务完成；打不过是**队伍强度不够**，
    得用户自己去练。但两者对主循环的语义一样 —— **正常业务退出**（退出码 2），
    不是故障。所以继承 ``StaminaExhausted`` 借它的退出码，
    只把 ``stop_label`` 换成实情（否则用户看到「生命之叶耗尽」会去买叶子）。
    """

    stop_label = "月塔这一层打不过"


class StaminaShortage(StaminaExhausted):
    """弹出了「行动力不足」，且**已不许再补**（2026-11-04 14:05 真机）。

    点「战斗开始」时行动力不够，游戏会弹这层模态框把准备战斗页盖住；旧代码里
    ``_overlay_kind`` 只认「战斗指南 / 英雄恢复」两种子页面 ⇒ 主循环仍按
    「来源=准备战斗仍在」对 ``(1726,1040)`` 连点 4 次，点在弹窗上全被吞掉，
    干等 45 秒后报 ``动作[battle-start]未稳定进入[...]``，整条每日任务记 ✗；
    收尾回家时又因为这层框不认页面、ESC 连按无效，多烧 70 秒。

    ⚠️ 抛出它有两个前提，缺一不可：弹窗确实在屏上、**补充已经不许再发生**
    （路线选项关掉了补充，或已达到使用上限）。能补的时候走
    ``_handle_stamina`` 的两段式点击，不会走到这里。

    「没本钱了」是正常业务结论，走 ``StaminaExhausted`` 的退出码 2，不是故障。
    ``stop_label`` 必须写实情，否则日志会写「生命之叶耗尽」把人带去买叶子。
    """

    stop_label = "行动力不足"


@dataclass(frozen=True)
class TowerAction(RouteAction):
    """月塔的一个动作。

    公共字段见 ``route_action.RouteAction``；``source_state`` / ``target_states`` 是
    事务型主循环（``TransactionalRunnerBase._execute_transition``）认的那一份契约。
    """

    source_state: TowerState | None = None
    target_states: tuple[TowerState, ...] = ()


@dataclass(frozen=True)
class TowerTemplates:
    season_tower_title: np.ndarray
    home_enter: np.ndarray
    # 「确定要从选择的阶段开始吗？」确认框的**固定文案**（不含阶段号）。
    # 点入场后、所选阶段已征服时弹出；点「确认」= 重置从第 1 层开始（用户 2026-10-30 确认）。
    reset_confirm_title: np.ndarray
    floor_select_team: np.ndarray
    team_battle_start: np.ndarray
    prepare_title: np.ndarray
    # 「战斗指南」战力差警告的标题 —— 复用 story 的那张，不另裁（见 evidence 注释）。
    battle_guide_title: np.ndarray
    # 「英雄恢复」页的标题 —— 队伍有阵亡角色时，点「战斗开始」会跳到这一页。
    hero_restore_title: np.ndarray
    card_decide: np.ndarray
    card_hint: np.ndarray
    result_clear: np.ndarray
    conquer_title: np.ndarray
    # 战斗失败结算页的「FAILED」大字（白掩膜口径）。
    battle_failed: np.ndarray
    # 战斗里「自动战斗关着」的图标 —— 复用 story 的那一张，不另做。
    auto_off: np.ndarray
    # 「行动力不足」弹窗三件套：复用主线那三张（同一个弹窗、同一套渲染），
    # 与 ``battle_guide_title`` / ``auto_off`` 同一条跨目录复用规矩。
    # ⚠️ 三张都要：``popup`` 判「弹窗在不在」，``material`` / ``confirm`` 是两段式
    # 补充的两个落点（见 ``_handle_stamina``）。
    stamina_popup: np.ndarray
    stamina_material: np.ndarray
    stamina_confirm: np.ndarray
    # PC 端「楼层列表右下角按钮变成『编队』」的覆盖图：**存在才载入**。
    #
    # 语义：月塔一层的按钮平时是「选择队伍」，本阶段 25 层全部占领后同一槽位
    # 换成「编队」（不能再挑战，只能改队伍）。⇒ 它是一个**终态判据**，
    # 不是普通业务锚点。
    #
    # ⚠️ 为什么允许它是 ``None``（本路线 ``_OPTIONAL_TEMPLATES`` 是空集）：
    # 这枚图只存在于 ``templates/tower/pc/``，模拟器根本不该有它 —— ``None``
    # 表达的是「当前平台没有这枚图」，不是「文件配错了」。与 ``story.complete_close``
    # 同一条口径：模拟器侧 ``is None`` ⇒ 两个判断点全部短路，行为逐字节不变。
    floor_team_edit: Optional[np.ndarray] = None
    evidence: EvidenceProfile | None = None
    # PC 专属新增判据只在这项为真时启用；模拟器走改动前的判定路径。
    shared_only: bool = False


def _load_floor_team_edit(template_dir) -> Optional[np.ndarray]:
    """PC 端「编队」按钮：覆盖图存在才载入，否则返回 ``None``（模拟器零改动）。

    ``template_dir`` 可能是 ``TemplateDir``（PC 后端会指到 ``tower/pc/``），
    ``Path(...) / name`` 与 ``.is_file()`` 两种都适用。
    """
    candidate = template_dir / "floor_team_edit.png"
    if not Path(candidate).is_file():
        return None
    return load_template(str(candidate))


def build_tower_templates(template_dir: Path) -> TowerTemplates:
    def load(name: str) -> np.ndarray:
        return load_template(str(template_dir / f"{name}.png"))

    return TowerTemplates(
        season_tower_title=load("season_tower_title"),
        home_enter=load("home_enter"),
        reset_confirm_title=load("reset_confirm_title"),
        floor_select_team=load("floor_select_team"),
        team_battle_start=load("team_battle_start"),
        prepare_title=load("prepare_title"),
        # 与 auto_off 同一条口径：**同一个后端**（都是模拟器）才复用别人的模板。
        battle_guide_title=load_template(
            str(template_dir.parent / "story" / "battle_guide_title.png")
        ),
        hero_restore_title=load("hero_restore_title"),
        card_decide=load("card_decide"),
        card_hint=load("card_hint"),
        result_clear=load("result_clear"),
        conquer_title=load("conquer_title"),
        battle_failed=load("battle_failed"),
        # ⚠️ 复用 story 的自动战斗关闭图标（与远征/主线同一个控件、同一套渲染），
        # 不另裁一份 —— 同内容跨路线复用的前提是**同一个后端**（都是模拟器）。
        auto_off=load_template(str(template_dir.parent / "story" / "auto_off.png")),
        stamina_popup=load_template(
            str(template_dir.parent / "story" / "stamina_popup.png")
        ),
        stamina_material=load_template(
            str(template_dir.parent / "story" / "stamina_material.png")
        ),
        stamina_confirm=load_template(
            str(template_dir.parent / "story" / "stamina_confirm.png")
        ),
        floor_team_edit=_load_floor_team_edit(template_dir),
        evidence=build_tower_evidence(template_dir),
        shared_only=bool(getattr(template_dir, "shared_only", False)),
    )


class TowerStateMachine:
    """月塔状态机：纯状态驱动（按 ``self.state`` 分派）。"""

    _REFERENCE_SIZE = TOWER_REFERENCE_SIZE
    _THRESHOLD = 0.88
    _THRESHOLDS = TOWER_THRESHOLDS
    _REGIONS = TOWER_REGIONS
    # 「编队」按钮与「选择队伍」是**同一个槽位**（PC 真机两帧实测：模板落点中心
    # 都在 (1744,1040)、右边缘一致），所以直接沿用 `floor_select_team` 的搜索区。
    # 这不是「两个控件挤在一起」，而是同一枚按钮换了文字 ⇒ 判据天然互斥。
    _FLOOR_TEAM_EDIT_REGION = (1400, 950, 582, 182)
    # 判据 -> 比对口径。与 `_THRESHOLDS` / `_REGIONS` 同一套纪律：类常量
    # **镜像证据画像**，再由 `__init__` 用真实画像覆盖（见那里）。
    _MATCH_MODES = TOWER_MATCH_MODES

    # 允许为 ``None`` 的模板 —— **月塔一个都不许**。
    #
    # 本集合与 `evidence/tower.py` 的 `_OPTIONAL_TEMPLATES` 必须**逐字一致**
    # （`test_whitelist_matches_the_evidence_profile` 钉住）。
    #
    # 为什么是空集：`_locate()` 对**任何** `None` 模板都静默返回 `None`，于是
    # 「模板文件缺失」与「画面上没这个控件」在代码里长得一模一样 —— 判据悄悄失效
    # 没人看得出来（远征 `empty_posters` 就这样丢了 6 次超时才被发现）。
    # 月塔起步就按远征 2026-10-04 之后的口径来：**少一张图 = 配置错误**。
    _OPTIONAL_TEMPLATES: frozenset[str] = frozenset()

    # ---- 点击点：**一律用常量**，不靠模板 center ----
    #
    # ⚠️ 项目纪律：裁剪会带动点击点。本路线的判据模板都是「按钮文字」，
    # 若拿 `match.center` 当点击点，将来任何一次重新裁模板都会**静默挪动**点击位置。
    # ⇒ 判据与点击点分离：模板只回答「在不在」，点在哪儿由下面的常量说了算。
    # 全部坐标来自 2026-10-08 实机测量（见 `_tower_stage/MEASUREMENTS.md`）。
    _POINT_ENTER = (1640, 1055)
    # 「确认重置阶段」弹窗里的「确认」按钮（2026-10-30 实测：文字 x 1094~1149 / y 794）。
    # 它就在弹窗正中偏右，位置由弹窗布局决定、不随阶段变。
    _POINT_RESET_CONFIRM = (1122, 794)
    _POINT_SELECT_TEAM = (1698, 1044)
    _POINT_BATTLE_START = (1726, 1040)
    # 「战斗指南」战力差警告弹窗里的「确认」按钮。
    # 实测（2026-10-31 第 20 层诊断帧）按钮文字 y≈794、中心 x≈1119；
    # 与 `_POINT_RESET_CONFIRM` 同一套弹窗布局、同一位置，但**刻意分开写**：
    # 两个弹窗是不同业务，将来任何一个挪位都不该连带另一个。
    _POINT_BATTLE_GUIDE_CONFIRM = (1122, 794)
    # 「英雄恢复」页的「恢复」按钮。实测（2026-10-31 第 22 层诊断帧）绿色胶囊
    # 中心约 (1130, 888)；按钮上那个蓝色光点是粒子特效，不影响点击。
    # ⚠️ 点它会**消耗雌蕊圣叶**（本次实测 200），日志里必须记一笔。
    _POINT_HERO_RESTORE_CONFIRM = (1130, 888)
    # 战斗失败结算页（FAILED）上的「大厅」按钮。实测中心 (395, 1055)；
    # 左边那个「离开」是回楼层列表，(158, 1055) —— 这里选「大厅」：
    # 这一层打不过就说明卡住了，回列表还会被重新选中，不如一步退出。
    _POINT_HOME_AFTER_DEFEAT = (395, 1055)
    # 「三选一」固定选中间那张卡（用户拍板）。卡位实测 c=(958,300)（图标）/ 卡面到 y≈870。
    _POINT_MIDDLE_CARD = (958, 500)
    _POINT_DECIDE = (1138, 1040)
    _POINT_NEXT_FLOOR = (1787, 1041)

    def __init__(
        self,
        templates: TowerTemplates | Path,
        *,
        initial_state: TowerState = TowerState.HOME,
    ) -> None:
        self.templates = (
            build_tower_templates(templates)
            if is_template_root(templates)
            else templates
        )
        self.state = initial_state
        # 体力预算由 Runner 按路线选项注入；默认「使用、不限」。
        self.stamina_budget = StaminaBudget()
        # 本进程补充了几次、素材是否已点过、购买是否已点过（记账只在真正点出去
        # 之后的 ``commit()`` 里发生，见那里）。
        self.stamina_replenished = 0
        self._stamina_material_clicked = False
        self._stamina_purchase_pending = False
        if self.templates.evidence is not None:
            self._REGIONS = {
                key: atom.region for key, atom in self.templates.evidence.atoms.items()
            }
            self._THRESHOLDS = {
                key: atom.threshold
                for key, atom in self.templates.evidence.atoms.items()
            }
            self._MATCH_MODES = {
                key: atom.match_mode
                for key, atom in self.templates.evidence.atoms.items()
            }
        # 「编队」这枚图**不进证据画像**（模拟器没有它，画像必须两端都能构建），
        # 所以区域在这里补登记。⚠️ 必须 copy 再改：`_REGIONS` 是类属性，
        # 就地写会把改动漏给下一个实例（`story.complete_close` 那里就是这么缝的）。
        if self.templates.floor_team_edit is not None:
            self._REGIONS = dict(self._REGIONS)
            self._REGIONS["floor_team_edit"] = self._FLOOR_TEAM_EDIT_REGION
        self.completed_cycles = 0
        # 本层「中间卡是否已点过」—— CARD -> CARD_CONFIRM 的一次性闸门。
        self.card_picked = False
        self.auto_click_attempted = False
        self._confirmed_page = ""
        # 「接力」进来的落点；None = 本轮是正常从月塔主页开始的。
        self.resumed_from: Optional[TowerState] = None

    def resume_from(self, state: TowerState) -> None:
        """拨到用户停下的那一步，原样接管进度继续往下跑。

        月塔的 ``next_action`` 是**纯状态驱动**的（按 ``self.state`` 分派），
        所以接力必须把状态拨准，否则第一帧就会走到 ``_required`` 失败或点错按钮。

        ``card_picked`` / ``auto_click_attempted`` 必须复位：接力进来的这一层
        不是本进程点开的，带着上一层的账本会让「点中间卡」这一步被跳过
        （卡没选、决定装置是暗的 ⇒ 白等到超时）。
        """
        self.state = state
        self.resumed_from = state
        self.card_picked = False
        self.auto_click_attempted = False
        self._confirmed_page = ""

    # ---- 基础工具 ----

    def _locate(self, screen: np.ndarray, name: str) -> Optional[Match]:
        template = getattr(self.templates, name)
        if template is None:
            # 只有白名单里的模板才允许缺席；月塔白名单是空集 ⇒ 这里必然抛错。
            if name not in self._OPTIONAL_TEMPLATES:
                raise RuntimeError(
                    f"模板 {name} 缺失且未登记为可选：判据会静默失效。"
                    f"要么补上模板文件，要么把它加进 "
                    f"{type(self).__name__}._OPTIONAL_TEMPLATES 并说明理由"
                )
            return None
        # 走 ``locate_with_fallback``（与导航层、竞技场、视觉诊断**同一把尺子**）：
        # 原样口径先比，不过阈才按 ``SMOOTH_FALLBACK_ANCHORS`` 换口径 /
        # 按 ``SCALE_FALLBACK_ANCHORS`` 扫尺寸。从前这里直连 ``find_template``，
        # 两个兜底都对月塔不生效 —— 2026-11-04 00:05 就是因为「PC 客户端把
        # 同一块 UI 画小了」而卡死在「准备战斗」页。
        region = self._REGIONS[name]
        if self.templates.shared_only and name in ("prepare_title", "team_battle_start"):
            # Both controls remain visible through a dialog in the smooth image.
            # Their white strokes disappear in the recorded covered states.
            # ⚠️ 2026-12-02 试过推广到模拟器：`battle_guide` 那张被遮住的帧会直接
            # 认不出页面（`test_every_fixture_matches_exactly_one_page` 立刻红）。
            # 也就是说这道门补的是 PC 渲染差异，不是通用规则 —— 别为了「消掉平台
            # 分支」把它套到模拟器上，那会把一条能跑的路线弄停。
            foreground = find_best_template(
                screen, template, region, self._REFERENCE_SIZE, mode=MATCH_MODE_WHITE_MASK
            )
            if foreground is None or foreground.score < 0.55:
                return None
        match = locate_with_fallback(
            name,
            screen,
            template,
            self._THRESHOLDS.get(name, self._THRESHOLD),
            region=region,
            reference_size=self._REFERENCE_SIZE,
            # 比对口径由证据画像声明（`auto_off` 是背景无关的白掩膜，其余是原样 RGB）。
            # 这里**只转发**，不在路线里复刻预处理 —— 复刻就是把同一个判据抄成两份。
            mode=self._MATCH_MODES.get(name, MATCH_MODE_RAW),
        )
        # 2026-12-02：没命中时的补救（标题平滑复核 / 共享文字确认）改成两端共用；
        # 上面那道「白描边」门仍然只在 PC 生效 —— 它是补 PC 渲染差异，不是通用规则。
        if match is not None:
            return match
        if name == "prepare_title":
            # This text is misread by OCR on one PC capture. The bright title
            # shape is used with the independent battle button in the same frame.
            candidate = find_best_template(
                screen, template, region, self._REFERENCE_SIZE, mode=MATCH_MODE_SMOOTH
            )
            return candidate if candidate is not None and candidate.score >= 0.90 else None
        if name in SHARED_TEXT_LABELS:
            return confirm_text_template(
                screen, template, region, SHARED_TEXT_LABELS[name], self._REFERENCE_SIZE
            )
        return None

    def _required(self, screen: np.ndarray, name: str) -> Match:
        match = self._locate(screen, name)
        if match is None:
            raise UnrecognizedScreen(f"月塔锚点 {name} 未识别")
        return match

    def is_in_state(self, screen: np.ndarray, state: TowerState) -> bool:
        if state == TowerState.HOME:
            return self._locate(screen, "home_enter") is not None
        if state == TowerState.FLOOR_LIST:
            # 正常形态：「选择队伍」。本阶段全部占领后同一槽位变成「编队」
            # （2026-11-05 00:26 真机：25 层全 ✓完成占领，按钮是「编队」）。
            # 两种都是楼层列表；**只有第一种能往下打**，见 `next_action`。
            if self._locate(screen, "floor_select_team") is not None:
                return True
            return (
                self.templates.floor_team_edit is not None
                and self._locate(screen, "floor_team_edit") is not None
            )
        if state == TowerState.TEAM:
            return (
                self._locate(screen, "team_battle_start") is not None
                and self._locate(screen, "prepare_title") is not None
            )
        if state == TowerState.BATTLE:
            # 局内：要么认得出结算页（最后一下打完了），要么场面判据成立。
            return (
                self._locate(screen, "result_clear") is not None
                or battle_scene_visible(screen)
            )
        if state in {TowerState.CARD, TowerState.CARD_CONFIRM}:
            return (
                self._locate(screen, "card_decide") is not None
                and self._locate(screen, "card_hint") is not None
            )
        if state == TowerState.RESULT:
            return self._locate(screen, "result_clear") is not None
        if state == TowerState.CONQUERED:
            # 打满后的终点屏。⚠️ 它**也**要排除 `result_clear`：那一屏是半透明
            # 弹窗叠在结算页上，但实测 `result_clear` 掉到 0.3141（不过阈），
            # 所以只靠标题一条就够，这里不必再加排除条件。
            return self._locate(screen, "conquer_title") is not None
        return False

    def _confirm_page(self, label: str) -> None:
        self._confirmed_page = label

    def _action(
        self,
        name: str,
        point: tuple[int, int],
        *,
        source_page: str,
        target_states: tuple[TowerState, ...],
        reason: str,
        starts_battle: bool = False,
    ) -> TowerAction:
        return TowerAction(
            name,
            point,
            source_page=source_page,
            target_pages=tuple(state_label(item) for item in target_states),
            reason=reason,
            source_state=self.state,
            target_states=target_states,
            starts_battle=starts_battle,
        )

    def commit(self, action: TowerAction, target: TowerState) -> None:
        if action.source_state is not self.state:
            raise RuntimeError("月塔动作来源状态与当前状态不一致")
        if target not in action.target_states:
            raise RuntimeError("月塔动作目标状态不在合同中")
        self.state = target
        # ⚠️ **一层的收尾是「结算页点下一层」**，不是「回主页」——
        # 月塔打完不回月塔主页，而是直接进下一层的准备战斗页（实测 2026-10-08）。
        # 所以计数的位置与远征不同，必须是这一条。
        if action.name == "next-floor" and target is TowerState.TEAM:
            self.completed_cycles += 1
        if target is TowerState.BATTLE:
            self.auto_click_attempted = False
        # 新的一层开始点卡：把本层的选卡闸门复位。
        if target is TowerState.CARD:
            self.card_picked = False
        # ---- 体力补充的记账：只在**真正点出去之后**发生 ----
        # ``commit()`` 只在目标页连续两帧确认后才被调用 ⇒ 写在这里天然满足
        # 「点过才记」。写成决策时就记（``next_action`` 里）会被 ``preview()``
        # 的空跑污染：那一趟也会调 ``next_action``，于是素材永远「已点过」。
        if action.name == "stamina-material":
            self._stamina_material_clicked = True
        elif action.name == "stamina-confirm":
            self._stamina_material_clicked = False
            self._stamina_purchase_pending = True

    # 「行动力不足」三件套共用主线口径：区域 / 阈值都在 ``stamina.py`` 里，
    # 这里只做「三颗同时过阈」这一道 AND。全库 521 帧扫描：只有 3 张真·体力
    # 弹窗帧三颗全过（最低 0.9148），其余 518 帧至少缺一颗 ⇒ 零冒牌。
    _STAMINA_POPUP_THRESHOLD = 0.80

    def _find_stamina(self, screen: np.ndarray, name: str) -> Optional[Match]:
        """体力三件套的定位入口。

        这三颗不走 ``_locate``：它们是**另一条路线（主线）的判据模板**，
        搜索区域/阈值写在 ``games/epic7/stamina.py``，不属于月塔的证据画像。
        走独立入口可以避免为了「复用一张图」就往月塔画像里塞三个假原子。

        签名与 ``next_stamina_decision`` 要的 ``locate`` 一致，所以两段式决策
        可以直接拿它当参数，不必在路线里复刻一遍预处理。
        """
        return find_template(
            screen,
            getattr(self.templates, name),
            self._STAMINA_POPUP_THRESHOLD,
            region=STAMINA_REGIONS[name],
            reference_size=self._REFERENCE_SIZE,
        )

    def _stamina_shortage(self, screen: np.ndarray) -> bool:
        """「行动力不足」模态框在不在屏上（三颗判据 AND，缺一不可）。

        ⚠️ 这道判据**不分后端**。它原先挂过 ``if not self.templates.pc`` 的短路，
        理由是「PC 上才观察到月塔撞上这层框」；但弹窗本身与主线是同一条 UI、
        同一批模拟器帧（``stamina.py`` 的三张模板就是从模拟器画面裁的），
        短路等于「模拟器上认不出、白白干等到转场超时」，方向反了。
        实跑影响的只有「撞上弹窗」这一种情形，其余帧的判定逐字节不变。
        """
        return all(
            self._find_stamina(screen, name) is not None
            for name in ("stamina_popup", "stamina_material", "stamina_confirm")
        )

    def _handle_stamina(self, screen: np.ndarray) -> Optional[TowerAction]:
        """「行动力不足」的两段式补充：先点生命之叶素材，再点购买确认。

        与主线 / 狗粮共用 ``next_stamina_decision``（纯决策函数），本路线只做三件事：

        1. **弹窗消失时记账**：购买那一下只有点了才会让弹窗关掉，所以「弹窗不在了
           且上一拍点过购买」= 这一次补充成功 ⇒ 计入 ``stamina_replenished`` 并
           消耗一格预算。把记账放在这里而不是点完就记，是因为点完可能被游戏吞掉。
        2. **预算用尽就收工**：关闭补充或达到上限时抛 ``StaminaShortage``
           （退出码 2、正常业务退出），一个购买按钮都不点。
        3. **确认按钮未渲染时等待**：素材点完到确认按钮出现之间有一段渲染延迟，
           这期间返回 ``None`` 让主循环下一拍再看，不当成故障。

        ⚠️ 只有弹窗在屏时才产生动作；否则返回 ``None``，状态分派照常往下走。
        """
        if not self._stamina_shortage(screen):
            self._stamina_material_clicked = False
            if self._stamina_purchase_pending:
                self.stamina_replenished += 1
                self.stamina_budget.consume()
                self._stamina_purchase_pending = False
            return None
        if self.stamina_budget.exhausted:
            raise StaminaShortage(
                f"月塔补充体力{self.stamina_replenished}次后弹出「行动力不足」，"
                "按设置不再补充，本轮收工"
            )
        decision = next_stamina_decision(
            screen, self._find_stamina, material_clicked=self._stamina_material_clicked
        )
        if decision.status == "material":
            # 素材卡片与「是否已选中」没有可裁的判据，所以这一段的落点就是
            # **弹窗仍在同一页**（见 ``action_target_state``），不是「进了新页面」。
            return self._action(
                "stamina-material", decision.point,
                source_page="体力弹窗",
                target_states=(self.state,),
                reason="体力弹窗已识别，点击生命之叶",
            )
        if decision.status == "confirm":
            return self._action(
                "stamina-confirm", decision.point,
                source_page="体力弹窗（生命之叶已选中）",
                # 买完弹窗关掉后，游戏可能仍停在准备战斗页，也可能直接开打
                # （那一拍点击本来就是「战斗开始」，购买只是补上它缺的体力）。
                # 两种落点都写进合同，靠「先出现哪一屏」自己分。
                # 2026-12-02：CARD 不再按平台加进合同 —— 秒杀本本来就会跳过战斗帧，
                # 两端都可能直接落到三选一页；少写一个目标端点等于把正常闭环判成超时。
                target_states=(TowerState.TEAM, TowerState.BATTLE, TowerState.CARD),
                reason="生命之叶已选中且购买确认按钮已识别",
            )
        # "waiting"：素材已点、确认按钮还没渲染出来 —— 下一拍再看。
        return None

    def _overlay_kind(self, screen: np.ndarray) -> Optional[str]:
        """准备战斗页上是不是**盖了一层子页面**（目前三种，都是半透明的）。

        ⚠️ 这两种子页面底下那一页原样可见 ⇒ 只按 TEAM 的两个锚点判，就会永远
        以为「还在准备战斗」，然后一次次点「战斗开始」（点在子页面上，无效）：
        连点 4 次后报 `动作[battle-start]未稳定进入[战斗中]`。

        - ``battle-guide``：敌方战力远高于我方时的战力差警告 → 点「确认」继续
        - ``hero-restore``：队伍里有**阵亡角色** → 点「恢复」（**消耗雌蕊圣叶**）
        - ``stamina-shortage``：行动力不足 → **什么都不点**，按资源耗尽收工

        ⚠️ 第三种必须在这一层认出来：``_execute_transition`` 等待期间**不会**
        重新问 ``next_action``，只问 ``action_source_visible`` / ``action_target_state``；
        这两处都靠 ``_overlay_kind`` 判。漏了它，主循环会照旧把「来源=准备战斗仍在」
        当成「这一下没点动」，对已被弹窗盖住的按钮补点 4 次。
        """
        if self._locate(screen, "battle_guide_title") is not None:
            return "battle-guide"
        if self._locate(screen, "hero_restore_title") is not None:
            return "hero-restore"
        if self._stamina_shortage(screen):
            return "stamina-shortage"
        return None

    def action_source_visible(self, screen: np.ndarray, action: TowerAction) -> bool:
        if action.name == "enable-auto-battle":
            return self._locate(screen, "auto_off") is not None
        if action.name == "stamina-material":
            # 「来源还在」= 弹窗还没消失。素材卡片点了之后弹窗不会关，
            # 所以这一条是**同一页内的验证**（落点见 `action_target_state`）。
            return self._stamina_shortage(screen)
        if action.name == "stamina-confirm":
            # ⚠️ 购买类动作**绝不允许重复点击**：这里恒报「来源已离开」，
            # 主循环就不会对同一个坐标补第二下。真被吞掉时由转场超时暴露成
            # 故障（退出码 1），而不是刷成两次购买。
            return False
        if action.name in ("confirm-battle-guide", "restore-heroes"):
            # 「来源还在不在」要按**那层子页面**判，不能按 TEAM 判：子页面关掉之后
            # 底下仍然是准备战斗页，`is_in_state(TEAM)` 照样成立 ⇒ 会被当成没点动。
            return self._overlay_kind(screen) is not None
        if action.name == "battle-start":
            # ⚠️ 子页面一冒出来，「准备战斗页」就被它顶掉了（半透明但算换了页）。
            # 若仍判「来源在」，主循环只会**原地重发同一次点击**
            # （`transactional_runner_base` 的重试路径不重新问状态机）⇒ `next_action`
            # 里那两条子页面分支永远轮不到执行。⇒ 子页面在场就报「来源不在」。
            if self._overlay_kind(screen) is not None:
                return False
        return (
            action.source_state is not None
            and self.is_in_state(screen, action.source_state)
        )

    def action_target_state(
        self, screen: np.ndarray, action: TowerAction
    ) -> TowerState | None:
        if action.name == "stamina-material":
            # 素材卡片没有「已选中」这种可裁的判据（选中态只是描边变化），
            # 所以这一下的落点只能是**弹窗仍在同一页**。这是可证伪的：
            # 弹窗消失 ⇒ 返回 None（不认），不会把「关掉了」当成功。
            return action.source_state if self._stamina_shortage(screen) else None
        if action.name == "stamina-confirm":
            # 弹窗关掉才算买成功。关掉之后落到哪一页，交给合同里的候选自己分：
            # 停在准备战斗页（还要重新点战斗开始）与直接开打两种都合法。
            if self._stamina_shortage(screen):
                return None
            for target in action.target_states:
                if self.is_in_state(screen, target):
                    return target
            return None
        if action.name == "enable-auto-battle":
            # 自动战斗开启后这个图标会消失；用「图标没了但仍在局内」判成功。
            if (
                self._locate(screen, "auto_off") is None
                and battle_scene_visible(screen)
            ):
                return TowerState.BATTLE
            return None
        if action.name in ("battle-start", "confirm-battle-guide", "restore-heroes"):
            overlay = self._overlay_kind(screen)
            if overlay is not None:
                # 子页面还在：`battle-start` 是被它顶掉了 ⇒ 按「退回 TEAM」收掉这次
                # 转场、把控制权交回主循环重新决策（下一帧就会发那两条子页面动作）；
                # 另外两条则是「这一下还没点动」，两种都不算转场成功。
                return TowerState.TEAM if action.name == "battle-start" else None
        for target in action.target_states:
            if target is TowerState.TEAM and action.name == "battle-start":
                # 只有**子页面在场**时才认 TEAM（上面那个分支已经处理）。
                # 正常转场途中 TEAM 也短暂成立，认了就会立刻重发一次 `battle-start`。
                continue
            if self.is_in_state(screen, target):
                return target
        return None

    # ---- 战斗监督 ----

    def observe_battle(
        self,
        screen: np.ndarray,
        previous_screen: np.ndarray | None,
    ) -> BattleObservation:
        controls = observe_battle_controls(screen)
        auto = self._locate(screen, "auto_off")
        auto_score = "无" if auto is None else f"{auto.score:.4f}"
        # 布局（强证据）与图标（弱证据）的合并规则见 `resolve_auto_state` 的 docstring
        # ——2026-10-09 月塔事故就是旧写法「无条件信图标」导致的。
        resolved = resolve_auto_state(controls, auto is not None)
        auto_state = {
            BattleControls.AUTO_CONTROLS: AutoBattleState.AUTO,
            BattleControls.MANUAL_CONTROLS: AutoBattleState.MANUAL,
            BattleControls.TRANSITION: AutoBattleState.UNKNOWN,
        }[resolved]
        auto_evidence = f"布局={controls.value} 自动关图标={auto_score}"
        if resolved is not controls:
            auto_evidence += " 来源=右上角自动关闭图标"
        progressing = valid_game_frame(screen) and meaningful_change(
            previous_screen, screen
        )
        return BattleObservation(
            # 月塔入口页（准备战斗）的判据就是「战斗开始」按钮，
            # 但本函数只在**已经移交战斗监督之后**被调用，所以这里恒为 False：
            # 真落到准备战斗页说明上一层的「下一层」没点成，那由状态超时兜。
            pre_battle_visible=False,
            battle_visible=(
                self._locate(screen, "card_decide") is None
                and self._locate(screen, "card_hint") is None
                and battle_scene_visible(screen)
            ),
            # ⚠️ 月塔的「打完」不是结算页 CLEAR —— 打完先进**三选一装置页**！
            # 把三选一页当作「结果页」交给监督收手，状态才拨得对（见 _RESULT_STATE）。
            #
            # ⚠️⚠️ **战斗失败（FAILED 结算页）同样是「打完了」**（2026-11-01 接线）：
            # 那一页上 `battle_scene_visible` 为 False、三选一锚点也不命中 ⇒ 两个
            # 判据都是 False，监督会干等到 `battle_unrecognized` 超时——把「这一层
            # 打不过」（正常业务退出）报成故障（2026-10-31 第 22 层实跑即此死法，
            # 诊断帧已存 `fixtures/epic7_tower/battle_failed.png`）。接进 result_visible
            # 让监督在 FAILED 页收手，控制权交回状态机后由 CARD 分支抛 `FloorTooHard`。
            result_visible=(
                (
                    self._locate(screen, "card_decide") is not None
                    and self._locate(screen, "card_hint") is not None
                )
                or self._locate(screen, "battle_failed") is not None
                # 2026-11-04 23:52 PC 真机：第 25 层打完**直接进 CLEAR 结算页**
                # （`result_clear` 0.8913），没有三选一装置页 ⇒ 上面两条都不成立，
                # 监督干等 216 秒后报「战斗画面持续无法识别」，把正常通关记成故障。
                # CLEAR 页语义上就是「打完了」：接进 `result_visible` 让监督收手，
                # 控制权交回状态机，由 RESULT / CONQUERED 分支收尾。
                # CLEAR 是共享结算证据，不由客户端身份决定。先三选一与
                # 直接结算均保留；不增加战斗或资源操作权限。
                or self._locate(screen, "result_clear") is not None
            ),
            frame_valid=valid_game_frame(screen),
            auto_state=auto_state,
            auto_point=(
                auto.center
                if auto is not None and auto_state is AutoBattleState.MANUAL
                else None
            ),
            business_progress=progressing,
            allowed_action=None,
            auto_evidence=auto_evidence,
        )

    # ---- 动作分派 ----

    def next_action(self, screen: np.ndarray) -> Optional[TowerAction]:
        # ⚠️ 模态框优先于一切状态分派：它压在哪一页上，那一页的按钮都点不动。
        # 2026-11-04 14:05 真机：点「战斗开始」弹出「行动力不足」，主循环连点
        # 4 次 (1726,1040) 全被弹窗吞掉，45 秒后报转场失败、每日任务记 ✗。
        # 处理分两条：能补就按选项补（两段式点击，见 ``_handle_stamina``）；
        # 关闭补充或达到上限则抛 ``StaminaShortage`` 正常收工（退出码 2）。
        # 两条都不会去点被弹窗盖住的那个按钮。
        stamina_action = self._handle_stamina(screen)
        if stamina_action is not None:
            return stamina_action
        if self.state == TowerState.HOME:
            # ⚠️⚠️ **先看是不是「确认重置阶段」弹窗**（2026-10-30）。
            #
            # 点「入场」后，如果所选阶段**已经征服**，游戏会弹这一层：
            # 「确定要从选择的阶段开始吗？……重置阶段后，将从1层开始进行。」
            # 用户 2026-10-30 拍板：**就是要从头开始打，点确认没问题**。
            #
            # 之前没有这条判据：导航以为还停在月塔主页（弹窗把页面压暗，但
            # ``home_enter`` 照样认得出），于是连点 4 次入场 ⇒ 报
            # 「动作[enter-tower]未稳定进入[楼层列表]」。
            #
            # ⚠️ 必须排在 ``_required(home_enter)`` **之前** —— 弹窗盖住主页时
            # 两颗锚点同时成立，先判弹窗才能走上正确的分支。
            if self._locate(screen, "reset_confirm_title") is not None:
                return self._action(
                    "confirm-reset", self._POINT_RESET_CONFIRM,
                    source_page="确认重置阶段",
                    target_states=(TowerState.FLOOR_LIST,),
                    reason="所选阶段已征服，确认重置后从第1层开始打",
                )
            self._required(screen, "home_enter")
            return self._action(
                "enter-tower", self._POINT_ENTER,
                source_page="月塔主页",
                target_states=(TowerState.FLOOR_LIST,),
                reason="识别到月塔主页，点击入场",
            )

        if self.state == TowerState.FLOOR_LIST:
            # ⚠️ **先判「编队」这条终态**（2026-11-05 00:26 真机）：
            # 本阶段 25 层全部占领后，右下角按钮从「选择队伍」变成「编队」。
            # 不接它的话：`_required(floor_select_team)` 只有 0.5897（阈 0.88）⇒
            # 抛「未识别」，而**转场验收那一步更早就会失败** —— `enter-tower`
            # 的目标页判据也是 FLOOR_LIST，于是干等 60 秒报
            # `no_transition_enter-tower`，把「今天已经打满了」报成故障。
            #
            # 判据是**同槽位换文字**：两枚模板的落点中心都是 (1744,1040)、
            # 尺寸都是 280x76，只差文字 ⇒ 不存在「认错地方」这种解释。
            # 语义与 `CONQUERED` 一致（打满即终点）⇒ 走同一条 `FloorsConquered`
            # 收工通道（退出码 2、文案「月塔层数已打满」）。
            if (
                self.templates.floor_team_edit is not None
                and self._locate(screen, "floor_team_edit") is not None
            ):
                raise FloorsConquered(
                    "月塔本阶段 25 层已全部占领（楼层列表按钮为「编队」，无可打的层）"
                )
            self._required(screen, "floor_select_team")
            return self._action(
                "select-team", self._POINT_SELECT_TEAM,
                source_page="楼层列表",
                target_states=(TowerState.TEAM,),
                reason="识别到楼层列表，点击选择队伍",
            )

        if self.state == TowerState.TEAM:
            overlay = self._overlay_kind(screen)
            if overlay == "battle-guide":
                return self._action(
                    "confirm-battle-guide", self._POINT_BATTLE_GUIDE_CONFIRM,
                    source_page="准备战斗",
                    target_states=(TowerState.BATTLE, TowerState.TEAM),
                    reason="识别到「战斗指南」战力差警告，点确认继续",
                )
            if overlay == "hero-restore":
                return self._action(
                    "restore-heroes", self._POINT_HERO_RESTORE_CONFIRM,
                    source_page="准备战斗",
                    target_states=(TowerState.TEAM, TowerState.BATTLE),
                    reason="识别到「英雄恢复」页（队伍有阵亡角色），点恢复",
                )
            self._required(screen, "team_battle_start")
            self._required(screen, "prepare_title")
            return self._action(
                # 两端同一落点（2026-12-02 统一）。原先 PC 点当帧识别中心、模拟器点
                # 这份固定点，等于同一条业务规则按平台分叉；实测 PC 两张准备战斗页
                # （`prepare_pc_live_20261103` / `prepare_pc_live_small_20261104`）
                # 按钮框 280×76、中心分别 (1751,1055) / (1737,1046)，固定点 (1726,1040)
                # 落在框内（偏 25/15 px、11/6 px）⇒ 固定点对两端都成立。
                # 判据仍然要求按钮在：认不出就不给开战，固定点只决定点在框里的哪里。
                "battle-start", self._POINT_BATTLE_START,
                source_page="准备战斗",
                # 这一下就是开战：确认框会在转场途中弹出，授权从这里开始算。
                starts_battle=True,
                # ⚠️ **TEAM 也在合同里**：点下去如果冒出「战斗指南」战力差警告，
                # 这一下既没进战斗、也不是「什么都没发生」—— 页面被弹窗顶掉了。
                # `action_target_state` 只在这种时候返回 TEAM（见那里），把控制权
                # 交回主循环重新决策；正常转场途中它**不会**返回 TEAM。
                #
                # ⚠️⚠️ **CARD 必须在合同里**（2026-11-04 01:40 真机实测补上）：
                # 这一队是**秒杀**，点下「战斗开始」后战斗只存在 1~2 秒，紧接着
                # 就弹出三选一装置页并**稳定停在那里**。而转场要「目标连续=2」
                # （`transactional_runner_base`），轮询间隔 1~2 秒 ⇒ **永远抓不到
                # 那一两帧战斗画面**，只能看着装置页干等，57 秒后报
                # `动作[battle-start]未稳定进入[战斗中/准备战斗]`。
                #
                # 现场证据（`runtime_diagnostics/epic7_tower/20261104_014149_*`）：
                # 超时那一帧 `card_hint`=0.9404 / `card_decide`=0.8973，**两枚都过阈**
                # （`is_in_state(CARD)` 要求的正是这两枚），页面认得清清楚楚 ——
                # 所以这里缺的是「合同」，不是识别能力，**不许靠调阈值来凑**。
                #
                # 落点判据本身是可证伪的：CARD 要求 `card_decide` 与 `card_hint`
                # **同时**过阈；同一帧上 `result_clear`=0.3557、`conquer_title`=0.2347、
                # `battle_failed`=0.0000，与「准备战斗」页的两枚（0.3414/0.3771）
                # 全都不在一个量级 ⇒ 不会把别的页认成装置页。
                #
                # 这一条边是**闭环的一半**：`TEAM --战斗开始--> CARD --> CARD_CONFIRM
                # --> RESULT(第 N 层占领奖励) --下一层--> TEAM`，实测这条路走得通
                # （2026-11-04 02:0x 手动点「决定装置」，9 秒后落到「第6层 占领奖励」）。
                target_states=(TowerState.BATTLE, TowerState.CARD, TowerState.TEAM),
                reason="识别到准备战斗，点击战斗开始",
            )

        if self.state == TowerState.BATTLE:
            # 局内：等战斗监督收手。这里只处理两件「局内还要点一下」的事。
            result = self._locate(screen, "result_clear")
            if result is not None:
                # 已经到结算页（极少数情况：监督没接住，主循环自己转到了这一页）
                return None
            # ⚠️ 终点屏也可能在这里撞上（监督按 `result_visible` 收手时画面已经翻到
            # 征服弹窗）：**立刻按打满收工**，别掉进下面的 `UnrecognizedScreen`
            # （那会变成「月塔战斗画面未识别」超时 —— 把正常打满报成故障）。
            if self.is_in_state(screen, TowerState.CONQUERED):
                raise FloorsConquered("月塔第 25 层已征服（「征服欧多马顿塔」）")
            # ⚠️ 三选一页同样**返回 None**，不许走到下面的 `UnrecognizedScreen`：
            # 那一页既没有 `result_clear` 也没有战斗场面，但它是「这一层收尾」
            # 的合法落点 —— 监督正要在这里收手。抛错会把整条路线打断
            # （实测：状态还停在 BATTLE、画面已经是三选一的那一帧）。
            if self.is_in_state(screen, TowerState.CARD):
                return None
            # ⚠️ 失败结算页也可能在这里撞上（监督收手的那一帧画面已翻到 FAILED，
            # 与上面的征服屏同一形态）：**立刻按「打不过」正常收工**，别掉进下面的
            # `UnrecognizedScreen` 把「打不过」报成故障。
            if self._locate(screen, "battle_failed") is not None:
                self._required(screen, "battle_failed")
                raise FloorTooHard("月塔这一层打不过（战斗 FAILED 结算页）")
            auto_off = self._locate(screen, "auto_off")
            if auto_off is not None:
                if self.auto_click_attempted:
                    return None
                self.auto_click_attempted = True
                return self._action(
                    "enable-auto-battle", auto_off.center,
                    source_page="战斗中",
                    target_states=(TowerState.BATTLE,),
                    reason="识别到自动战斗关闭，开启自动战斗",
                )
            if battle_scene_visible(screen):
                return None
            raise UnrecognizedScreen("月塔战斗画面未识别")

        if self.state == TowerState.CARD:
            # ⚠️⚠️ **先看是不是「打不过」（FAILED 结算页）**（2026-11-01 接线）：
            # 监督把「打完」的落点一律拨到 CARD（``_RESULT_STATE``），而失败的那
            # 一层**没有三选一页**。不先判它就会撞上 `_required(card_decide)` 报
            # 「认不出」——把「打不过」这个正常业务退出（退出码 2）报成故障。
            # 2026-10-31 第 22 层实跑即此死法（`battle_unrecognized` 超时）。
            # 顺序与 HOME 分支的「先判重置弹窗」同一纪律：孤儿页排在业务页前面。
            if self._locate(screen, "battle_failed") is not None:
                self._required(screen, "battle_failed")
                raise FloorTooHard("月塔这一层打不过（战斗 FAILED 结算页）")
            # ⚠️⚠️ **PC 的最后一层没有三选一装置页**（2026-11-04 23:52 真机）：
            # 打满时游戏直接从战斗翻到「CLEAR / 占领奖励」结算页。而监督的收手落点
            # 是写死的 ``_RESULT_STATE = TowerState.CARD``（月塔常态确实是「先三选一」），
            # 于是收了手却落到 CARD ⇒ 下一拍 ``_required(card_decide)`` 必然失败
            # （现场帧实测 0.31），把「正常通关」报成「月塔锚点 card_decide 未识别」。
            #
            # 判据为什么用 ``result_clear`` 而不是「卡面认不出」：CLEAR 页上
            # ``card_decide`` 0.31 / ``card_hint`` 0.27 / ``conquer_title`` 0.23，
            # 只有 ``result_clear`` 0.8913 过阈 —— 一维正证据，**不是靠缺省推断**。
            # 拨到 RESULT 后把这一拍重新分派一次：RESULT 分支点右下角「下一层／征服」，
            # 打满那一层就落到 CONQUERED 正常收工。
            #
            # 两端都必须基于正向 CLEAR 证据分派，不能由三选一未命中推断。
            if self._locate(screen, "result_clear") is not None:
                self.state = TowerState.RESULT
                return self.next_action(screen)
            self._required(screen, "card_decide")
            self._required(screen, "card_hint")
            if self.card_picked:
                # 本层已经点过卡（说明上一次转场没验收过），别再点 —— 直接进确认态。
                self.state = TowerState.CARD_CONFIRM
                return self._decide_action()
            self.card_picked = True
            return self._action(
                "pick-middle-card", self._POINT_MIDDLE_CARD,
                source_page="选择装置",
                target_states=(TowerState.CARD_CONFIRM,),
                reason="识别到三选一装置，点击中间那张卡",
            )

        if self.state == TowerState.CARD_CONFIRM:
            self._required(screen, "card_decide")
            self._required(screen, "card_hint")
            return self._decide_action()

        if self.state == TowerState.RESULT:
            self._required(screen, "result_clear")
            return self._action(
                "next-floor", self._POINT_NEXT_FLOOR,
                source_page="月塔结算",
                # ⚠️ 实测（2026-10-08，逐秒连拍 20 帧）：点「下一层」后约 7 秒落到
                # **准备战斗页**，不是直接开打。所以正常那一条边是 RESULT -> TEAM。
                #
                # ⚠️⚠️ **但第 25 层是另一条边**（2026-10-09 实机）：打满时右下角那个
                # 槽位的文字从「下一层」变成「征服」，点下去弹出「征服欧多马顿塔」
                # 叙述屏 ⇒ 落到 CONQUERED，整条路线到此结束。
                #
                # 两个目标都写进 ``target_states``，靠「点完之后哪一屏先出现」自己分。
                # **不需要**为「征服」另做一枚按钮判据 —— 那一屏不遮住这个按钮，
                # 同一枚模板会同时命中两屏（实测间距 +0.0003，等于没有）；而且两个
                # 文字本就在**同一个按钮槽**（绿底 bbox 逐像素一致），点谁都一样。
                # 详见 ``evidence/tower.py`` 的「conquer_button 刻意不存在」。
                #
                # ⚠️ 顺序有意义：`CONQUERED` 排在 `TEAM` 前面。两页实测互斥
                # （征服屏上 `team_battle_start` 只有 0.4323），这里的顺序只是
                # 「万一同时成立时先认终点」—— 宁可早收工，不可把终点当成下一层。
                target_states=(TowerState.CONQUERED, TowerState.TEAM),
                reason="识别到月塔结算，点击右下角按钮（下一层／打满征服）",
            )

        if self.state == TowerState.CONQUERED:
            # ⚠️⚠️ **整条路线的终点**（用户 2026-10-09 拍板）：认出这一屏 ⇒ 立刻收工。
            #
            # 抛 `FloorsConquered` 而不是返回 None：返回 None 只会让主循环每拍
            # `sleep(poll_seconds)` 空转，直到 60 秒状态超时——那是**假故障**
            # （走 `RuntimeError`、退出码 1），而这里分明是「正常打满了」（退出码 2）。
            # 走 `ResourceExhausted` 那条通道，收尾也会照常回家（见基类 `_close_out`）。
            #
            # ⚠️ 抛之前**先确认这一屏还在**：主循环的结论门槛要求连续两帧一致，
            # 这里 `_required` 失败会抛 `UnrecognizedScreen`（不采信结论），
            # 正是我们想要的 —— 单帧抖动不该宣布「打满了」。
            self._required(screen, "conquer_title")
            raise FloorsConquered("月塔第 25 层已征服（「征服欧多马顿塔」）")

        raise RuntimeError(f"月塔状态机遇到不支持的状态：{self.state.value}")

    def _decide_action(self) -> TowerAction:
        return self._action(
            "decide-device", self._POINT_DECIDE,
            source_page="选择装置确认",
            target_states=(TowerState.RESULT,),
            reason="中间卡已选中，点击决定装置",
        )

    def preview(self, screen: np.ndarray):
        # ⚠️ 快照必须覆盖 ``next_action`` 会**改写**的每一个字段，
        # 否则空跑那一趟会把真实状态带偏。「弹窗不在了就记账」那一段
        # （``_handle_stamina``）是 ``next_action`` 里唯一会写状态的地方，
        # 三个体力字段因此必须一起进快照。
        snapshot = (
            self.state,
            self.completed_cycles,
            self.card_picked,
            self.auto_click_attempted,
            self._confirmed_page,
            self.stamina_replenished,
            self._stamina_material_clicked,
            self._stamina_purchase_pending,
            self.stamina_budget.used,
        )
        try:
            action = self.next_action(screen)
            return action, (self.state, self.completed_cycles)
        finally:
            (
                self.state,
                self.completed_cycles,
                self.card_picked,
                self.auto_click_attempted,
                self._confirmed_page,
                self.stamina_replenished,
                self._stamina_material_clicked,
                self._stamina_purchase_pending,
                self.stamina_budget.used,
            ) = snapshot


# 导航链上可以接力的页面（= `navigation.page_label()` 里的名字）。
# 月塔的导航是一条四级链：大厅 → 战斗菜单 → 赛季菜单 → 月塔主页。
# 与远征**共用前三级**（同一屏赛季页），只是最后一步点的是月塔卡片。
TOWER_BATTLE_MENU_PAGE = "battle_menu"
TOWER_SEASON_PAGE = "season_menu"
TOWER_ENTRY_PAGE = "tower_home"
TOWER_RESUME_PAGES = frozenset(
    {
        TOWER_BATTLE_MENU_PAGE,
        TOWER_SEASON_PAGE,
        TOWER_ENTRY_PAGE,
    }
)


# 「接力」探测顺序 —— **顺序即优先级**，不能改。
#
# - **CONQUERED 必须排最前**：它是**整条路线的终点**（打满 25 层的征服弹窗）。
#   排在 HOME 前面有两个理由：① 语义上「认出终点」应当压过一切别的判断；
#   ② 那一屏是半透明弹窗叠在结算页上，页面上**同时残留着**别的页面的元素，
#   只是实测都不过阈（`home_enter` 0.5780 / `result_clear` 0.3141 /
#   `team_battle_start` 0.4323）—— 但顺序上先认它，将来判据漂移也不会误接力。
# - **HOME 排第二**：`home_enter` 是月塔主页独有判据（实测他页最高 0.430），
#   两页之间没有包含关系，但主页是「刚进场」的自然落点，优先认它。
# - **CARD_CONFIRM 排在 CARD 前面**：两态共用同一组判据（`card_decide` +
#   `card_hint` **同时成立**，实测都 1.000），机器分不出「卡选了没有」。
#   跟着 `CARD_CONFIRM` 那条「已经点过卡」的口径走更安全：它的动作是直接点
#   「决定装置」，而如果卡其实没选，那一下是暗按钮、点了无效 —— 失败可见，
#   不会误点。反过来若先认 CARD，会**重点一次卡**（把已选的换成中间那张）。
# - **TEAM 排在 FLOOR_LIST 前面**：`floor_select_team` 在准备战斗页上只有 0.558
#   （不到阈），两者实测不冲突；但准备战斗页是「一层进行中」的落点，
#   先认它更符合「从这一层接着打」的语义。
# - **RESULT 排在 BATTLE 前面**：结算页上 `battle_scene_visible` 也可能为真
#   （背景仍是战场），先认结算页才不会把奖励白扔掉。
_TOWER_RESUME_ORDER: tuple[TowerState, ...] = (
    TowerState.CONQUERED,
    TowerState.HOME,
    TowerState.CARD_CONFIRM,
    TowerState.RESULT,
    TowerState.TEAM,
    TowerState.FLOOR_LIST,
    TowerState.CARD,
    TowerState.BATTLE,
)


def detect_resume_point(
    machine: "TowerStateMachine",
    screen: np.ndarray,
    *,
    observed_page: Optional[str] = None,
) -> Optional[ResumePoint]:
    """月塔开局接力：认出用户停在月塔一环里的哪一页。

    识别不到返回 None，调用方回退到「回大厅 → 从战斗菜单重新导航」（失败关闭）。

    ``observed_page`` 传导航器认出来的页面名。战斗菜单 / 赛季菜单这两页
    **只有导航器认得出来**（它们不在月塔状态机里），所以这个参数对这两页是必需的。
    """
    if observed_page in (TOWER_BATTLE_MENU_PAGE, TOWER_SEASON_PAGE):
        return ResumePoint(
            "战斗菜单" if observed_page == TOWER_BATTLE_MENU_PAGE else "赛季菜单",
            None,
            observed_page,
        )
    # ⚠️ **战斗失败结算页（FAILED）必须排在状态循环之前**：那一帧上状态机的
    # 任何页面判据都不成立（`battle_scene_visible` False、三选一/结算锚点皆 miss），
    # 状态循环永远轮不到它 —— 不在这里接，人停在 FAILED 屏启动月塔就会一路
    # 「回大厅重导航 → 再进塔 → 重打同一层 → 再输一遍」。
    # 落点拨到 CARD：那一支**先判 FAILED**（见 `next_action`），下一拍立刻按
    # ``FloorTooHard`` 正常收工 —— 与 ``CONQUERED``「认出终点即收工」同一口径，
    # 不给 ``entry``（失败页上没有任何可以接着导航的东西）。
    if machine._locate(screen, "battle_failed") is not None:
        return ResumePoint("战斗失败", TowerState.CARD, None)
    for state in _TOWER_RESUME_ORDER:
        if not machine.is_in_state(screen, state):
            continue
        # ⚠️ 只有 HOME 给 ``entry``（月塔主页那一页名）。
        # ``CONQUERED`` 排在最前但**不给 entry**：它不是「可以从这一页接着跑」的
        # 业务页，而是终点 —— 接力认出它，下一步就是抛 ``FloorsConquered`` 收工。
        # 给它一个 entry 会让导航器先跑一趟主页，白折腾还多一次误点风险。
        entry = TOWER_ENTRY_PAGE if state is TowerState.HOME else None
        return ResumePoint(state_label(state), state, entry)
    return None


class TowerRunner(TransactionalRunnerBase):
    """月塔 Runner：**事务型主循环**（见 ``transactional_runner_base``）。

    与远征同一族：状态驱动、``commit()`` 才前进、目标页连续两帧才算转场成功。

    ⚠️ **不是** ``ModeRunnerBase`` 的子类 —— 那是另一套主循环。理由与表态见
    ``modes.TRANSITION_EXEMPT`` / ``modes.CONCLUSION_GATE_DECLARATION``。
    """

    _MODE_LABEL = "月塔"

    # 月塔的转场比远征慢：实测「结算页 -> 准备战斗页」约 **7 秒**，
    # 而「战斗开始 -> 进战斗」还要转场动画。统一给 60 秒（比远征的 45 秒宽），
    # 仍远小于「一层打满」的量级，不会把真故障拖成假成功。
    _STATE_TIMEOUT_SECONDS = 60

    # 状态 → 状态机里的落点，供基类判「战斗有没有打起来」「有没有打到结算页」。
    _BATTLE_STATE = TowerState.BATTLE
    # ⚠️ 月塔的「打完」落脚点是**三选一装置页**，不是 CLEAR 结算页！
    # 把监督的收手点对到 CARD，主循环接下来才会去点卡、点决定装置，
    # 最后才走到 RESULT。写错会让状态卡在 CARD 没人驱动。
    _RESULT_STATE = TowerState.CARD
    # 停在局内、状态机又没有别的活要干 ⇒ 直接把这一层交给战斗监督等打完。
    _SETTLED_BATTLE_STATE = TowerState.BATTLE
    # 转场确认**落到战斗页** ⇒ 交战斗监督（按落点判定，基类统一处理）。

    # ⚠️⚠️ 月塔右下角是**同一个绿色按钮槽**，转场后换按钮 ⇒ 「原地重按」那一手
    # 会被游戏**攒着**、等下一屏出来时一次性兑现（2026-10-09 两次实跑，诊断帧都是
    # 战斗进行中的画面）。所以月塔开启基类的「画面冻住就不补点」闸门 ——
    # 判据、依据与量化见 ``transactional_runner_base._retry_block_reason``。
    #
    # ⚠️ **第一版是列动作名单**（``_RETRY_UNSAFE_ACTIONS = {"select-team"}``），
    # 已废弃，两处都错：
    #
    #   1. **落点重叠是布局的普遍属性，不是那一个槽位的特例**。实测
    #      （``.workbuddy/_retry_overlap.py``，按钮本体宽 231~242px）：
    #
    #      ==============  ===============  ================  =======
    #      动作             落点             下一屏的按钮      偏差
    #      ==============  ===============  ================  =======
    #      ``enter-tower`` (1640, 1055)     ``select-team``  59 px
    #      ``select-team`` (1698, 1044)     ``battle-start`` 28 px
    #      ``next-floor``  (1787, 1041)     ``battle-start`` 61 px
    #      ``battle-start``(1726, 1040)     （下一屏是战斗）   无害
    #      ==============  ===============  ================  =======
    #
    #      四条里三条压住下一屏的按钮，名单只列了一条。旧注释还写着
    #      「``enter-tower`` / ``battle-start`` / ``next-floor`` 的落点与别的按钮离得远、
    #      重按无害」——**这句是错的**，别照抄。
    #   2. **名单的尺子本身就不好定**：第一版拿「两点距离 <= 40px」当判据，只抓到
    #      28px 那条，59px / 61px 两条全部漏掉。而且用户明确否掉了「一律禁止重试」：
    #      那会把「真的没点到」也一起禁掉。
    #
    # ⇒ 改问**当下这一下的危险程度**：画面还在动 = 真没点到，允许补点；画面完全冻结
    # = 游戏正忙、这一下会被攒着，只等。
    #
    # ⚠️ 判据必须落在**现象**上，不能退回成名单 —— 名单的失效方式是「漏」，而漏的那
    # 一次恰恰是把战斗误开起来的那一次。
    _RETRY_REQUIRES_MOTION = True

    # 点完先静置再截第一帧。默认 ``None`` ⇒ 退化成 ``poll_seconds``（1.0 秒）。
    # ⚠️ 这个值**不承担安全职责**（那是上面 ``_RETRY_REQUIRES_MOTION`` 的活），
    # 它只是让第一帧尽量落在转场窗口之外、少空转几帧。取 3.0 的参照是竞技场（1.5）
    # —— 月塔转场更慢；再大意义有限，反而会拖慢「真·点击失效」的发现。
    _SETTLE_SECONDS = 3.0

    def __init__(
        self,
        machine: TowerStateMachine,
        runtime: Runtime,
        *,
        sleep: Callable[[float], None] = default_sleep,
        poll_seconds: float = 1.0,
        now: Callable[[], float] | None = None,
        recovery_gate: RecoveryGate | None = None,
        battle_supervisor: BattleSupervisor | None = None,
        stamina_enabled: bool = True,
        stamina_limit: int | None = None,
    ) -> None:
        """构造 Runner：体力补充的开关与上限在这里落成状态机上的预算。

        ``now`` / ``unknown_screen_wake`` / ``resource_exhausted`` / ``finish_home``
        全部由基类建好，这里一个都不重复建（重复就会有两份、迟早各改各的）。

        ⚠️ 默认值与 ``games/epic7/route_options.py`` 的声明必须一致：
        「使用、不限」。命令行单跑、干跑、旧会话存档三条路径都走同一份清洗，
        这里再兜一次是为了让「直接构造 Runner」的调用方也拿到同一套默认值。
        """
        super().__init__(
            machine,
            runtime,
            sleep=sleep,
            poll_seconds=poll_seconds,
            now=now,
            recovery_gate=recovery_gate,
            battle_supervisor=battle_supervisor,
        )
        self.stamina_enabled = stamina_enabled
        self.stamina_limit = stamina_limit
        self.machine.stamina_budget = StaminaBudget(
            enabled=stamina_enabled, limit=stamina_limit
        )

    def _battle_config(self) -> BattleConfig:
        """战斗看护的两条时限放宽到 20 分钟。

        月塔一层要打完一队怪（可能三波），比竞技场长得多；用 ``BattleConfig``
        的默认值会在打到一半时被判「无业务进展」而收手。
        """
        return BattleConfig(
            mode="tower",
            absolute_seconds=20 * 60,
            no_business_progress_seconds=20 * 60,
        )

    def _after_result_state(self, *, cycle: int) -> None:
        """监督打完一层、状态被拨到**三选一页**之后：把「本层已选卡」的闸门复位。

        ⚠️ 这里必须复位，不能只放在 `commit()` 里：基类是**直接**
        `self.machine.state = self._RESULT_STATE` 赋值的（见
        `transactional_runner_base._run_committed_battle`），**不走 `commit()`**。
        只在 `commit` 里复位的话，第 2 层开始闸门一直是 `True`
        ⇒ 「点中间卡」被整段跳过 ⇒ 卡没选、决定装置是暗的 ⇒ 白等到 60 秒超时。
        ⚠️ 闸门在**状态机**上（`machine.card_picked`），不是 Runner 的属性 ——
        写成 `self.card_picked = False` 会静默地在 Runner 上新建一个没人读的字段。
        """
        self.machine.card_picked = False

    def _state_label(self, state: TowerState) -> str:
        """用月塔自己的中文页面名，别退回枚举的 ``value``（日志和诊断都靠它）。"""
        return state_label(state)
