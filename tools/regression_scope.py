"""按改动的行为和使用方选择云端回归。未登记和全局变化分别报告。"""

import ast
from dataclasses import dataclass, field
from pathlib import PurePosixPath

from auto_game_unified.tools import check


@dataclass
class Scope:
    tests: set[str] = field(default_factory=set)
    full: list[str] = field(default_factory=list)
    unknown: list[str] = field(default_factory=list)
    routes: set[str] = field(default_factory=set)

    def add(self, names):
        self.tests.update(names.split())


# 名称精确匹配 tests/test_<名称>.py。共享大回放只取对应场景。
ROUTES = {
    "arena": "epic7_arena arena_runner arena_resume arena_outcome arena_quick_battle_flow "
             "quick_battle_route_integration arena_purchase_popup arena_purchase_capture_timeout "
             "arena_evidence arena_evidence_guards arena_points arena_hero_lists arena_raw_settlement_slice arena_original_contracts",
    "expedition": "epic7_expedition expedition_runner expedition_resume expedition_evidence",
    "tower": "epic7_tower tower_resume tower_evidence epic7_tower_raw_battle",
    "repeat": "epic7_repeat repeat_runner",
    "story": "epic7_story main_story story_runner story_evidence story_team_configure story_resume story_cutscene complete_story_popup",
    "side_story": "epic7_side_story epic7_side_story_boss epic7_side_story_boss_ladder "
                  "epic7_side_story_chain epic7_side_story_countdown epic7_side_story_outpost "
                  "epic7_side_story_resume epic7_side_story_submap side_activity_story_original",
    "activity_story": "epic7_activity_story side_activity_story_original",
    "hero_synthesis": "hero_synthesis hero_evidence hero_layering hero_profile_runtime",
    "knights_donation": "knights_donation knights_donation_ocr_reading knights_donation_resume knights_support_digits knights_original_geometry",
    "world_boss": "world_boss_evidence world_boss_resume world_boss_runner world_boss_content_team",
    "shop_refresh": "shop_refresh_evidence shop_refresh_runner shop_refresh_resume shop_refresh_original_observer",
    "sanctuary": "sanctuary",
    "labyrinth_stone": "labyrinth_stone",
    "blacksmith": "epic7_blacksmith blacksmith_runner vision_numbers global_popups",
    "daily_shop": "daily_shop",
    "daily_summon": "daily_summon",
    "pet_adoption": "pet_adoption",
    "penguin_purchase": "penguin_purchase epic7_penguin_purchase",
    "achievement": "achievement",
    "community": "community community_pages community_numbers community_redeem_receipt community_original_channel",
    "craft_equipment": "epic7_craft_equipment",
    "moonlight_theater": "moonlight_theater moonlight_receipt_content moonlight_original_contracts",
}
TRANSACTION = "arena expedition tower"
STAMINA = "story repeat world_boss side_story tower"
ROWS = "knights_donation pet_adoption sanctuary"
TEXT = ("achievement arena shop_refresh expedition hero_synthesis knights_donation labyrinth_stone "
        "moonlight_theater pet_adoption repeat side_story story craft_equipment world_boss sanctuary daily_shop daily_summon")
LOBBY = "shop_refresh sanctuary penguin_purchase community daily_shop daily_summon"
TABS = "expedition tower labyrinth_stone"
CONTROLS = {
    "lobby_sanctuary": "sanctuary penguin_purchase", "lobby_activity": "community",
    "lobby_shop_entry": "shop_refresh", "battle_general_active": TABS,
    "expedition_season_active": TABS, "expedition_season_tab": TABS, "expedition_battle_title": TABS,
}
CONTROLS.update({
    key: routes for routes, keys in (
        ("arena", "lobby_arena arena_ready list_ready challenge arena_rank_reward_close"),
        ("community", "activity_more_row_label activity_more_selected_arrow activity_web_entry_expanded_arrow "
                      "activity_web_entry_fold_arrow activity_web_entry_label"),
        ("tower", "team_battle_start prepare_title card_hint card_decide battle_failed conquer_title "
                  "season_tower_title tower_home home_enter"),
        ("story side_story activity_story", "next_stage lobby_story"),
        (STAMINA, "stamina_material"),
        ("labyrinth_stone", "battle_turn_bar lobby_episode_menu"),
        ("moonlight_theater", "battle_clear entry_card reward_popup_close watch_button"),
        ("world_boss craft_equipment", "result_title"),
        ("world_boss", "team_select_title worldboss_title"),
        ("arena story tower", "auto_off"),
        ("arena story side_story activity_story repeat tower expedition world_boss", "battle_start confirm"),
    ) for key in keys.split()
})
GATE = "check_gate cloud_scope full_regression full_regression_shards governance_selfcheck"
PACK = "arky_packaging packaging_build_gate packaging_entry packaging_self_check build_identity"
MATCH = "matcher matcher_nonfinite scaled_template_matching vision_session vision_backend_scope"
SAFETY = "manual_stop_propagation execution_safety safety_fail_closed transition_contracts"

