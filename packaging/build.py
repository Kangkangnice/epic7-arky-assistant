"""一条命令出免安装版：PyInstaller -> 冒烟自检 -> 打 ZIP -> 记 SHA256。

用法（在仓库目录执行）::

    python packaging/build.py               # 全流程（只出免安装版）
    python packaging/build.py --installer   # 额外再编一个 Inno Setup 安装包
    python packaging/build.py --skip-smoke  # 只打包，不跑自检（调试打包问题时用）
    python packaging/build.py --no-build    # 复用已有 dist，只重打 ZIP

产物都在 ``packaging/dist/``：

    ArkyAssistant/                                  目录版（双击里面的 exe 即用）
    ArkyAssistant-v<版本>-win-x64.zip               Windows x64 免安装包（唯一发行附件）
    SHA256SUMS.txt                                  本地校验用；不再随 Release 上传（GitHub 自带摘要）

每次构建成功后只保留最新一份 ZIP（和安装包）；上一次的版本会被清掉。
这样 dist 里始终只有一个 ZIP，``verify_release.py`` 按缺省规则就能找到它。

## 发行形式

正式发行仅使用 Windows x64 免安装 ZIP，解压后运行 EXE。
Inno Setup 安装包仅在显式 --installer 时构建，非默认发行附件。

## 为什么冒烟要跑 ``--self-check`` 而不是「启动 GUI 看它有没有崩」

窗口起不起来没法自动判定，而自检覆盖了真正会坏的四件事 ——
运行产物目录能不能写、模板在不在、当前可用路线与后端的模板能不能加载、
OCR 引擎（RapidOCR 的 config.yaml 与模型）能不能真的建起来。
另有一条 ``check_pruned_binaries`` 守着「spec 里剔掉的 videoio ffmpeg 真的没进产物」
（那两个 DLL 原始 51.9 MB，是免安装版从 88 MB 降到 63 MB 的全部来源）。
"""

from __future__ import annotations

import argparse
import hashlib
from importlib.metadata import distribution
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import tempfile
import zipfile

PACKAGING = Path(__file__).resolve().parent
REPO = PACKAGING.parent
APP_NAME = "ArkyAssistant"
SPEC = PACKAGING / "epic7_auto_assistant.spec"
INSTALLER = PACKAGING / "installer.iss"
DIST = PACKAGING / "dist"
BUILD = PACKAGING / "build"


def product_version() -> str:
    """从 catalog 里读版本号 —— 版本只有一个来源，不在打包脚本里再写一份。"""
    text = (REPO / "desktop" / "catalog.py").read_text(encoding="utf-8")
    match = re.search(r'^PRODUCT_VERSION\s*=\s*"([^"]+)"', text, re.MULTILINE)
    if match is None:
        raise SystemExit("desktop/catalog.py 里找不到 PRODUCT_VERSION")
    return match.group(1)


def run_pyinstaller() -> Path:
    for path in (DIST / APP_NAME, BUILD):
        if path.exists():
            shutil.rmtree(path)
    command = [
        sys.executable,
        "-m",
        "PyInstaller",
        "--noconfirm",
        "--clean",
        "--distpath",
        str(DIST),
        "--workpath",
        str(BUILD),
        str(SPEC),
    ]
    print("[build] " + " ".join(command), flush=True)
    subprocess.run(command, cwd=REPO, check=True)

    exe = DIST / APP_NAME / f"{APP_NAME}.exe"
    if not exe.is_file():
        raise SystemExit(f"打包结束但找不到 exe：{exe}")
    # Build a standalone helper: it must not load DLLs from the directory it replaces.
    subprocess.run([
        sys.executable, "-m", "PyInstaller", "--noconfirm", "--clean", "--onefile", "--windowed",
        "--name", "ArkyUpdater", "--paths", str(REPO.parent), "--distpath", str(DIST),
        "--workpath", str(BUILD / "updater"), "--specpath", str(BUILD),
        str(PACKAGING / "update_entry.py"),
    ], cwd=REPO, check=True)
    shutil.move(str(DIST / "ArkyUpdater.exe"), str(exe.parent / "ArkyUpdater.exe"))
    return exe


