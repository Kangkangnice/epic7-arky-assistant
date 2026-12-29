"""Full-package update preparation and transactional replacement (no Qt dependency)."""

from __future__ import annotations

from dataclasses import dataclass, replace
import hashlib
from http.client import HTTPException
import json
import os
from pathlib import Path
import re
import shutil
import socket
import ssl
import stat
import sys
import tempfile
from threading import Event
from time import monotonic
from typing import Callable
from urllib.error import HTTPError, URLError
from urllib.parse import urlsplit
from urllib.request import Request, HTTPRedirectHandler, ProxyHandler, build_opener
import zipfile

REPO = "Kangkangnice/epic7-arky-assistant"
API = f"https://api.github.com/repos/{REPO}/releases/latest"
EXE = "ArkyAssistant.exe"
HELPER = "ArkyUpdater.exe"
MANIFEST = "arky-package.json"
MAX_ARCHIVE = 2 * 1024**3
MAX_UNPACKED = 8 * 1024**3
MAX_FILES = 100_000
#: ``vX.Y.Z`` 形式的**产品版本**（写进清单、会话存档、界面标题的就是这个）。
#: 更新器用它校验候选包，不用于匹配发行 tag。
TAG = re.compile(r"v(\d+)\.(\d+)\.(\d+)")
#: 发行 tag 允许在 ``vX.Y.Z`` 之后再跟一个发布工程后缀，例如 ``v0.1.2-20261201``。
#: 附件名与包内清单只用前面的产品版本 ``0.1.2`` —— 与 ``packaging/build.py`` 的
#: ``ArkyAssistant-v<产品版本>-win-x64.zip`` 一致（据真实 0.1.2 发行核实）。
RELEASE_TAG = re.compile(r"v?(\d+)\.(\d+)\.(\d+)(?:[-+][0-9A-Za-z.\-]+)?")
DIGEST = re.compile(r"sha256:([a-fA-F0-9]{64})")
HOSTS = {
    "api.github.com",
    "github.com",
    "release-assets.githubusercontent.com",
    "objects.githubusercontent.com",
}
CNB_HOSTS = {"cnb.cool", "asset.cnb.cool"}
CNB_RELEASES_PAGE = f"https://cnb.cool/{REPO}/-/releases"
CNB_MANIFEST_NAME = "arky-update-manifest.json"
CNB_MANIFEST_URL = f"{CNB_RELEASES_PAGE}/latest/download/{CNB_MANIFEST_NAME}"
CNB_TIMEOUT_SECONDS = 10
CNB_TRANSFER_SECONDS = 15 * 60
#: Windows 保留设备名（含扩展名同样保留，例如 ``CON.txt``）。``PurePath.is_reserved``
#: 在 Python 3.15 计划移除，这里用固定集合，跨 3.11/3.13/3.15 行为一致。
_RESERVED_NAMES = frozenset(
    ["CON", "PRN", "AUX", "NUL"]
    + [f"COM{i}" for i in range(1, 10)]
    + [f"LPT{i}" for i in range(1, 10)]
)


class UpdateError(RuntimeError):
    """An update cannot safely proceed."""


class UpdateCancelled(UpdateError):
    """The user stopped preparation before the update helper was started."""


def _check_cancel(cancel: Event | None) -> None:
    if cancel is not None and cancel.is_set():
        raise UpdateCancelled("用户已取消更新。")


@dataclass(frozen=True)
class Release:
    #: 真实 GitHub tag，用于拼接下载地址与界面展示，可能带发布工程后缀。
    tag: str
    #: 产品版本 ``X.Y.Z``，用于比对、候选包清单校验与更新计划。
    version: str
    notes: str
    url: str
    size: int
    sha256: str
    source: str = "github"


def _core_version(text: object) -> tuple[int, int, int] | None:
    """把 ``0.1.2`` / ``v0.1.2`` 解析成 ``(0, 1, 2)``；否则 ``None``。"""
    if not isinstance(text, str):
        return None
    match = TAG.fullmatch(text.strip() if text.startswith("v") else "v" + text.strip())
    if match is None:
        return None
    return int(match.group(1)), int(match.group(2)), int(match.group(3))


def _is_reserved(part: str) -> bool:
    stem = part.split(".", 1)[0].upper()
    return stem in _RESERVED_NAMES


def _trusted_url(url: str, hosts: set[str]) -> bool:
    try:
        u = urlsplit(url)
        return (
            u.scheme == "https"
            and u.hostname in hosts
            and u.port in (None, 443)
            and u.username is None
            and u.password is None
        )
    except ValueError:
        return False


