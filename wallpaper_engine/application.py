"""High-level autonomous Wallpaper Engine application workflows."""

from __future__ import annotations

import json
import hashlib
import logging
import re
import threading
import time
import uuid
import copy
from pathlib import Path
from typing import Any

from . import core
from . import editor_bridge
from . import editor_workflow
from . import evidence_registry
from . import scene_schema
from . import serialization_research
from . import public_schema
from . import workshop_schema
from . import web_wallpaper

BACKGROUND_MODE = True
EDITOR_REQUIRED = "editor_required"
UNSUPPORTED_SCHEMA = "unsupported_schema"
PROJECT_CHANGED = "project_changed"
DEPENDENCY_ERROR = "dependency_error"
SCENESCRIPT_EXTENSIONS = {".js", ".ts"}
SAFE_OPAQUE_TEXT_EXTENSIONS = {".txt", ".md"}
PLAN_BACKGROUND_SUPPORTED = "BACKGROUND_SUPPORTED"
PLAN_READ_ONLY = "READ_ONLY"
PLAN_EDITOR_REQUIRED = "EDITOR_REQUIRED"
PLAN_UNSUPPORTED_SCHEMA = "UNSUPPORTED_SCHEMA"
RESULT_COMPLETE = "COMPLETE"
RESULT_PARTIAL = "PARTIAL"
RESULT_BLOCKED = "BLOCKED"
RISK_LOW = "LOW"
RISK_MEDIUM = "MEDIUM"
RISK_HIGH = "HIGH"
PLAN_DEVIATION = "PLAN_DEVIATION"
MAX_STORED_PLANS = 64
_WARN_TIMES: dict[str, float] = {}
LOGGER = logging.getLogger("wallpaper_engine")
_PLAN_LOCK = threading.RLock()
_PLANS: dict[str, dict[str, Any]] = {}


def _warn_throttled(key: str, message: str, interval: float = 10.0) -> None:
    now = time.monotonic()
    if now - _WARN_TIMES.get(key, 0.0) >= interval:
        LOGGER.warning(message)
        _WARN_TIMES[key] = now


def _active_descriptor() -> dict[str, Any]:
    active = core.get_active_project()
    if not active.get("selected"):
        raise RuntimeError(active.get("reason", "no active project selected"))
    return active["activeProject"]


def _json_changes(before: Any, after: Any, path: tuple[Any, ...] = ()) -> list[dict[str, Any]]:
    """Return exact JSON leaf/structure changes without interpreting unknown schema."""
    if type(before) is not type(after):
        return [{"path": path, "kind": "structure", "before": before, "after": after}]
    if isinstance(before, dict):
        if set(before) != set(after):
            return [{"path": path, "kind": "structure", "before": before, "after": after}]
        changes: list[dict[str, Any]] = []
        for key in before:
            changes.extend(_json_changes(before[key], after[key], path + (key,)))
        return changes
    if isinstance(before, list):
        if len(before) != len(after):
            return [{"path": path, "kind": "structure", "before": before, "after": after}]
        changes = []
        for index, value in enumerate(before):
            changes.extend(_json_changes(value, after[index], path + (index,)))
        return changes
    if before != after:
        return [{"path": path, "kind": "leaf", "before": before, "after": after}]
    return []


def _format_json_path(path: tuple[Any, ...]) -> str:
    out = "$"
    for part in path:
        if isinstance(part, int):
            out += f"[{part}]"
        else:
            out += f".{part}"
    return out


def _background_refusal(
    status: str,
    *,
    path: str,
    reason: str,
    check_next: str,
) -> dict[str, Any]:
    active = _active_descriptor()
    _warn_throttled(
        f"background_refusal:{active['name']}:{path}:{status}",
        "module=application function=edit_project object=%s state=background_rejected "
        "failed_condition=%s final_decision=%s fail_reason=%s check_next=%s"
        % (path, status, status, reason.replace(" ", "_"), check_next.replace(" ", "_")),
    )
    return {
        "project": active["name"],
        "edited": False,
        "background_mode": True,
        "status": status,
        "path": path,
        "reason": reason,
        "checkNext": check_next,
        "validation": core.validate_active_project(),
        "diff": core.diff_active_project(),
    }


def _load_edit_json(path: str, content: str) -> tuple[Any, Any]:
    current = core.read_active_project_file(path)
    try:
        before = json.loads(current["content"])
        after = json.loads(content)
    except json.JSONDecodeError as exc:
        raise ValueError(f"invalid JSON edit for {path}: {exc}") from exc
    return before, after


def _interface_members(reference: str, interface_name: str) -> set[str]:
    header = re.search(
        rf"\binterface\s+{re.escape(interface_name)}(?:\s+extends\s+([^{{]+))?\s*{{",
        reference,
    )
    if not header:
        return set()
    start = header.end()
    depth = 1
    index = start
    while index < len(reference) and depth:
        if reference[index] == "{":
            depth += 1
        elif reference[index] == "}":
            depth -= 1
        index += 1
    body = reference[start : max(start, index - 1)]
    body = re.sub(r"/\*.*?\*/", "", body, flags=re.S)
    body = re.sub(r"//.*?$", "", body, flags=re.M)
    members = set(
        re.findall(r"(?m)^\s*(?:readonly\s+)?([A-Za-z_]\w*)\s*(?:\(|:)", body)
    )
    parents = header.group(1)
    if parents:
        for parent in re.findall(r"[A-Za-z_]\w*", parents):
            members.update(_interface_members(reference, parent))
    return members


def validate_scenescript_source(source: str) -> dict[str, Any]:
    """Validate Wallpaper Engine API references against lib.sceneScript.d.ts."""
    if not isinstance(source, str):
        raise ValueError("SceneScript source must be text")
    reference = core.get_scenescript_reference()
    declaration = reference["content"]
    errors: list[str] = []
    warnings: list[str] = []
    api_uses: list[dict[str, str]] = []
    globals_to_interfaces = {
        "engine": "IEngine",
        "thisScene": "IScene",
        "thisLayer": "ILayer",
    }
    for global_name, interface_name in globals_to_interfaces.items():
        members = _interface_members(declaration, interface_name)
        for member in sorted(set(re.findall(rf"\b{global_name}\.([A-Za-z_]\w*)", source))):
            api_uses.append(
                {"global": global_name, "member": member, "interface": interface_name}
            )
            if member not in members:
                errors.append(
                    f"unrecognized Wallpaper Engine API: {global_name}.{member} "
                    f"is not declared by {interface_name}"
                )

    for module_name in re.findall(
        r"\bfrom\s+['\"]([^'\"]+)['\"]|\brequire\(\s*['\"]([^'\"]+)['\"]\s*\)",
        source,
    ):
        selected = next((item for item in module_name if item), "")
        if selected and f"declare module '{selected}'" not in declaration and f'declare module "{selected}"' not in declaration:
            errors.append(f"unrecognized Wallpaper Engine SceneScript module: {selected}")

    update_match = re.search(
        r"export\s+function\s+update\s*\([^)]*\)\s*{(.*?)}",
        source,
        flags=re.S,
    )
    if update_match:
        update_body = update_match.group(1)
        if re.search(r"\bnew\s+[A-Za-z_]\w*\s*\(", update_body):
            warnings.append("update() allocates an object every frame; avoid per-frame allocation")
        if "engine.registerAsset(" in update_body:
            errors.append("engine.registerAsset() is forbidden inside update() by the official reference")
        if re.search(r"\.getModel\s*\(", update_body):
            errors.append("getModel() must not be called inside update() by the official reference")
        if len(update_body) > 4000:
            warnings.append("update() is unusually large for a per-frame callback")

    return {
        "valid": not errors,
        "errors": errors,
        "warnings": warnings,
        "apiUses": api_uses,
        "reference": {
            "name": reference["name"],
            "source": reference["source"],
            "size": reference["size"],
            "sha256": hashlib.sha256(declaration.encode("utf-8")).hexdigest(),
        },
    }


def _classify_background_edit(edit: dict[str, Any], active: dict[str, Any]) -> dict[str, Any]:
    relative = str(edit.get("path") or "").strip().replace("\\", "/")
    content = edit.get("content")
    if not relative or not isinstance(content, str):
        raise ValueError("each edit requires a non-empty path and UTF-8 text content")

    path_lower = relative.casefold()
    if path_lower == "project.json":
        before, after = _load_edit_json(relative, content)
        if not isinstance(before, dict) or not isinstance(after, dict):
            return {
                "status": UNSUPPORTED_SCHEMA,
                "reason": "project.json must remain an object",
                "checkNext": "preserve the verified project metadata structure",
            }
        changes = _json_changes(before, after)
        unsupported = [change for change in changes if change["path"] != ("title",)]
        if unsupported:
            return {
                "status": UNSUPPORTED_SCHEMA,
                "reason": "background project metadata edits currently support title only",
                "checkNext": "edit only project.json title or add a verified serializer for the requested field",
                "changes": [_format_json_path(change["path"]) for change in unsupported],
            }
        return {"status": "supported", "schema": "project_metadata_title", "changes": changes}

    main_file = str(active.get("mainFile") or "").replace("\\", "/").casefold()
    if main_file and path_lower == main_file and Path(relative).suffix.lower() == ".json":
        before, after = _load_edit_json(relative, content)
        changes = _json_changes(before, after)
        if not changes:
            return {"status": "supported", "schema": "scene_no_change", "changes": []}
        structure = [change for change in changes if change["kind"] == "structure"]
        if structure:
            touches_objects = any(change["path"] and change["path"][0] == "objects" for change in structure)
            return {
                "status": EDITOR_REQUIRED if touches_objects else UNSUPPORTED_SCHEMA,
                "reason": (
                    "scene object structure changes require the visual editor because object serialization is unconfirmed"
                    if touches_objects
                    else "scene structure change is outside confirmed background serialization"
                ),
                "checkNext": (
                    "use explicit editor mode for object creation/removal"
                    if touches_objects
                    else "capture a verified local serialization example before adding support"
                ),
            }
        if all(
            change["path"]
            and change["path"][-1] == "script"
            and isinstance(change["before"], str)
            and isinstance(change["after"], str)
            for change in changes
        ):
            reference = core.get_scenescript_reference()
            return {
                "status": "supported",
                "schema": "existing_inline_scenescript",
                "changes": [_format_json_path(change["path"]) for change in changes],
                "sceneScriptReference": {
                    "name": reference["name"],
                    "source": reference["source"],
                    "size": reference["size"],
                },
            }
        if all(
            change["kind"] == "leaf"
            and change["path"]
            and change["path"][0] == "general"
            and type(change["before"]) is type(change["after"])
            for change in changes
        ):
            return {
                "status": "supported",
                "schema": "scene_general_existing_fields",
                "changes": [_format_json_path(change["path"]) for change in changes],
                "evidence": "shipped editor calls saveSceneGeneralData(JSON scene-general data)",
            }
        touches_objects = any(change["path"] and change["path"][0] == "objects" for change in changes)
        return {
            "status": EDITOR_REQUIRED if touches_objects else UNSUPPORTED_SCHEMA,
            "reason": (
                "scene object property serialization is not confirmed for background mutation"
                if touches_objects
                else "requested scene field is outside confirmed background serialization"
            ),
            "checkNext": (
                "use explicit editor mode or first verify this serialization from shipped/local examples"
                if touches_objects
                else "add a confirmed serializer before background mutation"
            ),
        }

    suffix = Path(relative).suffix.lower()
    if suffix in SCENESCRIPT_EXTENSIONS and str(active.get("type") or "").casefold() == "scene":
        if not path_lower.startswith("scripts/"):
            return {
                "status": UNSUPPORTED_SCHEMA,
                "reason": "SceneScript source authoring is confined to scripts/ because external attachment serialization is unconfirmed",
                "checkNext": "use scripts/<name>.js or edit an existing inline script value",
            }
        exists = any(
            str(item.get("path") or "").casefold() == path_lower
            for item in core.inspect_active_project().get("files", [])
        )
        source_validation = validate_scenescript_source(content)
        if not source_validation["valid"]:
            return {
                "status": UNSUPPORTED_SCHEMA,
                "reason": "SceneScript references unsupported or invalid Wallpaper Engine APIs",
                "checkNext": "use only APIs declared by lib.sceneScript.d.ts",
                "sceneScriptValidation": source_validation,
            }
        reference = core.get_scenescript_reference()
        return {
            "status": "supported",
            "schema": "scenescript_source",
            "sourceFileOnly": True,
            "existingSource": exists,
            "attachmentStatus": EDITOR_REQUIRED,
            "sceneScriptReference": {
                "name": reference["name"],
                "source": reference["source"],
                "size": reference["size"],
            },
            "sceneScriptValidation": source_validation,
        }

    if suffix in SAFE_OPAQUE_TEXT_EXTENSIONS and path_lower.startswith("assets/text/"):
        return {
            "status": "supported",
            "schema": "opaque_safe_text_asset",
            "semantics": (
                "exact caller-supplied UTF-8 text under assets/text/; "
                "no format semantics inferred"
            ),
        }

    return {
        "status": UNSUPPORTED_SCHEMA,
        "reason": "file or serialization type is not confirmed for high-level background mutation",
        "checkNext": "use explore_project and get_operation_capabilities before adding serializer support",
    }