# Native frame assertions live with the canonical business replays, not a
# separate replay of the same route. Select those owners when the guard changes.
ORIGINAL_REPLAY_GUARDS = (
    "shared_pc_business_replay::test_sanctuary_default_claim_receipts_and_closeout "
    "shared_pc_business_replay::test_world_boss_default_two_battles_receipt_and_closeout "
    "shared_pc_business_replay::test_story_battle_to_reward_and_next_stage "
    "shared_pc_business_replay::test_repeat_battle_to_replay_receipt "
    "shared_pc_business_replay::test_expedition_battle_to_result_receipt "
    "shared_pc_business_replay::test_tower_resume_selected_card_to_floor_receipt_and_closeout "
    "shared_pc_business_replay::test_shop_from_lobby_zero_paid_refresh_scans_same_archived_shelf_then_returns "
    "shared_pc_daily_combo::test_real_daily_combo_waits_for_lobby_before_next_route "
    "shared_pc_remaining_routes::test_moonlight_theater_default_free_ticket_watch_and_reward_receipt "
    "shared_pc_scenarios::test_achievement_business_completion_offline_replay "
    "arena_raw_settlement_slice::test_original_arena_existing_battle_or_quick_settlement "
    "shared_pc_remaining_routes::test_world_boss_resume_last_attempt_exhaustion_receipt "
    "shared_pc_remaining_routes::test_hero_synthesis_original_scan_and_receipt"
)
FILES = {
    ".gitignore": "check_gate governance_selfcheck telemetry_poc",
    "tools/gen_status.py": "status_doc docs_index",
    "tools/vision_calibration_probe.py": "vision_calibration",
    "tools/report_rework.py": "report_rework",
    "tools/check_route_acceptance.py": "route_acceptance",
    "tools/gen_route_icons.py": "desktop_v65_assets desktop_catalog",
    "tools/report_anchor_ledger.py": "anchor_ledger",
    "tools/_audit_icon_vs_text.py": "vision_category_probe vision_baseline visual_control_catalog",
    "desktop_qt/autoclicker.py": "autoclicker v65_desktop_window ui_c1_rendering",
    "desktop_qt/assets/mascot/animation.json": "desktop_v65_assets desktop_qt_arky v65_run_strip",
    "desktop_qt/floating.py": "v65_run_strip run_progress desktop_qt_arky ui_copy_style",
    "desktop_qt/mascot.py": "desktop_v65_assets desktop_qt_arky v65_run_strip",
    "desktop_qt/brand.py": "desktop_qt_arky desktop_v65_assets v65_desktop_window",
    "tools/check.py": GATE, "tools/githooks/pre-commit": GATE,
    "tools/githooks/commit-msg": "doc_review governance_selfcheck",
    "tools/doc_review.py": "doc_review governance_selfcheck",
    "tools/check_evidence.py": "evidence_diagnostics",
    "tools/regression_scope.py": GATE,
    "tests/fixtures/epic7_arena/original_expectations.json": ROUTES["arena"],
    "tests/fixtures/epic7_world_boss/original_expectations.json": ROUTES["world_boss"],
    "tests/fixtures/epic7_navigation/original_expectations.json": "navigation_original_regions navigation navigation_plans",
    "tests/fixtures/epic7_global/original_expectations.json": "global_popup_original_contracts",
    "tests/fixtures/epic7_shop_refresh/original_expectations.json": "shop_refresh_original_observer",
    "tests/fixtures/epic7_moonlight_theater/original_expectations.json": "moonlight_original_contracts",
    "tests/fixtures/epic7_navigation/home_return_original_expectations.json": "home_return_original_contracts",
    "tests/fixtures/epic7_hero/native_gate_expectations.json": "hero_synthesis",
    "tests/fixtures/epic7_hero/fixture_provenance.json": "hero_fixture_provenance",
    "tests/fixtures/epic7_side_story/original_period_expectations.json": ROUTES["side_story"],
    "tests/fixtures/epic7_battle_hud_pc/original_provenance.json": "vision_calibration",
    "tests/fixtures/vision_text_mapping.json": (
        "vision_text_mapping vision_ocr pc_text_transitions "
        + " ".join(ROUTES[route] for route in ("craft_equipment", "moonlight_theater", "expedition", "story"))
    ),
    "tests/fixtures/vision_text_mapping_transfer.json": (
        "vision_text_mapping vision_ocr pc_text_transitions "
        + " ".join(ROUTES[route] for route in ("pet_adoption", "knights_donation", "labyrinth_stone"))
    ),
    "tools/test_timing/per_file_seconds.json": "check_gate full_regression_shards",
    "tools/content_click_replay.py": "content_click_replay frame_geometry_check",
    "tools/vision_policy_replay.py": "vision_policy vision_class_transfer",
    "tools/vision_policy_diagnostic.py": "vision_policy",
    # This deleted test helper remains in the main-to-candidate diff.
    "tests/legacy_frame_archive.py": "default_raw_cutover_gate frame_geometry frame_geometry_check",
    "tests/fixtures/epic7_arena_local/README.md": "arena_local_result_and_vs",
    "tests/fixtures/epic7_arena_selected/README.md": "arena_selected_local_evidence",
    "tests/fixtures/epic7_story_evidence/README.md": "story_resume",
    "tests/arena_selected_observation.py": (
        "arena_selected_local_evidence arena_original_contracts arena_raw_settlement_slice "
        "arena_resume arena_runner epic7_arena evidence_diagnostics global_popups "
        "navigation resume_contracts default_raw_cutover_gate"
    ),
    "tools/_verify_pc_input_elevated.py": "pc_window pc_window_background execution_safety",
    "tools/_verify_hero_tab_elevated.py": "pc_window pc_window_background execution_safety",
    "tools/lobby_battle_acceptance.py": "lobby_battle_acceptance content_target navigation",
    "tools/benchmark_pc_capture.py": "pc_window pc_window_background",
    "tools/frame_geometry_check.py": "frame_geometry_check unicode_path_guard navigation_lobby_content_anchors",
    "tools/shop_shelf_review.py": "shop_shelf_review",
    "tools/shop_shelf_geometry.py": "shop_shelf_review",
    "tools/shop_shelf_record.py": "shop_shelf_record",
    "tools/battle_return_probe.py": "battle_return_probe content_target navigation home_return_failure",
    ".github/workflows/package-smoke.yml": PACK,
    ".github/workflows/cnb-release-mirror.yml": "cnb_release_mirror cloud_scope",
    "tools/cnb_mirror_release.mjs": "cnb_release_mirror cloud_scope",
    "tools/tests/cnb_mirror_release.test.mjs": "cnb_release_mirror cloud_scope",
    ".github/workflows/vision-baseline.yml": "vision_baseline vision_policy vision_category_probe",
    ".github/workflows/research-performance.yml": "research_full_tests",
    "tools/capture_release_screenshots.py": "desktop_qt_arky desktop_v65_assets",
    "tools/probe_background_input.py": "pc_window pc_window_background execution_safety",
    "tools/probe_pc_wgc.py": "pc_window pc_window_background pc_capture_wgc window_capture",
    "requirements-build.txt": PACK,
    "tests/fixture_images.py": "fixture_images unicode_paths default_raw_cutover_gate shared_pc_routes shared_pc_safety_gates " + ORIGINAL_REPLAY_GUARDS,
    "tests/source_match_trial.py": (
        "source_match_trial source_ladder_combination research_full_tests "
        "default_raw_cutover_gate::test_default_labyrinth_purchase_scroll_and_return_in_original_pixels "
        "labyrinth_stone shared_pc_business_replay shared_pc_remaining_routes"
    ),
    "core/telemetry_poc.py": "telemetry_poc daily_tasks desktop_worker desktop_qt_arky",
    "core/consent_state.py": "onboarding telemetry_poc daily_tasks desktop_worker desktop_qt_arky v65_desktop_window core_dependencies",
    "core/run_events.py": "run_progress runtime desktop_worker v65_run_strip v65_desktop_window",
    "core/recognition_trace.py": "recognition_trace desktop_report runtime_logging",
    "core/failure_history.py": "desktop_report diagnostic_spool runtime_evidence_diagnostics unknown_popup_recovery",
    "desktop/report.py": "desktop_report triage_report",
    "desktop/report_storage.py": "desktop_report desktop_diagnostics",
    "desktop/diagnostics.py": "desktop_diagnostics desktop_report",
    "core/evidence_diagnostics.py": "evidence_diagnostics runtime_evidence_diagnostics unicode_paths",
    "games/epic7/evidence/diagnostics.py": "evidence_diagnostics runtime_evidence_diagnostics desktop_report",
    "games/epic7/evidence/moonlight_receipt_content.py": "moonlight_receipt_content global_popups",
    "games/epic7/account_profile.py": "account vision_ocr desktop_session",
    "games/epic7/evidence/community_entry.py": "community_original_channel navigation",
    "games/epic7/evidence/pet_house_content.py": "pet_house_content pet_adoption navigation",
    "games/epic7/battle_tabs.py": "navigation navigation_plans labyrinth_stone expedition_runner tower_evidence",
    "core/vision_policy.py": "vision_policy vision_calibration matcher_nonfinite vision_shadow_replay",
    "games/epic7/unknown_screen.py": "unknown_screen unknown_screen_runners unknown_popup_recovery navigation frame_geometry_tower_probe",
    "games/epic7/vision_calibration.py": "vision_calibration vision_policy vision_tracking",
    "games/epic7/finish_home.py": "finish_at_home home_return_failure",
    "games/epic7/route_options.py": "route_options task_center_copy desktop_preflight",
    "games/epic7/route_action.py": "route_actions transition_contracts route_contract_wiring",
    "games/epic7/navigation_plan.py": "navigation_plans modes navigation",
    "games/epic7/resume_probe.py": "resume_probe resume_contracts",
    "games/epic7/route_contract.py": "route_contract route_contract_wiring route_compliance",
    "games/epic7/template_paths.py": "template_paths project_layout desktop_preflight",
    "core/frame_geometry.py": "frame_geometry pc_window pc_window_background window_capture emulator_adb "
                              "desktop_preflight shared_pc_business_replay manual_stop_propagation",
    "games/epic7/pc_canvas_evidence.py": "pc_window_fit desktop_preflight pc_capture_wgc",
    "core/pc_window_fit.py": "pc_window_fit pc_window desktop_preflight",
    "core/pc_window_recovery.py": "pc_window_fit pc_window desktop_preflight desktop_worker desktop_qt_arky",
    "core/pc_window.py": "pc_window pc_window_background pc_live_precondition manual_stop_propagation window_capture content_target default_input_guards desktop_preflight",
    "core/window.py": "maa_single_path adb_service_owner maa_discovery window_capture emulator_adb manual_stop_propagation content_target default_input_guards",
    "core/pc_capture_wgc.py": "pc_capture_wgc pc_window window_capture manual_stop_propagation",
    "core/pc_capture_gdi.py": "pc_capture_gdi pc_window window_capture",
    "core/adb_detection_transport.py": "maa_single_path adb_detection_transport adb_connection emulator_adb desktop_preflight window_capture",
    "core/adb_png_recovery.py": "emulator_adb desktop_preflight",
    "core/adb_connection.py": "adb_connection emulator_adb desktop_preflight desktop_controller desktop_session desktop_worker",
    "core/adb_raw_frame.py": "emulator_adb benchmark_shop_adb_capture",
    "core/capture_timing.py": "runtime emulator_adb pc_window pc_capture_wgc shop_refresh_runner analyze_shop_timing",
    "tools/benchmark_shop_adb_capture.py": "benchmark_shop_adb_capture",
    "tools/analyze_shop_timing.py": "analyze_shop_timing",
    "core/adb_bound_stream.py": "adb_detection_transport emulator_adb desktop_preflight content_target default_input_guards "
                                "home_bound_adb fixed_point_targets autoclicker shop_refresh_runner",
    "core/maa_compat.py": "maa_compat maa_single_path maa_discovery emulator_discovery emulator_adb desktop_preflight",
    "core/maa_discovery.py": "maa_compat maa_single_path adb_service_owner maa_discovery emulator_discovery emulator_adb desktop_preflight adb_connection packaging_self_check",
    "core/emulator_adb.py": "maa_discovery adb_detection_transport adb_service_owner maa_single_path emulator_adb emulator_discovery desktop_preflight content_target default_input_guards "
                            "home_bound_adb fixed_point_targets autoclicker shop_refresh_runner benchmark_shop_adb_capture",
    "core/emulator_rules.py": "emulator_discovery emulator_adb adb_connection desktop_preflight desktop_diagnostics",
    "core/pc_client_rules.py": "pc_client_rules desktop_preflight",
    "desktop/controller.py": "desktop_controller desktop_session desktop_worker desktop_preflight desktop_qt_arky",
    "desktop/worker.py": "desktop_worker desktop_controller desktop_qt_arky pc_window_fit",
    "desktop/preflight.py": "emulator_adb desktop_preflight desktop_environment_selection pc_live_precondition desktop_controller desktop_qt_arky pc_window pc_window_background",
    "desktop/environment_selection.py": "desktop_environment_selection desktop_preflight desktop_diagnostics emulator_adb pc_window v65_desktop_window",
    "desktop/session.py": "desktop_session desktop_controller desktop_qt_arky desktop_worker",
    "desktop_qt/app.py": "desktop_qt_arky desktop_catalog desktop_session desktop_worker ui_copy_style desktop_shutdown v65_desktop_window onboarding",
    "desktop_qt/adb_dialog.py": "desktop_qt_arky desktop_preflight desktop_controller desktop_session v65_desktop_window ui_copy_style",
    "desktop_qt/route_options_dialog.py": "route_options ui_copy_style arena_hero_lists hero_catalog",
    "games/epic7/hero_catalog.py": "hero_catalog hero_roster_check arena_hero_lists add_hero",
    "games/epic7/hero_match.py": "hero_catalog hero_roster_check arena_hero_lists add_hero",
    "games/epic7/templates/shop_refresh/SOURCES.md": ROUTES["shop_refresh"],
}

