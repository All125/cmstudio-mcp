from __future__ import annotations

import argparse
import ctypes
import json
import subprocess
import time
import win32con
import win32api
import win32gui
import win32process
from pathlib import Path

from PIL import ImageGrab
from pywinauto import Desktop


ROOT = Path(__file__).resolve().parents[1]
REPORT_DIR = ROOT / "reports"


def enable_dpi_awareness() -> str:
    try:
        if ctypes.windll.user32.SetProcessDpiAwarenessContext(ctypes.c_void_p(-4)):
            return "per_monitor_v2"
    except (AttributeError, OSError):
        pass
    try:
        ctypes.windll.user32.SetProcessDPIAware()
        return "system"
    except (AttributeError, OSError):
        return "unavailable"


def value(callback, default=None):
    try:
        result = callback()
        return result() if callable(result) else result
    except Exception as error:
        return {"error": f"{type(error).__name__}: {error}"}


def rect_value(callback):
    try:
        rect = callback()
        return [rect.left, rect.top, rect.right, rect.bottom]
    except Exception as error:
        return {"error": f"{type(error).__name__}: {error}"}


def describe(control, depth: int = 0) -> dict:
    info = control.element_info
    children = []
    try:
        children = [describe(child, depth + 1) for child in control.children()]
    except Exception as error:
        children = [{"error": f"{type(error).__name__}: {error}"}]
    return {
        "depth": depth,
        "class": value(lambda: info.class_name),
        "name": value(lambda: info.name),
        "automation_id": value(lambda: info.automation_id, ""),
        "control_type": value(lambda: info.control_type),
        "handle": value(lambda: info.handle),
        "rectangle": rect_value(lambda: info.rectangle),
        "visible": value(lambda: info.visible),
        "enabled": value(lambda: info.enabled),
        "window_text": value(lambda: control.window_text()),
        "text_length": value(lambda: len(control.window_text())),
        "children": children,
    }


def process_path(process_id: int) -> str:
    handle = None
    try:
        handle = win32api.OpenProcess(0x1000, False, process_id)
        return str(Path(win32process.GetModuleFileNameEx(handle, 0)).resolve())
    except Exception:
        return ""
    finally:
        if handle is not None:
            win32api.CloseHandle(handle)


def find_main(desktop: Desktop, timeout: float = 30.0, exe_path: str | None = None):
    deadline = time.monotonic() + timeout
    last_error = None
    expected_path = str(Path(exe_path).resolve()).casefold() if exe_path else None
    while time.monotonic() < deadline:
        try:
            for window in desktop.windows(class_name="Dais-CMStudio", visible_only=True, top_level_only=True):
                if expected_path and process_path(int(window.process_id())).casefold() != expected_path:
                    continue
                return desktop.window(handle=window.handle)
            raise RuntimeError("没有匹配可执行路径的 CMStudio 主窗口")
        except Exception as error:
            last_error = error
            time.sleep(0.25)
    raise RuntimeError(f"CMStudio 主窗口未就绪: {last_error}")


def menu_items(menu) -> list[dict]:
    result = []
    for index in range(menu.item_count()):
        item = menu.item(index)
        children = []
        try:
            if item.sub_menu():
                children = menu_items(item.sub_menu())
        except Exception:
            pass
        result.append({
            "index": index,
            "item_id": value(item.item_id),
            "text": value(item.text),
            "state": value(item.state),
            "children": children,
        })
    return result


def click_physical(x: int, y: int) -> None:
    ctypes.windll.user32.SetCursorPos(int(x), int(y))
    ctypes.windll.user32.mouse_event(win32con.MOUSEEVENTF_LEFTDOWN, 0, 0, 0, 0)
    ctypes.windll.user32.mouse_event(win32con.MOUSEEVENTF_LEFTUP, 0, 0, 0, 0)
    time.sleep(0.25)


def select_tab(page, tab_index: int) -> str:
    offsets = {
        2: [40, 200],
        4: [50, 160, 270, 380],
    }
    tab_counts = [2, 4, 4]
    rect = page.rectangle()
    page_index = 0 if rect.left > 1000 else (1 if rect.top < 200 else 2)
    if page_index == 2:
        x_offset = [60, 180, 270, 400][tab_index]
    else:
        x_offset = offsets[tab_counts[page_index]][tab_index]
    click_physical(rect.left + x_offset, rect.top + 18)
    time.sleep(0.2)
    for child in page.children():
        if child.class_name() == "TTabSheet" and child.is_visible():
            return child.window_text()
    return ""


