"""世界首领战证据档案的回归测试。

守两件事：
1. **六个锚点在本路线 9 张夹具上真的分得开**（不是「像」就行，是互斥）。
2. **两个串页坑不会复发**：``worldboss_title`` 不能判主页、``result_title`` 不能单独判结算页。
   这两条是 2026-09-21 实机走查时踩出来的，写死在这里。
"""

from pathlib import Path

import cv2
import numpy as np

from auto_game_unified.games.epic7.evidence.common import (
    EvidenceState,
    validate_profile,
)
from auto_game_unified.games.epic7.evidence.world_boss import (
    DEFAULT_THRESHOLD,
    REFERENCE_SIZE,
    REGIONS,
    build_world_boss_evidence,
)
from auto_game_unified.games.epic7.world_boss import (
    WorldBossState,
    WorldBossStateMachine,
)


ROOT = Path(__file__).resolve().parents[1]
# 档案的 template_root 是「本路线子目录」，与 expedition / fodder 一致。
TEMPLATES = ROOT / "games" / "epic7" / "templates" / "world_boss"
FIXTURES = ROOT / "tests" / "fixtures" / "epic7_world_boss"


def _screen(name: str) -> np.ndarray:
    bgr = cv2.imread(str(FIXTURES / f"{name}.png"), cv2.IMREAD_COLOR)
    assert bgr is not None, f"读不到夹具 {name}"
    return cv2.cvtColor(bgr, cv2.COLOR_BGR2RGB)


def test_profile_declares_existing_current_client_templates():
    profile = build_world_boss_evidence(TEMPLATES)

    assert validate_profile(profile, TEMPLATES) == []
    assert profile.atom("knights_title").reference_size == REFERENCE_SIZE
    assert profile.atom("result_title").threshold == DEFAULT_THRESHOLD


def test_knights_home_and_world_boss_home_are_distinguishable():
    """骑士团主页与世界首领战主页标题栏同处左上角，不能混判。"""

    profile = build_world_boss_evidence(TEMPLATES)

    knights = profile.evaluate_pages(
        _observations(profile, _screen("knights_home"))
    )
    worldboss = profile.evaluate_pages(
        _observations(profile, _screen("worldboss_home"))
    )

    assert knights["world_boss.knights_home"] is EvidenceState.SAFE
    assert knights["world_boss.home"] is EvidenceState.UNKNOWN
    assert worldboss["world_boss.knights_home"] is EvidenceState.UNKNOWN
    assert worldboss["world_boss.home"] is EvidenceState.SAFE


def test_worldboss_title_is_persistent_so_it_cannot_identify_the_home_page():
    """「世界首领战」标题栏在队伍页/体力弹窗上常驻（0.99+），故主页必须用别的锚点。

    这一条是防回归的核心：如果谁把 ``world_boss.home`` 的判据改回 ``worldboss_title``，
    队伍页就会被当成主页，状态机会在上面反复点「选择队伍」，白等到超时。
    """

    profile = build_world_boss_evidence(TEMPLATES)
    home = profile.page("world_boss.home")

    assert home.required == ()
    assert home.any_of == (("select_team_button", "manage_support_team"),)
    assert "worldboss_title" not in home.required
    assert all("worldboss_title" not in group for group in home.any_of)

    for name in ("team_select", "team_config", "stamina_popup"):
        observations = _observations(profile, _screen(name))
        # 标题栏确实还在（说明这个锚点本身没问题，只是不能独占）
        assert observations["worldboss_title"].observed, (
            f"{name}: 预期 worldboss_title 仍然命中（它是常驻标题栏）"
        )
        states = profile.evaluate_pages(observations)
        assert states["world_boss.home"] is EvidenceState.UNKNOWN, (
            f"{name}: 被误判成世界首领战主页，会把队伍页当主页点「选择队伍」"
        )


def test_level_reward_popup_dims_the_result_page_so_result_needs_exclusion():
    """奖励弹窗是压暗的结算页，「战斗结果」还在（0.7103），必须靠奖励标题排他。"""

    profile = build_world_boss_evidence(TEMPLATES)
    result = profile.page("world_boss.result")

    assert result.required == ("result_title",)
    assert "level_reward_title" in result.forbidden

    reward = profile.evaluate_pages(_observations(profile, _screen("level_reward")))
    assert reward["world_boss.result"] is EvidenceState.UNSAFE
    assert reward["world_boss.level_reward"] is EvidenceState.SAFE


