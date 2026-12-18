"""Local stdio MCP server for safe Wallpaper Engine project inspection."""

import hashlib
import json
import logging
import sys
import time
from pathlib import Path

import anyio

from mcp.server.fastmcp import FastMCP, Image
from wallpaper_engine.evidence_registry import MCP_VERSION
from wallpaper_engine.source_diagnostics import source_snapshot, source_status
from wallpaper_engine.web_wallpaper import (
    create_web_project as web_create_project,
    edit_template_settings as web_edit_template_settings,
    edit_web_project as web_edit_project,
    inspect_web_project as web_inspect_project,
)
from wallpaper_engine.web_preview import preview_web_project as web_preview_project
from wallpaper_engine.layer_authoring import (
    enable_web_layers as layers_enable,
    inspect_web_layers as layers_inspect,
    edit_web_layers as layers_edit,
    import_web_layer_asset as layers_import_asset,
    restore_web_layer_checkpoint as layers_restore,
)
from wallpaper_engine.layer_preview import preview_web_layers as layers_preview
from wallpaper_engine.image_wallpaper import create_image_wallpaper as web_create_image_wallpaper
from wallpaper_engine.template_catalog import (
    list_wallpaper_templates as catalog_list_wallpaper_templates,
    create_wallpaper_from_template as catalog_create_wallpaper_from_template,
)

from wallpaper_engine import (
    attach_scenescript as app_attach_scenescript,
    backup_active_project as core_backup_active_project,
    backup_project as core_backup_project,
    capture_active_project_editor as core_capture_active_project_editor,
    click_active_project_editor as core_click_active_project_editor,
    diff_active_project as core_diff_active_project,
    double_click_active_project_editor as core_double_click_active_project_editor,
    create_builtin_primitive as app_create_builtin_primitive,
    create_background_primitive as app_create_background_primitive,
    delete_scene_object as app_delete_scene_object,
    edit_project as app_edit_project,
    edit_scene_objects as app_edit_scene_objects,
    ensure_project_editor as app_ensure_project_editor,
    ensure_active_project_editor as core_ensure_active_project_editor,
    explore_project as app_explore_project,
    find_project as core_find_project,
    get_active_project as core_get_active_project,
    get_active_editor_window as core_get_active_editor_window,
    get_background_editor_capabilities as app_get_background_editor_capabilities,
    get_editor_action_catalog as app_get_editor_action_catalog,
    get_editor_bridge_capabilities as app_get_editor_bridge_capabilities,
    get_scenescript_reference as core_get_scenescript_reference,
    get_operation_capabilities as app_get_operation_capabilities,
    get_scene_serialization_research as app_get_scene_serialization_research,
    get_v5_schema_census as app_get_v5_schema_census,
    get_workspace as app_get_workspace,
    inspect_project_dependencies as app_inspect_project_dependencies,
    inspect_scene_settings as app_inspect_scene_settings,
    hotkey_active_project_editor as core_hotkey_active_project_editor,
    inspect_active_project as core_inspect_active_project,
    inspect_active_editor_session as core_inspect_active_editor_session,
    inspect_editor_accessibility as app_inspect_editor_accessibility,
    invoke_editor_action as app_invoke_editor_action,
    inspect_camera as core_inspect_camera,
    inspect_object as core_inspect_object,
    inspect_scene_object as app_inspect_scene_object,
    inspect_project as core_inspect_project,
    inspect_scene as core_inspect_scene,
    list_cameras as core_list_cameras,
    list_objects as core_list_objects,
    list_projects as core_list_projects,
    open_active_project_in_editor as core_open_active_project_in_editor,
    open_project_editor as app_open_project_editor,
    plan_project_changes as app_plan_project_changes,
    apply_project_plan as app_apply_project_plan,
    explain_unsupported_operation as app_explain_unsupported_operation,
    refresh_schema_evidence as app_refresh_schema_evidence,
    press_active_project_editor_key as core_press_active_project_editor_key,
    read_active_project_file as core_read_active_project_file,
    read_project_file as core_read_project_file,
    restore_project as app_restore_project,
    restore_active_project_state as core_restore_active_project_state,
    save_active_project_editor as app_save_active_project_editor,
    scan_public_schema_corpus as app_scan_public_schema_corpus,
    scan_workshop_schema_corpus as app_scan_workshop_schema_corpus,
    semantic_project_diff as app_semantic_project_diff,
    search_active_project as core_search_active_project,
    select_project as core_select_project,
    set_object_property as app_set_object_property,
    set_object_transform as app_set_object_transform,
    validate_active_project as core_validate_active_project,
    validate_project as core_validate_project,
    work_on_project as app_work_on_project,
)

