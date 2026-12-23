"""``core/countdown.py``：支线刷新读数的那一个小文件。

它是**便签**，不是业务状态：读坏 / 缺失 / 没有那个字段，一律返回 ``None`` 或一句
「还没读过」，**绝不抛错** —— 界面在启动时就会读它，读坏一次就是主窗口起不来。
"""

from __future__ import annotations

import json
from datetime import datetime, timedelta

import pytest

from auto_game_unified.core import countdown


@pytest.fixture(autouse=True)
def _isolated_data_dir(tmp_path, monkeypatch):
    """把落点挪到临时目录：别去动开发者机器上真的那份读数。"""

    monkeypatch.setenv("EPIC7_DATA_DIR", str(tmp_path))
    return tmp_path


def test_saves_into_the_data_root_with_a_read_stamp(_isolated_data_dir):
    path = countdown.save_countdown(13, 12, raw="剩余 13天 12小时")

    assert path.parent == _isolated_data_dir
    assert path.name == countdown.FILENAME
    payload = json.loads(path.read_text(encoding="utf-8"))
    assert payload["days"] == 13
    assert payload["hours"] == 12
    assert payload["raw"] == "剩余 13天 12小时"
    # 时间戳是给眼睛看的（判断是不是今天读的），格式固定成这一种。
    assert len(payload["read_at"]) == 16
    assert payload["read_at"][4] == "-" and payload["read_at"][10] == " "


def test_raw_defaults_to_a_sentence_when_not_given(_isolated_data_dir):
    countdown.save_countdown(3, 4)

    assert countdown.load_countdown()["raw"] == "剩余 3天 4小时"


def test_missing_file_means_not_read_yet(_isolated_data_dir):
    assert countdown.load_countdown() is None
    assert countdown.countdown_text() == "支线刷新倒计时：尚未读取"


def test_broken_file_does_not_raise(_isolated_data_dir):
    """写坏的文件（半截 JSON / 根本不是 JSON）只能当成"还没读过"。"""

    countdown.countdown_path().write_text("{不是 JSON", encoding="utf-8")

    assert countdown.load_countdown() is None
    assert countdown.countdown_text() == "支线刷新倒计时：尚未读取"


def test_non_object_json_is_treated_as_missing(_isolated_data_dir):
    countdown.countdown_path().write_text("[1, 2, 3]", encoding="utf-8")

    assert countdown.load_countdown() is None


def test_text_carries_both_numbers_and_the_stamp(_isolated_data_dir):
    countdown.save_countdown(13, 12)

    text = countdown.countdown_text()
    assert text.startswith("支线刷新倒计时：剩余 13 天 12 小时")
    assert "读取时间" in text


def test_text_reports_an_abnormal_reading_instead_of_crashing(_isolated_data_dir):
    """字段类型不对（人手改坏了）⇒ 说"读数异常"，不去拼一句假的倒计时。"""

    countdown.countdown_path().write_text(
        json.dumps({"days": "十三", "hours": 12}, ensure_ascii=False),
        encoding="utf-8",
    )

    assert countdown.countdown_text() == "支线刷新倒计时：读数异常"


def test_display_strips_the_year_to_keep_it_on_one_line(_isolated_data_dir):
    """窄条只有 280~340 px 宽，带年份正好折成两行（真机抓图验过）。

    年份对「是不是今天读的」没有信息量 ⇒ 显示时去掉；文件里仍存完整的
    `YYYY-MM-DD HH:MM`（机器读的那份不缩水）。
    """

    countdown.save_countdown(13, 12)
    text = countdown.countdown_text()
    stored = countdown.load_countdown()["read_at"]

    assert text.startswith("支线刷新倒计时：剩余 13 天 12 小时（")
    assert "读取时间" in text
    assert stored[:4] not in text, f"显示时还带着年份：{text}"
    assert stored.startswith(stored[:4]) and len(stored) == 16, "文件里那份不许缩水"


def test_display_keeps_an_unrecognised_stamp_verbatim(_isolated_data_dir):
    """人手改过的怪格式**原样显示**，不去猜它的年月日。"""

    countdown.countdown_path().write_text(
        json.dumps({"days": 1, "hours": 2, "read_at": "昨天"}, ensure_ascii=False),
        encoding="utf-8",
    )

    assert "（读取时间 昨天）" in countdown.countdown_text()


# ---- 月光剧场免费额度（2026-11-15 用户要求）----------------------------------
def test_free_badge_shows_up_next_to_the_countdown(_isolated_data_dir):
    """有绿 F ⇒ 那一行末尾挨着写「月光剧场免费已更新」。"""

    countdown.save_countdown(13, 12, moonlight_free=True)

    text = countdown.countdown_text()
    assert text.endswith("｜月光剧场免费已更新"), text
    assert "读取时间" in text, "倒计时与读取时间那半句不许被挤掉"


