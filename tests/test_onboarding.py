"""首次启动须知：确认记录的判定。

⚠️ 2026-11-09 删掉 Tk 界面时，界面门禁那几条（「开始任务」点不点得动）一起删了 ——
它们测的是 `DesktopApp`，而那个类已经不存在。现在这里只剩**纯函数**：条款文案
与 consent.json 的读写。界面对接在 `desktop_qt/app.py` 里，靠 PySide6 才能起，
不适合放在这套纯逻辑测试里。
"""

from __future__ import annotations

from datetime import datetime
import json

import pytest

from auto_game_unified.desktop import onboarding


# --------------------------------------------------------------------------
# 纯函数：认不出就当没同意过
# --------------------------------------------------------------------------


def test_missing_record_means_not_consented(tmp_path):
    assert onboarding.has_consent(tmp_path) is False


def test_record_then_read_roundtrip(tmp_path):
    assert onboarding.record_consent(tmp_path) is True

    assert onboarding.has_consent(tmp_path) is True
    payload = json.loads(
        (tmp_path / onboarding.CONSENT_FILENAME).read_text(encoding="utf-8")
    )
    assert payload["accepted"] is True
    assert payload["version"] == onboarding.CONSENT_VERSION
    assert payload["accepted_at"]


def test_record_stamps_time_from_injected_clock(tmp_path):
    onboarding.record_consent(tmp_path, now=lambda: datetime(2026, 10, 19, 22, 0, 0))

    payload = json.loads(
        (tmp_path / onboarding.CONSENT_FILENAME).read_text(encoding="utf-8")
    )
    assert payload["accepted_at"] == "2026-10-19T22:00:00"


@pytest.mark.parametrize(
    "payload",
    [
        "这不是 JSON",
        "[]",
        '"已同意"',
        "{}",
        '{"accepted": true}',
        '{"version": 1, "accepted": false}',
        '{"version": 1, "accepted": "yes"}',
    ],
)
def test_damaged_record_asks_again(tmp_path, payload):
    """文件在、但内容认不出 —— 一律当「没同意过」，宁可多问一遍。"""
    (tmp_path / onboarding.CONSENT_FILENAME).write_text(payload, encoding="utf-8")

    assert onboarding.has_consent(tmp_path) is False


def test_old_consent_version_asks_again(tmp_path):
    """条款改版靠版本号把老用户重新问一遍 —— 这是唯一的机制，别让它失效。"""
    stale = {
        "version": onboarding.CONSENT_VERSION - 1,
        "accepted": True,
        "accepted_at": "2020-01-01T00:00:00",
    }
    (tmp_path / onboarding.CONSENT_FILENAME).write_text(
        json.dumps(stale), encoding="utf-8"
    )

    assert onboarding.has_consent(tmp_path) is False


def test_unwritable_root_is_reported_not_raised(tmp_path):
    """写不进去要返回 False，不能抛 —— 抛了会把用户直接关在程序外面。"""
    blocker = tmp_path / "blocker"
    blocker.write_text("占位", encoding="utf-8")

    assert onboarding.record_consent(blocker / "data") is False


def test_write_leaves_no_temporary_file_behind(tmp_path):
    onboarding.record_consent(tmp_path)

    assert [item.name for item in tmp_path.iterdir()] == [onboarding.CONSENT_FILENAME]


def test_write_failure_stays_recoverable_if_temp_cleanup_is_denied(tmp_path, monkeypatch):
    def denied(*args, **kwargs):
        raise PermissionError("拒绝访问")

    monkeypatch.setattr(onboarding.os, "replace", denied)
    monkeypatch.setattr(type(tmp_path), "unlink", denied)
    assert onboarding.record_consent(tmp_path) is False
    assert not onboarding.has_consent(tmp_path)


def test_clear_consent_forgets_the_record(tmp_path):
    onboarding.record_consent(tmp_path)

    assert onboarding.clear_consent(tmp_path) is True
    assert onboarding.has_consent(tmp_path) is False


def test_clear_consent_tolerates_a_missing_record(tmp_path):
    assert onboarding.clear_consent(tmp_path) is True


# --------------------------------------------------------------------------
# 文案：必须有文档依据，也不许写文档里没有的承诺
# --------------------------------------------------------------------------


def test_risk_points_stay_free_and_plain():
    risk = " ".join((*onboarding.RISK_POINTS, onboarding.RISK_NOTICE))

    for phrase in ("免费开源", "画面识别", "模拟操作", "不读取", "自行承担"):
        assert phrase in risk
    for phrase in ("非官方", "未获官方授权", "与游戏开发商", "非商业", "不会封号", "不封号", "不提供 PVP"):
        assert phrase not in risk


def test_setup_points_cover_the_limits_users_actually_hit():
    setup = " ".join(onboarding.SETUP_POINTS)
    for phrase in (
        "简体中文", "1920 × 1080", "同一运行端仅运行一个游戏实例", "助手每次只使用一端",
        "Steam", "STOVE", "DPI 280", "ADB 本地连接", "管理员身份", "自动识别运行端",
    ):
        assert phrase in setup
    assert "大厅" not in setup
    assert "必须保持前台" not in setup
    pc = next(point for point in onboarding.SETUP_POINTS if point.startswith("PC 客户端"))
    emulator = next(point for point in onboarding.SETUP_POINTS if point.startswith("安卓模拟器"))
    assert "窗口模式" in pc
    assert "游戏以管理员身份运行时，助手也须以管理员身份运行" in pc
    assert "支持后台运行" in pc
    assert "游戏窗口不要最小化" in pc
    assert "模拟器窗口可最小化" in emulator
    assert "游戏需保持在模拟器内前台" in emulator
    assert "不要最小化游戏窗口。" not in onboarding.PRECAUTIONS
    assert "占用鼠标" not in setup
    assert "切换前台" not in setup
    assert "任务运行期间不要手动操作游戏。" in onboarding.PRECAUTIONS


def test_text_has_no_markdown_markup():
    """文案直接进 tk 的 Label，不解释标记 —— 写 `**重点**` 会原样冒出星号。

    2026-10-19 渲染截图时踩过：SETUP_POINTS 里一处 `**大厅**` 显示了字面星号。
    """
    text = "".join((
        *onboarding.RISK_POINTS, onboarding.RISK_NOTICE,
        *onboarding.SETUP_POINTS, *onboarding.PRECAUTIONS,
    ))

    assert "**" not in text
    assert "__" not in text
    assert "](" not in text


def test_the_notice_stays_narrow():
    """2026-10-20 用户反馈「使用须知太宽了」，随后要求「一列写完」。

    两栏时代每栏 560、整窗约 1200 逻辑像素，1600 的屏要占 3/4。
    这条钉住「别再随手调宽」，调宽之前先按 1366 的屏量一遍。
    """
    assert onboarding.DIALOG_WIDTH <= 560