def _find_script_examples(limit: int = 8) -> dict[str, Any]:
    """Inspect shipped/local read-only scene examples without exposing arbitrary filesystem reads."""
    roots: list[tuple[str, Path]] = []
    configured_root = core.myprojects_root().resolve()
    default_root = core.DEFAULT_MYPROJECTS_ROOT.resolve()
    if configured_root == default_root:
        install_root = configured_root.parent.parent
        roots.extend(
            [
                ("defaultprojects", configured_root.parent / "defaultprojects"),
                ("assets_scenes", install_root / "assets" / "scenes"),
                ("workshop", configured_root.parents[3] / "workshop" / "content" / "431960"),
            ]
        )

    examples: list[dict[str, Any]] = []
    counts: dict[str, int] = {}
    inspected = 0
    for root_name, root in roots:
        counts[root_name] = 0
        if not root.is_dir():
            continue
        for scene_path in root.rglob("scene.json"):
            if inspected >= 500:
                break
            inspected += 1
            try:
                if scene_path.stat().st_size > core.MAX_TEXT_READ_BYTES:
                    continue
                data = json.loads(scene_path.read_text(encoding="utf-8-sig"))
            except (OSError, UnicodeError, json.JSONDecodeError):
                continue

            def walk(value: Any, path: tuple[Any, ...] = ()) -> None:
                if isinstance(value, dict):
                    for key, child in value.items():
                        child_path = path + (key,)
                        if key == "script" and isinstance(child, str):
                            counts[root_name] += 1
                            if len(examples) < limit:
                                examples.append(
                                    {
                                        "source": root_name,
                                        "scene": scene_path.name,
                                        "project": scene_path.parent.name,
                                        "jsonPath": _format_json_path(child_path),
                                    }
                                )
                        walk(child, child_path)
                elif isinstance(value, list):
                    for index, child in enumerate(value):
                        walk(child, path + (index,))

            walk(data)
        if inspected >= 500:
            break
    return {
        "inspectedSceneFiles": inspected,
        "inlineSceneScriptCount": sum(counts.values()),
        "countsByReadRoot": counts,
        "examples": examples,
    }


def _v5_census_read_roots() -> list[tuple[str, Path]]:
    """Return only configured/verified Wallpaper Engine read roots."""
    configured_root = core.myprojects_root().resolve()
    default_root = core.DEFAULT_MYPROJECTS_ROOT.resolve()
    if configured_root != default_root:
        return [("configured_myprojects", configured_root)]
    install_root = configured_root.parent.parent
    workshop_root = configured_root.parents[3] / "workshop" / "content" / "431960"
    return [
        ("wallpaper_engine_installation", install_root),
        ("steam_workshop_431960", workshop_root),
    ]


def get_v5_schema_census() -> dict[str, Any]:
    """Read-only census of populated scene-version-5 serialization evidence."""
    records: list[dict[str, Any]] = []
    roots_report: list[dict[str, Any]] = []
    seen: set[Path] = set()
    parse_errors: list[dict[str, str]] = []
    total_scene_files = 0

    for root_name, root in _v5_census_read_roots():
        root = root.resolve()
        root_scene_count = 0
        if not root.is_dir():
            roots_report.append(
                {
                    "name": root_name,
                    "path": str(root),
                    "available": False,
                    "sceneFileCount": 0,
                }
            )
            continue
        for scene_path in root.rglob("scene.json"):
            try:
                resolved = scene_path.resolve()
                resolved.relative_to(root)
            except (OSError, ValueError):
                continue
            if resolved in seen or not resolved.is_file():
                continue
            seen.add(resolved)
            root_scene_count += 1
            total_scene_files += 1
            try:
                if resolved.stat().st_size > core.MAX_TEXT_READ_BYTES:
                    parse_errors.append(
                        {
                            "sourceRoot": root_name,
                            "sourceFile": resolved.relative_to(root).as_posix(),
                            "error": "scene file exceeds safe text-read limit",
                        }
                    )
                    continue
                scene = json.loads(resolved.read_text(encoding="utf-8-sig"))
            except (OSError, UnicodeError, json.JSONDecodeError) as exc:
                parse_errors.append(
                    {
                        "sourceRoot": root_name,
                        "sourceFile": resolved.relative_to(root).as_posix(),
                        "error": str(exc),
                    }
                )
                continue
            records.append(
                {
                    "sourceRoot": root_name,
                    "sourceFile": resolved.relative_to(root).as_posix(),
                    "scene": scene,
                }
            )
        roots_report.append(
            {
                "name": root_name,
                "path": str(root),
                "available": True,
                "sceneFileCount": root_scene_count,
            }
        )

    result = scene_schema.build_v5_schema_census(records)
    result.update(
        {
            "background_mode": True,
            "readOnlyResearch": True,
            "uiAutomationUsed": False,
            "scannedSceneFileCount": total_scene_files,
            "readRoots": roots_report,
            "parseErrors": parse_errors,
        }
    )
    return result


def get_operation_capabilities() -> dict[str, Any]:
    """Report the background/editor boundary and confirmed serialization support."""
    try:
        active = _active_descriptor()
        active_context: dict[str, Any] | None = {
            "project": active["name"],
            "type": active.get("type"),
            "mainFile": active.get("mainFile"),
        }
    except RuntimeError:
        active_context = None
    evidence_metadata = evidence_registry.get_evidence_metadata()
    return {
        "background_mode": True,
        "defaultMode": "background",
        "activeProject": active_context,
        "versionMetadata": evidence_metadata,
        "schemaStatusCategories": list(scene_schema.SCHEMA_STATUS_CATEGORIES),
        "goalDrivenWorkflow": {
            "planTool": "plan_project_changes",
            "applyTool": "apply_project_plan",
            "operationCategories": [
                PLAN_BACKGROUND_SUPPORTED,
                PLAN_READ_ONLY,
                PLAN_EDITOR_REQUIRED,
                PLAN_UNSUPPORTED_SCHEMA,
            ],
            "resultCategories": [RESULT_COMPLETE, RESULT_PARTIAL, RESULT_BLOCKED],
            "projectBaseline": "full_project_sha256_manifest",
            "capabilityRecheckBeforeApply": True,
            "automaticEditorFallback": False,
        },
        "backgroundOperations": {
            "get_server_info": "stdio_health_version_and_manifest_diagnostics",
            "create_web_project": "confirmed_offline_templates_with_backup_and_validation",
            "create_image_wallpaper": "layered_offline_web_image_wallpaper_with_presets_and_asset_validation",
            "list_wallpaper_templates": "format_aware_catalog_and_goal_suggestions",
            "create_wallpaper_from_template": "verified_empty_2d_3d_scene_and_offline_web_creation",
            "inspect_web_project": "web_metadata_properties_and_local_dependency_graph",
            "edit_web_project": "transactional_supported_web_text_with_sha256_and_rollback",
            "edit_template_settings": "typed_declared_web_user_properties_with_transactional_image_preview_sync",
            "preview_web_project": "headless_chromium_16_9_and_21_9_browser_smoke_test",
              "enable_web_layers": "opt_in_declarative_web_layers_with_atomic_install",
              "inspect_web_layers": "validated_declarative_web_layer_scene_and_sha256",
              "edit_web_layers": "transactional_layer_geometry_keyframes_and_canvas_edits",
              "import_web_layer_asset": "validated_png_svg_and_binary_asset_backup",
              "restore_web_layer_checkpoint": "checkpoint_restoration_with_managed_assets",
              "preview_web_layers": "headless_timestamp_capture_reference_diff_and_frame_diagnostics",
            "work_on_project": "fully_supported",
            "work_on_project_goal": "goal_driven_background_supported",
            "plan_project_changes": "goal_driven_background_supported",
            "apply_project_plan": "goal_driven_background_supported",
            "get_workspace": "fully_supported",
            "explore_project": "fully_supported",
            "restore_project": "fully_supported",
            "project_json_title_edit": "confirmed_serialization",
            "existing_inline_scenescript_edit": "confirmed_from_local_templates_and_official_api",
            "scenescript_source_edit_or_create": "official_api_source_authoring_only",
            "inspect_confirmed_object": scene_schema.BACKGROUND_SUPPORTED,
            "transform_confirmed_object": scene_schema.BACKGROUND_SUPPORTED,
            "edit_confirmed_object_property": scene_schema.BACKGROUND_SUPPORTED,
            "create_confirmed_point_light": scene_schema.BACKGROUND_SUPPORTED,
            "delete_confirmed_object": scene_schema.BACKGROUND_SUPPORTED,
            "confirmed_v3_point_lights": "read_write_background_supported",
            "confirmed_v5_thunderbolt_particle": scene_schema.CONFIRMED_READ_ONLY,
            "scene_general_existing_fields": "confirmed_serialization_existing_fields_only",
            "camera_settings": PLAN_READ_ONLY,
            "safe_text_assets": "assets/text exact_utf8_txt_md_background_supported",
            "safe_project_cleanup": "read_only_dependency_audit_only",
            "v5_schema_census": "read_only_background_supported",
            "scene_serialization_static_research": "read_only_background_supported",
            "public_schema_corpus": "read_only_background_supported",
            "workshop_schema_corpus": "read_only_background_supported",
            "refresh_schema_evidence": "read_only_background_supported",
            "inspect_scene_settings": "read_only_background_supported",
            "inspect_project_dependencies": "read_only_background_supported",
            "semantic_project_diff": "read_only_background_supported",
            "explain_unsupported_operation": "read_only_background_supported",
        },
        "editorRequiredOperations": {
            "create_scene_object": EDITOR_REQUIRED,
            "remove_scene_object": EDITOR_REQUIRED,
            "create_unconfirmed_scene_object": EDITOR_REQUIRED,
            "remove_unconfirmed_scene_object": EDITOR_REQUIRED,
            "modify_unconfirmed_object_property": EDITOR_REQUIRED,
            "attach_new_scenescript_to_scene": EDITOR_REQUIRED,
            "save_editor_session": EDITOR_REQUIRED,
        },
        "webWallpaper": {
            "templates": ["night", "blank", "interactive", "audio_visualizer", "clock"],
            "previewViewports": ["1920x1080", "2560x1080"],
            "customPreviewViewports": "1..4 bounded resolutions, up to 7680x4320 and 12 million pixels",
            "image2dPresets": ["cinematic", "anime", "nature", "minimalist"],
            "image2dProjectType": "web",
            "nativeV5ImageObjects": "EDITOR_REQUIRED",
            "previewRequires": "playwright and an installed headless Chromium-compatible browser",
            "previewNetwork": "local_project_files_only; page WebSockets blocked; service workers blocked",
            "previewLimitations": [
                "browser preview is not Wallpaper Engine runtime validation",
                "audio host callback mocked; user properties simulated",
                "no frame-rate or resource-usage performance claim without measurement",
            ],
            "automaticEditorFallback": False,
        },
        "unsupportedBackgroundSerialization": [
            "unknown scene.json structures",
            "unconfirmed object/type fields",
            "compiled shaders and .dxs",
            "executables, DLLs, packages, and unknown binaries",
        ],
        "editorMode": {
            "policy": "explicit_opt_in_only",
            "automaticFallback": False,
            "compatibilityToolsRetained": True,
            "backgroundAccessibility": {
                "inspect": "supported_for_attested_editor",
                "actionCatalog": "supported_for_attested_editor",
                "invokeAction": "conditional_on_unique_semantic_uia_controls",
                "createPointLight": "conditional_on_unique_semantic_uia_controls",
                "save": "conditional_on_unique_semantic_uia_controls",
                "foregroundActivation": False,
                "physicalMouse": False,
                "globalKeyboard": False,
            },
        },
        "editorBridge": {
            "classification": editor_bridge.CLASSIFICATION,
            "status": editor_bridge.STATUS,
            "externalInvocationPossible": False,
            "capabilityTool": "get_editor_bridge_capabilities",
        },
        "sceneSerializationResearch": {
            "status": serialization_research.STATUS,
            "v5PointLightConfirmed": False,
            "capabilityTool": "get_scene_serialization_research",
        },
        "workshopSchemaCorpus": {
            "mode": "read_only_background",
            "appId": workshop_schema.APP_ID,
            "capabilityTool": "scan_workshop_schema_corpus",
        },
        "publicSchemaCorpus": {
            "mode": "read_only_background",
            "directEvidenceOnlyForPromotion": True,
            "capabilityTool": "scan_public_schema_corpus",
        },
        "sceneScript": {
            "reference": "lib.sceneScript.d.ts",
            "source": "official_local_wallpaper_engine_definition",
            "newSourceAttachment": EDITOR_REQUIRED,
        },
        "sceneObjects": {
            "registry": scene_schema.registry_report(),
            "capabilities": {
                "inspect_object": scene_schema.BACKGROUND_SUPPORTED,
                "inspect_read_only_object": scene_schema.CONFIRMED_READ_ONLY,
                "transform_object": scene_schema.BACKGROUND_SUPPORTED,
                "property_edit": scene_schema.BACKGROUND_SUPPORTED,
                "create_primitive": scene_schema.BACKGROUND_SUPPORTED,
                "delete_object": scene_schema.BACKGROUND_SUPPORTED,
                "attach_scenescript": scene_schema.EDITOR_REQUIRED,
                "save_editor_session": scene_schema.EDITOR_REQUIRED,
                "mutationRequiresSchemaStatus": scene_schema.CONFIRMED_WRITABLE,
            },
            "scope": (
                "BACKGROUND_SUPPORTED applies only when the target exactly matches "
                "a registry schema and its confirmed scene version"
            ),
        },
        "schemaEvidence": {
            "refreshTool": "refresh_schema_evidence",
            "networkDuringRefresh": False,
            "sources": [
                "shipped Wallpaper Engine scene.json",
                "installed Workshop scene.pkg",
                "cached approved public scene corpus",
            ],
            "automaticWritablePromotion": False,
        },
        "trustBoundary": {
            "readAllowed": [
                "verified Wallpaper Engine installation references/templates",
                "Wallpaper Engine project directories",
                "Steam Workshop wallpaper directory",
            ],
            "writeAllowed": ["projects/myprojects only"],
            "protectedWrites": [
                "executables",
                "DLLs",
                "compiled shaders",
                "packages",
                "dxs",
                "unknown binaries",
            ],
        },
        "localSerializationEvidence": _find_script_examples(),
    }


def _active_scene_for_transaction() -> tuple[dict[str, Any], str, str]:
    active = _active_descriptor()
    if str(active.get("type") or "").casefold() != "scene":
        raise scene_schema.SceneSchemaError("active project is not a scene project")
    main_file = str(active.get("mainFile") or "").replace("\\", "/")
    if not main_file or Path(main_file).suffix.lower() != ".json":
        raise scene_schema.SceneSchemaError("active scene mainFile is not confirmed JSON")
    read = core.read_active_project_file(main_file)
    try:
        scene = json.loads(read["content"])
    except json.JSONDecodeError as exc:
        raise scene_schema.SceneSchemaError(f"active scene is invalid JSON: {exc}") from exc
    if not isinstance(scene, dict):
        raise scene_schema.SceneSchemaError("active scene root must be a JSON object")
    target = core._project_text_target(active["name"], main_file, must_exist=True)
    expected_sha256 = hashlib.sha256(target.read_bytes()).hexdigest()
    return scene, main_file, expected_sha256


