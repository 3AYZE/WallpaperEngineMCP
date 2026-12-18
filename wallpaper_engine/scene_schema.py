"""Confirmed Wallpaper Engine scene-object schemas and safe mutations.

V0.4 deliberately supports only serialization that is evidenced by shipped
Wallpaper Engine scene files. Unknown object classes and incomplete objects
remain unsupported.
"""

from __future__ import annotations

import copy
import hashlib
import json
import math
from typing import Any


REGISTRY_VERSION = 2
BACKGROUND_SUPPORTED = "BACKGROUND_SUPPORTED"
EDITOR_REQUIRED = "EDITOR_REQUIRED"
UNSUPPORTED_SCHEMA = "UNSUPPORTED_SCHEMA"
MANUAL_FIXTURE_REQUIRED = "manual_fixture_required"
CONFIRMED_WRITABLE = "CONFIRMED_WRITABLE"
CONFIRMED_READ_ONLY = "CONFIRMED_READ_ONLY"
SINGLE_EXAMPLE = "SINGLE_EXAMPLE"
SUPPORTING_EVIDENCE = "SUPPORTING_EVIDENCE"
UNKNOWN = "UNKNOWN"
SCHEMA_STATUS_CATEGORIES = (
    CONFIRMED_WRITABLE,
    CONFIRMED_READ_ONLY,
    SINGLE_EXAMPLE,
    SUPPORTING_EVIDENCE,
    UNKNOWN,
)

_CENSUS_DISCRIMINATOR_FIELDS = {
    "image",
    "light",
    "model",
    "particle",
    "solid",
    "sound",
    "text",
}
_REFERENCE_SUFFIXES = {
    ".json",
    ".mdl",
    ".wav",
    ".mp3",
    ".ogg",
    ".mp4",
    ".webm",
    ".png",
    ".jpg",
    ".jpeg",
    ".gif",
}


LPOINT_SCHEMA_ID = "builtin_point_light_scene_v3"
THUNDERBOLT_V5_SCHEMA_ID = "particle_thunderbolt_scene_v5_read_only"
LPOINT_REQUIRED_FIELDS = {
    "angles",
    "color",
    "id",
    "intensity",
    "light",
    "locktransforms",
    "name",
    "origin",
    "parallaxDepth",
    "radius",
    "scale",
    "visible",
}

# The prototype is an exact shipped serialization example from
# assets/scenes/modeleditor/scene.json, object id 2. Its values are evidence
# for serialization shape, not a claim about current editor UI defaults.
LPOINT_PROTOTYPE: dict[str, Any] = {
    "angles": "0.00000 0.00000 0.00000",
    "color": "0.63137 1.00000 0.95294",
    "id": 2,
    "intensity": 6.0,
    "light": "lpoint",
    "locktransforms": False,
    "name": "",
    "origin": "15.64404 15.90002 15.00000",
    "parallaxDepth": "0.00000 0.00000",
    "radius": 150,
    "scale": "1.00000 1.00000 1.00000",
    "visible": True,
}

