"""Manual installation filename hints, not device discovery or support claims."""
from __future__ import annotations

# 秘密商店实跑默认直接无损 Raw；0 显式关闭。其他模拟器路线仍用公共 PNG。
SHOP_ADB_RAW_TRIAL_ENV = "EPIC7_SHOP_ADB_RAW_TRIAL"

# Used only inside a directory explicitly selected by the user.
EMULATOR_BRANDS = {
    "ldplayer": ("雷电", ("adb.exe",)),
    "mumu": ("MuMu", ("adb.exe", "adb_server.exe")),
    "bluestacks": ("蓝叠", ("hd-adb.exe", "adb.exe")),
    "nox": ("夜神", ("nox_adb.exe", "adb.exe")),
    "memu": ("逍遥", ("adb.exe",)),
    "androws": ("腾讯应用宝", ("adb.exe",)),
    "avd": ("Android Studio 模拟器", ("adb.exe",)),
}


def discovery_executable_names(brand: str) -> frozenset[str]:
    if brand:
        return frozenset(EMULATOR_BRANDS[brand][1])
    return frozenset(name for _, names in EMULATOR_BRANDS.values() for name in names)
