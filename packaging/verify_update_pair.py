"""Exercise the frozen Windows helper with real bundles and no game process."""
from __future__ import annotations

import argparse
import ctypes
from ctypes import wintypes
from functools import partial
import hashlib
import json
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import time
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from auto_game_unified.desktop import update_install as updater  # noqa: E402
from auto_game_unified.desktop.onboarding import record_consent  # noqa: E402


def digest(path: Path) -> str:
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def close_error_dialog() -> None:
    # The only interactive modal expected in this isolated Windows job is the
    # production helper's failure notification. Acknowledge it, rather than
    # bypassing the helper's error path or terminating it before exit.
    user = ctypes.WinDLL("user32")
    user.FindWindowW.argtypes = [wintypes.LPCWSTR, wintypes.LPCWSTR]
    user.FindWindowW.restype = wintypes.HWND
    user.PostMessageW.argtypes = [wintypes.HWND, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM]
    window = user.FindWindowW("#32770", "亚卡助手更新失败")
    if window:
        user.PostMessageW(window, 0x0010, 0, 0)  # WM_CLOSE


def wait_helper(process: subprocess.Popen, work: Path) -> int:
    deadline = time.monotonic() + 420
    while time.monotonic() < deadline:
        if (work / "failure.txt").exists():
            close_error_dialog()
        status = process.poll()
        if status is not None:
            return status
        time.sleep(0.25)
    raise RuntimeError(f"frozen updater timed out: {work}")


def stop_installed_gui(root: Path) -> None:
    # Neither the public product nor the user's machine is running here.
    # Still match the exact temporary path, not all processes with this name.
    program = str(root / updater.EXE).replace("'", "''")
    subprocess.run(
        [
            "powershell", "-NoProfile", "-NonInteractive", "-Command",
            f"Get-Process ArkyAssistant -ErrorAction SilentlyContinue | "
            f"Where-Object {{ $_.Path -eq '{program}' }} | Stop-Process -Force",
        ],
        check=True,
        timeout=25,
    )


