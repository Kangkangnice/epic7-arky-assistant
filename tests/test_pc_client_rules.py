from auto_game_unified.core.pc_client_rules import admitted_window, client_rule


def test_existing_pc_identity_is_exact():
    assert admitted_window("epicseven.exe", "第七史诗")
    assert not admitted_window("epicseven.exe", "Epic Seven")
    assert not admitted_window("unrelated.exe", "第七史诗")


def test_steam_is_discovery_only():
    assert client_rule("EpicSeven_Steam.exe").key == "steam_candidate"
    assert not admitted_window("EpicSeven_Steam.exe", "第七史诗")
    assert not admitted_window("EpicSeven_Steam.exe", "Epic Seven")
