from pathlib import Path

from auto_game_unified.games.epic7.evidence.common import validate_profile
from auto_game_unified.games.epic7.evidence.expedition import (
    build_expedition_evidence,
)


ROOT = Path(__file__).resolve().parents[1]
TEMPLATES = ROOT / "games" / "epic7" / "templates" / "expedition"


def test_expedition_profile_uses_current_templates_and_special_threshold():
    profile = build_expedition_evidence(TEMPLATES)

    assert validate_profile(profile, TEMPLATES) == []
    assert profile.atom("campfire_idle").threshold == 0.82
    assert profile.atom("difficulty_3_selected").region == (900, 580, 450, 300)
    assert profile.page("expedition.difficulty").required == (
        "difficulty_title",
        "difficulty_confirm",
    )


def test_expedition_profile_reports_required_template_missing_from_empty_directory(tmp_path):
    profile = build_expedition_evidence(tmp_path)

    assert "home" in profile.atoms
    errors = validate_profile(profile, tmp_path)
    assert any("expedition_home.png" in error and "模板不存在" in error for error in errors)
    # ⚠️ `empty_posters` 于 2026-10-04 从可选改为**必需**：它缺席时收工判据整个
    # 失效（空等超时 6 次），必须在「模板不存在」错误里点名。这条断言是那次改动的
    # 反向钉子 —— 谁把它改回可选，这里立刻变红。
    assert any("empty_posters.png" in error and "模板不存在" in error for error in errors)
    # ⚠️ 2026-10-04 起本路线**没有任何可选模板**（战败确认已整个删除 —— 远征没有
    # 「输」这回事）。所以上面的「必需」不再是特例：随便挑几个锚点，全都必须点名。
    for name in ("victory_title", "campfire_idle", "public_recruit"):
        assert any(
            f"{name}.png" in error and "模板不存在" in error for error in errors
        ), name



def test_expedition_and_navigation_share_home_pixels_without_sharing_regions():
    import numpy as np

    from auto_game_unified.games.epic7.expedition import build_expedition_templates
    from auto_game_unified.games.epic7.navigation import build_navigation_templates

    profile = build_expedition_evidence(TEMPLATES)
    home = profile.atom("home")
    assert home.template_path == "../navigation/expedition_home.png"
    assert home.region == (1350, 850, 632, 282)
    assert home.threshold == 0.88
    assert home.required
    assert not (TEMPLATES / "home.png").exists()
    expedition = build_expedition_templates(TEMPLATES)
    navigation = build_navigation_templates(TEMPLATES.parent)
    assert np.array_equal(expedition.home, navigation.expedition_home)
