"""Restricted Wallpaper Engine editor UI control for Windows.

The public functions in this module intentionally expose no arbitrary process,
window, path, desktop screenshot, or absolute-coordinate primitives.
"""

from __future__ import annotations

import ctypes
import io
import json
import os
import re
import subprocess
import time
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import win32api
import win32con
import win32gui
import win32process
import win32ui
from PIL import Image as PILImage

from . import core


SERVER_ROOT = Path(__file__).resolve().parents[1]
DEFAULT_INSTALL_ROOT = SERVER_ROOT.parents[2]
UI_LOG_PATH = SERVER_ROOT / "logs" / "ui_actions.jsonl"
AUTOMATION_ENV = "WALLPAPER_ENGINE_UI_AUTOMATION_ENABLED"
INSTALL_ROOT_ENV = "WALLPAPER_ENGINE_INSTALL_ROOT"
ALLOWED_PROCESS_NAMES = frozenset({"wallpaperui.exe"})
ALLOWED_TITLE_MARKERS = ("wallpaper engine", "wallpaper editor", "wallpaper ui")
ALLOWED_MOUSE_BUTTONS = frozenset({"left", "right", "middle"})
ALLOWED_KEYS = frozenset(
    {
        "escape",
        "enter",
        "delete",
        "tab",
        "backspace",
        "left",
        "right",
        "up",
        "down",
    }
)
ALLOWED_HOTKEYS: dict[str, tuple[str, ...]] = {
    "ctrl+s": ("ctrl", "s"),
    "ctrl+z": ("ctrl", "z"),
    "ctrl+y": ("ctrl", "y"),
    "ctrl+c": ("ctrl", "c"),
    "ctrl+v": ("ctrl", "v"),
    "escape": ("escape",),
    "enter": ("enter",),
    "delete": ("delete",),
}
VK_CODES = {
    "ctrl": win32con.VK_CONTROL,
    "escape": win32con.VK_ESCAPE,
    "enter": win32con.VK_RETURN,
    "delete": win32con.VK_DELETE,
    "tab": win32con.VK_TAB,
    "backspace": win32con.VK_BACK,
    "left": win32con.VK_LEFT,
    "right": win32con.VK_RIGHT,
    "up": win32con.VK_UP,
    "down": win32con.VK_DOWN,
    "s": ord("S"),
    "z": ord("Z"),
    "y": ord("Y"),
    "c": ord("C"),
    "v": ord("V"),
}

PROCESS_QUERY_LIMITED_INFORMATION = 0x1000
PW_CLIENTONLY = 0x00000001
PW_RENDERFULLCONTENT = 0x00000002
GA_ROOT = 2
KEYEVENTF_KEYUP = 0x0002
KEYEVENTF_UNICODE = 0x0004
INPUT_KEYBOARD = 1
FOCUS_RETRY_COUNT = 2
FOCUS_RETRY_DELAY_SECONDS = 0.04
RESTORE_RETRY_COUNT = 20
RESTORE_RETRY_DELAY_SECONDS = 0.05


class UIControlError(RuntimeError):
    """Base error for restricted UI-control failures."""


class AutomationDisabledError(PermissionError):
    """Raised when an input-producing tool is disabled by configuration."""


@dataclass(frozen=True)
class EditorWindow:
    hwnd: int
    pid: int
    title: str
    process_name: str
    executable: str
    client_left: int
    client_top: int
    client_width: int
    client_height: int
    foreground: bool

    def public(self) -> dict[str, Any]:
        return {
            "found": True,
            "hwnd": self.hwnd,
            "title": self.title,
            "processName": self.process_name,
            "clientWidth": self.client_width,
            "clientHeight": self.client_height,
            "foreground": self.foreground,
        }


class _KEYBDINPUT(ctypes.Structure):
    _fields_ = [
        ("wVk", ctypes.c_ushort),
        ("wScan", ctypes.c_ushort),
        ("dwFlags", ctypes.c_ulong),
        ("time", ctypes.c_ulong),
        ("dwExtraInfo", ctypes.c_void_p),
    ]


class _MOUSEINPUT(ctypes.Structure):
    _fields_ = [
        ("dx", ctypes.c_long),
        ("dy", ctypes.c_long),
        ("mouseData", ctypes.c_ulong),
        ("dwFlags", ctypes.c_ulong),
        ("time", ctypes.c_ulong),
        ("dwExtraInfo", ctypes.c_void_p),
    ]


