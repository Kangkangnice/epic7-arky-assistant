"""Opt-in prepared-key reuse for audited real replay tests, not production."""
from collections import Counter, OrderedDict
import os
from time import perf_counter
from threading import get_ident

import cv2
import numpy as np

from auto_game_unified.core import matcher


# These are real full-route replays. Keep direct visual and fault-injection
# tests outside the optional resolver, even if they live in the same file.
REPLAY_NAMES = frozenset({
    "test_activity_story_default_manual_start",
    "test_sanctuary_default_claim_receipts_and_closeout",
    "test_pet_adoption_default_no_purchase_receipt_and_closeout",
    "test_penguin_purchase_default_fifty_receipt_and_closeout",
    "test_craft_equipment_default_ten_item_receipt_and_closeout",
    "test_world_boss_default_two_battles_receipt_and_closeout",
    "test_story_default_battle_to_reward_and_next_stage",
    "test_repeat_default_battle_to_replay_receipt",
    "test_expedition_default_battle_to_result_receipt",
    "test_arena_default_battle_to_result_receipt",
    "test_tower_resume_selected_card_to_floor_receipt_and_closeout",
})
REPLAY_FILE = "test_shared_pc_business_replay.py"
REMAINING = frozenset({
    "test_story_default_resume_completion_receipt",
    "test_knights_donation_default_support_and_weekly_receipts",
    "test_moonlight_theater_default_no_ticket_cancel_and_closeout",
    "test_moonlight_theater_default_free_ticket_watch_and_reward_receipt",
    "test_labyrinth_stone_default_real_purchase_and_giveup_receipt",
    "test_side_story_default_exhausted_entry_terminal",
    "test_expedition_default_empty_posters_terminal",
    "test_arena_default_result_confirmation_receipt",
    "test_world_boss_default_two_battle_receipts",
    "test_tower_default_conquered_terminal",
    "test_hero_synthesis_default_verified_empty_scan",
})


# Explicitly reviewed real Runner/navigation cases. No standalone vision
# calibration, fake matcher, OCR fault injection, or direct observer tests.
HOTSPOT_CASES = {
    ("test_labyrinth_stone.py", None): frozenset({
        "test_runner_records_real_swipes_and_requires_verified_shop_bottom",
        "test_runner_buys_friendship_only_after_quota_drops_and_keeps_stone_rows",
    }),
    ("test_navigation.py", "NavigationTests"): frozenset({
        "test_arena_navigation_uses_mode_selection_page",
        "test_expedition_navigation_uses_verified_three_step_route",
        "test_labyrinth_navigation_switches_back_from_the_remembered_season_tab",
        "test_labyrinth_navigation_switches_back_from_the_remembered_third_tab",
        "test_expedition_navigation_follows_the_card_after_season_rotation",
    }),
    ("test_navigation.py", "WorldBossNavigationTests"): frozenset({
        "test_worldboss_home_is_reached_after_the_support_reward_popup_is_closed",
        "test_navigation_walks_lobby_then_knights_then_world_boss",
    }),
    ("test_knights_donation.py", "KnightsDonationRunnerTests"): frozenset({
        "test_pc_request_receipt_resumes_support_after_one_submission",
        "test_the_whole_route_walks_through_without_a_single_blind_click",
        "test_the_greyed_request_button_is_never_clicked_by_the_real_runner",
    }),
}


def is_hotspot_node(node):
    name = getattr(node, "originalname", None) or node.name.split("[", 1)[0]
    cls = getattr(node, "cls", None)
    return name in HOTSPOT_CASES.get(
        (node.path.name, None if cls is None else cls.__name__), (),
    )


def is_replay_node(node, *, daily=False):
    """Match only reviewed real business replay functions, not entire files."""
    name = getattr(node, "originalname", None)
    file = node.path.name
    return (
        (os.environ.get("EPIC7_HOTSPOT_SCOPE") == "1" and is_hotspot_node(node))
        or (file == REPLAY_FILE and name in REPLAY_NAMES)
        or (file == "test_shared_pc_remaining_routes.py" and name in REMAINING)
        or (daily and file == "test_shared_pc_daily_combo.py"
            and name == "test_real_daily_combo_waits_for_lobby_before_next_route")
    )


class PreparedKeys:
    """Map complete raw input fingerprints to keys of the existing score LRU.

    A known key alone never authorizes a hit: the original score LRU must
    still contain that key. Its order, capacity and clear operations remain
    authoritative. No pixel arrays or score values are retained here.
    """

    def __init__(self, *, verify: bool, capacity: int = 12000):
        if not 1 <= capacity <= 20000:
            raise ValueError("Invalid prepared key capacity")
        self.verify = verify
        self.capacity = capacity
        self.keys = OrderedDict()
        self.stats = Counter()
        self.thread = get_ident()
        self.functions = self._functions()

    @staticmethod
    def _functions():
        return (matcher._prepare, matcher.white_mask, matcher._match_key,
                cv2.GaussianBlur, cv2.inRange, cv2.matchTemplate, cv2.minMaxLoc,
                np.nan_to_num)

    @staticmethod
    def _image_ok(image):
        return (type(image) is np.ndarray and image.dtype == np.uint8
                and image.ndim in (2, 3) and image.size > 0
                and (image.ndim == 2 or image.shape[2] == 3)
                and 0 < image.nbytes <= 2 * 1024**2
                and all(stride > 0 for stride in image.strides))

    def resolve(self, search, template, mode):
        self.stats["calls"] += 1
        if not (get_ident() == self.thread
                and self._functions() == self.functions
                and mode in (matcher.MATCH_MODE_SMOOTH, matcher.MATCH_MODE_WHITE_MASK)
                and self._image_ok(search) and self._image_ok(template)
                and search.ndim == template.ndim
                and search.shape[0] >= template.shape[0]
                and search.shape[1] >= template.shape[1]):
            self.stats["bypassed"] += 1
            return None, None
        start = perf_counter()
        identity = (mode, matcher.SMOOTH_SIGMA, matcher.white_mask.__defaults__,
                    cv2.getNumThreads(), cv2.useOptimized(), cv2.ocl.useOpenCL(),
                    search.strides, template.strides, matcher._match_key(search, template))
        old = self.keys.get(identity)
        if old is not None:
            self.keys.move_to_end(identity)
            self.stats["known"] += 1
        self.stats["key_seconds"] += perf_counter() - start

        def remember(actual):
            if old is not None:
                assert actual == old, "prepared key differs for identical raw input"
                self.stats["verified"] += 1
            else:
                self.keys[identity] = actual
                if len(self.keys) > self.capacity:
                    self.keys.popitem(last=False)
                self.stats["peak_entries"] = max(self.stats["peak_entries"], len(self.keys))

        if old is not None and not self.verify and old in matcher._MATCH_CACHE:
            self.stats["early_hits"] += 1
            return old, None
        return None, remember