from wallpaper_engine.ui_control import (
    capture_editor as ui_capture_editor,
    click_editor as ui_click_editor,
    double_click_editor as ui_double_click_editor,
    focus_editor as ui_focus_editor,
    get_editor_window as ui_get_editor_window,
    hotkey_editor as ui_hotkey_editor,
    launch_wallpaper_engine as ui_launch_wallpaper_engine,
    press_editor_key as ui_press_editor_key,
    type_editor as ui_type_editor,
)

mcp = FastMCP(
    "Wallpaper Engine",
    instructions=(
        "Background-first Wallpaper Engine application MCP. Normal work uses work_on_project, "
        "optionally with a natural-language goal, plus plan_project_changes/apply_project_plan for "
        "reviewable goal-driven execution. Goal plans are project-SHA-bound and capability-rechecked. "
        "get_operation_capabilities, get_workspace, explore_project, edit_project, typed scene-object "
        "operations, and restore_project "
        "without opening, focusing, clicking, typing, or sending keys to Wallpaper Engine. Web wallpapers "
        "can be created, edited, validated, and previewed with a headless browser. "
        "Opt-in Web layers support individually editable images, SVGs, text, connectors, "
        "keyframes, asset imports, and bounded timestamp QA entirely in the background. Layered image "
        "wallpapers use create_image_wallpaper with verified offline assets and configurable presets. High-level "
        "list_wallpaper_templates and create_wallpaper_from_template provide background Web and "
        "verified empty 2D/3D Scene scaffolds; native objects and video import require an editor. "
        "background writes are schema-gated: confirmed project metadata, existing inline SceneScript, "
        "SceneScript source authoring, and registry-confirmed scene objects only. Unknown serialization "
        "returns unsupported_schema. Editor-only discovery may use semantic Windows UI Automation against "
        "an exact attested Wallpaper Engine editor without foreground activation, physical mouse movement, "
        "or global keyboard input. Unsupported visual operations return editor_required. Existing editor/UI "
        "tools remain explicit opt-in compatibility "
        "and diagnostic operations with all HWND/PID/path/session safety checks preserved."
    ),
)

# Re-resolve the persisted project identifier against the configured myprojects
# root at MCP process startup. Invalid/stale state is cleared fail-closed.
_STARTUP_ACTIVE_PROJECT = core_restore_active_project_state()
_SERVER_STARTED = time.time()
_SERVER_SOURCE_SNAPSHOT = source_snapshot(Path(__file__))


def _tool_manifest() -> dict:
    """Stable server-side fingerprint of the live FastMCP tool definitions."""
    tools = sorted(mcp._tool_manager.list_tools(), key=lambda item: item.name)
    normalized = [
        {"name": item.name, "description": item.description or "", "inputSchema": item.parameters}
        for item in tools
    ]
    payload = json.dumps(normalized, sort_keys=True, separators=(",", ":"), ensure_ascii=True)
    return {"algorithm": "sha256", "hash": hashlib.sha256(payload.encode()).hexdigest(),
            "toolCount": len(tools), "toolNames": [item.name for item in tools]}


@mcp.tool()
def get_server_info() -> dict:
    """Check the running MCP server version, health, startup, and tool registry fingerprint."""
    return {
        "health": "ok", "version": MCP_VERSION, "background_mode": True,
        "pid": __import__("os").getpid(), "startedAt": _SERVER_STARTED,
        "uptimeSeconds": round(time.time() - _SERVER_STARTED, 2),
        "pythonExecutable": sys.executable,
        "transport": "stdio", "toolManifest": _tool_manifest(),
        "sourceStatus": source_status(Path(__file__), _SERVER_SOURCE_SNAPSHOT),
        "startup": {"activeProjectRestored": bool(_STARTUP_ACTIVE_PROJECT.get("selected")),
                    "state": "ready", "stderrDiagnostics": True},
    }


@mcp.tool()
def create_web_project(project: str, title: str, template: str = "night") -> dict:
    """Create and back up a new confined offline Web wallpaper from a verified template."""
    return web_create_project(project, title, template)