def test_every_route_fixture_maps_to_its_own_page_or_is_intentionally_unmapped():
    """九张夹具逐张过一遍，每张要么判到预期页面，要么是明确「本就不判页」的那种。"""

    profile = build_world_boss_evidence(TEMPLATES)
    expected = {
        "knights_home": "world_boss.knights_home",
        "worldboss_home": "world_boss.home",
        # 次数耗尽页与可打页是同一页，只有按钮亮度不同（模板匹配对亮度不敏感）。
        "worldboss_home_exhausted": "world_boss.home",
        # 次数用完时右下按钮换成「管理辅助队伍」，同属主页，只是终点语义不同。
        "worldboss_home_manage_support_team": "world_boss.home",
        "team_select": "world_boss.team_select",
        "team_config": "world_boss.team_config",
        "battle_result": "world_boss.result",
        "level_reward": "world_boss.level_reward",
    }

    for fixture, page_key in expected.items():
        states = profile.evaluate_pages(_observations(profile, _screen(fixture)))
        safe = {key for key, state in states.items() if state is EvidenceState.SAFE}
        assert safe == {page_key}, (
            f"{fixture}: 预期只判 {page_key}，实际 {sorted(safe)}"
        )

    # 大厅（骑士团入口所在页）与体力弹窗都不该被判成任何世界首领战页面：
    # 前者还没进来；后者是全局弹窗，由 stamina.py 负责，判成配置队伍页的话
    # 状态机会在弹窗上点「战斗开始」（= 弹窗背后那颗按钮）。
    for fixture in (
        "lobby_with_knights",
        "stamina_popup",
    ):
        states = profile.evaluate_pages(_observations(profile, _screen(fixture)))
        safe = {key for key, state in states.items() if state is EvidenceState.SAFE}
        assert not safe, f"{fixture}: 不该有任何世界首领战页面成立，实际 {sorted(safe)}"


def test_manage_support_team_variant_does_not_leak_to_other_pages():
    """「管理辅助队伍」是主页按钮的另一种长相，不是队伍页的通用控件。"""

    profile = build_world_boss_evidence(TEMPLATES)

    positive = _observations(
        profile, _screen("worldboss_home_manage_support_team")
    )
    assert positive["manage_support_team"].observed

    for fixture in (
        "worldboss_home",
        "worldboss_home_exhausted",
        "team_select",
        "team_config",
        "battle_result",
        "level_reward",
        "stamina_popup",
    ):
        observations = _observations(profile, _screen(fixture))
        assert not observations["manage_support_team"].observed, (
            f"{fixture}: 被误认成「管理辅助队伍」，会把别的页面判成主页"
        )


def test_support_reward_popup_is_excluded_from_home():
    """压暗的弹窗帧上「管理辅助队伍」仍命中，必须由弹窗标题排除。"""

    profile = build_world_boss_evidence(TEMPLATES)
    page = profile.page("world_boss.home")

    assert "support_reward_popup" in page.forbidden
    observations = _observations(
        profile, _screen("worldboss_support_reward_live_20261019")
    )
    assert observations["manage_support_team"].observed
    assert observations["support_reward_popup"].observed
    assert profile.evaluate_pages(observations)["world_boss.home"] is EvidenceState.UNSAFE


def test_stamina_popup_is_excluded_from_team_config():
    """体力弹窗盖在配置队伍页上时，本页锚点仍有 0.9995，必须靠 forbidden 排除。"""

    profile = build_world_boss_evidence(TEMPLATES)
    page = profile.page("world_boss.team_config")

    assert page.required == ("team_config_auto",)
    assert page.forbidden == ("stamina_popup",)

    observations = _observations(profile, _screen("stamina_popup"))
    assert observations["team_config_auto"].observed, (
        "预期 team_config_auto 在弹窗帧上仍命中（弹窗是压暗覆盖，不是换页）"
    )
    states = profile.evaluate_pages(observations)
    assert states["world_boss.team_config"] is EvidenceState.UNSAFE


