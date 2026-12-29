"""Candidate: reuse ordinary scores before scale/representation conversion.

Use the existing bounded scalar LRU, never keep a second result cache or
pixel buffers. No skipped business decisions or changed scan order.
"""
from collections import Counter
from contextlib import contextmanager
import hashlib
import json
import math
import os
from pathlib import Path
from threading import get_ident

import cv2
import numpy as np

from auto_game_unified.core import matcher


def _native_functions():
    return (
        matcher.find_best_template, matcher.best_match, matcher._template_search,
        matcher._prepare, matcher.white_mask, matcher._compute_best_match,
        matcher._prepare_search, matcher._resize_template,
        cv2.resize, cv2.GaussianBlur, cv2.inRange, cv2.matchTemplate,
        cv2.minMaxLoc, np.nan_to_num, np.ascontiguousarray,
    )


def _image(image):
    return (
        type(image) is np.ndarray and image.dtype == np.uint8
        and image.ndim in (2, 3)
        and (image.ndim == 2 or image.shape[2] == 3)
        and 0 < image.nbytes <= 4 * 1024**2
        and all(s > 0 for s in image.strides)
    )


class SourceMatch:
    def __init__(self, *, verify=False):
        self.verify = verify
        self.functions = _native_functions()
        self.thread = get_ident()
        self.stats = Counter()
        self.by_backend = {}

    def resolve(self, screen, template, region, reference_size, mode, template_scale):
        # Single raw/native path already has an efficient scalar key.
        if mode == matcher.MATCH_MODE_RAW and template_scale == 1.0:
            return False, None
        self.stats["eligible_requests"] += 1
        if not (
            get_ident() == self.thread
            and _native_functions() == self.functions
            and matcher.MATCH_CACHE_ENABLED
            and matcher._MATCH_ENTRIES.get() is None
            and matcher._MATCH_OBSERVER.get() is None
            and matcher._DIRECT_MATCH_OBSERVER.get() is None
            and matcher._MATCH_POLICY.get() is None
            and mode in matcher.MATCH_MODES
            and type(template_scale) in (int, float)
            and math.isfinite(template_scale) and 0 < template_scale <= 2
            and type(screen) is np.ndarray and screen.dtype == np.uint8
            and screen.ndim in (2, 3)
            and (screen.ndim == 2 or screen.shape[2] == 3)
            and _image(template) and screen.ndim == template.ndim
            and (reference_size is None or (
                type(reference_size) is tuple and len(reference_size) == 2
                and all(type(v) is int and v > 0 for v in reference_size)
                and reference_size == (screen.shape[1], screen.shape[0])))
            and (region is None or (
                type(region) is tuple and len(region) == 4
                and all(type(v) is int for v in region)
                and min(region[:2]) >= 0 and min(region[2:]) > 0))
        ):
            self.stats["bypassed"] += 1
            return False, None
        x, y, w, h = region if region is not None else (
            0, 0, screen.shape[1], screen.shape[0])
        search = screen[y:y + h, x:x + w]
        if not _image(search) or search.shape[:2] != (h, w):
            self.stats["bypassed"] += 1
            return False, None
        scale = float(template_scale)
        width = max(1, round(template.shape[1] * scale))
        height = max(1, round(template.shape[0] * scale))
        if h < height or w < width:
            self.stats["bypassed"] += 1
            return False, None
        # Include effective resize dimensions AND interpolation. Distinct scale
        # labels with identical effective operations can reuse the score; the
        # returned scale remains the actual requested one.
        interpolation = (
            None if scale == 1.0 else
            cv2.INTER_AREA if scale < 1.0 else cv2.INTER_CUBIC
        )
        config = (
            mode, matcher.SMOOTH_SIGMA, matcher.white_mask.__defaults__,
            cv2.getNumThreads(), cv2.useOptimized(), cv2.ocl.useOpenCL(),
            search.shape, search.dtype.str, search.strides,
            template.shape, template.dtype.str, template.strides,
            width, height, interpolation,
        )
        digest = hashlib.sha256(repr(config).encode("ascii"))
        digest.update(np.ascontiguousarray(search).data)
        digest.update(np.ascontiguousarray(template).data)
        # Old prepared-input keys are exactly 16 bytes. This domain is disjoint
        # and uses the SAME cache, capacity and clear/eviction operations.
        key = b"source-v1:" + digest.digest()
        backend = matcher.active_backend()
        counts = self.by_backend.setdefault(backend, Counter())
        counts["calls"] += 1
        cached = matcher._MATCH_CACHE.get(key)
        if cached is not None:
            counts["hits"] += 1
            self.stats["hits"] += 1
            if self.verify:
                # Real fresh resize, preparation and native scoring, not
                # another cache lookup. Preserve the original score semantics.
                # Bypass the other transform resolver during independent
                # verification: a source hit cannot be verified by a ladder hit.
                token = matcher._LADDER_RESIZE.set(None)
                try:
                    prepared = matcher._template_search(
                        screen, template, region, reference_size, template_scale)
                finally:
                    matcher._LADDER_RESIZE.reset(token)
                assert prepared is not None
                src, ref, ox, oy = prepared
                assert (ox, oy, ref.shape[1], ref.shape[0]) == (x, y, width, height)
                if mode != matcher.MATCH_MODE_RAW:
                    src = matcher._prepare(src, mode)
                    ref = matcher._prepare(ref, mode)
                actual = matcher._compute_best_match(src, ref, mode)
                assert actual == cached, "source score or location differs"
                self.stats["verified"] += 1
                counts["verified"] += 1
            matcher._note_match_entry("best_match")
            matcher._MATCH_CACHE.move_to_end(key)
            score, location = cached
        else:
            counts["misses"] += 1
            self.stats["misses"] += 1
            prepared = matcher._template_search(
                screen, template, region, reference_size, template_scale)
            if prepared is None:
                raise AssertionError("source geometry differs from original")
            src, ref, ox, oy = prepared
            assert (ox, oy, ref.shape[1], ref.shape[0]) == (x, y, width, height)
            score, location = matcher.best_match(src, ref, mode=mode, _source_key=key)
        return True, matcher.Match(
            (x + location[0] + width // 2, y + location[1] + height // 2),
            score, scale,
        )


# Only Windows ABBA-qualified real-image nodes. Do not turn a test-file name
# into permission to cache unrelated matcher, mutation, or tracing tests.
QUALIFIED_SOURCE_NODES = frozenset({
    "tests/test_default_raw_cutover_gate.py::test_default_labyrinth_purchase_scroll_and_return_in_original_pixels[emulator]",
    "tests/test_default_raw_cutover_gate.py::test_default_labyrinth_purchase_scroll_and_return_in_original_pixels[pc]",
    "tests/test_labyrinth_stone.py::test_a_room_that_has_not_settled_yet_waits_instead_of_giving_up",
    "tests/test_labyrinth_stone.py::test_content_list_search_reuses_visible_target_and_stops_after_three_swipes[pc]",
    "tests/test_labyrinth_stone.py::test_fixture_is_recognised_as_its_page[battle_menu-LabyrinthStoneState.BATTLE_MENU]",
    "tests/test_labyrinth_stone.py::test_list_rendering_variants_never_become_an_unrelated_page",
    "tests/test_labyrinth_stone.py::test_map_closes_itself_after_three_pans",
    "tests/test_labyrinth_stone.py::test_map_correction_direction_is_part_of_stable_signature",
    "tests/test_labyrinth_stone.py::test_map_overflow_correction_reaches_clickable_exit_with_real_runner[pc]",
    "tests/test_labyrinth_stone.py::test_map_pan_budget_is_consumed_only_by_real_swipes[pc]",
    "tests/test_labyrinth_stone.py::test_map_pan_exception_stops_without_confirming_input",
    "tests/test_labyrinth_stone.py::test_map_pans_until_the_merchant_pin_shows_up",
    "tests/test_labyrinth_stone.py::test_pc_list_header_is_recognised_through_the_text_fallback",
    "tests/test_labyrinth_stone.py::test_returning_to_lobby_without_scanning_is_a_failure",
    "tests/test_labyrinth_stone.py::test_runner_buys_friendship_only_after_the_same_row_turns_sold",
    "tests/test_labyrinth_stone.py::test_runner_fails_loudly_when_the_pass_was_blocked",
    "tests/test_labyrinth_stone.py::test_runner_leaves_shop_when_scroll_reaches_verified_bottom",
    "tests/test_labyrinth_stone.py::test_runner_records_real_swipes_and_requires_verified_shop_bottom[none]",
    "tests/test_labyrinth_stone.py::test_runner_refuses_a_mismatching_maze_purchase_dialog",
    "tests/test_labyrinth_stone.py::test_runner_retries_confirm_while_the_dialog_is_still_open",
    "tests/test_labyrinth_stone.py::test_runner_searches_list_head_then_tail_before_clicking_entry[1]",
    "tests/test_labyrinth_stone.py::test_runner_searches_list_head_then_tail_before_clicking_entry[2]",
    "tests/test_labyrinth_stone.py::test_runner_searches_list_head_then_tail_before_clicking_entry[3]",
    "tests/test_labyrinth_stone.py::test_runner_shop_pixel_change_cannot_prove_the_scan_complete",
    "tests/test_labyrinth_stone.py::test_runner_waits_for_the_same_row_to_turn_sold_then_times_out[dim_button]",
    "tests/test_labyrinth_stone.py::test_runner_waits_for_the_same_row_to_turn_sold_then_times_out[neighbor]",
    "tests/test_labyrinth_stone.py::test_runner_waits_for_the_same_row_to_turn_sold_then_times_out[unchanged]",
    "tests/test_labyrinth_stone.py::test_shared_pc_completed_first_region_still_selects_it",
    "tests/test_labyrinth_stone.py::test_shared_pc_selects_first_region_before_opening_team",
    "tests/test_labyrinth_stone.py::test_switches_to_region_one_when_it_is_not_selected",
    "tests/test_labyrinth_stone.py::test_team_title_requires_consecutive_observations[recovered-pc]",
    "tests/test_labyrinth_stone.py::test_team_title_requires_consecutive_observations[unconfirmed-pc]",
    "tests/test_labyrinth_stone.py::test_walking_west_is_bounded",
    "tests/test_shared_pc_business_replay.py::test_activity_story_default_manual_start[emulator]",
    "tests/test_shared_pc_business_replay.py::test_activity_story_default_manual_start[pc]",
    "tests/test_shared_pc_business_replay.py::test_arena_default_battle_to_result_receipt[pc]",
    "tests/test_shared_pc_business_replay.py::test_blacksmith_original_route_keeps_sale_and_challenge_evidence[challenge-pc]",
    "tests/test_shared_pc_business_replay.py::test_craft_equipment_default_ten_item_receipt_and_closeout[emulator]",
    "tests/test_shared_pc_business_replay.py::test_craft_equipment_default_ten_item_receipt_and_closeout[pc]",
    "tests/test_shared_pc_business_replay.py::test_craft_original_runs_from_lobby_through_receipt_and_returns[none-emulator]",
    "tests/test_shared_pc_business_replay.py::test_craft_original_runs_from_lobby_through_receipt_and_returns[none-pc]",
    "tests/test_shared_pc_business_replay.py::test_expedition_battle_to_result_receipt[pc]",
    "tests/test_shared_pc_business_replay.py::test_expedition_original_manually_started_battle_toggles_once[emulator]",
    "tests/test_shared_pc_business_replay.py::test_expedition_original_manually_started_battle_toggles_once[pc]",
    "tests/test_shared_pc_business_replay.py::test_labyrinth_default_entry_from_team_with_verified_title[emulator]",
    "tests/test_shared_pc_business_replay.py::test_labyrinth_default_entry_from_team_with_verified_title[pc]",
    "tests/test_shared_pc_business_replay.py::test_labyrinth_default_entry_refuses_unconfirmed_map_title[missing-from-lobby-pc]",
    "tests/test_shared_pc_business_replay.py::test_labyrinth_default_entry_refuses_unconfirmed_map_title[missing-from-team-pc]",
    "tests/test_shared_pc_business_replay.py::test_labyrinth_default_entry_refuses_unconfirmed_map_title[other-map-from-lobby-pc]",
    "tests/test_shared_pc_business_replay.py::test_labyrinth_default_entry_refuses_unconfirmed_map_title[other-map-from-team-pc]",
    "tests/test_shared_pc_business_replay.py::test_labyrinth_original_purchase_scroll_and_return[unchanged-row-emulator]",
    "tests/test_shared_pc_business_replay.py::test_labyrinth_original_purchase_scroll_and_return[unchanged-row-pc]",
    "tests/test_shared_pc_business_replay.py::test_pet_adoption_original_no_purchase_receipt_and_closeout[pc]",
    "tests/test_shared_pc_business_replay.py::test_repeat_battle_to_replay_receipt[pc]",
    "tests/test_shared_pc_business_replay.py::test_repeat_original_quick_switch_and_two_receipts[emulator]",
    "tests/test_shared_pc_business_replay.py::test_repeat_original_quick_switch_and_two_receipts[pc]",
    "tests/test_shared_pc_business_replay.py::test_sanctuary_default_claim_receipts_and_closeout[pc]",
    "tests/test_shared_pc_business_replay.py::test_shop_from_lobby_zero_paid_refresh_scans_same_archived_shelf_then_returns[bottom-emulator]",
    "tests/test_shared_pc_business_replay.py::test_shop_from_lobby_zero_paid_refresh_scans_same_archived_shelf_then_returns[bottom-pc]",
    "tests/test_shared_pc_business_replay.py::test_shop_from_lobby_zero_paid_refresh_scans_same_archived_shelf_then_returns[lobby-pc]",
    "tests/test_shared_pc_business_replay.py::test_shop_from_lobby_zero_paid_refresh_scans_same_archived_shelf_then_returns[top-pc]",
    "tests/test_shared_pc_business_replay.py::test_story_battle_to_reward_and_next_stage[pc]",
    "tests/test_shared_pc_business_replay.py::test_story_original_dark_battle_to_reward_and_next_stage[emulator]",
    "tests/test_shared_pc_business_replay.py::test_story_original_dark_battle_to_reward_and_next_stage[pc]",
    "tests/test_shared_pc_business_replay.py::test_tower_original_from_activity_tab_to_fast_clear_receipt[False-pc]",
    "tests/test_shared_pc_business_replay.py::test_tower_original_from_activity_tab_to_fast_clear_receipt[True-emulator]",
    "tests/test_shared_pc_business_replay.py::test_tower_original_from_activity_tab_to_fast_clear_receipt[True-pc]",
    "tests/test_shared_pc_business_replay.py::test_tower_resume_selected_card_to_floor_receipt_and_closeout[pc]",
    "tests/test_shared_pc_business_replay.py::test_world_boss_default_two_battles_receipt_and_closeout[pc]",
    "tests/test_shared_pc_remaining_routes.py::test_arena_default_result_confirmation_receipt[pc]",
    "tests/test_shared_pc_remaining_routes.py::test_expedition_default_empty_posters_terminal[pc]",
    "tests/test_shared_pc_remaining_routes.py::test_knights_donation_default_support_and_weekly_receipts[emulator]",
    "tests/test_shared_pc_remaining_routes.py::test_knights_donation_default_support_and_weekly_receipts[pc]",
    "tests/test_shared_pc_remaining_routes.py::test_moonlight_theater_default_free_ticket_watch_and_reward_receipt[pc]",
    "tests/test_shared_pc_remaining_routes.py::test_moonlight_theater_default_no_ticket_cancel_and_closeout[pc]",
    "tests/test_shared_pc_remaining_routes.py::test_side_story_default_exhausted_entry_terminal[pc]",
    "tests/test_shared_pc_remaining_routes.py::test_story_default_resume_completion_receipt[pc]",
    "tests/test_shared_pc_remaining_routes.py::test_tower_default_conquered_terminal[pc]",
})


def qualified_source_node(nodeid: str) -> bool:
    node = nodeid.replace("\\", "/").removeprefix("auto_game_unified/")
    return node in QUALIFIED_SOURCE_NODES


@contextmanager
def scoped_source_match(nodeid: str, mode: str):
    if (mode == "off" or not qualified_source_node(nodeid)
            or not matcher.MATCH_CACHE_ENABLED
            or matcher._SOURCE_MATCH_RESOLVER.get() is not None
            or matcher._STRICT_SCAN_RESOLVER.get() is not None
            or matcher._LADDER_FACTORY.get() is not None
            or matcher._LADDER_RESIZE.get() is not None):
        yield
        return
    trial = SourceMatch(verify=mode == "verify")
    token = matcher._SOURCE_MATCH_RESOLVER.set(trial.resolve)
    try:
        yield
    finally:
        matcher._SOURCE_MATCH_RESOLVER.reset(token)
        if mode == "verify":
            assert trial.stats["hits"] == trial.stats["verified"]
        # Isolated research branch only: prove the scoped resolver was exercised.
        research_output = os.environ.get("EPIC7_SCOPED_RESEARCH_STATS")
        if research_output:
            with Path(research_output).open("a", encoding="utf-8") as handle:
                handle.write(json.dumps({"nodeid": nodeid, "stats": dict(trial.stats),
                                         "mode": mode}) + "\n")


def pytest_addoption(parser):
    parser.addoption("--source-match", choices=("off", "verify", "reuse"), default="off")


def pytest_configure(config):
    mode = config.getoption("--source-match")
    config._source_match_trial = None
    if mode != "off":
        trial = SourceMatch(verify=mode == "verify")
        config._source_match_trial = (trial, matcher._SOURCE_MATCH_RESOLVER.set(trial.resolve))


def pytest_unconfigure(config):
    state = config._source_match_trial
    if state is None:
        return
    trial, token = state
    matcher._SOURCE_MATCH_RESOLVER.reset(token)
    payload = {"mode": config.getoption("--source-match"),
               "stats": dict(trial.stats),
               "by_backend": {k: dict(v) for k, v in trial.by_backend.items()}}
    output = os.environ.get("EPIC7_SOURCE_MATCH_STATS")
    if output:
        Path(output).write_text(json.dumps(payload, indent=2), encoding="utf-8")
    print("[source-match] " + json.dumps(payload), flush=True)
