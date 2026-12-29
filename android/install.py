"""Install this development APK on one explicitly named USB phone."""
import argparse
import os
import re
import subprocess
from pathlib import Path


def select(devices, serial, model):
    rows = [line.split() for line in devices.splitlines() if line.split()[:1] == [serial]]
    if (not re.fullmatch(r"[A-Za-z0-9_-]+", serial) or serial.startswith("emulator-")
            or len(rows) != 1 or rows[0][1:2] != ["device"] or "model:" + model not in rows[0]):
        raise ValueError("需要唯一、已授权且型号相符的 USB 手机")


def install(serial, model):
    adb = Path(os.environ["ANDROID_HOME"]) / "platform-tools/adb.exe"
    apk = Path(__file__).parent / "build/outputs/apk/debug/ArkyDev-debug.apk"
    devices = subprocess.check_output([adb, "devices", "-l"], encoding="utf8")
    select(devices, serial, model)

    def run(*args):
        return subprocess.check_output([adb, "-s", serial, *args], encoding="utf8").strip()

    def prop(key):
        return run("shell", "getprop", key)

    if (prop("ro.product.cpu.abi") != "arm64-v8a" or int(prop("ro.build.version.sdk")) < 30
            or prop("ro.kernel.qemu") == "1" or prop("ro.boot.qemu") == "1"):
        raise ValueError("需要 Android 11+ ARM64 手机")
    print(run("shell", "df", "-h", "/data"))
    if "Success" not in run("install", "-r", apk):
        raise RuntimeError("Dev 安装未确认")
    print(run("shell", "am", "start", "-W", "-n", "dev.arky.phase1/dev.arky.MainActivity"))


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("serial")
    parser.add_argument("model")
    args = parser.parse_args()
    install(args.serial, args.model)