SCHEMA_REGISTRY: dict[str, dict[str, Any]] = {
    LPOINT_SCHEMA_ID: {
        "registryVersion": REGISTRY_VERSION,
        "status": CONFIRMED_WRITABLE,
        "sceneVersions": [3],
        "discriminator": {"field": "light", "value": "lpoint"},
        "requiredFields": sorted(LPOINT_REQUIRED_FIELDS),
        "optionalFields": [],
        "transform": {
            "position": {"field": "origin", "representation": "space_separated_vec3_string"},
            "rotation": {"field": "angles", "representation": "space_separated_vec3_string"},
            "scale": {"field": "scale", "representation": "space_separated_vec3_string"},
        },
        "properties": {
            "color": "vec3",
            "intensity": "nonnegative_number",
            "radius": "nonnegative_number",
            "visible": "boolean",
            "locktransforms": "boolean",
            "name": "string",
            "parallaxDepth": "vec2",
        },
        "id": {
            "representation": "positive_integer",
            "generation": "max_observed_integer_id_plus_one",
            "reuseWithinTransaction": False,
        },
        "parentReferences": "none_present_in_confirmed_examples",
        "serializationLocation": "$.objects[]",
        "insertion": "append_to_objects",
        "scriptAttachment": None,
        "prototypeSource": "assets/scenes/modeleditor/scene.json $.objects[0]",
        "provenance": [
            "assets/scenes/modeleditor/scene.json $.objects[0]",
            "assets/scenes/modeleditor/scene.json $.objects[1]",
        ],
        "provenanceDetails": [
            {
                "sourceFile": "assets/scenes/modeleditor/scene.json",
                "sourceHash": "95e1a132977c18b4da1dd888c98af2ae5a047d57caf5682a2c3910c20900a60a",
                "symbolFunction": "$.objects[0], $.objects[1]",
                "evidenceType": "direct_serialized_examples",
                "exactRelevantBehavior": "two V3 lpoint objects share the same complete structural signature",
                "confidence": "confirmed_v3_only",
            }
        ],
    },
    THUNDERBOLT_V5_SCHEMA_ID: {
        "registryVersion": REGISTRY_VERSION,
        "status": CONFIRMED_READ_ONLY,
        "sceneVersions": [5],
        "discriminator": {
            "field": "particle",
            "value": "particles/presets/thunderbolt.json",
        },
        "requiredFields": [
            "id",
            "instanceoverride",
            "name",
            "origin",
            "particle",
            "scale",
        ],
        "optionalFields": [],
        "transform": {
            "position": {"field": "origin", "representation": "space_separated_vec3_string"},
            "scale": {"field": "scale", "representation": "space_separated_vec3_string"},
        },
        "properties": {},
        "id": {
            "representation": "positive_integer",
            "generation": "unconfirmed",
            "reuseWithinTransaction": "unconfirmed",
        },
        "parentReferences": "unconfirmed",
        "serializationLocation": "$.objects[]",
        "insertion": "unsupported_read_only_schema",
        "scriptAttachment": "unconfirmed",
        "prototypeSource": (
            "public direct V5 serialized example: "
            "assets/presets/lightning/previewthunderbolt/scene.json $.objects[0]"
        ),
        "provenance": [
            "laobamac/MirageWallpaper@5e5bdaa5c7357e0f1c6bd9fa4ad6ddbad69a8f37 "
            "assets/presets/lightning/previewthunderbolt/scene.json $.objects[0]"
        ],
        "provenanceDetails": [
            {
                "sourceFile": "assets/presets/lightning/previewthunderbolt/scene.json",
                "sourceHash": "ccf6067f1d93c1119842a97dec62f825fe89b1361d2c9e62ee44e8d397ef977d",
                "symbolFunction": "$.objects[0]",
                "evidenceType": "single_direct_serialized_v5_example",
                "exactRelevantBehavior": (
                    "complete V5 thunderbolt particle object serialization observed directly; "
                    "creation, mutation, reference semantics, and defaults remain unconfirmed"
                ),
                "confidence": "confirmed_read_only_single_direct_example",
            }
        ],
        "nestedFieldTypes": {
            "$.id": "integer",
            "$.instanceoverride": "object",
            "$.instanceoverride.brightness": "number",
            "$.instanceoverride.controlpoint1": "string",
            "$.instanceoverride.id": "integer",
            "$.instanceoverride.size": "number",
            "$.name": "string",
            "$.origin": "string",
            "$.particle": "string",
            "$.scale": "string",
        },
        "exactNestedKeys": {
            "$.instanceoverride": ["brightness", "controlpoint1", "id", "size"],
        },
    },
}


class SceneSchemaError(ValueError):
    """A requested operation is outside the confirmed scene schema."""


class SceneDependencyError(SceneSchemaError):
    """Deletion would leave a possible incoming reference."""

    def __init__(self, message: str, dependencies: list[str]) -> None:
        super().__init__(message)
        self.dependencies = dependencies


def registry_report() -> dict[str, Any]:
    return {
        "version": REGISTRY_VERSION,
        "statusCategories": list(SCHEMA_STATUS_CATEGORIES),
        "confirmedObjectTypes": copy.deepcopy(SCHEMA_REGISTRY),
    }


def _json_type(value: Any) -> str:
    if value is None:
        return "null"
    if isinstance(value, bool):
        return "boolean"
    if isinstance(value, int):
        return "integer"
    if isinstance(value, float):
        return "number"
    if isinstance(value, str):
        return "string"
    if isinstance(value, list):
        return "array"
    if isinstance(value, dict):
        return "object"
    return type(value).__name__


def _structural_shape(value: Any) -> Any:
    if isinstance(value, dict):
        return {
            "object": [
                [key, _structural_shape(value[key])]
                for key in sorted(value)
            ]
        }
    if isinstance(value, list):
        return {"array": [_structural_shape(item) for item in value]}
    return _json_type(value)


