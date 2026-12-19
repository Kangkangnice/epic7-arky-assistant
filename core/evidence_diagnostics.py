"""Generic, read-only diagnostics writer for visual evidence.

⚠️ 这里**只放与游戏无关的写盘逻辑**（图 + JSON）。Epic7 的「证据画像」检查
（``inspect_profile`` / ``save_runtime_evidence_diagnostic``）在
``games/epic7/evidence/diagnostics.py``；core 不反向依赖 games。
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any, Mapping, Sequence

import numpy as np

from auto_game_unified.core.failure_history import encode_rgb_png


def _crop(
    screen: np.ndarray,
    region: tuple[int, int, int, int],
) -> np.ndarray:
    x, y, width, height = region
    x1 = max(0, min(screen.shape[1], x))
    y1 = max(0, min(screen.shape[0], y))
    x2 = max(x1, min(screen.shape[1], x + width))
    y2 = max(y1, min(screen.shape[0], y + height))
    return screen[y1:y2, x1:x2]


def evidence_entries(
    screen: np.ndarray,
    *,
    mode: str,
    action: str,
    source: str,
    targets: Sequence[str],
    attempt: int,
    evidence: Mapping[str, Mapping[str, Any]],
    conclusion: str,
    source_region: tuple[int, int, int, int] | None = None,
    target_region: tuple[int, int, int, int] | None = None,
    image_coordinate_space: str | None = None,
    evidence_coordinate_space: str | None = None,
) -> dict[str, bytes]:
    if image_coordinate_space != evidence_coordinate_space and (
        source_region is not None or target_region is not None
    ):
        raise ValueError("cannot crop a diagnostic image with a different evidence coordinate space")
    entries = {"screen.png": encode_rgb_png(screen)}
    if source_region is not None:
        entries["source.png"] = encode_rgb_png(_crop(screen, source_region))
    if target_region is not None:
        entries["target.png"] = encode_rgb_png(_crop(screen, target_region))

    payload = {
        "mode": mode,
        "action": action,
        "source": source,
        "targets": list(targets),
        "attempt": attempt,
        "evidence": evidence,
        "conclusion": conclusion,
    }
    if image_coordinate_space is not None or evidence_coordinate_space is not None:
        payload["image_coordinate_space"] = image_coordinate_space
        payload["evidence_coordinate_space"] = evidence_coordinate_space
    entries["evidence.json"] = json.dumps(payload, ensure_ascii=False, indent=2).encode("utf-8")
    return entries


def write_evidence_diagnostic(directory: Path, screen: np.ndarray, **kwargs: Any) -> Path:
    entries = evidence_entries(screen, **kwargs)
    directory.mkdir(parents=True, exist_ok=True)
    for name, content in entries.items():
        (directory / name).write_bytes(content)
    return directory / "evidence.json"
