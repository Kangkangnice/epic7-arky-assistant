"""Contracts for the shared route evidence seam; no production changes."""
from dataclasses import replace

import numpy as np
import pytest

from auto_game_unified.core.matcher import Match
from auto_game_unified.core.visual_evidence import AtomEvidence, EvidenceTruth
from auto_game_unified.core.vision_session import Attempt, NativeAtomReading
from auto_game_unified.tests.route_evidence import EvidenceScenario, MeasuredScene, ReferenceROI


def atom():
    return AtomEvidence("button", "button.png", (3, 4, 5, 6), 0.8, reference_size=(12, 12))


def test_roi_uses_exact_pixels_and_restores_all_coordinate_fields():
    frame = np.arange(12 * 12 * 3, dtype=np.uint8).reshape(12, 12, 3)
    definition = atom()
    crop = ReferenceROI.from_frame(frame, definition)
    expected_pixels = frame[4:10, 3:8].copy()
    frame[:] = 0

    def reader(pixels, local, template):
        assert np.array_equal(pixels, expected_pixels)
        assert not pixels.flags.writeable
        assert local == replace(definition, region=(0, 0, 5, 6), reference_size=(5, 6))
        candidate = Match((2, 3), 0.9)
        return NativeAtomReading(
            EvidenceTruth.PRESENT, Attempt("raw", 1.0, candidate, Match((4, 5), 0.85)),
            candidate,
        )

    result = crop.read(definition, np.ones((2, 2, 3), dtype=np.uint8), reader)
    assert result.candidate.center == (5, 7)
    assert result.attempt.match.center == (5, 7)
    assert result.attempt.alternative.center == (7, 9)


def test_roi_rejects_unproven_geometry_and_variants():
    frame = np.zeros((12, 12, 3), dtype=np.uint8)
    with pytest.raises(ValueError, match="native reference"):
        ReferenceROI.from_frame(frame, replace(atom(), reference_size=(24, 24)))
    with pytest.raises(ValueError, match="outside"):
        ReferenceROI.from_frame(frame, replace(atom(), region=(3, 4, 50, 60)))
    with pytest.raises(ValueError, match="Variant"):
        ReferenceROI.from_frame(frame, replace(atom(), alt_template_paths=("another.png",)))
    crop = ReferenceROI.from_frame(frame, atom())
    with pytest.raises(ValueError, match="declaration"):
        crop.read(replace(atom(), region=(1, 1, 5, 6)), frame, None)


def test_scenario_is_immutable_and_fails_on_new_atom_or_backend(monkeypatch):
    reading = NativeAtomReading(EvidenceTruth.ABSENT, Attempt("raw", 1.0, None))
    scene = MeasuredScene.measure("one", "pc", np.zeros((2, 2, 3)), ("known",),
                                  lambda frame, key: reading)

    class Machine:
        def _read_atom(self, frame, key):
            raise AssertionError("real reader must be restored")

        def preview(self, frame):
            return self.next_action(frame), None

        def next_action(self, frame):
            return self._read_atom(frame, "new")

    with pytest.raises(TypeError):
        scene.readings["known"] = None
    machine = Machine()
    with pytest.raises(ValueError, match="backend"):
        EvidenceScenario(machine, {"one": scene}, backend="emulator").advance("one", monkeypatch)
    with pytest.raises(AssertionError, match="Unmeasured atom"):
        EvidenceScenario(machine, {"one": scene}, backend="pc").advance("one", monkeypatch)
    with pytest.raises(AssertionError, match="restored"):
        machine._read_atom(None, "known")
