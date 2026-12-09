"""Shared visual classification for normal and quick pre-battle pages."""

from enum import Enum


class PreBattleEvidenceState(Enum):
    NORMAL = "normal"
    QUICK = "quick"
    UNKNOWN = "unknown"


REFERENCE_SIZE = (1982, 1132)
REGION = (900, 900, 1050, 232)
QUICK_BUTTON_THRESHOLD = 0.88
QUICK_SWITCH_THRESHOLD = 0.90


def classify_pre_battle_evidence(
    *,
    normal_observed: bool,
    quick_observed: bool,
    switch_observed: bool,
) -> PreBattleEvidenceState:
    """按普通开战与快速切换控件证据分类；冲突或不充分时返回 UNKNOWN。

    QUICK 必须有切换控件，按钮形态单独不授权切换。
    主线宽按钮标定0.7341（阈0.88），同帧切换控件0.9883；
    51张夹具的非快速页切换控件最高0.5577。
    """
    quick_signal = quick_observed or switch_observed
    if normal_observed and not quick_signal:
        return PreBattleEvidenceState.NORMAL
    if not normal_observed and switch_observed:
        return PreBattleEvidenceState.QUICK
    return PreBattleEvidenceState.UNKNOWN