def test_regions_and_thresholds_align_with_measured_scores():
    """阈值必须落在「本路线分」与「跨路线最高分」之间，别拍脑袋。"""

    # 2026-09-21 全库 185 张 1982×1132 夹具扫描的跨路线最高分。
    # ``team_config_auto`` 是新加的锚点（原先靠常驻标题栏猜配置队伍页，会不自愈），
    # ``stamina_popup`` 复用 story 的模板、不做跨路线排他扫描（它本来就是全局弹窗）。
    cross_route_best = {
        "knights_title": 0.6337,
        "worldboss_title": 0.6223,
        "select_team_button": 0.5861,
        "team_select_title": 0.3693,
        "level_reward_title": 0.4432,
        "result_title": 0.3612,
    }

    assert set(cross_route_best) <= set(REGIONS)
    for key, best in cross_route_best.items():
        assert DEFAULT_THRESHOLD > best, (
            f"{key}: 阈值 {DEFAULT_THRESHOLD} 不高于跨路线最高分 {best}，会串页"
        )


def _observations(profile, screen: np.ndarray):
    """按档案对一帧做全锚点定位，返回 ``AtomObservation`` 映射。

    这里刻意不复用 runner 里的定位实现：测试要独立于被测对象，
    自己调一次 ``find_best_template`` 才能真的验到「阈值 + 区域」。
    """

    from auto_game_unified.core.matcher import find_best_template, load_template

    observations = {}
    for key, atom in profile.atoms.items():
        template = load_template(str(profile.template_root / atom.template_path))
        match = find_best_template(
            screen,
            template,
            region=atom.region,
            reference_size=atom.reference_size,
        )
        score = None if match is None else match.score
        observations[key] = _atom_observation(
            atom, match, score
        )
    return observations


def _atom_observation(atom, match, score):
    from auto_game_unified.games.epic7.evidence.common import AtomObservation

    return AtomObservation(
        key=atom.key,
        template=atom.template_path,
        config=atom.key,
        region=atom.region,
        reference_size=atom.reference_size,
        threshold=atom.threshold,
        observed=score is not None and score >= atom.threshold,
        score=score,
        center=None if match is None else match.center,
    )


# ---------------------------------------------------------------------------
# PC 客户端（2026-11-03 移植）
# ---------------------------------------------------------------------------
#
# PC 移植实测定案：**PC 压低的是「文字」类锚点，图形类不受影响**。同一条路线上
# 的对照足够硬 —— ``navigation/worldboss_entry``（骷髅盾牌图形）在 PC 帧上
# 0.9936~0.9940，分文不动；文字锚点则整片塌到 0.66~0.79，一律过不了 0.80：
#
# | 锚点 | 模拟器夹具 | PC 原样 | PC + ``pc/`` 覆盖图 |
# |---|---|---|---|
# | ``knights_title`` | 1.0000 | 0.7858 | **1.0000** |
# | ``select_team_button`` | 1.0000 | 0.6648 | **1.0000** |
# | ``team_select_title`` | 1.0000 | 未见（整页 unknown） | **1.0000** |
# | ``team_config_auto`` | 1.0000 | 未见（整页 unknown） | **1.0000** |
# | ``battle_skip`` | 1.0000 | 0.6997 | **0.88~1.00** |
# | ``result_title`` | 1.0000 | 未见（整页 unknown） | **1.0000** |
#
# 所以修法**只补图、不动口径**。低通 σ=2.0 也能把分数抬到 0.86 左右，但全库审计
# 显示它把跨页分一并抬高约 0.2（``result_title`` 在奖励弹窗上 0.7103→0.9305），
# 等于拿判据余量换分数 —— 那是「看起来修好了、下次换个页面就串页」的做法。

PC_FIXTURES = {
    "worldboss_home_pc_live_20261103": WorldBossState.HOME,
    "team_select_pc_live_20261103": WorldBossState.TEAM_SELECT,
    "team_config_pc_live_20261103": WorldBossState.TEAM_CONFIG,
    "battle_result_pc_live_20261103": WorldBossState.RESULT,
}


def _pc_machine(backend: str):
    from auto_game_unified.games.epic7.template_paths import resolve_template_dir


    root = resolve_template_dir(TEMPLATES.parent, backend)
    return WorldBossStateMachine(root / "world_boss", initial_state=WorldBossState.HOME)


