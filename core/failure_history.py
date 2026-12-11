"""Keep the captures leading up to an unresolved failure and its last observation."""

from collections import deque
from contextlib import contextmanager
from dataclasses import dataclass
from hashlib import sha256
from datetime import datetime
import json
import os
from pathlib import Path
from tempfile import NamedTemporaryFile
from typing import TYPE_CHECKING, Iterator
from zipfile import ZipFile

from auto_game_unified.core.account import ACCOUNT_ENV
from auto_game_unified.core.logging_service import log_parts
from auto_game_unified.core.recognition_trace import RecognitionEvent, frame_id, recognition_snapshot

if TYPE_CHECKING:
    import numpy as np
    from auto_game_unified.core.runtime import Runtime


FAILURE_WINDOW_ENV = "EPIC7_FAILURE_WINDOW"
MAX_FRAMES = 5
MAX_OPERATIONS = 10
MAX_STACK_FRAMES = 32
StackFrame = dict[str, str | int]


def exception_stack(error: BaseException) -> list[StackFrame]:
    """Keep actual traceback locations without source text, locals or absolute paths."""
    frames: deque[StackFrame] = deque(maxlen=MAX_STACK_FRAMES)
    tb = error.__traceback__
    while tb is not None:
        code = tb.tb_frame.f_code
        module = tb.tb_frame.f_globals.get("__name__", "")
        frames.append({"module": str(module), "file": Path(code.co_filename).name,
                       "function": code.co_name, "line": tb.tb_lineno})
        tb = tb.tb_next
    return list(frames)


@dataclass
class OperationEvidence:
    metadata: dict[str, object]
    screen: "np.ndarray | None"


def additional_incident_paths(first: Path) -> list[Path]:
    """List secondary route incidents in their capture order within this session."""
    return sorted(first.parent.glob(f"{first.stem}.route-*.zip"),
                  key=lambda path: (path.stat().st_mtime_ns, path.name))


def _session_destination(first: Path, route: str) -> Path | None:
    if not first.exists():
        return first
    with ZipFile(first) as archive:
        primary = json.loads(archive.read("incident.json"))
    if primary["route"] == route:
        return None
    # A daily outcome may report a route already captured by Runtime. Keep
    # its earlier evidence rather than replacing it with an empty snapshot.
    secondary = first.with_name(f"{first.stem}.route-{route}.zip")
    return None if secondary.exists() else secondary


