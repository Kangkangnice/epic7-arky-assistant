import pytest

from auto_game_unified.core.pc_client_rules import admitted_window, client_rule


def test_existing_pc_identity_is_exact():
    assert admitted_window("epicseven.exe", "第七史诗")
    assert admitted_window("epicseven.exe", "Epic Seven")
    assert not admitted_window("unrelated.exe", "第七史诗")
    assert not admitted_window("unrelated.exe", "第七史詩")


def test_steam_accepts_only_game_titles():
    assert not admitted_window("EpicSeven_Steam.exe", "Launcher")
    assert not admitted_window("steam.exe", "Epic Seven")
    assert client_rule("EpicSeven_Steam.exe").key == "steam"
    assert admitted_window("EpicSeven_Steam.exe", "第七史诗")
    assert admitted_window("EpicSeven_Steam.exe", "Epic Seven")


@pytest.mark.parametrize("process", ["EpicSeven.exe", "EpicSeven_Steam.exe"])
def test_traditional_title_requires_exact_match(process):
    assert admitted_window(process, "第七史詩")
    assert not admitted_window(process, "第七史詩 - Launcher")
    assert not admitted_window(process, "第七史詩 ")


@pytest.mark.parametrize("process", ["EpicSeven.exe", "EpicSeven_Steam.exe"])
@pytest.mark.parametrize("title", ["第七史诗", "第七史詩", "Epic Seven", "EpicSeven", "에픽세븐", "エピックセブン"])
def test_game_title_requires_exact_game_identity(process, title):
    assert admitted_window(process, title)
    assert not admitted_window(process, title + " - Launcher")
    assert not admitted_window(process, title + " ")
    assert not admitted_window(process, " " + title)
    assert not admitted_window("unrelated.exe", title)
    assert not admitted_window("stove.exe", title)
    assert not admitted_window("steam.exe", title)


@pytest.mark.parametrize("title", ["Epic Seven", "EpicSeven", "에픽세븐", "エピックセブン"])
def test_pc_title_preserves_unique_selection(monkeypatch, title):
    from auto_game_unified.core.environment_trace import ProbeError
    from auto_game_unified.core.pc_window import Epic7PcWindow

    windows = [(11, title, "EpicSeven.exe"), (12, "Launcher", "EpicSeven.exe")]
    client = Epic7PcWindow.__new__(Epic7PcWindow)
    monkeypatch.setattr(client, "_all_windows", lambda: windows)
    assert client._find_window() == 11
    windows.append((13, title, "EpicSeven_Steam.exe"))
    with pytest.raises(ProbeError) as error:
        client._find_window()
    assert error.value.code == "ENV-GAME-003"


def test_steam_and_stove_cannot_be_selected_ambiguously(monkeypatch):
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


def test_discovery_preserves_candidate_and_single_window_checks(monkeypatch):
    from auto_game_unified.core.environment_trace import ProbeError
    from auto_game_unified.core.pc_window import Epic7PcWindow

    windows = [(11, "第七史詩", "unrelated.exe"), (12, "第七史詩 - Launcher", "epicseven.exe")]
    client = Epic7PcWindow.__new__(Epic7PcWindow)
    monkeypatch.setattr(client, "_all_windows", lambda: windows)
    with pytest.raises(ProbeError) as error:
        client._find_window()
    assert error.value.code == "ENV-PC-002"

    windows.append((13, "第七史詩", "epicseven.exe"))
    assert client._find_window() == 13
    windows.append((14, "第七史诗", "epicseven.exe"))
    with pytest.raises(ProbeError) as error:
        client._find_window()
    assert error.value.code == "ENV-GAME-003"


@pytest.mark.parametrize("title", ["Epic Seven", "EpicSeven", "에픽세븐", "エピックセブン"])
def test_bound_task_rejects_another_stove_window(monkeypatch, title):
    from auto_game_unified.core.pc_window import Epic7PcWindow
    from auto_game_unified.core.pc_window_fit import Binding, Rect
    from auto_game_unified.core.pc_window_recovery import WindowApproval
    from auto_game_unified.core.runtime import SceneEvidenceUnconfirmed

    binding = Binding(11, 101, 7, 1.0, "stove", Rect(0, 0, 1920, 1080), "display")
    client = Epic7PcWindow.__new__(Epic7PcWindow)
    client._task_approval = WindowApproval(binding, None)
    windows = [(11, title, "EpicSeven.exe")]
    monkeypatch.setattr(client, "_all_windows", lambda: windows)
    assert client._find_window() == binding.hwnd
    windows[:] = [(22, title, "EpicSeven.exe")]
    with pytest.raises(SceneEvidenceUnconfirmed):
        client._find_window()
    assert client._managed_target_lost
    assert client._task_approval.binding == binding
