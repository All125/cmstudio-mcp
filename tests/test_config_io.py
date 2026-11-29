from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace

import pytest

from cmstudio_mcp import config_io
from cmstudio_mcp.config_io import ALLOWED_CONFIG_KEYS, ConfigStore, list_serial_ports, preserve_ini_and_write


@pytest.fixture
def ini_path(tmp_path: Path) -> Path:
    text = (
        "; CMStudio 中文配置，必须保留\r\n"
        "[MRUList]\r\n"
        "Count=2\r\n"
        "File1=D:\\CMStudio\\CMX16\\MXJ1.ASM\r\n"
        "\r\n"
        "[Config]\r\n"
        "Model=Dais-CMX16+\r\n"
        "Line=在线\r\n"
        "Control=微程序控制\r\n"
        "Manual=点击控制\r\n"
        "MubIO=关联微控制器\r\n"
        "DataStream=关闭\r\n"
        "CPUView=典型模型机\r\n"
        "CommPort=\r\n"
        "Font=Courier New\r\n"
        "ISFile=\r\n"
        "WindowState=wsMaximized\r\n"
        "XBUS=8-bit\r\n"
        "Assembler=TASM\r\n"
        "AutoComment=True\r\n"
        "uMLen=0FFF\r\n"
        "Logic=True\r\n"
        "\r\n"
        "[Other]\r\n"
        "Keep=原样\r\n"
    )
    path = tmp_path / "CMStudio.ini"
    path.write_bytes(text.encode("gbk"))
    return path


def test_config_read_returns_only_config_section(ini_path: Path) -> None:
    config = ConfigStore(ini_path).read()
    assert config["Model"] == "Dais-CMX16+"
    assert config["Line"] == "在线"
    assert config["CommPort"] == ""
    assert "Count" not in config
    assert "Keep" not in config


def test_config_update_preserves_gbk_comments_sections_and_crlf(ini_path: Path) -> None:
    original = ini_path.read_bytes()
    result = ConfigStore(ini_path).update({"CommPort": "COM8", "Line": "搭建", "uMLen": "07FF"})
    data = ini_path.read_bytes()
    text = data.decode("gbk")

    assert ConfigStore(ini_path).read()["CommPort"] == "COM8"
    assert ConfigStore(ini_path).read()["Line"] == "搭建"
    assert ConfigStore(ini_path).read()["uMLen"] == "07FF"
    assert text.startswith("; CMStudio 中文配置，必须保留\r\n")
    assert "[MRUList]\r\nCount=2\r\n" in text
    assert "[Other]\r\nKeep=原样\r\n" in text
    assert b"\n" not in data.replace(b"\r\n", b"")
    backup = Path(result["backup_path"])
    assert backup.parent == ini_path.parent
    assert backup.suffix == ".bak"
    assert backup.read_bytes() == original


def test_config_update_rejects_unknown_keys_and_non_strings(ini_path: Path) -> None:
    original = ini_path.read_bytes()
    with pytest.raises(ValueError):
        ConfigStore(ini_path).update({"Unknown": "value"})
    with pytest.raises((TypeError, ValueError)):
        ConfigStore(ini_path).update({"CommPort": 8})
    assert ini_path.read_bytes() == original


def test_preserve_ini_and_write_supports_backup_false(ini_path: Path) -> None:
    result = preserve_ini_and_write(ini_path, {"CommPort": "COM9"}, backup=False)
    assert result.get("backup_path") is None
    assert ConfigStore(ini_path).read()["CommPort"] == "COM9"
    assert not list(ini_path.parent.glob("*.bak"))


def test_line_rejects_unmeasured_demo_value(ini_path: Path) -> None:
    with pytest.raises(ValueError, match="在线 / 搭建"):
        ConfigStore(ini_path).update({"Line": "脱机演示"})


def test_allowed_keys_cover_documented_config() -> None:
    expected = {
        "Model", "Line", "Control", "Manual", "MubIO", "DataStream", "CPUView",
        "CommPort", "Font", "ISFile", "WindowState", "XBUS", "Assembler",
        "AutoComment", "uMLen", "Logic",
    }
    assert expected <= ALLOWED_CONFIG_KEYS


def test_list_serial_ports_marks_cp210x(monkeypatch: pytest.MonkeyPatch) -> None:
    ports = [
        SimpleNamespace(
            device="COM3",
            description="Silicon Labs CP210x USB to UART Bridge (COM3)",
            hwid="USB\\VID_10C4&PID_EA60\\0001",
            vid=0x10C4,
            pid=0xEA60,
            serial_number="0001",
            manufacturer="Silicon Labs",
            product="CP210x",
            location="USB0",
        ),
        SimpleNamespace(
            device="COM5",
            description="Bluetooth Serial Port",
            hwid="BTHENUM\\0001",
            vid=None,
            pid=None,
            serial_number=None,
            manufacturer=None,
            product=None,
            location=None,
        ),
    ]
    monkeypatch.setattr(config_io, "comports", lambda: ports)
    result = list_serial_ports()

    assert [item["device"] for item in result] == ["COM3", "COM5"]
    assert result[0]["is_cp210x"] is True
    assert result[1]["is_cp210x"] is False
    assert "VID_10C4&PID_EA60" in result[0]["hwid"]
