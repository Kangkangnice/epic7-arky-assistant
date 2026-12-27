"""Independent #129 research runner; never signs a formal regression gate.

Run from a trusted, already checked-out repo using the same interpreter and
requirements as CI. No production/cache/recognition behavior is changed.
"""
from __future__ import annotations

import argparse
from collections import Counter, defaultdict
from functools import wraps
import hashlib
import json
import os
from pathlib import Path
import subprocess
import sys
import time

# Only the parent process imports this without pytest; pytest imports the same
# file as -p bench129 inside each clean test subprocess.
_OUTPUT = None
_REPORT = None
_NODE = "<collection/session>"
_EVENTS = defaultdict(Counter)
_OLD_SITES = Counter()
_CHILD_CALLS = Counter()
_FIXTURE_REQUESTS = Counter()
_FIXTURE_ROOT = None
_SHARD = None
_COLLECTED = []
_PROTOCOL = []
_PYTEST_START = 0.0
_OLD = (1132, 1982)
_RAW = (1080, 1920)
_PORTRAIT = (1920, 1080)


def write_json(path, obj):
    path.write_text(json.dumps(obj, ensure_ascii=False, indent=2, sort_keys=True), encoding="utf-8")


def _size(value):
    shape = getattr(value, "shape", None)
    if isinstance(shape, tuple) and len(shape) in (2, 3):
        if shape[:2] in (_OLD, _RAW, _PORTRAIT):
            return tuple(shape[:2])
    size = getattr(value, "size", None)
    if isinstance(size, tuple) and len(size) == 2 and size[::-1] in (_OLD, _RAW, _PORTRAIT):
        return size[::-1]
    return None


def _record(kind, value):
    size = _size(value)
    if not size:
        return
    label = {_OLD: "legacy", _RAW: "native", _PORTRAIT: "portrait"}[size]
    _EVENTS[_NODE][kind + ":" + label] += 1
    if size == _OLD:
        # Attribution only for old-size events, not every array operation.
        # Get direct caller; note this is an event counter (not unique frames).
        frame = sys._getframe(2)
        filename = frame.f_code.co_filename.replace("\\", "/")
        filename = filename.split("/auto_game_unified/")[-1]
        _OLD_SITES[(_NODE, kind, filename, frame.f_lineno)] += 1


def _record_fixture(kind, value, path):
    size = _size(value)
    if size is None or _FIXTURE_ROOT is None:
        return
    try:
        relative = Path(os.fspath(path)).resolve().relative_to(_FIXTURE_ROOT).as_posix()
    except (TypeError, ValueError, OSError):
        return
    if relative.lower().endswith(".png"):
        _FIXTURE_REQUESTS[(_NODE, kind, relative, size)] += 1


def _wrap(module, name, kind, *, fixture_arg=None):
    original = getattr(module, name, None)
    if not callable(original):
        return
    @wraps(original)
    def wrapper(*args, **kwargs):
        value = original(*args, **kwargs)
        _record(kind, value)
        if fixture_arg is not None:
            path = args[fixture_arg] if len(args) > fixture_arg else kwargs.get("path", kwargs.get("fp"))
            _record_fixture(kind, value, path)
        return value
    setattr(module, name, wrapper)


def _record_child_call(event, args):
    if event != "subprocess.Popen":
        return
    # Record execution identity only, never script arguments or environment.
    exe, argv = args[:2]
    if isinstance(argv, (tuple, list)) and argv:
        executable = Path(str(exe)).name
        if len(argv) >= 2 and str(argv[1]).endswith(".py"):
            target = Path(str(argv[1])).name
        elif len(argv) >= 3 and argv[1] == "-m":
            target = "-m " + str(argv[2])
        elif len(argv) >= 2 and argv[1] == "-c":
            target = "-c"
        else:
            target = "<other>"
    else:
        executable, target = Path(str(exe)).name, "<command>"
    _CHILD_CALLS[(_NODE, executable, target)] += 1


def _install_picture_audit():
    import cv2
    import numpy as np
    from PIL import Image, ImageFile

    # Installed before repository conftest imports its cached/decode aliases.
    for name in ("imread", "imdecode"):
        _wrap(cv2, name, "decode:cv2." + name, fixture_arg=0 if name=="imread" else None)
    for name in ("resize", "copyMakeBorder", "cvtColor", "warpAffine", "warpPerspective"):
        _wrap(cv2, name, "generate:cv2." + name)
    _wrap(Image, "open", "header:PIL.open", fixture_arg=0)
    _wrap(Image, "new", "generate:PIL.new")
    _wrap(Image, "fromarray", "generate:PIL.fromarray")
    _wrap(Image.Image, "resize", "generate:PIL.resize")
    _wrap(Image.Image, "crop", "generate:PIL.crop")
    original = ImageFile.ImageFile.load
    @wraps(original)
    def load(instance, *args, **kwargs):
        pending = bool(getattr(instance, "tile", None))
        result = original(instance, *args, **kwargs)
        if pending:
            _record("decode:PIL.ImageFile.load", instance)
        return result
    ImageFile.ImageFile.load = load
    for name in (
        "zeros", "ones", "empty", "full", "zeros_like", "ones_like", "empty_like",
        "full_like", "array", "asarray", "copy", "pad", "concatenate", "stack",
        "hstack", "vstack", "tile", "repeat", "reshape", "broadcast_to",
    ):
        _wrap(np, name, "array:np." + name)


