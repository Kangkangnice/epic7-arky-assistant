"""从当前工作树生成 MaaFwApp 资源，或对照同一工作树验包。"""
import io
import json
import shutil
import subprocess
import sys
from pathlib import Path
from zipfile import ZipFile

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
PI = HERE / "build/pi"


def sources():
    sys.path.insert(0, str(ROOT.parent))
    from auto_game_unified.android.maafw import readonly

    images = subprocess.check_output(
        ["git", "ls-files", "-z", "games/epic7/templates/*.png"], cwd=ROOT
    ).decode("utf-8").strip("\0").split("\0")
    files = {name: HERE / name for name in ("interface.json", "resource/pipeline/lobby.json")}
    files["agent/readonly.py"] = Path(readonly.__file__)
    for name, module in sys.modules.copy().items():
        if name == "auto_game_unified" or name.startswith(("auto_game_unified.core", "auto_game_unified.games")):
            if getattr(module, "__file__", None):
                path = Path(module.__file__).resolve()
                files["agent/auto_game_unified/" + path.relative_to(ROOT).as_posix()] = path
    for image in images:
        files["agent/auto_game_unified/" + image] = ROOT / image
    print(f"{len(images)} templates, {len(files)} files")
    return files


def verify(files, package):
    with ZipFile(package) as apk:
        if len(apk.namelist()) != len({name.casefold() for name in apk.namelist()}):
            raise ValueError("APK 内存在重名文件")
        with ZipFile(io.BytesIO(apk.read("assets/agent/bundle.zip"))) as bundle:
            core = json.loads(bundle.read("arm64-v8a/agent-core.json"))
            if core["abi"] != "arm64-v8a" or core["pyAbiTag"] != "cp313" or core["provides"]["maafw"] != "6.0.0":
                raise ValueError("宿主运行环境不匹配")
            for name in ("bin/python3", "site-packages/cv2/cv2.abi3.so",
                         "site-packages/numpy/_core/_multiarray_umath.cpython-313-aarch64-linux-android.so"):
                header = bundle.read("arm64-v8a/" + name)[:20]
                if header[:6] != b"\x7fELF\x02\x01" or header[18:20] != b"\xb7\x00":
                    raise ValueError("不是 ARM64 程序 " + name)
            print(core)
        data = apk.read("assets/pi.zip")
    with ZipFile(io.BytesIO(data)) as archive:
        names = [item.filename for item in archive.infolist() if not item.is_dir()]
        if len(names) != len({name.casefold() for name in names}) or set(names) != files.keys():
            raise ValueError("包内清单不一致或有重名文件")
        for name, source in files.items():
            if archive.read(name) != source.read_bytes():
                raise ValueError("资源内容不一致 " + name)
    return data


if __name__ == "__main__":
    files = sources()
    if len(sys.argv) == 2:
        verify(files, sys.argv[1])
    else:
        PI.mkdir(parents=True, exist_ok=True)
        if any(p.is_file() and p.relative_to(PI).as_posix() not in files for p in PI.rglob("*")):
            raise ValueError("输出目录有额外文件，请检查并移走旧目录")
        for name, source in files.items():
            target = PI / name
            target.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(source, target)
