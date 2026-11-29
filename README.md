# cmstudio-mcp

通过标准 MCP `stdio` 接口控制本机 CMStudio，配合 Dais-CMX16+ 实验箱完成实验文件管理、汇编装载、脱机调试、状态读取和高质量截图观测。项目针对 Windows 上的 Borland Delphi/VCL 版 CMStudio 实现，不会连接或伪装不存在的硬件。

## 环境要求

- Windows 10/11，Python 3.12+，[uv](https://docs.astral.sh/uv/)。
- 目标软件默认位于 `D:\CMStudio\CMStudio.exe`。
- Dais-CMX16+ 使用 Silicon Labs CP210x 虚拟串口；只有 `list_serial_ports` 确认 CP210x 后才能继续联机。
- CMStudio 与 MCP Server 必须使用同一普通用户权限运行。不要以管理员启动其中一个、以普通用户启动另一个，否则 Windows UIPI 会拦截窗口消息和键鼠输入。
- 不要将 CMStudio 的窗口最小化；自动化依赖可见的原生窗口和标签页。

## 安装与运行

```powershell
git clone https://github.com/All125/cmstudio-mcp.git
cd cmstudio-mcp
uv sync
uv run cmstudio-mcp
```

服务通过标准输入输出通信，不监听网络端口。通常由 MCP 客户端按下面的配置自动拉起，不需要手工保持终端运行。

## MCP 客户端配置

将以下片段合并到客户端的 `mcpServers` 配置中。Windows 路径中的反斜杠必须按 JSON 规则写成 `\\`。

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

如果 `uv` 不在客户端的 `PATH`，请将 `command` 改为 `uv.exe` 的绝对路径。建议先用该配置连接，再调用 `list_serial_ports` 与 `get_config` 检查环境。

## 路径与隔离

默认行为：

- 实验文件合法根目录：`D:\CMStudio`，对应环境变量 `CMSTUDIO_ROOT`。
- 配置文件：`D:\CMStudio\CMStudio.ini`，对应环境变量 `CMSTUDIO_INI`。
- 默认启动程序：`D:\CMStudio\CMStudio.exe`，对应环境变量 `CMSTUDIO_EXE`；`launch_or_attach` 也可以显式传入其它路径。
- 环境变量必须在启动 MCP Server 之前设置。它们用于隔离完整复制的 CMStudio 目录和实验副本，不建议用于日常操作原目录。

例如，对完整沙箱执行自动化测试：

```powershell
$env:CMSTUDIO_ROOT = "<项目路径>\cmstudio-mcp\artifacts\cmstudio-sandbox"
$env:CMSTUDIO_INI = "$env:CMSTUDIO_ROOT\CMStudio.ini"
$env:CMSTUDIO_EXE = "$env:CMSTUDIO_ROOT\CMStudio.exe"
uv run cmstudio-mcp
```

`read_asm`、`write_asm`、`read_is`、`patch_is`、`list_experiment_files` 接受相对于 `CMSTUDIO_ROOT` 的路径，也接受根目录内的绝对路径；解析后的路径不得逃逸根目录，且只允许 `.ASM`/`.IS` 后缀。INI 更新只允许 `[Config]` 中预先定义的白名单键。

## MCP Tools

共注册 17 个工具。工具调用失败或 GUI 被阻塞时会返回结构化错误，不应把 `ok: false` 解释为实验成功。

### 连接与配置

| 工具 | 参数 | 用途 |
| --- | --- | --- |
| `list_serial_ports` | 无 | 列出 COM 口、描述、VID/PID、HWID，并标记 CP210x；同时返回 `cp210x_found`。 |
| `get_config` | 无 | 按 GBK 读取 `CMStudio.ini` 的 `[Config]`。 |
| `set_config` | `updates: dict[str, str]` | 校验键名后更新配置并自动备份；CMStudio 正在运行时需重启或重新联机。 |
| `launch_or_attach` | `exe_path: str \| null = null` | 附着到相同可执行路径的 `Dais-CMStudio` 主窗口，或启动并等待就绪；`null` 时读取 `CMSTUDIO_EXE`，未设置则使用 `D:\CMStudio\CMStudio.exe`。 |
| `reconnect_and_detect` | `run_detect: bool = false` | 通过“设置 → 重新联机”触发联机，可选打开部件检测框。未找到 CP210x 时不派发命令，返回 `hardware_required`，避免主线程卡死。 |

### 实验文件管理

| 工具 | 参数 | 用途 |
| --- | --- | --- |
| `list_experiment_files` | `subdir: str = "CMX16"` | 列出合法子目录中的 `.ASM`/`.IS`、大小和修改时间，拒绝目录穿越。 |
| `read_asm` | `path: str` | 按 GBK 读取源程序，提取 `#LOAD` 与 `#SET` 元信息并返回 SHA-256。 |
| `write_asm` | `path: str`, `content: str`, `backup: bool = true` | 按 GBK + CRLF 原子写入；默认先创建同目录时间戳 `.bak`。 |
| `read_is` | `path: str`, `start_addr: int = 0`, `count: int = 64`, `include_isa: bool = true` | 读取微地址片段和可选指令系统表。`start_addr` 为 `0..2047`，`count` 为 `1..2048`。 |
| `patch_is` | `path: str`, `micro_updates: list[dict] \| null = null`, `isa_lines: list[str] \| null = null`, `backup: bool = true` | 精准修改微指令或覆盖 ISA 表，校验位宽和前 2048 行结构后原子写回。 |

`micro_updates` 的每一项使用十进制整数或可解析的十六进制字符串 `addr`。未使用单元示例：

```json
{ "addr": 5, "unused": true }
```

已定义微指令示例：

```json
{
  "addr": 5,
  "next_addr": "+1",
  "mh": "FC",
  "mm": "F8",
  "ml": "3F",
  "comment": "；操作码打入IR寄存器"
}
```

`next_addr` 必须是 `+1` 或四位十六进制；`mh`、`mm`、`ml` 必须是两位十六进制。注释必须为单行。ISA 表的每一项也必须是单行字符串。

### 调试与执行

| 工具 | 参数 | 用途 |
| --- | --- | --- |
| `open_project_files` | `asm_path: str \| null = null`, `is_path: str \| null = null` | 通过真实文件对话框打开 `.ASM` 和/或调入 `.IS`，自动处理“是否保存”提示；至少提供一个路径。打开 ASM 使用 `(0,1)`/命令 ID 3，调入 IS 使用 `(0,6)`/命令 ID 8，均以异步 `PostMessageW(WM_COMMAND)` 派发。 |
| `assemble_and_load` | `assembler: str = "TASM"` | 只支持 `TASM`/`MASM`；按“汇编”菜单勾选状态选择汇编器，再执行 `(2,0)`/命令 ID 30 的汇编并装载，读取信息页日志、识别错误并保存信息页截图。 |
| `control_execution` | `action: str`, `repeat: int = 1`, `interval_ms: int = 150` | 通过实测“运行”菜单索引和 `WM_COMMAND` 执行 `reset`、`run`、`pause`、`step_time`、`step_micro`、`step_inst`、`step_macro`、`interrupt`、`toggle_breakpoint`、`clear_breakpoints`。 |
| `manual_unit_step` | `signals: dict[str, bool] \| null = null`, `pulse: bool = true` | 在“单元手动”页用 `BM_GETCHECK` 读取信号状态，点击后再次回读校验，再按需触发单脉冲。当前模式没有该页时返回明确错误，不伪造成功。 |
| `handle_modal_dialog` | `button: str \| null = null` | 只读巡检，或点击 `确定`/`是`/`否`/`取消`；取消在找不到按钮时尝试 `ESC`。 |

`control_execution.repeat` 范围为 `1..1000`，`interval_ms` 范围为 `0..5000`。连续运行可能使程序离开当前断点或进入无法再单步的状态；Agent 应先执行 `reset`，再按实验需要单步。

控制命令不使用容易受焦点和菜单弹出位置影响的模拟按键。驱动读取 CMStudio 真实菜单项 ID；运行控制使用带 5 秒超时的 `SendMessageTimeoutW(WM_COMMAND)`，打开文件、重新联机和检测等可能打开对话框的操作使用异步 `PostMessageW(WM_COMMAND)`。单步前后会读取寄存器与运行状态，返回或记录 `command_id`、`command_dispatched`、`effect_observed`、`effect_basis`、`registers_changed`、`registers_before`、`registers_after`、`running_before`、`running_after`、`recovered_to_stopped`、`hardware_required`。

`step_time` 以软件回到停止态为成功依据，因为单拍后寄存器文本可能不变；`step_micro`、`step_inst`、`step_macro` 必须同时满足寄存器变化和停止态。单步失败时驱动会先尝试自动暂停以恢复可操作状态，再返回 `ok: false`；本机没有 CP210x 时明确标记 `hardware_required: true`，不会把“命令已发送”伪装成“单步成功”。

本轮实测确认的关键菜单映射如下，索引均从 0 开始：

| 功能 | 菜单 `(顶层索引, 子项索引)` | 命令 ID | 派发方式 |
| --- | --- | --- | --- |
| 打开 ASM | `(0,1)` | 3 | 异步 `PostMessageW` |
| 调入 IS | `(0,6)` | 8 | 异步 `PostMessageW` |
| TASM / MASM | `(2,2)` / `(2,3)` | 读取实际菜单项 | `SendMessageTimeoutW`，按勾选状态判断 |
| 汇编并装载 | `(2,0)` | 30 | `SendMessageTimeoutW` |
| 重新联机 | `(4,4)` | 62 | 有 CP210x 时异步派发 |
| 部件检测 | `(5,0)` | 65 | 有 CP210x 时异步派发 |
| 中断 | `(3,17)` | 54 | `SendMessageTimeoutW` |

注意：`(0,0)`/命令 ID 2 是“新建”，不是“打开”；自动化打开 ASM 必须使用 `(0,1)`。

### 状态观测

| 工具 | 参数 | 用途 |
| --- | --- | --- |
| `get_status_and_logs` | 无 | 返回状态栏可读性、寄存器、当前标签、信息日志和模态弹窗。 |
| `capture_view` | `target: str = "cpu"` | 切换标签并返回 MCP `ImageContent`（PNG/base64）。目标为 `cpu`、`analyzer`、`emem`、`imem`、`watch`、`message`、`microprogram`、`full`。 |

CMStudio 的两个 `TStatusBar` 不能通过 `WM_GETTEXT` 可靠读取；`get_status_and_logs` 会明确标记。信息页为 `TListBox`，有日志后可通过 `item_texts()` 读取中文，空列表返回空数组。对自绘模型机、逻辑分析仪和状态栏，应以 `capture_view` 的图像为主要观测依据。

截图默认同时保存到项目的 `artifacts/captures/`，文件名带目标、日期和时间。截图采用 DPI 感知的 Win32 `PrintWindow(PW_RENDERFULLCONTENT)`，失败时回退到整屏截图后裁剪，避免桌面缩放和常驻窗口遮挡导致错位。`PrintWindow` 成功后会按非纯黑像素边界自动裁剪无效黑边；本机 CPU/分析仪实测由 `728x464` 裁剪为 `485x309`。

## 推荐给 Agent 的实验 SOP

建议将以下规则放入 Agent 的系统提示词或实验 Skill：

1. **先检查环境**：调用 `list_serial_ports` 和 `get_config`。没有 CP210x 时只做汇编、装载、菜单命令派发和截图，不声称真实单步成功；需要联机、接线、电源或跳线操作时暂停并请用户确认。
2. **保护原文件**：日常优先在实验副本上操作。修改前调用 `read_asm`/`read_is`，记录返回的 SHA-256；写入保持 `backup: true`，不要关闭备份。
3. **明确最小变更**：只改必要的 `.ASM` 行或 `.IS` 微地址。`.IS` 前 2048 行与微地址严格一一对应，禁止增删这些行；修改 ISA 表时保留原有中文编码和 CRLF。
4. **打开并装载**：调用 `open_project_files` 打开副本 `.ASM`，必要时传入 `.IS`；随后调用 `assemble_and_load`。检查 `ok`、`assembly_succeeded`、`message_lines` 和 `modal_after`，不要只看工具是否返回。
5. **错误闭环**：汇编失败时先保留 `error_lines` 与截图证据，修正源文件后重新写回、汇编和装载。不要盲目点击弹窗“确定”掩盖错误。
6. **执行与观测**：先 `control_execution("reset")`，再根据实验执行 `step_micro`、`step_inst` 或 `run`。每次关键步骤后用 `get_status_and_logs` 检查寄存器和弹窗，并用 `capture_view` 截图确认实际状态。
7. **截图判读**：CPU 截图检查 PC、IR、AR、uPC、数据通路高亮和寄存器值；分析仪截图检查波形、时钟和总线时序；不确定时增加单步次数并对比前后截图，不得仅凭猜测下结论。
8. **弹窗处理**：GUI 操作前后会自动巡检 `TMessageForm`、`#32770`、`TdlgCommBox` 等模态或主窗口拥有的对话框，并排除 `THintWindow`、`SysShadow`、`#32768`、`ToolTipsClass32`、输入法 UI 等非模态类。遇到阻塞先调用 `handle_modal_dialog()` 读取文本，理解原因后再显式选择按钮。
9. **物理边界**：MCP 不能代替用户插拔 CP210x、连接总线排线、调整跳线、切换实验箱开关、观察板载 LED 或掉电重启。需要这些操作时必须停止自动执行并等待用户反馈。
10. **结束确认**：记录最终代码、使用的实验文件、汇编日志、执行步骤和截图路径。若修改过原目录文件，核对 `.bak` 与 SHA-256，并向用户说明变更。

## 编码、备份与文件保护

- 所有 `.ASM`、`.IS`、`CMStudio.ini` 读取和写入均使用 `gbk`；不能使用系统默认 UTF-8 编辑器保存这些文件。
- `.ASM` 写入统一为 CRLF。`.IS` 解析要求 CRLF，写回保留末尾换行状态，并再次校验前 2048 行。
- 已存在文件的写入默认先生成 `原文件名.YYYYMMDD_HHMMSS_ffffff.bak`，再通过临时文件和原子替换写入。
- 实验文件路径经 `resolve()` 后必须位于 `CMSTUDIO_ROOT` 内；后缀必须为 `.ASM` 或 `.IS`。不能借文件工具改写 EXE、DLL、系统文件或根目录外文件。
- `set_config` 拒绝未知配置键和带换行/NUL 的值，并保留 INI 注释、其它段和原有换行风格。

## 实测说明与已知限制

- Phase 1 实测主窗口顶层类名为 `Dais-CMStudio`，不是 DFM 名 `TfrmMainWin`；运行时有 3 个 `TPageControl`。
- VCL 标签页不支持标准 `TCM_*` 指针消息，驱动使用物理坐标点击并校验当前可见标签；不得向该控件发送 `TCM_GETITEM`。
- 本机实测未发现 CP210x，只有蓝牙串口。因此当前只能验收脱机汇编、装载、菜单命令派发、运行状态恢复和截图；真实机器指令单步尚未验收，E2E 报告中的状态为 `single_step=hardware_required`。连接 CP210x 和实验箱后，必须以寄存器真实变化作为单步成功依据。
- `manual_unit_step` 依赖“单元手动”页及其中具名信号控件；其它工作模式下会返回错误。
- CMStudio 会缓存运行中的配置。修改 INI 后，应根据工具返回的 `restart_required` 重启软件或执行重新联机。

## 开发与验收

```powershell
cd "<项目路径>\cmstudio-mcp"
uv run pytest -q
uv run python scripts/probe_ui.py
uv run python scripts/smoke_ui.py
uv run python scripts/e2e_mcp_stdio.py
uv run python scripts/e2e_mcp_stdio.py --require-hardware
```

最后一条是硬件严格验收模式：必须先连接 Dais-CMX16+ 和 CP210x，并要求单步后寄存器真实变化；没有硬件时会明确失败，不会跳过断言后报告成功。普通 E2E 模式允许将 `single_step` 报告为 `hardware_required`，但其它协议、文件、汇编、错误捕获和截图检查仍会执行。

- `scripts/probe_ui.py`：实机控件树、标签、菜单、状态栏、信息页与高 DPI 截图探测。
- `scripts/smoke_ui.py`：在隔离副本中启动、打开 `.ASM`、汇编装载并保存 CPU/分析仪截图。
- `scripts/e2e_mcp_stdio.py`：通过真实 MCP stdio 子进程测试 17 个工具列表、独立 IS 调入、无硬件时跳过重连/检测、正常装载、语法错误捕获、恢复、单步命令派发与 `ImageContent`；支持 `--require-hardware` 严格验证真实单步。
- 当前单元测试验收结果为 **41 passed**；普通 E2E 中真实单步仍为 `hardware_required`，只有连接 CP210x 后运行严格模式并观察到寄存器变化，才能记为 `verified`。
- 单元测试只使用临时目录或项目内副本。GUI 验收脚本使用 `artifacts/cmstudio-sandbox`，准备阶段从原目录复制 INI 到沙箱，只在沙箱副本中恢复原配置并清空 `ISFile`，保留原始 `Line=在线`，不改写原文件；脚本会比较原 `CMStudio.ini`、`MXJ1.ASM`、`MXJ1.IS` 的 SHA-256 并断言未变化。不要将原 `D:\CMStudio` 实验文件作为写测试目标。

运行 `scripts/probe_ui.py` 后，界面探测报告会生成在 `reports/phase1-probe.json`。
