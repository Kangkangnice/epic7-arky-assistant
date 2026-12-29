"""Install one reviewed Dev artifact on a specified USB phone."""
import argparse
import os
import re
import subprocess
import tempfile
from hashlib import sha256
from pathlib import Path


def select(devices, serial, model):
    rows = [line.split() for line in devices.splitlines() if line.split()[:1] == [serial]]
    if (not re.fullmatch(r"[A-Za-z0-9_-]+", serial) or serial.startswith(("emulator-", "adb-"))
            or not model.strip() or len(rows) != 1 or rows[0][1:2] != ["device"]
            or "model:" + model not in rows[0]):
        raise ValueError("需要唯一、已授权且型号相符的 USB 手机")
    ids = [part[13:] for part in rows[0] if part.startswith("transport_id:")]
    if len(ids) != 1 or not ids[0].isdigit() or int(ids[0]) <= 0:
        raise ValueError("传输身份缺失")
    return ids[0]


def install(serial, model, apk, expected):
    candidate = Path(apk).read_bytes()
    if sha256(candidate).hexdigest() != expected.lower():
        raise ValueError("与验收包摘要不符")
    sdk = Path(os.environ["ANDROID_HOME"])
    adb = sdk / "platform-tools/adb.exe"

    def identify():
        devices = subprocess.check_output([adb, "devices", "-l"], encoding="utf8")
        identity = select(devices, serial, model)
        if subprocess.check_output([adb, "-d", "get-serialno"], encoding="utf8").strip() != serial:
            raise ValueError("USB 手机身份不符")
        return identity

    transport = identify()

    def run(*args):
        return subprocess.check_output([adb, "-t", transport, *args], encoding="utf8").strip()

    def prop(key):
        return run("shell", "getprop", key)

    if (prop("ro.product.cpu.abi") != "arm64-v8a" or int(prop("ro.build.version.sdk")) < 30
            or prop("ro.kernel.qemu") == "1" or prop("ro.boot.qemu") == "1"):
        raise ValueError("需要 Android 11+ ARM64 手机")
    if run("shell", "getconf", "PAGE_SIZE") != "4096":
        raise ValueError("当前原生库仅允许 4 KB 内存页")
    print(run("shell", "df", "-h", "/data"))
    with tempfile.TemporaryDirectory() as tmp:
        copy = Path(tmp) / "reviewed.apk"
        copy.write_bytes(candidate)
        identity = subprocess.check_output(
            [sdk / "build-tools/35.0.0/aapt.exe", "dump", "badging", copy], encoding="utf8")
        if ("package: name='dev.arky.phase1' " not in identity
                or "launchable-activity: name='dev.arky.MainActivity'" not in identity
                or "native-code: 'arm64-v8a'" not in identity):
            raise ValueError("Dev 包身份不符")
        if identify() != transport or sha256(copy.read_bytes()).hexdigest() != expected.lower():
            raise ValueError("传输目标或安装包已更换")
        if "Success" not in run("install", "-r", copy):
            raise RuntimeError("Dev 安装未确认")
    if identify() != transport:
        raise ValueError("手机已重连，请手动启动")
    print(run("shell", "am", "start", "-W", "-n", "dev.arky.phase1/dev.arky.MainActivity"))


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("serial")
    parser.add_argument("model")
    parser.add_argument("apk", type=Path)
    parser.add_argument("expected", help="独立核对的 SHA-256")
    install(**vars(parser.parse_args()))
