"""QQ 通知凭证的本地安全存储。

隐私与安全口径：

- 整个配置（AppID / AppSecret / 接收者 OpenID）先用 Windows DPAPI 按**当前登录账户**
  加密，再把密文写进数据目录的 ``qqbot.json``。文件被拷到别的账户或别的机器上解不开，
  只会当作「未配置」；明文不落盘。
- 这些值不写任何日志、不进诊断包（诊断导出只收 ``epic7_<mode>.log`` 与现场 PNG）。
- 传给工作进程时走环境变量而不是命令行 —— 进程列表/命令历史里都看不到 AppSecret。

文件损坏、换了账户、系统不支持加密时一律读成「未配置」：通知是可选旁路，
不能因为它让助手打不开（与 ``desktop/session.py`` 的约定 1 同一条口径）。
"""

from __future__ import annotations

import base64
import ctypes
from ctypes import wintypes
from collections.abc import Mapping
from dataclasses import dataclass
import json
import os
from pathlib import Path
import sys

from auto_game_unified.core.qqbot import (
    APP_ID_ENV,
    BASE_URL_ENV,
    CLIENT_SECRET_ENV,
    USER_OPENID_ENV,
)


STORE_FILENAME = "qqbot.json"
STORE_VERSION = 1
SANDBOX_BASE_URL = "https://sandbox.api.sgroup.qq.com"
# 三项都是短凭证，限长只为挡住手改存档塞进超长文本。
MAX_FIELD_CHARS = 512
_CRYPTPROTECT_UI_FORBIDDEN = 0x1

# 生效来源。界面展示与日志都从同一个判据取值，避免「界面说没配、实际在发」。
SOURCE_LOCAL = "local"
SOURCE_SYSTEM = "system"
SOURCE_NONE = "none"


@dataclass(frozen=True)
class QQBotConfig:
    app_id: str = ""
    client_secret: str = ""
    user_openid: str = ""
    sandbox: bool = False

    @property
    def complete(self) -> bool:
        return bool(self.app_id and self.client_secret and self.user_openid)

    def environ(self) -> dict[str, str]:
        """给工作进程的环境变量。配置不全时返回空字典（= 这条路不启用）。"""
        if not self.complete:
            return {}
        environment = {
            APP_ID_ENV: self.app_id,
            CLIENT_SECRET_ENV: self.client_secret,
            USER_OPENID_ENV: self.user_openid,
        }
        if self.sandbox:
            environment[BASE_URL_ENV] = SANDBOX_BASE_URL
        return environment

    def masked_openid(self) -> str:
        openid = self.user_openid
        if len(openid) <= 8:
            return "*" * len(openid)
        return f"{openid[:4]}***{openid[-4:]}"


@dataclass(frozen=True)
class EffectiveNotice:
    """当前是否会发通知，以及配置从哪来。文案只在这里写一份。"""

    source: str
    masked_openid: str

    @property
    def enabled(self) -> bool:
        return self.source != SOURCE_NONE

    def button_text(self) -> str:
        """主界面按钮文字：不悬停也能看出启用状态。"""
        return f"QQ 通知 · {'已启用' if self.enabled else '未启用'}"

    def status_line(self) -> str:
        """弹窗顶部的状态行。"""
        if self.source == SOURCE_LOCAL:
            return f"当前：已启用 · 本机保存，接收者 {self.masked_openid}"
        if self.source == SOURCE_SYSTEM:
            return f"当前：已启用 · 系统配置，接收者 {self.masked_openid}"
        return "当前：未启用 · 任务结束不会发送通知"

    def hint_line(self) -> str:
        """主界面按钮的悬浮说明。"""
        if self.source == SOURCE_LOCAL:
            return (
                f"已启用，接收者 {self.masked_openid}。"
                "配置来自本机保存，点击可修改。"
            )
        if self.source == SOURCE_SYSTEM:
            return (
                f"已启用，接收者 {self.masked_openid}。"
                "配置来自系统配置，点击可改为本机保存。"
            )
        return "未启用。填写配置后任务结束会发送通知。"


