from __future__ import annotations

import hashlib
import json
import os
import shutil
from pathlib import Path

from cmstudio_mcp.file_tools import ExperimentFileTools
from cmstudio_mcp.ui_driver import CMStudioDriver
from cmstudio_mcp.vision_capture import VisionCapture


ROOT = Path(__file__).resolve().parents[1]
SMOKE_DIR = ROOT / "artifacts" / "smoke"
SOURCE_ROOT = Path(os.environ.get("CMSTUDIO_ROOT", r"D:\CMStudio")).resolve()
SOURCE_DIR = SOURCE_ROOT / "CMX16"
SANDBOX_DIR = ROOT / "artifacts" / "cmstudio-sandbox"

os.environ["CMSTUDIO_ROOT"] = str(SANDBOX_DIR)
os.environ["CMSTUDIO_INI"] = str(SANDBOX_DIR / "CMStudio.ini")


def digest(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def prepare_copy() -> tuple[Path, Path]:
    SMOKE_DIR.mkdir(parents=True, exist_ok=True)
    asm_path = SMOKE_DIR / "MXJ1_MCP_SMOKE.ASM"
    is_path = SMOKE_DIR / "MXJ1_MCP_SMOKE.IS"
    shutil.copy2(SOURCE_DIR / "MXJ1.ASM", asm_path)
    shutil.copy2(SOURCE_DIR / "MXJ1.IS", is_path)
    tools = ExperimentFileTools(SMOKE_DIR)
    asm = tools.read_asm(asm_path)
    content = asm["content"].replace('"MXJ1.IS"', '"MXJ1_MCP_SMOKE.IS"')
    tools.write_asm(asm_path, content, backup=True)
    return asm_path, is_path


def prepare_sandbox() -> Path:
    source = SOURCE_ROOT
    if not (SANDBOX_DIR / "CMStudio.exe").is_file():
        shutil.copytree(source, SANDBOX_DIR)
    from cmstudio_mcp.config_io import ConfigStore

    shutil.copy2(source / "CMStudio.ini", SANDBOX_DIR / "CMStudio.ini")
    ConfigStore(SANDBOX_DIR / "CMStudio.ini").update({"ISFile": ""})
    return SANDBOX_DIR / "CMStudio.exe"


def main() -> None:
    protected = [SOURCE_ROOT / "CMStudio.ini", SOURCE_DIR / "MXJ1.ASM", SOURCE_DIR / "MXJ1.IS"]
    hashes_before = {str(path): digest(path) for path in protected}
    executable = prepare_sandbox()
    asm_path, is_path = prepare_copy()
    driver = CMStudioDriver()
    vision = VisionCapture(SMOKE_DIR)
    report = {
        "asm_path": str(asm_path),
        "is_path": str(is_path),
        "protected_hashes_before": hashes_before,
        "steps": [],
    }
    launch = driver.launch_or_attach(str(executable))
    report["steps"].append({"launch": launch})
    if not launch.get("ready"):
        raise RuntimeError(json.dumps(launch, ensure_ascii=False))
    opened = driver.open_project_files(str(asm_path))
    report["steps"].append({"open": opened})
    if not opened.get("ok"):
        raise RuntimeError(json.dumps(opened, ensure_ascii=False))
    assembled = driver.assemble_and_load("TASM")
    report["steps"].append({"assemble": assembled})
    if not assembled.get("ok"):
        raise RuntimeError(json.dumps(assembled, ensure_ascii=False))
    for target in ("cpu", "analyzer"):
        captured = vision.capture_view(driver, target)
        report["steps"].append({
            "capture": target,
            "ok": captured.get("ok"),
            "path": captured.get("path"),
            "width": captured.get("width"),
            "height": captured.get("height"),
            "rect": captured.get("rect"),
            "dimensions_match_rect": captured.get("dimensions_match_rect"),
            "modal_after": captured.get("modal_after"),
        })
        if not captured.get("ok"):
            raise RuntimeError(f"{target} 截图失败: {captured}")
    report["protected_hashes_after"] = {str(path): digest(path) for path in protected}
    report["protected_files_unchanged"] = hashes_before == report["protected_hashes_after"]
    report["ok"] = report["protected_files_unchanged"]
    (SMOKE_DIR / "phase3-smoke.json").write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps(report, ensure_ascii=False, indent=2))
    if not report["ok"]:
        raise RuntimeError("原始实验文件哈希发生变化")


if __name__ == "__main__":
    main()
