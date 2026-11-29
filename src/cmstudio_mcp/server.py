from __future__ import annotations

from pathlib import Path

from mcp.server.fastmcp import FastMCP

from .config_io import ConfigStore, list_serial_ports as enumerate_serial_ports
from .file_tools import ExperimentFileTools
from .ui_driver import CMStudioDriver
from .vision_capture import VisionCapture, image_content


mcp = FastMCP(
    "cmstudio-mcp",
    instructions=(
        "操控本机 CMStudio 与 Dais-CMX16+ 实验箱。所有文件写入默认备份并限制在 CMSTUDIO_ROOT；"
        "GUI 操作前后检查模态弹窗。硬件连线、电源和跳线必须由用户物理确认。"
    ),
)
driver = CMStudioDriver()
files = ExperimentFileTools()
config = ConfigStore()
vision = VisionCapture()


@mcp.tool()
def list_serial_ports() -> dict:
    """列出串口并标记 Silicon Labs CP210x；没有 CP210x 时不要假装实验箱已连接。"""
    ports = enumerate_serial_ports()
    return {"ports": ports, "count": len(ports), "cp210x_found": any(item["is_cp210x"] for item in ports)}


@mcp.tool()
def get_config() -> dict:
    """读取 CMStudio.ini 的 [Config]；文件固定使用 GBK，返回中文配置值。"""
    return {
        "path": str(config.path.resolve()),
        "config": config.read(),
        "encoding": "gbk",
        "restart_note": "运行中的 CMStudio 可能缓存旧配置，修改后需重启或重新联机。",
    }


@mcp.tool()
def set_config(updates: dict[str, str]) -> dict:
    """校验键名后更新 CMStudio.ini，自动生成 .bak；CMStudio 运行时需重启或重新联机。"""
    result = config.update(updates)
    result["restart_required"] = driver.main is not None
    return result


@mcp.tool()
def launch_or_attach(exe_path: str | None = None) -> dict:
    """附着到 CMStudio 主窗口或启动 CMStudio.exe；返回 PID、窗口矩形与弹窗状态。"""
    return driver.launch_or_attach(exe_path)


@mcp.tool()
def reconnect_and_detect(run_detect: bool = False) -> dict:
    """触发重新联机；可选运行部件检测并关闭检测框。无 CP210x 时硬件结果必须如实汇报。"""
    return driver.reconnect_and_detect(run_detect)


@mcp.tool()
def list_experiment_files(subdir: str = "CMX16") -> dict:
    """列出合法实验目录中的 .ASM/.IS 文件、大小与修改时间；拒绝路径穿越。"""
    items = files.list_files(subdir)
    return {"subdir": subdir, "files": items, "count": len(items)}


@mcp.tool()
def read_asm(path: str) -> dict:
    """按 GBK 读取 .ASM，并提取 #LOAD 与 #SET 元信息；path 可相对 CMSTUDIO_ROOT。"""
    return files.read_asm(path)


@mcp.tool()
def write_asm(path: str, content: str, backup: bool = True) -> dict:
    """按 GBK/CRLF 写 .ASM；默认先写同目录时间戳 .bak，仅允许合法实验目录。"""
    return files.write_asm(path, content, backup=backup)


@mcp.tool()
def read_is(path: str, start_addr: int = 0, count: int = 64, include_isa: bool = True) -> dict:
    """读取 .IS 微地址片段与指令系统表；前 2048 行与微地址严格对齐。"""
    return files.read_is(path, start_addr=start_addr, count=count, include_isa=include_isa)


@mcp.tool()
def patch_is(
    path: str,
    micro_updates: list[dict] | None = None,
    isa_lines: list[str] | None = None,
    backup: bool = True,
) -> dict:
    """精准更新 .IS 微指令或 ISA 表；校验位宽、2048 行结构并默认自动备份。"""
    return files.patch_is(path, micro_updates=micro_updates, isa_lines=isa_lines, backup=backup)


@mcp.tool()
def open_project_files(asm_path: str | None = None, is_path: str | None = None) -> dict:
    """通过真实文件对话框打开 .ASM 和/或调入 .IS；自动处理未保存提示并巡检弹窗。"""
    return driver.open_project_files(asm_path, is_path)


@mcp.tool()
def assemble_and_load(assembler: str = "TASM") -> dict:
    """执行汇编并装载，捕获错误弹窗并保存信息页截图；TASM/MASM 二选一。"""
    return driver.assemble_and_load(assembler)


@mcp.tool()
def control_execution(action: str, repeat: int = 1, interval_ms: int = 150) -> dict:
    """执行 reset/run/pause/step_time/step_micro/step_inst/step_macro/interrupt/断点控制。"""
    return driver.control_execution(action, repeat=repeat, interval_ms=interval_ms)


@mcp.tool()
def manual_unit_step(signals: dict[str, bool] | None = None, pulse: bool = True) -> dict:
    """在单元手动页切换信号并触发单脉冲；当前模式无该页时返回明确错误，不模拟成功。"""
    return driver.manual_unit_step(signals=signals, pulse=pulse)


@mcp.tool()
def handle_modal_dialog(button: str | None = None) -> dict:
    """读取模态弹窗；button 为空只读，可选确定/是/否/取消安全关闭。"""
    return driver.handle_modal_dialog(button)


@mcp.tool()
def get_status_and_logs() -> dict:
    """返回状态栏可读性、寄存器、当前标签与弹窗；日志不可读时提示改用截图。"""
    return driver.get_status_and_logs()


@mcp.tool()
def capture_view(target: str = "cpu"):
    """切换标签并返回 PNG ImageContent：cpu/analyzer/emem/imem/watch/message/microprogram/full。"""
    captured = vision.capture_view(driver, target)
    if not captured.get("ok"):
        return captured
    return image_content(captured["png_bytes"])


def main() -> None:
    mcp.run(transport="stdio")


if __name__ == "__main__":
    main()
