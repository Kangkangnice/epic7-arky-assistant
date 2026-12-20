"""Offline only. Run as python -m auto_game_unified.tools.offline_replay_diff."""
import argparse
import hashlib
import json
import math
import re
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest.mock import Mock

import cv2
import pytest

from auto_game_unified import main
from auto_game_unified.core import frame_geometry as geometry
from auto_game_unified.core.matcher import active_backend, load_template, matching_backend
from auto_game_unified.games.epic7 import home_return, navigation, side_story
from auto_game_unified.games.epic7 import lobby_text_evidence as lobby
from auto_game_unified.games.epic7.evidence import arena, hero_synthesis, moonlight_theater, shop_refresh
from auto_game_unified.games.epic7.template_paths import resolve_template_dir
from auto_game_unified.tests import test_default_raw_cutover_gate as gate
from auto_game_unified.tests import test_shared_pc_business_replay as shared
from auto_game_unified.tools.frame_geometry_check import _lobby_battle_candidate

DEVICES = ("emulator", "pc")
BRIGHT = "lobby_bright_illustration_live_20261215"


def digest(frame):
    return hashlib.sha256(frame.tobytes()).hexdigest()


def describe(frame):
    raw = geometry.render_view(frame)
    return dict(sha256=digest(raw), archive=digest(frame),
                padding="blank" if geometry.canonical_render_view(frame) is not None else "incomparable")


def regions(device):
    templates = resolve_template_dir(shared.TEMPLATES, device)
    hero = hero_synthesis.build_hero_evidence(templates).atom("rating_sss")
    hero_source = ("hero_pc", "list_sss_pc_live_20261201") if device == "pc" else (
        "hero", "imprint_sss_material")
    return {
        "A208": ("shop_refresh", "lobby_shop_entry", shop_refresh.REGIONS["lobby_shop_entry"]),
        "A008": ("arena", "list", arena.REGIONS["list_ready"]),
        "A084": (*hero_source, hero.region),
        "A153": ("moonlight_theater", "entry_side_story", moonlight_theater.REGIONS["entry_card"]),
        "B007": ("navigation", BRIGHT, navigation.Epic7Navigator._REGIONS["lobby_battle"]),
        "B025": ("navigation", BRIGHT, home_return._REGIONS["lobby_battle"]),
        "B027": ("navigation", BRIGHT, lobby._BATTLE_REGION),
        "B029": ("side_story", "map", main._SIDE_STORY_LOCK_REGION),
        "B038": ("side_story", "map", side_story._CURSOR_REGION),
        "history": ("navigation", "lobby", lobby._BATTLE_REGION),
    }


def observe(device):
    with matching_backend(device):
        return _observe(device)


def _observe(device):
    rows = {}
    for key, (group, name, rect) in regions(device).items():
        frame = shared._frame("epic7_" + group, name)
        raw = geometry.render_view(frame)
        roi = geometry.render_roi_for_legacy_region(raw, rect)
        # Preserve the declared size, including any overhang, separately from visible pixels.
        x, y, w, h = rect
        top = y - geometry.LEGACY_TOP
        visible = raw[top:top + h, x:x + w]
        bounded = geometry.render_roi_for_legacy_region(raw, rect, clip_reference=True)
        row = rows[key] = dict(
            source=f"{group}/{name}", device=device, frame=1, **describe(frame),
            rect=[x, top, w, h], visible=[x, top, visible.shape[1], visible.shape[0]],
            bounded_size=list(bounded.pixels.shape[1::-1]) if bounded else None,
            pixels=digest(visible), default_roi=digest(roi.pixels) if roi else None,
            status="crop_only", page="unobserved", block="unobserved",
        )
        if key in ("B027", "history"):
            template = load_template(str(shared.TEMPLATES / "navigation/lobby_battle.png"))
            match = lobby.locate_lobby_text_anchor(
                raw, "lobby_battle", SimpleNamespace(lobby_battle=template),
                reference_size=geometry.REFERENCE_SIZE, content_render=raw,
            )
            row.update(
                recognition_backend=active_backend(), probe=_lobby_battle_candidate(frame, raw),
                threshold=lobby._BATTLE_THRESHOLD, status="hit" if match else "miss",
                candidates=[dict(point=geometry.to_render_point(match.center),
                                 score=float(match.score))] if match else [],
            )
    return rows