def test_used_free_badge_says_it_was_used(_isolated_data_dir):
    """没有绿 F ⇒ 同一位置写「月光剧场免费已用」（用户口径：有 F 才叫"已更新"）。"""

    countdown.save_countdown(13, 12, moonlight_free=False)

    assert countdown.countdown_text().endswith("｜月光剧场免费已用")


def test_old_file_without_the_key_shows_nothing_extra(_isolated_data_dir):
    """11-15 之前写的旧文件没有这个键 ⇒ 一个字都不多写（不拿"没读到"冒充"没有"）。"""

    countdown.countdown_path().write_text(
        json.dumps({"days": 3, "hours": 4, "read_at": "2026-11-12 23:40"}),
        encoding="utf-8",
    )

    text = countdown.countdown_text()
    assert "月光剧场" not in text, text
    assert text.startswith("支线刷新倒计时：剩余 3 天 4 小时")


def test_unknown_badge_state_does_not_invent_a_value(_isolated_data_dir):
    """这趟没走到能看见那张卡的那一页（``None``）⇒ 不写。"""

    countdown.save_countdown(3, 4, moonlight_free=None)

    assert "月光剧场" not in countdown.countdown_text()


# ── 按账号分开存（2026-11-23 用户要求）─────────────────────────────────────


def test_two_accounts_do_not_overwrite_each_other(_isolated_data_dir):
    """两个号交替跑时，谁先跑谁把读数盖掉 —— 那正是这次要消掉的问题。"""

    countdown.save_countdown(11, 3, account="康康626", rank="S.Rank.20")
    countdown.save_countdown(3, 1, account="另一个号")

    assert countdown.load_countdown("康康626")["days"] == 11
    assert countdown.load_countdown("另一个号")["days"] == 3
    # 有账号时不该再往数据根写：否则界面读到的会是「最后跑的那个」。
    assert not (_isolated_data_dir / countdown.FILENAME).exists()


def test_text_starts_with_account_and_rank(_isolated_data_dir):
    countdown.save_countdown(11, 3, account="康康626", rank="S.Rank.20")

    assert countdown.countdown_text().startswith("康康626（S.Rank.20）｜")


def test_text_has_no_prefix_for_users_who_never_had_an_account(_isolated_data_dir):
    """从没用过账号的用户，升级后看到的必须是原来那一行。"""

    countdown.save_countdown(11, 3)

    assert countdown.countdown_text().startswith("支线刷新倒计时：剩余 11 天 3 小时")


def test_text_says_unidentified_when_accounts_exist_but_this_run_missed_it(
    _isolated_data_dir,
):
    """有过账号却这趟没读到昵称 ⇒ 如实写「未识别账号」，不能冒用上一个名字。"""

    countdown.save_countdown(11, 3, account="康康626", rank="S.Rank.20")
    countdown.save_countdown(5, 6)

    text = countdown.countdown_text()
    assert text.startswith("未识别账号｜"), text
    assert "剩余 5 天 6 小时" in text


# ── 分钟格式（2026-11-29 实跑：剩余不足一天时游戏写「N分」）─────────────────
def test_minutes_reading_is_saved_with_its_original_value(_isolated_data_dir):
    """「剩余 11天 51分」：分钟原值落盘，不许折算成小时、不许丢。"""

    path = countdown.save_countdown(11, minutes=51)

    payload = json.loads(path.read_text(encoding="utf-8"))
    assert payload["days"] == 11
    assert payload["minutes"] == 51
    assert "hours" not in payload, "分钟读数不许伪装成 0 小时"
    assert payload["raw"] == "剩余 11天 51分"


def test_minutes_reading_shows_minutes_on_the_note(_isolated_data_dir):
    countdown.save_countdown(11, minutes=51)

    text = countdown.countdown_text()
    assert text.startswith("支线刷新倒计时：剩余 11 天 51 分"), text
    assert "小时" not in text
    assert "读取时间" in text


def test_minutes_note_keeps_the_moonlight_suffix(_isolated_data_dir):
    countdown.save_countdown(11, minutes=51, moonlight_free=True)

    assert countdown.countdown_text().endswith("｜月光剧场免费已更新")