def exercise(
    base: Path, old_zip: Path, new_zip: Path, old: str, new: str, *, fail: bool,
) -> dict:
    base.mkdir()
    root = updater.unpack(old_zip, base)
    user_data = base / "用户数据"
    user_data.mkdir()
    assert record_consent(user_data)
    sentinel = user_data / "settings-sentinel.json"
    sentinel.write_text('{"configured":true}', encoding="utf-8")
    preserved = {p: p.read_bytes() for p in (sentinel, user_data / "consent.json")}
    old_identity = (root / "build_identity.json").read_bytes()
    archive_hash = digest(new_zip)
    tag, asset = f"v{new}", new_zip.name
    url = f"https://github.com/{updater.REPO}/releases/download/{tag}/{asset}"
    release = updater.release_from_payload(
        {
            "draft": False, "prerelease": False, "tag_name": tag,
            "assets": [{
                "name": asset, "browser_download_url": url, "state": "uploaded",
                "size": new_zip.stat().st_size, "digest": f"sha256:{archive_hash}",
            }],
        },
        old,
    )
    assert release is not None
    # Only substitute transport bytes; production metadata validation, streaming
    # length/hash, ZIP extraction, manifests, version checks and helper all run.
    download = updater.download
    with patch.object(
        updater, "download",
        side_effect=partial(download, opener=lambda _: new_zip.open("rb")),
    ):
        work = updater.prepare(release, old, root / updater.EXE, user_data, lambda *_: None)

    env = updater.clean_env()
    env.update(EPIC7_DATA_DIR=str(user_data), EPIC7_DISABLE_UPDATE_CHECK="1", QT_QPA_PLATFORM="offscreen")
    old_process = subprocess.Popen([str(root / updater.EXE)], cwd=root, env=env)
    helper = None
    try:
        assert old_process.poll() is None
        plan = work / "plan.json"
        metadata = json.loads(plan.read_text(encoding="utf-8"))
        metadata["pid"] = old_process.pid
        plan.write_text(json.dumps(metadata), encoding="utf-8")
        if fail:
            # The private newer frozen build exits before writing the GUI
            # receipt; both the independent probe and restored app are intact.
            env["ARKY_CI_FAIL_START"] = "1"
        helper = subprocess.Popen([str(work / updater.HELPER)], cwd=work, env=env)
        time.sleep(1)
        assert helper.poll() is None
        assert not (work / "backup").exists()
        if old_process.poll() is None:
            old_process.terminate()
            old_process.wait(timeout=30)
        else:
            raise RuntimeError("old frozen GUI exited before updater wait could be exercised")
        status = wait_helper(helper, work)

        if fail:
            assert status == 1, status
            failure = (work / "failure.txt").read_text(encoding="utf-8")
            assert "新版提前退出" in failure, failure
            assert not (work / "success.txt").exists()
            assert not (work / "backup").exists()
            updater.verify_install(root, old)
            updater.verify_install(work / "stage" / "ArkyAssistant", new)
            assert (root / "build_identity.json").read_bytes() == old_identity
            restart_env = updater.clean_env()
            restart_env.update(
                EPIC7_DATA_DIR=str(user_data), EPIC7_DISABLE_UPDATE_CHECK="1",
                QT_QPA_PLATFORM="offscreen", ARKY_UPDATE_READY=str(work / "ready-restored"),
            )
            old_restored = subprocess.Popen([str(root / updater.EXE)], cwd=root, env=restart_env)
            try:
                for _ in range(120):
                    if (work / "ready-restored").is_file():
                        break
                    assert old_restored.poll() is None
                    time.sleep(0.25)
                assert (work / "ready-restored").read_text(encoding="utf-8") == "ready"
            finally:
                if old_restored.poll() is None:
                    old_restored.terminate()
                    old_restored.wait(timeout=20)
        else:
            assert status == 0, status
            assert (work / "success.txt").read_text(encoding="utf-8").strip() == f"{old} -> {new}"
            assert any(p.read_text(encoding="utf-8") == "ready" for p in work.glob("ready-*"))
            updater.verify_install(root, new)
            updater.verify_install(work / "backup", old)
            assert (work / "backup" / "build_identity.json").read_bytes() == old_identity
        assert all(p.read_bytes() == previous for p, previous in preserved.items())
        return {
            "case": "failed_start_rollback" if fail else "startup_success",
            "old": old, "new": new, "helper_exit": status, "external_data_preserved": True,
        }
    finally:
        for process in (old_process, helper):
            if process is not None and process.poll() is None:
                # /T includes the PyInstaller onefile child if helper hung.
                subprocess.run(["taskkill", "/F", "/T", "/PID", str(process.pid)], check=False, timeout=25)
        stop_installed_gui(root)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("old_zip", type=Path)
    parser.add_argument("new_zip", type=Path)
    parser.add_argument("old")
    parser.add_argument("new")
    parser.add_argument("--evidence", required=True, type=Path)
    parser.add_argument("--published-base", action="store_true",
                        help="Download and verify the official latest release for the old version")
    parser.add_argument("--rollback-zip", type=Path,
                        help="Private fault-injected ZIP of the same new version")
    args = parser.parse_args()
    # Prevent Windows Error Reporting dialogs on intentional Qt startup failure.
    ctypes.windll.kernel32.SetErrorMode(0x0001 | 0x0002 | 0x8000)
    base = Path(tempfile.mkdtemp(prefix="arky-pair-")).resolve()
    try:
        old, old_zip = args.old, args.old_zip
        release_tag = None
        if args.published_base:
            released = updater.fetch_release("0.0.0")
            if released is None or not (
                tuple(map(int, released.version.split("."))) < tuple(map(int, args.new.split(".")))
            ):
                raise RuntimeError("The official updater-compatible release must predate the candidate")
            old, release_tag = released.version, released.tag
            old_zip = base / "official-old.zip"
            updater.download(released, old_zip, lambda *_: None)
        rollback_zip = args.rollback_zip or args.new_zip
        results = {
            "old_release_tag": release_tag,
            "old_zip_sha256": digest(old_zip),
            "new_zip_sha256": digest(args.new_zip),
            "fault_injected_zip_sha256": digest(rollback_zip),
            "cases": [
                exercise(base / "正常升级", old_zip, args.new_zip, old, args.new, fail=False),
                exercise(base / "启动失败回滚", old_zip, rollback_zip, old, args.new, fail=True),
            ],
        }
        args.evidence.write_text(json.dumps(results, indent=2), encoding="utf-8")
        print(json.dumps(results, indent=2))
    finally:
        shutil.rmtree(base, ignore_errors=True)


if __name__ == "__main__":
    main()