def smoke_test(exe: Path) -> None:
    """跑一次自检。产物目录指到临时目录，**不碰**本机真实的 %LOCALAPPDATA%。"""
    with tempfile.TemporaryDirectory(prefix="epic7-smoke-") as temp:
        # ⚠️ 数据目录**故意**带中文与空格：用户真实目录常是
        # %LOCALAPPDATA%\\ArkyAssistant，而 %LOCALAPPDATA% 在中文用户名下就是
        # ``C:/Users/张三/AppData/Local``——这正是「诊断截图保存失败」的触发条件。
        # 放在纯英文临时目录里自检通过，证明不了这条。
        data_dir = Path(temp) / "中文 用户 数据"
        data_dir.mkdir()
        env = dict(os.environ, EPIC7_DATA_DIR=str(data_dir))
        print("[build] 冒烟自检：exe --self-check", flush=True)
        result = subprocess.run(
            [str(exe), "--self-check"],
            env=env,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=300,
        )
        report = data_dir / "runtime_logs" / "self_check.txt"
        if result.returncode != 0:
            print(result.stdout)
            print(result.stderr)
            raise SystemExit(f"自检失败，退出码 {result.returncode}")
        if not report.is_file():
            raise SystemExit(f"自检没有留下报告：{report}")
        text = report.read_text(encoding="utf-8")
        if "结果：通过" not in text:
            print(text)
            raise SystemExit("自检报告不是「通过」")
        print(text, flush=True)


#: spec 里被剔掉的那一类二进制（见 ``epic7_auto_assistant.spec`` 的同名前缀说明）。
#: 打包完必须**一个都不在**产物里 —— 它们在就等于白丢 24.7 MB 的压缩体积。
PRUNED_BINARY_PREFIX = "opencv_videoio_ffmpeg"


def check_pruned_binaries() -> None:
    """确认 spec 剔掉的 videoio ffmpeg DLL 真的没进产物。

    ⚠️ 这条不是形式主义：那两个 DLL 是 PyInstaller 按「整个 cv2 目录」收集时
    顺带拖进来的，**升级 opencv 或改 spec 顺序都可能让它们悄悄回来**，
    而现象只是「免安装版忽然胖了 25 MB」，没有任何报错。
    """
    leaked = [
        item
        for item in (DIST / APP_NAME).rglob(f"*{PRUNED_BINARY_PREFIX}*")
        if item.is_file()
    ]
    if leaked:
        names = ", ".join(item.name for item in leaked)
        raise SystemExit(
            f"产物里混进了本应剔除的 videoio ffmpeg 后端：{names}\n"
            "检查 packaging/epic7_auto_assistant.spec 里对 a.binaries 的过滤。"
        )
    print(f"[build] 已确认剔除 {PRUNED_BINARY_PREFIX}*", flush=True)


def directory_size(path: Path) -> int:
    return sum(item.stat().st_size for item in path.rglob("*") if item.is_file())


def make_zip(version: str) -> Path:
    """打免安装版 ZIP。

    使用 DEFLATE 以兼容 Windows 资源管理器自带解压，不要求额外解压软件。
    """
    app_dir = DIST / APP_NAME
    for name in ("LICENSE", "NOTICE.md"):
        shutil.copyfile(REPO / name, app_dir / name)
    fluent = distribution("PySide6-Fluent-Widgets")
    fluent_license = next(
        (path for path in fluent.files or () if path.name == "LICENSE"), None
    )
    if fluent_license is None:
        raise SystemExit("无法找到构建环境中 PySide6-Fluent-Widgets 随附的许可证")
    shutil.copyfile(fluent.locate_file(fluent_license), app_dir / "LICENSE-Fluent-Widgets.txt")
    adbutils = distribution("adbutils")
    adbutils_license = next((path for path in adbutils.files or () if path.name == "LICENSE"), None)
    if adbutils_license is None:
        raise SystemExit("无法找到构建环境中 adbutils 随附的许可证")
    shutil.copyfile(adbutils.locate_file(adbutils_license), app_dir / "LICENSE-adbutils.txt")

    maafw = distribution("MaaFw")
    maa_license = next((path for path in maafw.files or () if path.name == "LICENSE.md"), None)
    if maa_license is None:
        raise SystemExit("无法找到 MaaFramework 许可证")
    shutil.copyfile(maafw.locate_file(maa_license), app_dir / "LICENSE-MaaFramework.md")

    from auto_game_unified.desktop.update_install import write_manifest

    # 执行所有目录写入后再登记，清单必须覆盖 ZIP 随附的许可证。
    write_manifest(app_dir, version)
    archive = DIST / f"ArkyAssistant-v{version}-win-x64.zip"
    with zipfile.ZipFile(archive, "w", compression=zipfile.ZIP_DEFLATED) as bundle:
        for item in sorted(app_dir.rglob("*")):
            if item.is_file():
                bundle.write(item, Path(APP_NAME) / item.relative_to(app_dir))
    print(f"[build] ZIP 已生成：{archive.name}", flush=True)
    return archive


def sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


#: 每次打包只保留最新一份：这两类产物按版本命名，不清就会在 dist 里逐版累积。
#: ⚠️ 只按精确前缀匹配，不碰 ArkyAssistant/（每次重建）、SHA256SUMS.txt（覆盖写）、
#: release-evidence/（发布验证证据，CI 要上传）。
OLD_ARTIFACT_PATTERNS = (
    "ArkyAssistant-v*-win-x64.zip",
    # 改名前的旧产物，留这一条把它一起清掉，避免 dist 里两套命名并存。
    "亚卡助手-免安装版-*.zip",
    "亚卡助手-安装版-*.exe",
)


