"""Epic7 视觉证据诊断：将证据画像应用于当前帧，输出诊断包。

本模块负责游戏画像检查，通用写图与 JSON 由 core 负责，依赖方向为 games→core。
诊断失败仅记录附带错误，不覆盖原始业务失败原因。
"""

from __future__ import annotations

from dataclasses import asdict, dataclass, field, replace
import math
import os
from pathlib import Path
from typing import Any, Mapping, Sequence

import numpy as np

from auto_game_unified.core import frame_geometry
from auto_game_unified.core.evidence_diagnostics import evidence_entries, write_evidence_diagnostic
from auto_game_unified.core.failure_history import FAILURE_WINDOW_ENV, FailureHistory
from auto_game_unified.core.matcher import Match, best_match_with_fallback, load_template
from auto_game_unified.core.recognition_trace import CONTENT_PIXELS, recognition_scope
from auto_game_unified.core.visual_evidence import EvidenceTruth
from auto_game_unified.core.vision_session import NativeAtomReading, combine_native_readings, read_profile_atom
from auto_game_unified.games.epic7.battle_controls import visible_auto_glyph
from auto_game_unified.games.epic7.evidence.common import (
    AtomEvidence,
    AtomObservation,
    EvidenceProfile,
    EvidenceState,
)
from auto_game_unified.games.epic7.shared_text import read_literal_atom


@dataclass(frozen=True)
class ProfileInspection:
    atoms: dict[str, AtomObservation]
    pages: dict[str, EvidenceState]
    candidate_details: dict[str, list[dict[str, Any]]] = field(default_factory=dict)
    strict_pages: dict[str, EvidenceState] = field(default_factory=dict)
    atom_truths: dict[str, EvidenceTruth] = field(default_factory=dict)


def _bounded_legacy_region(atom: AtomEvidence) -> tuple[int, int, int, int] | None:
    if atom.reference_size != frame_geometry.REFERENCE_SIZE:
        return None
    x, y, w, h = atom.region
    ref_w, ref_h = frame_geometry.REFERENCE_SIZE
    clipped = (x, y, min(w, ref_w - x), min(h, ref_h - y))
    if clipped == (0, 0, ref_w, ref_h) or frame_geometry.clip_legacy_region_to_render(clipped) is None:
        return None
    return clipped


def _in_reference(result: Match | None, origin: tuple[int, int]) -> Match | None:
    if result is None or origin == (0, 0):
        return result
    x, y = result.center
    return replace(result, center=(x + origin[0], y + origin[1]))


