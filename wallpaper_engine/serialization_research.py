"""Read-only provenance for Wallpaper Engine scene serialization research."""

from __future__ import annotations

import hashlib
import json
from pathlib import Path
from typing import Any

from . import core


STATUS = "v5_point_light_still_unconfirmed"
INSTALL_ROOT = core.DEFAULT_MYPROJECTS_ROOT.resolve().parent.parent


def _sha256(path: Path) -> str | None:
    if not path.is_file():
        return None
    return hashlib.sha256(path.read_bytes()).hexdigest()


def _read_text(path: Path) -> str:
    if not path.is_file():
        return ""
    return path.read_text(encoding="utf-8", errors="ignore")


def _load_json(path: Path) -> Any:
    if not path.is_file():
        return None
    try:
        return json.loads(path.read_text(encoding="utf-8-sig"))
    except (OSError, UnicodeError, json.JSONDecodeError):
        return None


def _lpoint_examples(scene: Any) -> list[dict[str, Any]]:
    if not isinstance(scene, dict):
        return []
    objects = scene.get("objects")
    if not isinstance(objects, list):
        return []
    return [
        obj
        for obj in objects
        if isinstance(obj, dict) and obj.get("light") == "lpoint"
    ]


def get_shipped_serialization_research() -> dict[str, Any]:
    """Describe behavior directly observable in shipped text/data resources."""
    root = Path(INSTALL_ROOT).resolve()
    scripts_path = root / "ui" / "dist" / "scripts" / "scripts.js"
    v3_path = root / "assets" / "scenes" / "modeleditor" / "scene.json"
    legacy_path = root / "assets" / "scenes" / "particleelementpreviews" / "collisionmodel" / "scene.json"

    scripts = _read_text(scripts_path)
    v3_scene = _load_json(v3_path)
    legacy_scene = _load_json(legacy_path)
    v3_lights = _lpoint_examples(v3_scene)
    legacy_lights = _lpoint_examples(legacy_scene)

    add_modal = 'ui_editor_effects_modal_light_name","light"' in scripts
    add_light_color_only = 'case"light":ke({color:e.options.color});break' in scripts
    native_add_call = 'callEditor("addLight",e).then(T)' in scripts
    native_insert = "function T(e,t)" in scripts and "e.items" in scripts
    save_project = 'callEditor("saveProjectData",angular.toJson(k.project.data))' in scripts
    save_general = 'callEditor("saveSceneGeneralData",angular.toJson(k.project.scenegeneraldata))' in scripts
    force_save = 'callEditor("forceSave")' in scripts
    property_change = 'callEditor("sendAssetPropertyChange",c)' in scripts
    open_project = 'callEditor("openProject",t)' in scripts
    assigns_native_project = "k.project=e" in scripts

    migrate_hits = scripts.casefold().count("migrate")
    scene_version_tokens = sum(
        scripts.casefold().count(token)
        for token in ("sceneversion", "scene version", "version===5", "version==5", "version<5")
    )

    v3_keys = sorted(v3_lights[0]) if v3_lights else []
    repeated_v3_signature = bool(
        len(v3_lights) >= 2
        and all(sorted(example) == v3_keys for example in v3_lights)
        and all(
            {key: type(example[key]).__name__ for key in v3_keys}
            == {key: type(v3_lights[0][key]).__name__ for key in v3_keys}
            for example in v3_lights[1:]
        )
    )

    return {
        "status": STATUS,
        "background_mode": True,
        "readOnlyResearch": True,
        "uiAutomationUsed": False,
        "editorLaunched": False,
        "schemasPromoted": [],
        "migrationPipeline": {
            "javascriptSceneMigrationFound": False,
            "nativeMigrationImplementationConfirmed": False,
            "v3ToV5Behavior": "unconfirmed",
            "pointLightMigrationBehavior": "unconfirmed",
            "evidence": {
                "migrateTokenCount": migrate_hits,
                "migrateTokenMeaning": "observed hit is changelog prose, not scene migration code",
                "sceneVersionConditionTokenCount": scene_version_tokens,
                "openProjectReturnsNativePayload": open_project and assigns_native_project,
            },
        },
        "serializerPipeline": {
            "canonicalSceneObjectSerializerConfirmed": False,
            "objectSerializationOwner": "native_internal_unconfirmed_implementation",
            "propertyMutationPath": (
                "JavaScript packages changed properties and calls editorObject.sendAssetPropertyChange"
                if property_change
                else "not_confirmed"
            ),
            "savePath": [
                "saveProjectData(JSON project data) when present",
                "saveSceneGeneralData(JSON scene-general data) when present",
                "forceSave()",
            ] if save_project and save_general and force_save else [],
            "sceneObjectTreeWrittenDirectlyByJavascript": "not_observed",
        },
        "pointLightCreation": {
            "addAssetLightEntryConfirmed": add_modal,
            "javascriptArguments": {"color": "1 1 1"} if add_light_color_only else None,
            "call": 'editorObject.addLight({color: "1 1 1"})' if native_add_call else None,
            "nativeReturnInsertedIntoProjectTree": native_insert,
            "nativeReturnMergesObjectProperties": native_insert,
            "idGeneration": "native_owned_algorithm_unconfirmed",
            "transformDefaults": "native_owned_values_unconfirmed",
            "intensityDefault": "native_owned_value_unconfirmed",
            "radiusDefault": "native_owned_value_unconfirmed",
            "missingFieldSynthesis": "native_owned_exact_behavior_unconfirmed",
            "fieldsNotSuppliedByAddLightJavascript": [
                "id",
                "light",
                "name",
                "origin",
                "angles",
                "scale",
                "intensity",
                "radius",
                "visible",
                "locktransforms",
                "parallaxDepth",
            ],
        },
        "v3PointLightEvidence": {
            "sceneVersion": v3_scene.get("version") if isinstance(v3_scene, dict) else None,
            "exampleCount": len(v3_lights),
            "repeatedExactStructuralSignature": repeated_v3_signature,
            "completeKeySet": v3_keys,
            "source": str(v3_path),
            "sourceHash": _sha256(v3_path),
            "confidence": "confirmed_v3_only",
        },
        "legacyPointLightEvidence": {
            "sceneVersion": legacy_scene.get("version") if isinstance(legacy_scene, dict) else None,
            "exampleCount": len(legacy_lights),
            "completeKeySets": [sorted(item) for item in legacy_lights],
            "source": str(legacy_path),
            "sourceHash": _sha256(legacy_path),
            "behavior": "older lpoint serialization has a different field set; cross-version compatibility is not assumed",
            "confidence": "direct_legacy_example",
        },
        "v5PointLightConfirmed": False,
        "v3PreservedUnchangedThroughV5Confirmed": False,
        "additionalBackgroundSerializerSupport": {
            "promotedObjectTypes": [],
            "reason": "no canonical scene-object serializer or additional multi-example V5 object schema was confirmed",
        },
        "provenance": [
            {
                "sourceFile": str(scripts_path),
                "sourceHash": _sha256(scripts_path),
                "symbolFunction": "EditorCtrl.showAddRenderableModal / ke / T / sendAssetPropertyChange / File Save / openProject",
                "evidenceType": "shipped_javascript",
                "exactRelevantBehavior": "Add Light supplies only color; native addLight returns items/objectproperties; property edits and final save dispatch to native editorObject methods",
                "confidence": "direct_static_text",
            },
            {
                "sourceFile": str(v3_path),
                "sourceHash": _sha256(v3_path),
                "symbolFunction": "$.objects[0], $.objects[1]",
                "evidenceType": "direct_serialized_examples",
                "exactRelevantBehavior": "two V3 lpoint objects share the same complete structural signature",
                "confidence": "confirmed_v3_only",
            },
            {
                "sourceFile": str(legacy_path),
                "sourceHash": _sha256(legacy_path),
                "symbolFunction": "$.objects[] light=lpoint",
                "evidenceType": "direct_serialized_example",
                "exactRelevantBehavior": "legacy lpoint uses a different complete field set",
                "confidence": "direct_legacy_example",
            },
        ],
        "nextEvidenceTarget": "a direct V5 Point Light scene.json example, a second matching V5 Point Light example, or shipped native serializer/migration source that explicitly proves V3 lpoint preservation",
    }
