"""云端选测的验收样本。变更范围与是否允许启动全量独立判定。"""

import pytest

from auto_game_unified.tools import pr_tests as ci
from auto_game_unified.tools import regression_scope as scope


def source(path, old, new):
    return scope.select([path], lambda _: (old, new))


@pytest.mark.parametrize(("path", "expected"), [
    ("desktop/controller.py", {"desktop_controller", "desktop_session", "desktop_worker", "desktop_preflight", "desktop_qt_arky"}),
    ("desktop/preflight.py", {"emulator_adb", "desktop_preflight", "pc_live_precondition", "desktop_controller", "desktop_qt_arky", "pc_window", "pc_window_background"}),
    ("core/pc_window.py", {"pc_window", "pc_window_background", "desktop_preflight", "default_input_guards"}),
    ("desktop/session.py", {"desktop_session", "desktop_controller", "desktop_qt_arky", "desktop_worker"}),
])
def test_desktop_window_io_consumer_mapping(path, expected):
    result = source(path, "def configure(): return 0", "def configure(): return 1")
    assert expected <= result.tests
    assert not result.unknown and not result.full
    from auto_game_unified.tools import check
    picked, _, warnings = check.plan_tests([path], scope._suite())
    assert {f"test_{name}.py" for name in expected} <= set(picked)
    assert not warnings


@pytest.mark.parametrize(("path", "expected"), [
    ("core/adb_bound_stream.py", {"adb_detection_transport", "emulator_adb", "content_target", "default_input_guards"}),
    ("core/maa_discovery.py", {"maa_single_path", "adb_service_owner", "maa_discovery", "emulator_discovery", "emulator_adb", "desktop_preflight"}),
    ("core/emulator_adb.py", {"maa_discovery", "emulator_adb", "adb_detection_transport", "emulator_discovery",
                              "desktop_preflight", "content_target"}),
    ("core/adb_detection_transport.py", {"maa_single_path", "adb_detection_transport", "emulator_adb", "desktop_preflight"}),
    ("core/emulator_rules.py", {"emulator_discovery", "emulator_adb", "adb_connection",
                                "desktop_preflight", "desktop_diagnostics"}),
])
def test_emulator_discovery_catalog_selects_actual_consumers(path, expected):
    result = source(path, "RULESET_VERSION = 3", "RULESET_VERSION = 4")
    assert expected <= result.tests
    assert not result.unknown and not result.full
    assert ci.decision(result, "submit") == "targeted"
    picked, _, warnings = scope.check.plan_tests([path], scope._suite())
    assert {f"test_{name}.py" for name in expected} <= set(picked)
    assert not warnings


def test_pull_request_template_selects_project_document_checks():
    path = ".github/PULL_REQUEST_TEMPLATE.md"
    result = scope.select([path])
    assert {"docs_index", "status_doc", "governance_selfcheck"} <= result.tests
    assert ci.decision(result, "submit") == "targeted"


def test_gitignore_selects_repository_and_private_telemetry_queue_tests():
    result = source(".gitignore", "runtime_logs/", "runtime_logs/\ntelemetry-test/")
    expected = {"check_gate", "governance_selfcheck", "telemetry_poc"}
    assert expected <= result.tests
    assert not result.unknown and not result.full
    assert ci.decision(result, "develop") == "targeted"
    picked, _, warnings = scope.check.plan_tests([".gitignore"], scope._suite())
    assert {f"test_{name}.py" for name in expected} <= set(picked)
    assert not warnings


def test_removed_adb_dialog_selects_desktop_connection_consumers():
    result = source("desktop_qt/adb_dialog.py", "class AdbConnectionDialog: pass", "")
    assert {"desktop_qt_arky", "desktop_preflight", "desktop_controller", "desktop_session",
            "v65_desktop_window", "ui_copy_style"} <= result.tests
    assert not result.unknown and not result.full


def test_opt_in_capture_timing_selects_producer_and_consumer_tests():
    result = source("core/capture_timing.py", "", "class CaptureTiming: pass")
    assert {"runtime", "emulator_adb", "shop_refresh_runner", "analyze_shop_timing"} <= result.tests
    assert not result.full and not result.unknown


@pytest.mark.parametrize(("path", "symbol", "expected"), [
    ("core/glyph_matching.py", "glyph_score", {"world_boss_evidence", "world_boss_resume", "world_boss_runner", "world_boss_content_team"}),
    ("games/epic7/evidence/route_control_catalog.py", "ROUTE_CONTROL_KINDS", {"visual_control_catalog", "navigation", "template_paths"}),
    ("games/epic7/evidence/navigation_control_catalog.py", "NAVIGATION_CONTROL_KINDS", {"visual_control_catalog", "navigation", "template_paths"}),
    ("core/matcher.py", "render_compensation_enabled", {"vision_backend_scope", "vision_platform_budget", "arena_runner", "global_popups", "labyrinth_stone", "tower_evidence"}),
])
def test_shared_visual_governance_maps_actual_consumers(path, symbol, expected):
    result = source(path, f"def {symbol}(): return 0", f"def {symbol}(): return 1")
    assert expected <= result.tests
    assert not result.unknown and not result.full
    if path == "core/glyph_matching.py":
        assert result.routes == {"world_boss"}
        assert "shared_pc_business_replay::test_world_boss_default_two_battles_receipt_and_closeout" in result.tests
    picked, _, warnings = scope.check.plan_tests([path], scope._suite())
    assert {f"test_{name}.py" for name in expected} <= set(picked)
    assert not warnings


