"""宠物小屋原图双锚点。仅供只读对照，前景和弹窗仍由调用方优先判定。"""

from dataclasses import replace

import numpy as np

from auto_game_unified.core import frame_geometry
from auto_game_unified.core.battle_supervisor import valid_game_frame_content
from auto_game_unified.core.vision_session import read_profile_atom
from auto_game_unified.core.visual_evidence import AtomEvidence
from auto_game_unified.games.epic7.evidence.pet_adoption import HOUSE_ADOPT_BUTTON, HOUSE_TITLE


def _anchor_score(render: np.ndarray, atom: AtomEvidence, template: np.ndarray) -> float | None:
    # 标题搜索框越过内容上沿 7 行，保留局部补边及原有搜索范围。
    roi = frame_geometry.render_roi_for_legacy_region(render, atom.region)
    if roi is None:
        return None
    width, height = atom.region[2:]
    local = replace(atom, region=(0, 0, width, height), reference_size=(width, height))
    hit = read_profile_atom(roi.pixels, local, template).candidate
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
