"""启动时尽力查询正式发行，仅提示，不下载、不静默更新。成功间隔24小时，失败间隔6小时。"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timedelta
import json
import os
from pathlib import Path
import re
from typing import Callable, Mapping
from auto_game_unified.desktop.update_install import CNB_RELEASES_PAGE, discover_release

#: 用户点「查看」时打开的页面（比 API 地址更适合给人看）。
RELEASES_PAGE = "https://github.com/Kangkangnice/epic7-arky-assistant/releases/latest"

DISABLE_ENV = "EPIC7_DISABLE_UPDATE_CHECK"
STATE_FILENAME = "update_check.json"

#: 查到之后隔多久再查 / 查失败之后隔多久再试。
SUCCESS_INTERVAL = timedelta(hours=24)
FAILURE_INTERVAL = timedelta(hours=6)

#: 大小写都认：标签写成 `V0.2.0` 的仓库不少，为这点差异放弃整次比较不划算。
_VERSION_PATTERN = re.compile(r"^v?(\d+(?:\.\d+)*)(?:[-+](.+))?$", re.IGNORECASE)


@dataclass(frozen=True)
class UpdateInfo:
    """「有新版可用」。只带信息，不带任何可执行动作。"""

    current: str
    latest: str
    url: str


def parse_version(text: str) -> tuple[tuple[int, ...], str] | None:
    """`v0.2.0` → `((0, 2, 0), "")`；`0.1.0-dev` → `((0, 1, 0), "dev")`。

    解析不了返回 `None` —— 调用方当作「不比较」。
    """
    if not isinstance(text, str):
        return None
    match = _VERSION_PATTERN.match(text.strip())
    if match is None:
        return None
    numbers = tuple(int(part) for part in match.group(1).split("."))
    return numbers, (match.group(2) or "")


def is_newer(current: str, latest: str) -> bool:
    """`latest` 是不是比 `current` 新。任何一边解析不了都返回 `False`。"""
    parsed_current = parse_version(current)
    parsed_latest = parse_version(latest)
    if parsed_current is None or parsed_latest is None:
        return False
    current_numbers, current_suffix = parsed_current
    latest_numbers, latest_suffix = parsed_latest
    if current_numbers != latest_numbers:
        return latest_numbers > current_numbers
    # 数字段一样：只有「从预发布升到正式版」算新（0.1.0-dev → 0.1.0）。
    return bool(current_suffix) and not latest_suffix


def fetch_latest_release() -> tuple[str, str] | None:
    """启动提醒与手动检查共用国内优先的正式发行查询；失败不影响启动。"""
    try:
        release = discover_release()
    except Exception:  # noqa: BLE001
        return None
    page = (f"{CNB_RELEASES_PAGE}/tag/{release.tag}" if release.source == "cnb"
            else f"https://github.com/Kangkangnice/epic7-arky-assistant/releases/tag/{release.tag}")
    return release.tag, page


def state_path(data_root: Path) -> Path:
    return data_root / STATE_FILENAME


def _read_state(data_root: Path) -> dict:
    try:
        payload = json.loads(state_path(data_root).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    return payload if isinstance(payload, dict) else {}


def _write_state(data_root: Path, payload: Mapping[str, object]) -> None:
    """写失败就算了 —— 版本检查是锦上添花，不该因为写不进文件而报错。"""
    path = state_path(data_root)
    temp = path.with_name(path.name + ".tmp")
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        temp.write_text(
            json.dumps(dict(payload), ensure_ascii=False, indent=2), encoding="utf-8"
        )
        os.replace(temp, path)
    except OSError:
        try:
            temp.unlink(missing_ok=True)
        except OSError:
            pass


def _last_checked(state: Mapping[str, object]) -> datetime | None:
    raw = state.get("checked_at")
    if not isinstance(raw, str):
        return None
    try:
        return datetime.fromisoformat(raw)
    except ValueError:
        return None


def due_for_check(
    state: Mapping[str, object],
    now: datetime,
) -> bool:
    """这次启动该不该问一次。上次是成功还是失败，决定等 24 小时还是 6 小时。"""
    last = _last_checked(state)
    if last is None:
        return True
    interval = SUCCESS_INTERVAL if state.get("outcome") == "ok" else FAILURE_INTERVAL
    return now - last >= interval


def check_for_update(
    current_version: str,
    data_root: Path,
    *,
    fetch: Callable[[], tuple[str, str] | None] = fetch_latest_release,
    now: Callable[[], datetime] = datetime.now,
    environ: Mapping[str, str] | None = None,
) -> UpdateInfo | None:
    """该查就查一次；有更新返回 `UpdateInfo`，否则 `None`。

    **不抛异常**：这条路径在启动时跑，任何意外都只意味着「这次不提示」。
    """
    env = os.environ if environ is None else environ
    if env.get(DISABLE_ENV, "").strip() not in ("", "0", "false", "False"):
        return None

    moment = now()
    state = _read_state(data_root)
    if not due_for_check(state, moment):
        tag = state.get("latest")
        if state.get("outcome") == "ok" and isinstance(tag, str) and is_newer(current_version, tag):
            page = state.get("url")
            valid = page in (RELEASES_PAGE, f"{CNB_RELEASES_PAGE}/tag/{tag}",
                             f"https://github.com/Kangkangnice/epic7-arky-assistant/releases/tag/{tag}")
            return UpdateInfo(current_version, tag, page if valid and isinstance(page, str) else RELEASES_PAGE)
        return None

    release = fetch()
    record: dict[str, object] = {"checked_at": moment.isoformat(timespec="seconds")}
    if release is None:
        record["outcome"] = "failed"
        _write_state(data_root, record)
        return None

    tag, url = release
    record.update({"outcome": "ok", "latest": tag, "url": url})
    _write_state(data_root, record)

    if not is_newer(current_version, tag):
        return None
    return UpdateInfo(current=current_version, latest=tag, url=url)


__all__ = [
    "DISABLE_ENV",
    "RELEASES_PAGE",
    "UpdateInfo",
    "check_for_update",
    "due_for_check",
    "fetch_latest_release",
    "is_newer",
    "parse_version",
    "state_path",
]