# 只有这些公共行为的实现变化才可申请全量。先排除纯注释、排版以及日志展示。
GLOBAL = {
    "core/matcher.py": ("F1", "best_match _compute_best_match _match_key _prepare_search _resize_template "
                        "_prepare _template_search _declared_original_rejection find_best_template find_template load_template "
                        "_imdecode_bytes best_match_with_fallback _legacy_best_match_with_fallback "
                        "locate_with_fallback SCALE_FALLBACK_STEPS active_backend matching_backend",
                        MATCH + " frame_geometry content_search default_raw_cutover_gate " + ORIGINAL_REPLAY_GUARDS),
    "core/vision_session.py": ("F1", "invalidate note_capture vision_execution route_vision_execution", "vision_tracking"),
    "core/visual_evidence.py": ("F1", "evaluate evaluate_strict evaluate_pages truth", "visual_evidence"),
    "core/image_io.py": ("F1", "imread", "matcher unicode_paths"),
    "core/content_target.py": ("F2", "task_action bind_task record_source clear discard_review _check_frame_age "
                               "_MAX_AGE_SECONDS", "content_target default_input_guards " + SAFETY),
    "core/runtime.py": ("F2", "_stop_if_requested check_stop check_landscape_input click swipe back capture capture_unguarded "
                        "set_capture_guard ensure_input_channel", "runtime default_input_guards " + SAFETY),
    "games/epic7/global_popups.py": ("F2", "__call__ _find_popup", "global_popups global_popup_original_contracts " + SAFETY),
    "core/supervisor.py": ("F3", "can_retry record_retry admit update observe", "supervisor conclusion_gate"),
    "games/epic7/navigation.py": ("F3", "_observe_page observe navigate _transition _wait_for_page", "navigation"),
    "games/epic7/daily_tasks.py": ("F3", "ensure_at_lobby run_daily_tasks", "daily_tasks shared_pc_daily_combo"),
    "games/epic7/home_return.py": ("F3", "return_home_v2 _at_lobby", "finish_at_home home_return_failure home_return_original_contracts complete_story_popup"),
    "main.py": ("F3", "_run_daily_scoped _build_runtime",
                "daily_tasks main_story manual_stop_propagation shared_pc_business_replay pc_window_background window_capture community default_input_guards global_popup_original_contracts"),
}
# 测试执行和签发入口。单独的业务映射表由选测契约测试验证。
EXECUTION = {
    "tools/pr_tests.py", "tools/full_regression.py", "tools/full_regression_shards.py", "tests/conftest.py",
    ".github/workflows/tests.yml", ".python-version",
}