def test_shared_ocr_includes_numeric_and_literal_consumers():
    result = source("core/vision_ocr.py", "", "def get_ocr_engine(): pass")
    expected = {"epic7_blacksmith", "vision_numbers", "epic7_penguin_purchase", "epic7_tower"}
    assert expected <= result.tests
    picked, _, warnings = scope.check.plan_tests(["core/vision_ocr.py"], scope._suite())
    assert {f"test_{name}.py" for name in expected} <= set(picked)
    assert not warnings


def test_same_file_different_outcomes():
    for name, targets in [
        ("scan_competing_templates", {"shop_refresh_evidence", "shop_refresh_runner"}),
        ("_compute_best_match", {"matcher"}),
    ]:
        result = source("core/matcher.py", f"def {name}(): return 1", f"def {name}(): return 2")
        assert targets <= result.tests
        assert bool(result.full) == name.startswith("_")
        assert not result.unknown
    comment = source("core/matcher.py", "a = 1", "a = 1  # 注释")
    assert not comment.full and not comment.unknown
    assert source("core/matcher.py", "a = 1", "a = 2").unknown


@pytest.mark.parametrize(("path", "symbol", "want", "exclude"), [
    ("core/visual_geometry.py", "gray_fraction_above", "sanctuary", "hero_synthesis"),
    ("core/visual_geometry.py", "_complete_rgb_region", "knights_donation", "sanctuary"),
    ("core/vision_ocr.py", "verify_ocr_installation", "packaging_self_check", "arena_points"),
    ("games/epic7/shared_text.py", "read_row_label", "pet_adoption", "epic7_arena"),
    ("games/epic7/evidence/shop_purchase.py", "_patch", "pet_adoption", "epic7_arena"),
    ("desktop/preflight.py", "_probe_pc", "desktop_preflight", "epic7_arena"),
    ("games/epic7/transactional_runner_base.py", "_execute_transition", "arena_runner", "epic7_repeat"),
    ("games/epic7/runner_base.py", "_perform_action", "epic7_activity_story", "epic7_arena"),
    ("games/epic7/stamina.py", "next_stamina_decision", "epic7_repeat", "epic7_arena"),
])
def test_scope_follows_consumers(path, symbol, want, exclude):
    result = source(path, f"def {symbol}(): return 0", f"def {symbol}(): return 1")
    assert not result.full and not result.unknown
    assert want in result.tests and exclude not in result.tests


@pytest.mark.parametrize(("anchor", "tests", "excluded"), [
    ("SANCTUARY_FOREST_ROW", {"sanctuary", "epic7_penguin_purchase", "navigation"}, set()),
    ("SANCTUARY_FOREST_TITLE", {"sanctuary", "epic7_penguin_purchase"}, {"navigation"}),
    ("CARE_BOX", {"sanctuary"}, {"epic7_penguin_purchase", "navigation"}),
])
def test_shared_forest_evidence_selects_its_actual_consumers(anchor, tests, excluded):
    result = source("games/epic7/evidence/sanctuary.py", f"{anchor} = 1", f"{anchor} = 2")
    assert tests <= result.tests and not excluded & result.tests
    assert not result.full and not result.unknown


def test_raw_content_unique_scan_selects_its_dedicated_coordinate_tests():
    result = source("core/matcher.py", "", "def scan_unique_content_template(): pass")
    assert "content_search" in result.tests
    assert "matcher" in result.tests
    assert not result.unknown and not result.full


def test_removed_canvas_probe_selects_its_previous_consumers():
    result = source("core/matcher.py", "def measure_raw_template_peaks(): pass", "")
    assert {"matcher", "desktop_preflight", "pc_window_fit", "pc_capture_wgc", "vision_baseline"} <= result.tests
    assert not result.unknown and not result.full
    assert ci.decision(result, "submit") == "targeted"


def test_season_tab_and_repeat_are_not_global():
    result = scope.select(["games/epic7/navigation.py",
                           "games/epic7/templates/navigation/expedition_season_tab.png"],
                          lambda _: ("a = 1", "# only comment\na = 1"))
    assert not result.unknown and not result.full
    assert {"tower_resume", "expedition_resume", "labyrinth_stone"} <= result.tests
    assert "epic7_arena" not in result.tests
    repeat = scope.select(["games/epic7/templates/repeat/replay.png"])
    assert not repeat.full and "epic7_repeat" in repeat.tests
    assert "shared_pc_business_replay::test_repeat_battle_to_replay_receipt" in repeat.tests


@pytest.mark.parametrize("stem", [
    "activity_more_row_label", "activity_more_selected_arrow",
    "activity_web_entry_expanded_arrow", "activity_web_entry_fold_arrow",
    "activity_web_entry_label",
])
def test_community_activity_navigation_assets_select_actual_consumers(stem):
    result = scope.select([f"games/epic7/templates/navigation/{stem}.png"])
    assert not result.unknown and not result.full
    assert result.routes == {"community"}
    assert {"navigation", "navigation_original_regions", "navigation_plans", "visual_control_catalog",
            "community", "community_pages", "community_original_channel",
            "shared_pc_business_replay::test_community_original_assembly"} <= result.tests


def test_arena_and_lobby_include_actual_failure():
    result = scope.select(["games/epic7/arena.py", "games/epic7/templates/navigation/lobby_sanctuary.png"],
                          lambda _: ("a=1", "a=2"))
    assert {"quick_battle_route_integration", "sanctuary", "epic7_penguin_purchase"} <= result.tests
    assert not result.full and not result.unknown


