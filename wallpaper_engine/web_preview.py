"""Offscreen Web wallpaper diagnostics. Never interacts with Wallpaper Engine UI."""

from __future__ import annotations

import os
import logging
import time
import uuid
from pathlib import Path
from urllib.parse import unquote, urlsplit

from . import core
from .web_wallpaper import _active_web, validate_web_project


DEFAULT_VIEWPORTS = ((1920, 1080), (2560, 1080))
LOGGER = logging.getLogger("wallpaper_engine")


def _browser_executable() -> Path | None:
    """Prefer installed Chromium-based browsers; Playwright's browser is a fallback."""
    candidates = [
        Path(os.environ.get("PROGRAMFILES(X86)", "C:/Program Files (x86)"))
        / "Microsoft/Edge/Application/msedge.exe",
        Path(os.environ.get("PROGRAMFILES", "C:/Program Files"))
        / "Google/Chrome/Application/chrome.exe",
    ]
    return next((path for path in candidates if path.is_file()), None)


def _file_inside_root(request_url: str, root: Path) -> bool:
    parsed = urlsplit(request_url)
    if parsed.scheme in {"data", "blob"}:
        return True
    if parsed.scheme != "file" or parsed.netloc not in {"", "localhost"}:
        return False
    path = unquote(parsed.path)
    if os.name == "nt" and path.startswith("/") and len(path) > 2 and path[2] == ":":
        path = path[1:]
    try:
        Path(path).resolve().relative_to(root.resolve())
        return True
    except (ValueError, OSError):
        return False


def preview_web_project(viewports: list[list[int]] | None = None) -> dict:
    """Return a structured failure when headless rendering cannot complete."""
    try:
        if viewports is None:
            return _run_headless_preview()
        if (not isinstance(viewports, list) or not 1 <= len(viewports) <= 4 or
            any(not isinstance(v, (list, tuple)) or len(v) != 2 or
                any(type(n) is not int for n in v) or not 640 <= v[0] <= 7680 or
                not 480 <= v[1] <= 4320 or v[0] * v[1] > 12_000_000 for v in viewports)):
            raise ValueError("viewports must contain 1..4 bounded [width, height] pairs")
        return _run_headless_preview(tuple((v[0], v[1]) for v in viewports))
    except Exception as exc:
        LOGGER.warning(
            "module=web_preview function=preview_web_project object=active_web "
            "state=failed failed_condition=headless_preview "
            "final_decision=report_failure fail_reason=%s "
            "check_next=inspect_browser_and_project_logs", type(exc).__name__,
        )
        return {"status": "preview_failed", "reason": "headless_preview_error",
                "error": f"{type(exc).__name__}: {str(exc)[:400]}",
                "background_mode": True, "wallpaperEngineUsed": False,
                "physicalInputUsed": False}


