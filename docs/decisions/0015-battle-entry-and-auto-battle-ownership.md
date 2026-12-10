---
status: accepted
date: 2026-11-29
deciders: 用户拍板，助手执行
supersedes:
superseded_by:
---

# 0015 战斗入口按实际落点接棒，开战授权与战斗监督分离

## 决策

- 路线确认开战前页面及真实开战输入；战斗监督负责局内自动战斗、战斗观察与结束交接。快速战斗切换、准备动作或页面识别本身不产生开战授权。
- 「战斗开始」确认由全局弹窗守卫识别，但只有本次实际开战动作建立的授权窗口内才允许处理；同一授权不得重复提交，监督退出后清除授权。接手已经存在的战斗默认不授权。
- 切换快速战斗后，按当前代码允许的实际目标页面处理：普通队伍页继续路线动作；竞技场、远征若已实际进入战斗则移交监督，不补点开战。
- 竞技场可另选「快速战斗」直接入战（默认关闭，等于改动前的切回口径）。该点击是真实入场输入，但竞技场没有 battle-start 动作名，不建立开战确认授权。次数用尽购买弹窗用标题 + 「取消」双锚点认定，只点取消后按资源类收尾；认不出时按未知画面停止。（2026-12-09 修订：原「点击后不重发同一坐标」作废。点击被卡顿吞掉时来源页仍成立即按通用口径补点，最多 4 次；仅当购买弹窗或用尽角标出现时停止补点，防止同一位置落到购买入口。）
- 共享战斗画面判据用于公共识别；有明确业务依据的路线补充判据及退出条件仍由对应手册维护，不宣称所有路线只使用一个识别函数。

## 理由

接力进入局内或切换模式不等于本轮发起战斗。残留确认框、错误的页面归属与重复确认可能产生未经授权的体力消耗。将开战权限绑定到真实输入，才能使自动战斗监督与资源提交各自有清楚的所有者。

## 当前落地与回归

- [battle_supervisor.py](../../core/battle_supervisor.py)：`BattleConfig.battle_start_action_name` 与精确动作匹配。
- [runner_base.py](../../games/epic7/runner_base.py)、[transactional_runner_base.py](../../games/epic7/transactional_runner_base.py)：监督交接默认无开战授权，实际开战路径建立授权，退出清理。
- [arena.py](../../games/epic7/arena.py)、[expedition.py](../../games/epic7/expedition.py)：快速战斗切换、快速战斗直接入战与普通开战分开处理；快速战斗入口点击允许受条件约束的补点（见 2026-12-09 修订）。
- [global_popups.py](../../games/epic7/global_popups.py)、[runtime.py](../../core/runtime.py)：全局确认与运行时授权。
- [test_battle_safety_invariants.py](../../tests/test_battle_safety_invariants.py)：真实开战才授权、接力不确认残留弹窗、准备与切换不授权、实际开战一次确认等反例。

通用流程见[共享业务流程](../flowcharts/common.md)，动作证据要求见[页面转场契约](../TRANSITION_CONTRACTS.md)。以上为代码和回归定义，实机范围以生成的现状页为准。
