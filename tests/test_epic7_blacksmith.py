"""铁匠之路：页面识别与动作选择回归。

用 21 张实机帧驱动状态机，覆盖页面判定、主页六问顺序、未知画面不点击。
"""

from pathlib import Path

import cv2
import numpy as np
import pytest

from auto_game_unified.core.image_io import imread
from auto_game_unified.games.epic7.blacksmith import (
    BlacksmithState,
    build_blacksmith_machine,
)
from auto_game_unified.games.epic7.unknown_screen import UnrecognizedScreen

FIXTURES = Path(__file__).parent / "fixtures" / "epic7_blacksmith"
TEMPLATES = Path(__file__).resolve().parents[1] / "games" / "epic7" / "templates" / "blacksmith"


def _screen(name: str) -> np.ndarray:
    image = imread(str(FIXTURES / name))
    assert image is not None, name
    # 运行期 window.capture 给的是 RGB，imread 给 BGR，这里对齐。
    return cv2.cvtColor(image, cv2.COLOR_BGR2RGB)


@pytest.fixture()
def machine():
    """已从活动主页启动的状态机。

    路线只允许从主页或挑战中首次接手（其余页面一点就是不可逆动作），
    所以逐页判定要先喂一帧主页把启动闸门打开。
    """

    instance = build_blacksmith_machine(TEMPLATES)
    instance.next_action(_screen("emu_12_challenge_ready_01.png"))
    return instance


PAGE_CASES = (
    ("emu_01_home_02.png", BlacksmithState.HOME),
    ("emu_02_reward_01.png", BlacksmithState.HOME),
    ("emu_03_storage_01.png", BlacksmithState.STORAGE),
    ("emu_05_storage_list_01.png", BlacksmithState.STORAGE),
    ("emu_09_skill_panel_01.png", BlacksmithState.SKILL_PANEL),
    ("emu_11_skills_no_arrow_01.png", BlacksmithState.SKILL_PANEL),
    ("emu_13_challenge_confirm_01.png", BlacksmithState.CHALLENGE_PANEL),
    ("emu_14_challenge_battle_01.png", BlacksmithState.BATTLE),
    ("emu_16_challenge_win_01.png", BlacksmithState.CHALLENGE_WIN),
    ("emu_08_levelup_01.png", BlacksmithState.SMITH_UPGRADE),
    ("emu_16_after_confirm_02.png", BlacksmithState.HOME),
)


@pytest.mark.parametrize("name,expected", PAGE_CASES)
def test_page_detection(machine, name, expected):
    machine.next_action(_screen(name))
    assert machine.state is expected


ACTION_CASES = (
    # 主页六问顺序：领奖 > 出售 > 升技能 > 挑战 > 狂热 > 等待。
    ("emu_02_reward_01.png", "claim_reward"),
    ("emu_01_home_02.png", "open_storage"),
    ("emu_12_challenge_ready_01.png", "open_challenge"),
    ("emu_03_after_sell_01.png", "activate_fever"),
    # 子页面动作。
    ("emu_03_storage_01.png", "sell_all"),
    ("emu_09_skill_panel_01.png", "upgrade_skill"),
    ("emu_11_skills_no_arrow_01.png", "close_skill_panel"),
    ("emu_13_challenge_confirm_01.png", "start_challenge"),
    ("emu_16_challenge_win_01.png", "confirm_challenge_win"),
    ("emu_08_levelup_01.png", "close_smith_upgrade"),
)


@pytest.mark.parametrize("name,action_name", ACTION_CASES)
def test_action_choice(machine, name, action_name):
    action = machine.next_action(_screen(name))
    assert action is not None, name
    assert action.name == action_name


def test_battle_waits_without_click(machine):
    """挑战自动进行：挑战界面不产生任何点击。"""

    assert machine.next_action(_screen("emu_14_challenge_battle_01.png")) is None


def test_black_screen_is_unrecognized(machine):
    """未知画面必须抛未识别，不能产生点击。"""

    black = np.zeros((1132, 1982, 3), dtype=np.uint8)
    with pytest.raises(UnrecognizedScreen):
        machine.next_action(black)


def test_home_actions_declare_evidence(machine):
    """每个动作要么声明目标页，要么声明页内证据，不能两者皆空。"""

    for name, _ in ACTION_CASES:
        action = machine.next_action(_screen(name))
        assert action is not None
        assert action.target_pages or action.in_page_evidence, action.name
        assert action.source_page
