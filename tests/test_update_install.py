from __future__ import annotations

import hashlib
import io
import json
from pathlib import Path
import stat
import subprocess
import sys
import time
import zipfile
from urllib.error import HTTPError

import pytest

from auto_game_unified.desktop import update_install as u


def release_payload(tag: str = "v0.1.3", *, version: str | None = None, digest_of: bytes = b"abc"):
    asset = f"ArkyAssistant-v{version or tag.removeprefix('v')}-win-x64.zip"
    return {
        "draft": False,
        "prerelease": False,
        "tag_name": tag,
        "body": "notes",
        "assets": [
            {
                "name": asset,
                "browser_download_url": f"https://github.com/{u.REPO}/releases/download/{tag}/{asset}",
                "digest": "sha256:" + hashlib.sha256(digest_of).hexdigest(),
                "size": len(digest_of),
                "state": "uploaded",
            }
        ],
    }


def test_release_and_no_downgrade():
    p = release_payload()
    rel = u.release_from_payload(p, "0.1.2")
    assert rel is not None
    assert rel.tag == "v0.1.3"
    assert rel.version == "0.1.3"
    assert u.release_from_payload(p, "0.1.3") is None  # 相同版本不提示
    assert u.release_from_payload(p, "0.1.4") is None  # 降级不提示


def test_real_dated_tag_uses_product_version_for_asset():
    """真实发行 tag 带发布工程后缀，附件名却只用产品版本（据 v0.1.2-20261201 核实）。"""
    p = release_payload("v0.1.2-20261201", version="0.1.2", digest_of=b"abc")
    rel = u.release_from_payload(p, "0.1.1")
    assert rel is not None
    assert rel.tag == "v0.1.2-20261201"
    assert rel.version == "0.1.2"
    assert rel.url == (
        "https://github.com/Kangkangnice/epic7-arky-assistant/releases/download/"
        "v0.1.2-20261201/ArkyAssistant-v0.1.2-win-x64.zip"
    )
    # 当前已是 0.1.2（重发同版本）时不提示
    assert u.release_from_payload(p, "0.1.2") is None
    assert u.release_from_payload(p, "0.1.3") is None


def test_dated_tag_rejects_asset_named_after_full_tag():
    """若附件误用完整 tag 命名（ArkyAssistant-v0.1.2-20261201-...），必须拒绝。"""
    p = release_payload("v0.1.2-20261201", version="0.1.2")
    tag = "v0.1.2-20261201"
    wrong = f"ArkyAssistant-{tag}-win-x64.zip"
    p["assets"][0]["name"] = wrong
    p["assets"][0]["browser_download_url"] = (
        f"https://github.com/{u.REPO}/releases/download/{tag}/{wrong}"
    )
    with pytest.raises(u.UpdateError):
        u.release_from_payload(p, "0.1.1")


@pytest.mark.parametrize(
    "field,value",
    [
        ("digest", None),
        ("size", 0),
        ("size", True),
        ("state", "new"),
        ("browser_download_url", "https://evil.example/zip"),
    ],
)
def test_bad_asset(field, value):
    p = release_payload()
    p["assets"][0][field] = value
    with pytest.raises(u.UpdateError):
        u.release_from_payload(p, "0.1.2")


def test_ambiguous_and_prerelease():
    p = release_payload()
    p["assets"] *= 2
    with pytest.raises(u.UpdateError):
        u.release_from_payload(p, "0.1.2")
    p["prerelease"] = True
    with pytest.raises(u.UpdateError):
        u.release_from_payload(p, "0.1.2")


@pytest.mark.parametrize(
    "url",
    [
        "http://github.com/",
        "https://github.com.evil.example/",
        "https://github.com@evil.example/",
        "https://github.com:81/",
    ],
)
def test_url_rejection(url):
    assert not u.trusted_url(url)


@pytest.mark.parametrize("data,ok", [(b"abc", True), (b"abd", False), (b"ab", False), (b"abcd", False)])
def test_download(tmp_path, data, ok):
    release = u.release_from_payload(release_payload(), "0.1.2")
    path = tmp_path / "file.zip"
    if ok:
        u.download(release, path, lambda *_: None, opener=lambda _: io.BytesIO(data))
        assert path.read_bytes() == data
    else:
        with pytest.raises(u.UpdateError):
            u.download(release, path, lambda *_: None, opener=lambda _: io.BytesIO(data))
        assert not path.exists()