def _install_fixture_read_audit():
    global _FIXTURE_ROOT
    # Do not import business/OCR modules. The image module and fixture cache
    # are already imported by baseline conftest and are local offline helpers.
    from auto_game_unified.core import image_io
    _FIXTURE_ROOT = Path(image_io.__file__).resolve().parents[1] / "tests" / "fixtures"
    _wrap(image_io, "imread", "request:image_io.imread", fixture_arg=0)
    from auto_game_unified.tests import fixture_images
    for name in ("imread", "open", "read_rgb_fixture", "read_native_fixture"):
        _wrap(fixture_images.FixtureImageCache, name, "request:fixture_cache." + name, fixture_arg=1)
    for name in ("read_rgb_fixture", "read_native_fixture"):
        _wrap(fixture_images, name, "request:fixture." + name, fixture_arg=0)


def pytest_load_initial_conftests(early_config, parser, args):
    if os.environ.get("ARKY129_PICTURE_AUDIT") == "1":
        _install_picture_audit()
        _install_fixture_read_audit()
        sys.addaudithook(_record_child_call)


def pytest_configure(config):
    global _OUTPUT, _REPORT, _SHARD
    # Consume env before tests can spawn auxiliary pytest processes.
    location = os.environ.pop("ARKY129_LEDGER", None)
    if location is None:
        raise RuntimeError("research ledger directory not configured")
    _OUTPUT = Path(location)
    _REPORT = (_OUTPUT / "reports.jsonl").open("x", encoding="utf-8")
    os.environ.pop("ARKY129_PICTURE_AUDIT", None)
    index = os.environ.pop("ARKY129_RESEARCH_SHARD", "")
    if index:
        from auto_game_unified.tools.full_regression_shards import Shard, ROOT
        timing = json.loads((ROOT / "tools/test_timing/per_file_seconds.json").read_text(encoding="utf-8"))
        _SHARD = Shard(int(index), timing.get("timings", timing))
        config.pluginmanager.register(_SHARD, "arky129-research-shard")


def pytest_sessionstart(session):
    global _PYTEST_START
    _PYTEST_START = time.perf_counter()


def pytest_collection_finish(session):
    global _COLLECTED
    _COLLECTED = [item.nodeid.replace("\\", "/") for item in session.items]
    write_json(_OUTPUT / "collected.json", _COLLECTED)


# Hooks run in clean test subprocess. pytest instance is available here.
try:
    import pytest
except ImportError:
    pytest = None

if pytest is not None:
    @pytest.hookimpl(hookwrapper=True, tryfirst=True)
    def pytest_runtest_protocol(item, nextitem):
        global _NODE
        _NODE = item.nodeid.replace("\\", "/")
        start = time.perf_counter()
        if os.getenv("ARKY129_CHILD_AUDIT_DIR"):
            os.environ["ARKY129_CHILD_AUDIT_NODE"] = _NODE
        try:
            yield
        finally:
            _PROTOCOL.append({"node": _NODE, "seconds": time.perf_counter() - start})
            os.environ.pop("ARKY129_CHILD_AUDIT_NODE", None)
            _NODE = "<between/session>"


def pytest_runtest_logreport(report):
    context = getattr(report, "context", None)
    if context is not None:
        context = context.to_json() if hasattr(context, "to_json") else str(context)
    reason = ""
    if report.skipped:
        reason = str(report.longrepr[-1]) if isinstance(report.longrepr, tuple) else str(report.longrepr)
    row = {
        "node": report.nodeid.replace("\\", "/"),
        "phase": report.when,
        "outcome": report.outcome,
        "type": type(report).__name__,
        "context": context,
        "skip": reason,
        "xfail": getattr(report, "wasxfail", None),
        "seconds": float(report.duration),
    }
    _REPORT.write(json.dumps(row, ensure_ascii=False, sort_keys=True, default=str) + "\n")