@mcp.tool()
def create_image_wallpaper(
    project: str, title: str, images: list[str], preset: str = "cinematic",
    atmosphere: str | None = None, settings: dict | None = None,
    masks: list[str | None] | None = None,
    depth_maps: list[str | None] | None = None,
) -> dict:
    """Create a layered animated Web wallpaper from verified local images, entirely offscreen."""
    return web_create_image_wallpaper(project, title, images, preset, atmosphere, settings,
                                     masks, depth_maps)


@mcp.tool()
def list_wallpaper_templates(goal: str | None = None) -> dict:
    """List proven background templates, editor-required formats and optional goal suggestions."""
    return catalog_list_wallpaper_templates(goal)


@mcp.tool()
def create_wallpaper_from_template(project: str, title: str, template: str) -> dict:
    """Create an isolated Web or verified empty Scene project, with validation and backup."""
    return catalog_create_wallpaper_from_template(project, title, template)


@mcp.tool()
def inspect_web_project() -> dict:
    """Inspect the selected Web wallpaper's sources, settings, references, and validation."""
    return web_inspect_project()


@mcp.tool()
def edit_web_project(edits: list[dict]) -> dict:
    """Safely transact Web text edits with SHA checks, validation, and rollback."""
    return web_edit_project(edits)


@mcp.tool()
def edit_template_settings(settings: dict) -> dict:
    """Transactionally change declared Web template defaults using verified types and bounds."""
    return web_edit_template_settings(settings)


@mcp.tool()
async def preview_web_project(viewports: list[list[int]] | None = None) -> dict:
    """Run bounded headless browser previews at default or explicit viewport sizes."""
    # Playwright's sync client requires a thread without a running asyncio loop.
    return await anyio.to_thread.run_sync(web_preview_project, viewports)


@mcp.tool()
def enable_web_layers(width: int = 1920, height: int = 1080, fit: str = "contain") -> dict:
    """Install optional declarative Web layers in the selected Web wallpaper, with backup."""
    return layers_enable(width, height, fit)


@mcp.tool()
def inspect_web_layers() -> dict:
    """Inspect the validated Web layer scene, configuration checksum, and dependencies."""
    return layers_inspect()


@mcp.tool()
def edit_web_layers(operations: list[dict], expected_sha256: str | None = None) -> dict:
    """Transactionally add, edit, move, hide, or remove Web layers and animations."""
    return layers_edit(operations, expected_sha256)


@mcp.tool()
def import_web_layer_asset(source_path: str, name: str | None = None,
                           expected_sha256: str | None = None) -> dict:
    """Safely import or replace a validated transparent PNG/SVG layer asset."""
    return layers_import_asset(source_path, name, expected_sha256)


@mcp.tool()
def restore_web_layer_checkpoint(backup_id: str) -> dict:
    """Restore an MCP Web layer checkpoint including its managed binary assets."""
    return layers_restore(backup_id)


@mcp.tool()
async def preview_web_layers(timestamps_ms: list[int] | None = None,
                             viewports: list[list[int]] | None = None,
                             reference_frames: dict[str, str] | None = None,
                             reduced_motion: bool = False) -> dict:
    """Capture timestamped background Web layer previews, QA and frame comparisons."""
    return await anyio.to_thread.run_sync(layers_preview, timestamps_ms,
                                          viewports, reference_frames, reduced_motion)


@mcp.tool()
def work_on_project(
    project: str | None = None,
    goal: str | None = None,
    open_editor: bool = False,
    query: str | None = None,
) -> dict:
    """Prepare a project and optionally execute a goal-driven background plan."""
    selected = project if project is not None else query
    if not isinstance(selected, str) or not selected.strip():
        raise ValueError("project must be non-empty")
    return app_work_on_project(selected, open_editor=open_editor, goal=goal)


@mcp.tool()
def plan_project_changes(goal: str) -> dict:
    """Plan goal-driven changes for the active project without mutating it."""
    return app_plan_project_changes(goal)


@mcp.tool()
def apply_project_plan(plan_id: str) -> dict:
    """Apply a stored project plan after baseline and capability rechecks."""
    return app_apply_project_plan(plan_id)


@mcp.tool()
def get_operation_capabilities() -> dict:
    """Report confirmed background operations and actions that require explicit editor mode."""
    return app_get_operation_capabilities()


@mcp.tool()
def get_v5_schema_census() -> dict:
    """Read-only census of local scene-version-5 object serialization evidence."""
    return app_get_v5_schema_census()


@mcp.tool()
def get_workspace() -> dict:
    """Return background-mode active project, validation, diff, backups, and editor policy."""
    return app_get_workspace()


