# 远征

[任务总览](../flowcharts/README.md) · [现状速查](../STATUS.md) · [使用手册](../USER_GUIDE.md)

## 一、游戏逻辑

<a id="这条路线在游戏里干什么"></a>
### 功能简介

使用自己的通缉传单开启远征，战斗后按结果处理招募。

<a id="页面链路"></a>
### 业务流程图

![业务流程图](../flowcharts/assets/expedition.svg)

[放大查看](../flowcharts/assets/expedition.svg)

<details>
<summary>Mermaid 源码（维护用）</summary>

```mermaid
%%{init: {"flowchart": {"curve": "stepAfter", "htmlLabels": false, "nodeSpacing": 24, "rankSpacing": 34}}}%%
flowchart TD
    A[["经赛季菜单进入远征"]] --> B["① 查看自己的通缉传单"]
    B --> C{"有可用传单?"}
    C -->|无| Z[["返回大厅"]]
    C -->|有| D["选择可开启的远征"]
    D --> E["核对阶段并选择难度"]
    E -->|选中且标签一致| F["准备战斗"]
    E -->|证据冲突或未知| X(["保留弹窗，停止本条"])
    F --> G{"需要选择队伍？"}
    G -->|是| H["使用现有队伍开战"]
    G -->|否| I[["自动战斗流程"]]
    H --> I
    I --> J["确认战斗结果"]
    J --> K{"远征已胜利？"}
    K -->|是| L["确认胜利结算"]
    K -->|可公开招募| M["公开招募并确认"]
    L --> N["回到远征主页"]
    M --> N
    N --> O{"达到设定次数？"}
    O -->|否| R18(["返回 ①"])
    O -->|是| Z
    Z --> P(["结束"])
```

</details>

公共流程引用：[自动战斗流程](../flowcharts/common.md#战斗监督) / [返回大厅](../flowcharts/common.md#返回大厅)。

### 业务规则

- **入口**：从大厅进入战斗菜单，切至赛季页后进入远征队，见[赛季路线入口](../flowcharts/common.md#赛季路线入口)。
- 选择第一张可出发的传单，阶段从三到一确定最高可用目标，高阶明确锁定才回退，高阶未知或证据冲突则停在弹窗并结束本条；后续任务须经过公共段间大厅检查。只有目标槽已选、阶段标签一致且确认按钮启用时才提交，使用现有队伍。若为快速战斗，先切换到普通战斗，已进入战斗则直接接手。战斗结束后已胜利则确认结算；未完成且允许公开招募时发起招募。按次数或传单耗尽结束。

平台支持、接力范围和验收状态见[现状速查](../STATUS.md)；具体问题见[GitHub Issues](https://github.com/Kangkangnice/epic7-arky-assistant/issues)。

## 二、技术开发

<a id="判据为什么这么设计"></a>
### 页面识别与执行契约

- 赛季菜单的「远征队」卡使用独立导航锚点，原样未命中时配合限区文字佐证。进入传单列表后，前景标题可以验收弹窗已打开。按钮需在卡片区独立定位，原样未命中时复用公共文字佐证，搜索区排除「所有远征队出发」。专有空态模板或前景标题加「未持有通缉传单」文案确认空列表。缺失必需模板必须报错。远征没有普通 FAILED 重打分支，伤害结算同类处理。
- 自动关闭图标使用与主线相同的素材、掩膜和判定区域。自动布局成立时，即使图标外形相似也不提供自动开关点击点。
- 远征路线与证据统一按 1920×1080 原图坐标域读取，证据 REGIONS、固定动作点与自动切换判定均直读原图，动作点即原图物理点，`ExpeditionStateMachine` 不再提供 `content_pixels` 双路径。已进入战斗及手动布局成立才允许切回自动；自动关图标不能单独授权。离线回放覆盖从活动页切到赛季后进入远征、无传单退出，以及局内转自动一次、结算和回大厅。首领阶段用实拍单帧核对，未验证从每个首领入场到招募的完整连续流程。
- 赛季页面只用稳定骨架判定，远征队卡片仅作为点击目标。快速战斗切换以 QUICK 消失且普通开战可见、或已进入局内为目标证据；切换不是开战，不授予确认权限。共享战斗监督按目标落点移交，不以动作名判进入；局内自动开关由监督独占。普通/赛季标签区分仍有待验证项。
- `home` 使用公共文字类补偿。`poster_embark` 在前景传单列表内复用卡片候选的限区文字和按钮亮态，同名文字按卡片各自确认。难度弹窗出现时阻断底层卡片。开战按钮仍保留独立的原有判据，防止透过开战确认弹窗点到已变暗的按钮。

<a id="危险边界"></a>
### 安全约束

- 出发消耗传单；明确无传单正常结束，不等待不存在的按钮。阶段弹窗要求「前景标题 + 确认控件」同时成立；只有亮红「可用」槽位能授权选择，已选槽位还要与「阶段:N」标签相符才发确认。锁定、未知或证据冲突时停在弹窗说明原因，不盲点、不猜阶段。

遵循[路线通用契约](../ROUTE_CONTRACT.md)、[页面转场契约](../TRANSITION_CONTRACTS.md)、[工程安全矩阵](../SAFETY_MATRIX.md)；识别证据不足须按当前契约处理，不以点击代替业务结果。

<a id="现行事实不写数字链机器产出"></a>
<a id="已知缺口"></a>
### 验收证据

正常招募、连续远征及赛季页区分待目标候选复验。

### 源码与回归

[games/epic7/evidence/expedition.py](../../games/epic7/evidence/expedition.py) · [games/epic7/expedition.py](../../games/epic7/expedition.py) · [games/epic7/navigation.py](../../games/epic7/navigation.py) · [tests/test_epic7_expedition.py](../../tests/test_epic7_expedition.py) · [tests/test_expedition_evidence.py](../../tests/test_expedition_evidence.py) · [tests/test_expedition_resume.py](../../tests/test_expedition_resume.py) · [tests/test_expedition_runner.py](../../tests/test_expedition_runner.py) · [tests/test_navigation.py](../../tests/test_navigation.py)
