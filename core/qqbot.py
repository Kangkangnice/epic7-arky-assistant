import json
import os
import re
import socket
import time
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from typing import Any
from urllib.error import HTTPError
from urllib.parse import urlsplit
from urllib.request import Request, urlopen


# 官方 QQ 机器人平台地址（固定，不随部署变化）。
TOKEN_URL = "https://bots.qq.com/app/getAppAccessToken"
DEFAULT_API_BASE = "https://api.sgroup.qq.com"
APP_ID_ENV = "EPIC7_QQBOT_APP_ID"
CLIENT_SECRET_ENV = "EPIC7_QQBOT_CLIENT_SECRET"
USER_OPENID_ENV = "EPIC7_QQBOT_USER_OPENID"
BASE_URL_ENV = "EPIC7_QQBOT_BASE_URL"
SEND_C2C_PATH = "/v2/users/{user_openid}/messages"

# 8 秒而不是 5 秒：失败现场显示收尾时常碰上网络抖动，过短的超时会把「慢」误判成「断」。
REQUEST_TIMEOUT_SECONDS = 8.0
RETRY_DELAY_SECONDS = 1.2
_MAX_ATTEMPTS = 2
_ERROR_BODY_LIMIT = 300

# 官方响应体/异常文本里若回显凭证，落日志前就地抹掉（诊断包导出共用同一规则）。
_SECRET_PATTERNS = (
    re.compile(r'(access_token"?\s*[:=]\s*"?)[^"&,\s}]+'),
    re.compile(r"(QQBot\s+)\S+"),
    re.compile(r"(Bearer\s+)\S+"),
)


def redact_secrets(text: str) -> str:
    redacted = text
    for pattern in _SECRET_PATTERNS:
        redacted = pattern.sub(lambda match: f"{match.group(1)}%REDACTED%", redacted)
    return redacted


@dataclass(frozen=True)
class _PostResult:
    payload: Any
    error: str | None
    retryable: bool
    # 只有能确认「请求没发出去」的连接级失败才允许重发，避免重复推送。
    not_delivered: bool = False


def _host(url: str) -> str:
    try:
        return urlsplit(url).hostname or "接口"
    except ValueError:
        return "接口"


def _failure_text(error: BaseException) -> str:
    reason = getattr(error, "reason", None)
    if reason is None:
        return type(error).__name__
    return f"{type(error).__name__}（{reason}）"


def _not_delivered(error: BaseException) -> bool:
    reason = getattr(error, "reason", error)
    return isinstance(reason, (socket.gaierror, ConnectionRefusedError))


def _post_json(
    request: Request,
    *,
    opener: Callable[..., Any],
    timeout: float,
) -> _PostResult:
    """POST 并解析 JSON。

    错误文本只写异常类型/原因、状态码与响应体摘要 —— URL 里的 openid、
    请求头里的 token、响应里的 access_token 都不落日志。
    """
    try:
        with opener(request, timeout=timeout) as response:
            return _PostResult(json.loads(response.read().decode("utf-8")), None, False)
    except HTTPError as error:
        body = ""
        try:
            body = error.read(_ERROR_BODY_LIMIT).decode("utf-8", "replace")
        except Exception:  # noqa: BLE001 —— 读不到响应体时只丢细节，不影响结论
            body = ""
        compact = " ".join(redact_secrets(body).split())
        text = f"HTTP {error.code}" + (f"：{compact}" if compact else "")
        # 4xx 是配置/权限问题，重发没有意义；5xx 才值得再试。
        return _PostResult(None, text, error.code >= 500)
    except json.JSONDecodeError:
        return _PostResult(None, "返回格式异常（不是 JSON）", False)
    except (OSError, UnicodeError) as error:
        return _PostResult(None, _failure_text(error), True, _not_delivered(error))


