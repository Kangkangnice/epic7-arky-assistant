---
route: 视觉迁移 P0 锚点台账
status: in-progress
owner: lead（接手上一位 agent 的半成品）
started: 2026-11-28
next_step: 需要离线盘点时再按固定样本运行；共享路线试用采用独立标注的真实页面回放。
---

# P0 锚点台账待办

工具和登记点已经入库，非 ASCII 路径读取有修复及回归；当前没有本轮完整全库量分产物、两次哈希一致及抽检通过的可核验记录，不宣称 P0 完成。P0 是辅助盘点，不阻断有独立真实页面正反例的共享路线回放。

下一步：按 [双端共享视觉验收](../VISION_ROLLOUT.md) 的固定样本、阈值与登记点口径运行 [report_anchor_ledger.py](../../tools/report_anchor_ledger.py)，按路线区分同名控件，保留生成的 CSV、摘要和负例清单，复跑核对哈希，抽检登记点。X 类需分辨无独立标注正例与页面未过阈，不用分数自动产生的正例集代替独立业务标签。不能为了提速缩减固定负例集。

工具回归：[test_anchor_ledger.py](../../tests/test_anchor_ledger.py)；旧性能估算、运行中断与开发过程见[固定版本记录](https://github.com/Kangkangnice/epic7-arky-assistant/blob/518f63521c9249d3720c43162382dd60084142d1/docs/wip/2026-11-28-anchor-ledger.md)。完成后按治理规范删除交接。