@mcp.tool()
def inspect_scene_settings() -> dict:
    """Inspect top-level scene settings/camera data without editor access."""
    return app_inspect_scene_settings()


@mcp.tool()
def inspect_project_dependencies() -> dict:
    """Inspect declared/reference-looking project-local dependencies without execution."""
    return app_inspect_project_dependencies()


@mcp.tool()
def semantic_project_diff() -> dict:
    """Classify active-project baseline differences without guessing unknown schemas."""
    return app_semantic_project_diff()


@mcp.tool()
def refresh_schema_evidence() -> dict:
    """Refresh shipped, Workshop, and cached-public schema evidence without UI or network."""
    return app_refresh_schema_evidence()


@mcp.tool()
def explain_unsupported_operation(
    requested_operation: str,
    required_schema: str | None = None,
) -> dict:
    """Explain why a background operation is unsupported and what evidence is missing."""
    return app_explain_unsupported_operation(requested_operation, required_schema)


@mcp.tool()
def explore_project(
    relative_path: str | None = None,
    query: str | None = None,
    max_results: int = 50,
) -> dict:
    """Inventory the active project and optionally read/search verified text files."""
    return app_explore_project(relative_path, query, max_results)


@mcp.tool()
def edit_project(edits: list[dict]) -> dict:
    """Apply only confirmed background-safe serialization or SceneScript source edits."""
    return app_edit_project(edits)


@mcp.tool()
def inspect_scene_object(object_id: int) -> dict:
    """Inspect one registry-confirmed active-scene object without editor/UI access."""
    return app_inspect_scene_object(object_id)


@mcp.tool()
def edit_scene_objects(operations: list[dict], expected_sha256: str | None = None) -> dict:
    """Apply one typed registry-confirmed scene-object transaction in background mode."""
    return app_edit_scene_objects(operations, expected_sha256=expected_sha256)


@mcp.tool()
def set_object_transform(
    object_id: int,
    position: list[float] | None = None,
    rotation: list[float] | None = None,
    scale: list[float] | None = None,
    expected_sha256: str | None = None,
) -> dict:
    """Set confirmed position/rotation/scale serialization for one supported object."""
    return app_set_object_transform(
        object_id,
        position=position,
        rotation=rotation,
        scale=scale,
        expected_sha256=expected_sha256,
    )


@mcp.tool()
def set_object_property(
    object_id: int,
    property_name: str,
    value: object,
    expected_sha256: str | None = None,
) -> dict:
    """Set one allowlisted confirmed property for a supported object."""
    return app_set_object_property(
        object_id,
        property_name,
        value,
        expected_sha256=expected_sha256,
    )


@mcp.tool()
def create_background_primitive(
    kind: str = "point_light",
    position: list[float] | None = None,
    rotation: list[float] | None = None,
    scale: list[float] | None = None,
    properties: dict | None = None,
    expected_sha256: str | None = None,
) -> dict:
    """Create the single registry-confirmed built-in point-light object in background mode."""
    return app_create_background_primitive(
        kind,
        position=position,
        rotation=rotation,
        scale=scale,
        properties=properties,
        expected_sha256=expected_sha256,
    )


@mcp.tool()
def delete_scene_object(object_id: int, expected_sha256: str | None = None) -> dict:
    """Delete one supported object only when no possible incoming references remain."""
    return app_delete_scene_object(object_id, expected_sha256=expected_sha256)


@mcp.tool()
def attach_scenescript(object_id: int, source_path: str) -> dict:
    """Report the fail-closed SceneScript attachment boundary; never falls back to UI."""
    return app_attach_scenescript(object_id, source_path)


@mcp.tool()
def restore_project(backup_id: str) -> dict:
    """Restore supported text files from an MCP backup without touching protected binaries."""
    return app_restore_project(backup_id)


@mcp.tool()
def open_project_editor() -> dict | str:
    """Ensure the active project is open in a verified Wallpaper Engine editor session."""
    return app_open_project_editor()


@mcp.tool()
def ensure_project_editor() -> dict | str:
    """Exactly verify or re-attest the active project's existing editor workspace."""
    return app_ensure_project_editor()


@mcp.tool()
def inspect_editor_accessibility() -> dict:
    """Inspect semantic UIA controls for the exact attested active-project editor."""
    return app_inspect_editor_accessibility()


@mcp.tool()
def get_background_editor_capabilities() -> dict:
    """Report live no-focus/no-physical-input editor capabilities."""
    return app_get_background_editor_capabilities()


