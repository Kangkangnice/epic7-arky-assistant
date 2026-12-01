---
route: 共享 PC 视觉集中验收
status: in-progress
owner: Codex
started: 2026-11-29
next_step: 用正常 PC 入口集中验证已具备离线证据的场景，记录首个失败和正常收尾。
---

# 共享素材 PC 集中验收

## 当前边界

正常 PC 入口已切到共享模板；不再以覆盖图路线作为正常试用入口。实际可选/暂停/不支持状态见[生成现状](../STATUS.md)，用户操作与结束位置按[路线手册](../flowcharts/README.md)。

- 英雄合成：缺列表满 SSS 共享判据，禁止放行；先离线补齐正反例和安全门。主线补星暂停；社区签到不支持 PC；活动小游戏已结束。
- 刷书签：共享 PC 交易安全门仍阻断未获证据的消费路径，不以页面识别或可选状态代替交易验收。
- 重复刷图、活动剧情等单独路线，按手册人工摆放起点及结束；不能套用每日大厅收尾合同。

## 验收顺序与证据

1. 绑定目标提交或发行工件及客户端版本；先按[实机验证](../howto/live_verification.md)明确本轮设置与资源授权。
2. 以世界首领战、竞技场、成就领取等已具备离线帧的正常入口开展逐路线验证，未获授权不执行消耗动作。逐次记录开始页、业务回执、已完成量、结束页和首个失败；重复刷图等按各自终点。
3. 其余分支按[TODO](../TODO.md)补证，不因共享装配成功、离线测试或候选工件启动而宣布实机闭环。

回归入口：[共享业务回放](../../tests/test_shared_pc_business_replay.py) · [共享安全门](../../tests/test_shared_pc_safety_gates.py) · [战斗安全](../../tests/test_battle_safety_invariants.py)。

已合并离线迁移过程、详细回放矩阵及原始证据保管线索见[固定版本执行记录](https://github.com/Kangkangnice/epic7-arky-assistant/blob/518f63521c9249d3720c43162382dd60084142d1/docs/wip/2026-11-29-pc-offline-migration-execution.md)和[早期验收交接](https://github.com/Kangkangnice/epic7-arky-assistant/blob/518f63521c9249d3720c43162382dd60084142d1/docs/wip/2026-11-29-shared-pc-acceptance.md)。未完成验收继续在本交接与 TODO 跟踪。
