"""支线故事：把当前这一期的每一关从头打到尾。

## 这条路线在做什么

支线故事每两周刷新一期，每期要「跑图 + 重复打关卡领奖励」。一期的关卡串在一张
**关卡地图**上（虚线路径 + 若干节点），当前所在节点由角色身上的一枚**发光徽记**
（金色准星环 + 中间青色菱形闪光）标出来。打完一关回到**场景页**，页面上有个
**闪烁的蓝色三箭头**指向下一关；**箭头没了就说明这一期到头了**。

## 复用优先（用户 2026-10-15 明确的开发纪律）

队伍选择 / 准备战斗 / 剧情播放与跳过 / 结算确认 / 通关提示 / 体力弹窗 / 自动战斗
这一段**与主线同页、同长相**，实测分数印证了（`select_team` 0.9639、
`start_mission` 0.9544、`results_confirm` 0.9786）—— 所以整套沿用
`StoryStateMachine` 与 `StoryAction`，本类只在它前面插几种它不认识的页面。

## 独有页面与判据

| 页面 | 判据 | 实测 |
|---|---|---|
| 支线故事页「快速入场」 | 模板 `quick_entry` | 本页 1.0000，其他页面最高 0.4286 |
| Episode 详情页「冒险」 | 模板 `adventure` | 本页 1.0000，其他页面最高 0.5760 |
| 关卡地图 | 模板 `map_panel` | 本页 1.0000，其他页面最高 0.4079 |
| 场景页 | 模板 `replay`（「重新进行」） | 本页 0.8574~1.0000，其他页面最高 0.5475 |
| 场景页的蓝色三箭头 | 区域青色像素量 | 本页 7489~16413；支线故事列表页 1190（低于阈值 3500），其余页面 0 |
| 战斗关 CLEAR | 模板 `battle_clear`（**CLEAR 字标带**）+ **白掩膜口径** + 位置过滤 | 本页 0.9754~1.0000（6 帧、4 种底图）；剧情关 CLEAR 0.2138、其余一切 ≤0.3036 |
| 剧情关 CLEAR | 别名 `story_clear` → 主线 `clear` | 本页 0.9354（同一张模板、同一个区域与阈值、同一个命中点） |
| 「完成故事」弹窗 | 模板 `complete_popup` | 本页 1.0000 / 0.9995 / 0.9995，其余页面最高 0.3204 |

⚠️ 后两条判据**本身都不排他**（表格里那两个非目标命中就是证据），安全性来自
「页面锚点排他 + 决策顺序」：`_arrow_pixels` 只在 `replay` 命中时才读、
`_cursor_point` 只在 `map_panel` 命中时才读。改动决策顺序前先看
`tests/test_epic7_side_story.py::SideStoryJudgementTests`。

## 战斗关 CLEAR 的判据：为什么既换模板、又换口径（2026-10-15 第三次实跑）

**症状**：同一屏（战斗关 CLEAR 页）第二次实跑能认、第三次实跑认不出。两张诊断帧
的分数是 **0.9304** 与 **0.9115**，阈值为 **0.92** —— 差 0.0085 被拒。判据不是
「坏了」，是**间歇的**。

**第一层原因 · 口径**：原来是原样 RGB 比（`TM_CCOEFF_NORMED`），把模板的**底图**
一起算进相似度。CLEAR 横幅的**发光是脉冲动画**，于是同一页在同一台机器上、不同
帧的分数在 0.9115~1.0000 之间漂，阈值正好夹在中间。作者当年把阈值往**上**调到
0.92 去躲「场景页 0.8429 的旁命中」，方向与真阳性相反。

**第二层原因 · 模板**：只换口径还不够 —— 原来的模板裁的是横幅那团**发光**
（330×100 @(665,360)），而发光区**分不开真 CLEAR 与剧情关 CLEAR**：白掩膜下
真 CLEAR 0.9946、剧情 CLEAR 0.9554，只差 0.04。而剧情关 CLEAR 是**必须挡住**的
邻居（`_side_decision` 里 `battle_clear` 判在 `story_clear` 前面）。

⇒ **两样都换**，换成一个可解释的判据：**「CLEAR」字标带**
（装饰线 + 两端小菱形 + 五个字母，345×80 @(795,440)）＋ **白掩膜口径**。
字标才是这张横幅唯一的**静态语义标识**；发光只是动画，底图只是场景。

实测（`_probe_battle_clear_ruler2.py`，全库 456 张）：

| 这一族 | 原样 RGB | **白掩膜** |
|---|---|---|
| 真·战斗结算横幅（13 帧，≥4 种底图） | 0.8197~1.0000 | **0.9398~1.0000** |
| **剧情关 CLEAR**（4 帧，必须挡住） | 0.4614~0.4630 | **0.2133~0.2138** |
| 真实战斗帧 / 技能演出（11 帧） | 0.1523~0.4489 | **0.0000~0.2747** |
| 其余 430 张的天花板 | 0.5353 | **0.3036** |

⇒ 真阳性地板与其余天花板的间隔从 0.28 拉到 **0.64**，且与底图、与发光相位无关。
阈值 0.80 是**在这把新尺子上重扫全库**定出来的（离天花板 0.496、离地板 0.140）。

**这不是新发明**：`core/matcher.py` 顶部的 `MATCH_MODE_WHITE_MASK` 就是为这个病
准备的，月塔的 `auto_off`（`evidence/tower.py`）已经用同一套药方治好过同一个病
（0.7492 → 0.9214）。这里照抄那份写法：口径逐锚点声明，`_locate` 只转发。

## 「完成故事」弹窗：它同时是**判据**和**落点**（2026-10-15 实跑补）

用户实跑死在第一关：CLEAR 点完之后干等 45 秒，报「转场超时 动作=clear
当前已确认页面=完成故事」。诊断帧上 `complete_popup` 命中 0.9995、`next_action`
也正确返回 `close_complete_popup` —— **判据没问题，是契约漏了这个落点**。

`runner_base` 的转场验收是**白名单**（`_confirmed_page ∈ target_pages`），而契约不成立时
主循环**不是**「继续做当前动作」，而是把当前动作置成 `None` 整个丢弃
（`elif last_transition_action is not None:` 那一段）。于是：
弹窗认出来了 → 没人去关 → 等到 `WAIT_RESULTS` 超时 → 退出码 1。

⇒ 两个 CLEAR 动作的落点白名单必须含「完成故事」（`_CLEAR_TARGET_PAGES`）。
⇒ 剧情关 CLEAR 因此**自己接管**（判据仍整个复用主线，只有契约自有）——
把「完成故事」加进**主线**的 `clear` 只会把风险摊到已验证的主线上，收益却一样。


狗粮走的是「特别的时间之书」那颗入口，与本期这条路的「快速入场」不是同一个按钮；
狗粮的 `episode_adventure` 在本期详情页上只有 0.2380（本期按钮左侧多一个卷轴图标、
按钮更宽）⇒ 详情页必须有自己的锚点。

## 两处动态元素为什么不用模板

- **当前角色的光标**：那枚徽记叠在**角色立绘**上，而立绘每个角色、每一期都不同
  ⇒ 模板必然含「会变的内容」。改用**颜色**定位徽记中心那枚**青色菱形**
  （实测 H≈90、S≈136、V=255），它与角色无关 —— 角色蓝甲实测 H≥119、V≈181，
  落不进判据区间；在地图区域内它也是唯一的细长候选（area=288 @ (1180,489)）。
- **蓝色三箭头**：闪烁让亮度大幅波动（同一位置实测从 V=245 掉到 V=70，CLEAR 页
  整幅压暗时只有 V≈73）⇒ 模板匹配会跟着掉分，只能改用**区域青色像素量**。

## 终点

用户 2026-10-15 拍板：「到了本该出现蓝色三箭头的地方，**箭头没了、只剩下重新进行**，
就说明关卡已经到头了」。所以本路线的终止结论是「场景页连续若干帧看不到箭头」。

⚠️ 必须**连续多帧**：箭头是闪烁的，单帧看不见不等于打完了（见 `_ARROW_MISS_LIMIT`）。

⚠️ 而且这几帧的账**只在「提交路径」上记**（`preview` 会还原，见 `_scene_action`）——
所以「认识但这一帧没动作」必须由 `next_action` 自己返回 `None`，
不能推给主线的 `UnrecognizedScreen`，否则主循环不会再提交、这笔账永远数不到 12。

## 开局接力（2026-10-31）

用户原话：「有活动的时候，首页那个入口会被活动顶替掉，所以这条路线不是每次都能导航进去
⇒ 我到时候会自己把故事点进去、停在准备战斗之类的地方，你要能接力」。

### 为什么以前被列为「不能接力」，现在可以了

`RESUME_EXEMPT["side_story"]` 当年写的是：**场景页会被 `battle_scene_visible` 判成「局内」**
（实测 `True`），而 `StoryRunner` 那支「接力落在局内」会**跳过状态机**、直接把这局交给
战斗监督 ⇒ 停在场景页启动就一路磨到绝对超时。

⇒ 解法不是改那个会影响全部 14 条路线的判据，而是**顺序**：本路线的六条自有判据
（含 `replay` 场景页）**全部排在 `battle_scene_visible` 之前**。场景页先被 `replay` 认走，
就永远走不到「局内」那一条。2026-10-31 实测复核：
`scene.png` / `scene_without_arrow.png` 上 `battle_scene_visible=True` 依旧成立（陷阱还在），
而 `replay` 两张都命中；四张真实战斗帧（`epic7_story/battle*.png`）上**当时十二个接力锚点全不命中**
（如今是十四个，新增两颗是 PC-only，模拟器下恒不命中）⇒ 两条路互不遮蔽。

### 落点与状态

顺序见 `_SIDE_RESUME_ORDER`，落点状态**必须拨对**（不能指望第一帧自愈）：
``prepare_battle`` 在 `WAIT_COMPLETE/WAIT_NEXT_STAGE` 下只记轮次不点击；
``_scene_action`` 用「状态不是 `WAIT_NEXT_STAGE`」当「刚打完一关」的闸门 ——
停在场景页接力时正好靠这一条把用户手动打完的那一关计进去（与竞技场的计数口径同源）。

### 刻意不接的页

`通关提示` / `奖励结算` / `额外奖励` / `下一关入口`：它们由主线动作处理，而主线那些动作的
落点白名单写的是**主线**的下一页。本路线在结算之后落到的是场景页 —— 接上去只会把
「落点对不上」这个坑搬进接力。这几页认不出就返回 `None`，回退到
「一路 Back 回大厅再重新导航」，与加接力之前完全一致（失败关闭）。

### 2026-11-06 补：PC 的「期次主页」中间层

12:45 那轮批量里支线故事独立 ✗，12:58:21 日志是
`操作=enter_quick_entry 目标页面=Episode详情/关卡地图` → 12:59:23
`页面=关卡入口 状态=超时无进展`。诊断帧不是这两页中的任何一页，而是
「秘密校兔篇」**期次主页**（左侧本期徽章、右侧「故事 / 奖励 / PV」三颗标签）——
PC 客户端从「快速入场」进来比模拟器多一层中间页。旧代码里：

1. **运行期**：本路线各判据在这页全 `None` ⇒ `UnrecognizedScreen` ⇒ 干等 60 秒超时；
2. **接力**：`detect_resume_point` 的十二个锚点同样全 `None` ⇒ 人手动停在这页启动会退回大厅重走。

两者是**同一个洞**（少认一页），一次补齐：新增两颗 PC-only 可选判据
（`event_home_reward` / `event_home_pv`），既进 `_side_decision` 点「故事」继续前进，
也进 `_SIDE_RESUME_ORDER` 作为接力落点；同时把 `enter_quick_entry` 的 `target_pages`
补上「期次主页」，否则点完「快速入场」明明落对了页，转场契约却判「目标页面未出现」。

⚠️ **PC-only 隔离**：两张图只放 `templates/side_story/pc/`，共享目录里没有同名图。
模拟器下 builder 得到空元组 ⇒ 原子恒 `None` ⇒ 运行期分支与接力落点都不启用，
模拟器行为零改动。这是「平台差异只落在图片上」那条总原则的又一次应用。

⚠️ **未真机复验的两件事**：①点「故事」之后究竟落到哪一页（白名单按前进页列了
4 个，落错会在 4 次重试后带诊断包失败关闭）；②这一页目前只有一张真机帧，
下一期换皮后两颗图还认不认得出。两条都写进 `docs/PC_TEMPLATE_MIGRATION.md` 欠账。
"""

from __future__ import annotations

from dataclasses import dataclass, replace
from itertools import combinations
from pathlib import Path
import re
from time import sleep as default_sleep
from typing import Any, Callable, Optional

import cv2
import numpy as np

from auto_game_unified.core.battle_supervisor import (
    BattleConfig,
    BattleObservation,
    BattleSupervisor,
)
from auto_game_unified.core.countdown import remaining_text
from auto_game_unified.core.matcher import (
    MATCH_MODE_RAW,
    MATCH_MODE_WHITE_MASK,
    Match,
    find_all_templates,
    find_best_template,
    find_template,
    load_template,
    locate_with_fallback,
)
from auto_game_unified.core.recovery import RecoveryGate
from auto_game_unified.core.runtime import ResourceExhausted, Runtime, StaminaExhausted
from auto_game_unified.core.vision_ocr import get_ocr_engine, run_ocr
from auto_game_unified.games.epic7.battle_controls import battle_scene_visible
from auto_game_unified.games.epic7.evidence.moonlight_theater import (
    REFERENCE_SIZE as _MOONLIGHT_REFERENCE_SIZE,
    REGIONS as _MOONLIGHT_REGIONS,
    THRESHOLDS as _MOONLIGHT_THRESHOLDS,
)
from auto_game_unified.games.epic7.resume_probe import ResumePoint
from auto_game_unified.games.epic7.shared_text import confirm_text_template, find_exact_text
from auto_game_unified.games.epic7.story import (
    StoryAction,
    StoryRunner,
    StoryState,
    StoryStateMachine,
    StoryTemplates,
    build_story_templates,
    state_label,
)
from auto_game_unified.games.epic7.unknown_screen import UnrecognizedScreen


class SideStoryCleared(StaminaExhausted):
    """本期支线故事的关卡已经全部打完。

    与月塔的 ``FloorsConquered`` 同族（都继承 ``StaminaExhausted``，退出码 2「跑完了但
    没得跑了」）：对用户来说这不是失败，是「这一期已经通到底」。走这条出口会让基类
    顺手把游戏带回首页（``_close_out``），不用人工收拾。
    """

    # 本期通到底是自然终点：汇总显示「完成」，理由（没有传单/已通完）留在明细。
    natural_end = True


class SideStoryCountdownRead(ResourceExhausted):
    """【只读巡检】刷新倒计时已经读到了，本可以就此收工。

    为什么借用 ``ResourceExhausted`` 这条通道（退出码 2 = 「没得干了」）：它是基类
    主循环**唯一**认识的「正常业务终止」出口 —— 挂 ``RuntimeError`` 会被当成
    「页面没认出来」，只 sleep 一轮然后 continue，同一帧反复抛、磨到状态超时才报错
    （见 ``SideStoryCleared`` 与 ``MoonlightCleared`` 的同一段说明）。
    走这条出口顺带把游戏带回首页，正是巡检收尾想要的效果。

    ``stop_label`` 是写进日志 ``停止=`` 后面的文案，与其它路线的口径一致。
    """

    stop_label = "支线刷新倒计时已读取"

    def __init__(self, payload: dict[str, Any]) -> None:
        super().__init__(
            f"{remaining_text(payload)}"
            f"（原文 {payload.get('raw', '')}）"
        )
        self.payload = payload


class SideStoryCountdownEnded(ResourceExhausted):
    """【只读巡检】左下角变成「开启其他支线故事」= 本期已到期、可开启新一期。

    与 ``SideStoryCountdownRead`` 同族（也走退出码 2 的正常业务终止通道）：对用户
    这不是失败，是「这一期到期了，可以去打新支线」。差别只在 payload 带
    ``ended=True``、没有 days/hours —— 上层据此写「已结束」而不是「剩余 0 天」。

    为什么单独一类而不是塞进 ``SideStoryCountdownRead``：那类的 payload 契约是
    ``days/hours`` 必有，``main._read_period_countdown`` 会直接取这两个键落盘。
    结束态根本没有数字，硬塞 0 会变成假读数。
    """

    stop_label = "支线本期已到期、可开启新支线"

    def __init__(self) -> None:
        payload = {"ended": True, "raw": "开启其他支线故事"}
        super().__init__(payload["raw"])
        self.payload = payload


# ── 关卡地图上「当前角色的光标」───────────────────────────────────────────────
# 只在地图上找（区域刻意切掉顶部资源栏与底部按钮条，那是 UI 最密集的两条带）。
_CURSOR_REGION = (0, 120, 1982, 840)
# 青色菱形的颜色区间。V 取 230 是因为徽记是「发光」的（实测菱形只有 12x31 像素
# 落在饱和区，外围是浅金色描边）。
_CURSOR_LO = (85, 60, 230)
_CURSOR_HI = (112, 255, 255)
_CURSOR_AREA_MIN = 150
# 菱形是**竖长**的（实测 w/h = 0.55，即 18x33）。这条比例是把它与地图上其他青色
# 小块分开的关键：唯一另一个候选 (1107,274) 实测 28x16、比例 1.75，是横的。
_CURSOR_ASPECT = (0.25, 0.85)
_CURSOR_HEIGHT = (18, 60)

# 菱形中心 → 紫色双剑图标（= 真正要点的位置）的固定下移量。
# 实测 06_map_wait.png：菱形中心 (1180,489)、紫剑中心 (1182,605)，差 (2,116)。
#
# ⚠️ 用户 2026-10-15 明确要求**不要**把紫色双剑放进判据（「这紫色不一定有，你就忽略
# 吧」）—— 所以这里是「往下固定像素」，不是「找到紫剑再点它」。
_CURSOR_CLICK_DY = 116

# ── 场景页的蓝色三箭头 ──────────────────────────────────────────────────────
_ARROW_REGION = (1600, 600, 382, 340)
# 场景页的箭头是亮青白色（实测 HSV≈(90,49,245)）。这里的 S/V 下限刻意低于实测值，
# 是为了容忍它闪烁到偏暗的那几帧（实测最低 41_scene5.png 只有 7489 像素）。
_ARROW_LO = (85, 40, 200)
_ARROW_HI = (100, 255, 255)
_ARROW_PIXELS_MIN = 3500
_DIM_ARROW_LO = (82, 32, 65)
_DIM_ARROW_HI = (109, 255, 255)
# 箭头闪烁：单帧看不见不算数。连续这么多帧都看不见才承认「本期打完了」。
#
# ⚠️ **这里的「帧」不是秒**。原注释按「帧间隔 = poll_seconds(1.0s)」写，于是 12 帧
# 被当成 12 秒；实测一帧真实开销约 2 秒（取图 + 本帧识别跑两遍 + 1 秒轮询），
# 12 帧要 24 秒 —— 2026-11-27 实跑里，人眼看着箭头两三秒没出现就能判定没有了，
# 程序却要干等 24 秒（日志里那一段一行不写，看着像卡死）。
# 用户当天两次拍板：先降到 6 帧（约 12 秒），再降到 4 帧（约 8 秒）。
_ARROW_MISS_LIMIT = 4
# 箭头位置在所有场景页上几乎不动（实测 1840/1774/1897，y 749~751）。点它的中心。
_ARROW_CLICK_POINT = (1820, 750)

# 命中中心必须落在这个 x 之后才算数。目前只有 ``battle_clear`` 需要它：
# 旧尺子（横幅发光区 + 原样 RGB）下，场景页也能拿 0.8427（25_after_confirm2.png），
# 而真 CLEAR 页的命中恒在 **(830,410)**、那一处旁命中在 (579,374) —— 横坐标是当时
# 唯一分得开两者的一维（旧阈值 0.92 比那处旁命中高，但比真 CLEAR 里最弱的一张
# 0.8223 也高，两头都夹着，判据是间歇的）。
#
# ⚠️ 换尺子之后（字标带 + 白掩膜，见 `_SIDE_MATCH_MODES`）这一条**不再是防线**：
# 新模板的命中恒在 **(967,480)**，而非 CLEAR 帧的全库天花板只有 0.3036，阈值
# 0.80 自己就挡住了。留着它是第二道 —— 这个判据的误判代价是「在非 CLEAR 页上
# 点 (1820,750)」。**别**因为「阈值已经够了」就删掉它。
_LOCATE_MIN_X = {"battle_clear": 700}

