from auto_game_unified.core.pc_client_rules import admitted_window, client_rule


def test_existing_pc_identity_is_exact():
    assert admitted_window("epicseven.exe", "第七史诗")
    assert not admitted_window("epicseven.exe", "Epic Seven")
    assert not admitted_window("unrelated.exe", "第七史诗")


def test_steam_accepts_only_game_titles():
    assert not admitted_window("EpicSeven_Steam.exe", "Launcher")
    assert not admitted_window("steam.exe", "Epic Seven")
    assert client_rule("EpicSeven_Steam.exe").key == "steam"
    assert admitted_window("EpicSeven_Steam.exe", "第七史诗")
    assert admitted_window("EpicSeven_Steam.exe", "Epic Seven")


def test_steam_and_stove_cannot_be_selected_ambiguously(monkeypatch):
    import pytest
    from auto_game_unified.core.pc_window import Epic7PcWindow
    from auto_game_unified.core.environment_trace import ProbeError

    windows = [(11, "Epic Seven", "EpicSeven_Steam.exe"), (12, "Launcher", "EpicSeven_Steam.exe")]
    client = Epic7PcWindow.__new__(Epic7PcWindow)
    monkeypatch.setattr(client, "_all_windows", lambda: windows)
    assert client._find_window() == 11
    windows.append((13, "第七史诗", "epicseven.exe"))
    with pytest.raises(ProbeError) as error:
        client._find_window()
    assert error.value.code == "ENV-GAME-003"
