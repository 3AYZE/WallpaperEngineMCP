# V0.2.1 UI Control Report

## Scope

V0.2.1 establishes a restricted Windows UI-control bridge for Wallpaper Engine only. It does not perform serialization discovery and does not modify `gpt` or `gpt_mcp_lab`.

## Window restriction

A target window must be a visible top-level `WPEUI` window owned by `wallpaperui.exe`, with the executable resolving inside the configured Wallpaper Engine installation. The title must match the observed Wallpaper Engine UI title family. Multiple ambiguous verified windows are rejected unless one editor-titled or foreground target is uniquely resolvable.

Input tools re-verify the same HWND/PID and foreground ownership immediately before injection. Mouse coordinates are client-relative and must satisfy `0 <= x < width` and `0 <= y < height`.

## Screenshot

`capture_editor` uses client-only Win32 `PrintWindow` capture and returns a native MCP PNG image. The encoded PNG is rejected unless its dimensions exactly match the verified client dimensions.

## Input

Mouse input uses a verified client-to-screen conversion internally after relative bounds checks. Keyboard text uses Unicode `SendInput`; key/hotkey operations use explicit virtual-key allowlists. No absolute-coordinate, arbitrary-process, arbitrary-executable, arbitrary-shell, or unrestricted desktop screenshot tool is exposed.

## Fail-safe

`WALLPAPER_ENGINE_UI_AUTOMATION_ENABLED` defaults to false. Launch, focus, click, double-click, typing, keypress, and hotkey tools reject while disabled. Window discovery and screenshot capture remain read-only.

## Tests

Final suite: **34 passed**.

Coverage includes editor-not-running, verified detection, unrelated process/path rejection, coordinate underflow/overflow, focus changes before click, screenshot dimensions, disabled automation, allowed/blocked hotkeys, process restrictions, window recreation, multiple windows, fixed launch arguments, and no typed-text logging.

## Live verification

The restricted launch tool ran successfully. The bridge detected:

- process: `wallpaperui.exe`
- window title: `Wallpaper UI`
- class: `WPEUI`
- client area: 1475 x 1100

Client-only screenshot capture succeeded and was visually confirmed to show **Wallpaper Engine 2.8.42 - Steam Edition**. The visible page was the Installed/Discover browser, not the editor workspace. No live mouse or keyboard action was performed.