def test_old_hours_cache_still_displays_after_the_minutes_change(_isolated_data_dir):
    """旧缓存（只有 days/hours）一个字都不许变：升级当天便签不能变「读数异常」。"""

    countdown.countdown_path().write_text(
        json.dumps(
            {"days": 13, "hours": 12, "raw": "剩余 13天 12小时",
             "read_at": "2026-11-12 23:40"},
            ensure_ascii=False,
        ),
        encoding="utf-8",
    )

    text = countdown.countdown_text()
    assert text.startswith("支线刷新倒计时：剩余 13 天 12 小时（读取时间 11-12 23:40）")


def test_reading_with_neither_unit_is_abnormal_not_a_fake_zero(_isolated_data_dir):
    countdown.countdown_path().write_text(
        json.dumps({"days": 11}, ensure_ascii=False), encoding="utf-8"
    )

    assert countdown.countdown_text() == "支线刷新倒计时：读数异常"


# ── 同一账号 24 小时内只读一次（2026-11-30 用户要求）─────────────────────────
def _twelve_hours_after(account: str = "") -> datetime:
    """用例不睡 24 小时：把「现在」挪到读数之后，间隔判断仍走真实实现。"""

    stored = countdown.load_countdown(account)["read_at"]
    return datetime.strptime(stored, "%Y-%m-%d %H:%M") + timedelta(hours=12)


def test_a_reading_younger_than_a_day_is_reused_instead_of_going_back(_isolated_data_dir):
    """上次是 12 小时前读的 ⇒ 这轮不进游戏，直接报上次读数。"""

    countdown.save_countdown(13, 12, moonlight_free=True)

    note = countdown.recent_reading_note(now=_twelve_hours_after())

    assert note is not None
    assert note.startswith("剩余 13 天 12 小时（")
    assert "已读取，本次跳过" in note
    assert note.endswith("｜月光剧场免费已更新")


def test_a_reading_a_full_day_old_is_due_again(_isolated_data_dir):
    """满 24 小时就该重新读 —— 边界上不能永远跳过。"""

    countdown.save_countdown(13, 12)
    read_at = _twelve_hours_after() - timedelta(hours=12)

    assert countdown.recent_reading_note(now=read_at + timedelta(seconds=86399)) is not None
    assert countdown.recent_reading_note(now=read_at + timedelta(hours=24)) is None
    assert countdown.recent_reading_note(now=read_at + timedelta(hours=25)) is None


def test_no_reading_at_all_means_nothing_to_reuse(_isolated_data_dir):
    assert countdown.recent_reading_note() is None


def test_a_broken_stamp_is_treated_as_due_not_as_fresh(_isolated_data_dir):
    """时间戳认不出 ⇒ 当作过期（宁可多走一趟，也不让坏值冒充「刚读过」）。"""

    countdown.countdown_path().write_text(
        json.dumps({"days": 1, "hours": 2, "read_at": "昨天"}, ensure_ascii=False),
        encoding="utf-8",
    )

    assert countdown.recent_reading_note() is None


def test_the_interval_is_counted_per_account(_isolated_data_dir):
    """两个号各算各的：一个刚读过，另一个没读过 —— 不能互相顶掉。"""

    countdown.save_countdown(13, 12, account="康康626", rank="S.Rank.20")
    now = _twelve_hours_after("康康626")

    assert countdown.recent_reading_note("康康626", now=now) is not None
    assert countdown.recent_reading_note("另一个号", now=now) is None


def test_an_ended_reading_younger_than_a_day_is_reused_instead_of_going_back(
    _isolated_data_dir,
):
    """**钉住 2026-12-05 现场**：到期记录（``ended=True``）没有 ``days``，
    ``remaining_text`` 对它必然返回 ``None``；旧实现因此总是绕过去重、又进一次支线。

    到期和小时、分钟读数共用同一套滚动 24 小时检查：正文换成到期提示，闸门照常生效。
    """

    countdown.save_ended(moonlight_free=True)
    now = (
        datetime.strptime(countdown.load_countdown()["read_at"], "%Y-%m-%d %H:%M")
        + timedelta(hours=12)
    )

    note = countdown.recent_reading_note(now=now)

    assert note is not None, "到期记录 12 小时前才读过，这一轮不该再进支线"
    assert note.startswith(countdown.ENDED_NOTE), note
    assert "已读取，本次跳过" in note
    assert note.endswith("｜月光剧场免费已更新")


def test_an_ended_reading_a_full_day_old_is_due_again(_isolated_data_dir):
    """到期记录同样要满 24 小时才重新读，边界上不能永远跳过。"""

    countdown.save_ended()
    stored = datetime.strptime(countdown.load_countdown()["read_at"], "%Y-%m-%d %H:%M")

    assert countdown.recent_reading_note(now=stored + timedelta(hours=24)) is None
    assert countdown.recent_reading_note(now=stored + timedelta(hours=25)) is None


