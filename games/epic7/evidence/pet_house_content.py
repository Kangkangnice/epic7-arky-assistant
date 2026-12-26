"""宠物小屋原图双锚点。前景和弹窗由调用方优先判定。"""

from dataclasses import replace

import numpy as np

from auto_game_unified.core.recognition_trace import trace_content_search
from auto_game_unified.core.frame_geometry import ContentSearchRegion
from auto_game_unified.core.battle_supervisor import valid_game_frame_content
from auto_game_unified.core.vision_session import read_profile_atom
from auto_game_unified.core.visual_evidence import AtomEvidence
from auto_game_unified.games.epic7.evidence.pet_adoption import HOUSE_ADOPT_BUTTON, HOUSE_TITLE


def _anchor_score(render: np.ndarray, atom: AtomEvidence, template: np.ndarray) -> float | None:
    region = ContentSearchRegion((60, 0, 240, 93) if atom is HOUSE_TITLE else (1150, 938, 380, 120))
    with trace_content_search(render, region) as pixels:
        size = pixels.shape[1], pixels.shape[0]
        local = replace(atom, region=(0, 0, *size), reference_size=size, prefer_content_view=False)
        hit = read_profile_atom(pixels, local, template).candidate
    return None if hit is None else hit.score


def observe_pet_house_anchors_content(
    render: np.ndarray, title: np.ndarray, adopt_button: np.ndarray,
) -> float | None:
    """同帧双命中时返回标题分数。未命中不证明遮罩消失，命中不授权输入。"""
    if not valid_game_frame_content(render):
        return None
    score = _anchor_score(render, HOUSE_TITLE, title)
    if score is None or _anchor_score(render, HOUSE_ADOPT_BUTTON, adopt_button) is None:
        return None
    return score
