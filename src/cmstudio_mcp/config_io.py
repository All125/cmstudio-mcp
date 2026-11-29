from __future__ import annotations

import os
import re
import tempfile
from datetime import datetime
from pathlib import Path

from serial.tools import list_ports


DEFAULT_ROOT = Path(os.environ.get("CMSTUDIO_ROOT", r"D:\CMStudio")).resolve()
DEFAULT_INI_PATH = Path(os.environ.get("CMSTUDIO_INI", str(DEFAULT_ROOT / "CMStudio.ini")))
ENCODING = "gbk"
comports = list_ports.comports
ALLOWED_CONFIG_KEYS = frozenset({
    "Model", "Line", "Control", "Manual", "MubIO", "DataStream", "CPUView",
    "CommPort", "Font", "ISFile", "WindowState", "XBUS", "Assembler",
    "AutoComment", "uMLen", "Logic",
})


def decode_gbk(path: Path) -> str:
    return path.read_bytes().decode(ENCODING, errors="strict")


def atomic_write_bytes(path: Path, data: bytes) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    descriptor, temporary_name = tempfile.mkstemp(prefix=f".{path.name}.", suffix=".tmp", dir=path.parent)
    temporary_path = Path(temporary_name)
    try:
        with os.fdopen(descriptor, "wb") as stream:
            stream.write(data)
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(temporary_path, path)
    finally:
        temporary_path.unlink(missing_ok=True)


def create_backup(path: Path, data: bytes) -> Path:
    stamp = datetime.now().strftime("%Y%m%d_%H%M%S_%f")
    backup_path = path.with_name(f"{path.name}.{stamp}.bak")
    atomic_write_bytes(backup_path, data)
    return backup_path


def parse_config(text: str) -> dict[str, str]:
    result: dict[str, str] = {}
    section = ""
    for raw_line in text.replace("\r\n", "\n").replace("\r", "\n").split("\n"):
        line = raw_line.strip()
        if not line or line.startswith((";", "#")):
            continue
        if line.startswith("[") and line.endswith("]"):
            section = line[1:-1].strip()
            continue
        if section != "Config" or "=" not in raw_line:
            continue
        key, value = raw_line.split("=", 1)
        result[key.strip()] = value.strip()
    return result


class ConfigStore:
    def __init__(self, path: str | Path = DEFAULT_INI_PATH):
        self.path = Path(path)

    def read(self) -> dict[str, str]:
        if not self.path.is_file():
            raise FileNotFoundError(f"配置文件不存在: {self.path}")
        return parse_config(decode_gbk(self.path))

    def update(self, updates: dict[str, str], backup: bool = True) -> dict:
        return preserve_ini_and_write(self.path, updates, backup=backup)


def preserve_ini_and_write(
    path: str | Path,
    updates: dict[str, str],
    backup: bool = True,
) -> dict:
    ini_path = Path(path)
    if not ini_path.is_file():
        raise FileNotFoundError(f"配置文件不存在: {ini_path}")
    if not isinstance(updates, dict):
        raise TypeError("updates 必须是 dict[str, str]")
    unknown = sorted(set(updates) - ALLOWED_CONFIG_KEYS)
    if unknown:
        raise ValueError(f"不支持的配置键: {', '.join(unknown)}")
    for key, value in updates.items():
        if not isinstance(value, str):
            raise TypeError(f"配置值 {key} 必须是字符串")
        if any(character in value for character in "\r\n\x00"):
            raise ValueError(f"配置值 {key} 不能包含换行或 NUL")
        if key == "Line" and value not in ("在线", "搭建"):
            raise ValueError("Line 仅支持实测值: 在线 / 搭建")

    original_bytes = ini_path.read_bytes()
    original_text = original_bytes.decode(ENCODING, errors="strict")
    newline = "\r\n" if "\r\n" in original_text else "\n"
    normalized = original_text.replace("\r\n", "\n").replace("\r", "\n")
    output_lines: list[str] = []
    section = ""
    seen: set[str] = set()
    config_found = False
    insert_at: int | None = None

    for line in normalized.split("\n"):
        stripped = line.strip()
        if stripped.startswith("[") and stripped.endswith("]"):
            if section == "Config" and insert_at is None:
                insert_at = len(output_lines)
            section = stripped[1:-1].strip()
            if section == "Config":
                config_found = True
        if section == "Config" and "=" in line and not stripped.startswith((";", "#")):
            key = line.split("=", 1)[0].strip()
            if key in updates:
                line = f"{key}={updates[key]}"
                seen.add(key)
        output_lines.append(line)

    if section == "Config" and insert_at is None:
        insert_at = len(output_lines)
    if not config_found:
        if output_lines and output_lines[-1] != "":
            output_lines.append("")
        output_lines.append("[Config]")
        insert_at = len(output_lines)
    assert insert_at is not None
    for key, value in updates.items():
        if key not in seen:
            output_lines.insert(insert_at, f"{key}={value}")
            insert_at += 1

    new_text = newline.join(output_lines)
    new_bytes = new_text.encode(ENCODING, errors="strict")
    changed = new_bytes != original_bytes
    backup_path = None
    if changed and backup:
        backup_path = create_backup(ini_path, original_bytes)
    if changed:
        atomic_write_bytes(ini_path, new_bytes)
    return {
        "path": str(ini_path.resolve()),
        "changed": changed,
        "backup_path": str(backup_path.resolve()) if backup_path else None,
        "config": parse_config(new_text),
        "encoding": ENCODING,
        "newline": "CRLF" if newline == "\r\n" else "LF",
    }


def is_cp210x(description: str, manufacturer: str, hwid: str) -> bool:
    combined = f"{description} {manufacturer} {hwid}".upper()
    return any(token in combined for token in ("CP210", "SILABS", "VID_10C4", "VID:10C4"))


def list_serial_ports() -> list[dict]:
    result = []
    for port in comports():
        description = port.description or ""
        manufacturer = port.manufacturer or ""
        hwid = port.hwid or ""
        result.append({
            "device": port.device,
            "port": port.device,
            "description": description,
            "manufacturer": manufacturer,
            "hwid": hwid,
            "vid": f"{port.vid:04X}" if port.vid is not None else None,
            "pid": f"{port.pid:04X}" if port.pid is not None else None,
            "is_cp210x": is_cp210x(description, manufacturer, hwid),
        })
    return sorted(result, key=lambda item: item["port"])
