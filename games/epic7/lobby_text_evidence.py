"""大厅右侧文字入口的背景无关候选：模板低通给位置，限区 OCR 给文字身份。

只在大厅语境调用：导航页身份在 ``lobby_story_tight_white`` 主证据成立且
现有辅锚点全缺席时，或转场调用方已确认来源页是 ``lobby``。
不动通用匹配器与既有模板；低通候选仍使用 ``confirm_text_template`` 的
「候选位置与限区文字一致」规则，OCR 不产生点击坐标。

阈值标定（实机画面）：
- 竞技场：从现有 ``lobby_arena`` 裁白色字迹外接框 + 4px 边距，0.86；
- 战斗：``lobby_battle`` 原模板，0.82；
- 支线故事：``lobby_side_story_text_white`` 原模板，0.90。
- 每日商店：现有入口原模板，0.85，仅已确认大厅时调用。
中心修正用于恢复同一文字入口的实测点击落点。
"""

from __future__ import annotations

from typing import Protocol

import numpy as np

from auto_game_unified.core import frame_geometry
from auto_game_unified.core.matcher import Match
from auto_game_unified.core.recognition_trace import trace_content_search
from auto_game_unified.games.epic7.shared_text import confirm_text_template


class _LobbyTextTemplates(Protocol):
    lobby_arena: np.ndarray
    lobby_battle: np.ndarray
    lobby_side_story_text_white: np.ndarray
    daily_store_entry: np.ndarray


LOBBY_TEXT_ANCHORS: frozenset[str] = frozenset(
    {"lobby_arena", "lobby_battle", "lobby_side_story", "daily_store_entry"}
)

BATTLE_CONTENT_REGION = frame_geometry.ContentSearchRegion((1650, 378, 270, 220))
STORY_CONTENT_REGION = frame_geometry.ContentSearchRegion((1450, 168, 470, 200))
ARENA_CONTENT_REGION = frame_geometry.ContentSearchRegion((1600, 468, 320, 220))
DAILY_STORE_CONTENT_REGION = frame_geometry.ContentSearchRegion((1690, 695, 222, 187))
LOBBY_CONTENT_REGIONS = {
    "lobby_story": STORY_CONTENT_REGION,
    "lobby_story_tight_white": STORY_CONTENT_REGION,
    "lobby_battle": BATTLE_CONTENT_REGION,
    "lobby_arena": ARENA_CONTENT_REGION,
    "lobby_side_story": frame_geometry.ContentSearchRegion((1600, 298, 320, 220)),
    "daily_store_entry": DAILY_STORE_CONTENT_REGION,
}

_ARENA_GLYPH_PAD = 4
_ARENA_THRESHOLD = 0.86
_BATTLE_THRESHOLD = 0.82
_SIDE_STORY_THRESHOLD = 0.90
DAILY_STORE_THRESHOLD = 0.85

# 相对模板匹配中心的实测修正，与导航层点击偏移保持一致。
_CENTER_ADJUST: dict[str, tuple[int, int]] = {
    "lobby_arena": (-7, 13),
    "lobby_battle": (0, 0),
    "lobby_side_story": (-3, -17),
}


def _glyph_crop(template: np.ndarray, pad: int) -> np.ndarray | None:
    """裁掉模板里的半透明底板，只保留白色文字外接框及固定边距。"""
    if template.ndim != 3 or template.shape[2] != 3 or not template.size:
        return None
    white = template.min(axis=2) >= 200
    if not white.any():
        return None
    rows, cols = np.nonzero(white)
    top = max(0, int(rows.min()) - pad)
    bottom = min(template.shape[0], int(rows.max()) + 1 + pad)
    left = max(0, int(cols.min()) - pad)
    right = min(template.shape[1], int(cols.max()) + 1 + pad)
    return template[top:bottom, left:right]


def locate_lobby_text_anchor(
    screen: np.ndarray,
    anchor: str,
    templates: _LobbyTextTemplates,
) -> Match | None:
    """尝试大厅文字入口的抗背景候选；不满足条件返回 None。"""
    if anchor == "lobby_arena":
        template = _glyph_crop(templates.lobby_arena, _ARENA_GLYPH_PAD)
        if template is None:
            return None
        literal, threshold = "竞技场", _ARENA_THRESHOLD
    elif anchor == "lobby_battle":
        return locate_lobby_battle(screen, templates.lobby_battle)
    elif anchor == "daily_store_entry":
        x, y, width, height = DAILY_STORE_CONTENT_REGION.rect
        with trace_content_search(screen, DAILY_STORE_CONTENT_REGION) as pixels:
            match = confirm_text_template(
                pixels, templates.daily_store_entry, (0, 0, width, height), "商店",
                (width, height), threshold=DAILY_STORE_THRESHOLD, white_text=True,
            )
        return None if match is None else Match(
            (x + match.center[0], y + match.center[1]), match.score, match.scale,
        )
    elif anchor == "lobby_side_story":
        template = templates.lobby_side_story_text_white
        literal, threshold = "支线故事", _SIDE_STORY_THRESHOLD
    else:
        return None

    roi = frame_geometry.read_content_roi(screen, LOBBY_CONTENT_REGIONS[anchor])
    offset_x, offset_y = roi.origin
    screen = roi.pixels
    reference_size = screen.shape[1], screen.shape[0]
    region = (0, 0, *reference_size)
    match = confirm_text_template(
        screen, template, region, literal, reference_size, threshold=threshold
    )
    if match is None:
        return None
    dx, dy = _CENTER_ADJUST[anchor]
    return Match(
        center=(match.center[0] + dx + offset_x, match.center[1] + dy + offset_y),
        score=match.score,
        scale=match.scale,
    )


def battle_content_region() -> tuple[int, int, int, int]:
    """Search rectangle in content coordinates, clipped to the actual game."""
    return BATTLE_CONTENT_REGION.rect


def locate_lobby_battle(render: np.ndarray, template: np.ndarray) -> Match | None:
    """Native Battle fallback: a visual position corroborated by exact text.

    The existing white-text reader retries the real region at a smaller scale
    if 2x misses a literal. It keeps uniqueness, confidence and alignment
    checks at every scale without injecting any pixels into the frame.
    """
    x, y, width, height = BATTLE_CONTENT_REGION.rect
    # Report both match and OCR observations on the registered original image.
    with trace_content_search(render, BATTLE_CONTENT_REGION) as pixels:
        match = confirm_text_template(
            pixels, template, (0, 0, width, height), "战斗",
            (width, height), threshold=_BATTLE_THRESHOLD, white_text=True,
        )
    if match is None:
        return None
    return Match((x + match.center[0], y + match.center[1]), match.score, match.scale)