_SIDE_TEMPLATE_NAMES = (
    "quick_entry",
    "adventure",
    "countdown_ended",
    "map_panel",
    "replay",
    "battle_clear",
    "complete_popup",
    "next_difficulty",
    "entry_exhausted",
    # ②③ 据点：队伍页「可完成1次。」（区分据点队伍页与①/④队伍页）+ 场景页「离开」按钮。
    "outpost_team",
    "outpost_leave",
    # ── 连打链路（2026-11-01 立项，2026-11-12 订正顺序）：①→②→③→④ 一条龙 ──
    # 段位定义见 ``_SEG_LABELS``：①普通关卡 → ②摩罗戈拉 → ③哥布林 → ④BOSS 阶梯。
    # 地图节点图标（点了让角色走过去）。「boss_node」= 骷髅徽章（BOSS 独有，城堡+标签
    # 都不能进模板：标签横幅所有节点同形，实测混出 0.60 假阳性）。
    "boss_node",
    "goblin_node",
    # morola 是**双候选**（清晰态 + 雾态），见 SideStoryTemplates 字段注释。
    "morola_node",
    # 地图右下「准备战斗」绿按钮。⚠️ 它**常显**（角色永远站在某个节点上、那节点永远
    # 选中）——只能「点了节点且画面稳定后」点它，见 `_map_navigation_action`。
    "prepare_battle_map",
    # 大地图里跨**小地图**的传送门（绿色圆盘 + 深绿箭头，下方挂一行「前往X入口」）。
    # 2026-11-27 用户指出：①段打完点「离开」回地图后，若这一层小地图还有下一张
    # 小地图，地图上就有这颗门；点它进下一张小地图，从那里继续打普通关卡，
    # **不是**直接去打摩罗戈拉/哥布林。⚠️ 它**常显**（这一层没打完时也在），
    # 所以只在「刚点完离开」的待判窗口里读它，见 `_pending_submap`。
    "submap_portal",
    # 队伍/辅助英雄准备页左上「返回」（复用主线 navigation/story_back.png，实测 0.999）。
    "story_back",
    # BOSS 首进场：选择辅助英雄页左下「变更」+ 难度列表「中级行」+「选择队伍」。
    # ⚠️ 名字**不能**叫 `select_team` —— 主线已有同名模板（① 选队判据），重名会整条遮蔽。
    "helper_change",
    "diff_mid",
    "boss_select_team",
    # 同一颗绿胶囊的**空位态**文案：「选择辅助英雄」（辅助英雄还没选时它顶掉「选择队伍」）。
    # 2026-11-28 07:16 实拍：这一页认出了难度列表、也点对了档位，但右下没有「选择队伍」
    # ⇒ BOSS 首进场第二拍找不到按钮，只能干等。点它进「选择辅助英雄」列表页，
    # 那一页的确认按钮同样是「选择队伍」，由主线接管（见 `_boss_first_entry_action`）。
    "boss_select_helper",
    # 支线故事页右侧「支线故事」标签（2026-11-12）：绕开会被活动顶掉的「快速入场」，
    # 点它进「可进入的支线故事」列表。本页 1.0000 / 列表页 0.6637。
    "sub_story_tab",
    "sub_story_list_title",
    # ── 期次主页「故事/奖励/PV」（2026-11-06，PC 专属、可选）──
    # 点了「快速入场」后**先**落到这一页，右侧是三颗标签，不是关卡地图也不是
    # Episode 详情。两张图都是「只放 pc/」的可选模板：模拟器解析不到 ⇒ 空元组
    # ⇒ `_locate` 恒 None，运行期与接力都完全走改动前的路径。
    # 用**两颗**而不是一颗：它们是两枚不同形状的功能标签，本期美术换皮时
    # 只要还有一颗长得一样就能接上；单颗一旦换皮就整页认不出。
    "event_home_reward",
    "event_home_pv",
)

# 判据（模板 + 区域 + 阈值）**整个复用主线那一份**的别名 → 主线锚点名。
#
# 目前只有一项：**剧情关的 CLEAR**。它跟主线是同一页、同一张模板、同一个区域与阈值
# （实测 0.9354），连点击点都一样（命中的中心）。不同的只有**动作契约** ——
# 主线那份只声明「结算确认/通关提示」，而这条支线每关打完都会先弹「完成故事」，
# 落点必须把弹窗页也算进去（见 `_side_decision` 里那段注释）。
#
# ⚠️ 刻意**不**把区域与阈值抄进 `_SIDE_REGIONS` / `_SIDE_THRESHOLDS`：主线那两张表在
# ``__init__`` 里会被**按证据画像重建**（`templates.evidence.atoms`），值跟我们看到的
# 常量未必一致 ⇒ 抄一份就是两个数源，迟早漂。走主线的 `_locate` 永远同步。
_MAINLINE_TEMPLATE_ALIASES = {"story_clear": "clear"}

# 两个 CLEAR 动作共用的落点白名单：「完成故事」弹窗 → 结算确认 → 通关提示。
#
# ⚠️ **少了「完成故事」这一项，整条路线会挂**（2026-10-15 实跑就是这么死的）：
# 主循环的转场验收是 `_transition_completed`（`_confirmed_page` 必须在
# `target_pages` 里），契约不成立时它**不是**「继续做当前动作」，而是
# `runner_base.run()` 里那一段：
#     elif last_transition_action is not None:
#         action = (旧动作 if 已确认页面 == 旧动作来源页 else None)
# 这条支线打完一关先弹「完成故事」⇒ 已确认页面 =「完成故事」≠ 来源页「通关结算」
# ⇒ 当前动作（明明是刚认出来的 `close_complete_popup`）被置成 `None` 整个丢弃，
# 于是弹窗没人关，一路等到 `WAIT_RESULTS` 的 45 秒超时，退出码 1。
# 实测证据：诊断帧上 `complete_popup` 命中 **0.9995**、`next_action` 也返回
# `close_complete_popup`，但日志里从 CLEAR 点击到超时之间**一个动作都没有**。
_CLEAR_TARGET_PAGES = ("完成故事", "结算确认", "通关提示")

# 「完成故事」弹窗里「点击关闭」那一行所在的位置（实测 14/23/31 三张弹窗帧一致）。
# 弹窗是模态遮罩，点它身上任何地方都会关掉，取这一行只是为了让日志里的坐标有出处。
_POPUP_CLOSE_POINT = (990, 790)

# 期次主页「故事」金色相框的**文字中心**（2026-11-06 12:59 真机帧实测）。
# 相框本体约 x 1580~1920 / y 250~700，点文字中心一定落在按钮里；不用 `_locate`
# 的命中点，是因为两张判据图裁的是「奖励」「PV」，不是这颗「故事」按钮。
_EVENT_HOME_STORY_POINT = (1710, 440)

# 「故事」点下去的落点白名单。**刻意不含「期次主页」与「支线故事」**：
# 含前者会让「点了没反应」被当成转场成功（静默降级）；含后者会在
# 期次主页 ↔ hub 页之间来回点，直到 99 轮耗尽。真落在没登记的前进页上，
# 转场契约会在 4 次重试后带诊断包失败关闭 —— 比 60 秒无声超时好排查。
_EVENT_HOME_TARGET_PAGES = (
    "Episode详情",
    "关卡地图",
    "关卡入口",
    "剧情关卡入口",
)

# 本路线独有的区域 / 阈值（早期六条自有页 + 连打链路 + PC 期次主页）。
# 提成模块常量而不是直接写在类体里，是因为
# ``__init__`` 还要再用一次（理由见那里）。
_SIDE_REGIONS = {
    "quick_entry": (100, 950, 520, 182),
    "adventure": (1340, 950, 642, 182),
    # 倒计时结束态的循环箭头图标：Episode 页左下角固定位 (40,1022)，
    # 只罩图标那一小块 —— 与未结束态的闹钟图标同位置、不同形状。
    "countdown_ended": (30, 1008, 90, 72),
    "map_panel": (1740, 220, 242, 372),
    "replay": (1600, 960, 382, 172),
    "battle_clear": (400, 200, 1000, 500),
    "complete_popup": (600, 150, 800, 400),
    # 「下一个难度」在右下角按钮条里（实测命中中心 (1767,943)）。区域罩住整条右下按钮带。
    "next_difficulty": (1500, 860, 482, 170),
    # 「可入场次数已全部耗尽。」气泡：右下角白色圆角条，实测命中中心 (1672,930)。
    # 区域罩住整条右下按钮带上方那一段（含数字「0/5」与句子）。
    "entry_exhausted": (1450, 870, 490, 130),
    # ②③ 据点队伍页「可完成1次。」白气泡：战斗开始按钮上方，实测命中中心 (1660,934)。
    # 区域罩住右下按钮带上方那一段（不含左侧任务栏、不含顶部敌人栏）。
    "outpost_team": (1400, 850, 582, 282),
    # ②③ 据点场景页「离开」按钮：左下棕色圆角按钮（左箭头+「离开」），实测命中中心 (170,1047)。
    # 区域罩住整条左下按钮带（离开/大厅）。⚠️ ①/④ 场景页也有「离开」按钮、同一位置也会命中，
    # 但本判据只在 `_in_outpost` 模式下使用（见 `_side_decision`），不会误触①。
    "outpost_leave": (40, 960, 320, 172),
    # 跨小地图的传送门：它可能出现在地图上任意一处（是地图节点之一），
    # 所以区域就是整块地图主体（顶部 HUD 之下、底部按钮条之上）。
    "submap_portal": (0, 90, 1740, 900),
    # 支线故事页右侧那颗「支线故事」标签（模板 165x38 @ (1630,348)）。
    # 只在支线故事页命中（1.0000），列表页 0.6637 ⇒ 区域给右侧整列。
    "sub_story_tab": (1480, 240, 502, 340),
    # 「可进入的支线故事」标题：列表顶部（模板 230x42 @ (1490,170)）。
    "sub_story_list_title": (1380, 110, 602, 220),
    # ── 连打链路 ── 地图节点区域 = 整个地图视野（不含顶部 HUD y<90 与右侧任务栏 x>1740）。
    # ⚠️ 必须给大区域：视角会平移（相机跟角色走），节点可能出现在视野任何位置；
    #    默认视角下 goblin 中心 y≈62、大半被顶部 HUD 挡住 ⇒ 平移后才能匹配到。
    "boss_node": (0, 90, 1740, 900),
    "goblin_node": (0, 90, 1740, 900),
    "morola_node": (0, 90, 1740, 900),
    # 地图右下「准备战斗」绿按钮，固定位命中中心 (1572,1035)。
    "prepare_battle_map": (1400, 980, 560, 152),
    # 「返回」左上角，实测命中中心 (56,98)。
    "story_back": (0, 30, 260, 150),
    # 「变更」在两个页面位置都出现（helper 视图左下 (155,1070) / 列表视图中下 (1207,1068)）
    # ⇒ 区域罩整条底部按钮带；用命中点的 x 坐标区分是哪个视图（<400 = helper 视图）。
    "helper_change": (0, 1000, 1982, 132),
    # 难度列表左侧四行的「盾牌+档位名」文字区（中级行实测命中中心 (164,547)）。
    "diff_mid": (40, 250, 320, 860),
    # 难度列表/helper 页右下「选择队伍」绿按钮，实测命中中心 (1695,1070)。
    "boss_select_team": (1400, 1000, 560, 132),
    # 同一位置的**另一颗**按钮：辅助英雄还空着时，这页右下写的是「选择辅助英雄」。
    # 实测命中中心 (1621,1034)，模板 193x46 只裁白字与两边留白。
    "boss_select_helper": (1400, 1000, 560, 132),
    # ── 期次主页右侧标签栏（2026-11-06 12:59 真机帧）──
    # 两颗各自罩住自己那一枚标签的**常驻位置**，刻意不共用一大片搜索区：
    # 共用 (1380,640,602,400) 时「奖励」纸带能滑到别页的白色横条上，
    # 全库负例天花板从 0.4285 抬到 0.5808（outpost_scene.png），余量白白丢掉 0.15。
    "event_home_reward": (1380, 640, 602, 220),
    "event_home_pv": (1380, 780, 602, 220),
}
# 结束态图标阈值：本帧 1.0000 / 未结束态 0.4647 / 全库夹具最高 0.5620（魔塔 home）
# ⇒ 两头各留 0.24、0.20 空档，证伪维度是「循环箭头 vs 闹钟」。
_COUNTDOWN_ENDED_THRESHOLD = 0.80

_SIDE_THRESHOLDS = {
    "quick_entry": 0.82,
    "adventure": 0.82,
    "countdown_ended": _COUNTDOWN_ENDED_THRESHOLD,
    "map_panel": 0.82,
    "replay": 0.82,
    # ⚠️ 0.80 是**在新尺子上重新扫全库**定出来的（`_probe_battle_clear_ruler2.py`，
    # 全库 456 张），不是把旧值搬过来 —— 旧值 0.92 在两个意义上都是错的：
    #   * 它比真阳性里最弱的一张（0.9115，第三次实跑诊断帧）还高 ⇒ 判据间歇失效；
    #   * 它配的那张模板（横幅发光区）根本**分不开**真 CLEAR 与剧情关 CLEAR。
    # 实测（新模板 = 字标带 + 白掩膜口径）：
    #   * 真·战斗结算横幅（13 帧，跨 4 种以上底图）…………… 0.9398 ~ 1.0000
    #       · 本路线自己那 6 帧更稳：0.9754 ~ 1.0000
    #   * **剧情关 CLEAR**（必须挡住，`_side_decision` 里它排在后面）… 0.2133 ~ 0.2138
    #   * 真实战斗帧 / 技能演出帧 …………………………………… 0.0000 ~ 0.2747
    #   * 其余 400+ 张全库画面的天花板 …………………………… 0.3036（月塔楼层列表）
    # ⇒ 0.80 离天花板 0.496、离真阳性地板 0.140，两边都宽。偏向命中侧取低：
    #   这里漏判的代价是整条路线卡死 45 秒，误判的代价是点错一次 —— 前者大得多。
    "battle_clear": 0.80,
    # 弹窗标题在 3 张实拍帧上是 1.0000 / 0.9995 / 0.9995，其余页面最高 0.3204。
    "complete_popup": 0.82,
    # 白掩膜口径：本页 1.0000，负例最高 0.4262（普通场景页 / 无箭头场景页 / 地图 /
    # 支线故事页 / 战斗 CLEAR）。0.60 离负例 0.17、离真阳性 0.40。
    "next_difficulty": 0.60,
    # 「可入场次数已全部耗尽。」：原样 RGB 口径（白底深字，气泡本身高对比，足够特异）。
    # 真阳性 1.0000（摩罗戈拉 0/1 自匹配）/ 0.945（用户地狱级 0/5 截图，跨来源一致）；
    # 负例全库最高 < 0.5（可打态队伍页 / BOSS 各页 / 普通场景页 / 地图 / 据点场景页
    # 全部 no-match@0.5）。0.60 离负例 0.10、离真阳性 0.35。②③ 据点次数用尽与
    # ④ BOSS 地狱级打满**通用**这一句：出现即「这一段次数用尽」，
    # 但只有 ④（最后一段）才收工，②③ 由段落账本推进下一段。
    "entry_exhausted": 0.60,
    # ②③ 据点队伍页「可完成1次。」：原样 RGB。真阳性 1.0000（哥布林据点队伍页 03_team_ready）；
    # 负例 ① 队伍页 team.png / 选择队伍页 02_team 均 no-match@0.6。0.70 离天花板余量充足
    # （已知负例全 < 0.6）。⚠️ 阈值 0.70 先按经验填，未跑全库负例扫描复核。
    "outpost_team": 0.70,
    # 支线故事页「支线故事」标签：本页 1.0000、列表页 0.6637 ⇒ 0.85 干净隔开。
    "sub_story_tab": 0.85,
    # 列表页标题：列表页 1.0000、支线故事页 0.5238、Episode 页 0.5126 ⇒ 0.85。
    "sub_story_list_title": 0.85,
    # ②③ 据点场景页「离开」按钮：原样 RGB。真阳性 1.0000（哥布林据点场景页 05_after_confirm）；
    # ① 场景页 scene.png 同样命中 0.9577（同一按钮、同一位置，符合预期），
    # 但本判据只在 `_in_outpost` 模式下使用，故 ① 误触不构成风险。0.70 余量充足。
    "outpost_leave": 0.70,
    # ── 连打链路（2026-11-01，全库 828 帧扫描定阈，D:/anaconda 跑 `_scan_nodes.py`）──
    # boss_node（骷髅本体 40x40）：三期地图实测 1.0000 / 0.9557 / 0.9540、选中态 0.9385，
    # 地图类负例最高 0.5451 ⇒ 0.80 离地板 0.14、离天花板 0.25，两头都宽。
    # ⚠️ 认不出时先查「是不是又把背景裁进模板了」，别降阈值。
    "boss_node": 0.80,
    # goblin_node（90x90）：清晰态 0.942~1.000；负例全库 ≤0.71（月塔/社区 0.638、
    # 旧支线帧 0.699）。0.80 离地板 0.142、离天花板 0.09。
    "goblin_node": 0.80,
    # morola_node（双候选，任一过阈即可）：清晰态候选在雾态帧只有 0.574（负例天花板
    # 0.638 反超 ⇒ 单候选不可行）；补雾态候选（裁自 14_map）后 13 张地图帧全 0.965~1.000。
    # 0.80 离地板 0.165。
    "morola_node": 0.80,
    # prepare_battle_map（285x80）：13 张地图帧 0.939~1.000，固定位 (1572,1035)。
    # ⚠️ 它**常显**，阈值高不高都不解决「什么时候该点」——那由 `_node_clicked`+画面
    # 稳定门控负责；0.85 只是把「别把别的绿按钮当它」兜住（team 页 no-match）。
    "prepare_battle_map": 0.85,
    # submap_portal（绿圆盘 + 深绿箭头，100x54，裁自用户 2026-11-27 实拍）：
    # 用户那张地图上 **1.0000**；同一颗门被角色挡住下半截时 0.4722；全库 507 张
    # 夹具负例最高 **0.4580**（狗粮 replay 页）⇒ 0.80 两头各留 0.34 / 0.32，很宽。
    # ⚠️ 挡住就不认，是对的：角色正站在门上说明**已经在这一边**，不需要再跳。
    "submap_portal": 0.80,
    # story_back（复用主线 navigation/story_back.png）：队伍准备/辅助英雄/次数用尽准备页
    # 全 0.999 @ (56,98)。0.85 余量充足。
    "story_back": 0.85,
    # helper_change（250x90）：helper 视图 1.000、列表视图 0.948~0.986；team 页 no-match。
    "helper_change": 0.85,
    # diff_mid（中级行文字区 170x75）：难度列表页 0.991~1.000（初级选中态/中级选中态都验过）；
    # helper 页左中「中级」大字误中 0.858 ⇒ 阈值 0.90 隔开，且行点击只在列表子状态触发（双保险）。
    "diff_mid": 0.90,
    # boss_select_team（500x90）：列表页 0.970~1.000、helper 页 0.948；team 页/地图 no-match。
    "boss_select_team": 0.85,
    # boss_select_helper（193x46，白字「选择辅助英雄」+ 两侧留白）：
    # 空位态难度列表页 1.0000；同页「选择队伍」那版 0.5138。
    # 全库 533 张夹具扫过（`_probe_eval_all.py`）：负例天花板 **0.6408**
    # （worldboss_support_reward 那张，支线走不到那页）⇒ 0.85 两头各留 0.15 / 0.21。
    # 两颗按钮**同一个落点**（都在右下那颗绿胶囊里），认错了也不会点歪；
    # 分开两张是为了让日志能说清当时是哪种状态。
    "boss_select_helper": 0.85,
    # ── 期次主页两颗标签（2026-11-06，原样 RGB）──
    # 全库负例扫描 `runtime_logs/_probe_event_home_anchor.py`（366 张可判帧，
    # 含 **5 张同期美术的支线故事 hub 页** —— 同一套立绘/背景、右侧却是菜单，
    # 是这套判据最硬的负例）：
    #   event_home_reward（420x105 白色「奖励」纸带）…… 正例 1.0000 / 负例 Top1 0.4285
    #   event_home_pv（220x130 黑色「PV」胶片条）……… 正例 1.0000 / 负例 Top1 0.5288
    #   同期 hub 页天花板：0.3668 / 0.3629（证明靠的是标签控件，不是本期背景）
    # 0.80 离负例天花板 0.27、离正例 0.20，两边都留得下。
    # ⚠️ 这一页目前**只有一张真机帧**（12:59 timeout_stage），单帧的自匹配 1.0000
    # 不等于跨帧稳健；两张图来自同一帧，能否扛住下一期换皮尚未验证。认不出是
    # **失败关闭**（返回 None ⇒ 回大厅重新导航），不会瞎点。
    "event_home_reward": 0.80,
    "event_home_pv": 0.80,
}

# 判据 → 比对口径。只有 `battle_clear` 走背景无关口径；其余锚点仍是原样 RGB。
#
# 为什么要给它换尺子（2026-10-15 第三次实跑）：原样 RGB 比（`TM_CCOEFF_NORMED`）
# 把模板的**底图**一起算进相似度，而 CLEAR 横幅的**发光是脉冲动画** —— 同一页在
# 同一台机器上，不同帧的分数能从 0.9115 漂到 1.0000，阈值正好夹在中间 ⇒ 判据
# **间歇失效**（第二次实跑认出、第三次认不出，同一屏）。
#
# 白掩膜口径（两侧先二值化成「哪些像素是白的」再比）把底图与发光一起抹平。
# **同一套药方月塔已经吃过一次**（`evidence/tower.py` 的 `auto_off`：0.7492 → 0.9214），
# 这里沿用，不再另造。
#
# 实测（`_probe_battle_clear_ruler2.py`，全库 456 张；模板 = 字标带）：
#
#   ==============================  ==============  ===========
#   这一族                           原样 RGB        白掩膜
#   ==============================  ==============  ===========
#   真·战斗结算横幅（13 帧）           0.8197~1.0000   0.9398~1.0000
#   **剧情关 CLEAR**（4 帧）          0.4614~0.4630   0.2133~0.2138
#   真实战斗帧 / 技能演出（11 帧）      0.1523~0.4489   0.0000~0.2747
#   其余 430 张的天花板               0.5353          0.3036
#   ==============================  ==============  ===========
#
# 白掩膜把「真阳性地板 / 其余天花板」的间隔从 0.28 拉到 **0.64**，而且与底图无关。
# ⚠️ 这一份**同时**是 `SideStoryStateMachine._MATCH_MODES` 指的对象（同一份，不是
# 抄一份）—— 判据只有一处实现，诊断脚本与真机走的是同一把尺子。
# ⚠️ 换口径**必须同时重定阈值**（见 `_SIDE_THRESHOLDS` 里那一档的来历）。
# ⚠️ 口径与模板是**一对**：旧模板（横幅发光区）配白掩膜也分不开剧情关 CLEAR
# （实测 0.9946 对 0.9554），换口径不换模板只解决了一半问题。
_SIDE_MATCH_MODES: dict[str, str] = {
    "battle_clear": MATCH_MODE_WHITE_MASK,
    "next_difficulty": MATCH_MODE_WHITE_MASK,
}