def _scene_schema_refusal(
    exc: Exception,
    *,
    operation: str,
    main_file: str | None = None,
) -> dict[str, Any]:
    active = _active_descriptor()
    dependencies = (
        list(exc.dependencies)
        if isinstance(exc, scene_schema.SceneDependencyError)
        else []
    )
    status = DEPENDENCY_ERROR if dependencies else UNSUPPORTED_SCHEMA
    _warn_throttled(
        f"scene_schema_refusal:{active['name']}:{operation}:{status}",
        "module=application function=%s object=%s state=background_rejected "
        "failed_condition=confirmed_scene_schema final_decision=%s fail_reason=%s "
        "check_next=inspect_confirmed_schema"
        % (
            operation,
            active["name"],
            status,
            str(exc).replace(" ", "_"),
        ),
    )
    return {
        "project": active["name"],
        "edited": False,
        "background_mode": True,
        "status": status,
        "operation": operation,
        "path": main_file or active.get("mainFile"),
        "reason": str(exc),
        "dependencies": dependencies,
        "validation": core.validate_active_project(),
        "diff": core.diff_active_project(),
    }


def inspect_scene_object(object_id: int) -> dict[str, Any]:
    """Inspect one object only when its exact schema is registry-confirmed."""
    try:
        scene, main_file, expected_sha256 = _active_scene_for_transaction()
        result = scene_schema.inspect_object(scene, object_id)
    except scene_schema.SceneSchemaError as exc:
        return _scene_schema_refusal(exc, operation="inspect_scene_object")
    return {
        "project": _active_descriptor()["name"],
        "background_mode": True,
        "path": main_file,
        "expectedSha256": expected_sha256,
        **result,
    }


def _semantic_summary(change: dict[str, Any]) -> str:
    action = change.get("action")
    object_id = change.get("objectId")
    if action == "create":
        return f"created object {object_id} type {change.get('type')}"
    if action == "delete":
        return f"deleted object {object_id} type {change.get('type')}"
    if action == "transform":
        return (
            f"{change.get('field')} changed for object {object_id}: "
            f"{change.get('before')} -> {change.get('after')}"
        )
    if action == "property":
        return (
            f"{change.get('property')} changed for object {object_id}: "
            f"{change.get('before')!r} -> {change.get('after')!r}"
        )
    return f"scene object {object_id} changed"


def edit_scene_objects(
    operations: list[dict[str, Any]],
    *,
    expected_sha256: str | None = None,
) -> dict[str, Any]:
    """Apply a typed, registry-gated scene-object transaction in background mode."""
    if not isinstance(operations, list) or not operations:
        raise ValueError("operations must be a non-empty list")
    try:
        before, main_file, planned_sha256 = _active_scene_for_transaction()
    except scene_schema.SceneSchemaError as exc:
        return _scene_schema_refusal(exc, operation="edit_scene_objects")
    if expected_sha256 is not None:
        if not isinstance(expected_sha256, str) or len(expected_sha256) != 64:
            raise ValueError("expected_sha256 must be a 64-character digest")
        if planned_sha256.casefold() != expected_sha256.casefold():
            return {
                "project": _active_descriptor()["name"],
                "edited": False,
                "background_mode": True,
                "status": PROJECT_CHANGED,
                "reason": "scene changed after the caller captured its SHA-256",
                "expectedSha256": expected_sha256,
                "actualSha256": planned_sha256,
                "validation": core.validate_active_project(),
                "diff": core.diff_active_project(),
            }

    staged = json.loads(json.dumps(before))
    reserved_ids = set(scene_schema._all_integer_id_values(before))
    semantic_changes: list[dict[str, Any]] = []
    object_delta = 0
    created_ids: list[int] = []
    deleted_ids: list[int] = []

    try:
        for index, operation in enumerate(operations):
            if not isinstance(operation, dict):
                raise scene_schema.SceneSchemaError(f"operation {index} must be an object")
            name = operation.get("op")
            allowed_common = {"op"}
            if name == "set_transform":
                allowed = allowed_common | {"object_id", "position", "rotation", "scale"}
                unknown = set(operation) - allowed
                if unknown:
                    raise scene_schema.SceneSchemaError(
                        f"operation {index} has unsupported fields: {', '.join(sorted(unknown))}"
                    )
                result = scene_schema.set_transform(
                    staged,
                    operation.get("object_id"),
                    position=operation.get("position"),
                    rotation=operation.get("rotation"),
                    scale=operation.get("scale"),
                )
            elif name == "set_property":
                allowed = allowed_common | {"object_id", "property", "value"}
                unknown = set(operation) - allowed
                if unknown:
                    raise scene_schema.SceneSchemaError(
                        f"operation {index} has unsupported fields: {', '.join(sorted(unknown))}"
                    )
                result = scene_schema.set_property(
                    staged,
                    operation.get("object_id"),
                    operation.get("property"),
                    operation.get("value"),
                )
            elif name == "create_primitive":
                allowed = allowed_common | {
                    "kind",
                    "position",
                    "rotation",
                    "scale",
                    "properties",
                }
                unknown = set(operation) - allowed
                if unknown:
                    raise scene_schema.SceneSchemaError(
                        f"operation {index} has unsupported fields: {', '.join(sorted(unknown))}"
                    )
                result = scene_schema.create_primitive(
                    staged,
                    operation.get("kind", "point_light"),
                    reserved_ids=reserved_ids,
                    position=operation.get("position"),
                    rotation=operation.get("rotation"),
                    scale=operation.get("scale"),
                    properties=operation.get("properties"),
                )
                object_delta += 1
                created_ids.append(result["objectId"])
            elif name == "delete_object":
                allowed = allowed_common | {"object_id"}
                unknown = set(operation) - allowed
                if unknown:
                    raise scene_schema.SceneSchemaError(
                        f"operation {index} has unsupported fields: {', '.join(sorted(unknown))}"
                    )
                target_id = operation.get("object_id")
                result = scene_schema.delete_object(staged, target_id)
                object_delta -= 1
                deleted_ids.append(target_id)
            elif name == "attach_scenescript":
                return {
                    "project": _active_descriptor()["name"],
                    "edited": False,
                    "background_mode": True,
                    "status": EDITOR_REQUIRED,
                    "operation": "attach_scenescript",
                    "reason": "external SceneScript binding serialization is not confirmed",
                    "validation": core.validate_active_project(),
                    "diff": core.diff_active_project(),
                }
            else:
                raise scene_schema.SceneSchemaError(
                    f"operation {index} is not a typed supported scene operation"
                )
            semantic_changes.extend(result.get("changes", []))

        structural = scene_schema.validate_transaction_structure(
            before, staged, object_delta
        )
    except scene_schema.SceneSchemaError as exc:
        return _scene_schema_refusal(
            exc, operation="edit_scene_objects", main_file=main_file
        )

    if staged == before:
        return {
            "project": _active_descriptor()["name"],
            "edited": False,
            "background_mode": True,
            "status": "no_changes",
            "path": main_file,
            "expectedSha256": planned_sha256,
            "semanticDiff": [],
            "structuralValidation": structural,
            "validation": core.validate_active_project(),
            "diff": core.diff_active_project(),
        }

    content = json.dumps(staged, ensure_ascii=False, indent="\t") + "\n"
    try:
        committed = core.write_active_project_files(
            [
                {
                    "path": main_file,
                    "content": content,
                    "expected_sha256": planned_sha256,
                }
            ]
        )
    except RuntimeError as exc:
        if "race detected" in str(exc):
            return {
                "project": _active_descriptor()["name"],
                "edited": False,
                "background_mode": True,
                "status": PROJECT_CHANGED,
                "reason": str(exc),
                "path": main_file,
                "expectedSha256": planned_sha256,
                "validation": core.validate_active_project(),
                "diff": core.diff_active_project(),
            }
        raise

    if not committed.get("edited"):
        committed["background_mode"] = True
        committed["status"] = committed.get("reason", "not_committed")
        committed["semanticDiff"] = [_semantic_summary(item) for item in semantic_changes]
        committed["semanticChanges"] = semantic_changes
        committed["structuralValidation"] = structural
        return committed

    rollback_status: dict[str, Any] | None = None
    try:
        reread = core.read_active_project_file(main_file)
        persisted = json.loads(reread["content"])
        if persisted != staged:
            raise scene_schema.SceneSchemaError("post-write scene reread differs from staged document")
        scene_schema.validate_transaction_structure(before, persisted, object_delta)
    except Exception as exc:
        rollback_status = core.restore_active_project_backup(committed["backupId"])
        return {
            "project": _active_descriptor()["name"],
            "edited": False,
            "rolledBack": True,
            "background_mode": True,
            "status": "post_write_verification_failed",
            "reason": str(exc),
            "rollback": rollback_status,
            "validation": core.validate_active_project(),
            "diff": core.diff_active_project(),
        }

    committed["background_mode"] = True
    committed["status"] = "committed"
    committed["expectedSha256"] = planned_sha256
    committed["createdObjectIds"] = created_ids
    committed["deletedObjectIds"] = deleted_ids
    committed["semanticDiff"] = [_semantic_summary(item) for item in semantic_changes]
    committed["semanticChanges"] = semantic_changes
    committed["structuralValidation"] = structural
    committed["raceProtection"] = "sha256_planning_and_precommit_revalidation"
    committed["transaction"] = {
        "operationCount": len(operations),
        "backupCount": 1,
        "stagedBeforeWrite": True,
        "committedFiles": committed.get("changedPaths", []),
    }
    committed["editorSession"] = editor_workflow.invalidate_active_editor_session(
        "active project scene changed in background"
    )
    return committed


def set_object_transform(
    object_id: int,
    *,
    position: list[float] | None = None,
    rotation: list[float] | None = None,
    scale: list[float] | None = None,
    expected_sha256: str | None = None,
) -> dict[str, Any]:
    return edit_scene_objects(
        [
            {
                "op": "set_transform",
                "object_id": object_id,
                "position": position,
                "rotation": rotation,
                "scale": scale,
            }
        ],
        expected_sha256=expected_sha256,
    )


def set_object_property(
    object_id: int,
    property_name: str,
    value: Any,
    *,
    expected_sha256: str | None = None,
) -> dict[str, Any]:
    return edit_scene_objects(
        [
            {
                "op": "set_property",
                "object_id": object_id,
                "property": property_name,
                "value": value,
            }
        ],
        expected_sha256=expected_sha256,
    )


def create_background_primitive(
    kind: str = "point_light",
    *,
    position: list[float] | None = None,
    rotation: list[float] | None = None,
    scale: list[float] | None = None,
    properties: dict[str, Any] | None = None,
    expected_sha256: str | None = None,
) -> dict[str, Any]:
    return edit_scene_objects(
        [
            {
                "op": "create_primitive",
                "kind": kind,
                "position": position,
                "rotation": rotation,
                "scale": scale,
                "properties": properties,
            }
        ],
        expected_sha256=expected_sha256,
    )


def delete_scene_object(
    object_id: int, *, expected_sha256: str | None = None
) -> dict[str, Any]:
    return edit_scene_objects(
        [{"op": "delete_object", "object_id": object_id}],
        expected_sha256=expected_sha256,
    )


def attach_scenescript(
    object_id: int,
    source_path: str,
) -> dict[str, Any]:
    """Report the current fail-closed attachment boundary without using UI."""
    return {
        "project": _active_descriptor()["name"],
        "edited": False,
        "background_mode": True,
        "status": EDITOR_REQUIRED,
        "operation": "attach_scenescript",
        "objectId": object_id,
        "sourcePath": source_path,
        "reason": "SceneScript source authoring is supported, but attachment serialization is unconfirmed",
        "validation": core.validate_active_project(),
        "diff": core.diff_active_project(),
    }


def _backup_summary(backup: dict[str, Any]) -> dict[str, Any]:
    path = str(backup.get("backup") or "").rstrip("/\\")
    backup_id = path.replace("\\", "/").rsplit("/", 1)[-1] if path else None
    return {
        "id": backup_id,
        "fileCount": int(backup.get("fileCount") or 0),
    }


def _project_manifest_hash(project: str) -> str:
    snapshot, unsafe = core._snapshot_project(project)
    if unsafe:
        raise PermissionError(
            "project contains unsafe paths: " + ", ".join(sorted(unsafe))
        )
    payload = [
        [path, item["sha256"], item["size"], item.get("kind")]
        for path, item in sorted(snapshot.items())
    ]
    return hashlib.sha256(
        json.dumps(payload, separators=(",", ":"), ensure_ascii=True).encode("utf-8")
    ).hexdigest()


def _capability_fingerprint() -> str:
    metadata = evidence_registry.get_evidence_metadata()
    payload = {
        "registry": scene_schema.registry_report(),
        "evidenceCorpusHash": metadata.get("evidenceCorpusHash"),
        "wallpaperEngineVersion": metadata.get("wallpaperEngineVersion"),
        "backgroundMode": True,
    }
    return hashlib.sha256(
        json.dumps(payload, sort_keys=True, separators=(",", ":")).encode("utf-8")
    ).hexdigest()


def _ensure_goal_capability_knowledge() -> dict[str, Any]:
    metadata = evidence_registry.get_evidence_metadata()
    current_version = evidence_registry.detect_wallpaper_engine_version().get("version")
    default_root = core.DEFAULT_MYPROJECTS_ROOT.resolve()
    configured_root = core.myprojects_root().resolve()
    needs_refresh = (
        configured_root == default_root
        and (
            not metadata.get("evidenceCorpusHash")
            or metadata.get("wallpaperEngineVersion") != current_version
        )
    )
    if needs_refresh:
        refreshed = refresh_schema_evidence()
        return {
            "refreshed": True,
            "reason": "missing_or_changed_schema_evidence",
            "metadata": refreshed.get("metadata"),
        }
    return {
        "refreshed": False,
        "reason": (
            "current_evidence_available"
            if metadata.get("evidenceCorpusHash")
            else "isolated_project_root_uses_registry_without_global_corpus_refresh"
        ),
        "metadata": metadata,
    }


