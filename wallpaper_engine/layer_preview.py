"""Offline, timestamped Web layer QA using the existing headless browser boundary."""
from __future__ import annotations

import uuid
from pathlib import Path

from . import core
from .layer_authoring import _active_scene
from .web_preview import _browser_executable, _file_inside_root


def preview_web_layers(timestamps_ms: list[int] | None = None,
                       viewports: list[list[int]] | None = None,
                       reference_frames: dict[str, str] | None = None,
                       reduced_motion: bool = False) -> dict:
    """Capture bounded offline poses; references map WIDTHxHEIGHT@MS to local PNG paths.

    This tests Chromium, not running Wallpaper Engine. No UI/desktop interaction.
    """
    project, root, scene, _ = _active_scene()
    times = [0, 1000] if timestamps_ms is None else timestamps_ms
    sizes = [[1920, 1080]] if viewports is None else viewports
    if (not isinstance(times, list) or not 1 <= len(times) <= 6 or
        any(type(n) is not int or not 0 <= n <= 3600000 for n in times) or
        len(set(times)) != len(times)):
        raise ValueError("timestamps_ms requires 1..6 unique integer times, 0..3600000")
    if (not isinstance(sizes, list) or not 1 <= len(sizes) <= 4 or
        any(not isinstance(v, list) or len(v) != 2 or
            any(type(n) is not int for n in v) or
            not 640 <= v[0] <= 7680 or not 480 <= v[1] <= 4320 or
            v[0] * v[1] > 12_000_000 for v in sizes) or
        len(times) * len(sizes) > 12):
        raise ValueError("viewports requires 1..4 bounded resolutions and <=12 captures")
    if type(reduced_motion) is not bool:
        raise ValueError("reduced_motion must be boolean")
    if not isinstance(reference_frames, (dict, type(None))) or len(reference_frames or {}) > 12:
        raise ValueError("reference_frames must be a map with <=12 entries")
    expected = {f"{w}x{h}@{ms}" for w, h in sizes for ms in times}
    references: dict[str, Path] = {}
    for key, value in (reference_frames or {}).items():
        if key not in expected or not isinstance(value, str):
            raise ValueError("reference_frames key must match a requested WIDTHxHEIGHT@MS")
        path = Path(value).expanduser()
        if path.is_symlink():
            raise PermissionError("reference frame cannot be a symlink")
        path = path.resolve(strict=True)
        if path.suffix.lower() != ".png" or not path.is_file() or path.stat().st_size > 25_000_000:
            raise ValueError("reference frames must be PNG images under 25 MB")
        if not any(path.is_relative_to(p.resolve()) for p in (root, core.backup_root())):
            raise PermissionError("reference PNG must be under the project or MCP backup root")
        references[key] = path
    from playwright.sync_api import sync_playwright
    from PIL import Image, ImageChops, ImageStat

    output = core._require_within(core.backup_root() / "web_layer_qa" / project / uuid.uuid4().hex,
                                  core.backup_root(), "web_layer_qa")
    output.mkdir(parents=True, exist_ok=False)
    entry_rel = core._load_project_metadata(project)[1]["file"]
    entry = core._project_file(project, entry_rel)
    captures = []
    with sync_playwright() as pw:
        args = {"headless": True, "args": ["--disable-background-networking", "--no-first-run"]}
        exe = _browser_executable()
        if exe:
            args["executable_path"] = str(exe)
        browser = pw.chromium.launch(**args)
        try:
            for width, height in sizes:
                context = browser.new_context(viewport={"width": width, "height": height},
                                              reduced_motion="reduce" if reduced_motion else "no-preference",
                                              service_workers="block", accept_downloads=False)
                try:
                    errors = []
                    blocked = []
                    def route_request(route):
                        if _file_inside_root(route.request.url, root):
                            route.continue_()
                        else:
                            blocked.append(route.request.url[:180])
                            route.abort()
                    context.route("**/*", route_request)
                    context.add_init_script("""
                        Object.defineProperty(window, 'WebSocket', {
                          configurable: false, writable: false,
                          value: function () { throw new Error('WebSockets disabled in QA'); }
                        });
                    """)
                    page = context.new_page()
                    page.on("pageerror", lambda exc: errors.append(str(exc)))
                    page.goto(entry.as_uri(), wait_until="load", timeout=15000)
                    page.wait_for_timeout(300)
                    if not page.evaluate("!!window.__mcpLayerRuntime"):
                        raise RuntimeError("layer runtime was not initialized")
                    for ms in times:
                        diagnostic = page.evaluate("ms => window.__mcpLayerRuntime.seek(ms)", ms)
                        key = f"{width}x{height}@{ms}"
                        screenshot = output / f"{key}.png"
                        page.screenshot(path=str(screenshot), full_page=False, animations="disabled")
                        image_errors = page.evaluate("""() => [...document.querySelectorAll(
                          '#mcp-layer-canvas img')].filter(i => !i.complete || !i.naturalWidth)
                          .map(i => i.src)""")
                        result = {"key": key, "file": str(screenshot), "diagnostics": diagnostic,
                                  "assetFailures": image_errors, "pageErrors": errors[:10],
                                  "blockedRequests": blocked[:10], "referenceDifference": None}
                        if key in references:
                            with Image.open(screenshot) as current, Image.open(references[key]) as ref:
                                if current.size != ref.size:
                                    raise ValueError(f"reference dimensions differ for {key}")
                                diff = ImageChops.difference(current.convert("RGB"), ref.convert("RGB"))
                                result["referenceDifference"] = {
                                    "meanAbsoluteChannelDifference": round(sum(ImageStat.Stat(diff).mean) / 3, 3),
                                    "changedBoundingBox": diff.getbbox(),
                                }
                        captures.append(result)
                finally:
                    context.close()
        finally:
            browser.close()
    return {"status": "captured", "project": project, "canvas": scene["canvas"],
            "captures": captures, "outputDirectory": str(output), "browser": "headless_chromium",
            "wallpaperEngineUsed": False, "physicalInputUsed": False,
            "background_mode": True}