def _control_changes(source, symbol):
    for node in ast.parse(source).body:
        if isinstance(node, (ast.Assign, ast.AnnAssign)):
            target = node.targets[0] if isinstance(node, ast.Assign) else node.target
            value = node.value
            if (getattr(target, "id", "") == symbol and isinstance(value, ast.Call)
                    and isinstance(value.func, ast.Name) and value.func.id == "frozenset"
                    and len(value.args) == 1 and isinstance(value.args[0], ast.Set)
                    and all(isinstance(k, ast.Constant) for k in value.args[0].elts)):
                return {k.value for k in value.args[0].elts}
    return set()


def _without_display_text(tree):
    for node in ast.walk(tree):
        if isinstance(node, (ast.FunctionDef, ast.ClassDef, ast.Module)) and ast.get_docstring(node) is not None:
            node.body.pop(0)
        if (isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute)
                and node.func.attr == "log" and node.args):
            message = node.args[0]
            if isinstance(message, ast.JoinedStr):
                message.values = [v for v in message.values if isinstance(v, ast.FormattedValue)]
            elif isinstance(message, ast.Constant) and isinstance(message.value, str):
                message.value = ""
    return tree


def _business_ast(source):
    """记录独立函数与常量，忽略空白和注释，保留参数、装饰器和类级语句。"""
    units = {}
    for node in _without_display_text(ast.parse(source)).body:
        if isinstance(node, ast.ClassDef):
            methods = [m for m in node.body if isinstance(m, (ast.FunctionDef, ast.AsyncFunctionDef))]
            for method in methods:
                units[f"{node.name}.{method.name}"] = ast.dump(method)
            node.body = [m for m in node.body if m not in methods]
        name = getattr(node, "name", None)
        if isinstance(node, ast.Assign) and len(node.targets) == 1:
            name = getattr(node.targets[0], "id", None)
        if isinstance(node, ast.AnnAssign):
            name = getattr(node.target, "id", None)
        if (isinstance(node, ast.ImportFrom) and node.level == 0
                and node.module == "auto_game_unified.core"
                and [(alias.name, alias.asname) for alias in node.names] == [("frame_geometry", None)]):
            # Recognize only this known dependency; other module edits remain visible.
            name = "import:frame_geometry"
        key = name or "<module>"
        units[key] = units.get(key, "") + ast.dump(node)
    return units


def changed_symbols(old, new):
    before, after = _business_ast(old), _business_ast(new)
    return {key.split(".")[-1] for key in before.keys() | after.keys() if before.get(key) != after.get(key)}


def _routes(result, names):
    for route in names.split():
        result.routes.add(route)
        result.add(ROUTES[route])
    result.add("modes safety_fail_closed transition_contracts")


