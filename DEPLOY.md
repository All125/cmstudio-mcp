# `cmstudio-mcp` 便携部署指南

本项目可在任意 Windows 10/11 电脑上部署 `cmstudio-mcp`，配合本地 **CMStudio** 与 **Dais-CMX16+** 实验箱完成自动化实验。

---

## 0. 给 AI Agent 的一键部署提示词

克隆仓库或解压压缩包到任意目录后，直接复制下面这段话发给目标电脑上的 AI Agent（Antigravity / Claude Code / Cursor / Codex / Qoder 等）即可自动完成安装、配置和验收：

```markdown
请阅读 `<项目路径>\cmstudio-mcp\DEPLOY.md` 和 `README.md`，帮我在这台电脑上部署 `cmstudio-mcp`：检查/安装 `uv`，执行 `uv sync` 和 `uv run pytest -q`（41 passed），自动查找本机 `CMStudio.exe` 路径并写入 MCP 客户端的 `mcpServers` 配置（注意与 CMStudio 同为普通用户权限），然后根据本机是否连接 CP210x 实验箱运行 `scripts/e2e_mcp_stdio.py --require-hardware` 或 `scripts/smoke_ui.py` 完成验收，最后提醒我重启客户端使 MCP 生效。
```

---

## 1. 目标电脑前置要求

1. **操作系统**：Windows 10 / Windows 11。
2. **CMStudio 软件**：默认路径为 `D:\CMStudio\`（含 `CMStudio.exe` 与 `CMStudio.ini`）。如安装在其他路径，只需通过环境变量 `CMSTUDIO_ROOT`、`CMSTUDIO_INI`、`CMSTUDIO_EXE` 指定，无需改代码。
3. **包管理器 `uv`**：若目标电脑未安装 `uv`，在 PowerShell 运行：
   ```powershell
   powershell -ExecutionPolicy ByPass -c "irm https://astral.sh/uv/install.ps1 | iex"
   ```
   （`uv` 会自动管理 Python 3.12+ 与虚拟环境，无需预先单独安装 Python。）
4. **实验箱串口驱动**：连接 Dais-CMX16+ 需确保系统已安装 **Silicon Labs CP210x** 虚拟串口驱动（通常在 CMStudio 安装时自带，设备管理器可见 `CP210x` COM 口）。

---

## 2. 获取项目与离线自检

克隆仓库（或将压缩包解压到任意英文/常规路径，例如 `C:\tools\cmstudio-mcp`），在项目目录执行：

```powershell
git clone https://github.com/All125/cmstudio-mcp.git
cd cmstudio-mcp
uv sync
uv run pytest -q
```

预期输出：`41 passed`。

---

## 3. MCP 客户端挂载配置

将以下配置合并到你的 Agent / MCP 客户端的 `mcpServers` 中（注意 Windows 路径反斜杠写成 `\\`）：

### CMStudio 安装在默认路径 `D:\CMStudio`
```json
{
  "mcpServers": {
    "cmstudio": {
      "command": "uv",
      "args": [
        "--directory",
        "<项目路径>\\cmstudio-mcp",
        "run",
        "cmstudio-mcp"
      ]
    }
  }
}
```

### CMStudio 安装在其他路径（例如 `C:\CMStudio`）
```json
{
  "mcpServers": {
    "cmstudio": {
      "command": "uv",
      "args": [
        "--directory",
        "<项目路径>\\cmstudio-mcp",
        "run",
        "cmstudio-mcp"
      ],
      "env": {
        "CMSTUDIO_ROOT": "C:\\CMStudio",
        "CMSTUDIO_INI": "C:\\CMStudio\\CMStudio.ini",
        "CMSTUDIO_EXE": "C:\\CMStudio\\CMStudio.exe"
      }
    }
  }
}
```

> 若客户端找不到 `uv`，将 `"command": "uv"` 改为 `where.exe uv` 查到的 `uv.exe` 绝对路径。

---

## 4. 连接 Dais-CMX16+ 实机验收

1. 按实验指导书卸去实验箱多余外部连线，接通电源，设为 **微控 / 在线** 模式，连接 USB 线到电脑。
2. 确认设备管理器出现 Silicon Labs CP210x 串口。
3. 运行严格真机验收（脚本使用隔离沙箱，不会污染原 `D:\CMStudio` 文件）：
   ```powershell
   uv run python scripts/e2e_mcp_stdio.py --require-hardware
   ```
   验证通过后，即可在 Agent 客户端中直接调用 `cmstudio-mcp` 工具做实验。

---

## 5. 跨机常见注意事项

- **权限一致（Windows UIPI）**：`CMStudio.exe` 与 MCP 客户端/终端必须同为普通用户权限，切勿一个管理员运行、一个普通用户运行，否则窗口消息与点击会被系统拦截。
- **不要最小化窗口**：自动化需要操作可见的原生 Win32 窗口和标签页。
- **不同屏幕分辨率/缩放（DPI）**：若目标电脑缩放不是 150%（例如 100% 或 125%），导致标签页点击偏移，可先运行 `uv run python scripts/probe_ui.py` 检查各 `TPageControl` 坐标并微调 `ui_driver.py` 中的 `x_offsets`。
- **原文件保护**：默认读写限制在 `CMSTUDIO_ROOT` 内，写 `.ASM`/`.IS`/`CMStudio.ini` 前自动生成 `.bak` 备份；日常调试建议先复制到子目录或副本文件再改。