def _flatten_field_types(value: Any, path: str = "$") -> dict[str, str]:
    result = {path: _json_type(value)}
    if isinstance(value, dict):
        for key in sorted(value):
            result.update(_flatten_field_types(value[key], f"{path}.{key}"))
    elif isinstance(value, list):
        for index, child in enumerate(value):
            result.update(_flatten_field_types(child, f"{path}[{index}]"))
    return result


def _vector_representation(value: Any) -> str:
    if not isinstance(value, str):
        return _json_type(value)
    parts = value.split()
    if not parts:
        return "string"
    try:
        numbers = [float(part) for part in parts]
    except ValueError:
        return "string"
    if not all(math.isfinite(number) for number in numbers):
        return "string_nonfinite_numeric_tokens"
    return f"space_separated_vec{len(numbers)}_string"


def _reference_looking_fields(
    value: Any,
    path: str = "$",
    *,
    key: str | None = None,
) -> list[dict[str, Any]]:
    found: list[dict[str, Any]] = []
    if isinstance(value, dict):
        for child_key in sorted(value):
            found.extend(
                _reference_looking_fields(
                    value[child_key],
                    f"{path}.{child_key}",
                    key=child_key,
                )
            )
        return found
    if isinstance(value, list):
        for index, child in enumerate(value):
            found.extend(
                _reference_looking_fields(
                    child,
                    f"{path}[{index}]",
                    key=key,
                )
            )
        return found

    if (
        isinstance(value, str)
        and ("/" in value or "\\" in value)
        and any(value.casefold().endswith(suffix) for suffix in _REFERENCE_SUFFIXES)
    ):
        found.append(
            {
                "path": path,
                "kind": "file_path_string",
                "value": value,
                "semanticsConfirmed": False,
            }
        )
    elif key == "id" and isinstance(value, int) and not isinstance(value, bool):
        found.append(
            {
                "path": path,
                "kind": "integer_id_field",
                "value": value,
                "semanticsConfirmed": False,
            }
        )
    return found


def _object_census_entry(
    *,
    source_root: str,
    source_file: str,
    object_index: int,
    obj: Any,
) -> dict[str, Any]:
    shape = _structural_shape(obj)
    signature_payload = json.dumps(
        shape,
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
    ).encode("utf-8")
    signature = hashlib.sha256(signature_payload).hexdigest()
    if not isinstance(obj, dict):
        return {
            "sourceRoot": source_root,
            "sourceFile": source_file,
            "objectIndex": object_index,
            "signature": signature,
            "validObject": False,
            "valueType": _json_type(obj),
            "confidence": "invalid_object_entry",
        }

    discriminator_candidates: list[dict[str, Any]] = []
    for field in sorted(_CENSUS_DISCRIMINATOR_FIELDS & set(obj)):
        value = obj[field]
        if isinstance(value, (str, int, float, bool)) or value is None:
            discriminator_candidates.append(
                {
                    "field": field,
                    "value": copy.deepcopy(value),
                    "status": "observed_candidate_only",
                }
            )

    transforms: dict[str, Any] = {}
    for logical, field in (
        ("position", "origin"),
        ("rotation", "angles"),
        ("scale", "scale"),
    ):
        transforms[logical] = {
            "field": field,
            "representation": (
                _vector_representation(obj[field])
                if field in obj
                else "absent"
            ),
        }

    top_level_id = obj.get("id")
    if isinstance(top_level_id, int) and not isinstance(top_level_id, bool):
        id_representation = "positive_integer" if top_level_id > 0 else "integer"
    elif "id" in obj:
        id_representation = _json_type(top_level_id)
    else:
        id_representation = "absent"

    return {
        "sourceRoot": source_root,
        "sourceFile": source_file,
        "objectIndex": object_index,
        "signature": signature,
        "validObject": True,
        "discriminatorCandidates": discriminator_candidates,
        "completeKeySet": sorted(obj),
        "fieldTypes": {key: _json_type(obj[key]) for key in sorted(obj)},
        "nestedFieldTypes": _flatten_field_types(obj),
        "transformRepresentation": transforms,
        "idRepresentation": id_representation,
        "referenceLookingFields": _reference_looking_fields(obj),
        "confidence": "single_direct_example_only",
    }


