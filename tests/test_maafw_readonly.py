import io
import json
from pathlib import Path
from zipfile import ZipFile
from types import SimpleNamespace
from unittest.mock import Mock

import cv2
import numpy as np
import pytest

from auto_game_unified.android.maafw import readonly, stage
from auto_game_unified.core.matcher import active_backend, load_template, matching_backend
from auto_game_unified.core.runtime import ManualStop, Runtime
from auto_game_unified.tools import regression_scope


def frame(name="epic7_pet_adoption/lobby"):
    return load_template(str(Path(__file__).parent / "fixtures" / (name + ".png")))


def task(image):
    job = Mock()
    job.wait.return_value = job
    job.succeeded = True
    job.get.return_value = image
    controller = Mock(spec=["post_screencap", "connected", "set_screenshot_use_raw_size"])
    controller.connected = True
    controller.set_screenshot_use_raw_size.return_value = True
    controller.post_screencap.return_value = job
    return SimpleNamespace(controller=controller, stopping=False), job


def test_lobby_uses_shared_templates_and_restores_backend():
    lobby = frame()
    image = np.empty((1080, 1928, 3), np.uint8)[:, :1920]
    image[:] = cv2.cvtColor(lobby, cv2.COLOR_RGB2BGR)
    host, job = task(image)
    with matching_backend("pc"):
        assert readonly.check_lobby(host)
        assert active_backend() == "pc"
    job.wait.assert_called_once_with()
    job.get.assert_called_once_with()
    host.controller.post_screencap.assert_called_once_with()
    assert np.array_equal(readonly.capture(host, host.controller), lobby)


@pytest.mark.parametrize("reason", ["failed", "stopped", "lost", "scaled", "cancelled"])
def test_no_cached_image_or_retry(reason):
    host, job = task(None)
    if reason == "failed":
        job.succeeded = False
    elif reason == "stopped":
        host.stopping = True
    elif reason == "scaled":
        host.controller.set_screenshot_use_raw_size.return_value = False
    else:
        def finish():
            if reason == "lost":
                host.controller.connected = False
            else:
                host.stopping = True
            return job
        job.wait.side_effect = finish
    with pytest.raises(RuntimeError):
        readonly.check_lobby(host)
    job.get.assert_not_called()
    assert host.controller.post_screencap.call_count == int(reason not in {"stopped", "scaled"})


@pytest.mark.parametrize("shape,dtype", [((720, 1280, 3), np.uint8), ((1080, 1920, 4), np.uint8),
                                         ((1080, 1920, 3), np.float32), ((1080, 1920, 3), np.uint8)])
def test_invalid_image_rejected(shape, dtype):
    host, _ = task(np.zeros(shape, dtype))
    with pytest.raises(RuntimeError):
        readonly.check_lobby(host)


@pytest.mark.parametrize("name", ["epic7_pet_adoption/quick_menu", "epic7_achievement/page_sim_live_20261109",
                                  "epic7_achievement/reward_popup_sim_live_20261109"])
def test_unexpected_page_never_confirms(name):
    host, _ = task(cv2.cvtColor(frame(name), cv2.COLOR_RGB2BGR))
    assert not readonly.check_lobby(host)


@pytest.mark.parametrize("offset,stop", [(0, False), (-110, False), (0, True)])
def test_single_dispatch_receipt_follows_actual_landing(offset, stop):
    # 独立标注来自大厅原图，只有点中才允许显示下一页。
    lobby, menu = frame(), frame("epic7_pet_adoption/quick_menu")
    current = lobby
    sent = []
    stopped = False

    def tap(point):
        nonlocal current
        x, y = point
        x += offset
        sent.append((x, y))
        if 1820 <= x <= 1900 and 12 <= y <= 94:
            current = menu

    runtime = Runtime(lambda: current, tap, stop_requested=lambda: stopped)
    templates = readonly.build_navigation_templates(readonly.resolve_template_dir(readonly.TEMPLATE_ROOT))
    nav = readonly.Epic7Navigator(templates, runtime)
    step = readonly.MODE_SPECS["achievement"].navigation_plan.steps[0]
    source = runtime.capture()
    assert nav.observe(source).name == step.source == "lobby"
    target = nav._locate(source, step.anchor).center
    stopped = stop
    if stop:
        with pytest.raises(ManualStop):
            runtime.click(target, step.label)
        assert not sent
        return
    runtime.click(target, step.label)
    assert nav.observe(runtime.capture()).name == ("lobby" if offset else "quick_menu")
    assert len(sent) == 1


def test_only_readonly_action_is_declared():
    interface = json.loads((stage.HERE / "interface.json").read_text(encoding="utf-8"))
    task, = interface["task"]
    node = json.loads((stage.HERE / "resource/pipeline/lobby.json").read_text(encoding="utf-8"))
    assert list(node) == [task["entry"]]
    assert node[task["entry"]]["action"] == {"type": "Custom", "param": {"custom_action": "ArkyCheckLobby"}}
    with pytest.raises(RuntimeError, match="禁止输入"):
        readonly.reject_input((0, 0))


@pytest.mark.parametrize("issue", [
    "good", "missing", "changed", "case", "wrong-arch", "bundle-case", "wrong-entry", "extra-agent",
])
def test_verify_package(tmp_path, issue):
    template = tmp_path / "原图.png"
    template.write_bytes(b"fixture")
    raw = io.BytesIO()
    with ZipFile(raw, "w") as archive:
        if issue != "missing":
            archive.writestr("file.png", b"changed" if issue == "changed" else template.read_bytes())
        if issue == "case":
            archive.writestr("File.png", b"fixture")
    runtime = io.BytesIO()
    with ZipFile(runtime, "w") as bundle:
        core = {"abi": "arm64-v8a", "pyAbiTag": "cp313", "provides": {"maafw": "6.0.0"}}
        bundle.writestr("arm64-v8a/agent-core.json", json.dumps(core))
        if issue == "bundle-case":
            bundle.writestr("arm64-v8a/Agent-Core.json", json.dumps(core))
        for name in ("bin/python3", "site-packages/cv2/cv2.abi3.so",
                     "site-packages/numpy/_core/_multiarray_umath.cpython-313-aarch64-linux-android.so"):
            machine = b"\x3e\0" if issue == "wrong-arch" else b"\xb7\0"
            bundle.writestr("arm64-v8a/" + name, b"\x7fELF\x02\x01" + bytes(12) + machine)
    apk = tmp_path / "验证.apk"
    with ZipFile(apk, "w") as outer:
        entry = "agent/other.py" if issue == "wrong-entry" else "agent/readonly.py"
        agent = {"location": "bundle", "executable": "bin/python3", "args": ["-u", entry]}
        runtimes = [agent, agent] if issue == "extra-agent" else [agent]
        outer.writestr("assets/agent/agent-runtime.json", json.dumps({"runtimes": runtimes}))
        outer.writestr("assets/pi.zip", raw.getvalue())
        outer.writestr("assets/agent/bundle.zip", runtime.getvalue())
    if issue == "good":
        assert stage.verify({"file.png": template}, apk) == raw.getvalue()
    else:
        with pytest.raises(ValueError):
            stage.verify({"file.png": template}, apk)


def test_scope():
    plan = regression_scope.select(["android/maafw/readonly.py"])
    assert not plan.unknown
    assert {"maafw_readonly", "navigation", "manual_stop_propagation"} <= plan.tests