def _active_scene_document() -> tuple[str, dict[str, Any], str]:
    active = _active_descriptor()
    main_file = str(active.get("mainFile") or "").replace("\\", "/")
    if str(active.get("type") or "").casefold() != "scene" or not main_file:
        raise scene_schema.SceneSchemaError("active project is not a verified scene project")
    read = core.read_active_project_file(main_file)
    try:
        scene = json.loads(read["content"])
    except json.JSONDecodeError as exc:
        raise scene_schema.SceneSchemaError("active scene main file is invalid JSON") from exc
    if not isinstance(scene, dict):
        raise scene_schema.SceneSchemaError("active scene main file must be a JSON object")
    sha = hashlib.sha256(read["content"].encode("utf-8-sig")).hexdigest()
    # Hash the on-disk bytes because read_active_project_file strips a UTF-8 BOM.
    target = core._project_text_target(active["name"], main_file, must_exist=True)
    sha = hashlib.sha256(target.read_bytes()).hexdigest()
    return main_file, scene, sha


def _next_scenescript_path(stem: str = "mcp_subtle_animation") -> str:
    inventory = core.inspect_active_project().get("files", [])
    existing = {
        str(item.get("path") or "").replace("\\", "/").casefold()
        for item in inventory
    }
    candidate = f"scripts/{stem}.js"
    if candidate.casefold() not in existing:
        return candidate
    for index in range(2, 1000):
        candidate = f"scripts/{stem}_{index}.js"
        if candidate.casefold() not in existing:
            return candidate
    raise RuntimeError("could not allocate a collision-free SceneScript source path")


def _subtle_numeric_scenescript() -> str:
    return (
        "'use strict';\n\n"
        "const AMPLITUDE = 0.04;\n"
        "const SPEED = 0.8;\n\n"
        "export function update(value) {\n"
        "    const wave = Math.sin(engine.runtime * SPEED);\n"
        "    return value * (1.0 + AMPLITUDE * wave);\n"
        "}\n"
    )


def _operation(
    operation_id: str,
    name: str,
    capability: str,
    *,
    requested_change: str,
    mutating: bool,
    dependencies: list[str] | None = None,
    files: list[str] | None = None,
    reason: str | None = None,
    **extra: Any,
) -> dict[str, Any]:
    result = {
        "id": operation_id,
        "operation": name,
        "requestedChange": requested_change,
        "capability": capability,
        "mutating": mutating,
        "dependencies": list(dependencies or []),
        "filesExpectedToChange": list(files or []),
    }
    if reason:
        result["reason"] = reason
    result.update(extra)
    return result


def _point_light_creation_capability(scene: dict[str, Any]) -> tuple[str, str]:
    if scene.get("version") != 3:
        return (
            PLAN_UNSUPPORTED_SCHEMA,
            f"confirmed background Point Light creation requires scene version 3; "
            f"active scene is version {scene.get('version')!r}",
        )
    lpoint_schema = scene_schema.SCHEMA_REGISTRY.get(scene_schema.LPOINT_SCHEMA_ID)
    if not isinstance(lpoint_schema, dict) or lpoint_schema.get("status") != scene_schema.CONFIRMED_WRITABLE:
        return (
            PLAN_UNSUPPORTED_SCHEMA,
            "V3 Point Light registry schema is not currently CONFIRMED_WRITABLE",
        )
    objects = scene.get("objects")
    if not isinstance(objects, list):
        return PLAN_UNSUPPORTED_SCHEMA, "scene.objects is not a confirmed array"
    for index, obj in enumerate(objects):
        try:
            schema = scene_schema.validate_confirmed_object(scene, obj)
        except scene_schema.SceneSchemaError as exc:
            return (
                PLAN_UNSUPPORTED_SCHEMA,
                f"existing objects[{index}] is outside the confirmed writable creation context: {exc}",
            )
        if schema.get("status") != scene_schema.CONFIRMED_WRITABLE:
            return (
                PLAN_UNSUPPORTED_SCHEMA,
                f"existing objects[{index}] is not CONFIRMED_WRITABLE",
            )
    return PLAN_BACKGROUND_SUPPORTED, "V3 Point Light schema and creation context are confirmed"


def _classify_plan_operation(
    operation: dict[str, Any],
    *,
    scene: dict[str, Any] | None = None,
) -> tuple[str, str]:
    name = operation.get("operation")
    if name in {
        "inspect_project",
        "inspect_dependencies",
        "inspect_lighting",
        "inspect_cleanup_candidates",
        "inspect_camera",
        "inspect_script_performance",
    }:
        return PLAN_READ_ONLY, "read-only background inspection"
    if name == "set_project_title":
        return PLAN_BACKGROUND_SUPPORTED, "project.json title serialization is confirmed"
    if name == "set_web_property":
        try:
            web_wallpaper.prepare_template_setting_edits({operation["property"]: operation["value"]})
        except (ValueError, RuntimeError, OSError, PermissionError, KeyError) as exc:
            return PLAN_UNSUPPORTED_SCHEMA, str(exc)
        return PLAN_BACKGROUND_SUPPORTED, "setting is declared and validated by the active Web project"
    if name == "create_scenescript_source":
        if str(_active_descriptor().get("type") or "").casefold() != "scene":
            return PLAN_UNSUPPORTED_SCHEMA, "SceneScript source authoring requires a scene project"
        validation = validate_scenescript_source(str(operation.get("content") or ""))
        if validation["valid"]:
            return PLAN_BACKGROUND_SUPPORTED, "SceneScript source validates against lib.sceneScript.d.ts"
        return PLAN_UNSUPPORTED_SCHEMA, "; ".join(validation["errors"])
    if name == "attach_scenescript":
        return (
            PLAN_EDITOR_REQUIRED,
            "SceneScript property-binding serialization is not confirmed for background mutation",
        )
    if name == "set_scene_general":
        if scene is None:
            return PLAN_UNSUPPORTED_SCHEMA, "scene document is unavailable"
        general = scene.get("general")
        field = operation.get("field")
        value = operation.get("value")
        if not isinstance(general, dict) or field not in general:
            return PLAN_UNSUPPORTED_SCHEMA, f"scene.general.{field} does not exist"
        if type(general[field]) is not type(value):
            return PLAN_UNSUPPORTED_SCHEMA, f"scene.general.{field} type would change"
        return (
            PLAN_BACKGROUND_SUPPORTED,
            "existing scene.general field uses the confirmed saveSceneGeneralData path",
        )
    if name == "create_point_light":
        if scene is None:
            return PLAN_UNSUPPORTED_SCHEMA, "scene document is unavailable"
        return _point_light_creation_capability(scene)
    if name == "lighting_adjustment_requires_parameters":
        return (
            PLAN_UNSUPPORTED_SCHEMA,
            "lighting improvement is artistically ambiguous; no intensity/color/radius value was guessed",
        )
    if name == "camera_mutation":
        return (
            PLAN_UNSUPPORTED_SCHEMA,
            "camera mutation serialization is not confirmed for background authoring",
        )
    if name == "remove_unused_assets":
        return (
            PLAN_UNSUPPORTED_SCHEMA,
            "unknown asset/reference semantics prevent safe automatic deletion",
        )
    return PLAN_UNSUPPORTED_SCHEMA, "goal operation has no confirmed background implementation"


def _parse_title_goal(goal: str) -> str | None:
    match = re.search(
        r"(?i)\b(?:set|change|rename)\s+(?:the\s+)?(?:project\s+|wallpaper\s+)?title\s+(?:to\s+)?"
        r"[\"']?([^\"'\n,;]+?)[\"']?(?=\s+(?:and|then)\b|[.!?;]|$)",
        goal,
    )
    if not match:
        return None
    value = match.group(1).strip()
    return value or None


def _web_goal_properties(goal: str) -> list[tuple[str, Any]]:
    """Translate explicit settings only, using names and labels from project.json."""
    active = _active_descriptor()
    if str(active.get("type", "")).casefold() != "web":
        return []
    metadata = core._load_project_metadata(active["name"])[1]
    declared = metadata.get("general", {}).get("properties", {})
    if not isinstance(declared, dict):
        return []
    found: dict[str, Any] = {}
    for key, definition in declared.items():
        if not isinstance(definition, dict) or not isinstance(key, str):
            continue
        aliases = {key}
        label = definition.get("text")
        if isinstance(label, str) and label.strip():
            aliases.add(label.strip())
        for alias in aliases:
            escaped = re.escape(alias)
            assignments = list(re.finditer(
                rf"(?i)\b(?:set|change|adjust)\s+(?:the\s+)?{escaped}\s+to\s+"
                rf"(true|false|-?(?:\d+(?:\.\d*)?|\.\d+))(?=\s*(?:[.!?;,]|\band\b|$))", goal,
            ))
            # A recognized setting with an unparsed value must never be silently
            # skipped when the same goal contains other valid operations.
            for prefix in re.finditer(
                rf"(?i)\b(?:set|change|adjust)\s+(?:the\s+)?{escaped}\s+to\s+", goal
            ):
                if not any(item.start() == prefix.start() for item in assignments):
                    raise ValueError(f"unrecognized value for Web setting {key}")
            toggles = re.finditer(
                rf"(?i)\b(enable|disable|show|hide|turn\s+on|turn\s+off)\s+(?:the\s+)?{escaped}"
                rf"(?=\s*(?:[.!?;,]|\band\b|$))", goal,
            )
            values: list[Any] = []
            for assign in assignments:
                raw = assign.group(1).casefold()
                values.append(raw == "true" if raw in {"true", "false"} else
                              float(raw) if "." in raw else int(raw))
            for toggle in toggles:
                values.append(toggle.group(1).casefold() in {"enable", "show", "turn on"})
            for value in values:
                if key in found and found[key] != value:
                    raise ValueError(f"conflicting requested values for Web setting {key}")
                found[key] = value
    return list(found.items())


