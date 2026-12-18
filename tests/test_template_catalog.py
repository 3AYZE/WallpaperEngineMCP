"""Multi-format template regressions using disposable wallpaper roots only."""

from __future__ import annotations

import hashlib
import json
import struct
from pathlib import Path

import pytest

from wallpaper_engine import core, format_support, template_catalog, web_preview, web_wallpaper


@pytest.fixture
def isolated_templates(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    root = tmp_path / "myprojects"
    root.mkdir()
    monkeypatch.setenv("WALLPAPER_ENGINE_MYPROJECTS", str(root))
    monkeypatch.setenv("WALLPAPER_ENGINE_MCP_BACKUPS", str(root / "_backups"))
    monkeypatch.setenv("WALLPAPER_ENGINE_MCP_STATE_FILE", str(root / "_state" / "active.json"))
    core._clear_active_project()
    yield root
    core._clear_active_project()


def _sha(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def test_catalog_has_all_eleven_truthful_capabilities() -> None:
    items = template_catalog.list_wallpaper_templates()["templates"]
    assert len(items) == 11
    assert len({item["id"] for item in items}) == 11
    background = {item["id"] for item in items if item["status"] == "BACKGROUND_SUPPORTED"}
    assert background == {
        "2d_blank", "3d_blank", "web_blank", "web_interactive",
        "web_audio_visualizer", "web_clock",
    }
    assert {item["format"] for item in items} == {"2D Scene", "3D Scene", "Web", "Video"}
    assert template_catalog.list_wallpaper_templates("make an audio visualizer")["suggested"] == ["web_audio_visualizer"]
    assert template_catalog.list_wallpaper_templates("animated 2d parallax")["suggested"] == ["2d_parallax"]


@pytest.mark.parametrize("template,expected_format", [
    ("2d_blank", "2D Scene"), ("3d_blank", "3D Scene"),
    ("web_blank", "Web"), ("web_interactive", "Web"),
    ("web_audio_visualizer", "Web"), ("web_clock", "Web"),
])
def test_background_creation_isolated_validated_and_unchanged(
    isolated_templates: Path, template: str, expected_format: str,
) -> None:
    base = (template_catalog.SCENE_TEMPLATES / template if expected_format != "Web"
            else web_wallpaper.TEMPLATES / template.removeprefix("web_"))
    original = {p.relative_to(base).as_posix(): _sha(p) for p in base.rglob("*") if p.is_file()}
    result = template_catalog.create_wallpaper_from_template("fixture", "Isolated Test", template)
    assert result["created"] is True
    assert result["status"] == "COMPLETE"
    assert result["format"] == expected_format
    assert result["validation"]["valid"] is True
    assert result["background_mode"] is True and result["editorUsed"] is False
    assert Path(result["backup"]).is_dir()
    assert result["backupId"] == Path(result["backup"]).name
    created = isolated_templates / "fixture"
    assert sorted(p.relative_to(created).as_posix() for p in created.rglob("*") if p.is_file()) == sorted(original)
    assert {p.relative_to(base).as_posix(): _sha(p) for p in base.rglob("*") if p.is_file()} == original
    assert core.get_active_project()["activeProject"]["name"] == "fixture"
    assert core.diff_active_project()["differenceCount"] == 0
    assert core.validate_project("fixture")["details"]["wallpaperFormat"] == expected_format
    assert core.inspect_project("fixture")["formatInspection"]["format"] == expected_format
    if expected_format == "Web":
        inspected = web_wallpaper.validate_web_project("fixture")
        assert inspected["valid"] is True
        assert "style.css" in inspected["dependencies"]
        assert "wallpaper.js" in inspected["dependencies"]
    else:
        scene = json.loads((created / "scene.json").read_text(encoding="utf-8"))
        assert scene["objects"] == []
        if template == "3d_blank":
            assert scene["version"] == 5
        else:
            assert "version" not in scene  # Shipped 2D example omitted this field.


@pytest.mark.parametrize("template", [
    "2d_image_animation", "2d_parallax", "2d_particle_effects",
    "3d_model_showcase", "video_wallpaper",
])
def test_editor_required_templates_do_not_create_files(isolated_templates: Path, template: str) -> None:
    result = template_catalog.create_wallpaper_from_template("fixture", "Test", template)
    assert result["created"] is False and result["status"] == "EDITOR_REQUIRED"
    assert result["editorUsed"] is False
    assert list(isolated_templates.iterdir()) == []


def test_creation_rejects_overwrite_and_escape(isolated_templates: Path) -> None:
    with pytest.raises(ValueError):
        template_catalog.create_wallpaper_from_template("../escape", "bad", "3d_blank")
    with pytest.raises(ValueError):
        template_catalog.create_wallpaper_from_template("fixture", "", "2d_blank")
    with pytest.raises(ValueError):
        template_catalog.create_wallpaper_from_template("fixture", "title", "unknown")
    template_catalog.create_wallpaper_from_template("fixture", "Valid", "3d_blank")
    original = _sha(isolated_templates / "fixture" / "scene.json")
    with pytest.raises(FileExistsError):
        template_catalog.create_wallpaper_from_template("fixture", "Overwrite", "3d_blank")
    assert _sha(isolated_templates / "fixture" / "scene.json") == original


def test_native_template_rejects_unsafe_source_before_writes(
    isolated_templates: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    templates = tmp_path / "native"
    src = templates / "2d_blank"
    src.mkdir(parents=True)
    (src / "project.json").write_text('{"type":"scene","file":"scene.json"}', encoding="utf-8")
    (src / "scene.json").write_text('{"objects":[]}', encoding="utf-8")
    (src / "unexpected.txt").write_text("unexpected", encoding="utf-8")
    monkeypatch.setattr(template_catalog, "SCENE_TEMPLATES", templates)
    with pytest.raises(ValueError, match="unexpected or unsafe"):
        template_catalog.create_wallpaper_from_template("fixture", "Test", "2d_blank")
    assert list(isolated_templates.iterdir()) == []


def test_web_template_rejects_symlink_before_writes(
    isolated_templates: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    templates = tmp_path / "web"
    source = templates / "blank"
    source.mkdir(parents=True)
    outside = tmp_path / "outside.js"
    outside.write_text("external", encoding="utf-8")
    try:
        (source / "wallpaper.js").symlink_to(outside)
    except (OSError, NotImplementedError):
        pytest.skip("Symlinks unavailable without elevated Windows privileges")
    monkeypatch.setattr(web_wallpaper, "TEMPLATES", templates)
    with pytest.raises(ValueError, match="symbolic link"):
        web_wallpaper.create_web_project("fixture", "Test", "blank")
    assert list(isolated_templates.iterdir()) == []


def _box(kind: bytes, payload: bytes) -> bytes:
    return struct.pack(">I4s", len(payload) + 8, kind) + payload


def _small_mp4() -> bytes:
    mvhd = b"\x00\x00\x00\x00" + bytes(8) + struct.pack(">II", 1000, 4000)
    tkhd = bytearray(84)
    struct.pack_into(">II", tkhd, 76, 1920 << 16, 1080 << 16)
    mdhd = b"\x00\x00\x00\x00" + bytes(8) + struct.pack(">II", 30000, 120000)
    hdlr = bytes(8) + b"vide"
    stsd = bytes(4) + struct.pack(">I", 1) + struct.pack(">I4s", 16, b"avc1")
    stts = bytes(4) + struct.pack(">I", 1) + struct.pack(">II", 120, 1000)
    stbl = _box(b"stsd", stsd) + _box(b"stts", stts)
    mdia = _box(b"mdhd", mdhd) + _box(b"hdlr", hdlr) + _box(b"minf", _box(b"stbl", stbl))
    moov = _box(b"mvhd", mvhd) + _box(b"trak", _box(b"tkhd", tkhd) + _box(b"mdia", mdia))
    return _box(b"ftyp", b"isom\x00\x00\x00\x00isom") + _box(b"moov", moov)


def test_video_mp4_header_and_editor_boundary(isolated_templates: Path) -> None:
    project = isolated_templates / "video_fixture"
    project.mkdir()
    (project / "project.json").write_text('{"type":"video","file":"clip.mp4","title":"Video"}', encoding="utf-8")
    media = project / "clip.mp4"
    media.write_bytes(_small_mp4())
    inspect = format_support.inspect_video_file(media)
    assert inspect["videoInspection"] == "HEADER_PARSED", inspect
    assert inspect["resolution"] == [1920, 1080]
    assert inspect["durationSeconds"] == 4.0
    assert inspect["framerate"] == 30.0
    assert inspect["codecFourCC"] == "avc1"
    assert inspect["codecCompatibility"] == "UNVERIFIED"
    assert inspect["loopBehavior"] == "EDITOR_REQUIRED"
    assert core.validate_project("video_fixture")["details"]["wallpaperFormat"] == "Video"


def test_invalid_video_stays_unverified(isolated_templates: Path) -> None:
    media = isolated_templates / "broken.mp4"
    media.write_bytes(_box(b"ftyp", b"isom1234"))
    result = format_support.inspect_video_file(media)
    assert result["videoInspection"] == "UNVERIFIED"
    assert "missing MP4 ftyp/moov" in result["reason"]
    media.write_bytes(_box(b"ftyp", b"isom") + b"\x00\x00\xff\xffmoov")
    assert format_support.inspect_video_file(media)["videoInspection"] == "UNVERIFIED"


def test_application_read_only_without_executing_binary(isolated_templates: Path) -> None:
    project = isolated_templates / "app_fixture"
    project.mkdir()
    (project / "project.json").write_text('{"type":"application","file":"demo.exe","title":"App"}', encoding="utf-8")
    binary = project / "demo.exe"
    binary.write_bytes(b"MZ" + bytes(50))
    original = _sha(binary)
    report = core.validate_project("app_fixture")
    assert report["valid"], report
    assert report["details"]["wallpaperFormat"] == "Application"
    assert report["details"]["structureSupport"] == "application_read_only_no_execution"
    assert _sha(binary) == original


@pytest.mark.parametrize("template", ["web_interactive", "web_audio_visualizer", "web_clock"])
def test_new_web_template_offscreen_preview(isolated_templates: Path, template: str) -> None:
    pytest.importorskip("playwright.sync_api")
    if web_preview._browser_executable() is None:
        pytest.skip("No verified local Chromium browser for offscreen preview")
    template_catalog.create_wallpaper_from_template("fixture", "Disposable", template)
    report = web_preview.preview_web_project()
    assert report["status"] == "pass", report
    assert report["background_mode"] is True
    assert report["wallpaperEngineUsed"] is False
    assert report["physicalInputUsed"] is False
    assert [view["viewport"] for view in report["viewports"]] == ["1920x1080", "2560x1080"]
    for view in report["viewports"]:
        assert view["passed"] is True, view
        assert not view["consoleErrors"], view
        assert not view["failedRequests"], view
        assert view["checks"]["animationAdvanced"] is True, view
        assert view["checks"]["propertiesCallable"] is True, view
        assert view["checks"]["mockAudioCallable"] is True, view
    assert core.diff_active_project()["differenceCount"] == 0
