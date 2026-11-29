from __future__ import annotations

import ctypes
import os
import re
import subprocess
import time
from pathlib import Path

import win32con
import win32gui
import win32process
import win32api
from pywinauto import Application, Desktop

from .vision_capture import click_physical, enable_dpi_awareness


MAIN_CLASS = "Dais-CMStudio"
MAIN_TITLE = "CMStudio 计算机组成原理与体系结构集成开发环境"
TAB_LAYOUT = {
    "cpu": (0, 0),
    "analyzer": (0, 1),
    "source": (1, 0),
    "unasm": (1, 1),
    "emem": (1, 2),
    "imem": (1, 3),
    "instruction": (2, 0),
    "microprogram": (2, 1),
    "watch": (2, 2),
    "message": (2, 3),
}
TAB_LABELS = {
    "cpu": "模型机结构图",
    "analyzer": "逻辑分析",
    "source": "源程序",
    "unasm": "调试",
    "emem": "程序区",
    "imem": "数据区",
    "instruction": "指令系统",
    "microprogram": "微程序",
    "watch": "内部特殊数据",
    "message": "信息",
    "manual": "单元手动",
}
EXECUTION_MENU_INDICES = {
    "reset": 15,
    "run": 0,
    "pause": 14,
    "step_time": 4,
    "step_micro": 5,
    "step_inst": 6,
    "step_macro": 7,
    "interrupt": 17,
    "toggle_breakpoint": 1,
    "clear_breakpoints": 2,
}
FILE_MENU_INDICES = {"asm": 1, "is": 6}
ASSEMBLER_MENU_INDICES = {"TASM": 2, "MASM": 3}
RECONNECT_MENU_INDEX = (4, 4)
DETECT_MENU_INDEX = (5, 0)
STEP_ACTIONS = frozenset({"step_time", "step_micro", "step_inst", "step_macro"})
NON_MODAL_CLASSES = frozenset({
    "THintWindow", "SysShadow", "#32768", "ToolTipsClass32", "MSCTFIME UI", "IME",
})


def rect_list(rect) -> list[int]:
    if hasattr(rect, "left"):
        return [rect.left, rect.top, rect.right, rect.bottom]
    return [int(item) for item in rect]


