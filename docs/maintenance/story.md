# 主线

[任务总览](../flowcharts/README.md) · [现状速查](../STATUS.md) · [使用手册](../USER_GUIDE.md)

## 一、游戏逻辑

<a id="这条路线在游戏里干什么"></a>
### 功能简介

自动推进主线剧情和关卡，使用玩家预设队伍。

<a id="页面链路"></a>
### 业务流程图

![业务流程图](../flowcharts/assets/story.svg)

[放大查看](../flowcharts/assets/story.svg)

<details>
<summary>Mermaid 源码（维护用）</summary>

```mermaid
%%{init: {"flowchart": {"curve": "stepAfter", "htmlLabels": false, "nodeSpacing": 24, "rankSpacing": 34}}}%%
flowchart TD
    A(["进入主线"]) --> B{"① 当前可执行进度？"}
    B -->|剧情| C["推进剧情"]
    B -->|战斗| D["② 准备战斗，按需配置队伍"]
    B -->|未识别下一步| X(["等待识别，超时停止"])
    D -->|配置失败| X
    D --> E{"出现体力补充弹窗？"}
    E -->|是| F[["资源补充流程"]]
    F -->|可继续| R6(["返回 ②"])
    F -->|不再补充| Z["停止推进"]
    E -->|否| G["开始普通战斗"]
    G --> H[["自动战斗流程"]]
    H --> I{"战斗失败？"}
    I -->|是| Z
    I -->|否| J["战斗结算及领取奖励"]
    C --> K["继续下一关或剧情"]
    J --> K
    K --> L{"达到保护轮次上限？"}
    L -->|否| R15(["返回 ①"])
    L -->|是| Z
    Z --> M[["返回大厅"]]
    M --> N(["结束"])
```

</details>

公共流程引用：[自动战斗流程](../flowcharts/common.md#战斗监督) / [资源补充流程](../flowcharts/common.md#生命之叶补充) / [返回大厅](../flowcharts/common.md#返回大厅)。

### 业务规则

- **推进范围**：从大厅进入主线，观看或跳过剧情，处理关卡、结算和奖励后向下一关推进，不重打旧关。结算确认可能落到带「离开 / 大厅 / 重新进行」的主线场景页，此时只点「离开」回到关卡入口，绝不点「重新进行」。当前默认999轮为保护上限而非游戏业务目标；尚无独立已确认全部主线通关的终点判据，后续画面无法识别按识别异常处理。
- **队伍配置**：以已有队伍为基础，开战前按空位证据尝试补人；满足配置放行条件后继续。已确认滚动无变化且仍有空位时拒绝开战。补人完整跨端实机证据尚不完整。
- **接力**：已识别的关卡、队伍、局内、结算或奖励页面可接续，接手已有战斗不重新开战。
- 体力不足时按设置使用资源补充流程；不能补充或战斗失败时停止推进并按收尾规则返回大厅。

平台支持、接力范围和验收状态见[现状速查](../STATUS.md)；具体问题见[GitHub Issues](https://github.com/Kangkangnice/epic7-arky-assistant/issues)。

## 二、技术开发

<a id="判据为什么这么设计"></a>
### 页面识别与执行契约

- 跳过剧情的出口是离开来源页且状态机能计算下一步；其余动作仍需明确目标声明。主线不提供 retry_stage 重打旧关动作：结算确认的合法目标包含主线场景页，该页以右下「重新进行」与左下「离开」同时成立确认，只点离开回到关卡入口，不点重新进行，转场目标覆盖关卡入口 / 剧情关卡入口 / 下一关入口，点离场后才计完成一轮。双端复用月塔 FAILED 白掩膜判据，监督、接力及状态机共用；识别到战败只允许停止，不允许重打。
- 主线自动开关和远征共用白色字形读取，亮灰和深色背景使用同一白掩膜。诊断和运行都要求单一候选，战斗布局决定是否提供点击坐标。
- 白掩膜识别准备战斗、观看、跳过和战斗指南等；PC 差异按共享视觉规则验收，禁止低通损失颜色排他性。行动力购买搜索框覆盖三按钮布局。
- 队伍页的开战按钮有三种长相（橙底进行任务、绿底战斗开始、编队绿底进行任务），共用同一阈值；原样未命中时在按钮区精确核对「进行任务」或「战斗开始」，避免误认关卡入口的「准备战斗」。战斗指南弹窗在场时，底层按钮不能作为开战或开局接力的依据；弹窗身份由标题「战斗指南」判定，PC 上原样不过阈时走限区文字佐证，与点「不再显示」共用同一判据。
- 全局通知和遮罩先由守卫处理。网络重连补充分支同时验证报错正文与「点击重试」前景按钮。解锁缘分验证标题和 OK，跳过教学验证文字和右上角叉号，再点各自的前景控件。正常结算不落全屏帧。
- 队伍配置使用紫加号、黄圈及队伍列表指纹：优先处理紫加号；无黄圈或达到有界询问、补人上限等放行条件后继续开战。换英雄须确认列表指纹改变；到列表底部仍有黄圈时停止。满员样本双端动作一致，空位补人分支缺实际双端帧。

<a id="危险边界"></a>
### 安全约束

- 仅实际 start_mission 开战输入授予本轮开战确认权限，切换快速战斗、跳过、战斗指南及接手已有战斗均不授权；战前业务回退后由监督器实际执行 start_mission 时重新授权。
- 自动战斗监督冻结体力弹窗下的背景点击；不连点开战，计数同屏仅一次。两端战斗布局优先，自动关闭图标只补足布局未知时的证据；只在手动状态提供开关坐标，页面名统一为「战斗中」。PC 编队仍待实机验证，不据此开放未验证的补人逻辑。未确认章节终点不得宣称成功。

遵循[路线通用契约](../ROUTE_CONTRACT.md)、[页面转场契约](../TRANSITION_CONTRACTS.md)、[工程安全矩阵](../SAFETY_MATRIX.md)；识别证据不足须按当前契约处理，不以点击代替业务结果。

<a id="现行事实不写数字链机器产出"></a>
<a id="已知缺口"></a>
### 验收证据

章节终点、全局通知变体与当前候选多轮闭环待复验。编队绿底进行任务一档原先没有模板，模拟器靠白掩膜勉强过阈；现已补共享模板（取自模拟器帧，PC 侧只做了离线复核），须实机复验两端。战斗指南标题登记限区文字后，PC 上「弹窗在场不得用底层开战按钮」的保护同样只做过离线复核，须实机复验。

### 源码与回归

[core/pc_window.py](../../core/pc_window.py) · [games/epic7/evidence/story.py](../../games/epic7/evidence/story.py) · [games/epic7/global_popups.py](../../games/epic7/global_popups.py) · [games/epic7/global_popups_pc.py](../../games/epic7/global_popups_pc.py) · [games/epic7/story.py](../../games/epic7/story.py) · [games/epic7/template_paths.py](../../games/epic7/template_paths.py) · [tests/test_epic7_story.py](../../tests/test_epic7_story.py) · [tests/test_global_popups.py](../../tests/test_global_popups.py) · [tests/test_story_cutscene.py](../../tests/test_story_cutscene.py) · [tests/test_story_evidence.py](../../tests/test_story_evidence.py) · [tests/test_story_resume.py](../../tests/test_story_resume.py) · [tests/test_story_runner.py](../../tests/test_story_runner.py) · [tests/test_story_team_configure.py](../../tests/test_story_team_configure.py)
