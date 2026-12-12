"""Epic7 视觉证据诊断：将证据画像应用于当前帧，输出诊断包。

本模块负责游戏画像检查，通用写图与 JSON 由 core 负责，依赖方向为 games→core。
诊断失败仅记录附带错误，不覆盖原始业务失败原因。
"""

from __future__ import annotations

from dataclasses import asdict, dataclass, field
import math
import os
from pathlib import Path
from typing import Any, Mapping, Sequence

import numpy as np

from auto_game_unified.core.evidence_diagnostics import evidence_entries, write_evidence_diagnostic
from auto_game_unified.core.failure_history import FAILURE_WINDOW_ENV, FailureHistory
from auto_game_unified.core.matcher import Match, best_match_with_fallback, load_template
from auto_game_unified.core.recognition_trace import recognition_scope
from auto_game_unified.core.visual_evidence import EvidenceTruth
from auto_game_unified.core.vision_session import NativeAtomReading, combine_native_readings, read_profile_atom
from auto_game_unified.games.epic7.evidence.common import (
    AtomObservation,
    EvidenceProfile,
    EvidenceState,
)


@dataclass(frozen=True)
class ProfileInspection:
    atoms: dict[str, AtomObservation]
    pages: dict[str, EvidenceState]
    candidate_details: dict[str, list[dict[str, Any]]] = field(default_factory=dict)
    strict_pages: dict[str, EvidenceState] = field(default_factory=dict)
    atom_truths: dict[str, EvidenceTruth] = field(default_factory=dict)


def inspect_profile(
    screen: np.ndarray,
    profile: EvidenceProfile,
    template_root: Path,
) -> ProfileInspection:
    observations: dict[str, AtomObservation] = {}
    truths: dict[str, EvidenceTruth] = {}
    candidate_details: dict[str, list[dict[str, Any]]] = {}
    for key, atom in profile.atoms.items():
        strict_atom = profile.strict_native or atom.strict_native
        template_path = template_root / atom.template_path
        best: Match | None = None
        best_path = template_path
        details: list[dict[str, Any]] = []
        complete = True
        strict_readings: list[NativeAtomReading | None] = []
        variant_paths: list[Path] = []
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
            if strict_atom:
                reading = read_profile_atom(screen, atom, template, template_path=relative)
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
            match = best_match_with_fallback(
                key, screen, template, atom.threshold, region=atom.region,
                reference_size=atom.reference_size, mode=atom.match_mode,
            )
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
                tuple(strict_readings), (screen.shape[1], screen.shape[0]),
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
        # 诊断复测与业务执行的识别记录分开，避免覆盖实际决策帧的测量记录。
        with recognition_scope():
            inspection = inspect_profile(screen, profile, profile.template_root)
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
        arguments = dict(mode=mode, action=action, source=source, targets=targets,
                         attempt=attempt, evidence=evidence, conclusion=conclusion)
        if buffered and isinstance(history, FailureHistory):
            history.retain_evidence(resolved_legacy, evidence_entries(
                screen, mode=mode, action=action, source=source, targets=targets,
                attempt=attempt, evidence=evidence, conclusion=conclusion,
            ))
            output = resolved_legacy.with_suffix("") / "evidence.json"
            runtime.log(f"已缓存视觉证据 {resolved_legacy.stem}")
        else:
            output = write_evidence_diagnostic(resolved_legacy.with_suffix(""), screen, **arguments)
            runtime.log(f"已保存视觉证据包 {output}")
        return output
    except Exception as error:  # diagnostics must not mask the business failure
        try:
            runtime.log(f"视觉证据诊断失败：{error}")
        except Exception:
            pass
        return None