@pytest.mark.parametrize(("path", "consumers"), [
    ("tests/fixtures/epic7_arena/original_expectations.json",
     {"arena_original_contracts", "arena_runner", "arena_resume"}),
    ("tests/fixtures/epic7_world_boss/original_expectations.json",
     {"world_boss_content_team", "world_boss_evidence", "world_boss_runner"}),
    ("tests/fixtures/epic7_navigation/home_return_original_expectations.json",
     {"home_return_original_contracts"}),
    ("tests/fixtures/epic7_hero/native_gate_expectations.json",
     {"hero_synthesis"}),
    ("tests/fixtures/epic7_hero/fixture_provenance.json",
     {"hero_fixture_provenance"}),
    ("tests/fixtures/epic7_side_story/original_period_expectations.json",
     {"epic7_side_story", "side_activity_story_original"}),
    ("tests/fixtures/epic7_battle_hud_pc/original_provenance.json",
     {"vision_calibration"}),
    ("tests/fixtures/epic7_battle_hud_pc/battle_dark_effect.png",
     {"vision_calibration", "battle_supervisor"}),
    ("tests/fixtures/_probe_wb_chest/wb_chest_live_probe.png",
     {"world_boss_evidence", "world_boss_runner"}),
    ("tests/fixtures/epic7_moonlight_theater/original_expectations.json",
     {"moonlight_original_contracts"}),
    ("tests/fixture_images.py",
     {"fixture_images", "unicode_paths", "shared_pc_routes", "shared_pc_safety_gates"}),
    ("tests/fixtures/epic7_navigation/original_expectations.json",
     {"navigation_original_regions", "navigation", "navigation_plans"}),
    ("tests/fixtures/vision_text_mapping.json",
     {"vision_text_mapping", "vision_ocr", "pc_text_transitions",
      "epic7_craft_equipment", "moonlight_theater", "expedition_runner", "story_runner"}),
    ("tests/fixtures/vision_text_mapping_transfer.json",
     {"vision_text_mapping", "vision_ocr", "pc_text_transitions",
      "pet_adoption", "knights_donation", "labyrinth_stone"}),
])
def test_explicit_original_evidence_manifests_select_actual_consumers(path, consumers):
    result = scope.select([path])
    assert consumers <= result.tests
    assert not result.unknown and not result.full
    assert ci.decision(result, "submit") == "targeted"
    picked, _, warnings = scope.check.plan_tests([path], scope._suite())
    assert {f"test_{name}.py" for name in consumers} <= set(picked)
    assert not warnings


@pytest.mark.parametrize(("path", "consumers"), [
    ("tests/fixtures/epic7_story/complete_story_live_20261122.png",
     {"complete_story_popup", "home_return_original_contracts"}),
    ("tests/fixtures/epic7_navigation/story_playing_live_20260813.png",
     {"epic7_story", "story_resume", "story_runner", "battle_supervisor"}),
    ("tests/fixtures/epic7_side_story/story_skip.png",
     {"epic7_story", "story_resume", "battle_supervisor"}),
    ("tests/fixtures/epic7_pet_adoption/house_loading_pc_live_20261203.png", {"epic7_story"}),
    ("tests/fixtures/epic7_shop_refresh/shop_frame_blackout_pc_live_20261126.png", {"epic7_story"}),
    ("tests/fixtures/epic7_repeat/battle.png", {"epic7_story"}),
    ("docs/maintenance/route_finish_points_arena_ticket_exhausted.png",
     {"docs_index", "finish_at_home", "arena_purchase_popup"}),
    ("games/epic7/public_flow_verification.py",
     {"public_flow_verification", "route_metadata", "main_story"}),
    ("games/epic7/templates/navigation/expedition_home.png",
     {"navigation", "navigation_expedition_home_content", "expedition_evidence", "home_return_original_contracts"}),
    ("tests/fixtures/vision_baseline.json",
     {"vision_baseline"}),
    ("tests/fixtures/vision_category_cases.json",
     {"vision_category_probe", "vision_text_mapping", "visual_control_catalog"}),
    ("tools/_probe_craft_exclusion.py",
     {"epic7_craft_equipment", "navigation_craft_content", "frame_geometry", "matcher"}),
    ("tools/_probe_craft_matrix.py",
     {"epic7_craft_equipment", "navigation_craft_content", "frame_geometry", "matcher"}),
    ("tools/audit_scale_fallback.py",
     {"matcher", "scaled_template_matching", "vision_backend_parity", "anchor_ledger"}),
    ("tools/capture_fixture.py",
     {"window_capture", "frame_geometry", "unicode_paths"}),
    ("tools/vision_notice_probe.py",
     {"global_popup_original_contracts", "global_popups_content", "vision_text_mapping"}),
    ("tools/vision_risk_probe.py",
     {"hero_synthesis", "shop_refresh_evidence", "vision_calibration"}),
    ("tests/fixtures/epic7_arena_local/rating.png", {"arena_local_result_and_vs"}),
    ("tests/fixtures/epic7_arena_local/README.md", {"arena_local_result_and_vs"}),
    ("tests/fixtures/epic7_arena_selected/README.md", {"arena_selected_local_evidence"}),
    ("tests/fixtures/epic7_story_evidence/README.md", {"story_resume"}),
    ("tests/arena_selected_observation.py", {"arena_selected_local_evidence", "arena_runner", "navigation"}),
    ("tests/fixtures/epic7_arena_selected/selected_bottom_roi.png",
     {"arena_selected_local_evidence", "arena_runner", "arena_resume", "global_popups", "navigation"}),
    ("tests/fixtures/epic7_story_evidence/complete_overlap_roi.png", {"story_resume"}),
    ("tests/fixtures/epic7_story_evidence/next_stage_overlap_roi.png", {"story_resume"}),
    ("tests/fixtures/epic7_arena_points/opponent_points_window_roi.png", {"arena_points"}),
    ("tests/fixtures/epic7_community_numbers/task_progress_window_roi_20261006.png", {"community_numbers"}),
    ("tests/fixtures/epic7_arena/weekly_reward_claimed_live_20261117.png",
     {"navigation", "navigation_arena_arrival_content", "vision_calibration",
      "shared_pc_business_replay", "shared_pc_remaining_routes"}),
    ("tests/fixtures/epic7_arena/result_defeat_live_20260925.png",
     {"epic7_battle_controls", "battle_safety_invariants", "shared_pc_business_replay"}),
    ("tests/fixtures/epic7_arena/battle_auto_dead_one_live_20260814.png",
     {"world_boss_runner", "world_boss_resume", "world_boss_content_team"}),
    ("tests/fixtures/epic7_expedition/home.png",
     {"navigation", "navigation_expedition_entry_content", "navigation_expedition_home_content",
      "home_return_original_contracts"}),
    ("games/epic7/templates/expedition/home.png",
     {"navigation", "navigation_expedition_home_content"}),
    ("tests/fixtures/epic7_global/unregistered_click_close_with_arrow_second_live_20261122.png",
     {"epic7_story", "global_popups"}),
    ("tests/fixtures/epic7_world_boss/lobby_with_knights.png", {"navigation_original_regions"}),
    ("tests/fixtures/epic7_story/stage_battle_ready_updated.png", {"navigation_lobby_content_anchors"}),
    ("tests/fixtures/epic7_navigation/quick_menu_over_lobby.png", {"shared_pc_scenarios"}),
    ("tests/fixtures/epic7_side_story/episode_countdown_live_20261112.png", {"shared_pc_scenarios"}),
    ("tests/fixtures/epic7_side_story/episode_countdown_ended_live_20261126.png", {"shared_pc_scenarios"}),
    ("tests/fixtures/epic7_side_story/episode_countdown_minutes_live_20261129.png", {"shared_pc_scenarios"}),
    ("tests/fixtures/epic7_navigation/lobby_activity_updated_live_20261105_1909.png", {"shared_pc_scenarios"}),
])
def test_cross_route_original_fixture_selects_explicit_consumers(path, consumers):
    result = scope.select([path])
    assert consumers <= result.tests
    assert not result.unknown
    picked, _, warnings = scope.check.plan_tests([path], scope._suite())
    assert {f"test_{name}.py" for name in consumers} <= set(picked)
    assert not warnings


