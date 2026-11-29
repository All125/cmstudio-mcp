from __future__ import annotations

import json
from pathlib import Path

import pytest

from cmstudio_mcp.file_tools import ExperimentFileTools


def write_gbk(path: Path, text: str) -> bytes:
    data = text.replace("\n", "\r\n").encode("gbk")
    path.write_bytes(data)
    return data


@pytest.fixture
def tools(tmp_path: Path) -> ExperimentFileTools:
    root = tmp_path / "CMStudio"
    root.mkdir()
    return ExperimentFileTools(root)


@pytest.fixture
def asm_path(tools: ExperimentFileTools) -> Path:
    path = tools.root / "CMX16" / "sample.ASM"
    path.parent.mkdir()
    write_gbk(
        path,
        '; 中文注释\n#LOAD "sample.IS"\n#SET RAM 0260h = 5500h\n'
        "ORG 0000H\nSTART: MOV R0, #01H\nJMP START\nEND START\n",
    )
    return path


@pytest.fixture
def is_lines() -> list[str]:
    lines = ["+1  <未使用>"] * 2048
    lines[0] = "+1  00 00 00 ; 取指"
    lines[1] = "000200 01 02 03操作码打入IR寄存器"
    lines[2] = "06007F FB FA"
    lines[5] = "+1  11 22 33 ; 原微指令"
    lines.extend(
        [
            ";助记符 操作数 指令码 长度",
            "IN      R0,IOL              20     1",
            "ADD     R0,*                40     3",
        ]
    )
    return lines


@pytest.fixture
def is_path(tools: ExperimentFileTools, is_lines: list[str]) -> Path:
    path = tools.root / "CMX16" / "sample.IS"
    path.parent.mkdir()
    write_gbk(path, "\n".join(is_lines) + "\n")
    return path


def test_asm_gbk_crlf_roundtrip_and_metadata(tools: ExperimentFileTools, asm_path: Path) -> None:
    original = asm_path.read_bytes()
    result = tools.read_asm(asm_path)

    assert result["path"] == str(asm_path.resolve())
    assert "中文注释" in result["content"]
    assert "\r\n" in result["content"]
    assert "sample.IS" in json.dumps(result["load_files"], ensure_ascii=False)
    assert "0260" in json.dumps(result["set_directives"], ensure_ascii=False).upper()

    updated = result["content"].replace("MOV R0, #01H", "MOV R0, #02H")
    write_result = tools.write_asm(asm_path, updated)
    written = asm_path.read_bytes()

    assert b"\n" not in written.replace(b"\r\n", b"")
    assert "MOV R0, #02H" in written.decode("gbk")
    backup = Path(write_result["backup_path"])
    assert backup.parent == asm_path.parent
    assert backup.suffix == ".bak"
    assert backup.read_bytes() == original


def test_write_asm_normalizes_lf_and_rejects_outside_root(tools: ExperimentFileTools, asm_path: Path, tmp_path: Path) -> None:
    original = asm_path.read_bytes()
    tools.write_asm(asm_path, "MOV R0, #01H\n")
    assert asm_path.read_bytes() == "MOV R0, #01H\r\n".encode("gbk")
    assert Path(asm_path.parent.glob("*.bak").__next__()).read_bytes() == original

    outside = tmp_path / "outside.ASM"
    with pytest.raises(ValueError):
        tools.write_asm(outside, "MOV R0, #01H\r\n")
    assert not outside.exists()


def test_write_asm_rejects_wrong_suffix(tools: ExperimentFileTools, asm_path: Path) -> None:
    wrong_suffix = asm_path.with_suffix(".txt")
    with pytest.raises(ValueError):
        tools.write_asm(wrong_suffix, "content\r\n")


def test_is_read_preserves_fixed_structure_and_sparse_values(tools: ExperimentFileTools, is_path: Path, is_lines: list[str]) -> None:
    original = is_path.read_bytes()
    result = tools.read_is(is_path, start_addr=0, count=8, include_isa=True)

    assert result["total_micro_lines"] == 2048
    assert result["start_addr"] == 0
    assert result["count"] == 8
    assert result["isa_lines"] == is_lines[2048:]
    assert isinstance(result["micro_instructions"], list)
    assert any(item.get("addr") == 1 and item.get("next_addr", "").upper() == "0002" for item in result["micro_instructions"])
    assert any(item.get("addr") == 2 and item.get("mh", "").upper() == "7F" for item in result["micro_instructions"])
    assert any(item.get("addr") == 5 and item.get("comment") == "原微指令" for item in result["micro_instructions"])
    assert is_path.read_bytes() == original


def test_is_without_isa_and_invalid_range(tools: ExperimentFileTools, is_path: Path) -> None:
    result = tools.read_is(is_path, start_addr=2044, count=100, include_isa=False)
    assert result["returned_count"] == 4
    assert result["isa_lines"] == []
    assert all(2044 <= item["addr"] < 2048 for item in result["micro_instructions"])

    with pytest.raises(ValueError):
        tools.read_is(is_path, start_addr=-1)
    with pytest.raises(ValueError):
        tools.read_is(is_path, count=0)
    with pytest.raises(ValueError):
        tools.read_is(is_path, start_addr=2048)


