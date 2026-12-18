from __future__ import annotations

import json
import hashlib
import os
import shutil
import struct
import subprocess
from pathlib import Path

import pytest

from wallpaper_engine import (
    application,
    core,
    evidence_registry,
    public_schema,
    scene_schema,
    serialization_research,
    workshop_schema,
)


HERE = Path(__file__).resolve().parents[1]
FIXTURE = HERE / "fixtures" / "gpt"
SCENESCRIPT_FIXTURE = HERE / "fixtures" / "reference" / "lib.sceneScript.d.ts"


@pytest.fixture()
def isolated_root(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    root = tmp_path / "myprojects"
    root.mkdir()
    shutil.copytree(FIXTURE, root / "gpt")
    monkeypatch.setenv("WALLPAPER_ENGINE_MYPROJECTS", str(root))
    monkeypatch.setenv("WALLPAPER_ENGINE_MCP_BACKUPS", str(root / "_mcp_backups"))
    monkeypatch.setenv("WALLPAPER_ENGINE_SCENESCRIPT_REFERENCE", str(SCENESCRIPT_FIXTURE))
    monkeypatch.setenv(
        "WALLPAPER_ENGINE_MCP_STATE_FILE",
        str(root / "_mcp_state" / "active_project.json"),
    )
    core._clear_active_project()
    return root


def _write_scene(root: Path, scene: dict) -> None:
    (root / "gpt" / "scene.json").write_text(json.dumps(scene), encoding="utf-8")


def _read_scene(root: Path) -> dict:
    return json.loads((root / "gpt" / "scene.json").read_text(encoding="utf-8"))


def _copy_project(root: Path, name: str, title: str | None = None) -> Path:
    target = root / name
    shutil.copytree(FIXTURE, target)
    if title is not None:
        metadata_path = target / "project.json"
        metadata = json.loads(metadata_path.read_text(encoding="utf-8"))
        metadata["title"] = title
        metadata_path.write_text(json.dumps(metadata), encoding="utf-8")
    return target


def test_list_projects_finds_fixture(isolated_root: Path) -> None:
    result = core.list_projects()
    assert [item["name"] for item in result["projects"]] == ["gpt"]
    assert result["projects"][0]["type"] == "scene"
    assert result["projects"][0]["mainFile"] == "scene.json"
    assert result["projects"][0]["selectable"] is True


def test_discovery_and_find_support_multiple_projects(isolated_root: Path) -> None:
    _copy_project(isolated_root, "another_project", "Another Wallpaper")
    result = core.list_projects()
    assert [item["name"] for item in result["projects"]] == ["another_project", "gpt"]
    assert result["projectCount"] == 2
    assert result["selectableCount"] == 2

    found = core.find_project("Another Wallpaper")
    assert found["unique"] is True
    assert found["matchType"] == "title"
    assert found["matches"][0]["name"] == "another_project"


def test_invalid_project_is_discovered_but_not_selectable(isolated_root: Path) -> None:
    invalid = isolated_root / "broken"
    invalid.mkdir()
    (invalid / "project.json").write_text("{not json", encoding="utf-8")

    result = core.list_projects()
    broken = next(item for item in result["projects"] if item["name"] == "broken")
    assert broken["validMetadata"] is False
    assert broken["selectable"] is False
    assert "invalid JSON" in broken["error"]
    with pytest.raises(ValueError, match="not selectable"):
        core.select_project("broken")


def test_duplicate_titles_fail_closed_but_directory_name_is_unique(isolated_root: Path) -> None:
    _copy_project(isolated_root, "alpha", "Duplicate Title")
    _copy_project(isolated_root, "beta", "Duplicate Title")

    found = core.find_project("Duplicate Title")
    assert found["ambiguous"] is True
    assert {item["name"] for item in found["matches"]} == {"alpha", "beta"}
    with pytest.raises(ValueError, match="ambiguous"):
        core.select_project("Duplicate Title")

    selected = core.select_project("alpha")
    assert selected["activeProject"]["name"] == "alpha"


def test_active_project_tools_and_selection_baseline(isolated_root: Path) -> None:
    selected = core.select_project("gpt")
    assert selected["selected"] is True
    assert selected["baseline"]["fileCount"] == 8

    active = core.get_active_project()
    assert active["selected"] is True
    assert active["activeProject"]["name"] == "gpt"

    inspected = core.inspect_active_project()
    assert inspected["project"] == "gpt"
    assert inspected["sceneInspection"]["status"] == "supported"
    assert inspected["sceneInspection"]["scene"]["version"] == 5

    read = core.read_active_project_file("project.json")
    assert json.loads(read["content"])["title"] == "GPT"
    searched = core.search_active_project("schemecolor")
    assert searched["resultCount"] >= 1
    assert any(item["path"] == "project.json" for item in searched["results"])
    validation = core.validate_active_project()
    assert validation["valid"] is True
    backup = core.backup_active_project()
    assert backup["project"] == "gpt"
    assert backup["fileCount"] == 8

    clean = core.diff_active_project()
    assert clean["differenceCount"] == 0
    metadata_path = isolated_root / "gpt" / "project.json"
    metadata = json.loads(metadata_path.read_text(encoding="utf-8"))
    metadata["title"] = "GPT changed"
    metadata_path.write_text(json.dumps(metadata), encoding="utf-8")
    changed = core.diff_active_project()
    assert changed["differenceCount"] == 1
    assert changed["modifiedCount"] == 1
    assert changed["differences"][0]["path"] == "project.json"


def test_active_project_selection_persists_only_safe_identifier(isolated_root: Path) -> None:
    core.select_project("gpt")
    state_path = core.active_state_path()
    payload = json.loads(state_path.read_text(encoding="utf-8"))
    assert payload == {"version": 1, "project": "gpt"}
    assert str(isolated_root) not in state_path.read_text(encoding="utf-8")


def test_active_project_restores_after_process_memory_reset(isolated_root: Path) -> None:
    selected = core.select_project("gpt")
    assert selected["activeProject"]["name"] == "gpt"
    core._clear_active_project()

    restored = core.get_active_project()
    assert restored["selected"] is True
    assert restored["activeProject"]["name"] == "gpt"
    assert restored["baseline"]["fileCount"] == 8
    assert core.diff_active_project()["differenceCount"] == 0


def test_deleted_persisted_project_clears_stale_state(isolated_root: Path) -> None:
    core.select_project("gpt")
    state_path = core.active_state_path()
    core._clear_active_project()
    shutil.rmtree(isolated_root / "gpt")

    restored = core.get_active_project()
    assert restored["selected"] is False
    assert restored["reason"] == "no active project selected"
    assert not state_path.exists()


def test_malformed_persisted_project_clears_stale_state(isolated_root: Path) -> None:
    core.select_project("gpt")
    state_path = core.active_state_path()
    core._clear_active_project()
    (isolated_root / "gpt" / "project.json").write_text("{broken", encoding="utf-8")

    restored = core.get_active_project()
    assert restored["selected"] is False
    assert not state_path.exists()


def test_persisted_state_path_traversal_is_rejected_and_cleared(isolated_root: Path) -> None:
    state_path = core.active_state_path()
    state_path.parent.mkdir(parents=True, exist_ok=True)
    state_path.write_text(
        json.dumps({"version": 1, "project": "../gpt"}),
        encoding="utf-8",
    )
    core._clear_active_project()

    restored = core.get_active_project()
    assert restored["selected"] is False
    assert restored["reason"] == "no active project selected"
    assert not state_path.exists()


def test_non_scene_project_is_selectable_without_guessing_structure(isolated_root: Path) -> None:
    web = isolated_root / "web_wallpaper"
    web.mkdir()
    (web / "project.json").write_text(
        json.dumps({"title": "Web Wallpaper", "type": "web", "file": "index.html"}),
        encoding="utf-8",
    )
    (web / "index.html").write_text("<html><body>hello wallpaper</body></html>", encoding="utf-8")

    selected = core.select_project("Web Wallpaper")
    assert selected["activeProject"]["type"] == "web"
    assert selected["activeProject"]["mainFile"] == "index.html"
    inspection = core.inspect_active_project()
    assert inspection["sceneInspection"]["status"] == "unsupported"
    assert "no structure was guessed" in inspection["sceneInspection"]["reason"]
    validation = core.validate_active_project()
    assert validation["valid"] is True
    assert validation["details"]["structureSupport"] == "web_reference_graph_and_properties"
    assert validation["details"]["webValidation"]["valid"] is True
    read = core.read_active_project_file("index.html")
    assert "hello wallpaper" in read["content"]


def test_active_project_deleted_after_selection_is_cleared(isolated_root: Path) -> None:
    core.select_project("gpt")
    shutil.rmtree(isolated_root / "gpt")

    active = core.get_active_project()
    assert active["selected"] is False
    assert "no longer available" in active["reason"]
    with pytest.raises(RuntimeError, match="no active project selected"):
        core.inspect_active_project()


def test_active_project_path_escape_is_rejected(isolated_root: Path, tmp_path: Path) -> None:
    with pytest.raises(PermissionError, match="not a path"):
        core.select_project("../gpt")

    outside = tmp_path / "outside.txt"
    outside.write_text("secret", encoding="utf-8")
    escaped = isolated_root / "escaped"
    escaped.mkdir()
    (escaped / "project.json").write_text(
        json.dumps({"title": "Escaped", "type": "scene", "file": "../outside.txt"}),
        encoding="utf-8",
    )
    descriptor = next(
        item for item in core.list_projects()["projects"] if item["name"] == "escaped"
    )
    assert descriptor["selectable"] is False
    assert "escapes" in descriptor["error"]
    with pytest.raises(ValueError, match="not selectable"):
        core.select_project("escaped")

    core.select_project("gpt")
    with pytest.raises(PermissionError):
        core.read_active_project_file("../outside.txt")


def test_work_on_project_prepares_backup_validation_and_clean_diff(isolated_root: Path) -> None:
    result = application.work_on_project("gpt")
    assert result["ready"] is True
    assert result["activeProject"]["name"] == "gpt"
    assert result["validation"]["valid"] is True
    assert result["diff"]["differenceCount"] == 0
    assert result["backup"]["id"]
    assert result["backup"]["fileCount"] == 8
    assert result["editor"] == {"requested": False, "opened": False}


def test_work_on_project_open_editor_returns_editor_required_without_ui(
    isolated_root: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(
        application.editor_workflow,
        "ensure_project_editor",
        lambda: (_ for _ in ()).throw(AssertionError("background work must not invoke editor UI")),
    )
    result = application.work_on_project("gpt", open_editor=True)
    assert result["ready"] is True
    assert result["background_mode"] is True
    assert result["editor"]["requested"] is True
    assert result["editor"]["opened"] is False
    assert result["editor"]["status"] == "editor_required"


def test_get_workspace_and_explore_project_hide_path_workflow(isolated_root: Path) -> None:
    application.work_on_project("gpt")
    workspace = application.get_workspace()
    assert workspace["ready"] is True
    assert workspace["background_mode"] is True
    assert workspace["activeProject"]["name"] == "gpt"
    assert workspace["diff"]["differenceCount"] == 0
    assert workspace["backups"]["backupCount"] >= 1
    assert workspace["editor"] == {"mode": "explicit_opt_in", "checked": False}

    explored = application.explore_project(relative_path="project.json", query="schemecolor")
    assert explored["project"] == "gpt"
    assert json.loads(explored["read"]["content"])["title"] == "GPT"
    assert explored["search"]["resultCount"] >= 1


def test_operation_capabilities_are_background_first(isolated_root: Path) -> None:
    application.work_on_project("gpt")
    result = application.get_operation_capabilities()
    assert result["background_mode"] is True
    assert result["defaultMode"] == "background"
    assert result["activeProject"]["project"] == "gpt"
    assert result["backgroundOperations"]["work_on_project"] == "fully_supported"
    assert result["editorRequiredOperations"]["create_scene_object"] == "editor_required"
    assert result["editorMode"]["automaticFallback"] is False
    assert result["editorMode"]["policy"] == "explicit_opt_in_only"


def test_background_edit_rejects_unconfirmed_scene_object_change_without_write(
    isolated_root: Path,
) -> None:
    application.work_on_project("gpt")
    scene_path = isolated_root / "gpt" / "scene.json"
    before = scene_path.read_bytes()
    scene = json.loads(before.decode("utf-8"))
    scene["objects"].append({"name": "unconfirmed"})

    result = application.edit_project(
        [{"path": "scene.json", "content": json.dumps(scene)}]
    )
    assert result["edited"] is False
    assert result["background_mode"] is True
    assert result["status"] == "editor_required"
    assert scene_path.read_bytes() == before
    assert result["diff"]["differenceCount"] == 0


def test_background_edit_rejects_unknown_text_schema_without_creating_file(
    isolated_root: Path,
) -> None:
    application.work_on_project("gpt")
    target = isolated_root / "gpt" / "notes.txt"
    result = application.edit_project(
        [{"path": "notes.txt", "content": "do not create this through high-level editing"}]
    )
    assert result["edited"] is False
    assert result["status"] == "unsupported_schema"
    assert target.exists() is False
    assert result["diff"]["differenceCount"] == 0


def test_background_edit_allows_existing_inline_scenescript_only(
    isolated_root: Path,
) -> None:
    scene_path = isolated_root / "gpt" / "scene.json"
    scene = json.loads(scene_path.read_text(encoding="utf-8"))
    scene.setdefault("general", {})["bloomstrength"] = {
        "script": "'use strict';\nexport function update(value) { return value; }\n"
    }
    scene_path.write_text(json.dumps(scene), encoding="utf-8")
    application.work_on_project("gpt")

    edited = json.loads(scene_path.read_text(encoding="utf-8"))
    edited["general"]["bloomstrength"]["script"] = (
        "'use strict';\nexport function update(value) { return value * 0.5; }\n"
    )
    result = application.edit_project(
        [{"path": "scene.json", "content": json.dumps(edited)}]
    )
    assert result["edited"] is True
    assert result["rolledBack"] is False
    assert result["validation"]["valid"] is True
    assert result["schemaClassifications"][0]["schema"] == "existing_inline_scenescript"
    assert result["schemaClassifications"][0]["sceneScriptReference"]["name"] == "lib.sceneScript.d.ts"
    assert result["diff"]["modifiedCount"] == 1


def test_background_edit_can_create_scenescript_source_under_scripts(
    isolated_root: Path,
) -> None:
    application.work_on_project("gpt")
    result = application.edit_project(
        [
            {
                "path": "scripts/background.js",
                "content": "'use strict';\nexport function update(value) { return value; }\n",
            }
        ]
    )
    target = isolated_root / "gpt" / "scripts" / "background.js"
    assert result["edited"] is True
    assert result["validation"]["valid"] is True
    assert target.is_file()
    classification = result["schemaClassifications"][0]
    assert classification["schema"] == "scenescript_source"
    assert classification["sourceFileOnly"] is True
    assert classification["attachmentStatus"] == "editor_required"
    assert classification["sceneScriptReference"]["source"] == "official_local_wallpaper_engine_definition"


def test_safe_text_edit_creates_backup_validates_and_reports_diff(isolated_root: Path) -> None:
    core.select_project("gpt")
    target = isolated_root / "gpt" / "project.json"
    metadata = json.loads(target.read_text(encoding="utf-8"))
    metadata["title"] = "GPT edited"
    original_hash = hashlib.sha256(target.read_bytes()).hexdigest()

    result = application.edit_project(
        [
            {
                "path": "project.json",
                "content": json.dumps(metadata),
                "expected_sha256": original_hash,
            }
        ]
    )
    assert result["edited"] is True
    assert result["rolledBack"] is False
    assert result["validation"]["valid"] is True
    assert result["diff"]["modifiedCount"] == 1
    assert result["changedPaths"] == ["project.json"]
    assert result["backupId"]
    assert json.loads(target.read_text(encoding="utf-8"))["title"] == "GPT edited"


def test_safe_text_edit_rejects_protected_and_escape_targets(isolated_root: Path) -> None:
    core.select_project("gpt")
    shader = next((isolated_root / "gpt" / "shaders" / "blobsSM40").glob("*.dxs"))
    relative = shader.relative_to(isolated_root / "gpt").as_posix()
    with pytest.raises(PermissionError, match="allowlisted text"):
        core.write_active_project_files([{"path": relative, "content": "blocked"}])
    with pytest.raises(PermissionError):
        core.write_active_project_files([{"path": "../escape.txt", "content": "blocked"}])
    with pytest.raises(PermissionError, match="allowlisted text"):
        core.write_active_project_files([{"path": "payload.exe", "content": "blocked"}])


def test_safe_text_edit_rejects_stale_expected_hash(isolated_root: Path) -> None:
    core.select_project("gpt")
    target = isolated_root / "gpt" / "project.json"
    metadata = json.loads(target.read_text(encoding="utf-8"))
    metadata["title"] = "should not write"
    with pytest.raises(RuntimeError, match="race detected"):
        core.write_active_project_files(
            [
                {
                    "path": "project.json",
                    "content": json.dumps(metadata),
                    "expected_sha256": "0" * 64,
                }
            ]
        )
    assert json.loads(target.read_text(encoding="utf-8"))["title"] == "GPT"


def test_structurally_invalid_scene_edit_rolls_back(isolated_root: Path) -> None:
    core.select_project("gpt")
    scene_path = isolated_root / "gpt" / "scene.json"
    before = scene_path.read_bytes()
    scene = json.loads(before.decode("utf-8"))
    scene["objects"] = {"invalid": True}

    result = core.write_active_project_files(
        [{"path": "scene.json", "content": json.dumps(scene)}]
    )
    assert result["edited"] is False
    assert result["rolledBack"] is True
    assert result["reason"] == "post_edit_validation_failed"
    assert scene_path.read_bytes() == before
    assert result["rollbackValidation"]["valid"] is True
    assert result["diff"]["differenceCount"] == 0


def test_restore_project_restores_text_but_never_overwrites_binary(isolated_root: Path) -> None:
    core.select_project("gpt")
    backup = core.backup_active_project()
    backup_id = Path(backup["backup"]).name
    project_json = isolated_root / "gpt" / "project.json"
    metadata = json.loads(project_json.read_text(encoding="utf-8"))
    metadata["title"] = "changed"
    project_json.write_text(json.dumps(metadata), encoding="utf-8")

    shader = next((isolated_root / "gpt" / "shaders" / "blobsSM40").glob("*.dxs"))
    protected_bytes = b"externally changed protected binary"
    shader.write_bytes(protected_bytes)

    result = application.restore_project(backup_id)
    assert result["restored"] is True
    assert result["validation"]["valid"] is True
    assert json.loads(project_json.read_text(encoding="utf-8"))["title"] == "GPT"
    assert shader.read_bytes() == protected_bytes
    assert any(path.endswith(".dxs") for path in result["protectedFilesUntouched"])


def test_restore_project_rejects_backup_id_traversal(isolated_root: Path) -> None:
    core.select_project("gpt")
    with pytest.raises(PermissionError, match="backup_id"):
        core.restore_active_project_backup("../other")


def test_state_file_override_outside_myprojects_is_rejected(
    isolated_root: Path,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv(core.ACTIVE_STATE_ENV, str(tmp_path / "outside-state.json"))
    with pytest.raises(PermissionError, match="inside myprojects"):
        core.active_state_path()


def test_backup_root_outside_myprojects_is_rejected(
    isolated_root: Path,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    core.select_project("gpt")
    monkeypatch.setenv("WALLPAPER_ENGINE_MCP_BACKUPS", str(tmp_path / "outside-backups"))
    with pytest.raises(PermissionError, match="escapes the configured root"):
        core.backup_active_project()


def test_inspect_project_classifies_files(isolated_root: Path) -> None:
    result = core.inspect_project("gpt")
    assert result["fileCount"] == 8
    assert result["textFileCount"] == 2
    assert result["binaryReadOnlyCount"] == 6
    assert all(
        item["kind"] == "binary_read_only"
        for item in result["files"]
        if item["path"].endswith(".dxs")
    )


def test_read_project_file_reads_json(isolated_root: Path) -> None:
    result = core.read_project_file("gpt", "project.json")
    parsed = json.loads(result["content"])
    assert parsed["title"] == "GPT"
    assert parsed["file"] == "scene.json"


def test_read_project_file_rejects_dxs(isolated_root: Path) -> None:
    shader = next((isolated_root / "gpt" / "shaders" / "blobsSM40").glob("*.dxs"))
    relative = shader.relative_to(isolated_root / "gpt").as_posix()
    with pytest.raises(PermissionError):
        core.read_project_file("gpt", relative)


def test_unknown_file_type_is_opaque_read_only(isolated_root: Path) -> None:
    unknown = isolated_root / "gpt" / "asset.bin"
    unknown.write_bytes(b"\x00\x01\x02")
    inspection = core.inspect_project("gpt")
    item = next(entry for entry in inspection["files"] if entry["path"] == "asset.bin")
    assert item["kind"] == "unknown_read_only"
    assert item["readOnly"] is True
    with pytest.raises(PermissionError):
        core.read_project_file("gpt", "asset.bin")


def test_read_project_file_rejects_traversal(isolated_root: Path) -> None:
    with pytest.raises(PermissionError):
        core.read_project_file("gpt", "../outside.txt")


def test_read_project_file_rejects_symlink_escape(isolated_root: Path, tmp_path: Path) -> None:
    outside = tmp_path / "outside"
    outside.mkdir()
    (outside / "secret.txt").write_text("secret", encoding="utf-8")
    link = isolated_root / "gpt" / "escape"
    junction = False
    try:
        os.symlink(outside, link, target_is_directory=True)
    except OSError:
        result = subprocess.run(
            ["cmd", "/c", "mklink", "/J", str(link), str(outside)],
            capture_output=True,
            text=True,
            check=False,
        )
        if result.returncode != 0:
            pytest.fail(f"unable to create symlink or junction: {result.stderr or result.stdout}")
        junction = True
    try:
        with pytest.raises(PermissionError):
            core.read_project_file("gpt", "escape/secret.txt")
    finally:
        if junction and link.exists():
            os.rmdir(link)


def test_inspect_scene_matches_template(isolated_root: Path) -> None:
    scene = core.inspect_scene("gpt")
    assert scene["sceneFile"] == "scene.json"
    assert scene["version"] == 5
    assert scene["objectCount"] == 0
    assert scene["topLevelKeys"] == ["camera", "general", "objects", "version"]


def test_list_objects_handles_empty_scene(isolated_root: Path) -> None:
    result = core.list_objects("gpt")
    assert result["count"] == 0
    assert result["objects"] == []
    assert result["classification"] == "unconfirmed"


def test_unconfirmed_object_markers_are_not_guessed(isolated_root: Path) -> None:
    scene = _read_scene(isolated_root)
    scene["objects"] = [
        {
            "model": {"candidate": True},
            "light": {"candidate": True},
            "particle": {"candidate": True},
            "material": {"candidate": True},
            "effect": {"candidate": True},
            "script": {"candidate": True},
        }
    ]
    _write_scene(isolated_root, scene)
    result = core.list_objects("gpt")
    assert result["count"] == 1
    assert result["objects"][0]["kind"] == "unknown"
    inspected = core.inspect_object("gpt", 0)
    assert inspected["kind"] == "unknown"
    assert inspected["serialized"]["model"] == {"candidate": True}


def test_malformed_object_entry_is_reported_without_inference(isolated_root: Path) -> None:
    scene = _read_scene(isolated_root)
    scene["objects"] = [42]
    _write_scene(isolated_root, scene)
    listed = core.list_objects("gpt")
    assert listed["objects"][0]["validObject"] is False
    assert listed["objects"][0]["kind"] == "invalid"
    inspected = core.inspect_object("gpt", 0)
    assert inspected["serialized"] == 42
    assert inspected["validObject"] is False


def test_confirmed_scene_camera_is_exposed(isolated_root: Path) -> None:
    cameras = core.list_cameras("gpt")
    assert cameras["count"] == 1
    assert cameras["cameras"][0]["source"] == "scene.camera"
    assert cameras["cameras"][0]["keys"] == ["center", "eye", "up"]
    camera = core.inspect_camera("gpt")
    assert camera["source"] == "scene.camera"
    assert camera["serialized"]["eye"] == "2.00000 2.00000 2.00000"
    assert camera["objectCameraConfirmed"] is False


def test_scenescript_reference_uses_copied_official_fixture(isolated_root: Path) -> None:
    result = core.get_scenescript_reference()
    assert result["name"] == "lib.sceneScript.d.ts"
    assert result["content"] == SCENESCRIPT_FIXTURE.read_text(encoding="utf-8-sig")
    assert result["source"] == "official_local_wallpaper_engine_definition"


def test_validate_project_accepts_fixture(isolated_root: Path) -> None:
    result = core.validate_project("gpt")
    assert result["valid"] is True
    assert result["errors"] == []
    assert any(".dxs" in warning for warning in result["warnings"])


def test_validate_project_rejects_missing_scene_reference(isolated_root: Path) -> None:
    metadata_path = isolated_root / "gpt" / "project.json"
    metadata = json.loads(metadata_path.read_text(encoding="utf-8"))
    metadata["file"] = "missing-scene.json"
    metadata_path.write_text(json.dumps(metadata), encoding="utf-8")
    result = core.validate_project("gpt")
    assert result["valid"] is False
    assert any("not found" in error for error in result["errors"])


def test_backup_project_uses_isolated_copy(isolated_root: Path) -> None:
    source_project = isolated_root / "gpt"
    before = {
        path.relative_to(source_project).as_posix(): path.read_bytes()
        for path in source_project.rglob("*")
        if path.is_file()
    }
    result = core.backup_project("gpt")
    backup = Path(result["backup"])
    assert backup.is_dir()
    assert result["fileCount"] == 8
    after = {
        path.relative_to(source_project).as_posix(): path.read_bytes()
        for path in source_project.rglob("*")
        if path.is_file()
    }
    assert before == after
    assert (backup / "project.json").read_bytes() == (source_project / "project.json").read_bytes()


def _confirmed_lpoint_scene(count: int = 2) -> dict:
    first = json.loads(json.dumps(scene_schema.LPOINT_PROTOTYPE))
    first["id"] = 2
    second = json.loads(json.dumps(scene_schema.LPOINT_PROTOTYPE))
    second["id"] = 3
    second["origin"] = "-2.64404 -5.90002 -4.00000"
    second["color"] = "0.50000 0.20000 1.00000"
    second["intensity"] = 5.0
    second["radius"] = 50
    objects = [first, second][:count]
    return {
        "camera": {
            "center": "0.00000 0.00000 0.00000",
            "eye": "1.70000 1.00000 2.90000",
            "up": "0.00000 1.00000 0.00000",
        },
        "general": {},
        "objects": objects,
        "version": 3,
    }


def test_v04_registry_keeps_lpoint_as_only_confirmed_writable_schema() -> None:
    report = scene_schema.registry_report()
    assert report["version"] == 2
    writable = {
        schema_id
        for schema_id, entry in report["confirmedObjectTypes"].items()
        if entry.get("status") == scene_schema.CONFIRMED_WRITABLE
    }
    assert writable == {scene_schema.LPOINT_SCHEMA_ID}
    schema = report["confirmedObjectTypes"][scene_schema.LPOINT_SCHEMA_ID]
    assert schema["status"] == scene_schema.CONFIRMED_WRITABLE
    assert schema["discriminator"] == {"field": "light", "value": "lpoint"}
    assert schema["sceneVersions"] == [3]
    assert schema["serializationLocation"] == "$.objects[]"
    assert schema["scriptAttachment"] is None
    assert schema["prototypeSource"].endswith("$.objects[0]")


def test_v04_inspects_supported_confirmed_object(isolated_root: Path) -> None:
    _write_scene(isolated_root, _confirmed_lpoint_scene())
    application.work_on_project("gpt")
    result = application.inspect_scene_object(2)
    assert result["status"] == scene_schema.BACKGROUND_SUPPORTED
    assert result["schemaId"] == scene_schema.LPOINT_SCHEMA_ID
    assert result["transform"]["position"] == [15.64404, 15.90002, 15.0]
    assert "intensity" in result["editableProperties"]


def test_v04_rejects_unsupported_object(isolated_root: Path) -> None:
    scene = _confirmed_lpoint_scene(0)
    scene["objects"] = [
        {
            "id": 7,
            "model": "models/example.mdl",
            "origin": "0 0 0",
            "angles": "0 0 0",
            "scale": "1 1 1",
        }
    ]
    _write_scene(isolated_root, scene)
    application.work_on_project("gpt")
    result = application.inspect_scene_object(7)
    assert result["status"] == application.UNSUPPORTED_SCHEMA
    assert result["edited"] is False


def test_v04_rejects_incomplete_confirmed_object(isolated_root: Path) -> None:
    scene = _confirmed_lpoint_scene(1)
    del scene["objects"][0]["visible"]
    _write_scene(isolated_root, scene)
    application.work_on_project("gpt")
    result = application.inspect_scene_object(2)
    assert result["status"] == application.UNSUPPORTED_SCHEMA
    assert "missing required fields" in result["reason"]


def test_v04_rejects_malformed_confirmed_object(isolated_root: Path) -> None:
    scene = _confirmed_lpoint_scene(1)
    scene["objects"][0]["origin"] = "not a vector"
    _write_scene(isolated_root, scene)
    application.work_on_project("gpt")
    result = application.inspect_scene_object(2)
    assert result["status"] == application.UNSUPPORTED_SCHEMA
    assert "origin" in result["reason"]


def test_v04_transform_position_rotation_scale_in_background(isolated_root: Path) -> None:
    _write_scene(isolated_root, _confirmed_lpoint_scene(1))
    application.work_on_project("gpt")
    result = application.set_object_transform(
        2,
        position=[1.0, 2.0, 3.0],
        rotation=[0.1, 0.2, 0.3],
        scale=[2.0, 2.0, 2.0],
    )
    assert result["status"] == "committed"
    assert result["edited"] is True
    assert result["rolledBack"] is False
    assert result["structuralValidation"]["actualObjectDelta"] == 0
    scene = _read_scene(isolated_root)
    assert scene["objects"][0]["origin"] == "1.00000 2.00000 3.00000"
    assert scene["objects"][0]["angles"] == "0.10000 0.20000 0.30000"
    assert scene["objects"][0]["scale"] == "2.00000 2.00000 2.00000"
    assert len(result["semanticDiff"]) == 3


@pytest.mark.parametrize(
    "bad_value",
    [
        [float("nan"), 0.0, 0.0],
        [float("inf"), 0.0, 0.0],
        [0.0, float("-inf"), 0.0],
    ],
)
def test_v04_transform_rejects_nonfinite_values(
    isolated_root: Path, bad_value: list[float]
) -> None:
    _write_scene(isolated_root, _confirmed_lpoint_scene(1))
    application.work_on_project("gpt")
    before = (isolated_root / "gpt" / "scene.json").read_bytes()
    result = application.set_object_transform(2, position=bad_value)
    assert result["status"] == application.UNSUPPORTED_SCHEMA
    assert result["edited"] is False
    assert (isolated_root / "gpt" / "scene.json").read_bytes() == before


def test_v04_transform_rejects_malformed_vector(isolated_root: Path) -> None:
    _write_scene(isolated_root, _confirmed_lpoint_scene(1))
    application.work_on_project("gpt")
    before = (isolated_root / "gpt" / "scene.json").read_bytes()
    result = application.set_object_transform(2, scale=[1.0, 2.0])
    assert result["status"] == application.UNSUPPORTED_SCHEMA
    assert (isolated_root / "gpt" / "scene.json").read_bytes() == before


def test_v04_property_edit_is_allowlisted(isolated_root: Path) -> None:
    _write_scene(isolated_root, _confirmed_lpoint_scene(1))
    application.work_on_project("gpt")
    result = application.set_object_property(2, "intensity", 2.5)
    assert result["status"] == "committed"
    assert _read_scene(isolated_root)["objects"][0]["intensity"] == 2.5
    rejected = application.set_object_property(2, "light", "other")
    assert rejected["status"] == application.UNSUPPORTED_SCHEMA


def test_v04_property_edit_rejects_invalid_type(isolated_root: Path) -> None:
    _write_scene(isolated_root, _confirmed_lpoint_scene(1))
    application.work_on_project("gpt")
    result = application.set_object_property(2, "visible", "yes")
    assert result["status"] == application.UNSUPPORTED_SCHEMA


def test_v04_create_confirmed_point_light_and_unique_id(isolated_root: Path) -> None:
    _write_scene(isolated_root, _confirmed_lpoint_scene())
    application.work_on_project("gpt")
    result = application.create_background_primitive(
        "point_light",
        position=[0.0, 0.0, 0.0],
        properties={"intensity": 1.25},
    )
    assert result["status"] == "committed"
    assert result["createdObjectIds"] == [4]
    scene = _read_scene(isolated_root)
    assert [obj["id"] for obj in scene["objects"]] == [2, 3, 4]
    created = scene["objects"][-1]
    assert set(created) == scene_schema.LPOINT_REQUIRED_FIELDS
    assert created["light"] == "lpoint"
    assert created["origin"] == "0.00000 0.00000 0.00000"
    assert created["intensity"] == 1.25
    assert result["structuralValidation"]["actualObjectDelta"] == 1


def test_v04_create_rejects_unsupported_primitive_and_scene_version(
    isolated_root: Path,
) -> None:
    _write_scene(isolated_root, _confirmed_lpoint_scene(0))
    application.work_on_project("gpt")
    before = (isolated_root / "gpt" / "scene.json").read_bytes()
    unsupported = application.create_background_primitive("cube")
    assert unsupported["status"] == application.UNSUPPORTED_SCHEMA
    assert (isolated_root / "gpt" / "scene.json").read_bytes() == before

    scene = _confirmed_lpoint_scene(0)
    scene["version"] = 5
    _write_scene(isolated_root, scene)
    core.select_project("gpt")
    version_rejected = application.create_background_primitive("point_light")
    assert version_rejected["status"] == application.UNSUPPORTED_SCHEMA
    assert "scene version 3" in version_rejected["reason"]


def test_v04_creation_structural_delta_mismatch_commits_nothing(
    isolated_root: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _write_scene(isolated_root, _confirmed_lpoint_scene(0))
    application.work_on_project("gpt")
    before = (isolated_root / "gpt" / "scene.json").read_bytes()
    original = scene_schema.create_primitive

    def create_two(*args, **kwargs):
        result = original(*args, **kwargs)
        args[0]["objects"].append(json.loads(json.dumps(args[0]["objects"][-1])))
        args[0]["objects"][-1]["id"] += 100
        return result

    monkeypatch.setattr(scene_schema, "create_primitive", create_two)
    result = application.create_background_primitive("point_light")
    assert result["status"] == application.UNSUPPORTED_SCHEMA
    assert "object-count delta" in result["reason"]
    assert (isolated_root / "gpt" / "scene.json").read_bytes() == before


def test_v04_delete_independent_confirmed_object(isolated_root: Path) -> None:
    _write_scene(isolated_root, _confirmed_lpoint_scene(1))
    application.work_on_project("gpt")
    result = application.delete_scene_object(2)
    assert result["status"] == "committed"
    assert result["deletedObjectIds"] == [2]
    assert _read_scene(isolated_root)["objects"] == []
    assert result["structuralValidation"]["actualObjectDelta"] == -1


def test_v04_delete_referenced_object_returns_dependencies(isolated_root: Path) -> None:
    scene = _confirmed_lpoint_scene(1)
    scene["objects"].append(
        {
            "id": 9,
            "model": "models/unsupported.mdl",
            "binding": {"id": 2},
        }
    )
    _write_scene(isolated_root, scene)
    application.work_on_project("gpt")
    before = (isolated_root / "gpt" / "scene.json").read_bytes()
    result = application.delete_scene_object(2)
    assert result["status"] == application.DEPENDENCY_ERROR
    assert "$.objects[1].binding.id" in result["dependencies"]
    assert (isolated_root / "gpt" / "scene.json").read_bytes() == before


def test_v04_scenescript_attachment_remains_editor_required(isolated_root: Path) -> None:
    _write_scene(isolated_root, _confirmed_lpoint_scene(1))
    application.work_on_project("gpt")
    before = (isolated_root / "gpt" / "scene.json").read_bytes()
    result = application.attach_scenescript(2, "scripts/new.js")
    assert result["status"] == application.EDITOR_REQUIRED
    assert result["edited"] is False
    assert (isolated_root / "gpt" / "scene.json").read_bytes() == before


def test_v04_multi_operation_transaction_uses_one_backup(isolated_root: Path) -> None:
    _write_scene(isolated_root, _confirmed_lpoint_scene(0))
    application.work_on_project("gpt")
    result = application.edit_scene_objects(
        [
            {"op": "create_primitive", "kind": "point_light"},
            {"op": "set_transform", "object_id": 1, "position": [1, 2, 3]},
            {"op": "set_property", "object_id": 1, "property": "radius", "value": 42},
        ]
    )
    assert result["status"] == "committed"
    assert result["transaction"]["operationCount"] == 3
    assert result["transaction"]["backupCount"] == 1
    scene = _read_scene(isolated_root)
    assert scene["objects"][0]["origin"] == "1.00000 2.00000 3.00000"
    assert scene["objects"][0]["radius"] == 42


def test_v04_second_operation_failure_commits_nothing(isolated_root: Path) -> None:
    _write_scene(isolated_root, _confirmed_lpoint_scene(1))
    application.work_on_project("gpt")
    before = (isolated_root / "gpt" / "scene.json").read_bytes()
    result = application.edit_scene_objects(
        [
            {"op": "set_transform", "object_id": 2, "position": [1, 2, 3]},
            {"op": "set_property", "object_id": 2, "property": "unknown", "value": 1},
        ]
    )
    assert result["status"] == application.UNSUPPORTED_SCHEMA
    assert (isolated_root / "gpt" / "scene.json").read_bytes() == before


def test_v04_sha_mismatch_returns_project_changed(isolated_root: Path) -> None:
    _write_scene(isolated_root, _confirmed_lpoint_scene(1))
    application.work_on_project("gpt")
    inspected = application.inspect_scene_object(2)
    scene_path = isolated_root / "gpt" / "scene.json"
    scene_path.write_bytes(scene_path.read_bytes() + b"\n")
    result = application.set_object_transform(
        2,
        position=[1, 2, 3],
        expected_sha256=inspected["expectedSha256"],
    )
    assert result["status"] == application.PROJECT_CHANGED
    assert _read_scene(isolated_root)["objects"][0]["origin"] == "15.64404 15.90002 15.00000"


def test_v04_second_precommit_sha_check_catches_change_after_backup(
    isolated_root: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _write_scene(isolated_root, _confirmed_lpoint_scene(1))
    application.work_on_project("gpt")
    scene_path = isolated_root / "gpt" / "scene.json"
    original_backup = core.backup_active_project

    def backup_then_external_change():
        result = original_backup()
        scene_path.write_bytes(scene_path.read_bytes() + b"\n")
        return result

    monkeypatch.setattr(core, "backup_active_project", backup_then_external_change)
    result = application.set_object_transform(2, position=[1, 2, 3])
    assert result["status"] == application.PROJECT_CHANGED
    assert _read_scene(isolated_root)["objects"][0]["origin"] == "15.64404 15.90002 15.00000"


def test_v04_post_write_validation_failure_rolls_back(
    isolated_root: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _write_scene(isolated_root, _confirmed_lpoint_scene(1))
    application.work_on_project("gpt")
    scene_path = isolated_root / "gpt" / "scene.json"
    before = scene_path.read_bytes()
    original_validate = core.validate_active_project
    calls = {"count": 0}

    def fail_once():
        calls["count"] += 1
        if calls["count"] == 1:
            return {
                "project": "gpt",
                "valid": False,
                "errors": ["forced post-write validation failure"],
                "warnings": [],
            }
        return original_validate()

    monkeypatch.setattr(core, "validate_active_project", fail_once)
    result = application.set_object_property(2, "radius", 99)
    assert result["edited"] is False
    assert result["rolledBack"] is True
    assert result["reason"] == "post_edit_validation_failed"
    assert scene_path.read_bytes() == before


def test_v04_multifile_edit_rolls_back_every_text_file(
    isolated_root: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    scripts = isolated_root / "gpt" / "scripts"
    scripts.mkdir(exist_ok=True)
    script_path = scripts / "existing.js"
    script_path.write_text("export const value = 1;\n", encoding="utf-8")
    application.work_on_project("gpt")
    project_path = isolated_root / "gpt" / "project.json"
    before_project = project_path.read_bytes()
    before_script = script_path.read_bytes()
    metadata = json.loads(before_project.decode("utf-8"))
    metadata["title"] = "Transactional title"
    original_validate = core.validate_active_project
    calls = {"count": 0}

    def fail_once():
        calls["count"] += 1
        if calls["count"] == 1:
            return {
                "project": "gpt",
                "valid": False,
                "errors": ["forced multi-file validation failure"],
                "warnings": [],
            }
        return original_validate()

    monkeypatch.setattr(core, "validate_active_project", fail_once)
    result = application.edit_project(
        [
            {"path": "project.json", "content": json.dumps(metadata)},
            {"path": "scripts/existing.js", "content": "export const value = 2;\n"},
        ]
    )
    assert result["edited"] is False
    assert result["rolledBack"] is True
    assert project_path.read_bytes() == before_project
    assert script_path.read_bytes() == before_script


def test_v04_multifile_precommit_sha_mismatch_writes_nothing(
    isolated_root: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    scripts = isolated_root / "gpt" / "scripts"
    scripts.mkdir(exist_ok=True)
    script_path = scripts / "existing.js"
    script_path.write_text("export const value = 1;\n", encoding="utf-8")
    application.work_on_project("gpt")
    project_path = isolated_root / "gpt" / "project.json"
    before_project = project_path.read_bytes()
    metadata = json.loads(before_project.decode("utf-8"))
    metadata["title"] = "Should not commit"
    original_backup = core.backup_active_project

    def backup_then_change_script():
        result = original_backup()
        script_path.write_text("external edit\n", encoding="utf-8")
        return result

    monkeypatch.setattr(core, "backup_active_project", backup_then_change_script)
    result = application.edit_project(
        [
            {"path": "project.json", "content": json.dumps(metadata)},
            {"path": "scripts/existing.js", "content": "export const value = 2;\n"},
        ]
    )
    assert result["status"] == application.PROJECT_CHANGED
    assert project_path.read_bytes() == before_project
    assert script_path.read_text(encoding="utf-8") == "external edit\n"


def test_v04_later_multifile_write_failure_rolls_back_all_files(
    isolated_root: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    scripts = isolated_root / "gpt" / "scripts"
    scripts.mkdir(exist_ok=True)
    script_path = scripts / "existing.js"
    script_path.write_text("export const value = 1;\n", encoding="utf-8")
    application.work_on_project("gpt")
    project_path = isolated_root / "gpt" / "project.json"
    before_project = project_path.read_bytes()
    before_script = script_path.read_bytes()
    metadata = json.loads(before_project.decode("utf-8"))
    metadata["title"] = "Must roll back"
    original_atomic = core._atomic_write_bytes
    calls = {"count": 0}

    def fail_second_write(target: Path, payload: bytes) -> None:
        calls["count"] += 1
        if calls["count"] == 2:
            raise OSError("forced second-file write failure")
        original_atomic(target, payload)

    monkeypatch.setattr(core, "_atomic_write_bytes", fail_second_write)
    result = application.edit_project(
        [
            {"path": "project.json", "content": json.dumps(metadata)},
            {"path": "scripts/existing.js", "content": "export const value = 2;\n"},
        ]
    )
    assert result["edited"] is False
    assert result["rolledBack"] is True
    assert result["reason"] == "atomic_write_failed"
    assert result["rollbackValidation"]["valid"] is True
    assert project_path.read_bytes() == before_project
    assert script_path.read_bytes() == before_script


def test_v04_post_write_byte_mismatch_rolls_back(
    isolated_root: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    application.work_on_project("gpt")
    project_path = isolated_root / "gpt" / "project.json"
    before = project_path.read_bytes()
    metadata = json.loads(before.decode("utf-8"))
    metadata["title"] = "Must fail readback"
    original_atomic = core._atomic_write_bytes
    calls = {"count": 0}

    def corrupt_first_write(target: Path, payload: bytes) -> None:
        calls["count"] += 1
        if calls["count"] == 1:
            original_atomic(target, payload + b" ")
        else:
            original_atomic(target, payload)

    monkeypatch.setattr(core, "_atomic_write_bytes", corrupt_first_write)
    result = application.edit_project(
        [{"path": "project.json", "content": json.dumps(metadata)}]
    )
    assert result["edited"] is False
    assert result["rolledBack"] is True
    assert result["reason"] == "post_write_readback_failed"
    assert result["rollbackValidation"]["valid"] is True
    assert project_path.read_bytes() == before


def test_v04_background_object_ops_never_invoke_ui(
    isolated_root: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _write_scene(isolated_root, _confirmed_lpoint_scene(1))
    application.work_on_project("gpt")

    def forbidden(*args, **kwargs):
        raise AssertionError("background object operation invoked UI automation")

    for name in (
        "ensure_project_editor",
        "create_builtin_primitive",
        "save_active_project_editor",
    ):
        monkeypatch.setattr(application.editor_workflow, name, forbidden)
    for name in (
        "get_editor_window",
        "focus_editor",
        "click_editor",
        "double_click_editor",
        "type_editor",
        "press_editor_key",
        "hotkey_editor",
        "launch_wallpaper_engine",
    ):
        if hasattr(application.editor_workflow.ui, name):
            monkeypatch.setattr(application.editor_workflow.ui, name, forbidden)

    inspected = application.inspect_scene_object(2)
    assert inspected["status"] == scene_schema.BACKGROUND_SUPPORTED
    transformed = application.set_object_transform(2, position=[1, 2, 3])
    assert transformed["status"] == "committed"
    changed = application.set_object_property(2, "visible", False)
    assert changed["status"] == "committed"


def test_v04_capabilities_report_exact_background_boundary(isolated_root: Path) -> None:
    application.work_on_project("gpt")
    result = application.get_operation_capabilities()
    caps = result["sceneObjects"]["capabilities"]
    assert caps["inspect_object"] == scene_schema.BACKGROUND_SUPPORTED
    assert caps["transform_object"] == scene_schema.BACKGROUND_SUPPORTED
    assert caps["property_edit"] == scene_schema.BACKGROUND_SUPPORTED
    assert caps["create_primitive"] == scene_schema.BACKGROUND_SUPPORTED
    assert caps["delete_object"] == scene_schema.BACKGROUND_SUPPORTED
    assert caps["attach_scenescript"] == scene_schema.EDITOR_REQUIRED
    assert caps["save_editor_session"] == scene_schema.EDITOR_REQUIRED


def _v5_particle_example() -> dict:
    return {
        "id": 44,
        "instanceoverride": {
            "brightness": 5.0,
            "controlpoint1": "126.88210 5.94312 0.00000",
            "id": 48,
            "size": 1.25,
        },
        "name": "Thunderbolt",
        "origin": "131.71509 232.80440 0.00000",
        "particle": "particles/presets/thunderbolt.json",
        "scale": "0.39775 0.39775 0.39775",
    }


def test_v05_v3_schema_never_matches_v5_scene() -> None:
    scene = _confirmed_lpoint_scene(1)
    scene["version"] = 5
    assert scene_schema.identify_object_schema(scene, scene["objects"][0]) is None


def test_v05_v5_schema_never_matches_v3_scene(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    v5_schema = {
        "registryVersion": scene_schema.REGISTRY_VERSION,
        "sceneVersions": [5],
        "discriminator": {"field": "particle", "value": "fixture-v5"},
        "requiredFields": ["id", "particle"],
        "optionalFields": [],
        "transform": {},
        "properties": {},
        "id": {"representation": "positive_integer"},
        "parentReferences": "unconfirmed",
        "serializationLocation": "$.objects[]",
        "insertion": "unconfirmed",
        "scriptAttachment": None,
        "prototypeSource": "test fixture only",
        "provenance": ["test fixture only"],
    }
    monkeypatch.setitem(scene_schema.SCHEMA_REGISTRY, "test_v5_only", v5_schema)
    obj = {"id": 1, "particle": "fixture-v5"}
    v5_scene = {"version": 5, "objects": [obj]}
    v3_scene = {"version": 3, "objects": [obj]}
    assert scene_schema.identify_object_schema(v5_scene, obj)["schemaId"] == "test_v5_only"
    assert scene_schema.identify_object_schema(v3_scene, obj) is None


def test_v05_partial_key_match_fails_closed() -> None:
    scene = _confirmed_lpoint_scene(0)
    obj = {"id": 2, "light": "lpoint", "origin": "0 0 0"}
    scene["objects"] = [obj]
    with pytest.raises(scene_schema.SceneSchemaError, match="missing required fields"):
        scene_schema.validate_confirmed_object(scene, obj)


def test_v05_unknown_fields_are_not_silently_discarded() -> None:
    scene = _confirmed_lpoint_scene(1)
    obj = scene["objects"][0]
    obj["futureField"] = {"opaque": True}
    before = json.loads(json.dumps(obj))
    with pytest.raises(scene_schema.SceneSchemaError, match="unmodeled fields"):
        scene_schema.set_transform(scene, 2, position=[1, 2, 3])
    assert obj == before


def test_v05_transform_and_property_preserve_unrelated_confirmed_fields() -> None:
    scene = _confirmed_lpoint_scene(1)
    obj = scene["objects"][0]
    original = json.loads(json.dumps(obj))

    scene_schema.set_transform(scene, 2, position=[7, 8, 9])
    for key in set(original) - {"origin"}:
        assert obj[key] == original[key]

    before_property = json.loads(json.dumps(obj))
    scene_schema.set_property(scene, 2, "intensity", 3.5)
    for key in set(before_property) - {"intensity"}:
        assert obj[key] == before_property[key]


def test_v05_census_records_complete_single_v5_signature() -> None:
    particle = _v5_particle_example()
    result = scene_schema.build_v5_schema_census(
        [
            {
                "sourceRoot": "wallpaper_engine_installation",
                "sourceFile": "assets/presets/lightning/previewthunderbolt/scene.json",
                "scene": {"version": 5, "objects": [particle]},
            }
        ]
    )
    assert result["status"] == scene_schema.MANUAL_FIXTURE_REQUIRED
    assert result["v5SceneCount"] == 1
    assert result["populatedV5SceneCount"] == 1
    assert result["objectsFound"] == 1
    assert result["signatureCount"] == 1
    assert result["schemasPromoted"] == []
    entry = result["objectEntries"][0]
    assert entry["completeKeySet"] == [
        "id",
        "instanceoverride",
        "name",
        "origin",
        "particle",
        "scale",
    ]
    assert entry["fieldTypes"]["instanceoverride"] == "object"
    assert entry["nestedFieldTypes"]["$.instanceoverride.id"] == "integer"
    assert entry["transformRepresentation"]["position"]["representation"] == (
        "space_separated_vec3_string"
    )
    assert entry["transformRepresentation"]["rotation"]["representation"] == "absent"
    assert entry["transformRepresentation"]["scale"]["representation"] == (
        "space_separated_vec3_string"
    )
    assert entry["idRepresentation"] == "positive_integer"
    assert entry["discriminatorCandidates"] == [
        {
            "field": "particle",
            "value": "particles/presets/thunderbolt.json",
            "status": "observed_candidate_only",
        }
    ]
    refs = {item["path"]: item for item in entry["referenceLookingFields"]}
    assert refs["$.particle"]["kind"] == "file_path_string"
    assert refs["$.id"]["semanticsConfirmed"] is False
    assert refs["$.instanceoverride.id"]["semanticsConfirmed"] is False
    assert entry["confidence"] == "single_direct_example_only"
    assert entry["repeatedMatchingExamples"] == []
    assert result["manualFixtureAction"].startswith(
        "In disposable gpt_mcp_lab, add exactly one built-in Point Light"
    )


def test_v05_census_groups_repeated_exact_signatures_without_promoting() -> None:
    first = _v5_particle_example()
    second = json.loads(json.dumps(first))
    second["id"] = 45
    second["name"] = "Thunderbolt 2"
    result = scene_schema.build_v5_schema_census(
        [
            {
                "sourceRoot": "installation",
                "sourceFile": "one/scene.json",
                "scene": {"version": 5, "objects": [first]},
            },
            {
                "sourceRoot": "installation",
                "sourceFile": "two/scene.json",
                "scene": {"version": 5, "objects": [second]},
            },
        ]
    )
    assert result["signatureCount"] == 1
    assert result["signatures"][0]["exampleCount"] == 2
    assert result["signatures"][0]["repeated"] is True
    assert result["signatures"][0]["confidence"] == "repeated_direct_examples"
    assert result["signatures"][0]["promotionEligible"] is False
    assert len(result["objectEntries"][0]["repeatedMatchingExamples"]) == 1


def test_v05_census_tool_is_read_only_and_uses_configured_root(
    isolated_root: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    evidence = isolated_root / "evidence"
    evidence.mkdir()
    (evidence / "scene.json").write_text(
        json.dumps({"version": 5, "objects": [_v5_particle_example()]}),
        encoding="utf-8",
    )

    def forbidden(*args, **kwargs):
        raise AssertionError("V5 schema census invoked editor/UI automation")

    for name in (
        "ensure_project_editor",
        "create_builtin_primitive",
        "save_active_project_editor",
    ):
        monkeypatch.setattr(application.editor_workflow, name, forbidden)
    result = application.get_v5_schema_census()
    assert result["status"] == scene_schema.MANUAL_FIXTURE_REQUIRED
    assert result["background_mode"] is True
    assert result["readOnlyResearch"] is True
    assert result["uiAutomationUsed"] is False
    assert result["readRoots"] == [
        {
            "name": "configured_myprojects",
            "path": str(isolated_root.resolve()),
            "available": True,
            "sceneFileCount": 2,
        }
    ]
    assert result["v5SceneCount"] == 2
    assert result["populatedV5SceneCount"] == 1
    assert result["objectsFound"] == 1


def test_v05_capabilities_include_read_only_census(isolated_root: Path) -> None:
    application.work_on_project("gpt")
    result = application.get_operation_capabilities()
    assert (
        result["backgroundOperations"]["v5_schema_census"]
        == "read_only_background_supported"
    )


def test_v07_editor_bridge_capabilities_are_internal_only_and_read_only(
    isolated_root: Path,
) -> None:
    application.work_on_project("gpt")
    project = isolated_root / "gpt"
    before = {
        p.relative_to(project).as_posix(): p.read_bytes()
        for p in project.rglob("*")
        if p.is_file()
    }

    result = application.get_editor_bridge_capabilities()

    after = {
        p.relative_to(project).as_posix(): p.read_bytes()
        for p in project.rglob("*")
        if p.is_file()
    }
    assert result["classification"] == "INTERNAL_ONLY"
    assert result["status"] == "internal_bridge_only"
    assert result["externalInvocationPossible"] is False
    assert result["mutationPrototypeAvailable"] is False
    assert result["researchPolicy"]["liveProjectMutation"] is False
    assert before == after


def test_v07_editor_bridge_reports_confirmed_signatures(isolated_root: Path) -> None:
    application.work_on_project("gpt")
    result = application.get_editor_bridge_capabilities()
    methods = result["confirmedMethods"]

    assert methods["openProject"]["signature"] == "openProject(path)"
    assert methods["addLight"]["signature"] == "addLight(options)"
    assert methods["addLight"]["confirmedUiExample"] == {"color": "1 1 1"}
    assert methods["forceSave"]["signature"] == "forceSave()"
    assert methods["forceSave"]["arguments"] == []
    assert methods["forceSave"]["saveChain"][-1] == "forceSave()"


def test_v07_operation_capabilities_do_not_advertise_direct_bridge_mutation(
    isolated_root: Path,
) -> None:
    application.work_on_project("gpt")
    result = application.get_operation_capabilities()

    assert result["editorBridge"] == {
        "classification": "INTERNAL_ONLY",
        "status": "internal_bridge_only",
        "externalInvocationPossible": False,
        "capabilityTool": "get_editor_bridge_capabilities",
    }


def test_v07_editor_bridge_method_surface_contains_confirmed_editor_calls(
    isolated_root: Path,
) -> None:
    application.work_on_project("gpt")
    result = application.get_editor_bridge_capabilities()
    observed = set(result["observedMethods"])

    assert {"openProject", "addLight", "forceSave"} <= observed
    assert result["observedMethodCount"] == len(result["observedMethods"])


def _v08_install_fixture(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    root = tmp_path / "wallpaper_engine"
    scripts = root / "ui" / "dist" / "scripts" / "scripts.js"
    scripts.parent.mkdir(parents=True)
    scripts.write_text(
        'E.callEditor("openProject",t).then(function(e){k.project=e;});'
        'e("ui_editor_effects_modal_light_name","light","description",{color:"1 1 1"});'
        'function ke(e){E.callEditor("addLight",e).then(T)}'
        'case"light":ke({color:e.options.color});break;'
        'function T(e,t){var a=e.items;k.project.tree=a;angular.merge(k.project.objectproperties,e.objectproperties)}'
        'E.callEditor("sendAssetPropertyChange",c);'
        'E.callEditor("saveProjectData",angular.toJson(k.project.data));'
        'E.callEditor("saveSceneGeneralData",angular.toJson(k.project.scenegeneraldata));'
        'E.callEditor("forceSave");'
        'changelog: migrated to new build system',
        encoding="utf-8",
    )
    modeleditor = root / "assets" / "scenes" / "modeleditor" / "scene.json"
    modeleditor.parent.mkdir(parents=True)
    first = json.loads(json.dumps(scene_schema.LPOINT_PROTOTYPE))
    second = json.loads(json.dumps(scene_schema.LPOINT_PROTOTYPE))
    second["id"] = 3
    modeleditor.write_text(
        json.dumps({"version": 3, "objects": [first, second]}),
        encoding="utf-8",
    )
    legacy = root / "assets" / "scenes" / "particleelementpreviews" / "collisionmodel" / "scene.json"
    legacy.parent.mkdir(parents=True)
    legacy.write_text(
        json.dumps(
            {
                "version": 0,
                "objects": [
                    {
                        "id": 28,
                        "light": "lpoint",
                        "origin": "0 0 0",
                        "angles": "0 0 0",
                        "color": "1 1 1",
                        "intensity": 6.0,
                        "radius": 800.0,
                        "castshadow": True,
                    }
                ],
            }
        ),
        encoding="utf-8",
    )
    monkeypatch.setattr(serialization_research, "INSTALL_ROOT", root)
    return root


def test_v08_static_serialization_research_fails_closed_on_v5_point_light(
    isolated_root: Path,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    install_root = _v08_install_fixture(tmp_path, monkeypatch)
    application.work_on_project("gpt")
    project = isolated_root / "gpt"
    project_before = {
        p.relative_to(project).as_posix(): p.read_bytes()
        for p in project.rglob("*")
        if p.is_file()
    }
    shipped_before = {
        p.relative_to(install_root).as_posix(): p.read_bytes()
        for p in install_root.rglob("*")
        if p.is_file()
    }

    for name in ("ensure_project_editor", "inspect_editor_accessibility"):
        monkeypatch.setattr(
            application.editor_workflow,
            name,
            lambda *args, **kwargs: (_ for _ in ()).throw(
                AssertionError("V0.8 static research invoked editor/UI automation")
            ),
        )

    result = application.get_scene_serialization_research()

    assert result["status"] == "v5_point_light_still_unconfirmed"
    assert result["background_mode"] is True
    assert result["uiAutomationUsed"] is False
    assert result["editorLaunched"] is False
    assert result["v5PointLightConfirmed"] is False
    assert result["v3PreservedUnchangedThroughV5Confirmed"] is False
    assert result["schemasPromoted"] == []
    assert result["v5Census"]["pointLightExamples"] == []
    assert result["migrationPipeline"]["v3ToV5Behavior"] == "unconfirmed"
    assert result["serializerPipeline"]["canonicalSceneObjectSerializerConfirmed"] is False
    assert result["pointLightCreation"]["javascriptArguments"] == {"color": "1 1 1"}
    assert result["pointLightCreation"]["idGeneration"] == "native_owned_algorithm_unconfirmed"
    assert result["v3PointLightEvidence"]["sceneVersion"] == 3
    assert result["v3PointLightEvidence"]["exampleCount"] == 2
    assert result["v3PointLightEvidence"]["repeatedExactStructuralSignature"] is True
    assert all(entry["sourceHash"] for entry in result["provenance"])
    assert project_before == {
        p.relative_to(project).as_posix(): p.read_bytes()
        for p in project.rglob("*")
        if p.is_file()
    }
    assert shipped_before == {
        p.relative_to(install_root).as_posix(): p.read_bytes()
        for p in install_root.rglob("*")
        if p.is_file()
    }


def test_v08_operation_capabilities_report_static_research_only(isolated_root: Path) -> None:
    application.work_on_project("gpt")
    result = application.get_operation_capabilities()
    assert (
        result["backgroundOperations"]["scene_serialization_static_research"]
        == "read_only_background_supported"
    )
    assert result["sceneSerializationResearch"] == {
        "status": "v5_point_light_still_unconfirmed",
        "v5PointLightConfirmed": False,
        "capabilityTool": "get_scene_serialization_research",
    }


def test_v08_v3_schema_provenance_does_not_promote_v5() -> None:
    schema = scene_schema.registry_report()["confirmedObjectTypes"][scene_schema.LPOINT_SCHEMA_ID]
    assert schema["sceneVersions"] == [3]
    details = schema["provenanceDetails"]
    assert details[0]["sourceHash"] == "95e1a132977c18b4da1dd888c98af2ae5a047d57caf5682a2c3910c20900a60a"
    assert details[0]["confidence"] == "confirmed_v3_only"


def _write_pkg(path: Path, entries: list[tuple[str, bytes]], version: str = "PKGV0001") -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    table = bytearray()
    payload = bytearray()
    for name, content in entries:
        encoded = name.encode("utf-8")
        table += struct.pack("<I", len(encoded))
        table += encoded
        table += struct.pack("<II", len(payload), len(content))
        payload += content
    encoded_version = version.encode("ascii")
    path.write_bytes(
        struct.pack("<I", len(encoded_version))
        + encoded_version
        + struct.pack("<I", len(entries))
        + bytes(table)
        + bytes(payload)
    )


def _workshop_item(root: Path, workshop_id: str, scene: dict, *, title: str | None = None) -> Path:
    item = root / workshop_id
    item.mkdir(parents=True, exist_ok=True)
    (item / "project.json").write_text(
        json.dumps(
            {
                "title": title or workshop_id,
                "type": "scene",
                "file": "scene.json",
            }
        ),
        encoding="utf-8",
    )
    _write_pkg(
        item / "scene.pkg",
        [
            ("scene.json", json.dumps(scene).encode("utf-8")),
            ("materials/test.json", b'{"test":true}'),
        ],
    )
    return item


def test_v09_safe_pkg_parser_reads_relative_scene_entry(tmp_path: Path) -> None:
    pkg = tmp_path / "scene.pkg"
    _write_pkg(pkg, [("scene.json", b'{"version":5,"objects":[]}')])
    result = workshop_schema.parse_pkg_index(pkg)
    assert result["packageVersion"] == "PKGV0001"
    assert result["fileCount"] == 1
    assert result["entries"][0]["name"] == "scene.json"
    assert result["entries"][0]["offset"] == 0


@pytest.mark.parametrize("unsafe_name", ["../scene.json", "/scene.json", "C:/scene.json", "a/../scene.json"])
def test_v09_pkg_parser_rejects_traversal_and_absolute_paths(
    tmp_path: Path,
    unsafe_name: str,
) -> None:
    pkg = tmp_path / "scene.pkg"
    _write_pkg(pkg, [(unsafe_name, b"{}")])
    with pytest.raises(workshop_schema.PackageError):
        workshop_schema.parse_pkg_index(pkg)


def test_v09_pkg_parser_rejects_oversized_package(tmp_path: Path) -> None:
    pkg = tmp_path / "scene.pkg"
    _write_pkg(pkg, [("scene.json", b"{}")])
    with pytest.raises(workshop_schema.PackageError, match="package exceeds size limit"):
        workshop_schema.parse_pkg_index(pkg, max_package_bytes=4)


def test_v09_pkg_parser_rejects_malformed_and_duplicate_entries(tmp_path: Path) -> None:
    malformed = tmp_path / "malformed.pkg"
    malformed.write_bytes(b"\x08\x00\x00")
    with pytest.raises(workshop_schema.PackageError):
        workshop_schema.parse_pkg_index(malformed)

    duplicate = tmp_path / "duplicate.pkg"
    _write_pkg(duplicate, [("scene.json", b"{}"), ("SCENE.JSON", b"{}")])
    with pytest.raises(workshop_schema.PackageError, match="duplicate archive entry"):
        workshop_schema.parse_pkg_index(duplicate)


def test_v09_scan_rejects_invalid_scene_json_and_preserves_workshop(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    root = tmp_path / "workshop" / "431960"
    item = root / "100"
    item.mkdir(parents=True)
    (item / "project.json").write_text(
        json.dumps({"title": "Bad", "type": "scene", "file": "scene.json"}),
        encoding="utf-8",
    )
    _write_pkg(item / "scene.pkg", [("scene.json", b"{bad json")])
    before = {p.name: (p.read_bytes(), p.stat().st_mtime_ns) for p in item.iterdir() if p.is_file()}
    cache = tmp_path / "cache"
    monkeypatch.setenv(workshop_schema.WORKSHOP_ROOT_ENV, str(root))
    monkeypatch.setenv(workshop_schema.WORKSHOP_CACHE_ENV, str(cache))
    result = workshop_schema.scan_workshop_schema_corpus()
    assert result["packagesFound"] == 1
    assert result["packagesParsed"] == 0
    assert result["failedOrCorruptPackages"] == 1
    assert "invalid scene.json" in result["failures"][0]["reason"]
    after = {p.name: (p.read_bytes(), p.stat().st_mtime_ns) for p in item.iterdir() if p.is_file()}
    assert before == after


def test_v09_scan_separates_v3_v5_groups_and_records_provenance(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    root = tmp_path / "workshop" / "431960"
    light = {
        "id": 1,
        "light": "lpoint",
        "origin": "0 0 0",
        "angles": "0 0 0",
        "scale": "1 1 1",
        "color": "1 1 1",
        "intensity": 1.0,
        "radius": 100,
        "visible": True,
        "locktransforms": False,
        "name": "",
        "parallaxDepth": "0 0",
    }
    _workshop_item(root, "501", {"version": 5, "objects": [light]})
    second = json.loads(json.dumps(light))
    second["id"] = 2
    second["radius"] = 200
    _workshop_item(root, "502", {"version": 5, "objects": [second]})
    third = json.loads(json.dumps(light))
    third["id"] = 3
    _workshop_item(root, "503", {"version": 3, "objects": [third]})
    cache = tmp_path / "cache"
    monkeypatch.setenv(workshop_schema.WORKSHOP_ROOT_ENV, str(root))
    monkeypatch.setenv(workshop_schema.WORKSHOP_CACHE_ENV, str(cache))

    result = workshop_schema.scan_workshop_schema_corpus()

    assert result["packagesParsed"] == 3
    assert result["sceneVersionsFound"] == {"3": 1, "5": 2}
    assert result["v5ObjectsFound"] == 2
    assert result["v5PointLightExamples"] == 2
    assert result["schemasPromoted"] == []
    assert len(result["candidatePromotableSchemas"]) == 1
    candidate = result["candidatePromotableSchemas"][0]
    assert candidate["sceneVersion"] == 5
    assert candidate["matchingExampleCount"] == 2
    assert candidate["distinctWorkshopCount"] == 2
    assert candidate["workshopIds"] == ["501", "502"]
    assert len(candidate["packageHashes"]) == 2
    assert len(candidate["sceneHashes"]) == 2
    assert candidate["completeKeySet"] == sorted(light)
    v3_groups = [group for group in result["objectGroups"] if group["sceneVersion"] == 3]
    assert len(v3_groups) == 1
    assert v3_groups[0]["candidatePromotable"] is False
    assert (cache / "501").is_dir()


def test_v09_scan_uses_no_editor_or_uia(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    root = tmp_path / "workshop" / "431960"
    _workshop_item(root, "600", {"version": 5, "objects": []})
    monkeypatch.setenv(workshop_schema.WORKSHOP_ROOT_ENV, str(root))
    monkeypatch.setenv(workshop_schema.WORKSHOP_CACHE_ENV, str(tmp_path / "cache"))

    def forbidden(*args, **kwargs):
        raise AssertionError("Workshop corpus scan invoked editor/UI automation")

    for name in (
        "ensure_project_editor",
        "inspect_editor_accessibility",
        "create_builtin_primitive",
        "save_active_project_editor",
    ):
        monkeypatch.setattr(application.editor_workflow, name, forbidden)

    result = application.scan_workshop_schema_corpus()
    assert result["packagesParsed"] == 1
    assert result["uiAutomationUsed"] is False
    assert result["editorLaunched"] is False
    assert result["security"]["workshopWrites"] is False


def test_v09_operation_capabilities_include_workshop_corpus(isolated_root: Path) -> None:
    application.work_on_project("gpt")
    result = application.get_operation_capabilities()
    assert result["backgroundOperations"]["workshop_schema_corpus"] == "read_only_background_supported"
    assert result["workshopSchemaCorpus"] == {
        "mode": "read_only_background",
        "appId": "431960",
        "capabilityTool": "scan_workshop_schema_corpus",
    }


def _public_scene(version: int, objects: list[dict]) -> bytes:
    return json.dumps({"version": version, "objects": objects}, sort_keys=True).encode("utf-8")


def _v5_public_lpoint(object_id: int, *, radius: int = 100, origin: str = "0 0 0") -> dict:
    return {
        "angles": "0 0 0",
        "color": "1 1 1",
        "id": object_id,
        "intensity": 1.0,
        "light": "lpoint",
        "locktransforms": False,
        "name": "",
        "origin": origin,
        "parallaxDepth": "0 0",
        "radius": radius,
        "scale": "1 1 1",
        "visible": True,
    }


def test_v10_public_url_validation_rejects_non_https_and_private_targets() -> None:
    with pytest.raises(public_schema.PublicSchemaError, match="HTTPS"):
        public_schema._validate_public_https_url("http://example.com/scene.json", resolve_host=False)
    with pytest.raises(public_schema.PublicSchemaError, match="private/non-routable"):
        public_schema._validate_public_https_url("https://127.0.0.1/scene.json", resolve_host=False)
    with pytest.raises(public_schema.PublicSchemaError, match="invalid authority"):
        public_schema._validate_public_https_url(
            "https://user:pass@example.com/scene.json", resolve_host=False
        )
    handler = public_schema._SafeRedirectHandler()
    request = __import__("urllib.request", fromlist=["Request"]).Request("https://example.com/a")
    with pytest.raises(public_schema.PublicSchemaError, match="HTTPS"):
        handler.redirect_request(request, None, 302, "Found", {}, "http://example.com/b")


def test_v10_public_scan_deduplicates_scene_hashes_and_separates_versions(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    scene_v5 = _public_scene(
        5,
        [
            {
                "id": 44,
                "instanceoverride": {"brightness": 5.0, "id": 48},
                "name": "Thunderbolt",
                "origin": "1 2 0",
                "particle": "particles/presets/thunderbolt.json",
                "scale": "1 1 1",
            }
        ],
    )
    scene_v3 = _public_scene(3, [_v5_public_lpoint(2)])
    payloads = {
        "https://raw.githubusercontent.com/a/r/c1/a.json": scene_v5,
        "https://raw.githubusercontent.com/b/r/c2/copy.json": scene_v5,
        "https://raw.githubusercontent.com/c/r/c3/legacy.json": scene_v3,
    }

    def fake_download(url: str, *, max_bytes: int = public_schema.MAX_PUBLIC_SOURCE_BYTES):
        return payloads[url], url

    monkeypatch.setattr(public_schema, "_download_url", fake_download)
    monkeypatch.setenv(public_schema.PUBLIC_CACHE_ENV, str(tmp_path / "public-cache"))
    result = public_schema.scan_public_schema_corpus(list(payloads))

    assert result["directSourcesAcquired"] == 3
    assert result["uniqueScenes"] == 2
    assert result["deduplicatedSceneCopies"] == 1
    assert result["sceneVersionsFound"] == {"3": 1, "5": 1}
    assert result["v5ScenesFound"] == 1
    assert result["v5PointLightsFound"] == 0
    assert result["schemasPromoted"] == []
    assert result["schemasRejected"][0]["sceneVersion"] == 5
    assert all(entry["sourceHash"] for entry in result["provenance"])


def test_v10_public_scan_marks_two_independent_v5_lpoints_as_promotable_candidate(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    urls = [
        "https://raw.githubusercontent.com/a/r/c1/scene.json",
        "https://raw.githubusercontent.com/b/r/c2/scene.json",
    ]
    payloads = {
        urls[0]: _public_scene(5, [_v5_public_lpoint(1, radius=100, origin="0 0 0")]),
        urls[1]: _public_scene(5, [_v5_public_lpoint(9, radius=250, origin="10 20 30")]),
    }

    monkeypatch.setattr(
        public_schema,
        "_download_url",
        lambda url, max_bytes=public_schema.MAX_PUBLIC_SOURCE_BYTES: (payloads[url], url),
    )
    monkeypatch.setenv(public_schema.PUBLIC_CACHE_ENV, str(tmp_path / "public-cache"))
    result = public_schema.scan_public_schema_corpus(urls)

    assert result["v5PointLightsFound"] == 2
    assert len(result["repeatedV5Signatures"]) == 1
    assert len(result["candidatePromotableSchemas"]) == 1
    candidate = result["candidatePromotableSchemas"][0]
    assert candidate["distinctSceneCount"] == 2
    assert candidate["distinctSourceCount"] == 2
    assert candidate["discriminators"] == [{"field": "light", "value": "lpoint"}]
    assert candidate["completeKeySet"] == sorted(_v5_public_lpoint(1))
    assert candidate["confidence"] == "multiple_independent_direct_v5_serializations"
    comparison = result["v5PointLightComparisons"][0]
    assert comparison["stableDiscriminator"] == {"field": "light", "value": "lpoint"}
    assert comparison["exampleCount"] == 2
    assert set(comparison["differingValues"]) >= {"id", "origin", "radius"}
    assert comparison["possibleDefaults"] == "not_inferred_from_serialized_examples"
    assert result["schemasPromoted"] == []


def test_v10_public_pkg_uses_existing_hardened_parser_and_extracts_only_scene_json(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    package_file = tmp_path / "source.pkg"
    _write_pkg(
        package_file,
        [
            ("scene.json", _public_scene(5, [])),
            ("scripts/main.js", b"throw new Error('must never execute')"),
            ("bin/tool.exe", b"MZ-not-executable-fixture"),
        ],
        version="PKGV0023",
    )
    package_bytes = package_file.read_bytes()
    url = "https://raw.githubusercontent.com/a/r/c1/scene.pkg"
    monkeypatch.setattr(
        public_schema,
        "_download_url",
        lambda requested, max_bytes=public_schema.MAX_PUBLIC_SOURCE_BYTES: (package_bytes, requested),
    )
    monkeypatch.setenv(public_schema.PUBLIC_CACHE_ENV, str(tmp_path / "public-cache"))
    original_parser = workshop_schema.parse_pkg_index
    calls = {"count": 0}

    def parser_spy(path: Path, **kwargs):
        calls["count"] += 1
        return original_parser(path, **kwargs)

    monkeypatch.setattr(workshop_schema, "parse_pkg_index", parser_spy)
    result = public_schema.scan_public_schema_corpus([url])

    assert calls["count"] == 1
    assert result["directSourcesAcquired"] == 1
    assert result["provenance"][0]["sourceType"] == "scene_pkg"
    assert result["provenance"][0]["packageHash"]
    assert result["security"]["pkgExtractedContent"] == ["scene.json"]
    assert result["security"]["scriptsExecuted"] is False
    assert result["security"]["dllExeLoaded"] is False
    cached = list((tmp_path / "public-cache").rglob("*"))
    assert not any(path.name == "main.js" or path.suffix.casefold() == ".exe" for path in cached)


def test_v10_public_scan_rejects_malformed_pkg_and_invalid_json(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    urls = [
        "https://raw.githubusercontent.com/a/r/c1/bad.pkg",
        "https://raw.githubusercontent.com/a/r/c1/bad.json",
    ]
    payloads = {urls[0]: b"not-a-pkg", urls[1]: b"{bad json"}
    monkeypatch.setattr(
        public_schema,
        "_download_url",
        lambda url, max_bytes=public_schema.MAX_PUBLIC_SOURCE_BYTES: (payloads[url], url),
    )
    monkeypatch.setenv(public_schema.PUBLIC_CACHE_ENV, str(tmp_path / "public-cache"))
    result = public_schema.scan_public_schema_corpus(urls)
    assert result["directSourcesAcquired"] == 0
    assert result["uniqueScenes"] == 0
    assert len(result["failedSources"]) == 2
    assert result["schemasPromoted"] == []


def test_v10_public_scan_uses_no_editor_uia_or_native_ipc(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    url = "https://raw.githubusercontent.com/a/r/c1/scene.json"
    scene = _public_scene(5, [])
    monkeypatch.setattr(
        public_schema,
        "_download_url",
        lambda requested, max_bytes=public_schema.MAX_PUBLIC_SOURCE_BYTES: (scene, requested),
    )
    monkeypatch.setenv(public_schema.PUBLIC_CACHE_ENV, str(tmp_path / "public-cache"))

    def forbidden(*args, **kwargs):
        raise AssertionError("public schema scan invoked editor/UI automation")

    for name in (
        "ensure_project_editor",
        "inspect_editor_accessibility",
        "create_builtin_primitive",
        "save_active_project_editor",
    ):
        monkeypatch.setattr(application.editor_workflow, name, forbidden)

    result = application.scan_public_schema_corpus([url])
    assert result["background_mode"] is True
    assert result["uiAutomationUsed"] is False
    assert result["editorLaunched"] is False
    assert result["nativeIpcUsed"] is False


def test_v10_operation_capabilities_include_public_corpus(isolated_root: Path) -> None:
    application.work_on_project("gpt")
    result = application.get_operation_capabilities()
    assert result["backgroundOperations"]["public_schema_corpus"] == "read_only_background_supported"
    assert result["publicSchemaCorpus"] == {
        "mode": "read_only_background",
        "directEvidenceOnlyForPromotion": True,
        "capabilityTool": "scan_public_schema_corpus",
    }


def test_v11_registry_exposes_writable_and_read_only_statuses() -> None:
    report = scene_schema.registry_report()
    assert report["version"] == 2
    assert set(report["statusCategories"]) == {
        scene_schema.CONFIRMED_WRITABLE,
        scene_schema.CONFIRMED_READ_ONLY,
        scene_schema.SINGLE_EXAMPLE,
        scene_schema.SUPPORTING_EVIDENCE,
        scene_schema.UNKNOWN,
    }
    assert (
        report["confirmedObjectTypes"][scene_schema.LPOINT_SCHEMA_ID]["status"]
        == scene_schema.CONFIRMED_WRITABLE
    )
    thunderbolt = report["confirmedObjectTypes"][scene_schema.THUNDERBOLT_V5_SCHEMA_ID]
    assert thunderbolt["status"] == scene_schema.CONFIRMED_READ_ONLY
    assert thunderbolt["sceneVersions"] == [5]


def test_v11_v5_thunderbolt_is_inspectable_but_not_mutable(isolated_root: Path) -> None:
    particle = _v5_particle_example()
    _write_scene(isolated_root, {"version": 5, "objects": [particle]})
    application.work_on_project("gpt")

    inspected = application.inspect_scene_object(44)
    assert inspected["status"] == scene_schema.CONFIRMED_READ_ONLY
    assert inspected["schemaStatus"] == scene_schema.CONFIRMED_READ_ONLY
    assert inspected["schemaId"] == scene_schema.THUNDERBOLT_V5_SCHEMA_ID
    assert inspected["editableProperties"] == []
    assert inspected["transform"] == {
        "position": [131.71509, 232.8044, 0.0],
        "scale": [0.39775, 0.39775, 0.39775],
    }

    refused = application.set_object_transform(44, position=[1, 2, 3])
    assert refused["edited"] is False
    assert refused["status"] == application.UNSUPPORTED_SCHEMA
    assert "inspection-only" in refused["reason"]
    assert _read_scene(isolated_root)["objects"][0] == particle


def test_v11_cached_public_scan_never_uses_network(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    cache = tmp_path / "public-cache"
    raw = _public_scene(5, [_v5_particle_example()])
    digest = hashlib.sha256(raw).hexdigest()
    cached = cache / "scenes" / digest[:2] / f"{digest}.json"
    cached.parent.mkdir(parents=True)
    cached.write_bytes(raw)
    monkeypatch.setenv(public_schema.PUBLIC_CACHE_ENV, str(cache))

    def forbidden(*args, **kwargs):
        raise AssertionError("cache refresh attempted network access")

    monkeypatch.setattr(public_schema, "_download_url", forbidden)
    result = public_schema.scan_cached_public_schema_corpus()
    assert result["status"] == "ok"
    assert result["networkUsed"] is False
    assert result["uniqueScenes"] == 1
    assert result["v5ObjectsFound"] == 1
    assert result["provenance"][0]["sceneHash"] == digest


def test_v11_refresh_deduplicates_and_detects_new_passive_evidence(
    isolated_root: Path,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    install = tmp_path / "wallpaper_engine"
    shipped = install / "assets" / "scenes" / "modeleditor"
    shipped.mkdir(parents=True)
    (install / "version.json").write_text(
        json.dumps({"version": "9.9.9", "success": True}),
        encoding="utf-8",
    )
    shipped_scene = _public_scene(3, [_v5_public_lpoint(2)])
    (shipped / "scene.json").write_bytes(shipped_scene)

    workshop = tmp_path / "workshop" / "431960"
    first = workshop / "100"
    first.mkdir(parents=True)
    (first / "project.json").write_text(
        json.dumps({"title": "Fixture", "type": "scene", "file": "scene.json"}),
        encoding="utf-8",
    )
    shared_v5 = _public_scene(5, [_v5_particle_example()])
    _write_pkg(first / "scene.pkg", [("scene.json", shared_v5)], version="PKGV0023")

    public_cache = tmp_path / "public-cache"
    shared_hash = hashlib.sha256(shared_v5).hexdigest()
    cache_scene = public_cache / "scenes" / shared_hash[:2] / f"{shared_hash}.json"
    cache_scene.parent.mkdir(parents=True)
    cache_scene.write_bytes(shared_v5)

    monkeypatch.setenv("WALLPAPER_ENGINE_INSTALL_ROOT", str(install))
    monkeypatch.setenv(workshop_schema.WORKSHOP_ROOT_ENV, str(workshop))
    monkeypatch.setenv(workshop_schema.WORKSHOP_CACHE_ENV, str(tmp_path / "workshop-cache"))
    monkeypatch.setenv(public_schema.PUBLIC_CACHE_ENV, str(public_cache))
    monkeypatch.setenv(
        evidence_registry.EVIDENCE_STATE_ENV,
        str(isolated_root / "_mcp_state" / "schema_evidence.json"),
    )

    def forbidden(*args, **kwargs):
        raise AssertionError("refresh invoked foreground/editor/network automation")

    monkeypatch.setattr(public_schema, "_download_url", forbidden)
    for name in (
        "ensure_project_editor",
        "inspect_editor_accessibility",
        "create_builtin_primitive",
        "save_active_project_editor",
    ):
        monkeypatch.setattr(application.editor_workflow, name, forbidden)

    first_refresh = application.refresh_schema_evidence()
    assert first_refresh["networkUsed"] is False
    assert first_refresh["uiAutomationUsed"] is False
    assert first_refresh["sceneHashCount"] == 2
    assert first_refresh["newSceneHashes"]
    assert first_refresh["schemasPromotedWritable"] == []
    assert first_refresh["metadata"]["wallpaperEngineVersion"] == "9.9.9"
    particle_signature = next(
        item
        for item in first_refresh["metadata"]["signatures"]
        if item.get("registrySchemaId") == scene_schema.THUNDERBOLT_V5_SCHEMA_ID
    )
    assert particle_signature["evidenceStatus"] == scene_schema.CONFIRMED_READ_ONLY
    assert particle_signature["distinctSceneCount"] == 1

    second_refresh = application.refresh_schema_evidence()
    assert second_refresh["newSceneHashes"] == []
    assert second_refresh["newSignatures"] == []
    assert second_refresh["evidenceCorpusHash"] == first_refresh["evidenceCorpusHash"]

    second = workshop / "200"
    second.mkdir()
    (second / "project.json").write_text(
        json.dumps({"title": "Second", "type": "scene", "file": "scene.json"}),
        encoding="utf-8",
    )
    new_scene = _public_scene(5, [{"id": 1, "image": "images/example.png"}])
    _write_pkg(second / "scene.pkg", [("scene.json", new_scene)], version="PKGV0023")
    (install / "version.json").write_text(
        json.dumps({"version": "10.0.0", "success": True}),
        encoding="utf-8",
    )
    third_refresh = application.refresh_schema_evidence()
    assert len(third_refresh["newSceneHashes"]) == 1
    assert third_refresh["newSignatures"]
    assert third_refresh["schemasPromotedWritable"] == []
    assert third_refresh["wallpaperEngineVersionChanged"] is True

    cached_new = _public_scene(5, [{"id": 9, "model": "models/example.mdl"}])
    cached_new_hash = hashlib.sha256(cached_new).hexdigest()
    cached_new_path = (
        public_cache / "scenes" / cached_new_hash[:2] / f"{cached_new_hash}.json"
    )
    cached_new_path.parent.mkdir(parents=True, exist_ok=True)
    cached_new_path.write_bytes(cached_new)
    fourth_refresh = application.refresh_schema_evidence()
    assert fourth_refresh["newSceneHashes"] == [cached_new_hash]
    assert fourth_refresh["newSignatures"]


def test_v11_capabilities_metadata_and_unsupported_explanation(
    isolated_root: Path,
) -> None:
    application.work_on_project("gpt")
    caps = application.get_operation_capabilities()
    assert caps["versionMetadata"]["mcpVersion"] == "1.4.0"
    assert caps["versionMetadata"]["schemaRegistryVersion"] == 2
    assert caps["schemaStatusCategories"] == list(scene_schema.SCHEMA_STATUS_CATEGORIES)
    assert caps["backgroundOperations"]["refresh_schema_evidence"] == "read_only_background_supported"
    assert caps["schemaEvidence"]["automaticWritablePromotion"] is False

    explanation = application.explain_unsupported_operation(
        "set_object_transform",
        scene_schema.THUNDERBOLT_V5_SCHEMA_ID,
    )
    assert explanation["currentEvidenceLevel"] == scene_schema.CONFIRMED_READ_ONLY
    assert explanation["editorRequired"] is False
    assert explanation["futureCorpusRefreshCouldUnlock"] is True
    assert "independent direct serialized examples" in explanation["missingEvidence"]

    editor_explanation = application.explain_unsupported_operation(
        "attach_new_scenescript_to_scene"
    )
    assert editor_explanation["currentEvidenceLevel"] == scene_schema.UNKNOWN
    assert editor_explanation["editorRequired"] is True
    assert editor_explanation["futureCorpusRefreshCouldUnlock"] is False


def test_v11_background_inspection_helpers(isolated_root: Path) -> None:
    application.work_on_project("gpt")
    settings = application.inspect_scene_settings()
    assert settings["background_mode"] is True
    assert settings["version"] == 5
    assert settings["objectCount"] == 0

    dependencies = application.inspect_project_dependencies()
    assert dependencies["background_mode"] is True
    assert dependencies["declaredMainFile"] == "scene.json"
    assert dependencies["declaredMainFileExists"] is True
    assert any(
        item["sourceFile"] == "project.json" and item["reference"] == "scene.json"
        for item in dependencies["referenceLookingDependencies"]
    )

    metadata_path = isolated_root / "gpt" / "project.json"
    metadata = json.loads(metadata_path.read_text(encoding="utf-8"))
    metadata["title"] = "Changed"
    metadata_path.write_text(json.dumps(metadata), encoding="utf-8")
    diff = application.semantic_project_diff()
    assert diff["differenceCount"] == 1
    assert diff["semanticChanges"][0]["semanticCategory"] == "project_metadata"


def test_v11_evidence_state_can_exceed_generic_text_read_limit(
    isolated_root: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    state = isolated_root / "_mcp_state" / "schema_evidence.json"
    state.parent.mkdir(parents=True, exist_ok=True)
    payload = {
        "evidenceCorpusHash": "a" * 64,
        "lastSchemaRefresh": "2026-10-06T00:00:00+00:00",
        "padding": "x" * (core.MAX_TEXT_READ_BYTES + 1024),
    }
    state.write_text(json.dumps(payload), encoding="utf-8")
    monkeypatch.setenv(evidence_registry.EVIDENCE_STATE_ENV, str(state))
    loaded = evidence_registry._load_previous_snapshot()
    assert loaded is not None
    assert loaded["evidenceCorpusHash"] == "a" * 64


def test_v12_fully_supported_goal_runs_one_background_transaction(
    isolated_root: Path,
) -> None:
    result = application.work_on_project(
        "gpt",
        goal="Set project title to Goal Driven and disable bloom.",
    )
    assert result["overall"] == application.RESULT_COMPLETE
    execution = result["execution"]
    assert execution["overall"] == application.RESULT_COMPLETE
    assert execution["transaction"]["backupCount"] == 1
    assert set(execution["actuallyChangedFiles"]) == {"project.json", "scene.json"}
    assert execution["blockers"] == []
    assert json.loads((isolated_root / "gpt" / "project.json").read_text(encoding="utf-8"))[
        "title"
    ] == "Goal Driven"
    assert _read_scene(isolated_root)["general"]["bloom"] is False


def test_v12_partial_goal_prepares_script_but_reports_inactive_attachment(
    isolated_root: Path,
) -> None:
    result = application.work_on_project(
        "gpt",
        goal="Add a Point Light and animate it.",
    )
    assert result["overall"] == application.RESULT_PARTIAL
    execution = result["execution"]
    assert execution["overall"] == application.RESULT_PARTIAL
    assert execution["transaction"]["backupCount"] == 1
    assert execution["actuallyChangedFiles"] == ["scripts/mcp_subtle_animation.js"]
    assert (isolated_root / "gpt" / "scripts" / "mcp_subtle_animation.js").is_file()
    blockers = {item["operation"]: item["capability"] for item in execution["blockers"]}
    assert blockers["create_point_light"] == application.PLAN_UNSUPPORTED_SCHEMA
    assert blockers["attach_scenescript"] == application.PLAN_EDITOR_REQUIRED
    script_result = next(
        item
        for item in execution["operationResults"]
        if item["operation"] == "create_scenescript_source"
    )
    assert script_result["prepared"]["active"] is False
    assert _read_scene(isolated_root)["objects"] == []


def test_v12_completely_unsupported_goal_is_blocked_without_backup(
    isolated_root: Path,
) -> None:
    application.work_on_project("gpt")
    plan = application.plan_project_changes("Move the camera closer.")
    result = application.apply_project_plan(plan["planId"])
    assert result["overall"] == application.RESULT_BLOCKED
    assert result["changed"] is False
    assert result["backup"] is None
    assert result["transaction"]["backupCount"] == 0
    assert any(
        item["operation"] == "camera_mutation"
        and item["capability"] == application.PLAN_UNSUPPORTED_SCHEMA
        for item in result["blockers"]
    )


def test_v12_stale_plan_rejects_project_change(isolated_root: Path) -> None:
    application.work_on_project("gpt")
    plan = application.plan_project_changes("Set project title to Planned Title.")
    metadata_path = isolated_root / "gpt" / "project.json"
    metadata = json.loads(metadata_path.read_text(encoding="utf-8"))
    metadata["title"] = "External Change"
    metadata_path.write_text(json.dumps(metadata), encoding="utf-8")
    result = application.apply_project_plan(plan["planId"])
    assert result["overall"] == application.RESULT_BLOCKED
    assert result["status"] == application.PROJECT_CHANGED
    assert "stale" in result["reason"]
    assert json.loads(metadata_path.read_text(encoding="utf-8"))["title"] == "External Change"


def test_v12_capability_change_after_planning_rejects_apply(
    isolated_root: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _write_scene(isolated_root, _confirmed_lpoint_scene(0))
    application.work_on_project("gpt")
    plan = application.plan_project_changes("Add a Point Light.")
    assert any(
        item["operation"] == "create_point_light"
        and item["capability"] == application.PLAN_BACKGROUND_SUPPORTED
        for item in plan["plannedOperations"]
    )
    monkeypatch.setitem(
        scene_schema.SCHEMA_REGISTRY[scene_schema.LPOINT_SCHEMA_ID],
        "status",
        scene_schema.CONFIRMED_READ_ONLY,
    )
    result = application.apply_project_plan(plan["planId"])
    assert result["overall"] == application.RESULT_BLOCKED
    assert result["status"] == "capability_changed"
    assert result["capabilityChanges"][0]["plannedCapability"] == (
        application.PLAN_BACKGROUND_SUPPORTED
    )
    assert result["capabilityChanges"][0]["currentCapability"] == (
        application.PLAN_UNSUPPORTED_SCHEMA
    )
    assert _read_scene(isolated_root)["objects"] == []


def test_v12_failed_transaction_rolls_back_goal_changes(
    isolated_root: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    application.work_on_project("gpt")
    plan = application.plan_project_changes(
        "Set project title to Rollback Title and disable bloom."
    )
    project_path = isolated_root / "gpt" / "project.json"
    scene_path = isolated_root / "gpt" / "scene.json"
    before_project = project_path.read_bytes()
    before_scene = scene_path.read_bytes()
    original_validate = core.validate_active_project
    calls = {"count": 0}

    def fail_once():
        calls["count"] += 1
        if calls["count"] == 1:
            return {
                "project": "gpt",
                "valid": False,
                "errors": ["forced V0.12 transaction failure"],
                "warnings": [],
            }
        return original_validate()

    monkeypatch.setattr(core, "validate_active_project", fail_once)
    result = application.apply_project_plan(plan["planId"])
    assert result["overall"] == application.RESULT_BLOCKED
    assert result["changed"] is False
    assert project_path.read_bytes() == before_project
    assert scene_path.read_bytes() == before_scene


def test_v12_goal_workflow_never_invokes_editor_or_ui(
    isolated_root: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    def forbidden(*args, **kwargs):
        raise AssertionError("goal-driven workflow invoked editor/UI automation")

    for name in (
        "ensure_project_editor",
        "create_builtin_primitive",
        "save_active_project_editor",
        "inspect_editor_accessibility",
    ):
        monkeypatch.setattr(application.editor_workflow, name, forbidden)
    for name in (
        "get_editor_window",
        "focus_editor",
        "click_editor",
        "double_click_editor",
        "type_editor",
        "press_editor_key",
        "hotkey_editor",
        "launch_wallpaper_engine",
    ):
        if hasattr(application.editor_workflow.ui, name):
            monkeypatch.setattr(application.editor_workflow.ui, name, forbidden)

    result = application.work_on_project(
        "gpt",
        goal="Add subtle animated effects.",
    )
    assert result["overall"] == application.RESULT_PARTIAL
    assert result["background_mode"] is True
    assert result["editor"]["opened"] is False


def test_v12_scenescript_validator_rejects_invented_api_and_warns_allocations(
    isolated_root: Path,
) -> None:
    application.work_on_project("gpt")
    invalid = application.validate_scenescript_source(
        "'use strict';\nexport function update(value) { return engine.notARealApi(value); }\n"
    )
    assert invalid["valid"] is False
    assert "engine.notARealApi" in invalid["errors"][0]

    allocation = application.validate_scenescript_source(
        "'use strict';\nexport function update(value) { const x = new Vec3(1, 1, 1); return value; }\n"
    )
    assert allocation["valid"] is True
    assert any("per-frame allocation" in warning for warning in allocation["warnings"])


def test_v12_plan_reports_background_boundary_truthfully(isolated_root: Path) -> None:
    application.work_on_project("gpt")
    plan = application.plan_project_changes(
        "Add a Point Light and animate it."
    )
    capabilities = {
        item["operation"]: item["capability"] for item in plan["plannedOperations"]
    }
    assert capabilities["create_point_light"] == application.PLAN_UNSUPPORTED_SCHEMA
    assert capabilities["create_scenescript_source"] == application.PLAN_BACKGROUND_SUPPORTED
    assert capabilities["attach_scenescript"] == application.PLAN_EDITOR_REQUIRED
    assert plan["canRun100PercentBackground"] is False
    assert "scripts/mcp_subtle_animation.js" in plan["filesExpectedToChange"]


def test_v12_safe_text_assets_are_exact_background_text_only(
    isolated_root: Path,
) -> None:
    application.work_on_project("gpt")
    result = application.edit_project(
        [{"path": "assets/text/intent.md", "content": "Goal-driven authoring note.\n"}]
    )
    assert result["edited"] is True
    assert result["schemaClassifications"][0]["schema"] == "opaque_safe_text_asset"
    assert (isolated_root / "gpt" / "assets" / "text" / "intent.md").read_text(encoding="utf-8") == (
        "Goal-driven authoring note.\n"
    )


def test_v13_low_risk_plan_auto_applies_with_exact_post_verification(
    isolated_root: Path,
) -> None:
    application.work_on_project("gpt")
    plan = application.plan_project_changes("Disable bloom.")
    assert plan["risk"]["level"] == application.RISK_LOW
    assert plan["risk"]["autoApplyAllowed"] is True
    assert plan["filesExpectedToChange"] == ["scene.json"]
    assert plan["expectedSemanticDiff"] == [
        {"file": "scene.json", "path": "$.general.bloom", "kind": "leaf"}
    ]

    result = application.apply_project_plan(plan["planId"])
    assert result["overall"] == application.RESULT_COMPLETE
    assert result["postApplyVerification"]["filesMatchPlan"] is True
    assert result["postApplyVerification"]["semanticMatchesPlan"] is True
    assert result["postApplyVerification"]["protectedFilesUnchanged"] is True
    assert result["postApplyVerification"]["referencesRemainValid"] is True
    assert result["postApplyVerification"]["projectValid"] is True
    assert _read_scene(isolated_root)["general"]["bloom"] is False


def test_v13_medium_risk_similar_script_still_allows_source_only_apply(
    isolated_root: Path,
) -> None:
    scripts = isolated_root / "gpt" / "scripts"
    scripts.mkdir(exist_ok=True)
    (scripts / "existing_ambient.js").write_text(
        "'use strict';\n// subtle ambient movement\n"
        "export function update(value) { return value; }\n",
        encoding="utf-8",
    )
    application.work_on_project("gpt")
    plan = application.plan_project_changes(
        "Create a SceneScript source for subtle ambient movement."
    )
    assert plan["risk"]["level"] == application.RISK_MEDIUM
    assert plan["risk"]["autoApplyAllowed"] is True
    assert plan["impactAnalysis"]["existingSimilarScripts"]
    assert all(
        item["operation"] != "attach_scenescript" for item in plan["plannedOperations"]
    )

    result = application.apply_project_plan(plan["planId"])
    assert result["overall"] == application.RESULT_COMPLETE
    assert result["postApplyVerification"]["sceneScriptVerification"]["valid"] is True
    assert result["postApplyVerification"]["filesMatchPlan"] is True


def test_v13_high_risk_plan_is_blocked_before_any_write_or_backup(
    isolated_root: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    application.work_on_project("gpt")
    plan = application.plan_project_changes("Clean up unused assets.")
    assert plan["risk"]["level"] == application.RISK_HIGH
    assert plan["risk"]["autoApplyAllowed"] is False

    def forbidden_write(*args, **kwargs):
        raise AssertionError("HIGH-risk plan attempted a project write")

    monkeypatch.setattr(core, "write_active_project_files", forbidden_write)
    result = application.apply_project_plan(plan["planId"])
    assert result["overall"] == application.RESULT_BLOCKED
    assert result["status"] == "high_risk_plan"
    assert result["changed"] is False
    assert result["backup"] is None
    assert result["transaction"]["backupCount"] == 0


def test_v13_unplanned_file_change_rolls_back_with_plan_deviation(
    isolated_root: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    application.work_on_project("gpt")
    plan = application.plan_project_changes("Disable bloom.")
    original_write = core.write_active_project_files
    rogue = isolated_root / "gpt" / "assets" / "text" / "rogue.txt"

    def write_with_rogue_file(edits):
        result = original_write(edits)
        rogue.parent.mkdir(parents=True, exist_ok=True)
        rogue.write_text("unexpected\n", encoding="utf-8")
        return result

    monkeypatch.setattr(core, "write_active_project_files", write_with_rogue_file)
    result = application.apply_project_plan(plan["planId"])
    assert result["overall"] == application.RESULT_BLOCKED
    assert result["status"] == application.PLAN_DEVIATION
    assert result["postApplyVerification"]["filesMatchPlan"] is False
    assert "assets/text/rogue.txt" in result["postApplyVerification"]["actualFiles"]
    assert result["rollback"] is not None
    assert not rogue.exists()
    assert _read_scene(isolated_root)["general"]["bloom"] is True


def test_v13_unplanned_semantic_change_rolls_back_with_plan_deviation(
    isolated_root: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    application.work_on_project("gpt")
    plan = application.plan_project_changes("Disable bloom.")
    original_write = core.write_active_project_files
    scene_path = isolated_root / "gpt" / "scene.json"

    def write_with_extra_semantic_change(edits):
        result = original_write(edits)
        scene = json.loads(scene_path.read_text(encoding="utf-8"))
        scene["general"]["bloomstrength"] = 3.0
        scene_path.write_text(json.dumps(scene), encoding="utf-8")
        return result

    monkeypatch.setattr(core, "write_active_project_files", write_with_extra_semantic_change)
    result = application.apply_project_plan(plan["planId"])
    assert result["status"] == application.PLAN_DEVIATION
    assert result["postApplyVerification"]["filesMatchPlan"] is True
    assert result["postApplyVerification"]["semanticMatchesPlan"] is False
    assert _read_scene(isolated_root)["general"]["bloom"] is True
    assert _read_scene(isolated_root)["general"]["bloomstrength"] == 2.0


def test_v13_protected_file_verification_failure_rolls_back_text_changes(
    isolated_root: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    application.work_on_project("gpt")
    plan = application.plan_project_changes("Disable bloom.")
    monkeypatch.setattr(
        application,
        "_protected_hashes",
        lambda snapshot: {"simulated-protected-file": "changed"},
    )

    result = application.apply_project_plan(plan["planId"])
    assert result["status"] == application.PLAN_DEVIATION
    assert result["postApplyVerification"]["protectedFilesUnchanged"] is False
    assert _read_scene(isolated_root)["general"]["bloom"] is True


def test_v13_new_broken_reference_detection_rolls_back(
    isolated_root: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    application.work_on_project("gpt")
    plan = application.plan_project_changes("Disable bloom.")
    original_dependencies = application.inspect_project_dependencies

    def dependencies_with_new_broken_reference():
        result = original_dependencies()
        result["referenceLookingDependencies"] = [
            *result["referenceLookingDependencies"],
            {
                "sourceFile": "scene.json",
                "jsonPath": "$.syntheticReference",
                "reference": "missing.asset",
                "normalizedProjectPath": "missing.asset",
                "existsInProject": False,
            },
        ]
        result["dependencyCount"] = len(result["referenceLookingDependencies"])
        return result

    monkeypatch.setattr(application, "inspect_project_dependencies", dependencies_with_new_broken_reference)
    result = application.apply_project_plan(plan["planId"])
    assert result["status"] == application.PLAN_DEVIATION
    assert result["postApplyVerification"]["referencesRemainValid"] is False
    assert result["postApplyVerification"]["newBrokenReferences"]
    assert _read_scene(isolated_root)["general"]["bloom"] is True


def test_v13_post_apply_scenescript_api_failure_rolls_back(
    isolated_root: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    application.work_on_project("gpt")
    plan = application.plan_project_changes(
        "Create a SceneScript source for subtle ambient movement."
    )
    script_path = next(
        item["path"]
        for item in plan["plannedOperations"]
        if item["operation"] == "create_scenescript_source"
    )
    original_write = core.write_active_project_files

    def write_then_corrupt_script(edits):
        result = original_write(edits)
        target = isolated_root / "gpt" / Path(script_path)
        target.write_text(
            "'use strict';\nexport function update(value) { return engine.notARealApi(value); }\n",
            encoding="utf-8",
        )
        return result

    monkeypatch.setattr(core, "write_active_project_files", write_then_corrupt_script)
    result = application.apply_project_plan(plan["planId"])
    assert result["status"] == application.PLAN_DEVIATION
    assert result["postApplyVerification"]["sceneScriptVerification"]["valid"] is False
    assert not (isolated_root / "gpt" / Path(script_path)).exists()


def test_v13_noop_plan_does_not_false_positive_deviation(isolated_root: Path) -> None:
    application.work_on_project("gpt", goal="Disable bloom.")
    plan = application.plan_project_changes("Disable bloom.")
    assert plan["filesExpectedToChange"] == []
    assert plan["expectedSemanticDiff"] == []
    result = application.apply_project_plan(plan["planId"])
    assert result["overall"] == application.RESULT_COMPLETE
    assert result["status"] == "applied"
    assert result["changed"] is False
    assert result["postApplyVerification"]["filesMatchPlan"] is True
    assert result["postApplyVerification"]["semanticMatchesPlan"] is True


def test_v13_bare_rename_is_blocked_without_inventing_title(isolated_root: Path) -> None:
    application.work_on_project("gpt")
    before = (isolated_root / "gpt" / "project.json").read_bytes()
    plan = application.plan_project_changes("Rename the project.")
    rename = next(
        item for item in plan["plannedOperations"] if item["operation"] == "rename_project_requires_title"
    )
    assert rename["capability"] == application.PLAN_UNSUPPORTED_SCHEMA
    result = application.apply_project_plan(plan["planId"])
    assert result["overall"] == application.RESULT_BLOCKED
    assert result["changed"] is False
    assert (isolated_root / "gpt" / "project.json").read_bytes() == before


def test_v13_performance_goal_is_read_only_plus_truthful_blocker(
    isolated_root: Path,
) -> None:
    application.work_on_project("gpt")
    before = application._project_manifest_hash("gpt")
    plan = application.plan_project_changes(
        "Inspect and improve performance without changing appearance."
    )
    capabilities = {
        item["operation"]: item["capability"] for item in plan["plannedOperations"]
    }
    assert capabilities["inspect_script_performance"] == application.PLAN_READ_ONLY
    assert capabilities["performance_improvement_requires_confirmed_edit"] == (
        application.PLAN_UNSUPPORTED_SCHEMA
    )
    assert plan["filesExpectedToChange"] == []
    result = application.apply_project_plan(plan["planId"])
    assert result["overall"] == application.RESULT_BLOCKED
    assert result["changed"] is False
    assert application._project_manifest_hash("gpt") == before


def test_v13_capability_metadata_reports_version(isolated_root: Path) -> None:
    application.work_on_project("gpt")
    caps = application.get_operation_capabilities()
    assert caps["versionMetadata"]["mcpVersion"] == "1.4.0"