@pytest.mark.parametrize("path", sorted(scope.check.NAVIGATION_ORIGINAL_FIXTURES))
def test_navigation_original_fixture_maps_to_actual_replay(path):
    result = scope.select([path])
    assert "navigation_original_regions" in result.tests
    assert not result.unknown
    picked, _, warnings = scope.check.plan_tests([path], scope._suite())
    assert "test_navigation_original_regions.py" in picked
    assert not warnings


def test_world_boss_source_maps_to_original_evidence_expectations():
    result = source("games/epic7/world_boss.py", "test_value = 0", "test_value = 1")
    assert "world_boss_content_team" in result.tests
    assert not result.unknown and not result.full


def test_unknown_fixture_manifest_still_blocks():
    result = scope.select(["tests/fixtures/epic7_world_boss/unregistered.json"])
    assert result.unknown and not result.full
    assert ci.decision(result, "submit") == "blocked"


def test_unknown_does_not_erase_known_work_or_start_full():
    result = scope.select(["README.md", "tools/unmapped.py"])
    assert "docs_index" in result.tests and result.unknown and not result.full
    assert ci.decision(result, "submit") == "blocked"
    assert ci.decision(scope.select([]), "submit") == "blocked"


@pytest.mark.parametrize("path", [
    "core/content_target.py", "core/pc_window.py", "core/window.py", "core/emulator_adb.py",
])
def test_input_target_selects_default_guards_and_shared_authority_requires_f2(path):
    result = source(path, "def task_action(): pass", "def task_action(): return True")
    assert {"default_input_guards", "content_target"} <= result.tests
    assert not result.unknown
    assert any("F2" in reason for reason in result.full) == (path == "core/content_target.py")
    picked, _, warnings = scope.check.plan_tests([path], scope._suite())
    assert {"test_default_input_guards.py", "test_content_target.py"} <= set(picked)
    assert not warnings


def test_versions_and_global_stop():
    version = source("desktop/catalog.py", 'PRODUCT_VERSION = "1"', 'PRODUCT_VERSION = "2"')
    assert {"update_check", "desktop_report", "packaging_build_gate"} <= version.tests
    assert not version.full and not version.unknown
    stop = source("core/runtime.py", "def _stop_if_requested(): pass", "def _stop_if_requested(): return True")
    assert any("F2" in reason for reason in stop.full)
    assert [ci.decision(stop, stage) for stage in ("develop", "submit", "update")] == [
        "targeted", "full", "resubmit",
    ]


def test_invalid_diff_cannot_run_the_directory(monkeypatch):
    def broken(*args):
        raise RuntimeError("shallow")
    monkeypatch.setattr(ci.check, "git", broken)
    monkeypatch.setattr(ci.sys, "argv", ["pr_tests", "--base", "HEAD^1", "--stage", "submit"])
    assert ci.main() != 0


