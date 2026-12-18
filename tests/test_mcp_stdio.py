from __future__ import annotations

import os
import hashlib
import json
import shutil
import sys
from pathlib import Path

import anyio
import pytest
from PIL import Image
from mcp import ClientSession
from mcp.client.stdio import StdioServerParameters, stdio_client

from wallpaper_engine.web_preview import _browser_executable


ROOT = Path(__file__).resolve().parents[1]
SERVER = ROOT / "server.py"
FIXTURES = ROOT / "fixtures"
SCENESCRIPT_FIXTURE = FIXTURES / "reference" / "lib.sceneScript.d.ts"


def test_stdio_server_exposes_restricted_v021_tools(tmp_path: Path) -> None:
    async def run() -> None:
        env = dict(os.environ)
        projects_root = tmp_path / "myprojects"
        shutil.copytree(FIXTURES / "gpt", projects_root / "gpt")
        state_path = projects_root / "_mcp_state" / "active_project.json"
        state_path.parent.mkdir(parents=True)
        state_path.write_text(
            json.dumps({"version": 1, "project": "gpt"}),
            encoding="utf-8",
        )
        env["WALLPAPER_ENGINE_MYPROJECTS"] = str(projects_root)
        env["WALLPAPER_ENGINE_MCP_BACKUPS"] = str(projects_root / "_test_backups")
        env["WALLPAPER_ENGINE_SCENESCRIPT_REFERENCE"] = str(SCENESCRIPT_FIXTURE)
        env["WALLPAPER_ENGINE_MCP_STATE_FILE"] = str(state_path)
        params = StdioServerParameters(
            command=sys.executable,
            args=[str(SERVER)],
            env=env,
        )
        async with stdio_client(params) as (read_stream, write_stream):
            async with ClientSession(read_stream, write_stream) as session:
                await session.initialize()
                response = await session.list_tools()
                names = {tool.name for tool in response.tools}
                assert names == {
                    "get_server_info",
                    "create_web_project",
                    "create_image_wallpaper",
                    "list_wallpaper_templates",
                    "create_wallpaper_from_template",
                    "inspect_web_project",
                    "edit_web_project",
                    "edit_template_settings",
                    "preview_web_project",
                    "enable_web_layers",
                    "inspect_web_layers",
                    "edit_web_layers",
                    "import_web_layer_asset",
                    "restore_web_layer_checkpoint",
                    "preview_web_layers",
                    "work_on_project",
                    "plan_project_changes",
                    "apply_project_plan",
                    "get_operation_capabilities",
                    "get_v5_schema_census",
                    "get_workspace",
                    "inspect_scene_settings",
                    "inspect_project_dependencies",
                    "semantic_project_diff",
                    "refresh_schema_evidence",
                    "explain_unsupported_operation",
                    "explore_project",
                    "edit_project",
                    "edit_scene_objects",
                    "inspect_scene_object",
                    "set_object_transform",
                    "set_object_property",
                    "create_background_primitive",
                    "delete_scene_object",
                    "attach_scenescript",
                    "restore_project",
                    "open_project_editor",
                    "ensure_project_editor",
                    "inspect_editor_accessibility",
                    "get_background_editor_capabilities",
                    "get_editor_action_catalog",
                    "invoke_editor_action",
                    "get_editor_bridge_capabilities",
                    "get_scene_serialization_research",
                    "scan_public_schema_corpus",
                    "scan_workshop_schema_corpus",
                    "create_builtin_primitive",
                    "save_active_project_editor",
                    "list_projects",
                    "find_project",
                    "select_project",
                    "get_active_project",
                    "inspect_active_project",
                    "read_active_project_file",
                    "search_active_project",
                    "diff_active_project",
                    "backup_active_project",
                    "validate_active_project",
                    "open_active_project_in_editor",
                    "ensure_active_project_editor",
                    "get_active_editor_window",
                    "inspect_active_editor_session",
                    "capture_active_project_editor",
                    "click_active_project_editor",
                    "double_click_active_project_editor",
                    "press_active_project_editor_key",
                    "hotkey_active_project_editor",
                    "inspect_project",
                    "read_project_file",
                    "inspect_scene",
                    "list_objects",
                    "inspect_object",
                    "list_cameras",
                    "inspect_camera",
                    "get_scenescript_reference",
                    "get_editor_window",
                    "launch_wallpaper_engine",
                    "focus_editor",
                    "capture_editor",
                    "click_editor",
                    "double_click_editor",
                    "type_editor",
                    "press_editor_key",
                    "hotkey_editor",
                    "backup_project",
                    "validate_project",
                }
                health = await session.call_tool("get_server_info", {})
                assert not health.isError
                info = json.loads(next(part.text for part in health.content if hasattr(part, "text")))
                assert info["version"] == "1.4.0"
                assert len(response.tools) == 86
                assert info["background_mode"] is True
                assert info["health"] == "ok"
                assert info["toolManifest"]["toolCount"] == len(response.tools)
                expected_manifest = [
                    {"name": item.name, "description": item.description or "", "inputSchema": item.inputSchema}
                    for item in sorted(response.tools, key=lambda item: item.name)
                ]
                manifest_bytes = json.dumps(expected_manifest, sort_keys=True, separators=(",", ":"), ensure_ascii=True).encode()
                assert info["toolManifest"]["hash"] == hashlib.sha256(manifest_bytes).hexdigest()
                restored = await session.call_tool("get_active_project", {})
                assert restored.isError is False
                restored_text = "".join(
                    item.text for item in restored.content if hasattr(item, "text")
                )
                assert '"selected": true' in restored_text
                assert '"name": "gpt"' in restored_text
                capabilities = await session.call_tool("get_operation_capabilities", {})
                assert capabilities.isError is False
                capabilities_text = "".join(
                    item.text for item in capabilities.content if hasattr(item, "text")
                )
                assert '"background_mode": true' in capabilities_text
                assert '"automaticFallback": false' in capabilities_text
                capability_data = json.loads(capabilities_text)
                assert capability_data["backgroundOperations"]["create_web_project"]
                assert capability_data["backgroundOperations"]["create_image_wallpaper"]
                assert capability_data["webWallpaper"]["image2dProjectType"] == "web"
                assert capability_data["backgroundOperations"]["edit_web_project"]
                assert capability_data["backgroundOperations"]["edit_template_settings"]
                assert capability_data["webWallpaper"]["previewViewports"] == ["1920x1080", "2560x1080"]
                assert capability_data["webWallpaper"]["automaticEditorFallback"] is False
                bridge = await session.call_tool("get_editor_bridge_capabilities", {})
                assert bridge.isError is False
                bridge_text = "".join(
                    item.text for item in bridge.content if hasattr(item, "text")
                )
                assert '"classification": "INTERNAL_ONLY"' in bridge_text
                assert '"status": "internal_bridge_only"' in bridge_text
                assert '"externalInvocationPossible": false' in bridge_text
                research = await session.call_tool("get_scene_serialization_research", {})
                assert research.isError is False
                research_text = "".join(
                    item.text for item in research.content if hasattr(item, "text")
                )
                assert '"status": "v5_point_light_still_unconfirmed"' in research_text
                assert '"v5PointLightConfirmed": false' in research_text
                scene = await session.call_tool("inspect_scene", {"project": "gpt"})
                assert scene.isError is False
                selected = await session.call_tool("select_project", {"query": "gpt"})
                assert selected.isError is False
                active = await session.call_tool("get_active_project", {})
                assert active.isError is False
                active_inspection = await session.call_tool("inspect_active_project", {})
                assert active_inspection.isError is False
                diff = await session.call_tool("diff_active_project", {})
                assert diff.isError is False
                camera = await session.call_tool("inspect_camera", {"project": "gpt"})
                assert camera.isError is False
                reference = await session.call_tool("get_scenescript_reference", {})
                assert reference.isError is False

    anyio.run(run)


