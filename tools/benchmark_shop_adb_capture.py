"""Read-only local experiment for PNG vs raw/gzip Android capture.

Run only with an explicitly chosen device and physical display. Do not import
this into the runtime: it sends no input, loads no route and does not select
a production backend. For useful pixel comparison, keep a static shop screen.

AOSP screencap writes width, height, pixel format, color space and then packed
rows: https://android.googlesource.com/platform/frameworks/base/+/refs/heads/main/cmds/screencap/screencap.cpp#270
Only its modern RGBA8888/sRGB opaque variant is supported here. A valid raw
capture is not sufficient to assume equivalence with PNG or a speedup on any
particular emulator; those must be measured with this experiment.
"""

from argparse import ArgumentParser
from collections import Counter
from dataclasses import dataclass
from math import ceil, isfinite
from pathlib import Path
import re
from statistics import median
from struct import Struct
import subprocess
import sys
from time import perf_counter
import zlib

import cv2
import numpy as np

if __package__:
    from auto_game_unified.core.adb_raw_frame import RawFrameError, decode_opaque_rgba_bgr
else:
    # Keep the standalone read-only CLI invocable by its file path.
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
    from core.adb_raw_frame import RawFrameError, decode_opaque_rgba_bgr


WIDTH, HEIGHT = 1920, 1080
_RAW_HEADER = Struct("<IIII")
_PNG_SIZE = Struct(">II")
_RAW_BYTES = _RAW_HEADER.size + WIDTH * HEIGHT * 4
# A valid gzip stream can be slightly larger than its uncompressed payload.
_GZIP_LIMIT = _RAW_BYTES + 64 * 1024
_TIMEOUT_SECONDS = 5.0
_TRANSPORTS = ("png", "raw", "gzip")


class CaptureFailure(RuntimeError):
    """The experiment did not obtain a usable frame using the chosen transport."""


@dataclass(frozen=True)
class CaptureSample:
    pixels: np.ndarray
    transport: str
    elapsed_seconds: float
    adb_seconds: float
    decode_seconds: float
    fallback_reason: str | None = None


def _command(adb: str, serial: str, display_id: str, transport: str) -> list[str]:
    if not serial or serial.startswith("-") or any(
        ch.isspace() or not ch.isprintable() for ch in serial
    ):
        raise ValueError("an explicit, nonempty adb device serial is required")
    if re.fullmatch(r"[0-9]{1,20}", display_id) is None:
        raise ValueError("physical display ID must be a decimal integer")
    display = int(display_id)
    if display >= 2**64:
        raise ValueError("physical display ID exceeds uint64")
    base = [adb, "-s", serial, "exec-out"]
    if transport == "gzip":
        # Only validated, canonical decimal data is interpolated into the shell.
        # If this shell lacks pipefail/gzip, the diagnostic uses a fresh PNG.
        # AOSP adb treats the first exec-out argument as the raw command;
        # any subsequent arguments are shell-escaped. Send one argument.
        return base + [f"set -o pipefail; screencap -d {display} | gzip -1"]
    if transport not in ("raw", "png"):
        raise ValueError("unknown capture transport")
    return base + ["screencap", "-d", str(display)] + (["-p"] if transport == "png" else [])


def _inflate_gzip(payload: bytes) -> bytes:
    if not 0 < len(payload) <= _GZIP_LIMIT:
        raise CaptureFailure("gzip payload size")
    try:
        decoder = zlib.decompressobj(wbits=31)
        data = decoder.decompress(payload, _RAW_BYTES + 1)
    except zlib.error as error:
        raise CaptureFailure("invalid gzip stream") from error
    if (
        len(data) != _RAW_BYTES or not decoder.eof
        or decoder.unused_data or decoder.unconsumed_tail
    ):
        raise CaptureFailure("gzip output shape or trailing data")
    return data


def _decode_rgb(payload: bytes, transport: str) -> np.ndarray:
    if transport == "png":
        if (
            not 33 <= len(payload) <= _GZIP_LIMIT
            or payload[:16] != b"\x89PNG\r\n\x1a\n\x00\x00\x00\x0dIHDR"
            or _PNG_SIZE.unpack_from(payload, 16) != (WIDTH, HEIGHT)
        ):
            raise CaptureFailure("unsupported PNG header/dimensions")
        try:
            bgr = cv2.imdecode(np.frombuffer(payload, dtype=np.uint8), cv2.IMREAD_COLOR)
        except cv2.error as error:
            raise CaptureFailure("invalid PNG image") from error
        if bgr is None or bgr.dtype != np.uint8 or bgr.shape != (HEIGHT, WIDTH, 3):
            raise CaptureFailure("invalid PNG image")
        return cv2.cvtColor(bgr, cv2.COLOR_BGR2RGB)
    if transport == "gzip":
        payload = _inflate_gzip(payload)
    elif transport != "raw":
        raise ValueError("unknown capture transport")
    try:
        return cv2.cvtColor(decode_opaque_rgba_bgr(payload, (WIDTH, HEIGHT)), cv2.COLOR_BGR2RGB)
    except (RawFrameError, cv2.error) as error:
        raise CaptureFailure(str(error)) from error


