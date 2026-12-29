from pathlib import Path

import pytest

from auto_game_unified.android.install import select
from auto_game_unified.android.src.main.python.phone import Session
from auto_game_unified.core.matcher import load_template
from auto_game_unified.games.epic7.achievement import CLAIM_ALL_GREEN_MIN, claim_all_green_ratio
from auto_game_unified.tools import regression_scope


def test_android_scope():
    for path in ("android/src/main/python/phone.py", "android/build.gradle",
                 "android/src/main/java/dev/arky/GameService.kt"):
        plan = regression_scope.select([path])
        assert not plan.unknown
        assert {"android_dev", "navigation", "manual_stop_propagation"} <= plan.tests


def test_only_named_phone():
    devices = "127.0.0.1:5555 device model:Phone\nUSB device model:Phone transport_id:2"
    select(devices, "USB", "Phone")
    for serial in ("", "other", "127.0.0.1:5555"):
        with pytest.raises(ValueError):
            select(devices, serial, "Phone")


def test_claimable_page_is_not_a_start_or_popup_target():
    root = Path(__file__).parent / "fixtures/epic7_achievement"
    page = load_template(str(root / "page_sim_live_20261109.png"))
    popup = load_template(str(root / "reward_popup_sim_live_20261109.png"))
    sent = []
    session = Session(lambda: page, sent.append, print, lambda: False)
    assert claim_all_green_ratio(page) >= CLAIM_ALL_GREEN_MIN
    assert session.achievement._locate(page, "claim_all") is not None
    session.verify(page, "achievement")
    with pytest.raises(RuntimeError):
        session.verify(popup, "achievement")
    with pytest.raises(RuntimeError):
        session.execute()
    assert not sent

@pytest.mark.parametrize(("serial", "model"), [("adb-123-x", "Foo"), ("USB", "")])
def test_untrusted_transport(serial, model):
    with pytest.raises(ValueError):
        select(f"{serial} device model:{model} transport_id:4", serial, model)


def test_strategy(monkeypatch):
    from auto_game_unified.android.src.main.python import phone
    from auto_game_unified.core import matcher

    seen = []
    def constructor(*args):
        seen.append(matcher.active_backend())
        raise RuntimeError("stop")

    monkeypatch.setattr(phone, "Session", constructor)
    with matcher.matching_backend("pc"):
        for start in (False, True):
            with pytest.raises(RuntimeError, match="stop"):
                phone.run(type("Device", (), {"event": print, "stopped": bool}), start)
            assert matcher.active_backend() == "pc"
    assert seen == ["emulator", "emulator"]


@pytest.mark.parametrize("issue", ["duplicate", "case", "module", "altered", "missing"])
def test_bad_package(tmp_path, issue):
    import io
    import zipfile
    from auto_game_unified.android import resources

    image = tmp_path / "test.png"
    image.write_bytes(b"ok")
    data = io.BytesIO()
    with zipfile.ZipFile(data, "w") as app:
        if issue == "duplicate":
            app.writestr("test.png", b"wrong")
        if issue == "case":
            app.writestr("TEST.PNG", b"wrong")
        if issue != "missing":
            app.writestr("test.png", b"bad" if issue == "altered" else b"ok")
    apk = tmp_path / "test.apk"
    with zipfile.ZipFile(apk, "w") as package:
        package.writestr("assets/chaquopy/app.imy", data.getvalue())
    with pytest.raises((ValueError, FileNotFoundError)):
        resources.verify({"test.png": image}, apk)


@pytest.mark.parametrize("case", ["different-apk", "reconnect", "16k", "wireless", "wrong-package", "valid"])
def test_deployment_fails_closed(tmp_path, monkeypatch, case):
    from hashlib import sha256
    from auto_game_unified.android import install

    monkeypatch.setenv("ANDROID_HOME", str(tmp_path))
    apk = tmp_path / "test.apk"
    apk.write_bytes(b"changed" if case == "different-apk" else b"candidate")
    calls = []
    def fake(cmd, **kwargs):
        calls.append(cmd[1:])
        if cmd[1] == "dump":
            return "other" if case == "wrong-package" else (
                "package: name='dev.arky.phase1' launchable-activity: name='dev.arky.MainActivity' "
                "native-code: 'arm64-v8a'")
        if cmd[1] == "devices":
            count = calls.count(["devices", "-l"])
            token = 9 if case == "reconnect" and count > 1 else 2
            return f"ABC device model:Test transport_id:{token}"
        if cmd[1] == "-d":
            return "other" if case == "wireless" else "ABC"
        if cmd[-2] == "getprop":
            return {"ro.product.cpu.abi": "arm64-v8a", "ro.build.version.sdk": "35"}.get(cmd[-1], "0")
        if "getconf" in cmd:
            return "16384" if case == "16k" else "4096"
        return "Success"

    monkeypatch.setattr(install.subprocess, "check_output", fake)
    if case == "valid":
        install.install("ABC", "Test", apk, sha256(b"candidate").hexdigest())
        assert sum("install" in command for command in calls) == 1
        assert all(c[:2] == ["-t", "2"] for c in calls if "install" in c or "shell" in c)
        return
    with pytest.raises(ValueError):
        install.install("ABC", "Test", apk, sha256(b"candidate").hexdigest())
    assert not any("install" in command for command in calls)