def pytest_sessionfinish(session, exitstatus):
    ids = [row["node"] for row in _PROTOCOL]
    if len(ids) != len(set(ids)) or set(ids) != set(_COLLECTED):
        # A failed/incomplete run remains filed as evidence, not a passing benchmark.
        print("Research incomplete: collected and executed node sets differ")
    write_json(_OUTPUT / "protocol.json", _PROTOCOL)
    write_json(_OUTPUT / "pictures.json", {
        "by_node": dict(_EVENTS),
        "child_calls": [{"node": n, "exe": e, "target": t, "count": c} for (n,e,t),c in sorted(_CHILD_CALLS.items())],
        "fixture_requests": [{"node": n, "kind": k, "path": p, "shape_hw": list(s), "count": c}
                             for (n,k,p,s),c in sorted(_FIXTURE_REQUESTS.items())],
        "legacy_sites": [
            {"node": n, "kind": k, "file": p, "line": i, "count": count}
            for (n, k, p, i), count in sorted(_OLD_SITES.items())
        ],
    })
    stats = {"session_seconds": time.perf_counter() - _PYTEST_START, "exit_status": int(exitstatus),
             "collected": len(_COLLECTED), "attempted": len(ids)}
    if _SHARD:
        stats.update({"all_count": len(_SHARD.all_ids), "selected": len(_SHARD.selected),
                      "finished": len(_SHARD.finished)})
        write_json(_OUTPUT / "all-collected.json", sorted(_SHARD.all_ids))
    write_json(_OUTPUT / "session.json", stats)


def pytest_unconfigure(config):
    if _REPORT is not None:
        _REPORT.close()


def normalize_paths(text):
    return text.replace("\\", "/")


def git(repo, *args):
    return subprocess.check_output(["git", "-C", str(repo), *args], text=True, encoding="utf-8").strip()


def sha_arg(s):
    if len(s) != 40 or any(c not in "0123456789abcdef" for c in s):
        raise argparse.ArgumentTypeError("Must supply an exact 40-hex commit SHA")
    return s


def collect_environment(out):
    import platform
    import psutil
    import cv2
    import numpy
    import PIL
    env = {
        "python": sys.version, "exe": sys.executable, "platform": platform.platform(),
        "machine": platform.machine(), "runner_os": os.getenv("RUNNER_OS"), "image_os": os.getenv("ImageOS"),
        "image_version": os.getenv("ImageVersion"), "logical_cpus": psutil.cpu_count(),
        "physical_cpus": psutil.cpu_count(logical=False), "available_memory": psutil.virtual_memory().available,
        "total_memory": psutil.virtual_memory().total, "opencv": cv2.__version__, "numpy": numpy.__version__,
        "pillow": PIL.__version__, "test_env": {k: os.getenv(k) for k in ("EPIC7_MATCH_CACHE", "EPIC7_TEST_FIXTURE_CACHE", "EPIC7_TEST_FIXTURE_CACHE_MIB", "EPIC7_TEST_TRIM_WS", "OMP_NUM_THREADS", "OPENBLAS_NUM_THREADS")},
    }
    write_json(out / "environment.json", env)
    (out / "dependencies.txt").write_text(subprocess.check_output(
        [sys.executable, "-m", "pip", "freeze", "--all"], text=True, encoding="utf-8"), encoding="utf-8")