def inspect_profile(
    screen: np.ndarray,
    profile: EvidenceProfile,
    template_root: Path,
    *,
    content_pixels: bool = False,
) -> ProfileInspection:
    """Read bounded evidence; published measurements stay in the declared reference."""
    if content_pixels:
        frame_geometry.require_render_frame(screen)
    observations: dict[str, AtomObservation] = {}
    truths: dict[str, EvidenceTruth] = {}
    candidate_details: dict[str, list[dict[str, Any]]] = {}
    unsupported: set[str] = set()
    for key, atom in profile.atoms.items():
        if atom.ocr_literal:
            reading = read_literal_atom(screen, atom, content_pixels=content_pixels)
            match = reading.attempt.match
            if content_pixels:
                # Literal OCR returns original content pixels; diagnostics stay
                # in legacy canvas coordinates like the rest of this profile.
                match = None if match is None else replace(
                    match, center=(match.center[0], match.center[1] + frame_geometry.LEGACY_TOP)
                )
                candidate = None if reading.candidate is None else replace(
                    reading.candidate,
                    center=(reading.candidate.center[0],
                            reading.candidate.center[1] + frame_geometry.LEGACY_TOP),
                )
                reading = replace(reading, candidate=candidate,
                                  attempt=replace(reading.attempt, match=match))
            details: list[dict[str, Any]] = [{
                "template": str(template_root / atom.template_path), "mode": "ocr",
                "cardinality": atom.cardinality, "status": reading.truth.value,
                "attempt": asdict(reading.attempt),
                "match": asdict(match) if match is not None else None,
            }]
            candidate_details[key] = details
            truths[key] = reading.truth
            observations[key] = AtomObservation(
                key=key, template=str(template_root / atom.template_path),
                config=profile.config_path, region=atom.region,
                reference_size=atom.reference_size, threshold=atom.threshold,
                observed=reading.truth is EvidenceTruth.PRESENT,
                score=match.score if match is not None else None,
                center=match.center if match is not None else None,
                scale=2.0,
            )
            continue
        strict_atom = profile.strict_native or atom.strict_native
        template_path = template_root / atom.template_path
        best: Match | None = None
        best_path = template_path
        details = []
        complete = True
        strict_readings: list[NativeAtomReading | None] = []
        variant_paths: list[Path] = []
        measurement = screen
        measurement_atom = atom
        origin = (0, 0)
        if content_pixels:
            region = _bounded_legacy_region(atom)
            window = frame_geometry.render_roi_for_legacy_region(screen, region) if region is not None else None
            if window is None:
                unsupported.add(key)
                details.append({"status": "unknown", "reason": "unsupported_content_region"})
                candidate_details[key] = details
                truths[key] = EvidenceTruth.UNKNOWN
                observations[key] = AtomObservation(
                    key, str(template_path), profile.config_path, atom.region,
                    atom.reference_size, atom.threshold, False, None, None,
                )
                continue
            measurement = window.pixels
            size = measurement.shape[1], measurement.shape[0]
            origin = frame_geometry.visible_reference_region(atom.region)[:2]
            measurement_atom = replace(
                atom, region=(0, 0, *size), reference_size=size, prefer_content_view=False,
            )

        # Each configured representation/variant contributes independently to
        # the observation. Keep every score for diagnosis, not just the winner.
        for relative in (atom.template_path, *atom.alt_template_paths):
            path = template_root / relative
            variant_paths.append(path)
            if not path.is_file() and (strict_atom or not atom.required):
                complete = False
                strict_readings.append(None)
                details.append({"template": str(path), "status": "missing", "match": None})
                continue
            template = load_template(str(path))
            if content_pixels and key in ("auto_off", "auto_on"):
                template = visible_auto_glyph(template)
            if strict_atom:
                reading = read_profile_atom(measurement, measurement_atom, template, template_path=relative)
                if content_pixels:
                    reading = replace(reading, candidate=_in_reference(reading.candidate, origin), attempt=replace(
                        reading.attempt, match=_in_reference(reading.attempt.match, origin),
                        alternative=_in_reference(reading.attempt.alternative, origin),
                    ))
                strict_readings.append(reading)
                match = reading.attempt.match
                details.append({
                    "template": str(path), "mode": atom.match_mode, "cardinality": atom.cardinality,
                    "status": reading.truth.value, "attempt": asdict(reading.attempt),
                    "match": asdict(match) if match is not None else None,
                })
                if match is not None and math.isfinite(match.score) and (
                    best is None or match.score > best.score
                ):
                    best, best_path = match, path
                continue
            match = _in_reference(best_match_with_fallback(
                key, measurement, template, atom.threshold, region=measurement_atom.region,
                reference_size=measurement_atom.reference_size, mode=atom.match_mode,
            ), origin)
            valid = match is not None and math.isfinite(match.score)
            if not valid:
                complete = False
            details.append({
                "template": str(path), "mode": atom.match_mode, "cardinality": atom.cardinality,
                "status": "measured" if valid else "unknown",
                "match": asdict(match) if valid and match is not None else None,
            })
            if match is not None and valid and (best is None or match.score > best.score):
                best, best_path = match, path
        candidate_details[key] = details
        observed = best is not None and best.score >= atom.threshold
        truths[key] = (
            EvidenceTruth.PRESENT if observed else
            EvidenceTruth.ABSENT if complete else EvidenceTruth.UNKNOWN
        )
        if strict_atom:
            group = combine_native_readings(
                tuple(strict_readings), (frame_geometry.REFERENCE_SIZE if content_pixels
                                         else (screen.shape[1], screen.shape[0])),
                atom.reference_size, cardinality=atom.cardinality,
            )
            truths[key] = group.truth
            observed = group.truth is EvidenceTruth.PRESENT
            if group.selected_index is not None:
                selected = strict_readings[group.selected_index]
                if selected is not None:
                    best, best_path = selected.attempt.match, variant_paths[group.selected_index]
            if group.rejection is not None:
                details.append({"group_status": group.truth.value, "rejection": group.rejection})
        observations[key] = AtomObservation(
            key=key, template=str(best_path), config=profile.config_path,
            region=atom.region, reference_size=atom.reference_size,
            threshold=atom.threshold, observed=observed,
            score=best.score if best is not None else None,
            center=best.center if best is not None else None,
            scale=best.scale if best is not None else None,
        )
    strict_pages = {page.key: page.evaluate_strict(truths) for page in profile.pages}
    pages = dict(strict_pages) if profile.strict_native else profile.evaluate_pages(observations)
    if unsupported:
        for page in profile.pages:
            if pages.get(page.key) is EvidenceState.SAFE and any(key in unsupported for key in page.forbidden):
                pages[page.key] = EvidenceState.UNKNOWN
        if profile.page_evaluator is not None:
            pages = {key: EvidenceState.UNKNOWN if value is EvidenceState.SAFE else value
                     for key, value in pages.items()}
    # Custom page evaluators can impose additional constraints. Never report
    # SAFE if their existing verdict is not SAFE.
    for key, state in strict_pages.items():
        if pages.get(key) is EvidenceState.UNSAFE:
            strict_pages[key] = EvidenceState.UNSAFE
        elif state is EvidenceState.SAFE and pages.get(key) is not EvidenceState.SAFE:
            strict_pages[key] = EvidenceState.UNKNOWN
    return ProfileInspection(observations, pages, candidate_details, strict_pages, truths)



