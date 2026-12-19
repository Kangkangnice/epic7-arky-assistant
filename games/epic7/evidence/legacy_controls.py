"""Visual categories for route readers that do not use an EvidenceProfile atom."""

from auto_game_unified.core.visual_evidence import VisualKind


LEGACY_ROUTE_KINDS: dict[str, dict[str, VisualKind]] = {
    "craft_equipment": {
        "qty_1_selected": VisualKind.STATE,
        "qty_10_unselected": VisualKind.STATE,
        "hunt_icons": VisualKind.ICON,
        "slot_level_glyph": VisualKind.NUMERIC,  # Gold level glyph locating cards.
    },
    "repeat": {
        "select_team": VisualKind.TEXT,
        "battle_start": VisualKind.TEXT,
        "clear": VisualKind.COMPOSITE,  # CLEAR wordmark across the decorated banner.
        "results_confirm": VisualKind.COMPOSITE,  # 确认 and the forward chevron.
    },
    "activity_story": {
        "watch_story_title": VisualKind.TEXT,
        "ticket_cost": VisualKind.ICON,
        "ticket_free": VisualKind.ICON,
        "progress_changed": VisualKind.STATE,  # List/button pixel change after leaving the page.
    },
    "side_story": {
        "quick_entry": VisualKind.TEXT,
        "adventure": VisualKind.COMPOSITE,  # Scroll, label and arrow.
        "countdown_ended": VisualKind.ICON,  # Circular arrows, not the shared adjacent label.
        "map_panel": VisualKind.COMPOSITE,  # Two stacked, labelled map tools.
        "replay": VisualKind.TEXT,
        "battle_clear": VisualKind.COMPOSITE,
        "complete_popup": VisualKind.TEXT,
        "next_difficulty": VisualKind.TEXT,
        "entry_exhausted": VisualKind.TEXT,
        "outpost_team": VisualKind.TEXT,
        "outpost_leave": VisualKind.COMPOSITE,
        "boss_node": VisualKind.WHITE_GLYPH,  # Isolated skull.
        # Alternative crops of one control: map icon through fog or the text nameplate.
        "goblin_node": VisualKind.COMPOSITE,
        "morola_node": VisualKind.COMPOSITE,
        "entry_zero": VisualKind.NUMERIC,
        "sub_story_tab": VisualKind.COMPOSITE,
        "sub_story_list_title": VisualKind.TEXT,
        "sub_story_entry": VisualKind.COMPOSITE,  # Green entry plus the absence of a duration on its row.
        "prepare_battle_map": VisualKind.COMPOSITE,
        "submap_portal": VisualKind.ICON,
        "helper_change": VisualKind.TEXT,
        "diff_mid": VisualKind.COMPOSITE,
        "boss_select_team": VisualKind.COMPOSITE,
        "boss_select_helper": VisualKind.TEXT,
        "tier_check": VisualKind.ICON,
        "event_home_reward": VisualKind.COMPOSITE,
        "event_home_pv": VisualKind.COMPOSITE,
        "scene_next_arrow": VisualKind.ICON,
        "map_cursor": VisualKind.ICON,
        "map_changed": VisualKind.STATE,
        "period_countdown": VisualKind.NUMERIC,
    },
    "community_pages": {
        "feed_home": VisualKind.STATE,  # Active tint of the same tab.
        "exchange_center": VisualKind.TEXT,
        "exchange_empty": VisualKind.TEXT,
        "tasks_page": VisualKind.TEXT,
        "item_detail": VisualKind.TEXT,
        "order_confirm": VisualKind.TEXT,
        "redeem_done": VisualKind.COMPOSITE,  # Success title, message and confirm label.
        "share_sheet": VisualKind.COMPOSITE,
        "post_detail": VisualKind.ICON,  # Cropped share arrow.
        "signin_done": VisualKind.COMPOSITE,
        "network_error": VisualKind.TEXT,
        "task_todo": VisualKind.STATE,
        "task_done": VisualKind.STATE,
        "task_title_browse": VisualKind.TEXT,  # Row identity; the (x/3) count is excluded.
        "task_title_share": VisualKind.TEXT,
        "tasks_signin_claim": VisualKind.STATE,  # Only the claimable day gets this badge.
        "card_like_off": VisualKind.STATE,  # Outline instead of the filled active thumb.
        "feed_icon_exchange": VisualKind.ICON,
        "feed_official_badge": VisualKind.ICON,  # 官方帖标题行首的固定「官」字标.
        "image_viewer": VisualKind.COMPOSITE,  # Upper and lower black bars plus content gap.
        "feed_post_body": VisualKind.COMPOSITE,  # Ink density and horizontal span.
    },
    "community": {
        "exchange_balance": VisualKind.NUMERIC,
        "exchange_stock": VisualKind.NUMERIC,
        "exchange_price": VisualKind.NUMERIC,
        "green_button": VisualKind.STATE,
        "feed_signin_state": VisualKind.STATE,
        "card_like_state": VisualKind.STATE,
    },
    "battle_controls": {
        "battle_control_layout": VisualKind.COMPOSITE,
        "battle_scene_visible": VisualKind.COMPOSITE,
    },
    "unknown_screen": {
        "lobby_spectator": VisualKind.COMPOSITE,  # Motion plus absence of game HUD.
    },
    "account_profile": {
        "account_name": VisualKind.TEXT,
        "server_rank": VisualKind.COMPOSITE,
    },
    "arena": {
        "npc_title": VisualKind.TEXT,
        "npc_battle_label": VisualKind.TEXT,
        "rank_close_hint": VisualKind.TEXT,
        "refresh_gold": VisualKind.COMPOSITE,
        "skystone_ticket_offer": VisualKind.COMPOSITE,
        "vs_confirm": VisualKind.COMPOSITE,
        "opponent_points": VisualKind.NUMERIC,
        "opponent_portrait": VisualKind.ICON,
    },
    "expedition": {
        "posters_title": VisualKind.TEXT,
        "poster_embark_enabled": VisualKind.STATE,
    },
    "hero_synthesis": {
        "imprint_max_level_notice": VisualKind.TEXT,
    },
    "hero_vision": {
        "imprint_button_saturation": VisualKind.STATE,
        "information_tab_selected": VisualKind.STATE,
        "equipment_tab_selected": VisualKind.STATE,
        "imprint_level": VisualKind.TEXT,  # SSS rating.
        "rarity_stars": VisualKind.NUMERIC,
        "material_sss": VisualKind.COMPOSITE,  # Rating plus overlap with material row.
        "upgrade_badge": VisualKind.COMPOSITE,  # UP mask plus relative row geometry.
        "material_card": VisualKind.STATE,  # Orange card presence, not its portrait.
        "transmit_target_highlight": VisualKind.STATE,
        "imprint_button_enabled": VisualKind.STATE,
        "imprint_slots_visible": VisualKind.COMPOSITE,
        "imprint_filled_slots": VisualKind.NUMERIC,
        "imprint_cost_nonzero": VisualKind.STATE,
        "transmit_button_enabled": VisualKind.STATE,
        "confirm_button": VisualKind.COMPOSITE,  # Blue confirm band and gold cancel band.
        "reward_strip": VisualKind.STATE,
        "transmit_reward": VisualKind.COMPOSITE,
        "imprint_result": VisualKind.COMPOSITE,
        "transmit_grid": VisualKind.COMPOSITE,
        "auto_select_visible": VisualKind.COMPOSITE,
        "filter_state": VisualKind.COMPOSITE,
    },
    "knights_donation": {
        "support_limit_full": VisualKind.NUMERIC,  # Fixed 200/200 daily-cap reading.
        "support_row_numbers": VisualKind.NUMERIC,
    },
    "labyrinth_stone": {
        "labyrinth_entry_alt": VisualKind.COMPOSITE,
    },
    "pet_adoption": {
        "confirm_question_v2": VisualKind.TEXT,
        "confirm_title_v2": VisualKind.TEXT,
    },
    "story": {
        "battle_failed": VisualKind.TEXT,
        "complete_close": VisualKind.COMPOSITE,
        "skip_confirm_prompt": VisualKind.TEXT,
        # 开战按钮的第三种长相，由路线私有匹配函数读取，不走证据画像原子。
        "start_mission_team": VisualKind.TEXT,
    },
    "story_star": {
        "episode_title_alt": VisualKind.TEXT,
        "stage_check": VisualKind.ICON,
        "stage_check_small": VisualKind.ICON,
        "star_marker": VisualKind.ICON,
    },
    "tower": {
        "floor_team_edit": VisualKind.TEXT,
    },
    "world_boss": {
        "battle_skip": VisualKind.COMPOSITE,
        "weekly_chest": VisualKind.ICON,
        "weekly_chest2": VisualKind.ICON,
        "select_team_enabled": VisualKind.STATE,
        "select_team_attempts": VisualKind.NUMERIC,
        "weekly_chest_claimable": VisualKind.STATE,
        "team_configured": VisualKind.STATE,  # Texture in the previously empty team slots.
        "battle_layout": VisualKind.COMPOSITE,
        "level_reward_open_all": VisualKind.TEXT,
        "level_reward_confirm": VisualKind.TEXT,
        "level_reward_button_highlight": VisualKind.STATE,
    },
}