def summarize_round(folder, elapsed, returncode, revision, checkout):
    collection = json.loads((folder / "collected.json").read_text(encoding="utf-8"))
    protocol = json.loads((folder / "protocol.json").read_text(encoding="utf-8"))
    rows = [json.loads(line) for line in (folder / "reports.jsonl").read_text(encoding="utf-8").splitlines()]
    observed = Counter(r["node"] for r in protocol)
    if any(v != 1 for v in observed.values()) or set(observed) != set(collection):
        raise RuntimeError("Node coverage mismatch, no benchmark result")
    # Distinguish test-phase outcome count from subtest outcome count.
    counts = Counter((r["type"], r["phase"], r["outcome"]) for r in rows)
    outcomes = Counter(json.dumps({k: v for k, v in r.items() if k != "seconds"}, ensure_ascii=False, sort_keys=True)
                       .replace(normalize_paths(str(checkout)), "<repo>") for r in rows)
    files = Counter()
    for row in protocol:
        files[row["node"].split("::", 1)[0]] += row["seconds"]
    result = {
        "sha": revision, "tree": git(checkout, "rev-parse", "HEAD^{tree}"),
        "wall_seconds": elapsed, "returncode": returncode, "nodes": len(collection),
        "node_digest": hashlib.sha256(json.dumps(sorted(collection), ensure_ascii=True, separators=(",", ":")).encode("ascii")).hexdigest(),
        "report_counts": {"|".join(k): v for k, v in counts.items()},
        "report_digest": hashlib.sha256(json.dumps(sorted(outcomes.items()), ensure_ascii=False).encode()).hexdigest(),
        "per_file_seconds": dict(files),
    }
    write_json(folder / "summary.json", result)
    return result


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--repo", type=Path, required=True)
    p.add_argument("--a", type=sha_arg, required=True)
    p.add_argument("--b", type=sha_arg)
    p.add_argument("--rounds", choices=("A", "AB", "ABBA"), required=True)
    p.add_argument("--output", type=Path, required=True)
    p.add_argument("--work", type=Path, required=True)
    p.add_argument("--targets-json", type=Path, help='Optional exact target map: {"A":["tests/...::..."],"B":[...]}')
    p.add_argument("--pictures", action="store_true")
    p.add_argument("--replay-audit", action="store_true", help="Separate business trace audit, never a timing result")
    p.add_argument("--shard", type=int, choices=(1, 2, 3, 4))
    args = p.parse_args()
    if ("B" in args.rounds and not args.b) or (args.shard and (args.rounds != "A" or args.targets_json)):
        p.error("B required for comparison; --shard is baseline full only")
    if sys.platform != "win32":
        p.error("Benchmark is restricted to the repository's Windows runner")
    repo, out, work = args.repo.resolve(), args.output.resolve(), args.work.resolve()
    out.mkdir(parents=True, exist_ok=False)
    work.mkdir(parents=True, exist_ok=False)
    targets = json.loads(args.targets_json.read_text(encoding="utf-8")) if args.targets_json else {}
    plugin_path = str(Path(__file__).resolve().parent)
    chk = work / "auto_game_unified"
    # Keep identical checkout path for all rounds. Fresh worktree each round
    # clears pycache, runtime output and fixture cache while dependencies remain fixed.
    collect_environment(out)
    results = []
    for index, label in enumerate(args.rounds, 1):
        revision = args.a if label == "A" else args.b
        folder = out / f"{index:02}-{label}"
        folder.mkdir()
        subprocess.run(["git", "-C", str(repo), "worktree", "add", "--detach", str(chk), revision], check=True)
        try:
            if git(chk, "rev-parse", "HEAD") != revision:
                raise RuntimeError("Wrong checkout")
            env = os.environ.copy()
            env.update({
                "PYTHONPATH": os.pathsep.join((plugin_path, str(work))),
                "PYTHONUTF8": "1", "PYTHONIOENCODING": "utf-8",
                "ARKY129_LEDGER": str(folder),
                "EPIC7_PYTEST_METRICS": str(folder / "process.json"),
                "ARKY_UI_SCREENSHOT_DIR": str(folder / "ui"),
            })
            if args.pictures:
                env["ARKY129_PICTURE_AUDIT"] = "1"
                child_dir = folder / "children"
                child_dir.mkdir()
                env["ARKY129_CHILD_AUDIT_DIR"] = str(child_dir)
            if args.replay_audit:
                env["EPIC7_REPLAY_AUDIT"] = str(folder / "replay-audit.json")
            if args.shard:
                env["ARKY129_RESEARCH_SHARD"] = str(args.shard)
            selected = targets.get(label, ["tests"]) if args.targets_json else ["tests"]
            if not isinstance(selected, list) or not selected or any(not isinstance(t, str) or not t.startswith("tests") for t in selected):
                raise RuntimeError("Invalid or empty target map")
            cmd = [sys.executable, "-m", "pytest", "-q", "-p", "bench129", "--junitxml", str(folder / "junit.xml"), *(["-p", "PR129_sample_replay_audit"] if args.replay_audit else []), *["auto_game_unified/" + target for target in selected]]
            write_json(folder / "command.json", cmd)
            start = time.perf_counter()
            with (folder / "stdout.txt").open("w", encoding="utf-8") as sink:
                process = subprocess.run(cmd, cwd=work, env=env, stdout=sink, stderr=subprocess.STDOUT)
            elapsed = time.perf_counter() - start
            result = summarize_round(folder, elapsed, process.returncode, revision, chk)
            results.append({"round": index, "label": label, **result})
            write_json(out / "summary.json", results)
            if process.returncode:
                raise RuntimeError(f"Round {label} failed ({process.returncode}); see artifacts")
        finally:
            subprocess.run(["git", "-C", str(repo), "worktree", "remove", "--force", str(chk)], check=True)
    # A/B equivalence when inventories change must use the reviewed explicit
    # node/assertion mapping. Equal same-label repeats are checked directly.
    for label in set(args.rounds):
        repeats = [r for r in results if r["label"] == label]
        if len(repeats) > 1 and any(
            (r["node_digest"], r["report_digest"]) != (repeats[0]["node_digest"], repeats[0]["report_digest"])
            for r in repeats[1:]
        ):
            raise RuntimeError(f"Repeated {label} outcomes differ; no ABBA conclusion")


if __name__ == "__main__":
    main()