def test_stdio_image_wallpaper_creation_v12(tmp_path: Path) -> None:
    """Exercise the new image authoring tool through the actual stdio protocol."""
    from PIL import Image

    image = tmp_path / "source.png"
    Image.new("RGB", (96, 64), "#17334d").save(image)
    root = tmp_path / "myprojects"
    root.mkdir()
    env = dict(os.environ)
    env["WALLPAPER_ENGINE_MYPROJECTS"] = str(root)
    env["WALLPAPER_ENGINE_MCP_BACKUPS"] = str(root / "backups")
    env["WALLPAPER_ENGINE_MCP_STATE_FILE"] = str(root / "state" / "active.json")
    env["WALLPAPER_ENGINE_SCENESCRIPT_REFERENCE"] = str(SCENESCRIPT_FIXTURE)

    async def run() -> None:
        params = StdioServerParameters(command=sys.executable, args=[str(SERVER)], env=env)
        async with stdio_client(params) as (read_stream, write_stream):
            async with ClientSession(read_stream, write_stream) as session:
                await session.initialize()
                result = await session.call_tool("create_image_wallpaper", {
                    "project": "v12_fixture", "title": "V1.2 Fixture", "images": [str(image)],
                    "preset": "nature", "atmosphere": "rain",
                    "settings": {"particlecount": 28, "quality": 1},
                })
                assert not result.isError, result
                created = json.loads(next(part.text for part in result.content if hasattr(part, "text")))
                assert created["created"] and created["projectType"] == "web"
                assert created["validation"]["valid"]
                assert created["sceneV5Authoring"] == "EDITOR_REQUIRED"
                inspected = await session.call_tool("inspect_web_project", {})
                assert not inspected.isError
                detail = json.loads(next(part.text for part in inspected.content if hasattr(part, "text")))
                assert detail["webValidation"]["valid"]
                assert "assets/layer_0.png" in detail["webValidation"]["dependencies"]

    anyio.run(run)


