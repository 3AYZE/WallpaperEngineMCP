"""Background-only 2D image authoring: isolated fixture images and real browser smoke test."""

from __future__ import annotations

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


def source(tmp_path: Path, name: str, kind: str, *, animated: bool = False) -> Path:
    output = tmp_path / name
    img = Image.new("RGB", (80, 50), "#273d66")
    if animated:
        img.save(output, format=kind, save_all=True,
                 append_images=[Image.new("RGB",(80,50),"#95b7d7")], duration=100, loop=0)
    else:
        img.save(output, format=kind)
    return output


def test_image_sources_formats_layers_and_backup(isolated: Path, tmp_path: Path) -> None:
    assets = [source(tmp_path,"sky.png","PNG"), source(tmp_path,"mountain.jpg","JPEG"),
              source(tmp_path,"fog.webp","WEBP"), source(tmp_path,"spark.gif","GIF",animated=True)]
    original_hashes = [hashlib.sha256(p.read_bytes()).hexdigest() for p in assets]
    result = image_wallpaper.create_image_wallpaper(
        "fixture_2d", "Fixture 2D", [str(p) for p in assets],
        preset="anime", atmosphere="snow",
        settings={"particlecount": 100, "maxfps": 30, "audioreactive": True},
    )
    assert result["created"] is True
    assert result["projectType"] == "web"
    assert result["sceneV5Authoring"] == "EDITOR_REQUIRED"
    assert result["validation"]["valid"]
    assert result["imageLayers"] == 4
    assert result["assetInfo"][3]["animated"]
    assert all(result["files"])
    assert Path(result["backup"]).is_dir()
    assert core.diff_active_project()["differenceCount"] == 0
    metadata = json.loads((isolated/"fixture_2d"/"project.json").read_text())
    props = metadata["general"]["properties"]
    assert props["snow"]["value"] is True and props["rain"]["value"] is False
    assert props["particlecount"]["value"] == 100
    assert props["maxfps"]["value"] == 30
    config = (isolated/"fixture_2d"/"image-settings.js").read_text(encoding="utf-8")
    assert config.startswith("window.__wallpaperInitialProperties = Object.freeze(")
    assert '"particlecount": 100' in config and '"snow": true' in config
    check = web_wallpaper.validate_web_project("fixture_2d")
    assert check["valid"], check
    assert len([p for p in check["dependencies"] if p.startswith("assets/")]) == 4
    assert [hashlib.sha256(p.read_bytes()).hexdigest() for p in assets] == original_hashes


@pytest.mark.parametrize("preset", ["cinematic", "anime", "nature", "minimalist"])
def test_preset_defaults_written_for_browser_and_wallpaper_engine(
    isolated: Path, tmp_path: Path, preset: str,
) -> None:
    image = source(tmp_path, "sky.png", "PNG")
    name = f"preset_{preset}"
    result = image_wallpaper.create_image_wallpaper(name, "Preset", [str(image)], preset=preset)
    assert result["projectType"] == "web" and result["validation"]["valid"]
    data = json.loads((isolated/name/"project.json").read_text(encoding="utf-8"))
    setting_source = (isolated/name/"image-settings.js").read_text(encoding="utf-8")
    prefix = "window.__wallpaperInitialProperties = Object.freeze("
    assert setting_source.startswith(prefix) and setting_source.endswith(");\n")
    runtime = json.loads(setting_source[len(prefix):-3])
    assert runtime == {k: v["value"] for k, v in data["general"]["properties"].items()}
    assert runtime["particlecount"] == image_wallpaper.PRESETS[preset]["particlecount"]
    assert (isolated/name/"index.html").read_text().index("image-settings.js") < (
        isolated/name/"index.html").read_text().index("wallpaper.js")


