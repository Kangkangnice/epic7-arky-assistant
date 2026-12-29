"""Discovery hints, not a claim of device or game compatibility.

Only the discovery layer interprets vendor layouts. ADB transport and
game identity verification remain shared. Source and validation scope:
docs/ARCHITECTURE.md.
"""
from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

# 秘密商店实跑默认直接无损 Raw；0 显式关闭。其他模拟器路线仍用公共 PNG。
SHOP_ADB_RAW_TRIAL_ENV = "EPIC7_SHOP_ADB_RAW_TRIAL"


RULESET_VERSION = 5


@dataclass(frozen=True)
class EmulatorRule:
    key: str
    process_names: tuple[str, ...]
    adb_paths: tuple[str, ...]
    listener_owners: tuple[str, ...] = ()


# Executable names and relative installation layouts are discovery facts.
# No guessed fixed port is contacted from this catalog.
EMULATOR_RULES = (
    EmulatorRule("ldplayer", ("dnplayer.exe", "ldplayer.exe", "ldvboxheadless.exe"),
                 ("adb.exe", "../adb.exe"), ("dnplayer.exe", "ldvboxheadless.exe")),
    EmulatorRule("mumu_legacy", ("nemuplayer.exe", "nemuheadless.exe", "mumuplayer.exe"),
                 ("adb.exe", "vmonitor/bin/adb_server.exe", "../vmonitor/bin/adb_server.exe",
                  "MuMu/emulator/nemu/vmonitor/bin/adb_server.exe"),
                 ("nemuheadless.exe",)),
    EmulatorRule("mumu_nx", ("mumunxdevice.exe", "mumunxmain.exe"),
                 ("adb.exe", "../../../nx_main/adb.exe", "../nx_main/adb.exe"), ("mumunxdevice.exe",)),
    EmulatorRule("bluestacks", ("hd-player.exe", "bluestacks.exe", "bluestacksgp.exe"),
                 ("HD-Adb.exe", "Engine/ProgramFiles/HD-Adb.exe", "adb.exe"),
                 ("hd-player.exe",)),
    EmulatorRule("nox", ("nox.exe", "noxvmhandle.exe"),
                 ("nox_adb.exe", "adb.exe", "../nox_adb.exe"),
                 ("nox.exe", "noxvmhandle.exe")),
    EmulatorRule("memu", ("memu.exe", "memuheadless.exe"),
                 ("adb.exe", "../adb.exe"), ("memu.exe", "memuheadless.exe")),
    EmulatorRule("avd", ("qemu-system-x86_64.exe", "qemu-system-aarch64.exe"),
                 ("../../../platform-tools/adb.exe",)),
    EmulatorRule("androws", ("androws.exe",), ("adb.exe",)),
)


# UI labels and underlying discovery families share one catalog.
EMULATOR_BRANDS = {
    "ldplayer": ("雷电", ("ldplayer",)),
    "mumu": ("MuMu", ("mumu_legacy", "mumu_nx")),
    "bluestacks": ("蓝叠", ("bluestacks",)),
    "nox": ("夜神", ("nox",)),
    "memu": ("逍遥", ("memu",)),
    "androws": ("腾讯应用宝", ("androws",)),
    "avd": ("Android Studio 模拟器", ("avd",)),
}


def discovery_families(brand: str) -> tuple[str, ...]:
    return EMULATOR_BRANDS[brand][1] if brand else ()


def discovery_executable_names(brand: str) -> frozenset[str]:
    families = discovery_families(brand)
    return frozenset(
        Path(path).name.casefold()
        for rule in EMULATOR_RULES if not families or rule.key in families
        for path in rule.adb_paths
    )


def rule_for_process(name: str) -> EmulatorRule | None:
    key = name.casefold()
    return next((rule for rule in EMULATOR_RULES if key in rule.process_names), None)


def adb_paths_for_process(executable: Path) -> tuple[Path, ...]:
    rule = rule_for_process(executable.name)
    if rule is None:
        return ()
    return tuple(executable.parent / path for path in rule.adb_paths)


def listener_process_names() -> frozenset[str]:
    return frozenset(name for rule in EMULATOR_RULES for name in rule.listener_owners)