def prune_old_artifacts(keep: set[Path]) -> None:
    """删掉上一次打包的产物，只留下本次刚生成的 ``keep``。

    调用点必须在成功造出新 ZIP/安装包**之后**：门禁拦下时保留旧产物，不毁现场。
    """
    for pattern in OLD_ARTIFACT_PATTERNS:
        for path in sorted(DIST.glob(pattern)):
            if path.is_file() and path not in keep:
                path.unlink()
                print(f"[build] 清理旧产物：{path.name}", flush=True)


def find_iscc() -> Path | None:
    """找 Inno Setup 的命令行编译器。用户级安装优先（不需要管理员）。"""
    candidates = [
        Path(os.environ.get("LOCALAPPDATA", "")) / "Programs" / "Inno Setup 6" / "ISCC.exe",
        Path(r"C:\Program Files (x86)\Inno Setup 6\ISCC.exe"),
        Path(r"C:\Program Files\Inno Setup 6\ISCC.exe"),
    ]
    for candidate in candidates:
        if candidate.is_file():
            return candidate
    return None


def build_installer(version: str) -> Path | None:
    """显式 --installer 时构建可选安装包；缺少 Inno Setup 6 则跳过。"""
    iscc = find_iscc()
    if iscc is None:
        print("[build] 没装 Inno Setup 6，跳过安装包（免安装版不受影响）", flush=True)
        return None
    print(f"[build] 安装包：{iscc}", flush=True)
    subprocess.run(
        [str(iscc), f"/DMyAppVersion={version}", str(INSTALLER)],
        cwd=REPO,
        check=True,
        stdout=subprocess.DEVNULL,
    )
    archive = DIST / f"亚卡助手-安装版-{version}.exe"
    if not archive.is_file():
        raise SystemExit(f"ISCC 返回成功但找不到安装包：{archive}")
    return archive


def main() -> int:
    parser = argparse.ArgumentParser(description="构建亚卡助手免安装版")
    parser.add_argument("--no-build", action="store_true", help="复用已有 dist，只重打包")
    parser.add_argument("--skip-smoke", action="store_true", help="跳过 exe 自检")
    parser.add_argument(
        "--installer",
        action="store_true",
        help="额外编 Inno Setup 安装包（默认不编，只出免安装版）",
    )
    args = parser.parse_args()

    sys.path.insert(0, str(REPO.parent))
    from auto_game_unified.core import build_identity

    version = product_version()
    print(f"[build] 版本 {version}", flush=True)

    exe = DIST / APP_NAME / f"{APP_NAME}.exe"
    if not args.no_build:
        before = build_identity.source_snapshot(REPO)
        exe = run_pyinstaller()
        identity = build_identity.write_build_identity(
            exe, version, before, build_identity.source_snapshot(REPO),
        )
        print(f"[build] 构建标识：{identity['build_id']} 源码状态：{identity['source_state']}")
        # 先确认剔掉的东西真没进产物，再花时间跑自检 —— 顺序反了会白跑一遍。
        check_pruned_binaries()
        if not args.skip_smoke:
            smoke_test(exe)

    if not exe.is_file():
        raise SystemExit(f"没有可打包的产物：{exe}")

    if args.no_build and (exe.parent / build_identity.BUILD_IDENTITY_NAME).exists():
        identity = build_identity.read_build_identity(exe, version)
        if identity["build_id"] is None:
            raise SystemExit("已有工件的构建身份与 EXE 或版本不一致，请重新构建")

    archive = make_zip(version)
    installer = build_installer(version) if args.installer else None

    # 新包都造出来了再清旧的：门禁失败时旧产物仍在，可回溯。
    prune_old_artifacts({archive, installer} if installer is not None else {archive})

    artifacts = [archive] + ([installer] if installer is not None else [])
    (DIST / "SHA256SUMS.txt").write_text(
        "".join(f"{sha256(path)}  {path.name}\n" for path in artifacts),
        encoding="utf-8",
    )

    print("")
    print(f"[build] 目录版：{DIST / APP_NAME}  ({directory_size(DIST / APP_NAME) / 2**20:.1f} MB)")
    print(f"[build] 免安装版：{archive.name}  ({archive.stat().st_size / 2**20:.1f} MB)")
    if installer is not None:
        print(f"[build] 安装版：{installer.name}  ({installer.stat().st_size / 2**20:.1f} MB)")
    for path in artifacts:
        print(f"[build] SHA256 {path.name}：{sha256(path)}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
