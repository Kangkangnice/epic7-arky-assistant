"""MaaFwApp 自定义动作。只读一帧，绝不派发输入。"""
import platform
import sys

import cv2
import numpy as np

from auto_game_unified.core.battle_supervisor import valid_game_frame
from auto_game_unified.core.matcher import matching_backend
from auto_game_unified.core.runtime import ManualStop, Runtime
from auto_game_unified.games.epic7.navigation import (
    MODE_SPECS, TEMPLATE_ROOT, Epic7Navigator, build_navigation_templates,
)
from auto_game_unified.games.epic7.template_paths import resolve_template_dir


def ensure_active(task, controller):
    if task.stopping:
        raise ManualStop("任务已停止")
    if not controller.connected:
        raise RuntimeError("宿主控制器未连接")


def capture(task, controller):
    ensure_active(task, controller)
    job = controller.post_screencap().wait()
    ensure_active(task, controller)
    if not job.succeeded:
        raise RuntimeError("截图失败，禁止使用缓存")
    image = job.get()
    if not isinstance(image, np.ndarray) or image.dtype != np.uint8 or image.shape != (1080, 1920, 3):
        raise RuntimeError("需要原尺寸 1920×1080 BGR 画面")
    rgb = cv2.cvtColor(image, cv2.COLOR_BGR2RGB)
    if not valid_game_frame(rgb):
        raise RuntimeError("无效游戏画面")
    return rgb


def reject_input(_point):
    raise RuntimeError("只读任务禁止输入")


def check_lobby(task):
    controller = task.controller
    ensure_active(task, controller)
    if not controller.set_screenshot_use_raw_size(True):
        raise RuntimeError("原尺寸截图设置失败")
    with matching_backend("emulator"):
        runtime = Runtime(lambda: capture(task, controller), reject_input, stop_requested=lambda: task.stopping)
        navigator = Epic7Navigator(build_navigation_templates(resolve_template_dir(TEMPLATE_ROOT)), runtime)
        screen = runtime.capture()
        first = MODE_SPECS["achievement"].navigation_plan.steps[0]
        confirmed = (
            navigator.observe(screen).name == "lobby"
            and navigator.observe_lobby_anchors_content(screen) is not None
            and navigator._locate(screen, first.anchor) is not None
        )
        ensure_active(task, controller)
        return confirmed


def serve(identifier):
    from maa.agent.agent_server import AgentServer
    from maa.custom_action import CustomAction
    from maa.library import Library

    print(f"Python {platform.python_version()} {platform.machine()} NumPy {np.__version__} "
          f"OpenCV {cv2.__version__} MaaFramework {Library.version()}", flush=True)

    @AgentServer.custom_action("ArkyCheckLobby")
    class CheckLobby(CustomAction):
        def run(self, context, argv):
            return check_lobby(context.tasker)

    if not AgentServer.start_up(identifier):
        raise RuntimeError("宿主连接失败")
    try:
        AgentServer.join()
    finally:
        AgentServer.shut_down()


if __name__ == "__main__":
    serve(sys.argv[1])