class _HARDWAREINPUT(ctypes.Structure):
    _fields_ = [
        ("uMsg", ctypes.c_ulong),
        ("wParamL", ctypes.c_ushort),
        ("wParamH", ctypes.c_ushort),
    ]


class _INPUT_UNION(ctypes.Union):
    # INPUT is a tagged union. Its ABI size is determined by the largest
    # member, MOUSEINPUT on 64-bit Windows, even for keyboard-only SendInput.
    _fields_ = [("mi", _MOUSEINPUT), ("ki", _KEYBDINPUT), ("hi", _HARDWAREINPUT)]


class _INPUT(ctypes.Structure):
    _anonymous_ = ("u",)
    _fields_ = [("type", ctypes.c_ulong), ("u", _INPUT_UNION)]


def install_root() -> Path:
    configured = os.environ.get(INSTALL_ROOT_ENV)
    root = Path(configured).expanduser() if configured else DEFAULT_INSTALL_ROOT
    return root.resolve()


def automation_enabled() -> bool:
    return os.environ.get(AUTOMATION_ENV, "false").strip().casefold() in {
        "1",
        "true",
        "yes",
        "on",
    }


def _validate_installation(root: Path | None = None) -> tuple[Path, Path]:
    root = (root or install_root()).resolve()
    launcher = (root / "launcher.exe").resolve()
    ui_exe = (root / "bin" / "wallpaperui.exe").resolve()
    renderer = (root / "wallpaper64.exe").resolve()
    if not root.is_dir() or not launcher.is_file() or not ui_exe.is_file() or not renderer.is_file():
        raise FileNotFoundError("configured Wallpaper Engine installation is incomplete")
    if launcher.parent != root or launcher.name.casefold() != "launcher.exe":
        raise PermissionError("Wallpaper Engine launcher path failed restriction checks")
    return root, launcher


def _path_inside(child: str | Path, root: Path) -> bool:
    try:
        child_norm = os.path.normcase(str(Path(child).resolve()))
        root_norm = os.path.normcase(str(root.resolve()))
        return os.path.commonpath([child_norm, root_norm]) == root_norm
    except (OSError, ValueError):
        return False


def _process_allowed(executable: str, root: Path | None = None) -> bool:
    root = (root or install_root()).resolve()
    path = Path(executable)
    return path.name.casefold() in ALLOWED_PROCESS_NAMES and _path_inside(path, root)


def _title_allowed(title: str) -> bool:
    normalized = title.strip().casefold()
    return bool(normalized) and any(marker in normalized for marker in ALLOWED_TITLE_MARKERS)


def _query_process_executable(pid: int) -> str:
    kernel32 = ctypes.windll.kernel32
    handle = kernel32.OpenProcess(PROCESS_QUERY_LIMITED_INFORMATION, False, pid)
    if not handle:
        raise OSError(ctypes.get_last_error(), "OpenProcess failed")
    try:
        size = ctypes.c_ulong(32768)
        buffer = ctypes.create_unicode_buffer(size.value)
        if not kernel32.QueryFullProcessImageNameW(handle, 0, buffer, ctypes.byref(size)):
            raise OSError(ctypes.get_last_error(), "QueryFullProcessImageNameW failed")
        return buffer.value
    finally:
        kernel32.CloseHandle(handle)


def _append_action_log(
    *,
    tool: str,
    title: str = "",
    coordinates: tuple[int, int] | None = None,
    success: bool,
    verification: str,
    details: dict[str, Any] | None = None,
) -> None:
    record: dict[str, Any] = {
        "timestamp": datetime.now(timezone.utc).isoformat(),
        "tool": tool,
        "windowTitle": title,
        "success": success,
        "verification": verification,
    }
    if coordinates is not None:
        record["relativeCoordinates"] = {"x": coordinates[0], "y": coordinates[1]}
    if details:
        record["details"] = details
    safe_log = core._require_within(UI_LOG_PATH, core.myprojects_root(), "ui_log")
    safe_log.parent.mkdir(parents=True, exist_ok=True)
    with safe_log.open("a", encoding="utf-8") as handle:
        handle.write(json.dumps(record, ensure_ascii=False, separators=(",", ":")) + "\n")