def test_default_raw_cutover_gate_is_collected_and_selected():
    result = scope.select(["tests/test_default_raw_cutover_gate.py"])
    assert result.tests == {"default_raw_cutover_gate"}
    deletion = scope.select(["tests/legacy_frame_archive.py"])
    assert deletion.tests == {"default_raw_cutover_gate", "frame_geometry", "frame_geometry_check"}
    assert not deletion.unknown and not deletion.full
    assert "test_default_raw_cutover_gate.py" in scope._suite()
    assert not result.unknown and not result.full
    assert ci.decision(result, "develop") == "targeted"


def test_original_guard_selection_follows_canonical_replays():
    result = scope.select(["tests/fixture_images.py"])
    assert not result.unknown
    assert not result.full
    assert set(scope.ORIGINAL_REPLAY_GUARDS.split()) <= result.tests
    assert "default_raw_cutover_gate" in result.tests
    for target in scope.ORIGINAL_REPLAY_GUARDS.split():
        filename, test_name = target.split("::")
        assert f"def {test_name}(" in (
            scope.check.PACKAGE_DIR / "tests" / f"test_{filename}.py"
        ).read_text(encoding="utf-8")
    source_reuse = scope.select(["tests/source_match_trial.py"])
    assert not source_reuse.unknown
    assert {
        "source_match_trial", "source_ladder_combination", "research_full_tests",
        "default_raw_cutover_gate::test_default_labyrinth_purchase_scroll_and_return_in_original_pixels",
        "labyrinth_stone", "shared_pc_business_replay", "shared_pc_remaining_routes",
    } <= source_reuse.tests


def test_test_file_and_known_route_are_both_included():
    result = scope.select(["tests/test_navigation.py", "tests/test_epic7_tower.py"])
    assert result.tests == {"navigation", "epic7_tower"}
    assert ci.decision(result, "submit") == "targeted"


def test_governance_work_has_one_full_owner():
    result = scope.select(["tools/pr_tests.py", ".github/workflows/tests.yml",
                           "tests/test_cloud_scope.py", "tools/regression_scope.py"])
    assert ci.decision(result, "develop") == "targeted"
    assert ci.decision(result, "submit") == "full"
    assert ci.decision(result, "update") == "resubmit"


def test_presentation_change_inside_a_global_method_is_targeted():
    old = 'def click(self, x):\n    self.log(f"click {x}")\n    self.check_stop()'
    log = source("core/runtime.py", old, old.replace("click {x}", "点击 {x}"))
    assert not log.full and "runtime_logging" in log.tests
    assert source("core/runtime.py", old, old.replace("self.check_stop()", "pass")).full
    assert source("core/runtime.py", old, old.replace("{x}", "{self.stop()}")).full


def test_one_matcher_anchor_uses_its_consumers():
    old = 'SCALE_FALLBACK_ANCHORS = frozenset({"lobby_story"})'
    result = source("core/matcher.py", old, old.replace('})', ', "card_hint"})'))
    assert "epic7_tower" in result.tests
    assert "epic7_arena" not in result.tests
    assert not result.full and not result.unknown


@pytest.mark.parametrize("anchor", ["tower_home", "home_enter"])
def test_tower_text_anchor_selects_actual_consumers(anchor):
    old = 'SMOOTH_FALLBACK_ANCHORS = frozenset({"lobby_story"})'
    result = source("core/matcher.py", old, old.replace('})', f', "{anchor}"}})'))
    assert {"matcher", "navigation", "epic7_tower", "tower_evidence"} <= result.tests
    assert "epic7_arena" not in result.tests
    assert not result.full and not result.unknown


def test_anchor_ledger_tool_selects_its_validation():
    result = scope.select(["tools/report_anchor_ledger.py"])
    assert "anchor_ledger" in result.tests
    assert not result.full and not result.unknown


def test_route_does_not_collect_unrelated_safety_replays():
    result = source("core/matcher.py", "def scan_competing_templates(): pass",
                    "def scan_competing_templates(): return 1")
    assert "shared_pc_safety_gates::test_shop_unclear_receipt_never_repeats_confirmation" in result.tests
    assert "shared_pc_safety_gates" not in result.tests
    assert not any("hero_sss" in name for name in result.tests)


def test_unregistered_edit_mixed_with_known_symbol_and_deleted_test_block():
    result = source("core/matcher.py", "def best_match(): pass", "def best_match(): return 1\nX = 42")
    assert ci.decision(result, "submit") == "blocked"
    assert scope.select(["tests/test_nonexistent_case.py"]).unknown


def test_retired_route_deletion_requires_old_offline_registry_and_owned_paths():
    modes = "games/epic7/modes.py"
    mapping = "tools/regression_scope.py"
    catalog = "desktop/catalog.py"
    module = "games/epic7/old_event.py"
    fixture = "tests/fixtures/epic7_old_event/frame.png"
    test = "tests/test_old_event_runner.py"
    files = [modes, mapping, catalog, module, fixture, test]
    versions = {
        modes: ("MODE_SPECS = {'old_event': 1}\nOFFLINE_ROUTES = frozenset({'old_event'})",
                "MODE_SPECS = {}\nOFFLINE_ROUTES = frozenset()"),
        mapping: ("ROUTES = {'old_event': 'old_event_runner'}", "ROUTES = {}"),
        catalog: ("PAUSED_ROUTES = frozenset({'old_event'})",
                  "PAUSED_ROUTES = frozenset()\nPC_READY_ROUTES = frozenset()"),
    }
    deleted = {module, fixture, test}
    result = scope.select(files, lambda path: versions[path], deleted_files=deleted)
    assert not result.unknown
    assert result.full and ci.decision(result, "submit") == "full"
    assert {"desktop_session", "project_layout", "arky_packaging"} <= result.tests
    # A shared test may not ride on the retirement exception.
    assert scope.select([*files, "tests/test_unknown_shared.py"], lambda path: versions[path],
                        deleted_files=deleted | {"tests/test_unknown_shared.py"}).unknown
    # Being active, keeping registration, or merely omitting files is not retirement.
    assert not scope._retired_route_deletions(files, lambda path: (
        versions[path][0].replace("frozenset({'old_event'})", "frozenset()"),
        versions[path][1]), deleted)
    assert not scope._retired_route_deletions(files, lambda path: (
        versions[path][0], versions[path][0]), deleted)
    assert not scope._retired_route_deletions(files, versions.__getitem__, {test})
    assert not scope._retired_route_deletions(files, lambda path: (
        versions[path][0], "MODE_SPECS = build_registry()" if path == modes else versions[path][1]), deleted)