def process_dialogs(desktop: Desktop, process_id: int) -> list:
    result = []
    excluded = {"Dais-CMStudio", "TApplication", "THintWindow", "SysShadow", "#32768", "ToolTipsClass32", "MSCTFIME UI", "IME"}
    for window in desktop.windows(visible_only=True):
        try:
            if window.process_id() != process_id or window.handle == process_id:
                continue
            if window.class_name() in excluded:
                continue
            result.append(window)
        except Exception:
            continue
    return result


def dialog_details(window) -> dict:
    controls = []
    for child in window.children():
        try:
            controls.append({
                "class": child.class_name(),
                "handle": child.handle,
                "text": child.window_text(),
                "visible": child.is_visible(),
                "enabled": child.is_enabled(),
                "rect": rect_value(child.rectangle),
            })
        except Exception as error:
            controls.append({"error": str(error)})
    edits = []
    buttons = []
    for child in window.descendants():
        try:
            if child.is_visible() and child.class_name() == "Edit":
                edits.append({"handle": child.handle, "text": child.window_text(), "rect": rect_value(child.rectangle)})
            if child.is_visible() and child.class_name() == "Button":
                buttons.append({"handle": child.handle, "text": child.window_text(), "rect": rect_value(child.rectangle)})
        except Exception:
            pass
    return {
        "class": window.class_name(),
        "title": window.window_text(),
        "handle": window.handle,
        "rect": rect_value(window.rectangle),
        "controls": controls,
        "edits": edits,
        "buttons": buttons,
    }


def dismiss_dialog(window) -> None:
    window.type_keys("{ESC}")
    time.sleep(0.2)
    try:
        if window.is_visible():
            for button in window.descendants(class_name="Button"):
                if button.is_visible() and button.window_text().startswith("取消"):
                    button.click()
                    return
    except Exception:
        pass