def save_runtime_evidence_diagnostic(
    runtime: Any,
    screen: np.ndarray,
    profile: EvidenceProfile | None,
    *,
    legacy_path: Path,
    mode: str,
    action: str,
    source: str,
    targets: Sequence[str],
    attempt: int,
    conclusion: str,
    content_pixels: bool = False,
) -> Path | None:
    """Add a self-contained evidence pack beside an existing diagnostic PNG.

    This is deliberately best-effort: evidence collection must never replace
    the original route failure with a secondary diagnostics error.
    """
    if (
        getattr(runtime, "diagnostic_dir", None) is None
        or profile is None
        or profile.template_root is None
    ):
        return None
    try:
        diagnostic_root = Path(runtime.diagnostic_dir)
        if legacy_path.is_absolute():
            resolved_legacy = legacy_path
        elif legacy_path.is_file():
            resolved_legacy = legacy_path.resolve()
        else:
            resolved_legacy = diagnostic_root / legacy_path
        history = getattr(runtime, "failure_history", None)
        buffered = bool(os.environ.get(FAILURE_WINDOW_ENV)) and isinstance(history, FailureHistory)
        if not buffered and not resolved_legacy.is_file():
            return None
        # Keep this payload independent of operation images and their click coordinates.
        evidence_screen = screen
        if not content_pixels and all(
            _bounded_legacy_region(atom) is not None for atom in profile.atoms.values()
        ):
            render = frame_geometry.canonical_render_view(screen)
            if render is not None:
                evidence_screen = render
                content_pixels = True
        # 诊断复测与业务执行的识别记录分开，避免覆盖实际决策帧的测量记录。
        with recognition_scope():
            inspection = inspect_profile(evidence_screen, profile, profile.template_root,
                                         content_pixels=content_pixels)
        # 显式标注：三个键的值类型不同（str / dict[str, Any] / dict[str, str]），不标的话
        # mypy 会推成 dict[str, object]，与 write_evidence_diagnostic 的参数类型对不上。
        evidence: dict[str, Mapping[str, Any]] = {
            "profile": {
                "config": profile.config_path,
                "template_root": str(profile.template_root),
            },
            "atoms": {
                key: {
                    **asdict(observation),
                    "truth": inspection.atom_truths.get(key, EvidenceTruth.UNKNOWN).value,
                    "observed": (
                        None if inspection.atom_truths.get(key, EvidenceTruth.UNKNOWN) is EvidenceTruth.UNKNOWN
                        else inspection.atom_truths[key] is EvidenceTruth.PRESENT
                    ),
                }
                for key, observation in inspection.atoms.items()
            },
            "candidate_details": inspection.candidate_details,
            "strict_pages": {
                key: {"state": state.value}
                for key, state in inspection.strict_pages.items()
            },
            "pages": {
                key: {"state": state.value}
                for key, state in inspection.pages.items()
            },
        }
        tracker = getattr(runtime, "vision_tracker", None)
        if tracker is not None:
            evidence["vision_session"] = tracker.snapshot()
        arguments: dict[str, Any] = dict(mode=mode, action=action, source=source, targets=targets,
                         attempt=attempt, evidence=evidence, conclusion=conclusion)
        if content_pixels:
            arguments["image_coordinate_space"] = CONTENT_PIXELS
            arguments["evidence_coordinate_space"] = "legacy_canvas_px"
        if buffered and isinstance(history, FailureHistory):
            history.retain_evidence(resolved_legacy, evidence_entries(evidence_screen, **arguments))
            output = resolved_legacy.with_suffix("") / "evidence.json"
            runtime.log(f"已缓存视觉证据 {resolved_legacy.stem}")
        else:
            output = write_evidence_diagnostic(resolved_legacy.with_suffix(""), evidence_screen, **arguments)
            runtime.log(f"已保存视觉证据包 {output}")
        return output
    except Exception as error:  # diagnostics must not mask the business failure
        try:
            runtime.log(f"视觉证据诊断失败：{error}")
        except Exception:
            pass
        return None
