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
    assert any("home.png" in error and "模板不存在" in error for error in errors)
    # 空海报是结束判据的必需模板，缺失时必须出现在装配错误中。
    assert any("empty_posters.png" in error and "模板不存在" in error for error in errors)
    # 远征识别档案的模板均为必需，检查数个代表性锚点。
    for name in ("victory_title", "campfire_idle", "public_recruit"):
        assert any(
            f"{name}.png" in error and "模板不存在" in error for error in errors
        ), name