def _module(result, path, symbols):
    name = PurePosixPath(path).stem
    if path in GLOBAL:
        code, triggers, targets = GLOBAL[path]
        hits = symbols.intersection(triggers.split())
        if hits:
            result.full.append(f"{code} {path} · {', '.join(sorted(hits))}")
            result.add(targets)
            symbols = symbols - hits
            if not symbols:
                return
    if path == "core/matcher.py":
        result.add(MATCH)
        for symbol in symbols:
            if symbol == "import:frame_geometry":
                result.add("frame_geometry vision_backend_parity")
            elif symbol in {"_OVERSEAS_ARENA_STATE_TEXT", "overseas_arena_state_text"}:
                result.add("navigation vision_backend_parity visual_evidence vision_text_mapping")
                _routes(result, "arena")
            elif symbol in {"FrameTemplateMeasurements", "_FrameMatchKey", "_FrameMatchValue",
                            "_FRAME_TEMPLATE_MEASUREMENTS", "__init__", "use", "lookup", "store",
                            "matching_extensions_active"}:
                result.add("content_target default_input_guards lobby_battle_acceptance recognition_trace")
            elif symbol == "scan_unique_content_template":
                result.add("content_search")
            elif symbol == "measure_raw_template_peaks":
                result.add("desktop_preflight pc_window_fit pc_capture_wgc vision_baseline")
            elif symbol == "scan_competing_templates":
                _routes(result, "shop_refresh")
                result.add("navigation")
            elif symbol in {"scan_repeated_templates", "scan_repeated_with_fallback"}:
                _routes(result, ROWS + " labyrinth_stone")
                result.add("repeated_row_identity")
            elif symbol in {"observe_match_entries", "_note_match_entry", "_notify_match_observer",
                            "observe_match_results", "experimental_match_policy", "MatchEntryCoverage"}:
                result.add("recognition_trace vision_policy vision_shadow_replay")
            elif symbol == "render_compensation_enabled":
                result.add("navigation global_popups vision_backend_parity visual_evidence vision_text_mapping vision_platform_budget")
                _routes(result, TEXT + " tower")
            elif symbol in {"_strict_scan_response", "_strict_image_pair_valid", "scan_unique_template",
                            "_scan_unique_uncached", "measure_template_score", "find_all_templates",
                            "white_mask", "WHITE_PIXEL_THRESHOLD", "SMOOTH_FALLBACK_ANCHORS",
                            "SCALE_FALLBACK_ANCHORS", "SMOOTH_SIGMA", "TEXT_FALLBACK_SCALES",
                            "TEXT_FALLBACK_NEAR_MISS", "_OVERSEAS_TEXT_SCOPE", "overseas_text_scope",
                            "configure_overseas_text", "overseas_text_enabled", "text_fallback_scales",
                            "OVERSEAS_NAMED_TEXT_ANCHORS", "overseas_named_text"}:
                result.add("navigation global_popups vision_backend_parity visual_evidence vision_text_mapping")
                _routes(result, TEXT + " tower")
            else:
                result.unknown.append(f"{path} · {symbol}")
    elif path == "core/visual_geometry.py":
        result.add("visual_geometry")
        for symbol in symbols:
            if symbol == "clipped_round_badge_present":
                _routes(result, "hero_synthesis")
            elif symbol == "gray_fraction_above":
                _routes(result, "sanctuary")
            elif symbol in {"_complete_rgb_region", "relative_value_ratio", "hsv_fraction"}:
                if symbol != "hsv_fraction":
                    _routes(result, "knights_donation")
                if symbol != "relative_value_ratio":
                    _routes(result, "achievement")
                    result.add("home_return_failure finish_at_home")
            else:
                result.unknown.append(f"{path} · {symbol}")
    elif path == "core/vision_ocr.py":
        result.add("vision_ocr")
        if "verify_ocr_installation" in symbols:
            result.add(PACK)
        if symbols - {"verify_ocr_installation"}:
            result.add("account vision_text_mapping pc_text_transitions repeated_row_identity global_popups navigation")
            _routes(result, TEXT)
    elif path == "games/epic7/shared_text.py":
        result.add("vision_ocr vision_text_mapping pc_text_transitions")
        if "read_text_backed_atom" in symbols:
            _routes(result, "sanctuary")
        if symbols & {"scan_repeated_by_literal", "read_row_label", "_label_accepts"}:
            result.add("repeated_row_identity")
            _routes(result, ROWS)
        if "find_foreground_white_text" in symbols:
            _routes(result, "craft_equipment expedition world_boss")
        if "read_single_content_literal" in symbols:
            _routes(result, "daily_shop daily_summon")
            result.add("content_search")
        if symbols - {"scan_repeated_by_literal", "read_row_label", "_label_accepts", "find_foreground_white_text",
                      "read_single_content_literal"}:
            result.add("navigation global_popups repeated_row_identity")
            _routes(result, TEXT)
    elif path == "games/epic7/transactional_runner_base.py":
        _routes(result, TRANSACTION)
        result.add(SAFETY + " conclusion_gate battle_safety_invariants")
    elif path == "games/epic7/runner_base.py":
        result.add(SAFETY + " conclusion_gate battle_safety_invariants finish_at_home")
        _routes(result, " ".join(sorted(ROUTES.keys() - set(TRANSACTION.split()) - {"shop_refresh"})))
    elif path == "games/epic7/stamina.py":
        _routes(result, STAMINA)
        result.add("ticket_exhaustion route_options")
    elif path == "games/epic7/navigation.py":
        if symbols & {"summon_entry", "_observe_page", "_locate"}:
            _routes(result, "daily_summon")
        result.add("navigation navigation_plans navigation_original_regions")
        if symbols & {"daily_store_entry", "_observe_page", "_locate"}:
            _routes(result, "daily_shop")
        if symbols & {"_LEFT_ICON_OFFSETS", "LEFT_MENU_REGION", "lobby_sanctuary", "lobby_activity", "lobby_shop_entry"}:
            _routes(result, LOBBY)
        if symbols & {"expedition_season_tab", "expedition_season_active", "battle_general_active"}:
            _routes(result, TABS)
        if "_recover_arena_wrong_tab" in symbols:
            _routes(result, "arena")
        if "_scan_activity_column" in symbols:
            _routes(result, "community")
        if symbols & {"_locate", "_click_offset", "build_navigation_templates", "NavigationTemplates", "_REGIONS"}:
            result.add("vision_backend_parity resume_contracts shared_pc_daily_combo")
    elif path == "games/epic7/lobby_text_evidence.py":
        result.add("navigation navigation_plans navigation_original_regions vision_backend_parity resume_contracts shared_pc_daily_combo")
        _routes(result, LOBBY + " arena story side_story expedition tower labyrinth_stone moonlight_theater")
    elif path == "core/vision_session.py":
        result.add("vision_session vision_tracking vision_calibration vision_class_transfer recognition_trace")
        if "read_profile_group" in symbols:
            _routes(result, "pet_adoption")
        if symbols - {"read_profile_group", "snapshot"}:
            result.add("visual_evidence vision_backend_parity")
            _routes(result, "daily_shop daily_summon")
    elif path == "desktop/catalog.py":
        result.add("desktop_catalog status_doc")
        if "PRODUCT_VERSION" in symbols:
            result.add("update_check desktop_report desktop_diagnostics desktop_qt_arky " + PACK)
        if symbols - {"PRODUCT_VERSION"}:
            result.add("modes route_options desktop_preflight task_center_copy")
    elif path in {"games/epic7/pre_battle.py", "games/epic7/evidence/pre_battle.py",
                  "games/epic7/battle_controls.py", "core/battle_supervisor.py"}:
        result.add("epic7_pre_battle epic7_battle_controls quick_battle_route_integration "
                   "battle_supervisor battle_safety_invariants manual_stop_propagation")
        _routes(result, "arena expedition story side_story activity_story repeat tower world_boss")
    elif path.startswith("games/epic7/") and name in ROUTES:
        _routes(result, name)
        if path == "games/epic7/evidence/shop_refresh.py" and symbols & {
            "ShopRefreshObserver", "REGIONS", "READABLE_TITLE_SCORE", "ROW_BUY_WHITE_THRESHOLD",
        }:
            result.add("shop_refresh_content navigation")
        if path == "games/epic7/evidence/sanctuary.py":
            if symbols & {"SANCTUARY_FOREST_ROW", "SANCTUARY_FOREST_TITLE"}:
                _routes(result, "penguin_purchase")
            if symbols & {"SANCTUARY_FOREST_ROW", "sanctuary_home_score_content"}:
                result.add("navigation sanctuary_home_content")
        if name == "story":
            _routes(result, "side_story activity_story")
    elif path in {"games/epic7/knights_support_digits.py", "games/epic7/hero_vision.py",
                  "games/epic7/hero_transition.py", "games/epic7/arena_points.py",
                  "games/epic7/community_pages.py", "games/epic7/community_numbers.py",
                  "games/epic7/activity_column.py"}:
        _routes(result, {"hero": "hero_synthesis", "knights": "knights_donation",
                         "arena": "arena"}.get(name.split("_")[0], "community"))
    elif path in {"games/epic7/evidence/route_control_catalog.py",
                  "games/epic7/evidence/navigation_control_catalog.py",
                  "games/epic7/evidence/legacy_controls.py",
                  "games/epic7/evidence/legacy_navigation.py"}:
        result.add("visual_control_catalog navigation template_paths")
    elif path == "games/epic7/evidence/shop_purchase.py":
        _routes(result, "shop_refresh labyrinth_stone pet_adoption")
    elif path == "games/epic7/modes.py":
        result.add("modes route_contract_wiring navigation_plans route_options desktop_catalog resume_contracts")
    elif path in {"games/epic7/global_popups.py", "games/epic7/global_popups_pc.py",
                  "games/epic7/relationship_unlock.py"}:
        result.add("global_popups global_popup_original_contracts navigation shared_pc_safety_gates")
        if symbols & {"_find_shared_template_notice_close", "_load_shared_notice_close",
                      "find_reward_notice_close", "load_reward_notice_templates", "build_global_popup_guard"}:
            _routes(result, "daily_shop")
    elif path == "games/epic7/home_return.py":
        result.add("home_return_failure finish_at_home navigation home_return_original_contracts complete_story_popup")
    elif path == "core/glyph_matching.py":
        _routes(result, "world_boss")
    elif path == "core/visual_evidence.py":
        result.add(" ".join(check.VISUAL_EVIDENCE_TESTS))
    elif path == "core/supervisor.py":
        result.add("supervisor conclusion_gate")
    elif path.startswith("packaging/"):
        result.add(PACK)
    elif path in check.TEST_KEYWORD_OVERRIDES:
        result.tests.update(t[5:-3] for t in check.route_tests(set(check.test_keywords(path)), _suite()))
    elif path.startswith(("core/", "desktop/", "tools/")) and f"test_{name}.py" in _suite():
        result.add(name)
    else:
        result.unknown.append(path)