def run(exe_path: str) -> dict:
    dpi_mode = enable_dpi_awareness()
    desktop = Desktop(backend="win32")
    try:
        main = find_main(desktop, timeout=2, exe_path=exe_path)
        started = False
    except RuntimeError:
        subprocess.Popen([exe_path], cwd=str(Path(exe_path).parent))
        main = find_main(desktop, exe_path=exe_path)
        started = True

    main = find_main(desktop, exe_path=exe_path)
    main.wait("enabled", timeout=15)
    main.set_focus()
    time.sleep(1.5)
    report = {
        "dpi_awareness": dpi_mode,
        "started_by_probe": started,
        "process_id": value(main.process_id),
        "main": describe(main),
        "menu": menu_items(main.menu()),
        "tabs": [],
        "menu_checks": [],
        "dialogs_after_checks": [],
    }

    page_controls = main.descendants(class_name="TPageControl")
    report["page_controls"] = []
    for page_index, page in enumerate(page_controls):
        report["page_controls"].append({
            "page_index": page_index,
            "handle": page.handle,
            "class": page.class_name(),
            "rect": rect_value(page.rectangle),
        })
        for tab_index in range([2, 4, 4][page_index]):
            entry = {"page_index": page_index, "tab_index": tab_index}
            try:
                text = select_tab(page, tab_index)
                visible = [child for child in page.children() if child.class_name() == "TTabSheet" and child.is_visible()]
                entry.update({
                    "text": text,
                    "handle": visible[0].handle if visible else None,
                    "rect": rect_value(visible[0].rectangle) if visible else None,
                    "selected": bool(text),
                })
            except Exception as error:
                entry.update({"selected": False, "error": str(error)})
            report["tabs"].append(entry)

    if len(page_controls) >= 2:
        select_tab(page_controls[0], 0)
        select_tab(page_controls[1], 0)

    status_controls = []
    for status in main.descendants(class_name="TStatusBar"):
        status_controls.append({
            "handle": status.handle,
            "class": status.class_name(),
            "rect": rect_value(status.rectangle),
            "window_text": value(status.window_text),
            "text_length": value(lambda: len(status.window_text())),
            "child_count": value(lambda: len(status.children())),
        })
    report["status_bars"] = status_controls

    if len(page_controls) == 3:
        select_tab(page_controls[2], 3)
        message_controls = []
        for sheet in page_controls[2].children():
            if sheet.class_name() == "TTabSheet" and sheet.is_visible():
                for child in sheet.children():
                    item = {
                        "class": child.class_name(),
                        "handle": child.handle,
                        "window_text": value(child.window_text),
                        "text_length": value(lambda: len(child.window_text())),
                    }
                    try:
                        item["item_texts"] = child.item_texts()
                    except Exception as error:
                        item["item_texts_error"] = str(error)
                    message_controls.append(item)
        report["message_controls"] = message_controls

    menu_select_result = {"available": True}
    try:
        main.menu_select("文件(&F)->打开(&O)...")
        time.sleep(0.5)
        dialogs = process_dialogs(desktop, int(report["process_id"]))
        menu_select_result["dialogs"] = [dialog_details(dialog) for dialog in dialogs]
        for dialog in dialogs:
            dismiss_dialog(dialog)
    except Exception as error:
        menu_select_result.update({"available": False, "error": f"{type(error).__name__}: {error}"})
    report["menu_checks"].append({"method": "menu_select", "path": "文件->打开", **menu_select_result})

    menu_paths = [
        ("file_open", ("%f", "o")),
        ("load_microprogram", ("%f", "{DOWN 5}{ENTER}")),
        ("search_comm", ("%s", "{DOWN}{ENTER}")),
    ]
    for name, keys in menu_paths:
        entry = {"name": name}
        try:
            main.set_focus()
            main.type_keys(keys[0])
            time.sleep(0.2)
            main.type_keys(keys[1])
            time.sleep(0.6)
            dialogs = process_dialogs(desktop, int(report["process_id"]))
            entry["dialogs"] = [dialog_details(dialog) for dialog in dialogs]
            entry["success"] = bool(dialogs)
            if dialogs and name == "file_open":
                edits = [window for window in dialogs[0].descendants(class_name="Edit") if window.is_visible()]
                if edits:
                    edits[0].set_edit_text(str(REPORT_DIR / "phase1-copy.ASM"))
                    entry["filename_after_fill"] = edits[0].window_text()
            for dialog in dialogs:
                dismiss_dialog(dialog)
        except Exception as error:
            entry.update({"success": False, "error": f"{type(error).__name__}: {error}"})
        report["menu_checks"].append(entry)

    report["dialogs_after_checks"] = [dialog_details(dialog) for dialog in process_dialogs(desktop, int(report["process_id"]))]

    bounds = rect_value(main.rectangle)
    if isinstance(bounds, list) and len(bounds) == 4:
        desktop_image = ImageGrab.grab(all_screens=True)
        image = desktop_image.crop(tuple(bounds))
        REPORT_DIR.mkdir(parents=True, exist_ok=True)
        image_path = REPORT_DIR / "phase1-main.png"
        image.save(image_path)
        report["main_screenshot"] = {
            "path": str(image_path),
            "bounds": bounds,
            "size": image.size,
            "desktop_size": desktop_image.size,
            "dimensions_match_rect": image.size == (bounds[2] - bounds[0], bounds[3] - bounds[1]),
        }
        for page_index, page in enumerate(page_controls):
            rect = rect_value(page.rectangle())
            if isinstance(rect, list) and len(rect) == 4:
                crop = desktop_image.crop(tuple(rect))
                crop.save(REPORT_DIR / f"phase1-page-{page_index}.png")

    dialogs = desktop.windows(class_name="#32770", visible_only=True)
    for dialog in dialogs:
        try:
            dialog.type_keys("{ESC}")
        except Exception:
            pass
    return report


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--exe", default=r"D:\CMStudio\CMStudio.exe")
    args = parser.parse_args()
    report = run(args.exe)
    REPORT_DIR.mkdir(parents=True, exist_ok=True)
    output = REPORT_DIR / "phase1-probe.json"
    output.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"报告: {output}")
    print(f"DPI: {report['dpi_awareness']}; PID: {report['process_id']}")
    print(json.dumps(report["main"], ensure_ascii=False, indent=2))
    print("MENU")
    print(json.dumps(report["menu"], ensure_ascii=False, indent=2))
    print("TABS")
    print(json.dumps(report["tabs"], ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