class Win32Backend:
    """Local Windows implementation. All public targeting is Wallpaper Engine scoped."""

    def describe_allowed_window(self, hwnd: int) -> EditorWindow | None:
        if not hwnd or not win32gui.IsWindow(hwnd) or not win32gui.IsWindowVisible(hwnd):
            return None
        title = win32gui.GetWindowText(hwnd).strip()
        if not _title_allowed(title):
            return None
        if win32gui.GetClassName(hwnd) != "WPEUI":
            return None
        _, pid = win32process.GetWindowThreadProcessId(hwnd)
        try:
            executable = _query_process_executable(pid)
        except OSError:
            return None
        if not _process_allowed(executable):
            return None
        left, top, right, bottom = win32gui.GetClientRect(hwnd)
        width = right - left
        height = bottom - top
        if width <= 0 or height <= 0:
            return None
        screen_left, screen_top = win32gui.ClientToScreen(hwnd, (0, 0))
        return EditorWindow(
            hwnd=int(hwnd),
            pid=int(pid),
            title=title,
            process_name=Path(executable).name,
            executable=executable,
            client_left=int(screen_left),
            client_top=int(screen_top),
            client_width=int(width),
            client_height=int(height),
            foreground=win32gui.GetForegroundWindow() == hwnd,
        )

    def list_allowed_windows(self) -> list[EditorWindow]:
        results: list[EditorWindow] = []

        def callback(hwnd: int, _: Any) -> None:
            info = self.describe_allowed_window(hwnd)
            if info is not None:
                results.append(info)

        win32gui.EnumWindows(callback, None)
        return results

    def foreground_hwnd(self) -> int:
        return int(win32gui.GetForegroundWindow() or 0)

    def is_owned_by_window(self, owner_hwnd: int, hwnd: int) -> bool:
        """Return true only for a different window owned by the same process and HWND."""
        try:
            owner = int(owner_hwnd or 0)
            target = int(hwnd or 0)
            if not owner or not target or target == owner:
                return False
            if int(win32gui.GetWindow(target, win32con.GW_OWNER) or 0) != owner:
                return False
            _, owner_pid = win32process.GetWindowThreadProcessId(owner)
            _, target_pid = win32process.GetWindowThreadProcessId(target)
            return int(owner_pid) == int(target_pid) and int(owner_pid) != 0
        except Exception:
            return False

    def _verify_focus_target(self, expected: EditorWindow) -> EditorWindow:
        current = self.describe_allowed_window(expected.hwnd)
        if (
            current is None
            or current.pid != expected.pid
            or current.process_name.casefold() != expected.process_name.casefold()
            or os.path.normcase(current.executable) != os.path.normcase(expected.executable)
        ):
            raise UIControlError(
                "focus target was destroyed, replaced, or failed Wallpaper Engine verification"
            )
        return current

    def _focus_api_once(self, hwnd: int) -> None:
        win32gui.BringWindowToTop(hwnd)
        win32gui.SetForegroundWindow(hwnd)

    def _bounded_focus_attempts(self, hwnd: int) -> tuple[bool, str | None]:
        last_error: str | None = None
        for attempt in range(FOCUS_RETRY_COUNT):
            if self.foreground_hwnd() == hwnd:
                return True, last_error
            try:
                self._focus_api_once(hwnd)
            except Exception as exc:
                last_error = str(exc)
            if self.foreground_hwnd() == hwnd:
                return True, last_error
            if attempt + 1 < FOCUS_RETRY_COUNT:
                time.sleep(FOCUS_RETRY_DELAY_SECONDS)
        return False, last_error

    def _window_thread_id(self, hwnd: int) -> int:
        thread_id, _ = win32process.GetWindowThreadProcessId(hwnd)
        return int(thread_id)

    def _current_thread_id(self) -> int:
        return int(ctypes.windll.kernel32.GetCurrentThreadId())

    def _attach_thread_input(self, source_thread: int, target_thread: int, attach: bool) -> bool:
        return bool(
            ctypes.windll.user32.AttachThreadInput(
                source_thread,
                target_thread,
                bool(attach),
            )
        )

    def restore_minimized_window(self, expected: EditorWindow) -> bool:
        current = self._verify_focus_target(expected)
        hwnd = current.hwnd
        if not win32gui.IsIconic(hwnd):
            return False
        try:
            win32gui.ShowWindow(hwnd, win32con.SW_RESTORE)
        except Exception as exc:
            raise UIControlError(f"failed to restore minimized window: {exc}") from exc
        for attempt in range(RESTORE_RETRY_COUNT):
            left, top, right, bottom = win32gui.GetClientRect(hwnd)
            if not win32gui.IsIconic(hwnd) and right - left > 0 and bottom - top > 0:
                return True
            if attempt + 1 < RESTORE_RETRY_COUNT:
                time.sleep(RESTORE_RETRY_DELAY_SECONDS)
        raise UIControlError("Wallpaper Engine window did not restore from minimized state")

    def focus_window(self, expected: EditorWindow) -> bool:
        current = self._verify_focus_target(expected)
        hwnd = current.hwnd
        if self.foreground_hwnd() == hwnd:
            self._verify_focus_target(expected)
            return True

        self.restore_minimized_window(expected)

        direct_ok, direct_error = self._bounded_focus_attempts(hwnd)
        if direct_ok:
            self._verify_focus_target(expected)
            return True

        # Reverify before attaching thread input so a destroyed/reused HWND can
        # never redirect the fallback toward an unrelated window.
        self._verify_focus_target(expected)
        caller_thread = self._current_thread_id()
        foreground = self.foreground_hwnd()
        target_thread = self._window_thread_id(hwnd)
        foreground_thread = self._window_thread_id(foreground) if foreground else 0

        attach_pairs: list[tuple[int, int]] = []
        for target in (foreground_thread, target_thread):
            pair = (caller_thread, target)
            if target and target != caller_thread and pair not in attach_pairs:
                attach_pairs.append(pair)

        if not attach_pairs:
            detail = direct_error or "foreground ownership was not acquired"
            raise UIControlError(
                f"focus failed at AttachThreadInput setup: no attachable UI thread; direct={detail}"
            )

        attached: list[tuple[int, int]] = []
        cleanup_errors: list[str] = []
        fallback_ok = False
        fallback_error: str | None = None
        fallback_exception: Exception | None = None
        try:
            for source_thread, target in attach_pairs:
                if not self._attach_thread_input(source_thread, target, True):
                    raise UIControlError(
                        f"AttachThreadInput failed for thread pair {source_thread}->{target}"
                    )
                attached.append((source_thread, target))
            fallback_ok, fallback_error = self._bounded_focus_attempts(hwnd)
        except Exception as exc:
            fallback_exception = exc
        finally:
            for source_thread, target in reversed(attached):
                try:
                    if not self._attach_thread_input(source_thread, target, False):
                        cleanup_errors.append(f"{source_thread}->{target}: returned false")
                except Exception as exc:
                    cleanup_errors.append(f"{source_thread}->{target}: {exc}")

        if cleanup_errors:
            raise UIControlError(
                "focus failed at AttachThreadInput cleanup: " + "; ".join(cleanup_errors)
            )
        if fallback_exception is not None:
            raise UIControlError(
                f"focus failed at AttachThreadInput fallback: {fallback_exception}"
            ) from fallback_exception
        if not fallback_ok:
            direct_detail = direct_error or "foreground verification failed"
            fallback_detail = fallback_error or "foreground verification failed"
            raise UIControlError(
                "focus failed after AttachThreadInput fallback; "
                f"direct={direct_detail}; fallback={fallback_detail}"
            )

        self._verify_focus_target(expected)
        if self.foreground_hwnd() != hwnd:
            raise UIControlError("focus failed at final foreground verification")
        return True

    def launch_wallpaper_engine(self) -> int:
        root, _ = _validate_installation()
        editor_executable = (root / "wallpaper64.exe").resolve()
        if (
            editor_executable.parent != root
            or editor_executable.name.casefold() != "wallpaper64.exe"
            or not editor_executable.is_file()
        ):
            raise PermissionError("Wallpaper Engine editor executable failed restriction checks")
        creationflags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
        process = subprocess.Popen(
            [str(editor_executable), "-window", "editor"],
            cwd=str(root),
            close_fds=True,
            creationflags=creationflags,
        )
        return int(process.pid)

    def capture_client_png(self, info: EditorWindow) -> bytes:
        width, height = info.client_width, info.client_height
        window_dc = win32gui.GetDC(info.hwnd)
        if not window_dc:
            raise UIControlError("failed to acquire Wallpaper Engine client DC")
        source_dc = win32ui.CreateDCFromHandle(window_dc)
        memory_dc = source_dc.CreateCompatibleDC()
        bitmap = win32ui.CreateBitmap()
        bitmap.CreateCompatibleBitmap(source_dc, width, height)
        old_bitmap = memory_dc.SelectObject(bitmap)
        try:
            result = ctypes.windll.user32.PrintWindow(
                info.hwnd,
                memory_dc.GetSafeHdc(),
                PW_CLIENTONLY | PW_RENDERFULLCONTENT,
            )
            if not result:
                raise UIControlError("PrintWindow failed for Wallpaper Engine client area")
            bits = bitmap.GetBitmapBits(True)
            image = PILImage.frombuffer(
                "RGB",
                (width, height),
                bits,
                "raw",
                "BGRX",
                0,
                1,
            )
            output = io.BytesIO()
            image.save(output, format="PNG")
            return output.getvalue()
        finally:
            memory_dc.SelectObject(old_bitmap)
            win32gui.DeleteObject(bitmap.GetHandle())
            memory_dc.DeleteDC()
            source_dc.DeleteDC()
            win32gui.ReleaseDC(info.hwnd, window_dc)

    def _verify_point_targets_window(self, info: EditorWindow, x: int, y: int) -> tuple[int, int]:
        screen_x, screen_y = win32gui.ClientToScreen(info.hwnd, (x, y))
        target = win32gui.WindowFromPoint((screen_x, screen_y))
        if not target:
            raise UIControlError("target point does not resolve to a window")
        root = win32gui.GetAncestor(target, GA_ROOT)
        if root != info.hwnd:
            raise UIControlError("target point no longer belongs to Wallpaper Engine")
        return int(screen_x), int(screen_y)

    def move_cursor(self, info: EditorWindow, x: int, y: int) -> None:
        """Move the pointer only inside the verified foreground Wallpaper Engine window."""
        screen_x, screen_y = self._verify_point_targets_window(info, x, y)
        if self.foreground_hwnd() != info.hwnd:
            raise UIControlError("Wallpaper Engine lost foreground focus before pointer movement")
        win32api.SetCursorPos((screen_x, screen_y))
        if self.foreground_hwnd() != info.hwnd:
            raise UIControlError("Wallpaper Engine lost foreground focus after pointer movement")

    def click(self, info: EditorWindow, x: int, y: int, button: str, *, double: bool) -> None:
        screen_x, screen_y = self._verify_point_targets_window(info, x, y)
        if self.foreground_hwnd() != info.hwnd:
            raise UIControlError("Wallpaper Engine lost foreground focus before mouse input")
        win32api.SetCursorPos((screen_x, screen_y))
        if self.foreground_hwnd() != info.hwnd:
            raise UIControlError("Wallpaper Engine lost foreground focus before click injection")
        flags = {
            "left": (win32con.MOUSEEVENTF_LEFTDOWN, win32con.MOUSEEVENTF_LEFTUP),
            "right": (win32con.MOUSEEVENTF_RIGHTDOWN, win32con.MOUSEEVENTF_RIGHTUP),
            "middle": (win32con.MOUSEEVENTF_MIDDLEDOWN, win32con.MOUSEEVENTF_MIDDLEUP),
        }[button]
        count = 2 if double else 1
        for index in range(count):
            win32api.mouse_event(flags[0], 0, 0, 0, 0)
            win32api.mouse_event(flags[1], 0, 0, 0, 0)
            if index + 1 < count:
                time.sleep(0.06)

    def _key_event(self, key: str, down: bool) -> None:
        flags = 0 if down else win32con.KEYEVENTF_KEYUP
        win32api.keybd_event(VK_CODES[key], 0, flags, 0)

    def press_key(self, info: EditorWindow, key: str) -> None:
        if self.foreground_hwnd() != info.hwnd:
            raise UIControlError("Wallpaper Engine lost foreground focus before keyboard input")
        self._key_event(key, True)
        self._key_event(key, False)

    def hotkey(self, info: EditorWindow, keys: tuple[str, ...]) -> None:
        if self.foreground_hwnd() != info.hwnd:
            raise UIControlError("Wallpaper Engine lost foreground focus before hotkey input")
        pressed: list[str] = []
        try:
            for key in keys:
                self._key_event(key, True)
                pressed.append(key)
            for key in reversed(keys):
                self._key_event(key, False)
                pressed.remove(key)
        finally:
            for key in reversed(pressed):
                self._key_event(key, False)

    def _send_unicode_unit(self, code_unit: int, *, key_up: bool) -> None:
        flags = KEYEVENTF_UNICODE | (KEYEVENTF_KEYUP if key_up else 0)
        item = _INPUT(
            type=INPUT_KEYBOARD,
            ki=_KEYBDINPUT(
                wVk=0,
                wScan=code_unit,
                dwFlags=flags,
                time=0,
                dwExtraInfo=None,
            ),
        )
        sent = ctypes.windll.user32.SendInput(1, ctypes.byref(item), ctypes.sizeof(_INPUT))
        if sent != 1:
            raise UIControlError("SendInput failed while typing into Wallpaper Engine")

    def type_text(self, info: EditorWindow, text: str) -> None:
        for char in text:
            if self.foreground_hwnd() != info.hwnd:
                raise UIControlError("Wallpaper Engine lost foreground focus while typing")
            encoded = char.encode("utf-16-le")
            for offset in range(0, len(encoded), 2):
                code_unit = int.from_bytes(encoded[offset : offset + 2], "little")
                self._send_unicode_unit(code_unit, key_up=False)
                self._send_unicode_unit(code_unit, key_up=True)