def _suite():
    return sorted(p.name for p in (check.PACKAGE_DIR / "tests").glob("test_*.py"))


def _asset(result, path):
    parts = PurePosixPath(path).parts
    folder = parts[2].removeprefix("epic7_") if path.startswith("tests/") else parts[3]
    stem = PurePosixPath(path).stem
    result.add("project_layout template_paths")
    if path.startswith((
        "tests/fixtures/epic7_arena_local/",
        "tests/fixtures/epic7_arena_selected/",
        "tests/fixtures/epic7_story_evidence/",
    )):
        result.add(" ".join(check.asset_test_keywords(path)))
        return
    if path == "tests/fixtures/epic7_arena_points/opponent_points_window_roi.png":
        result.add("arena_points")
        return
    if path == "tests/fixtures/epic7_community_numbers/task_progress_window_roi_20261006.png":
        result.add("community_numbers")
        return
    if path == "tests/fixtures/_probe_wb_chest/wb_chest_live_probe.png":
        result.add(ROUTES["world_boss"])
        return
    if path == "games/epic7/templates/expedition/home.png":
        result.add("navigation navigation_expedition_home_content")
    if path == "games/epic7/templates/navigation/arena_rank_reward_close.png":
        result.add("global_popups global_popup_original_contracts")
    if path in check.CROSS_ROUTE_ORIGINAL_FIXTURE_TESTS:
        result.add(" ".join(check.CROSS_ROUTE_ORIGINAL_FIXTURE_TESTS[path]))
    if path in check.CROSS_ROUTE_TEMPLATE_TESTS:
        for consumer in check.CROSS_ROUTE_TEMPLATE_TESTS[path]:
            if consumer in ROUTES:
                _routes(result, consumer)
            else:
                result.add(consumer)
    if path in check.HOME_RETURN_CONTRACT_FIXTURES:
        result.add("home_return_original_contracts")
    if path in check.HERO_PROVENANCE_FIXTURES:
        result.add("hero_fixture_provenance")
    if path in check.GLOBAL_POPUP_CONTRACT_FIXTURES:
        result.add("global_popup_original_contracts")
    if path in check.PET_NAVIGATION_FIXTURE_TESTS:
        result.add(" ".join(check.PET_NAVIGATION_FIXTURE_TESTS[path]))
    elif path in check.NAVIGATION_ORIGINAL_FIXTURES:
        result.add("navigation_original_regions")
    if folder == "navigation":
        result.add("navigation navigation_plans navigation_original_regions")
        if not path.startswith("tests/"):
            result.add("visual_control_catalog")
        if stem in CONTROLS:
            _routes(result, CONTROLS[stem])
        elif "season" in stem or "battle_menu" in stem:
            _routes(result, TABS)
        elif "lobby" in stem:
            _routes(result, LOBBY)
        elif not path.startswith("tests/"):
            result.unknown.append(path)
    elif folder == "battle_hud_pc":
        result.add("vision_calibration")
        if stem == "battle_dark_effect":
            result.add("battle_supervisor")
    elif folder == "side_story_boss":
        _routes(result, "side_story")
    elif folder == "global":
        result.add("global_popups global_popup_original_contracts navigation shared_pc_safety_gates")
    elif stem in CONTROLS and len(parts) == 4 and path.startswith("games/epic7/templates/"):
        _routes(result, CONTROLS[stem])
        result.add("navigation")
    elif folder in {"hero", "hero_pc"}:
        _routes(result, "hero_synthesis")
    elif folder in ROUTES or folder.removesuffix("_pc") in ROUTES:
        route = folder.removesuffix("_pc")
        _routes(result, route)
        if (route in check.NAVIGATION_TEMPLATE_FOLDERS and not path.startswith("tests/")
                and (route, stem) != ("repeat", "replay")):
            result.add("navigation")
        if route == "story":
            _routes(result, STAMINA + " activity_story")
            result.add("epic7_battle_controls battle_safety_invariants navigation")
    elif folder.startswith("arena_"):
        _routes(result, "arena")
    else:
        result.unknown.append(path)


