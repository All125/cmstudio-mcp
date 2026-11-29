from __future__ import annotations

import ctypes
from types import SimpleNamespace

import pytest

from cmstudio_mcp import config_io
from cmstudio_mcp import ui_driver
from cmstudio_mcp.ui_driver import (
    ASSEMBLER_MENU_INDICES,
    DETECT_MENU_INDEX,
    EXECUTION_MENU_INDICES,
    FILE_MENU_INDICES,
    RECONNECT_MENU_INDEX,
    CMStudioDriver,
)


class FakeMenuItem:
    def __init__(self, command_id: int, *, enabled: bool = True, checked: bool = False):
        self.command_id = command_id
        self.enabled = enabled
        self.checked = checked

    def item_id(self) -> int:
        return self.command_id

    def is_enabled(self) -> bool:
        return self.enabled

    def is_checked(self) -> bool:
        return self.checked


class FakeSubMenu:
    def __init__(self, items: dict[int, FakeMenuItem]):
        self.items = items

    def item(self, index: int) -> FakeMenuItem:
        return self.items[index]

    def sub_menu(self) -> FakeSubMenu:
        return self


class FakeMenu:
    def __init__(self, submenus: dict[int, FakeSubMenu]):
        self.submenus = submenus

    def item(self, index: int) -> FakeSubMenu:
        return self.submenus[index]


def bare_driver(menu: FakeMenu | None = None) -> CMStudioDriver:
    driver = object.__new__(CMStudioDriver)
    driver.main = SimpleNamespace(handle=1234, set_focus=lambda: None, menu=lambda: menu)
    return driver


def test_measured_menu_mappings() -> None:
    assert FILE_MENU_INDICES == {"asm": 1, "is": 6}
    assert ASSEMBLER_MENU_INDICES == {"TASM": 2, "MASM": 3}
    assert RECONNECT_MENU_INDEX == (4, 4)
    assert DETECT_MENU_INDEX == (5, 0)
    assert EXECUTION_MENU_INDICES["interrupt"] == 17


def test_asynchronous_menu_command_uses_post_message(monkeypatch: pytest.MonkeyPatch) -> None:
    menu = FakeMenu({0: FakeSubMenu({1: FakeMenuItem(3)})})
    driver = bare_driver(menu)
    posted: list[tuple[int, int, int, int]] = []
    monkeypatch.setattr(ui_driver.win32gui, "PostMessage", lambda *args: posted.append(args))

    assert driver._send_menu_command(0, 1, asynchronous=True) == 3
    assert posted == [(1234, ui_driver.win32con.WM_COMMAND, 3, 0)]


def test_disabled_menu_command_is_rejected(monkeypatch: pytest.MonkeyPatch) -> None:
    menu = FakeMenu({3: FakeSubMenu({17: FakeMenuItem(54, enabled=False)})})
    driver = bare_driver(menu)
    monkeypatch.setattr(ui_driver.time, "sleep", lambda _: None)

    with pytest.raises(RuntimeError, match="菜单项当前不可用"):
        driver._send_menu_command(3, 17)


@pytest.mark.parametrize(("message_result", "expected"), [(0, False), (1, True), (2, False)])
def test_get_check_state_uses_message_result(
    monkeypatch: pytest.MonkeyPatch, message_result: int, expected: bool,
) -> None:
    def fake_send(_handle, message, _wparam, _lparam, _flags, _timeout, result_pointer):
        assert message == ui_driver.win32con.BM_GETCHECK
        ctypes.cast(result_pointer, ctypes.POINTER(ctypes.c_size_t))[0] = message_result
        return 1

    monkeypatch.setattr(ui_driver.ctypes.windll.user32, "SendMessageTimeoutW", fake_send)
    assert CMStudioDriver._get_check_state(99) is expected