def _build_goal_operations(goal: str) -> tuple[list[str], list[dict[str, Any]]]:
    active = _active_descriptor()
    try:
        main_file, scene, _ = _active_scene_document()
        scene_available = True
    except (scene_schema.SceneSchemaError, ValueError, FileNotFoundError):
        main_file = str(active.get("mainFile") or "").replace("\\", "/")
        scene = {}
        scene_available = False
    operations: list[dict[str, Any]] = []
    requested: list[str] = []
    counter = 1

    def add(
        name: str,
        capability: str,
        requested_change: str,
        *,
        mutating: bool,
        dependencies: list[str] | None = None,
        files: list[str] | None = None,
        reason: str | None = None,
        **extra: Any,
    ) -> str:
        nonlocal counter
        operation_id = f"op{counter}"
        counter += 1
        operations.append(
            _operation(
                operation_id,
                name,
                capability,
                requested_change=requested_change,
                mutating=mutating,
                dependencies=dependencies,
                files=files,
                reason=reason,
                **extra,
            )
        )
        return operation_id

    inspect_id = add(
        "inspect_project",
        PLAN_READ_ONLY,
        "Inspect the complete selected project",
        mutating=False,
    )
    add(
        "inspect_dependencies",
        PLAN_READ_ONLY,
        "Inspect project-local dependency/reference candidates",
        mutating=False,
        dependencies=[inspect_id],
    )

    title = _parse_title_goal(goal)
    lowered = goal.casefold()
    if title is not None:
        # A wallpaper title is literal user content, not another edit request.
        lowered = lowered.replace(title.casefold(), "", 1)
    if str(active.get("type", "")).casefold() == "web":
        for key, value in _web_goal_properties(goal):
            requested.append(f"Set Web property {key} to {value}")
            probe = {"operation": "set_web_property", "property": key, "value": value}
            capability, reason = _classify_plan_operation(probe)
            if capability == PLAN_BACKGROUND_SUPPORTED:
                prepared = web_wallpaper.prepare_template_setting_edits({key: value})
                paths = prepared["changedPaths"]
                changed = bool(prepared["changes"])
            else:
                paths, changed = [], False
            add("set_web_property", capability, f"Set Web property {key} to {value}",
                mutating=True, dependencies=[inspect_id], files=paths, reason=reason,
                property=key, value=value, expectedChange=changed,
                imageSettingsSync="image-settings.js" in paths)
    if title is not None:
        current_title = core.inspect_active_project().get("metadata", {}).get("title")
        title_changes = current_title != title
        requested.append(f"Set project title to {title}")
        add(
            "set_project_title",
            PLAN_BACKGROUND_SUPPORTED,
            f"Set project title to {title}",
            mutating=True,
            dependencies=[inspect_id],
            files=["project.json"] if title_changes else [],
            title=title,
            expectedChange=title_changes,
        )
    elif re.search(r"(?i)\b(?:rename|change)\s+(?:the\s+)?(?:project|wallpaper)\b", goal):
        requested.append("Rename the project")
        add(
            "rename_project_requires_title",
            PLAN_UNSUPPORTED_SCHEMA,
            "Rename the project",
            mutating=True,
            dependencies=[inspect_id],
            reason="No target title was supplied; V0.13 does not invent project names.",
            expectedChange=False,
        )

    bloom_value: bool | None = None
    if re.search(r"\b(?:enable|turn\s+on)\s+bloom\b", lowered):
        bloom_value = True
    elif re.search(r"\b(?:disable|turn\s+off)\s+bloom\b", lowered):
        bloom_value = False
    if bloom_value is not None:
        requested.append(("Enable" if bloom_value else "Disable") + " bloom")
        probe = {
            "operation": "set_scene_general",
            "field": "bloom",
            "value": bloom_value,
        }
        capability, reason = (
            _classify_plan_operation(probe, scene=scene)
            if scene_available
            else (PLAN_UNSUPPORTED_SCHEMA, "active project has no verified scene.general data")
        )
        existing_bloom = (
            scene.get("general", {}).get("bloom")
            if isinstance(scene.get("general"), dict)
            else None
        )
        bloom_changes = capability == PLAN_BACKGROUND_SUPPORTED and existing_bloom != bloom_value
        add(
            "set_scene_general",
            capability,
            ("Enable" if bloom_value else "Disable") + " bloom",
            mutating=True,
            dependencies=[inspect_id],
            files=[main_file] if bloom_changes else [],
            reason=reason,
            field="bloom",
            value=bloom_value,
            expectedChange=bloom_changes,
        )

    explicit_point_light = bool(
        re.search(r"\b(?:add|create|insert)\b[^.!?]{0,60}\bpoint\s+light\b", lowered)
    )
    point_light_id: str | None = None
    if explicit_point_light:
        requested.append("Create one Point Light")
        capability, reason = (
            _point_light_creation_capability(scene)
            if scene_available
            else (PLAN_UNSUPPORTED_SCHEMA, "active project is not a verified scene project")
        )
        point_light_id = add(
            "create_point_light",
            capability,
            "Create one Point Light",
            mutating=True,
            dependencies=[inspect_id],
            files=[main_file] if capability == PLAN_BACKGROUND_SUPPORTED else [],
            reason=reason,
            requiredSchema=scene_schema.LPOINT_SCHEMA_ID,
        )
    elif "lighting" in lowered or "light" in lowered:
        requested.append("Improve wallpaper lighting")
        lighting_inspect = add(
            "inspect_lighting",
            PLAN_READ_ONLY if scene_available else PLAN_UNSUPPORTED_SCHEMA,
            "Inspect current lighting serialization",
            mutating=False,
            dependencies=[inspect_id],
            reason=None if scene_available else "active project is not a verified scene project",
        )
        add(
            "lighting_adjustment_requires_parameters",
            PLAN_UNSUPPORTED_SCHEMA,
            "Improve wallpaper lighting",
            mutating=True,
            dependencies=[lighting_inspect],
            reason=(
                "No numeric/color lighting target was supplied; V0.12 refuses to invent "
                "artistic values."
            ),
        )

    source_only_scenescript = bool(
        re.search(r"\b(?:create|write|author|make)\b[^.!?]{0,80}\bscenescript\s+source\b", lowered)
    )
    wants_animation = bool(
        re.search(r"\b(?:animate|animated|animation|pulse|pulsat|flicker|breath)", lowered)
        or ("subtle" in lowered and ("effect" in lowered or "movement" in lowered))
        or ("ambient" in lowered and "movement" in lowered)
    )
    if (wants_animation or source_only_scenescript) and str(active.get("type", "")).casefold() == "scene":
        requested.append("Prepare a subtle animated SceneScript effect")
        script_path = _next_scenescript_path()
        script_source = _subtle_numeric_scenescript()
        script_validation = validate_scenescript_source(script_source)
        script_capability = (
            PLAN_BACKGROUND_SUPPORTED
            if script_validation["valid"]
            else PLAN_UNSUPPORTED_SCHEMA
        )
        script_id = add(
            "create_scenescript_source",
            script_capability,
            "Prepare a subtle numeric SceneScript animation source",
            mutating=True,
            dependencies=[inspect_id],
            files=[script_path] if script_capability == PLAN_BACKGROUND_SUPPORTED else [],
            reason=(
                "Validated against official lib.sceneScript.d.ts"
                if script_validation["valid"]
                else "; ".join(script_validation["errors"])
            ),
            path=script_path,
            content=script_source,
            sceneScriptValidation=script_validation,
            expectedChange=script_capability == PLAN_BACKGROUND_SUPPORTED,
        )
        if not source_only_scenescript:
            attach_dependencies = [script_id]
            if point_light_id is not None:
                attach_dependencies.append(point_light_id)
            add(
                "attach_scenescript",
                PLAN_EDITOR_REQUIRED,
                "Attach the prepared SceneScript to the intended animated property",
                mutating=True,
                dependencies=attach_dependencies,
                reason="SceneScript property binding remains editor-required",
                sourcePath=script_path,
                propertyHint="intensity" if explicit_point_light else "numeric property selected by user",
                expectedChange=False,
            )

    if "performance" in lowered:
        requested.append("Inspect and improve performance without changing appearance")
        perf_id = add(
            "inspect_script_performance",
            PLAN_READ_ONLY,
            "Inspect SceneScript API/per-frame performance risks",
            mutating=False,
            dependencies=[inspect_id],
            expectedChange=False,
        )
        add(
            "performance_improvement_requires_confirmed_edit",
            PLAN_UNSUPPORTED_SCHEMA,
            "Improve performance without changing appearance",
            mutating=True,
            dependencies=[perf_id],
            reason=(
                "V0.13 will report concrete script risks but will not rewrite behavior "
                "unless an appearance-preserving transformation is directly confirmed."
            ),
            expectedChange=False,
        )

    if re.search(r"\b(?:cleanup|clean\s+up|remove\s+unused|delete\s+unused)\b", lowered):
        requested.append("Clean up unused project content")
        audit_id = add(
            "inspect_cleanup_candidates",
            PLAN_READ_ONLY,
            "Inspect cleanup candidates and references",
            mutating=False,
            dependencies=[inspect_id],
        )
        if "remove" in lowered or "delete" in lowered or "cleanup" in lowered or "clean up" in lowered:
            add(
                "remove_unused_assets",
                PLAN_UNSUPPORTED_SCHEMA,
                "Remove unused project assets",
                mutating=True,
                dependencies=[audit_id],
                reason="Unknown asset reference semantics are not guessed",
            )

    if "camera" in lowered:
        requested.append("Change camera settings")
        camera_id = add(
            "inspect_camera",
            PLAN_READ_ONLY,
            "Inspect current camera serialization",
            mutating=False,
            dependencies=[inspect_id],
        )
        if re.search(r"\b(?:set|change|move|adjust|modify)\b[^.!?]{0,80}\bcamera\b", lowered):
            add(
                "camera_mutation",
                PLAN_UNSUPPORTED_SCHEMA,
                "Change camera settings",
                mutating=True,
                dependencies=[camera_id],
                reason="Camera write serialization has not passed the background-write evidence policy",
            )

    meaningful = [op for op in operations if op["operation"] not in {"inspect_project", "inspect_dependencies"}]
    if not meaningful:
        requested.append(goal.strip())
        add(
            "unsupported_goal",
            PLAN_UNSUPPORTED_SCHEMA,
            goal.strip(),
            mutating=True,
            dependencies=[inspect_id],
            reason="No confirmed deterministic background operation maps to this goal",
        )
    return requested, operations


def _project_snapshot_with_text(project: str) -> dict[str, Any]:
    snapshot, unsafe = core._snapshot_project(project)
    if unsafe:
        raise PermissionError("project contains unsafe paths: " + ", ".join(sorted(unsafe)))
    text: dict[str, str] = {}
    for path, item in snapshot.items():
        if item.get("kind") != "text":
            continue
        target = core._project_text_target(project, path, must_exist=True)
        if target.stat().st_size > core.MAX_TEXT_READ_BYTES:
            continue
        try:
            text[path] = target.read_text(encoding="utf-8-sig")
        except (OSError, UnicodeError):
            continue
    return {"files": snapshot, "text": text}


def _protected_hashes(snapshot: dict[str, Any]) -> dict[str, str]:
    return {
        path: str(item.get("sha256"))
        for path, item in snapshot.get("files", {}).items()
        if item.get("kind") != "text"
    }


def _changed_paths_between(
    before: dict[str, Any],
    after: dict[str, Any],
) -> list[str]:
    before_files = before.get("files", {})
    after_files = after.get("files", {})
    paths = set(before_files) | set(after_files)
    changed: list[str] = []
    for path in sorted(paths):
        left = before_files.get(path)
        right = after_files.get(path)
        if left is None or right is None or left.get("sha256") != right.get("sha256"):
            changed.append(path)
    return changed


def _semantic_changes_between(
    before: dict[str, Any],
    after: dict[str, Any],
    changed_paths: list[str],
) -> list[dict[str, Any]]:
    result: list[dict[str, Any]] = []
    before_text = before.get("text", {})
    after_text = after.get("text", {})
    for path in changed_paths:
        left = before_text.get(path)
        right = after_text.get(path)
        suffix = Path(path).suffix.casefold()
        if left is None and right is not None:
            result.append({"file": path, "path": "$file", "kind": "added"})
            continue
        if left is not None and right is None:
            result.append({"file": path, "path": "$file", "kind": "removed"})
            continue
        if left is None or right is None:
            result.append({"file": path, "path": "$file", "kind": "binary_or_unreadable"})
            continue
        if suffix == ".json":
            try:
                left_json = json.loads(left)
                right_json = json.loads(right)
            except json.JSONDecodeError:
                result.append({"file": path, "path": "$file", "kind": "text_modified"})
                continue
            for change in _json_changes(left_json, right_json):
                result.append(
                    {
                        "file": path,
                        "path": _format_json_path(change["path"]),
                        "kind": change["kind"],
                    }
                )
        else:
            result.append({"file": path, "path": "$file", "kind": "text_modified"})
    return result


def _semantic_signature(items: list[dict[str, Any]]) -> list[tuple[str, str, str]]:
    return sorted(
        (
            str(item.get("file") or ""),
            str(item.get("path") or ""),
            str(item.get("kind") or ""),
        )
        for item in items
    )


def _inspect_existing_scripts(goal: str) -> dict[str, Any]:
    inventory = core.inspect_active_project().get("files", [])
    goal_terms = {
        term
        for term in re.findall(r"[a-zA-Z][a-zA-Z0-9_]{3,}", goal.casefold())
        if term not in {"create", "source", "script", "project", "wallpaper", "with", "without"}
    }
    scripts: list[dict[str, Any]] = []
    for item in inventory:
        path = str(item.get("path") or "")
        if Path(path).suffix.casefold() not in SCENESCRIPT_EXTENSIONS:
            continue
        try:
            read = core.read_active_project_file(path)
        except (OSError, ValueError, PermissionError):
            continue
        source = read["content"]
        validation = validate_scenescript_source(source)
        source_terms = set(re.findall(r"[a-zA-Z][a-zA-Z0-9_]{3,}", source.casefold()))
        overlap = sorted(goal_terms & source_terms)
        exports = sorted(
            set(re.findall(r"\bexport\s+function\s+([A-Za-z_]\w*)\s*\(", source))
        )
        scripts.append(
            {
                "path": path,
                "exports": exports,
                "apiValid": validation["valid"],
                "performanceWarnings": validation["warnings"],
                "apiErrors": validation["errors"],
                "similarityTerms": overlap,
                "similarityScore": len(overlap),
            }
        )
    scripts.sort(key=lambda item: (-item["similarityScore"], item["path"]))
    return {
        "scriptCount": len(scripts),
        "scripts": scripts,
        "similarBehaviorCandidates": [
            item for item in scripts if item["similarityScore"] > 0
        ][:8],
        "performanceRiskScripts": [
            item
            for item in scripts
            if item["performanceWarnings"] or item["apiErrors"]
        ],
    }


def _expected_semantic_diff(
    operations: list[dict[str, Any]],
    *,
    main_file: str,
) -> list[dict[str, Any]]:
    expected: list[dict[str, Any]] = []
    for operation in operations:
        if operation.get("capability") != PLAN_BACKGROUND_SUPPORTED:
            continue
        if operation.get("expectedChange") is False:
            continue
        name = operation.get("operation")
        if name == "set_project_title":
            expected.append({"file": "project.json", "path": "$.title", "kind": "leaf"})
        elif name == "set_web_property":
            expected.append({"file": "project.json", "path":
                             f"$.general.properties.{operation['property']}.value", "kind": "leaf"})
            if operation.get("imageSettingsSync") and not any(
                item["file"] == "image-settings.js" for item in expected
            ):
                expected.append({"file": "image-settings.js", "path": "$file", "kind": "text_modified"})
        elif name == "set_scene_general":
            expected.append(
                {
                    "file": main_file,
                    "path": f"$.general.{operation.get('field')}",
                    "kind": "leaf",
                }
            )
        elif name == "create_point_light":
            expected.append({"file": main_file, "path": "$.objects", "kind": "structure"})
        elif name == "create_scenescript_source":
            expected.append({"file": operation["path"], "path": "$file", "kind": "added"})
    return expected


def _classify_plan_risk(
    operations: list[dict[str, Any]],
    impact: dict[str, Any],
) -> dict[str, Any]:
    reasons: list[str] = []
    level = RISK_LOW
    supported_mutations = [
        op
        for op in operations
        if op.get("mutating") and op.get("capability") == PLAN_BACKGROUND_SUPPORTED
    ]
    if any(op.get("operation") in {"remove_unused_assets"} for op in operations):
        return {
            "level": RISK_HIGH,
            "reasons": ["plan includes deletion/cleanup with unresolved reference semantics"],
            "autoApplyAllowed": False,
        }
    if any(
        op.get("operation") in {"create_point_light", "camera_mutation"}
        and op.get("capability") == PLAN_BACKGROUND_SUPPORTED
        for op in operations
    ):
        level = RISK_MEDIUM
        reasons.append("plan changes scene serialization beyond scalar general settings")
    if len(impact.get("filesAffected", [])) > 3:
        level = RISK_MEDIUM
        reasons.append("plan affects more than three project files")
    if impact.get("protectedFilesAffected"):
        level = RISK_HIGH
        reasons.append("plan would affect protected/non-text files")
    if impact.get("existingSimilarScripts") and any(
        op.get("operation") == "create_scenescript_source" for op in supported_mutations
    ):
        if level == RISK_LOW:
            level = RISK_MEDIUM
        reasons.append("existing scripts may already implement similar behavior")
    if any(op.get("capability") in {PLAN_EDITOR_REQUIRED, PLAN_UNSUPPORTED_SCHEMA} for op in operations):
        if level == RISK_LOW:
            level = RISK_MEDIUM
        reasons.append("goal contains unsupported or editor-required portions")
    if not reasons:
        reasons.append("changes are confined to confirmed low-impact background serialization")
    return {
        "level": level,
        "reasons": reasons,
        "autoApplyAllowed": level != RISK_HIGH,
    }


