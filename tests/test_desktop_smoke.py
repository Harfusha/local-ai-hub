"""Regression tests for native desktop display acceptance."""

import ctypes
import pytest
from types import SimpleNamespace
from unittest.mock import Mock

from tools import desktop_smoke


def test_linux_window_id_matches_xwininfo_tree_entry():
    tree = '0x50d (the root window) (has no name)\n  0x200003 "Local AI Hub": ("local-ai-hub-desktop" "local-ai-hub-desktop") 1200x760+0+0  +0+0\n'

    parser = getattr(desktop_smoke, "_linux_window_id", None)

    assert callable(parser)
    assert parser(tree) == "0x200003"


def test_windows_handle_comparison_uses_numeric_handle_values():
    matcher = getattr(desktop_smoke, "_same_windows_handle", None)

    assert callable(matcher)
    assert matcher(ctypes.c_void_p(0x1234), ctypes.c_void_p(0x1234))
    assert not matcher(ctypes.c_void_p(0x1234), ctypes.c_void_p(0x5678))


def test_windows_f5_input_releases_the_same_key_it_presses():
    events = desktop_smoke._windows_f5_inputs()

    assert len(events) == 2
    assert [event.ki.wVk for event in events] == [0x74, 0x74]
    assert [event.ki.dwFlags for event in events] == [0, 0x0002]
    assert ctypes.sizeof(events[0]) == (40 if ctypes.sizeof(ctypes.c_void_p) == 8 else 28)


def test_windows_smoke_sends_f5_through_win32_input(monkeypatch):
    user32 = SimpleNamespace(SendInput=Mock(return_value=2))
    monkeypatch.setattr(desktop_smoke.sys, "platform", "win32")
    monkeypatch.setattr(ctypes, "WinDLL", lambda *_args, **_kwargs: user32, raising=False)
    monkeypatch.setattr(ctypes, "set_last_error", lambda _value: None, raising=False)

    desktop_smoke._send_refresh_key(SimpleNamespace(pid=123))

    count, events, size = user32.SendInput.call_args.args
    assert count == 2
    assert [event.ki.dwFlags for event in events] == [0, 0x0002]
    assert size == ctypes.sizeof(events[0])


def test_macos_smoke_targets_f5_at_the_desktop_process(monkeypatch):
    quartz = SimpleNamespace(
        CGEventCreateKeyboardEvent=Mock(side_effect=("down", "up")),
        CGEventPostToPid=Mock(),
    )
    monkeypatch.setitem(__import__("sys").modules, "Quartz", quartz)
    monkeypatch.setattr(desktop_smoke.sys, "platform", "darwin")

    desktop_smoke._send_refresh_key(SimpleNamespace(pid=123))

    assert quartz.CGEventCreateKeyboardEvent.call_args_list[0].args == (None, 0x60, True)
    assert quartz.CGEventCreateKeyboardEvent.call_args_list[1].args == (None, 0x60, False)
    assert quartz.CGEventPostToPid.call_args_list[0].args == (123, "down")
    assert quartz.CGEventPostToPid.call_args_list[1].args == (123, "up")


def test_windows_focus_failure_reports_missing_foreground(monkeypatch):
    user32 = SimpleNamespace(
        GetForegroundWindow=Mock(return_value=0),
        SetForegroundWindow=Mock(return_value=0),
    )
    clock = iter((0.0, 0.0, 11.0))
    monkeypatch.setattr(desktop_smoke.sys, "platform", "win32")
    monkeypatch.setattr(ctypes, "WinDLL", lambda *_args, **_kwargs: user32, raising=False)
    monkeypatch.setattr(desktop_smoke.time, "monotonic", lambda: next(clock))

    with pytest.raises(RuntimeError, match=r"foreground=0x0"):
        desktop_smoke.focus_window(SimpleNamespace(poll=lambda: None), 123)
