"""Bounded, context-local evidence for an environment check."""
from __future__ import annotations

from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass, field
from datetime import datetime, timezone
from time import perf_counter
from typing import Callable, Iterator
from uuid import uuid4


class ProbeError(RuntimeError):
    """Failure classified at its source, independent of localized text."""

    def __init__(self, message: str, code: str = "ENV-UNKNOWN"):
        super().__init__(message)
        self.code = code


@dataclass
class EnvironmentTrace:
    backend: str
    purpose: str
    detection_id: str = field(default_factory=lambda: uuid4().hex)
    started_at: str = field(default_factory=lambda: datetime.now(timezone.utc).isoformat())
    started: float = field(default_factory=perf_counter)
    events: list[dict] = field(default_factory=list)
    omitted_events: int = 0
    stage: str = "system"
    status: str = "incomplete"
    error_code: str | None = None
    _device_aliases: dict[str, str] = field(default_factory=dict)
    checkpoint: Callable[[str], None] | None = field(default=None, repr=False)

    def event(self, name: str, **fields: object) -> None:
        if len(self.events) >= 200:
            self.omitted_events += 1
            # Stage/status checkpoints still update the bounded snapshot.
            if self.checkpoint is not None:
                self.checkpoint(name)
            return
        self.events.append({
            **fields, "event": name, "stage": self.stage,
            "at_ms": round((perf_counter() - self.started) * 1000),
        })
        if self.checkpoint is not None:
            self.checkpoint(name)

    def snapshot(self) -> dict:
        return {
            "schema_version": 1, "detection_id": self.detection_id,
            "backend": self.backend, "purpose": self.purpose,
            "started_at": self.started_at, "status": self.status,
            "error_code": self.error_code, "last_stage": self.stage,
            "elapsed_ms": round((perf_counter() - self.started) * 1000),
            "events": list(self.events), "omitted_events": self.omitted_events,
        }


_ACTIVE: ContextVar[EnvironmentTrace | None] = ContextVar("environment_trace", default=None)


@contextmanager
def collect_environment(trace: EnvironmentTrace) -> Iterator[EnvironmentTrace]:
    token = _ACTIVE.set(trace)
    try:
        yield trace
    finally:
        _ACTIVE.reset(token)


def tracing_environment() -> bool:
    return _ACTIVE.get() is not None


def note(name: str, **fields: object) -> None:
    trace = _ACTIVE.get()
    if trace is not None:
        trace.event(name, **fields)


def stage(name: str) -> None:
    trace = _ACTIVE.get()
    if trace is not None:
        trace.stage = name
        trace.event("stage_started")


def finish_stage(**fields: object) -> None:
    note("stage_passed", **fields)


def device_alias(serial: str) -> str:
    trace = _ACTIVE.get()
    if trace is None:
        return "not-recorded"
    return trace._device_aliases.setdefault(serial, f"device-{len(trace._device_aliases) + 1}")