def _post_apply_scenescript_verification(
    plan: dict[str, Any],
    after: dict[str, Any],
) -> dict[str, Any]:
    planned_scripts = {
        op["path"]: op.get("sceneScriptValidation", {})
        for op in plan["plannedOperations"]
        if op.get("operation") == "create_scenescript_source"
        and op.get("capability") == PLAN_BACKGROUND_SUPPORTED
    }
    results: list[dict[str, Any]] = []
    for path, planned_validation in planned_scripts.items():
        source = after.get("text", {}).get(path)
        if source is None:
            results.append({"path": path, "valid": False, "reason": "planned script is missing"})
            continue
        current = validate_scenescript_source(source)
        no_new_warnings = set(current["warnings"]).issubset(
            set(planned_validation.get("warnings", []))
        )
        results.append(
            {
                "path": path,
                "valid": current["valid"] and no_new_warnings,
                "apiValid": current["valid"],
                "performanceWarnings": current["warnings"],
                "noNewPerformanceWarnings": no_new_warnings,
            }
        )
    return {
        "checked": bool(planned_scripts),
        "valid": all(item["valid"] for item in results),
        "scripts": results,
    }


def _store_plan(plan: dict[str, Any]) -> None:
    with _PLAN_LOCK:
        _PLANS[plan["planId"]] = copy.deepcopy(plan)
        while len(_PLANS) > MAX_STORED_PLANS:
            oldest = next(iter(_PLANS))
            del _PLANS[oldest]


def plan_project_changes(goal: str) -> dict[str, Any]:
    """Build a goal-derived, capability-classified plan for the active project."""
    if not isinstance(goal, str) or not goal.strip():
        raise ValueError("goal must be non-empty text")
    active = _active_descriptor()
    inspection = core.inspect_active_project()
    validation = core.validate_active_project()
    knowledge = _ensure_goal_capability_knowledge()
    requested, operations = _build_goal_operations(goal.strip())
    verification_baseline = _project_snapshot_with_text(active["name"])
    dependency_analysis = inspect_project_dependencies()
    script_analysis = _inspect_existing_scripts(goal)
    blockers = [
        {
            "operationId": op["id"],
            "operation": op["operation"],
            "capability": op["capability"],
            "reason": op.get("reason"),
        }
        for op in operations
        if op["capability"] in {PLAN_EDITOR_REQUIRED, PLAN_UNSUPPORTED_SCHEMA}
    ]
    expected_files = sorted(
        {
            path
            for op in operations
            if op["capability"] == PLAN_BACKGROUND_SUPPORTED
            for path in op.get("filesExpectedToChange", [])
        }
    )
    main_file = str(active.get("mainFile") or "").replace("\\", "/")
    expected_semantic_diff = _expected_semantic_diff(
        operations,
        main_file=main_file,
    )
    systems_affected: set[str] = set()
    for operation in operations:
        name = operation.get("operation")
        if name == "set_project_title":
            systems_affected.add("project_metadata")
        elif name == "set_web_property":
            systems_affected.add("web_user_properties")
        elif name == "set_scene_general":
            systems_affected.add("scene_general_settings")
        elif name in {"create_point_light", "inspect_lighting"}:
            systems_affected.add("scene_lighting")
        elif name in {"create_scenescript_source", "attach_scenescript", "inspect_script_performance"}:
            systems_affected.add("scenescript")
        elif name in {"inspect_dependencies", "inspect_cleanup_candidates", "remove_unused_assets"}:
            systems_affected.add("dependencies_assets")
        elif name in {"inspect_camera", "camera_mutation"}:
            systems_affected.add("camera")
    protected_affected = [
        path
        for path in expected_files
        if verification_baseline["files"].get(path, {}).get("kind") != "text"
        and path in verification_baseline["files"]
    ]
    impact = {
        "filesAffected": expected_files,
        "systemsAffected": sorted(systems_affected),
        "existingSimilarScripts": script_analysis["similarBehaviorCandidates"],
        "existingScriptAnalysis": script_analysis,
        "referencesDependencies": dependency_analysis,
        "performanceRisks": script_analysis["performanceRiskScripts"],
        "unsupportedEditorRequiredPortions": blockers,
        "expectedSemanticDiff": expected_semantic_diff,
        "protectedFilesAffected": protected_affected,
    }
    risk = _classify_plan_risk(operations, impact)
    plan_id = uuid.uuid4().hex
    plan = {
        "planId": plan_id,
        "project": active["name"],
        "goal": goal.strip(),
        "requestedChanges": requested,
        "resolvedProjectTargets": {
            "project": active["name"],
            "type": active.get("type"),
            "mainFile": active.get("mainFile"),
            "sceneVersion": (
                inspection.get("sceneInspection", {}).get("scene", {}).get("version")
                if inspection.get("sceneInspection", {}).get("status") == "supported"
                else None
            ),
        },
        "plannedOperations": operations,
        "dependencies": [
            {"operationId": op["id"], "dependsOn": op["dependencies"]}
            for op in operations
            if op["dependencies"]
        ],
        "blockers": blockers,
        "impactAnalysis": impact,
        "risk": risk,
        "filesExpectedToChange": expected_files,
        "expectedSemanticDiff": expected_semantic_diff,
        "canRun100PercentBackground": not blockers and risk["level"] != RISK_HIGH,
        "projectShaBaseline": _project_manifest_hash(active["name"]),
        "capabilityFingerprint": _capability_fingerprint(),
        "capabilityKnowledge": knowledge,
        "validationAtPlan": validation,
        "background_mode": True,
        "automaticEditorFallback": False,
        "createdAt": time.time(),
        "_verificationBaseline": verification_baseline,
        "_protectedFileHashes": _protected_hashes(verification_baseline),
    }
    _store_plan(plan)
    public_plan = copy.deepcopy(plan)
    public_plan.pop("_verificationBaseline", None)
    public_plan.pop("_protectedFileHashes", None)
    return public_plan


def _read_only_plan_result(operation: dict[str, Any]) -> dict[str, Any]:
    name = operation["operation"]
    if name == "inspect_project":
        output = core.inspect_active_project()
    elif name in {"inspect_dependencies", "inspect_cleanup_candidates"}:
        output = inspect_project_dependencies()
    elif name == "inspect_lighting":
        active = _active_descriptor()
        main_file, scene, _ = _active_scene_document()
        lights: list[dict[str, Any]] = []
        for index, obj in enumerate(scene.get("objects", []) if isinstance(scene.get("objects"), list) else []):
            if not isinstance(obj, dict) or "light" not in obj:
                continue
            schema = scene_schema.identify_object_schema(scene, obj)
            lights.append(
                {
                    "index": index,
                    "id": obj.get("id"),
                    "light": obj.get("light"),
                    "schemaId": schema.get("schemaId") if schema else None,
                    "schemaStatus": schema.get("status") if schema else scene_schema.UNKNOWN,
                }
            )
        output = {"project": active["name"], "sceneFile": main_file, "lights": lights}
    elif name == "inspect_camera":
        output = core.inspect_camera(_active_descriptor()["name"])
    elif name == "inspect_script_performance":
        output = _inspect_existing_scripts("performance")
    else:
        output = {"status": "no_read_only_handler"}
    return {
        "operationId": operation["id"],
        "operation": name,
        "capability": PLAN_READ_ONLY,
        "executed": True,
        "changed": False,
        "output": output,
    }


