from __future__ import annotations

import ctypes
import io
from dataclasses import replace
from pathlib import Path

import pytest
from PIL import Image as PILImage

from wallpaper_engine import ui_control as ui


class FakeBackend:
    def __init__(self, windows: list[ui.EditorWindow] | None = None) -> None:
        self.windows = list(windows or [])
        self.foreground_values: list[int] = []
        self.foreground = self.windows[0].hwnd if len(self.windows) == 1 else 0
        self.describe_values: list[ui.EditorWindow | None] = []
        self.clicks: list[tuple[int, int, str, bool]] = []
        self.hotkeys: list[tuple[str, ...]] = []
        self.keys: list[str] = []
        self.typed: list[str] = []
        self.focused: list[int] = []
        self.focus_result = True
        self.focus_error: Exception | None = None
        self.capture_delta = (0, 0)
        self.launched = 4242

    def list_allowed_windows(self) -> list[ui.EditorWindow]:
        return list(self.windows)

    def foreground_hwnd(self) -> int:
        if self.foreground_values:
            return self.foreground_values.pop(0)
        return self.foreground

    def describe_allowed_window(self, hwnd: int) -> ui.EditorWindow | None:
        if self.describe_values:
            return self.describe_values.pop(0)
        for item in self.windows:
            if item.hwnd == hwnd:
                return replace(item, foreground=self.foreground == hwnd)
        return None

    def focus_window(self, info: ui.EditorWindow) -> bool:
        self.focused.append(info.hwnd)
        if self.focus_error is not None:
            raise self.focus_error
        if self.focus_result:
            self.foreground = info.hwnd
        return self.focus_result

    def launch_wallpaper_engine(self) -> int:
        return self.launched

    def capture_client_png(self, info: ui.EditorWindow) -> bytes:
        width = info.client_width + self.capture_delta[0]
        height = info.client_height + self.capture_delta[1]
        image = PILImage.new("RGB", (width, height), (20, 30, 40))
        buffer = io.BytesIO()
        image.save(buffer, format="PNG")
        return buffer.getvalue()

    def click(self, info: ui.EditorWindow, x: int, y: int, button: str, *, double: bool) -> None:
        self.clicks.append((x, y, button, double))

    def type_text(self, info: ui.EditorWindow, text: str) -> None:
        self.typed.append(text)

    def press_key(self, info: ui.EditorWindow, key: str) -> None:
        self.keys.append(key)

    def hotkey(self, info: ui.EditorWindow, keys: tuple[str, ...]) -> None:
        self.hotkeys.append(keys)


def window(
    hwnd: int = 100,
    *,
    pid: int = 200,
    title: str = "Wallpaper Engine",
    process_name: str = "wallpaperui.exe",
    width: int = 640,
    height: int = 480,
) -> ui.EditorWindow:
    executable = rf"C:\WallpaperEngine\bin\{process_name}"
    return ui.EditorWindow(
        hwnd=hwnd,
        pid=pid,
        title=title,
        process_name=process_name,
        executable=executable,
        client_left=10,
        client_top=20,
        client_width=width,
        client_height=height,
        foreground=True,
    )