def test_patch_is_changes_only_target_and_creates_byte_backup(tools: ExperimentFileTools, is_path: Path) -> None:
    original_bytes = is_path.read_bytes()
    original_lines = original_bytes.decode("gbk").splitlines()
    result = tools.patch_is(
        is_path,
        micro_updates=[
            {
                "addr": 5,
                "next_addr": "0006",
                "mh": "AA",
                "mm": "BB",
                "ml": "CC",
                "comment": "测试注释",
            }
        ],
    )

    updated_lines = is_path.read_bytes().decode("gbk").splitlines()
    assert len(updated_lines) == len(original_lines) == 2051
    assert updated_lines[:5] == original_lines[:5]
    assert updated_lines[5] == "0006AA BB CC测试注释"
    assert updated_lines[6:] == original_lines[6:]
    parsed = tools.read_is(is_path, start_addr=5, count=1)
    assert parsed["micro_instructions"][0]["next_addr"].upper() == "0006"
    assert parsed["micro_instructions"][0]["mh"].upper() == "AA"
    assert parsed["micro_instructions"][0]["mm"].upper() == "BB"
    assert parsed["micro_instructions"][0]["ml"].upper() == "CC"
    assert parsed["micro_instructions"][0]["comment"] == "测试注释"

    backup = Path(result["backup_path"])
    assert backup.parent == is_path.parent
    assert backup.suffix == ".bak"
    assert backup.read_bytes() == original_bytes


def test_patch_is_unused_and_isa_replacement(tools: ExperimentFileTools, is_path: Path) -> None:
    isa_lines = [";新指令表", "NOP                     00     1", "JMP      *             80     3"]
    tools.patch_is(is_path, micro_updates=[{"addr": 1, "unused": True}], isa_lines=isa_lines)
    result = tools.read_is(is_path, start_addr=1, count=1, include_isa=True)

    assert result["micro_instructions"][0]["unused"] is True
    assert result["isa_lines"] == isa_lines
    assert result["total_micro_lines"] == 2048


@pytest.mark.parametrize(
    "update",
    [
        {"addr": -1, "unused": True},
        {"addr": 2048, "unused": True},
        {"addr": 5, "next_addr": "12345", "mh": "00", "mm": "00", "ml": "00"},
        {"addr": 5, "next_addr": "0006", "mh": "0", "mm": "00", "ml": "00"},
        {"addr": 5, "next_addr": "GGGG", "mh": "00", "mm": "00", "ml": "00"},
    ],
)
def test_patch_is_rejects_invalid_updates_without_writing(tools: ExperimentFileTools, is_path: Path, update: dict) -> None:
    original = is_path.read_bytes()
    with pytest.raises(ValueError):
        tools.patch_is(is_path, micro_updates=[update])
    assert is_path.read_bytes() == original


def test_is_requires_2048_valid_micro_lines(tools: ExperimentFileTools, is_path: Path) -> None:
    is_path.write_bytes(("+1  <未使用>\r\n" * 2047).encode("gbk"))
    with pytest.raises(ValueError):
        tools.read_is(is_path)


def test_is_rejects_non_gbk(tools: ExperimentFileTools, is_path: Path) -> None:
    is_path.write_bytes(b"\xff\xfe\r\n" * 2048)
    with pytest.raises((UnicodeDecodeError, ValueError)):
        tools.read_is(is_path)


def test_patch_is_rejects_outside_root_and_wrong_suffix(tools: ExperimentFileTools, tmp_path: Path) -> None:
    outside = tmp_path / "outside.IS"
    outside.write_bytes(("+1  <未使用>\r\n" * 2048).encode("gbk"))
    with pytest.raises(ValueError):
        tools.patch_is(outside, micro_updates=[{"addr": 0, "unused": True}])
    with pytest.raises(ValueError):
        tools.read_is(outside)

    wrong_suffix = tools.root / "sample.txt"
    with pytest.raises(ValueError):
        tools.read_is(wrong_suffix)


def test_patch_is_formats_plus_one_and_hex_next_addr_fixed_width(tools: ExperimentFileTools, is_path: Path) -> None:
    tools.patch_is(
        is_path,
        micro_updates=[
            {"addr": 10, "next_addr": "+1", "mh": "BC", "mm": "F8", "ml": "3F", "comment": "注释"},
            {"addr": 11, "next_addr": "0001", "mh": "F1", "mm": "6E", "ml": "4D", "comment": ""},
        ],
    )
    lines = is_path.read_bytes().decode("gbk").splitlines()
    assert lines[10] == "+1  BC F8 3F注释"
    assert lines[11] == "0001F1 6E 4D"