def apply_project_plan(plan_id: str) -> dict[str, Any]:
    """Apply a stored plan if its project baseline and capabilities are still current."""
    if not isinstance(plan_id, str) or not plan_id.strip():
        raise ValueError("plan_id must be non-empty")
    with _PLAN_LOCK:
        stored = copy.deepcopy(_PLANS.get(plan_id))
    if stored is None:
        raise KeyError(f"unknown or expired plan_id: {plan_id}")
    active = _active_descriptor()
    if active["name"] != stored["project"]:
        return {
            "planId": plan_id,
            "project": stored["project"],
            "overall": RESULT_BLOCKED,
            "status": PROJECT_CHANGED,
            "reason": f"active project changed to {active['name']}",
            "background_mode": True,
            "changed": False,
        }
    current_manifest = _project_manifest_hash(active["name"])
    if current_manifest != stored["projectShaBaseline"]:
        return {
            "planId": plan_id,
            "project": active["name"],
            "overall": RESULT_BLOCKED,
            "status": PROJECT_CHANGED,
            "reason": "project SHA baseline is stale",
            "plannedProjectSha": stored["projectShaBaseline"],
            "currentProjectSha": current_manifest,
            "background_mode": True,
            "changed": False,
        }

    risk = stored.get("risk", {})
    if risk.get("level") == RISK_HIGH:
        _warn_throttled(
            f"high_risk_plan:{active['name']}:{plan_id}",
            "module=application function=apply_project_plan object=%s state=plan_rejected "
            "failed_condition=risk_HIGH final_decision=BLOCKED fail_reason=high_risk_auto_apply_disabled "
            "check_next=review_plan_and_reduce_risk"
            % active["name"],
        )
        return {
            "planId": plan_id,
            "project": active["name"],
            "goal": stored["goal"],
            "overall": RESULT_BLOCKED,
            "status": "high_risk_plan",
            "reason": "HIGH-risk plans are never auto-applied",
            "risk": risk,
            "background_mode": True,
            "automaticEditorFallback": False,
            "changed": False,
            "actuallyChangedFiles": [],
            "operationResults": [],
            "backup": None,
            "transaction": {"backupCount": 0, "changedPaths": []},
            "validation": core.validate_active_project(),
            "semanticDiff": semantic_project_diff(),
        }

    try:
        main_file, scene, scene_sha = _active_scene_document()
        scene_available = True
    except (scene_schema.SceneSchemaError, ValueError, FileNotFoundError):
        main_file, scene, scene_sha = "", {}, ""
        scene_available = False
    rechecked: list[dict[str, Any]] = []
    capability_changes: list[dict[str, Any]] = []
    for operation in stored["plannedOperations"]:
        capability, reason = _classify_plan_operation(
            operation, scene=scene if scene_available else None
        )
        rechecked.append(
            {
                "operationId": operation["id"],
                "plannedCapability": operation["capability"],
                "currentCapability": capability,
                "reason": reason,
            }
        )
        if capability != operation["capability"]:
            capability_changes.append(rechecked[-1])
    current_capability_fingerprint = _capability_fingerprint()
    if capability_changes:
        return {
            "planId": plan_id,
            "project": active["name"],
            "overall": RESULT_BLOCKED,
            "status": "capability_changed",
            "reason": "one or more operation capabilities changed after planning",
            "capabilityChanges": capability_changes,
            "plannedCapabilityFingerprint": stored["capabilityFingerprint"],
            "currentCapabilityFingerprint": current_capability_fingerprint,
            "background_mode": True,
            "changed": False,
        }

    operation_by_id = {op["id"]: op for op in stored["plannedOperations"]}
    completed_ids: set[str] = set()
    operation_results: list[dict[str, Any]] = []
    file_edits: dict[str, dict[str, Any]] = {}
    staged_scene = copy.deepcopy(scene)
    scene_changed = False
    staged_project: dict[str, Any] | None = None
    project_sha: str | None = None
    web_settings: dict[str, Any] = {}
    reserved_ids = set(scene_schema._all_integer_id_values(staged_scene))

    def require_dependencies(operation: dict[str, Any]) -> None:
        missing = [dep for dep in operation["dependencies"] if dep not in completed_ids]
        if missing:
            raise RuntimeError(
                f"plan dependency order failed for {operation['id']}: {', '.join(missing)}"
            )

    try:
        for operation in stored["plannedOperations"]:
            require_dependencies(operation)
            capability = operation["capability"]
            if capability == PLAN_READ_ONLY:
                result = _read_only_plan_result(operation)
                operation_results.append(result)
                completed_ids.add(operation["id"])
                continue
            if capability in {PLAN_EDITOR_REQUIRED, PLAN_UNSUPPORTED_SCHEMA}:
                operation_results.append(
                    {
                        "operationId": operation["id"],
                        "operation": operation["operation"],
                        "capability": capability,
                        "executed": False,
                        "changed": False,
                        "reason": operation.get("reason"),
                    }
                )
                # A blocker is deliberately considered complete for dependency
                # accounting so dependent unsupported/editor steps are still reported.
                completed_ids.add(operation["id"])
                continue

            name = operation["operation"]
            if name == "set_project_title":
                if operation.get("expectedChange") is False:
                    operation_results.append(
                        {
                            "operationId": operation["id"],
                            "operation": name,
                            "capability": capability,
                            "executed": True,
                            "changed": False,
                            "prepared": {"reason": "already_at_requested_value"},
                        }
                    )
                    completed_ids.add(operation["id"])
                    continue
                if staged_project is None:
                    read = core.read_active_project_file("project.json")
                    staged_project = json.loads(read["content"])
                    target = core._project_text_target(active["name"], "project.json", must_exist=True)
                    project_sha = hashlib.sha256(target.read_bytes()).hexdigest()
                before = staged_project.get("title")
                staged_project["title"] = operation["title"]
                operation_results.append(
                    {
                        "operationId": operation["id"],
                        "operation": name,
                        "capability": capability,
                        "executed": True,
                        "changed": before != operation["title"],
                        "prepared": {"before": before, "after": operation["title"]},
                    }
                )
            elif name == "set_web_property":
                if operation.get("expectedChange") is False:
                    operation_results.append({"operationId": operation["id"], "operation": name,
                                              "capability": capability, "executed": True, "changed": False})
                    completed_ids.add(operation["id"])
                    continue
                if staged_project is None:
                    read = core.read_active_project_file("project.json")
                    staged_project = json.loads(read["content"])
                    target = core._project_text_target(active["name"], "project.json", must_exist=True)
                    project_sha = hashlib.sha256(target.read_bytes()).hexdigest()
                item = staged_project["general"]["properties"][operation["property"]]
                before = copy.deepcopy(item["value"])
                item["value"] = operation["value"]
                web_settings[operation["property"]] = operation["value"]
                operation_results.append({"operationId": operation["id"], "operation": name,
                                          "capability": capability, "executed": True,
                                          "changed": before != operation["value"],
                                          "prepared": {"before": before, "after": operation["value"]}})
            elif name == "set_scene_general":
                if operation.get("expectedChange") is False:
                    operation_results.append(
                        {
                            "operationId": operation["id"],
                            "operation": name,
                            "capability": capability,
                            "executed": True,
                            "changed": False,
                            "prepared": {"reason": "already_at_requested_value"},
                        }
                    )
                    completed_ids.add(operation["id"])
                    continue
                general = staged_scene.get("general")
                if not isinstance(general, dict):
                    raise scene_schema.SceneSchemaError("scene.general is not an object")
                before = copy.deepcopy(general[operation["field"]])
                general[operation["field"]] = copy.deepcopy(operation["value"])
                scene_changed = scene_changed or before != operation["value"]
                operation_results.append(
                    {
                        "operationId": operation["id"],
                        "operation": name,
                        "capability": capability,
                        "executed": True,
                        "changed": before != operation["value"],
                        "prepared": {"before": before, "after": operation["value"]},
                    }
                )
            elif name == "create_point_light":
                created = scene_schema.create_primitive(
                    staged_scene,
                    "point_light",
                    reserved_ids=reserved_ids,
                )
                scene_changed = True
                operation_results.append(
                    {
                        "operationId": operation["id"],
                        "operation": name,
                        "capability": capability,
                        "executed": True,
                        "changed": True,
                        "prepared": {
                            "objectId": created["objectId"],
                            "schemaId": created["schemaId"],
                        },
                    }
                )
            elif name == "create_scenescript_source":
                validation = validate_scenescript_source(operation["content"])
                if not validation["valid"]:
                    raise scene_schema.SceneSchemaError(
                        "SceneScript validation changed before apply: "
                        + "; ".join(validation["errors"])
                    )
                path = operation["path"]
                target = core._project_text_target(active["name"], path, must_exist=False)
                if target.exists():
                    raise RuntimeError(f"planned SceneScript path appeared before apply: {path}")
                file_edits[path] = {"path": path, "content": operation["content"]}
                operation_results.append(
                    {
                        "operationId": operation["id"],
                        "operation": name,
                        "capability": capability,
                        "executed": True,
                        "changed": True,
                        "prepared": {
                            "path": path,
                            "sceneScriptValidation": validation,
                            "active": False,
                        },
                    }
                )
            else:
                raise RuntimeError(f"unsupported executable plan operation: {name}")
            completed_ids.add(operation["id"])
    except Exception as exc:
        return {
            "planId": plan_id,
            "project": active["name"],
            "overall": RESULT_BLOCKED,
            "status": "staging_failed",
            "reason": str(exc),
            "operationResults": operation_results,
            "background_mode": True,
            "changed": False,
            "backup": None,
            "validation": core.validate_active_project(),
            "semanticDiff": semantic_project_diff(),
        }

    if web_settings:
        synchronized = web_wallpaper.prepare_template_setting_edits(web_settings)
        for prepared_edit in synchronized["edits"]:
            if prepared_edit["path"] == "image-settings.js":
                file_edits["image-settings.js"] = prepared_edit
    if staged_project is not None:
        file_edits["project.json"] = {
            "path": "project.json",
            "content": json.dumps(staged_project, ensure_ascii=False, indent=2) + "\n",
            "expected_sha256": project_sha,
        }
    if scene_changed:
        file_edits[main_file] = {
            "path": main_file,
            "content": json.dumps(staged_scene, ensure_ascii=False, indent="\t") + "\n",
            "expected_sha256": scene_sha,
        }

    transaction: dict[str, Any] | None = None
    if file_edits:
        try:
            transaction = core.write_active_project_files(list(file_edits.values()))
        except RuntimeError as exc:
            return {
                "planId": plan_id,
                "project": active["name"],
                "overall": RESULT_BLOCKED,
                "status": PROJECT_CHANGED if "race detected" in str(exc) else "transaction_failed",
                "reason": str(exc),
                "operationResults": operation_results,
                "background_mode": True,
                "changed": False,
                "backup": None,
                "validation": core.validate_active_project(),
                "semanticDiff": semantic_project_diff(),
            }
        if transaction.get("rolledBack"):
            return {
                "planId": plan_id,
                "project": active["name"],
                "overall": RESULT_BLOCKED,
                "status": transaction.get("reason", "transaction_rolled_back"),
                "reason": transaction.get("error") or transaction.get("reason"),
                "operationResults": operation_results,
                "background_mode": True,
                "changed": False,
                "backup": {"id": transaction.get("backupId")},
                "rollback": transaction.get("rollback"),
                "validation": transaction.get("validation"),
                "semanticDiff": semantic_project_diff(),
            }
        if transaction.get("edited"):
            editor_workflow.invalidate_active_editor_session(
                "goal-driven background plan changed active project files"
            )

    after_snapshot = _project_snapshot_with_text(active["name"])
    actual_changed_paths = _changed_paths_between(
        stored["_verificationBaseline"],
        after_snapshot,
    )
    expected_changed_paths = sorted(stored.get("filesExpectedToChange", []))
    actual_semantic = _semantic_changes_between(
        stored["_verificationBaseline"],
        after_snapshot,
        actual_changed_paths,
    )
    semantic_matches = _semantic_signature(actual_semantic) == _semantic_signature(
        stored.get("expectedSemanticDiff", [])
    )
    protected_before = stored.get("_protectedFileHashes", {})
    protected_after = _protected_hashes(after_snapshot)
    protected_unchanged = protected_before == protected_after
    dependencies_after = inspect_project_dependencies()
    baseline_dependencies = (
        stored.get("impactAnalysis", {}).get("referencesDependencies", {})
    )
    baseline_valid_refs = {
        (
            item.get("sourceFile"),
            item.get("jsonPath"),
            item.get("reference"),
        )
        for item in baseline_dependencies.get("referenceLookingDependencies", [])
        if item.get("existsInProject")
    }
    baseline_invalid_refs = {
        (
            item.get("sourceFile"),
            item.get("jsonPath"),
            item.get("reference"),
        )
        for item in baseline_dependencies.get("referenceLookingDependencies", [])
        if not item.get("existsInProject")
    }
    after_valid_refs = {
        (
            item.get("sourceFile"),
            item.get("jsonPath"),
            item.get("reference"),
        )
        for item in dependencies_after.get("referenceLookingDependencies", [])
        if item.get("existsInProject")
    }
    after_invalid_refs = {
        (
            item.get("sourceFile"),
            item.get("jsonPath"),
            item.get("reference"),
        )
        for item in dependencies_after.get("referenceLookingDependencies", [])
        if not item.get("existsInProject")
    }
    broken_previously_valid_refs = sorted(baseline_valid_refs - after_valid_refs)
    newly_broken_refs = sorted(after_invalid_refs - baseline_invalid_refs)
    references_valid = (
        dependencies_after.get("declaredMainFileExists", False)
        and not broken_previously_valid_refs
        and not newly_broken_refs
    )
    script_verification = _post_apply_scenescript_verification(stored, after_snapshot)
    validation = core.validate_active_project()
    post_verification = {
        "plannedFiles": expected_changed_paths,
        "actualFiles": actual_changed_paths,
        "filesMatchPlan": actual_changed_paths == expected_changed_paths,
        "expectedSemanticDiff": stored.get("expectedSemanticDiff", []),
        "actualSemanticDiff": actual_semantic,
        "semanticMatchesPlan": semantic_matches,
        "protectedFilesUnchanged": protected_unchanged,
        "referencesRemainValid": references_valid,
        "brokenPreviouslyValidReferences": [
            {
                "sourceFile": item[0],
                "jsonPath": item[1],
                "reference": item[2],
            }
            for item in broken_previously_valid_refs
        ],
        "newBrokenReferences": [
            {
                "sourceFile": item[0],
                "jsonPath": item[1],
                "reference": item[2],
            }
            for item in newly_broken_refs
        ],
        "sceneScriptVerification": script_verification,
        "projectValid": bool(validation.get("valid")),
    }
    deviation = (
        not post_verification["filesMatchPlan"]
        or not post_verification["semanticMatchesPlan"]
        or not post_verification["protectedFilesUnchanged"]
        or not post_verification["referencesRemainValid"]
        or not post_verification["sceneScriptVerification"]["valid"]
    )
    if deviation:
        failed_checks = [
            key
            for key, passed in (
                ("filesMatchPlan", post_verification["filesMatchPlan"]),
                ("semanticMatchesPlan", post_verification["semanticMatchesPlan"]),
                ("protectedFilesUnchanged", post_verification["protectedFilesUnchanged"]),
                ("referencesRemainValid", post_verification["referencesRemainValid"]),
                ("sceneScriptVerification", post_verification["sceneScriptVerification"]["valid"]),
            )
            if not passed
        ]
        _warn_throttled(
            f"plan_deviation:{active['name']}:{plan_id}",
            "module=application function=apply_project_plan object=%s state=post_apply_verification_failed "
            "failed_condition=%s final_decision=rollback fail_reason=plan_deviation "
            "check_next=inspect_planned_vs_actual_diff"
            % (active["name"], ",".join(failed_checks)),
        )
        rollback: dict[str, Any] | None = None
        rollback_validation: dict[str, Any] | None = None
        if transaction and transaction.get("backupId"):
            backup_path = core._resolve_project_backup(
                active["name"], str(transaction["backupId"])
            )
            rollback = core._restore_supported_text_from_backup(
                active["name"], backup_path, remove_extra_text=True
            )
            rollback_validation = core.validate_active_project()
        return {
            "planId": plan_id,
            "project": active["name"],
            "goal": stored["goal"],
            "overall": RESULT_BLOCKED,
            "status": PLAN_DEVIATION,
            "reason": "post-apply impact verification did not match the approved plan",
            "background_mode": True,
            "changed": False,
            "actuallyChangedFiles": [],
            "operationResults": operation_results,
            "risk": stored.get("risk"),
            "postApplyVerification": post_verification,
            "backup": (
                {"id": transaction.get("backupId"), "count": 1}
                if transaction and transaction.get("backupId")
                else None
            ),
            "rollback": rollback,
            "rollbackValidation": rollback_validation,
            "validation": rollback_validation or core.validate_active_project(),
            "semanticDiff": semantic_project_diff(),
            "capabilityRecheck": rechecked,
        }

    if (
        not validation.get("valid")
        and transaction
        and transaction.get("edited")
        and transaction.get("backupId")
    ):
        backup_path = core._resolve_project_backup(
            active["name"], str(transaction["backupId"])
        )
        rollback = core._restore_supported_text_from_backup(
            active["name"], backup_path, remove_extra_text=True
        )
        rollback_validation = core.validate_active_project()
        return {
            "planId": plan_id,
            "project": active["name"],
            "goal": stored["goal"],
            "overall": RESULT_BLOCKED,
            "status": "post_apply_validation_failed",
            "reason": "post-apply validation failed and the plan transaction was rolled back",
            "background_mode": True,
            "changed": False,
            "actuallyChangedFiles": [],
            "operationResults": operation_results,
            "backup": {"id": transaction["backupId"], "count": 1},
            "rollback": rollback,
            "validation": validation,
            "rollbackValidation": rollback_validation,
            "semanticDiff": semantic_project_diff(),
            "capabilityRecheck": rechecked,
        }
    semantic = semantic_project_diff()
    blockers = [
        result
        for result in operation_results
        if result["capability"] in {PLAN_EDITOR_REQUIRED, PLAN_UNSUPPORTED_SCHEMA}
    ]
    successful_mutations = any(
        result.get("executed")
        and result.get("changed")
        and result["capability"] == PLAN_BACKGROUND_SUPPORTED
        for result in operation_results
    )
    if not validation.get("valid"):
        overall = RESULT_BLOCKED
    elif blockers:
        overall = RESULT_PARTIAL if successful_mutations else RESULT_BLOCKED
    else:
        overall = RESULT_COMPLETE
    actually_changed = list(transaction.get("changedPaths", [])) if transaction else []
    prepared_only = [
        {
            "operationId": item["operationId"],
            "operation": item["operation"],
            "reason": item.get("reason"),
        }
        for item in blockers
    ]
    return {
        "planId": plan_id,
        "project": active["name"],
        "goal": stored["goal"],
        "overall": overall,
        "status": "applied" if overall in {RESULT_COMPLETE, RESULT_PARTIAL} else "blocked",
        "background_mode": True,
        "automaticEditorFallback": False,
        "changed": bool(actually_changed),
        "actuallyChangedFiles": actually_changed,
        "preparedButNotActive": prepared_only,
        "operationResults": operation_results,
        "risk": stored.get("risk"),
        "postApplyVerification": post_verification,
        "blockers": blockers,
        "backup": (
            {"id": transaction.get("backupId"), "count": 1}
            if transaction and transaction.get("backupId")
            else None
        ),
        "transaction": (
            {
                "backupCount": 1 if transaction and transaction.get("backupId") else 0,
                "changedPaths": actually_changed,
                "raceProtection": transaction.get("raceProtection"),
            }
            if transaction
            else {"backupCount": 0, "changedPaths": []}
        ),
        "validation": validation,
        "semanticDiff": semantic,
        "capabilityRecheck": rechecked,
        "capabilityFingerprintChanged": (
            current_capability_fingerprint != stored["capabilityFingerprint"]
        ),
    }


def work_on_project(
    query: str,
    open_editor: bool = False,
    goal: str | None = None,
) -> dict[str, Any]:
    """Prepare one editable project for autonomous work.

    The workflow uniquely resolves the project, selects it, captures a baseline,
    inspects and validates it, and creates a byte-preserving MCP backup. Editor
    navigation is never performed by this background-first workflow.
    """
    selected = core.select_project(query)
    inspection = core.inspect_active_project()
    validation = core.validate_active_project()
    diff = core.diff_active_project()

    if goal is not None:
        if not isinstance(goal, str) or not goal.strip():
            raise ValueError("goal must be non-empty text when supplied")
        if not validation.get("valid"):
            return {
                "ready": False,
                "activeProject": selected["activeProject"],
                "baseline": selected["baseline"],
                "inspection": inspection,
                "validation": validation,
                "diff": diff,
                "background_mode": True,
                "goal": goal,
                "overall": RESULT_BLOCKED,
                "reason": "project validation failed before goal planning",
                "editor": {"requested": False, "opened": False},
            }
        plan = plan_project_changes(goal)
        execution = apply_project_plan(plan["planId"])
        result = {
            "ready": execution["overall"] in {RESULT_COMPLETE, RESULT_PARTIAL},
            "activeProject": selected["activeProject"],
            "baseline": selected["baseline"],
            "inspection": inspection,
            "validation": execution.get("validation", validation),
            "diff": execution.get("semanticDiff", diff),
            "background_mode": True,
            "goal": goal,
            "plan": plan,
            "execution": execution,
            "overall": execution["overall"],
            "backup": execution.get("backup"),
            "editor": {"requested": bool(open_editor), "opened": False},
        }
        if open_editor:
            result["editor"] = {
                "requested": True,
                "opened": False,
                "status": EDITOR_REQUIRED,
                "reason": "goal-driven background work never invokes editor/UI automatically",
            }
        return result

    backup = core.backup_active_project()

    result: dict[str, Any] = {
        "ready": bool(validation.get("valid")) and diff.get("differenceCount") == 0,
        "activeProject": selected["activeProject"],
        "baseline": selected["baseline"],
        "inspection": inspection,
        "validation": validation,
        "backup": _backup_summary(backup),
        "diff": diff,
        "background_mode": True,
        "editor": {"requested": bool(open_editor), "opened": False},
    }
    if open_editor:
        result["editor"] = {
            "requested": True,
            "opened": False,
            "status": EDITOR_REQUIRED,
            "reason": "background work never opens or focuses Wallpaper Engine automatically",
            "checkNext": "call an explicit editor-mode tool only when visual editor interaction is intended",
        }
    return result