# These routes load the same evidence under another field name or inherit it
# without redeclaring a kind. The catalog resolves each reference to its owner.
ALIASES = {
    "achievement": {"story_skip": ("story", "skip"), "story_skip_confirm": ("story", "skip_confirm")},
    "activity_story": {"battle_clear": ("side_story", "battle_clear")},
    "pre_battle": {
        "quick_button": ("arena", "quick_battle_button"),
        "quick_switch": ("arena", "quick_battle_switch"),
    },
    "shop_refresh": {"buy_button_alt": ("shop_refresh", "buy_button")},
    # 迷宫流浪商人与秘密商店共用同一个售罄 0/1 模板，不重复登记分类。
    "labyrinth_stone": {
        "sold_out_0_of_1_current": ("shop_refresh", "sold_out_0_of_1_current")
    },
    "stamina": {key: ("story", key) for key in ("stamina_popup", "stamina_material", "stamina_confirm")},
    "repeat": {
        "clear_story": ("story", "clear"),
        "replay": ("side_story", "replay"),
        **{key: ("story", key) for key in ("stamina_popup", "stamina_material", "stamina_confirm")},
    },
    "side_story": {
        "story_back": ("navigation", "story_back"),
        "story_clear": ("story", "clear"),
        "moonlight_free": ("moonlight_theater", "entry_free"),
    },
    "tower": {key: ("story", key) for key in ("stamina_popup", "stamina_material", "stamina_confirm")},
    "world_boss": {
        "knights_entry": ("navigation", "worldboss_entry"),
        **{key: ("story", key) for key in ("stamina_material", "stamina_confirm")},
    },
}