def test_stdio_web_wallpaper_create_preview_edit_restore(tmp_path: Path) -> None:
    pytest.importorskip("playwright.sync_api")
    if _browser_executable() is None:
        pytest.skip("No local Chromium browser for offscreen preview")

    async def run() -> None:
        root = tmp_path / "myprojects"
        root.mkdir()
        env = dict(os.environ)
        env["WALLPAPER_ENGINE_MYPROJECTS"] = str(root)
        env["WALLPAPER_ENGINE_MCP_BACKUPS"] = str(root / "backups")
        env["WALLPAPER_ENGINE_MCP_STATE_FILE"] = str(root / "state" / "active.json")
        env["WALLPAPER_ENGINE_SCENESCRIPT_REFERENCE"] = str(SCENESCRIPT_FIXTURE)
        params = StdioServerParameters(command=sys.executable, args=[str(SERVER)], env=env)
        async with stdio_client(params) as (read_stream, write_stream):
            async with ClientSession(read_stream, write_stream) as session:
                await session.initialize()

                async def call(name: str, arguments: dict | None = None) -> dict:
                    response = await session.call_tool(name, arguments or {})
                    assert not response.isError, (name, response)
                    return json.loads(next(part.text for part in response.content if hasattr(part, "text")))

                created = await call("create_web_project", {"project": "smoke", "title": "Disposable"})
                assert created["created"] and created["validation"]["valid"]
                inspected = await call("inspect_web_project")
                assert inspected["webValidation"]["valid"]
                assert set(inspected["webValidation"]["dependencies"]) == {"style.css", "wallpaper.js"}

                preview = await call("preview_web_project")
                assert preview["status"] == "pass", preview
                assert [v["viewport"] for v in preview["viewports"]] == ["1920x1080", "2560x1080"]
                assert preview["wallpaperEngineUsed"] is False and preview["physicalInputUsed"] is False
                for viewport in preview["viewports"]:
                    assert viewport["passed"] and not viewport["consoleErrors"]
                    assert not viewport["failedRequests"] and not viewport["layout"]["missingImages"]
                    assert Path(viewport["screenshot"]).is_file()
                    assert viewport["checks"]["animationAdvanced"]
                    assert viewport["checks"]["parallaxMoved"]
                    assert viewport["checks"]["propertiesCallable"]
                    assert viewport["checks"]["mockAudioCallable"]

                script = root / "smoke" / "wallpaper.js"
                original = script.read_bytes()
                edited = await call("edit_web_project", {"edits": [{
                    "path": "wallpaper.js", "content": original.decode() + "\n// disposable test\n",
                }]})
                assert edited["edited"] and edited["validation"]["valid"]
                assert script.read_bytes() != original
                restored = await call("restore_project", {"backup_id": edited["backupId"]})
                assert restored["restored"] and script.read_bytes() == original

    anyio.run(run)


