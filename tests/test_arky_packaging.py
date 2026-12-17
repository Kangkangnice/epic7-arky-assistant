"""The portable Qt distribution must include the brand artwork."""

from pathlib import Path
import runpy
from types import SimpleNamespace


def test_portable_spec_includes_brand_artwork_and_uses_windows_icu(monkeypatch):
    import sys
    from types import ModuleType

    packaging = Path(__file__).resolve().parents[1] / "packaging"
    hooks = ModuleType("PyInstaller.utils.hooks")
    hooks.collect_data_files = lambda name: []
    hooks.collect_submodules = lambda name: []
    hooks.copy_metadata = lambda name: [(name, "test-dist-info")]
    monkeypatch.setitem(sys.modules, hooks.__name__, hooks)

    targets = {}
    shadowing_icu = ("icuuc.dll", "local/icuuc.dll", "BINARY")
    shadowing_data = ("ICU.dll", "local/ICU.dll", "DATA")
    versioned_icu = ("icuuc58.dll", "local/icuuc58.dll", "BINARY")

    def analysis(*args, **kwargs):
        targets["datas"] = kwargs["datas"]
        targets["hiddenimports"] = kwargs["hiddenimports"]
        return SimpleNamespace(
            pure=[], scripts=[], binaries=[shadowing_icu, versioned_icu], datas=[shadowing_data],
        )

    def executable(*args, **kwargs):
        targets["icon"] = kwargs.get("icon")

    def collect(_exe, binaries, datas, **_kwargs):
        targets["binaries"] = binaries
        targets["collected_data"] = datas

    runpy.run_path(str(packaging / "epic7_auto_assistant.spec"), init_globals={
        "SPECPATH": str(packaging), "Analysis": analysis,
        "PYZ": lambda pure: None, "EXE": executable, "COLLECT": collect,
    })
    desktop = packaging.parent / "desktop_qt"
    assert ("windows-capture", "test-dist-info") in targets["datas"]
    assert "windows_capture" in targets["hiddenimports"]
    assert (str(desktop / "assets"), "auto_game_unified/desktop_qt/assets") in targets["datas"]
    assert (str(desktop / "app.ico"), "auto_game_unified/desktop_qt") in targets["datas"]
    assert targets["icon"] == str(desktop / "app.ico")
    assert targets["binaries"] == [versioned_icu]
    assert shadowing_data not in targets["collected_data"]
