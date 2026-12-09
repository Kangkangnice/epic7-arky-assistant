"""战斗监督期间的互斥锁。

BattleSupervisor.run 进入时上锁，退出时解锁；UnknownScreenWake 在锁定时
禁止唤醒输入。RecoveryGate 只管理战斗占用状态，不执行恢复导航。
回归：tests/test_recovery_gate.py。
"""

from dataclasses import dataclass


@dataclass(frozen=True)
class BattleLock:
    """谁在打这一局：写进日志用（模式 + 轮次）。"""

    mode: str
    cycle: int


class RecoveryGate:
    """记录战斗占用的模式与轮次；锁定期间禁止无关唤醒操作。"""

    def __init__(self) -> None:
        self._lock: BattleLock | None = None

    @property
    def locked(self) -> bool:
        return self._lock is not None

    def lock(self, *, mode: str, cycle: int) -> None:
        self._lock = BattleLock(mode=mode, cycle=cycle)

    def unlock(self) -> None:
        self._lock = None