def _dict_keys(source, symbol):
    """Read the named literal registry without importing candidate code."""
    for node in ast.parse(source).body:
        if isinstance(node, (ast.Assign, ast.AnnAssign)):
            target = node.targets[0] if isinstance(node, ast.Assign) else node.target
            value = node.value
            if getattr(target, "id", "") == symbol and isinstance(value, ast.Dict):
                if all(isinstance(key, ast.Constant) and isinstance(key.value, str)
                       for key in value.keys):
                    return {key.value for key in value.keys}
    return None


def _literal_frozen_routes(source, symbol):
    """Require an explicit route set when proving that a route has been retired."""
    for node in ast.parse(source).body:
        if isinstance(node, (ast.Assign, ast.AnnAssign)):
            target = node.targets[0] if isinstance(node, ast.Assign) else node.target
            value = node.value
            if getattr(target, "id", "") != symbol:
                continue
            if (isinstance(value, ast.Call) and isinstance(value.func, ast.Name)
                    and value.func.id == "frozenset" and not value.keywords):
                if not value.args:
                    return set()
                if len(value.args) == 1 and isinstance(value.args[0], ast.Set):
                    if all(isinstance(k, ast.Constant) and isinstance(k.value, str)
                           for k in value.args[0].elts):
                        return {k.value for k in value.args[0].elts}
    return None


def _route_test_registry(source):
    for node in ast.parse(source).body:
        if isinstance(node, ast.Assign) and getattr(node.targets[0], "id", "") == "ROUTES":
            if isinstance(node.value, ast.Dict):
                if all(isinstance(key, ast.Constant) and isinstance(key.value, str)
                       and isinstance(value, ast.Constant) and isinstance(value.value, str)
                       for key, value in zip(node.value.keys, node.value.values, strict=True)):
                    return {key.value: set(value.value.split())
                            for key, value in zip(node.value.keys, node.value.values, strict=True)}
    return None


def _exclusive_retired_test(route, path, contents, old_scope, new_scope):
    name = PurePosixPath(path).stem.removeprefix("test_")
    if (any(name in tests for tests in new_scope.values())
            or any(owner in new_scope and name in tests for owner, tests in old_scope.items())):
        return False
    if name in old_scope[route]:
        return True
    # Unlisted route-specific tests need an actual dependency on the retired module.
    old, _ = contents(path)
    prefix = "auto_game_unified.games.epic7."
    imports = {node.module for node in ast.walk(ast.parse(old))
               if isinstance(node, ast.ImportFrom) and node.module}
    imports.update(alias.name for node in ast.walk(ast.parse(old))
                   if isinstance(node, ast.Import) for alias in node.names)
    route_imports = {module.removeprefix(prefix).split(".")[0]
                     for module in imports if module.startswith(prefix)}
    return route in route_imports and not route_imports.intersection(new_scope)


def _route_owns_path(route, path):
    prefixes = (
        f"games/epic7/{route}_", f"games/epic7/evidence/{route}_",
        f"games/epic7/templates/{route}/",
        f"tests/fixtures/epic7_{route}/", f"tests/fixtures/epic7_{route}_pc/",
        f"tests/test_{route}_", f"tests/test_epic7_{route}_",
        f"docs/manual_review/{route}/", f"docs/flowcharts/assets/{route}-",
        f"tools/_verify_{route}_",
    )
    exact = {
        f"games/epic7/{route}.py", f"games/epic7/evidence/{route}.py",
        f"tests/test_{route}.py", f"tests/test_epic7_{route}.py",
        f"docs/maintenance/{route}.md", f"docs/flowcharts/assets/{route}.svg",
        f"desktop/icons/{route}.png", f"desktop_qt/assets/icons/{route}.png",
    }
    return path in exact or path.startswith(prefixes)


def _retired_route_deletions(files, contents, deleted_files):
    """Accept only actual, complete removal of an already-offline route's own files."""
    if not contents or not deleted_files or not {
        "games/epic7/modes.py", "tools/regression_scope.py", "desktop/catalog.py",
    } <= set(files):
        return set()
    modes_before, modes_after = contents("games/epic7/modes.py")
    scope_before, scope_after = contents("tools/regression_scope.py")
    old_modes = _dict_keys(modes_before, "MODE_SPECS")
    new_modes = _dict_keys(modes_after, "MODE_SPECS")
    old_scope = _route_test_registry(scope_before)
    new_scope = _route_test_registry(scope_after)
    _, catalog_after = contents("desktop/catalog.py")
    old_offline = _literal_frozen_routes(modes_before, "OFFLINE_ROUTES")
    remaining = (
        _literal_frozen_routes(modes_after, "OFFLINE_ROUTES"),
        _literal_frozen_routes(catalog_after, "PAUSED_ROUTES"),
        _literal_frozen_routes(catalog_after, "PC_READY_ROUTES"),
    )
    if any(keys is None for keys in (old_modes, new_modes, old_scope, new_scope,
                                     old_offline, *remaining)):
        return set()
    retired = (
        old_offline & (old_modes - new_modes) & (old_scope.keys() - new_scope.keys())
    ) - set().union(*remaining)
    owned = set()
    for route in retired:
        if f"games/epic7/{route}.py" not in deleted_files:
            continue
        owned.update(path for path in deleted_files if _route_owns_path(route, path)
                     and not any(len(other) >= len(route) and _route_owns_path(other, path)
                                 for other in new_modes)
                     and (not path.startswith("tests/test_")
                          or _exclusive_retired_test(route, path, contents, old_scope, new_scope)))
    return owned


