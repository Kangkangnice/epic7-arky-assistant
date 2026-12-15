"""Frozen one-file helper; executes outside the directory being replaced."""
from __future__ import annotations

import ctypes
from ctypes import wintypes
import json
import os
from pathlib import Path
import subprocess
import sys
import time
import traceback
import uuid

from auto_game_unified.desktop.update_install import (
    EXE, HELPER, TAG, UpdateError, UpdateMutex, clean_env, transaction, verify_install,
)


def wait_parent(pid: int) -> None:
    kernel = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel.OpenProcess.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
    kernel.OpenProcess.restype = wintypes.HANDLE
    kernel.WaitForSingleObject.argtypes = [wintypes.HANDLE, wintypes.DWORD]
    kernel.WaitForSingleObject.restype = wintypes.DWORD
    kernel.CloseHandle.argtypes = [wintypes.HANDLE]
    handle = kernel.OpenProcess(0x00100000, False, pid)
    if not handle:
        if ctypes.get_last_error() == 87:  # process already exited
            return
        raise UpdateError("无法确认旧程序已经退出。")
    try:
        if kernel.WaitForSingleObject(handle, 60_000) != 0:
            raise UpdateError("旧程序没有退出，已取消更新。")
    finally:
        kernel.CloseHandle(handle)


def show_error(message: str) -> None:
    ctypes.windll.user32.MessageBoxW(None, message, "亚卡助手更新失败", 0x10)


def launch(root: Path, env: dict[str, str] | None = None) -> subprocess.Popen:
    return subprocess.Popen([str(root / EXE)], cwd=str(root), env=env or clean_env())


def probe(candidate: Path, work: Path, version: str) -> None:
    scratch = work / "probe-data"
    env = clean_env()
    env["EPIC7_DATA_DIR"] = str(scratch)
    env["EPIC7_DISABLE_UPDATE_CHECK"] = "1"
    result = subprocess.run([str(candidate / EXE), "--self-check"], cwd=str(candidate), env=env, timeout=300, check=False)
    report = scratch / "runtime_logs" / "self_check.txt"
    if result.returncode or not report.is_file():
        raise UpdateError("新版离线自检未通过。")
    text = report.read_text(encoding="utf-8")
    if not text.startswith(f"亚卡助手 {version} 自检\n") or "结果：通过" not in text:
        raise UpdateError("新版自检报告或版本号不匹配。")


def start_and_confirm(root: Path, work: Path) -> None:
    ready = work / f"ready-{uuid.uuid4().hex}"
    env = clean_env()
    env["ARKY_UPDATE_READY"] = str(ready)
    child = launch(root, env)
    try:
        deadline = time.monotonic() + 90
        while time.monotonic() < deadline:
            if child.poll() is not None:
                raise UpdateError("新版提前退出。")
            if ready.is_file() and ready.read_text(encoding="utf-8") == "ready":
                return
            time.sleep(0.25)
        raise UpdateError("新版未确认启动成功。")
    except BaseException:
        if child.poll() is None:
            child.terminate()
            child.wait(timeout=20)
        raise


def main() -> int:
    if os.name != "nt" or not getattr(sys, "frozen", False):
        return 1
    # PyInstaller's DLL directory must not be inherited by the new frozen app.
    ctypes.windll.kernel32.SetDllDirectoryW(None)
    work = Path(sys.executable).resolve().parent
    root = None
    backup = work / "backup"
    parent_exited = False
    try:
        if not work.name.startswith(".arky-update-") or Path(sys.executable).name != HELPER:
            raise UpdateError("更新器只能由主程序在独立工作目录中调用。")
        plan = json.loads((work / "plan.json").read_text(encoding="utf-8"))
        name = plan["target"]
        if not isinstance(name, str) or name in ("", ".", "..") or Path(name).name != name or ":" in name or "/" in name or "\\" in name:
            raise UpdateError("无效的目标目录。")
        current, latest = plan["current"], plan["latest"]
        if not TAG.fullmatch("v" + current) or not TAG.fullmatch("v" + latest):
            raise UpdateError("无效的版本信息。")
        if tuple(map(int, latest.split("."))) <= tuple(map(int, current.split("."))):
            raise UpdateError("不允许降级或重复安装。")
        root = work.parent / name
        candidate = work / "stage" / "ArkyAssistant"
        wait_parent(int(plan["pid"]))
        parent_exited = True
        # 替换是不可逆操作：同一安装目录同时只允许一个更新器动手。拿不到互斥量
        # 说明另一个实例正在更新，直接退出，既不碰旧版也不重启（交给持锁的一方）。
        lock = UpdateMutex(root)
        if not lock.acquire():
            (work / "failure.txt").write_text(
                "另一个实例正在更新，本次未改动任何文件。\n", encoding="utf-8"
            )
            show_error("另一个实例正在更新，本次未改动任何文件，请稍后再试。")
            return 1
        try:
            verify_install(root, current)
            verify_install(candidate, latest)
            probe(candidate, work, latest)
            transaction(
                root,
                candidate,
                backup,
                validate=lambda: (verify_install(root, current), verify_install(candidate, latest)),
                start=lambda installed: start_and_confirm(installed, work),
            )
        finally:
            lock.release()
        (work / "success.txt").write_text(f"{current} -> {latest}\n", encoding="utf-8")
        return 0
    except Exception as error:
        try:
            (work / "failure.txt").write_text(traceback.format_exc(), encoding="utf-8")
        except OSError:
            pass
        restored = False
        if root is not None and parent_exited and root.is_dir() and not backup.exists():
            try:
                verify_install(root, current)
                launch(root)
                restored = True
            except Exception:
                pass
        status = "已尝试重新启动旧版。" if restored else "未确认旧版恢复，请勿删除更新工作目录；旧版备份如存在，请联系维护者。"
        show_error(f"{error}\n{status}\n更新记录：{work}")
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