def test_preexisting_download_preserved(tmp_path):
    path = tmp_path / "file.zip"
    path.write_bytes(b"personal")
    with pytest.raises(u.UpdateError):
        u.download(u.release_from_payload(release_payload(), "0.1.2"), path, lambda *_: None)
    assert path.read_bytes() == b"personal"


#: 经由 zipfile 写入时，Windows 会把名字里的 ``\`` 规范成 ``/``，反斜杠穿越用例
#: 在 zip 层面不可构造，改为直接对 ``_parts`` 断言（该防护本身跨平台生效）。
@pytest.mark.parametrize(
    "name",
    [
        "../evil",
        "ArkyAssistant/../../evil",
        "ArkyAssistant/C:/evil",
        "ArkyAssistant/x:ads",
        "ArkyAssistant/CON",
        "ArkyAssistant/dir./x",
        "Other/x",
    ],
)
def test_bad_zip_path(tmp_path, name):
    archive = tmp_path / "test.zip"
    with zipfile.ZipFile(archive, "w") as z:
        z.writestr(name, b"bad")
    with pytest.raises(u.UpdateError):
        u.unpack(archive, tmp_path / "out")
    assert not (tmp_path / "out").exists()


@pytest.mark.parametrize(
    "name",
    [
        "ArkyAssistant\\evil",
        "ArkyAssistant/dir\\x",
        "ArkyAssistant/CON",
        "ArkyAssistant/nul.txt",
        "ArkyAssistant/com1",
        "ArkyAssistant/LPT9.log",
        "ArkyAssistant/a:b",
        "ArkyAssistant/trailing ",
    ],
)
def test_parts_rejects_backslash_and_reserved(name):
    with pytest.raises(u.UpdateError):
        u._parts(name)


def test_parts_accepts_normal_name():
    assert u._parts("ArkyAssistant/_internal/base_library.zip") == (
        "ArkyAssistant",
        "_internal",
        "base_library.zip",
    )


def test_case_conflict_and_symlink(tmp_path):
    archive = tmp_path / "test.zip"
    with zipfile.ZipFile(archive, "w") as z:
        z.writestr("ArkyAssistant/dir/a", b"a")
        z.writestr("ArkyAssistant/DIR/b", b"b")
    with pytest.raises(u.UpdateError):
        u.unpack(archive, tmp_path / "out")
    with zipfile.ZipFile(archive, "w") as z:
        info = zipfile.ZipInfo("ArkyAssistant/link")
        info.create_system = 3
        info.external_attr = (stat.S_IFLNK | 0o777) << 16
        z.writestr(info, "../../secret")
    with pytest.raises(u.UpdateError):
        u.unpack(archive, tmp_path / "out")


def test_unpack_rejects_corrupt_zip(tmp_path):
    archive = tmp_path / "bad.zip"
    archive.write_bytes(b"not a zip at all")
    with pytest.raises(u.UpdateError):
        u.unpack(archive, tmp_path / "out")


def fake_install(path: Path, version: str):
    path.mkdir()
    (path / u.EXE).write_bytes(version.encode())
    (path / u.HELPER).write_bytes(b"helper")
    (path / "_internal").mkdir()
    (path / "_internal" / "test.dll").write_bytes(b"dll")
    u.write_manifest(path, version)
    return path


def test_manifest_and_personal_file(tmp_path):
    root = fake_install(tmp_path / "app", "0.1.2")
    u.verify_install(root, "0.1.2")
    with pytest.raises(u.UpdateError):
        u.verify_install(root, "0.1.3")
    (root / "my-note.txt").write_text("important", encoding="utf-8")
    with pytest.raises(u.UpdateError):
        u.verify_install(root, "0.1.2")
    assert (root / "my-note.txt").read_text(encoding="utf-8") == "important"


def test_success(tmp_path):
    root = fake_install(tmp_path / "old", "0.1.2")
    stage = fake_install(tmp_path / "new", "0.1.3")
    backup = tmp_path / "backup"
    data = tmp_path / "data"
    data.write_bytes(b"settings")
    u.transaction(root, stage, backup, validate=lambda: None, start=lambda r: u.verify_install(r, "0.1.3"))
    u.verify_install(root, "0.1.3")
    u.verify_install(backup, "0.1.2")
    assert data.read_bytes() == b"settings"


