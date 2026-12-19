"""Read two original game captures from one target. Never sends game input."""
from __future__ import annotations

import argparse
import json
from pathlib import Path
from typing import TYPE_CHECKING

from auto_game_unified.core.matcher import matching_backend
from auto_game_unified.games.epic7 import global_popups as popups
from auto_game_unified.games.epic7.template_paths import resolve_template_dir
from auto_game_unified.tools.frame_geometry_check import (
    _read_only_navigator, find_navigation_blocker_in_pair, inspect_native_lobby_pair,
)

if TYPE_CHECKING:
    from auto_game_unified.core.content_target import ContentObservationPair


def _capture_pair(backend: str) -> ContentObservationPair:
    if backend == "pc":
        from auto_game_unified.core.pc_window import Epic7PcWindow

        return Epic7PcWindow().capture_matching_content_pair()
    if backend == "emulator":
        from auto_game_unified.core.window import Epic7Window

        return Epic7Window().capture_matching_content_pair()
    raise ValueError("unknown capture backend")


def _foreground_reader(backend: str) -> popups.Epic7GlobalPopupGuard:
    root = resolve_template_dir(Path(__file__).resolve().parents[1] / "games/epic7/templates", backend)
    shared, navigation = root / "global", root / "navigation"
    # Only the layers inspect_original understands. This is not the production
    # action guard and is never installed in a Runtime.
    return popups.Epic7GlobalPopupGuard(
        popups.load_network_reconnect_templates(shared),
        equipment_bag_full_templates=popups.load_equipment_bag_full_templates(shared),
        web_network_error_templates=popups.load_web_network_error_templates(navigation),
        date_change_templates=popups.load_date_change_templates(shared),
        login_reward_templates=popups.load_login_reward_templates(shared),
        intimacy_templates=popups.load_intimacy_level_up_templates(shared),
        tutorial_skip_templates=popups.load_tutorial_skip_templates(shared),
        battle_start_confirm_templates=popups.load_battle_start_confirm_templates(shared),
        friendship_templates=popups.load_friendship_points_templates(shared),
        friend_request_templates=popups.load_friend_request_templates(root / "story"),
        side_story_notice_templates=popups.load_side_story_notice_templates(shared),
        reward_notice_templates=popups.load_reward_notice_templates(shared),
        knights_signin_templates=popups.load_knights_signin_templates(navigation),
        gift_support_templates=popups.load_gift_support_templates(navigation),
        knights_weekly_reward_templates=popups.load_knights_weekly_reward_templates(navigation),
        worldboss_support_reward_templates=popups.load_worldboss_support_reward_templates(navigation),
        arena_rank_reward_templates=popups.load_arena_rank_reward_templates(navigation),
        account_rank_up_templates=popups.load_account_rank_up_templates(shared),
        account_level_up_templates=popups.load_account_level_up_templates(shared),
    )



_BATTLE_MENU_PAGES = ("battle_menu", "season_menu", "battle_other_menu")
_ROUTE_HOME_PAGES = ("expedition_home", "tower_home")


def _inspect_expected_page_pair(
    pair: ContentObservationPair, *, backend: str,
    foreground_guard: popups.Epic7GlobalPopupGuard, expected: str,
) -> dict:
    """Report a same-page anchor comparison, never route admission."""
    report = {
        "mode": "read_only", "dispatch": "forbidden", "retirement_ready": False,
        "foreground_fully_verified": False, "expected_page": expected,
    }
    frames = pair.first.rgb, pair.second.rgb
    with matching_backend(backend):
        foreground = [foreground_guard.inspect_original(frame) for frame in frames]
        report["foreground"] = [
            {"status": item.status, "name": item.name, "reason": item.reason} for item in foreground
        ]
        generic_close = popups.OriginalPopupEvidence("unsafe", "unknown_popup", "untyped-close-label")
        if any(item.status != "not_covered" and item != generic_close for item in foreground):
            return {**report, "status": "foreground_blocks_comparison"}
        if any(item.status == "not_covered" and item.reason != "unverified-foreground" for item in foreground):
            return {**report, "status": "foreground_reader_not_supported"}
        # A route-owned title can identify a generic close label, never clear its veto.
        for index, frame in enumerate(frames):
            try:
                notice = popups.find_season_commission_close(frame, content_render=frame)
            except popups.SharedNoticeCloseUnconfirmed:
                report["foreground"][index] = {
                    "status": "unsafe", "name": "season_commission", "reason": "close-not-confirmed",
                }
            else:
                if notice is not None:
                    report["foreground"][index] = {
                        "status": "confirmed", "name": "season_commission", "reason": None,
                    }
        if any(item["status"] != "not_covered" for item in report["foreground"]):
            return {**report, "status": "foreground_blocks_comparison"}
        navigator = _read_only_navigator(backend, battle_content_pilot=False)
        if find_navigation_blocker_in_pair(navigator, frames, report["foreground"]):
            return {**report, "status": "foreground_blocks_comparison"}
        if expected == "expedition_home":
            reader = navigator.observe_expedition_home_anchors_content
        elif expected == "tower_home":
            reader = navigator.observe_tower_home_anchors_content
        else:
            reader = navigator.observe_battle_menu_anchors_content
        pages = [reader(frame).name for frame in frames]
    kind = "route_home" if expected in _ROUTE_HOME_PAGES else "battle_menu"
    status = (
        f"same_{kind}_anchors_for_comparison" if pages == [expected, expected]
        else f"expected_{kind}_anchors_not_confirmed"
    )
    return {**report, "status": status, "observed_pages": pages}

def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--backend", required=True, choices=("pc", "emulator"))
    destinations = parser.add_mutually_exclusive_group()
    destinations.add_argument("--expected-battle-page", choices=_BATTLE_MENU_PAGES)
    destinations.add_argument("--expected-route-home", choices=_ROUTE_HOME_PAGES)
    args = parser.parse_args(argv)
    try:
        foreground = _foreground_reader(args.backend)
        pair = _capture_pair(args.backend)
        expected = args.expected_battle_page or args.expected_route_home
        if expected is None:
            report = inspect_native_lobby_pair(pair, backend=args.backend, foreground_guard=foreground)
        else:
            report = _inspect_expected_page_pair(
                pair, backend=args.backend, foreground_guard=foreground, expected=expected,
            )
    except Exception as error:  # CLI boundary; no private paths, device IDs or input callbacks.
        print(json.dumps({"mode": "read_only", "dispatch": "forbidden", "backend": args.backend,
                          "error": type(error).__name__}))
        return 1
    print(json.dumps({**report, "backend": args.backend, "capture_pair": "same_target"}, indent=2))
    return 0 if report["status"] in {
        "same_lobby_point_for_comparison", "same_standard_lobby_point_for_comparison",
        "same_battle_menu_anchors_for_comparison", "same_route_home_anchors_for_comparison",
    } else 2


if __name__ == "__main__":
    raise SystemExit(main())