def effective(root: Path, environ: Mapping[str, str] | None = None) -> EffectiveNotice:
    """按实际生效顺序判定：本机保存优先，其次系统配置，都不全就是未启用。

    与发送路径同源：界面保存的内容通过环境变量覆盖给工作进程，三项不全时
    ``QQBotConfig.environ()`` 返回空字典，系统配置继续生效。
    """
    environment = os.environ if environ is None else environ
    local = load(root)
    if local.complete:
        return EffectiveNotice(SOURCE_LOCAL, local.masked_openid())
    system = QQBotConfig(
        app_id=_clean_field(environment.get(APP_ID_ENV)),
        client_secret=_clean_field(environment.get(CLIENT_SECRET_ENV)),
        user_openid=_clean_field(environment.get(USER_OPENID_ENV)),
    )
    if system.complete:
        return EffectiveNotice(SOURCE_SYSTEM, system.masked_openid())
    return EffectiveNotice(SOURCE_NONE, "")


def store_path(root: Path) -> Path:
    return Path(root) / STORE_FILENAME


def _clean_field(value: object) -> str:
    if not isinstance(value, str):
        return ""
    return value.strip()[:MAX_FIELD_CHARS]


def _clean(payload: object) -> QQBotConfig:
    if not isinstance(payload, dict):
        return QQBotConfig()
    return QQBotConfig(
        app_id=_clean_field(payload.get("app_id")),
        client_secret=_clean_field(payload.get("client_secret")),
        user_openid=_clean_field(payload.get("user_openid")),
        sandbox=payload.get("sandbox") is True,
    )


def load(root: Path) -> QQBotConfig:
    """读配置；文件缺失/损坏/加密不可用时返回空配置，不抛异常。"""
    try:
        outer = json.loads(store_path(root).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return QQBotConfig()
    if not isinstance(outer, dict) or outer.get("version") != STORE_VERSION:
        return QQBotConfig()
    protected = outer.get("protected")
    if not isinstance(protected, str) or not protected:
        return QQBotConfig()
    try:
        plaintext = _dpapi(base64.b64decode(protected, validate=True), unprotect=True)
        return _clean(json.loads(plaintext.decode("utf-8")))
    except (OSError, ValueError):
        return QQBotConfig()


def save(root: Path, config: QQBotConfig) -> None:
    """加密后原子写入。加密不可用（如非 Windows）时抛 OSError，由界面提示。"""
    payload = json.dumps(
        {
            "app_id": config.app_id,
            "client_secret": config.client_secret,
            "user_openid": config.user_openid,
            "sandbox": bool(config.sandbox),
        },
        ensure_ascii=False,
    ).encode("utf-8")
    protected = base64.b64encode(_dpapi(payload, unprotect=False)).decode("ascii")
    target = store_path(root)
    target.parent.mkdir(parents=True, exist_ok=True)
    temporary = target.with_name(f"{target.name}.tmp")
    try:
        temporary.write_text(
            json.dumps({"version": STORE_VERSION, "protected": protected}),
            encoding="utf-8",
        )
        os.replace(temporary, target)
    finally:
        temporary.unlink(missing_ok=True)


def clear(root: Path) -> None:
    store_path(root).unlink(missing_ok=True)


class _Blob(ctypes.Structure):
    _fields_ = [("cbData", wintypes.DWORD), ("pbData", ctypes.POINTER(ctypes.c_ubyte))]


def _dpapi(data: bytes, *, unprotect: bool) -> bytes:
    """DPAPI（当前用户作用域）：只有本账户在本机才能解开。"""
    if sys.platform != "win32":
        raise OSError("当前系统不支持安全存储（需要 Windows）")
    crypt32 = ctypes.WinDLL("crypt32", use_last_error=True)
    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    buffer = ctypes.create_string_buffer(data or b"\x00", max(len(data), 1))
    blob_in = _Blob(len(data), ctypes.cast(buffer, ctypes.POINTER(ctypes.c_ubyte)))
    blob_out = _Blob()
    if unprotect:
        ok = crypt32.CryptUnprotectData(
            ctypes.byref(blob_in), None, None, None, None,
            _CRYPTPROTECT_UI_FORBIDDEN, ctypes.byref(blob_out),
        )
    else:
        ok = crypt32.CryptProtectData(
            ctypes.byref(blob_in), "ArkyAssistant QQBot", None, None, None,
            _CRYPTPROTECT_UI_FORBIDDEN, ctypes.byref(blob_out),
        )
    if not ok:
        raise OSError(f"Windows 加密不可用（错误码 {ctypes.get_last_error()}）")
    try:
        return ctypes.string_at(blob_out.pbData, blob_out.cbData)
    finally:
        kernel32.LocalFree(blob_out.pbData)
