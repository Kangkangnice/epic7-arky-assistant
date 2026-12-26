# 支线故事

[任务总览](../flowcharts/README.md) · [现状速查](../STATUS.md) · [使用手册](../USER_GUIDE.md)

## 一、游戏逻辑

<a id="这条路线在游戏里干什么"></a>
### 功能简介

连续推进普通支线故事，完成普通关卡、两个据点和 BOSS。

<a id="页面链路"></a>
### 业务流程图

![业务流程图](../flowcharts/assets/side_story.svg)

[放大查看](../flowcharts/assets/side_story.svg)

<details>
<summary>Mermaid 源码（维护用）</summary>

```mermaid
%%{init: {"flowchart": {"curve": "stepAfter", "htmlLabels": false, "nodeSpacing": 24, "rankSpacing": 34}}}%%
flowchart TD
    A[["进入普通支线及冒险地图"]] --> B["确认关卡地图"]
    B --> C["① 挑战普通关卡"]
    C --> D[["战斗及资源补充"]]
    D -->|无法补充或战斗失败| R
    D -->|完成| E["战斗结算并查看下一关"]
    E -->|有下一关| R5(["返回 ①"])
    E -->|无下一关| F["返回关卡地图"]
    F --> G{"有通往下一张地图的传送门？"}
    G -->|是| H["进入下一张小地图"]
    H --> R9(["返回 ①"])
    G -->|否| I["② 查看据点挑战进度"]
    I -->|0处次数用完| J["摩罗戈拉据点"]
    I -->|1处次数用完| K["哥布林据点"]
    J --> L[["战斗及资源补充"]]
    K --> L
    L -->|无法补充或战斗失败| R
    L -->|完成| M["返回关卡地图"]
    M --> R16(["返回 ②"])
    I -->|至少2处次数用完| N["③ 挑战BOSS各难度"]
    N --> O[["战斗及资源补充"]]
    O -->|无法补充或战斗失败| R
    O -->|完成| P{"还有下一难度<br/>或挑战次数?"}
    P -->|是| R20(["返回 ③"])
    P -->|否| Q["退出BOSS关卡"]
    Q --> R[["返回大厅"]]
    R --> S(["结束"])
```

</details>

#### 普通支线进入流程

![普通支线进入流程](../flowcharts/assets/side_story-2.svg)

[放大查看](../flowcharts/assets/side_story-2.svg)

<details>
<summary>Mermaid 源码（维护用）</summary>

```mermaid
%%{init: {"flowchart": {"curve": "stepAfter", "htmlLabels": false, "nodeSpacing": 24, "rankSpacing": 34}}}%%
flowchart TD
    A(["游戏大厅"]) --> B["进入支线故事主页"]
    B --> C{"支线列表入口可识别？"}
    C -->|是| D["打开支线故事列表"]
    D --> E["跳过活动条目，选择普通支线入场"]
    C -->|否且快速入场可识别| F["快速入场"]
    C -->|无法定位| X(["等待识别，超时停止"])
    E --> G{"入场落点？"}
    F --> G
    G -->|期次主页| H["点击故事入口"]
    H --> I{"故事入口落点？"}
    G -->|Episode详情| J["点击冒险"]
    I -->|Episode详情| J
    G -->|关卡地图| K(["确认关卡地图"])
    I -->|关卡地图| K
    J --> K
    G -->|无法确认| X
```

</details>

#### 支线倒计时只读巡检

![支线倒计时只读巡检](../flowcharts/assets/side_story-3.svg)

[放大查看](../flowcharts/assets/side_story-3.svg)

<details>
<summary>Mermaid 源码（维护用）</summary>

```mermaid
%%{init: {"flowchart": {"curve": "stepAfter", "htmlLabels": false, "nodeSpacing": 24, "rankSpacing": 34}}}%%
flowchart TD
    A(["每日收尾巡检"]) --> B{"账号缓存读数仍有效？"}
    B -->|是| Z(["采用缓存结果"])
    B -->|否| C["进入支线主页及普通支线列表"]
    C --> D["选择普通支线入场"]
    D --> E{"当前页面？"}
    E -->|期次主页| F["点击故事入口"]
    F --> G{"Episode详情已确认？"}
    E -->|Episode详情| G
    E -->|关卡地图、战斗或未知| X(["只等不点，超时停止"])
    G -->|否| X
    G -->|是| H{"倒计时证据？"}
    H -->|期次已结束| I["登记已结束"]
    H -->|成功读取原文| J["登记倒计时"]
    H -->|暂无法读取| X
    I --> K[["返回大厅"]]
    J --> K
    K --> L(["本次巡检结束"])
```

</details>