def build_v5_schema_census(
    scenes: list[dict[str, Any]],
) -> dict[str, Any]:
    """Group direct scene-version-5 object evidence by exact structure."""
    entries: list[dict[str, Any]] = []
    v5_scenes: list[dict[str, Any]] = []
    for record in scenes:
        scene = record.get("scene")
        if not isinstance(scene, dict) or scene.get("version") != 5:
            continue
        objects = scene.get("objects")
        object_count = len(objects) if isinstance(objects, list) else -1
        v5_scenes.append(
            {
                "sourceRoot": record.get("sourceRoot"),
                "sourceFile": record.get("sourceFile"),
                "objectCount": object_count,
            }
        )
        if not isinstance(objects, list):
            continue
        for index, obj in enumerate(objects):
            entries.append(
                _object_census_entry(
                    source_root=str(record.get("sourceRoot") or ""),
                    source_file=str(record.get("sourceFile") or ""),
                    object_index=index,
                    obj=obj,
                )
            )

    grouped: dict[str, list[dict[str, Any]]] = {}
    for entry in entries:
        grouped.setdefault(entry["signature"], []).append(entry)

    signatures: list[dict[str, Any]] = []
    for signature in sorted(grouped):
        matches = grouped[signature]
        repeated = len(matches) > 1
        for entry in matches:
            entry["confidence"] = (
                "repeated_direct_examples"
                if repeated
                else entry["confidence"]
            )
            entry["repeatedMatchingExamples"] = [
                {
                    "sourceRoot": other["sourceRoot"],
                    "sourceFile": other["sourceFile"],
                    "objectIndex": other["objectIndex"],
                }
                for other in matches
                if other is not entry
            ]
        signatures.append(
            {
                "signature": signature,
                "exampleCount": len(matches),
                "repeated": repeated,
                "completeKeySet": matches[0].get("completeKeySet", []),
                "fieldTypes": matches[0].get("fieldTypes", {}),
                "examples": [
                    {
                        "sourceRoot": entry["sourceRoot"],
                        "sourceFile": entry["sourceFile"],
                        "objectIndex": entry["objectIndex"],
                    }
                    for entry in matches
                ],
                "confidence": (
                    "repeated_direct_examples"
                    if repeated
                    else "single_direct_example_only"
                ),
                "promotionEligible": False,
                "promotionReason": (
                    "census evidence is descriptive; registry promotion requires "
                    "a separate complete-schema review"
                ),
            }
        )

    promoted_v5 = [
        schema_id
        for schema_id, schema in SCHEMA_REGISTRY.items()
        if 5 in schema.get("sceneVersions", [])
        and schema.get("status") == CONFIRMED_WRITABLE
    ]
    read_only_v5 = [
        schema_id
        for schema_id, schema in SCHEMA_REGISTRY.items()
        if 5 in schema.get("sceneVersions", [])
        and schema.get("status") == CONFIRMED_READ_ONLY
    ]
    populated = [scene for scene in v5_scenes if scene["objectCount"] > 0]
    status = "schema_confirmed" if promoted_v5 else MANUAL_FIXTURE_REQUIRED
    return {
        "status": status,
        "sceneVersion": 5,
        "v5SceneCount": len(v5_scenes),
        "populatedV5SceneCount": len(populated),
        "v5Scenes": v5_scenes,
        "objectsFound": len(entries),
        "objectEntries": entries,
        "signatureCount": len(signatures),
        "signatures": signatures,
        "schemasPromoted": promoted_v5,
        "readOnlySchemas": read_only_v5,
        "schemasRejected": [
            {
                "signature": item["signature"],
                "reason": (
                    (
                        "not promoted: only one direct V5 example; required/optional "
                        "field semantics and reference behavior are not independently confirmed"
                    )
                    if item["exampleCount"] == 1
                    else (
                        "not promoted: complete creation/reference semantics "
                        "not yet proven"
                    )
                ),
            }
            for item in signatures
        ],
        "manualFixtureAction": (
            None
            if promoted_v5
            else (
                "In disposable gpt_mcp_lab, add exactly one built-in Point Light "
                "with untouched defaults and save once; do not add any other object."
            )
        ),
        "manualFixtureReason": (
            None
            if promoted_v5
            else (
                "Local V5 evidence contains no registry-ready object schema. The only "
                "populated example is a single particle object with an external asset "
                "reference and nested instanceoverride data."
                if populated
                else "No populated local scene-version-5 objects were found."
            )
        ),
        "nextMissingSchema": "scene_version_5_point_light",
    }


def _finite_number(value: Any, label: str) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise SceneSchemaError(f"{label} must be a finite number")
    number = float(value)
    if not math.isfinite(number):
        raise SceneSchemaError(f"{label} must be finite")
    return number


