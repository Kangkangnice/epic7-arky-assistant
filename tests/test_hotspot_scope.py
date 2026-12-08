"""Keep expansion opt-in and limited to reviewed replay obligations."""
from pathlib import Path
from types import SimpleNamespace

from auto_game_unified.tests.prepared_keys import is_hotspot_node, is_replay_node


def test_expansion_scope(monkeypatch):
    def node(file, name, cls=None):
        return SimpleNamespace(path=Path(file), name=name, cls=cls, originalname=None)

    navigation = type("NavigationTests", (), {})
    item = node("test_navigation.py", "test_arena_navigation_uses_mode_selection_page", navigation)
    assert is_hotspot_node(item)
    monkeypatch.delenv("EPIC7_HOTSPOT_SCOPE", raising=False)
    assert not is_replay_node(item)
    monkeypatch.setenv("EPIC7_HOTSPOT_SCOPE", "1")
    assert is_replay_node(item)
    assert not is_replay_node(node("test_navigation.py",
                                   "test_the_smooth_fallback_never_rescues_a_page_where_the_button_is_absent",
                                   navigation))
    assert not is_replay_node(node("test_knights_donation.py", "test_an_unreadable_row_is_skipped_not_clicked"))
    assert is_replay_node(node("test_labyrinth_stone.py",
                               "test_runner_records_real_swipes_and_requires_verified_shop_bottom[once]"))