class CMStudioDriver:
    def __init__(self):
        self.desktop = Desktop(backend="win32")
        self.app = Application(backend="win32")
        self.main = None
        self.process_id: int | None = None
        self.dpi_mode = enable_dpi_awareness()

    def _process_path(self, process_id: int) -> str:
        handle = None
        try:
            handle = win32api.OpenProcess(0x1000, False, process_id)
            return str(Path(win32process.GetModuleFileNameEx(handle, 0)).resolve())
        except Exception:
            return ""
        finally:
            if handle is not None:
                win32api.CloseHandle(handle)

    def find_main(self, timeout: float = 0.0, exe_path: str | None = None):
        deadline = time.monotonic() + timeout
        expected_path = str(Path(exe_path).resolve()).casefold() if exe_path else None
        while True:
            try:
                for window in self.desktop.windows(class_name=MAIN_CLASS, visible_only=True, top_level_only=True):
                    if expected_path and self._process_path(int(window.process_id())).casefold() != expected_path:
                        continue
                    return window
            except Exception:
                pass
            if time.monotonic() >= deadline:
                return None
            time.sleep(0.2)

    def launch_or_attach(self, exe_path: str | None = None) -> dict:
        exe_path = exe_path or os.environ.get("CMSTUDIO_EXE", r"D:\CMStudio\CMStudio.exe")
        before = self.inspect_modals()
        if before:
            return {"ok": False, "blocked": True, "error": "启动前检测到未处理弹窗", "modal_before": before, "modal_after": before}
        main = self.find_main(timeout=1.0, exe_path=exe_path)
        started = False
        if main is None:
            executable = Path(exe_path)
            if not executable.is_file():
                raise FileNotFoundError(f"CMStudio 可执行文件不存在: {executable}")
            subprocess.Popen([str(executable)], cwd=str(executable.parent))
            main = self.find_main(timeout=30.0, exe_path=exe_path)
            started = True
        if main is None:
            return {"ok": False, "started": started, "error": "主窗口 30 秒内未就绪", "modal_before": before, "modal_after": self.inspect_modals()}
        self.main = main
        self.process_id = int(main.process_id())
        self.app.connect(handle=main.handle)
        self.main = self.app.window(handle=main.handle)
        try:
            self.main.wait("enabled", timeout=10)
        except Exception:
            pass
        self.main.set_focus()
        time.sleep(0.3)
        after = self.inspect_modals()
        return {
            "ok": True,
            "started": started,
            "ready": not after,
            "process_id": self.process_id,
            "main_class": MAIN_CLASS,
            "title": self.main.window_text(),
            "rect": rect_list(self.main.rectangle()),
            "dpi_mode": self.dpi_mode,
            "modal_before": before,
            "modal_after": after,
        }

    def ensure_ready(self) -> dict | None:
        if self.main is None or self.process_id is None:
            result = self.launch_or_attach()
            if not result.get("ready"):
                return result
        return None

    def inspect_modals(self) -> list[dict]:
        if self.process_id is None:
            main = self.find_main(timeout=0.2)
            if main is None:
                return []
            self.process_id = int(main.process_id())
            self.main = main
        handles: list[int] = []

        def collect(hwnd, _):
            try:
                if not win32gui.IsWindowVisible(hwnd):
                    return
                _, process_id = win32process.GetWindowThreadProcessId(hwnd)
                class_name = win32gui.GetClassName(hwnd)
                if process_id != self.process_id or class_name in (MAIN_CLASS, "TApplication") or class_name in NON_MODAL_CLASSES:
                    return
                owner = win32gui.GetWindow(hwnd, win32con.GW_OWNER)
                known_dialog = class_name == "#32770" or class_name.startswith(("Tdlg", "TMessageForm")) or class_name == "TfrmAutoStepWin"
                if not known_dialog and not (self.main is not None and owner == self.main.handle and win32gui.GetWindowText(hwnd)):
                    return
                if known_dialog or owner == self.main.handle:
                    rect = win32gui.GetWindowRect(hwnd)
                    if rect[2] <= rect[0] or rect[3] <= rect[1]:
                        return
                    handles.append(hwnd)
            except Exception:
                pass

        win32gui.EnumWindows(collect, None)
        result = []
        for hwnd in handles:
            try:
                window = self.desktop.window(handle=hwnd)
                controls = []
                for child in window.children():
                    try:
                        if child.is_visible():
                            controls.append({
                                "class": child.class_name(),
                                "handle": child.handle,
                                "text": child.window_text(),
                                "rect": rect_list(child.rectangle()),
                            })
                    except Exception:
                        pass
                result.append({
                    "class": window.class_name(),
                    "title": window.window_text(),
                    "handle": hwnd,
                    "rect": rect_list(window.rectangle()),
                    "controls": controls,
                    "text": "\n".join(item["text"] for item in controls if item["text"]),
                })
            except Exception as error:
                result.append({"handle": hwnd, "error": str(error)})
        return result

    def guard(self) -> dict | None:
        modals = self.inspect_modals()
        if not modals:
            return None
        return {"ok": False, "blocked": True, "error": "检测到未处理模态弹窗，已停止 GUI 操作", "modals": modals}

    def _send(self, keys: str) -> None:
        if self.main is None:
            raise RuntimeError("CMStudio 尚未附着")
        self.main.set_focus()
        self.main.type_keys(keys)

    def _menu_item(self, top_index: int, sub_index: int):
        if self.main is None:
            raise RuntimeError("CMStudio 尚未附着")
        return self.main.menu().item(top_index).sub_menu().item(sub_index)

    def _send_menu_command(self, top_index: int, sub_index: int, asynchronous: bool = False) -> int:
        item = self._menu_item(top_index, sub_index)
        if not item.is_enabled():
            raise RuntimeError(f"菜单项当前不可用: top={top_index}, index={sub_index}, id={item.item_id()}")
        command_id = int(item.item_id())
        self.main.set_focus()
        if asynchronous:
            win32gui.PostMessage(self.main.handle, win32con.WM_COMMAND, command_id, 0)
            return command_id
        result = ctypes.windll.user32.SendMessageTimeoutW(
            self.main.handle, win32con.WM_COMMAND, command_id, 0, win32con.SMTO_ABORTIFHUNG, 5000, None,
        )
        if result == 0:
            raise RuntimeError(f"WM_COMMAND 派发失败: command_id={command_id}")
        return command_id

    @staticmethod
    def _get_check_state(handle: int) -> bool:
        result = ctypes.c_size_t()
        sent = ctypes.windll.user32.SendMessageTimeoutW(
            handle, win32con.BM_GETCHECK, 0, 0, win32con.SMTO_ABORTIFHUNG, 500, ctypes.byref(result),
        )
        if sent == 0:
            raise RuntimeError(f"BM_GETCHECK 派发失败: handle={handle}")
        return result.value == 1

    def _read_registers(self) -> dict[str, str]:
        registers: dict[str, str] = {}
        if self.main is None:
            return registers
        for panel in self.main.descendants(class_name="TPanel"):
            try:
                text = panel.window_text()
                if "=" in text and panel.is_visible():
                    name, value = text.split("=", 1)
                    registers[name] = value
            except Exception:
                continue
        return registers

    def _execution_running(self) -> bool:
        return self._menu_item(3, 14).is_enabled()

    def _pause_if_running(self) -> bool:
        if not self._execution_running():
            return False
        self._send_menu_command(3, 14)
        deadline = time.monotonic() + 3.0
        while time.monotonic() < deadline:
            if not self._execution_running():
                return True
            time.sleep(0.1)
        return False

    def _wait_modals(self, timeout: float = 1.0) -> list[dict]:
        deadline = time.monotonic() + timeout
        while True:
            modals = self.inspect_modals()
            if modals or time.monotonic() >= deadline:
                return modals
            time.sleep(0.1)

    def _page_controls(self):
        if self.main is None:
            raise RuntimeError("CMStudio 尚未附着")
        pages = list(self.main.descendants(class_name="TPageControl"))
        def order(page):
            rect = page.rectangle()
            return 0 if rect.left > 1000 else (1 if rect.top < 200 else 2)

        return sorted(pages, key=order)

    def select_tab(self, target: str) -> dict:
        ready = self.ensure_ready()
        if ready:
            return ready
        before = self.inspect_modals()
        blocked = self.guard()
        if blocked:
            blocked["modal_before"] = before
            return blocked
        if target == "full":
            return {"ok": True, "selected_tab": None, "rect": rect_list(self.main.rectangle()), "modal_before": before, "modal_after": []}
        if target not in TAB_LAYOUT and target != "manual":
            raise ValueError(f"不支持的标签页: {target}")
        pages = self._page_controls()
        if target == "manual":
            for page in pages:
                for sheet in page.children():
                    if sheet.class_name() == "TTabSheet" and sheet.window_text() == "单元手动":
                        self.main.set_focus()
                        return self._finish_tab(target, page, sheet)
            return {"ok": False, "error": "当前工作模式未显示“单元手动”标签页；请先设置对应控制方式", "modal_before": before, "modal_after": []}
        page_index, tab_index = TAB_LAYOUT[target]
        if len(pages) <= page_index:
            return {"ok": False, "error": "未找到预期 TPageControl", "modal_before": before, "modal_after": []}
        page = pages[page_index]
        rect = page.rectangle()
        if page_index == 0:
            x_offsets = [60, 180]
        elif page_index == 1:
            x_offsets = [80, 150, 220, 290]
        else:
            x_offsets = [60, 150, 250, 350]
        selected = None
        for attempt in range(3):
            click_physical(rect.left + x_offsets[tab_index], rect.top + 18)
            time.sleep(0.25)
            for sheet in page.children():
                if sheet.class_name() == "TTabSheet" and sheet.is_visible():
                    selected = sheet
                    break
            if selected is not None and selected.window_text() == TAB_LABELS[target]:
                break
        if selected is None:
            return {"ok": False, "error": "标签页点击后未发现可见 TTabSheet", "modal_before": before, "modal_after": self.inspect_modals()}
        return self._finish_tab(target, page, selected, before)

    def _finish_tab(self, target: str, page, sheet, before=None) -> dict:
        after = self.inspect_modals()
        expected = TAB_LABELS.get(target)
        if expected and sheet.window_text() != expected:
            return {
                "ok": False,
                "error": "标签页切换未生效",
                "expected_tab": expected,
                "selected_tab": sheet.window_text(),
                "modal_before": before or [],
                "modal_after": after,
            }
        return {
            "ok": not after,
            "blocked": bool(after),
            "selected_tab": sheet.window_text(),
            "tab_handle": sheet.handle,
            "page_handle": page.handle,
            "rect": rect_list(page.rectangle()),
            "modal_before": before or [],
            "modal_after": after,
        }

    def _find_file_dialog(self, timeout: float = 5.0):
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            for modal in self.inspect_modals():
                if modal.get("class") == "#32770" and modal.get("title") == "打开":
                    return self.desktop.window(handle=modal["handle"])
            time.sleep(0.1)
        return None

    def _resolve_unsaved_prompt(self) -> list[dict]:
        for modal in self.inspect_modals():
            if "保存" not in modal.get("text", ""):
                continue
            for control in modal.get("controls", []):
                if control.get("class") in ("Button", "TButton") and control.get("text", "").startswith("否"):
                    win32gui.PostMessage(control["handle"], win32con.BM_CLICK, 0, 0)
                    time.sleep(0.3)
        return self.inspect_modals()

    def _wait_open_dialog(self, timeout: float = 6.0):
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            modals = self.inspect_modals()
            for modal in modals:
                if modal.get("class") == "#32770" and modal.get("title") == "打开":
                    return self.desktop.window(handle=modal["handle"]), modals
            unsaved = [modal for modal in modals if "想保存文件吗" in modal.get("text", "") or "是否保存" in modal.get("text", "")]
            if unsaved:
                self._resolve_unsaved_prompt()
                continue
            time.sleep(0.1)
        return None, self.inspect_modals()

    def open_file(self, path: str | Path, kind: str = "asm") -> dict:
        ready = self.ensure_ready()
        if ready:
            return ready
        before = self.inspect_modals()
        blocked = self.guard()
        if blocked:
            blocked["modal_before"] = before
            return blocked
        if kind not in FILE_MENU_INDICES:
            raise ValueError("kind 仅支持 asm 或 is")
        file_path = Path(path).resolve()
        if not file_path.is_file():
            raise FileNotFoundError(f"待打开文件不存在: {file_path}")
        expected_suffix = ".asm" if kind == "asm" else ".is"
        if file_path.suffix.lower() != expected_suffix:
            raise ValueError(f"{kind} 文件后缀必须为 {expected_suffix}")
        try:
            command_id = self._send_menu_command(0, FILE_MENU_INDICES[kind], asynchronous=True)
            dialog, remaining = self._wait_open_dialog()
            if dialog is None:
                return {"ok": False, "blocked": bool(remaining), "error": "未出现打开文件对话框", "modal_before": before, "modal_after": remaining}
            edits = [edit for edit in dialog.descendants(class_name="Edit") if edit.is_visible()]
            if not edits:
                return {"ok": False, "error": "文件对话框未找到文件名输入框", "modal_before": before, "modal_after": self.inspect_modals()}
            edit = max(edits, key=lambda item: item.rectangle().width())
            edit.set_edit_text(str(file_path))
            filename_after_fill = edit.window_text()
            if filename_after_fill != str(file_path):
                return {"ok": False, "error": "文件名输入框填充失败", "expected": str(file_path), "actual": filename_after_fill, "modal_before": before, "modal_after": self.inspect_modals()}
            rect = edit.rectangle()
            click_physical((rect.left + rect.right) // 2, (rect.top + rect.bottom) // 2)
            edit.type_keys("{ENTER}")
            deadline = time.monotonic() + 8
            while time.monotonic() < deadline:
                if not any(item.get("handle") == dialog.handle for item in self.inspect_modals()):
                    break
                time.sleep(0.1)
            after = self._wait_modals(0.8)
            return {
                "ok": not after,
                "blocked": bool(after),
                "kind": kind,
                "command_id": command_id,
                "path": str(file_path),
                "filename_after_fill": filename_after_fill,
                "modal_before": before,
                "modal_after": after,
            }
        except Exception as error:
            return {"ok": False, "error": f"{type(error).__name__}: {error}", "modal_before": before, "modal_after": self.inspect_modals()}

    def open_project_files(self, asm_path: str | None = None, is_path: str | None = None) -> dict:
        steps = []
        if asm_path:
            result = self.open_file(asm_path, "asm")
            steps.append({"kind": "asm", **result})
            if not result.get("ok"):
                return {"ok": False, "steps": steps}
        if is_path:
            result = self.open_file(is_path, "is")
            steps.append({"kind": "is", **result})
            if not result.get("ok"):
                return {"ok": False, "steps": steps}
        if not steps:
            raise ValueError("asm_path 与 is_path 至少提供一个")
        return {"ok": True, "steps": steps}

    def _select_assembler(self, assembler: str) -> None:
        if assembler not in ("TASM", "MASM"):
            raise ValueError("assembler 仅支持 TASM 或 MASM")
        items = {name: self._menu_item(2, index) for name, index in ASSEMBLER_MENU_INDICES.items()}
        if items[assembler].is_checked():
            return
        self._send_menu_command(2, ASSEMBLER_MENU_INDICES[assembler])
        time.sleep(0.2)
        if not items[assembler].is_checked():
            raise RuntimeError(f"汇编器切换后菜单状态未更新: {assembler}")

    def _message_count(self) -> int | None:
        if self.main is None:
            return None
        for listbox in self.main.descendants(class_name="TListBox"):
            try:
                if listbox.is_visible():
                    result = ctypes.c_size_t()
                    ctypes.windll.user32.SendMessageTimeoutW(listbox.handle, 0x018B, 0, 0, 2, 500, ctypes.byref(result))
                    return int(result.value)
            except Exception:
                pass
        return None

    def _message_texts(self) -> list[str]:
        if self.main is None:
            return []
        for listbox in self.main.descendants(class_name="TListBox"):
            try:
                if listbox.is_visible():
                    return [str(item) for item in listbox.item_texts()]
            except Exception:
                pass
        return []

    def assemble_and_load(self, assembler: str = "TASM") -> dict:
        ready = self.ensure_ready()
        if ready:
            return ready
        before = self.inspect_modals()
        blocked = self.guard()
        if blocked:
            blocked["modal_before"] = before
            return blocked
        message_before = self._message_count()
        try:
            self._select_assembler(assembler)
            assemble_command = self._send_menu_command(2, 0)
            self._wait_modals(2.5)
            after = self.inspect_modals()
            result = {
                "ok": not after,
                "blocked": bool(after),
                "assembler": assembler,
                "assemble_command_id": assemble_command,
                "message_count_before": message_before,
                "message_count_after": self._message_count(),
                "modal_before": before,
                "modal_after": after,
                "note": "tabMessage 与状态栏不可通过 WM_GETTEXT 读取；请结合 message 截图确认",
            }
            if not after:
                from .vision_capture import VisionCapture

                captured = VisionCapture().capture_view(self, "message")
                if captured.get("ok"):
                    result["message_screenshot"] = {key: value for key, value in captured.items() if key != "png_bytes"}
                    result["message_count_after"] = self._message_count()
                    messages = self._message_texts()
                    result["message_lines"] = messages
                    result["error_lines"] = [
                        line for line in messages
                        if ("错误" in line or "error" in line.lower())
                        and not re.search(r"(?:语法)?错误\s*[:：]\s*0\b", line, re.IGNORECASE)
                    ]
                    result["assembly_succeeded"] = not result["error_lines"]
                    result["ok"] = not after and result["assembly_succeeded"]
                    result["blocked"] = bool(after)
            return result
        except Exception as error:
            return {"ok": False, "error": f"{type(error).__name__}: {error}", "modal_before": before, "modal_after": self.inspect_modals()}

    def control_execution(self, action: str, repeat: int = 1, interval_ms: int = 150) -> dict:
        ready = self.ensure_ready()
        if ready:
            return ready
        before = self.inspect_modals()
        blocked = self.guard()
        if blocked:
            blocked["modal_before"] = before
            return blocked
        if not isinstance(repeat, int) or isinstance(repeat, bool) or not 1 <= repeat <= 1000:
            raise ValueError("repeat 必须在 1..1000")
        if not isinstance(interval_ms, int) or isinstance(interval_ms, bool) or not 0 <= interval_ms <= 5000:
            raise ValueError("interval_ms 必须在 0..5000")
        if action not in EXECUTION_MENU_INDICES:
            raise ValueError(f"不支持的控制动作: {action}")
        completed = 0
        observations = []
        try:
            for index in range(repeat):
                iteration_before = self.inspect_modals()
                if iteration_before:
                    return {"ok": False, "blocked": True, "action": action, "repeat_completed": completed, "modal_before": before, "modal_after": iteration_before, "observations": observations}
                if action in STEP_ACTIONS and action != "step_time" and not self._read_registers():
                    self.select_tab("cpu")
                registers_before = self._read_registers()
                running_before = self._execution_running()
                command_id = self._send_menu_command(3, EXECUTION_MENU_INDICES[action])
                effect_observed = True
                effect_basis = "run_state_transition"
                registers_changed = False
                recovered = False
                if action in STEP_ACTIONS:
                    deadline = time.monotonic() + 3.0
                    while time.monotonic() < deadline:
                        registers_after = self._read_registers()
                        if registers_after != registers_before and not self._execution_running():
                            break
                        if not self._execution_running():
                            break
                        time.sleep(0.1)
                    registers_after = self._read_registers()
                    registers_changed = registers_after != registers_before
                    if action == "step_time":
                        effect_observed = not self._execution_running()
                        effect_basis = "stopped_state"
                    else:
                        effect_observed = registers_changed and not self._execution_running()
                        effect_basis = "register_change_and_stopped_state"
                    if self._execution_running():
                        recovered = self._pause_if_running()
                    if not effect_observed:
                        from .config_io import list_serial_ports

                        cp210x_found = any(item["is_cp210x"] for item in list_serial_ports())
                        modals = self.inspect_modals()
                        return {
                            "ok": False,
                            "blocked": bool(modals),
                            "action": action,
                            "repeat_completed": completed,
                            "command_id": command_id,
                            "command_dispatched": True,
                            "effect_observed": False,
                            "effect_basis": effect_basis,
                            "registers_changed": registers_changed,
                            "registers_before": registers_before,
                            "registers_after": self._read_registers(),
                            "running_before": running_before,
                            "running_after": self._execution_running(),
                            "recovered_to_stopped": recovered,
                            "hardware_required": not cp210x_found,
                            "error": (
                                "单拍命令已派发，但软件未自动停止；请确认 Dais-CMX16+ 已连接 CP210x 并处于可执行状态"
                                if action == "step_time"
                                else "单步命令已派发，但寄存器未推进且软件未自动停止；请确认 Dais-CMX16+ 已连接 CP210x 并处于可执行状态"
                            ),
                            "modal_before": before,
                            "modal_after": modals,
                            "observations": observations,
                        }
                elif action == "run":
                    deadline = time.monotonic() + 2.0
                    while time.monotonic() < deadline and not self._execution_running():
                        time.sleep(0.1)
                    effect_observed = self._execution_running()
                elif action in ("pause", "reset"):
                    deadline = time.monotonic() + 2.0
                    while time.monotonic() < deadline and self._execution_running():
                        time.sleep(0.1)
                    effect_observed = not self._execution_running()
                observations.append({
                    "iteration": index + 1,
                    "command_id": command_id,
                    "effect_observed": effect_observed,
                    "effect_basis": effect_basis,
                    "registers_changed": registers_changed,
                    "registers_before": registers_before,
                    "registers_after": self._read_registers(),
                    "running_before": running_before,
                    "running_after": self._execution_running(),
                    "recovered_to_stopped": recovered,
                })
                if not effect_observed:
                    return {"ok": False, "action": action, "repeat_completed": completed, "error": "菜单命令已派发，但未观察到预期运行状态变化", "modal_before": before, "modal_after": self.inspect_modals(), "observations": observations}
                completed += 1
                time.sleep(interval_ms / 1000)
                modals = self.inspect_modals()
                if modals:
                    return {"ok": False, "blocked": True, "action": action, "repeat_completed": completed, "modal_before": before, "modal_after": modals}
            return {"ok": True, "action": action, "repeat_completed": completed, "modal_before": before, "modal_after": self.inspect_modals(), "observations": observations}
        except Exception as error:
            try:
                recovered = self._pause_if_running()
            except Exception:
                recovered = False
            return {"ok": False, "action": action, "repeat_completed": completed, "error": str(error), "recovered_to_stopped": recovered, "modal_before": before, "modal_after": self.inspect_modals(), "observations": observations}

    def manual_unit_step(self, signals: dict[str, bool] | None = None, pulse: bool = True) -> dict:
        selection = self.select_tab("manual")
        if not selection.get("ok"):
            return selection
        page = self.desktop.window(handle=selection["page_handle"])
        changed = []
        try:
            for name, desired in (signals or {}).items():
                if not isinstance(desired, bool):
                    raise TypeError(f"信号 {name} 必须是 bool")
                matches = [control for control in page.descendants() if control.window_text() == name]
                if not matches:
                    raise ValueError(f"未找到控制信号: {name}")
                control = matches[0]
                blocked = self.guard()
                if blocked:
                    blocked["changed_signals"] = changed
                    return blocked
                checked = self._get_check_state(control.handle)
                if checked != desired:
                    win32gui.PostMessage(control.handle, win32con.BM_CLICK, 0, 0)
                    time.sleep(0.1)
                    if self._get_check_state(control.handle) != desired:
                        return {"ok": False, "error": f"信号点击后状态未变化: {name}", "changed_signals": changed, "modal_before": selection.get("modal_before", []), "modal_after": self.inspect_modals()}
                    changed.append(name)
            if pulse:
                blocked = self.guard()
                if blocked:
                    blocked["changed_signals"] = changed
                    return blocked
                buttons = [control for control in page.descendants() if "单脉冲" in control.window_text()]
                if not buttons:
                    raise ValueError("未找到单脉冲按钮")
                win32gui.PostMessage(buttons[0].handle, win32con.BM_CLICK, 0, 0)
            after = self._wait_modals(0.5)
            return {"ok": not after, "blocked": bool(after), "changed_signals": changed, "pulse": pulse, "modal_before": selection.get("modal_before", []), "modal_after": after}
        except Exception as error:
            return {"ok": False, "error": str(error), "changed_signals": changed, "modal_before": selection.get("modal_before", []), "modal_after": self.inspect_modals()}

    def handle_modal_dialog(self, button: str | None = None) -> dict:
        modals = self.inspect_modals()
        if not modals:
            return {"ok": True, "blocked": False, "dialogs": []}
        if button is None:
            return {"ok": True, "blocked": True, "dialogs": modals, "clicked": None}
        if button not in ("确定", "是", "否", "取消"):
            raise ValueError("button 仅支持 确定/是/否/取消")
        clicked = []
        for modal in modals:
            match = next((control for control in modal.get("controls", []) if control.get("text", "").startswith(button)), None)
            if match:
                win32gui.PostMessage(match["handle"], win32con.BM_CLICK, 0, 0)
                clicked.append({"dialog": modal.get("title"), "button": button})
            elif button == "取消":
                try:
                    self.desktop.window(handle=modal["handle"]).type_keys("{ESC}")
                    clicked.append({"dialog": modal.get("title"), "button": "ESC"})
                except Exception:
                    pass
        time.sleep(0.4)
        return {"ok": bool(clicked), "blocked": bool(self.inspect_modals()), "dialogs_before": modals, "clicked": clicked, "dialogs_after": self.inspect_modals()}

    def get_status_and_logs(self) -> dict:
        ready = self.ensure_ready()
        if ready:
            return ready
        before = self.inspect_modals()
        status_bars = []
        registers = {}
        if self.main is not None:
            for status in self.main.descendants(class_name="TStatusBar"):
                status_bars.append({"handle": status.handle, "text": status.window_text(), "readable": bool(status.window_text()), "rect": rect_list(status.rectangle())})
            registers = self._read_registers()
        return {
            "ok": not before,
            "blocked": bool(before),
            "process_id": self.process_id,
            "title": self.main.window_text(),
            "status_bars": status_bars,
            "registers": registers,
            "message_count": self._message_count(),
            "message_text_readable": bool(self._message_texts()),
            "message_lines": self._message_texts(),
            "message_note": "信息页切换到可见状态后可通过 TListBox.item_texts() 读取；空列表返回空数组。",
            "modals": before,
            "active_tabs": self._active_tabs(),
            "modal_before": before,
            "modal_after": self.inspect_modals(),
        }

    def _active_tabs(self) -> list[str]:
        result = []
        for page in self._page_controls():
            for sheet in page.children():
                if sheet.class_name() == "TTabSheet" and sheet.is_visible():
                    result.append(sheet.window_text())
        return result

    def reconnect_and_detect(self, run_detect: bool = False) -> dict:
        ready = self.ensure_ready()
        if ready:
            return ready
        before = self.inspect_modals()
        blocked = self.guard()
        if blocked:
            blocked["modal_before"] = before
            return blocked
        try:
            from .config_io import list_serial_ports

            cp210x_found = any(item["is_cp210x"] for item in list_serial_ports())
            if not cp210x_found:
                return {
                    "ok": False,
                    "blocked": False,
                    "command_dispatched": False,
                    "command_id": self._menu_item(*RECONNECT_MENU_INDEX).item_id(),
                    "cp210x_found": False,
                    "hardware_required": True,
                    "reconnected": False,
                    "error": "未找到 CP210x，已跳过可能阻塞的重新联机命令",
                    "modal_before": before,
                    "modal_after": self.inspect_modals(),
                    "detection": {"skipped": True, "reason": "no_cp210x"},
                }
            reconnect_item = self._menu_item(*RECONNECT_MENU_INDEX)
            if not reconnect_item.is_enabled():
                after_reconnect = self.inspect_modals()
                result = {
                    "ok": not after_reconnect,
                    "blocked": bool(after_reconnect),
                    "command_dispatched": False,
                    "command_id": int(reconnect_item.item_id()),
                    "cp210x_found": True,
                    "hardware_required": False,
                    "reconnected": not after_reconnect,
                    "already_online": True,
                    "reconnect_skipped": "menu_disabled",
                    "modal_before": before,
                    "modal_after": after_reconnect,
                }
            else:
                reconnect_command = self._send_menu_command(*RECONNECT_MENU_INDEX, asynchronous=True)
                after_reconnect = self._wait_modals(2.0)
                result = {
                    "ok": not after_reconnect,
                    "blocked": bool(after_reconnect),
                    "command_dispatched": True,
                    "command_id": reconnect_command,
                    "cp210x_found": cp210x_found,
                    "hardware_required": not cp210x_found,
                    "reconnected": cp210x_found and not after_reconnect,
                    "modal_before": before,
                    "modal_after": after_reconnect,
                }
            if run_detect and not cp210x_found:
                result["detection"] = {"skipped": True, "reason": "no_cp210x"}
            elif run_detect and not after_reconnect:
                detect_command = self._send_menu_command(*DETECT_MENU_INDEX, asynchronous=True)
                detection = self._wait_modals(2.0)
                screenshot = None
                if detection:
                    from .vision_capture import VisionCapture

                    captured = VisionCapture().capture_window(detection[0]["handle"], label="detect")
                    screenshot = {key: value for key, value in captured.items() if key != "png_bytes"}
                result["detection"] = {"command_id": detect_command, "dialogs": detection, "screenshot": screenshot}
                if detection:
                    self.handle_modal_dialog("取消")
                    remaining = self.inspect_modals()
                    result["blocked"] = bool(remaining)
                    result["ok"] = not remaining
            result["modal_after"] = self.inspect_modals()
            return result
        except Exception as error:
            return {"ok": False, "error": str(error), "modal_before": before, "modal_after": self.inspect_modals()}
