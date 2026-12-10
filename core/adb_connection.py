"""Explicit local ADB connection configuration, shared by detection and worker."""
from __future__ import annotations

from dataclasses import asdict, dataclass
import json
import os
from pathlib import Path
import re


CONNECTION_ENV = "EPIC7_ADB_CONNECTION"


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

    def __post_init__(self) -> None:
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
        if not isinstance(self.expected_boot_identity, str) or (self.expected_boot_identity and (
            not re.fullmatch(r"[0-9a-f]{64}", self.expected_boot_identity)
            or not self.serial or not self.expected_package
        )):
            raise ValueError("安卓启动身份无效")

    @classmethod
    def manual(cls, adb_path: str, serial: str, server_port: int | None = None) -> AdbConnection:
        serial = serial.strip()
        if serial and not (is_loopback_serial(serial) or re.fullmatch(r"emulator-[0-9]{1,5}", serial)):
            raise ValueError("手动设备地址仅支持 127.0.0.1:端口 或 emulator-编号")
        if not adb_path.strip() and (serial or server_port is not None):
            raise ValueError("手动连接请同时指定 ADB 程序路径")
        return cls(adb_path.strip(), serial, server_port)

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
