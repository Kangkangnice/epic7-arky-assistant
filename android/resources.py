"""Stage only imports reached by navigation and tracked production images."""
import io
import shutil
import subprocess
import sys
import tempfile
import zipfile
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
PACKAGE = ROOT.name + "/"
STAGE = HERE / "build/shared"
sys.path.insert(0, str(ROOT.parent))


def images():
    files = subprocess.check_output(
        ["git", "ls-files", "-z", "games/epic7/templates/*.png"], cwd=ROOT
    ).decode().split("\0")
    return {PACKAGE + name: ROOT / name for name in files if name}


def compare(files, read):
    for name, path in files.items():
        if path.read_bytes() != read(name):
            raise ValueError(name)


def stage(files):
    modules = [Path(m.__file__).resolve() for n, m in sys.modules.copy().items()
               if n.split(".")[0] == ROOT.name and getattr(m, "__file__", None)]
    if STAGE.exists():
        shutil.rmtree(STAGE)
    for source in [*modules, *files.values()]:
        dest = STAGE / source.relative_to(ROOT.parent)
        dest.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(source, dest)
    print("staged", len(modules), "Python modules")


def verify(files, apk):
    with zipfile.ZipFile(apk) as archive:
        data = archive.read("assets/chaquopy/app.imy")
    with zipfile.ZipFile(io.BytesIO(data)) as app:
        names = {n for n in app.namelist() if n.endswith(".png")}
        if names != files.keys():
            raise ValueError(names.symmetric_difference(files))
        compare(files, app.read)
        with tempfile.TemporaryDirectory() as tmp:
            app.extractall(tmp)
            def read(name):
                return (Path(tmp) / name).read_bytes()

            compare(files, read)
            missing = next(iter(files))
            (Path(tmp) / missing).unlink()
            try:
                compare(files, read)
            except FileNotFoundError:
                print("missing image rejected:", missing)
            else:
                raise AssertionError("missing image accepted")
    print("APK image differences: 0")


if __name__ == "__main__":
    from auto_game_unified.games.epic7.navigation import MODE_SPECS

    files = images()
    print("modes", len(MODE_SPECS), "images", len(files))
    if len(sys.argv) == 1:
        stage(files)
    else:
        verify(files, sys.argv[1])