def trusted_url(url: str) -> bool:
    return _trusted_url(url, HOSTS)


class _Redirect(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        if not trusted_url(newurl):
            raise UpdateError("更新下载跳转到非受信任地址。")
        return super().redirect_request(req, fp, code, msg, headers, newurl)


def _open(url: str, timeout: int = 15):
    if not trusted_url(url):
        raise UpdateError("更新地址不受信任。")
    open_response = build_opener(_Redirect()).open  # HTTP response, not a text file.
    return open_response(
        Request(
            url,
            headers={
                "User-Agent": "ArkyAssistant-Updater",
                "Accept": "application/vnd.github+json",
            },
        ),
        timeout=timeout,
    )


class _CnbRedirect(HTTPRedirectHandler):
    max_redirections = 5
    max_repeats = 2

    def redirect_request(self, req, fp, code, msg, headers, newurl):
        if not _trusted_url(newurl, CNB_HOSTS):
            raise UpdateError("CNB 下载跳转到非受信任地址。")
        return super().redirect_request(req, fp, code, msg, headers, newurl)


def _open_cnb(url: str, *, cancel: Event | None = None):
    if not _trusted_url(url, CNB_HOSTS):
        raise UpdateError("CNB 下载地址不受信任。")
    _check_cancel(cancel)
    request = Request(url, headers={
        "User-Agent": "ArkyAssistant-Updater",
        "Accept": "application/octet-stream",
        "Accept-Encoding": "identity",
    })
    # Domestic connections must not inherit a stale Windows/VPN proxy.
    direct = build_opener(ProxyHandler({}), _CnbRedirect()).open
    try:
        return direct(request, timeout=5)
    except HTTPError:
        raise
    except (OSError, HTTPException) as direct_error:
        _check_cancel(cancel)
        proxy = ProxyHandler()
        if not (proxy.proxies.get("https") or proxy.proxies.get("http")):
            raise
        open_response = build_opener(proxy, _CnbRedirect()).open  # HTTP response, not a text file.
        try:
            return open_response(request, timeout=CNB_TIMEOUT_SECONDS)
        except HTTPError:
            raise
        except (OSError, HTTPException) as proxy_error:
            _check_cancel(cancel)
            raise UpdateError(
                f"直连：{_metadata_error(direct_error)}；系统代理：{_metadata_error(proxy_error)}"
            ) from proxy_error


def _cnb_url(release: Release) -> str:
    # Both official sources use the same canonical release identity.
    m = RELEASE_TAG.fullmatch(release.tag)
    if m is None or ".".join(str(int(v)) for v in m.groups()) != release.version:
        raise UpdateError("发行版本无效。")
    name = f"ArkyAssistant-v{release.version}-win-x64.zip"
    if release.url != f"https://github.com/{REPO}/releases/download/{release.tag}/{name}":
        raise UpdateError("发行下载地址无效。")
    return f"{CNB_RELEASES_PAGE}/download/{release.tag}/{name}"


def release_from_payload(payload: object, current: str) -> Release | None:
    """从官方发行信息解析正式发行；不比当前新则返回 ``None``。

    只认本仓库正式发行：产品版本取自 tag 前段的 ``vX.Y.Z``（允许发布工程后缀），
    附件名必须是 ``ArkyAssistant-v<产品版本>-win-x64.zip``，且下载地址、大小、
    ``sha256:`` 摘要、``state=uploaded`` 都要对得上。缺一项即拒绝。
    """
    if (
        not isinstance(payload, dict)
        or payload.get("draft") is not False
        or payload.get("prerelease") is not False
    ):
        raise UpdateError("未获取到正式发行版本。")
    tag = payload.get("tag_name")
    match = RELEASE_TAG.fullmatch(tag) if isinstance(tag, str) else None
    old = _core_version(current)
    if match is None or old is None:
        raise UpdateError("发行版本号不符合 vX.Y.Z 格式。")
    new = int(match.group(1)), int(match.group(2)), int(match.group(3))
    if new <= old:
        return None
    version = f"{new[0]}.{new[1]}.{new[2]}"
    name = f"ArkyAssistant-v{version}-win-x64.zip"
    assets = payload.get("assets")
    if not isinstance(assets, list):
        raise UpdateError("发行附件无效。")
    matches = [a for a in assets if isinstance(a, dict) and a.get("name") == name]
    if len(matches) != 1:
        raise UpdateError("没有唯一匹配的 Windows 免安装包，请使用发行页手动下载。")
    a = matches[0]
    url = f"https://github.com/{REPO}/releases/download/{tag}/{name}"
    digest = DIGEST.fullmatch(a.get("digest", "")) if isinstance(a.get("digest"), str) else None
    size = a.get("size")
    if (
        a.get("browser_download_url") != url
        or a.get("state") != "uploaded"
        or not digest
        or type(size) is not int
        or not 0 < size <= MAX_ARCHIVE
    ):
        raise UpdateError("发行附件缺少可信下载地址、大小或 SHA256，已停止。")
    body = payload.get("body")
    return Release(
        tag=tag,
        version=version,
        notes=body[:100_000] if isinstance(body, str) else "",
        url=url,
        size=size,
        sha256=digest.group(1).lower(),
    )


def _read_release_payload(url: str, opener, *, cancel: Event | None = None,
                          limit: int = 4 * 1024**2) -> object:
    _check_cancel(cancel)
    data = bytearray()
    deadline = monotonic() + 20
    with opener(url) as response:
        read = getattr(response, "read1", response.read)
        while len(data) <= limit:
            _check_cancel(cancel)
            if monotonic() >= deadline:
                raise UpdateError("版本查询超时。")
            chunk = read(min(64 * 1024, limit + 1 - len(data)))
            _check_cancel(cancel)
            if monotonic() >= deadline:
                raise UpdateError("版本查询超时。")
            if not chunk:
                break
            data.extend(chunk)
    _check_cancel(cancel)
    if len(data) > limit:
        raise UpdateError("版本响应过大。")
    return json.loads(data)


def _metadata_error(error: BaseException) -> str:
    if isinstance(error, HTTPError):
        if error.code in (403, 429):
            return f"HTTP {error.code}（访问被限制或限流）"
        return f"HTTP {error.code}"
    if isinstance(error, URLError) and isinstance(error.reason, BaseException):
        return _metadata_error(error.reason)
    if isinstance(error, socket.gaierror):
        return "DNS 域名解析失败"
    if isinstance(error, TimeoutError):
        return "连接或读取超时"
    if isinstance(error, ssl.SSLError):
        return "TLS 安全连接失败"
    if isinstance(error, ConnectionRefusedError):
        return "连接被拒绝"
    if isinstance(error, ConnectionResetError):
        return "连接被重置"
    if isinstance(error, UpdateError):
        return str(error)
    if isinstance(error, ValueError):
        return "版本清单格式错误"
    return "网络连接失败"


def _mirror_release(*, cancel: Event | None = None) -> Release:
    record = _read_release_payload(
        CNB_MANIFEST_URL, lambda url: _open_cnb(url, cancel=cancel), cancel=cancel, limit=1024 * 1024,
    )
    if (not isinstance(record, dict) or type(record.get("schema")) is not int
            or record["schema"] != 1 or record.get("repository") != REPO):
        raise UpdateError("国内版本清单无效。")
    release = release_from_payload(record.get("release"), "0.0.0")
    if release is None:
        raise UpdateError("国内版本清单没有有效正式版本。")
    return replace(release, source="cnb")


def discover_release(*, cancel: Event | None = None) -> Release:
    """查询自己的公开 CNB 正式发行；缺失、网络失败或格式异常则尝试 GitHub。"""
    try:
        return _mirror_release(cancel=cancel)
    except UpdateCancelled:
        raise
    except (OSError, HTTPException, UpdateError, ValueError) as mirror_error:
        _check_cancel(cancel)
        try:
            payload = _read_release_payload(API, _open, cancel=cancel)
            release = release_from_payload(payload, "0.0.0")
            if release is None:
                raise UpdateError("GitHub 没有有效正式版本。")
            return release
        except UpdateCancelled:
            raise
        except (OSError, HTTPException, UpdateError, ValueError) as github_error:
            _check_cancel(cancel)
            raise UpdateError(
                f"国内版本查询失败：{_metadata_error(mirror_error)}；"
                f"GitHub 版本查询失败：{_metadata_error(github_error)}。"
            ) from github_error


def fetch_release(current: str, *, cancel: Event | None = None) -> Release | None:
    old = _core_version(current)
    if old is None:
        raise UpdateError("当前版本号无效。")
    release = discover_release(cancel=cancel)
    new = _core_version(release.version)
    return release if new is not None and new > old else None


class _SourceFailure(UpdateError):
    """A transfer source failed; local file/progress errors are not retryable here."""


def _download_source(
    release: Release,
    dest: Path,
    progress: Callable[[int, int], None],
    *,
    url: str,
    opener,
    deadline: float | None = None,
    cancel: Event | None = None,
) -> None:
    digest = hashlib.sha256()
    received = 0
    created = False
    try:
        _check_cancel(cancel)
        try:
            response = opener(url)
        except UpdateCancelled:
            raise
        except (OSError, HTTPException, UpdateError) as error:
            _check_cancel(cancel)
            raise _SourceFailure("无法连接更新下载源。") from error
        with response, dest.open("xb") as out:
            created = True
            # A read1 returns after one buffered read rather than waiting for
            # the full chunk, allowing cancellation between incoming data.
            read = getattr(response, "read1", response.read)
            while True:
                _check_cancel(cancel)
                if deadline is not None and monotonic() >= deadline:
                    raise _SourceFailure("CNB 下载超时。")
                try:
                    chunk = read(1024**2)
                except UpdateCancelled:
                    raise
                except (OSError, HTTPException, UpdateError) as error:
                    _check_cancel(cancel)
                    raise _SourceFailure("更新下载中断。") from error
                _check_cancel(cancel)
                if deadline is not None and monotonic() >= deadline:
                    raise _SourceFailure("CNB 下载超时。")
                if not chunk:
                    break
                received += len(chunk)
                if received > release.size:
                    raise _SourceFailure("下载大小超过发行记录。")
                digest.update(chunk)
                out.write(chunk)
                progress(received, release.size)
        _check_cancel(cancel)
        if received != release.size or digest.hexdigest() != release.sha256:
            raise _SourceFailure("更新包大小或 SHA256 不匹配。")
    except BaseException:
        if created:
            dest.unlink(missing_ok=True)
        raise


def download(
    release: Release, dest: Path, progress: Callable[[int, int], None], *,
    opener=None, cancel: Event | None = None,
) -> None:
    """CNB first, GitHub fallback only on source failure; user cancellation never retries."""
    _check_cancel(cancel)
    if dest.exists():
        raise UpdateError("下载目标已存在。")
    mirror_url = _cnb_url(release)
    try:
        _download_source(
            release, dest, progress, url=mirror_url,
            opener=opener or (lambda url: _open_cnb(url, cancel=cancel)),
            deadline=monotonic() + CNB_TRANSFER_SECONDS,
            cancel=cancel,
        )
    except _SourceFailure:
        _check_cancel(cancel)
        progress(0, release.size)
        _download_source(
            release, dest, progress, url=release.url, opener=opener or _open, cancel=cancel,
        )


def _parts(name: str) -> tuple[str, ...]:
    if "\\" in name or name.startswith("/"):
        raise UpdateError("更新包包含非法路径。")
    parts = tuple(name.rstrip("/").split("/"))
    if any(
        not p
        or p in (".", "..")
        or p.endswith((" ", "."))
        or any(ord(c) < 32 or c in '<>:"|?*' for c in p)
        or _is_reserved(p)
        for p in parts
    ):
        raise UpdateError("更新包包含非法 Windows 文件名。")
    return parts


def unpack(archive: Path, destination: Path, *, cancel: Event | None = None) -> Path:
    """Only extract the one expected top-level directory; reject aliases and links."""
    _check_cancel(cancel)
    try:
        with zipfile.ZipFile(archive) as z:
            infos = z.infolist()
            if len(infos) > MAX_FILES or sum(i.file_size for i in infos) > MAX_UNPACKED:
                raise UpdateError("更新包解压体积超过限制。")
            seen: set[tuple[str, ...]] = set()
            kinds: dict[tuple[str, ...], bool] = {}
            spellings: dict[tuple[str, ...], tuple[str, ...]] = {}
            entries = []
            for info in infos:
                _check_cancel(cancel)
                p = _parts(info.filename)
                kind = stat.S_IFMT(info.external_attr >> 16)
                if p[0] != "ArkyAssistant" or kind not in (0, stat.S_IFREG, stat.S_IFDIR) or info.flag_bits & 1:
                    raise UpdateError("更新包目录、文件类型或加密方式不受支持。")
                folded = tuple(s.casefold() for s in p)
                if folded in seen:
                    raise UpdateError("更新包包含重复路径。")
                seen.add(folded)
                for i in range(1, len(p) + 1):
                    key, spelling = folded[:i], p[:i]
                    if spellings.setdefault(key, spelling) != spelling:
                        raise UpdateError("更新包包含大小写路径冲突。")
                kinds[folded] = info.is_dir()
                entries.append((info, p))
            for _, p in entries:
                _check_cancel(cancel)
                f = tuple(s.casefold() for s in p)
                if any(kinds.get(f[:i]) is False for i in range(1, len(f))):
                    raise UpdateError("更新包文件与目录冲突。")
            # 中央目录的 file_size 只是声明值。按真实写出字节再封一次总量顶，
            # 避免异常压缩把磁盘撑爆。
            total_written = 0
            open_member = z.open  # ZIP members are always binary streams.
            for info, p in entries:
                _check_cancel(cancel)
                target = destination.joinpath(*p)
                if info.is_dir():
                    target.mkdir(parents=True, exist_ok=True)
                    continue
                target.parent.mkdir(parents=True, exist_ok=True)
                with open_member(info) as source, target.open("xb") as out:
                    while chunk := source.read(1024**2):
                        _check_cancel(cancel)
                        total_written += len(chunk)
                        if total_written > MAX_UNPACKED:
                            raise UpdateError("更新包解压体积超过限制。")
                        out.write(chunk)
    except zipfile.BadZipFile as error:
        raise UpdateError("更新包不是有效的 ZIP 文件。") from error
    _check_cancel(cancel)
    return destination / "ArkyAssistant"


def _reparse(path: Path) -> bool:
    s = path.lstat()
    return stat.S_ISLNK(s.st_mode) or bool(getattr(s, "st_file_attributes", 0) & 0x400)


def inventory(root: Path) -> list[str]:
    if not root.is_dir() or _reparse(root):
        raise UpdateError("程序目录不是普通目录。")
    result = []
    for base, dirs, files in os.walk(root, followlinks=False):
        for name in dirs + files:
            path = Path(base) / name
            if _reparse(path):
                raise UpdateError("程序目录包含链接或重解析点。")
            if path.is_file() and path != root / MANIFEST:
                result.append(path.relative_to(root).as_posix())
    return sorted(result)


def write_manifest(root: Path, version: str) -> None:
    names = inventory(root)
    if EXE not in names or HELPER not in names:
        raise UpdateError("打包产物缺少主程序或更新器。")
    (root / MANIFEST).write_text(
        json.dumps({"schema": 1, "version": version, "files": names}, ensure_ascii=False),
        encoding="utf-8",
    )


def verify_install(root: Path, version: str) -> None:
    if not root.is_dir() or _reparse(root):
        raise UpdateError("程序目录不受支持。")
    manifest = root / MANIFEST
    if not manifest.is_file() or _reparse(manifest) or manifest.stat().st_size > 16 * 1024**2:
        raise UpdateError("当前目录没有更新清单，请手动解压官方新版。")
    data = json.loads(manifest.read_text(encoding="utf-8"))
    actual = inventory(root)
    if (
        not isinstance(data, dict)
        or data.get("schema") != 1
        or data.get("version") != version
        or data.get("files") != actual
        or EXE not in actual
        or HELPER not in actual
        or not (root / "_internal").is_dir()
    ):
        raise UpdateError("程序目录包含未知文件、缺失文件或版本不符；请手动升级。")
    # Unknown empty directories also prevent replacing a mixed-use directory.
    expected_dirs = {p for name in actual for p in Path(name).parents if p != Path(".")}
    if any(p.relative_to(root) not in expected_dirs for p in root.rglob("*") if p.is_dir()):
        raise UpdateError("程序目录包含未登记的目录。")


def clean_env() -> dict[str, str]:
    env = os.environ.copy()
    env.pop("ARKY_UPDATE_READY", None)
    env["PYINSTALLER_RESET_ENVIRONMENT"] = "1"
    return env


# ---------------------------------------------------------------------------
# 跨进程互斥：防止两个实例并发替换同一个安装目录。
#
# 两个独立的 ArkyUpdater 同时通过「等旧进程退出」，然后各自把程序目录改名为备份、
# 再把候选目录改名为程序目录 —— 会互相踩踏。用按目标根路径哈希命名的 Windows
# 命名互斥量，把「替换这段不可逆操作」串行化：第二个更新器拿不到就直接退出，
# 既不碰旧版也不重启（交给持锁的那个实例完成）。
# ---------------------------------------------------------------------------

if sys.platform == "win32":  # pragma: no cover - 仅在 Windows 上编译
    import ctypes
    from ctypes import wintypes

    _kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    _kernel32.CreateMutexW.argtypes = [wintypes.LPVOID, wintypes.BOOL, wintypes.LPCWSTR]
    _kernel32.CreateMutexW.restype = wintypes.HANDLE
    _kernel32.CloseHandle.argtypes = [wintypes.HANDLE]
    _kernel32.CloseHandle.restype = wintypes.BOOL
    _ERROR_ALREADY_EXISTS = 183
else:  # pragma: no cover
    _kernel32 = None
    _ERROR_ALREADY_EXISTS = 183


class UpdateMutex:
    """按目标安装根路径命名的跨进程互斥量（Windows）；其他平台退化为进程内占位。"""

    def __init__(self, root: Path) -> None:
        key = str(root.resolve()).casefold().encode("utf-8", "replace")
        self._name = "Local\\ArkyAssistantUpdate-" + hashlib.sha256(key).hexdigest()[:32]
        self._handle = None
        self._fallback_held = False

    def acquire(self) -> bool:
        if _kernel32 is None:
            # 非 Windows 不做跨进程保证（产品只发 Windows x64）。进程内自行使用即可。
            self._fallback_held = True
            return True
        handle = _kernel32.CreateMutexW(None, False, self._name)
        if not handle:
            raise UpdateError("无法创建更新互斥量。")
        if ctypes.get_last_error() == _ERROR_ALREADY_EXISTS:
            _kernel32.CloseHandle(handle)
            return False
        self._handle = handle
        return True

    def release(self) -> None:
        if self._handle is not None:
            _kernel32.CloseHandle(self._handle)
            self._handle = None
        self._fallback_held = False

    def __enter__(self) -> "UpdateMutex":
        return self

    def __exit__(self, *_exc) -> None:
        self.release()


def prepare(
    release: Release,
    current: str,
    executable: Path,
    data: Path,
    progress: Callable[[int, int], None],
    *,
    cancel: Event | None = None,
) -> Path:
    _check_cancel(cancel)
    root = executable.absolute().parent
    if executable.name != EXE or root == root.parent or root.resolve() != root:
        raise UpdateError("当前程序目录不适合自动替换。")
    if data.resolve().is_relative_to(root.resolve()):
        raise UpdateError("用户数据位于程序目录内，不能自动更新。")
    verify_install(root, current)
    _check_cancel(cancel)
    work = Path(tempfile.mkdtemp(prefix=".arky-update-", dir=root.parent))
    try:
        archive = work / "download.zip"
        download(release, archive, progress, cancel=cancel)
        candidate = unpack(archive, work / "stage", cancel=cancel)
        _check_cancel(cancel)
        verify_install(candidate, release.version)
        _check_cancel(cancel)
        archive.unlink()
        # 用当前已安装（已被本机信任、已跑过）的更新器执行替换；新包里的更新器
        # 会在这次安装完成后随新目录就位，下次生效。
        shutil.copy2(root / HELPER, work / HELPER)
        plan = {
            "target": root.name,
            "current": current,
            "latest": release.version,
            "tag": release.tag,
            "pid": os.getpid(),
        }
        (work / "plan.json").write_text(json.dumps(plan), encoding="utf-8")
        _check_cancel(cancel)
        return work
    except UpdateCancelled:
        # The worker owns all temporary files until cancellation has completed.
        # Report cleanup problems instead of claiming they were deleted.
        shutil.rmtree(work)
        raise
    except BaseException:
        shutil.rmtree(work, ignore_errors=True)
        raise


def transaction(
    root: Path,
    candidate: Path,
    backup: Path,
    *,
    validate: Callable[[], None],
    start: Callable[[Path], None],
    rename: Callable[[Path, Path], None] = os.rename,
) -> None:
    """Keep the old directory until the replacement passes startup acknowledgement."""
    if backup.exists():
        raise UpdateError("备份路径已存在。")
    validate()
    rename(root, backup)
    installed = False
    try:
        rename(candidate, root)
        installed = True
        start(root)
    except BaseException:
        # A failed second rename may mean an unrelated process recreated root.
        # Never move a directory we did not install, and never overwrite a backup.
        if installed:
            rename(root, candidate)
        if root.exists():
            raise UpdateError("目标目录被其他程序占用；旧版备份已保留。") from None
        rename(backup, root)
        raise
