"""Template editing validation; isolated roots only, no desktop or editor calls."""

from __future__ import annotations

import hashlib
import json
from pathlib import Path

import pytest
from PIL import Image

from wallpaper_engine import application, core, image_wallpaper, template_catalog, web_preview, web_wallpaper


@pytest.fixture
def isolated(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    root = tmp_path / "myprojects"
    root.mkdir()
    monkeypatch.setenv("WALLPAPER_ENGINE_MYPROJECTS", str(root))
    monkeypatch.setenv("WALLPAPER_ENGINE_MCP_BACKUPS", str(root / "_backups"))
    monkeypatch.setenv("WALLPAPER_ENGINE_MCP_STATE_FILE", str(root / "_state" / "active.json"))
    core._clear_active_project()
    yield root
    core._clear_active_project()


@pytest.mark.parametrize("template,property_name,value", [
    ("web_interactive", "parallax", False),
    ("web_clock", "seconds", False),
    ("web_audio_visualizer", "sensitivity", 1.5),
    ("web_interactive", "glow", 0.3),
])
def test_web_templates_edit_declared_settings_with_backup(
    isolated: Path, template: str, property_name: str, value: object,
) -> None:
    template_catalog.create_wallpaper_from_template("fixture", "Before", template)
    project = isolated / "fixture"
    old = json.loads((project / "project.json").read_text())
    previous = old["general"]["properties"].copy()
    result = web_wallpaper.edit_template_settings({property_name: value})
    assert result["edited"] is True and result["validation"]["valid"]
    assert result["webValidation"]["valid"]
    assert result["changedPaths"] == ["project.json"]
    assert result["changes"][property_name]["after"] == value
    assert result["backupId"]
    new = json.loads((project / "project.json").read_text())
    assert new["general"]["properties"][property_name]["value"] == value
    assert all(new["general"]["properties"][name] == declaration
               for name, declaration in previous.items() if name != property_name)
    assert core.restore_active_project_backup(result["backupId"])["restored"]
    assert json.loads((project / "project.json").read_text()) == old


def test_template_edit_rejects_invalid_types_ranges_nan_and_unknown(isolated: Path) -> None:
    template_catalog.create_wallpaper_from_template("fixture", "Before", "web_interactive")
    path = isolated / "fixture" / "project.json"
    before = path.read_bytes()
    for settings in ({"glow": 2}, {"glow": float("nan")}, {"glow": float("inf")},
                     {"glow": True}, {"parallax": 1}, {"other": False},
                     {"glow": .3, "other": 5}):
        with pytest.raises(ValueError):
            web_wallpaper.edit_template_settings(settings)
    assert path.read_bytes() == before
    assert core.diff_active_project()["differenceCount"] == 0


def test_image_settings_remain_in_sync_and_atomic(isolated: Path, tmp_path: Path) -> None:
    image = tmp_path / "sky.png"
    Image.new("RGB", (64, 64), "navy").save(image)
    image_wallpaper.create_image_wallpaper("fixture", "Image", [str(image)])
    root = isolated / "fixture"
    base_asset = hashlib.sha256((root / "assets" / "layer_0.png").read_bytes()).hexdigest()
    changed = web_wallpaper.edit_template_settings(
        {"particlecount": 25, "parallaxintensity": .5, "reducedmotion": True})
    assert changed["edited"] and changed["validation"]["valid"]
    assert set(changed["changedPaths"]) == {"project.json", "image-settings.js"}
    props = json.loads((root / "project.json").read_text())["general"]["properties"]
    source = (root / "image-settings.js").read_text()
    prefix = web_wallpaper.IMAGE_SETTINGS_PREFIX
    defaults = json.loads(source[len(prefix):-3])
    assert defaults == {name: entry["value"] for name, entry in props.items()}
    assert defaults["particlecount"] == 25 and defaults["reducedmotion"] is True
    assert hashlib.sha256((root / "assets" / "layer_0.png").read_bytes()).hexdigest() == base_asset
    assert core.restore_active_project_backup(changed["backupId"])["restored"]
    assert "\"particlecount\": 25" not in (root / "image-settings.js").read_text()


def test_image_preview_mismatch_fails_closed(isolated: Path, tmp_path: Path) -> None:
    image = tmp_path / "sky.png"
    Image.new("RGB", (64, 64)).save(image)
    image_wallpaper.create_image_wallpaper("fixture", "Image", [str(image)])
    path = isolated / "fixture" / "image-settings.js"
    path.write_text("// unknown custom bootstrap\n")
    before = (isolated / "fixture" / "project.json").read_bytes()
    with pytest.raises(ValueError, match="unknown initialization"):
        web_wallpaper.edit_template_settings({"particlecount": 15})
    assert (isolated / "fixture" / "project.json").read_bytes() == before


def test_template_edits_reject_stale_sha(isolated: Path) -> None:
    template_catalog.create_wallpaper_from_template("fixture", "Before", "web_clock")
    edits = web_wallpaper.prepare_template_setting_edits({"seconds": False})["edits"]
    path = isolated / "fixture" / "project.json"
    path.write_bytes(path.read_bytes() + b"\n")
    with pytest.raises(RuntimeError, match="race detected"):
        core.write_active_project_files(edits)
    assert json.loads(path.read_text())["general"]["properties"]["seconds"]["value"] is True


def test_goal_planner_applies_web_settings_with_exact_semantic_diff(isolated: Path) -> None:
    template_catalog.create_wallpaper_from_template("fixture", "Interactive", "web_interactive")
    plan = application.plan_project_changes("Set glow to 0.3 and disable parallax.")
    edits = [o for o in plan["plannedOperations"] if o["operation"] == "set_web_property"]
    assert len(edits) == 2 and all(o["capability"] == "BACKGROUND_SUPPORTED" for o in edits)
    result = application.apply_project_plan(plan["planId"])
    assert result["overall"] == "COMPLETE", result
    assert result["postApplyVerification"]["semanticMatchesPlan"] is True
    assert result["actuallyChangedFiles"] == ["project.json"]
    values = json.loads((isolated / "fixture" / "project.json").read_text())["general"]["properties"]
    assert values["glow"]["value"] == .3 and values["parallax"]["value"] is False


def test_goal_plan_image_sync_and_stale_rejection(isolated: Path, tmp_path: Path) -> None:
    image = tmp_path / "sky.png"
    Image.new("RGB", (64, 64)).save(image)
    image_wallpaper.create_image_wallpaper("fixture", "Image", [str(image)])
    plan = application.plan_project_changes("Set animation speed to 0.6.")
    assert plan["risk"]["level"] in {"LOW", "MEDIUM"}
    result = application.apply_project_plan(plan["planId"])
    assert result["overall"] == "COMPLETE", result
    assert set(result["actuallyChangedFiles"]) == {"project.json", "image-settings.js"}
    next_plan = application.plan_project_changes("Disable particles.")
    path = isolated / "fixture" / "project.json"
    path.write_bytes(path.read_bytes() + b"\n")
    rejected = application.apply_project_plan(next_plan["planId"])
    assert rejected["status"] == "project_changed" and not rejected["changed"]


def test_native_scene_settings_are_explicitly_schema_gated(isolated: Path) -> None:
    template_catalog.create_wallpaper_from_template("fixture", "Scene", "3d_blank")
    before = (isolated / "fixture" / "scene.json").read_bytes()
    with pytest.raises(ValueError, match="Web wallpaper"):
        web_wallpaper.edit_template_settings({"glow": .3})
    assert (isolated / "fixture" / "scene.json").read_bytes() == before
    catalog = template_catalog.list_wallpaper_templates()["templates"]
    assert next(t for t in catalog if t["id"] == "3d_blank")["editing"]["nativeSceneV5Objects"] == "SCHEMA_GATED"


def test_combined_title_and_web_settings_share_one_transaction(isolated: Path) -> None:
    template_catalog.create_wallpaper_from_template("fixture", "Old", "web_interactive")
    plan = application.plan_project_changes(
        "Set project title to New Title and set glow to 0.3 and disable parallax."
    )
    assert plan["filesExpectedToChange"] == ["project.json"]
    result = application.apply_project_plan(plan["planId"])
    assert result["overall"] == "COMPLETE", result
    assert result["postApplyVerification"]["semanticMatchesPlan"]
    assert result["actuallyChangedFiles"] == ["project.json"]
    data = json.loads((isolated / "fixture" / "project.json").read_text())
    assert data["title"] == "New Title"
    assert data["general"]["properties"]["glow"]["value"] == .3
    assert data["general"]["properties"]["parallax"]["value"] is False


def test_multiple_image_settings_with_title_are_synchronized_once(
    isolated: Path, tmp_path: Path,
) -> None:
    image = tmp_path / "sky.png"
    Image.new("RGB", (64, 64)).save(image)
    image_wallpaper.create_image_wallpaper("fixture", "Old", [str(image)])
    plan = application.plan_project_changes(
        "Set title to Night and set animation speed to 0.6 and set parallax intensity to 0.4."
    )
    assert set(plan["filesExpectedToChange"]) == {"project.json", "image-settings.js"}
    result = application.apply_project_plan(plan["planId"])
    assert result["overall"] == "COMPLETE", result
    assert result["postApplyVerification"]["semanticMatchesPlan"]
    data = json.loads((isolated / "fixture" / "project.json").read_text())
    bootstrap = (isolated / "fixture" / "image-settings.js").read_text()
    values = json.loads(bootstrap[len(web_wallpaper.IMAGE_SETTINGS_PREFIX):-3])
    assert data["title"] == "Night"
    assert values["motionspeed"] == .6
    assert values["parallaxintensity"] == .4


def test_noop_template_edit_does_not_write_or_backup(isolated: Path) -> None:
    template_catalog.create_wallpaper_from_template("fixture", "Interactive", "web_interactive")
    before = (isolated / "fixture" / "project.json").read_bytes()
    current = json.loads(before)["general"]["properties"]["glow"]["value"]
    result = web_wallpaper.edit_template_settings({"glow": current})
    assert result["edited"] is False and result["changedPaths"] == []
    assert (isolated / "fixture" / "project.json").read_bytes() == before


def test_conflicting_goal_values_fail_closed(isolated: Path) -> None:
    template_catalog.create_wallpaper_from_template("fixture", "Interactive", "web_interactive")
    before = (isolated / "fixture" / "project.json").read_bytes()
    with pytest.raises(ValueError, match="conflicting"):
        application.plan_project_changes("Set glow to 0.3 and set glow to 0.7.")
    assert (isolated / "fixture" / "project.json").read_bytes() == before


def test_invalid_setting_is_not_silently_dropped_from_combined_goal(isolated: Path) -> None:
    template_catalog.create_wallpaper_from_template("fixture", "Interactive", "web_interactive")
    before = (isolated / "fixture" / "project.json").read_bytes()
    with pytest.raises(ValueError, match="unrecognized value"):
        application.plan_project_changes("Set glow to blue and disable parallax.")
    assert (isolated / "fixture" / "project.json").read_bytes() == before


def test_title_words_are_not_mistaken_for_lighting_requests(isolated: Path) -> None:
    template_catalog.create_wallpaper_from_template("fixture", "Interactive", "web_interactive")
    plan = application.plan_project_changes("Set project title to Bright Light.")
    assert not plan["blockers"]
    assert [o["operation"] for o in plan["plannedOperations"] if o["mutating"]] == ["set_project_title"]
    result = application.apply_project_plan(plan["planId"])
    assert result["overall"] == "COMPLETE", result
    assert json.loads((isolated / "fixture" / "project.json").read_text())["title"] == "Bright Light"


@pytest.mark.parametrize("template,setting,value", [
    ("web_interactive", "glow", 0.3),
    ("web_audio_visualizer", "sensitivity", 1.5),
    ("web_clock", "seconds", False),
])
def test_edited_web_templates_render_offscreen(
    isolated: Path, template: str, setting: str, value: object,
) -> None:
    pytest.importorskip("playwright.sync_api")
    if web_preview._browser_executable() is None:
        pytest.skip("headless Chromium executable unavailable")
    template_catalog.create_wallpaper_from_template("fixture", "Preview", template)
    result = web_wallpaper.edit_template_settings({setting: value})
    assert result["edited"] and result["webValidation"]["valid"]
    report = web_preview.preview_web_project([[1920, 1080], [2560, 1080]])
    assert report["status"] == "pass", report
    assert report["wallpaperEngineUsed"] is False
    assert report["physicalInputUsed"] is False
    for view in report["viewports"]:
        assert view["passed"] and not view["consoleErrors"] and not view["failedRequests"]
        assert view["checks"]["propertiesCallable"]
        assert view["checks"]["declaredSettingsDelivered"]
        assert view["checks"]["declaredSettingsApplied"]


def test_offscreen_preview_respects_disabled_parallax(isolated: Path) -> None:
    pytest.importorskip("playwright.sync_api")
    if web_preview._browser_executable() is None:
        pytest.skip("headless Chromium executable unavailable")
    template_catalog.create_wallpaper_from_template("fixture", "Preview", "web_interactive")
    changed = web_wallpaper.edit_template_settings({"parallax": False, "glow": 0.35})
    assert changed["edited"] and changed["changedPaths"] == ["project.json"]
    report = web_preview.preview_web_project([[1920, 1080]])
    assert report["status"] == "pass", report
    checks = report["viewports"][0]["checks"]
    assert checks["declaredSettingsDelivered"] is True
    assert checks["declaredSettingsApplied"] is True
    assert checks["parallaxMoved"] is False
    assert checks["parallaxMatchesSetting"] is True
    assert core.diff_active_project()["differenceCount"] == 1


def test_preview_rejects_settings_ignored_by_script(isolated: Path) -> None:
    pytest.importorskip("playwright.sync_api")
    if web_preview._browser_executable() is None:
        pytest.skip("headless Chromium executable unavailable")
    template_catalog.create_wallpaper_from_template("fixture", "Preview", "web_interactive")
    web_wallpaper.edit_template_settings({"glow": 0.35})
    script = isolated / "fixture" / "wallpaper.js"
    original = script.read_text(encoding="utf-8")
    broken = original.replace("applyUserProperties:updateSettings", "applyUserProperties() {}")
    assert broken != original
    script.write_text(broken, encoding="utf-8")
    before = script.read_bytes()
    report = web_preview.preview_web_project([[1920, 1080]])
    assert report["status"] == "fail", report
    checks = report["viewports"][0]["checks"]
    assert checks["declaredSettingsDelivered"] is True
    assert checks["declaredSettingsApplied"] is False
    assert checks["observedSettings"]["glow"] == .65
    assert script.read_bytes() == before