def _vector(value: Any, size: int, label: str) -> list[float]:
    if not isinstance(value, (list, tuple)) or len(value) != size:
        raise SceneSchemaError(f"{label} must be a {size}-element numeric vector")
    return [_finite_number(item, f"{label}[{index}]") for index, item in enumerate(value)]


def _parse_vector_string(value: Any, size: int, label: str) -> list[float]:
    if not isinstance(value, str):
        raise SceneSchemaError(f"{label} must be a space-separated vector string")
    parts = value.split()
    if len(parts) != size:
        raise SceneSchemaError(f"{label} must contain exactly {size} numeric components")
    result: list[float] = []
    for index, part in enumerate(parts):
        try:
            number = float(part)
        except ValueError as exc:
            raise SceneSchemaError(f"{label}[{index}] is not numeric") from exc
        if not math.isfinite(number):
            raise SceneSchemaError(f"{label}[{index}] must be finite")
        result.append(number)
    return result


def _format_vector(value: Any, size: int, label: str) -> str:
    return " ".join(f"{number:.5f}" for number in _vector(value, size, label))


def _scene_version(scene: dict[str, Any]) -> int | None:
    version = scene.get("version")
    return version if isinstance(version, int) and not isinstance(version, bool) else None


def identify_object_schema(scene: dict[str, Any], obj: Any) -> dict[str, Any] | None:
    if not isinstance(obj, dict):
        return None
    version = _scene_version(scene)
    for schema_id, schema in SCHEMA_REGISTRY.items():
        discriminator = schema["discriminator"]
        if (
            version in schema["sceneVersions"]
            and obj.get(discriminator["field"]) == discriminator["value"]
        ):
            return {"schemaId": schema_id, **schema}
    return None


def _json_path_value(value: Any, path: str) -> Any:
    current = value
    for part in path.removeprefix("$.").split(".") if path != "$" else []:
        if not isinstance(current, dict) or part not in current:
            raise SceneSchemaError(f"confirmed object is missing nested field: {path}")
        current = current[part]
    return current


def _validate_exact_read_only_object(schema: dict[str, Any], obj: dict[str, Any]) -> None:
    for path, expected_type in schema.get("nestedFieldTypes", {}).items():
        value = _json_path_value(obj, path)
        actual_type = _json_type(value)
        if actual_type != expected_type:
            raise SceneSchemaError(
                f"confirmed read-only field type changed at {path}: "
                f"expected {expected_type}, got {actual_type}"
            )
    for path, expected_keys in schema.get("exactNestedKeys", {}).items():
        value = _json_path_value(obj, path)
        if not isinstance(value, dict):
            raise SceneSchemaError(f"confirmed read-only nested object changed at {path}")
        if sorted(value) != sorted(expected_keys):
            raise SceneSchemaError(f"confirmed read-only nested keys changed at {path}")
    object_id = obj.get("id")
    nested_id = obj.get("instanceoverride", {}).get("id")
    for label, value in (("id", object_id), ("instanceoverride.id", nested_id)):
        if isinstance(value, bool) or not isinstance(value, int) or value <= 0:
            raise SceneSchemaError(f"{label} must be a positive integer")
    _parse_vector_string(obj["origin"], 3, "origin")
    _parse_vector_string(obj["scale"], 3, "scale")
    _parse_vector_string(obj["instanceoverride"]["controlpoint1"], 3, "instanceoverride.controlpoint1")


def _require_writable_schema(schema: dict[str, Any]) -> None:
    if schema.get("status") != CONFIRMED_WRITABLE:
        raise SceneSchemaError(
            f"schema {schema.get('schemaId')} is {schema.get('status', UNKNOWN)} and is inspection-only"
        )