def test_retirement_cannot_exempt_shared_tests_or_stale_route_membership():
    modes = "games/epic7/modes.py"
    mapping = "tools/regression_scope.py"
    catalog = "desktop/catalog.py"
    module = "games/epic7/old_event.py"
    test = "tests/test_old_event_runner.py"
    direct_test = "tests/test_old_event_drag.py"
    shared_test = "tests/test_old_event_shared.py"
    files = [modes, mapping, catalog, module, test, direct_test, shared_test]
    versions = {
        modes: ("MODE_SPECS = {'old_event': 1, 'story': 1}\nOFFLINE_ROUTES = frozenset({'old_event'})",
                "MODE_SPECS = {'story': 1}\nOFFLINE_ROUTES = frozenset()"),
        mapping: ("ROUTES = {'old_event': 'old_event_runner old_event_shared',"
                  " 'story': 'story_runner old_event_shared'}",
                  "ROUTES = {'story': 'story_runner old_event_shared'}"),
        catalog: ("PAUSED_ROUTES = frozenset({'old_event'})",
                  "PAUSED_ROUTES = frozenset()\nPC_READY_ROUTES = frozenset()"),
        direct_test: ("from auto_game_unified.games.epic7.old_event import Runner", ""),
    }
    deleted = {module, test, direct_test, shared_test}
    assert scope._retired_route_deletions(files, versions.__getitem__, deleted) == {
        module, test, direct_test,
    }
    # Removing a shared test from the live route mapping cannot exempt its deletion.
    remapped = dict(versions)
    remapped[mapping] = (versions[mapping][0], "ROUTES = {'story': 'story_runner'}")
    assert scope._retired_route_deletions(files, remapped.__getitem__, deleted) == {
        module, test, direct_test,
    }
    # A route-named test of shared behavior cannot be deleted by prefix alone.
    mixed = dict(versions)
    mixed[direct_test] = (versions[direct_test][0] + "\nfrom auto_game_unified.games.epic7.story import Runner", "")
    assert scope._retired_route_deletions(files, mixed.__getitem__, deleted) == {module, test}
    for path, symbol in ((modes, "OFFLINE_ROUTES"),
                         (catalog, "PAUSED_ROUTES"), (catalog, "PC_READY_ROUTES")):
        invalid = dict(versions)
        old, new = invalid[path]
        invalid[path] = (old, new.replace(f"{symbol} = frozenset()", f"{symbol} = frozenset({{'old_event'}})"))
        assert not scope._retired_route_deletions(files, invalid.__getitem__, deleted)


def test_timing_seed_change_selects_shard_validation():
    result = scope.select(["tools/test_timing/per_file_seconds.json"])
    assert {"check_gate", "full_regression_shards"} <= result.tests
    assert not result.unknown


def test_matcher_geometry_import_keeps_formal_gate_without_blocking_draft():
    old = "def _template_search(screen, region): return screen[region]"
    new = ("from auto_game_unified.core import frame_geometry\n"
           "def _template_search(screen, region):\n"
           "    frame_geometry.require_render_frame(screen)\n"
           "    return screen[region]")
    outcome = source("core/matcher.py", old, new)
    assert {"matcher", "frame_geometry", "vision_backend_parity"} <= outcome.tests
    assert not outcome.unknown
    assert ci.decision(outcome, "develop") == "targeted"
    assert ci.decision(outcome, "submit") == "full"
    unrelated = new + "\nfrom auto_game_unified.core import window\n"
    assert ci.decision(source("core/matcher.py", old, unrelated), "develop") == "blocked"


def test_matcher_original_geometry_rejection_is_shared_fail_closed_behavior():
    old = "def _declared_original_rejection(screen, reference_size): return None"
    new = "def _declared_original_rejection(screen, reference_size): return screen.shape != reference_size"
    outcome = source("core/matcher.py", old, new)
    assert {"matcher", "frame_geometry", "content_search", "default_raw_cutover_gate"} <= outcome.tests
    assert not outcome.unknown
    assert ci.decision(outcome, "develop") == "targeted"
    assert ci.decision(outcome, "submit") == "full"


def test_story_complete_close_selects_both_real_business_consumers():
    for path in ("games/epic7/story.py", "games/epic7/home_return.py"):
        old = "def close_notice(): return None"
        new = "def close_notice(): return (964, 722)"
        outcome = source(path, old, new)
        assert "complete_story_popup" in outcome.tests
        assert not outcome.unknown


def test_unregistered_production_module_and_changed_test_contract():
    assert source("core/unknown.py", "", "def solve(): pass").unknown
    assert source("tests/test_navigation.py", "def test_keep(): pass", "").unknown
    assert source("tests/test_navigation.py", "def test_keep(): pass", "def test_keep(): return 1").tests