def test_ended_cache_of_one_account_does_not_shortcut_another(_isolated_data_dir):
    """到期缓存同样按账号各算各的：不能拿这个号的到期记录顶掉另一个号。"""

    countdown.save_ended(account="康康626", rank="S.Rank.20")
    now = (
        datetime.strptime(
            countdown.load_countdown("康康626")["read_at"], "%Y-%m-%d %H:%M"
        )
        + timedelta(hours=12)
    )

    assert countdown.recent_reading_note("康康626", now=now) is not None
    assert countdown.recent_reading_note("另一个号", now=now) is None


# ── 底部一行「支线 … · 月光 …」（2026-11-30 用户要求）────────────────────────
def test_compact_line_says_remaining_time_and_whether_moonlight_is_free(
    _isolated_data_dir,
):
    countdown.save_countdown(13, 12, moonlight_free=True)

    assert countdown.compact_reminder() == ("支线 13天12时 · 月光有免费次数", False)


def test_compact_line_keeps_the_minutes_reading(_isolated_data_dir):
    countdown.save_countdown(11, minutes=51, moonlight_free=True)

    assert countdown.compact_reminder() == ("支线 11天51分 · 月光有免费次数", False)


def test_compact_line_omits_moonlight_when_that_card_was_not_seen(_isolated_data_dir):
    """这趟没走到月光剧场那页（``None``）⇒ 只写支线，不猜有没有免费次数。"""
    countdown.save_countdown(3, 4, moonlight_free=None)

    assert countdown.compact_reminder() == ("支线 3天4时", False)


def test_compact_line_does_not_highlight_a_used_up_free_quota(_isolated_data_dir):
    """免费次数用完是日常状态（用户原话：有免费次数时自己一眼就看得见），不上高亮。"""
    countdown.save_countdown(13, 12, moonlight_free=False)

    assert countdown.compact_reminder() == ("支线 13天12时 · 月光无免费次数", False)


def test_compact_line_alerts_and_says_ended_instead_of_zero_days(_isolated_data_dir):
    countdown.save_ended(moonlight_free=True)

    assert countdown.compact_reminder() == ("支线已到期 · 月光有免费次数", True)
    text = countdown.countdown_text()
    assert text.startswith("支线刷新倒计时：本期已到期、可开启新支线（读取时间 ")
    assert text.endswith("｜月光剧场免费已更新")


def test_compact_line_never_read_and_abnormal_reading(_isolated_data_dir):
    assert countdown.compact_reminder() == ("支线未读取", False)

    countdown.countdown_path().write_text(
        json.dumps({"days": "十三", "hours": 12}, ensure_ascii=False), encoding="utf-8"
    )

    assert countdown.compact_reminder() == ("支线读数异常", False)


def test_ended_marker_keeps_the_account_it_belongs_to(_isolated_data_dir):
    countdown.save_ended(account="康康626", rank="S.Rank.20")

    saved = countdown.load_countdown("康康626")
    assert saved["ended"] is True
    assert saved["account"] == "康康626"
    assert "days" not in saved


def test_future_reading_timestamp_does_not_skip(monkeypatch):
    now = datetime(2026, 12, 5, 21)
    monkeypatch.setattr(
        countdown,
        "load_countdown",
        lambda _account: {"ended": True, "read_at": "2026-12-05 21:01"},
    )

    assert countdown.recent_reading_note(now=now) is None


@pytest.mark.parametrize("days, hours, minutes, expected_raw, expected_text, expected_compact", [
    (13, 12, None, "剩余 13天 12小时", "剩余 13 天 12 小时", "支线 13天12时"),
    (11, None, 51, "剩余 11天 51分", "剩余 11 天 51 分", "支线 11天51分"),
    (0, 15, 9, "剩余 15小时 9分", "剩余 15 小时 9 分", "支线 15时9分"),
    (0, 15, None, "剩余 15小时", "剩余 15 小时", "支线 15时"),
    (0, None, 9, "剩余 9分", "剩余 9 分", "支线 9分"),
])
def test_every_countdown_unit_combination_round_trips(
    days, hours, minutes, expected_raw, expected_text, expected_compact
):
    """天/小时/分任意组合都按原文落盘与展示；不足一天不写「0天」、不丢分钟。"""

    countdown.save_countdown(days, hours=hours, minutes=minutes)
    stored = countdown.load_countdown()
    assert stored["raw"] == expected_raw
    assert countdown.remaining_text(stored) == expected_text
    assert countdown.countdown_text().startswith(f"支线刷新倒计时：{expected_text}（")
    assert countdown.compact_reminder() == (expected_compact, False)
    assert countdown.recent_reading_note(now=_twelve_hours_after()).startswith(
        expected_text
    )