_BACKEND: Any = Win32Backend()


def _process_command_line(pid: int) -> str:
    """Read one verified process command line through WMI."""
    import gc
    import pythoncom
    import win32com.client

    service = rows = row = None
    result = ""
    pythoncom.CoInitialize()
    try:
        service = win32com.client.GetObject(r"winmgmts:root\cimv2")
        rows = service.ExecQuery(
            f"SELECT CommandLine FROM Win32_Process WHERE ProcessId = {int(pid)}"
        )
        for row in rows:
            value = row.CommandLine
            result = value if isinstance(value, str) else ""
            break
        return result
    finally:
        row = None
        rows = None
        service = None
        gc.collect()
        pythoncom.CoUninitialize()


def _window_role(info: EditorWindow) -> str | None:
    try:
        command_line = _process_command_line(info.pid)
    except Exception:
        return None
    if not command_line.strip():
        return None
    patterns = {
        "editor": (
            r'(?i)(?:^|\s)-messagehandler(?:\s+|=)"?WPEhandlerEditor"?(?=\s|$)',
            r'(?i)(?:^|\s)-window(?:\s+|=)"?editor"?(?=\s|$)',
        ),
        "browser": (
            r'(?i)(?:^|\s)-messagehandler(?:\s+|=)"?WPEhandlerBrowseWallpapers"?(?=\s|$)',
            r'(?i)(?:^|\s)-window(?:\s+|=)"?browsewallpapers"?(?=\s|$)',
        ),
    }
    matched = [role for role, pair in patterns.items() if all(re.search(p, command_line) for p in pair)]
    return matched[0] if len(matched) == 1 else None


