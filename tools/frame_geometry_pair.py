"""Read two original game captures from one target. Never sends game input."""
from __future__ import annotations

import argparse
import json
from pathlib import Path
from typing import TYPE_CHECKING

from auto_game_unified.games.epic7 import global_popups as popups
from auto_game_unified.games.epic7.template_paths import resolve_template_dir
from auto_game_unified.tools.frame_geometry_check import inspect_native_lobby_pair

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
        friendship_templates=popups.load_friendship_points_templates(shared),
        knights_signin_templates=popups.load_knights_signin_templates(navigation),
        gift_support_templates=popups.load_gift_support_templates(navigation),
        knights_weekly_reward_templates=popups.load_knights_weekly_reward_templates(navigation),
        worldboss_support_reward_templates=popups.load_worldboss_support_reward_templates(navigation),
        arena_rank_reward_templates=popups.load_arena_rank_reward_templates(navigation),
    )


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--backend", required=True, choices=("pc", "emulator"))
    args = parser.parse_args(argv)
    try:
        foreground = _foreground_reader(args.backend)
        pair = _capture_pair(args.backend)
        report = inspect_native_lobby_pair(pair, backend=args.backend, foreground_guard=foreground)
    except Exception as error:  # CLI boundary; no private paths, device IDs or input callbacks.
        print(json.dumps({"mode": "read_only", "dispatch": "forbidden", "backend": args.backend,
                          "error": type(error).__name__}))
        return 1
    print(json.dumps({**report, "backend": args.backend, "capture_pair": "same_target"}, indent=2))
    return 0 if report["status"] == "same_lobby_point_for_comparison" else 2


if __name__ == "__main__":
    raise SystemExit(main())