# 以文字/文字按钮为主体的支线锚点：PC 上原样不过阈时允许低通 + 近原生尺度。
# 地图节点、箭头、图标和已声明白掩膜的锚点不在此列。
# `helper_change` 也**不**在此列：它参与「BOSS 首次进场」排他判据，低通在
# Episode 详情页会误命中 0.867，把普通页当成难度页接管（返回 (True, None)）。
_SIDE_TEXT_ANCHORS: frozenset[str] = frozenset({
    "quick_entry", "adventure", "countdown_ended", "complete_popup",
    "entry_exhausted", "outpost_team", "outpost_leave",
    "prepare_battle_map", "submap_portal", "story_back",
    "diff_mid", "boss_select_team", "boss_select_helper",
    "sub_story_tab", "sub_story_list_title",
    "event_home_reward", "event_home_pv", "replay",
})


# ── 连打链路的段落账本（2026-11-01 建；2026-11-12 用户订正顺序）─────────────
# 用户口径（**2026-11-12 20:55 亲口订正**，以这条为准）：
#   ①正常关卡 → ②摩罗戈拉据点 → ③哥布林据点 → ④BOSS 骷髅阶梯 → 收工，
#   **一条运行内连起来**，段与段之间不再要求用户手动导航。
#
# ⚠️ 旧版把顺序写反了（骷髅②→哥布林③→摩罗戈拉④）。那不是口误：11-01 的
# 地图夹具 `map_default_view.png` 上「S.摩罗戈拉生长地 入场限制 **0/1**」、
# 「S.哥布林据点 **1/1**」—— 摩罗戈拉早已打完、哥布林还没打，说明真实顺序
# 就是「摩罗戈拉在前、哥布林在后」。旧代码先点哥布林、把已打完的摩罗戈拉
# 当终点（进去只看到「次数耗尽」→ 退场收工），凑巧能收尾，所以一直没暴露。
#
# 段的推进点（全部发生在「有明确证据的动作」上，不靠猜）：
#   ①→①  场景页连续 `_ARROW_MISS_LIMIT` 帧无箭头（= **这一层小地图**打完）⇒ 点
#        「离开」回地图 ⇒ 地图上有跨图传送门就点它，进下一张小地图**继续打普通关卡**
#        （2026-11-27 用户补的场景：大地图可能分好几张小地图，走到第一张的底部时
#        一样没有「下一关」箭头，但还没到据点段）；
#   ①→②  回地图后**没有**跨图传送门（或已跨过上限）⇒ 段落切到 _SEG_OUTPOST_1；
#   ②→③  摩罗戈拉场景页点「离开」回地图 ⇒ 段落切到 _SEG_OUTPOST_2；
#   ③→④  哥布林场景页点「离开」回地图 ⇒ 段落切到 _SEG_BOSS；
#   ④→收工 队伍准备页「可入场次数已全部耗尽。」⇒ 点「返回」→ 场景页点「离开」→ 回地图 ⇒
#         ``SideStoryCleared``。
_SEG_NORMAL = 0
_SEG_BOSS = 1
_SEG_OUTPOST_1 = 2
_SEG_OUTPOST_2 = 3
_SEG_LABELS = {
    _SEG_NORMAL: "①正常关卡",
    _SEG_OUTPOST_1: "②摩罗戈拉据点",
    _SEG_OUTPOST_2: "③哥布林据点",
    _SEG_BOSS: "④BOSS阶梯",
}
# 段 → 地图上要点的节点图标模板。
_NODE_TEMPLATES = {
    _SEG_OUTPOST_1: "morola_node",
    _SEG_OUTPOST_2: "goblin_node",
    _SEG_BOSS: "boss_node",
}
# 反过来查：点了哪一处节点 ⇒ 正在打哪一段。**这是段落最硬的来源** ——
# 节点图标本身就决定了他要去打谁，比「记一笔」可靠（2026-11-27 定）。
# 「入场限制 0/1」白气泡的阈值。同一张模板在两个据点上实测 **1.0000 / 0.949**
# （两处气泡的排版有细微差异），0.90 留 0.05 余量；数字一旦变成 1/1 会大幅掉分 ⇒
# 不命中就代表"这一处还没打完"，方向是安全的（宁可重复打，绝不跳过）。
_ENTRY_ZERO_THRESHOLD = 0.90
# 地图主体区（顶部 HUD 之下、底部按钮之上）。节点图标与「入场限制」气泡都在这里。
_MAP_NODE_REGION = (0, 90, 1740, 900)
# ── 难度列表「勾」判据（2026-11-12 用户点破）────────────────────────────────
# 每行右上角一颗绿勾 = 这一档已经通关。选档就看**谁没勾**。
# 四行的勾中心 y（画布 1982x1132，实测夹具 `boss_difficulty_list.png`：
# 初级 306 / 中级 523，行距 217 ⇒ 上级 740 / 地狱级 957）。
_TIER_ROWS: tuple[tuple[str, int], ...] = (
    ("初级", 306),
    ("中级", 523),
    ("上级", 740),
    ("地狱级", 957),
)
_TIER_ROW_TOLERANCE = 70        # 勾中心与行心允许的纵向偏差
_TIER_CHECK_THRESHOLD = 0.90    # 同一张图上两个勾实测 1.0000 / 0.9873
_TIER_LIST_REGION = (0, 150, 1300, 1132)   # 难度列表占左半边
_TIER_CLICK_X = 220             # 点行落在名称区，不点勾本身
# ── 「可进入的支线故事」列表：挑普通支线（2026-11-12 用户口径）────────────
# 活动条目左下角有亮绿色「剩余 N 天」，普通条目只有右下角「入场」。
# 两块都是同一种亮绿，用**横坐标**分开：右下（入场）x≥1700、左下（剩余标记）x≤1650。
_GREEN_LO = (45, 120, 120)      # HSV：亮绿（文字描边）
_GREEN_HI = (75, 255, 255)
_ENTRY_BTN_MIN_X = 1700         # 「入场」两个字所在的位置
_EVENT_MARK_MAX_X = 1650        # 「剩余 N 天」所在的位置
_SUB_STORY_BLOCK_MIN_AREA = 20  # 绿色连通块最小面积（滤掉噪点）
# ⚠️ **必须给面积上限**：地图/场景页有大片绿色草地，不设上限会被当成「入场」按钮。
# 实测「入」22x23≈250、「场」22x21≈180，一套两个字都在 100~400 之间；600 够宽也够安全。
_SUB_STORY_BLOCK_MAX_AREA = 600
# 视角平移扫寻序列（找不到目标节点时的拖动增量，手指拖动方向 = 内容跟随方向：
# 往下拖 (+y) 露出上面的地图）。整轮 y 方向净位移为 0，扫完回到出发点附近；
# 上限 _PAN_LIMIT 次，找不到大不了原地等状态超时兜底（fail-closed，绝不瞎点）。
#
# ⚠️ **每个增量都必须让终点留在 `_PAN_SAFE` 里面**（2026-11-05 PC 真机就死在这）：
# 原来写的是 `(0, -680)` / `(0, 680)`，配起点 y=560 算出来是 **-120 / 1240** ——
# 后者越过画布底边 1132，前者是负坐标。拖动终点落到画面外，这一拖在游戏侧
# 要么被吞掉要么只走半程，六次扫寻全空 ⇒ 地图上永远找不到 BOSS 节点 ⇒
# 干等状态超时。日志特征：`pan_map_1..6` 六个动作都发了，之后一条业务动作都没有。
# ⇒ 数值改成对称的 ±480（终点 80 / 1040，两侧各留 20px 余量），并在
# `_pan_endpoint` 里再夹一次 —— 常量将来被人改宽时，夹取仍然兜得住。
_PAN_SWEEPS: tuple[tuple[int, int], ...] = (
    (0, 340),    # 往下拖 → 露出上方（goblin 在默认视角被顶部 HUD 挡住，最先试这个）
    (0, -480),   # 拉回并越过
    (420, 0),    # 往右拖 → 露出左侧（morola 偏左）
    (-840, 0),   # 拉回并越过
    (0, 480),
    (0, -340),
)
_PAN_LIMIT = 6
_PAN_START = (990, 560)     # 滑动起点（屏幕中部地图区）
_PAN_DURATION_MS = 600
# 点地图节点时**连点两下**的间隔（2026-11-12 用户要求）。
# 游戏里双击节点 = 角色瞬间移动过去，人类也是这么点的；单点要眼睁睁看它走一路。
_NODE_DOUBLE_TAP_GAP_SECONDS = 0.12
# 滑动起终点允许出现的范围：(x0, y0, x1, y1)。画布 1982x1132（见 `_CURSOR_REGION`
# 与夹具裁剪）；四边各留 60px，避免贴边触发系统手势/被窗口层裁掉。
_PAN_SAFE = (60, 60, 1922, 1072)


def _pan_endpoint(delta: tuple[int, int]) -> tuple[int, int]:
    """把扫寻增量换算成**安全区内**的拖动终点。

    起点固定 `_PAN_START`，终点 = 起点 + 增量，再夹进 `_PAN_SAFE`。
    夹取是第二道防线：它保证「配置被改宽」时不会再把坐标算到画面外，
    但**不**替配置擦屁股 —— 夹完位移变小、扫寻范围变窄这种事要靠
    `test_every_pan_endpoint_stays_inside_the_canvas` 在测试里先拦住。
    """

    return (
        min(max(_PAN_START[0] + delta[0], _PAN_SAFE[0]), _PAN_SAFE[2]),
        min(max(_PAN_START[1] + delta[1], _PAN_SAFE[1]), _PAN_SAFE[3]),
    )
# 大地图里可能有好几张小地图（用户 2026-11-27 口径：「一个大地图可能有两个小地图」）。
# ①段在某一层小地图上打完（场景页连续无蓝箭头）⇒ 点「离开」回地图 ⇒ 地图上若还有
# 跨图传送门，就点它进下一张小地图，从那里**接着打普通关卡**，而不是直接去打据点。
# 传送门是**常显**的（这一层没打完时也在地图上），所以这个判断只在「刚点完离开」的
# 待判窗口里做，见 `_pending_submap`。
# 跨图上限：用户口径是两张，先按 1 次封顶 —— 宁可少跨一层，也绝不在两张图之间来回跳。
_SUBMAP_JUMP_LIMIT = 1
# 点完传送门后等新地图出现的看门狗：连续这么多帧画面还没换成另一张地图，
# 就再点一次那颗门（点击偶尔会被吃掉）。按帧计，与轮询间隔同口径。
_SUBMAP_WAIT_FRAMES = 12
# 刚到新地图时，给「关卡节点」几帧时间画出来 / 被选中。这几帧里认不到光标就等，
# **不许**退到「准备战斗」—— 那时只是进了地图、还没进关卡，按它没有反应。
_SUBMAP_ARRIVE_GRACE = 3


