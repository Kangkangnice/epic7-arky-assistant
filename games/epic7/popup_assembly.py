"""Assemble popup guards for route execution and limited daily probes.

The caller owns when to install a guard and supplies route-specific authorization
and reward preferences. The guard itself owns recognition, priorities and input.
"""
from pathlib import Path
from typing import Callable

from auto_game_unified.games.epic7.global_popups import (
    Epic7GlobalPopupGuard,
    load_account_level_up_templates,
    load_account_rank_up_templates,
    load_arena_rank_reward_templates,
    load_battle_record_templates,
    load_weekly_rank_start_templates,
    load_weekly_rank_select_templates,
    load_friend_request_templates,
    load_friendship_points_templates,
    load_gift_claim_templates,
    load_gift_support_templates,
    load_intimacy_level_up_templates,
    load_knights_growth_rank_templates,
    load_knights_signin_templates,
    load_knights_weekly_reward_templates,
    load_uncontrollable_templates,
    load_tutorial_skip_templates,
    load_tutorial_unlock_templates,
    load_date_change_templates,
    load_battle_start_confirm_templates,
    load_knights_activity_templates,
    load_equipment_bag_full_templates,
    load_login_reward_templates,
    load_network_reconnect_templates,
    load_pet_gift_templates,
    load_reward_notice_templates,
    load_side_story_notice_templates,
    load_web_network_error_templates,
    load_worldboss_support_reward_templates,
)
from auto_game_unified.games.epic7.global_popups_pc import install_pc_only_popups

from auto_game_unified.games.epic7.template_paths import TemplateDir


def build_route_popup_guard(
    template_root: Path | TemplateDir,
    *,
    reward_notice_guard: bool,
    weekly_reward: Callable[[], str],
    allow_battle_start_confirm: bool,
) -> Epic7GlobalPopupGuard:
    """Full route guard, including the shared relationship-unlock extension.

    Reward notices may belong to route-level receipts; disabled loaders are
    not evaluated. Battle confirmation also requires Runtime's actual-entry
    authorization. Resolve the reward preference at its original assembly point.
    """
    guard = Epic7GlobalPopupGuard(
        load_network_reconnect_templates(template_root / "global"),
        intimacy_templates=load_intimacy_level_up_templates(
            template_root / "global"
        ),
        friendship_templates=load_friendship_points_templates(
            template_root / "global"
        ),
        friend_request_templates=load_friend_request_templates(
            template_root / "story"
        ),
        side_story_notice_templates=load_side_story_notice_templates(
            template_root / "global"
        ),
        reward_notice_templates=(
            load_reward_notice_templates(template_root / "global")
            if reward_notice_guard
            else None
        ),
        gift_claim_templates=load_gift_claim_templates(
            template_root / "global"
        ),
        account_rank_up_templates=load_account_rank_up_templates(
            template_root / "global"
        ),
        account_level_up_templates=load_account_level_up_templates(
            template_root / "global"
        ),
        knights_signin_templates=load_knights_signin_templates(
            template_root / "navigation"
        ),
        gift_support_templates=load_gift_support_templates(
            template_root / "navigation"
        ),
        knights_weekly_reward_templates=load_knights_weekly_reward_templates(
            template_root / "navigation"
        ),
        worldboss_support_reward_templates=load_worldboss_support_reward_templates(
            template_root / "navigation"
        ),
        arena_rank_reward_templates=load_arena_rank_reward_templates(
            template_root / "navigation"
        ),
        battle_record_templates=load_battle_record_templates(
            template_root / "navigation"
        ),
        weekly_rank_start_templates=load_weekly_rank_start_templates(
            template_root / "navigation"
        ),
        weekly_rank_select_templates=load_weekly_rank_select_templates(
            template_root / "navigation"
        ),
        weekly_reward=weekly_reward(),
        knights_growth_rank_templates=load_knights_growth_rank_templates(
            template_root / "navigation"
        ),
        pet_gift_templates=load_pet_gift_templates(template_root / "global"),
        web_network_error_templates=load_web_network_error_templates(
            template_root / "navigation"
        ),
        date_change_templates=load_date_change_templates(
            template_root / "global"
        ),
        battle_start_confirm_templates=(
            load_battle_start_confirm_templates(template_root / "global")
            if allow_battle_start_confirm
            else None
        ),
        knights_activity_templates=load_knights_activity_templates(
            template_root / "global"
        ),
        uncontrollable_templates=load_uncontrollable_templates(
            template_root / "global"
        ),
        tutorial_unlock_templates=load_tutorial_unlock_templates(
            template_root / "global"
        ),
        tutorial_skip_templates=load_tutorial_skip_templates(
            template_root / "global"
        ),
        login_reward_templates=load_login_reward_templates(
            template_root / "global"
        ),
        equipment_bag_full_templates=load_equipment_bag_full_templates(
            template_root / "global"
        ),
    )
    return install_pc_only_popups(guard, template_root / "global")


def build_daily_popup_guard(template_root: Path | TemplateDir) -> Epic7GlobalPopupGuard:
    """Restricted guard for shared-only daily probes; never grants battle input."""
    global_root = template_root / "global"
    navigation_root = template_root / "navigation"
    return Epic7GlobalPopupGuard(
        load_network_reconnect_templates(global_root),
        date_change_templates=load_date_change_templates(global_root),
        login_reward_templates=load_login_reward_templates(global_root),
        knights_signin_templates=load_knights_signin_templates(navigation_root),
        arena_rank_reward_templates=load_arena_rank_reward_templates(navigation_root),
    )
