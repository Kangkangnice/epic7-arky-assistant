"""Visual kinds for legacy navigation, home return, and popup observations.

Keys follow template fields in navigation.py and home_return.py, and asset stems
in global_popups.py and global_popups_pc.py. Independent text and pixel checks
have their own keys. Platform skins and alternate crops stay with their owning
key. These declarations describe the evidence used by the existing readers.

COMPOSITE crops combine foreground features such as a label, chevron, badge,
or card artwork. STATE includes explicit selected/unselected skins and color
checks. WHITE_GLYPH identifies a battle control like the pause bars. A button
frame around a label can still be TEXT.

The unreferenced navigation/lobby_side_story_locked.png and archived
global/network_{retry,disconnected_retry}.png have no live declaration here.
The arena portrait catalog (hero_match.py) and the world boss digits under
templates/world_boss/digits/ feed independent readers. They are resource sets,
and the attempt counter inside the world boss team button is part of its crop.
"""

from auto_game_unified.core.visual_evidence import VisualKind


LEGACY_NAVIGATION_KINDS: dict[str, dict[str, VisualKind]] = {
    "navigation": {
        "arena_rank_promotion_arrow": VisualKind.ICON,
        "arena_rank_confirm": VisualKind.TEXT,
        "friendship_points_title": VisualKind.TEXT,
        "friendship_points_close": VisualKind.COMPOSITE,
        "lobby_story": VisualKind.COMPOSITE,  # Episode + separate New Story badge.
        "lobby_story_tight_white": VisualKind.TEXT,
        "lobby_arena": VisualKind.TEXT,
        "lobby_battle": VisualKind.TEXT,
        # _locate checks the EVENT badge alongside the button on its fallback path.
        "lobby_battle_event_badge": VisualKind.TEXT,
        "lobby_hero": VisualKind.COMPOSITE,
        "lobby_quick_menu_button": VisualKind.ICON,  # Blue tiles, zero white pixels.
        "quick_menu_hero": VisualKind.ICON,
        "quick_menu_hero_text_white": VisualKind.TEXT,
        "quick_menu_knights": VisualKind.ICON,
        "quick_menu_knights_text_white": VisualKind.TEXT,
        "achievement_entry": VisualKind.COMPOSITE,  # Partial icon + 成就.
        "achievement_page_title": VisualKind.TEXT,
        "pet_house_entry": VisualKind.ICON,
        "pet_house_entry_text_white": VisualKind.TEXT,
        "pet_house_page_title": VisualKind.TEXT,
        "pet_house_adopt_button": VisualKind.COMPOSITE,  # Paw + 领养.
        "craft_workshop_entry": VisualKind.COMPOSITE,  # Anvil + 钢铁工坊.
        "craft_home_tab": VisualKind.STATE,
        "hero_equipment_tab_active": VisualKind.STATE,
        "imprint_button_normal": VisualKind.ICON,
        "hero_equipment_tab_selected": VisualKind.STATE,
        "hero_information_tab_selected": VisualKind.STATE,
        "imprint_button_saturation": VisualKind.STATE,
        "exit_title": VisualKind.TEXT,
        "exit_cancel": VisualKind.TEXT,
        "exit_title_updated": VisualKind.TEXT,
        "exit_cancel_updated": VisualKind.TEXT,
        "arena_mode_title": VisualKind.COMPOSITE,  # Back arrow + 竞技场.
        "arena_hub_title": VisualKind.TEXT,
        "novice_arena": VisualKind.COMPOSITE,  # Illustrated novice card or short arena label.
        "story_back": VisualKind.ICON,
        "story_watch": VisualKind.COMPOSITE,  # 观看故事 + crossed swords.
        "story_skip": VisualKind.COMPOSITE,  # 跳过 + arrow.
        "story_skip_confirm": VisualKind.TEXT,
        "story_ready": VisualKind.COMPOSITE,  # 准备战斗 + crossed swords.
        "story_ready_updated": VisualKind.COMPOSITE,
        "arena_ready": VisualKind.TEXT,
        "expedition_battle_title": VisualKind.COMPOSITE,  # Back arrow + 战斗.
        "expedition_season_tab": VisualKind.STATE,
        "expedition_season_active": VisualKind.STATE,
        "battle_general_tab": VisualKind.STATE,
        "battle_general_active": VisualKind.STATE,
        "expedition_entry": VisualKind.COMPOSITE,  # Skull + 远征队.
        "expedition_home": VisualKind.COMPOSITE,  # Skull, 我的通缉传单, prompt numerals.
        "lobby_side_story": VisualKind.COMPOSITE,  # 支线故事 + edge of the EVENT badge.
        "lobby_side_story_text_white": VisualKind.TEXT,
        "side_story_special_book": VisualKind.COMPOSITE,  # Scroll + 特别的时间之书.
        "special_book_episode": VisualKind.COMPOSITE,  # Scroll + Episode + arrow.
        "episode_adventure": VisualKind.COMPOSITE,  # 冒险 + arrow + prompt numerals.
        "fodder_stage_title": VisualKind.TEXT,
        "fodder_prepare_battle": VisualKind.COMPOSITE,  # 准备战斗 + prompt numeral.
        "side_story_page_title": VisualKind.TEXT,  # Exact text in _observe_page.
        "moonlight_theater_entry": VisualKind.TEXT,  # Exact text in _observe_page.
        "lobby_shop_entry": VisualKind.ICON,  # Question marks, optionally with red N badge.
        "lobby_shop_entry_text_white": VisualKind.TEXT,
        "lobby_knights": VisualKind.ICON,
        "lobby_knights_text_white": VisualKind.TEXT,
        "worldboss_entry": VisualKind.ICON,
        "lobby_worldboss_select_team": VisualKind.COMPOSITE,  # 选择队伍 + attempt fraction.
        "lobby_sanctuary": VisualKind.ICON,
        "lobby_sanctuary_text_white": VisualKind.TEXT,
        "sanctuary_forest_row": VisualKind.TEXT,
        "tower_home": VisualKind.TEXT,
        "tower_home_title": VisualKind.TEXT,  # 欧多马顿塔 exact-text corroboration.
        "knights_signin_title": VisualKind.TEXT,
        "knights_signin_close": VisualKind.TEXT,
        "gift_support_title": VisualKind.TEXT,
        "gift_support_close": VisualKind.TEXT,
        "knights_weekly_reward_title": VisualKind.TEXT,
        "knights_weekly_reward_close": VisualKind.TEXT,
        "worldboss_support_reward_title": VisualKind.TEXT,
        "worldboss_support_reward_close": VisualKind.TEXT,
        "arena_rank_reward_title": VisualKind.TEXT,
        "arena_rank_reward_close": VisualKind.TEXT,
        "lobby_activity": VisualKind.ICON,
        "lobby_activity_text_white": VisualKind.TEXT,
        "activity_more": VisualKind.STATE,  # Gray text on the unselected row.
        "activity_page_shell": VisualKind.COMPOSITE,  # Back arrow with 活动 or 事件 title, matched as white glyphs.
        "activity_more_selected": VisualKind.STATE,
        "activity_more_selected_white": VisualKind.STATE,
        "activity_more_text_white": VisualKind.STATE,  # White text attests selection.
        "activity_web_entry": VisualKind.TEXT,
        "web_activity_gate": VisualKind.TEXT,
        "web_community": VisualKind.TEXT,
    },
    "home_return": {
        "lobby_story": VisualKind.COMPOSITE,
        "lobby_story_tight_white": VisualKind.TEXT,
        "lobby_arena": VisualKind.TEXT,
        "lobby_battle": VisualKind.TEXT,
        "quick_menu_button": VisualKind.ICON,
        "_visible_quick_menu_button": VisualKind.STATE,  # HSV brightness excludes a dimmed menu.
        "quick_menu_tavern": VisualKind.ICON,
        "pause_icon": VisualKind.WHITE_GLYPH,  # labyrinth_stone/pause_icon.png, two white bars.
        "pause_title": VisualKind.TEXT,
        "giveup_button": VisualKind.TEXT,
        "giveup_dialog_finish": VisualKind.TEXT,
        "knights_activity_title": VisualKind.TEXT,
        "knights_activity_close": VisualKind.TEXT,
        "notice_close": VisualKind.TEXT,
    },
    "global_popups": {
        "network_message": VisualKind.TEXT,
        "network_disconnected_message": VisualKind.TEXT,
        "network_reconnect_message": VisualKind.TEXT,
        "network_retry_button": VisualKind.COMPOSITE,  # Historical crop contains 点击重试 + chevron.
        "network_retry_text": VisualKind.TEXT,  # Exact-text fallback in find_network_retry.
        "intimacy_level_up_title": VisualKind.TEXT,
        "intimacy_level_up_dismiss": VisualKind.COMPOSITE,
        "friendship_points_title": VisualKind.TEXT,
        "friendship_points_close": VisualKind.COMPOSITE,  # 点击关闭 + downward chevron.
        "friend_request_title": VisualKind.TEXT,
        "friend_request_cancel": VisualKind.TEXT,
        "knights_signin_title": VisualKind.TEXT,
        "knights_signin_close": VisualKind.TEXT,
        "gift_support_title": VisualKind.TEXT,
        "gift_support_close": VisualKind.TEXT,
        "knights_weekly_reward_title": VisualKind.TEXT,
        "knights_weekly_reward_close": VisualKind.TEXT,
        "worldboss_support_reward_title": VisualKind.TEXT,
        "worldboss_support_reward_close": VisualKind.TEXT,
        "knights_growth_rank_title": VisualKind.TEXT,
        "knights_growth_rank_close": VisualKind.TEXT,
        "battle_record_title": VisualKind.TEXT,
        "weekly_rank_start_title": VisualKind.TEXT,
        "weekly_rank_select_title": VisualKind.TEXT,
        "weekly_rank_select_sky_stone": VisualKind.COMPOSITE,  # Crystal artwork + 800.
        "weekly_rank_select_mystic": VisualKind.COMPOSITE,  # Bookmark artwork + 145.
        "weekly_rank_select_confirm": VisualKind.TEXT,
        "_weekly_rank_select_confirm_lit": VisualKind.STATE,  # Luminance and channel spread.
        "_weekly_rank_reward_selected": VisualKind.STATE,  # Gold border above the chosen card.
        "arena_rank_reward_title": VisualKind.TEXT,
        "arena_rank_reward_close": VisualKind.TEXT,  # Also reused for battle record and rank start.
        "pet_gift_badge": VisualKind.ICON,
        "web_network_message": VisualKind.TEXT,
        "web_error_close": VisualKind.ICON,  # X in a circle.
        "gift_claim_title": VisualKind.TEXT,
        "gift_claim_close": VisualKind.TEXT,
        "account_rank_up_title": VisualKind.TEXT,
        "account_rank_up_close": VisualKind.ICON,  # Standalone downward chevron.
        "account_level_up_title": VisualKind.TEXT,
        "account_level_up_close": VisualKind.COMPOSITE,  # 点击关闭 + downward chevron.
        "smith_upgrade_title": VisualKind.TEXT,
        "smith_upgrade_close": VisualKind.COMPOSITE,  # × 与「轻触后关闭」。
        "side_story_notice_title": VisualKind.TEXT,
        "side_story_notice_close": VisualKind.TEXT,
        "reward_notice_title": VisualKind.TEXT,
        "reward_notice_close": VisualKind.TEXT,
        "date_change_title": VisualKind.TEXT,
        "date_change_close": VisualKind.TEXT,
        "battle_start_confirm_title": VisualKind.TEXT,
        "battle_start_confirm_never_again": VisualKind.TEXT,
        "login_reward_title": VisualKind.TEXT,
        "login_reward_close": VisualKind.TEXT,
        "uncontrollable_title": VisualKind.TEXT,
        "uncontrollable_close": VisualKind.TEXT,
        "tutorial_unlock_title": VisualKind.COMPOSITE,  # Blue instruction-box corner + 轻触后解锁.
        "tutorial_skip_button": VisualKind.TEXT,  # Shared crop has the label; the X has its own key.
        "tutorial_skip_confirm": VisualKind.ICON,
        "tutorial_highlight_icon": VisualKind.STATE,  # Historical crop includes the cyan focus frame.
        "knights_activity_title": VisualKind.TEXT,
        "knights_activity_close": VisualKind.TEXT,
        "season_commission_title": VisualKind.TEXT,  # Exact-text-only notice.
        "season_commission_close": VisualKind.TEXT,
        "equipment_bag_full_message": VisualKind.TEXT,
        "equipment_bag_full_cancel": VisualKind.TEXT,
    },
    "global_popups_pc": {
        "relationship_unlock_title": VisualKind.TEXT,
        "relationship_unlock_ok": VisualKind.TEXT,
    },
}