def _capture(adb, serial, display_id, transport, *, runner, clock) -> CaptureSample:
    command = _command(adb, serial, display_id, transport)
    start = clock()
    try:
        result = runner(
            command, capture_output=True, check=False, timeout=_TIMEOUT_SECONDS,
        )
    except subprocess.TimeoutExpired as error:
        raise CaptureFailure("adb capture timeout") from error
    except OSError as error:
        raise CaptureFailure("adb capture unavailable") from error
    transfer_end = clock()
    if result.returncode != 0:
        raise CaptureFailure("adb capture command failed")
    if result.stderr:
        raise CaptureFailure("adb capture reported a diagnostic")
    rgb = _decode_rgb(result.stdout, transport)
    end = clock()
    if not all(isfinite(v) for v in (start, transfer_end, end)) or not start <= transfer_end <= end:
        raise ValueError("invalid timing clock")
    return CaptureSample(rgb, transport, end - start, transfer_end - start, end - transfer_end)


def capture_sample(adb, serial, display_id, transport, *, runner=subprocess.run, clock=perf_counter):
    """Opt-in trial. If unsupported, only a newly captured same-display PNG may return."""
    start = clock()
    try:
        return _capture(adb, serial, display_id, transport, runner=runner, clock=clock)
    except CaptureFailure as error:
        if transport == "png":
            raise
        fallback = _capture(adb, serial, display_id, "png", runner=runner, clock=clock)
        return CaptureSample(
            fallback.pixels, "png", clock() - start,
            fallback.adb_seconds, fallback.decode_seconds, str(error),
        )


def main(argv=None) -> int:
    parser = ArgumentParser(description=__doc__)
    parser.add_argument("--adb", default="adb")
    parser.add_argument("--serial", required=True)
    parser.add_argument("--display-id", required=True, help="explicit physical display ID, decimal")
    parser.add_argument("--candidate", choices=("raw", "gzip"), required=True)
    parser.add_argument("--samples", type=int, default=30, help="1..200 alternating PNG/candidate pairs")
    args = parser.parse_args(argv)
    if not 1 <= args.samples <= 200:
        parser.error("--samples must be between 1 and 200")
    try:
        _command(args.adb, args.serial, args.display_id, args.candidate)
    except ValueError as error:
        parser.error(str(error))

    png_samples, candidate_samples, fallback_seconds = [], [], []
    fallback_reasons = Counter()
    exact_pairs = 0
    try:
        for i in range(args.samples):
            order = ("png", args.candidate) if i % 2 == 0 else (args.candidate, "png")
            samples = {
                t: capture_sample(args.adb, args.serial, args.display_id, t) for t in order
            }
            png, candidate = samples["png"], samples[args.candidate]
            if candidate.fallback_reason is not None:
                fallback_seconds.append(candidate.elapsed_seconds)
                fallback_reasons[candidate.fallback_reason] += 1
                continue
            png_samples.append((png.elapsed_seconds, png.adb_seconds, png.decode_seconds))
            candidate_samples.append((candidate.elapsed_seconds, candidate.adb_seconds, candidate.decode_seconds))
            exact_pairs += int(np.array_equal(png.pixels, candidate.pixels))
    except CaptureFailure as error:
        print(f"Capture test failed: {error}")
        return 1

    def report(label, values):
        if values:
            p95 = sorted(values)[ceil(len(values) * 0.95) - 1]
            print(f"{label}: n={len(values)}, P50={median(values) * 1000:.1f}ms, P95={p95 * 1000:.1f}ms")

    for label, captured in (("PNG (candidate-success pairs)", png_samples), (args.candidate, candidate_samples)):
        for index, stage in enumerate(("total", "adb + device capture/encode + transfer", "local decode + RGB")):
            report(f"{label} / {stage}", [sample[index] for sample in captured])
    report("failed candidate + fresh PNG", fallback_seconds)
    for reason, count in fallback_reasons.items():
        print(f"Fallback {count}: {reason}")
    print(f"Exact RGB pairs: {exact_pairs}/{len(candidate_samples)} (animation can make consecutive frames differ)")
    # Transport support requires all requested pairs. Timing or equality alone
    # cannot certify gameplay behavior, and this command never activates it.
    if len(candidate_samples) != args.samples:
        return 2
    if exact_pairs != len(candidate_samples):
        return 3  # Compare static screenshots again; equivalence was not established.
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