def test_animated_webp_and_invalid_viewports(isolated: Path, tmp_path: Path) -> None:
    image = source(tmp_path, "animated.webp", "WEBP", animated=True)
    result = image_wallpaper.create_image_wallpaper("animated_webp", "Animated", [str(image)])
    assert result["assetInfo"][0]["animated"] is True
    assert result["assetInfo"][0]["frames"] == 2
    for viewports in ([], [[7681, 1080]], [[1920, 1080], [3840, 4320]], [[True, 1080]],
                      [[1920, 1080]] * 5):
        response = web_preview.preview_web_project(viewports)
        assert response["status"] == "preview_failed"
        assert "viewports must contain" in response["error"]


def test_image_asset_validation_detects_missing_file(isolated: Path, tmp_path: Path) -> None:
    image = source(tmp_path, "layer.png", "PNG")
    image_wallpaper.create_image_wallpaper("damaged_fixture", "Test", [str(image)])
    (isolated / "damaged_fixture" / "assets" / "layer_0.png").unlink()
    result = web_wallpaper.validate_web_project("damaged_fixture")
    assert not result["valid"]
    assert any("missing local dependency" in error for error in result["errors"])


def test_reject_bad_inputs_before_project_creation(isolated: Path, tmp_path: Path) -> None:
    valid = source(tmp_path, "valid.png", "PNG")
    bad = tmp_path / "bad.png"
    bad.write_bytes(b"not an image")
    invalids = [
        [str(bad)],
        ["../outside.png"],
        [str(valid)]*7,
    ]
    for i, paths in enumerate(invalids):
        with pytest.raises((ValueError, PermissionError)):
            image_wallpaper.create_image_wallpaper(f"bad_{i}", "Bad", paths)
        assert not (isolated / f"bad_{i}").exists()
    with pytest.raises(ValueError, match="unknown effect setting"):
        image_wallpaper.create_image_wallpaper("bad_settings","Bad",[str(valid)],settings={"arbitrary":999})
    with pytest.raises(ValueError, match="only one atmospheric"):
        image_wallpaper.create_image_wallpaper("bad_modes","Bad",[str(valid)],
                                                settings={"rain":True,"snow":True})
    with pytest.raises(ValueError, match="image extension"):
        fake = tmp_path / "fake.jpg"
        fake.write_bytes(valid.read_bytes())
        image_wallpaper.create_image_wallpaper("bad_type","Bad",[str(fake)])
    image_wallpaper.create_image_wallpaper("existing","First",[str(valid)])
    with pytest.raises(FileExistsError):
        image_wallpaper.create_image_wallpaper("existing","Do not overwrite",[str(valid)])


def test_image_preview_three_viewports(isolated: Path, tmp_path: Path) -> None:
    pytest.importorskip("playwright.sync_api")
    if web_preview._browser_executable() is None:
        pytest.skip("headless Chromium executable unavailable")
    images = [source(tmp_path,"background.png","PNG"),
              source(tmp_path,"foreground.webp","WEBP")]
    created = image_wallpaper.create_image_wallpaper(
        "image_preview", "Disposable Image Demo", [str(i) for i in images],
        preset="cinematic", atmosphere="rain", settings={"particlecount":40},
    )
    assert created["validation"]["valid"]
    report = web_preview.preview_web_project(
        [[1920,1080],[2560,1080],[3840,2160]]
    )
    assert report["status"] == "pass", report
    assert [v["viewport"] for v in report["viewports"]] == [
        "1920x1080", "2560x1080", "3840x2160"
    ]
    for viewport in report["viewports"]:
        assert viewport["passed"], viewport
        assert not viewport["consoleErrors"]
        assert not viewport["failedRequests"]
        assert not viewport["layout"]["missingImages"]
        assert viewport["checks"]["animationAdvanced"]
        assert viewport["checks"]["parallaxMoved"]
        assert viewport["checks"]["propertiesCallable"]
        assert viewport["checks"]["mockAudioCallable"]
        assert viewport["checks"]["initialSettingsApplied"]
        assert Path(viewport["screenshot"]).exists()
    assert core.diff_active_project()["differenceCount"] == 0