@mcp.tool()
def get_editor_action_catalog() -> dict:
    """List semantic editor actions exposed by the attested Wallpaper Engine editor."""
    return app_get_editor_action_catalog()


@mcp.tool()
def invoke_editor_action(
    action_id: str,
    value: str | None = None,
    confirm: bool = False,
) -> dict:
    """Invoke one discovered editor action through bounded semantic UI Automation."""
    return app_invoke_editor_action(action_id, value=value, confirm=confirm)


@mcp.tool()
def get_editor_bridge_capabilities() -> dict:
    """Report static editorObject native-bridge evidence and its external-call boundary."""
    return app_get_editor_bridge_capabilities()


@mcp.tool()
def get_scene_serialization_research() -> dict:
    """Report read-only shipped serializer/migration evidence and V5 Point Light status."""
    return app_get_scene_serialization_research()


@mcp.tool()
def scan_workshop_schema_corpus(limit: int | None = None) -> dict:
    """Mine installed Workshop scene.pkg files for serialization evidence without UI/editor use."""
    return app_scan_workshop_schema_corpus(limit)


@mcp.tool()
def scan_public_schema_corpus(sources: list[str] | None = None) -> dict:
    """Acquire direct public scene evidence and group V5 signatures without UI/editor use."""
    return app_scan_public_schema_corpus(sources)


@mcp.tool()
def create_builtin_primitive(kind: str = "simplest") -> dict:
    """Create a supported built-in object through background semantic UI Automation."""
    return app_create_builtin_primitive(kind)


@mcp.tool()
def save_active_project_editor() -> dict:
    """Save the attested active-project editor through semantic background UI Automation."""
    return app_save_active_project_editor()


@mcp.tool()
def list_projects() -> dict:
    """List immediate Wallpaper Engine projects under the configured myprojects root."""
    return core_list_projects()


@mcp.tool()
def find_project(query: str) -> dict:
    """Find a Wallpaper Engine project by safe directory name or project title."""
    return core_find_project(query)


@mcp.tool()
def select_project(query: str) -> dict:
    """Select one uniquely matched project as the active project and capture a SHA-256 baseline."""
    return core_select_project(query)


@mcp.tool()
def get_active_project() -> dict:
    """Return the currently selected project, re-verifying it is still inside myprojects."""
    return core_get_active_project()


@mcp.tool()
def inspect_active_project() -> dict:
    """Inspect the active project and report unsupported scene structures without guessing."""
    return core_inspect_active_project()


@mcp.tool()
def read_active_project_file(relative_path: str) -> dict:
    """Read only a verified UTF-8 text file inside the active project."""
    return core_read_active_project_file(relative_path)


@mcp.tool()
def search_active_project(query: str, max_results: int = 50) -> dict:
    """Search literal text across verified text files in the active project."""
    return core_search_active_project(query, max_results)


@mcp.tool()
def diff_active_project() -> dict:
    """Compare the active project with its selection-time SHA-256 baseline."""
    return core_diff_active_project()


@mcp.tool()
def backup_active_project() -> dict:
    """Create a byte-preserving backup of the active project."""
    return core_backup_active_project()


@mcp.tool()
def validate_active_project() -> dict:
    """Validate the active project without modifying it."""
    return core_validate_active_project()


@mcp.tool()
def open_active_project_in_editor() -> dict:
    """Safely navigate verified Wallpaper Engine UI to open the selected active project."""
    return core_open_active_project_in_editor()


@mcp.tool()
def ensure_active_project_editor() -> dict | str:
    """Restore/reuse the active project and ensure a fresh verified editor session without saving."""
    return core_ensure_active_project_editor()


@mcp.tool()
def get_active_editor_window() -> dict:
    """Return the exact attested active-project editor without rediscovering WPEUI windows."""
    return core_get_active_editor_window()


@mcp.tool()
def inspect_active_editor_session() -> dict:
    """Verify that this MCP process still owns an attested editor session for the active project."""
    return core_inspect_active_editor_session()


@mcp.tool()
def capture_active_project_editor() -> Image:
    """Capture the editor only when it still matches the attested active-project session."""
    result = core_capture_active_project_editor()
    return Image(data=result["png"], format="png")


@mcp.tool()
def click_active_project_editor(x: int, y: int, button: str = "left") -> dict:
    """Click client-relative coordinates only in the attested active-project editor."""
    return core_click_active_project_editor(x, y, button)


@mcp.tool()
def double_click_active_project_editor(x: int, y: int, button: str = "left") -> dict:
    """Double-click client-relative coordinates only in the attested active-project editor."""
    return core_double_click_active_project_editor(x, y, button)


