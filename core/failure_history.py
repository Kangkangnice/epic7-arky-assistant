"""Keep the captures leading up to an unresolved failure and its last observation."""

from collections import OrderedDict, deque
from contextlib import contextmanager
from dataclasses import dataclass
from hashlib import sha256
from io import BytesIO
from datetime import datetime
import json
import os
from pathlib import Path
from tempfile import NamedTemporaryFile
from typing import TYPE_CHECKING, Iterator
from weakref import ReferenceType, ref
from zipfile import ZIP_DEFLATED, ZIP_STORED, ZipFile

from auto_game_unified.core.account import ACCOUNT_ENV
from auto_game_unified.core.frame_geometry import require_render_frame
from auto_game_unified.core.logging_service import log_parts
from auto_game_unified.core.diagnostic_spool import STAGING_SUFFIX, spool_capacity
from auto_game_unified.core.recognition_trace import RecognitionEvent, frame_id, recognition_snapshot

if TYPE_CHECKING:
    import numpy as np
    from auto_game_unified.core.runtime import Runtime


FAILURE_WINDOW_ENV = "EPIC7_FAILURE_WINDOW"
DISABLED_SESSION = ":diagnostics-disabled:"
MAX_FRAMES = 5
MAX_OPERATIONS = 5
MAX_STACK_FRAMES = 32
# Worker session spool is bounded separately from the published reports.
SESSION_ARCHIVE_BYTES = 50_000_000
EXTRA_EVIDENCE_BYTES = 12_000_000
CHECKPOINT_BYTES = 5_000_000
UNKNOWN_POPUP_ARCHIVE = "unknown_popup_recovery.zip"
UNKNOWN_POPUP_EVIDENCE_BYTES = 12_000_000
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
        self._latest_source: ReferenceType[np.ndarray] | None = None
        self._latest_image_coordinate_space: str | None = None
        self._extra: OrderedDict[str, bytes] = OrderedDict()
        self._extra_size = 0
        self._extra_omitted: deque[str] = deque(maxlen=30)
        self._evidence: dict[str, bytes] = {}

    def retain_image(self, name: str, screen: "np.ndarray", *, unique: bool = False) -> bool:
        if unique and name in self._extra:
            return False
        data = encode_rgb_png(screen)
        if len(data) > EXTRA_EVIDENCE_BYTES:
            self._extra_omitted.append(name)
            return False
        old = self._extra.pop(name, None)
        if old is not None:
            self._extra_size -= len(old)
        while self._extra and self._extra_size + len(data) > EXTRA_EVIDENCE_BYTES:
            removed, value = self._extra.popitem(last=False)
            self._extra_size -= len(value)
            self._extra_omitted.append(removed)
        self._extra[name] = data
        self._extra_size += len(data)
        return True

    def retain_evidence(self, path: Path, entries: dict[str, bytes]) -> None:
        self.evidence_frame = path
        self._evidence = entries

    def has_retained_image(self, name: str) -> bool:
        return name in self._extra

    @contextmanager
    def operation_basis(self, screen: "np.ndarray") -> Iterator[None]:
        # Consume once: subsequent retries must identify their own observation.
        self._basis = screen
        try:
            yield
        finally:
            self._basis = None

    def record_operation(
        self, kind: str, action: str, parameters: dict[str, object], *, point_coordinate_space: str | None = None,
    ) -> None:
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
        image_coordinate_space = (
            self._latest_image_coordinate_space
            if (relation == "last_capture_only"
                or (basis is not None and self._latest_source is not None and self._latest_source() is basis))
            else None
        )
        coordinate_spaces = {}
        if image_coordinate_space is not None:
            coordinate_spaces["image_coordinate_space"] = image_coordinate_space
        if point_coordinate_space is not None:
            coordinate_spaces["point_coordinate_space"] = point_coordinate_space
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
            **coordinate_spaces,
        }, screen))
        # Once actual inputs exist, historical polling frames are redundant.
        # Preserve the first frozen observation and latest valid frame only.
        if self._recent.maxlen != 1:
            self._recent = deque(self._recent, maxlen=1)
            if self._before_retry:
                self._before_retry = self._before_retry[-1:]

    def _archive_operations(self, entries: dict[str, bytes]) -> list[dict[str, object]]:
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
                    entries[name] = encoded.tobytes()
                    images[key] = name
                metadata["image"] = name
            result.append(metadata)
        return result

    def observe(self, screen: "np.ndarray", *, image_coordinate_space: str | None = None) -> None:
        self._latest_source = ref(screen) if image_coordinate_space is not None else None
        self._latest_image_coordinate_space = image_coordinate_space
        self.evidence_frame = None
        self._evidence = {}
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
        if session_file == DISABLED_SESSION:
            return
        route = directory.name.removeprefix("epic7_")
        destination: Path | None
        if snapshot_kind is not None:
            if not session_file:
                return
            first = Path(session_file)
            if first.is_file():
                return
            destination = first.with_name("latest_run.zip")
        else:
            destination = (_session_destination(Path(session_file), route)
                           if session_file else directory / "last_failure.zip")
        if destination is None:
            return
        destination.parent.mkdir(parents=True, exist_ok=True)
        entries: dict[str, bytes] = dict(self._extra)
        operations = self._archive_operations(entries)
        metadata = {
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
            "memory_omitted_entries": list(self._extra_omitted),
        }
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
            entries[f"frames/{index:02d}_{stamp}.png"] = encoded.tobytes()
        if log_path is not None:
            for path in log_parts(log_path, backups=1):
                entries[f"logs/{path.name}"] = path.read_bytes()
        if self._evidence:
            entries.update({f"evidence/{name}": content for name, content in self._evidence.items()})
        elif self.evidence_frame:
            for name in ("evidence.json", "screen.png", "source.png", "target.png"):
                path = self.evidence_frame.with_suffix("") / name
                if path.is_file():
                    entries[f"evidence/{name}"] = path.read_bytes()

        # The worker owns this temporary directory; route writes are sequential.
        # A latest-run snapshot must not crowd out a later fault.
        if session_file:
            first = Path(session_file)
            latest_path = first.with_name("latest_run.zip")
            if snapshot_kind is not None and first.exists():
                return
            checkpoint = first.with_name("current_checkpoint.zip")
            siblings = [path for path in [first, *additional_incident_paths(first), latest_path, checkpoint]
                        if path != destination and path.is_file()]
            if snapshot_kind is None and latest_path in siblings:
                latest_path.unlink()
                siblings.remove(latest_path)
            available = SESSION_ARCHIVE_BYTES - sum(path.stat().st_size for path in siblings)
            # Leave room for subsequent routes' metadata, even if the first
            # failure contains unusually large full-screen images.
            if destination == first or snapshot_kind is not None:
                available = min(available, SESSION_ARCHIVE_BYTES * 9 // 10)
        else:
            available = SESSION_ARCHIVE_BYTES
        _publish_incident(destination, metadata, entries, available)


def encode_rgb_png(screen: "np.ndarray") -> bytes:
    import cv2

    ok, encoded = cv2.imencode(".png", cv2.cvtColor(screen, cv2.COLOR_RGB2BGR))
    if not ok:
        raise OSError("诊断帧编码失败")
    return encoded.tobytes()


def save_crash_checkpoint(first: Path, route: str, screen: "np.ndarray") -> None:
    """One current-session, single-frame ZIP, never a standalone image."""
    destination = first.with_name("current_checkpoint.zip")
    siblings = [first, *additional_incident_paths(first), first.with_name("latest_run.zip")]
    available = min(CHECKPOINT_BYTES, SESSION_ARCHIVE_BYTES -
                    sum(path.stat().st_size for path in siblings if path.is_file()))
    if available <= 0:
        return
    metadata = {
        "route": route, "error": "", "snapshot_kind": "checkpoint",
        "captured_at": datetime.now().isoformat(timespec="microseconds"),
        "evidence_dir": "", "operations": [],
        "worker_account": os.environ.get(ACCOUNT_ENV, ""),
    }
    _publish_incident(destination, metadata, {"frames/checkpoint.png": encode_rgb_png(screen)}, available)



def save_unknown_popup_evidence(first: Path, context: str, screen: "np.ndarray") -> str:
    """Persist the exact pre-close frame for the *whole* worker session.

    Never replace old evidence on overflow. No input is admitted until this
    returns successfully; unlike rotating diagnostic samples, later routes
    and snapshots cannot evict these images.
    """
    require_render_frame(screen)
    destination = first.with_name(UNKNOWN_POPUP_ARCHIVE)
    now = datetime.now()
    image = encode_rgb_png(screen)
    with spool_capacity(destination, SESSION_ARCHIVE_BYTES) as available:
        entries: dict[str, bytes] = {}
        if destination.exists():
            with ZipFile(destination) as previous:
                entries = {name: previous.read(name) for name in previous.namelist()}
        stem = f"unknown_popups/{now:%Y%m%d_%H%M%S_%f}_{len(entries)//2 + 1:03d}"
        path = stem + ".png"
        entries[path] = image
        entries[stem + ".json"] = json.dumps({
            "context": context,
            "captured_at": now.isoformat(timespec="microseconds"),
            "image": path,
            "image_coordinate_space": "game_content_px",
        }, ensure_ascii=False).encode("utf-8")
        with BytesIO() as buffer:
            with ZipFile(buffer, "w", compression=ZIP_DEFLATED) as archive:
                for name, data in entries.items():
                    archive.writestr(name, data, compress_type=ZIP_STORED if name.endswith(".png") else ZIP_DEFLATED)
            data = buffer.getvalue()
        old_size = destination.stat().st_size if destination.exists() else 0
        if len(data) > UNKNOWN_POPUP_EVIDENCE_BYTES or len(data) + old_size > available:
            raise OSError("未知弹窗证据容量不足，未允许关闭")
        destination.parent.mkdir(parents=True, exist_ok=True)
        with NamedTemporaryFile(dir=destination.parent, suffix=STAGING_SUFFIX, delete=False) as tmp:
            staging = Path(tmp.name)
        try:
            staging.write_bytes(data)
            staging.replace(destination)
        finally:
            staging.unlink(missing_ok=True)
    return path


def read_unknown_popup_evidence(first: Path) -> dict[str, bytes]:
    """Read session-wide before-close evidence, independent of latest_run."""
    destination = first.with_name(UNKNOWN_POPUP_ARCHIVE)
    if not destination.is_file():
        return {}
    with ZipFile(destination) as archive:
        return {name: archive.read(name) for name in archive.namelist()
                if name.startswith("unknown_popups/")}

def _publish_incident(destination: Path, metadata: dict, entries: dict[str, bytes],
                      available: int) -> None:
    with spool_capacity(destination, available) as limit:
        data = _bounded_incident(metadata, entries, limit)
        # Do not temporarily double the reserved disk usage on replacement.
        destination.unlink(missing_ok=True)
        with NamedTemporaryFile(dir=destination.parent, suffix=STAGING_SUFFIX, delete=False) as tmp:
            staging = Path(tmp.name)
        try:
            staging.write_bytes(data)
            staging.replace(destination)
        finally:
            staging.unlink(missing_ok=True)


def _bounded_incident(metadata: dict, entries: dict[str, bytes], limit: int) -> bytes:
    """Fit actual ZIP bytes; never rescale or JPEG-encode evidence to save space."""
    if limit <= 0:
        raise OSError("临时诊断容量已耗尽")
    remaining = dict(entries)
    omitted: list[str] = []
    frames = sorted(name for name in entries if name.startswith("frames/"))
    def priority(name: str) -> tuple[int, str]:
        if name.startswith("logs/") and name.endswith(".1"):
            return (0, name)
        if name.startswith("samples/"):
            return (0, name)
        if name.startswith("operations/"):
            return (1, name)
        if name.startswith("frames/") and name != frames[-1]:
            return (2, name)
        if name.startswith("logs/"):
            return (3, name)
        if name.endswith(("/source.png", "/target.png")):
            return (4, name)
        if name == "evidence/screen.png":
            return (6, name)
        return (5, name)
    optional = sorted((name for name in entries if name != "evidence/evidence.json"), key=priority)
    while True:
        manifest = dict(metadata)
        manifest["operations"] = [
            {**item, "image": None, "image_status": "omitted_capacity"}
            if item.get("image") in omitted else item
            for item in metadata["operations"]
        ]
        manifest["omitted_entries"] = [{"path": name, "reason": "session_capacity"}
                                       for name in omitted]
        with BytesIO() as buffer:
            with ZipFile(buffer, "w", compression=ZIP_DEFLATED) as archive:
                archive.writestr("incident.json", json.dumps(manifest, ensure_ascii=False))
                for name, content in remaining.items():
                    archive.writestr(name, content,
                                     compress_type=ZIP_STORED if name.endswith(".png") else ZIP_DEFLATED)
            if buffer.tell() <= limit:
                return buffer.getvalue()
        if not optional:
            raise OSError("临时诊断容量不足以保存故障清单")
        name = optional.pop(0)
        del remaining[name]
        omitted.append(name)


@contextmanager
def operation_basis(runtime: "Runtime", screen: "np.ndarray | None") -> Iterator[None]:
    history = getattr(runtime, "failure_history", None)
    bind = getattr(runtime, "bind_operation_basis", None)
    previous = bind(screen) if bind is not None else None
    try:
        if isinstance(history, FailureHistory) and screen is not None:
            with history.operation_basis(screen):
                yield
        else:
            yield
    finally:
        if bind is not None:
            bind(previous)


def freeze_before_retry(runtime: "Runtime", reason: str, detail: str = "") -> None:
    history = getattr(runtime, "failure_history", None)
    if isinstance(history, FailureHistory):
        history.freeze(reason, detail)


def retry_recovered(runtime: "Runtime", reason: str) -> None:
    history = getattr(runtime, "failure_history", None)
    if isinstance(history, FailureHistory):
        history.recovered(reason)