def _select_editor_window() -> EditorWindow | None:
    windows = list(_BACKEND.list_allowed_windows())
    if not windows:
        return None
    editor_titled = [item for item in windows if "editor" in item.title.casefold()]
    if len(editor_titled) == 1:
        return editor_titled[0]
    editor_role = [item for item in windows if _window_role(item) == "editor"]
    if len(editor_role) == 1:
        return editor_role[0]
    foreground = int(_BACKEND.foreground_hwnd() or 0)
    foreground_matches = [item for item in windows if item.hwnd == foreground]
    if len(foreground_matches) == 1:
        return foreground_matches[0]
    if len(windows) == 1:
        return windows[0]
    raise UIControlError("multiple verified Wallpaper Engine windows; focus the intended editor first")


def _reverify_window(info: EditorWindow, *, require_foreground: bool) -> EditorWindow:
    current = _BACKEND.describe_allowed_window(info.hwnd)
    if (
        current is None
        or current.pid != info.pid
        or current.process_name.casefold() != info.process_name.casefold()
        or os.path.normcase(current.executable) != os.path.normcase(info.executable)
    ):
        raise UIControlError("Wallpaper Engine window was destroyed, recreated, or failed verification")
    if require_foreground and int(_BACKEND.foreground_hwnd() or 0) != info.hwnd:
        raise UIControlError("verified Wallpaper Engine window is not foreground")
    return current


