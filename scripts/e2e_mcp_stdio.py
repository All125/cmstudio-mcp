from __future__ import annotations

import argparse
import asyncio
import base64
import hashlib
import io
import json
import os
import shutil
from datetime import timedelta
from pathlib import Path

from mcp import ClientSession
from mcp.client.stdio import StdioServerParameters, stdio_client
from PIL import Image, ImageChops


ROOT = Path(__file__).resolve().parents[1]
SOURCE_ROOT = Path(os.environ.get("CMSTUDIO_ROOT", r"D:\CMStudio")).resolve()
SANDBOX_ROOT = ROOT / "artifacts" / "cmstudio-sandbox"
REPORT_DIR = ROOT / "artifacts" / "smoke"
EXPECTED_TOOLS = {
    "list_serial_ports", "get_config", "set_config", "launch_or_attach",
    "reconnect_and_detect", "list_experiment_files", "read_asm", "write_asm",
    "read_is", "patch_is", "open_project_files", "assemble_and_load",
    "control_execution", "manual_unit_step", "handle_modal_dialog",
    "get_status_and_logs", "capture_view",
}

os.environ["CMSTUDIO_ROOT"] = str(SANDBOX_ROOT)
os.environ["CMSTUDIO_INI"] = str(SANDBOX_ROOT / "CMStudio.ini")
os.environ["CMSTUDIO_EXE"] = str(SANDBOX_ROOT / "CMStudio.exe")

from cmstudio_mcp.config_io import ConfigStore
from cmstudio_mcp.file_tools import ExperimentFileTools