def get_workspace() -> dict[str, Any]:
    """Return one read-only status view of the active autonomous workspace."""
    active = core.get_active_project()
    if not active.get("selected"):
        return {
            "ready": False,
            "background_mode": True,
            "activeProject": None,
            "reason": active.get("reason", "no active project selected"),
            "editor": {"mode": "explicit_opt_in", "checked": False},
        }

    validation = core.validate_active_project()
    diff = core.diff_active_project()
    backups = core.list_active_project_backups(limit=10)
    return {
        "ready": bool(validation.get("valid")),
        "background_mode": True,
        "activeProject": active["activeProject"],
        "baseline": active["baseline"],
        "validation": validation,
        "diff": diff,
        "backups": backups,
        "editor": {"mode": "explicit_opt_in", "checked": False},
        "versionMetadata": evidence_registry.get_evidence_metadata(),
    }


def explore_project(
    relative_path: str | None = None,
    query: str | None = None,
    max_results: int = 50,
) -> dict[str, Any]:
    """Inventory the active project and optionally read/search verified text."""
    inspection = core.inspect_active_project()
    result: dict[str, Any] = {
        "project": inspection["project"],
        "metadata": inspection["metadata"],
        "files": inspection["files"],
        "fileCount": inspection["fileCount"],
        "sceneInspection": inspection["sceneInspection"],
    }
    if relative_path is not None:
        result["read"] = core.read_active_project_file(relative_path)
    if query is not None:
        result["search"] = core.search_active_project(query, max_results)
    return result


def inspect_scene_settings() -> dict[str, Any]:
    """Inspect confirmed top-level scene settings and camera serialization only."""
    active = _active_descriptor()
    scene = core.inspect_scene(active["name"])
    return {
        "project": active["name"],
        "background_mode": True,
        "sceneFile": scene["sceneFile"],
        "version": scene.get("version"),
        "general": scene.get("general"),
        "camera": scene.get("camera"),
        "topLevelKeys": scene.get("topLevelKeys", []),
        "objectCount": scene.get("objectCount", 0),
        "mutationSupport": "read_only_unless_separately_confirmed",
    }


_REFERENCE_SUFFIXES = {
    ".json",
    ".js",
    ".ts",
    ".png",
    ".jpg",
    ".jpeg",
    ".gif",
    ".webp",
    ".tga",
    ".mdl",
    ".obj",
    ".fbx",
    ".wav",
    ".mp3",
    ".ogg",
    ".mp4",
    ".webm",
}


def _reference_strings(value: Any, path: str = "$") -> list[dict[str, str]]:
    found: list[dict[str, str]] = []
    if isinstance(value, dict):
        for key, child in value.items():
            found.extend(_reference_strings(child, f"{path}.{key}"))
    elif isinstance(value, list):
        for index, child in enumerate(value):
            found.extend(_reference_strings(child, f"{path}[{index}]"))
    elif isinstance(value, str):
        normalized = value.strip().replace("\\", "/")
        suffix = Path(normalized).suffix.casefold()
        if suffix in _REFERENCE_SUFFIXES and not normalized.startswith(("http://", "https://")):
            found.append({"jsonPath": path, "reference": normalized})
    return found


def inspect_project_dependencies() -> dict[str, Any]:
    """Inspect declared and reference-looking project-local dependencies without executing them."""
    active = _active_descriptor()
    inspection = core.inspect_active_project()
    available = {
        str(item.get("path") or "").replace("\\", "/").casefold(): item
        for item in inspection.get("files", [])
    }
    references: list[dict[str, Any]] = []
    for item in inspection.get("files", []):
        relative = str(item.get("path") or "")
        if not relative or item.get("kind") != "text" or Path(relative).suffix.casefold() != ".json":
            continue
        try:
            read = core.read_active_project_file(relative)
            payload = json.loads(read["content"])
        except (OSError, ValueError, json.JSONDecodeError, PermissionError):
            continue
        for ref in _reference_strings(payload):
            normalized = ref["reference"].lstrip("./").replace("\\", "/")
            references.append(
                {
                    "sourceFile": relative,
                    **ref,
                    "normalizedProjectPath": normalized,
                    "existsInProject": normalized.casefold() in available,
                }
            )
    references.sort(key=lambda item: (item["sourceFile"], item["jsonPath"], item["reference"]))
    return {
        "project": active["name"],
        "background_mode": True,
        "declaredMainFile": active.get("mainFile"),
        "declaredMainFileExists": str(active.get("mainFile") or "").casefold() in available,
        "referenceLookingDependencies": references,
        "dependencyCount": len(references),
        "semantics": "reference-looking strings only; no unknown reference semantics inferred",
        "executedContent": False,
    }


def semantic_project_diff() -> dict[str, Any]:
    """Classify baseline SHA-256 differences without interpreting unknown serialization."""
    raw = core.diff_active_project()
    classified: list[dict[str, Any]] = []
    for change in raw.get("differences", []):
        path = str(change.get("path") or "")
        suffix = Path(path).suffix.casefold()
        if path.casefold() == "project.json":
            category = "project_metadata"
        elif suffix in {".js", ".ts"}:
            category = "script_source"
        elif suffix == ".json":
            category = "json_serialization"
        elif suffix in core.READ_ONLY_BINARY_EXTENSIONS:
            category = "protected_binary_hash_only"
        else:
            category = "file_hash_only"
        classified.append({**change, "semanticCategory": category})
    return {
        **raw,
        "background_mode": True,
        "semanticChanges": classified,
        "semanticPolicy": "classification only; unknown JSON fields are not inferred",
    }


def refresh_schema_evidence() -> dict[str, Any]:
    """Continuously refresh approved local/cached schema evidence without UI or network."""
    return evidence_registry.refresh_schema_evidence()


def explain_unsupported_operation(
    requested_operation: str,
    required_schema: str | None = None,
) -> dict[str, Any]:
    """Explain a blocked operation in terms of current evidence and editor boundary."""
    if not isinstance(requested_operation, str) or not requested_operation.strip():
        raise ValueError("requested_operation must be non-empty")
    operation = requested_operation.strip()
    required = (required_schema or "").strip() or "unknown_or_operation_specific"
    schema = scene_schema.SCHEMA_REGISTRY.get(required)
    evidence_level = schema.get("status") if schema else scene_schema.UNKNOWN
    editor_only = operation in {
        "attach_scenescript",
        "attach_new_scenescript_to_scene",
        "create_unconfirmed_scene_object",
        "remove_unconfirmed_scene_object",
        "save_editor_session",
    }
    if schema and schema.get("status") == scene_schema.CONFIRMED_READ_ONLY:
        missing = (
            "independent direct serialized examples confirming mutation/default/reference semantics"
        )
        refresh_unlock = True
    elif schema and schema.get("status") == scene_schema.CONFIRMED_WRITABLE:
        missing = "none for this schema; verify the requested operation is allowlisted"
        refresh_unlock = False
    else:
        missing = "a confirmed complete schema and sufficient direct evidence for the requested operation"
        refresh_unlock = True
    return {
        "requestedOperation": operation,
        "requiredSchema": required,
        "currentEvidenceLevel": evidence_level,
        "missingEvidence": missing,
        "editorRequired": editor_only,
        "futureCorpusRefreshCouldUnlock": refresh_unlock and not editor_only,
        "background_mode": True,
        "automaticEditorFallback": False,
    }


def edit_project(edits: list[dict[str, Any]]) -> dict[str, Any]:
    """Apply only confirmed background-safe serialization/source edits."""
    if not isinstance(edits, list) or not edits:
        raise ValueError("edits must be a non-empty list")
    active = _active_descriptor()
    classifications: list[dict[str, Any]] = []
    prepared_edits: list[dict[str, Any]] = []
    for edit in edits:
        if not isinstance(edit, dict):
            raise ValueError("each edit must be an object")
        classification = _classify_background_edit(edit, active)
        classifications.append(classification)
        if classification.get("status") != "supported":
            return _background_refusal(
                str(classification["status"]),
                path=str(edit.get("path") or ""),
                reason=str(classification["reason"]),
                check_next=str(classification["checkNext"]),
            )
        prepared = dict(edit)
        relative = str(edit.get("path") or "").strip().replace("\\", "/")
        target = core._project_text_target(active["name"], relative, must_exist=False)
        if target.is_file() and "expected_sha256" not in prepared:
            prepared["expected_sha256"] = hashlib.sha256(target.read_bytes()).hexdigest()
        prepared_edits.append(prepared)

    try:
        result = core.write_active_project_files(prepared_edits)
    except RuntimeError as exc:
        if "race detected" in str(exc):
            return {
                "project": active["name"],
                "edited": False,
                "background_mode": True,
                "status": PROJECT_CHANGED,
                "reason": str(exc),
                "raceProtection": "sha256_precondition_for_existing_files",
                "validation": core.validate_active_project(),
                "diff": core.diff_active_project(),
            }
        raise
    result["background_mode"] = True
    result["schemaClassifications"] = classifications
    result["raceProtection"] = "sha256_precondition_for_existing_files"
    if result.get("edited") or result.get("rolledBack"):
        result["editorSession"] = editor_workflow.invalidate_active_editor_session(
            "active project text files changed"
        )
    else:
        result["editorSession"] = {"invalidated": False, "reason": "no_project_change"}
    return result


def restore_project(backup_id: str) -> dict[str, Any]:
    """Restore supported text files from an MCP backup for the active project."""
    result = core.restore_active_project_backup(backup_id)
    result["background_mode"] = True
    if result.get("restored") or result.get("rolledBack"):
        result["editorSession"] = editor_workflow.invalidate_active_editor_session(
            "active project restored from backup"
        )
    else:
        result["editorSession"] = {"invalidated": False, "reason": "no_project_change"}
    return result


def open_project_editor() -> dict[str, Any] | str:
    """Ensure the active project is open in a freshly verified editor session."""
    return editor_workflow.ensure_project_editor()


def ensure_project_editor() -> dict[str, Any] | str:
    """Prepare or exactly re-attest the active project's editor workspace."""
    return editor_workflow.ensure_project_editor()


def inspect_editor_accessibility() -> dict[str, Any]:
    """Inspect the exact attested editor's semantic Windows UI Automation tree."""
    return editor_workflow.inspect_editor_accessibility()


def get_background_editor_capabilities() -> dict[str, Any]:
    """Report live no-focus/no-physical-input editor capabilities."""
    return editor_workflow.get_background_editor_capabilities()


def get_editor_action_catalog() -> dict[str, Any]:
    """List semantic editor actions exposed by the attested editor."""
    return editor_workflow.get_editor_action_catalog()


def invoke_editor_action(
    action_id: str,
    value: str | None = None,
    confirm: bool = False,
) -> dict[str, Any]:
    """Invoke one discovered editor action through bounded semantic UI Automation."""
    return editor_workflow.invoke_editor_action(action_id, value=value, confirm=confirm)


def get_editor_bridge_capabilities() -> dict[str, Any]:
    """Report read-only static findings for Wallpaper Engine's native editorObject bridge."""
    return editor_bridge.get_editor_bridge_capabilities()


def get_scene_serialization_research() -> dict[str, Any]:
    """Report V0.8 read-only scene serializer/migration evidence with provenance."""
    result = serialization_research.get_shipped_serialization_research()
    census = get_v5_schema_census()
    v5_lights: list[dict[str, Any]] = []
    for entry in census.get("objectEntries", []):
        candidates = entry.get("discriminatorCandidates")
        if not isinstance(candidates, list):
            continue
        if any(
            isinstance(candidate, dict)
            and candidate.get("field") == "light"
            and candidate.get("value") == "lpoint"
            for candidate in candidates
        ):
            v5_lights.append(entry)
    result["v5Census"] = {
        "status": census.get("status"),
        "sceneCount": census.get("v5SceneCount"),
        "populatedSceneCount": census.get("populatedV5SceneCount"),
        "objectCount": census.get("objectsFound"),
        "signatureCount": census.get("signatureCount"),
        "pointLightExamples": v5_lights,
        "schemasPromoted": census.get("schemasPromoted", []),
        "schemasRejected": census.get("schemasRejected", []),
    }
    return result


def scan_workshop_schema_corpus(limit: int | None = None) -> dict[str, Any]:
    """Mine installed Wallpaper Engine Workshop PKGV archives without editor/UI use."""
    return workshop_schema.scan_workshop_schema_corpus(limit=limit)


def scan_public_schema_corpus(sources: list[str] | None = None) -> dict[str, Any]:
    """Acquire and analyze direct public scene evidence without editor/UI use."""
    return public_schema.scan_public_schema_corpus(sources=sources)


def create_builtin_primitive(kind: str = "simplest") -> dict[str, Any]:
    """Create a supported built-in object through background semantic editor control."""
    return editor_workflow.create_builtin_primitive(kind)


def save_active_project_editor() -> dict[str, Any]:
    """Save the same attested active-project editor through semantic background UIA."""
    return editor_workflow.save_active_project_editor()