def _run_headless_preview(viewports: tuple[tuple[int, int], ...] = DEFAULT_VIEWPORTS) -> dict:
    """Render the active project using an isolated, headless Chromium process.

    Preview is a browser smoke test, never proof of Wallpaper Engine runtime
    compatibility; host APIs used in optional checks are explicitly mocked.
    """
    active = _active_web()
    project = active["name"]
    static = validate_web_project(project)
    if not static["valid"]:
        return {"status": "blocked", "reason": "web_validation_failed", "validation": static,
                "background_mode": True, "wallpaperEngineUsed": False}
    try:
        from playwright.sync_api import sync_playwright
    except ImportError:
        return {"status": "preview_unavailable", "reason": "install the optional playwright dependency",
                "background_mode": True, "wallpaperEngineUsed": False}

    root = core._project_dir(project)
    entry = core._project_file(project, static["mainFile"])
    _, metadata = core._load_project_metadata(project)
    declarations = metadata.get("general", {}).get("properties", {})
    declared_defaults = {
        name: declaration["value"]
        for name, declaration in declarations.items()
        if isinstance(declaration, dict) and "value" in declaration
    }
    output = core.backup_root() / "web_previews" / project / uuid.uuid4().hex
    core._require_within(output, core.backup_root(), "web_preview_output")
    output.mkdir(parents=True, exist_ok=False)
    results: list[dict] = []
    with sync_playwright() as pw:
        launch_args = {"headless": True, "args": ["--disable-background-networking", "--no-first-run"]}
        exe = _browser_executable()
        if exe:
            launch_args["executable_path"] = str(exe)
        browser = pw.chromium.launch(**launch_args)
        try:
            for width, height in viewports:
                context = browser.new_context(
                    viewport={"width": width, "height": height}, device_scale_factor=1,
                    service_workers="block", accept_downloads=False,
                )
                try:
                    errors: list[str] = []
                    failed: list[str] = []
                    def allow_local(route):
                        url = route.request.url
                        if _file_inside_root(url, root):
                            route.continue_()
                        else:
                            failed.append("blocked external or outside-project request: " + url[:180])
                            route.abort()

                    context.route("**/*", allow_local)
                    # Block socket construction before wallpaper scripts execute.
                    # Closing intercepted WebSocket routes can recursively trigger
                    # Playwright close events and leave the headless process spinning.
                    context.add_init_script("""
                        (() => {
                            const denied = [];
                            Object.defineProperty(window, '__mcpBlockedSockets',
                                {value: denied, configurable: false});
                            Object.defineProperty(window, 'WebSocket', {
                                configurable: false, writable: false,
                                value: function OfflinePreviewWebSocket(url) {
                                    denied.push(String(url));
                                    throw new DOMException('WebSocket blocked in offline preview', 'SecurityError');
                                }
                            });
                        })();
                    """)
                    context.add_init_script("""
                        window.wallpaperRegisterAudioListener = callback => {
                            window.__webPreviewAudioCallback = callback;
                        };
                    """)
                    page = context.new_page()
                    page.on("pageerror", lambda error: errors.append(str(error)))
                    page.on("console", lambda message: errors.append(message.text) if message.type == "error" else None)
                    page.on("requestfailed", lambda request: failed.append(request.url[:180]))
                    page.goto(entry.as_uri(), wait_until="load", timeout=15000)
                    # Simulate the Wallpaper Engine host delivering the project's
                    # declared defaults. Browser-only script defaults may differ
                    # after edit_template_settings changes project.json.
                    defaults_delivered = page.evaluate("""(defaults) => {
                      if (!Object.keys(defaults).length) return true;
                      const listener = window.wallpaperPropertyListener;
                      const apply = listener?.applyUserProperties;
                      if (typeof apply !== 'function') return false;
                      apply.call(listener, Object.fromEntries(Object.entries(defaults).map(
                        ([name, value]) => [name, {value}])));
                      return true;
                    }""", declared_defaults)
                    page.wait_for_timeout(250)
                    before = page.evaluate("window.__wallpaperDebug?.() || null")
                    page.wait_for_timeout(700)
                    after = page.evaluate("window.__wallpaperDebug?.() || null")
                    assets = page.evaluate("""() => ({
                      missingImages: [...document.images].filter(i => !i.complete || !i.naturalWidth).map(i => i.src),
                      widthOverflow: document.documentElement.scrollWidth - innerWidth,
                      heightOverflow: document.documentElement.scrollHeight - innerHeight,
                      hasContent: !!document.body && document.body.children.length > 0
                    })""")
                    denied_sockets = page.evaluate("window.__mcpBlockedSockets || []")
                    failed.extend("blocked WebSocket request: " + url[:180] for url in denied_sockets)
                    checks: dict = {"documentHasContent": assets["hasContent"]}
                    checks["declaredSettingsDelivered"] = defaults_delivered
                    if after is not None and before is not None:
                        observed_settings = after.get("settings", {})
                        checks["declaredSettingsApplied"] = defaults_delivered and all(
                            name in observed_settings and observed_settings[name] == value
                            for name, value in declared_defaults.items()
                        )
                        checks["observedSettings"] = observed_settings
                        initial_settings = page.evaluate("window.__wallpaperInitialProperties || null")
                        if initial_settings is not None:
                            checks["initialSettingsApplied"] = all(
                                after["settings"].get(key) == value
                                for key, value in initial_settings.items()
                                if key not in {"idle", "motionspeed"} or
                                not page.evaluate("matchMedia('(prefers-reduced-motion: reduce)').matches")
                            )
                        checks["animationAdvanced"] = after["frame"] > before["frame"]
                        checks["particleCount"] = after["particleCount"]
                        checks["canvasMatchesViewport"] = (after["width"] == width and after["height"] == height)
                        # Capture the authored defaults before temporary diagnostic
                        # property, pointer, or mocked-audio changes.
                    screenshot = output / f"preview_{width}x{height}.png"
                    page.screenshot(path=str(screenshot), full_page=False, timeout=15000)
                    if after is not None and before is not None:
                        # Exercise genuine DOM callbacks in the headless page only.
                        page.evaluate("""() => window.dispatchEvent(new PointerEvent('pointermove',
                          {clientX: innerWidth * .95, clientY: innerHeight * .2}))""")
                        page.wait_for_timeout(150)
                        checks["parallaxMoved"] = page.evaluate("""() => {
                          const x = getComputedStyle(document.documentElement).getPropertyValue('--mx');
                          return Math.abs(parseFloat(x) || 0) > .05;
                        }""")
                        motion_off = (declared_defaults.get("parallax") is False or
                                      declared_defaults.get("parallaxintensity") == 0 or
                                      declared_defaults.get("reducedmotion") is True)
                        checks["parallaxMatchesSetting"] = (
                            not checks["parallaxMoved"] if motion_off else checks["parallaxMoved"]
                        )
                        checks["propertiesCallable"] = page.evaluate("""() => {
                          const f = window.wallpaperPropertyListener?.applyUserProperties;
                          if (!f) return false;
                          const previous = window.__wallpaperDebug().settings;
                          f({particles: {value:false}, glow:{value:.3}});
                          const test = window.__wallpaperDebug();
                          const restore = {};
                          for (const name of ['particles', 'glow'])
                            if (Object.hasOwn(previous, name)) restore[name] = {value:previous[name]};
                          f(restore);
                          return test.particleCount === 0 && test.settings.glow === .3;
                        }""")
                        checks["mockAudioCallable"] = page.evaluate("""() => {
                          const f = window.__webPreviewAudioCallback;
                          if (!f) return false;
                          window.wallpaperPropertyListener?.applyUserProperties?.({audioreactive:{value:true}});
                          f(new Array(16).fill(.8));
                          return window.__wallpaperDebug().audio > 0;
                        }""")
                        checks["measuredAnimationCallbacks"] = after["frame"] - before["frame"]
                        checks["measurementWindowMs"] = 700
                    passed = (not errors and not failed and not assets["missingImages"] and
                              assets["widthOverflow"] <= 2 and assets["heightOverflow"] <= 2 and
                              checks.get("initialSettingsApplied", True) and
                              checks["declaredSettingsDelivered"] and
                              checks.get("declaredSettingsApplied", True) and
                              all(value for key, value in checks.items() if key in {
                                  "documentHasContent", "animationAdvanced", "canvasMatchesViewport",
                                  "parallaxMatchesSetting", "propertiesCallable", "mockAudioCallable"}))
                    if not checks["declaredSettingsDelivered"] or not checks.get("declaredSettingsApplied", True):
                        core._warn_throttled(
                            f"preview_settings:{project}:{width}x{height}",
                            "module=web_preview function=_run_headless_preview "
                            f"object={project} state={width}x{height} "
                            "failed_condition=declared_settings_not_applied "
                            "final_decision=fail_preview fail_reason=host_callback_or_observed_settings_mismatch "
                            "check_next=compare_project_properties_with_applyUserProperties_and_observedSettings",
                        )
                    results.append({"viewport": f"{width}x{height}", "passed": passed,
                                    "screenshot": str(screenshot), "consoleErrors": errors,
                                    "failedRequests": failed, "layout": assets, "checks": checks})
                finally:
                    context.close()
        finally:
            browser.close()
    return {"status": "pass" if all(r["passed"] for r in results) else "fail",
            "project": project, "viewports": results, "validation": static,
            "previewKind": "headless_chromium_not_wallpaper_engine",
            "audioHost": "mocked", "userPropertiesHost": "simulated",
            "background_mode": True, "wallpaperEngineUsed": False,
            "physicalInputUsed": False}