def forbidden(*args, **kwargs):
    raise RuntimeError("live backend forbidden")


def shop(device):
    frames, actions, sources = [], [], {}
    report = dict(frames=frames, actions=actions, receipts=[])
    original_log = shared.Runtime.log

    def record_log(runtime, message, **kwargs):
        for key, token in (("bottom", "批次底部=扫描完成"), ("home", " 收尾=已回到首页")):
            if token in message:
                report["receipts"].append(dict(frame=len(frames), receipt=key))
        return original_log(runtime, message, **kwargs)

    original = shared._run_replay

    class Recorder(Mock):
        def _execute_mock_call(self, *args, **kwargs):
            method = self._mock_name
            if method == "capture_content":
                image = super()._execute_mock_call(*args, **kwargs)
                sha = digest(image)
                page, source, info = sources[sha]
                if actions and page == "lobby":
                    page = "returned"
                frames.append(dict(frame=len(frames) + 1, device=device, page=page,
                                   source=source, **info))
                return image
            if method in ("click_content", "swipe_content", "back", "wake_content"):
                event = dict(frame=len(frames), page=frames[-1]["page"], kind=method)
                if method == "swipe_content":
                    event.update(start=args[0], end=args[1], duration_ms=args[2])
                elif args:
                    event.update(point=args[0])
                actions.append(event)
            return super()._execute_mock_call(*args, **kwargs)

    def replay(patch, folder, route, stages, **options):
        for stage in stages:
            info = describe(stage.frame)
            source = next(key for key, image in shared._FRAME_CACHE.items() if image is stage.frame)
            sources.setdefault(info["sha256"], (stage.name, source, info))
        result, logs, inputs, reads = original(patch, folder, route, stages, **options)
        for event, (page, action) in zip(actions, inputs, strict=True):
            assert event["page"] == page
            event["action"] = action
        report.update(
            friendship=options["params"]["friendship_enabled"], limit=options["max_cycles"],
            completed=result.completed_cycles, warning=result.closeout_warning,
            bottom=sum("批次底部=扫描完成" in line for line in logs),
            home=sum(" 收尾=已回到首页" in line for line in logs),
            templates={p.as_posix(): hashlib.sha256((shared.TEMPLATES / p).read_bytes()).hexdigest()
                       for p in set(reads)},
        )
        return result, logs, inputs, reads

    with TemporaryDirectory() as folder, pytest.MonkeyPatch.context() as patch:
        patch.setattr(main, "Epic7Window", forbidden)
        patch.setattr(main, "Epic7PcWindow", forbidden)
        patch.setattr(shared.Runtime, "log", record_log)
        patch.setattr(shared, "Mock", Recorder)
        patch.setattr(shared, "_run_replay", replay)
        gate.test_default_shop_drag_and_return_without_old_canvas(patch, Path(folder), device)
    return report


def export():
    if not __debug__:
        raise RuntimeError("assertions required")
    data = {}
    for device in DEVICES:
        with matching_backend(device), pytest.MonkeyPatch.context() as patch:
            patch.setattr(shared, "_FRAME_CACHE", {})
            data[device] = dict(shop=shop(device), **observe(device))
    return json.loads(json.dumps(data, allow_nan=False))

def valid_digest(value):
    return isinstance(value, str) and re.fullmatch("[0-9a-f]{64}", value) is not None


def valid_score(value):
    return type(value) in (float, int) and 0 <= value <= 1


def valid_point(point):
    return (isinstance(point, list) and len(point) == 2 and all(type(x) is int for x in point)
            and geometry.is_content_point(tuple(point)))


def check_frame(row, path):
    for key in ("archive", "sha256"):
        if not valid_digest(row[key]):
            raise ValueError(f"{path}/{key}")
    if row["padding"] not in ("blank", "incomparable") or type(row["frame"]) is not int:
        raise ValueError(f"{path}/padding or frame")