def test_push_does_not_request_full_even_for_multiple_global_changes():
    changed = {"core/runtime.py": ("def click(): pass", "def click(): stop()"),
               "core/matcher.py": ("def best_match(): pass", "def best_match(): return 0")}
    result = scope.select(list(changed), changed.__getitem__)
    assert len(result.full) == 2
    assert ci.decision(result, "develop") == "targeted"
    assert ci.decision(result, "update") == "resubmit"
    assert ci.decision(result, "submit") == "full"


def test_all_registered_routes_have_a_real_suite():
    for name in scope.ROUTES:
        result = scope.select([f"games/epic7/{name}.py"], lambda _: ("", "def change(): pass"))
        assert not result.unknown, (name, result.unknown)
        assert name in result.routes


def test_targeted_failure_and_unknown_are_never_success(monkeypatch):
    result = scope.Scope(tests={"navigation"})
    monkeypatch.setattr(ci, "plan", lambda base: (["README.md"], result))
    monkeypatch.setattr(ci.sys, "argv", ["pr_tests", "--base", "HEAD^1"])
    from unittest.mock import Mock
    run = Mock(return_value=Mock(returncode=1))
    monkeypatch.setattr(ci.subprocess, "run", run)
    assert ci.main() == 1
    assert run.call_args.args[0][-1].endswith("/test_navigation.py")
    result.unknown.append("new path")
    run.return_value.returncode = 0
    assert ci.main() == 2


def test_evaluation_only_change_does_not_promote_to_full():
    result = source(".github/workflows/tests.yml", "  - name: inspect", "  - name: explain")
    assert not result.full
    result = source("games/epic7/account_profile.py", "def _ocr_engine(): pass", "def _ocr_engine(): read()")
    assert "account" in result.tests and "epic7_arena" not in result.tests


def test_cloud_selection_never_reruns_governance_when_already_done(monkeypatch):
    result = scope.Scope(tests={"navigation", "docs_index"})
    monkeypatch.setattr(ci, "plan", lambda base: (["README.md"], result))
    monkeypatch.setattr(ci.sys, "argv", ["pr_tests", "--base", "HEAD^1", "--after-governance"])
    from unittest.mock import Mock
    run = Mock(return_value=Mock(returncode=0))
    monkeypatch.setattr(ci.subprocess, "run", run)
    assert ci.main() == 0
    assert run.call_args.args[0][-1].endswith("/test_navigation.py")
    assert not any("docs_index" in t for t in run.call_args.args[0])


def test_desktop_artwork_selects_ui_and_packaging_checks():
    result = scope.select([
        "desktop/icons/arena.png", "desktop_qt/assets/icons/settings.png",
        "desktop_qt/assets/mascot/travel.png", "desktop_qt/assets/backgrounds/adventure-v67.png",
        "desktop_qt/assets/brand/arky-logo-256.png", "desktop_qt/app.ico", "desktop_qt/style.py",
    ])
    assert not result.unknown
    assert {"desktop_v65_assets", "desktop_qt_arky", "ui_c1_rendering",
            "v65_desktop_window", "arky_packaging"} <= result.tests


def test_blacksmith_route_assets_and_tooling_select_real_checks():
    result = scope.select([
        "games/epic7/blacksmith.py", "games/epic7/evidence/blacksmith.py",
        "games/epic7/templates/blacksmith/home_title.png",
        "tests/fixtures/epic7_blacksmith/pc_reward_1123.png",
        "desktop/icons/blacksmith.png", "desktop_qt/assets/icons/blacksmith.png",
        "desktop_qt/brand.py", "tools/gen_status.py", "tools/_audit_icon_vs_text.py",
    ], lambda _: ("", "def changed(): pass"))
    assert not result.unknown
    assert "blacksmith" in result.routes
    assert {"epic7_blacksmith", "blacksmith_runner", "vision_numbers", "desktop_v65_assets",
            "status_doc", "vision_category_probe"} <= result.tests


def test_background_input_probe_uses_pc_input_safety_checks():
    result = source("tools/probe_background_input.py", "def send(): pass", "def send(): return 1")
    assert {"pc_window", "pc_window_background", "execution_safety"} <= result.tests
    assert not result.unknown and not result.full


@pytest.mark.parametrize(("module", "symbol", "replay"), [
    ("pet_house_content", "observe_pet_house_anchors_content", "pet_house_content"),
    ("shop_refresh", "ShopRefreshObserver", "shop_refresh_content"),
    ("sanctuary", "sanctuary_home_score_content", "sanctuary_home_content"),
])
def test_original_lobby_blockers_select_navigation_and_route_replay(module, symbol, replay):
    result = source(f"games/epic7/evidence/{module}.py", "", f"{symbol} = 1")
    assert {replay, "navigation"} <= result.tests
    assert not result.full and not result.unknown

def test_export_targeted_plan_binds_exact_post_governance_paths(tmp_path, monkeypatch):
    import hashlib
    import json

    result = scope.Scope(tests={"navigation", "docs_index", "full_regression_shards", "arena::test_selected"})
    monkeypatch.setattr(ci, "plan", lambda base: (["README.md"], result))
    monkeypatch.setattr(ci.sys, "argv", ["pr_tests", "--base", "HEAD^1", "--export"])
    output = tmp_path / "outputs"
    monkeypatch.setenv("GITHUB_OUTPUT", str(output))
    monkeypatch.setenv("GITHUB_STEP_SUMMARY", str(tmp_path / "summary"))
    assert ci.main() == 0
    values = dict(line.split("=", 1) for line in output.read_text(encoding="utf-8").splitlines())
    assert values["mode"] == "targeted"
    planned = json.loads(values["targeted_plan"])
    assert planned == ["auto_game_unified/tests/test_arena.py::test_selected", "auto_game_unified/tests/test_navigation.py"]
    assert hashlib.sha256(values["targeted_plan"].encode("ascii")).hexdigest() == values["targeted_hash"]


