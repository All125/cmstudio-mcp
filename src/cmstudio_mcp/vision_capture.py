from __future__ import annotations

import base64
import ctypes
import io
import time
from datetime import datetime
from pathlib import Path

import win32con
import win32gui
import win32ui
from mcp.types import ImageContent
from PIL import Image, ImageChops, ImageGrab


def enable_dpi_awareness() -> str:
    user32 = ctypes.windll.user32
    try:
        function = user32.SetProcessDpiAwarenessContext
        function.argtypes = [ctypes.c_void_p]
        function.restype = ctypes.c_bool
        if function(ctypes.c_void_p(-4)):
            return "per_monitor_v2"
    except (AttributeError, OSError):
        pass
    try:
        user32.SetProcessDPIAware()
        return "system"
    except (AttributeError, OSError):
        return "unavailable"


def click_physical(x: int, y: int) -> None:
    user32 = ctypes.windll.user32
    user32.SetCursorPos(int(x), int(y))
    user32.mouse_event(win32con.MOUSEEVENTF_LEFTDOWN, 0, 0, 0, 0)
    user32.mouse_event(win32con.MOUSEEVENTF_LEFTUP, 0, 0, 0, 0)
    time.sleep(0.2)


def png_bytes(image) -> bytes:
    stream = io.BytesIO()
    image.save(stream, format="PNG", optimize=True)
    return stream.getvalue()


def crop_black_borders(image: Image.Image) -> tuple[Image.Image, list[int] | None]:
    rgb_image = image.convert("RGB")
    black = Image.new("RGB", rgb_image.size, (0, 0, 0))
    bbox = ImageChops.difference(rgb_image, black).getbbox()
    if bbox is None or bbox == (0, 0, rgb_image.width, rgb_image.height):
        return rgb_image, None
    return rgb_image.crop(bbox), [int(item) for item in bbox]


def image_content(data: bytes) -> ImageContent:
    return ImageContent(
        type="image",
        data=base64.b64encode(data).decode("ascii"),
        mimeType="image/png",
    )


class VisionCapture:
    def __init__(self, output_dir: str | Path | None = None):
        self.dpi_mode = enable_dpi_awareness()
        self.output_dir = Path(output_dir) if output_dir else Path(__file__).resolve().parents[2] / "artifacts" / "captures"
        self.output_dir.mkdir(parents=True, exist_ok=True)

    def capture_rect(self, rect, label: str = "view", save: bool = True) -> dict:
        if isinstance(rect, dict):
            rect = [rect["left"], rect["top"], rect["right"], rect["bottom"]]
        elif hasattr(rect, "left"):
            rect = [rect.left, rect.top, rect.right, rect.bottom]
        rect = [int(item) for item in rect]
        if rect[2] <= rect[0] or rect[3] <= rect[1]:
            raise ValueError(f"非法截图区域: {rect}")
        desktop = ImageGrab.grab(all_screens=True)
        image = desktop.crop(tuple(rect))
        data = png_bytes(image)
        output_path = None
        if save:
            stamp = datetime.now().strftime("%Y%m%d_%H%M%S_%f")
            output_path = self.output_dir / f"{label}-{stamp}.png"
            output_path.write_bytes(data)
        return {
            "png_bytes": data,
            "path": str(output_path) if output_path else None,
            "rect": rect,
            "width": image.width,
            "height": image.height,
            "desktop_size": desktop.size,
            "dpi_mode": self.dpi_mode,
            "dimensions_match_rect": image.size == (rect[2] - rect[0], rect[3] - rect[1]),
        }

    def capture_hwnd(self, hwnd: int, label: str = "dialog", save: bool = True) -> dict:
        rect = win32gui.GetWindowRect(hwnd)
        width = rect[2] - rect[0]
        height = rect[3] - rect[1]
        window_dc = win32gui.GetWindowDC(hwnd)
        memory_dc = win32ui.CreateDCFromHandle(window_dc)
        compatible_dc = memory_dc.CreateCompatibleDC()
        bitmap = win32ui.CreateBitmap()
        bitmap.CreateCompatibleBitmap(memory_dc, width, height)
        previous = compatible_dc.SelectObject(bitmap)
        try:
            printed = ctypes.windll.user32.PrintWindow(hwnd, compatible_dc.GetSafeHdc(), 2)
            bits = bitmap.GetBitmapBits(True)
            image = Image.frombuffer("RGB", (width, height), bits, "raw", "BGRX", 0, 1)
            luminance = image.convert("L")
            if not printed or luminance.getextrema()[1] - luminance.getextrema()[0] < 5:
                return self.capture_rect(rect, label=label, save=save)
            image, crop_bbox = crop_black_borders(image)
            data = png_bytes(image)
            output_path = None
            if save:
                stamp = datetime.now().strftime("%Y%m%d_%H%M%S_%f")
                output_path = self.output_dir / f"{label}-{stamp}.png"
                output_path.write_bytes(data)
            return {
                "png_bytes": data,
                "path": str(output_path) if output_path else None,
                "rect": list(rect),
                "width": image.width,
                "height": image.height,
                "raw_width": width,
                "raw_height": height,
                "desktop_size": ImageGrab.grab(all_screens=True).size,
                "dpi_mode": self.dpi_mode,
                "dimensions_match_rect": image.size == (width, height),
                "crop_applied": crop_bbox is not None,
                "crop_bbox": crop_bbox,
                "capture_method": "print_window",
            }
        finally:
            compatible_dc.SelectObject(previous)
            win32gui.DeleteObject(bitmap.GetHandle())
            compatible_dc.DeleteDC()
            win32gui.ReleaseDC(hwnd, window_dc)

    def capture_window(self, hwnd: int, label: str = "dialog", save: bool = True) -> dict:
        return self.capture_hwnd(hwnd, label=label, save=save)

    def capture_view(self, driver, target: str = "cpu", save: bool = True) -> dict:
        selection = driver.select_tab(target)
        if not selection.get("ok"):
            return {"ok": False, "selection": selection}
        driver.main.set_focus()
        time.sleep(0.25)
        if selection.get("page_handle"):
            result = self.capture_hwnd(selection["page_handle"], label=target, save=save)
        else:
            result = self.capture_hwnd(driver.main.handle, label=target, save=save)
        result.update({
            "ok": True,
            "target": target,
            "selected_tab": selection["selected_tab"],
            "modal_before": selection.get("modal_before", []),
            "modal_after": driver.inspect_modals(),
        })
        return result