def get_access_token(
    app_id: str,
    client_secret: str,
    *,
    opener: Callable[..., Any] = urlopen,
    output: Callable[[str], None] = print,
    sleep: Callable[[float], None] = time.sleep,
) -> str | None:
    """用 AppID/AppSecret 换 access_token。拿不到就返回 None（旁路边走边报错）。"""
    body = json.dumps(
        {"appId": app_id, "clientSecret": client_secret}, ensure_ascii=False
    ).encode("utf-8")
    request = Request(
        TOKEN_URL,
        data=body,
        headers={"Content-Type": "application/json; charset=utf-8"},
        method="POST",
    )
    result = _PostResult(None, "未发起请求", False)
    for attempt in range(1, _MAX_ATTEMPTS + 1):
        result = _post_json(request, opener=opener, timeout=REQUEST_TIMEOUT_SECONDS)
        if result.payload is not None:
            break
        if not result.retryable or attempt == _MAX_ATTEMPTS:
            output(f"QQ 通知失败：获取 token 时 {result.error}")
            return None
        # token 换取是幂等的，抖一下就重来，别让一次抖动丢掉整条通知。
        sleep(RETRY_DELAY_SECONDS)

    payload = result.payload
    if not isinstance(payload, dict):
        output("QQ 通知失败：获取 token 返回格式异常")
        return None
    # 官方接口即便失败也返回 HTTP 200，错误码放在响应体的 code 字段里。
    token = payload.get("access_token")
    if not token:
        code = payload.get("code")
        message = redact_secrets(str(payload.get("message")))
        output(f"QQ 通知失败：获取 token 失败 code={code!r} message={message!r}")
        return None
    return str(token)


def send_qqbot_c2c(
    title: str,
    content: str,
    *,
    environ: Mapping[str, str] | None = None,
    opener: Callable[..., Any] = urlopen,
    output: Callable[[str], None] = print,
    sleep: Callable[[float], None] = time.sleep,
) -> bool:
    """把一条通知私聊发给配置好的 QQ 用户（官方 API 的 C2C 主动消息）。

    没配 AppID/Secret/对方 openid 就当成「这条路没启用」：只打一行提示、不发请求。
    通知是旁路，配没配都不该让主流程出动静、也不改退出码。
    """
    environment = os.environ if environ is None else environ
    app_id = environment.get(APP_ID_ENV, "").strip()
    client_secret = environment.get(CLIENT_SECRET_ENV, "").strip()
    user_openid = environment.get(USER_OPENID_ENV, "").strip()
    if not (app_id and client_secret and user_openid):
        output(
            "QQ 通知未启用：未配置 "
            f"{APP_ID_ENV} / {CLIENT_SECRET_ENV} / {USER_OPENID_ENV}"
        )
        return False

    token = get_access_token(
        app_id, client_secret, opener=opener, output=output, sleep=sleep
    )
    if token is None:
        return False

    base = environment.get(BASE_URL_ENV, "").strip() or DEFAULT_API_BASE
    url = f"{base.rstrip('/')}{SEND_C2C_PATH.format(user_openid=user_openid)}"
    # 标题没有独立字段，并进正文首行；官方接口用 QQBot 前缀（不是 Bearer）。
    body = json.dumps(
        {"msg_type": 0, "content": f"{title}\n{content}"},
        ensure_ascii=False,
    ).encode("utf-8")
    request = Request(
        url,
        data=body,
        headers={
            "Content-Type": "application/json; charset=utf-8",
            "Authorization": f"QQBot {token}",
        },
        method="POST",
    )
    result = _PostResult(None, "未发起请求", False)
    for attempt in range(1, _MAX_ATTEMPTS + 1):
        result = _post_json(request, opener=opener, timeout=REQUEST_TIMEOUT_SECONDS)
        if result.payload is not None:
            break
        # 消息不是幂等的：只有 DNS 失败/连接被拒这种「确定没发出去」才补发一次，
        # 超时或读响应失败都不重试 —— 宁可丢一条，不推两条。
        if not result.not_delivered or attempt == _MAX_ATTEMPTS:
            output(f"QQ 通知失败：连接 {_host(base)} 发送时 {result.error}")
            return False
        sleep(RETRY_DELAY_SECONDS)

    payload = result.payload
    if not isinstance(payload, dict):
        output("QQ 通知失败：发送返回格式异常")
        return False
    # 同 token 接口：失败也是 HTTP 200 + code 字段。有 id 才算真的发出去了。
    code = payload.get("code")
    if code is not None and code != 0:
        message = redact_secrets(str(payload.get("message")))
        output(f"QQ 通知失败：code={code!r} message={message!r}")
        return False
    return True