def _retired_emulator_scanner(files, contents, deleted_files):
    """Bounded removal of the old scanner, only together with replacement code/tests."""
    retired = {"core/emulator_discovery.py", "tests/test_adb_process_snapshot.py"}
    replacements = {"core/emulator_adb.py", "core/maa_discovery.py",
                    "tests/test_maa_single_path.py", "tests/test_adb_service_owner.py"}
    if (not contents or not retired <= set(deleted_files)
            or not retired | replacements <= set(files)):
        return set()
    if any(not contents(path)[0].strip() or contents(path)[1].strip() for path in retired):
        return set()
    if any(not contents(path)[1].strip() for path in replacements):
        return set()
    return retired


def select(files, contents=None, deleted_files=()):
    result = Scope()
    suite = _suite()
    retired_deletions = _retired_route_deletions(files, contents, set(deleted_files))
    retired_scanner = _retired_emulator_scanner(files, contents, deleted_files)
    if retired_scanner:
        result.full.append("F4 模拟器公共自动发现退役并迁移至 MAA")
        result.add(GATE + " maa_single_path adb_service_owner maa_discovery emulator_discovery "
                   "emulator_adb adb_detection_transport adb_connection desktop_preflight desktop_diagnostics")
    if retired_deletions:
        result.full.append("F4 正式移除已下线路线及专属测试")
        result.add(GATE + " " + PACK + " modes desktop_catalog desktop_session desktop_controller "
                   "desktop_worker route_contract_wiring project_layout template_paths "
                   "status_doc docs_index desktop_v65_assets v65_desktop_window")
    for path in files:
        if path in retired_deletions or path in retired_scanner:
            continue
        p = PurePosixPath(path)
        if check.is_project_doc(path) or check.bounded_behavior_tests(path) or (
            p.parent.as_posix() + "/" == check.HERO_ROSTER_PREFIX and (p.suffix == ".png" or p.name == "meta.json")
        ):
            picked, _, warnings = check.plan_tests([path], suite)
            result.tests.update(t[5:-3] for t in picked)
            result.unknown.extend(warnings)
        elif path.startswith("desktop/icons/") and p.suffix == ".png":
            result.add("desktop_catalog desktop_v65_assets")
        elif path in {"desktop_qt/app.ico", "desktop_qt/style.py"} or (
            path.startswith("desktop_qt/assets/") and p.suffix == ".png"
        ):
            result.add("desktop_v65_assets desktop_qt_arky v65_desktop_window ui_c1_rendering arky_packaging")
        elif p.parent == PurePosixPath("docs/manual_review/knights_donation") and p.suffix == ".png":
            _routes(result, "knights_donation")
        elif path.startswith(("docs/images/", "docs/flowcharts/")) and p.suffix in {".png", ".svg", ".mjs"}:
            result.add("docs_index governance_selfcheck")
        elif p.parent == PurePosixPath("tests") and p.match("test_*.py"):
            if p.name in suite and (not contents or contents(path)[1].strip()):
                result.tests.add(p.stem[5:])
            else:
                result.unknown.append(path)
        elif path.startswith(("tests/fixtures/", "games/epic7/templates/")) and p.suffix == ".png":
            _asset(result, path)
        elif path in EXECUTION or path in {"requirements-dev.txt", "requirements.txt", "pyproject.toml"}:
            result.add(GATE)
            if execution_changed(path, contents):
                result.full.append(f"F4 {path} · 执行环境、测试收集或通过记录")
        elif path in FILES:
            result.add(FILES[path])
        elif p.suffix == ".py" and contents:
            old, new = contents(path)
            symbols = changed_symbols(old, new)
            if not symbols:
                result.add("unicode_path_guard")
                if ast.dump(ast.parse(old)) != ast.dump(ast.parse(new)):
                    result.add("runtime_logging logging_service recognition_trace")
            if path == "core/matcher.py":
                for symbol in symbols & {"SCALE_FALLBACK_ANCHORS", "SMOOTH_FALLBACK_ANCHORS"}:
                    anchors = _control_changes(old, symbol) ^ _control_changes(new, symbol)
                    if anchors:
                        symbols.remove(symbol)
                        result.add(MATCH + " navigation")
                        for anchor in sorted(anchors):
                            if anchor in CONTROLS:
                                _routes(result, CONTROLS[anchor])
                            else:
                                result.unknown.append(f"{path} · {anchor}")
            if symbols:
                _module(result, path, symbols)
        elif path.startswith("packaging/"):
            result.add(PACK)
        else:
            result.unknown.append(path)

    prefixes = {
        "shop_refresh": ("shop_", "shared_pc_shop_"),
        "hero_synthesis": ("hero_", "pc_hero_", "shared_clipped_", "filter_overlay_",
                           "clipped_badge_", "missing_or_invalid_hero_", "missing_rating_"),
        "labyrinth_stone": ("labyrinth_",),
        "side_story": ("countdown_",),
    }
    for name in ("shared_pc_business_replay", "shared_pc_remaining_routes",
                 "shared_pc_safety_gates", "shared_pc_scenarios"):
        if not result.routes or name in result.tests:
            continue
        tree = ast.parse((check.PACKAGE_DIR / "tests" / f"test_{name}.py").read_text(encoding="utf-8"))
        for node in tree.body:
            if not isinstance(node, ast.FunctionDef) or not node.name.startswith("test_"):
                continue
            if any(node.name.startswith("test_" + label) for route in result.routes
                   for label in (route + "_", *prefixes.get(route, ()))):
                result.tests.add(f"{name}::{node.name}")
    for test in sorted(result.tests):
        if "test_" + test.split("::")[0] + ".py" not in suite:
            result.unknown.append(f"缺少必测文件 {test}")
            result.tests.remove(test)
    return result


def execution_changed(path, contents):
    if not contents:
        return True
    old, new = contents(path)
    if path.endswith(".py"):
        return bool(changed_symbols(old, new))
    if path == "pyproject.toml":
        import tomllib
        return tomllib.loads(old).get("tool", {}).get("pytest") != tomllib.loads(new).get("tool", {}).get("pytest")
    if path.startswith("requirements"):
        def relevant(text):
            return sorted(line.strip() for line in text.splitlines()
                          if line.strip() and not line.strip().startswith(("#", "ruff==", "mypy==")))
        return relevant(old) != relevant(new)
    def instructions(text):
        return [line for line in text.splitlines() if line.strip() and not (
            line.strip().startswith("#") or (
                line.strip().startswith("- name:") and "regression passed (" not in line
            )
        )]
    return instructions(old) != instructions(new)