def test_shared_semantic_policy_recognizes_historical_pc_pages():
    """PC 专属图就位后，PC 实跑的每一页都要判回它自己那一页。

    这四张是 2026-11-03 实跑现场帧（不是按矩形裁的），分别对应挡路的那一颗锚点：
    ``select_team_button`` / ``team_select_title`` / ``team_config_auto`` /
    ``result_title``。路线当时就是在这四处逐一卡死的。
    """

    machine = _pc_machine("pc")

    for name, expected in PC_FIXTURES.items():
        with_subtest = f"{name}: 期望判成 {expected}"
        assert machine.observe_page(_screen(name)) is expected, with_subtest


def test_pc_knights_home_is_recognized_as_the_navigation_midpoint():
    """骑士团主页不进 ``observe_page``（那页没有本路线的决策），只由 ``at_knights_home`` 判。

    它必须能认出来：接力与「已在骑士团主页」的短路都挂在这条上，认不出就会把
    已经站在门口的进度当成「还在大厅」重新导航一遍。
    """

    machine = _pc_machine("pc")

    assert machine.at_knights_home(_screen("knights_home_pc_live_20261103"))


def test_pc_battle_page_is_recognized_and_the_story_page_is_not():
    """战斗页靠右上角「跳过」认，而**剧情播放页也有同一张图**（位置不同）。

    ``BATTLE_SKIP_REGION`` 收到 x<1760 就是为了把剧情页排除在外。PC 的覆盖图必须
    保持这条分野：战斗帧过阈、剧情帧远低于阈。反例帧 ``battle_pc_live_20261103``
    同一目录下没有剧情帧，所以这里同时验「战斗帧=True / 非战斗帧=False」。
    """

    machine = _pc_machine("pc")

    assert machine.battle_visible(_screen("battle_pc_live_20261103"))
    for name in PC_FIXTURES:
        assert not machine.battle_visible(_screen(name)), (
            f"{name}: 不是战斗画面却判成战斗中，会把结算页当成战斗页反复点「跳过」"
        )


def test_identical_world_boss_evidence_under_both_route_assemblies():
    """Historical PC frames must no longer require a platform selector."""
    for backend in ("emulator", "pc"):
        machine = _pc_machine(backend)
        for name, expected in PC_FIXTURES.items():
            assert machine.observe_page(_screen(name)) is expected, (backend, name)
        for name in ("knights_home", "knights_home_after_popup", "knights_home_pc_live_20261103"):
            assert machine.at_knights_home(_screen(name)), (backend, name)
        for name in ("knights_signin_popup", "knights_signin_popup_pc_live_20261108", "gift_support_popup"):
            assert not machine.at_knights_home(_screen(name)), (backend, name)
        assert machine.battle_visible(_screen("battle_pc_live_20261103"))
        assert not machine.battle_visible(_screen("battle_skill_anim"))
        assert machine.observe_page(_screen("level_reward")) is WorldBossState.LEVEL_REWARD
        assert machine.observe_page(_screen("stamina_popup")) is None


def test_shared_pc_route_recognizes_business_pages_and_rejects_covered_titles(monkeypatch):
    machine = _pc_machine("pc")

    for name, expected in PC_FIXTURES.items():
        assert machine.observe_page(_screen(name)) is expected, name
    assert machine.at_knights_home(_screen("knights_home_pc_live_20261103"))
    assert not machine.at_knights_home(_screen("knights_signin_popup_pc_live_20261108"))
    assert not machine.at_knights_home(_screen("gift_support_popup"))
    assert machine.observe_page(_screen("level_reward")) is WorldBossState.LEVEL_REWARD
    assert machine.observe_page(_screen("stamina_popup")) is None
    battle = _screen("battle_pc_live_20261103")
    assert machine.battle_visible(battle)
    skip = machine.observe_battle(battle, None).allowed_action
    assert skip is not None and skip[0] == "skip-battle"
    assert 1580 <= skip[1][0] <= 1700 and 70 <= skip[1][1] <= 125
    assert not machine.battle_visible(_screen("battle_skill_anim"))


