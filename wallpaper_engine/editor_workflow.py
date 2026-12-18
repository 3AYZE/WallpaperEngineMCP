"""Fail-closed active-project navigation for the Wallpaper Engine editor UI."""

from __future__ import annotations

import io
import json
import os
import re
import subprocess
import threading
import time
from pathlib import Path, PureWindowsPath
from typing import Any

from PIL import Image as PILImage

from . import core
from . import ui_control as ui


TRANSITION_DELAY_SECONDS = 0.30
WINDOW_DISCOVERY_ATTEMPTS = 24
OBSERVATION_ATTEMPTS = 16
OPEN_RECENT_OBSERVATION_ATTEMPTS = 3
MAX_PROJECT_CARDS = 64
UIA_TIMEOUT_SECONDS = 15.0
BUILTIN_PRIMITIVE_PRIORITY = ("cube", "box", "plane", "sphere")
BACKGROUND_UIA_PATTERNS = (
    "InvokePattern",
    "SelectionItemPattern",
    "ExpandCollapsePattern",
    "ValuePattern",
)
FILE_MENU_ROW_HEIGHT = 28
FILE_MENU_TOP_GAP = 6
FILE_MENU_OPEN_RECENT_INDEX = 2
_EDITOR_SESSION_LOCK = threading.RLock()
_EDITOR_SESSION: dict[str, Any] | None = None


class EditorWorkflowError(ui.UIControlError):
    """Raised when editor navigation cannot be verified unambiguously."""


def _clear_editor_session() -> None:
    global _EDITOR_SESSION
    with _EDITOR_SESSION_LOCK:
        _EDITOR_SESSION = None


def invalidate_active_editor_session(reason: str = "active project files changed") -> dict[str, Any]:
    """Invalidate only the in-memory editor attestation after project mutation."""
    session = _session_snapshot()
    _clear_editor_session()
    if session is None:
        return {"invalidated": False, "reason": "no_attested_editor_session"}
    core._warn_throttled(
        f"editor_session_mutation:{session.get('project', 'unknown')}",
        " ".join(
            [
                "module=wallpaper_engine.editor_workflow",
                "function=invalidate_active_editor_session",
                f"object={session.get('project', 'unknown')}",
                "state=attested_editor_session",
                "failed_condition=project_files_changed",
                "final_decision=invalidate_session",
                f"fail_reason={reason}",
                "check_next=ensure_active_project_editor",
            ]
        ),
    )
    return {"invalidated": True, "reason": reason}


def _record_editor_session(active: dict[str, Any], matched_path: str) -> dict[str, Any]:
    """Attest the editor HWND/PID immediately after exact-path open verification."""
    global _EDITOR_SESSION
    info = _select_role_window("editor")
    if info is None:
        raise EditorWorkflowError("verified editor disappeared before session attestation")
    verified = _reverify_role(info, "editor", require_foreground=False)
    record = {
        "hwnd": int(verified.hwnd),
        "pid": int(verified.pid),
        "processName": str(verified.process_name),
        "executable": str(verified.executable),
        "project": str(active["name"]),
        "projectPath": str(active["path"]),
        "mainFilePath": _active_main_file_path(active),
        "visibleSelectedPath": matched_path,
        "verifiedAt": time.time(),
    }
    with _EDITOR_SESSION_LOCK:
        _EDITOR_SESSION = record
    return dict(record)


def _session_snapshot() -> dict[str, Any] | None:
    with _EDITOR_SESSION_LOCK:
        return dict(_EDITOR_SESSION) if _EDITOR_SESSION is not None else None


def _invalidate_editor_session(
    active: dict[str, Any],
    *,
    function: str,
    failed_condition: str,
    reason: str,
    check_next: str,
) -> None:
    _clear_editor_session()
    _warn_fail_closed(
        active,
        function=function,
        state="attested_editor_session",
        failed_condition=failed_condition,
        reason=reason,
        check_next=check_next,
    )


def _warn_fail_closed(
    active: dict[str, Any],
    *,
    function: str,
    state: str,
    failed_condition: str,
    reason: str,
    check_next: str,
) -> None:
    object_name = str(active.get("name") or "unknown")
    core._warn_throttled(
        f"editor_workflow:{function}:{object_name}:{failed_condition}",
        " ".join(
            [
                "module=wallpaper_engine.editor_workflow",
                f"function={function}",
                f"object={object_name}",
                f"state={state}",
                f"failed_condition={failed_condition}",
                "final_decision=fail_closed",
                f"fail_reason={reason}",
                f"check_next={check_next}",
            ]
        ),
    )


def _active_descriptor() -> dict[str, Any]:
    active = core.get_active_project()
    if not active.get("selected"):
        raise EditorWorkflowError(active.get("reason", "no active project selected"))
    descriptor = active.get("activeProject")
    if not isinstance(descriptor, dict) or not descriptor.get("name") or not descriptor.get("path"):
        raise EditorWorkflowError("active project descriptor is incomplete")
    project_dir = Path(str(descriptor["path"])).resolve()
    root = core.myprojects_root().resolve()
    try:
        relative = project_dir.relative_to(root)
    except ValueError as exc:
        raise EditorWorkflowError("active project escaped the configured myprojects root") from exc
    if len(relative.parts) != 1:
        raise EditorWorkflowError("active project is not an immediate child of myprojects")
    project_json = (project_dir / "project.json").resolve()
    if project_json.parent != project_dir or not project_json.is_file():
        raise EditorWorkflowError("active project project.json is missing")
    main_file = str(descriptor.get("mainFile") or "").strip()
    main_relative = Path(main_file)
    if not main_file or main_relative.is_absolute() or ".." in main_relative.parts:
        raise EditorWorkflowError("active project main file is missing or unsafe")
    main_path = (project_dir / main_relative).resolve()
    try:
        main_path.relative_to(project_dir)
    except ValueError as exc:
        raise EditorWorkflowError("active project main file escaped the project directory") from exc
    if not main_path.is_file():
        raise EditorWorkflowError("active project main file is missing")
    descriptor = dict(descriptor)
    descriptor["projectJson"] = str(project_json)
    descriptor["mainFilePath"] = str(main_path)
    return descriptor


def _blue_runs(image: PILImage.Image, y: int) -> list[tuple[int, int]]:
    rgb = image.convert("RGB")
    runs: list[tuple[int, int]] = []
    start: int | None = None
    for x in range(rgb.width):
        r, g, b = rgb.getpixel((x, y))
        is_blue = 25 <= r <= 90 and 80 <= g <= 175 and 170 <= b <= 255 and b > g + 45
        if is_blue and start is None:
            start = x
        elif not is_blue and start is not None:
            if x - start >= 40:
                runs.append((start, x - 1))
            start = None
    if start is not None and rgb.width - start >= 40:
        runs.append((start, rgb.width - 1))
    return runs