@pytest.mark.parametrize("template", [
    "2d_blank", "3d_blank", "web_blank", "web_interactive",
    "web_audio_visualizer", "web_clock", "web_night", "image2d",
])
def test_stdio_template_edit_preview_restore(tmp_path: Path, template: str) -> None:
    """Prove the actual protocol can edit and byte-restore each supported family."""
    root = tmp_path / "myprojects"
    root.mkdir()
    env = dict(os.environ)
    env.update({
        "WALLPAPER_ENGINE_MYPROJECTS": str(root),
        "WALLPAPER_ENGINE_MCP_BACKUPS": str(root / "backups"),
        "WALLPAPER_ENGINE_MCP_STATE_FILE": str(root / "state" / "active.json"),
        "WALLPAPER_ENGINE_SCENESCRIPT_REFERENCE": str(SCENESCRIPT_FIXTURE),
        "WALLPAPER_ENGINE_UI_AUTOMATION_ENABLED": "false",
    })

    def hashes(folder: Path) -> dict[str, str]:
        return {p.relative_to(folder).as_posix(): hashlib.sha256(p.read_bytes()).hexdigest()
                for p in folder.rglob("*") if p.is_file()}

    async def run() -> None:
        params = StdioServerParameters(command=sys.executable, args=[str(SERVER)], env=env)
        async with stdio_client(params) as (read_stream, write_stream):
            async with ClientSession(read_stream, write_stream) as session:
                await session.initialize()

                async def call(name: str, **arguments) -> dict:
                    result = await session.call_tool(name, arguments)
                    assert not result.isError, (name, result)
                    return json.loads(next(p.text for p in result.content if hasattr(p, "text")))

                info = await call("get_server_info")
                assert info["background_mode"] and info["toolManifest"]["toolCount"] == 86
                assert not info["sourceStatus"]["changedSinceStartup"]
                if template == "image2d":
                    from PIL import Image
                    image = tmp_path / "source.png"
                    Image.new("RGB", (192, 108), "#17334d").save(image)
                    created = await call("create_image_wallpaper", project="fixture",
                                         title="Acceptance", images=[str(image)])
                elif template == "web_night":
                    created = await call("create_web_project", project="fixture", title="Acceptance")
                else:
                    created = await call("create_wallpaper_from_template", project="fixture",
                                         title="Acceptance", template=template)
                assert created["created"] and created["validation"]["valid"]
                assert created["editorUsed"] is False
                assert created["backupId"] == Path(created["backup"]).name
                project = root / "fixture"
                original = hashes(project)
                assert hashes(Path(created["backup"])) == original

                if template in {"2d_blank", "3d_blank"}:
                    original_scene = json.loads((project / "scene.json").read_text())
                    bloom = not original_scene["general"]["bloom"]
                    plan = await call("plan_project_changes", goal=("Enable" if bloom else "Disable") + " bloom.")
                    assert plan["risk"]["level"] in {"LOW", "MEDIUM"}
                    applied = await call("apply_project_plan", plan_id=plan["planId"])
                    assert applied["overall"] == "COMPLETE", applied
                    changed = json.loads((project / "scene.json").read_text())
                    expected = json.loads(json.dumps(original_scene))
                    expected["general"]["bloom"] = bloom
                    assert changed == expected
                else:
                    settings = {
                        "web_interactive": {"parallax": False, "glow": .35},
                        "web_audio_visualizer": {"sensitivity": 1.5},
                        "web_clock": {"seconds": False},
                        "web_night": {"particles": False},
                        "image2d": {"parallax": False, "quality": 1, "particlecount": 12},
                    }.get(template)
                    if settings:
                        edited = await call("edit_template_settings", settings=settings)
                        assert edited["edited"] and edited["validation"]["valid"]
                    script = project / "wallpaper.js"
                    edited = await call("edit_web_project", edits=[{
                        "path": "wallpaper.js",
                        "content": script.read_text(encoding="utf-8") + "\n// acceptance source edit\n",
                    }])
                    assert edited["edited"] and edited["validation"]["valid"]
                    if _browser_executable() is not None:
                        preview = await call("preview_web_project", viewports=[
                            [1920, 1080], [2560, 1080], [3840, 2160],
                        ])
                        assert preview["status"] == "pass", preview
                        assert not preview["physicalInputUsed"] and not preview["wallpaperEngineUsed"]
                        for view in preview["viewports"]:
                            assert not view["consoleErrors"] and not view["failedRequests"]
                            assert view["checks"]["declaredSettingsDelivered"]
                            if settings:
                                assert all(view["checks"]["observedSettings"][name] == value
                                           for name, value in settings.items())
                            if settings and settings.get("parallax") is False:
                                assert view["checks"]["parallaxMoved"] is False

                assert (await call("validate_active_project"))["valid"]
                assert (await call("diff_active_project"))["differenceCount"] > 0
                restored = await call("restore_project", backup_id=created["backupId"])
                assert restored["restored"] and restored["validation"]["valid"]
                assert restored["diff"]["differenceCount"] == 0
                assert hashes(project) == original
                assert hashes(Path(created["backup"])) == original

    anyio.run(run)