@pytest.mark.parametrize("fail_on", [1, 2, 3])
def test_rollback(tmp_path, fail_on):
    root = fake_install(tmp_path / "old", "0.1.2")
    stage = fake_install(tmp_path / "new", "0.1.3")
    backup = tmp_path / "backup"
    calls = []

    def rename(src, dst):
        calls.append(1)
        if len(calls) == fail_on and fail_on < 3:
            raise OSError("locked")
        src.rename(dst)

    def start(_):
        raise RuntimeError("new launch failed")

    with pytest.raises((RuntimeError, OSError)):
        u.transaction(root, stage, backup, validate=lambda: None, start=start, rename=rename)
    u.verify_install(root, "0.1.2")
    u.verify_install(stage, "0.1.3")
    assert not backup.exists()


def test_preflight_failure_never_moves_old(tmp_path):
    root = fake_install(tmp_path / "old", "0.1.2")
    stage = fake_install(tmp_path / "new", "0.1.3")

    def invalid():
        raise u.UpdateError("preflight")

    with pytest.raises(u.UpdateError):
        u.transaction(root, stage, tmp_path / "backup", validate=invalid, start=lambda _: None)
    u.verify_install(root, "0.1.2")
    u.verify_install(stage, "0.1.3")


def test_good_zip_roundtrip(tmp_path):
    root = fake_install(tmp_path / "app", "0.1.3")
    archive = tmp_path / "app.zip"
    with zipfile.ZipFile(archive, "w") as z:
        for file in root.rglob("*"):
            if file.is_file():
                z.write(file, "ArkyAssistant/" + file.relative_to(root).as_posix())
    extracted = u.unpack(archive, tmp_path / "out")
    u.verify_install(extracted, "0.1.3")


def test_rollback_conflict_preserves_backup_and_unrelated_files(tmp_path):
    root = fake_install(tmp_path / "old", "0.1.2")
    stage = fake_install(tmp_path / "new", "0.1.3")
    backup = tmp_path / "backup"

    def rename(src, dst):
        if src == stage:
            root.mkdir()
            (root / "personal.txt").write_text("important", encoding="utf-8")
            raise OSError("target recreated")
        src.rename(dst)

    with pytest.raises(u.UpdateError):
        u.transaction(root, stage, backup, validate=lambda: None, start=lambda _: None, rename=rename)
    u.verify_install(backup, "0.1.2")
    assert (root / "personal.txt").read_text(encoding="utf-8") == "important"


def test_rollback_move_fails_preserves_backup(tmp_path):
    root = fake_install(tmp_path / "old", "0.1.2")
    stage = fake_install(tmp_path / "new", "0.1.3")
    backup = tmp_path / "backup"

    def rename(src, dst):
        if src == root and dst == stage:
            raise OSError("new process holds files")
        src.rename(dst)

    def fail(_):
        raise RuntimeError("startup failure")

    with pytest.raises(OSError):
        u.transaction(root, stage, backup, validate=lambda: None, start=fail, rename=rename)
    u.verify_install(backup, "0.1.2")


@pytest.mark.skipif(sys.platform != "win32", reason="Windows 命名互斥量专属")
def test_update_mutex_blocks_second_process(tmp_path):
    root = tmp_path / "ArkyAssistant"
    root.mkdir()
    sentinel = tmp_path / "held.txt"
    repo_parent = Path(__file__).resolve().parents[2]
    code = (
        "import sys, time\n"
        "from pathlib import Path\n"
        "from auto_game_unified.desktop.update_install import UpdateMutex\n"
        f"m = UpdateMutex(Path(r'{root}'))\n"
        "ok = m.acquire()\n"
        f"Path(r'{sentinel}').write_text('1' if ok else '0')\n"
        "time.sleep(8)\n"
    )
    proc = subprocess.Popen([sys.executable, "-c", code], cwd=str(repo_parent))
    try:
        deadline = time.time() + 20
        while not sentinel.exists() and time.time() < deadline:
            time.sleep(0.1)
        assert sentinel.is_file(), "子进程未能取得互斥量（可能导入失败）"
        assert sentinel.read_text(encoding="utf-8") == "1"
        second = u.UpdateMutex(root)
        assert second.acquire() is False, "第二个进程本应被互斥量挡住"
        second.release()
    finally:
        proc.terminate()
        try:
            proc.wait(timeout=10)
        except subprocess.TimeoutExpired:
            proc.kill()
            proc.wait(timeout=10)
    # 子进程退出后命名互斥量销毁，应能在短暂延迟后再次取得（句柄回收是异步的）。
    deadline = time.time() + 5
    while True:
        again = u.UpdateMutex(root)
        got = again.acquire()
        again.release()
        if got or time.time() >= deadline:
            break
        time.sleep(0.1)
    assert got is True


