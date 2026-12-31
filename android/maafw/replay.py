"""用真实 MaaFramework 客户端和独立 Python Agent 回放历史画面，无需设备。"""
import json
import io
import subprocess
import sys
import tempfile
from pathlib import Path
from zipfile import ZipFile

import cv2
from maa.agent_client import AgentClient
from maa.controller import CustomController
from maa.resource import Resource
from maa.tasker import Tasker

from auto_game_unified.core.matcher import load_template
from auto_game_unified.android.maafw import stage


class RecordedDisplay(CustomController):
    count = 0
    inputs = 0

    def connect(self):
        return True

    def request_uuid(self):
        return "offline"

    def screencap(self):
        self.count += 1
        return self.image

    def reject(self, *args):
        self.inputs += 1
        return False

    click = swipe = touch_down = touch_move = touch_up = click_key = key_down = key_up = reject
    start_app = stop_app = input_text = scroll = shell = relative_move = reject


def replay(pi):
    interface = json.loads((pi / "interface.json").read_text(encoding="utf-8"))
    entry = interface["task"][0]["entry"]
    resource = Resource()
    display = RecordedDisplay()
    task = Tasker()
    client = AgentClient()
    assert resource.post_bundle(pi / "resource").wait().succeeded
    assert display.post_connection().wait().succeeded
    assert task.bind(resource, display)
    assert client.bind(resource)
    with subprocess.Popen([sys.executable, "-E", "-B", "-u", "agent/readonly.py", client.identifier], cwd=pi) as agent:
        try:
            assert client.connect()
            assert client.register_sink(resource, display, task)
            for name, expected in (("lobby", True), ("quick_menu", False)):
                path = Path(__file__).resolve().parents[2] / "tests/fixtures/epic7_pet_adoption" / (name + ".png")
                display.image = cv2.cvtColor(load_template(str(path)), cv2.COLOR_RGB2BGR)
                before = display.count
                success = task.post_task(entry).wait().succeeded
                print(name, success, "frames", display.count - before, "inputs", display.inputs)
                assert success == expected and display.count == before + 1 and display.inputs == 0
        finally:
            if client.connected:
                client.disconnect()
            try:
                agent.wait(5)
            except subprocess.TimeoutExpired:
                agent.kill()
                raise
    assert agent.returncode == 0


if __name__ == "__main__":
    if not __debug__:
        raise RuntimeError("回放需要启用断言")
    if len(sys.argv) == 2:
        data = stage.verify(stage.sources(), sys.argv[1])
        with tempfile.TemporaryDirectory() as temp, ZipFile(io.BytesIO(data)) as archive:
            archive.extractall(temp)
            replay(Path(temp))
    else:
        replay(stage.PI)