def validate_confirmed_object(scene: dict[str, Any], obj: Any) -> dict[str, Any]:
    schema = identify_object_schema(scene, obj)
    if schema is None:
        raise SceneSchemaError("object type or scene version is not in the confirmed schema registry")
    if not isinstance(obj, dict):
        raise SceneSchemaError("scene object must be a JSON object")
    keys = set(obj)
    required = set(schema["requiredFields"])
    missing = sorted(required - keys)
    extra = sorted(keys - required - set(schema["optionalFields"]))
    if missing:
        raise SceneSchemaError("confirmed object is missing required fields: " + ", ".join(missing))
    if extra:
        raise SceneSchemaError("confirmed object contains unmodeled fields: " + ", ".join(extra))

    if schema.get("status") == CONFIRMED_READ_ONLY:
        _validate_exact_read_only_object(schema, obj)
        return schema

    object_id = obj["id"]
    if isinstance(object_id, bool) or not isinstance(object_id, int) or object_id <= 0:
        raise SceneSchemaError("object id must be a positive integer")
    _parse_vector_string(obj["origin"], 3, "origin")
    _parse_vector_string(obj["angles"], 3, "angles")
    _parse_vector_string(obj["scale"], 3, "scale")
    _parse_vector_string(obj["color"], 3, "color")
    _parse_vector_string(obj["parallaxDepth"], 2, "parallaxDepth")
    for field in ("intensity", "radius"):
        value = _finite_number(obj[field], field)
        if value < 0:
            raise SceneSchemaError(f"{field} must be nonnegative")
    for field in ("visible", "locktransforms"):
        if not isinstance(obj[field], bool):
            raise SceneSchemaError(f"{field} must be boolean")
    if not isinstance(obj["name"], str):
        raise SceneSchemaError("name must be a string")
    return schema


def inspect_object(scene: dict[str, Any], object_id: int) -> dict[str, Any]:
    index, obj = find_object(scene, object_id)
    schema = validate_confirmed_object(scene, obj)
    transform: dict[str, Any] = {}
    for logical, descriptor in schema.get("transform", {}).items():
        field = descriptor.get("field")
        if not isinstance(field, str) or field not in obj:
            continue
        if descriptor.get("representation") == "space_separated_vec3_string":
            transform[logical] = _parse_vector_string(obj[field], 3, field)
    return {
        "status": (
            BACKGROUND_SUPPORTED
            if schema.get("status") == CONFIRMED_WRITABLE
            else schema.get("status", UNKNOWN)
        ),
        "schemaStatus": schema.get("status", UNKNOWN),
        "index": index,
        "objectId": object_id,
        "schemaId": schema["schemaId"],
        "object": copy.deepcopy(obj),
        "transform": transform,
        "editableProperties": (
            sorted(schema["properties"])
            if schema.get("status") == CONFIRMED_WRITABLE
            else []
        ),
    }


def _objects(scene: dict[str, Any]) -> list[Any]:
    objects = scene.get("objects")
    if not isinstance(objects, list):
        raise SceneSchemaError("scene.objects must be an array")
    return objects


def find_object(scene: dict[str, Any], object_id: int) -> tuple[int, dict[str, Any]]:
    if isinstance(object_id, bool) or not isinstance(object_id, int) or object_id <= 0:
        raise SceneSchemaError("object_id must be a positive integer")
    matches: list[tuple[int, dict[str, Any]]] = []
    for index, raw in enumerate(_objects(scene)):
        if isinstance(raw, dict) and raw.get("id") == object_id:
            matches.append((index, raw))
    if not matches:
        raise SceneSchemaError(f"object id {object_id} was not found")
    if len(matches) != 1:
        raise SceneSchemaError(f"object id {object_id} is not unique")
    return matches[0]


def _top_level_object_ids(scene: dict[str, Any]) -> list[int]:
    ids: list[int] = []
    for index, raw in enumerate(_objects(scene)):
        if not isinstance(raw, dict):
            continue
        if "id" not in raw:
            continue
        value = raw["id"]
        if isinstance(value, bool) or not isinstance(value, int) or value <= 0:
            raise SceneSchemaError(f"objects[{index}].id must be a positive integer")
        ids.append(value)
    if len(ids) != len(set(ids)):
        raise SceneSchemaError("top-level scene object ids must be unique")
    return ids


def _all_integer_id_values(value: Any) -> list[int]:
    values: list[int] = []
    if isinstance(value, dict):
        for key, child in value.items():
            if key == "id" and isinstance(child, int) and not isinstance(child, bool) and child > 0:
                values.append(child)
            values.extend(_all_integer_id_values(child))
    elif isinstance(value, list):
        for child in value:
            values.extend(_all_integer_id_values(child))
    return values


def generate_object_id(scene: dict[str, Any], reserved_ids: set[int] | None = None) -> int:
    _top_level_object_ids(scene)
    observed = set(_all_integer_id_values(scene))
    if reserved_ids:
        observed.update(reserved_ids)
    candidate = max(observed, default=0) + 1
    if candidate <= 0 or candidate in observed:
        raise SceneSchemaError("could not generate a collision-free positive integer object id")
    return candidate


