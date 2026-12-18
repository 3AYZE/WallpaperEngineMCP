"""Disposable V1.4 Web layer authoring and rendering regression checks."""
from __future__ import annotations

import hashlib
import json
import os
import subprocess
from pathlib import Path

import pytest
from PIL import Image

from wallpaper_engine import core, web_wallpaper
from wallpaper_engine import layer_authoring as layers
from wallpaper_engine.layer_preview import preview_web_layers
from wallpaper_engine.web_preview import _browser_executable


@pytest.fixture
def project(tmp_path, monkeypatch):
    root = tmp_path / "projects"
    root.mkdir()
    monkeypatch.setenv("WALLPAPER_ENGINE_MYPROJECTS", str(root))
    monkeypatch.setenv("WALLPAPER_ENGINE_MCP_BACKUPS", str(root / "_backups"))
    monkeypatch.setenv("WALLPAPER_ENGINE_MCP_STATE_FILE", str(root / "_state" / "active.json"))
    core._clear_active_project()
    web_wallpaper.create_web_project("layer_fixture", "Layer QA")
    target = root / "layer_fixture"
    yield target
    core._clear_active_project()


def text_layer(name="Caption", **kwargs):
    return {"id": name, "type": "text", "text": "Editable caption", "x": 100, "y": 100,
            "width": 320, "height": 80, **kwargs}


def shape_layer(name="Badge", **kwargs):
    return {"id": name, "type": "shape", "width": 100, "height": 100,
            "x": 100, "y": 100, "shape": {"kind": "rect", "fill": "#FF0000",
            "stroke": "#FFFFFF", "strokeWidth": 0}, **kwargs}


def test_enable_add_edit_move_parent_connectors_and_restore(project):
    previous = (project / "index.html").read_bytes()
    enabled = layers.enable_web_layers()
    assert enabled["edited"] and enabled["validation"]["valid"]
    assert (project / "index.html").read_bytes() != previous
    assert (project / layers.RUNTIME_CSS).exists()
    with pytest.raises(FileExistsError):
        layers.enable_web_layers()
    initial = layers.inspect_web_layers()
    assert initial["layerCount"] == 0
    edits = [{"op": "add", "layer": shape_layer()},
             {"op": "add", "layer": text_layer(parentId="Badge", keyframes=[
                 {"atMs": 0, "opacity": 0, "reveal": 0},
                 {"atMs": 1000, "opacity": 1, "reveal": 1, "ease": "easeInOut"}])},
             {"op": "add", "layer": {"id": "Leader", "type": "connector",
                 "shape": {"kind": "line", "stroke": "#FFFFFF", "strokeWidth": 3,
                           "fromId": "Caption", "toId": "Badge"}}}]
    result = layers.edit_web_layers(edits, expected_sha256=initial["sha256"])
    assert result["edited"] and result["validation"]["valid"]
    info = layers.inspect_web_layers()
    assert info["layerCount"] == 3
    assert info["scene"]["layers"][1]["parentId"] == "Badge"
    assert (project / layers.DATA_JS).read_text(encoding="utf-8") == layers._scene_js(info["scene"])
    moved = layers.edit_web_layers([{"op": "move", "id": "Leader", "index": 0},
                                    {"op": "visibility", "id": "Caption", "visible": False},
                                    {"op": "update", "id": "Badge", "changes": {"rotation": 45}}])
    assert moved["edited"]
    assert layers.inspect_web_layers()["scene"]["layers"][0]["id"] == "Leader"
    restored = layers.restore_web_layer_checkpoint(moved["backupId"])
    assert restored["restored"] and restored["validation"]["valid"]
    assert layers.inspect_web_layers()["scene"]["layers"][0]["id"] == "Badge"


def test_validation_and_race_protection(project):
    layers.enable_web_layers()
    original = (project / layers.CONFIG).read_bytes()
    bad_scenes = [
        [{"op": "add", "layer": text_layer(id="not valid")}],
        [{"op": "add", "layer": text_layer(scale=float("nan"))}],
        [{"op": "add", "layer": text_layer(keyframes=[{"atMs": 0}, {"atMs": 0}])}],
        [{"op": "add", "layer": text_layer(parentId="Missing")}],
        [{"op": "add", "layer": text_layer(dynamicText={"values": ["a"], "intervalMs": 0})}],
    ]
    for operations in bad_scenes:
        with pytest.raises((ValueError, TypeError)):
            layers.edit_web_layers(operations)
        assert (project / layers.CONFIG).read_bytes() == original
    with pytest.raises(RuntimeError, match="sha256"):
        layers.edit_web_layers([{"op": "add", "layer": text_layer()}],
                               expected_sha256="0" * 64)
    assert (project / layers.CONFIG).read_bytes() == original
    with pytest.raises(ValueError, match="cycle"):
        layers.edit_web_layers([{"op": "add", "layer": shape_layer("A", parentId="B")},
                                {"op": "add", "layer": shape_layer("B", parentId="A")}])
    assert (project / layers.CONFIG).read_bytes() == original
    data = project / layers.DATA_JS
    data.write_text("window.__mcpLayerScene={};", encoding="utf-8")
    with pytest.raises(RuntimeError, match="differ"):
        layers.inspect_web_layers()


