from __future__ import annotations

import hashlib
import os
import re
from pathlib import Path

from .config_io import ENCODING, atomic_write_bytes, create_backup


DEFAULT_ROOT = Path(os.environ.get("CMSTUDIO_ROOT", r"D:\CMStudio")).resolve()
MICRO_LINE_COUNT = 2048
ALLOWED_SUFFIXES = frozenset({".asm", ".is"})
LOAD_PATTERN = re.compile(r"^\s*#LOAD\s+[\"']?([^\"'\s]+)[\"']?", re.IGNORECASE | re.MULTILINE)
SET_PATTERN = re.compile(r"^\s*(#SET\s+[^\r\n]+)", re.IGNORECASE | re.MULTILINE)
UNUSED_PATTERN = re.compile(r"^\s*\+1\s+<未使用>\s*$")
MICRO_PATTERN = re.compile(
    r"^(?P<next>\+1|[0-9A-Fa-f]{4})\s*(?P<mh>[0-9A-Fa-f]{2})"
    r"\s*(?P<mm>[0-9A-Fa-f]{2})\s*(?P<ml>[0-9A-Fa-f]{2})(?P<comment>.*)$"
)


def sha256(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def normalize_crlf(content: str) -> str:
    if "\x00" in content:
        raise ValueError("文件内容不能包含 NUL")
    return content.replace("\r\n", "\n").replace("\r", "\n").replace("\n", "\r\n")


class ExperimentFileTools:
    def __init__(self, root: str | Path = DEFAULT_ROOT):
        self.root = Path(root).resolve()

    def resolve_path(self, path: str | Path, suffix: str | None = None) -> Path:
        candidate = Path(path)
        resolved = (candidate if candidate.is_absolute() else self.root / candidate).resolve()
        if not resolved.is_relative_to(self.root):
            raise ValueError(f"路径超出合法实验目录: {resolved}")
        if resolved == self.root:
            raise ValueError("必须指定实验文件，不能直接使用根目录")
        expected = suffix.lower() if suffix else None
        allowed = {expected} if expected else ALLOWED_SUFFIXES
        if resolved.suffix.lower() not in allowed:
            raise ValueError(f"仅允许 {', '.join(sorted(allowed))} 文件: {resolved}")
        return resolved

    def read_bytes(self, path: str | Path, suffix: str) -> bytes:
        resolved = self.resolve_path(path, suffix)
        if not resolved.is_file():
            raise FileNotFoundError(f"实验文件不存在: {resolved}")
        return resolved.read_bytes()

    def write_bytes(self, path: Path, data: bytes, backup: bool = True) -> dict:
        original = path.read_bytes() if path.exists() else b""
        backup_path = create_backup(path, original) if backup and path.exists() else None
        atomic_write_bytes(path, data)
        return {
            "path": str(path),
            "bytes_written": len(data),
            "backup_path": str(backup_path) if backup_path else None,
            "original_sha256": sha256(original) if original else None,
            "new_sha256": sha256(data),
        }

    def read_asm(self, path: str | Path) -> dict:
        resolved = self.resolve_path(path, ".asm")
        data = self.read_bytes(resolved, ".asm")
        content = data.decode(ENCODING, errors="strict")
        return {
            "path": str(resolved),
            "content": content,
            "load_files": LOAD_PATTERN.findall(content),
            "set_directives": [item.strip() for item in SET_PATTERN.findall(content)],
            "encoding": ENCODING,
            "line_count": len(content.replace("\r\n", "\n").splitlines()),
            "sha256": sha256(data),
        }

    def write_asm(self, path: str | Path, content: str, backup: bool = True) -> dict:
        resolved = self.resolve_path(path, ".asm")
        if not isinstance(content, str):
            raise TypeError("content 必须是字符串")
        normalized = normalize_crlf(content)
        data = normalized.encode(ENCODING, errors="strict")
        result = self.write_bytes(resolved, data, backup=backup)
        result.update({"encoding": ENCODING, "newline": "CRLF"})
        return result

    def parse_is(self, path: str | Path) -> dict:
        resolved = self.resolve_path(path, ".is")
        data = self.read_bytes(resolved, ".is")
        text = data.decode(ENCODING, errors="strict")
        if "\n" in text.replace("\r\n", ""):
            raise ValueError(".IS 文件包含裸 LF，必须先统一为 CRLF")
        if "\r" in text.replace("\r\n", ""):
            raise ValueError(".IS 文件包含裸 CR，必须先统一为 CRLF")
        lines = text.split("\r\n")
        trailing_newline = text.endswith("\r\n")
        content_lines = lines[:-1] if trailing_newline else lines
        if len(content_lines) < MICRO_LINE_COUNT:
            raise ValueError(f".IS 至少需要 {MICRO_LINE_COUNT} 行微指令，实际 {len(content_lines)} 行")

        micro_instructions = []
        for address, line in enumerate(content_lines[:MICRO_LINE_COUNT]):
            if UNUSED_PATTERN.fullmatch(line):
                micro_instructions.append({
                    "addr": address,
                    "line_number": address + 1,
                    "unused": True,
                    "next_addr": "+1",
                    "mh": None,
                    "mm": None,
                    "ml": None,
                    "comment": "<未使用>",
                    "raw": line,
                })
                continue
            match = MICRO_PATTERN.fullmatch(line)
            if not match:
                raise ValueError(f".IS 第 {address + 1} 行微指令格式非法: {line!r}")
            comment = match.group("comment").strip()
            if comment.startswith(";"):
                comment = comment[1:].strip()
            micro_instructions.append({
                "addr": address,
                "line_number": address + 1,
                "unused": False,
                "next_addr": match.group("next").upper(),
                "mh": match.group("mh").upper(),
                "mm": match.group("mm").upper(),
                "ml": match.group("ml").upper(),
                "comment": comment,
                "raw": line,
            })
        return {
            "path": str(resolved),
            "text": text,
            "content_lines": content_lines,
            "trailing_newline": trailing_newline,
            "micro_instructions": micro_instructions,
            "isa_lines": content_lines[MICRO_LINE_COUNT:],
            "sha256": sha256(data),
        }

    def read_is(self, path: str | Path, start_addr: int = 0, count: int = 64, include_isa: bool = True) -> dict:
        if not isinstance(start_addr, int) or isinstance(start_addr, bool):
            raise TypeError("start_addr 必须是整数")
        if not isinstance(count, int) or isinstance(count, bool):
            raise TypeError("count 必须是整数")
        if not 0 <= start_addr < MICRO_LINE_COUNT:
            raise ValueError(f"start_addr 必须在 0..{MICRO_LINE_COUNT - 1}")
        if not 1 <= count <= MICRO_LINE_COUNT:
            raise ValueError(f"count 必须在 1..{MICRO_LINE_COUNT}")
        parsed = self.parse_is(path)
        selected = parsed["micro_instructions"][start_addr:start_addr + count]
        result = {
            "path": parsed["path"],
            "encoding": ENCODING,
            "total_micro_lines": MICRO_LINE_COUNT,
            "total_lines": len(parsed["content_lines"]),
            "start_addr": start_addr,
            "count": len(selected),
            "returned_count": len(selected),
            "next_addr": start_addr + len(selected),
            "micro_instructions": selected,
            "sha256": parsed["sha256"],
        }
        if include_isa:
            result["isa_lines"] = parsed["isa_lines"]
            result["isa_line_count"] = len(parsed["isa_lines"])
        else:
            result["isa_lines"] = []
        return result

    def patch_is(
        self,
        path: str | Path,
        micro_updates: list[dict] | None = None,
        isa_lines: list[str] | None = None,
        backup: bool = True,
    ) -> dict:
        resolved = self.resolve_path(path, ".is")
        parsed = self.parse_is(resolved)
        content_lines = list(parsed["content_lines"])
        updates = micro_updates or []
        if not isinstance(updates, list):
            raise TypeError("micro_updates 必须是列表")
        addresses: set[int] = set()

        for update in updates:
            if not isinstance(update, dict):
                raise TypeError("每个 micro_updates 条目必须是 dict")
            address = update.get("addr")
            if isinstance(address, str):
                try:
                    address = int(address, 0)
                except ValueError as error:
                    raise ValueError(f"非法微地址: {address}") from error
            if not isinstance(address, int) or isinstance(address, bool) or not 0 <= address < MICRO_LINE_COUNT:
                raise ValueError(f"微地址必须在 0..{MICRO_LINE_COUNT - 1}: {address}")
            if address in addresses:
                raise ValueError(f"重复微地址: {address:#06x}")
            addresses.add(address)
            if update.get("unused") is True:
                content_lines[address] = "+1  <未使用>"
                continue
            next_addr = update.get("next_addr")
            mh = update.get("mh")
            mm = update.get("mm")
            ml = update.get("ml")
            comment = update.get("comment", "")
            if not isinstance(next_addr, str) or not re.fullmatch(r"\+1|[0-9A-Fa-f]{4}", next_addr):
                raise ValueError(f"next_addr 必须是 +1 或 4 位十六进制: {next_addr}")
            for name, field in (("mh", mh), ("mm", mm), ("ml", ml)):
                if not isinstance(field, str) or not re.fullmatch(r"[0-9A-Fa-f]{2}", field):
                    raise ValueError(f"{name} 必须是 2 位十六进制: {field}")
            if not isinstance(comment, str) or any(character in comment for character in "\r\n\x00"):
                raise ValueError("comment 必须是单行字符串")
            content_lines[address] = f"{next_addr.upper():<4}{mh.upper()} {mm.upper()} {ml.upper()}{comment}"

        if isa_lines is not None:
            if not isinstance(isa_lines, list) or any(not isinstance(line, str) for line in isa_lines):
                raise TypeError("isa_lines 必须是字符串列表")
            if any(any(character in line for character in "\r\n\x00") for line in isa_lines):
                raise ValueError("isa_lines 每项必须是单行且不能包含 NUL")
            content_lines[MICRO_LINE_COUNT:] = isa_lines

        new_text = "\r\n".join(content_lines) + ("\r\n" if parsed["trailing_newline"] else "")
        new_bytes = new_text.encode(ENCODING, errors="strict")
        if len(content_lines) < MICRO_LINE_COUNT:
            raise ValueError("写入后微指令行数不足 2048")
        for address, line in enumerate(content_lines[:MICRO_LINE_COUNT]):
            if not UNUSED_PATTERN.fullmatch(line) and not MICRO_PATTERN.fullmatch(line):
                raise ValueError(f"写入后第 {address + 1} 行微指令格式非法")
        result = self.write_bytes(resolved, new_bytes, backup=backup)
        result.update({
            "encoding": ENCODING,
            "newline": "CRLF",
            "updated_micro_addresses": sorted(addresses),
            "total_micro_lines": MICRO_LINE_COUNT,
            "total_lines": len(content_lines),
            "isa_replaced": isa_lines is not None,
        })
        return result

    def list_files(self, subdir: str = "CMX16") -> list[dict]:
        if not isinstance(subdir, str) or not subdir.strip():
            raise ValueError("subdir 必须是非空目录名")
        directory = (self.root / subdir).resolve()
        if not directory.is_relative_to(self.root):
            raise ValueError(f"子目录超出合法实验目录: {directory}")
        if not directory.is_dir():
            raise FileNotFoundError(f"实验目录不存在: {directory}")
        result = []
        for path in sorted(directory.iterdir(), key=lambda item: item.name.lower()):
            if path.is_file() and path.suffix.lower() in ALLOWED_SUFFIXES:
                stat = path.stat()
                result.append({
                    "name": path.name,
                    "path": str(path),
                    "suffix": path.suffix.lower(),
                    "size": stat.st_size,
                    "modified_time": datetime_from_timestamp(stat.st_mtime),
                })
        return result


def datetime_from_timestamp(timestamp: float) -> str:
    from datetime import datetime

    return datetime.fromtimestamp(timestamp).isoformat(timespec="seconds")
