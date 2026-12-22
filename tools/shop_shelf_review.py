"""No-spend native Secret Shop pilot; never called by the retail task runner."""

from enum import Enum
from typing import Callable

import cv2
import numpy as np

from auto_game_unified.core.failure_history import operation_basis
from auto_game_unified.core.frame_geometry import require_render_frame
from auto_game_unified.core.supervisor import StableObservation
from auto_game_unified.games.epic7.evidence.shop_refresh import ShopPage
from auto_game_unified.games.epic7.shop_refresh import ShopRefreshRunner


class ShelfScrollReview(Enum):
    ENDPOINT_CONFIRMED = "endpoint_confirmed"
    ENDPOINT_UNCONFIRMED = "endpoint_unconfirmed"
    PATH_UNCONFIRMED = "path_unconfirmed"
    SHELF_LOST = "shelf_lost"


# Original-frame endpoints corresponding to the current normal scan.
_START, _END, _DURATION_MS = (1300, 798), (1300, 168), 500


def _native_shelf_displacement(before: np.ndarray, after: np.ndarray) -> int | None:
    """Verify one relative product-list displacement, not a physical endpoint."""
    require_render_frame(before)
    require_render_frame(after)
    # Use the icon/name side of the shelf. Price buttons and NPC chat do not
    # participate. Compare real overlap, never wrap or repeat edge pixels.
    first, second = [
        cv2.cvtColor(frame[108:1048, 650:1200:10], cv2.COLOR_RGB2GRAY).astype(np.float32)
        for frame in (before, after)
    ]
    scores: list[tuple[float, int]] = []
    for shift in range(-480, 481):
        start, end = max(0, -shift), min(len(first), len(first) - shift)
        a = first[start:end:4]
        b = second[start + shift:end + shift:4]
        a = a - a.mean(axis=0)
        b = b - b.mean(axis=0)
        denominator = float(np.sqrt(np.sum(a * a) * np.sum(b * b)))
        if denominator > 1.0:
            scores.append((float(np.sum(a * b) / denominator), shift))
    if not scores:
        return None
    score, shift = max(scores)
    alternative = max((value for value, y in scores if abs(y - shift) > 8), default=-1.0)
    # Replay calibration: real A/B/C ~.92, unrelated refresh substitute ~.68,
    # other plausible peaks ~.69. Unknown/ambiguous shifts must not advance.
    return shift if score >= .86 and score - alternative >= .10 else None


def review_native_shelf_descent(
    runner: ShopRefreshRunner,
    *,
    path_verified: Callable[[np.ndarray, tuple[int, int], tuple[int, int]], bool],
    bottom_witness: Callable[[np.ndarray], bool],
) -> ShelfScrollReview:
    """Exercise one non-transactional gesture; do not drive the retail state machine.

    The scene, path and endpoint are independent evidence. A bottom witness is
    a positive observation of the list boundary, not elapsed time, relative
    motion, a repeated image or the absence of a scrollbar.
    """
    runtime = runner.runtime
    if not runner._uses_original_capture() or runtime.dry_run:
        return ShelfScrollReview.PATH_UNCONFIRMED
    source = runtime.capture()
    require_render_frame(source)
    baseline = runner._observe(source)
    if baseline.page is not ShopPage.SHOP or not baseline.list_fingerprint:
        return ShelfScrollReview.SHELF_LOST
    if not path_verified(source, _START, _END):
        return ShelfScrollReview.PATH_UNCONFIRMED
    popup_count = runtime.network_popup_clicks
    with operation_basis(runtime, source):
        runtime.swipe(
            _START, _END, _DURATION_MS, "shop-review-scroll-bottom", content_pixels=True,
        )
    deadline = runner.now() + runner.transaction_timeout
    stable = StableObservation(required=2)
    accepted_signature = None
    while runner.now() < deadline:
        frame = runtime.capture()
        require_render_frame(frame)
        observation = runner._observe(frame)
        if observation.page is not ShopPage.SHOP or runtime.network_popup_clicks != popup_count:
            return ShelfScrollReview.SHELF_LOST
        if not observation.list_fingerprint or observation.list_fingerprint == baseline.list_fingerprint:
            stable.reset()
            accepted_signature = None
        else:
            signature = (
                f"{observation.list_fingerprint}:{runner._observation_signature(observation)}"
            )
            if accepted_signature != signature:
                accepted_signature = None
            if bottom_witness(frame):
                shift = _native_shelf_displacement(source, frame)
                if shift is not None and shift < -8:
                    accepted_signature = signature
            if stable.update(signature) and accepted_signature == signature:
                return ShelfScrollReview.ENDPOINT_CONFIRMED
        runner.sleep(runner.poll_seconds)
    return ShelfScrollReview.ENDPOINT_UNCONFIRMED