def test_shared_pc_navigation_reaches_world_boss_home(monkeypatch):
    from unittest.mock import MagicMock

    from auto_game_unified.games.epic7.navigation import (
        Epic7Navigator,
        build_navigation_templates,
    )
    from auto_game_unified.games.epic7.template_paths import resolve_template_dir

    root = resolve_template_dir(TEMPLATES.parent, "pc")
    navigator = Epic7Navigator(build_navigation_templates(root), MagicMock(), template_root=root)

    assert navigator.observe(_screen("worldboss_home_pc_live_20261103")).name == "worldboss_home"
    assert navigator.observe(_screen("team_select_pc_live_20261103")).name != "worldboss_home"
    assert navigator.observe(_screen("knights_signin_popup_pc_live_20261108")).name == "knights_signin_popup"
    assert navigator.observe(_screen("gift_support_popup")).name == "gift_support_popup"


def test_shared_pc_navigation_distinguishes_tower_from_theater(monkeypatch):
    from unittest.mock import MagicMock

    from auto_game_unified.core.matcher import load_template
    from auto_game_unified.core import frame_geometry
    from auto_game_unified.games.epic7.navigation import (
        Epic7Navigator,
        build_navigation_templates,
    )
    from auto_game_unified.games.epic7.template_paths import resolve_template_dir

    root = resolve_template_dir(TEMPLATES.parent, "pc")
    runtime = MagicMock()
    runtime.raw_landscape_capture = True
    navigator = Epic7Navigator(build_navigation_templates(root), runtime, template_root=root)
    fixtures = ROOT / "tests" / "fixtures"

    assert navigator.observe(load_template(str(fixtures / "epic7_tower/home.png"))).name == "tower_home"
    theater_path = next(fixtures.glob("*/theater_home_pc_20261104_073014.png"))
    theater = load_template(str(theater_path))
    theater = theater if theater.shape == (1080, 1920, 3) else frame_geometry.render_view(theater)
    assert navigator.observe(theater).name != "tower_home"


def test_world_boss_readers_keep_archived_observations_in_content_geometry(monkeypatch):
    from auto_game_unified.core import frame_geometry
    from auto_game_unified.core.image_io import imread
    from auto_game_unified.games.epic7 import world_boss

    def read_legacy_crop(screen, rect, reference_size, *, scale_endpoints=False):
        x, y, w, h = rect
        sx, sy = screen.shape[1] / reference_size[0], screen.shape[0] / reference_size[1]
        if scale_endpoints:
            return screen[round(y * sy):round((y + h) * sy), round(x * sx):round((x + w) * sx)]
        return screen[round(y * sy):round(y * sy) + round(h * sy),
                      round(x * sx):round(x * sx) + round(w * sx)]

    digits = world_boss.load_select_team_digits(TEMPLATES)

    def observations(screen):
        return (
            world_boss.select_team_green_ratio(screen),
            world_boss.select_team_bar_relative_v(screen),
            world_boss.read_select_team_attempts(screen, digits),
            world_boss.team_detail(screen),
            world_boss.weekly_chest_brightness_ratio(screen),
            world_boss.weekly_chest_brightness_ratio(screen, box=world_boss.WEEKLY_CHEST2_BOX),
        )

    content_regions = []
    crop = frame_geometry.crop_at_content_region

    def record_read(screen, region):
        content_regions.append(region)
        return crop(screen, region)

    monkeypatch.setattr(frame_geometry, "crop_at_content_region", record_read)
    names = (
        "worldboss_home", "worldboss_home_pc_live_20261103",
        "worldboss_home_2of2_live_20261127", "worldboss_home_exhausted",
        "worldboss_home_chest_claimable", "worldboss_home_chest2_claimable",
        "worldboss_home_chest_claimed_dark", "worldboss_home_manage_support_team",
        "team_config", "team_config_configured", "team_config_pc_live_20261103",
        "stamina_popup", "battle_result",
    )
    for name in names:
        bgr = imread(FIXTURES / f"{name}.png")
        assert bgr is not None, name
        archive = cv2.cvtColor(bgr, cv2.COLOR_BGR2RGB)
        for screen in (archive, cv2.resize(archive, (1519, 853), interpolation=cv2.INTER_AREA)):
            actual = observations(screen)
            with monkeypatch.context() as patch:
                patch.setattr(world_boss, "_read_world_boss_crop", read_legacy_crop)
                assert actual == observations(screen), (name, screen.shape)
    assert content_regions
    assert (1550, 1066 - frame_geometry.LEGACY_TOP, 344, 33) in content_regions