def _require_automation(tool: str) -> None:
    if automation_enabled():
        return
    _append_action_log(
        tool=tool,
        success=False,
        verification="automation_disabled",
        details={"environment": AUTOMATION_ENV},
    )
    raise AutomationDisabledError(
        f"UI automation is disabled; set {AUTOMATION_ENV}=true before using input-producing tools"
    )


def _require_coordinates(info: EditorWindow, x: int, y: int) -> tuple[int, int]:
    if isinstance(x, bool) or isinstance(y, bool) or not isinstance(x, int) or not isinstance(y, int):
        raise ValueError("x and y must be integer client-relative coordinates")
    if x < 0 or y < 0:
        raise ValueError("client-relative coordinates cannot be negative")
    if x >= info.client_width or y >= info.client_height:
        raise ValueError("client-relative coordinates are outside the Wallpaper Engine client area")
    return x, y


def get_editor_window() -> dict[str, Any]:
    try:
        info = _select_editor_window()
        if info is None:
            result = {"found": False, "reason": "verified Wallpaper Engine editor window not found"}
            _append_action_log(tool="get_editor_window", success=True, verification="not_found")
            return result
        current = _reverify_window(info, require_foreground=False)
        result = current.public()
        _append_action_log(
            tool="get_editor_window",
            title=current.title,
            success=True,
            verification="verified",
        )
        return result
    except Exception as exc:
        _append_action_log(
            tool="get_editor_window",
            success=False,
            verification="rejected",
            details={"reason": str(exc)},
        )
        raise