def _map_grid(screen: np.ndarray) -> np.ndarray:
    """地图画面的 16x16 灰度缩略图（每格量化到 5 档），只用来比「是不是另一张地图」。

    ⚠️ 它**不是判据**，不参与「该点哪里」；只用于「点了传送门之后，地图换了没有」
    （见 `_submap_decision`）。实测分辨力（`_map_changed` 的 15% 门槛就是这么定的）：

    * 同一张地图的不同帧（角色走动 / 关卡光标 / 传送门出现）…… 差≥2 的格子 **0%**
    * 两张不同的小地图（萨波瓦拉 vs 灭绝之地实拍）…… 差≥2 的格子 **37.5%**
    * 两张旧夹具地图（`map` vs `map_default_view`）…… **58.2%**
    """

    x, y, w, h = _MAP_NODE_REGION
    patch = screen[y : y + h, x : x + w]
    small = cv2.resize(patch, (16, 16), interpolation=cv2.INTER_AREA)
    gray = cv2.cvtColor(small, cv2.COLOR_RGB2GRAY)
    return np.clip(gray // 32, 0, 7).astype(np.uint8)


def _map_changed(before: np.ndarray, after: np.ndarray) -> bool:
    """两张地图缩略图是不是**换了一张地图**（同图不同帧不算）。"""

    diff = np.abs(before.astype(np.int16) - after.astype(np.int16))
    return float((diff >= 2).mean()) > 0.15


# 「走路结束」判定：地图中部内容区连续 2 帧几乎不变（角色/旗帜的待机动画按容忍度豁免）。
_SETTLE_REGION = (400, 200, 1100, 600)
_SETTLE_CHANGED_MAX = (_SETTLE_REGION[2] * _SETTLE_REGION[3]) // 10
_SETTLE_STREAK_NEED = 2


@dataclass(frozen=True)
class SideStoryTemplates:
    """支线故事模板：主线那一整套 + 本路线自己的五张。

    ⚠️ 主线模板**按对象复用**而不是重新加载一遍：``StoryTemplates`` 里带着
    ``quick_battle`` 检测器与证据画像，重建一份等于把那套东西再预热一次，
    还可能悄悄分叉。
    """

    story: StoryTemplates
    quick_entry: np.ndarray
    adventure: np.ndarray
    # 倒计时结束态图标（循环箭头，2026-11-26）：Episode 页左下角从「闹钟+剩余
    # N天N小时」换成「循环箭头+开启其他支线故事」时命中 ⇒ 本期已到期。
    # ⚠️ 只裁图标、不裁文字：两态都含「开启其他支线故事」字样，裁文字必误判。
    countdown_ended: np.ndarray
    map_panel: np.ndarray
    replay: np.ndarray
    # ⚠️ 裁的是 **「CLEAR」字标带**（装饰线 + 两端小菱形 + 五个字母，345x80 @(795,440)），
    # **不是**横幅那团发光。原先把整个「发光区」当模板，等于把两样会变的东西装进判据：
    # ① 场景底图；② 发光脉冲动画的相位。字标才是这张横幅唯一**静态**的语义标识。
    battle_clear: np.ndarray
    complete_popup: np.ndarray
    # BOSS 打完那一屏的「下一个难度」。**必须排在 `replay` 之前判**：
    # 那一页同时有「重新进行」且没有蓝箭头，先判 replay 会走成「本期打完」（见模块头）。
    next_difficulty: np.ndarray
    # 「可入场次数已全部耗尽。」气泡（队伍准备页，次数用尽时）。
    # ②③ 据点次数用完、④ BOSS 地狱级打满，都会出现这一句 —— 只有 ④ 才收工。
    entry_exhausted: np.ndarray
    # ②③ 据点：队伍页「可完成1次。」白气泡（区分据点队伍页与①/④队伍页）。
    # ⚠️ ④ 地狱级队伍页也有这颗气泡，置位时必须带段位门禁，见 _side_decision。
    outpost_team: np.ndarray
    # ②③ 据点：场景页左下「离开」按钮（打完后离开回地图，不进箭头逻辑/不误判收工）。
    outpost_leave: np.ndarray
    # ── 连打链路 ──
    # BOSS 节点的**骷髅徽章**。⚠️ 只裁徽章：城堡主体会被角色遮挡（实测掉到
    # 0.60），红标签横幅所有节点同形（混出 0.60 假阳性）；徽章 BOSS 独有、遮挡态仍 0.973。
    # **只裁骷髅本体（40x40）**，一年三期通用：
    # 以前几版把「底座 / 外圈白框 / 旁边的图标」一起裁进来，跨期就掉到 0.69~0.73
    # （门槛 0.80）—— 看起来像「每期换皮」，其实变的是**背景与裁框**，骷髅本身
    # 三期一模一样。按最大白块紧裁后实测（同一张模板）：
    #   11-01 期 1.0000 / 11-12 期 0.9557 / 11-27 期 0.9540 / 选中态 0.9385；
    #   地图类负例最高 0.5451（远征结算页）。0.80 两头都宽。
    # ⚠️ 以后认不出骷髅，先量「白块紧裁」这件事，**别再往候选表里加图、也不要降阈值**。
    boss_node: np.ndarray
    # 哥布林据点：**双候选**（2026-11-12 补第二张）。
    # 旧图 = 营地图标（90x90）；新图 = 用户截的**「S.哥布林据点」名条**（162x46）。
    # 为什么用名条而不是图标：角色通常正站在目标节点上，图标被腿挡掉一半（实测旧图
    # 在本期地图上 MISS）；名条挂在节点下方，不会被挡，且文字恒定、不随次数变化。
    goblin_node: tuple[np.ndarray, ...]
    # 摩罗戈拉据点节点图标，**三候选**：清晰态（probe 帧）+ 雾态（14_map 帧）
    # + 用户截的**「S.魔罗戈拉生长地」名条**（196x42，本帧 0.9861）。
    # 单候选跨帧只有 0.574、被负例 0.638 反超；多候选后 13 张地图帧全 0.965~1.000。
    morola_node: tuple[np.ndarray, ...]
    # 地图上的「入场限制 0/1」白气泡（2026-11-12 新增，接力判进度用）。
    # 命中它 = 那一处据点**次数已用完**。两个据点各有一个，数出两个就说明
    # ①②③ 全打完、只剩④BOSS —— 这是接力时唯一能自动读到的"进度真相"。
    # ⚠️ 只裁气泡本体（164x40）：外面的草地色随位置变，装进模板会掉到 0.8 出头。
    entry_zero: np.ndarray
    # 支线故事页右侧那颗「支线故事」标签（165x38，2026-11-12 实测本页 1.0000、
    # 列表页只有 0.6637 ⇒ 能干净区分两页）。
    # 为什么要它：**「快速入场」在有活动时会被活动顶掉**（用户 2026-11-12 拍板），
    # 改成「点标签 → 进可进入列表 → 点普通支线的入场」，绕开快速入场。
    sub_story_tab: np.ndarray
    # 同一页右侧「月光剧场」入口卡**左上角的绿色 F 角标**（2026-11-15 用户要求）。
    # 它长在**外面**这张卡上，不用进剧场就能看见 ⇒ 只读巡检顺手读一下，记进便签。
    # 图**复用月光剧场那一条的**（``../moonlight_theater/entry_free.png``，不复制副本），
    # 区域与阈值也沿用它的（``evidence/moonlight_theater.py``）—— 同一个控件只有一份判据。
    moonlight_free: np.ndarray
    # 「可进入的支线故事」列表页标题（230x42）。列表页 1.0000、支线故事页 0.5238、
    # Episode 详情页 0.5126 ⇒ 0.85 干净隔开。
    # ⚠️ **必须先认标题再挑条目**：只靠"有绿字"会在队伍准备页误命中（2026-11-12 实跑），
    # 那页的「战斗开始」也是绿的。
    sub_story_list_title: np.ndarray
    # 地图右下「准备战斗」绿按钮。**常显**（角色永远站在某节点上），只在
    # 「已点目标节点 + 画面稳定」后由 `_map_navigation_action` 使用。
    prepare_battle_map: np.ndarray
    # 跨小地图的传送门（绿圆盘 + 深绿箭头）。**常显**：这一层没打完时它也在地图上，
    # 所以只用来回答「离开之后还有没有下一张小地图」，见 `_pending_submap`。
    submap_portal: np.ndarray
    # 准备页左上「返回」（复用主线 navigation/story_back.png，不复制文件）。
    story_back: np.ndarray
    # BOSS 首进场三件套：helper 页左下「变更」/ 难度列表「中级行」/ 右下「选择队伍」。
    helper_change: np.ndarray
    diff_mid: np.ndarray
    boss_select_team: np.ndarray
    # 右下那颗按钮的**空位态**文案「选择辅助英雄」：辅助英雄还没选时它顶掉「选择队伍」。
    boss_select_helper: np.ndarray
    # 难度列表每行右上角的**绿色勾**（46x36，2026-11-12 用户点破的判据）。
    # 勾 = 这一档已经通关过。用户原话：「初级和中级都打勾了对不对？那我现在再点进去打，
    # 你选择不打勾的，肯定是打上级」—— 这比"记点过几次下一个难度"可靠得多：
    # 中途从上级接力时，计数器是 0（以为还在中级），而勾是游戏自己画的真相。
    tier_check: np.ndarray
    # ── 期次主页（2026-11-06，PC 专属可选）──
    # 空元组 = 模拟器（共享目录里没有这两张图）⇒ `_locate` 直接返回 None，
    # 运行期动作与接力落点都自动不启用，模拟器行为一个字节不变。
    # 两张都是**固定功能标签**：白色「奖励」纸带（420x105）、黑色「PV」胶片条
    # （220x130）。不裁「秘密校兔篇」徽章 / 期间日期 / 玩家上电视的跑马灯 ——
    # 那些每期、每时每刻都变，装进模板等于把会变的内容写进判据。
    event_home_reward: tuple[np.ndarray, ...]
    event_home_pv: tuple[np.ndarray, ...]


def build_side_story_templates(template_dir: Path) -> SideStoryTemplates:
    """构建支线故事模板。

    ``template_dir`` 是 ``templates/side_story``；主线模板在它的兄弟目录
    ``templates/story``（与 ``build_repeat_templates`` 同一形状）。
    """

    root = template_dir.parent

    def load_optional(name: str) -> tuple[np.ndarray, ...]:
        """PC 专属可选图：文件不在就返回空元组，不抛 FileNotFoundError。

        与 `labyrinth_stone.build_labyrinth_stone_templates` 同一套写法 ——
        模拟器传的是普通 `Path`（或 `TemplateDir(..., "emulator")`），
        `pc/` 里的图解析不到，这一族判据必须整个缺席而不是崩在加载期。
        """
        path = template_dir / f"{name}.png"
        return (load_template(str(path)),) if Path(path).is_file() else ()

    return SideStoryTemplates(
        story=build_story_templates(root / "story"),
        quick_entry=load_template(str(template_dir / "quick_entry.png")),
        adventure=load_template(str(template_dir / "adventure.png")),
        countdown_ended=load_template(str(template_dir / "countdown_ended.png")),
        map_panel=load_template(str(template_dir / "map_panel.png")),
        replay=load_template(str(template_dir / "replay.png")),
        battle_clear=load_template(str(template_dir / "battle_clear.png")),
        complete_popup=load_template(str(template_dir / "complete_popup.png")),
        next_difficulty=load_template(str(template_dir / "next_difficulty.png")),
        entry_exhausted=load_template(str(template_dir / "entry_exhausted.png")),
        outpost_team=load_template(str(template_dir / "outpost_team.png")),
        outpost_leave=load_template(str(template_dir / "outpost_leave.png")),
        boss_node=load_template(str(template_dir / "boss_node.png")),
        goblin_node=(
            load_template(str(template_dir / "goblin_node.png")),
            load_template(str(template_dir / "goblin_node_alt.png")),
        ),
        morola_node=(
            load_template(str(template_dir / "morola_node.png")),
            load_template(str(template_dir / "morola_node_foggy.png")),
            load_template(str(template_dir / "morola_node_alt.png")),
        ),
        entry_zero=load_template(str(template_dir / "entry_zero.png")),
        prepare_battle_map=load_template(str(template_dir / "prepare_battle_map.png")),
        submap_portal=load_template(str(template_dir / "submap_portal.png")),
        # 返回键**复用主线 navigation 的模板文件**（实测 0.999），不复制第二份。
        story_back=load_template(str(root / "navigation" / "story_back.png")),
        # 月光剧场入口卡的绿 F 角标：**复用** moonlight_theater 那一张，不复制副本。
        moonlight_free=load_template(
            str(root / "moonlight_theater" / "entry_free.png")
        ),
        helper_change=load_template(str(template_dir / "helper_change.png")),
        diff_mid=load_template(str(template_dir / "diff_mid.png")),
        boss_select_team=load_template(str(template_dir / "boss_select_team.png")),
        boss_select_helper=load_template(
            str(template_dir / "boss_select_helper.png")
        ),
        tier_check=load_template(str(template_dir / "tier_check.png")),
        sub_story_tab=load_template(str(template_dir / "sub_story_tab.png")),
        sub_story_list_title=load_template(
            str(template_dir / "sub_story_list_title.png")
        ),
        event_home_reward=load_optional("event_home_reward"),
        event_home_pv=load_optional("event_home_pv"),
    )


def _cyan_components(
    screen: np.ndarray,
    region: tuple[int, int, int, int],
    lo: tuple[int, int, int],
    hi: tuple[int, int, int],
    area_min: int,
    *,
    shape_filter: Callable[[np.ndarray], bool] | None = None,
) -> list[tuple[int, tuple[int, int], tuple[int, int, int, int]]]:
    """在区域里找青色连通域，返回 (面积, 中心, 外接框)，按面积降序。

    ``screen`` 是 **RGB**（与 ``core.window`` 的取图约定一致），本函数自己转 HSV。
    区域是**参考尺寸**下的坐标，按画面实际大小缩放（与 ``_locate`` 同一套换算）。
    """

    scale_x = screen.shape[1] / 1982
    scale_y = screen.shape[0] / 1132
    ref_x, ref_y, ref_width, ref_height = region
    x = round(ref_x * scale_x)
    y = round(ref_y * scale_y)
    width = round(ref_width * scale_x)
    height = round(ref_height * scale_y)
    hsv = cv2.cvtColor(screen[y : y + height, x : x + width], cv2.COLOR_RGB2HSV)
    mask = cv2.inRange(hsv, np.array(lo), np.array(hi))
    mask = cv2.morphologyEx(mask, cv2.MORPH_OPEN, np.ones((3, 3), np.uint8))
    count, labels, stats, centroids = cv2.connectedComponentsWithStats(mask, 8)
    found = []
    for index in range(1, count):
        area = int(stats[index, 4])
        if area < area_min:
            continue
        box = tuple(int(value) for value in stats[index, :4])
        if shape_filter is not None:
            bx, by, bw, bh = box
            component = labels[by:by + bh, bx:bx + bw] == index
            if not shape_filter(component):
                continue
        center = (int(centroids[index][0]) + x, int(centroids[index][1]) + y)
        found.append((area, center, (box[0] + x, box[1] + y, box[2], box[3])))
    found.sort(key=lambda item: item[0], reverse=True)
    return found


def _is_right_chevron(component: np.ndarray) -> bool:
    """A right chevron bends inward on its left edge at mid-height."""
    height, width = component.shape
    # Check the leading edge of the two arms and the inward bend between them.
    rows = component[np.rint((height - 1) * np.array([0.20, 0.50, 0.80])).astype(int)]
    if not rows.any(axis=1).all():
        return False
    top, middle, bottom = np.argmax(rows, axis=1)
    return bool(middle - max(top, bottom) >= width * 0.18)


class SideStoryStateMachine(StoryStateMachine):
    """支线故事：在主线状态机前面补上三种它不认识的页面。

    继承而不是重写，是因为除了下面这三个页面，其余每一步（队伍选择 / 准备战斗 /
    剧情 / 结算 / 通关提示 / 体力）都与主线**同页同长相**，重写一遍就是重新造轮子。
    """

    # 主线的区域/阈值表 + 本路线自己的六条。类属性这份只为「类级别看一眼」，
    # 真正生效的是 ``__init__`` 里合并出来的实例属性（理由见那里）。
    _REGIONS = {**StoryStateMachine._REGIONS, **_SIDE_REGIONS}
    _THRESHOLDS = {**StoryStateMachine._THRESHOLDS, **_SIDE_THRESHOLDS}
    # 比对口径表。它不是「合并」出来的 —— 主线的 `_locate` 自己查自己的表，
    # 这张只在**本路线自己那六条**上生效，所以直接引用同一份模块常量。
    _MATCH_MODES = _SIDE_MATCH_MODES

    def __init__(
        self,
        templates: SideStoryTemplates,
        initial_state: StoryState = StoryState.STAGE,
        *,
        countdown_only: bool = False,
    ) -> None:
        super().__init__(templates.story, initial_state=initial_state)
        self.side = templates
        # ⚠️ 主线状态机的 ``__init__`` 会把 ``_REGIONS`` / ``_THRESHOLDS`` **换成实例属性**
        # （它要按证据画像重建一份），于是类属性上合并进去的那六条在实例上根本看不见 ——
        # 不在这里再合并一次，``_locate("complete_popup")`` 会直接 KeyError。
        # 两边都写在 ``_SIDE_REGIONS`` / ``_SIDE_THRESHOLDS`` 这一份来源上，不会漂。
        self._REGIONS = {**self._REGIONS, **_SIDE_REGIONS}
        self._THRESHOLDS = {**self._THRESHOLDS, **_SIDE_THRESHOLDS}
        # 「连着多少帧没看到蓝箭头」的账本。只在场景页上累加（见 ``_scene_action``），
        # 离开场景页立刻清零 —— 否则跨关卡会把两次无关的缺失连成一次收工。
        self._arrow_misses = 0
        # ── BOSS 难度阶梯账本（④）──
        # ``_boss_advances``：**当前站在第几档**（0=初级 1=中级 2=上级 3=地狱级）。
        # 2026-11-12 语义订正：原来记的是「点过几次下一个难度」，一切从 0 起算；
        # 但中途从上级接力时实际已在第 3 档，计数器却是 0 ⇒ 会多点两次空按钮。
        # 现在初值由难度列表上的**绿勾**推出来（`_first_unchecked_tier`），
        # 之后每点一次「下一个难度」+1（在 `action_clicked` 里记，空转不算）。
        # 到 3（地狱级）即到顶，改走「重新进行」，终点由 ``entry_exhausted`` 判定。
        self._boss_advances = 0
        # ── 据点（③）状态账本 ──
        # ``_in_outpost``：当前是否处在「据点战斗中」（由据点队伍页的「可完成1次。」
        # 置位）。据点场景页与普通①「打完」场景页**长得一模一样**（都有离开/大厅/
        # 重新进行、都没箭头、都没「下一个难度」），纯页面识别分不出两者 ⇒ 必须靠
        # 这个状态位：置位后场景页才点「离开」回地图，否则走①的箭头收工逻辑。
        self._in_outpost = False
        # ── 连打链路账本（①→②→③→④ 一条龙，顺序见 ``_SEG_LABELS``）──
        # ``_segment``：当前跑到哪一段，决定地图上要点哪个节点、终点怎么判。
        # 只在「有明确证据的动作」上推进，不靠猜；接力落在地图页时另由 0/1 气泡自证。
        self._segment = _SEG_NORMAL
        # ``_leaving``：场景页已点「离开」、正在等回地图（①打完 / ②③据点 / ④打满通用）。
        self._leaving = False
        # ── 跨小地图（2026-11-27 用户新增的场景）──
        # ``_pending_submap``：刚点完「离开」、还没判「这一层小地图后面还有没有下一张」。
        # 只有这个窗口里才读跨图传送门 —— 它常显，平时读会把角色从半路拽到别的图。
        self._pending_submap = False
        # 点过传送门之后，等地图**换成另一张**：`_submap_from_fp` 是点之前那张图的指纹。
        self._submap_from_grid: np.ndarray | None = None
        self._submap_wait_reload = False
        self._submap_wait_frames = 0
        # 这颗门已经补点过一次（只补一次，防在同一处反复按）。
        self._submap_reclicked = False
        # 回地图后连续查了几帧还没看到门。给转场淡入留一帧，
        # 免得「门还没画出来」被当成「这张图没有门」。
        self._submap_check_frames = 0
        # 本次运行已经跨过几次小地图（上限 `_SUBMAP_JUMP_LIMIT`，防两张图之间来回跳）。
        self._submap_jumps = 0
        # 刚到新地图：还没点过关卡节点，这时「准备战斗」按了没反应（用户 2026-11-27 实跑）。
        self._submap_arrived = False
        self._submap_arrive_frames = 0
        # 据点场景页发现「段落账本不可信」时置位：回地图后按「入场限制 0/1」气泡重判。
        self._recheck_segment = False
        self._recheck_frames = 0
        # ``_boss_done``：④ BOSS **最后一段**已打满（entry_exhausted 命中），正走在
        # 「返回 → 地狱级场景页点「离开」→ 地图」的退场路上；回地图置 ``_final_leave`` 收工。
        self._boss_done = False
        # ``_outpost_done``：②③ 据点已打满（entry_exhausted 命中），正走在同一条退场
        # 路上；回地图**推进下一段**（摩罗戈拉 → 哥布林 → BOSS），不收工。与
        # ``_boss_done`` 分开是因为两者后果不同：据点打满只推进，BOSS 打满才收工。
        self._outpost_done = False
        # ``_final_leave``：④ BOSS 打满、已点「离开」，回地图即抛 SideStoryCleared。
        self._final_leave = False
        # ``_node_clicked``：已点目标节点图标，角色正在走过去；期间**绝不点
        # 「准备战斗」**（它常显、指向的还是旧节点）。
        self._node_clicked = False
        # ``_pan_attempts``：视角平移扫寻已用次数（有界，见 _PAN_SWEEPS）。
        self._pan_attempts = 0
        # ``_boss_entered``：② 首进场的难度选择（变更→中级行→选择队伍）是否已完成；
        # 完成后 helper 页交还主线（粘性档位已被「下一个难度」推到正确档）。
        self._boss_entered = False
        # ``_boss_row_clicked``：难度列表里中级行已点过（同页停留，下一拍点「选择队伍」）。
        self._boss_row_clicked = False
        # ``_prev_screen`` / ``_settle_streak``：走路结束判定（连续稳定帧）用的上一帧。
        self._prev_screen: np.ndarray | None = None
        self._settle_streak = 0
        # 「进入新页面」的通用稳定账本（与地图走路那套**分开**，互不污染）。
        # 2026-11-12 21:52 实跑：进 BOSS「选择辅助英雄」页是慢转场（页面滑入），
        # 在动画中点了左下角「变更」，点到了还没就位的按钮，落到「助手选择」，
        # 整条链路 45 秒超时 —— 用户的原话是「感觉它没长眼睛」。
        self._ui_prev_screen: np.ndarray | None = None
        self._ui_settle_streak = 0
        # ── 【只读巡检】支线刷新倒计时（2026-11-12 用户要求）──
        # ``_countdown_only``：**只走到 Episode 详情页读数，一步战斗都不打**。
        # 由 ``build_side_story_machine(..., countdown_only=True)`` 打开，日常任务是
        # 在「所有路线跑完」之后额外跑这一趟（见 ``daily_tasks.run_daily_tasks`` 的
        # ``inspect``）。打开后 ``_side_decision`` 整段换成分支，主线的点击一个都发不出去。
        self._countdown_only = countdown_only
        # 读到的数（`{"days": 13, "hours": 12, "raw": ...}`）。**由调用方落盘** ——
        # 判据函数不写业务文件，这里只负责把它交出去。
        self.countdown_read: dict[str, Any] | None = None
        # 同一帧只跑一次 OCR：主循环对一帧会连问两遍（``preview`` 一遍、``next_action``
        # 一遍），OCR 单次约 1.1 秒，不缓存就白烧一倍时间。
        # 用 ndarray 的**对象身份**做键（同一帧传的是同一个对象），不比较像素 ——
        # 比较像素反而会把「画面没变但确实是新一帧」误当成同一帧。
        self._countdown_frame: np.ndarray | None = None
        self._countdown_payload: dict[str, Any] | None = None
        # 月光剧场入口卡左上角有没有绿色 F（2026-11-15 用户要求）：
        # ``True`` / ``False`` = 在"外面"那一页看到过；``None`` = 这一趟没走到那页。
        # ⚠️ **只写第一次**：别的页面上没有这张卡，每帧重读会把 True 洗成 False。
        self.moonlight_free: bool | None = None

    # ── 判据 ────────────────────────────────────────────────────────────────

    def _locate(self, screen: np.ndarray, name: str, threshold: float | None = None):
        """支线模板走自己的表（支持多条候选 + 位置过滤），其余原样交给主线。"""

        alias = _MAINLINE_TEMPLATE_ALIASES.get(name)
        if alias is not None:
            # 判据整个复用主线那一份（模板 / 区域 / 阈值 / 命中点）。这里**不能**多传
            # threshold —— 主线的 `_locate` 没有这个形参。理由见上面的常量注释。
            return super()._locate(screen, alias)
        if name in _SIDE_TEMPLATE_NAMES:
            templates = getattr(self.side, name)
            if isinstance(templates, np.ndarray):
                templates = (templates,)
            need = threshold or self._THRESHOLDS[name]
            min_x = _LOCATE_MIN_X.get(name, 0)
            # 比对口径逐锚点声明（`battle_clear` 是背景无关的白掩膜，其余是原样 RGB）。
            # 这里**只转发**，不在路线里复刻预处理 —— 复刻就是把同一个判据抄成两份，
            # 而「判据被人抄了第二份、改的那份生产走不到」正是这个项目的典型死法。
            mode = self._MATCH_MODES.get(name, MATCH_MODE_RAW)
            best = None
            for template in templates:
                # ⚠️ 非文字锚点保持 ``find_template``：``locate_with_fallback``
                # 还会激活 ``core/matcher`` 里按**锚点名**登记的平滑/缩放兜底，
                # 而 `battle_clear` / `battle_turn_bar` / `result_title` 这些同名
                # 锚点在别处登记过，启停会悄悄改变支线的原生判据。
                if name in _SIDE_TEXT_ANCHORS:
                    match = locate_with_fallback(
                        name,
                        screen,
                        template,
                        need,
                        region=self._REGIONS[name],
                        reference_size=self._REFERENCE_SIZE,
                        mode=mode,
                        text=True,
                    )
                else:
                    match = find_template(
                        screen,
                        template,
                        need,
                        region=self._REGIONS[name],
                        reference_size=self._REFERENCE_SIZE,
                        mode=mode,
                    )
                if match is None or match.center[0] < min_x:
                    continue
                if best is None or match.score > best.score:
                    best = match
            if best is None and name == "quick_entry" and templates:
                return confirm_text_template(
                    screen, templates[0], self._REGIONS[name], "快速入场",
                    self._REFERENCE_SIZE, threshold=need,
                )
            return best
        # ⚠️ 主线的 ``_locate`` 签名是 ``(screen, name)``，**没有** threshold 形参
        # （它自己按 ``_THRESHOLDS`` 查表）。多传一个会 TypeError，而那些帧正好是
        # 队伍/剧情/结算这些「委托给主线」的页面 —— 整条路线会在第一关之后就散架。
        return super()._locate(screen, name)

    def _cursor_point(self, screen: np.ndarray) -> Optional[tuple[int, int]]:
        """关卡地图上「当前角色的光标」——返回**要点的位置**（不是光标本身）。

        只在**竖长**的青色候选里挑（见 ``_CURSOR_ASPECT``），命中后往下推
        ``_CURSOR_CLICK_DY`` 像素：那里是这颗节点上的紫色双剑图标，
        也就是用户说的「点光标下方」。
        """

        for _area, center, box in _cyan_components(
            screen, _CURSOR_REGION, _CURSOR_LO, _CURSOR_HI, _CURSOR_AREA_MIN
        ):
            width, height = box[2], box[3]
            if height <= 0:
                continue
            ratio = width / height
            if not (_CURSOR_ASPECT[0] <= ratio <= _CURSOR_ASPECT[1]):
                continue
            if not (_CURSOR_HEIGHT[0] <= height <= _CURSOR_HEIGHT[1]):
                continue
            return (center[0], center[1] + _CURSOR_CLICK_DY)
        return None

    def _arrow_pixels(self, screen: np.ndarray) -> int:
        """场景页右下角那三支蓝色箭头占多少像素（0 = 这一帧没看见箭头）。"""

        components = _cyan_components(
            screen, _ARROW_REGION, _ARROW_LO, _ARROW_HI, 1
        )
        return sum(area for area, _center, _box in components)

    def _scene_has_next_arrow(self, screen: np.ndarray) -> bool:
        if self._arrow_pixels(screen) >= _ARROW_PIXELS_MIN:
            return True

        # On a dim flash the bright mask can lose all three arrowheads. Require two
        # similarly sized, horizontally aligned shapes before accepting the weaker mask.
        sx = screen.shape[1] / self._REFERENCE_SIZE[0]
        sy = screen.shape[0] / self._REFERENCE_SIZE[1]
        heads = sorted(
            center
            for area, center, (_, _, width, height) in _cyan_components(
                screen, _ARROW_REGION, _DIM_ARROW_LO, _DIM_ARROW_HI, max(1, round(780 * sx * sy)),
                shape_filter=_is_right_chevron,
            )
            if 38 <= width / sx <= 115 and 85 <= height / sy <= 175
            and 0.25 <= area / (width * height) <= 0.82
        )
        return any(
            42 <= (right[0] - left[0]) / sx <= 90 and abs(right[1] - left[1]) / sy <= 18
            for left, right in combinations(heads, 2)
        )

    def wait_note(self) -> str:
        """这一帧在等什么（给日志用的一句人话）。没在等就返回空串。

        只覆盖「场景页等箭头」这一种：它是本路线唯一一段**连续多帧没有动作、
        也没有任何日志**的等待。实测每帧约 2 秒，``_ARROW_MISS_LIMIT`` 帧就是
        这段空转的全部时长；在旁边看到的现象是「卡在这一页，什么都不做」，
        2026-11-27 用户正是据此判断「它认不出这个页面」。
        """

        if not self._arrow_misses:
            return ""
        if self._arrow_misses >= _ARROW_MISS_LIMIT:
            # 已经够帧数、却还在等：只可能是「离开」按钮这一帧没认出来。
            # 这时**绝不许**换成别的位置瞎点，只能等按钮自己出现（fail-closed）。
            return (
                f"已连续 {self._arrow_misses} 帧没看到「下一关」箭头，"
                f"这一段已经可以认定打完了，但左下角「离开」这一帧没认出来；"
                f"在等它出现，认不出就不点"
            )
        return (
            f"这一页是打完一关后停留的场景页，右下角「下一关」箭头没出现"
            f"（连续 {self._arrow_misses}/{_ARROW_MISS_LIMIT} 帧）；"
            f"箭头会闪，凑满 {_ARROW_MISS_LIMIT} 帧才认定这一段打完，"
            f"下一步点左下角「离开」回地图"
        )

    # ── 战斗监督 ────────────────────────────────────────────────────────────

    def observe_battle(
        self, screen: np.ndarray, previous_screen: np.ndarray | None
    ) -> BattleObservation:
        """交给战斗监督的「这一屏我认得吗」—— 名单里**必须含战斗关 CLEAR**。

        ⚠️ 主线那份 `result_visible` 的名单是
        `("reward", "clear", "results_confirm")`，其中 `clear` 是**剧情关** CLEAR 的
        模板；战斗关 CLEAR 是另一页（见模块头部判据表）。

        2026-10-15 第二次实跑就死在这里：第一个战斗关打完，屏幕停在战斗关 CLEAR 页，
        监督那五项判据**全 False** ⇒ 判成「未知画面」⇒ 干等 45 秒报
        `battle_unrecognized` ⇒ 退出码 1。状态机明明认得这一页
        （`dismiss_battle_clear`），**却连上场的机会都没有** ——
        只要监督不认为「战斗结束了」，控制权就永远交不回状态机。

        ⇒ 判据复用本路线自己的 `battle_clear`（模板 / 区域 / 口径 / 位置过滤都在
        `_locate` 里），只把结论并进 `result_visible`。狗粮同属「战斗关刷图」，
        它的名单里就有自己的 `clear`（`repeat.py:217`），这里是补上同样的那一手。

        ⚠️ **2026-10-15 第三次实跑证明「接进名单」还不够** —— 名单接对了，但那把
        尺子是坏的：`battle_clear` 当时走原样 RGB 口径、阈值 0.92，而那一帧量出来
        只有 0.9115 ⇒ 补判跑了，结论却是 False，监督照旧干等 45 秒。修的是
        **模板与口径**（见 `_SIDE_MATCH_MODES` 与模块头部那一节），不是这一处名单。
        **教训**：把某页接进「认得吗」的名单时，必须同时验一遍「接进去之后那把尺子
        在这一帧上量得准不准」—— 只看 `_locate(...) is not None` 的写法查不出这种错。

        两条**故意**的收紧：

        1. `battle_visible` 为真时不补判 —— 监督正认为「在战斗中」，不该在这一帧
           被判成「战斗结束」；
        2. 只有两项都为假才跑这次匹配 ⇒ **真实战斗画面上一帧额外判据都不跑**。

        安全前置（`_probe_battle_clear_ruler2.py`，全库 456 张，字标带 + 白掩膜）：
        `battle_clear` 只在本路线 CLEAR 页、狗粮 CLEAR 页与**月塔结算页**
        （0.9398~1.0000，后两者支线永远走不到）上过阈；**真实战斗画面最高 0.2747**
        （`18_battle2`），技能演出帧更低 —— 误收手的余量 0.53。**剧情关 CLEAR 页
        0.2138**，也就是说不存在「把队友的 CLEAR 页当成自己的」这种交叉误判。
        """

        observation = super().observe_battle(screen, previous_screen)
        if observation.result_visible or observation.battle_visible:
            return observation
        if self._locate(screen, "battle_clear") is None:
            return observation
        return replace(observation, result_visible=True)

    # ── 决策 ────────────────────────────────────────────────────────────────

    def next_action(self, screen: np.ndarray) -> Optional[StoryAction]:
        """支线独有页面优先，其余原样委托给主线状态机。

        ``_side_decision`` 返回 ``(是否归我管, 动作)``。**必须**把「这一页我认识、
        但这一帧没有要做的动作」与「压根不是我的页面」分开：
        前者要返回 ``None``（主循环继续轮询、并按状态超时兜底），后者才委托主线。
        若把前者也塞进委托分支，`super().next_action` 会抛 ``UnrecognizedScreen`` ——
        而那是一位**已经被我认出来的**页面（场景页没箭头、地图刚进场没画完），
        走「认不出画面」那条路会让日志刷「结论待确认」、并且一旦唤醒开关打开
        就会去瞎点屏幕；真正的终点（箭头一直不出现）也会被拖到 60 秒状态超时才报，
        而不是按 ``SideStoryCleared`` 优雅收工。
        """

        handled, action = self._side_decision(screen)
        if handled:
            return action
        try:
            action = super().next_action(screen)
        except UnrecognizedScreen as error:
            raise UnrecognizedScreen(
                f"支线故事画面[{state_label(self.state)}]未识别"
            ) from error
        return self._widen_results_confirm_targets(action)

    def action_clicked(self, action: StoryAction) -> None:
        """**真正点出去之后**才记的账（累加型状态一律写这里，别写进 `next_action`）。

        主循环在执行完 `runtime.click` 之后才会调这个钩子
        （`StoryRunner._after_action_click` → `machine.action_clicked`）；
        而 `next_action` 在「上一动作还没验收通过」时会被每帧空跑一次、算出来的动作
        直接丢掉 —— 在那里做 `+= 1` 就是"没点也算做过"。
        2026-11-12 21:21 实跑：「一直打中级、从不点下一个难度」就是这么来的。
        """

        super().action_clicked(action)
        if action.name == "next_difficulty":
            self._boss_advances += 1

    # 结算确认点完，游戏可能直接回**本路线自己的场景页**：据点打完只剩「重新进行」、
    # 地狱级打满也只有「重新进行」，两页都没有蓝箭头。主线那五个落点一个都不命中 ⇒
    # 主循环判「这一下没点成功」，把状态机刚给出的「离开」动作整个丢掉 ⇒ 干等 45 秒
    # ⇒ 退出码 1。2026-11-12 两次实跑各撞一次：20:38 落在**据点场景页**（摩罗戈拉打完，
    # 画面只剩「离开/大厅/重新进行」）、20:07 落在**难度场景页**。这与主线注释里
    # 09-18 漏「通关提示」、11-01 漏「结算确认/通关结算」是同一类事故 ——
    # **不是判据问题，是落点名单漏了**。判据仍用主线那一份，这里只把本路线自有的
    # 场景页身份补进白名单（名字与 `_outpost_scene_action` / `_boss_done_scene_action`
    # 写进 `source_page` 的那两个字符串必须逐字一致）。
    # ⚠️ **「助手选择」刻意不进这张名单**（用户 2026-11-27 明确否决）。
    # 那一页不是结算确认的正常落点：正常打完一关确认之后只会回场景页。20:14 那次
    # 之所以停在「选择辅助英雄」，是因为**前面**出了错 —— 第一次点确认没生效，
    # 45 秒后的补点落在场景页的「重新进行」上，重新进关才到了选人页。
    # 把它加进名单等于给「补点按错了按钮」这条错路开后门：程序会当作正常推进，
    # 把同一关重打一遍。正确的修法在 `_side_decision` 的场景页分支（每帧上报
    # 「下一关入口」），让补点根本不会在那时发生。
    _RESULTS_CONFIRM_EXTRA_TARGETS = ("据点场景页", "地狱级场景页", "难度场景页")

    def _widen_results_confirm_targets(self, action: Any) -> Any:
        """把本路线实战里见过的额外落点补进「结算确认」的名单（其余动作原样返回）。

        名单见 ``_RESULTS_CONFIRM_EXTRA_TARGETS``：三个自有场景页 + 「助手选择」。
        纯函数、不改任何状态：`preview` 走的是同一个 `next_action`，扩展必须两边一致，
        否则预览与提交会对同一帧给出不同的转场契约。
        """

        if action is None or getattr(action, "name", "") != "results_confirm":
            return action
        extra = tuple(
            page
            for page in self._RESULTS_CONFIRM_EXTRA_TARGETS
            if page not in action.target_pages
        )
        if not extra:
            return action
        return replace(action, target_pages=action.target_pages + extra)

    def _side_decision(
        self, screen: np.ndarray
    ) -> tuple[bool, Optional[StoryAction]]:
        """本路线判据，按优先级排。返回 ``(是否归我管, 动作)``。

        顺序**不能改**（后一条都会压在前一条上）：
        「完成故事」弹窗是模态遮罩 → 场景页 → 战斗关 CLEAR → 剧情关 CLEAR →
        关卡地图 → Episode 详情页 → 期次主页（PC）→ 支线故事页。
        都不命中才返回 ``(False, None)``。

        ⚠️ **只读巡检（``_countdown_only``）整段换道**，排在所有判据之前：
        那条路只许点「支线故事标签 / 普通支线的入场」两下，主线与本路线原有的
        任何一键（准备战斗、下一个难度、重新进行…）都不许发出去 —— 用户要的是
        「进那个页面看一眼还剩多久」，不是「顺手打一把」。
        """

        if self._countdown_only:
            return self._countdown_decision(screen)

        # ②③ 据点模式探活（**副作用，不返回**）：据点队伍页有「可完成1次。」白气泡，
        # ① 队伍页没有 ⇒ 命中即确认「当前在据点里」，置位 ``_in_outpost``。
        # 据点场景页与普通①「打完」场景页**长得一模一样**（都有离开/大厅/重新进行、
        # 都没箭头、都没「下一个难度」），纯页面识别分不出两者，只能靠这个状态位：
        # 置位后场景页改点「离开」回地图，否则会走①的箭头收工逻辑（见下方 replay 分支）。
        # 置位后一直保持，直到「离开」回地图（见地图分支重置）。
        #
        # ⚠️ **④ BOSS 段一律不置位**（2026-11-12 22:11 实跑实锤）：地狱级队伍页也有
        # 次数气泡（那一档要打 5 次），`outpost_team` 照样命中。置位后打完一把落回场景页，
        # 会被当成「据点打完」直接点「离开」回地图 —— 本该「重新进行」打满 5 次。
        # 日志特征：`完成=results_confirm 目标页面=据点场景页` + `outpost_leave`
        # 判断依据写着「③ 哥布林据点打完」。
        if self._segment != _SEG_BOSS and self._locate(screen, "outpost_team") is not None:
            self._in_outpost = True

        # ⓪ 「完成故事」弹窗，**必须最先判**。它每关通关都会弹一次（实测第 1~4 关全弹），
        #    是一层模态遮罩，压在被遮住的结算页上。留着它不点，下面每条判据都会被
        #    遮罩压低 —— 实测结算页的 results_confirm 在遮罩下从 0.9786 掉到 0.4857，
        #    整条路线会卡在这里干等到状态超时。
        popup = self._locate(screen, "complete_popup")
        if popup is not None:
            return True, self._action(
                "close_complete_popup",
                self._scaled_point(screen, _POPUP_CLOSE_POINT),
                source_page="完成故事",
                target_pages=("结算确认", "通关提示"),
                reason="完成故事弹窗已识别",
                target_states=(StoryState.WAIT_RESULTS, StoryState.WAIT_COMPLETE),
            )

        # ⓪a 「可入场次数已全部耗尽。」——**段落感知的终点**（2026-11-01 语义更改，
        # 2026-11-12 顺序订正）。这一句出现 = 「当前这一段打不了了」，含义由 `_segment` 决定：
        #   * `_SEG_BOSS`（**最后一段**）：打满 ⇒ 点「返回」退场 → 场景页「离开」→ 回地图
        #     即收工（`_boss_done` / `_final_leave` 两条回程都接得住）。
        #   * `_SEG_OUTPOST_*`：据点打满 ⇒ 不退化成收工，点「返回」退场后由地图
        #     分支推进到下一段（摩罗戈拉 → 哥布林 → BOSS）。旧行为在这里直接
        #     抛 `SideStoryCleared`，前一个据点已用尽时会**静默跳过后面整段**。
        #   * `_SEG_NORMAL`：理论上不可能出现（普通关卡不显示次数），维持收工。
        exhausted = self._locate(screen, "entry_exhausted")
        if exhausted is not None:
            if self._segment != _SEG_NORMAL:
                back = self._locate(screen, "story_back")
                if back is None:
                    # 「返回」这一帧还没认出来，先等（下一帧会再进这个分支）。
                    return True, None
                if self._segment == _SEG_BOSS:
                    self._boss_done = True
                    name = "boss_done_back"
                    reason = "④ BOSS 次数用尽（最后一段）：点「返回」退场，回地图即收工"
                else:
                    # 据点用尽 ⇒ 同样是「这一段打完了」，但**不能收工**（后面还有段）：
                    # 点「返回」退场，回地图后由地图分支推进到下一段。
                    self._outpost_done = True
                    name = "outpost_done_back"
                    reason = (
                        "据点次数用尽：点「返回」退场，回地图后接下一段"
                        "（摩罗戈拉 → 哥布林 → BOSS；旧行为会跳过后面整段）"
                    )
                return True, self._action(
                    name,
                    back.center,
                    source_page="队伍准备",
                    target_pages=(
                        "据点场景页",
                        "地狱级场景页",
                        "助手选择",
                        "队伍准备",
                        "关卡地图",
                    ),
                    reason=reason,
                    target_states=(StoryState.STAGE, StoryState.TEAM),
                )
            raise SideStoryCleared(
                "次数已用尽（可入场次数已全部耗尽），支线故事本路线完成"
            )

        # ⓪b BOSS 打完那一屏：右下角有「下一个难度」。**必须排在 `replay` 之前** ——
        # 那一页同时有「重新进行」、且蓝箭头为 0，先判 replay 会在
        # `_ARROW_MISS_LIMIT` 帧后判「本期打完」（2026-11-01 实测：replay 0.9699 /
        # 箭头像素 0）。
        #
        # ⚠️ 「下一个难度」不是无脑点：它只负责把档位从中级推到地狱级（最多 2 次推进）。
        # 推满之后再遇到这一屏，必须交给下方 `replay` 分支走「重新进行」把地狱级打满，
        # 否则会一直点「下一个难度」空转（地狱级已是最高档，点了游戏侧大概率无反应，
        # 这一屏又没箭头，最终会被箭头缺失逻辑误判成「本期打完」提前收工）。
        #
        # ⚠️ **必须带段位门禁 `_segment == _SEG_BOSS`**（2026-11-12 实跑实锤）：
        # 这一页在①段**最后一关打完后也会出现**（同一页还有蓝箭头 + 重新进行；
        # 箭头是闪烁的，超时诊断帧常拍到暗帧 —— 实测暗帧 791 像素 / 亮帧 5142）。
        # 旧代码只判「按钮在不在 + 推过几次」，没有段位条件 ⇒ ①段一遇到它就抢在
        # 箭头前面点了「下一个难度」，返回身份「难度场景页」；而 `results_confirm`
        # 的落点白名单里没有「难度场景页」⇒ 转场验收不过 ⇒ 干等 45 秒，整条路线以
        # 退出码 1 收场（2026-11-12 20:07 那次 8 分 31 秒失败就是这条）。
        # ①段的正确出口只有两个：箭头（有箭头 = 还有下一关）/「离开」
        # （连续 `_ARROW_MISS_LIMIT` 帧无箭头 = 本段打完，回地图接②BOSS），
        # 两者报的身份都是「下一关入口」，验收能过。
        next_difficulty = self._locate(screen, "next_difficulty")
        if (
            next_difficulty is not None
            and self._segment == _SEG_BOSS
            and self._boss_advances < 3
            # ⚠️ **有蓝箭头就让路**（2026-11-12 用户明确口径）：BOSS 关只是关卡链上的一环，
            # 图还没走完的时候场景页是有蓝箭头的 —— 那时该顺着箭头继续打下一关，
            # **不是**就地升难度。只有箭头没了（图走完了）才轮到「下一个难度」。
            # 同理，这一条也保证了"第一次进来只打初级、打完继续走图"的原始节奏。
            and not self._scene_has_next_arrow(screen)
        ):
            # ⚠️ **不在这里累加**（2026-11-12 21:21 实跑实锤）：`next_action` 在
            # 「上一动作还没验收通过」时会被主循环每帧空跑一次，而那次算出来的动作
            # 是**丢掉不执行**的。在这里 `+= 1` 等于"没点也算推过一档" ——
            # 点完结算确认、等场景页出现的那 8 秒里就被顶到 2，之后一路「重新进行」，
            # 中级打了一遍又一遍，「下一个难度」一次都没点到。
            # 记账改到 `action_clicked`（真正点出去之后才 +1）。
            return True, self._action(
                "next_difficulty",
                next_difficulty.center,
                source_page="难度场景页",
                # ⚠️ 页面名用主线的「助手选择」，不能写「选择辅助英雄」（2026-11-28 09:34）：
                # 同一页（标题「准备战斗」、左侧难度列、右下「选择队伍」）主线 `select_team`
                # 报的名字是「助手选择」，支线这里自造第二个名字 ⇒ 确认页永远对不上名单
                # ⇒ 45 秒后报「现在停的「助手选择」不在期望名单里」。
                target_pages=("助手选择", "队伍准备"),
                reason=(
                    f"BOSS 场景页「下一个难度」已识别"
                    f"（当前第 {self._boss_advances + 1} 档 ⇒ 推进到第 {self._boss_advances + 2} 档）"
                ),
                target_states=(StoryState.STAGE, StoryState.TEAM),
            )

        # ⓪c BOSS **首次进场**的难度选择（2026-11-01，连打链路新增）。
        # 链路自动点到骷髅节点 → 准备战斗 → 落在「选择辅助英雄」页，此时粘性档位是
        # 上一次的遗留（可能是初级/上一期的地狱级），**不能**交给主线直接确认。
        # 只在 ② 段且 `_boss_entered` 未置位时接管，三拍走完：变更 → 中级行 → 选择队伍；
        # 完成后交还主线 —— 之后每档由「下一个难度」把粘性档位推上去，主线直接确认即可。
        # ④ BOSS 进场（选难度）——**不看"我打到第几段"的状态位，靠画面自证**。
        # 2026-11-12 22:19 用户拍板：「中断之后再往下走也要走得通」。接力/中途启动时
        # `_segment` 可能是普通段（接力猜不出来），旧写法 `_segment == _SEG_BOSS` 直接把
        # 这两页让给主线，主线把难度列表误认成「助手选择」⇒ 卡死。
        # 两条画面判据任一成立就接管，并**顺手把段位拨到 BOSS**（自愈）：
        #   ① 认出「变更」按钮 ⇒ BOSS 的 helper 页（该判据对 team 页 no-match）；
        #   ② 认出绿勾 / 「中级」行 ⇒ 难度列表页。
        if not self._boss_entered:
            change = self._locate(screen, "helper_change")
            is_tier_list = (
                self._first_unchecked_tier(screen) is not None
                or self._locate(screen, "diff_mid") is not None
            )
            if change is not None or is_tier_list:
                # 画面证明"我在 BOSS 进场这一环" ⇒ 段位自愈，接力也能接上。
                self._segment = _SEG_BOSS
                # 已经站进出场页 ⇒ 地图上那次「走过去」不用再等了。不清这一位，
                # `_map_action` 下次回到地图会先走「已点节点」分支，直接按
                # 「准备战斗」进出场流程（人还没走到目标节点，等于进了上一次选中的那一关）。
                # 2026-11-28 07:15：双击骷髅瞬移进「选择难度」，这一位一直挂着。
                self._node_clicked = False
                # 这页归我管（连等待也返回 (True, None)，不给主线误点「选择队伍」的机会）。
                return True, self._boss_first_entry_action(screen, change)

        # ① 场景页：点箭头进下一关；箭头连着多帧不见 ⇒ **不再收工**，接力去 ②。
        # ③ 在据点模式里，这同一页是「据点场景页」，必须改点「离开」回地图，
        #    绝不能走箭头逻辑（据点场景页没有箭头，会误判整期结束）。
        # ② 打满退场（`_boss_done`）落回地狱级场景页时，同样改点「离开」。
        replay = self._locate(screen, "replay")
        if replay is not None:
            # ⚠️ **认得这一页、但这一帧没有动作时，也要把页面身份报出去**。
            # `_confirmed_page` 是主循环判断「上一个动作落没落地」的唯一依据
            # （`runner_base` 的 `_transition_completed` / 补点分支都读它）。
            # 停在旧值上，等于告诉主循环「还站在结算页」⇒ 45 秒后把结算页那个
            # 坐标原样再点一次；而 (1746,1043) 这张场景页上正好落在「重新进行」
            # 按钮框 (1690,1015)-(1970,1095) 里 ⇒ 游戏被推进到下一页。
            # 2026-11-27 支线事故里，补点坐标 (1746,1043) 正好落在这张场景页的
            # 「重新进行」按钮框内 —— 只要那一帧画面已经换成场景页，这一下就是
            # 按了「重新进行」而不是「确认」。这条把那个窗口关掉。
            if self._in_outpost:
                self._confirm_page("据点场景页")
                return True, self._outpost_scene_action(screen)
            if self._boss_done:
                self._confirm_page("地狱级场景页")
                return True, self._boss_done_scene_action(screen)
            self._confirm_page("下一关入口")
            return True, self._scene_action(screen, replay)

        # ② 战斗关的 CLEAR（判据 = CLEAR 字标带 + 白掩膜，见 `_SIDE_MATCH_MODES`；
        #     6 帧实测过：12_battle_later / 13_clear / 30_battle3 / 38_battle4b /
        #     以及第三次实跑的那张诊断帧）。
        #
        # ⚠️ 点的是右下角那支箭头，不是屏幕中央：CLEAR 画面整幅被压暗，箭头颜色
        # 塌到 HSV≈(90,28,73)，**颜色判据在这里无效**，所以直接给固定点 ——
        # 实测两张战斗关 CLEAR 的箭头都在 (1690~1900, 665~850) 这一带。
        #
        # ⚠️ ``target_pages`` **必须含「完成故事」**：这一关打完之后先弹「完成故事」
        # 弹窗（实测每关都弹），然后才是结算页。少写这一个落点，主循环会把
        # 「去关弹窗」这个动作整个吞掉 —— 详见 ``_CLEAR_TARGET_PAGES`` 的注释。
        #
        # ⚠️ 这一条**必须**判在 ②b（剧情关 CLEAR）前面：两页都由「CLEAR 字标」定性，
        # 只是落点不同。真 CLEAR 的字标在 y≈480，剧情关那张在 y≈750（在区域之外），
        # 所以两者互不命中（实测剧情关 CLEAR 在这张模板上只有 0.2138）——
        # 但顺序仍然不能反：反了就得靠分数而非语义来分，那是脆的。
        clear = self._locate(screen, "battle_clear")
        if clear is not None:
            return True, self._action(
                "dismiss_battle_clear",
                self._scaled_point(screen, _ARROW_CLICK_POINT),
                source_page="通关结算",
                target_pages=_CLEAR_TARGET_PAGES,
                reason="战斗关卡的通关结算画面已识别",
                target_states=(StoryState.WAIT_RESULTS, StoryState.WAIT_COMPLETE),
            )

        # ②b 剧情关的 CLEAR。判据与主线**完全同一份**（走 `story_clear` 别名），
        #     自己写的只有契约。
        #
        # ⚠️ 为什么要自己接这一手，而不是像原来那样委托给主线的 ``clear``：
        #     主线的 ``clear`` 把 ``target_pages`` 写死成「结算确认/通关提示」，
        #     而这条支线的实际落点是「完成故事」弹窗 —— 契约不成立时主循环的行为是
        #     「把当前动作置成 None 继续干等」（`runner_base` 里那段
        #     `elif last_transition_action is not None: action = ... else None`），
        #     于是弹窗明明认出来了（实测 0.9995）却没人去关它，一路等到
        #     `WAIT_RESULTS` 的 45 秒超时，整条路线以退出码 1 收场。
        #     ⇒ 判据复用、契约自有，是这个项目里已经用过的办法（同 `battle_clear`）。
        story_clear = self._locate(screen, "story_clear")
        if story_clear is not None:
            return True, self._action(
                "dismiss_story_clear",
                story_clear.center,
                source_page="通关结算",
                target_pages=_CLEAR_TARGET_PAGES,
                reason="剧情关卡的通关结算画面已识别",
                target_states=(StoryState.WAIT_RESULTS, StoryState.WAIT_COMPLETE),
            )

        # 关卡地图（决策序③）：按段落导航。
        panel = self._locate(screen, "map_panel")
        if panel is not None:
            # 回到地图 = 不在任何据点里、「离开」已完成。
            self._in_outpost = False
            self._leaving = False
            # 刚从一个「段落不可信」的据点场景页退出来（见 `_outpost_scene_action`）：
            # 等地图画出来，再按「入场限制 0/1」气泡重新判段 —— 依据是游戏自己画的
            # 进度，不是上一次记的那一笔。少一格会在地图淡入时误读成「0 个气泡」。
            if self._recheck_segment:
                self._recheck_frames += 1
                if self._recheck_frames < 2:
                    return True, None
                self._recheck_segment = False
                self._recheck_frames = 0
                self._segment = self._segment_from_map(screen)
            # ①段刚点完「离开」：先判这一层小地图后面还有没有下一张（2026-11-27）。
            if self._pending_submap:
                handled, action = self._submap_decision(screen)
                if action is not None:
                    return True, action
                if handled:
                    return True, None
                # handled=False ⇒ 没有下一张小地图，段落已切到②，接着走下面的地图导航。
            # ④ BOSS 打满后若「返回」直接落回地图（没经过地狱级场景页）⇒ 全程完成。
            # ⚠️ 2026-11-12 顺序订正后 BOSS 是**最后一段**，落到这里就该收工，
            # 不再"切去据点"（旧顺序下它是第二段，才需要接力）。
            if self._boss_done:
                self._boss_done = False
                self._final_leave = True
            # ②③ 据点打满后若「返回」直接落回地图（没经过据点场景页），在这里推进：
            # 摩罗戈拉 → 哥布林 → BOSS。⚠️ 必须排在 `_final_leave` 判断**之前**，
            # 它可能会把 `_final_leave` 置起来 —— 那一帧就该收工。
            if self._outpost_done:
                self._outpost_done = False
                if self._segment == _SEG_OUTPOST_1:
                    self._segment = _SEG_OUTPOST_2
                elif self._segment == _SEG_OUTPOST_2:
                    self._segment = _SEG_BOSS
                else:
                    self._final_leave = True
            # BOSS 打满、点完「离开」回地图 ⇒ 全程完成，收工（退出码 2）。
            if self._final_leave:
                raise SideStoryCleared(
                    "①正常关卡、②③两个据点、④BOSS 均已打完，支线故事全程完成"
                )
            if self._segment == _SEG_NORMAL:
                # ① 段：按光标走（原逻辑不动）。
                #
                # ⚠️ 刚跨到一张新的小地图时**必须先点关卡节点**（2026-11-27 用户实跑）：
                # 这时只是「进了地图」，还没有「进关卡」，右下角「准备战斗」按了没反应。
                # 所以到达新图后的头几帧，光标没认出来就**等一下**，绝不退到「准备战斗」；
                # 等不到才按老路兜底（那说明这期地图的光标判据本身没命中）。
                point = self._cursor_point(screen)
                if point is None:
                    # ⚠️ 2026-11-07 真机：本期地图上**根本不画那颗青色菱形**（颜色区间里
                    # 最大候选面积只有 102，判据要 ≥150）。角色站在终点节点上时尤其如此。
                    # 旧行为在这里返回 None 干等到状态超时 —— 用户手动停在地图再启动
                    # （这正好是接力的典型落点）就永远动不了，看起来就是「整条链没串起来」。
                    #
                    # 改用游戏自己给的入口：右下角「准备战斗」是**当前选中节点**的按钮，
                    # 常显、语义明确，比去找一颗会随期次换皮的发光标记可靠得多。
                    # 它只在「找不到光标」时才被读到，正常帧仍然走上面的光标路径。
                    if self._submap_arrived:
                        self._submap_arrive_frames += 1
                        if self._submap_arrive_frames <= _SUBMAP_ARRIVE_GRACE:
                            # 刚到新图、节点还没画出来（或还没选中）：这一帧什么都不点。
                            return True, None
                        self._submap_arrived = False
                    prep = self._locate(screen, "prepare_battle_map")
                    if prep is not None:
                        self._arrow_misses = 0
                        return True, self._action(
                            "pick_stage",
                            prep.center,
                            source_page="关卡地图",
                            target_pages=(
                                "助手选择",
                                "队伍准备",
                                "选择难度",
                                "关卡入口",
                            ),
                            reason=(
                                "地图上没有当前角色光标：点「准备战斗」"
                                "进入当前选中关卡（贯通整条链的第一环）"
                            ),
                            target_states=(StoryState.TEAM, StoryState.STAGE),
                        )
                    # 连「准备战斗」都没有 = 确实还在转场途中，继续轮询。
                    return True, None
                # 认到关卡光标 ⇒ 点它（这一下才是「选关卡」，点完才能准备战斗）。
                self._submap_arrived = False
                self._submap_arrive_frames = 0
                self._arrow_misses = 0
                return True, self._action(
                    "pick_stage",
                    point,
                    source_page="关卡地图",
                    target_pages=("助手选择", "队伍准备", "关卡入口"),
                    reason="关卡地图上当前角色的光标已定位（青色菱形下移固定像素）",
                    target_states=(StoryState.TEAM, StoryState.STAGE),
                )
            # ②③ 段：在地图上找目标节点图标 → 点它 → 等走路结束 → 点「准备战斗」。
            return True, self._map_navigation_action(screen)

        # ④ Episode 详情页。
        adventure = self._locate(screen, "adventure")
        if adventure is not None:
            return True, self._action(
                "enter_adventure",
                adventure.center,
                source_page="Episode详情",
                target_pages=("关卡地图",),
                reason="Episode 详情页的冒险按钮已识别",
                target_states=(StoryState.STAGE,),
            )

        # ⑤ 期次主页（PC 专属，2026-11-06）：点了「快速入场」后先落在这里。
        # 右侧「故事 / 奖励 / PV」三颗标签，不是 Episode 详情也不是关卡地图 ——
        # 12:59 那轮真机就是在这页 `UnrecognizedScreen` 干等 60 秒超时。
        # 判据两颗任一命中即可（模拟器都是空元组 ⇒ 两支都 False，行为零改动）。
        event_home = self._locate(screen, "event_home_reward")
        if event_home is None:
            event_home = self._locate(screen, "event_home_pv")
        if event_home is not None:
            return True, self._action(
                "enter_event_story",
                self._scaled_point(screen, _EVENT_HOME_STORY_POINT),
                source_page="期次主页",
                target_pages=_EVENT_HOME_TARGET_PAGES,
                reason="期次主页的「故事」入口已识别",
                target_states=(StoryState.STAGE,),
            )

        # ⑤ 可进入的支线故事列表：点**普通支线**的「入场」（跳过活动条目）。
        # 用户口径（2026-11-12）：活动条目左下角有绿色「剩余 N 天」，普通条目只有「入场」。
        # ⚠️ 必须先认「可进入的支线故事」标题再挑条目 —— 只靠"有绿字"会在队伍准备页
        # 误命中（那页的「战斗开始」也是绿的，2026-11-12 实跑）。
        if self._locate(screen, "sub_story_list_title") is not None:
            normal_entry = self._pick_normal_sub_story(screen)
            if normal_entry is not None:
                return True, self._action(
                    "enter_normal_sub_story",
                    normal_entry,
                    source_page="支线列表",
                    target_pages=("Episode详情", "关卡地图", "期次主页"),
                    reason="支线列表：跳过带「剩余 N 天」的活动条目，点普通支线的「入场」",
                    target_states=(StoryState.STAGE,),
                )

        # ⑥ 支线故事页（有「快速入场」那一页）：**不再点快速入场** ——
        # 用户 2026-11-12：有活动时这颗按钮会被活动顶掉，怎么点都进不去普通支线。
        # 改点右侧「支线故事」标签，进「可进入的支线故事」列表，由上面 ⑤ 挑普通那条。
        entry = self._locate(screen, "quick_entry")
        if entry is not None:
            tab = self._sub_story_tab(screen)
            if tab is not None:
                return True, self._action(
                    "open_sub_story_list",
                    tab.center,
                    source_page="支线故事",
                    target_pages=("支线列表",),
                    reason="支线故事页：点右上「支线故事」标签，进可进入列表（不走快速入场）",
                    target_states=(StoryState.STAGE,),
                )
            # 标签没认出来：保留旧路（快速入场），失败关闭而不是干等。
            return True, self._action(
                "enter_quick_entry",
                entry.center,
                source_page="支线故事",
                target_pages=("Episode详情", "关卡地图", "期次主页"),
                reason="支线故事页的快速入场按钮已识别（标签未认出，退回旧路）",
                target_states=(StoryState.STAGE,),
            )

        # 判据都不命中 ⇒ 这一页不归我管，交给主线状态机。
        return False, None

    # ── 【只读巡检】支线刷新倒计时 ──────────────────────────────────────────
    #
    # 用户 2026-11-12 的要求：每天跑完所有路线之后，**额外跑一趟**，走进 Episode
    # 详情页把「剩余 N 天 N 小时」读下来记着，不打图、不消耗任何次数。
    #
    # 这条支不新增任何判据：认页用的还是上面那三张（`sub_story_tab` /
    # `sub_story_list_title` / `adventure`），绿字挑条目的规则也是同一份
    # `_pick_normal_sub_story`。它只做两件事 —— **少走几步**、**多读一行字**。

    def _sub_story_tab(self, screen: np.ndarray) -> Match | None:
        tab = self._locate(screen, "sub_story_tab")
        if tab is not None:
            return tab
        if find_exact_text(
            screen, (95, 78, 175, 53), "支线故事", self._REFERENCE_SIZE,
        ) is None:
            return None
        return find_exact_text(
            screen, (1640, 345, 182, 45), "支线故事", self._REFERENCE_SIZE,
            white_text=True,
        )

    def _countdown_decision(
        self, screen: np.ndarray
    ) -> tuple[bool, Optional[StoryAction]]:
        """只读巡检的决策：只走「支线故事页 → 支线列表 → Episode 详情」这三页。

        返回契约与 ``_side_decision`` 一致，是 ``(是否归我管, 动作)``。

        ⚠️ **任何不在这条链上的页面都返回 ``(True, None)``** —— 语义是「这一页归我管，
        但我不动手」。宁可让主循环按状态超时收场，也绝不把主线或本路线原有的点击
        放出来：那些点击在这一趟里**全都是「开始打图」**（准备战斗 / 下一个难度 /
        重新进行 / 跳过剧情…），与「只是看一眼还剩多久」完全相反。
        这条是安全铁律的直接落地，别为了「顺手修一下」放宽它。
        """

        adventure = self._locate(screen, "adventure")
        if adventure is not None:
            # 「已到达详情页」与「已读取倒计时」**分开确认**（2026-11-29 10:12 实跑）：
            # 认页不依赖 OCR。不认页的话 `_confirmed_page` 停留在上一个动作的来源页
            # （支线列表），主循环判「来源仍在」⇒ 对着详情页补点旧「入场」坐标四次。
            self._confirm_page("Episode详情")
            # 结束态要先于 OCR 判（2026-11-26）：左下角换成循环箭头 +「开启其他
            # 支线故事」时没有倒计时数字，OCR 必然 None。旧代码就此 return None
            # 干等到页面超时；这里直接正常收工，告诉上层「本期已到期，可换新支线」。
            if self._locate(screen, "countdown_ended") is not None:
                ended = SideStoryCountdownEnded()
                self.countdown_read = ended.payload
                raise ended
            payload = self._countdown_of_frame(screen)
            if payload is None:
                # 读不到（没装 OCR / 这一帧还没画完 / 文字换了）：**不猜、不乱点**，
                # 再等一帧；一直读不到就交给状态超时收场（失败关闭）。
                return True, None
            # 先记在账本上再抛：抛出去之后 `run()` 只会打一行日志就收工，
            # 没人能再从栈上把它捞回来 —— 落盘由调用方在 run 返回后读这个字段。
            self.countdown_read = payload
            raise SideStoryCountdownRead(payload)

        # 期次主页（**PC 专属**的中间页，2026-11-06）：点了「入场」后先落在这里，
        # 右侧「故事」标签才是 Episode 详情页。模拟器上这两颗模板都是空元组 ⇒
        # 两条 `_locate` 恒 None ⇒ 对模拟器零影响。
        # 不接这一步的话，PC 上巡检会永远停在「期次主页」等到状态超时 ——
        # 那样这条功能在 PC 就是个死代码（`side_story` 在 `PC_READY_ROUTES` 里）。
        event_home = self._locate(screen, "event_home_reward")
        if event_home is None:
            event_home = self._locate(screen, "event_home_pv")
        if event_home is not None:
            # 期次主页同样在「外面」：右侧那三张入口卡（含月光剧场）照样可见。
            self._note_moonlight_free(screen)
            return True, self._action(
                "enter_event_story",
                self._scaled_point(screen, _EVENT_HOME_STORY_POINT),
                source_page="期次主页",
                target_pages=_EVENT_HOME_TARGET_PAGES,
                reason="倒计时巡检：期次主页的「故事」入口已识别，进去读数",
                target_states=(StoryState.STAGE,),
            )

        if self._locate(screen, "sub_story_list_title") is not None:
            self._confirm_page("支线列表")
            normal_entry = self._pick_normal_sub_story(screen)
            if normal_entry is None:
                return True, None
            return True, self._action(
                "enter_normal_sub_story",
                normal_entry,
                source_page="支线列表",
                target_pages=("Episode详情", "关卡地图", "期次主页"),
                reason="倒计时巡检：点普通支线的「入场」，进 Episode 详情页读数",
                target_states=(StoryState.STAGE,),
            )

        entry = self._locate(screen, "quick_entry")
        if entry is not None:
            self._confirm_page("支线故事")
            # 这一页就是「外面」：右边那张月光剧场入口卡连绿 F 一起可见，顺手记一下。
            self._note_moonlight_free(screen)
            tab = self._sub_story_tab(screen)
            if tab is None:
                return True, None
            return True, self._action(
                "open_sub_story_list",
                tab.center,
                source_page="支线故事",
                target_pages=("支线列表",),
                reason="倒计时巡检：点右上「支线故事」标签，进可进入列表",
                target_states=(StoryState.STAGE,),
            )

        # 关卡地图 / 队伍准备 / 战斗 / 结算 —— 一律不动手（那上面任何一键都在打图）。
        # 认不出的落点（2026-11-29 13:46 PC「观看故事」列表：现有判据全不命中）必须
        # **清掉来源确认**：来源已离开、目标未知 ⇒ 只等待、超时失败关闭留证。留着
        # 过期来源页会让主循环判「来源仍在」，在新页面上补点旧坐标（实测会连点四次
        # (1710,440)，落在章节列表行上）。返回路径缺证据，不许猜着退。
        self._confirm_page("")
        return True, None

    def _note_moonlight_free(self, screen: np.ndarray) -> None:
        """登记「月光剧场入口卡左上角有没有绿色 F」（用户 2026-11-15 要求）。

        用户原话：「不要进到里面，就看外面这个 F 就行」。所以这一趟**一步都不进剧场**：
        那张卡就长在支线故事页（或期次主页）右侧，站在原地看着读即可。

        判据整份**沿用它自己那条路线**（``evidence/moonlight_theater.py`` 的区域、
        阈值与模板），本处不另立一套 —— 同一颗控件抄两份判据，改的那份生产走不到。
        离线审计（全库 433 张整帧，比例不符的 43 张除外）：带角标的 5 张
        0.9587~1.0000，其余最高 0.4229 ⇒ 阈值 0.80 两头各留 0.38 的空档。
        """

        if self.moonlight_free is not None:
            return
        match = find_best_template(
            screen,
            self.side.moonlight_free,
            _MOONLIGHT_REGIONS["entry_free"],
            reference_size=_MOONLIGHT_REFERENCE_SIZE,
        )
        if match is None:
            return
        self.moonlight_free = match.score >= _MOONLIGHT_THRESHOLDS["entry_free"]

    def _countdown_of_frame(self, screen: np.ndarray) -> dict[str, Any] | None:
        """同一帧只跑一次 OCR（理由见 ``__init__`` 里的 ``_countdown_frame``）。

        ⚠️ **别把结果缓存到下一帧**：主循环两帧之间可能已经换了页面，把上一页的读数
        当成这一页的，等于让「没读到」变成「读到了旧值」。
        """

        if self._countdown_frame is screen:
            return self._countdown_payload
        payload = read_period_countdown(screen)
        self._countdown_frame = screen
        self._countdown_payload = payload
        return payload

    def _pick_normal_sub_story(
        self, screen: np.ndarray
    ) -> Optional[tuple[int, int]]:
        """在「可进入的支线故事」列表里挑**普通支线**的「入场」按钮位置。

        判据（用户 2026-11-12 口径）：活动条目左下角有一串亮绿色「剩余 N 天」，
        普通条目只有右下角「入场」。两块同色，用横坐标分开 ——
        右下（≥1700）= 入场，左下（≤1650）= 活动标记。
        某条入场上方 ±70px 内没有活动标记 ⇒ 它就是普通支线。

        返回 ``None`` 表示"这页不是列表 / 认不出"，**不猜**。

        ⚠️ 同一行里按**面积最大**那块定位，不能取「最右」那块（2026-11-27 实跑）：
        「入场」按钮右下角还带一个小绿装饰（实测 10x13、面积 43、中心 (1863,780)，
        正好在按钮右缘之外）。取最右会算出 (1869,767)，四次点击全部无反应，
        整条路线卡在「来源页面=支线列表仍在」重试到失败；而「入场」两个字本身是
        22x23、面积 250，中心 (1836,767)，点它一击即入期次主页。
        """

        hsv = cv2.cvtColor(screen, cv2.COLOR_RGB2HSV)
        mask = cv2.inRange(hsv, np.array(_GREEN_LO), np.array(_GREEN_HI))
        count, _, stats, centroids = cv2.connectedComponentsWithStats(mask, 8)
        entries: list[tuple[int, int, int]] = []
        marks: list[tuple[int, int]] = []
        for index in range(1, count):
            area = int(stats[index][4])
            if not (
                _SUB_STORY_BLOCK_MIN_AREA <= area <= _SUB_STORY_BLOCK_MAX_AREA
            ):
                continue
            cx, cy = int(centroids[index][0]), int(centroids[index][1])
            if cx >= _ENTRY_BTN_MIN_X:
                entries.append((cx, cy, area))
            elif cx <= _EVENT_MARK_MAX_X:
                marks.append((cx, cy))
        if not entries:
            return None
        normal = [
            (cx, cy, area)
            for cx, cy, area in entries
            if not any(abs(my - cy) <= 70 for _mx, my in marks)
        ]
        if not normal:
            return None
        top_y = min(cy for _cx, cy, _area in normal)
        same_row = [
            (cx, cy, area) for cx, cy, area in normal if abs(cy - top_y) <= 70
        ]
        cx, cy, _area = max(same_row, key=lambda item: item[2])
        return cx + 6, cy

    def _scene_action(self, screen: np.ndarray, replay: Match) -> Optional[StoryAction]:
        """场景页（打完一关站着的那个场景）上的决策。

        箭头在 ⇒ 点它进下一关；箭头连着 ``_ARROW_MISS_LIMIT`` 帧不在 ⇒ 这一期到头了。

        ⚠️ **``_arrow_misses`` 只在「提交路径」上累加**（``preview`` 会把它还原，
        见 ``preview``）：主循环每轮先 ``preview`` 再决定是否 ``next_action`` 提交，
        不还原就会同一帧数两次、把门槛砍成一半。代价是**这一页必须靠
        `next_action` 每轮被调一次才能记账** —— 所以 `_side_decision` 返回
        ``(True, None)``（认识但无动作）而不是 ``(False, None)``：前者主循环会继续
        轮询并再次提交，后者会去委托主线、被 ``UnrecognizedScreen`` 打断记账。

        ⚠️ **BOSS 地狱级场景页优先于此处的箭头逻辑**：地狱级场景页既没有蓝箭头、
        也没有「下一个难度」可推进（``_boss_advances`` 已到 3 = 地狱级），唯一能做的就是
        「重新进行」把地狱级打满。必须先认这一支，否则会掉进下面的「箭头连续缺失
        `_ARROW_MISS_LIMIT` 帧 ⇒ 本期打完」把整条路线提前收工
        （2026-11-01 实测 BOSS 场景页箭头像素恒为 0）。
        """

        # BOSS 地狱级：靠「重新进行」打满，不走箭头收工。
        # ⚠️ 终点**不在这里数次数**：重新进行回到队伍准备页后，若地狱级已打满，
        # 那一页会出现「可入场次数已全部耗尽。」（见 `_side_decision` 的 entry_exhausted
        # 分支），由那一支判定收工 —— 那是游戏自身的真相源，比数 5 次更稳。
        # 这里只负责「站在地狱级场景页就点重新进行」。
        if self._boss_advances >= 3:
            return self._action(
                "replay",
                replay.center,
                source_page="地狱级场景页",
                # ⚠️ 「重新进行」点下去的落点待实测确认（2026-11-01：点过一次没生效，
                # 可能进队伍页、也可能直接开打）。先把两条都列上，主线动作落白名单
                # 不匹配时会回退到「一路 Back 回大厅」失败关闭，不会瞎点。
                target_pages=("队伍准备", "助手选择", "关卡入口"),
                reason="BOSS 地狱级，重新进行（终点由 entry_exhausted 判定）",
                target_states=(StoryState.TEAM, StoryState.STAGE),
            )

        if not self._scene_has_next_arrow(screen):
            self._arrow_misses += 1
            if self._arrow_misses >= _ARROW_MISS_LIMIT:
                # ① 这一层小地图打完 ⇒ 点「离开」回地图。回地图后**先判还有没有
                # 下一张小地图**（2026-11-27 用户新增）：大地图可能分好几张小地图，
                # 走到第一张的底部时并没有「下一关」箭头，但地图上有跨图传送门；
                # 没有门才按老路切 ②摩罗戈拉据点。
                # 场景页这一帧还没有「离开」命中就先等（``_arrow_misses`` 会继续累加，
                # 本分支每帧重进）。
                leave = self._locate(screen, "outpost_leave")
                if leave is None:
                    return None
                # ⚠️ 这里**不再直接切据点段**：先挂「待判下一张小地图」，
                # 由地图分支的 `_submap_decision` 读到门就跨图、读不到才切据点。
                self._pending_submap = True
                self._leaving = True
                self._arrow_misses = 0
                return self._action(
                    "scene_leave",
                    leave.center,
                    source_page="下一关入口",
                    target_pages=("关卡地图",),
                    reason=(
                        f"① 这一层小地图打完（连续 {_ARROW_MISS_LIMIT} 帧无「下一关」箭头）："
                        "点「离开」回地图，先看还有没有下一张小地图，没有再去据点"
                    ),
                    target_states=(StoryState.STAGE,),
                )
            return None

        self._arrow_misses = 0
        # 累计完成轮次。用状态做闸门：只有「刚打完一关回到场景页」才算一轮，
        # 否则同一页停留几帧就会被重复计数（狗粮的 ``replay`` 分支同一手法）。
        if self.state is not StoryState.WAIT_NEXT_STAGE:
            self.completed_cycles += 1
            self.state = StoryState.WAIT_NEXT_STAGE
        return self._action(
            "advance_stage",
            self._scaled_point(screen, _ARROW_CLICK_POINT),
            source_page="下一关入口",
            target_pages=("助手选择", "队伍准备", "关卡地图"),
            reason="场景页的蓝色三箭头已识别",
            target_states=(StoryState.TEAM, StoryState.STAGE, StoryState.WAIT_NEXT_STAGE),
        )

    # ── 连打链路的新方法（②③ 段导航 / 退场 / BOSS 首进场）────────────────────

    def _boss_first_entry_action(
        self, screen: np.ndarray, change: Optional[Match]
    ) -> Optional[StoryAction]:
        """BOSS 进场：**先判是不是已经在难度列表页**，是就直接选档；不是才点「变更」。

        ⚠️ 2026-11-12 22:01 实拍定案：难度列表页左下角**也会**命中 ``helper_change``
        （那页 0.948~0.986），所以不能再按「x<400 = helper 视图」一刀切 ——
        旧逻辑在列表页上点了 (151,1071) 的空白处，初级✓中级✓上级✓ 的页面上
        该点的是「地狱级」，结果 45 秒点不动。
        现在的判据：**能认出绿勾 ⇒ 已经在列表页**（helper 页没有勾）。
        点行之后同页停留，靠 ``_boss_row_clicked`` 防重按；点「选择队伍」后置
        ``_boss_entered``，之后交还主线。
        """

        # ⚠️ **先判「是不是已经站在难度列表页」，再谈点「变更」**（2026-11-12 22:01 实拍）：
        # 难度列表页左下角**也会**命中 `helper_change`（那页实测 0.948~0.986），
        # 旧逻辑按「x<400 就是 helper 视图」一刀切，于是在列表页上点了 (151,1071) 的
        # **空白处**（真实画面：初级✓中级✓上级✓，该点的是没打勾的地狱级），
        # 一直点不动 ⇒ 45 秒超时。
        # 判据：能认出「勾」就说明已经在列表页（helper 页没有勾）。
        picked = self._first_unchecked_tier(screen)
        if picked is not None:
            if self._boss_row_clicked:
                # ⚠️ 右下那颗绿胶囊有**两种文案**，取决于辅助英雄位空不空：
                #   辅助英雄已选 ⇒ 「选择队伍」（直奔队伍准备）
                #   辅助英雄空着 ⇒ 「选择辅助英雄」（先进助手列表，那一页的确认键
                #                  同样是「选择队伍」，由主线 `select_team` 接管）
                # 2026-11-28 07:16 实拍就是空位态：档位点对了，却因为只认「选择队伍」
                # 找不到按钮，停在难度页干等（`boss_select_team` 在那帧只有 0.6492）。
                confirm = self._locate(screen, "boss_select_team")
                helper_entry = None
                if confirm is None:
                    helper_entry = self._locate(screen, "boss_select_helper")
                    confirm = helper_entry
                if confirm is None:
                    return None
                self._boss_entered = True
                if helper_entry is not None:
                    return self._action(
                        "boss_open_helper",
                        confirm.center,
                        source_page="选择难度",
                        target_pages=("助手选择", "队伍准备"),
                        reason=(
                            "BOSS 进场：辅助英雄位空着，点「选择辅助英雄」进助手列表"
                            "（那一页的确认键仍是「选择队伍」，交还主线点击）"
                        ),
                        target_states=(StoryState.TEAM,),
                    )
                return self._action(
                    "boss_confirm_team",
                    confirm.center,
                    source_page="选择难度",
                    target_pages=("队伍准备", "助手选择"),
                    reason="BOSS 进场：点「选择队伍」进队伍准备",
                    target_states=(StoryState.TEAM,),
                )
            index, name, row_y = picked
            self._boss_row_clicked = True
            # 档位账直接由勾推出：0=初级 1=中级 2=上级 3=地狱级。
            # 这样中途从上级接力时，`_boss_advances` 就是 2，不会再多点空按钮。
            self._boss_advances = index
            return self._action(
                "boss_pick_tier",
                (_TIER_CLICK_X, row_y),
                source_page="选择难度",
                target_pages=("选择难度",),
                reason=(
                    f"难度列表：选「{name}」"
                    f"（优先没打勾的；四档全勾时选地狱级把次数打满）"
                ),
                target_states=(StoryState.TEAM,),
            )

        if change is not None and change.center[0] < 400:
            # ⚠️ **先等画面停稳再点**（2026-11-12 21:52 实跑）：这一页是慢转场、
            # 页面滑入，上一版在动画当中就点了「变更」，点到还没就位的按钮 ⇒
            # 落到「助手选择」⇒ 45 秒超时。稳定判定见 `_ui_settled`。
            if not self._ui_settled(screen):
                return None
            # helper 视图：点「变更」展开难度列表（落点仍在 helper 页族）。
            return self._action(
                "boss_open_difficulty",
                change.center,
                # ⚠️ 页面名统一用主线的「助手选择」（2026-11-28 09:34 订正）：这一页
                # 主线 `select_team` 报的就是这个名字，支线再自造「选择辅助英雄」会让
                # 下游动作（`next_difficulty`）的落点名单永远对不上。判据本身不变。
                source_page="助手选择",
                target_pages=("助手选择", "选择难度"),
                reason="BOSS 首进场：点「变更」展开难度列表",
                target_states=(StoryState.TEAM,),
            )
        # 既认不出勾（不是列表页），又不是 helper 视图：等。
        return None

    def _first_unchecked_tier(
        self, screen: np.ndarray
    ) -> Optional[tuple[int, str, int]]:
        """难度列表里**第一个没打勾**的档位（= 这次该打的那一档）。

        返回 ``(序号, 档名, 该行勾中心 y)``。**认不出就返回 None**：
        一个勾都没命中说明判据失效（或四档全打完）—— 宁可停下等超时，
        也不拿初级去顶，点错档等于白打一轮。
        """

        hits = find_all_templates(
            screen,
            self.side.tier_check,
            _TIER_CHECK_THRESHOLD,
            region=_TIER_LIST_REGION,
            reference_size=self._REFERENCE_SIZE,
            min_gap=100,
        )
        if not hits:
            # 用户口径（2026-11-12 22:10）：「**初级一定是打勾的**」—— 这期活动里
            # 初级打完就永远打勾，下次进来最少也是从中级开始。所以「一个勾都没有」
            # 在实际游戏里不会出现，只可能是判据失效（换皮 / 缩放 / 遮挡）。
            # ⇒ 必须停手，**绝不默认从初级打起**（那是白烧一整轮体力）。
            return None
        checked_y = [hit.center[1] for hit in hits]
        for index, (name, row_y) in enumerate(_TIER_ROWS):
            if not any(abs(cy - row_y) <= _TIER_ROW_TOLERANCE for cy in checked_y):
                return index, name, row_y
        # 四档**全部打勾**：初级/中级/上级都是一次性关卡，勾了就是通关；
        # 但**地狱级要打满 N 次**（实拍是 5 次），它打完一次就会打勾 ——
        # 勾在这里只代表"打过"，真正的进度是那一行左边的「入场限制 4/5」。
        # ⇒ 仍然选地狱级，让它一直「重新进行」到队伍页出现「次数已全部耗尽」为止
        #   （那一天进不去，`entry_exhausted` 会接住并收工）。
        # 2026-11-12 22:18 实拍：初级✓ 中级✓ 上级✓ 地狱级✓ + 入场限制 4/5，
        # 旧逻辑在这里返回 None ⇒ 停在难度页 60 秒超时。
        return len(_TIER_ROWS) - 1, _TIER_ROWS[-1][0], _TIER_ROWS[-1][1]

    def _outpost_scene_action(self, screen: np.ndarray) -> Optional[StoryAction]:
        """据点场景页：点「离开」回地图并推进段落（摩罗戈拉 → 哥布林 → BOSS）。"""

        if self._leaving:
            # 已点过「离开」、正在等回地图：这一屏先不做事，让主循环轮询。
            return None
        leave = self._locate(screen, "outpost_leave")
        if leave is None:
            # 「离开」按钮这帧还没认出来，先等。
            return None
        if self._segment == _SEG_OUTPOST_1:
            self._segment = _SEG_OUTPOST_2
            reason = "② 摩罗戈拉据点打完，点「离开」回地图接③哥布林据点"
        elif self._segment == _SEG_OUTPOST_2:
            self._segment = _SEG_BOSS
            reason = "③ 哥布林据点打完，点「离开」回地图接④BOSS 骷髅阶梯"
        else:
            # ⚠️ 段落账本不可信（不是从地图点节点进来的：中途接力、或者顺着蓝箭头
            # 进了据点）。这时**绝不猜**下一段 —— 旧写法在这里默认当「哥布林打完」
            # 直接跳 BOSS，2026-11-27 22:38 就是这么把哥布林整段跳过去的。
            # 这一下只负责离场；回地图后按「入场限制 0/1」气泡重判
            # （见地图分支的 `_recheck_segment`，依据是游戏自己画的进度）。
            self._recheck_segment = True
            reason = "据点打完（段落账本不可信）：先点「离开」回地图，按入场限制重新判段"
        # 场景页这条路已经推进过段落了 ⇒ 清掉 `_outpost_done`，别让地图分支再推一次
        # （再推一次会把下一段整个跳过去）。这条对「正常打完」和「次数用尽后退场」
        # 两种来路都成立。
        self._outpost_done = False
        self._leaving = True
        return self._action(
            "outpost_leave",
            leave.center,
            source_page="据点场景页",
            target_pages=("关卡地图",),
            reason=reason,
            target_states=(StoryState.STAGE,),
        )

    def _boss_done_scene_action(self, screen: np.ndarray) -> Optional[StoryAction]:
        """④ BOSS 打满退场：地狱级场景页点「离开」回地图 ⇒ 全程收工。"""

        if self._leaving:
            return None
        leave = self._locate(screen, "outpost_leave")
        if leave is None:
            return None
        self._boss_done = False
        self._final_leave = True
        self._leaving = True
        return self._action(
            "boss_scene_leave",
            leave.center,
            source_page="地狱级场景页",
            target_pages=("关卡地图",),
            reason="④ BOSS 打满（最后一段）：点「离开」回地图即收工",
            target_states=(StoryState.STAGE,),
        )

    def _segment_from_map(self, screen: np.ndarray) -> int:
        """按地图上「入场限制 0/1」气泡的个数，读出**下一段该打哪一处**。

        气泡是游戏自己画的进度真相：哪一处据点打完了，它下面那行就变成 0/1。
        实测（2026-11-27 用户截图）：摩罗戈拉 0/1 + 哥布林 1/1 ⇒ 只命中 1 个气泡
        ⇒ 下一段是 ③哥布林；两处都 0/1 ⇒ 下一段是 ④BOSS；一个都没有 ⇒ 还没动过，
        下一段是 ②摩罗戈拉。

        ⚠️ 旧写法是 `>=2 ? BOSS : OUTPOST_1` —— 把「刚打完摩罗戈拉（1 个气泡）」
        也当成「还没开始」，回头再去找摩罗戈拉。这是纯算术漏了一档，不是判据问题。
        **认不出气泡时按 0 个算**（回落到 ②）：最多重复打一次，绝不跳过没打的段。
        """

        used = self._entry_zero_count(screen)
        if used >= 2:
            return _SEG_BOSS
        if used == 1:
            return _SEG_OUTPOST_2
        return _SEG_OUTPOST_1

    def _submap_decision(
        self, screen: np.ndarray
    ) -> tuple[bool, Optional[StoryAction]]:
        """刚点完「离开」时，判这一层小地图后面还有没有下一张（2026-11-27 用户新增）。

        背景：大地图可能分成好几张小地图。①段打到**当前这张**小地图的底部时，场景页
        一样没有「下一关」箭头，但地图上会出现一颗跨图传送门（绿圆盘 + 深绿箭头，
        下方挂「前往X入口」）。点它进下一张小地图，从那里继续打普通关卡；**不是**
        直接去打摩罗戈拉/哥布林。

        返回 ``(是否已处理, 动作)``：

        * 有门 ⇒ 点它跨图，返回 ``(True, action)``；
        * 点了门、正在等地图换 ⇒ 返回 ``(True, None)``（这几帧不动手）；
        * 没门（或已经跨过上限）⇒ 切到 ② 据点段，返回 ``(False, None)``，
          由调用方接着走原来的地图导航。

        ⚠️ 门是**常显**的（这一层没打完时也在），所以只有 `_pending_submap` 这一小段
        窗口里才读它；平时读会把角色从半路拽到另一张图去。
        """

        grid = _map_grid(screen)
        if self._submap_wait_reload:
            if self._submap_from_grid is not None and _map_changed(self._submap_from_grid, grid):
                # 地图换了 ⇒ 到了下一张小地图。接下来交给普通关卡那一套。
                self._pending_submap = False
                self._submap_wait_reload = False
                self._submap_from_grid = None
                self._submap_arrived = True
                return True, None
            self._submap_wait_frames += 1
            if self._submap_wait_frames >= _SUBMAP_WAIT_FRAMES:
                self._submap_wait_frames = 0
                if not self._submap_reclicked:
                    # 第一下可能被吃掉：同一颗门**只补点一次**，不无限重试。
                    portal = self._locate(screen, "submap_portal")
                    if portal is not None:
                        self._submap_reclicked = True
                        return True, self._submap_action(portal.center, repeat=True)
                # 补点也没用 ⇒ 不再纠缠（失败关闭，绝不在两张图之间来回跳）。
                # 段落同样不写死，交给「入场限制 0/1」气泡判。
                self._pending_submap = False
                self._submap_wait_reload = False
                self._submap_from_grid = None
                self._recheck_segment = True
                return True, None
            return True, None

        portal = self._locate(screen, "submap_portal")
        if portal is not None and self._submap_jumps < _SUBMAP_JUMP_LIMIT:
            self._submap_from_grid = grid
            self._submap_wait_reload = True
            self._submap_wait_frames = 0
            self._submap_reclicked = False
            self._submap_check_frames = 0
            self._submap_jumps += 1
            return True, self._submap_action(portal.center, repeat=False)

        # 这一帧没看到门：先别下结论 —— 回地图那一下是淡入的，门可能还没画出来。
        # 连查两帧都没有，才认定这张图没有门（宁可多等一帧，也别漏掉一次跨图）。
        self._submap_check_frames += 1
        if self._submap_check_frames < 2:
            return True, None
        # 没有跨图传送门（或已经跨过上限）⇒ 这一层就是最后一层，①段到此为止。
        # ⚠️ **不写死「下一段=②摩罗戈拉」**：中途接力、或上一轮已经打过摩罗戈拉时，
        # 写死会把已经用完的据点再找一遍（六次平移后超时）。交给地图上的
        # 「入场限制 0/1」气泡判（`_recheck_segment` → `_segment_from_map`）。
        self._pending_submap = False
        self._submap_check_frames = 0
        self._recheck_segment = True
        return True, None

    def _submap_action(self, point: tuple[int, int], *, repeat: bool) -> StoryAction:
        """跨小地图那一颗门的动作契约。

        落点写「关卡地图」：跨图前后都是地图页，页面名分不出来 —— 真正的验收靠
        `_submap_decision` 里的地图指纹变化，不靠页面名。
        """

        return self._action(
            "enter_next_submap",
            point,
            source_page="关卡地图",
            target_pages=("关卡地图", "助手选择", "队伍准备"),
            reason=(
                "上一次点的传送门没反应，原位再点一次（只补一次）"
                if repeat
                else "① 这一层小地图打完，地图上有跨图传送门：点它进下一张小地图继续打"
            ),
            target_states=(StoryState.STAGE, StoryState.TEAM),
        )

    def _entry_zero_count(self, screen: np.ndarray) -> int:
        """数地图上「入场限制 0/1」气泡有几个（= 已打完的据点个数）。"""

        hits = find_all_templates(
            screen,
            self.side.entry_zero,
            _ENTRY_ZERO_THRESHOLD,
            region=_MAP_NODE_REGION,
            reference_size=self._REFERENCE_SIZE,
            min_gap=200,
        )
        return len(hits)

    def _map_navigation_action(self, screen: np.ndarray) -> Optional[StoryAction]:
        """②③ 段的地图导航：找目标节点 → 点它 → 等走路结束 → 点「准备战斗」。

        三条规矩（全部来自 2026-11-01 的帧证据）：
        1. **「准备战斗」是常显按钮**（角色永远站在某个节点上），它指向的是
           「当前站的节点」⇒ 点了目标节点、角色还在走路时点它 = 进错关卡。
           必须等画面稳定（`_map_settled`，连续 2 帧地图内容区几乎不变）再点。
        2. **目标节点可能不在视野内**（相机跟角色走；默认视角下 goblin 大半被
           顶部 HUD 挡住）⇒ 找不到就按 `_PAN_SWEEPS` 平移视角扫寻，有界重试，
           找不到大不了原地等状态超时兜底，绝不瞎点。
        3. 点节点这一下走**推进型的开放口径**（``advance_any``，2026-11-28 订正）：
           同一个双击，角色站在节点上会直接弹「选择难度」，站在远处只瞬移、仍留在
           关卡地图，模拟器卡不卡还会改变结果。所以不列落点名单 —— 只要认得出当前
           是哪一页就算这一步结束（留在原页也算，那是「还没进关」的正常中间态）。
           固定名单的代价已经实测过：判不过的那一拍，主循环会把已经算好的下一步动作
           （``elif last_transition_action`` 分支）置空丢掉，最后干等到超时。
           ⚠️ ``confirmed_page`` 为空（一页都没认出来）仍然不算完成。
        """

        if self._node_clicked:
            settled = self._map_settled(screen)
            if not settled:
                return None
            prep = self._locate(screen, "prepare_battle_map")
            if prep is None:
                return None
            self._node_clicked = False
            self._pan_attempts = 0
            return self._action(
                "enter_selected_node",
                prep.center,
                source_page="关卡地图",
                target_pages=("助手选择", "队伍准备", "选择难度"),
                reason="角色已走到目标节点且画面稳定：点「准备战斗」进出场流程",
                target_states=(StoryState.TEAM, StoryState.STAGE),
            )
        target_name = _NODE_TEMPLATES[self._segment]
        hit = self._locate(screen, target_name)
        if hit is not None:
            self._node_clicked = True
            self._pan_attempts = 0
            self._settle_streak = 0
            # ⚠️ 必须存副本：若取图层复用缓冲区，存引用会让「上一帧」跟着变，
            # 稳定判定永远为真 ⇒ 走路中途就点「准备战斗」→ 进错节点。
            self._prev_screen = screen.copy()
            return self._action(
                f"pick_node_{target_name}",
                hit.center,
                source_page="关卡地图",
                # ⚠️ 落点**不列名单**，走推进型的开放口径（`advance_any`）。
                # 同一个双击节点，游戏有两种结果，取决于角色站没站在节点上、机器卡不卡：
                #   * 站在节点上 ⇒ 直接弹「选择难度」，跳过「准备战斗」；
                #   * 离节点有距离 ⇒ 只瞬移过去，画面仍是关卡地图，等下一步点「准备战斗」。
                # 2026-11-28 07:15 实跑是前一种：名单只写「关卡地图」，转场永远验收不过，
                # 下一拍算好的「选中级」被主循环丢掉，45 秒后报「没推进」。
                # 列名单治不了这个：换个模拟器、换期地图，落点又会变成没列进去的那一页。
                target_pages=("关卡地图",),
                advance_any=True,
                reason=f"已定位{_SEG_LABELS[self._segment]}节点图标，点击让角色走过去",
                target_states=(StoryState.STAGE,),
            )
        # 没找到：有界平移扫寻。动作名带上次数 —— 同名动作会被主循环判「转场未完成
        # 且还在来源页」而**重发**，那会原地反复拖动；不同名才能逐次推进。
        self._pan_attempts += 1
        if self._pan_attempts > _PAN_LIMIT:
            return None
        delta = _PAN_SWEEPS[(self._pan_attempts - 1) % len(_PAN_SWEEPS)]
        end = _pan_endpoint(delta)
        return self._action(
            f"pan_map_{self._pan_attempts}",
            end,
            source_page="关卡地图",
            target_pages=("关卡地图",),
            reason=(
                f"目标节点不在视野内，平移视角扫寻（第 {self._pan_attempts}/{_PAN_LIMIT} 次，"
                f"拖动增量 {delta}）"
            ),
            target_states=(StoryState.STAGE,),
        )

    def _map_settled(self, screen: np.ndarray) -> bool:
        """走路结束判定：地图中部内容区连续 ``_SETTLE_STREAK_NEED`` 帧几乎不变。

        比对区域刻意避开固定 UI（顶栏/底栏/右侧任务栏）——那些永远不变、比对它们
        等于自欺。容忍度 1/10：角色待机动画、旗帜飘动约占区域像素的一成以下；
        走路时相机移动会让内容区大面积变化，轻松越过。⒊ 阈值是真跑要盯的第一个
        旋钮（过松 = 还在走就点准备战斗 → 进错节点；过紧 = 待机动画被判成走路 → 干等）。
        """

        prev = self._prev_screen
        self._prev_screen = screen.copy()
        if prev is None or prev.shape != screen.shape:
            self._settle_streak = 0
            return False
        x, y, width, height = _SETTLE_REGION
        diff = cv2.absdiff(screen[y : y + height, x : x + width], prev[y : y + height, x : x + width])
        changed = int((diff.max(axis=2) > 24).sum())
        if changed <= _SETTLE_CHANGED_MAX:
            self._settle_streak += 1
        else:
            self._settle_streak = 0
        return self._settle_streak >= _SETTLE_STREAK_NEED

    def _ui_settled(self, screen: np.ndarray) -> bool:
        """通用「画面稳定」判定：中部内容区连续两帧几乎不变（算法同 `_map_settled`）。

        与地图那套用**独立**的上一帧/计数：地图的账本在走路时被反复清零，
        混用会让两条判据互相打断。

        为什么需要它：进 BOSS「选择辅助英雄」页是慢转场，页面从侧面滑入；
        上一版在动画当中就点了左下角「变更」，点到还没就位的按钮 ⇒ 落到「助手选择」⇒
        45 秒转场超时（2026-11-12 21:52 实跑）。「等画面不动了再点」比任何固定延迟都准。
        """

        prev = self._ui_prev_screen
        self._ui_prev_screen = screen.copy()
        if prev is None or prev.shape != screen.shape:
            self._ui_settle_streak = 0
            return False
        x, y, width, height = _SETTLE_REGION
        diff = cv2.absdiff(
            screen[y : y + height, x : x + width], prev[y : y + height, x : x + width]
        )
        changed = int((diff.max(axis=2) > 24).sum())
        if changed <= _SETTLE_CHANGED_MAX:
            self._ui_settle_streak += 1
        else:
            self._ui_settle_streak = 0
        return self._ui_settle_streak >= _SETTLE_STREAK_NEED

    def preview(self, screen: np.ndarray):
        """观察一帧但不留下痕迹（含本路线自己的账本）。"""

        # ⚠️ `_boss_advances` 必须一起还原（2026-11-12 实跑实锤）：它由 `_side_decision`
        # 的「下一个难度」分支自增，而这里每帧都会空跑一次 `next_action` —— 不还原就会
        # 几帧内从 0 漂到 2（实测同一帧连喂 5 次就到顶），把①段场景页误判成
        # 「地狱级场景页 → 重新进行」。超时日志里那句「当前已确认页面=地狱级场景页」
        # 就是这么来的，并不是真的站在地狱级。
        saved = (
            self._arrow_misses,
            self._boss_advances,
            self._ui_settle_streak,
            self._ui_prev_screen,
            self._in_outpost,
            self._segment,
            self._leaving,
            self._boss_done,
            self._outpost_done,
            self._final_leave,
            self._node_clicked,
            self._pan_attempts,
            self._boss_entered,
            self._boss_row_clicked,
            self._settle_streak,
            self._prev_screen,
            # 跨小地图这一组也必须一起回滚：预览每帧会空跑一遍 `next_action`，
            # 不回滚就会「没点也算跨过」，`_submap_jumps` 几帧内顶到上限。
            self._pending_submap,
            self._submap_from_grid,
            self._submap_wait_reload,
            self._submap_wait_frames,
            self._submap_jumps,
            self._submap_arrived,
            self._submap_arrive_frames,
            self._submap_reclicked,
            self._submap_check_frames,
            self._recheck_segment,
            self._recheck_frames,
        )
        try:
            return super().preview(screen)
        finally:
            (
                self._arrow_misses,
                self._boss_advances,
                self._ui_settle_streak,
                self._ui_prev_screen,
                self._in_outpost,
                self._segment,
                self._leaving,
                self._boss_done,
                self._outpost_done,
                self._final_leave,
                self._node_clicked,
                self._pan_attempts,
                self._boss_entered,
                self._boss_row_clicked,
                self._settle_streak,
                self._prev_screen,
                self._pending_submap,
                self._submap_from_grid,
                self._submap_wait_reload,
                self._submap_wait_frames,
                self._submap_jumps,
                self._submap_arrived,
                self._submap_arrive_frames,
                self._submap_reclicked,
                self._submap_check_frames,
                self._recheck_segment,
                self._recheck_frames,
            ) = saved


# ── 开局接力 ────────────────────────────────────────────────────────────────
#
# 顺序**不能改**，两条硬约束：
#   ① 完成故事弹窗是模态遮罩，压在被它盖住的结算页上（实测 results_confirm 从
#      0.9786 掉到 0.4857）⇒ 必须最先判，否则整页都认不准。
#   ② `replay`（场景页）必须排在 `battle_scene_visible` 之前 —— 那一页的白色结构
#      会撞上战斗画面判据（实测 `True`），排后面就会被当成「局内」交给战斗监督，
#      一路磨到绝对超时。见模块头「开局接力」。
#
# 不放进来的：`通关提示` / `奖励结算` / `额外奖励` / `下一关入口` —— 它们由主线动作
# 处理，而主线动作的落点白名单写的是主线的下一页，接上去只会把「落点对不上」搬进接力。
#
# 2026-11-06 补「期次主页」：PC 上「快速入场」多出这一层中间页。两颗标签是**两个
# 独立的原子**，都落在同一页/同一状态 —— 任一命中都能接上（跨期换皮时的冗余）。
# 排在本来就该在它前面的弹窗/场景/地图/Episode详情之后、支线故事 hub 之前：
# 这页与那 12 个锚点互斥（12:59 真机帧上全 None），顺序只为读起来跟导航链一致。
_SIDE_RESUME_ORDER: tuple[tuple[str, StoryState, str], ...] = (
    ("complete_popup", StoryState.WAIT_RESULTS, "完成故事"),
    ("replay", StoryState.STAGE, "场景页"),
    ("battle_clear", StoryState.WAIT_RESULTS, "通关结算"),
    ("story_clear", StoryState.WAIT_RESULTS, "通关结算"),
    ("map_panel", StoryState.STAGE, "关卡地图"),
    ("adventure", StoryState.STAGE, "Episode详情"),
    ("event_home_reward", StoryState.STAGE, "期次主页"),
    ("event_home_pv", StoryState.STAGE, "期次主页"),
    ("quick_entry", StoryState.STAGE, "支线故事"),
    ("start_mission", StoryState.TEAM, "队伍准备"),
    ("select_team", StoryState.TEAM, "助手选择"),
    ("skip_confirm", StoryState.WAIT_SKIP_CONFIRM, "跳过确认"),
    ("skip", StoryState.ACTIVE, "剧情播放"),
    ("results_confirm", StoryState.WAIT_RESULTS, "结算确认"),
)


# ── 支线刷新倒计时（OCR，2026-11-12 用户要求）──────────────────────────────
# Episode 详情页左下角：闹钟+感叹号图标，右边两行字
#   「距可开启其他支线故事」
#   「剩余 13天 12小时」
# 普通支线每两周刷新一次，刷新要用户手动换期 ⇒ 每天跑完给他留个倒计时。
# 实测（`_live_3_episode.png`）：裁剪 (40,1020)-(520,1110) 放大 2 倍，
# rapidocr 读成 '剩余 13天 12小时'，置信度 0.81，耗时约 1.1 秒。
_COUNTDOWN_REGION = (40, 1020, 480, 90)
# 剩余不足一天时游戏把「N小时」换成「N分」（2026-11-29 10:12 实拍「剩余 11天 51分」）。
# 单位必须跟着读数走：分钟折成小时就是假读数。
_COUNTDOWN_PATTERN = re.compile(r"剩余\s*(\d+)\s*天\s*(\d+)\s*(小时|分)")
_OCR_ENGINE: Any = None


def _ocr_engine() -> Any:
    """懒加载 OCR 引擎（首次约 1~2 秒建模型；之后复用同一个实例）。

    `rapidocr-onnxruntime` 是运行依赖；导入失败返回 None，
    调用方按"这次读不到"处理，不伪造倒计时。
    """

    if _OCR_ENGINE is not None:
        return _OCR_ENGINE
    return get_ocr_engine()


def read_period_countdown(screen: np.ndarray) -> Optional[dict[str, Any]]:
    """从 Episode 详情页左下角读出普通支线的刷新倒计时。

    返回 ``{"days": 13, "hours": 12, "raw": "剩余 13天 12小时"}``；剩余不足一天时
    游戏写「N分」，返回 ``{"days": 11, "minutes": 51, "raw": "剩余 11天 51分"}``。
    读不到（没装 OCR / 不在这一页 / 文字换了）返回 ``None`` —— **绝不猜**。
    """

    engine = _ocr_engine()
    if engine is None:
        return None
    x, y, width, height = _COUNTDOWN_REGION
    crop = screen[y : y + height, x : x + width]
    if crop.size == 0:
        return None
    # 放大两倍再喂 OCR：这一行字在 1982x1132 画布上只有 ~24px 高，原尺寸召回率低。
    crop = cv2.resize(crop, (width * 2, height * 2), interpolation=cv2.INTER_CUBIC)
    try:
        result, _elapse = run_ocr(engine, crop)
    except Exception:  # noqa: BLE001 - OCR 内部错误不该把整条路线打挂
        return None
    for item in result or []:
        text = str(item[1])
        match = _COUNTDOWN_PATTERN.search(text)
        if match is not None:
            payload: dict[str, Any] = {
                "days": int(match.group(1)),
                "raw": text.strip(),
            }
            unit = "hours" if match.group(3) == "小时" else "minutes"
            payload[unit] = int(match.group(2))
            return payload
    return None


def detect_resume_point(
    machine: SideStoryStateMachine, screen: np.ndarray
) -> Optional[ResumePoint]:
    """开局接力：认出用户停在支线的一环里的哪一页。

    认不出返回 ``None`` ⇒ 调用方照旧「回大厅 → 从支线故事页重新导航」
    （失败关闭，与加接力之前完全一致）。

    接力用的一帧**没有运行期上下文**，所以这里只认页面上真有专属锚点的页；
    落点状态按 `_SIDE_RESUME_ORDER` 逐条写好，理由见模块头。

    **落在地图页时要顺手拨段落**（2026-11-12 用户要求）：接力的 `_segment` 默认是
    ①普通段，可用户往往停在「据点都打完、只剩 BOSS」的收尾期 —— 不拨就是回地图后
    从②摩罗戈拉重新点一遍。判据用地图上的「入场限制 0/1」气泡数，见
    `_segment_from_map`（认不出就不跳段）。
    """

    for name, state, label in _SIDE_RESUME_ORDER:
        if machine._locate(screen, name) is not None:
            if name == "map_panel":
                machine._segment = machine._segment_from_map(screen)
            return ResumePoint(label, state)
    # ⚠️ 局内**排在最后**：本路线有页面会被这条判成局内（见模块头），
    # 前面十四个锚点先认完，剩下还像战斗的才当「用户停在战斗里」交给战斗监督。
    if battle_scene_visible(screen):
        return ResumePoint("战斗中", StoryState.WAIT_BATTLE)
    return None


class SideStoryRunner(StoryRunner):
    """支线故事 Runner：主循环协议与主线完全相同，只换名字与超时额度。

    ⚠️ 刻意**不重写** ``run`` / ``_stable_next_action`` / ``_execute_transition`` ——
    转场契约的强制开关（``_REQUIRE_TRANSITION_CONTRACT``）读取点就在基类那几段里，
    重写等于把「点了之后回头看」这道门绕过去。本路线打开这个开关，所以每个动作
    都必须带 ``source_page`` + ``target_pages``（``SideStoryStateMachine`` 里那条
    ``super().next_action`` 返回的主线动作本来就带）。
    """

    _MODE_LABEL = "支线故事"
    _REQUIRE_TRANSITION_CONTRACT = True
    # 「认得出这一页、这一帧没有动作」的说明日志间隔。场景页空转一轮约 20 秒，
    # 5 秒一条正好能看到进度，又不至于把日志刷满。
    _IDLE_NOTE_SECONDS = 5.0
    _TIMEOUT_SECONDS = {
        StoryState.STAGE: 60,          # 关卡地图要等角色跑动/转场
        StoryState.TEAM: 45,
        StoryState.WAIT_SKIP_CONFIRM: 45,
        StoryState.STORY_CUTSCENE: 180,
        StoryState.WAIT_BATTLE: 60,
        StoryState.ACTIVE: 120,
        StoryState.WAIT_RESULTS: 45,
        StoryState.WAIT_COMPLETE: 45,
        StoryState.WAIT_NEXT_STAGE: 60,
    }

    def _perform_action(self, action: Any) -> None:
        """把动作发出去（平移、节点双击这两个特殊通道都在这里换发）。

        * ``pan_map_*`` 走 ``runtime.swipe``（主循环没有滑动通道）。动作字段里
          ``point`` 装的是**滑动终点**（起点 = ``_PAN_START``），这与基类
          「point = 点击点」的约定不同，所以**必须**在这里拦下换发 —— 否则视角平移
          会被当成「在终点点一下」（2026-10-07 社区点赞三遍全废就是这一类错）。
        * ``pick_node_*`` 连点**两下**（2026-11-12 用户要求）：游戏里双击节点 =
          角色瞬间移动过去，人类也是这么点的；单点要等角色一路走过去，慢一大截。
        """

        if action.name.startswith("pan_map_"):
            self.runtime.swipe(
                _PAN_START, action.point, _PAN_DURATION_MS, action.name
            )
            return
        if action.name.startswith("pick_node_"):
            self.runtime.click(action.point, action.name)
            self.sleep(_NODE_DOUBLE_TAP_GAP_SECONDS)
            self.runtime.click(action.point, f"{action.name}_2")
            return
        super()._perform_action(action)

    def __init__(
        self,
        machine: SideStoryStateMachine,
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
            battle_supervisor=battle_supervisor,
            stamina_enabled=stamina_enabled,
            stamina_limit=stamina_limit,
        )
        # 「认得出这一页、这一帧没有动作」的说明日志上次写出的时刻（见
        # ``_log_idle_wait``）。初值取负无穷，保证第一次等待立刻就写一条。
        self._idle_note_at = float("-inf")
        if battle_supervisor is None:
            # 只换掉名字：兵线/自理逻辑原样用主线的，只是日志与诊断目录该按本路线落。
            # ⚠️ 复用 ``self.recovery_gate`` 与 ``self.now``，**不要**在这里再造一个
            # ``RecoveryGate()`` —— 两个 gate 会让「自救预算」按两本账各记一遍。
            self.battle_supervisor = BattleSupervisor(
                runtime,
                self.recovery_gate,
                BattleConfig(mode="side_story", mode_label="支线故事"),
                now=self.now,
                sleep=sleep,
            )

    def _log_idle_wait(self, screen: Any, state_started: float) -> None:
        """场景页等箭头这段空转，每 5 秒写一条「在等什么」。

        ⚠️ 只在状态机自己说得清的时候写（``wait_note()`` 非空）。说不清就不写 ——
        日志里塞满「等待中」比不写更糟，读的人会以为程序在干活。
        """

        note = getattr(self.machine, "wait_note", None)
        text = note() if callable(note) else ""
        if not text:
            return
        current = self.now()
        if current - self._idle_note_at < self._IDLE_NOTE_SECONDS:
            return
        self._idle_note_at = current
        self.runtime.log(
            f"模式={self._MODE_LABEL} 当前页面=下一关入口 "
            f"状态=认得出这一页，这一帧没有动作 原因={text} "
            f"已等={current - state_started:.0f}秒"
        )

    def _log_cycle_completed(self) -> None:
        self.runtime.log(
            f"模式=支线故事 状态=完成一轮 累计通关="
            f"{self.machine.completed_cycles}关"
        )

    def _log_state_timeout(self, state: StoryState, elapsed: float, diagnostic) -> None:
        self.runtime.log(
            f"模式=支线故事 页面={state_label(state)} "
            f"状态=超时无进展 已耗时={elapsed:.1f}秒 诊断={diagnostic}"
        )

    def _log_settled_timeout(self, state: StoryState, diagnostic) -> None:
        self.runtime.log(
            f"模式=支线故事 页面={state_label(state)} "
            f"状态=等待超时无进展 诊断={diagnostic}"
        )


def build_side_story_machine(
    template_dir: Path,
    state: str = StoryState.STAGE.value,
    *,
    countdown_only: bool = False,
) -> SideStoryStateMachine:
    """装配入口：``template_dir`` 是 ``templates/side_story``。

    ``countdown_only=True`` 装上「只读巡检」那一支（见 ``_countdown_decision``）：
    只走到 Episode 详情页读数，一步战斗都不打。
    """

    return SideStoryStateMachine(
        build_side_story_templates(template_dir),
        initial_state=StoryState(state),
        countdown_only=countdown_only,
    )


# 供 ``modes.ModeSpec`` 与测试引用，避免两边各写一遍取值。
MODE_LABEL = "支线故事"
DEFAULT_STATE = StoryState.STAGE.value