# ---------------------------------------------------------------------------
# 国内 CNB 文件镜像：独立 HTTPS 受信任边界，仍以 GitHub 元数据校验。
# ---------------------------------------------------------------------------


def cnb_release_url(release):
    return (
        f"https://cnb.cool/{u.REPO}/-/releases/download/{release.tag}/"
        f"ArkyAssistant-v{release.version}-win-x64.zip"
    )


@pytest.mark.parametrize("tag", ["v0.1.3", "v0.1.3-20261227"])
def test_cnb_is_preferred_for_exact_github_release(tmp_path, monkeypatch, tag):
    release = u.release_from_payload(release_payload(tag, version="0.1.3"), "0.1.2")
    calls = []
    def mirror(url, **_kwargs):
        calls.append(url)
        return io.BytesIO(b"abc")
    monkeypatch.setattr(u, "_open_cnb", mirror)
    monkeypatch.setattr(u, "_open", lambda _: pytest.fail("GitHub fallback is unnecessary"))
    dest = tmp_path / "download.zip"
    u.download(release, dest, lambda *_: None)
    assert calls == [cnb_release_url(release)]
    assert dest.read_bytes() == b"abc"


@pytest.mark.parametrize("bad", [b"abd", b"ab", b"abcd", TimeoutError(), OSError("DNS failure"), HTTPError("https://cnb.cool/test", 404, "missing", {}, None)])
def test_cnb_bad_bytes_or_connection_error_fallback(tmp_path, bad):
    release = u.release_from_payload(release_payload(), "0.1.2")
    urls, progress = [], []
    def opener(url):
        urls.append(url)
        if url == cnb_release_url(release):
            if isinstance(bad, Exception):
                raise bad
            return io.BytesIO(bad)
        assert not dest.exists()
        return io.BytesIO(b"abc")
    dest = tmp_path / "download.zip"
    u.download(release, dest, lambda n, size: progress.append((n, size)), opener=opener)
    assert urls == [cnb_release_url(release), release.url]
    assert (0, 3) in progress and progress[-1] == (3, 3)
    assert dest.read_bytes() == b"abc"


def test_cnb_partial_read_timeout_restarts_from_zero(tmp_path):
    class BrokenStream(io.BytesIO):
        def read1(self, _size):
            if self.tell() == 0:
                return self.read(1)
            raise TimeoutError()
    release = u.release_from_payload(release_payload(), "0.1.2")
    dest = tmp_path / "download.zip"
    urls, progress = [], []
    def opener(url):
        urls.append(url)
        if url == cnb_release_url(release):
            return BrokenStream(b"abc")
        assert not dest.exists()
        return io.BytesIO(b"abc")
    u.download(release, dest, lambda n, size: progress.append((n, size)), opener=opener)
    assert urls == [cnb_release_url(release), release.url]
    assert progress == [(1, 3), (0, 3), (3, 3)]


def test_cnb_total_timeout_falls_back(tmp_path, monkeypatch):
    release = u.release_from_payload(release_payload(), "0.1.2")
    values = iter([0, u.CNB_TRANSFER_SECONDS])
    monkeypatch.setattr(u, "monotonic", lambda: next(values))
    urls = []
    def opener(url):
        urls.append(url)
        return io.BytesIO(b"abc")
    dest = tmp_path / "download.zip"
    u.download(release, dest, lambda *_: None, opener=opener)
    assert urls == [cnb_release_url(release), release.url]
    assert dest.read_bytes() == b"abc"


def test_both_sources_must_pass_hash(tmp_path):
    release = u.release_from_payload(release_payload(), "0.1.2")
    dest = tmp_path / "download.zip"
    urls = []
    def opener(url):
        urls.append(url)
        return io.BytesIO(b"abd")
    with pytest.raises(u.UpdateError, match="SHA256"):
        u.download(release, dest, lambda *_: None, opener=opener)
    assert urls == [cnb_release_url(release), release.url]
    assert not dest.exists()