def test_run_event_transport_includes_producers_and_desktop_consumers():
    result = scope.select(["core/run_events.py"])
    assert not result.unknown
    assert not result.full
    assert {"run_progress", "runtime", "desktop_worker", "v65_run_strip",
            "v65_desktop_window"} <= result.tests
    assert ci.decision(result, "submit") == "targeted"


@pytest.mark.parametrize(("old", "new"), [
    ("_OVERSEAS_ARENA_STATE_TEXT = frozenset()", '_OVERSEAS_ARENA_STATE_TEXT = frozenset({"challenge"})'),
    ("def overseas_arena_state_text(name): return False", 'def overseas_arena_state_text(name): return name == "challenge"'),
])
def test_overseas_arena_state_text_selects_actual_consumers(old, new):
    result = source("core/matcher.py", old, new)
    assert {"matcher", "vision_session", "vision_backend_scope", "navigation", "arena_evidence", "epic7_arena"} <= result.tests
    assert not result.unknown and not result.full


@pytest.mark.parametrize("path", [
    ".github/workflows/cnb-release-mirror.yml",
    "tools/cnb_mirror_release.mjs",
    "tools/tests/cnb_mirror_release.test.mjs",
])
def test_cnb_release_mirror_selects_executable_node_regression(path):
    result = scope.select([path])
    assert {"cnb_release_mirror", "cloud_scope"} <= result.tests
    assert not result.unknown and not result.full
    assert ci.decision(result, "submit") == "targeted"
    picked, _, warnings = scope.check.plan_tests([path], scope._suite())
    assert "test_cnb_release_mirror.py" in picked
    assert not warnings


@pytest.mark.parametrize("path", ["desktop/update_install.py", "desktop_qt/update_dialog.py"])
def test_update_cancellation_selects_worker_dialog_and_handoff(path):
    expected = {"update_install", "update_dialog", "update_entry", "update_gate"}
    if path == "desktop/update_install.py":
        expected.add("update_packaging")
    result = source(path, "def download(): return 0", "def download(): return 1")
    assert expected <= result.tests
    assert not result.unknown and not result.full
    picked, _, warnings = scope.check.plan_tests([path], scope._suite())
    assert {f"test_{name}.py" for name in expected} <= set(picked)
    assert not warnings


@pytest.mark.parametrize("path", sorted(scope.check.HERO_PROVENANCE_FIXTURES))
def test_hero_real_and_derived_source_pairs_select_provenance_contract(path):
    result = scope.select([path])
    assert "hero_fixture_provenance" in result.tests and not result.unknown
    selected, _, warnings = scope.check.plan_tests([path], scope._suite())
    assert "test_hero_fixture_provenance.py" in selected and not warnings


@pytest.mark.parametrize("path", (
    "tests/fixtures/epic7_arena/normal_battle_ready_live_20260826.png",
    "tests/fixtures/epic7_navigation/lobby_animated_updated.png",
    "tests/fixtures/epic7_story/complete_story_live_20261122.png",
    "tests/fixtures/epic7_global/knights_growth_rank_live_20261030.png",
))
def test_home_return_contract_maps_actual_cross_route_sources(path):
    result = scope.select([path])
    assert "home_return_original_contracts" in result.tests and not result.unknown
    selected, _, warnings = scope.check.plan_tests([path], scope._suite())
    assert "test_home_return_original_contracts.py" in selected and not warnings

def test_retired_emulator_scanner_deletion_requires_complete_migration():
    retired = {"core/emulator_discovery.py", "tests/test_adb_process_snapshot.py"}
    replacements = {"core/emulator_adb.py", "core/maa_discovery.py",
                    "tests/test_maa_single_path.py", "tests/test_adb_service_owner.py"}
    files = sorted(retired | replacements)
    def contents(path):
        return ("def retired(): pass", "") if path in retired else ("", "def replacement(): pass")
    result = scope.select(files, contents, deleted_files=retired)
    assert not result.unknown
    assert result.full
    assert {"maa_single_path", "adb_service_owner", "emulator_adb", "maa_discovery"} <= result.tests
    # A missing replacement or a path merely emptied rather than deleted must not pass.
    incomplete = scope.select([p for p in files if p != "tests/test_adb_service_owner.py"],
                              contents, deleted_files=retired)
    assert incomplete.unknown
    assert scope.select(files, contents, deleted_files=set()).unknown


@pytest.mark.parametrize(("relative", "owner"), [
    ("shop_refresh/purchase_title.png", "shop_refresh"),
    ("labyrinth_stone/buy_dialog_cancel.png", "labyrinth_stone"),
    ("penguin_purchase/quantity_buy_text.png", "penguin_purchase"),
])
def test_daily_shop_shared_production_template_selects_both_consumers(relative, owner):
    path = f"games/epic7/templates/{relative}"
    result = scope.select([path])
    assert {owner, "daily_shop"} <= result.routes
    assert not result.unknown and not result.full
    picked, _, warnings = scope.check.plan_tests([path], scope._suite())
    assert "test_daily_shop.py" in picked
    assert not warnings


def test_daily_shop_new_public_literal_has_exact_scope():
    result = source("games/epic7/shared_text.py", "", "def read_single_content_literal(): pass")
    assert result.routes == {"daily_shop"}
    assert {"daily_shop", "content_search"} <= result.tests
    assert not result.unknown and not result.full
