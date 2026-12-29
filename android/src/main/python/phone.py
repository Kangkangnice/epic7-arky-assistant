"""手机只提供原始 RGB 帧和定向点击。业务判据来自公共导航。"""
import cv2
import numpy as np

from auto_game_unified.core.battle_supervisor import valid_game_frame
from auto_game_unified.core.matcher import matching_backend
from auto_game_unified.core.run_events import progress_line
from auto_game_unified.core.runtime import Runtime
from auto_game_unified.games.epic7 import home_return
from auto_game_unified.games.epic7.achievement import (
    AchievementState, AchievementStateMachine, build_achievement_templates,
)
from auto_game_unified.games.epic7.navigation import (
    Epic7Navigator, MODE_SPECS, TEMPLATE_ROOT, build_navigation_templates,
)
from auto_game_unified.games.epic7.template_paths import resolve_template_dir


class Session(Runtime):
    def __init__(self, capture, send, emit, stopped):
        super().__init__(capture, send, emit=emit, stop_requested=stopped)
        root = resolve_template_dir(TEMPLATE_ROOT)
        self.nav = Epic7Navigator(build_navigation_templates(root), self)
        self.achievement = AchievementStateMachine(build_achievement_templates(root))
        self.steps = MODE_SPECS["achievement"].navigation_plan.steps
        self.actions = iter([step.label for step in self.steps] + ["open-quick-menu", "go-tavern"])

    def capture(self):
        frame = super().capture()
        if not valid_game_frame(frame):
            raise RuntimeError("无效游戏帧")
        return frame

    def verify(self, frame, expected):
        if frame.shape != (1080, 1920, 3) or not valid_game_frame(frame):
            raise RuntimeError("游戏画面无效")
        page = self.nav.observe(frame).name
        state = self.achievement.observe_page(frame)
        if page != expected or state != (AchievementState.PAGE if page == "achievement" else None):
            raise RuntimeError("页面未确认或有遮挡")
        self.log(progress_line("android", page))

    def check(self, frame):
        self.verify(frame, "lobby")
        if (self.nav.observe_lobby_anchors_content(frame) is None
                or self.nav._locate(frame, self.steps[0].anchor) is None):
            raise RuntimeError("大厅控件未确认")

    def click(self, point, action):
        if action != next(self.actions, None):
            raise RuntimeError("禁止额外动作或重试")
        frame = self.capture()
        step = next((s for s in self.steps if s.label == action), None)
        if step:
            self.verify(frame, step.source)
            match = self.nav._locate(frame, step.anchor)
        else:
            templates = self.nav._home_return_templates
            if action == "open-quick-menu":
                self.verify(frame, "achievement")
                match = home_return._visible_quick_menu_button(frame, templates.quick_menu_button)
            else:
                self.verify(frame, "quick_menu")
                match = home_return._locate(frame, templates.quick_menu_tavern, "quick_menu_tavern")
        if match is None or point != match.center:
            raise RuntimeError("落点已变化")
        super().click(point, action)
        self.log(f"android 已派发 {action} {point}")

    def execute(self):
        first = self.capture()
        self.check(first)
        self.nav.navigate("achievement", lobby_screen=first)
        self.verify(self.capture(), "achievement")
        self.nav.return_home()
        self.check(self.capture())
        if next(self.actions, None) is not None:
            raise RuntimeError("导航过程不完整")


def rgb(data):
    return cv2.cvtColor(np.frombuffer(data, np.uint8).reshape(1080, 1920, 4), cv2.COLOR_RGBA2RGB)


def valid(data):
    return bool(valid_game_frame(rgb(data)))


def probe():
    return f"android Python 已加载 NumPy {np.__version__} OpenCV {cv2.__version__}"


def run(device, start):
    with matching_backend("emulator"):
        session = Session(lambda: rgb(device.frame()), lambda p: device.tap(int(p[0]), int(p[1])),
                          device.event, device.stopped)
        device.event(probe())
        if start:
            session.execute()
        else:
            session.check(session.capture())