@pytest.fixture()
def isolated_ui(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> FakeBackend:
    backend = FakeBackend([window()])
    write_root = tmp_path / "myprojects"
    write_root.mkdir()
    monkeypatch.setenv("WALLPAPER_ENGINE_MYPROJECTS", str(write_root))
    monkeypatch.setattr(ui, "_BACKEND", backend)
    monkeypatch.setattr(ui, "UI_LOG_PATH", write_root / "_mcp" / "ui_actions.jsonl")
    monkeypatch.delenv(ui.AUTOMATION_ENV, raising=False)
    return backend


def enable(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv(ui.AUTOMATION_ENV, "true")


def test_editor_not_running(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    backend = FakeBackend([])
    write_root = tmp_path / "myprojects"
    write_root.mkdir()
    monkeypatch.setenv("WALLPAPER_ENGINE_MYPROJECTS", str(write_root))
    monkeypatch.setattr(ui, "_BACKEND", backend)
    monkeypatch.setattr(ui, "UI_LOG_PATH", write_root / "_mcp" / "ui_actions.jsonl")
    assert ui.get_editor_window() == {
        "found": False,
        "reason": "verified Wallpaper Engine editor window not found",
    }


def test_ui_action_log_outside_myprojects_is_rejected(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    write_root = tmp_path / "myprojects"
    write_root.mkdir()
    monkeypatch.setenv("WALLPAPER_ENGINE_MYPROJECTS", str(write_root))
    monkeypatch.setattr(ui, "UI_LOG_PATH", tmp_path / "outside-ui-actions.jsonl")
    monkeypatch.setattr(ui, "_BACKEND", FakeBackend([]))
    with pytest.raises(PermissionError, match="ui_log escapes"):
        ui.get_editor_window()
    assert not (tmp_path / "outside-ui-actions.jsonl").exists()


def test_correct_editor_detected(isolated_ui: FakeBackend) -> None:
    result = ui.get_editor_window()
    assert result["found"] is True
    assert result["hwnd"] == 100
    assert result["processName"] == "wallpaperui.exe"
    assert result["clientWidth"] == 640
    assert result["clientHeight"] == 480


def test_unrelated_process_path_is_rejected() -> None:
    root = Path(r"C:\WallpaperEngine")
    assert ui._process_allowed(root / "bin" / "wallpaperui.exe", root) is True
    assert ui._process_allowed(Path(r"C:\Temp\wallpaperui.exe"), root) is False
    assert ui._process_allowed(root / "bin" / "notepad.exe", root) is False
    assert ui._title_allowed("Wallpaper Engine") is True
    assert ui._title_allowed("Wallpaper UI") is True
    assert ui._title_allowed("Calculator") is False


def test_coordinate_underflow_rejected(
    isolated_ui: FakeBackend, monkeypatch: pytest.MonkeyPatch
) -> None:
    enable(monkeypatch)
    with pytest.raises(ValueError, match="cannot be negative"):
        ui.click_editor(-1, 10)
    assert isolated_ui.clicks == []


def test_coordinate_overflow_rejected(
    isolated_ui: FakeBackend, monkeypatch: pytest.MonkeyPatch
) -> None:
    enable(monkeypatch)
    with pytest.raises(ValueError, match="outside"):
        ui.click_editor(640, 10)
    with pytest.raises(ValueError, match="outside"):
        ui.click_editor(10, 480)
    assert isolated_ui.clicks == []


def test_focus_changed_between_validation_and_click_is_rejected(
    isolated_ui: FakeBackend, monkeypatch: pytest.MonkeyPatch
) -> None:
    enable(monkeypatch)
    isolated_ui.foreground_values = [100, 999]
    with pytest.raises(ui.UIControlError, match="not foreground"):
        ui.click_editor(10, 10)
    assert isolated_ui.clicks == []


def test_screenshot_exactly_matches_client_boundaries(isolated_ui: FakeBackend) -> None:
    result = ui.capture_editor()
    with PILImage.open(io.BytesIO(result["png"])) as image:
        assert image.size == (640, 480)
    assert result["clientWidth"] == 640
    assert result["clientHeight"] == 480


def test_screenshot_wrong_dimensions_rejected(isolated_ui: FakeBackend) -> None:
    isolated_ui.capture_delta = (1, 0)
    with pytest.raises(ui.UIControlError, match="do not match verified client area"):
        ui.capture_editor()


def test_sendinput_struct_matches_windows_input_abi() -> None:
    expected = 40 if ctypes.sizeof(ctypes.c_void_p) == 8 else 28
    assert ctypes.sizeof(ui._INPUT) == expected


def test_disabled_automation_refuses_input(isolated_ui: FakeBackend) -> None:
    with pytest.raises(ui.AutomationDisabledError):
        ui.click_editor(10, 10)
    with pytest.raises(ui.AutomationDisabledError):
        ui.focus_editor()
    with pytest.raises(ui.AutomationDisabledError):
        ui.launch_wallpaper_engine()
    assert isolated_ui.clicks == []
    assert isolated_ui.focused == []


def test_focus_editor_success_sends_no_mouse_or_keyboard_input(
    isolated_ui: FakeBackend, monkeypatch: pytest.MonkeyPatch
) -> None:
    enable(monkeypatch)
    isolated_ui.foreground = 999
    result = ui.focus_editor()
    assert result["foreground"] is True
    assert isolated_ui.focused == [100]
    assert isolated_ui.clicks == []
    assert isolated_ui.hotkeys == []
    assert isolated_ui.keys == []
    assert isolated_ui.typed == []


def test_focus_editor_failure_stays_fail_closed(
    isolated_ui: FakeBackend, monkeypatch: pytest.MonkeyPatch
) -> None:
    enable(monkeypatch)
    isolated_ui.foreground = 999
    isolated_ui.focus_result = False
    with pytest.raises(ui.UIControlError, match="not foreground"):
        ui.focus_editor()
    assert isolated_ui.clicks == []
    assert isolated_ui.hotkeys == []
    assert isolated_ui.keys == []
    assert isolated_ui.typed == []


def test_focus_editor_rejects_window_replaced_during_focus(
    isolated_ui: FakeBackend, monkeypatch: pytest.MonkeyPatch
) -> None:
    enable(monkeypatch)
    isolated_ui.foreground = 999
    original = window()
    replaced = replace(original, pid=999)
    isolated_ui.describe_values = [original, replaced]
    with pytest.raises(ui.UIControlError, match="destroyed, recreated"):
        ui.focus_editor()
    assert isolated_ui.clicks == []
    assert isolated_ui.hotkeys == []
    assert isolated_ui.keys == []
    assert isolated_ui.typed == []


def test_backend_attach_thread_input_detaches_every_pair_on_failure(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    backend = ui.Win32Backend()
    expected = window()
    attempts = iter([(False, "direct blocked"), (False, "fallback blocked")])
    attach_calls: list[tuple[int, int, bool]] = []

    monkeypatch.setattr(backend, "describe_allowed_window", lambda hwnd: expected)
    monkeypatch.setattr(backend, "foreground_hwnd", lambda: 999)
    monkeypatch.setattr(backend, "_bounded_focus_attempts", lambda hwnd: next(attempts))
    monkeypatch.setattr(backend, "_current_thread_id", lambda: 111)
    monkeypatch.setattr(backend, "_window_thread_id", lambda hwnd: 300 if hwnd == 999 else 200)
    monkeypatch.setattr(ui.win32gui, "IsIconic", lambda hwnd: False)

    def fake_attach(source: int, target: int, attach: bool) -> bool:
        attach_calls.append((source, target, attach))
        return True

    monkeypatch.setattr(backend, "_attach_thread_input", fake_attach)

    with pytest.raises(ui.UIControlError, match="AttachThreadInput fallback"):
        backend.focus_window(expected)

    assert attach_calls == [
        (111, 300, True),
        (111, 200, True),
        (111, 200, False),
        (111, 300, False),
    ]


def test_backend_is_owned_by_window_checks_owner_and_process(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    backend = ui.Win32Backend()
    monkeypatch.setattr(
        ui.win32gui,
        "GetWindow",
        lambda hwnd, flag: 100 if hwnd == 200 else 0,
    )
    monkeypatch.setattr(
        ui.win32process,
        "GetWindowThreadProcessId",
        lambda hwnd: (1, 500 if hwnd in (100, 200) else 600),
    )

    assert backend.is_owned_by_window(100, 200) is True
    assert backend.is_owned_by_window(100, 100) is False
    assert backend.is_owned_by_window(100, 300) is False


def test_backend_restore_minimized_window_restores_before_focus(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    backend = ui.Win32Backend()
    expected = window()
    iconic = iter([True, True, False])
    restores: list[tuple[int, int]] = []

    monkeypatch.setattr(backend, "describe_allowed_window", lambda hwnd: expected)
    monkeypatch.setattr(ui.win32gui, "IsIconic", lambda hwnd: next(iconic))
    monkeypatch.setattr(
        ui.win32gui,
        "ShowWindow",
        lambda hwnd, command: restores.append((hwnd, command)),
    )
    monkeypatch.setattr(ui.win32gui, "GetClientRect", lambda hwnd: (0, 0, 1475, 994))
    monkeypatch.setattr(ui.time, "sleep", lambda seconds: None)

    assert backend.restore_minimized_window(expected) is True
    assert restores == [(100, ui.win32con.SW_RESTORE)]


def test_backend_restore_minimized_window_is_bounded(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    backend = ui.Win32Backend()
    expected = window()
    sleeps: list[float] = []

    monkeypatch.setattr(backend, "describe_allowed_window", lambda hwnd: expected)
    monkeypatch.setattr(ui.win32gui, "IsIconic", lambda hwnd: True)
    monkeypatch.setattr(ui.win32gui, "ShowWindow", lambda hwnd, command: None)
    monkeypatch.setattr(ui.win32gui, "GetClientRect", lambda hwnd: (0, 0, 160, 28))
    monkeypatch.setattr(ui.time, "sleep", lambda seconds: sleeps.append(seconds))

    with pytest.raises(ui.UIControlError, match="did not restore"):
        backend.restore_minimized_window(expected)
    assert len(sleeps) == ui.RESTORE_RETRY_COUNT - 1


def test_backend_restore_minimized_window_skips_normal_window(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    backend = ui.Win32Backend()
    expected = window()
    monkeypatch.setattr(backend, "describe_allowed_window", lambda hwnd: expected)
    monkeypatch.setattr(ui.win32gui, "IsIconic", lambda hwnd: False)
    monkeypatch.setattr(
        ui.win32gui,
        "ShowWindow",
        lambda hwnd, command: (_ for _ in ()).throw(AssertionError("must not restore normal window")),
    )
    assert backend.restore_minimized_window(expected) is False


def test_backend_focus_reverifies_target_before_attach_fallback(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    backend = ui.Win32Backend()
    expected = window()
    replaced = replace(expected, pid=999)
    descriptions = iter([expected, replaced])
    attach_calls: list[tuple[int, int, bool]] = []

    monkeypatch.setattr(backend, "describe_allowed_window", lambda hwnd: next(descriptions))
    monkeypatch.setattr(backend, "foreground_hwnd", lambda: 999)
    monkeypatch.setattr(
        backend, "_bounded_focus_attempts", lambda hwnd: (False, "direct blocked")
    )
    monkeypatch.setattr(ui.win32gui, "IsIconic", lambda hwnd: False)
    monkeypatch.setattr(
        backend,
        "_attach_thread_input",
        lambda source, target, attach: attach_calls.append((source, target, attach)) or True,
    )

    with pytest.raises(ui.UIControlError, match="destroyed, replaced"):
        backend.focus_window(expected)

    assert attach_calls == []


def test_allowed_hotkey(
    isolated_ui: FakeBackend, monkeypatch: pytest.MonkeyPatch
) -> None:
    enable(monkeypatch)
    result = ui.hotkey_editor("Ctrl+S")
    assert result == {"success": True, "hotkey": "ctrl+s"}
    assert isolated_ui.hotkeys == [("ctrl", "s")]


def test_blocked_hotkey(
    isolated_ui: FakeBackend, monkeypatch: pytest.MonkeyPatch
) -> None:
    enable(monkeypatch)
    with pytest.raises(ValueError, match="allowlist"):
        ui.hotkey_editor("alt+f4")
    assert isolated_ui.hotkeys == []


def test_allowed_key_and_blocked_key(
    isolated_ui: FakeBackend, monkeypatch: pytest.MonkeyPatch
) -> None:
    enable(monkeypatch)
    assert ui.press_editor_key("Escape") == {"success": True, "key": "escape"}
    with pytest.raises(ValueError, match="allowlist"):
        ui.press_editor_key("f12")
    assert isolated_ui.keys == ["escape"]


def test_window_destruction_or_recreation_is_rejected(
    isolated_ui: FakeBackend, monkeypatch: pytest.MonkeyPatch
) -> None:
    enable(monkeypatch)
    recreated = replace(window(), pid=999)
    isolated_ui.describe_values = [recreated]
    with pytest.raises(ui.UIControlError, match="destroyed, recreated"):
        ui.click_editor(10, 10)
    assert isolated_ui.clicks == []


def test_multiple_wallpaper_windows_require_disambiguation(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    backend = FakeBackend([window(100), window(101, pid=201)])
    backend.foreground = 0
    write_root = tmp_path / "myprojects"
    write_root.mkdir()
    monkeypatch.setenv("WALLPAPER_ENGINE_MYPROJECTS", str(write_root))
    monkeypatch.setattr(ui, "_BACKEND", backend)
    monkeypatch.setattr(ui, "_window_role", lambda info: None)
    monkeypatch.setattr(ui, "UI_LOG_PATH", write_root / "_mcp" / "ui_actions.jsonl")
    with pytest.raises(ui.UIControlError, match="multiple verified Wallpaper Engine windows"):
        ui.get_editor_window()


def test_editor_titled_window_wins_when_multiple(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    backend = FakeBackend(
        [
            window(100, title="Wallpaper Engine"),
            window(101, pid=201, title="Wallpaper Engine Editor"),
        ]
    )
    backend.foreground = 0
    write_root = tmp_path / "myprojects"
    write_root.mkdir()
    monkeypatch.setenv("WALLPAPER_ENGINE_MYPROJECTS", str(write_root))
    monkeypatch.setattr(ui, "_BACKEND", backend)
    monkeypatch.setattr(ui, "UI_LOG_PATH", write_root / "_mcp" / "ui_actions.jsonl")
    result = ui.get_editor_window()
    assert result["hwnd"] == 101


def test_editor_role_window_wins_when_titles_match(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    backend = FakeBackend(
        [
            window(100, pid=200, title="Wallpaper UI"),
            window(101, pid=201, title="Wallpaper UI"),
        ]
    )
    backend.foreground = 100
    write_root = tmp_path / "myprojects"
    write_root.mkdir()
    monkeypatch.setenv("WALLPAPER_ENGINE_MYPROJECTS", str(write_root))
    monkeypatch.setattr(ui, "_BACKEND", backend)
    monkeypatch.setattr(
        ui,
        "_window_role",
        lambda info: "editor" if info.hwnd == 101 else "browser",
    )
    monkeypatch.setattr(ui, "UI_LOG_PATH", write_root / "_mcp" / "ui_actions.jsonl")
    result = ui.get_editor_window()
    assert result["hwnd"] == 101


def test_type_log_does_not_record_text_contents(
    isolated_ui: FakeBackend, monkeypatch: pytest.MonkeyPatch
) -> None:
    enable(monkeypatch)
    ui.type_editor("do-not-log-this")
    log_text = ui.UI_LOG_PATH.read_text(encoding="utf-8")
    assert "do-not-log-this" not in log_text
    assert '"characterCount":15' in log_text


def test_launch_tool_uses_backend_only_when_enabled(
    isolated_ui: FakeBackend, monkeypatch: pytest.MonkeyPatch
) -> None:
    enable(monkeypatch)
    assert ui.launch_wallpaper_engine() == {
        "launched": True,
        "pid": 4242,
        "target": "Wallpaper Engine",
    }


def test_backend_launch_command_is_fixed_editor_mode(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    root = tmp_path / "wallpaper_engine"
    (root / "bin").mkdir(parents=True)
    for relative in ("launcher.exe", "wallpaper64.exe", "bin/wallpaperui.exe"):
        target = root / relative
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(b"test")

    monkeypatch.setattr(ui, "_validate_installation", lambda: (root.resolve(), (root / "launcher.exe").resolve()))
    calls: list[tuple[list[str], dict]] = []

    class Process:
        pid = 777

    def fake_popen(args, **kwargs):
        calls.append((list(args), kwargs))
        return Process()

    monkeypatch.setattr(ui.subprocess, "Popen", fake_popen)
    pid = ui.Win32Backend().launch_wallpaper_engine()
    assert pid == 777
    assert calls[0][0] == [str((root / "wallpaper64.exe").resolve()), "-window", "editor"]
    assert calls[0][1]["cwd"] == str(root.resolve())