def check_lobby(row, path, device):
    if row["recognition_backend"] != device:
        raise ValueError(f"{path}/recognition_backend")
    if not valid_score(row["threshold"]) or not row["threshold"]:
        raise ValueError(f"{path}/threshold")
    if not isinstance(row["candidates"], list):
        raise ValueError(f"{path}/candidates")
    for candidate in row["candidates"]:
        if not valid_point(candidate["point"]) or not valid_score(candidate["score"]):
            raise ValueError(f"{path}/candidates")
    probe = row["probe"]
    if not probe["compatibility_status"] or type(probe["compatible_roi_exact_pixels"]) is not bool:
        raise ValueError(f"{path}/probe")
    for name in ("legacy", "compatible_roi", "clipped"):
        result = probe[name]
        if result is not None and not (
            valid_score(result["score"]) and valid_point(result["point_in_content"])
            and type(result["scale"]) in (int, float) and 0 < result["scale"] < math.inf
        ):
            raise ValueError(f"{path}/probe/{name}")


def validate(data):
    for device in DEVICES:
        rows = data[device]
        for key in regions(device):
            row = rows[key]
            path = f"{device}/{key}"
            check_frame(row, path)
            if not valid_digest(row["pixels"]) or not row["page"] or not row["block"]:
                raise ValueError(f"{path}/pixels or page or block")
            for field, size in (("bounded_size", 2), ("visible", 4), ("rect", 4)):
                values = row[field]
                if (not isinstance(values, list) or len(values) != size
                        or any(type(v) is not int for v in values) or min(values[-2:]) <= 0):
                    raise ValueError(f"{path}/{field}")
            if row["default_roi"] is not None or key not in ("A008", "A153", "B029"):
                if not valid_digest(row["default_roi"]):
                    raise ValueError(f"{path}/default_roi")
            if key not in ("B027", "history") and row["status"] != "crop_only":
                raise ValueError(f"{path}/status")
            if row["device"] != device or row["frame"] != 1 or not row["sha256"]:
                raise ValueError(f"{device}/{key}/identity")
            for field in ("rect", "visible", "pixels", "source", "padding", "archive", "status"):
                if not row[field]:
                    raise ValueError(f"{device}/{key}/{field}")
            if not {"default_roi", "bounded_size", "page", "block"} <= row.keys():
                raise ValueError(f"{device}/{key}/missing fields")
            if key in ("B027", "history"):
                if not row["probe"] or row["status"] not in ("hit", "miss") or not row["threshold"]:
                    raise ValueError(f"{device}/{key}/status")
                if (row["status"] == "hit") != bool(row["candidates"]):
                    raise ValueError(f"{device}/{key}/candidates")
                check_lobby(row, path, device)
                # B027 has no center correction. One match must prove both facts.
                if key == "B027" and row["status"] == "hit":
                    left, top, width, height = row["visible"]
                    if not any(
                        item["score"] >= row["threshold"]
                        and left <= item["point"][0] < left + width
                        and top <= item["point"][1] < top + height
                        for item in row["candidates"]
                    ):
                        raise ValueError(f"{path}/candidates: no qualifying visible hit")
        shop_row = rows["shop"]
        if not shop_row["templates"] or not shop_row["frames"]:
            raise ValueError(f"{device}/shop/missing evidence")
        if not isinstance(shop_row["templates"], dict) or not all(
            name and valid_digest(value) for name, value in shop_row["templates"].items()
        ):
            raise ValueError(f"{device}/shop/templates")
        for field, expected in dict(friendship="no", limit=0, completed=0, warning=None,
                                    bottom=1, home=1).items():
            if type(shop_row[field]) is not type(expected) or shop_row[field] != expected:
                raise ValueError(f"{device}/shop/{field}")
        pages = []
        for index, frame in enumerate(shop_row["frames"], 1):
            frame_path = f"{device}/shop/frames/{index}"
            for field in ("source", "padding", "archive", "sha256", "frame", "device", "page"):
                if field not in frame:
                    raise ValueError(f"{frame_path}/{field}")
            check_frame(frame, frame_path)
            source = frame["source"]
            if not isinstance(source, list) or len(source) != 2 or not all(
                isinstance(item, str) and item.strip() for item in source
            ):
                raise ValueError(f"{device}/shop/frames/{index}/source")
            if frame["device"] != device or frame["frame"] != index or not frame["sha256"]:
                raise ValueError(f"{device}/shop/frames/{index}/device or frame")
            if not pages or pages[-1] != frame["page"]:
                pages.append(frame["page"])
        if pages != ["lobby", "top", "moving", "bottom", "menu", "returned"]:
            raise ValueError(f"{device}/shop/frames/pages")
        for field in ("actions", "receipts"):
            for item in shop_row[field]:
                number = item["frame"]
                if type(number) is not int or not 1 <= number <= len(shop_row["frames"]):
                    raise ValueError(f"{device}/shop/{field}/frame")
        receipts = [(item["receipt"], shop_row["frames"][item["frame"] - 1]["page"])
                    for item in shop_row["receipts"]]
        if receipts != [("bottom", "bottom"), ("home", "returned")]:
            raise ValueError(f"{device}/shop/receipts {receipts}")
        if [a["action"] for a in shop_row["actions"]] != [
            "进入秘密商店", "shop-scroll-bottom", "open-quick-menu", "go-tavern",
        ]:
            raise ValueError(f"{device}/shop/actions")
        for action, page in zip(shop_row["actions"], ("lobby", "top", "bottom", "menu"), strict=True):
            kind = "swipe_content" if page == "top" else "click_content"
            if action["page"] != page or action["kind"] != kind or action["frame"] < 1:
                raise ValueError(f"{device}/shop/actions/{page}")
            if action["page"] != shop_row["frames"][action["frame"] - 1]["page"]:
                raise ValueError(f"{device}/shop/actions/page")
            if action["kind"] == "swipe_content":
                points = [action["start"], action["end"]]
                if type(action["duration_ms"]) is not int or action["duration_ms"] <= 0:
                    raise ValueError(f"{device}/shop/duration_ms")
            else:
                points = [action["point"]]
            if not all(valid_point(p) for p in points):
                raise ValueError(f"{device}/shop/actions/point")


