"""Child of test_runtime_with_isolated_sdk. All device commands go to the local recorder."""
import gc
import gzip
import os
from pathlib import Path
import struct
import subprocess
import sys
from time import perf_counter, sleep

import cv2
import numpy as np
import psutil
from maa.controller import AdbController
from maa.define import LoggingLevelEnum, MaaAdbInputMethodEnum as Input, MaaAdbScreencapMethodEnum as Cap
from maa.resource import Resource
from maa.tasker import Tasker
from maa.toolkit import AdbDevice

from auto_game_unified.core.adb_png_recovery import decode_verified_png
from auto_game_unified.core.adb_raw_frame import RawFrameError, decode_opaque_rgba_bgr
from auto_game_unified.core.frame_geometry import RENDER_SIZE
from auto_game_unified.core.maa_discovery import verify_installation
from auto_game_unified.core.runtime import ManualStop
from auto_game_unified.core.matcher import load_template, matching_backend
from auto_game_unified.games.epic7 import home_return
from auto_game_unified.games.epic7.evidence.shop_refresh import ShopItemKind, build_shop_refresh_observer
from auto_game_unified.games.epic7.navigation import (
    Epic7Navigator, MODE_SPECS, TEMPLATE_ROOT, build_navigation_templates,
)
from auto_game_unified.games.epic7.template_paths import resolve_template_dir
from auto_game_unified.tools.maa_control_probe import ControlProbe

ROOT = Path(__file__).resolve().parents[1]
FIX = ROOT / "tests/fixtures"
SHOP = FIX / "epic7_shop_refresh/covenant_row_live_20260831.png"
PNG = Path("frame.png")
GZ = Path("frame.gz")
PREFIX = [sys.executable, str(Path("fake_adb.py").resolve())]


def connect(method):
    commands = {
        "Connect": ["connect"], "TestConnection": ["state"], "Monitor": ["monitor"],
        "UUID": ["uuid"], "ScreencapEncode": ["frame"], "ScreencapRawWithGzip": ["gzip"],
        "Click": ["click", "{X}", "{Y}"], "ClickKey": ["key", "{KEY}"],
        "Swipe": ["swipe", "{X1}", "{Y1}", "{X2}", "{Y2}", "{DURATION}"],
        "KillServer": ["kill-server"],
    }
    device = AdbDevice("offline", Path(sys.executable), "127.0.0.1:16384", method, Input.AdbShell,
                       {"command": {k: PREFIX + v for k, v in commands.items()}})
    controller = AdbController(device.adb_path, device.address, device.screencap_methods,
                               device.input_methods, device.config)
    probe = ControlProbe(controller, lambda: device.address, lambda: Path("stopped").exists())
    assert controller.post_connection().wait().succeeded
    return probe


def measure(name, capture, expected):
    times = []
    for _ in range(1 + int(os.environ.get("ARKY_PROBE_SAMPLES", "2"))):
        start = perf_counter()
        frame = capture()
        times.append(1000 * (perf_counter() - start))
        assert frame.strides == (5760, 3, 1) and np.array_equal(frame, expected)
    print(name, len(times), "RSS MiB", round(psutil.Process().memory_info().rss / 2**20, 1), np.round([times[0], *np.percentile(times[1:], [50, 95])], 2))
    return frame


def navigation(probe, root):
    rt = probe.runtime
    nav = Epic7Navigator(build_navigation_templates(root), rt)
    lobby = FIX / "epic7_pet_adoption/lobby.png"
    menu = FIX / "epic7_pet_adoption/quick_menu.png"
    page = FIX / "epic7_achievement/page_sim_live_20261109.png"
    first, second = MODE_SPECS["achievement"].navigation_plan.steps
    templates = home_return.build_home_return_templates(root, nav.templates)
    steps = [
        (lobby, lambda f: nav._locate(f, first.anchor), menu, "quick_menu"),
        (menu, lambda f: nav._locate(f, second.anchor), page, "achievement"),
        (page, lambda f: home_return._visible_quick_menu_button(f, templates.quick_menu_button), menu, "quick_menu"),
        (menu, lambda f: home_return._locate(f, templates.quick_menu_tavern, "quick_menu_tavern"), lobby, "lobby"),
    ]
    PNG.write_bytes(lobby.read_bytes())
    for source, locate, target, name in steps:
        frame = rt.capture()
        assert np.array_equal(frame, load_template(str(source)))
        x, y = locate(frame).center
        if source == lobby:
            assert nav.observe(frame).name == "lobby"
            assert 1820 <= x <= 1900 and 12 <= y <= 94
            assert not 1820 <= x - 110 <= 1900
        rt.bind_operation_basis(frame)
        start = perf_counter()
        rt.click((x, y), name)
        PNG.write_bytes(target.read_bytes())
        assert probe.confirm(lambda rgb, expected=name: nav.observe(rgb).name == expected)
        print("receipt ms", name, round(1000 * (perf_counter() - start), 2))
    previous = probe.controller.cached_image
    PNG.write_bytes(SHOP.read_bytes())
    Path("truncate").touch()
    pending = probe.controller.post_screencap()
    while not Path("failed").exists():
        assert not pending.done
        sleep(0.01)
    assert not pending.done and np.array_equal(pending.get(), previous)
    assert pending.wait().succeeded
    assert np.array_equal(pending.get()[:, :, ::-1], load_template(str(SHOP)))

    rt.bind_operation_basis(rt.capture())
    Path("interrupt").touch()
    start = perf_counter()
    try:
        rt.swipe((1200, 900), (1200, 200), 350, "offline")
    except ManualStop:
        assert probe.locked and probe.result == "unknown"
        print("dispatch to stop ms", round(1000 * (perf_counter() - start), 2))
    else:
        raise AssertionError("stop missed")
    while not Path("finished").exists():
        assert perf_counter() - start < 5
        sleep(0.01)