def test_local_progress_failure_does_not_try_second_source(tmp_path):
    release = u.release_from_payload(release_payload(), "0.1.2")
    dest = tmp_path / "download.zip"
    calls = []
    def opener(url):
        calls.append(url)
        return io.BytesIO(b"abc")
    def progress(*_):
        raise OSError("local failure")
    with pytest.raises(OSError, match="local failure"):
        u.download(release, dest, progress, opener=opener)
    assert calls == [cnb_release_url(release)]
    assert not dest.exists()


@pytest.mark.parametrize("url", [
    "http://cnb.cool/file",
    "https://cnb.cool.evil.example/file",
    "https://evil.example/file",
    "https://github.com/file",
    "https://cnb.cool:81/file",
    "https://user@asset.cnb.cool/file",
])
def test_cnb_rejects_redirects_outside_pinned_hosts(url):
    from urllib.request import Request
    with pytest.raises(u.UpdateError):
        u._CnbRedirect().redirect_request(
            Request("https://cnb.cool/file"), None, 302, "found", {}, url
        )


def test_cnb_redirect_rule_does_not_widen_github_metadata_trust():
    from urllib.request import Request
    for host in ("asset.cnb.cool", "cnb.cool"):
        url = f"https://{host}/asset"
        assert not u.trusted_url(url)
        assert u._CnbRedirect().redirect_request(
            Request("https://cnb.cool/file"), None, 302, "found", {}, url
        ).full_url == url
        with pytest.raises(u.UpdateError):
            u._Redirect().redirect_request(
                Request("https://github.com/file"), None, 302, "found", {}, url
            )


def test_cnb_fallback_on_untrusted_redirect(tmp_path):
    release = u.release_from_payload(release_payload(), "0.1.2")
    from urllib.request import Request
    dest = tmp_path / "download.zip"
    calls = []
    def opener(url):
        calls.append(url)
        if url == cnb_release_url(release):
            u._CnbRedirect().redirect_request(
                Request(url), None, 302, "found", {}, "https://evil.example/zip"
            )
        return io.BytesIO(b"abc")
    u.download(release, dest, lambda *_: None, opener=opener)
    assert calls == [cnb_release_url(release), release.url]
    assert dest.read_bytes() == b"abc"


def _manifest(payload):
    return json.dumps({"schema": 1, "repository": u.REPO, "release": payload}).encode("utf-8")


def test_cnb_metadata_and_download_work_without_github(tmp_path, monkeypatch):
    calls = []
    def cnb(url, **_kwargs):
        calls.append(url)
        return io.BytesIO(_manifest(release_payload()) if url == u.CNB_MANIFEST_URL else b"abc")
    monkeypatch.setattr(u, "_open_cnb", cnb)
    monkeypatch.setattr(u, "_open", lambda _: pytest.fail("GitHub must not be required"))
    release = u.fetch_release("0.1.2")
    assert release.source == "cnb"
    u.download(release, tmp_path / "update.zip", lambda *_: None)
    assert calls == [u.CNB_MANIFEST_URL, cnb_release_url(release)]
    assert (tmp_path / "update.zip").read_bytes() == b"abc"


@pytest.mark.parametrize("invalid", [b"{}", b"not json", b'{"schema":1,"repository":"wrong"}',
                                    TimeoutError(), OSError("offline")])
def test_cnb_metadata_failure_falls_back_to_github(monkeypatch, invalid):
    calls = []
    def cnb(url, **_kwargs):
        calls.append(url)
        if isinstance(invalid, Exception):
            raise invalid
        return io.BytesIO(invalid)
    def github(url):
        calls.append(url)
        return io.BytesIO(json.dumps(release_payload()).encode("utf-8"))
    monkeypatch.setattr(u, "_open_cnb", cnb)
    monkeypatch.setattr(u, "_open", github)
    assert u.fetch_release("0.1.2").source == "github"
    assert calls == [u.CNB_MANIFEST_URL, u.API]


@pytest.mark.parametrize("field,value",[("digest",None),("size",0),("browser_download_url","https://evil.example/x")])
def test_invalid_cnb_asset_is_never_used(monkeypatch, field, value):
    p = release_payload()
    p["assets"][0][field] = value
    monkeypatch.setattr(u, "_open_cnb", lambda _, **_kwargs: io.BytesIO(_manifest(p)))
    monkeypatch.setattr(u, "_open", lambda _: io.BytesIO(json.dumps(release_payload()).encode("utf-8")))
    assert u.fetch_release("0.1.2").source == "github"