class FailureHistory:
    def __init__(self) -> None:
        self._recent: deque[tuple[str, np.ndarray]] = deque(maxlen=MAX_FRAMES)
        self._before_retry: tuple[tuple[str, np.ndarray], ...] | None = None
        self.reason = ""
        self._detail = ""
        self.evidence_frame: Path | None = None
        self._operations: deque[OperationEvidence] = deque(maxlen=MAX_OPERATIONS)
        self._operation_sequence = 0
        self._basis: np.ndarray | None = None

    @contextmanager
    def operation_basis(self, screen: "np.ndarray") -> Iterator[None]:
        # Consume once: subsequent retries must identify their own observation.
        self._basis = screen
        try:
            yield
        finally:
            self._basis = None

    def record_operation(self, kind: str, action: str, parameters: dict[str, object]) -> None:
        self._operation_sequence += 1
        basis = self._basis
        self._basis = None
        identity = frame_id(basis) if basis is not None else None
        measurements = (
            [event for event in recognition_snapshot() if event["frame"] == identity]
            if identity is not None else []
        )
        if basis is not None:
            screen = basis.copy()
            relation = "decision_frame"
        elif self._recent:
            screen = self._recent[-1][1]
            relation = "last_capture_only"
        else:
            screen = None
            relation = "unavailable"
        self._operations.append(OperationEvidence({
            "operation": self._operation_sequence,
            "time": datetime.now().isoformat(timespec="microseconds"),
            "kind": kind,
            "action": action,
            "parameters": parameters,
            "status": "dispatch_attempt",
            "frame_relation": relation,
            "frame": identity,
            "same_frame_measurements": measurements,
        }, screen))
        # Once actual inputs exist, historical polling frames are redundant.
        # Preserve the first frozen observation and latest valid frame only.
        if self._recent.maxlen != 1:
            self._recent = deque(self._recent, maxlen=1)
            if self._before_retry:
                self._before_retry = self._before_retry[-1:]

    def _archive_operations(self, archive: ZipFile) -> list[dict[str, object]]:
        import cv2

        result: list[dict[str, object]] = []
        images: dict[tuple[tuple[int, ...], str, str], str] = {}
        for item in self._operations:
            metadata = dict(item.metadata)
            metadata["image"] = None
            if item.screen is not None:
                key = (item.screen.shape, item.screen.dtype.str, sha256(item.screen.tobytes()).hexdigest())
                name = images.get(key)
                if name is None:
                    ok, encoded = cv2.imencode(".png", cv2.cvtColor(item.screen, cv2.COLOR_RGB2BGR))
                    if not ok:
                        raise OSError("操作证据帧编码失败")
                    name = f"operations/{str(metadata['operation']).zfill(4)}.png"
                    archive.writestr(name, encoded.tobytes())
                    images[key] = name
                metadata["image"] = name
            result.append(metadata)
        return result

    def observe(self, screen: "np.ndarray") -> None:
        self.evidence_frame = None
        stamp = datetime.now().strftime("%Y%m%d_%H%M%S_%f")
        self._recent.append((stamp, screen.copy()))

    def freeze(self, reason: str, detail: str = "") -> None:
        if not self.reason:
            self.reason = reason
            self._detail = detail
            self._before_retry = tuple(self._recent)

    def recovered(self, reason: str) -> None:
        if self.reason == reason:
            self.reason = ""
            self._detail = ""
            self._before_retry = None

    def save(self, directory: Path, error: str, log_path: Path | None = None, *,
             stack: list[StackFrame] | None = None,
             recognition: list[RecognitionEvent] | None = None,
             snapshot_kind: str | None = None) -> None:
        import cv2

        session_file = os.environ.get(FAILURE_WINDOW_ENV)
        route = directory.name.removeprefix("epic7_")
        destination: Path | None
        if snapshot_kind is not None:
            if not session_file:
                return
            destination = Path(session_file).with_name("latest_run.zip")
        else:
            destination = (_session_destination(Path(session_file), route)
                           if session_file else directory / "last_failure.zip")
        if destination is None:
            return
        destination.parent.mkdir(parents=True, exist_ok=True)
        with NamedTemporaryFile(dir=destination.parent, delete=False) as tmp:
            staging = Path(tmp.name)
        try:
            with ZipFile(staging, "w") as archive:
                operations = self._archive_operations(archive)
                archive.writestr("incident.json", json.dumps({
                    "operations": operations,
                    "route": route,
                    "captured_at": datetime.now().isoformat(timespec="microseconds"),
                    "error": error,
                    "snapshot_kind": snapshot_kind,
                    "exception_stack": stack or [],
                    "recognition_trace": recognition or [],
                    "reason": (snapshot_kind or self._detail or self.reason or "路线抛出异常"),
                    "worker_account": os.environ.get(ACCOUNT_ENV, "") if session_file else "",
                    "evidence_dir": self.evidence_frame.stem if self.evidence_frame else "",
                }, ensure_ascii=False))
                frames = tuple(self._recent) if self._before_retry is None else self._before_retry
                if operations:
                    frames = self._before_retry[-1:] if self._before_retry else ()
                    if self._recent and (not frames or frames[-1][0] != self._recent[-1][0]):
                        frames = (*frames, self._recent[-1])
                elif self._before_retry is not None and self._recent:
                    latest = self._recent[-1]
                    if not frames or frames[-1][0] != latest[0]:
                        frames = (*frames, latest)
                for index, (stamp, rgb) in enumerate(frames, 1):
                    ok, encoded = cv2.imencode(".png", cv2.cvtColor(rgb, cv2.COLOR_RGB2BGR))
                    if not ok:
                        raise OSError("诊断帧编码失败")
                    archive.writestr(f"frames/{index:02d}_{stamp}.png", encoded.tobytes())
                if log_path is not None:
                    for path in log_parts(log_path, backups=1):
                        archive.write(path, f"logs/{path.name}")
                if self.evidence_frame:
                    for name in ("evidence.json", "screen.png", "source.png", "target.png"):
                        path = self.evidence_frame.with_suffix("") / name
                        if path.is_file():
                            archive.write(path, f"evidence/{name}")
            staging.replace(destination)
        finally:
            staging.unlink(missing_ok=True)


@contextmanager
def operation_basis(runtime: "Runtime", screen: "np.ndarray | None") -> Iterator[None]:
    history = getattr(runtime, "failure_history", None)
    if isinstance(history, FailureHistory) and screen is not None:
        with history.operation_basis(screen):
            yield
    else:
        yield


def freeze_before_retry(runtime: "Runtime", reason: str, detail: str = "") -> None:
    history = getattr(runtime, "failure_history", None)
    if isinstance(history, FailureHistory):
        history.freeze(reason, detail)


def retry_recovered(runtime: "Runtime", reason: str) -> None:
    history = getattr(runtime, "failure_history", None)
    if isinstance(history, FailureHistory):
        history.recovered(reason)