公共流程引用：[自动战斗流程](../flowcharts/common.md#战斗监督) / [资源补充流程](../flowcharts/common.md#生命之叶补充) / [返回大厅](../flowcharts/common.md#返回大厅)。

### 业务规则

- **入口**：优先从支线故事标签进入列表，跳过带剩余天数的活动条目，选择普通支线。标签无法识别且快速入场锚点成立时，正常跑图分支可走快速入场；只读巡检不使用该回退。期次主页需要先点「故事」，Episode详情页点「冒险」，确认关卡地图后推进。
- 顺序为普通关卡→摩罗戈拉→哥布林→BOSS；小地图无下一关时先回地图，若有跨图传送门则继续普通关卡。两个据点均一次性次数，BOSS 按难度逐步挑战至地狱级次数耗尽。整条任务连续执行。
- 根据地图「入场限制 0/1」标记数确定下一段：0个摩罗戈拉、1个哥布林、至少2个 BOSS；无法识别时按0个处理，不能理解为独立核实每处通关。体力不足按资源设置补充，无法继续则按资源限制收尾（各段均适用）。
- 倒计时检查是每日任务收尾的只读功能：从大厅进入期次详情页读取，不进入战斗；正常读完或确认期次已结束分别登记结果，再走路线收尾回大厅；未知详情、地图或战斗页不发战斗动作，等待有界识别。用巡检入口画面确认本轮账号，按该身份查缓存、记读数。距上次有效读数在 0 至 24 小时（不含 24 小时）内时，直接采用缓存，涵盖普通倒计时及到期记录。未识别账号使用独立的旧格式缓存路径。

平台支持、接力范围和验收状态见[现状速查](../STATUS.md)；具体问题见[GitHub Issues](https://github.com/Kangkangnice/epic7-arky-assistant/issues)。

## 二、技术开发

<a id="判据为什么这么设计"></a>
### 页面识别与执行契约

- 普通跑图优先走普通支线列表，标签缺失时有快速入场回退；只读倒计时不使用回退。期次主页须先进入故事；列表只在已标定卡片的底部文字带（原图行心 y=446、716，各±25px）判绿色文字：左下 x=1385–1650 有剩余天数标记则跳过，右下 x=1780–1870 选普通入场文字最大连通块。无普通候选不点击，背景与标题不参与判定；普通跑图与倒计时巡检共用。
- 地图节点以图标动态定位，名字牌不作点击目标；骷髅紧裁、摩罗戈拉多候选。准备战斗必须等地图内容稳定，平移有界且动作名带序号。跨图传送只在离开后的窗口判定且封顶一次，避免回程循环。
- 普通与据点场景视觉相似，靠状态和 entry_exhausted 门控退出；段落不可信先离开回地图重判。BOSS 勾只代表曾打过，地狱级以入场次数耗尽为终点，不能按勾提前停止。
- 场景页「下一关」箭头同时覆盖亮态和暗态。亮青像素不足时，须在原搜索区找到同排、间距符合的箭头形状才前进。普通场景连续缺失两种证据才离开，BOSS 判断是否可以升难度时也使用两种证据。
- 倒计时读取保持游戏原文，详情页到达与读数成功分别确认；未知落地只等并诊断，不重发旧入口坐标。
- 文字类锚点（快速入场、冒险、完成故事、次数耗尽、支线列表标题等）在 PC 上可走类别级兜底，原样优先且阈值不变。`helper_change` 参与「BOSS 首次进场」排他判据，低通会在 Episode 详情页误命中，因此保持原样、不启用兜底。
- 入场段与主线同口径：剧情分多段播放、跳过逐段生效，段间与演出帧里既无战斗 HUD 也无战前按钮。战斗监督启用剧情演出容忍（180 秒），认不出但画面在动继续等，同时不启用「战斗进入未能确认」的绝对上限；只有监督器实际点下 `start_mission` 时才建立开战确认授权。

<a id="危险边界"></a>
### 安全约束

- 准备战斗会消耗体力，地图未稳定、未知节点不盲点。不得跳过据点或把任一段次数耗尽当作整条结束。

遵循[路线通用契约](../ROUTE_CONTRACT.md)、[页面转场契约](../TRANSITION_CONTRACTS.md)、[工程安全矩阵](../SAFETY_MATRIX.md)；识别证据不足须按当前契约处理，不以点击代替业务结果。

<a id="只读巡检支线刷新倒计时"></a>
倒计时只读入口、24 小时间隔和禁止开战确认见 [main.py](../../main.py) 的 `inspect_side_story_countdown`、`_inspect_countdown_with_interval`。读取结果与收尾结果分开，读不到不伪造读数。

<a id="现行事实不写数字链机器产出"></a>
<a id="已知缺口"></a>
### 验收证据

据点接力、跨图、首次难度选中及 PC 倒计时入口的当前候选实机证据尚不完整。长剧情入场的开战口径已与主线同口径，须在同一关连续两轮实机复验。

倒计时巡检的原图候选沿用现有的入场、活动条目排除、倒计时 OCR 和回大厅规则。返回时只接受当前重新确认的详情／结束页面，不复用上一次的读数授权输入。PC 和模拟器配置用实录完成提醒开启的组合回放，不发战斗动作；普通支线已登记独立的显式原图入口，桌面及命令行默认使用原图取图。原图及旧画布决策在归档四关顺序上对照，另回放次数耗尽后回大厅。不是连续实机验证。

### 源码与回归

[games/epic7/side_story.py](../../games/epic7/side_story.py) · [tests/test_epic7_side_story.py](../../tests/test_epic7_side_story.py) · [tests/test_epic7_side_story_boss.py](../../tests/test_epic7_side_story_boss.py) · [tests/test_epic7_side_story_boss_ladder.py](../../tests/test_epic7_side_story_boss_ladder.py) · [tests/test_epic7_side_story_chain.py](../../tests/test_epic7_side_story_chain.py) · [tests/test_epic7_side_story_countdown.py](../../tests/test_epic7_side_story_countdown.py) · [tests/test_epic7_side_story_outpost.py](../../tests/test_epic7_side_story_outpost.py) · [tests/test_epic7_side_story_resume.py](../../tests/test_epic7_side_story_resume.py) · [tests/test_epic7_side_story_submap.py](../../tests/test_epic7_side_story_submap.py)