def test_png_svg_import_replace_and_binary_restore(project, tmp_path):
    layers.enable_web_layers()
    source = tmp_path / "overlay.png"
    Image.new("RGBA", (12, 12), (255, 0, 0, 0)).save(source)
    added = layers.import_web_layer_asset(str(source))
    assert added["imported"]
    assert (project / added["source"]).read_bytes() == source.read_bytes()
    layers.edit_web_layers([{"op": "add", "layer": {"id": "Overlay", "type": "image",
        "source": added["source"], "x": 120, "y": 100, "width": 100, "height": 100}}])
    before = (project / added["source"]).read_bytes()
    Image.new("RGBA", (12, 12), (0, 0, 255, 128)).save(source)
    with pytest.raises(RuntimeError, match="expected_sha256"):
        layers.import_web_layer_asset(str(source))
    replaced = layers.import_web_layer_asset(str(source), expected_sha256=added["sha256"])
    assert replaced["imported"]
    assert (project / added["source"]).read_bytes() != before
    assert layers.restore_web_layer_checkpoint(replaced["backupId"])["restored"]
    assert (project / added["source"]).read_bytes() == before
    svg = tmp_path / "vector.svg"
    svg.write_text('<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 10 10">'
                   '<path d="M0 0 L10 10" stroke="#fff"/></svg>', encoding="utf-8")
    assert layers.import_web_layer_asset(str(svg))["imported"]
    svg.write_text('<svg xmlns="http://www.w3.org/2000/svg"><script>alert(1)</script></svg>')
    with pytest.raises(ValueError, match="unsafe SVG"):
        layers.import_web_layer_asset(str(svg), name="malicious.svg")
    opaque = tmp_path / "opaque.png"
    Image.new("RGB", (4, 4), "red").save(opaque)
    with pytest.raises(ValueError, match="alpha channel"):
        layers.import_web_layer_asset(str(opaque))


def test_preview_arguments_reject_outside_reference(project, tmp_path):
    layers.enable_web_layers()
    with pytest.raises(ValueError, match="timestamps"):
        preview_web_layers(timestamps_ms=[-1])
    with pytest.raises(ValueError, match="viewports"):
        preview_web_layers(viewports=[[7680, 4320]])
    outside = tmp_path / "other.png"
    Image.new("RGB", (640, 480)).save(outside)
    with pytest.raises(PermissionError):
        preview_web_layers(timestamps_ms=[0], viewports=[[640, 480]],
                           reference_frames={"640x480@0": str(outside)})


def test_managed_asset_directory_link_rejected_before_mutation(project, tmp_path):
    layers.enable_web_layers()
    checkpoint = core.backup_active_project()["backupId"]
    source = tmp_path / "overlay.png"
    Image.new("RGBA", (8, 8), (255, 0, 0, 0)).save(source)
    other = tmp_path / "unrelated_assets"
    other.mkdir()
    sentinel = other / "keep.txt"
    sentinel.write_text("untouched", encoding="utf-8")
    link = project / layers.DIR / "assets"
    junction = False
    try:
        os.symlink(other, link, target_is_directory=True)
    except (OSError, NotImplementedError) as exc:
        if os.name != "nt":
            pytest.skip(f"cannot create directory link: {exc}")
        result = subprocess.run(["cmd", "/c", "mklink", "/J", str(link), str(other)],
                                capture_output=True, text=True, check=False)
        if result.returncode:
            pytest.skip(f"cannot create directory junction: {result.stderr or result.stdout}")
        junction = True
    try:
        with pytest.raises(PermissionError, match="links or junctions"):
            layers.import_web_layer_asset(str(source))
        with pytest.raises(PermissionError, match="links or junctions"):
            layers.restore_web_layer_checkpoint(checkpoint)
        assert sentinel.read_text(encoding="utf-8") == "untouched"
        assert not (other / "overlay.png").exists()
    finally:
        if junction and link.exists():
            os.rmdir(link)


@pytest.mark.skipif(not _browser_executable(), reason="No local Chromium browser")
def test_layer_browser_reveal_geometry_reduced_motion_and_reference(project):
    pytest.importorskip("playwright")
    layers.enable_web_layers(width=640, height=480)
    result = layers.edit_web_layers([{"op": "add", "layer": shape_layer(keyframes=[
        {"atMs": 0, "x": 100, "reveal": 0},
        {"atMs": 1000, "x": 300, "reveal": 1, "ease": "linear"}])}])
    assert result["edited"]
    try:
        qa = preview_web_layers(timestamps_ms=[0, 500, 1000], viewports=[[640, 480]])
    except Exception as exc:
        pytest.skip(f"Chromium startup unavailable: {exc}")
    assert qa["status"] == "captured" and len(qa["captures"]) == 3
    assert not any(c["pageErrors"] or c["assetFailures"] or c["blockedRequests"]
                   for c in qa["captures"])
    paths = [Path(c["file"]) for c in qa["captures"]]
    assert len({hashlib.sha256(p.read_bytes()).hexdigest() for p in paths}) == 3
    reduced = preview_web_layers(timestamps_ms=[0], viewports=[[640, 480]], reduced_motion=True,
        reference_frames={"640x480@0": str(paths[-1])})
    # The host template has independent animation; tolerate background variation
    # while checking the authored layer reaches its final position and reveal.
    assert reduced["captures"][0]["referenceDifference"]["meanAbsoluteChannelDifference"] < 0.2
    with Image.open(reduced["captures"][0]["file"]) as image:
        r, g, b = image.convert("RGB").getpixel((300, 100))
        assert r > 180 and g < 80 and b < 80
    wide = preview_web_layers(timestamps_ms=[1000],
                              viewports=[[1920, 1080], [2560, 1080]])
    assert wide["status"] == "captured" and len(wide["captures"]) == 2
    assert not any(c["pageErrors"] or c["assetFailures"] or c["blockedRequests"]
                   for c in wide["captures"])
