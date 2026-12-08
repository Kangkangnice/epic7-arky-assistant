"""Opt-in prepared-key reuse for audited real replay tests, not production."""
from collections import Counter, OrderedDict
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


class MatchCacheLedger(OrderedDict):
    """Count actual cache access and invalidation without retaining event data."""

    def __init__(self, existing):
        super().__init__(existing)
        self.stats = Counter()

    def get(self, key, default=None):
        if key in self:
            self.stats["hits"] += 1
        else:
            self.stats["misses"] += 1
        return super().get(key, default)

    def clear(self):
        self.stats["clears"] += 1
        self.stats["cleared_entries"] += len(self)
        super().clear()

    def popitem(self, last=True):
        self.stats["evictions"] += 1
        return super().popitem(last=last)
