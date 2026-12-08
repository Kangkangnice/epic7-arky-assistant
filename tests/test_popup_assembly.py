"""Verify the composition boundary without changing popup recognition."""
from pathlib import Path
from unittest.mock import Mock

import pytest

from auto_game_unified.games.epic7 import popup_assembly as assembly


@pytest.mark.parametrize("enabled", [True, False])
def test_route_guard_preserves_loader_order_and_authorization(monkeypatch, enabled):
    calls = []
    root = Path("templates")
    full_order = [
        ("network_reconnect", "global"), ("intimacy_level_up", "global"),
        ("friendship_points", "global"), ("friend_request", "story"),
        ("side_story_notice", "global"), ("reward_notice", "global"),
        ("gift_claim", "global"), ("account_rank_up", "global"),
        ("account_level_up", "global"), ("knights_signin", "navigation"),
        ("gift_support", "navigation"), ("knights_weekly_reward", "navigation"),
        ("worldboss_support_reward", "navigation"), ("arena_rank_reward", "navigation"),
        ("battle_record", "navigation"), ("weekly_rank_start", "navigation"),
        ("weekly_rank_select", "navigation"), ("preference", None),
        ("knights_growth_rank", "navigation"), ("pet_gift", "global"),
        ("web_network_error", "navigation"), ("date_change", "global"),
        ("battle_start_confirm", "global"), ("knights_activity", "global"),
        ("uncontrollable", "global"), ("tutorial_unlock", "global"),
        ("tutorial_skip", "global"), ("login_reward", "global"),
        ("equipment_bag_full", "global"),
    ]

    def loader(name):
        def load(path):
            calls.append((name, path.name))
            return name
        return load

    for name, directory in full_order:
        if directory is not None:
            monkeypatch.setattr(assembly, f"load_{name}_templates", loader(name))

    def preference():
        calls.append(("preference", None))
        return "mystic"

    constructor = Mock()
    extension = Mock(return_value="extended")
    monkeypatch.setattr(assembly, "Epic7GlobalPopupGuard", constructor)
    monkeypatch.setattr(assembly, "install_pc_only_popups", extension)
    result = assembly.build_route_popup_guard(
        root, reward_notice_guard=enabled, weekly_reward=preference,
        allow_battle_start_confirm=enabled,
    )
    assert result == "extended"
    assert calls == [
        (name, directory) for name, directory in full_order
        if enabled or name not in {"reward_notice", "battle_start_confirm"}
    ]
    args, kwargs = constructor.call_args
    assert args == ("network_reconnect",)
    assert kwargs["reward_notice_templates"] == ("reward_notice" if enabled else None)
    assert kwargs["battle_start_confirm_templates"] == ("battle_start_confirm" if enabled else None)
    assert kwargs["weekly_reward"] == "mystic"
    assert len(kwargs) == 28
    extension.assert_called_once_with(constructor.return_value, root / "global")


def test_daily_guard_has_only_original_five_loaders(monkeypatch):
    calls = []
    root = Path("templates")
    names = ["network_reconnect", "date_change", "login_reward", "knights_signin", "arena_rank_reward"]

    def loader(name):
        def load(path):
            calls.append((name, path.name))
            return name
        return load

    for name in names:
        monkeypatch.setattr(assembly, f"load_{name}_templates", loader(name))
    constructor = Mock()
    extension = Mock()
    monkeypatch.setattr(assembly, "Epic7GlobalPopupGuard", constructor)
    monkeypatch.setattr(assembly, "install_pc_only_popups", extension)
    assert assembly.build_daily_popup_guard(root) is constructor.return_value
    assert calls == list(zip(names, ["global"] * 3 + ["navigation"] * 2, strict=True))
    constructor.assert_called_once_with(
        "network_reconnect", date_change_templates="date_change",
        login_reward_templates="login_reward", knights_signin_templates="knights_signin",
        arena_rank_reward_templates="arena_rank_reward",
    )
    extension.assert_not_called()
