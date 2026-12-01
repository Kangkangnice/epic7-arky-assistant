# 社区签到（国服）

[任务总览](../flowcharts/README.md) · [现状速查](../STATUS.md) · [使用手册](../USER_GUIDE.md)

## 一、游戏逻辑

<a id="这条路线在游戏里干什么"></a>
### 功能简介

国服社区每日签到、完成支持的任务并按设置兑换奖励。

<a id="页面链路"></a>
<a id="兑换分支"></a>
### 业务流程图

![业务流程图](../flowcharts/assets/community.svg)

[放大查看](../flowcharts/assets/community.svg)

<details>
<summary>Mermaid 源码（维护用）</summary>

```mermaid
%%{init: {"flowchart": {"curve": "stepAfter", "htmlLabels": false, "nodeSpacing": 24, "rankSpacing": 34}}}%%
flowchart TD
    A(["大厅进入游戏社区"]) --> B["进入社区页面"]
    B --> C{"已签到?"}
    C -->|否| D["签到并关闭成功提示"]
    C -->|是| E["进入我的任务"]
    D --> E
    E --> F{"① 有可自动完成的未完成任务？"}
    F -->|有| G["完成社区任务"]
    G --> H["返回任务列表查看进度"]
    H --> R9(["返回 ①"])
    F -->|没有| I["② 进入兑换中心"]
    I --> J{"有设置兑换且未达限购的商品？"}
    J -->|有| K["选择兑换商品"]
    K --> L{"可以兑换？"}
    L -->|是| M["兑换商品"]
    M --> N{"确认兑换成功？"}
    N -->|是| R16(["返回 ②"])
    N -->|兑换结果不明| X(["原地停止全部任务"])
    L -->|否| O["退出社区并转回横屏"]
    J -->|无| O
    O --> P[["返回大厅"]]
    P --> Q(["结束"])
```

</details>

公共流程引用：[返回大厅](../flowcharts/common.md#返回大厅)。

### 业务规则

- 已签到或已完成任务跳过；当前自动完成浏览与分享，不执行点赞。进入任务列表经过兑换中心时不提前兑换。
- 默认兑换行动力及两类下级万能强化石，按每日限购；两类设置可关闭，金币卡不在兑换清单。确认成功提示并核对该商品限购次数增加后才继续。
- 正常完成退出竖屏社区并返回横屏大厅；兑换提交后结果不明，原地停止全部任务，玩家核对积分和商品。

平台支持、接力范围和验收状态以[现状速查](../STATUS.md)为准；未完成事项统一见[待办与缺口](../TODO.md)。流程图表达主要业务分支，不作为实机验收证明。

## 二、技术开发

<a id="判据为什么这么设计"></a>
### 页面识别与执行契约

- 导航由活动页进入 H5，横竖屏切换仅在方向切换时轮询，底层 Runtime 的四个输入/取图通道切换而上层共用；仅在支持的模拟器入口装配，接力和平台状态见 STATUS。
- 叠层按 LAYER_ORDER 先判网络、成功、订单、分享和空列表等覆盖层再判底页；首页与商品详情栈根使用已知覆盖层的否证兜底。订单和成功提示靠专有正文，不能用共享按钮。
- 进度和限购按归一化字形读数，未知不猜，缺判据字模报错；余额仅辅助诊断。商品详情打开失败限定5次，成功后清零。
- 兑换提交只一次；成功提示等待上限90秒，同商品限购更新等待上限30秒。提交后冻结其他输入，禁止普通重试重发。初见灰色确认键属正常无法兑换，先退出到横屏再报告资源类结束。
- 竖屏取图使用 adb exec-out screencap -p，不用设备文件加 adb pull；同一诊断帧重复先核实取图。滑动从左边空白起，图标只判存在，正文动态定位。图片查看器/H5网络异常/WebView错误分别用返回、刷新、关闭处理。未知页只作有界返回，不盲点。
- CLOSING 阶段仅看方向，横屏确认后才能产生结束结论；动作和结论不得同帧。

<a id="危险边界"></a>
### 安全约束

- 回执不明抛 PurchaseReceiptUnclear，保留现场，停止整轮及巡检。用户停止立即停止输入。兑换实机需单独授权。

遵循[路线通用契约](../ROUTE_CONTRACT.md)、[页面转场契约](../TRANSITION_CONTRACTS.md)、[工程安全矩阵](../SAFETY_MATRIX.md)；识别证据不足须按当前契约处理，不以点击代替业务结果。


<a id="现行事实不写数字链机器产出"></a>
<a id="已知缺口"></a>
### 验收证据

国服模拟器正常批次已覆盖签到、浏览/分享、四笔兑换及横屏大厅；实际积分差额、目标候选版本、半途接力及历史回执漂移对应实机帧仍待核。 平台支持、接力范围和验收状态以[现状速查](../STATUS.md)为准；未完成事项统一见[待办与缺口](../TODO.md)。流程图表达主要业务分支，不作为实机验收证明。

已记录的 2026-11-27 模拟器桌面每日批次（08:27:44–08:31:51 社区段）：`runtime_logs/epic7_community.log` 第 22848–22855 行签到、第 22869–22974 行浏览与分享、第 22978–23065 行四笔兑换、第 23066–23079 行退回横屏大厅；`runtime_logs/epic7_daily_probe.log` 第 2758 行记录下一任务大厅接手。四笔回执按记录单价合计 140 积分，尚非余额实测差额。以上是已入库摘要的原始日志定位，发行提交与客户端版本尚未绑定。

原始验收记录保管线索见 [Git 版本中的证据记录](https://github.com/Kangkangnice/epic7-arky-assistant/blob/638bea9844430dfb1e878653efdb2873a5b3457a/docs/maintenance/community_checkin.md#验收证据)，不在现行文档重复保留过程。

### 源码与回归

[core/portrait.py](../../core/portrait.py) · [desktop/catalog.py](../../desktop/catalog.py) · [games/epic7/activity_column.py](../../games/epic7/activity_column.py) · [games/epic7/community.py](../../games/epic7/community.py) · [games/epic7/community_numbers.py](../../games/epic7/community_numbers.py) · [games/epic7/community_pages.py](../../games/epic7/community_pages.py) · [games/epic7/daily_tasks.py](../../games/epic7/daily_tasks.py) · [games/epic7/finish_home.py](../../games/epic7/finish_home.py) · [games/epic7/modes.py](../../games/epic7/modes.py) · [games/epic7/navigation.py](../../games/epic7/navigation.py) · [games/epic7/navigation_plan.py](../../games/epic7/navigation_plan.py) · [games/epic7/runner_base.py](../../games/epic7/runner_base.py) · [tests/test_community.py](../../tests/test_community.py) · [tests/test_community_numbers.py](../../tests/test_community_numbers.py) · [tests/test_community_pages.py](../../tests/test_community_pages.py) · [tests/test_community_redeem_receipt.py](../../tests/test_community_redeem_receipt.py)

- [games/epic7/community.py](../../games/epic7/community.py#L1769-L2084)
- [games/epic7/community.py](../../games/epic7/community.py#L2092-L2229)
- [games/epic7/community.py](../../games/epic7/community.py#L2758-L2946)

