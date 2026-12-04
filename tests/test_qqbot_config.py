"""QQ 通知凭证的加密存储：明文不落盘、坏文件不打断助手。"""

import json
import sys

import pytest

from auto_game_unified.core import qqbot, qqbot_config as qc

pytestmark = pytest.mark.skipif(
    sys.platform != "win32", reason="DPAPI 只在 Windows 上可用"
)


def _config(**overrides):
    base = dict(
        app_id="APPID",
        client_secret="SECRET",
        user_openid="OPENID-1234567890",
        sandbox=False,
    )
    base.update(overrides)
    return qc.QQBotConfig(**base)


def test_save_encrypts_every_field_at_rest(tmp_path):
    qc.save(tmp_path, _config())
    raw = qc.store_path(tmp_path).read_text(encoding="utf-8")
    for value in ("APPID", "SECRET", "OPENID-1234567890"):
        assert value not in raw
    assert qc.load(tmp_path) == _config()


def test_sandbox_maps_to_the_official_sandbox_base_url():
    environment = _config(sandbox=True).environ()
    assert environment[qqbot.BASE_URL_ENV] == qc.SANDBOX_BASE_URL
    assert environment[qqbot.APP_ID_ENV] == "APPID"
    assert environment[qqbot.CLIENT_SECRET_ENV] == "SECRET"
    assert environment[qqbot.USER_OPENID_ENV] == "OPENID-1234567890"


def test_environment_omits_sandbox_url_by_default():
    assert qqbot.BASE_URL_ENV not in _config().environ()


def test_incomplete_config_disables_environment():
    assert _config(user_openid="").environ() == {}
    assert not _config(client_secret="").complete


def test_corrupt_or_foreign_store_reads_as_unconfigured(tmp_path):
    path = qc.store_path(tmp_path)
    path.write_text("{not json", encoding="utf-8")
    assert qc.load(tmp_path) == qc.QQBotConfig()

    path.write_text(json.dumps({"version": 99, "protected": "x"}), encoding="utf-8")
    assert qc.load(tmp_path) == qc.QQBotConfig()

    path.write_text(
        json.dumps({"version": 1, "protected": "bm90LWEtcmVhbC1ibG9i"}),
        encoding="utf-8",
    )
    assert qc.load(tmp_path) == qc.QQBotConfig()


def test_tampered_blob_reads_as_unconfigured(tmp_path):
    qc.save(tmp_path, _config())
    path = qc.store_path(tmp_path)
    outer = json.loads(path.read_text(encoding="utf-8"))
    blob = outer["protected"]
    outer["protected"] = blob[: len(blob) // 2]
    path.write_text(json.dumps(outer), encoding="utf-8")
    assert qc.load(tmp_path) == qc.QQBotConfig()


def test_load_strips_and_truncates_fields(tmp_path):
    long_openid = "X" * (qc.MAX_FIELD_CHARS + 100)
    qc.save(tmp_path, _config(app_id="  APPID  ", user_openid=long_openid))
    loaded = qc.load(tmp_path)
    assert loaded.app_id == "APPID"
    assert len(loaded.user_openid) == qc.MAX_FIELD_CHARS


def test_clear_removes_the_store(tmp_path):
    qc.save(tmp_path, _config())
    qc.clear(tmp_path)
    assert not qc.store_path(tmp_path).exists()
    assert qc.load(tmp_path) == qc.QQBotConfig()


def test_masked_openid_keeps_only_the_edges():
    masked = _config().masked_openid()
    assert masked == "OPEN***7890"
    assert _config(user_openid="short").masked_openid() == "*****"


def test_effective_prefers_the_saved_store(tmp_path, monkeypatch):
    qc.save(tmp_path, _config(user_openid="LOCAL-1234567890"))
    monkeypatch.setenv(qqbot.APP_ID_ENV, "ENV-APPID")
    monkeypatch.setenv(qqbot.CLIENT_SECRET_ENV, "ENV-SECRET")
    monkeypatch.setenv(qqbot.USER_OPENID_ENV, "ENV-1234567890")

    state = qc.effective(qc.load(tmp_path))

    assert state.enabled
    assert state.source == qc.SOURCE_LOCAL
    assert state.masked_openid == "LOCA***7890"
    assert "LOCA***7890" in state.status_line()


def test_effective_uses_system_config_when_local_config_is_empty(monkeypatch):
    monkeypatch.setenv(qqbot.APP_ID_ENV, "ENV-APPID")
    monkeypatch.setenv(qqbot.CLIENT_SECRET_ENV, "ENV-SECRET")
    monkeypatch.setenv(qqbot.USER_OPENID_ENV, "ENV-1234567890")

    state = qc.effective(qc.QQBotConfig())

    assert state.enabled
    assert state.source == qc.SOURCE_SYSTEM
    assert state.masked_openid == "ENV-***7890"
    assert "已启用" in state.status_line()
    assert "ENV-***7890" in state.hint_line()


def test_effective_is_disabled_when_system_config_is_partial(monkeypatch):
    monkeypatch.setenv(qqbot.APP_ID_ENV, "ENV-APPID")
    monkeypatch.setenv(qqbot.CLIENT_SECRET_ENV, "ENV-SECRET")
    monkeypatch.delenv(qqbot.USER_OPENID_ENV, raising=False)

    state = qc.effective(qc.QQBotConfig())

    assert not state.enabled
    assert state.source == qc.SOURCE_NONE
    assert "未启用" in state.status_line()


@pytest.mark.parametrize(
    ("source", "expected"),
    [
        (qc.SOURCE_LOCAL, "已启用"),
        (qc.SOURCE_SYSTEM, "已启用"),
        (qc.SOURCE_NONE, "未启用"),
    ],
)
def test_button_text_states_enabled_at_a_glance(source, expected):
    notice = qc.EffectiveNotice(source, "OPEN***7890")
    assert expected in notice.button_text()


def test_effective_status_never_exposes_the_full_openid(monkeypatch):
    monkeypatch.setenv(qqbot.APP_ID_ENV, "ENV-APPID")
    monkeypatch.setenv(qqbot.CLIENT_SECRET_ENV, "ENV-SECRET")
    monkeypatch.setenv(qqbot.USER_OPENID_ENV, "ENV-1234567890")

    state = qc.effective(qc.QQBotConfig())

    assert "ENV-1234567890" not in state.status_line()
    assert "ENV-1234567890" not in state.hint_line()