def test_cnb_same_version_does_not_downgrade_or_query_github(monkeypatch):
    monkeypatch.setattr(u, "_open_cnb", lambda _, **_kwargs: io.BytesIO(_manifest(release_payload())))
    monkeypatch.setattr(u, "_open", lambda _: pytest.fail("GitHub not required"))
    assert u.fetch_release("0.1.3") is None
    assert u.fetch_release("0.1.4") is None


def test_unsafe_release_url_cannot_generate_cnb_request(tmp_path):
    from dataclasses import replace
    release = u.release_from_payload(release_payload(), "0.1.2")
    release = replace(release, url="https://evil.example/file")
    with pytest.raises(u.UpdateError):
        u.download(release, tmp_path / "download.zip", lambda *_: None,
                   opener=lambda _: pytest.fail("invalid metadata must not download"))


def test_both_metadata_sources_fail_with_stage_and_rate_limit(monkeypatch):
    def github(_):
        raise HTTPError(u.API, 403, "rate limit exceeded", {}, None)
    def cnb(_, **_kwargs):
        raise TimeoutError()
    monkeypatch.setattr(u, "_open", github)
    monkeypatch.setattr(u, "_open_cnb", cnb)
    with pytest.raises(u.UpdateError, match="国内版本查询失败.*超时.*GitHub 版本查询失败.*403"):
        u.fetch_release("0.1.2")


@pytest.mark.parametrize("source", ["cnb", "github"])
def test_user_cancel_aborts_download_without_fallback(tmp_path, source):
    from threading import Event

    cancel = Event()
    release = u.release_from_payload(release_payload(), "0.1.2")
    dest = tmp_path / "download.zip"
    calls = []
    responses = []

    class SlowStream(io.BytesIO):
        def read1(self, _size):
            return self.read(1)

    def opener(url):
        calls.append(url)
        if source == "github" and url == cnb_release_url(release):
            raise TimeoutError()
        response = SlowStream(b"abc")
        responses.append(response)
        return response

    def progress(received, _total):
        if received:
            cancel.set()

    with pytest.raises(u.UpdateCancelled):
        u.download(release, dest, progress, opener=opener, cancel=cancel)
    expected = [cnb_release_url(release)]
    if source == "github":
        expected.append(release.url)
    assert calls == expected
    assert len(responses) == 1 and responses[0].closed
    assert not dest.exists()

    # A new attempt starts from zero, even on the same target path.
    u.download(release, dest, lambda *_: None, opener=lambda _: io.BytesIO(b"abc"), cancel=Event())
    assert dest.read_bytes() == b"abc"


def test_cancel_during_read_timeout_is_not_mirror_failure(tmp_path):
    from threading import Event

    cancel = Event()
    release = u.release_from_payload(release_payload(), "0.1.2")
    dest = tmp_path / "download.zip"
    calls = []

    class StalledStream(io.BytesIO):
        def read1(self, _size):
            cancel.set()
            raise TimeoutError()

    response = StalledStream()

    def opener(url):
        calls.append(url)
        return response

    with pytest.raises(u.UpdateCancelled):
        u.download(release, dest, lambda *_: None, opener=opener, cancel=cancel)
    assert calls == [cnb_release_url(release)]
    assert response.closed and not dest.exists()


def test_cancel_while_mirror_opener_is_blocked_does_not_start_fallback(tmp_path):
    from threading import Event

    cancel = Event()
    release = u.release_from_payload(release_payload(), "0.1.2")
    calls = []

    def opener(url):
        calls.append(url)
        cancel.set()
        raise TimeoutError()

    with pytest.raises(u.UpdateCancelled):
        u.download(release, tmp_path / "download.zip", lambda *_: None, opener=opener, cancel=cancel)
    assert calls == [cnb_release_url(release)]


def test_cancel_after_final_progress_removes_preparation_and_preserves_original(tmp_path, monkeypatch):
    from threading import Event

    root = fake_install(tmp_path / "installed", "0.1.2")
    data = tmp_path / "settings"
    data.write_bytes(b"personal")
    cancel = Event()
    release = u.release_from_payload(release_payload(), "0.1.2")

    def stream(_url, **_kwargs):
        return io.BytesIO(b"abc")

    monkeypatch.setattr(u, "_open_cnb", stream)

    def progress(received, total):
        if received == total:
            cancel.set()

    with pytest.raises(u.UpdateCancelled):
        u.prepare(release, "0.1.2", root / u.EXE, data, progress, cancel=cancel)
    assert not list(tmp_path.glob(".arky-update-*"))
    u.verify_install(root, "0.1.2")
    assert data.read_bytes() == b"personal"


