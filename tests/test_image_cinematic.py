"""Cinematic image authoring and offscreen animation regression checks."""

import hashlib
import json
from pathlib import Path

import pytest
from PIL import Image

from wallpaper_engine import core, image_wallpaper, web_preview, web_wallpaper


@pytest.fixture
def isolated(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    root = tmp_path / "myprojects"
    root.mkdir()
    monkeypatch.setenv("WALLPAPER_ENGINE_MYPROJECTS", str(root))
    monkeypatch.setenv("WALLPAPER_ENGINE_MCP_BACKUPS", str(root / "_mcp_backups"))
    monkeypatch.setenv("WALLPAPER_ENGINE_MCP_STATE_FILE", str(root / "_mcp_state" / "active.json"))
    core._clear_active_project()
    yield root
    core._clear_active_project()


def test_user_masks_depth_maps_preserve_sources(isolated: Path, tmp_path: Path) -> None:
    base, front = tmp_path / "back.jpg", tmp_path / "front.png"
    Image.new("RGB", (80, 50), "#1a3b61").save(base)
    Image.new("RGB", (80, 50), "#70a4b8").save(front)
    mask, depth = tmp_path / "mask.png", tmp_path / "depth.png"
    m = Image.new("L", (80, 50), 0)
    for x in range(40, 80):
        for y in range(50):
            m.putpixel((x, y), 255)
    m.save(mask)
    Image.new("L", (80, 50), 255).save(depth)
    sources = (base, front, mask, depth)
    before = [hashlib.sha256(item.read_bytes()).hexdigest() for item in sources]
    result = image_wallpaper.create_image_wallpaper(
        "cinematic_mask", "Depth Fixture", [str(base), str(front)],
        masks=[None, str(mask)], depth_maps=[None, str(depth)],
        atmosphere="mist", settings={"reducedmotion": True, "parallaxintensity": 1.5},
    )
    assert result["validation"]["valid"] and result["imageLayers"] == 2
    assert result["assetInfo"][1]["masked"] and result["assetInfo"][1]["depthMapped"]
    assert result["assetInfo"][1]["depth"] == .88
    assert result["atmosphere"] == "mist"
    generated = isolated / "cinematic_mask"
    with Image.open(generated / "assets" / "layer_1.png") as layer:
        assert layer.mode == "RGBA"
        assert layer.getpixel((4, 10))[3] == 0
        assert layer.getpixel((65, 10))[3] == 255
    markup = (generated / "index.html").read_text(encoding="utf-8")
    assert '--depth:0.88;z-index:30' in markup
    assert 'id="particles-back"' in markup and 'id="particles-mid"' in markup
    properties = json.loads((generated / "project.json").read_text())["general"]["properties"]
    assert properties["reducedmotion"]["value"] is True
    assert properties["parallaxintensity"]["value"] == 1.5
    assert web_wallpaper.validate_web_project("cinematic_mask")["valid"]
    assert core.diff_active_project()["differenceCount"] == 0
    assert [hashlib.sha256(item.read_bytes()).hexdigest() for item in sources] == before


def test_reject_unverified_mask_depth_inputs(isolated: Path, tmp_path: Path) -> None:
    base, bad, animated = (tmp_path / name for name in ("base.png", "bad.png", "animated.gif"))
    Image.new("RGB", (80, 50), "blue").save(base)
    Image.new("L", (40, 50), 255).save(bad)
    Image.new("L", (80, 50), 0).save(animated, save_all=True,
                                     append_images=[Image.new("L", (80, 50), 255)])
    invalids = [
        {"masks": [str(base)]},
        {"masks": [None, str(base)]},
        {"masks": [str(bad)]},
        {"depth_maps": [str(bad)]},
        {"depth_maps": [str(animated)]},
    ]
    for i, options in enumerate(invalids):
        with pytest.raises(ValueError):
            image_wallpaper.create_image_wallpaper(f"bad_map_{i}", "Bad", [str(base)], **options)
        assert not (isolated / f"bad_map_{i}").exists()


def test_headless_depth_order_memory_budget_and_reduced_motion(
    isolated: Path, tmp_path: Path,
) -> None:
    playwright = pytest.importorskip("playwright.sync_api")
    executable = web_preview._browser_executable()
    if executable is None:
        pytest.skip("headless Chromium executable unavailable")
    art = tmp_path / "scene.png"
    Image.new("RGB", (80, 50), "#203858").save(art)
    image_wallpaper.create_image_wallpaper("motion_fixture", "Motion", [str(art)],
                                          atmosphere="rain")
    entry = (isolated / "motion_fixture" / "index.html").as_uri()
    with playwright.sync_playwright() as p:
        browser = p.chromium.launch(headless=True, executable_path=str(executable))
        try:
            for width, height in ((1920, 1080), (2560, 1080), (3840, 2160)):
                context = browser.new_context(viewport={"width": width, "height": height},
                                              reduced_motion="no-preference")
                try:
                    page = context.new_page()
                    errors = []
                    page.on("pageerror", lambda error: errors.append(str(error)))
                    page.goto(entry, wait_until="load")
                    page.wait_for_timeout(150)
                    initial = page.evaluate("window.__wallpaperDebug()")
                    assert initial["canvasPixels"] <= 4_050_000
                    assert len(initial["particlePlanes"]) == 3
                    assert sum(initial["particlePlanes"]) == initial["particleCount"]
                    assert page.evaluate("""() => {
                        const layer = document.querySelector('.image-layer');
                        const rect = layer.getBoundingClientRect();
                        return getComputedStyle(layer).objectFit === 'cover' &&
                          rect.width >= innerWidth && rect.height >= innerHeight;
                    }""")
                    page.evaluate("""() => window.wallpaperPropertyListener.applyUserProperties({
                        quality:{value:1}, reducedmotion:{value:true}, parallaxintensity:{value:2}
                    })""")
                    page.wait_for_timeout(120)
                    reduced = page.evaluate("window.__wallpaperDebug()")
                    assert reduced["reducedMotion"] and reduced["particleCount"] == 0
                    assert reduced["canvasPixels"] <= 2_050_000
                    page.evaluate("""() => window.wallpaperPropertyListener.applyUserProperties({
                        reducedmotion:{value:false}, particles:{value:true}
                    })""")
                    page.wait_for_timeout(120)
                    assert page.evaluate("window.__wallpaperDebug().particleCount") > 0
                    assert not errors, errors
                finally:
                    context.close()
        finally:
            browser.close()
