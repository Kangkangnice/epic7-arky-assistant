"""Process ownership and durable recovery state for desktop PC calibration."""
from __future__ import annotations

import json
import os
from dataclasses import asdict, dataclass
from pathlib import Path
from tempfile import NamedTemporaryFile
from typing import BinaryIO
from uuid import uuid4

import psutil

from .pc_window_fit import Binding, Placement, Recovery, Rect

WINDOW_SESSION_ENV = "ARKY_PC_WINDOW_SESSION"
WINDOW_SESSION_ROOT_ENV = "ARKY_PC_WINDOW_SESSION_ROOT"
WINDOW_APPROVAL_ENV = "ARKY_PC_WINDOW_APPROVAL"
_session: WindowSession | None = None


@dataclass(frozen=True)
class WindowApproval:
    binding: Binding
    marker: str | None

    @classmethod
    def decode(cls, encoded: str) -> WindowApproval:
        raw = json.loads(encoded)
        binding = raw["binding"]
        binding["monitor"] = Rect(**binding["monitor"])
        return cls(Binding(**binding), raw["marker"])


class WindowSession:
    def __init__(self, root: Path, token: str, lock: BinaryIO | None = None) -> None:
        self.path = root / "pc_window_recovery.json"
        self.token = token
        self.lock = lock
        self.approved: WindowApproval | None = None

    @property
    def owns_window(self) -> bool:
        return self.lock is not None

    @classmethod
    def open_desktop(cls, root: Path) -> WindowSession:
        import msvcrt

        root = root / "runtime_diagnostics" / "window-layout"
        root.mkdir(parents=True, exist_ok=True)
        handle = (root / "pc_window_recovery.lock").open("a+b")
        try:
            handle.seek(0)
            msvcrt.locking(handle.fileno(), msvcrt.LK_NBLCK, 1)
        except OSError:
            handle.close()
            raise RuntimeError("另一个助手已持有 PC 窗口恢复权限") from None
        proc = psutil.Process()
        return cls(root, f"{proc.pid}:{proc.create_time()}:{uuid4().hex}", handle)

    def close(self) -> None:
        if self.lock is not None:
            self.lock.close()
            self.lock = None

    def parent_alive(self) -> bool:
        try:
            pid, started, nonce = self.token.split(":")
            return len(nonce) == 32 and psutil.Process(int(pid)).create_time() == float(started)
        except (ValueError, OSError, psutil.Error):
            return False

    def read(self) -> Recovery | None:
        try:
            raw = json.loads(self.path.read_text(encoding="utf-8"))
            binding = raw.pop("binding")
            binding["monitor"] = Rect(**binding["monitor"])
            placement = raw.pop("placement")
            for field in ("minimized", "maximized", "normal"):
                placement[field] = tuple(placement[field])
            return Recovery(binding=Binding(**binding), placement=Placement(**placement), **raw)
        except FileNotFoundError:
            return None
        except (KeyError, TypeError, ValueError, OSError) as error:
            raise RuntimeError("无法读取 PC 窗口恢复记录，未授权继续操作") from error

    def write(self, record: Recovery) -> None:
        if not self.owns_window:
            raise RuntimeError("当前进程不能修改 PC 窗口恢复记录")
        with NamedTemporaryFile(dir=self.path.parent, delete=False, mode="w", encoding="utf-8") as stream:
            temp = Path(stream.name)
            try:
                json.dump(asdict(record), stream)
                stream.flush()
                os.fsync(stream.fileno())
            except BaseException:
                stream.close()
                temp.unlink(missing_ok=True)
                raise
        try:
            temp.replace(self.path)
        finally:
            temp.unlink(missing_ok=True)

    def clear(self) -> None:
        if not self.owns_window:
            raise RuntimeError("当前进程不能清除 PC 窗口恢复记录")
        self.path.unlink(missing_ok=True)


def configure_desktop_session(session: WindowSession | None) -> None:
    global _session
    _session = session


def current_session() -> WindowSession | None:
    if _session is not None:
        return _session
    token = os.environ.get(WINDOW_SESSION_ENV)
    root = os.environ.get(WINDOW_SESSION_ROOT_ENV)
    if not root or not token:
        return None
    child = WindowSession(Path(root), token)
    approved = os.environ.get(WINDOW_APPROVAL_ENV)
    if approved:
        try:
            child.approved = WindowApproval.decode(approved)
        except (KeyError, TypeError, ValueError) as error:
            raise RuntimeError("无效的 PC 任务窗口授权") from error
    return child


def apply_worker_session(environment: dict[str, str], *, pc: bool) -> None:
    environment.pop(WINDOW_SESSION_ENV, None)
    environment.pop(WINDOW_SESSION_ROOT_ENV, None)
    environment.pop(WINDOW_APPROVAL_ENV, None)
    if pc and _session is not None and _session.owns_window:
        environment[WINDOW_SESSION_ENV] = _session.token
        environment[WINDOW_SESSION_ROOT_ENV] = str(_session.path.parent.resolve())
        if _session.approved is not None:
            environment[WINDOW_APPROVAL_ENV] = json.dumps(asdict(_session.approved))