def test_cancel_during_unpack_removes_partial_preparation(tmp_path, monkeypatch):
    from threading import Event

    root = fake_install(tmp_path / "installed", "0.1.2")
    new = fake_install(tmp_path / "source", "0.1.3")
    data = tmp_path / "settings"
    data.write_bytes(b"personal")
    archive = io.BytesIO()
    with zipfile.ZipFile(archive, "w") as z:
        for file in new.rglob("*"):
            if file.is_file():
                z.write(file, "ArkyAssistant/" + file.relative_to(new).as_posix())
    payload = archive.getvalue()
    release = u.release_from_payload(release_payload(digest_of=payload), "0.1.2")
    cancel = Event()
    monkeypatch.setattr(u, "_open_cnb", lambda _, **_kwargs: io.BytesIO(payload))
    real_open = zipfile.ZipFile.open

    def cancel_open(self, *args, **kwargs):
        result = real_open(self, *args, **kwargs)
        cancel.set()
        return result

    monkeypatch.setattr(zipfile.ZipFile, "open", cancel_open)
    with pytest.raises(u.UpdateCancelled):
        u.prepare(release, "0.1.2", root / u.EXE, data, lambda *_: None, cancel=cancel)
    assert not list(tmp_path.glob(".arky-update-*"))
    u.verify_install(root, "0.1.2")
    assert data.read_bytes() == b"personal"


def test_stalled_http_read_cancels_after_socket_timeout_without_fallback(tmp_path):
    import http.client
    import socket
    from threading import Event, Thread

    cancel = Event()
    reading = Event()
    release = u.release_from_payload(release_payload(), "0.1.2")
    dest = tmp_path / "download.zip"
    calls = []
    errors = []
    client, server = socket.socketpair()
    try:
        client.settimeout(0.5)
        # Real HTTPResponse, with only headers and one byte available.
        server.sendall(b"HTTP/1.1 200 OK\r\nContent-Length: 3\r\n\r\na")
        response = http.client.HTTPResponse(client)
        response.begin()
        read1 = response.read1

        def observed_read(size):
            if response.length == 2:
                reading.set()
            return read1(size)

        response.read1 = observed_read

        def opener(url):
            calls.append(url)
            return response

        def run():
            try:
                u.download(release, dest, lambda *_: None, opener=opener, cancel=cancel)
            except Exception as error:
                errors.append(error)

        worker = Thread(target=run)
        worker.start()
        assert reading.wait(2)
        cancel.set()
        worker.join(2)
        assert not worker.is_alive()
        assert len(errors) == 1 and isinstance(errors[0], u.UpdateCancelled)
        assert calls == [cnb_release_url(release)]
        assert response.closed and not dest.exists()
    finally:
        client.close()
        server.close()


def test_cancel_version_check_closes_response(monkeypatch):
    from threading import Event

    cancel = Event()

    class CancelStream(io.BytesIO):
        def read1(self, _size):
            cancel.set()
            return b"{"

    response = CancelStream()
    monkeypatch.setattr(u, "_open_cnb", lambda _, **_kwargs: response)
    monkeypatch.setattr(u, "_open", lambda _: pytest.fail("cancelled"))
    with pytest.raises(u.UpdateCancelled):
        u.fetch_release("0.1.2", cancel=cancel)
    assert response.closed


