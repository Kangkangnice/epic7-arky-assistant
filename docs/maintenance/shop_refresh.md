# 刷书签

[任务总览](../flowcharts/README.md) · [现状速查](../STATUS.md) · [使用手册](../USER_GUIDE.md)

## 一、游戏逻辑


### 功能简介

自动查看秘密商店，购买设置中的目标商品并按次数刷新。

<a id="购买与刷新决策"></a>
### 业务流程图

![业务流程图](../flowcharts/assets/shop_refresh.svg)

[放大查看](../flowcharts/assets/shop_refresh.svg)

<details>
<summary>Mermaid 源码（维护用）</summary>

```mermaid
%%{init: {"flowchart": {"curve": "stepAfter", "htmlLabels": false, "nodeSpacing": 24, "rankSpacing": 34}}}%%
flowchart TD
    A(["进入秘密商店"]) --> B["② 查看商店上半部分"]
    B --> C{"① 有要购买且可买的商品？"}
    C -->|有| D["确认商品及价格"]
    D -->|符合| E["购买商品并确认结果"]
    D -->|价格或商品不符、无法确认| X["异常停止任务"]
    E -->|成功| R6(["返回 ①"])
    E -->|金币不足| Z["汇总购买结果"]
    E -->|结果不明| X
    C -->|没有| F{"商店下半部分已查看？"}
    F -->|否| G["下滑查看商品"]
    G --> R11(["返回 ①"])
    F -->|是| H{"还能刷新商店？"}
    H -->|否| Z
    H -->|是| I["确认刷新价格并刷新"]
    I -->|刷新成功| R15(["返回 ②"])
    I -->|天空石不足| Z
    I -->|结果不明或价格不符| X
    Z --> J[["返回大厅"]]
    J --> K(["结束"])
```

</details>

公共流程引用：[返回大厅](../flowcharts/common.md#返回大厅)。

### 业务规则

- 当前共享 PC 正常入口的交易安全门尚未放行：即使设置为零刷新也会在刷书签运行器消费前阻断，界面可选不代表可以完成交易。不要尝试绕开安全门。

- 购买誓约书签、神秘书签及启用的友情点数，消耗金币；友情点默认开启，上限10个。默认刷新0次，每次确认3天空石报价后刷新，最后一次刷新后的商店也会检查。
- 金币或天空石不足则保留已确认收获并退场。购买或刷新结果不明时停止本任务，当前多任务入口仍可能回大厅后继续下一项，建议玩家立即安全停止全部任务并核对余额和库存。

### 异常与收尾

回执不明停止刷书签，但公共入口仍可能继续下一任务；请主动停止整轮并核对游戏资源。

平台支持、接力范围和验收状态以[现状速查](../STATUS.md)为准；未完成事项统一见[待办与缺口](../TODO.md)。流程图表达主要业务分支，不作为实机验收证明。

## 二、技术开发


### 页面识别与执行契约

- 每次检查上、下两段货架；商品类别、同行按钮和确认框商品及价格必须一致。售罄或本轮已买的槽位跳过；缺按钮且无法确认已购则停止。同位置三类商品竞争评分使用公共匹配器的峰值扫描，保留原分差及同行规则；缺失或非有限竞争评分不得解释成空货架或授权刷新。
- 锚点按需比对。货架页只比对商店标题、立即更新和购买按钮三项；六个弹窗控件与三条报价只在对应弹窗页比对。观察结果中的分数只含当帧实际比对过的锚点，缺键表示未比对，不等于分数不足，排障时不得读成判据不过。
- 事务画面交接。滑动、购买、刷新三个事务收尾时已确认连续两帧一致，该帧直接交给下一轮扫描，不再重复取图。交接门槛与稳定等待相同：页面为货架且画面可读；结果不明、资源不足和超时分支不交接。一次付费刷新且无购买的全轮取图十次，交接前为十六次。
- 实测基线（2026-12-07 07:51 至 08:51，模拟器，付费刷新 200 次、正常完成、无中断）：总时长 59.3 分钟，每次刷新 P50 十七秒、P95 二十七秒、均值 17.8 秒，折合每分钟 3.37 次。分段中位数：顶部扫描完成到滑到底部确认 4.0 秒，滑到底部确认到刷新业务成功 10.0 秒。两段都按「取图 + 轮询 + 识别」拆分反推，单次取图约 1.0 秒，占单轮六成以上，是最大单项成本；轮询等待约占两成，识别计算约占一成。截图次数与轮询间隔的调优上限受此制约，改变取图通道的收益高于减少取图次数。
- 购买确认仅提交一次，以货架稳定且原目标行不可购买计数；刷新以弹窗退出、货架变化及稳定计数。点击或程序计数不等于实际扣费到账，须单独对账。
- PC 滑动按 [前台滑动决策](../decisions/0006-pc-slide-must-foreground.md) 执行；具体模板来源见 [素材来源](../../games/epic7/templates/shop_refresh/SOURCES.md)。


### 安全约束

- 未知交易结果走普通故障，不能把它标为成功，也不能宣称现已统一原地停止整轮。

遵循[路线通用契约](../ROUTE_CONTRACT.md)、[页面转场契约](../TRANSITION_CONTRACTS.md)、[工程安全矩阵](../SAFETY_MATRIX.md)；识别证据不足须按当前契约处理，不以点击代替业务结果。



### 验收证据

共享 PC 正常装配已转为按当场交易证据判定，[双端安全回归](../../tests/test_shared_pc_safety_gates.py) 覆盖货架、确认报价、同行按钮及回执正反例；历史回放不等于 PC 实际扣款和完整交易闭环，后者仍待实机验收。

模拟器每日入口已有正数刷新和购买记录，目标候选及余额差额仍待核；零刷新、PC、售罄与资源不足按 TODO 复验。 平台支持、接力范围和验收状态以[现状速查](../STATUS.md)为准；未完成事项统一见[待办与缺口](../TODO.md)。流程图表达主要业务分支，不作为实机验收证明。

原始验收记录保管线索见 [Git 版本中的证据记录](https://github.com/Kangkangnice/epic7-arky-assistant/blob/638bea9844430dfb1e878653efdb2873a5b3457a/docs/maintenance/shop_refresh.md#验收证据)，不在现行文档重复保留过程。

### 源码与回归

[games/epic7/evidence/shop_refresh.py](../../games/epic7/evidence/shop_refresh.py) · [games/epic7/shop_refresh.py](../../games/epic7/shop_refresh.py) · [tests/test_shop_refresh_evidence.py](../../tests/test_shop_refresh_evidence.py) · [tests/test_shop_refresh_runner.py](../../tests/test_shop_refresh_runner.py) · [tools/benchmark_shop_refresh.py](../../tools/benchmark_shop_refresh.py)

单帧成本基线与截图预算可用 `python -m auto_game_unified.tools.benchmark_shop_refresh --out <路径>` 复现，只读模板与历史帧，不取图、不点击、不启动路线。截图次数由 [tests/test_shop_refresh_runner.py](../../tests/test_shop_refresh_runner.py) 的整轮回放用例钉住。

- [games/epic7/shop_refresh.py](../../games/epic7/shop_refresh.py#L1011-L1158)
- [games/epic7/shop_refresh.py](../../games/epic7/shop_refresh.py)