def launch_wallpaper_engine() -> dict[str, Any]:
    _require_automation("launch_wallpaper_engine")
    try:
        pid = _BACKEND.launch_wallpaper_engine()
        _append_action_log(
            tool="launch_wallpaper_engine",
            success=True,
            verification="restricted_launcher_verified",
            details={"pid": pid},
        )
        return {"launched": True, "pid": pid, "target": "Wallpaper Engine"}
    except Exception as exc:
        _append_action_log(
            tool="launch_wallpaper_engine",
            success=False,
            verification="launch_rejected",
            details={"reason": str(exc)},
        )
        raise


def restore_minimized_window(info: EditorWindow) -> bool:
    """Restore one verified minimized window before UIA lookup or focusing."""
    return bool(_BACKEND.restore_minimized_window(info))


def focus_editor() -> dict[str, Any]:
    _require_automation("focus_editor")
    info = _select_editor_window()
    if info is None:
        raise UIControlError("verified Wallpaper Engine editor window not found")
    try:
        current = _reverify_window(info, require_foreground=False)
        focused = bool(_BACKEND.focus_window(current))
        verified = _reverify_window(current, require_foreground=True)
        if not focused:
            raise UIControlError("Wallpaper Engine focus request did not succeed")
        _append_action_log(
            tool="focus_editor",
            title=verified.title,
            success=True,
            verification="foreground_verified",
            details={
                "module": "wallpaper_engine.ui_control",
                "function": "focus_editor",
                "object": {
                    "hwnd": verified.hwnd,
                    "pid": verified.pid,
                    "processName": verified.process_name,
                },
                "state": {"foregroundHwnd": verified.hwnd},
                "finalDecision": "focused_and_verified",
            },
        )
        return verified.public()
    except Exception as exc:
        try:
            foreground_hwnd = int(_BACKEND.foreground_hwnd() or 0)
        except Exception:
            foreground_hwnd = 0
        _append_action_log(
            tool="focus_editor",
            title=info.title,
            success=False,
            verification="focus_failed",
            details={
                "module": "wallpaper_engine.ui_control",
                "function": "focus_editor",
                "object": {
                    "hwnd": info.hwnd,
                    "pid": info.pid,
                    "processName": info.process_name,
                },
                "state": {"foregroundHwnd": foreground_hwnd},
                "failedCondition": "target did not pass focus and final identity verification",
                "finalDecision": "fail_closed",
                "failReason": str(exc),
                "checkNext": (
                    "verify target HWND/PID/class/process/path and Windows foreground ownership"
                ),
            },
        )
        raise


def capture_editor() -> dict[str, Any]:
    info = _select_editor_window()
    if info is None:
        raise UIControlError("verified Wallpaper Engine editor window not found")
    try:
        current = _reverify_window(info, require_foreground=False)
        png = _BACKEND.capture_client_png(current)
        with PILImage.open(io.BytesIO(png)) as image:
            actual_size = image.size
            image.verify()
        expected_size = (current.client_width, current.client_height)
        if actual_size != expected_size:
            raise UIControlError(
                f"screenshot dimensions {actual_size} do not match verified client area {expected_size}"
            )
        _append_action_log(
            tool="capture_editor",
            title=current.title,
            success=True,
            verification="client_area_verified",
            details={"width": expected_size[0], "height": expected_size[1]},
        )
        return {
            "png": png,
            "title": current.title,
            "processName": current.process_name,
            "clientWidth": current.client_width,
            "clientHeight": current.client_height,
        }
    except Exception as exc:
        _append_action_log(
            tool="capture_editor",
            title=info.title,
            success=False,
            verification="capture_failed",
            details={"reason": str(exc)},
        )
        raise


