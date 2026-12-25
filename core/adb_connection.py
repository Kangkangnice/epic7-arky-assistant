"""Explicit local ADB connection configuration, shared by detection and worker."""
from __future__ import annotations

from dataclasses import asdict, dataclass
import json
import os
from pathlib import Path
import re

from .emulator_rules import EMULATOR_BRANDS


CONNECTION_ENV = "EPIC7_ADB_CONNECTION"
# WindowManager Session identity: object token, owning PID and Android UID.
# Only an in-memory binding is transported from detection to the worker.
WINDOW_SESSION_PATTERN = r"[0-9a-fA-F]{1,16}:[1-9][0-9]{0,10}:(?:u[0-9]{1,10}a[0-9]{1,10}|[0-9]{1,10})"
PNG_FILE_BINDING_PATTERN = rf"[1-9][0-9]{{0,18}}:[0-9]{{1,20}}:{WINDOW_SESSION_PATTERN}"


def is_loopback_serial(serial: str) -> bool:
    match = re.fullmatch(r"127\.0\.0\.1:([0-9]{1,5})", serial)
    return bool(match and 1 <= int(match[1]) <= 65535)


@dataclass(frozen=True)
class AdbConnection:
    adb_path: str = ""
    serial: str = ""
    server_port: int | None = None
    expected_package: str = ""
    expected_boot_identity: str = ""
    discovery_brand: str = ""
    install_directory: str = ""
    png_file_target: str = ""

    def __post_init__(self) -> None:
        if not isinstance(self.discovery_brand, str) or (
            self.discovery_brand and self.discovery_brand not in EMULATOR_BRANDS
        ):
            raise ValueError("模拟器品牌无效")
        if not isinstance(self.install_directory, str) or (self.install_directory and (
            not Path(self.install_directory).is_absolute()
            or Path(self.install_directory).parent == Path(self.install_directory)
        )):
            raise ValueError("安装目录须为模拟器文件夹，不能选择磁盘根目录")
        if (self.discovery_brand or self.install_directory) and (
            self.adb_path or self.serial or self.server_port is not None or self.expected_package
        ):
            raise ValueError("引导式连接与高级手动连接不能同时使用")
        if not isinstance(self.adb_path, str) or (self.adb_path and (
            not Path(self.adb_path).is_absolute() or Path(self.adb_path).suffix.casefold() != ".exe"
        )):
            raise ValueError("ADB 路径须为完整 EXE 文件路径")
        if not isinstance(self.serial, str) or (self.serial and (
            len(self.serial) > 128 or not re.fullmatch(r"[A-Za-z0-9_.:-]+", self.serial)
            or self.serial.startswith("-")
        )):
            raise ValueError("ADB 设备地址无效")
        if self.server_port is not None and (
            type(self.server_port) is not int or not 1 <= self.server_port <= 65535
            or not self.adb_path or not self.serial
        ):
            raise ValueError("独立 ADB 服务需要有效端口、完整 ADB 路径和设备地址")
        if not isinstance(self.expected_package, str):
            raise ValueError("游戏包名无效")
        if self.expected_package and (not self.adb_path or not self.serial):
            raise ValueError("已绑定连接需要完整 ADB 路径和设备编号")
        if not self.expected_package:
            if self.serial and not (is_loopback_serial(self.serial) or re.fullmatch(r"emulator-[0-9]{1,5}", self.serial)):
                raise ValueError("手动设备地址仅支持 127.0.0.1:端口 或 emulator-编号")
            if self.serial and not self.adb_path:
                raise ValueError("手动连接请同时指定 ADB 程序路径")
        if not isinstance(self.expected_boot_identity, str) or (self.expected_boot_identity and (
            not re.fullmatch(r"[0-9a-f]{64}", self.expected_boot_identity)
            or not self.serial or not self.expected_package
        )):
            raise ValueError("安卓启动身份无效")

        if not isinstance(self.png_file_target, str) or (self.png_file_target and (
            not self.expected_boot_identity
            or not re.fullmatch(PNG_FILE_BINDING_PATTERN, self.png_file_target)
        )):
            raise ValueError("文件截图连接身份无效")

    @classmethod
    def manual(cls, adb_path: str, serial: str, server_port: int | None = None) -> AdbConnection:
        serial = serial.strip()
        if serial and not (is_loopback_serial(serial) or re.fullmatch(r"emulator-[0-9]{1,5}", serial)):
            raise ValueError("手动设备地址仅支持 127.0.0.1:端口 或 emulator-编号")
        if not adb_path.strip() and (serial or server_port is not None):
            raise ValueError("手动连接请同时指定 ADB 程序路径")
        return cls(adb_path.strip(), serial, server_port)

    @classmethod
    def guided(cls, brand: str = "", directory: str = "") -> AdbConnection:
        return cls(discovery_brand=brand, install_directory=directory.strip())

    def encode(self) -> str:
        return json.dumps(asdict(self), ensure_ascii=False)

    @classmethod
    def decode(cls, value: str) -> AdbConnection:
        if len(value) > 8192:
            raise ValueError("ADB 连接配置过长")
        data = json.loads(value)
        if not isinstance(data, dict):
            raise ValueError("ADB 连接配置无效")
        try:
            return cls(**data)
        except TypeError as error:
            raise ValueError("ADB 连接配置字段无效") from error


def environment_connection() -> AdbConnection:
    raw = os.environ.get(CONNECTION_ENV)
    return AdbConnection.decode(raw) if raw else AdbConnection()