@mcp.tool()
def press_active_project_editor_key(key: str) -> dict:
    """Press one allowlisted key only in the foreground attested active-project editor."""
    return core_press_active_project_editor_key(key)


@mcp.tool()
def hotkey_active_project_editor(hotkey: str) -> dict:
    """Send one allowlisted hotkey only in the foreground attested active-project editor."""
    return core_hotkey_active_project_editor(hotkey)


@mcp.tool()
def inspect_project(project: str) -> dict:
    """Inspect project metadata and inventory files without parsing binary assets."""
    return core_inspect_project(project)


@mcp.tool()
def read_project_file(project: str, relative_path: str) -> dict:
    """Read a verified UTF-8 text file inside a Wallpaper Engine project."""
    return core_read_project_file(project, relative_path)


@mcp.tool()
def inspect_scene(project: str) -> dict:
    """Inspect the JSON scene referenced by project.json."""
    return core_inspect_scene(project)


@mcp.tool()
def list_objects(project: str) -> dict:
    """Enumerate serialized scene object entries without guessing their type."""
    return core_list_objects(project)


@mcp.tool()
def inspect_object(project: str, index: int) -> dict:
    """Return one raw serialized scene object entry by array index."""
    return core_inspect_object(project, index)


@mcp.tool()
def list_cameras(project: str) -> dict:
    """List confirmed scene-level camera serialization."""
    return core_list_cameras(project)


@mcp.tool()
def inspect_camera(project: str) -> dict:
    """Inspect the confirmed scene.camera structure."""
    return core_inspect_camera(project)


@mcp.tool()
def get_scenescript_reference() -> dict:
    """Return the official local lib.sceneScript.d.ts reference from a fixed source."""
    return core_get_scenescript_reference()


@mcp.tool()
def get_editor_window() -> dict:
    """Find and verify the Wallpaper Engine editor/UI window without exposing other processes."""
    return ui_get_editor_window()


@mcp.tool()
def launch_wallpaper_engine() -> dict:
    """Launch only the configured Wallpaper Engine launcher. Disabled by default."""
    return ui_launch_wallpaper_engine()


@mcp.tool()
def focus_editor() -> dict:
    """Focus only the verified Wallpaper Engine editor window. Disabled by default."""
    return ui_focus_editor()


@mcp.tool()
def capture_editor() -> Image:
    """Capture only the verified Wallpaper Engine client area as a PNG image."""
    result = ui_capture_editor()
    return Image(data=result["png"], format="png")


@mcp.tool()
def click_editor(x: int, y: int, button: str = "left") -> dict:
    """Click client-relative coordinates inside verified Wallpaper Engine only."""
    return ui_click_editor(x, y, button)


@mcp.tool()
def double_click_editor(x: int, y: int, button: str = "left") -> dict:
    """Double-click client-relative coordinates inside verified Wallpaper Engine only."""
    return ui_double_click_editor(x, y, button)


@mcp.tool()
def type_editor(text: str) -> dict:
    """Type text only while verified Wallpaper Engine owns foreground focus."""
    return ui_type_editor(text)


@mcp.tool()
def press_editor_key(key: str) -> dict:
    """Press one allowlisted editor key while verified Wallpaper Engine is foreground."""
    return ui_press_editor_key(key)


@mcp.tool()
def hotkey_editor(hotkey: str) -> dict:
    """Send only an explicitly allowlisted Wallpaper Engine editor hotkey."""
    return ui_hotkey_editor(hotkey)


@mcp.tool()
def backup_project(project: str) -> dict:
    """Create a byte-preserving project backup in the MCP-managed backups directory."""
    return core_backup_project(project)


@mcp.tool()
def validate_project(project: str) -> dict:
    """Validate verified project/scene invariants without changing the project."""
    return core_validate_project(project)


if __name__ == "__main__":
    logging.getLogger("wallpaper_engine").info(
        "module=server function=start object=stdio state=starting version=%s "
        "tool_count=%d manifest=%s final_decision=serve check_next=get_server_info",
        MCP_VERSION, _tool_manifest()["toolCount"], _tool_manifest()["hash"],
    )
    try:
        mcp.run(transport="stdio")
    except Exception:
        logging.getLogger("wallpaper_engine").exception(
            "module=server function=start object=stdio state=failed failed_condition=transport "
            "final_decision=exit check_next=inspect_stderr_and_config"
        )
        raise