def _locate_library_wallpaper_editor(image: PILImage.Image) -> tuple[int, int] | None:
    """Locate the browser's bottom-left Wallpaper Editor button conservatively."""
    width, height = image.size
    if width < 900 or height < 650:
        return None
    candidates: list[tuple[int, int, int]] = []
    for y in range(int(height * 0.88), height):
        for left, right in _blue_runs(image, y):
            run_width = right - left + 1
            if left <= width * 0.03 and width * 0.10 <= run_width <= width * 0.22:
                candidates.append((left, right, y))
    if not candidates:
        return None
    left = min(item[0] for item in candidates)
    aligned = [item for item in candidates if abs(item[0] - left) <= 4]
    right = max(item[1] for item in aligned)
    top, bottom = min(item[2] for item in aligned), max(item[2] for item in aligned)
    if not (width * 0.10 <= right - left + 1 <= width * 0.22):
        return None
    if not (14 <= bottom - top + 1 <= max(42, int(height * 0.045))):
        return None
    return ((left + right) // 2, (top + bottom) // 2)


def _library_target(png: bytes) -> tuple[int, int]:
    try:
        with PILImage.open(io.BytesIO(png)) as source:
            source.verify()
        with PILImage.open(io.BytesIO(png)) as source:
            image = source.convert("RGB")
    except Exception as exc:
        raise EditorWorkflowError(f"invalid Wallpaper Engine capture: {exc}") from exc
    target = _locate_library_wallpaper_editor(image)
    if target is None:
        raise EditorWorkflowError("current browser capture does not unambiguously show Wallpaper Editor")
    return target


def _browser_editor_target() -> tuple[int, int] | None:
    """Locate the browser's Wallpaper Editor control from semantic UIA first."""
    try:
        snapshot = _uia_snapshot("browser")
    except Exception:
        return None
    return _unique_named_target(
        snapshot,
        name="Wallpaper Editor",
        control_types={"button", "hyperlink"},
    )


def _locate_welcome_view_all(image: PILImage.Image) -> tuple[int, int] | None:
    """Locate View all Projects from the fresh editor-welcome button pair."""
    rgb = image.convert("RGB")
    width, height = rgb.size
    if width < 900 or height < 650:
        return None
    min_run = int(width * 0.14)
    max_run = int(width * 0.23)
    min_gap = int(width * 0.01)
    max_gap = int(width * 0.06)
    observations: dict[tuple[int, int, tuple[int, int, int]], list[tuple[int, int, int]]] = {}
    for y in range(int(height * 0.24), int(height * 0.40)):
        runs: list[tuple[int, int, tuple[int, int, int]]] = []
        x = int(width * 0.20)
        end_x = int(width * 0.80)
        while x < end_x:
            color = rgb.getpixel((x, y))
            start = x
            x += 1
            while x < end_x and rgb.getpixel((x, y)) == color:
                x += 1
            run_width = x - start
            neutral = max(color) - min(color) <= 3 and 30 <= color[0] <= 245
            if neutral and min_run <= run_width <= max_run:
                runs.append((start, x - 1, color))
        for left, right in zip(runs, runs[1:]):
            l0, l1, lc = left
            r0, r1, rc = right
            lw = l1 - l0 + 1
            rw = r1 - r0 + 1
            gap = r0 - l1 - 1
            if lc != rc or abs(lw - rw) > 8 or not (min_gap <= gap <= max_gap):
                continue
            left_center = (l0 + l1) // 2
            right_center = (r0 + r1) // 2
            if not (width * 0.30 <= left_center <= width * 0.50):
                continue
            if not (width * 0.50 <= right_center <= width * 0.72):
                continue
            key = (round(left_center / 8), round(right_center / 8), lc)
            observations.setdefault(key, []).append((right_center, y, rw))
    if not observations:
        return None
    ranked = sorted(observations.values(), key=len, reverse=True)
    best = ranked[0]
    if len(best) < 6:
        return None
    if len(ranked) > 1 and len(ranked[1]) == len(best):
        return None
    xs = sorted(item[0] for item in best)
    ys = sorted(item[1] for item in best)
    return xs[len(xs) // 2], ys[len(ys) // 2]


def _welcome_target_from_png(png: bytes) -> tuple[int, int] | None:
    try:
        with PILImage.open(io.BytesIO(png)) as source:
            source.verify()
        with PILImage.open(io.BytesIO(png)) as source:
            return _locate_welcome_view_all(source)
    except Exception:
        return None

def _classify_window_role(command_line: str) -> str | None:
    if not isinstance(command_line, str) or not command_line.strip():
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


def _process_command_line(pid: int) -> str:
    """Read a single verified process command line through WMI."""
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


def _role_for_window(info: ui.EditorWindow) -> str | None:
    try:
        return _classify_window_role(_process_command_line(info.pid))
    except Exception:
        return None


def _select_role_window(role: str) -> ui.EditorWindow | None:
    if role not in {"browser", "editor"}:
        raise ValueError("role must be browser or editor")
    matches = [item for item in ui._BACKEND.list_allowed_windows() if _role_for_window(item) == role]
    if not matches:
        return None
    if len(matches) != 1:
        raise EditorWorkflowError(f"multiple verified Wallpaper Engine {role} windows are present")
    return _reverify_role(matches[0], role, require_foreground=False)


def _reverify_role(
    info: ui.EditorWindow,
    role: str,
    *,
    require_foreground: bool,
) -> ui.EditorWindow:
    current = ui._reverify_window(info, require_foreground=require_foreground)
    if _role_for_window(current) != role:
        raise EditorWorkflowError(
            f"Wallpaper Engine {role} window changed process role during verification"
        )
    return current


def _get_role_window(role: str) -> dict[str, Any]:
    info = _select_role_window(role)
    if info is None:
        return {"found": False, "role": role, "reason": f"verified Wallpaper Engine {role} window not found"}
    result = info.public()
    result["role"] = role
    return result


def _restore_role_window(role: str) -> dict[str, Any]:
    ui._require_automation("open_active_project_in_editor")
    info = _select_role_window(role)
    if info is None:
        raise EditorWorkflowError(f"verified Wallpaper Engine {role} window not found")
    current = _reverify_role(info, role, require_foreground=False)
    try:
        restored = ui.restore_minimized_window(current)
        updated = _reverify_role(current, role, require_foreground=False)
    except ui.UIControlError as exc:
        raise EditorWorkflowError(
            f"Wallpaper Engine {role} window could not be restored: {exc}"
        ) from exc
    result = updated.public()
    result["role"] = role
    result["restored"] = bool(restored)
    return result


def _focus_role(role: str) -> dict[str, Any]:
    ui._require_automation("open_active_project_in_editor")
    last_error: Exception | None = None
    for attempt in range(3):
        info = _select_role_window(role)
        if info is None:
            raise EditorWorkflowError(f"verified Wallpaper Engine {role} window not found")
        current = _reverify_role(info, role, require_foreground=False)
        try:
            if not ui._BACKEND.focus_window(current):
                raise EditorWorkflowError(
                    f"Wallpaper Engine {role} focus request did not succeed"
                )
            verified = _reverify_role(current, role, require_foreground=True)
            result = verified.public()
            result["role"] = role
            return result
        except ui.UIControlError as exc:
            last_error = exc
            if attempt + 1 < 3:
                time.sleep(TRANSITION_DELAY_SECONDS)
    raise EditorWorkflowError(
        f"Wallpaper Engine {role} could not retain verified foreground focus after bounded retries: {last_error}"
    )


def _capture_verified_window(info: ui.EditorWindow, role: str) -> dict[str, Any]:
    """Capture one already-verified HWND without rediscovering a WPEUI target."""
    current = _reverify_role(info, role, require_foreground=False)
    png = ui._BACKEND.capture_client_png(current)
    with PILImage.open(io.BytesIO(png)) as image:
        actual = image.size
        image.verify()
    expected = (current.client_width, current.client_height)
    if actual != expected:
        raise EditorWorkflowError(
            f"{role} capture dimensions {actual} do not match verified client area {expected}"
        )
    _reverify_role(current, role, require_foreground=False)
    return {
        "png": png,
        "hwnd": current.hwnd,
        "clientWidth": current.client_width,
        "clientHeight": current.client_height,
        "title": current.title,
        "role": role,
    }


def _capture_role(role: str) -> dict[str, Any]:
    info = _select_role_window(role)
    if info is None:
        raise EditorWorkflowError(f"verified Wallpaper Engine {role} window not found")
    return _capture_verified_window(info, role)


def _click_role(role: str, x: int, y: int) -> dict[str, Any]:
    ui._require_automation("open_active_project_in_editor")
    info = _select_role_window(role)
    if info is None:
        raise EditorWorkflowError(f"verified Wallpaper Engine {role} window not found")
    current = _reverify_role(info, role, require_foreground=True)
    coords = ui._require_coordinates(current, x, y)
    current = _reverify_role(current, role, require_foreground=True)
    ui._BACKEND.click(current, coords[0], coords[1], "left", double=False)
    # A successful transition click may immediately transfer foreground to a
    # different verified Wallpaper Engine role (for example browser -> editor).
    # Foreground is mandatory before input, but after input only the original
    # window identity must remain valid; requiring continued foreground here
    # creates a race against the transition we just requested.
    _reverify_role(current, role, require_foreground=False)
    return {"success": True, "x": coords[0], "y": coords[1], "role": role}


def _hover_role(role: str, x: int, y: int) -> dict[str, Any]:
    """Move the pointer inside one verified foreground Wallpaper Engine role."""
    ui._require_automation("open_active_project_in_editor")
    info = _select_role_window(role)
    if info is None:
        raise EditorWorkflowError(f"verified Wallpaper Engine {role} window not found")
    current = _reverify_role(info, role, require_foreground=True)
    coords = ui._require_coordinates(current, x, y)
    current = _reverify_role(current, role, require_foreground=True)
    mover = getattr(ui._BACKEND, "move_cursor", None)
    if not callable(mover):
        raise EditorWorkflowError("verified Wallpaper Engine backend does not support bounded pointer movement")
    mover(current, coords[0], coords[1])
    _reverify_role(current, role, require_foreground=True)
    return {"success": True, "x": coords[0], "y": coords[1], "role": role}


_UIA_SCRIPT = r"""
$ErrorActionPreference = 'Stop'
[Console]::OutputEncoding = [System.Text.Encoding]::UTF8
Add-Type -AssemblyName UIAutomationClient
Add-Type -AssemblyName UIAutomationTypes
$root = [System.Windows.Automation.AutomationElement]::FromHandle([IntPtr]__HWND__)
if ($null -eq $root) { throw 'AutomationElement.FromHandle returned null' }
$walker = [System.Windows.Automation.TreeWalker]::RawViewWalker
$all = $root.FindAll([System.Windows.Automation.TreeScope]::Descendants, [System.Windows.Automation.Condition]::TrueCondition)
$result = @()
foreach ($el in $all) {
  try {
    $cur = $el.Current
    $rect = $cur.BoundingRectangle
    $value = ''
    $pattern = $null
    $patterns = @()
    $runtimeId = @()
    try { $runtimeId = @($el.GetRuntimeId()) } catch {}
    if ($el.TryGetCurrentPattern([System.Windows.Automation.ValuePattern]::Pattern, [ref]$pattern)) {
      $value = $pattern.Current.Value
      $patterns += 'ValuePattern'
    }
    $pattern = $null
    if ($el.TryGetCurrentPattern([System.Windows.Automation.InvokePattern]::Pattern, [ref]$pattern)) {
      $patterns += 'InvokePattern'
    }
    $pattern = $null
    if ($el.TryGetCurrentPattern([System.Windows.Automation.SelectionItemPattern]::Pattern, [ref]$pattern)) {
      $patterns += 'SelectionItemPattern'
    }
    $pattern = $null
    if ($el.TryGetCurrentPattern([System.Windows.Automation.ExpandCollapsePattern]::Pattern, [ref]$pattern)) {
      $patterns += 'ExpandCollapsePattern'
    }
    $cardId = ''
    $ancestorNames = @()
    $ancestorClasses = @()
    $hasModalAncestor = $false
    $node = $el
    for ($depth = 0; $depth -lt 10 -and $null -ne $node; $depth++) {
      try {
        $candidate = $node.Current.AutomationId
        if ($candidate -match '^wpimg\d+$') { $cardId = $candidate; break }
      } catch {}
      try {
        $ancestorName = [string]$node.Current.Name
        if ($ancestorName) { $ancestorNames += $ancestorName }
        $ancestorClass = [string]$node.Current.ClassName
        if ($ancestorClass) {
          $ancestorClasses += $ancestorClass
          if ($ancestorClass -match 'modal') { $hasModalAncestor = $true }
        }
      } catch {}
      $node = $walker.GetParent($node)
    }
    $result += [pscustomobject]@{
      controlType = $cur.ControlType.ProgrammaticName
      name = $cur.Name
      automationId = $cur.AutomationId
      className = $cur.ClassName
      value = $value
      patterns = @($patterns)
      runtimeId = @($runtimeId)
      processId = $cur.ProcessId
      frameworkId = $cur.FrameworkId
      localizedControlType = $cur.LocalizedControlType
      keyboardFocusable = $cur.IsKeyboardFocusable
      hasKeyboardFocus = $cur.HasKeyboardFocus
      enabled = $cur.IsEnabled
      offscreen = $cur.IsOffscreen
      cardId = $cardId
      ancestorNames = @($ancestorNames)
      ancestorClasses = @($ancestorClasses)
      hasModalAncestor = $hasModalAncestor
      left = $rect.Left
      top = $rect.Top
      width = $rect.Width
      height = $rect.Height
    }
  } catch {}
}
ConvertTo-Json -InputObject @($result) -Compress -Depth 4
"""


_UIA_ACTION_SCRIPT = r"""
$ErrorActionPreference = 'Stop'
[Console]::OutputEncoding = [System.Text.Encoding]::UTF8
Add-Type -AssemblyName UIAutomationClient
Add-Type -AssemblyName UIAutomationTypes
$root = [System.Windows.Automation.AutomationElement]::FromHandle([IntPtr]__HWND__)
if ($null -eq $root) { throw 'AutomationElement.FromHandle returned null' }
$selector = ConvertFrom-Json $env:WEMCP_UIA_SELECTOR
$action = [string]$env:WEMCP_UIA_ACTION
$value = [string]$env:WEMCP_UIA_VALUE
$all = $root.FindAll([System.Windows.Automation.TreeScope]::Descendants, [System.Windows.Automation.Condition]::TrueCondition)
$matches = @()
foreach ($el in $all) {
  try {
    $cur = $el.Current
    if ([string]$cur.Name -ne [string]$selector.name) { continue }
    if ([string]$cur.AutomationId -ne [string]$selector.automationId) { continue }
    if ([string]$cur.ClassName -ne [string]$selector.className) { continue }
    if ([string]$cur.ControlType.ProgrammaticName -ne [string]$selector.controlType) { continue }
    if (-not $cur.IsEnabled -or $cur.IsOffscreen) { continue }
    if ($selector.runtimeId -and $selector.runtimeId.Count -gt 0) {
      $rid = @($el.GetRuntimeId())
      if ($rid.Count -ne $selector.runtimeId.Count) { continue }
      $same = $true
      for ($i = 0; $i -lt $rid.Count; $i++) {
        if ([int]$rid[$i] -ne [int]$selector.runtimeId[$i]) { $same = $false; break }
      }
      if (-not $same) { continue }
    }
    $matches += $el
  } catch {}
}
if ($matches.Count -ne 1) { throw ('semantic UIA selector matched ' + $matches.Count + ' elements') }
$target = $matches[0]
$pattern = $null
switch ($action) {
  'InvokePattern' {
    if (-not $target.TryGetCurrentPattern([System.Windows.Automation.InvokePattern]::Pattern, [ref]$pattern)) {
      throw 'InvokePattern unavailable'
    }
    $pattern.Invoke()
  }
  'SelectionItemPattern' {
    if (-not $target.TryGetCurrentPattern([System.Windows.Automation.SelectionItemPattern]::Pattern, [ref]$pattern)) {
      throw 'SelectionItemPattern unavailable'
    }
    $pattern.Select()
  }
  'ExpandCollapsePattern' {
    if (-not $target.TryGetCurrentPattern([System.Windows.Automation.ExpandCollapsePattern]::Pattern, [ref]$pattern)) {
      throw 'ExpandCollapsePattern unavailable'
    }
    if ($value -eq 'collapse') {
      $pattern.Collapse()
    } else {
      $pattern.Expand()
    }
  }
  'ValuePattern' {
    if (-not $target.TryGetCurrentPattern([System.Windows.Automation.ValuePattern]::Pattern, [ref]$pattern)) {
      throw 'ValuePattern unavailable'
    }
    if ($pattern.Current.IsReadOnly) { throw 'ValuePattern is read-only' }
    $pattern.SetValue($value)
  }
  default { throw 'unsupported semantic UIA action' }
}
[pscustomobject]@{
  success = $true
  action = $action
  name = $target.Current.Name
  automationId = $target.Current.AutomationId
  controlType = $target.Current.ControlType.ProgrammaticName
} | ConvertTo-Json -Compress
"""


def _uia_snapshot_for_window(info: ui.EditorWindow, role: str = "editor") -> dict[str, Any]:
    """Inspect one already-verified HWND without enumerating other WPEUI windows."""
    current = _reverify_role(info, role, require_foreground=False)
    script = _UIA_SCRIPT.replace("__HWND__", str(current.hwnd))
    flags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
    completed = subprocess.run(
        ["powershell.exe", "-NoLogo", "-NoProfile", "-NonInteractive", "-Command", script],
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=UIA_TIMEOUT_SECONDS,
        creationflags=flags,
        check=False,
    )
    if completed.returncode != 0:
        detail = (completed.stderr or completed.stdout or "UI Automation query failed").strip()
        raise EditorWorkflowError(f"read-only UI Automation inspection failed: {detail[:500]}")
    try:
        raw = json.loads(completed.stdout or "[]")
    except json.JSONDecodeError as exc:
        raise EditorWorkflowError("UI Automation inspection returned invalid JSON") from exc
    if isinstance(raw, dict):
        raw = [raw]
    if not isinstance(raw, list):
        raise EditorWorkflowError("UI Automation inspection returned an invalid element list")
    elements: list[dict[str, Any]] = []
    for item in raw:
        if not isinstance(item, dict):
            continue
        element = dict(item)
        for key in ("left", "top", "width", "height"):
            try:
                element[key] = float(element.get(key, 0.0))
            except (TypeError, ValueError):
                element[key] = 0.0
        element["left"] -= current.client_left
        element["top"] -= current.client_top
        elements.append(element)
    verified = _reverify_role(current, role, require_foreground=False)
    return {"window": {**verified.public(), "role": role}, "elements": elements}


def _uia_snapshot(role: str = "editor") -> dict[str, Any]:
    info = _select_role_window(role)
    if info is None:
        raise EditorWorkflowError(f"verified Wallpaper Engine {role} window not found")
    return _uia_snapshot_for_window(info, role)


def _uia_patterns(element: dict[str, Any]) -> set[str]:
    raw = element.get("patterns")
    if not isinstance(raw, list):
        return set()
    return {str(value) for value in raw if str(value) in BACKGROUND_UIA_PATTERNS}


def _uia_selector(element: dict[str, Any]) -> dict[str, Any]:
    runtime_id = element.get("runtimeId")
    if not isinstance(runtime_id, list):
        runtime_id = []
    clean_runtime_id: list[int] = []
    for value in runtime_id:
        try:
            clean_runtime_id.append(int(value))
        except (TypeError, ValueError):
            clean_runtime_id = []
            break
    return {
        "name": str(element.get("name") or ""),
        "automationId": str(element.get("automationId") or ""),
        "className": str(element.get("className") or ""),
        "controlType": str(element.get("controlType") or ""),
        "runtimeId": clean_runtime_id,
    }


def _verify_uia_element_process(element: dict[str, Any], window: ui.EditorWindow) -> None:
    try:
        process_id = int(element.get("processId") or window.pid)
    except (TypeError, ValueError) as exc:
        raise EditorWorkflowError("UIA element process identity is invalid") from exc
    if process_id == int(window.pid):
        return
    try:
        executable = ui._query_process_executable(process_id)
    except OSError as exc:
        raise EditorWorkflowError("UIA element process disappeared before semantic action") from exc
    if not ui._process_allowed(executable):
        raise EditorWorkflowError("UIA element belongs to an unverified process")


def _uia_foreground_change_allowed(
    foreground_before: int,
    foreground_after: int,
    window: ui.EditorWindow,
    *,
    allow_editor_activation: bool = False,
    allow_owned_editor_foreground: bool = False,
) -> bool:
    if foreground_after == foreground_before:
        return True
    if allow_editor_activation and foreground_after == int(window.hwnd):
        return True
    if not allow_owned_editor_foreground or not foreground_after:
        return False
    checker = getattr(ui._BACKEND, "is_owned_by_window", None)
    return bool(callable(checker) and checker(int(window.hwnd), int(foreground_after)))


def _run_uia_action(
    info: ui.EditorWindow,
    element: dict[str, Any],
    action: str,
    *,
    role: str = "editor",
    value: str = "",
    allow_editor_activation: bool = False,
    allow_owned_editor_foreground: bool = False,
) -> dict[str, Any]:
    """Invoke one semantic UIA pattern without mouse or keys; optional editor activation."""
    if action not in BACKGROUND_UIA_PATTERNS:
        raise EditorWorkflowError("unsupported semantic UIA pattern")
    current = _reverify_role(info, role, require_foreground=False)
    _verify_uia_element_process(element, current)
    if action not in _uia_patterns(element):
        raise EditorWorkflowError(f"{action} is not exposed by the selected UIA element")

    foreground_before = int(ui._BACKEND.foreground_hwnd() or 0)
    env = os.environ.copy()
    env["WEMCP_UIA_SELECTOR"] = json.dumps(
        _uia_selector(element),
        ensure_ascii=False,
        separators=(",", ":"),
    )
    env["WEMCP_UIA_ACTION"] = action
    env["WEMCP_UIA_VALUE"] = value
    script = _UIA_ACTION_SCRIPT.replace("__HWND__", str(current.hwnd))
    completed = subprocess.run(
        ["powershell.exe", "-NoLogo", "-NoProfile", "-NonInteractive", "-Command", script],
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=UIA_TIMEOUT_SECONDS,
        creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        env=env,
        check=False,
    )
    if completed.returncode != 0:
        detail = (completed.stderr or completed.stdout or "semantic UI Automation action failed").strip()
        raise EditorWorkflowError(f"background UI Automation action failed: {detail[:500]}")

    foreground_after = int(ui._BACKEND.foreground_hwnd() or 0)
    if not _uia_foreground_change_allowed(
        foreground_before,
        foreground_after,
        current,
        allow_editor_activation=allow_editor_activation,
        allow_owned_editor_foreground=allow_owned_editor_foreground,
    ):
        raise EditorWorkflowError(
            "background UI Automation changed foreground ownership; automation stopped fail-closed"
        )
    verified = _reverify_role(current, role, require_foreground=False)
    try:
        result = json.loads(completed.stdout or "{}")
    except json.JSONDecodeError as exc:
        raise EditorWorkflowError("background UI Automation action returned invalid JSON") from exc
    if not isinstance(result, dict) or not result.get("success"):
        raise EditorWorkflowError("background UI Automation action did not report success")
    result.update(
        {
            "hwnd": int(verified.hwnd),
            "pid": int(verified.pid),
            "foregroundBefore": foreground_before,
            "foregroundAfter": foreground_after,
            "foregroundChanged": foreground_after != foreground_before,
            "editorActivated": (
                foreground_after == int(current.hwnd) and foreground_after != foreground_before
            ),
            "physicalMouseUsed": False,
            "globalKeyboardUsed": False,
        }
    )
    return result


def _preferred_uia_action(
    element: dict[str, Any],
    preferences: tuple[str, ...] = (
        "InvokePattern",
        "SelectionItemPattern",
        "ExpandCollapsePattern",
    ),
) -> str | None:
    supported = _uia_patterns(element)
    for pattern in preferences:
        if pattern in supported:
            return pattern
    return None


def _element_in_modal(element: dict[str, Any]) -> bool:
    if bool(element.get("hasModalAncestor")):
        return True
    classes = element.get("ancestorClasses")
    if isinstance(classes, list) and any("modal" in str(value).casefold() for value in classes):
        return True
    names = element.get("ancestorNames")
    if isinstance(names, list):
        normalized = {str(value).strip().casefold() for value in names}
        if {"add asset", "assets"} & normalized:
            return True
    return "modal" in str(element.get("className") or "").casefold()


def _unique_semantic_uia_element(
    snapshot: dict[str, Any],
    *,
    names: set[str],
    control_types: set[str] | None = None,
    require_patterns: set[str] | None = None,
    require_modal: bool = False,
) -> dict[str, Any] | None:
    normalized_names = {
        _editor_control_label(name).casefold() for name in names
    }
    matches: list[dict[str, Any]] = []
    for element in _visible_elements(snapshot):
        if not element.get("enabled", True):
            continue
        if _editor_control_label(element.get("name")).casefold() not in normalized_names:
            continue
        if control_types and _control_type(element) not in control_types:
            continue
        if require_patterns and not (_uia_patterns(element) & require_patterns):
            continue
        if require_modal and not _element_in_modal(element):
            continue
        matches.append(element)
    if len(matches) > 1:
        labels = ", ".join(sorted(normalized_names))
        raise EditorWorkflowError(f"semantic UIA target is ambiguous: {labels}")
    return matches[0] if matches else None


EDITOR_ACTION_CONTROL_TYPES = frozenset(
    {
        "button",
        "hyperlink",
        "menuitem",
        "listitem",
        "edit",
        "combobox",
        "checkbox",
        "radiobutton",
        "tabitem",
        "treeitem",
        "spinner",
    }
)
EDITOR_ACTION_TOP_MENUS = frozenset({"file", "edit", "view", "workshop", "help"})
EDITOR_ACTION_CONFIRM_LABELS = frozenset(
    {
        "new",
        "open",
        "open recent",
        "quit",
        "delete",
        "apply wallpaper",
        "render video",
        "clean project",
        "clean local storage",
        "delete workshop uploads",
        "share assets on workshop",
        "share wallpaper on workshop",
        "open in explorer",
        "browse assets on workshop",
        "show in workshop",
        "workshop rules",
        "copy workshop url",
    }
)


def _editor_control_label(raw: Any) -> str:
    text = str(raw or "")
    chars: list[str] = []
    for char in text:
        code = ord(char)
        if 0xE000 <= code <= 0xF8FF or code in (0x200B, 0x200D, 0xFE0F):
            continue
        chars.append(char)
    return re.sub(r"\s+", " ", "".join(chars)).strip()


def _editor_action_slug(label: str) -> str:
    slug = re.sub(r"[^a-z0-9]+", "-", label.casefold()).strip("-")
    return slug or "item"


def _editor_element_enabled(element: dict[str, Any]) -> bool:
    if not element.get("enabled", True):
        return False
    class_name = str(element.get("className") or "").casefold()
    return re.search(r"(^|\s)disabled(\s|$)", class_name) is None


def _editor_action_risk(label: str, kind: str) -> tuple[str, bool]:
    lowered = label.casefold()
    if any(
        token in lowered
        for token in ("quit", "delete", "clean", "apply wallpaper")
    ):
        return "destructive", True
    if kind.casefold() == "menu.help" or any(
        token in lowered
        for token in (
            "open in explorer",
            "browse assets on workshop",
            "show in workshop",
            "workshop rules",
            "copy workshop url",
            "share ",
            "documentation",
        )
    ):
        return "external", True
    if lowered in EDITOR_ACTION_CONFIRM_LABELS:
        return "standard", True
    if kind == "menu":
        return "read", False
    return "standard", False


def _build_editor_action_catalog(
    snapshot: dict[str, Any],
) -> tuple[list[dict[str, Any]], dict[str, dict[str, Any]]]:
    """Build a stable catalog of semantic actions exposed by the current editor UI."""
    entries: list[tuple[str, str, dict[str, Any]]] = []
    current_menu: str | None = None
    raw_elements = [
        element
        for element in snapshot.get("elements", [])
        if isinstance(element, dict) and not element.get("offscreen", False)
    ]
    consumed: set[int] = set()

    for index, element in enumerate(raw_elements):
        if index in consumed:
            continue
        label = _editor_control_label(element.get("name"))
        if not label:
            continue
        control_type = _control_type(element)
        class_name = str(element.get("className") or "").casefold()
        ancestor_classes = [
            str(value).casefold()
            for value in (element.get("ancestorClasses") or [])
            if str(value).strip()
        ]
        raw_name = str(element.get("name") or "")
        nested_indicator = "\ue250" in raw_name or "\ue013" in raw_name
        if (
            nested_indicator
            and any("dropdown-menu" in value for value in ancestor_classes)
            and not (_uia_patterns(element) & set(BACKGROUND_UIA_PATTERNS))
        ):
            for lookahead in range(index + 1, min(index + 4, len(raw_elements))):
                if lookahead in consumed:
                    continue
                candidate = raw_elements[lookahead]
                candidate_class = str(candidate.get("className") or "").casefold()
                next_label = ""
                if lookahead + 1 < len(raw_elements):
                    next_label = _editor_control_label(
                        raw_elements[lookahead + 1].get("name")
                    ).casefold()
                if (
                    "filemenunestedindicator" in candidate_class
                    and (_uia_patterns(candidate) & set(BACKGROUND_UIA_PATTERNS))
                    and next_label == label.casefold()
                ):
                    if current_menu is not None:
                        entries.append((f"menu.{current_menu}", label, candidate))
                        consumed.add(lookahead)
                    break
        is_top_menu = (
            control_type == "button"
            and "dropdown-toggle" in class_name
            and (
                any("filemenu" in value for value in ancestor_classes)
                or label.casefold() in EDITOR_ACTION_TOP_MENUS
            )
        )
        if is_top_menu:
            current_menu = label
            entries.append(("menu", label, element))
            continue
        if any("dropdown-menu" in value for value in ancestor_classes):
            if current_menu is not None and control_type in EDITOR_ACTION_CONTROL_TYPES:
                entries.append((f"menu.{current_menu}", label, element))
            continue
        if (
            control_type in EDITOR_ACTION_CONTROL_TYPES
            and "titlebarbtn" not in class_name
            and (_uia_patterns(element) & set(BACKGROUND_UIA_PATTERNS))
        ):
            entries.append(("control", label, element))

    grouped: dict[tuple[str, str, str], list[dict[str, Any]]] = {}
    order: list[tuple[str, str, str]] = []
    for scope, label, element in entries:
        key = (scope, label, "" if scope == "control" else scope)
        if key not in grouped:
            grouped[key] = []
            order.append(key)
        grouped[key].append(element)

    actions: list[dict[str, Any]] = []
    by_id: dict[str, dict[str, Any]] = {}
    used_ids: set[str] = set()

    def make_id(scope: str, label: str, occurrence: int) -> str:
        slug = _editor_action_slug(label)
        if scope == "control":
            base = f"control.{slug}"
        elif scope == "menu":
            base = f"menu.{slug}"
        else:
            base = f"{scope.casefold()}.{slug}"
        if occurrence > 1:
            base = f"{base}-{occurrence}"
        candidate = base
        counter = occurrence
        while candidate in used_ids:
            counter += 1
            candidate = f"{base}-{counter}"
        used_ids.add(candidate)
        return candidate

    for key in order:
        scope, label, menu = key
        candidates = grouped[key]
        actionable = [
            element
            for element in candidates
            if _editor_element_enabled(element)
            and (_uia_patterns(element) & set(BACKGROUND_UIA_PATTERNS))
        ]
        selected = actionable or candidates[:1]
        for occurrence, element in enumerate(selected, start=1):
            patterns = sorted(_uia_patterns(element))
            enabled = _editor_element_enabled(element)
            invokable = enabled and bool(patterns)
            preferred = _preferred_uia_action(element) if invokable else None
            if preferred is None and invokable and "ValuePattern" in patterns:
                preferred = "ValuePattern"
            risk, confirmation_required = _editor_action_risk(label, scope)
            action_id = make_id(scope, label, occurrence)
            kind = "menu" if scope == "menu" else ("menuItem" if scope.startswith("menu.") else "control")
            menu_label = None
            if scope.startswith("menu."):
                menu_label = scope.split(".", 1)[1]
            action = {
                "id": action_id,
                "label": label,
                "kind": kind,
                "menu": menu_label,
                "controlType": str(element.get("controlType") or ""),
                "className": str(element.get("className") or ""),
                "enabled": enabled,
                "invokable": invokable,
                "patterns": patterns,
                "preferredPattern": preferred,
                "acceptsValue": "ValuePattern" in patterns,
                "risk": risk,
                "confirmationRequired": confirmation_required,
            }
            actions.append(action)
            by_id[action_id] = element
    return actions, by_id


def _compact_accessibility_element(element: dict[str, Any]) -> dict[str, Any]:
    return {
        "name": str(element.get("name") or ""),
        "controlType": str(element.get("controlType") or ""),
        "automationId": str(element.get("automationId") or ""),
        "className": str(element.get("className") or ""),
        "patterns": sorted(_uia_patterns(element)),
        "runtimeId": list(element.get("runtimeId") or []),
        "processId": element.get("processId"),
        "enabled": bool(element.get("enabled", False)),
        "offscreen": bool(element.get("offscreen", False)),
        "hasModalAncestor": bool(element.get("hasModalAncestor", False)),
        "ancestorNames": list(element.get("ancestorNames") or []),
    }


def _accessibility_matches(
    snapshot: dict[str, Any],
    names: set[str],
) -> list[dict[str, Any]]:
    normalized = {name.strip().casefold() for name in names}
    return [
        _compact_accessibility_element(element)
        for element in _visible_elements(snapshot)
        if str(element.get("name") or "").strip().casefold() in normalized
    ]


def inspect_editor_accessibility() -> dict[str, Any]:
    """Inspect semantic UIA exposure for the exact attested active-project editor."""
    active, session, verified, state = _require_attested_editor_context(
        function="inspect_editor_accessibility",
        require_foreground=False,
    )
    foreground_before = int(ui._BACKEND.foreground_hwnd() or 0)
    snapshot = _uia_snapshot_for_window(verified, "editor")
    foreground_after = int(ui._BACKEND.foreground_hwnd() or 0)
    if foreground_after != foreground_before:
        raise EditorWorkflowError("read-only accessibility inspection changed foreground ownership")
    expected_main = _active_main_file_path(active)
    visible = _visible_elements(snapshot)
    pattern_counts = {
        pattern: sum(1 for element in visible if pattern in _uia_patterns(element))
        for pattern in BACKGROUND_UIA_PATTERNS
    }
    named_tree = [
        _compact_accessibility_element(element)
        for element in visible
        if str(element.get("name") or "").strip() or _uia_patterns(element)
    ]
    editor_actions, _ = _build_editor_action_catalog(snapshot)
    return {
        "success": True,
        "project": active["name"],
        "mainFilePath": expected_main,
        "actions": editor_actions,
        "actionCount": len(editor_actions),
        "session": {
            "hwnd": int(session["hwnd"]),
            "pid": int(session["pid"]),
            "verifiedAt": session["verifiedAt"],
        },
        "workspace": state,
        "elementCount": len(snapshot.get("elements", [])),
        "visibleElementCount": len(visible),
        "patternCounts": pattern_counts,
        "controls": {
            "addAsset": _accessibility_matches(snapshot, {"+ Add Asset", "Add Asset"}),
            "pointLight": _accessibility_matches(snapshot, {"Point Light", "Point light", "Light"}),
            "layers": _accessibility_matches(snapshot, {"Layers"}),
            "properties": _accessibility_matches(snapshot, {"Properties"}),
            "save": _accessibility_matches(snapshot, {"Save"}),
            "fileMenu": _accessibility_matches(snapshot, {"File"}),
            "projectTitle": _accessibility_matches(
                snapshot,
                {str(active.get("title") or ""), str(active.get("name") or "")},
            ),
            "projectPath": _accessibility_matches(snapshot, {expected_main, str(active.get("projectJson") or "")}),
        },
        "tree": named_tree,
        "foregroundBefore": foreground_before,
        "foregroundAfter": foreground_after,
        "foregroundChanged": False,
        "physicalMouseUsed": False,
        "globalKeyboardUsed": False,
    }


def get_background_editor_capabilities() -> dict[str, Any]:
    """Report live semantic background-editor capabilities without issuing input."""
    try:
        report = inspect_editor_accessibility()
    except (EditorWorkflowError, ui.UIControlError, RuntimeError) as exc:
        return {
            "available": False,
            "background": True,
            "automaticForegroundFallback": False,
            "physicalMouseUsed": False,
            "globalKeyboardUsed": False,
            "reason": str(exc),
            "capabilities": {
                "inspectAccessibility": True,
                "createPointLight": False,
                "save": False,
            },
            "actionCount": 0,
            "actions": [],
        }
    controls = report["controls"]
    actions = report.get("actions", [])
    add_asset = controls["addAsset"]
    save = controls["save"]
    file_menu = controls["fileMenu"]
    semantic_patterns = {"InvokePattern", "SelectionItemPattern", "ExpandCollapsePattern"}

    def actionable(items: list[dict[str, Any]]) -> bool:
        return len(items) == 1 and bool(set(items[0].get("patterns") or []) & semantic_patterns)

    return {
        "available": True,
        "background": True,
        "project": report["project"],
        "mainFilePath": report["mainFilePath"],
        "automaticForegroundFallback": False,
        "physicalMouseUsed": False,
        "globalKeyboardUsed": False,
        "capabilities": {
            "inspectAccessibility": True,
            "openAddAsset": actionable(add_asset),
            "pointLightVisibleNow": actionable(controls["pointLight"]),
            "saveVisibleNow": actionable(save),
            "openFileMenu": actionable(file_menu),
            "createPointLight": actionable(add_asset),
            "save": actionable(save) or actionable(file_menu),
            "invokeSemanticAction": True,
            "setSemanticValue": any(item.get("acceptsValue") for item in actions),
        },
        "actionCount": len(actions),
        "invokableActionCount": sum(1 for item in actions if item.get("invokable")),
        "actions": actions,
        "patternCounts": report["patternCounts"],
        "controls": controls,
    }


def get_editor_action_catalog() -> dict[str, Any]:
    """List every semantic editor action exposed by the attested editor."""
    active, session, verified, state = _require_attested_editor_context(
        function="get_editor_action_catalog",
        require_foreground=False,
    )
    if state.get("state") != "workspace":
        raise EditorWorkflowError("active editor is not in the verified workspace state")
    snapshot = _uia_snapshot_for_window(verified, "editor")
    actions, _ = _build_editor_action_catalog(snapshot)
    version = next(
        (
            str(element.get("name") or "").strip()
            for element in _visible_elements(snapshot)
            if re.fullmatch(r"\d+\.\d+\.\d+", str(element.get("name") or "").strip())
        ),
        None,
    )
    return {
        "success": True,
        "readOnly": True,
        "project": active["name"],
        "mainFilePath": _active_main_file_path(active),
        "editorVersion": version,
        "session": {
            "hwnd": int(session["hwnd"]),
            "pid": int(session["pid"]),
            "verifiedAt": session["verifiedAt"],
        },
        "actionCount": len(actions),
        "actions": actions,
        "background": True,
        "automaticForegroundFallback": False,
        "physicalMouseUsed": False,
        "globalKeyboardUsed": False,
    }


def invoke_editor_action(
    action_id: str,
    value: str | None = None,
    confirm: bool = False,
) -> dict[str, Any]:
    """Invoke one discovered editor action through bounded semantic UI Automation."""
    tool = "invoke_editor_action"
    if not isinstance(action_id, str) or not action_id.strip():
        raise ValueError("action_id must be non-empty")
    action_id = action_id.strip()
    if value is not None:
        if not isinstance(value, str):
            raise ValueError("value must be a string or null")
        if len(value) > 4096 or "\x00" in value:
            raise ValueError("value exceeds the bounded editor input length")
    if not isinstance(confirm, bool):
        raise ValueError("confirm must be a boolean")

    active, session, verified, state = _require_attested_editor_context(
        function=tool,
        require_foreground=False,
    )
    if state.get("state") != "workspace":
        raise EditorWorkflowError("active editor is not in the verified workspace state")
    expected_main = _active_main_file_path(active)
    snapshot = _uia_snapshot_for_window(verified, "editor")
    actions, elements = _build_editor_action_catalog(snapshot)
    action = next((item for item in actions if item["id"] == action_id), None)
    element = elements.get(action_id)
    if action is None or element is None:
        raise EditorWorkflowError(
            f"editor action '{action_id}' is not available in the current editor UI; call get_editor_action_catalog"
        )
    if not action.get("enabled"):
        raise EditorWorkflowError(f"editor action '{action_id}' is disabled in the current editor UI")
    if not action.get("invokable"):
        raise EditorWorkflowError(
            f"editor action '{action_id}' exposes no supported semantic UI Automation action"
        )
    if action.get("confirmationRequired") and not confirm:
        return {
            "success": False,
            "status": "confirmation_required",
            "project": active["name"],
            "action": action,
            "reason": "this editor action can discard, delete, open external content, or change the desktop; pass confirm=true to allow it",
            "confirmationRequired": True,
            "background": True,
            "automaticForegroundFallback": False,
            "physicalMouseUsed": False,
            "globalKeyboardUsed": False,
        }
    if value is not None and "ValuePattern" not in _uia_patterns(element):
        raise EditorWorkflowError(
            f"editor action '{action_id}' does not expose a supported ValuePattern"
        )
    pattern = "ValuePattern" if value is not None else _preferred_uia_action(element)
    if pattern is None and "ValuePattern" in _uia_patterns(element):
        pattern = "ValuePattern"
    if pattern is None:
        raise EditorWorkflowError(
            f"editor action '{action_id}' exposes no supported semantic UI Automation action"
        )

    _, latest_session, verified, _ = _require_attested_editor_context(
        function=tool,
        require_foreground=False,
    )
    if not _same_attested_session(latest_session, session):
        raise EditorWorkflowError("editor session changed before editor action")
    if _normalize_path(_active_main_file_path(active)) != _normalize_path(expected_main):
        raise EditorWorkflowError("active project main file changed before editor action")
    fresh_snapshot = _uia_snapshot_for_window(verified, "editor")
    _, fresh_elements = _build_editor_action_catalog(fresh_snapshot)
    fresh_element = fresh_elements.get(action_id)
    if fresh_element is None or _uia_selector(fresh_element) != _uia_selector(element):
        raise EditorWorkflowError("editor action target changed before invocation")
    if value is not None and "ValuePattern" not in _uia_patterns(fresh_element):
        raise EditorWorkflowError(
            f"editor action '{action_id}' does not expose a supported ValuePattern"
        )
    result = _run_uia_action(
        verified,
        fresh_element,
        pattern,
        value=str(value or ""),
        allow_editor_activation=True,
    )
    time.sleep(TRANSITION_DELAY_SECONDS)
    ui._append_action_log(
        tool=tool,
        title=verified.title,
        success=True,
        verification="attested_editor_semantic_action",
        details={
            "module": "wallpaper_engine.editor_workflow",
            "function": tool,
            "object": active["name"],
            "state": "workspace",
            "failedCondition": None,
            "finalDecision": "invoked_semantic_editor_action",
            "failReason": None,
            "checkNext": "call get_editor_action_catalog or get_workspace to verify the new state",
            "actionId": action_id,
            "actionLabel": action["label"],
            "pattern": pattern,
            "confirmationUsed": bool(confirm),
            "editorHwnd": int(verified.hwnd),
            "editorPid": int(verified.pid),
            "inputBackend": "windows_uia",
        },
    )
    return {
        "success": True,
        "project": active["name"],
        "mainFilePath": expected_main,
        "action": action,
        "pattern": pattern,
        "valueApplied": value is not None,
        "confirmationUsed": bool(confirm),
        "uiResult": result,
        "background": True,
        "automaticForegroundFallback": False,
        "physicalMouseUsed": False,
        "globalKeyboardUsed": False,
        "foregroundChanged": bool(result.get("foregroundChanged")),
    }


def _element_center(element: dict[str, Any], window: dict[str, Any]) -> tuple[int, int] | None:
    if not element.get("enabled", True) or element.get("offscreen", False):
        return None
    try:
        left = float(element.get("left", 0.0))
        top = float(element.get("top", 0.0))
        width = float(element.get("width", 0.0))
        height = float(element.get("height", 0.0))
    except (TypeError, ValueError):
        return None
    if width < 2 or height < 2:
        return None
    x, y = int(left + width / 2), int(top + height / 2)
    if x < 0 or y < 0 or x >= int(window["clientWidth"]) or y >= int(window["clientHeight"]):
        return None
    return x, y


def _control_type(element: dict[str, Any]) -> str:
    return str(element.get("controlType") or "").rsplit(".", 1)[-1].casefold()


def _visible_elements(snapshot: dict[str, Any]) -> list[dict[str, Any]]:
    return [item for item in snapshot.get("elements", []) if isinstance(item, dict) and not item.get("offscreen", False)]


def _recent_project_json_paths(snapshot: dict[str, Any]) -> list[str]:
    """Return visible Open Recent project.json entries in their on-screen order."""
    root = PureWindowsPath(str(core.myprojects_root()))
    root_parts = tuple(part.casefold() for part in root.parts)
    candidates: list[tuple[float, float, str]] = []
    seen: set[str] = set()
    for element in _visible_elements(snapshot):
        center = _element_center(element, snapshot["window"])
        if center is None:
            continue
        text = str(element.get("name") or element.get("value") or "").strip().strip('"')
        if not re.fullmatch(r"[A-Za-z]:[\\/].*project\.json", text, flags=re.IGNORECASE):
            continue
        candidate = PureWindowsPath(os.path.normpath(text))
        parts = tuple(part.casefold() for part in candidate.parts)
        if ".." in candidate.parts or len(parts) != len(root_parts) + 2:
            continue
        if parts[: len(root_parts)] != root_parts or candidate.name.casefold() != "project.json":
            continue
        normalized = _normalize_path(str(candidate))
        if normalized in seen:
            continue
        seen.add(normalized)
        try:
            top = float(element.get("top", 0.0))
            left = float(element.get("left", 0.0))
        except (TypeError, ValueError):
            continue
        candidates.append((top, left, str(candidate)))
    candidates.sort(key=lambda item: (item[0], item[1]))
    return [item[2] for item in candidates]


def _open_recent_target(snapshot: dict[str, Any]) -> tuple[int, int] | None:
    matches: list[tuple[int, int]] = []
    for element in _visible_elements(snapshot):
        text = str(element.get("name") or "").strip()
        if not text.casefold().startswith("open recent"):
            continue
        center = _element_center(element, snapshot["window"])
        if center is not None and center not in matches:
            matches.append(center)
    return matches[0] if len(matches) == 1 else None


def _closed_file_menu_open_recent_hover_target(snapshot: dict[str, Any]) -> tuple[int, int] | None:
    """Derive Open Recent from the freshly measured File button without a second UIA query.

    Wallpaper Engine's shipped File menu has fixed 28px rows in the order New,
    Open, Open Recent. The second UIA process can collapse this Chromium menu,
    so the safe sequence is: measure File while closed, click File, move only to
    this bounded row, then inspect the now-hovered submenu for its exact path.
    """
    matches: list[dict[str, Any]] = []
    for element in _visible_elements(snapshot):
        if str(element.get("name") or "").strip().casefold() != "file":
            continue
        if _control_type(element) != "button":
            continue
        if _element_center(element, snapshot["window"]) is not None:
            matches.append(element)
    if len(matches) != 1:
        return None
    element = matches[0]
    try:
        left = float(element["left"])
        top = float(element["top"])
        width = float(element["width"])
        height = float(element["height"])
    except (KeyError, TypeError, ValueError):
        return None
    # Stay close to the menu's left edge so the pointer cannot cross into a
    # neighboring top-level menu even if the File button width changes.
    x = int(left + min(max(width, 40.0), 80.0))
    y = int(
        top
        + height
        + FILE_MENU_TOP_GAP
        + FILE_MENU_ROW_HEIGHT * FILE_MENU_OPEN_RECENT_INDEX
        + FILE_MENU_ROW_HEIGHT / 2
    )
    try:
        client_width = int(snapshot["window"]["clientWidth"])
        client_height = int(snapshot["window"]["clientHeight"])
    except (KeyError, TypeError, ValueError):
        return None
    if x < 0 or y < 0 or x >= client_width or y >= client_height:
        return None
    return x, y


def _dismiss_unattested_editor_menu() -> None:
    """Close only transient File/Open Recent menus before an attestation exists."""
    for _ in range(2):
        info = _select_role_window("editor")
        if info is None:
            return
        verified = _reverify_role(info, "editor", require_foreground=False)
        focused = _focus_role("editor")
        if not focused.get("foreground"):
            return
        verified = _reverify_role(verified, "editor", require_foreground=True)
        _capture_verified_window(verified, "editor")
        ui._BACKEND.press_key(verified, "escape")
        time.sleep(TRANSITION_DELAY_SECONDS)


def _dismiss_editor_overlay_with_escape(active: dict[str, Any], *, function: str) -> None:
    """Dismiss only a transient editor menu/modal with bounded Escape input."""
    for _ in range(2):
        active_now, _, verified, _ = _require_attested_editor_context(
            function=function,
            require_foreground=False,
            require_workspace_state=False,
        )
        focused = _focus_role("editor")
        if not focused.get("foreground"):
            raise EditorWorkflowError("verified Wallpaper Engine editor window is not foreground")
        verified = _reverify_role(verified, "editor", require_foreground=True)
        _capture_verified_window(verified, "editor")
        ui._BACKEND.press_key(verified, "escape")
        time.sleep(TRANSITION_DELAY_SECONDS)
        if str(active_now["name"]) != str(active["name"]):
            raise EditorWorkflowError("active project changed while dismissing editor overlay")
    _, _, _, state = _require_attested_editor_context(
        function=function,
        require_foreground=False,
    )
    if state.get("state") != "workspace":
        raise EditorWorkflowError("editor did not return to a verified workspace after menu cleanup")


def _reattest_open_workspace_from_recent(active: dict[str, Any]) -> dict[str, Any]:
    """Re-attest an already-open workspace from Wallpaper Engine's in-memory recent list."""
    info = _select_role_window("editor")
    if info is None:
        raise EditorWorkflowError("verified Wallpaper Engine editor window not found")
    verified = _reverify_role(info, "editor", require_foreground=False)
    snapshot = _uia_snapshot_for_window(verified, "editor")
    state = _semantic_state(snapshot, active)
    if state.get("state") != "workspace" or not state.get("titleVisible"):
        raise EditorWorkflowError("existing editor workspace does not match the active project title/workspace")

    recent_snapshot = snapshot
    recent_paths: list[str] = []
    used_semantic_file_action = False
    semantic_file_anchor: tuple[int, int] | None = None
    for attempt in range(OPEN_RECENT_OBSERVATION_ATTEMPTS):
        current_snapshot = snapshot if attempt == 0 else recent_snapshot
        info = _select_role_window("editor")
        if info is None:
            raise EditorWorkflowError("verified editor disappeared while reading Open Recent")
        verified = _reverify_role(info, "editor", require_foreground=False)
        open_recent = _open_recent_target(current_snapshot)
        if open_recent is not None:
            hover_target = open_recent
        else:
            file_target = _unique_named_target(
                current_snapshot,
                name="File",
                control_types={"button"},
            )
            hover_target = _closed_file_menu_open_recent_hover_target(current_snapshot)
            if hover_target is None:
                raise EditorWorkflowError(
                    "File menu is not uniquely available for exact-project re-verification"
                )
            file_semantic = _unique_semantic_uia_element(
                current_snapshot,
                names={"File"},
                control_types={"button", "hyperlink", "listitem", "menuitem"},
                require_patterns={
                    "ExpandCollapsePattern",
                    "InvokePattern",
                    "SelectionItemPattern",
                },
            )
            file_action = (
                _preferred_uia_action(
                    file_semantic,
                    ("ExpandCollapsePattern", "InvokePattern", "SelectionItemPattern"),
                )
                if file_semantic is not None
                else None
            )
            if file_semantic is not None and file_action is not None:
                # UIA expansion can activate this verified editor when Windows
                # denies direct foreground focus, without mouse or key input.
                _run_uia_action(
                    verified,
                    file_semantic,
                    file_action,
                    allow_editor_activation=True,
                )
                used_semantic_file_action = True
                semantic_file_anchor = file_target or _element_center(
                    file_semantic,
                    current_snapshot["window"],
                )
                time.sleep(TRANSITION_DELAY_SECONDS)
            elif file_target is not None:
                _click_with_capture(
                    "editor",
                    file_target,
                    action_name="File menu for project re-verification",
                    actions=[],
                )
            else:
                raise EditorWorkflowError(
                    "File menu is not uniquely available for exact-project re-verification"
                )

        info = _select_role_window("editor")
        if info is None:
            raise EditorWorkflowError("verified editor disappeared while reading Open Recent")
        verified = _reverify_role(info, "editor", require_foreground=False)
        _capture_verified_window(verified, "editor")
        _focus_role("editor")
        if used_semantic_file_action and semantic_file_anchor is not None:
            # A UIA-expanded menu can appear under a stationary pointer inside
            # Open Recent. Leave the row, then enter it so Chromium opens the submenu.
            _hover_role("editor", semantic_file_anchor[0], semantic_file_anchor[1])
            time.sleep(0.10)
        _hover_role("editor", hover_target[0], hover_target[1])
        time.sleep(TRANSITION_DELAY_SECONDS)
        info = _select_role_window("editor")
        if info is None:
            raise EditorWorkflowError("verified editor disappeared while reading Open Recent")
        verified = _reverify_role(info, "editor", require_foreground=False)
        recent_snapshot = _uia_snapshot_for_window(verified, "editor")
        recent_paths = _recent_project_json_paths(recent_snapshot)
        if recent_paths:
            break
    expected_project_json = _normalize_path(str(active["projectJson"]))
    if not recent_paths:
        try:
            _dismiss_unattested_editor_menu()
        except Exception:
            pass
        _warn_fail_closed(
            active,
            function="_reattest_open_workspace_from_recent",
            state="workspace_open_recent",
            failed_condition="exact_project_path_missing",
            reason="Open Recent did not expose a verified project path",
            check_next="inspect the verified editor workspace and recent-project list",
        )
        raise EditorWorkflowError("Open Recent did not expose a verified project path")
    if _normalize_path(recent_paths[0]) != expected_project_json:
        try:
            _dismiss_unattested_editor_menu()
        except Exception:
            pass
        _warn_fail_closed(
            active,
            function="_reattest_open_workspace_from_recent",
            state="workspace_open_recent",
            failed_condition="exact_project_path_mismatch",
            reason="first recent project does not match the selected active project",
            check_next="select the intended project explicitly or close the unrelated editor workspace",
        )
        raise EditorWorkflowError(
            "existing editor workspace exact project is ambiguous or does not match the active project"
        )

    matched_main = _active_main_file_path(active)
    attestation = _record_editor_session(active, matched_main)
    if used_semantic_file_action:
        info = _select_role_window("editor")
        if info is not None:
            verified = _reverify_role(info, "editor", require_foreground=False)
            file_semantic = _unique_semantic_uia_element(
                recent_snapshot,
                names={"File"},
                control_types={"button", "hyperlink", "listitem", "menuitem"},
                require_patterns={"ExpandCollapsePattern"},
            )
            if file_semantic is not None:
                _run_uia_action(
                    verified,
                    file_semantic,
                    "ExpandCollapsePattern",
                    value="collapse",
                    allow_editor_activation=True,
                    allow_owned_editor_foreground=True,
                )
                time.sleep(TRANSITION_DELAY_SECONDS)
    _dismiss_editor_overlay_with_escape(active, function="ensure_project_editor")
    return {
        "attested": True,
        "projectJsonEvidence": recent_paths[0],
        "mainFilePath": matched_main,
        "hwnd": attestation["hwnd"],
        "pid": attestation["pid"],
    }


def _grid_project_cards(elements: list[dict[str, Any]], window: dict[str, Any]) -> list[dict[str, Any]]:
    """Derive clickable project cards from the 2.9.50 thumbnail grid title texts."""
    grid = next(
        (
            element
            for element in elements
            if "wallpaperthumbnailgrid" in str(element.get("className") or "").casefold()
            and _element_center(element, window) is not None
        ),
        None,
    )
    if grid is None:
        return []
    try:
        grid_left = float(grid.get("left", 0.0))
        grid_top = float(grid.get("top", 0.0))
        grid_right = grid_left + float(grid.get("width", 0.0))
        grid_bottom = grid_top + float(grid.get("height", 0.0))
    except (TypeError, ValueError):
        return []
    cards: list[dict[str, Any]] = []
    for element in elements:
        if _control_type(element) != "text":
            continue
        text = str(element.get("name") or "").strip()
        center = _element_center(element, window)
        if not text or center is None:
            continue
        if not (grid_left <= center[0] <= grid_right and grid_top <= center[1] <= grid_bottom):
            continue
        cards.append({"id": f"grid-{len(cards)}", "center": center, "texts": [text]})
        if len(cards) > MAX_PROJECT_CARDS:
            raise EditorWorkflowError("editor project picker exceeded the bounded project-card limit")
    return cards


def _visible_footer_project_paths(snapshot: dict[str, Any]) -> list[str]:
    """Return visible footer file paths confined to one project below myprojects."""
    window = snapshot["window"]
    try:
        client_height = float(window["clientHeight"])
    except (KeyError, TypeError, ValueError):
        return []
    root = PureWindowsPath(str(core.myprojects_root()))
    root_parts = tuple(part.casefold() for part in root.parts)
    results: list[str] = []
    for element in _visible_elements(snapshot):
        if _element_center(element, window) is None:
            continue
        class_name = str(element.get("className") or "").casefold()
        try:
            top = float(element.get("top", 0.0))
        except (TypeError, ValueError):
            continue
        # The shipped editor-open modal renders currentSelection.file in the
        # footer. Chromium does not consistently expose the DOM class through
        # UIA, so use footer geometry as the fallback semantic anchor.
        if "ellipsis" not in class_name and top < client_height * 0.65:
            continue
        for key in ("name", "value"):
            text = str(element.get(key) or "").strip().strip('"')
            if not re.match(r"^[A-Za-z]:[\\/]", text):
                continue
            candidate = PureWindowsPath(os.path.normpath(text))
            parts = tuple(part.casefold() for part in candidate.parts)
            if ".." in candidate.parts or len(parts) < len(root_parts) + 2:
                continue
            if parts[: len(root_parts)] != root_parts:
                continue
            if text not in results:
                results.append(text)
    return results


def _unique_named_target(
    snapshot: dict[str, Any],
    *,
    name: str,
    control_types: set[str] | None = None,
) -> tuple[int, int] | None:
    matches: list[tuple[int, int]] = []
    for element in _visible_elements(snapshot):
        if str(element.get("name") or "").strip().casefold() != name.casefold():
            continue
        if control_types and _control_type(element) not in control_types:
            continue
        center = _element_center(element, snapshot["window"])
        if center is not None and center not in matches:
            matches.append(center)
    return matches[0] if len(matches) == 1 else None


def _normalize_path(value: str) -> str:
    return os.path.normcase(os.path.normpath(value.strip().strip('"')))


def _active_main_file_path(active: dict[str, Any]) -> str:
    verified = str(active.get("mainFilePath") or "").strip()
    if verified:
        return verified
    project_path = str(active.get("path") or "").strip()
    main_file = str(active.get("mainFile") or "").strip()
    relative = PureWindowsPath(main_file)
    if not project_path or not main_file or relative.is_absolute() or ".." in relative.parts:
        raise EditorWorkflowError("active project main file is missing or unsafe")
    return str(PureWindowsPath(project_path) / relative)


def _semantic_state(snapshot: dict[str, Any], active: dict[str, Any]) -> dict[str, Any]:
    elements = _visible_elements(snapshot)
    window = snapshot["window"]
    search = [e for e in elements if str(e.get("automationId") or "") == "WallpaperSearchFilter"]
    open_header = any(str(e.get("name") or "").strip().casefold() == "open wallpaper" for e in elements)
    if len(search) == 1 and open_header:
        cards: list[dict[str, Any]] = []
        card_elements = [e for e in elements if re.fullmatch(r"wpimg\d+", str(e.get("automationId") or ""))]
        if len(card_elements) > MAX_PROJECT_CARDS:
            raise EditorWorkflowError("editor project picker exceeded the bounded project-card limit")
        for card in card_elements:
            card_id = str(card.get("automationId"))
            center = _element_center(card, window)
            if center is None:
                continue
            titles = []
            for child in elements:
                if str(child.get("cardId") or "") != card_id:
                    continue
                text = str(child.get("name") or "").strip()
                if text and text not in titles:
                    titles.append(text)
            cards.append({"id": card_id, "center": center, "texts": titles})
        if not cards:
            cards = _grid_project_cards(elements, window)
        paths = _visible_footer_project_paths(snapshot)
        ok = _unique_named_target(snapshot, name="OK", control_types={"button", "hyperlink"})
        cancel = _unique_named_target(snapshot, name="Cancel", control_types={"button", "hyperlink"})
        return {
            "state": "project_picker",
            "searchValue": str(search[0].get("value") or ""),
            "cards": cards,
            "visiblePaths": paths,
            "ok": ok,
            "cancel": cancel,
        }

    view_all = _unique_named_target(snapshot, name="View all Projects", control_types={"button", "hyperlink"})
    create = any(
        "create wallpaper" in str(e.get("name") or "").strip().casefold()
        or "editorwelcomewallpapernewbtn" in str(e.get("className") or "").casefold()
        for e in elements
    )
    welcome_title = any(str(e.get("name") or "").strip().casefold() == "welcome" for e in elements)
    if view_all is not None and (create or welcome_title):
        return {"state": "welcome", "viewAll": view_all}

    classes = [str(e.get("className") or "").casefold() for e in elements]
    viewport_visible = any(
        "editorlayoutpreview" in value
        or "previewcontainer" in value
        or "wpeuipreview" in value
        for value in classes
    )
    hierarchy_visible = any(
        "editorscenegraphrootcontainer" in value or "editortreeviewscenegraphbtn" in value
        for value in classes
    )
    properties_visible = any("editorpropertypaneroot" in value for value in classes)
    preview_label_visible = False

    try:
        client_width = float(window["clientWidth"])
        client_height = float(window["clientHeight"])
    except (KeyError, TypeError, ValueError):
        client_width = 0.0
        client_height = 0.0

    if client_width > 0 and client_height > 0:
        for element in elements:
            center = _element_center(element, window)
            if center is None:
                continue
            class_name = str(element.get("className") or "").casefold()
            automation_id = str(element.get("automationId") or "")
            name = str(element.get("name") or "").strip().casefold()
            try:
                width = float(element.get("width", 0.0))
                height = float(element.get("height", 0.0))
            except (TypeError, ValueError):
                width = height = 0.0

            if (
                automation_id == "previewPlugin" or "previewembed" in class_name
            ) and width >= client_width * 0.25 and height >= client_height * 0.25:
                viewport_visible = True
            if name == "layers" and center[0] <= client_width * 0.25 and center[1] <= client_height * 0.20:
                hierarchy_visible = True
            if name == "properties" and center[0] >= client_width * 0.70 and center[1] <= client_height * 0.20:
                properties_visible = True
            if name == "imported files" and center[0] <= client_width * 0.25 and center[1] <= client_height * 0.20:
                hierarchy_visible = True
            if name == "preview" and center[1] <= client_height * 0.20:
                preview_label_visible = True

    new_web_editor_layout = viewport_visible and hierarchy_visible and preview_label_visible and not properties_visible
    if viewport_visible and hierarchy_visible and (properties_visible or new_web_editor_layout):
        title = str(window.get("title") or "")
        active_title = str(active.get("title") or "").strip()
        title_visible = bool(active_title) and active_title.casefold() in title.casefold()
        if active_title and not title_visible:
            title_prefix = active_title.casefold() + " -"
            for element in elements:
                center = _element_center(element, window)
                if center is None:
                    continue
                try:
                    top = float(element.get("top", 0.0))
                except (TypeError, ValueError):
                    continue
                text = str(element.get("name") or "").strip().casefold()
                if top <= 28.0 and (text == active_title.casefold() or text.startswith(title_prefix)):
                    title_visible = True
                    break
        result = {
            "state": "workspace",
            "viewportVisible": True,
            "hierarchyVisible": True,
            "propertiesVisible": bool(properties_visible),
            "titleVisible": title_visible,
            "windowTitle": title,
        }
        if new_web_editor_layout:
            result["webEditorLayout"] = True
        return result

    return {"state": "unknown"}


def _wait_for_library_target() -> tuple[int, int]:
    """Poll fresh verified browser captures until the editor button is stable."""
    last_target: tuple[int, int] | None = None
    stable_count = 0
    last_reason = "Wallpaper Editor target not recognized"
    for attempt in range(OBSERVATION_ATTEMPTS):
        capture = _capture_role("browser")
        target = _browser_editor_target()
        if target is None:
            try:
                target = _library_target(capture["png"])
            except EditorWorkflowError as exc:
                target = None
                last_reason = str(exc)
        if target is not None:
            if target == last_target:
                stable_count += 1
            else:
                last_target = target
                stable_count = 1
            if stable_count >= 2:
                return target
        else:
            last_target = None
            stable_count = 0
        if attempt + 1 < OBSERVATION_ATTEMPTS:
            time.sleep(TRANSITION_DELAY_SECONDS)
    raise EditorWorkflowError(
        "browser remained ambiguous after bounded capture polling; " + last_reason
    )


def _wait_for_editor_window() -> dict[str, Any]:
    for attempt in range(WINDOW_DISCOVERY_ATTEMPTS):
        window = _get_role_window("editor")
        if window.get("found"):
            return window
        if attempt + 1 < WINDOW_DISCOVERY_ATTEMPTS:
            time.sleep(TRANSITION_DELAY_SECONDS)
    raise EditorWorkflowError("verified Wallpaper Engine editor-role WPEUI did not appear after bounded polling")


def _capture_semantic_state(active: dict[str, Any]) -> tuple[dict[str, Any], dict[str, Any]]:
    capture = _capture_role("editor")
    snapshot = _uia_snapshot("editor")
    state = _semantic_state(snapshot, active)
    if state["state"] == "unknown":
        view_all = _welcome_target_from_png(capture["png"])
        if view_all is not None:
            state = {
                "state": "welcome",
                "viewAll": view_all,
                "evidence": "fresh_capture_verified_welcome_button_pair",
            }
    return capture, state


def _wait_for_editor_state(
    active: dict[str, Any],
    allowed: set[str],
    *,
    transient: set[str] | None = None,
) -> tuple[dict[str, Any], dict[str, Any]]:
    last = "unknown"
    tolerated = transient or set()
    for attempt in range(OBSERVATION_ATTEMPTS):
        capture, state = _capture_semantic_state(active)
        last = state["state"]
        if last in allowed:
            return capture, state
        if last != "unknown" and last not in tolerated:
            raise EditorWorkflowError(f"unexpected Wallpaper Editor state while waiting: {last}")
        if attempt + 1 < OBSERVATION_ATTEMPTS:
            time.sleep(TRANSITION_DELAY_SECONDS)
    _warn_fail_closed(
        active,
        function="_wait_for_editor_state",
        state=last,
        failed_condition="bounded_state_observation",
        reason=f"last_state={last}",
        check_next="capture the verified editor and inspect current UIA workspace semantics",
    )
    raise EditorWorkflowError(f"Wallpaper Editor remained ambiguous after bounded observation; last_state={last}")


def _click_with_capture(
    role: str,
    target: tuple[int, int],
    *,
    action_name: str,
    actions: list[dict[str, Any]],
) -> None:
    _capture_role(role)
    focused = _focus_role(role)
    if not focused.get("foreground"):
        raise EditorWorkflowError(f"verified Wallpaper Engine {role} window is not foreground")
    _click_role(role, target[0], target[1])
    actions.append({"action": "click", "target": action_name, "x": target[0], "y": target[1], "role": role})
    time.sleep(TRANSITION_DELAY_SECONDS)


def _click_verified_project_ok(
    active: dict[str, Any],
    expected_path: str,
    actions: list[dict[str, Any]],
) -> str:
    """Re-capture and re-verify the selected main file immediately before OK."""
    _capture_role("editor")
    snapshot = _uia_snapshot("editor")
    state = _semantic_state(snapshot, active)
    if state.get("state") != "project_picker":
        _warn_fail_closed(
            active,
            function="_click_verified_project_ok",
            state=str(state.get("state") or "unknown"),
            failed_condition="project_picker_changed_before_open",
            reason="fresh pre-click UI state is no longer project_picker",
            check_next="reopen the project picker and reselect the active project",
        )
        raise EditorWorkflowError("project picker changed before the verified Open action")
    visible_paths = [value for value in state.get("visiblePaths", []) if isinstance(value, str)]
    expected = _normalize_path(expected_path)
    matched = next((value for value in visible_paths if _normalize_path(value) == expected), None)
    if matched is None:
        _warn_fail_closed(
            active,
            function="_click_verified_project_ok",
            state="project_picker",
            failed_condition="selected_main_file_changed",
            reason="fresh footer path no longer matches the active project's declared main file",
            check_next="inspect the selected card footer before retrying Open",
        )
        raise EditorWorkflowError("selected project main-file path changed before the verified Open action")
    ok = state.get("ok")
    if not isinstance(ok, tuple):
        raise EditorWorkflowError("active project path matched, but OK is not uniquely available")
    focused = _focus_role("editor")
    if not focused.get("foreground"):
        raise EditorWorkflowError("verified Wallpaper Engine editor window is not foreground")
    _click_role("editor", ok[0], ok[1])
    actions.append({"action": "click", "target": "Open verified active project", "x": ok[0], "y": ok[1], "role": "editor"})
    time.sleep(TRANSITION_DELAY_SECONDS)
    return matched


def _open_project_from_picker(
    active: dict[str, Any],
    state: dict[str, Any],
    actions: list[dict[str, Any]],
) -> str:
    if state.get("searchValue"):
        cancel = state.get("cancel")
        if not isinstance(cancel, tuple):
            raise EditorWorkflowError("project picker search is non-empty and Cancel is not uniquely available")
        _click_with_capture("editor", cancel, action_name="Cancel filtered project picker", actions=actions)
        _, welcome = _wait_for_editor_state(active, {"welcome"}, transient={"project_picker"})
        view_all = welcome.get("viewAll")
        if not isinstance(view_all, tuple):
            raise EditorWorkflowError("View all Projects is not uniquely available after clearing picker state")
        _click_with_capture("editor", view_all, action_name="View all Projects", actions=actions)
        _, state = _wait_for_editor_state(active, {"project_picker"}, transient={"welcome"})
        if state.get("searchValue"):
            raise EditorWorkflowError("project picker search filter did not reset after reopen")

    active_title = str(active.get("title") or "").strip().casefold()
    if not active_title:
        raise EditorWorkflowError("active project title is missing; visible project-card matching is unsafe")
    candidates = []
    for card in state.get("cards", []):
        texts = [str(value).strip().casefold() for value in card.get("texts", [])]
        if active_title in texts:
            candidates.append(card)
    if not candidates:
        raise EditorWorkflowError("no visible project card matches the active project title")

    expected_path = _active_main_file_path(active)
    expected = _normalize_path(expected_path)
    matched_card: dict[str, Any] | None = None
    matched_path = ""
    latest_state = state
    for card in candidates:
        center = card.get("center")
        if not isinstance(center, tuple):
            continue
        _click_with_capture(
            "editor",
            center,
            action_name=f"project candidate {card.get('id', 'unknown')}",
            actions=actions,
        )
        _, latest_state = _wait_for_editor_state(active, {"project_picker"})
        visible_paths = latest_state.get("visiblePaths", [])
        normalized = [_normalize_path(value) for value in visible_paths if isinstance(value, str)]
        if expected in normalized:
            matched_card = card
            matched_path = next(value for value in visible_paths if _normalize_path(value) == expected)
            break

    if matched_card is None:
        raise EditorWorkflowError(
            "duplicate-title candidates were inspected but none visibly exposed the active project's exact main-file path"
        )
    return _click_verified_project_ok(active, expected_path, actions)


def _open_active_project_with_driver_for_tests(
    driver: Any,
    active: dict[str, Any],
    states: list[dict[str, Any]],
) -> dict[str, Any]:
    """Pure bounded state-machine hook used by mocked tests."""
    if not driver.automation_enabled():
        raise ui.AutomationDisabledError("UI automation is disabled")
    actions: list[dict[str, Any]] = []
    for state in states:
        kind = state["state"]
        if kind == "workspace":
            if not state.get("activeProjectVisible"):
                raise EditorWorkflowError("editor workspace is visible but active project is not verified")
            return {"opened": True, "uiActions": actions, "saved": False, "sceneModified": False}
        if kind == "library":
            target = state.get("target")
            if not isinstance(target, tuple):
                raise EditorWorkflowError("Wallpaper Editor target is ambiguous")
            driver.capture("browser")
            driver.focus("browser")
            driver.click("browser", *target)
            actions.append({"action": "click", "target": "Wallpaper Editor"})
        elif kind == "welcome":
            target = state.get("target")
            if not isinstance(target, tuple):
                raise EditorWorkflowError("View all Projects target is ambiguous")
            driver.capture("editor")
            driver.focus("editor")
            driver.click("editor", *target)
            actions.append({"action": "click", "target": "View all Projects"})
        elif kind == "project_candidate":
            target = state.get("target")
            if not isinstance(target, tuple):
                raise EditorWorkflowError("project candidate target is ambiguous")
            driver.capture("editor")
            driver.focus("editor")
            driver.click("editor", *target)
            actions.append({"action": "click", "target": "project candidate"})
        elif kind == "open_verified":
            if _normalize_path(str(state.get("visiblePath", ""))) != _normalize_path(_active_main_file_path(active)):
                raise EditorWorkflowError("visible project path does not match the active project")
            target = state.get("target")
            if not isinstance(target, tuple):
                raise EditorWorkflowError("OK target is ambiguous")
            driver.capture("editor")
            driver.focus("editor")
            driver.click("editor", *target)
            actions.append({"action": "click", "target": "Open verified active project"})
        else:
            raise EditorWorkflowError(f"ambiguous or unsupported Wallpaper Engine UI state: {kind}")
    raise EditorWorkflowError("mocked navigation ended before a verified workspace")


def _require_attested_editor_context(
    *,
    function: str,
    require_foreground: bool,
    require_workspace_state: bool = True,
) -> tuple[dict[str, Any], dict[str, Any], ui.EditorWindow, dict[str, Any]]:
    """Revalidate only the recorded active-project HWND/PID; never enumerate WPEUI targets."""
    active = _active_descriptor()
    session = _session_snapshot()
    if session is None:
        raise EditorWorkflowError("active editor session is not attested")

    expected_main = _active_main_file_path(active)
    active_changed = (
        str(session.get("project") or "") != str(active["name"])
        or _normalize_path(str(session.get("projectPath") or "")) != _normalize_path(str(active["path"]))
        or _normalize_path(str(session.get("mainFilePath") or "")) != _normalize_path(expected_main)
    )
    if active_changed:
        reason = "active project changed after the editor session was attested"
        _invalidate_editor_session(
            active,
            function=function,
            failed_condition="active_project_changed",
            reason=reason,
            check_next="open the newly selected active project through open_active_project_in_editor",
        )
        raise EditorWorkflowError(reason)

    try:
        hwnd = int(session["hwnd"])
        pid = int(session["pid"])
        process_name = str(session["processName"])
        executable = str(session["executable"])
    except (KeyError, TypeError, ValueError) as exc:
        reason = "attested editor session identity is incomplete"
        _invalidate_editor_session(
            active,
            function=function,
            failed_condition="session_identity_incomplete",
            reason=reason,
            check_next="reopen the active project to create a fresh editor attestation",
        )
        raise EditorWorkflowError(reason) from exc

    info = ui._BACKEND.describe_allowed_window(hwnd)
    if info is None:
        reason = "attested editor HWND is no longer a verified Wallpaper Engine window"
        _invalidate_editor_session(
            active,
            function=function,
            failed_condition="attested_hwnd_missing",
            reason=reason,
            check_next="reopen the active project to create a fresh editor attestation",
        )
        raise EditorWorkflowError(reason)
    if (
        int(info.hwnd) != hwnd
        or int(info.pid) != pid
        or info.process_name.casefold() != process_name.casefold()
        or os.path.normcase(info.executable) != os.path.normcase(executable)
    ):
        reason = "attested editor HWND/PID/process identity changed"
        _invalidate_editor_session(
            active,
            function=function,
            failed_condition="editor_identity_changed",
            reason=reason,
            check_next="reopen the active project to create a fresh editor attestation",
        )
        raise EditorWorkflowError(reason)

    try:
        verified = _reverify_role(info, "editor", require_foreground=False)
        state: dict[str, Any] = {}
        if require_workspace_state:
            snapshot = _uia_snapshot_for_window(verified, "editor")
            state = _semantic_state(snapshot, active)
            if state.get("state") != "workspace" or not state.get("titleVisible"):
                raise EditorWorkflowError("attested editor no longer shows the verified active-project workspace")
        latest = _session_snapshot()
        if latest is None or any(
            str(latest.get(key)) != str(session.get(key))
            for key in (
                "hwnd",
                "pid",
                "processName",
                "executable",
                "project",
                "projectPath",
                "mainFilePath",
                "visibleSelectedPath",
                "verifiedAt",
            )
        ):
            raise EditorWorkflowError("editor session changed during attestation revalidation")
        verified = _reverify_role(verified, "editor", require_foreground=False)
    except (ui.UIControlError, EditorWorkflowError, KeyError, TypeError, ValueError) as exc:
        reason = str(exc)
        _invalidate_editor_session(
            active,
            function=function,
            failed_condition="editor_session_reverification",
            reason=reason,
            check_next="reopen the active project through open_active_project_in_editor",
        )
        raise EditorWorkflowError(reason) from exc

    if require_foreground and int(ui._BACKEND.foreground_hwnd() or 0) != int(verified.hwnd):
        ui._append_action_log(
            tool=function,
            title=verified.title,
            success=False,
            verification="manual_focus_required",
            details={
                "module": "wallpaper_engine.editor_workflow",
                "function": function,
                "object": active["name"],
                "state": "attested_workspace_not_foreground",
                "failedCondition": "foreground_ownership",
                "finalDecision": "manual_focus_required",
                "failReason": "manual_focus_required",
                "checkNext": "manually click the already-open attested editor window once, then retry",
                "editorHwnd": int(verified.hwnd),
                "editorPid": int(verified.pid),
            },
        )
        raise EditorWorkflowError("manual_focus_required")

    return active, session, verified, state


def get_active_editor_window() -> dict[str, Any]:
    """Return the exact attested active-project editor without WPEUI rediscovery."""
    active, session, verified, state = _require_attested_editor_context(
        function="get_active_editor_window",
        require_foreground=False,
    )
    return {
        **verified.public(),
        "pid": int(verified.pid),
        "attested": True,
        "project": active["name"],
        "projectPath": str(active["path"]),
        "mainFilePath": _active_main_file_path(active),
        "visibleSelectedPath": str(session["visibleSelectedPath"]),
        "viewportVisible": bool(state.get("viewportVisible")),
        "hierarchyVisible": bool(state.get("hierarchyVisible")),
        "propertiesVisible": bool(state.get("propertiesVisible")),
        "webEditorLayout": bool(state.get("webEditorLayout")),
        "verifiedAt": session.get("verifiedAt"),
    }


def inspect_active_editor_session() -> dict[str, Any]:
    """Read-only verification of the exact editor session attested by this MCP process."""
    active = _active_descriptor()
    if _session_snapshot() is None:
        return {
            "attested": False,
            "project": active["name"],
            "reason": "no editor session has been attested by open_active_project_in_editor in this MCP process",
        }
    try:
        return get_active_editor_window()
    except (ui.UIControlError, EditorWorkflowError, KeyError, TypeError, ValueError) as exc:
        return {
            "attested": False,
            "project": active["name"],
            "reason": str(exc),
        }


def capture_active_project_editor() -> dict[str, Any]:
    """Capture only the exact attested active-project editor HWND."""
    active, session, verified, _ = _require_attested_editor_context(
        function="capture_active_project_editor",
        require_foreground=False,
    )
    capture = _capture_verified_window(verified, "editor")
    # Revalidate the complete project/window/workspace attestation after capture
    # so a replacement race cannot return an image from a stale session.
    _, _, post_verified, _ = _require_attested_editor_context(
        function="capture_active_project_editor",
        require_foreground=False,
    )
    if int(capture["hwnd"]) != int(post_verified.hwnd):
        _invalidate_editor_session(
            active,
            function="capture_active_project_editor",
            failed_condition="capture_race",
            reason="editor session changed during active-project capture",
            check_next="reopen the active project to create a fresh editor attestation",
        )
        raise EditorWorkflowError("editor session changed during active-project capture")
    ui._append_action_log(
        tool="capture_active_project_editor",
        title=str(capture.get("title") or ""),
        success=True,
        verification="attested_active_project_capture",
        details={
            "module": "wallpaper_engine.editor_workflow",
            "function": "capture_active_project_editor",
            "object": session["project"],
            "state": "workspace",
            "failedCondition": None,
            "finalDecision": "capture_verified_active_project",
            "failReason": None,
            "checkNext": "inspect the returned editor capture before any UI input",
            "editorHwnd": int(post_verified.hwnd),
            "editorPid": int(post_verified.pid),
        },
    )
    return {
        "png": capture["png"],
        "project": session["project"],
        "clientWidth": capture["clientWidth"],
        "clientHeight": capture["clientHeight"],
        "title": capture["title"],
    }


def _active_project_mouse_input(
    x: int,
    y: int,
    button: str,
    *,
    double: bool,
) -> dict[str, Any]:
    tool = "double_click_active_project_editor" if double else "click_active_project_editor"
    ui._require_automation(tool)
    normalized_button = str(button).strip().casefold()
    if normalized_button not in ui.ALLOWED_MOUSE_BUTTONS:
        raise ValueError("button must be one of: left, right, middle")

    active, _, verified, _ = _require_attested_editor_context(
        function=tool,
        require_foreground=True,
    )
    coords = ui._require_coordinates(verified, x, y)
    # Full session/workspace revalidation is deliberately the final targeting
    # step before input. No focus method is called here.
    active, _, verified, _ = _require_attested_editor_context(
        function=tool,
        require_foreground=True,
    )
    coords = ui._require_coordinates(verified, coords[0], coords[1])
    try:
        ui._BACKEND.click(verified, coords[0], coords[1], normalized_button, double=double)
        _require_attested_editor_context(function=tool, require_foreground=False)
        ui._append_action_log(
            tool=tool,
            title=verified.title,
            coordinates=coords,
            success=True,
            verification="attested_project_workspace_foreground_and_bounds_verified",
            details={
                "button": normalized_button,
                "project": active["name"],
                "editorHwnd": int(verified.hwnd),
                "editorPid": int(verified.pid),
            },
        )
        return {
            "success": True,
            "project": active["name"],
            "x": coords[0],
            "y": coords[1],
            "button": normalized_button,
            "double": double,
        }
    except Exception as exc:
        ui._append_action_log(
            tool=tool,
            title=verified.title,
            coordinates=coords,
            success=False,
            verification="input_rejected",
            details={"reason": str(exc), "project": active["name"]},
        )
        raise


def click_active_project_editor(x: int, y: int, button: str = "left") -> dict[str, Any]:
    return _active_project_mouse_input(x, y, button, double=False)


def double_click_active_project_editor(x: int, y: int, button: str = "left") -> dict[str, Any]:
    return _active_project_mouse_input(x, y, button, double=True)


def press_active_project_editor_key(key: str) -> dict[str, Any]:
    tool = "press_active_project_editor_key"
    ui._require_automation(tool)
    normalized = str(key).strip().casefold()
    if normalized not in ui.ALLOWED_KEYS:
        raise ValueError("key is not in the Wallpaper Engine editor key allowlist")
    active, _, verified, _ = _require_attested_editor_context(
        function=tool,
        require_foreground=True,
    )
    try:
        ui._BACKEND.press_key(verified, normalized)
        _require_attested_editor_context(function=tool, require_foreground=False)
        ui._append_action_log(
            tool=tool,
            title=verified.title,
            success=True,
            verification="attested_project_workspace_foreground_and_key_allowlist_verified",
            details={
                "key": normalized,
                "project": active["name"],
                "editorHwnd": int(verified.hwnd),
                "editorPid": int(verified.pid),
            },
        )
        return {"success": True, "project": active["name"], "key": normalized}
    except Exception as exc:
        ui._append_action_log(
            tool=tool,
            title=verified.title,
            success=False,
            verification="input_rejected",
            details={"reason": str(exc), "key": normalized, "project": active["name"]},
        )
        raise


def hotkey_active_project_editor(hotkey: str) -> dict[str, Any]:
    tool = "hotkey_active_project_editor"
    ui._require_automation(tool)
    normalized = ui._normalize_hotkey(hotkey)
    keys = ui.ALLOWED_HOTKEYS.get(normalized)
    if keys is None:
        raise ValueError("hotkey is not in the Wallpaper Engine editor hotkey allowlist")
    active, _, verified, _ = _require_attested_editor_context(
        function=tool,
        require_foreground=True,
    )
    try:
        ui._BACKEND.hotkey(verified, keys)
        _require_attested_editor_context(function=tool, require_foreground=False)
        ui._append_action_log(
            tool=tool,
            title=verified.title,
            success=True,
            verification="attested_project_workspace_foreground_and_hotkey_allowlist_verified",
            details={
                "hotkey": normalized,
                "project": active["name"],
                "editorHwnd": int(verified.hwnd),
                "editorPid": int(verified.pid),
            },
        )
        return {"success": True, "project": active["name"], "hotkey": normalized}
    except Exception as exc:
        ui._append_action_log(
            tool=tool,
            title=verified.title,
            success=False,
            verification="input_rejected",
            details={"reason": str(exc), "hotkey": normalized, "project": active["name"]},
        )
        raise


def _cancel_transient_editor_ui(*, function: str) -> None:
    """Cancel one transient editor menu/modal without exposing generic key input."""
    _, _, verified, _ = _require_attested_editor_context(
        function=function,
        require_foreground=True,
    )
    _capture_verified_window(verified, "editor")
    ui._BACKEND.press_key(verified, "escape")
    time.sleep(TRANSITION_DELAY_SECONDS)
    _require_attested_editor_context(function=function, require_foreground=False)


def _primitive_target_from_snapshot(
    snapshot: dict[str, Any],
    kind: str,
) -> tuple[str, tuple[int, int]] | None:
    normalized = str(kind).strip().casefold()
    if normalized == "simplest":
        requested = BUILTIN_PRIMITIVE_PRIORITY
    elif normalized in BUILTIN_PRIMITIVE_PRIORITY:
        requested = (normalized,)
    else:
        raise ValueError(
            "kind must be 'simplest' or one of: " + ", ".join(BUILTIN_PRIMITIVE_PRIORITY)
        )

    modal_visible = any(
        "modal" in str(element.get("className") or "").casefold()
        for element in _visible_elements(snapshot)
    )
    if not modal_visible:
        return None

    by_label: dict[str, list[tuple[int, int]]] = {label: [] for label in requested}
    for element in _visible_elements(snapshot):
        label = str(element.get("name") or "").strip().casefold()
        if label not in by_label:
            continue
        if _control_type(element) not in {"button", "hyperlink", "listitem"}:
            continue
        center = _element_center(element, snapshot["window"])
        if center is not None and center not in by_label[label]:
            by_label[label].append(center)

    for label in requested:
        matches = by_label[label]
        if len(matches) == 1:
            return label, matches[0]
        if len(matches) > 1:
            raise EditorWorkflowError(f"built-in primitive option '{label}' is ambiguous")
    return None


def _same_attested_session(first: dict[str, Any], second: dict[str, Any]) -> bool:
    return all(
        str(first.get(key)) == str(second.get(key))
        for key in (
            "hwnd",
            "pid",
            "processName",
            "executable",
            "project",
            "projectPath",
            "mainFilePath",
            "visibleSelectedPath",
            "verifiedAt",
        )
    )


def _semantic_modal_cancel(
    window: ui.EditorWindow,
    *,
    allow_editor_activation: bool = False,
) -> bool:
    """Best-effort semantic cleanup. Never sends Escape or pointer input."""
    snapshot = _uia_snapshot_for_window(window, "editor")
    target = _unique_semantic_uia_element(
        snapshot,
        names={"Cancel", "Close"},
        control_types={"button", "hyperlink", "menuitem", "listitem"},
        require_patterns={"InvokePattern", "SelectionItemPattern"},
        require_modal=True,
    )
    if target is None:
        return False
    action = _preferred_uia_action(target, ("InvokePattern", "SelectionItemPattern"))
    if action is None:
        return False
    _run_uia_action(
        window,
        target,
        action,
        allow_editor_activation=allow_editor_activation,
    )
    time.sleep(TRANSITION_DELAY_SECONDS)
    return True


def create_builtin_primitive(kind: str = "simplest") -> dict[str, Any]:
    """Create one Point Light through semantic background UI Automation only."""
    tool = "create_builtin_primitive"
    normalized = str(kind).strip().casefold().replace("-", "_").replace(" ", "_")
    if normalized not in {"point_light", "light"}:
        return {
            "success": False,
            "status": "editor_required",
            "project": _active_descriptor()["name"],
            "kindRequested": str(kind),
            "reason": (
                "background editor mutation currently supports only point_light; "
                "no foreground mouse/keyboard fallback is permitted"
            ),
            "automaticForegroundFallback": False,
            "physicalMouseUsed": False,
            "globalKeyboardUsed": False,
        }

    active, session, verified, state = _require_attested_editor_context(
        function=tool,
        require_foreground=False,
    )
    if state.get("state") != "workspace":
        raise EditorWorkflowError("active editor is not in the verified workspace state")
    expected_main = _active_main_file_path(active)
    semantic_patterns = {"InvokePattern", "SelectionItemPattern", "ExpandCollapsePattern"}
    before_snapshot = _uia_snapshot_for_window(verified, "editor")
    add_asset = _unique_semantic_uia_element(
        before_snapshot,
        names={"+ Add Asset", "Add Asset"},
        control_types={"button", "hyperlink", "listitem", "menuitem"},
        require_patterns=semantic_patterns,
    )
    if add_asset is None:
        _warn_fail_closed(
            active,
            function=tool,
            state="workspace",
            failed_condition="add_asset_semantic_target_missing",
            reason="Add Asset is not uniquely exposed through a supported UI Automation pattern",
            check_next="inspect_editor_accessibility and verify Chromium renderer accessibility is enabled",
        )
        raise EditorWorkflowError(
            "Add Asset is not uniquely available through semantic UI Automation"
        )

    active, current_session, verified, _ = _require_attested_editor_context(
        function=tool,
        require_foreground=False,
    )
    if not _same_attested_session(current_session, session):
        raise EditorWorkflowError("editor session changed before opening Add Asset")
    if _normalize_path(_active_main_file_path(active)) != _normalize_path(expected_main):
        raise EditorWorkflowError("active project main file changed before opening Add Asset")
    add_action = _preferred_uia_action(add_asset)
    if add_action is None:
        raise EditorWorkflowError("Add Asset exposes no supported semantic UI Automation action")
    add_result = _run_uia_action(
        verified,
        add_asset,
        add_action,
        allow_editor_activation=True,
    )
    time.sleep(TRANSITION_DELAY_SECONDS)

    creation_action_sent = False
    light_target: dict[str, Any] | None = None
    modal_window = verified
    try:
        for attempt in range(OBSERVATION_ATTEMPTS):
            _, latest_session, modal_window, _ = _require_attested_editor_context(
                function=tool,
                require_foreground=False,
            )
            if not _same_attested_session(latest_session, session):
                raise EditorWorkflowError("editor session changed while Add Asset was open")
            modal_snapshot = _uia_snapshot_for_window(modal_window, "editor")
            light_target = _unique_semantic_uia_element(
                modal_snapshot,
                names={"Point Light", "Point light", "Light"},
                control_types={"button", "hyperlink", "listitem", "menuitem"},
                require_patterns=semantic_patterns,
                require_modal=True,
            )
            if light_target is not None:
                break
            if attempt + 1 < OBSERVATION_ATTEMPTS:
                time.sleep(TRANSITION_DELAY_SECONDS)
        if light_target is None:
            raise EditorWorkflowError(
                "Point Light/Light is not uniquely exposed in the Add Asset dialog through semantic UI Automation"
            )

        light_action = _preferred_uia_action(light_target)
        if light_action is None:
            raise EditorWorkflowError("Point Light exposes no supported semantic UI Automation action")

        _, latest_session, verified, _ = _require_attested_editor_context(
            function=tool,
            require_foreground=False,
        )
        if not _same_attested_session(latest_session, session):
            raise EditorWorkflowError("editor session changed before Point Light creation")
        fresh_snapshot = _uia_snapshot_for_window(verified, "editor")
        fresh_light = _unique_semantic_uia_element(
            fresh_snapshot,
            names={"Point Light", "Point light", "Light"},
            control_types={"button", "hyperlink", "listitem", "menuitem"},
            require_patterns=semantic_patterns,
            require_modal=True,
        )
        if fresh_light is None or _uia_selector(fresh_light) != _uia_selector(light_target):
            raise EditorWorkflowError("Point Light semantic target changed before creation")

        _, final_session, verified, _ = _require_attested_editor_context(
            function=tool,
            require_foreground=False,
        )
        if not _same_attested_session(final_session, session):
            raise EditorWorkflowError("editor session changed immediately before Point Light creation")
        if _normalize_path(_active_main_file_path(active)) != _normalize_path(expected_main):
            raise EditorWorkflowError("active project main file changed immediately before Point Light creation")
        light_result = _run_uia_action(
            verified,
            fresh_light,
            light_action,
            allow_editor_activation=True,
        )
        creation_action_sent = True
        time.sleep(TRANSITION_DELAY_SECONDS)
    except Exception:
        if not creation_action_sent:
            try:
                _semantic_modal_cancel(
                    modal_window,
                    allow_editor_activation=True,
                )
            except Exception:
                pass
        raise

    _, post_session, post_window, post_state = _require_attested_editor_context(
        function=tool,
        require_foreground=False,
    )
    if not _same_attested_session(post_session, session):
        raise EditorWorkflowError("editor session changed after Point Light creation")
    if post_state.get("state") != "workspace":
        raise EditorWorkflowError("editor did not return to a verified workspace after Point Light creation")
    ui._append_action_log(
        tool=tool,
        title=post_window.title,
        success=True,
        verification="attested_project_background_uia_point_light_creation",
        details={
            "module": "wallpaper_engine.editor_workflow",
            "function": tool,
            "object": active["name"],
            "state": "workspace",
            "failedCondition": None,
            "finalDecision": "created_one_default_point_light",
            "failReason": None,
            "checkNext": "save once, validate, and inspect the resulting project diff",
            "primitive": "point_light",
            "editorHwnd": int(post_window.hwnd),
            "editorPid": int(post_window.pid),
            "inputBackend": "windows_uia",
        },
    )
    return {
        "success": True,
        "project": active["name"],
        "mainFilePath": expected_main,
        "kindRequested": str(kind),
        "primitive": "point_light",
        "uiActions": [
            {"target": "Add Asset", "pattern": add_action},
            {"target": str(fresh_light.get("name") or "Light"), "pattern": light_action},
        ],
        "creationActions": 1,
        "saved": False,
        "sceneModified": True,
        "serialization": "unknown_until_saved_and_inspected",
        "background": True,
        "automaticForegroundFallback": False,
        "physicalMouseUsed": False,
        "globalKeyboardUsed": False,
        "foregroundChanged": bool(
            add_result.get("foregroundChanged") or light_result.get("foregroundChanged")
        ),
    }


def save_active_project_editor() -> dict[str, Any]:
    """Save the attested project through semantic UIA; never use Ctrl+S."""
    tool = "save_active_project_editor"
    active, session, verified, state = _require_attested_editor_context(
        function=tool,
        require_foreground=False,
    )
    if state.get("state") != "workspace":
        raise EditorWorkflowError("active editor is not in the verified workspace state")
    expected_main = _active_main_file_path(active)
    semantic_patterns = {"InvokePattern", "SelectionItemPattern", "ExpandCollapsePattern"}
    snapshot = _uia_snapshot_for_window(verified, "editor")
    save_target = _unique_semantic_uia_element(
        snapshot,
        names={"Save"},
        control_types={"button", "hyperlink", "listitem", "menuitem"},
        require_patterns=semantic_patterns,
    )
    menu_action_result: dict[str, Any] | None = None
    if save_target is None:
        file_target = _unique_semantic_uia_element(
            snapshot,
            names={"File"},
            control_types={"button", "hyperlink", "listitem", "menuitem"},
            require_patterns=semantic_patterns,
        )
        if file_target is None:
            raise EditorWorkflowError(
                "Save is not visible and File is not uniquely available through semantic UI Automation"
            )
        file_action = _preferred_uia_action(
            file_target,
            ("ExpandCollapsePattern", "InvokePattern", "SelectionItemPattern"),
        )
        if file_action is None:
            raise EditorWorkflowError("File menu exposes no supported semantic UI Automation action")
        _, latest_session, verified, _ = _require_attested_editor_context(
            function=tool,
            require_foreground=False,
        )
        if not _same_attested_session(latest_session, session):
            raise EditorWorkflowError("editor session changed before opening File menu")
        menu_action_result = _run_uia_action(
            verified,
            file_target,
            file_action,
            allow_editor_activation=True,
        )
        time.sleep(TRANSITION_DELAY_SECONDS)
        snapshot = _uia_snapshot_for_window(verified, "editor")
        save_target = _unique_semantic_uia_element(
            snapshot,
            names={"Save"},
            control_types={"button", "hyperlink", "listitem", "menuitem"},
            require_patterns=semantic_patterns,
        )
    if save_target is None:
        raise EditorWorkflowError("Save is not uniquely exposed through semantic UI Automation")
    save_action = _preferred_uia_action(save_target, ("InvokePattern", "SelectionItemPattern"))
    if save_action is None:
        raise EditorWorkflowError("Save exposes no supported semantic UI Automation action")

    active, latest_session, verified, _ = _require_attested_editor_context(
        function=tool,
        require_foreground=False,
    )
    if not _same_attested_session(latest_session, session):
        raise EditorWorkflowError("editor session changed immediately before save")
    if _normalize_path(_active_main_file_path(active)) != _normalize_path(expected_main):
        raise EditorWorkflowError("active project main file changed immediately before save")
    fresh_snapshot = _uia_snapshot_for_window(verified, "editor")
    fresh_save = _unique_semantic_uia_element(
        fresh_snapshot,
        names={"Save"},
        control_types={"button", "hyperlink", "listitem", "menuitem"},
        require_patterns=semantic_patterns,
    )
    if fresh_save is None or _uia_selector(fresh_save) != _uia_selector(save_target):
        raise EditorWorkflowError("Save semantic target changed before invocation")
    save_result = _run_uia_action(
        verified,
        fresh_save,
        save_action,
        allow_editor_activation=True,
    )
    time.sleep(TRANSITION_DELAY_SECONDS)

    _, post_session, post_window, post_state = _require_attested_editor_context(
        function=tool,
        require_foreground=False,
    )
    if not _same_attested_session(post_session, session):
        raise EditorWorkflowError("editor session changed during save")
    if post_state.get("state") != "workspace":
        raise EditorWorkflowError("editor workspace verification failed after save")
    ui._append_action_log(
        tool=tool,
        title=post_window.title,
        success=True,
        verification="same_attested_project_background_uia_save",
        details={
            "module": "wallpaper_engine.editor_workflow",
            "function": tool,
            "object": active["name"],
            "state": "workspace",
            "failedCondition": None,
            "finalDecision": "saved_active_project_once",
            "failReason": None,
            "checkNext": "validate and diff the active project before any further mutation",
            "editorHwnd": int(post_window.hwnd),
            "editorPid": int(post_window.pid),
            "inputBackend": "windows_uia",
        },
    )
    return {
        "success": True,
        "project": active["name"],
        "mainFilePath": expected_main,
        "saveAction": f"UIA:{save_action}:Save",
        "saved": True,
        "sceneModified": True,
        "background": True,
        "automaticForegroundFallback": False,
        "physicalMouseUsed": False,
        "globalKeyboardUsed": False,
        "foregroundChanged": bool(
            save_result.get("foregroundChanged")
            or (menu_action_result and menu_action_result.get("foregroundChanged"))
        ),
        "hwnd": int(post_window.hwnd),
        "pid": int(post_window.pid),
    }


def ensure_project_editor() -> dict[str, Any] | str:
    """High-level exact-project editor preparation for verified mutations."""
    return ensure_active_project_editor()


def _is_foreground_acquisition_failure(exc: Exception) -> bool:
    text = str(exc).casefold()
    return "foreground" in text or "focus" in text


def ensure_active_project_editor() -> dict[str, Any] | str:
    """Restore/reuse the active project and ensure a fresh verified editor attestation.

    The active project may be restored by core from its MCP-owned state file. Editor
    HWND/PID state is never persisted: a missing or stale live attestation is rebuilt
    only through the existing exact-path editor-opening workflow.
    """
    active = _active_descriptor()

    if _session_snapshot() is not None:
        try:
            window = get_active_editor_window()
            return {
                "ensured": True,
                "reusedSession": True,
                "launched": False,
                "project": active["name"],
                "projectPath": str(active["path"]),
                "mainFilePath": _active_main_file_path(active),
                "visibleSelectedPath": window["visibleSelectedPath"],
                "window": window,
                "saved": False,
                "sceneModified": False,
            }
        except (ui.UIControlError, EditorWorkflowError, KeyError, TypeError, ValueError):
            # Exact-session verification invalidates stale editor state itself.
            # Keep the active project selection intact and recover below.
            if _session_snapshot() is not None:
                raise

    try:
        opened = open_active_project_in_editor()
    except (ui.UIControlError, EditorWorkflowError) as exc:
        if _is_foreground_acquisition_failure(exc):
            return "manual_focus_required"
        raise

    window = get_active_editor_window()
    expected_main = _normalize_path(_active_main_file_path(active))
    visible_main = _normalize_path(str(window.get("visibleSelectedPath") or ""))
    if visible_main != expected_main:
        _invalidate_editor_session(
            active,
            function="ensure_active_project_editor",
            failed_condition="declared_main_file_mismatch",
            reason="fresh editor attestation does not match the active project's declared main file",
            check_next="reopen the active project through the verified project picker",
        )
        raise EditorWorkflowError(
            "fresh editor attestation does not match the active project's declared main file"
        )
    if not (
        bool(window.get("viewportVisible"))
        and bool(window.get("hierarchyVisible"))
        and (bool(window.get("propertiesVisible")) or bool(window.get("webEditorLayout")))
    ):
        _invalidate_editor_session(
            active,
            function="ensure_active_project_editor",
            failed_condition="workspace_incomplete",
            reason="fresh editor attestation is missing Preview/Layers/Properties",
            check_next="restore the standard Wallpaper Editor workspace before retrying",
        )
        raise EditorWorkflowError(
            "fresh editor attestation is missing Preview/Layers/Properties"
        )

    actions = opened.get("uiActions", []) if isinstance(opened, dict) else []
    launched = any(
        isinstance(item, dict) and item.get("action") == "launch"
        for item in actions
    )
    return {
        "ensured": True,
        "reusedSession": bool(isinstance(opened, dict) and opened.get("alreadyOpen")),
        "launched": launched,
        "project": active["name"],
        "projectPath": str(active["path"]),
        "mainFilePath": _active_main_file_path(active),
        "visibleSelectedPath": window["visibleSelectedPath"],
        "window": window,
        "saved": False,
        "sceneModified": False,
    }


def open_active_project_in_editor() -> dict[str, Any]:
    """Open the selected active project through verified, non-saving Wallpaper Engine UI navigation."""
    active = _active_descriptor()
    if not ui.automation_enabled():
        raise ui.AutomationDisabledError(
            f"UI automation is disabled; set {ui.AUTOMATION_ENV}=true before using input-producing tools"
        )

    # Once an exact editor session is attested, do not rediscover or refocus it.
    # Session-specific verification is sufficient to make this call idempotent.
    if _session_snapshot() is not None:
        attested = inspect_active_editor_session()
        if attested.get("attested"):
            return {
                "opened": True,
                "alreadyOpen": True,
                "project": active["name"],
                "title": active.get("title"),
                "type": active.get("type"),
                "projectJson": str(active["projectJson"]),
                "visibleSelectedPath": attested["visibleSelectedPath"],
                "finalState": "workspace",
                "activeProjectVisible": True,
                "viewportVisible": bool(attested.get("viewportVisible")),
                "hierarchyVisible": bool(attested.get("hierarchyVisible")),
                "propertiesVisible": bool(attested.get("propertiesVisible")),
                "uiActions": [],
                "saved": False,
                "sceneModified": False,
            }

    actions: list[dict[str, Any]] = []
    editor = _get_role_window("editor")
    editor_was_open = bool(editor.get("found"))
    if not editor_was_open:
        browser = _get_role_window("browser")
        if not browser.get("found"):
            launched = ui.launch_wallpaper_engine()
            actions.append({"action": "launch", "target": "Wallpaper Engine"})
            if not launched.get("launched"):
                raise EditorWorkflowError("restricted Wallpaper Engine launch did not report success")
            for attempt in range(WINDOW_DISCOVERY_ATTEMPTS):
                browser = _get_role_window("browser")
                if browser.get("found"):
                    break
                if attempt + 1 < WINDOW_DISCOVERY_ATTEMPTS:
                    time.sleep(TRANSITION_DELAY_SECONDS)
            if not browser.get("found"):
                raise EditorWorkflowError("verified Wallpaper Engine browser-role WPEUI did not appear")
        _restore_role_window("browser")
        _focus_role("browser")
        target = _wait_for_library_target()
        _click_with_capture("browser", target, action_name="Wallpaper Editor", actions=actions)
        _wait_for_editor_window()

    focus_error: EditorWorkflowError | None = None
    try:
        _focus_role("editor")
    except EditorWorkflowError as exc:
        if not editor_was_open or not _is_foreground_acquisition_failure(exc):
            raise
        focus_error = exc
    _, state = _wait_for_editor_state(active, {"welcome", "project_picker", "workspace"})
    if state["state"] == "workspace":
        attested = inspect_active_editor_session()
        if attested.get("attested"):
            return {
                "opened": True,
                "alreadyOpen": True,
                "project": active["name"],
                "title": active.get("title"),
                "type": active.get("type"),
                "projectJson": str(active["projectJson"]),
                "visibleSelectedPath": attested["visibleSelectedPath"],
                "finalState": "workspace",
                "activeProjectVisible": True,
                "viewportVisible": bool(attested.get("viewportVisible")),
                "hierarchyVisible": bool(attested.get("hierarchyVisible")),
                "propertiesVisible": bool(attested.get("propertiesVisible")),
                "uiActions": [],
                "saved": False,
                "sceneModified": False,
            }
        evidence = _reattest_open_workspace_from_recent(active)
        window = get_active_editor_window()
        return {
            "opened": True,
            "alreadyOpen": True,
            "reverifiedExistingWorkspace": True,
            "project": active["name"],
            "title": active.get("title"),
            "type": active.get("type"),
            "projectJson": str(active["projectJson"]),
            "projectJsonEvidence": evidence["projectJsonEvidence"],
            "visibleSelectedPath": window["visibleSelectedPath"],
            "finalState": "workspace",
            "activeProjectVisible": True,
            "viewportVisible": bool(window.get("viewportVisible")),
            "hierarchyVisible": bool(window.get("hierarchyVisible")),
            "propertiesVisible": bool(window.get("propertiesVisible")),
            "uiActions": [
                {
                    "action": "reverify",
                    "target": "existing active-project editor workspace",
                    "evidence": "Open Recent first exact project.json path",
                }
            ],
            "saved": False,
            "sceneModified": False,
        }
    if focus_error is not None:
        raise focus_error
    if state["state"] == "welcome":
        view_all = state.get("viewAll")
        if not isinstance(view_all, tuple):
            raise EditorWorkflowError("View all Projects is not uniquely available")
        _click_with_capture("editor", view_all, action_name="View all Projects", actions=actions)
        _, state = _wait_for_editor_state(active, {"project_picker"}, transient={"welcome"})

    matched_path = _open_project_from_picker(active, state, actions)
    _, workspace = _wait_for_editor_state(active, {"workspace"}, transient={"project_picker"})
    if not workspace.get("titleVisible"):
        raise EditorWorkflowError(
            "editor workspace opened but the active project title is not visible in the verified editor window"
        )
    attestation = _record_editor_session(active, matched_path)

    result = {
        "opened": True,
        "project": active["name"],
        "title": active.get("title"),
        "type": active.get("type"),
        "projectJson": str(active["projectJson"]),
        "visibleSelectedPath": matched_path,
        "finalState": "workspace",
        "activeProjectVisible": True,
        "viewportVisible": bool(workspace.get("viewportVisible")),
        "hierarchyVisible": bool(workspace.get("hierarchyVisible")),
        "propertiesVisible": bool(workspace.get("propertiesVisible")),
        "uiActions": actions,
        "saved": False,
        "sceneModified": False,
    }
    ui._append_action_log(
        tool="open_active_project_in_editor",
        title=str(workspace.get("windowTitle") or ""),
        success=True,
        verification="active_project_path_and_workspace_verified",
        details={
            "module": "wallpaper_engine.editor_workflow",
            "function": "open_active_project_in_editor",
            "object": active["name"],
            "state": "workspace",
            "failedCondition": None,
            "finalDecision": "opened_verified_active_project",
            "failReason": None,
            "checkNext": "inspect or edit only after the caller explicitly requests scene work",
            "projectJson": str(active["projectJson"]),
            "visibleSelectedPath": matched_path,
            "editorHwnd": attestation["hwnd"],
            "editorPid": attestation["pid"],
            "saved": False,
            "sceneModified": False,
        },
    )
    return result