def _click_editor(x: int, y: int, button: str, *, double: bool) -> dict[str, Any]:
    tool = "double_click_editor" if double else "click_editor"
    _require_automation(tool)
    normalized_button = str(button).strip().casefold()
    if normalized_button not in ALLOWED_MOUSE_BUTTONS:
        raise ValueError("button must be one of: left, right, middle")
    info = _select_editor_window()
    if info is None:
        raise UIControlError("verified Wallpaper Engine editor window not found")
    coords: tuple[int, int] | None = None
    try:
        current = _reverify_window(info, require_foreground=True)
        coords = _require_coordinates(current, x, y)
        current = _reverify_window(current, require_foreground=True)
        _BACKEND.click(current, coords[0], coords[1], normalized_button, double=double)
        _reverify_window(current, require_foreground=True)
        _append_action_log(
            tool=tool,
            title=current.title,
            coordinates=coords,
            success=True,
            verification="foreground_and_bounds_verified",
            details={"button": normalized_button},
        )
        return {
            "success": True,
            "x": coords[0],
            "y": coords[1],
            "button": normalized_button,
            "double": double,
        }
    except Exception as exc:
        _append_action_log(
            tool=tool,
            title=info.title,
            coordinates=coords,
            success=False,
            verification="input_rejected",
            details={"reason": str(exc)},
        )
        raise


def click_editor(x: int, y: int, button: str = "left") -> dict[str, Any]:
    return _click_editor(x, y, button, double=False)


def double_click_editor(x: int, y: int, button: str = "left") -> dict[str, Any]:
    return _click_editor(x, y, button, double=True)


def type_editor(text: str) -> dict[str, Any]:
    _require_automation("type_editor")
    if not isinstance(text, str):
        raise ValueError("text must be a string")
    if len(text) > 4096:
        raise ValueError("text exceeds the 4096-character safety limit")
    info = _select_editor_window()
    if info is None:
        raise UIControlError("verified Wallpaper Engine editor window not found")
    try:
        current = _reverify_window(info, require_foreground=True)
        _BACKEND.type_text(current, text)
        _reverify_window(current, require_foreground=True)
        _append_action_log(
            tool="type_editor",
            title=current.title,
            success=True,
            verification="foreground_verified",
            details={"characterCount": len(text)},
        )
        return {"success": True, "characterCount": len(text)}
    except Exception as exc:
        _append_action_log(
            tool="type_editor",
            title=info.title,
            success=False,
            verification="input_rejected",
            details={"reason": str(exc), "characterCount": len(text)},
        )
        raise


def press_editor_key(key: str) -> dict[str, Any]:
    _require_automation("press_editor_key")
    normalized = str(key).strip().casefold()
    if normalized not in ALLOWED_KEYS:
        raise ValueError("key is not in the Wallpaper Engine editor key allowlist")
    info = _select_editor_window()
    if info is None:
        raise UIControlError("verified Wallpaper Engine editor window not found")
    try:
        current = _reverify_window(info, require_foreground=True)
        _BACKEND.press_key(current, normalized)
        _reverify_window(current, require_foreground=True)
        _append_action_log(
            tool="press_editor_key",
            title=current.title,
            success=True,
            verification="foreground_and_key_allowlist_verified",
            details={"key": normalized},
        )
        return {"success": True, "key": normalized}
    except Exception as exc:
        _append_action_log(
            tool="press_editor_key",
            title=info.title,
            success=False,
            verification="input_rejected",
            details={"reason": str(exc), "key": normalized},
        )
        raise


def _normalize_hotkey(value: str) -> str:
    return str(value).strip().casefold().replace(" ", "")


def hotkey_editor(hotkey: str) -> dict[str, Any]:
    _require_automation("hotkey_editor")
    normalized = _normalize_hotkey(hotkey)
    keys = ALLOWED_HOTKEYS.get(normalized)
    if keys is None:
        raise ValueError("hotkey is not in the Wallpaper Engine editor hotkey allowlist")
    info = _select_editor_window()
    if info is None:
        raise UIControlError("verified Wallpaper Engine editor window not found")
    try:
        current = _reverify_window(info, require_foreground=True)
        _BACKEND.hotkey(current, keys)
        _reverify_window(current, require_foreground=True)
        _append_action_log(
            tool="hotkey_editor",
            title=current.title,
            success=True,
            verification="foreground_and_hotkey_allowlist_verified",
            details={"hotkey": normalized},
        )
        return {"success": True, "hotkey": normalized}
    except Exception as exc:
        _append_action_log(
            tool="hotkey_editor",
            title=info.title,
            success=False,
            verification="input_rejected",
            details={"reason": str(exc), "hotkey": normalized},
        )
        raise