def compare(old, new):
    failures, review = [], []

    def walk(path, a, b):
        if isinstance(a, dict) and isinstance(b, dict):
            for key in sorted(a.keys() | b.keys()):
                if key not in a or key not in b:
                    failures.append(f"{path}/{key} missing in {'baseline' if key not in a else 'candidate'}")
                else:
                    walk(f"{path}/{key}", a[key], b[key])
        elif isinstance(a, list) and isinstance(b, list):
            if len(a) != len(b):
                failures.append(f"{path} count {len(a)} -> {len(b)}")
            for i, (left, right) in enumerate(zip(a, b, strict=False), 1):
                walk(f"{path}/{i}", left, right)
        elif type(a) is not type(b) or a != b:
            parts = path.split("/")
            edge = len(parts) > 2 and parts[2] in {"B007", "B025", "B027", "B029", "B038", "A008", "A153"}
            geometry_change = "/bounded_size/" in path or "/rect/" in path or "/visible/" in path or path.endswith(("/pixels", "/default_roi"))
            target = review if edge and geometry_change else failures
            target.append(f"{path} {a!r} -> {b!r}")

    for label, data in (("baseline", old), ("candidate", new)):
        try:
            validate(data)
        except (KeyError, TypeError, ValueError, IndexError) as error:
            failures.append(f"{label} invalid: {error}")
    walk("", old, new)
    return (1 if failures else 2 if review else 0), failures + review


def cli():
    parser = argparse.ArgumentParser()
    commands = parser.add_subparsers(required=True, dest="command")
    commands.add_parser("export").add_argument("output", type=Path)
    diff = commands.add_parser("compare")
    diff.add_argument("baseline", type=Path)
    diff.add_argument("candidate", type=Path)
    args = parser.parse_args()
    if args.command == "export":
        cv2.setNumThreads(1)
        data = export()
        validate(data)
        payload = json.dumps(data, ensure_ascii=False, sort_keys=True, indent=2, allow_nan=False)
        with args.output.open("x", encoding="utf-8") as stream:
            stream.write(payload)
        print(args.output)
        return 0
    code, differences = compare(*(json.loads(p.read_text(encoding="utf-8"))
                                  for p in (args.baseline, args.candidate)))
    print(*differences or ["identical observed fields"], sep="\n")
    return code


if __name__ == "__main__":
    raise SystemExit(cli())
