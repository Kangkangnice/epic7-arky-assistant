"""Shared test-only evidence boundary for layered route verification.

L1 measures pixels using the real atom reader. L2 consumes immutable typed
measurements at the route's atom boundary. L3/L4 use real full-frame replay.
No production matcher, threshold, OCR implementation or input is replaced.
"""
from __future__ import annotations

from dataclasses import dataclass, replace
from types import MappingProxyType
from typing import Callable, Mapping

import numpy as np

from auto_game_unified.core.matcher import Match
from auto_game_unified.core.visual_evidence import AtomEvidence
from auto_game_unified.core.vision_session import NativeAtomReading


AtomReader = Callable[[np.ndarray, AtomEvidence, np.ndarray], NativeAtomReading]


@dataclass(frozen=True)
class ReferenceROI:
    """An exact crop at native reference geometry, with its original origin."""

    source_size: tuple[int, int]
    region: tuple[int, int, int, int]
    pixels: np.ndarray

    @classmethod
    def from_frame(cls, frame: np.ndarray, atom: AtomEvidence) -> ReferenceROI:
        if frame.ndim != 3 or frame.shape[2] != 3 or frame.dtype != np.uint8:
            raise ValueError("ROI requires a real RGB uint8 capture")
        size = (frame.shape[1], frame.shape[0])
        if size != atom.reference_size:
            raise ValueError("ROI requires native reference geometry")
        x, y, w, h = atom.region
        if min(x, y) < 0 or min(w, h) <= 0 or x + w > size[0] or y + h > size[1]:
            raise ValueError("ROI outside the declared native reference canvas")
        if atom.alt_template_paths:
            raise ValueError("Variant groups require separate equivalence proof")
        pixels = frame[y:y + h, x:x + w].copy()
        pixels.setflags(write=False)
        return cls(size, atom.region, pixels)

    def read(self, atom: AtomEvidence, template: np.ndarray, reader: AtomReader) -> NativeAtomReading:
        if atom.reference_size != self.source_size or atom.region != self.region:
            raise ValueError("ROI does not match the atom declaration")
        x, y, w, h = self.region
        if self.pixels.shape != (h, w, 3) or self.pixels.dtype != np.uint8:
            raise ValueError("ROI dimensions or pixel format are invalid")
        if atom.alt_template_paths:
            raise ValueError("Variant groups require separate equivalence proof")
        local = replace(atom, region=(0, 0, w, h), reference_size=(w, h))
        reading = reader(self.pixels, local, template)

        def restore(match: Match | None) -> Match | None:
            if match is None:
                return None
            return replace(match, center=(match.center[0] + x, match.center[1] + y))

        return replace(
            reading,
            attempt=replace(
                reading.attempt,
                match=restore(reading.attempt.match),
                alternative=restore(reading.attempt.alternative),
            ),
            candidate=restore(reading.candidate),
        )


@dataclass(frozen=True)
class MeasuredScene:
    """Actual atom measurements from one named frame in one backend context."""

    name: str
    backend: str
    readings: Mapping[str, NativeAtomReading]

    @classmethod
    def measure(cls, name, backend, frame, keys, reader):
        # Record each declared atom from the actual source. Missing or invalid
        # evidence is not silently converted into ABSENT.
        return cls(name, backend, MappingProxyType({
            key: reader(frame, key) for key in keys
        }))


class EvidenceScenario:
    """Run real state-machine logic without granting pixel access in L2."""

    def __init__(self, machine, scenes: Mapping[str, MeasuredScene], *, backend: str):
        self.machine = machine
        self.scenes = scenes
        self.backend = backend

    def advance(self, name: str, monkeypatch):
        scene = self.scenes[name]
        if scene.backend != self.backend:
            raise ValueError("Scene backend differs from the requested contract")
        # Deliberately not a valid capture. A route that needs more than its
        # declared atom interface must get a separately reviewed seam.
        token = np.zeros((1, 1, 3), dtype=np.uint8)
        token.setflags(write=False)

        def read(screen, key):
            assert screen is token, f"Unexpected replay input: {name}/{key}"
            assert key in scene.readings, f"Unmeasured atom: {name}/{key}"
            return scene.readings[key]

        with monkeypatch.context() as patch:
            patch.setattr(self.machine, "_read_atom", read)
            preview, _ = self.machine.preview(token)
            action = self.machine.next_action(token)
            assert preview == action, f"Preview changed the next action: {name}"
            return action