def set_transform(
    scene: dict[str, Any],
    object_id: int,
    *,
    position: Any | None = None,
    rotation: Any | None = None,
    scale: Any | None = None,
) -> dict[str, Any]:
    _, obj = find_object(scene, object_id)
    schema = validate_confirmed_object(scene, obj)
    _require_writable_schema(schema)
    requested = {"position": position, "rotation": rotation, "scale": scale}
    if all(value is None for value in requested.values()):
        raise SceneSchemaError("at least one transform component is required")
    changes: list[dict[str, Any]] = []
    for logical, value in requested.items():
        if value is None:
            continue
        field = schema["transform"][logical]["field"]
        before = _parse_vector_string(obj[field], 3, field)
        encoded = _format_vector(value, 3, logical)
        after = _parse_vector_string(encoded, 3, field)
        obj[field] = encoded
        if before != after:
            changes.append(
                {
                    "action": "transform",
                    "objectId": object_id,
                    "field": logical,
                    "before": before,
                    "after": after,
                }
            )
    validate_confirmed_object(scene, obj)
    return {"schemaId": schema["schemaId"], "changes": changes}


def _encode_property(schema: dict[str, Any], property_name: str, value: Any) -> Any:
    kind = schema["properties"].get(property_name)
    if kind is None:
        raise SceneSchemaError(f"property is not allowlisted for this object type: {property_name}")
    if kind == "vec3":
        return _format_vector(value, 3, property_name)
    if kind == "vec2":
        return _format_vector(value, 2, property_name)
    if kind == "nonnegative_number":
        number = _finite_number(value, property_name)
        if number < 0:
            raise SceneSchemaError(f"{property_name} must be nonnegative")
        return int(number) if isinstance(value, int) and not isinstance(value, bool) else number
    if kind == "boolean":
        if not isinstance(value, bool):
            raise SceneSchemaError(f"{property_name} must be boolean")
        return value
    if kind == "string":
        if not isinstance(value, str):
            raise SceneSchemaError(f"{property_name} must be a string")
        return value
    raise SceneSchemaError(f"property serializer is unsupported: {property_name}")


def set_property(
    scene: dict[str, Any], object_id: int, property_name: str, value: Any
) -> dict[str, Any]:
    if not isinstance(property_name, str) or not property_name:
        raise SceneSchemaError("property_name must be non-empty")
    _, obj = find_object(scene, object_id)
    schema = validate_confirmed_object(scene, obj)
    _require_writable_schema(schema)
    encoded = _encode_property(schema, property_name, value)
    before = copy.deepcopy(obj[property_name])
    obj[property_name] = encoded
    validate_confirmed_object(scene, obj)
    return {
        "schemaId": schema["schemaId"],
        "changes": (
            []
            if before == encoded
            else [
                {
                    "action": "property",
                    "objectId": object_id,
                    "property": property_name,
                    "before": before,
                    "after": copy.deepcopy(encoded),
                }
            ]
        ),
    }


def _require_creation_context(scene: dict[str, Any]) -> dict[str, Any]:
    if _scene_version(scene) != 3:
        raise SceneSchemaError("confirmed point-light creation currently requires scene version 3")
    for index, obj in enumerate(_objects(scene)):
        try:
            validate_confirmed_object(scene, obj)
        except SceneSchemaError as exc:
            raise SceneSchemaError(
                f"creation context contains unsupported objects[{index}]: {exc}"
            ) from exc
    _top_level_object_ids(scene)
    return SCHEMA_REGISTRY[LPOINT_SCHEMA_ID]


def create_primitive(
    scene: dict[str, Any],
    kind: str,
    *,
    reserved_ids: set[int],
    position: Any | None = None,
    rotation: Any | None = None,
    scale: Any | None = None,
    properties: dict[str, Any] | None = None,
) -> dict[str, Any]:
    if kind not in {"point_light", "lpoint"}:
        raise SceneSchemaError("only the confirmed point_light primitive is background-supported")
    schema = _require_creation_context(scene)
    new_id = generate_object_id(scene, reserved_ids)
    reserved_ids.add(new_id)
    obj = copy.deepcopy(LPOINT_PROTOTYPE)
    obj["id"] = new_id
    _objects(scene).append(obj)
    transform_result = set_transform(
        scene,
        new_id,
        position=position,
        rotation=rotation,
        scale=scale,
    ) if any(value is not None for value in (position, rotation, scale)) else {"changes": []}
    property_changes: list[dict[str, Any]] = []
    if properties is not None:
        if not isinstance(properties, dict):
            raise SceneSchemaError("properties must be an object")
        for property_name, value in properties.items():
            property_changes.extend(
                set_property(scene, new_id, property_name, value)["changes"]
            )
    validate_confirmed_object(scene, obj)
    return {
        "schemaId": LPOINT_SCHEMA_ID,
        "objectId": new_id,
        "changes": [
            {
                "action": "create",
                "objectId": new_id,
                "type": "point_light",
                "schemaId": LPOINT_SCHEMA_ID,
                "prototypeSource": schema["prototypeSource"],
            },
            *transform_result["changes"],
            *property_changes,
        ],
    }