def test_get_check_state_reports_send_failure(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(ui_driver.ctypes.windll.user32, "SendMessageTimeoutW", lambda *args: 0)
    with pytest.raises(RuntimeError, match="BM_GETCHECK 派发失败"):
        CMStudioDriver._get_check_state(99)


def test_select_assembler_uses_menu_check_state(monkeypatch: pytest.MonkeyPatch) -> None:
    tasm = FakeMenuItem(32, checked=True)
    masm = FakeMenuItem(33, checked=False)
    menu = FakeMenu({2: FakeSubMenu({2: tasm, 3: masm})})
    driver = bare_driver(menu)
    calls: list[tuple[int, int]] = []

    def fake_send(top_index: int, sub_index: int) -> int:
        calls.append((top_index, sub_index))
        if (top_index, sub_index) == (2, 3):
            masm.checked = True
        return 33

    monkeypatch.setattr(driver, "_send_menu_command", fake_send)
    monkeypatch.setattr(ui_driver.time, "sleep", lambda _: None)

    driver._select_assembler("TASM")
    assert calls == []
    driver._select_assembler("MASM")
    assert calls == [(2, 3)]


def test_step_time_accepts_stopped_state_without_register_change(monkeypatch: pytest.MonkeyPatch) -> None:
    driver = bare_driver()
    running_states = iter([False, True, True, False, False, False, False])
    monkeypatch.setattr(driver, "ensure_ready", lambda: None)
    monkeypatch.setattr(driver, "guard", lambda: None)
    monkeypatch.setattr(driver, "inspect_modals", lambda: [])
    monkeypatch.setattr(driver, "_read_registers", lambda: {"PC": "0000"})
    monkeypatch.setattr(driver, "_execution_running", lambda: next(running_states))
    monkeypatch.setattr(driver, "_send_menu_command", lambda *args: 41)
    monkeypatch.setattr(ui_driver.time, "sleep", lambda _: None)

    result = driver.control_execution("step_time")

    assert result["ok"], result
    assert result["repeat_completed"] == 1
    assert result["observations"][0]["effect_basis"] == "stopped_state"
    assert result["observations"][0]["registers_changed"] is False


def test_manual_unit_step_reads_back_clicked_signal(monkeypatch: pytest.MonkeyPatch) -> None:
    signal = SimpleNamespace(handle=10, window_text=lambda: "LDIR")
    pulse = SimpleNamespace(handle=11, window_text=lambda: "单脉冲")
    page = SimpleNamespace(descendants=lambda: [signal, pulse])
    driver = bare_driver()
    driver.desktop = SimpleNamespace(window=lambda handle: page)
    states = iter([False, True])
    posted: list[tuple[int, int, int, int]] = []
    monkeypatch.setattr(driver, "select_tab", lambda target: {"ok": True, "page_handle": 20, "modal_before": []})
    monkeypatch.setattr(driver, "guard", lambda: None)
    monkeypatch.setattr(driver, "_get_check_state", lambda handle: next(states))
    monkeypatch.setattr(driver, "_wait_modals", lambda timeout: [])
    monkeypatch.setattr(driver, "inspect_modals", lambda: [])
    monkeypatch.setattr(ui_driver.win32gui, "PostMessage", lambda *args: posted.append(args))
    monkeypatch.setattr(ui_driver.time, "sleep", lambda _: None)

    result = driver.manual_unit_step({"LDIR": True}, pulse=True)

    assert result["ok"], result
    assert result["changed_signals"] == ["LDIR"]
    assert posted == [
        (10, ui_driver.win32con.BM_CLICK, 0, 0),
        (11, ui_driver.win32con.BM_CLICK, 0, 0),
    ]


def test_manual_unit_step_reports_failed_check_readback(monkeypatch: pytest.MonkeyPatch) -> None:
    signal = SimpleNamespace(handle=10, window_text=lambda: "LDIR")
    page = SimpleNamespace(descendants=lambda: [signal])
    driver = bare_driver()
    driver.desktop = SimpleNamespace(window=lambda handle: page)
    posted: list[tuple[int, int, int, int]] = []
    monkeypatch.setattr(driver, "select_tab", lambda target: {"ok": True, "page_handle": 20, "modal_before": []})
    monkeypatch.setattr(driver, "guard", lambda: None)
    monkeypatch.setattr(driver, "_get_check_state", lambda handle: False)
    monkeypatch.setattr(driver, "_wait_modals", lambda timeout: [])
    monkeypatch.setattr(driver, "inspect_modals", lambda: [])
    monkeypatch.setattr(ui_driver.win32gui, "PostMessage", lambda *args: posted.append(args))
    monkeypatch.setattr(ui_driver.time, "sleep", lambda _: None)

    result = driver.manual_unit_step({"LDIR": True}, pulse=False)

    assert not result["ok"]
    assert "状态未变化" in result["error"]
    assert result["changed_signals"] == []
    assert posted == [(10, ui_driver.win32con.BM_CLICK, 0, 0)]


def test_reconnect_and_detect_dispatches_measured_commands_with_hardware(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    menu = FakeMenu({
        4: FakeSubMenu({4: FakeMenuItem(62)}),
        5: FakeSubMenu({0: FakeMenuItem(65)}),
    })
    driver = bare_driver(menu)
    calls: list[tuple[int, int, bool]] = []
    monkeypatch.setattr(driver, "ensure_ready", lambda: None)
    monkeypatch.setattr(driver, "guard", lambda: None)
    monkeypatch.setattr(driver, "inspect_modals", lambda: [])
    monkeypatch.setattr(driver, "_wait_modals", lambda timeout: [])
    monkeypatch.setattr(config_io, "list_serial_ports", lambda: [{"is_cp210x": True}])

    def fake_send(top_index: int, sub_index: int, asynchronous: bool = False) -> int:
        calls.append((top_index, sub_index, asynchronous))
        return menu.item(top_index).item(sub_index).item_id()

    monkeypatch.setattr(driver, "_send_menu_command", fake_send)

    result = driver.reconnect_and_detect(run_detect=True)

    assert result["ok"], result
    assert result["command_id"] == 62
    assert result["detection"]["command_id"] == 65
    assert calls == [(4, 4, True), (5, 0, True)]


def test_reconnect_and_detect_skips_commands_without_cp210x(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    menu = FakeMenu({4: FakeSubMenu({4: FakeMenuItem(62)})})
    driver = bare_driver(menu)
    monkeypatch.setattr(driver, "ensure_ready", lambda: None)
    monkeypatch.setattr(driver, "guard", lambda: None)
    monkeypatch.setattr(driver, "inspect_modals", lambda: [])
    monkeypatch.setattr(config_io, "list_serial_ports", lambda: [{"is_cp210x": False}])
    monkeypatch.setattr(
        driver,
        "_send_menu_command",
        lambda *args, **kwargs: pytest.fail("无 CP210x 时不应派发重新联机命令"),
    )

    result = driver.reconnect_and_detect(run_detect=True)

    assert not result["ok"]
    assert not result["command_dispatched"]
    assert result["command_id"] == 62
    assert result["hardware_required"]
    assert result["detection"] == {"skipped": True, "reason": "no_cp210x"}


def test_step_inst_switches_to_cpu_tab_when_registers_hidden(monkeypatch: pytest.MonkeyPatch) -> None:
    driver = bare_driver()
    tab_calls: list[str] = []
    register_reads = iter([{}, {"PC": "0000"}, {"PC": "0001"}, {"PC": "0001"}, {"PC": "0001"}])
    monkeypatch.setattr(driver, "ensure_ready", lambda: None)
    monkeypatch.setattr(driver, "guard", lambda: None)
    monkeypatch.setattr(driver, "inspect_modals", lambda: [])
    monkeypatch.setattr(driver, "select_tab", lambda target: tab_calls.append(target) or {"ok": True})
    monkeypatch.setattr(driver, "_read_registers", lambda: next(register_reads))
    monkeypatch.setattr(driver, "_execution_running", lambda: False)
    monkeypatch.setattr(driver, "_send_menu_command", lambda *args: 43)
    monkeypatch.setattr(ui_driver.time, "sleep", lambda _: None)

    result = driver.control_execution("step_inst")

    assert result["ok"], result
    assert tab_calls == ["cpu"]
    assert result["observations"][0]["registers_before"] == {"PC": "0000"}
    assert result["observations"][0]["registers_after"] == {"PC": "0001"}


def test_reconnect_and_detect_handles_disabled_menu_when_already_online(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    menu = FakeMenu({4: FakeSubMenu({4: FakeMenuItem(62, enabled=False)})})
    driver = bare_driver(menu)
    monkeypatch.setattr(driver, "ensure_ready", lambda: None)
    monkeypatch.setattr(driver, "guard", lambda: None)
    monkeypatch.setattr(driver, "inspect_modals", lambda: [])
    monkeypatch.setattr(config_io, "list_serial_ports", lambda: [{"is_cp210x": True}])
    monkeypatch.setattr(
        driver,
        "_send_menu_command",
        lambda *args, **kwargs: pytest.fail("菜单禁用时不应派发重新联机命令"),
    )

    result = driver.reconnect_and_detect(run_detect=False)

    assert result["ok"], result
    assert result["already_online"] is True
    assert result["reconnect_skipped"] == "menu_disabled"
    assert result["command_dispatched"] is False
    assert result["command_id"] == 62