def replay(method):
    root = resolve_template_dir(TEMPLATE_ROOT)
    expected = load_template(str(SHOP))
    raw = struct.pack("<IIII", *RENDER_SIZE, 1, 1) + cv2.cvtColor(expected, cv2.COLOR_RGB2RGBA).tobytes()
    PNG.write_bytes(SHOP.read_bytes())
    GZ.write_bytes(gzip.compress(raw, 1))
    if method == Cap.Encode:
        def old_png():
            data = subprocess.check_output(PREFIX + ["frame"])
            return cv2.cvtColor(decode_verified_png(data), cv2.COLOR_BGR2RGB)
        measure("PNG", old_png, expected)
        PNG.write_bytes(raw)
        def old_raw():
            data = subprocess.check_output(PREFIX + ["frame"])
            return cv2.cvtColor(decode_opaque_rgba_bgr(data, RENDER_SIZE), cv2.COLOR_BGR2RGB)
        measure("RAW", old_raw, expected)
        PNG.write_bytes(SHOP.read_bytes())
    probe = connect(method)
    frame = measure(method.name, probe.runtime.capture, expected)
    observer = build_shop_refresh_observer(root)
    rows = [r for r in observer.observe(frame).rows if r.kind == ShopItemKind.COVENANT]
    assert len(rows) == 1 and rows[0].item_score >= 0.90 and rows[0].buy_point is not None
    print("shop", rows[0].item_score, rows[0].buy_point)
    if method == Cap.Encode:
        navigation(probe, root)
    else:
        probe.runtime.bind_operation_basis(frame)
        probe.runtime.back()
        for bad in (raw[:8] + struct.pack("<I", 5) + raw[12:], raw[:19] + b"\x00" + raw[20:], raw[:-4]):
            try:
                decode_opaque_rgba_bgr(bad, RENDER_SIZE)
            except RawFrameError:
                pass
            else:
                raise AssertionError("malformed RAW accepted")
            GZ.write_bytes(gzip.compress(bad, 1))
            job = probe.controller.post_screencap().wait()
            assert job.succeeded
            same = np.array_equal(job.get()[:, :, ::-1], expected)
            assert same == (len(bad) == len(raw))
            print("bad RAW accepted", len(bad), same)


def cancel_queue():
    """The Tasker stop receipt can precede completion of an in-flight shell command."""
    PNG.write_bytes(SHOP.read_bytes())
    controller = connect(Cap.Encode).controller
    tasker = Tasker()
    assert tasker.bind(Resource(), controller)
    assert controller.post_screencap().wait().succeeded
    Path("block").touch()
    swipe = controller.post_swipe(100, 900, 100, 300, 350)
    try:
        while not Path("running").exists():
            assert not swipe.done
            sleep(0.01)
        queued = controller.post_click(1862, 54)
        assert queued.job_id and not queued.done
        start = perf_counter()
        assert tasker.post_stop().wait().succeeded
        assert not swipe.done and not Path("completed").exists()
        print("stop receipt before release ms", round(1000 * (perf_counter() - start), 2))
    finally:
        Path("release").touch()
    while not Path("completed").exists():
        assert perf_counter() - start < 5
        sleep(0.01)
    swipe.wait()
    print("swipe reported success after release", swipe.succeeded)


if __name__ == "__main__":
    assert verify_installation() == "v6.0.0"
    assert Tasker.set_stdout_level(LoggingLevelEnum.Off) and Tasker.set_log_dir("")
    if sys.argv[1:] == ["cancel"]:
        cancel_queue()
        gc.collect()
        sys.exit(0)
    with matching_backend("emulator"):
        replay(Cap.RawWithGzip)
        gc.collect()
        replay(Cap.Encode)
        gc.collect()