def test_stdio_mcp_restart_restores_selected_project(tmp_path: Path) -> None:
    async def run() -> None:
        projects_root = tmp_path / "myprojects"
        shutil.copytree(FIXTURES / "gpt", projects_root / "gpt")
        state_path = projects_root / "_mcp_state" / "restart_active_project.json"
        env = dict(os.environ)
        env["WALLPAPER_ENGINE_MYPROJECTS"] = str(projects_root)
        env["WALLPAPER_ENGINE_MCP_BACKUPS"] = str(projects_root / "backups")
        env["WALLPAPER_ENGINE_SCENESCRIPT_REFERENCE"] = str(SCENESCRIPT_FIXTURE)
        env["WALLPAPER_ENGINE_MCP_STATE_FILE"] = str(state_path)
        params = StdioServerParameters(
            command=sys.executable,
            args=[str(SERVER)],
            env=env,
        )

        async with stdio_client(params) as (read_stream, write_stream):
            async with ClientSession(read_stream, write_stream) as session:
                await session.initialize()
                selected = await session.call_tool("select_project", {"query": "gpt"})
                assert selected.isError is False

        assert json.loads(state_path.read_text(encoding="utf-8")) == {
            "version": 1,
            "project": "gpt",
        }

        async with stdio_client(params) as (read_stream, write_stream):
            async with ClientSession(read_stream, write_stream) as session:
                await session.initialize()
                restored = await session.call_tool("get_active_project", {})
                assert restored.isError is False
                restored_text = "".join(
                    item.text for item in restored.content if hasattr(item, "text")
                )
                assert '"selected": true' in restored_text
                assert '"name": "gpt"' in restored_text

    anyio.run(run)


def test_stdio_v14_web_layer_authoring_workflow(tmp_path: Path) -> None:
    """Exercise the new capabilities through real MCP stdio, in an isolated project."""
    projects = tmp_path / "myprojects"
    projects.mkdir()
    source = tmp_path / "layer.png"
    Image.new("RGBA", (16, 16), (240, 10, 10, 180)).save(source)
    env = dict(os.environ)
    env.update({
        "WALLPAPER_ENGINE_MYPROJECTS": str(projects),
        "WALLPAPER_ENGINE_MCP_BACKUPS": str(projects / "_backups"),
        "WALLPAPER_ENGINE_MCP_STATE_FILE": str(projects / "_state" / "selected.json"),
    })
    params = StdioServerParameters(command=sys.executable, args=[str(SERVER)], env=env)

    async def run() -> None:
        async with stdio_client(params) as (read_stream, write_stream):
            async with ClientSession(read_stream, write_stream) as session:
                await session.initialize()

                async def call(name: str, **kwargs):
                    response = await session.call_tool(name, kwargs)
                    assert not response.isError, (name, response)
                    return json.loads(next(item.text for item in response.content
                                           if hasattr(item, "text")))

                await call("create_web_project", project="layer_stdio", title="V1.4 QA",
                           template="blank")
                enabled = await call("enable_web_layers", width=640, height=480)
                assert enabled["edited"] and enabled["validation"]["valid"]
                start = await call("inspect_web_layers")
                assert start["layerCount"] == 0
                imported = await call("import_web_layer_asset", source_path=str(source))
                assert imported["imported"] and imported["sha256"]
                edited = await call("edit_web_layers", expected_sha256=start["sha256"],
                    operations=[{"op": "add", "layer": {"id": "TestArtwork", "type": "image",
                        "source": imported["source"], "x": 320, "y": 240,
                        "width": 80, "height": 80}}])
                assert edited["edited"] and edited["validation"]["valid"]
                state = await call("inspect_web_layers")
                assert state["layerCount"] == 1
                assert state["scene"]["layers"][0]["source"] == imported["source"]
                if _browser_executable() is not None:
                    preview = await call("preview_web_layers", timestamps_ms=[0],
                                         viewports=[[640, 480]])
                    assert preview["status"] == "captured"
                    assert not preview["wallpaperEngineUsed"] and not preview["physicalInputUsed"]
                    assert not preview["captures"][0]["pageErrors"]
                    assert not preview["captures"][0]["assetFailures"]
                    with Image.open(preview["captures"][0]["file"]) as frame:
                        r, g, b = frame.convert("RGB").getpixel((320, 240))
                        assert r > 110 and r > 2 * g and r > 2 * b
                restored = await call("restore_web_layer_checkpoint",
                                      backup_id=edited["backupId"])
                assert restored["restored"] and restored["validation"]["valid"]
                assert (await call("inspect_web_layers"))["layerCount"] == 0
                assert (projects / "layer_stdio" / imported["source"]).exists()

    anyio.run(run)