def _find_scalar_occurrences(
    value: Any,
    target: int,
    path: tuple[Any, ...] = (),
    *,
    skip_path: tuple[Any, ...] | None = None,
) -> list[str]:
    found: list[str] = []
    if path == skip_path:
        return found
    if isinstance(value, dict):
        for key, child in value.items():
            found.extend(
                _find_scalar_occurrences(
                    child, target, path + (key,), skip_path=skip_path
                )
            )
    elif isinstance(value, list):
        for index, child in enumerate(value):
            found.extend(
                _find_scalar_occurrences(
                    child, target, path + (index,), skip_path=skip_path
                )
            )
    elif value == target and isinstance(value, int) and not isinstance(value, bool):
        rendered = "$"
        for part in path:
            rendered += f"[{part}]" if isinstance(part, int) else f".{part}"
        found.append(rendered)
    return found


def delete_object(scene: dict[str, Any], object_id: int) -> dict[str, Any]:
    index, obj = find_object(scene, object_id)
    schema = validate_confirmed_object(scene, obj)
    _require_writable_schema(schema)
    dependencies = _find_scalar_occurrences(
        scene,
        object_id,
        skip_path=("objects", index, "id"),
    )
    if dependencies:
        raise SceneDependencyError(
            f"object id {object_id} may be referenced and cannot be deleted safely",
            dependencies,
        )
    del _objects(scene)[index]
    return {
        "schemaId": schema["schemaId"],
        "changes": [
            {
                "action": "delete",
                "objectId": object_id,
                "type": "point_light",
                "schemaId": schema["schemaId"],
            }
        ],
    }


def validate_transaction_structure(
    before: dict[str, Any],
    after: dict[str, Any],
    expected_object_delta: int,
) -> dict[str, Any]:
    if set(before) != set(after):
        raise SceneSchemaError("scene transaction changed top-level keys")
    if before.get("version") != after.get("version"):
        raise SceneSchemaError("scene transaction changed scene version")
    before_objects = _objects(before)
    after_objects = _objects(after)
    actual_delta = len(after_objects) - len(before_objects)
    if actual_delta != expected_object_delta:
        raise SceneSchemaError(
            f"unexpected object-count delta: expected {expected_object_delta}, actual {actual_delta}"
        )
    _top_level_object_ids(after)
    confirmed = 0
    malformed: list[dict[str, Any]] = []
    for index, obj in enumerate(after_objects):
        schema = identify_object_schema(after, obj)
        if schema is None:
            continue
        try:
            validate_confirmed_object(after, obj)
            confirmed += 1
        except SceneSchemaError as exc:
            malformed.append({"index": index, "error": str(exc)})
    if malformed:
        raise SceneSchemaError("supported object validation failed: " + repr(malformed))
    return {
        "valid": True,
        "expectedObjectDelta": expected_object_delta,
        "actualObjectDelta": actual_delta,
        "confirmedObjectCount": confirmed,
    }


def validate_scene_registry(scene: dict[str, Any]) -> dict[str, Any]:
    objects = _objects(scene)
    errors: list[str] = []
    supported = 0
    unsupported = 0
    try:
        _top_level_object_ids(scene)
    except SceneSchemaError as exc:
        errors.append(str(exc))
    for index, obj in enumerate(objects):
        schema = identify_object_schema(scene, obj)
        if schema is None:
            unsupported += 1
            continue
        try:
            validate_confirmed_object(scene, obj)
            supported += 1
        except SceneSchemaError as exc:
            errors.append(f"objects[{index}]: {exc}")
    return {
        "valid": not errors,
        "errors": errors,
        "supportedObjectCount": supported,
        "unsupportedObjectCount": unsupported,
        "registryVersion": REGISTRY_VERSION,
    }