def digest(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def prepare() -> tuple[Path, Path, str]:
    if not (SANDBOX_ROOT / "CMStudio.exe").is_file():
        shutil.copytree(SOURCE_ROOT, SANDBOX_ROOT)
    shutil.copy2(SOURCE_ROOT / "CMStudio.ini", SANDBOX_ROOT / "CMStudio.ini")
    ConfigStore(SANDBOX_ROOT / "CMStudio.ini").update({"ISFile": ""})
    tools = ExperimentFileTools(SANDBOX_ROOT)
    asm_path = SANDBOX_ROOT / "CMX16" / "MCP_E2E.ASM"
    is_path = SANDBOX_ROOT / "CMX16" / "MCP_E2E.IS"
    shutil.copy2(SANDBOX_ROOT / "CMX16" / "MXJ1.ASM", asm_path)
    shutil.copy2(SANDBOX_ROOT / "CMX16" / "MXJ1.IS", is_path)
    content = tools.read_asm(asm_path)["content"].replace('"MXJ1.IS"', '"MCP_E2E.IS"')
    tools.write_asm(asm_path, content)
    return asm_path, is_path, content


def structured(result) -> dict:
    if result.isError:
        raise RuntimeError(f"MCP Tool 返回错误: {result}")
    if result.structuredContent is not None:
        return result.structuredContent
    texts = [item.text for item in result.content if getattr(item, "type", None) == "text"]
    return json.loads("\n".join(texts))


def image_info(result) -> dict:
    if result.isError:
        raise RuntimeError(f"截图 Tool 返回错误: {result}")
    images = [item for item in result.content if getattr(item, "type", None) == "image"]
    if not images:
        raise RuntimeError(f"截图 Tool 未返回 ImageContent: {result}")
    item = images[0]
    data = base64.b64decode(item.data)
    with Image.open(io.BytesIO(data)) as image:
        width, height = image.size
        image_format = image.format
        content_bbox = ImageChops.difference(image.convert("RGB"), Image.new("RGB", image.size, "black")).getbbox()
    return {
        "mimeType": item.mimeType,
        "bytes": len(data),
        "width": width,
        "height": height,
        "format": image_format,
        "content_bbox": list(content_bbox) if content_bbox else None,
    }


async def run(require_hardware: bool = False) -> dict:
    asm_path, is_path, good_content = prepare()
    protected = [SOURCE_ROOT / "CMStudio.ini", SOURCE_ROOT / "CMX16" / "MXJ1.ASM", SOURCE_ROOT / "CMX16" / "MXJ1.IS"]
    hashes_before = {str(path): digest(path) for path in protected}
    REPORT_DIR.mkdir(parents=True, exist_ok=True)
    stderr_path = REPORT_DIR / "mcp-server-stderr.log"
    report = {"protected_hashes_before": hashes_before, "steps": []}
    env = os.environ.copy()
    parameters = StdioServerParameters(
        command=shutil.which("uv"),
        args=["--directory", str(ROOT), "run", "cmstudio-mcp"],
        cwd=str(ROOT),
        env=env,
    )
    with stderr_path.open("w", encoding="utf-8") as stderr:
        async with stdio_client(parameters, errlog=stderr) as (read_stream, write_stream):
            async with ClientSession(read_stream, write_stream, read_timeout_seconds=timedelta(seconds=90)) as session:
                initialized = await session.initialize()
                report["server"] = {"name": initialized.serverInfo.name, "version": initialized.serverInfo.version}
                listed = await session.list_tools()
                names = {tool.name for tool in listed.tools}
                report["tools"] = [{"name": tool.name, "inputSchema": tool.inputSchema} for tool in listed.tools]
                assert names == EXPECTED_TOOLS, (names, EXPECTED_TOOLS)
                report["steps"].append({"tools_list": {"count": len(names), "names": sorted(names)}})

                async def call(name: str, arguments: dict | None = None) -> dict:
                    result = await session.call_tool(name, arguments or {}, read_timeout_seconds=timedelta(seconds=90))
                    value = structured(result)
                    report["steps"].append({"tool": name, "arguments": arguments, "result": value})
                    (REPORT_DIR / "phase4-e2e.partial.json").write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
                    return value

                ports = await call("list_serial_ports")
                config = await call("get_config")
                assert config["config"]["Line"] == "在线"
                launch = await call("launch_or_attach", {"exe_path": str(SANDBOX_ROOT / "CMStudio.exe")})
                assert launch["ready"]
                await call("read_asm", {"path": str(asm_path)})
                await call("read_is", {"path": str(is_path), "start_addr": 0, "count": 8})
                opened = await call("open_project_files", {"asm_path": str(asm_path)})
                assert opened["ok"]
                assert opened["steps"][0]["command_id"] == 3, opened
                loaded_is = await call("open_project_files", {"is_path": str(is_path)})
                assert loaded_is["ok"] and loaded_is["steps"][0]["kind"] == "is", loaded_is
                assert loaded_is["steps"][0]["command_id"] == 8, loaded_is
                assert loaded_is["steps"][0]["filename_after_fill"] == str(is_path), loaded_is
                assembled = await call("assemble_and_load", {"assembler": "TASM"})
                assert assembled["ok"] and not assembled["blocked"]
                assert assembled["assemble_command_id"] == 30, assembled
                reconnect = await call("reconnect_and_detect", {"run_detect": True})
                if "command_id" in reconnect:
                    assert reconnect["command_id"] == 62, reconnect
                    assert reconnect["cp210x_found"] == ports["cp210x_found"], reconnect
                    if ports["cp210x_found"]:
                        assert reconnect["command_dispatched"], reconnect
                        assert reconnect["reconnected"], reconnect
                        assert reconnect["detection"]["command_id"] == 65, reconnect
                        assert not reconnect["modal_after"], reconnect
                    else:
                        assert not reconnect["command_dispatched"], reconnect
                        assert reconnect["hardware_required"] and not reconnect["reconnected"], reconnect
                        assert reconnect["detection"] == {"skipped": True, "reason": "no_cp210x"}, reconnect
                    if reconnect["blocked"]:
                        closed = await call("handle_modal_dialog", {"button": "取消"})
                        assert closed["ok"], closed
                else:
                    assert "菜单项当前不可用" in reconnect.get("error", ""), reconnect
                    report["reconnect_skipped"] = "menu_disabled"

                bad_content = good_content.replace("add   r0, 0260h", "add   r0, 0260h EXTRA")
                assert bad_content != good_content
                await call("write_asm", {"path": str(asm_path), "content": bad_content})
                reopened = await call("open_project_files", {"asm_path": str(asm_path)})
                assert reopened["ok"]
                bad = await call("assemble_and_load", {"assembler": "TASM"})
                assert not bad["ok"] and (bad["blocked"] or bad.get("error_lines")), bad
                if bad["blocked"]:
                    closed = await call("handle_modal_dialog", {"button": "确定"})
                    assert closed["ok"]

                await call("write_asm", {"path": str(asm_path), "content": good_content})
                reopened = await call("open_project_files", {"asm_path": str(asm_path)})
                assert reopened["ok"]
                restored = await call("assemble_and_load", {"assembler": "TASM"})
                assert restored["ok"]
                await call("control_execution", {"action": "reset"})
                await session.call_tool("capture_view", {"target": "cpu"}, read_timeout_seconds=timedelta(seconds=90))
                before_step = await call("get_status_and_logs")
                stepped = await call("control_execution", {"action": "step_inst", "repeat": 2, "interval_ms": 200})
                after_step = await call("get_status_and_logs")
                single_step_verified = False
                if ports["cp210x_found"]:
                    assert stepped["ok"], stepped
                    assert before_step["registers"] != after_step["registers"], (before_step["registers"], after_step["registers"])
                    single_step_verified = True
                else:
                    assert not stepped["ok"], stepped
                    assert stepped.get("hardware_required") and stepped.get("command_dispatched"), stepped
                    assert stepped.get("recovered_to_stopped"), stepped
                    if require_hardware:
                        raise RuntimeError("严格验收要求真实单步，但未找到 CP210x；请连接 Dais-CMX16+ 后重跑")
                report["single_step"] = {
                    "verified": single_step_verified,
                    "cp210x_found": ports["cp210x_found"],
                    "status": "verified" if single_step_verified else "hardware_required",
                    "before_registers": before_step["registers"],
                    "after_registers": after_step["registers"],
                    "tool_result": stepped,
                }
                for target in ("cpu", "analyzer"):
                    result = await session.call_tool("capture_view", {"target": target}, read_timeout_seconds=timedelta(seconds=90))
                    info = image_info(result)
                    assert info["format"] == "PNG" and info["width"] > 300 and info["height"] > 200, info
                    assert info["content_bbox"] == [0, 0, info["width"], info["height"]], info
                    report["steps"].append({"tool": "capture_view", "arguments": {"target": target}, "result": info})
                    output = REPORT_DIR / f"phase4-{target}.png"
                    image_item = next(item for item in result.content if getattr(item, "type", None) == "image")
                    output.write_bytes(base64.b64decode(image_item.data))
                status = await call("get_status_and_logs")
                assert not status["modals"]

    report["protected_hashes_after"] = {str(path): digest(path) for path in protected}
    report["protected_files_unchanged"] = hashes_before == report["protected_hashes_after"]
    report["ports"] = ports
    report["require_hardware"] = require_hardware
    report["ok"] = report["protected_files_unchanged"] and (single_step_verified or not require_hardware)
    assert report["ok"], "原始 CMStudio 文件被修改"
    return report


def main() -> None:
    parser = argparse.ArgumentParser(description="CMStudio MCP stdio 端到端验收")
    parser.add_argument("--require-hardware", action="store_true", help="要求 CP210x 存在且单步后寄存器真实变化")
    arguments = parser.parse_args()
    report = asyncio.run(run(require_hardware=arguments.require_hardware))
    output = REPORT_DIR / "phase4-e2e.json"
    output.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps({"ok": report["ok"], "tools": len(report["tools"]), "single_step": report["single_step"]["status"], "report": str(output)}, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
