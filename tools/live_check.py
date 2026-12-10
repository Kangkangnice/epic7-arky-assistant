"""实机验证前置自检：权限对不对、窗口抓不抓得到、下一步该跑什么。

用法（在**工作区根**执行）：:

    python -m auto_game_unified.tools.live_check              # 两个后端都查
    python -m auto_game_unified.tools.live_check --backend pc # 只查 PC 客户端

为什么需要它
------------
「上一次教过你怎么控制鼠标，这次又忘了」这类重复提问，根子不是记性差，是**知识没有可执行的入口**。
提权这件事尤其典型：没提权时截图和识别全都正常，日志里每个动作都说「已点击」，游戏却一动不动 ——
看起来像模板过期、像坐标算错，实际是 Windows 的 UIPI 把输入静默拦掉了。

与其写一段说明让人记住，不如给一条命令；这条命令跑完就知道结论和下一步。

不发送游戏点击、不启动路线；调用生产预检，可能校准 PC 窗口和尝试 ADB 连接。
"""

from __future__ import annotations

import argparse
import sys
from dataclasses import dataclass, field
from pathlib import Path

from auto_game_unified.core import elevation
from auto_game_unified.core.adb_connection import AdbConnection
from auto_game_unified.desktop import preflight
from auto_game_unified.desktop.diagnostics import recorded_preflight, export_diagnostics


@dataclass
class CheckResult:
    backend: str
    status: str
    ok: bool
    message: str
    connection: AdbConnection | None = field(default=None, repr=False)


def _describe_elevation() -> tuple[bool, str]:
    """当前进程是否提权，以及一句人话。"""
    elevated = elevation.current_process_elevated()
    if elevated is True:
        return True, "当前进程**已提权**（管理员）。PC 客户端需要这一档。"
    if elevated is False:
        return False, (
            "当前进程**未提权**。模拟器后端可以跑；"
            "PC 客户端要求管理员，没提权会表现成「点不动但截图正常」。"
        )
    return False, "查不到当前进程的提权状态（不是 Windows，或令牌读取被拒）。"


def run_check(
    backend: str, record_dir: Path | None = None, *,
    connection: AdbConnection | None = None,
    purpose: str = "live_check",
) -> CheckResult:
    def probe() -> preflight.PreflightReport:
        if connection is not None:
            return preflight.run_preflight(window_backend=backend, adb_connection=connection)
        return preflight.run_preflight(window_backend=backend)

    try:
        report = recorded_preflight(record_dir, backend, purpose, probe) if record_dir is not None else probe()
    except Exception as error:  # 窗口没开、游戏没启动，都会走到这里
        return CheckResult(backend, "错误", False, f"{type(error).__name__}: {error}")
    # ⚠️ 判定只认 ``report.can_start``，**不要**拿字符串前缀去猜：
    # ``PreflightStatus`` 是 ``str, Enum``，``str(成员)`` 给的是
    # ``"PreflightStatus.PASS"``，按「以 OK 开头」判会把通过的检查一律标成 FAIL ——
    # 表现成「模拟器那一行写 FAIL 但状态是 PASS」「结论永远说两个后端都没就绪」。
    return CheckResult(backend, report.status.value, report.can_start, report.message,
                       report.adb_connection if report.can_start else None)


def _export_environment(record_dir: Path) -> bool:
    try:
        archive = export_diagnostics(None, root=record_dir, output_dir=record_dir / "exports")
        print(f"环境诊断包：{archive}（分享前检查脱敏）")
    except OSError as error:
        print(f"诊断包导出失败：{error}")
        return False
    return True


def _bound_recheck(record_dir: Path) -> int:
    """Read-only initial check and one pinned recheck, with independent evidence."""
    initial_dir = record_dir / "initial"
    recheck_dir = record_dir / "bound-recheck"
    if initial_dir.exists() or recheck_dir.exists():
        print("请使用新的证据目录，避免覆盖上次绑定复检。")
        return 2
    initial = run_check("emulator", initial_dir)
    print(f"【首次检测】{initial.status}: {initial.message}")
    initial_exported = _export_environment(initial_dir)
    if not initial.ok or initial.connection is None or not initial.connection.serial:
        print("首次检测未确认设备，未执行绑定复检；不会重新自动发现其他目标。")
        return 1 if initial_exported else 2
    result = run_check("emulator", recheck_dir, connection=initial.connection,
                       purpose="live_check_bound_recheck")
    print(f"【绑定复检】{result.status}: {result.message}")
    recheck_exported = _export_environment(recheck_dir)
    print("仅验证生产预检的绑定连接；不验证桌面任务启动、Worker 或输入。")
    if not initial_exported or not recheck_exported:
        return 2
    return 0 if result.ok else 1


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="实机验证前置自检（不点击，可能校准窗口/连接 ADB）")
    parser.add_argument(
        "--backend",
        choices=("pc", "emulator", "both"),
        default="both",
        help="查哪个后端（默认两个都查）",
    )
    parser.add_argument("--record-dir", type=Path, help="独立证据目录；写入检测快照并导出环境诊断包")
    parser.add_argument("--bound-recheck", action="store_true",
                        help="模拟器首次检测后沿用确认的连接执行一次只读复检；需独立证据目录")
    args = parser.parse_args(argv)
    if args.bound_recheck and (args.backend != "emulator" or args.record_dir is None):
        parser.error("--bound-recheck 需要 --backend emulator 和 --record-dir")

    elevated, note = _describe_elevation()
    print(f"【权限】{note}")
    print()

    if args.bound_recheck:
        return _bound_recheck(args.record_dir)

    backends = ("pc", "emulator") if args.backend == "both" else (args.backend,)
    results = [run_check(name, args.record_dir) for name in backends]

    for result in results:
        mark = "OK  " if result.ok else "FAIL"
        print(f"【{result.backend}】{mark} {result.status}: {result.message}")

    print()
    if args.record_dir is not None:
        if not _export_environment(args.record_dir):
            return 2
    usable = [r for r in results if r.ok]
    if not usable:
        print("结论：没有可用的后端。先把游戏/模拟器开到目标页面，再跑一次。")
        return 1

    names = "、".join(r.backend for r in usable)
    if "pc" in [r.backend for r in usable] and not elevated:
        print(
            "结论：PC 后端窗口能抓到，但你**没提权**。\n"
            "      只采模板/只读验证可以接着做；要让它真的点击，先用管理员终端重开。\n"
            "      提权方式：右键 Windows Terminal / PowerShell → 「以管理员身份运行」，再执行同一条命令。"
        )
        return 0

    print(f"结论：{names} 就绪，可以跑实机了。具体命令见 docs/howto/live_verification.md")
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