@pytest.mark.parametrize("source", ["cnb", "github"])
def test_continuously_trickling_http_data_stops_without_waiting_for_full_chunk(tmp_path, source):
    import http.client
    import socket
    from threading import Event, Thread

    payload = b"a" * (2 * 1024**2)
    release = u.release_from_payload(release_payload(digest_of=payload), "0.1.2")
    dest = tmp_path / "download.zip"
    cancel, stop, receiving = Event(), Event(), Event()
    calls, errors = [], []
    client, server = socket.socketpair()
    try:
        client.settimeout(2)
        server.sendall(f"HTTP/1.1 200 OK\r\nContent-Length: {len(payload)}\r\n\r\n".encode())
        response = http.client.HTTPResponse(client)
        response.begin()

        def trickle():
            while not stop.wait(0.03):
                server.sendall(b"a")

        sender = Thread(target=trickle)
        sender.start()

        def opener(url):
            calls.append(url)
            if source == "github" and url == cnb_release_url(release):
                raise TimeoutError()
            return response

        def progress(received, _total):
            if received >= 2:
                receiving.set()

        def run():
            try:
                u.download(release, dest, progress, opener=opener, cancel=cancel)
            except Exception as error:
                errors.append(error)

        worker = Thread(target=run)
        worker.start()
        # The connection is neither idle nor complete. A full-MiB blocking read
        # would keep waiting while data trickles in and reset its socket timeout.
        assert receiving.wait(2)
        cancel.set()
        worker.join(1)
        assert not worker.is_alive() and sender.is_alive()
        assert len(errors) == 1 and isinstance(errors[0], u.UpdateCancelled)
        expected = [cnb_release_url(release)]
        if source == "github":
            expected.append(release.url)
        assert calls == expected
        assert response.closed and not dest.exists()
    finally:
        stop.set()
        if "sender" in locals():
            sender.join(2)
        client.close()
        server.close()
        if "worker" in locals():
            worker.join(2)


def test_cancel_at_fallback_boundary_does_not_start_github(tmp_path):
    from threading import Event

    cancel = Event()
    release = u.release_from_payload(release_payload(), "0.1.2")
    dest = tmp_path / "download.zip"
    calls = []

    def opener(url):
        calls.append(url)
        raise TimeoutError()

    with pytest.raises(u.UpdateCancelled):
        u.download(release, dest, lambda *_: cancel.set(), opener=opener, cancel=cancel)
    assert calls == [cnb_release_url(release)]
    assert not dest.exists()


def test_cnb_direct_ignores_windows_proxy(monkeypatch):
    from types import SimpleNamespace
    routes = []
    class Proxy:
        def __init__(self, proxies=None):
            self.proxies = {"https": "http://127.0.0.1:7897"} if proxies is None else proxies

    def build(proxy, redirect):
        routes.append(proxy.proxies)
        return SimpleNamespace(open=lambda request, timeout: io.BytesIO(b"manifest"))

    monkeypatch.setattr(u, "ProxyHandler", Proxy)
    monkeypatch.setattr(u, "build_opener", build)
    assert u._open_cnb(u.CNB_MANIFEST_URL).read() == b"manifest"
    assert routes == [{}]


def test_cnb_connection_failure_tries_system_proxy(monkeypatch):
    from types import SimpleNamespace
    from urllib.error import URLError
    import socket
    routes = []
    class Proxy:
        def __init__(self, proxies=None):
            self.proxies = {"https": "http://127.0.0.1:7897"} if proxies is None else proxies

    def build(proxy, redirect):
        routes.append(proxy.proxies)
        def connect(request, timeout):
            if not proxy.proxies:
                raise URLError(socket.gaierror(11001, "getaddrinfo failed"))
            return io.BytesIO(b"manifest")
        return SimpleNamespace(open=connect)

    monkeypatch.setattr(u, "ProxyHandler", Proxy)
    monkeypatch.setattr(u, "build_opener", build)
    assert u._open_cnb(u.CNB_MANIFEST_URL).read() == b"manifest"
    assert routes == [{}, {"https": "http://127.0.0.1:7897"}]


def test_cnb_cancel_during_direct_connect_never_tries_proxy(monkeypatch):
    from types import SimpleNamespace
    from threading import Event
    cancel = Event()
    def build(proxy, redirect):
        assert not proxy.proxies
        def connect(request, timeout):
            cancel.set()
            raise TimeoutError()
        return SimpleNamespace(open=connect)

    monkeypatch.setattr(u, "build_opener", build)
    with pytest.raises(u.UpdateCancelled):
        u._open_cnb(u.CNB_MANIFEST_URL, cancel=cancel)


def test_metadata_errors_keep_network_reason():
    from urllib.error import URLError
    import socket
    import ssl
    assert "DNS" in u._metadata_error(URLError(socket.gaierror(11001, "getaddrinfo failed")))
    assert "超时" in u._metadata_error(URLError(TimeoutError()))
    assert "TLS" in u._metadata_error(URLError(ssl.SSLError()))
    assert "拒绝" in u._metadata_error(URLError(ConnectionRefusedError()))
