"""Disposable, background-only Web wallpaper integration and safety tests."""

from __future__ import annotations

import hashlib
import json
from pathlib import Path

import pytest

from wallpaper_engine import core
from wallpaper_engine import web_preview, web_wallpaper


@pytest.fixture
def web_root(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    root = tmp_path / "myprojects"
    root.mkdir()
    monkeypatch.setenv("WALLPAPER_ENGINE_MYPROJECTS", str(root))
    monkeypatch.setenv("WALLPAPER_ENGINE_MCP_BACKUPS", str(root / "_mcp_backups"))
    monkeypatch.setenv("WALLPAPER_ENGINE_MCP_STATE_FILE", str(root / "_mcp_state" / "active.json"))
    core._clear_active_project()
    yield root
    core._clear_active_project()


def _created(root: Path) -> Path:
    result = web_wallpaper.create_web_project("night_test", "Disposable Night")
    assert result["created"] is True
    assert result["validation"]["valid"] is True
    assert result["backup"] and Path(result["backup"]).is_dir()
    assert set(result["files"]) == {"project.json", "index.html", "wallpaper.js", "style.css"}
    return root / "night_test"


def test_web_create_inspect_and_validation(web_root: Path) -> None:
    project = _created(web_root)
    data = web_wallpaper.inspect_web_project()
    assert data["metadata"]["type"] == "web"
    assert data["webValidation"]["valid"] is True
    assert set(data["webValidation"]["dependencies"]) == {"style.css", "wallpaper.js"}
    assert core.diff_active_project()["differenceCount"] == 0
    assert project.joinpath("project.json").exists()


def test_web_edits_are_atomic_and_invalid_references_roll_back(web_root: Path) -> None:
    project = _created(web_root)
    entry = project / "index.html"
    baseline = entry.read_bytes()
    content = baseline.decode("utf-8")
    changed = web_wallpaper.edit_web_project([{"path": "index.html", "content": content + "\n<!-- offline -->\n"}])
    assert changed["edited"] is True
    assert changed["validation"]["valid"] is True
    assert core.diff_active_project()["differenceCount"] == 1

    current = entry.read_bytes()
    broken = web_wallpaper.edit_web_project([{"path": "index.html", "content": current.decode() + '\n<script src="missing.js"></script>\n'}])
    assert broken["edited"] is False
    assert broken["rolledBack"] is True
    assert broken["reason"] == "post_edit_validation_failed"
    assert entry.read_bytes() == current
    assert core.validate_active_project()["valid"] is True


def test_web_protects_paths_binaries_and_project_identity(web_root: Path) -> None:
    project = _created(web_root)
    with pytest.raises(FileExistsError):
        web_wallpaper.create_web_project("night_test", "Overwrite")
    with pytest.raises(ValueError, match="simple new directory"):
        web_wallpaper.create_web_project("../outside", "Unsafe")
    with pytest.raises(PermissionError):
        web_wallpaper.edit_web_project([{"path": "../outside.js", "content": "x"}])
    with pytest.raises(PermissionError):
        web_wallpaper.edit_web_project([{"path": "shaders/x.dxs", "content": "x"}])

    metadata = json.loads((project / "project.json").read_text(encoding="utf-8"))
    metadata["file"] = "other.html"
    with pytest.raises(ValueError, match="cannot change Web type or mainFile"):
        web_wallpaper.edit_web_project([{"path": "project.json", "content": json.dumps(metadata)}])
    assert core.diff_active_project()["differenceCount"] == 0


def test_web_sha_preconditions_and_backup_restore(web_root: Path) -> None:
    project = _created(web_root)
    before = (project / "wallpaper.js").read_bytes()
    wrong_hash = hashlib.sha256(b"outdated content").hexdigest()
    with pytest.raises(RuntimeError, match="edit race detected"):
        web_wallpaper.edit_web_project([{"path": "wallpaper.js", "content": "// change", "expected_sha256": wrong_hash}])
    assert (project / "wallpaper.js").read_bytes() == before

    updated = web_wallpaper.edit_web_project([{"path": "wallpaper.js", "content": before.decode() + "\n// safe test\n"}])
    assert updated["edited"] is True
    restored = core.restore_active_project_backup(updated["backupId"])
    assert restored["restored"] is True
    assert (project / "wallpaper.js").read_bytes() == before
    assert core.validate_active_project()["valid"] is True


def test_headless_preview_is_offscreen_and_responsive(web_root: Path) -> None:
    pytest.importorskip("playwright.sync_api")
    if web_preview._browser_executable() is None:
        pytest.skip("No installed local Edge/Chrome executable for offscreen preview")
    _created(web_root)
    result = web_preview.preview_web_project()
    assert result["status"] == "pass", result
    assert result["background_mode"] is True
    assert result["wallpaperEngineUsed"] is False
    assert result["physicalInputUsed"] is False
    assert [item["viewport"] for item in result["viewports"]] == ["1920x1080", "2560x1080"]
    for item in result["viewports"]:
        assert item["passed"] is True, item
        assert Path(item["screenshot"]).is_file()
        assert not item["consoleErrors"]
        assert not item["failedRequests"]
        assert item["checks"]["animationAdvanced"] is True
        assert item["checks"]["propertiesCallable"] is True
        assert item["checks"]["mockAudioCallable"] is True
    assert core.diff_active_project()["differenceCount"] == 0


def test_headless_preview_blocks_page_network_and_websockets(web_root: Path) -> None:
    pytest.importorskip("playwright.sync_api")
    if web_preview._browser_executable() is None:
        pytest.skip("No installed local Edge/Chrome executable for offscreen preview")
    project = _created(web_root)
    script = (project / "wallpaper.js").read_text(encoding="utf-8")
    updated = web_wallpaper.edit_web_project([{
        "path": "wallpaper.js",
        "content": script + "\nsetTimeout(() => {\n"
        "  fetch('https://example.invalid/blocked').catch(() => {});\n"
        "  const ws = new WebSocket('wss://example.invalid/blocked');\n"
        "  ws.onerror = () => {};\n"
        "}, 100);\n",
    }])
    assert updated["edited"] is True
    preview = web_preview.preview_web_project()
    assert preview["status"] == "fail", preview
    for viewport in preview["viewports"]:
        assert any("blocked external" in item for item in viewport["failedRequests"])
        assert any("blocked WebSocket" in item for item in viewport["failedRequests"])
    assert preview["physicalInputUsed"] is False


def test_headless_preview_reports_browser_errors_as_structured_results(monkeypatch: pytest.MonkeyPatch) -> None:
    def fail():
        raise RuntimeError("disposable browser startup failure")

    monkeypatch.setattr(web_preview, "_run_headless_preview", fail)
    response = web_preview.preview_web_project()
    assert response["status"] == "preview_failed"
    assert response["reason"] == "headless_preview_error"
    assert "disposable browser startup failure" in response["error"]
    assert response["physicalInputUsed"] is False
